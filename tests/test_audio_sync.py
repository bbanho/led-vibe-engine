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
from urllib.request import Request, urlopen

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

    def test_jazz_hue_stays_scalar_and_alternates_with_bass(self):
        app = audio_sync.AudioReactive()
        clock = FakeClock()
        app.vibe._clock = clock
        app.jazz._clock = clock
        app.avg_bass = 1.0

        app.process_audio(self.bass_block())
        self.assertEqual(app.target_hue, HUE_PURPLE)
        self.assertIsInstance(app.target_hue, float)

        clock.advance(0.3)
        app.process_audio(self.bass_block())
        self.assertEqual(app.target_hue, HUE_GOLD)

        app.led = RecordingLED(app)
        asyncio.run(app.led_control_loop())
        self.assertEqual(len(app.led.colors), 1)
        self.assertTrue(all(isinstance(c, int) and 0 <= c <= 255 for c in app.led.colors[0]))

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
            with urlopen(req, timeout=3) as response:
                return response.status, json.loads(response.read())

        try:
            status, body = request("/status")
            self.assertEqual(status, 200)
            self.assertEqual(body["mode"], "JAZZ")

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


if __name__ == "__main__":
    unittest.main()
