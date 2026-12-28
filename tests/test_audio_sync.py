"""Integration checks with fake BLE/sounddevice; no real hardware needed."""

import asyncio
import json
import pathlib
import sys
import threading
import types
import unittest
from unittest import mock
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

_DIRECT_OPENER = build_opener(ProxyHandler({}))

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# audio_sync imports hardware modules at import time; stub them out.
class FakeBleakClient:
    def __init__(self, device):
        self.device = device
        self.is_connected = True

    async def connect(self):
        self.is_connected = True

    async def write_gatt_char(self, *args, **kwargs):
        return None


sys.modules["bleak"] = types.SimpleNamespace(
    BleakClient=FakeBleakClient,
    BleakScanner=types.SimpleNamespace(find_device_by_address=None),
)
sys.modules["sounddevice"] = types.SimpleNamespace(
    query_devices=lambda: [],
    default=types.SimpleNamespace(device=(0, 0)),
    InputStream=object,
)

import numpy as np  # noqa: E402

import audio_sync  # noqa: E402
import led_hook  # noqa: E402
import led_notify  # noqa: E402
import led_ping_client  # noqa: E402
from vibe_palettes import HUE_GOLD, HUE_PURPLE  # noqa: E402


class FakeClock:
    def __init__(self, start=0.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class RecordingLED:
    def __init__(self, app=None):
        self.app = app
        self.client = types.SimpleNamespace(is_connected=True)
        self.colors = []

    async def set_rgb(self, rgb):
        self.colors.append(rgb)
        if self.app is not None:
            self.app.running = False


class AudioSyncTests(unittest.TestCase):
    @staticmethod
    def bass_block():
        t = np.arange(2048) / 44100.0
        return (0.8 * np.sin(2 * np.pi * 80 * t)).astype(np.float32)[:, None]

    @staticmethod
    def tone_block(freq_hz, amp=0.8):
        t = np.arange(2048) / 44100.0
        return (amp * np.sin(2 * np.pi * freq_hz * t)).astype(np.float32)[:, None]

    def test_ambient_mode_is_default_ignores_audio_and_shimmers(self):
        app = audio_sync.AudioReactive()
        self.assertEqual(app.vibe.current_vibe, "AMBIENT")

        initial_hue = app.target_hue
        app.process_audio(self.tone_block(2500))
        self.assertEqual(app.target_hue, initial_hue)

        app.led = RecordingLED(app)
        asyncio.run(app.led_control_loop())
        self.assertEqual(len(app.led.colors), 1)
        self.assertTrue(all(isinstance(c, int) and 0 <= c <= 255 for c in app.led.colors[0]))

    def test_dynamic_mode_maps_audio_spectrum_continuously(self):
        app = audio_sync.AudioReactive()
        app.set_mode("DYNAMIC")
        app.avg_bass = 1.0

        app.process_audio(self.tone_block(400))
        low_hue = app.target_hue

        app.process_audio(self.tone_block(2500))
        high_hue = app.target_hue

        self.assertIsInstance(low_hue, float)
        self.assertIsInstance(high_hue, float)
        self.assertLess(low_hue, 0.35)
        self.assertGreater(high_hue, 0.70)

        app.led = RecordingLED(app)
        asyncio.run(app.led_control_loop())
        self.assertEqual(len(app.led.colors), 1)
        self.assertTrue(all(isinstance(c, int) and 0 <= c <= 255 for c in app.led.colors[0]))
        # status() must stay JSON-serializable even after numpy float32 math
        self.assertIsInstance(json.dumps(app.status()), str)

    def test_jazz_mode_uses_warm_palette_and_supports_explicit_color_override(self):
        app = audio_sync.AudioReactive()
        app.set_mode("JAZZ")
        app.avg_bass = 1.0
        app.process_audio(self.bass_block())
        self.assertIn(app.target_hue, (0.08, 0.10, 0.05))

        self.assertTrue(app.set_jazz_color("purple"))
        self.assertEqual(app.target_hue, HUE_PURPLE)

    def test_pick_audio_input_prefers_active_default_sink_monitor(self):
        fake_devices = [
            {"name": "default", "max_input_channels": 128, "max_output_channels": 128, "hostapi": 0},
            {
                "name": "TU116 High Definition Audio Controller Estéreo digital (HDMI) [PHL 243V5]",
                "max_input_channels": 2,
                "max_output_channels": 2,
                "hostapi": 1,
                "default_samplerate": 48000.0,
            },
        ]
        with mock.patch.object(audio_sync.sd, "query_devices", return_value=fake_devices), mock.patch.object(
            audio_sync.AudioReactive,
            "_default_sink_hints",
            return_value=["tu116 high definition audio controller estéreo digital (hdmi) [phl 243v5]", "phl 243v5"],
        ):
            idx, dev = audio_sync.AudioReactive.pick_audio_input()
        self.assertEqual(idx, 1)
        self.assertIn("PHL 243V5", dev["name"])

    def test_fixed_mode_also_keeps_hue_scalar(self):
        app = audio_sync.AudioReactive()
        app.set_mode("ROCK")
        app.process_audio(self.bass_block())
        self.assertIsInstance(app.target_hue, float)

    def test_rest_api_status_mode_and_color(self):
        app = audio_sync.AudioReactive()
        audio_sync.VibeAPIHandler.app = app
        server = ThreadingHTTPServer(("127.0.0.1", 0), audio_sync.VibeAPIHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}/api/v1"

        def request(path, payload=None, method="GET"):
            data = json.dumps(payload).encode() if payload is not None else None
            req = Request(base + path, data=data, method=method)
            with _DIRECT_OPENER.open(req, timeout=3) as response:
                return response.status, json.loads(response.read())

        try:
            status, body = request("/status")
            self.assertEqual(status, 200)
            self.assertEqual(body["mode"], "AMBIENT")

            status, body = request("/mode", {"mode": "ROCK"}, "POST")
            self.assertEqual(status, 200)
            self.assertTrue(body["ok"])
            self.assertEqual(app.vibe.current_vibe, "ROCK")

            status, body = request("/color", {"color": "purple"}, "POST")
            self.assertEqual(status, 200)
            self.assertEqual(app.vibe.current_vibe, "JAZZ")
            self.assertEqual(app.jazz.color, "purple")

            with self.assertRaises(HTTPError) as error:
                request("/mode", {"mode": "NOPE"}, "POST")
            self.assertEqual(error.exception.code, 400)
            error.exception.close()

            with self.assertRaises(HTTPError) as bad_set:
                request("/set", {"h": 2.0, "s": 1, "b": 1}, "POST")
            self.assertEqual(bad_set.exception.code, 400)
            bad_set.exception.close()

            with self.assertRaises(HTTPError) as no_loop:
                request("/ping", {"color": "gold"}, "POST")
            self.assertEqual(no_loop.exception.code, 503)
            no_loop.exception.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)

    def test_ping_blinks_white_then_fades_to_green(self):
        app = audio_sync.AudioReactive()
        led = RecordingLED()
        app.led = led

        async def instant_sleep(_seconds):
            return None

        with mock.patch.object(audio_sync.asyncio, "sleep", instant_sleep):
            asyncio.run(app.handle_ping("green"))

        self.assertEqual(
            led.colors[:8],
            [[255, 255, 255], (0, 0, 0)] * 4,
        )
        self.assertEqual(led.colors[13], (0, 255, 0))
        self.assertEqual(led.colors[-1], (0, 0, 0))
        self.assertFalse(app.override_mode)

    def test_ping_client_notification_keeps_original_cor_green_text(self):
        class FakeWriter:
            def __init__(self):
                self.written = []

            def write(self, data):
                self.written.append(data)

            async def drain(self):
                return None

            def close(self):
                return None

            async def wait_closed(self):
                return None

        writer = FakeWriter()

        async def fake_open_unix_connection(_path):
            return None, writer

        with mock.patch.object(
            led_ping_client.subprocess, "run"
        ) as notify, mock.patch.object(
            led_ping_client.asyncio, "open_unix_connection", fake_open_unix_connection
        ):
            asyncio.run(led_ping_client.send_ping("green"))

        args = notify.call_args.args[0]
        self.assertEqual(
            args,
            [
                "notify-send",
                "-a",
                "Silverblue LED",
                "-i",
                "dialog-information",
                "LED Ping Enviado",
                "Cor: GREEN",
            ],
        )
        self.assertEqual(writer.written, [b"PING green"])

    def test_led_notify_resolves_aliases_and_falls_back_to_http(self):
        with mock.patch.object(led_notify, "send_unix_socket", return_value=False) as unix_mock, mock.patch.object(
            led_notify, "send_http", return_value=(True, {"ok": True})
        ) as http_mock, mock.patch.object(led_notify, "send_desktop_notification") as desktop_mock:
            rc = led_notify.main(["ok", "Build passou"])

        self.assertEqual(rc, 0)
        unix_mock.assert_called_once_with("PING green")
        http_mock.assert_called_once_with("/ping", {"color": "green"}, method="POST")
        desktop_mock.assert_called_once_with("Build passou", "Cor: GREEN")

    def test_led_notify_no_desktop_and_invalid_color(self):
        with mock.patch.object(led_notify, "send_unix_socket", return_value=True), mock.patch.object(
            led_notify, "send_desktop_notification"
        ) as desktop_mock:
            rc = led_notify.main(["--no-desktop", "wait", "Aguardando"])
        self.assertEqual(rc, 0)
        desktop_mock.assert_not_called()

        self.assertEqual(led_notify.main(["invalid-color"]), 2)

    def test_led_hook_maps_stop_outcomes_and_emits_strict_empty_json(self):
        import io
        import tempfile

        self.assertEqual(
            led_hook.decide_notification({"terminationReason": "NO_TOOL_CALL", "error": ""}),
            ("ok", "Antigravity: tarefa concluida"),
        )
        self.assertIsNone(
            led_hook.decide_notification(
                {"terminationReason": "NO_TOOL_CALL", "error": ""},
                elapsed=5.0,
                min_seconds=15.0,
            )
        )
        self.assertEqual(
            led_hook.decide_notification(
                {"terminationReason": "NO_TOOL_CALL", "error": ""},
                elapsed=22.4,
                min_seconds=15.0,
            ),
            ("ok", "Antigravity: tarefa concluida (22s)"),
        )
        self.assertEqual(
            led_hook.decide_notification(
                {"terminationReason": "ERROR", "error": "boom"},
                elapsed=2.0,
                min_seconds=15.0,
            ),
            ("error", "Antigravity: erro (ERROR)"),
        )
        self.assertIsNone(
            led_hook.decide_notification({"terminationReason": "USER_CANCELED"})
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            state_file = pathlib.Path(tmpdir) / "state.json"
            with mock.patch.object(led_notify, "send_unix_socket", return_value=True) as unix_mock, mock.patch.object(
                led_notify, "send_desktop_notification"
            ):
                # Short turn (< 15s) -> silent
                led_hook.handle_payload(
                    {"hookEventName": "PreInvocation", "conversationId": "c1", "invocationNum": 0},
                    now=100.0,
                    state_path=state_file,
                )
                led_hook.handle_payload(
                    {"hookEventName": "Stop", "conversationId": "c1", "terminationReason": "NO_TOOL_CALL"},
                    now=105.0,
                    state_path=state_file,
                    min_seconds=15.0,
                )
                unix_mock.assert_not_called()

                # Long turn (>= 15s) -> flashes green
                led_hook.handle_payload(
                    {"hookEventName": "PreInvocation", "conversationId": "c2", "invocationNum": 0},
                    now=200.0,
                    state_path=state_file,
                )
                led_hook.handle_payload(
                    {"hookEventName": "Stop", "conversationId": "c2", "terminationReason": "NO_TOOL_CALL"},
                    now=220.0,
                    state_path=state_file,
                    min_seconds=15.0,
                )
                unix_mock.assert_called_once_with("PING green")

        fake_in = io.StringIO(json.dumps({"terminationReason": "NO_TOOL_CALL"}))
        fake_out = io.StringIO()
        with mock.patch.object(led_hook.sys, "stdin", fake_in), mock.patch.object(
            led_hook.sys, "stdout", fake_out
        ), mock.patch.object(led_notify, "send_unix_socket", return_value=True), mock.patch.object(
            led_notify, "send_desktop_notification"
        ):
            rc = led_hook.main()

        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(fake_out.getvalue()), {})


if __name__ == "__main__":
    unittest.main()
