#!/usr/bin/env python3
import asyncio
import json
import numpy as np
import sounddevice as sd
import colorsys
import math
import time
import random
import os
import re
import signal
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from bleak import BleakScanner, BleakClient

from vibe_palettes import (
    AUTO_VIBES,
    FIXED_PALETTES,
    JAZZ_COLORS,
    MODES,
    VibeEngine,
    JazzAlternator,
    PaletteCycler,
    hue_from_triad,
)

# --- Configurações ---
DEVICE_ADDRESS = "C5:50:EB:E3:E5:D0"
SOCKET_PATH = "/tmp/silverblue_led.sock"
SAMPLE_RATE = 44100
BLOCK_SIZE = 2048

REST_HOST = os.environ.get("LED_VIBE_API_HOST", "127.0.0.1")
try:
    REST_PORT = int(os.environ.get("LED_VIBE_API_PORT", "8080"))
except ValueError:
    REST_PORT = 8080

# Configuração de Brilho e Cor
MIN_BRIGHTNESS = 0.2
MAX_AUDIO_BRIGHTNESS = 0.7
PING_BRIGHTNESS = 1.0
SILENCE_THRESHOLD = 0.01
READING_HUE = 0.13
READING_SAT = 0.8


class LEDBLE:
    def __init__(self, device):
        self.device = device
        self.client = BleakClient(device)

    async def connect(self):
        if not self.client.is_connected:
            await self.client.connect()

    async def disconnect(self):
        try:
            if self.client and self.client.is_connected:
                await self.client.disconnect()
        except Exception:
            pass

    async def set_rgb(self, rgb):
        try:
            if not self.client.is_connected:
                await self.connect()
            packet = [0x56, rgb[0], rgb[1], rgb[2], 0x00, 0xF0, 0xAA]
            await self.client.write_gatt_char(
                "0000ffe9-0000-1000-8000-00805f9b34fb",
                bytearray(packet),
                response=False,
            )
        except Exception:
            # The main loop reconnects on the next pass; a GATT write failure
            # must not kill the ping/audio loops.
            pass


class VibeAPIHandler(BaseHTTPRequestHandler):
    """Minimal JSON API. The Unix socket client keeps working as before."""

    app = None

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _data(self):
        params = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = 0
        if length < 0 or length > 4096:
            return None
        if length:
            try:
                params.update(json.loads(self.rfile.read(length)))
            except (json.JSONDecodeError, TypeError):
                return None
        return params

    def do_GET(self):
        path = urlparse(self.path).path.rstrip("/") or "/status"
        if path in ("/", "/status", "/api/v1/status"):
            self._send(200, self.app.status())
        elif path in ("/modes", "/api/v1/modes"):
            self._send(200, {"modes": list(MODES), "jazz_colors": list(JAZZ_COLORS)})
        else:
            self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path.rstrip("/")
        data = self._data()
        if data is None:
            self._send(400, {"ok": False, "error": "invalid JSON"})
            return

        if path in ("/mode", "/api/v1/mode"):
            mode = data.get("mode")
            ok = self.app.set_mode(mode)
            self._send(200 if ok else 400, {"ok": ok, "mode": mode})
        elif path in ("/color", "/api/v1/color"):
            color = data.get("color")
            ok = self.app.set_jazz_color(color)
            self._send(200 if ok else 400, {"ok": ok, "color": color})
        elif path in ("/ping", "/api/v1/ping"):
            color = data.get("color", "green")
            ok = self.app.request_ping(color)
            self._send(202 if ok else 503, {"ok": ok, "color": color})
        elif path in ("/set", "/api/v1/set"):
            ok = self.app.set_reading(data.get("h"), data.get("s"), data.get("b"))
            self._send(200 if ok else 400, {"ok": ok})
        else:
            self._send(404, {"ok": False, "error": "not found"})

    do_PUT = do_POST


class AudioReactive:
    def __init__(self):
        self.led = None
        self.running = True
        self.vibe = VibeEngine()
        self.palette = PaletteCycler()
        self.jazz = JazzAlternator()
        self.ping_lock = asyncio.Lock()
        self.static_mode = False
        self.override_mode = False
        self.audio_device = None
        self.loop = None
        self.rest_server = None

        self.target_brightness = MIN_BRIGHTNESS
        self.target_hue = READING_HUE
        self.target_sat = READING_SAT
        self.current_brightness = MIN_BRIGHTNESS
        self.current_hue = READING_HUE
        self.current_sat = READING_SAT

        self.avg_bass = 10.0
        self.weather_accumulator = 0.0
        self.jazz_color_override = False

    # --- REST API state helpers ------------------------------------------------

    def status(self):
        return {
            "mode": self.vibe.current_vibe,
            "static": self.static_mode,
            "jazz_color": self.jazz.color,
            "palette": self.palette.name,
            "brightness": round(float(self.current_brightness), 3),
            "hue": round(float(self.current_hue), 3),
            "saturation": round(float(self.current_sat), 3),
            "led_connected": bool(self.led and self.led.client.is_connected),
            "audio_device": self.audio_device,
        }

    def set_mode(self, mode):
        mode = str(mode or "").strip().upper()
        if mode == "STATIC":
            self.static_mode = True
        elif mode in MODES:
            self.static_mode = False
            self.jazz_color_override = False
            self.vibe.current_vibe = mode
        else:
            return False
        return True

    def set_jazz_color(self, color):
        if not self.jazz.set_color(color):
            return False
        self.vibe.current_vibe = "JAZZ"
        self.static_mode = False
        self.jazz_color_override = True
        self.target_hue = self.current_hue = self.jazz.hue
        return True

    def set_reading(self, h, s, b):
        global READING_HUE, READING_SAT, MIN_BRIGHTNESS
        try:
            h, s, b = float(h), float(s), float(b)
        except (TypeError, ValueError):
            return False
        if not all(0.0 <= value <= 1.0 for value in (h, s, b)):
            return False
        READING_HUE, READING_SAT, MIN_BRIGHTNESS = h, s, b
        return True

    def request_ping(self, color):
        if not self.loop or not self.loop.is_running():
            return False
        try:
            self.loop.call_soon_threadsafe(
                lambda: asyncio.create_task(self.handle_ping(str(color)))
            )
        except RuntimeError:
            return False
        return True

    # --- Audio analysis --------------------------------------------------------

    @staticmethod
    def harmonic_position(fft_data, freqs):
        mask = (freqs > 250) & (freqs < 4000)
        if not np.any(mask):
            return 0.5
        mid_fft = fft_data[mask]
        centroid = np.sum(freqs[mask] * mid_fft) / (np.sum(mid_fft) + 1e-6)
        return float(
            np.clip(
                (np.log10(max(centroid, 250)) - np.log10(250))
                / (np.log10(4000) - np.log10(250)),
                0,
                1,
            )
        )

    def process_audio(self, indata):
        if self.override_mode or self.static_mode or self.vibe.current_vibe == "AMBIENT":
            return

        fft_data = np.abs(np.fft.rfft(indata[:, 0]))
        freqs = np.fft.rfftfreq(len(indata), 1 / SAMPLE_RATE)
        e_bass = np.sum(fft_data[(freqs > 40) & (freqs < 150)])
        rms = np.sqrt(np.mean(indata**2))

        if rms < SILENCE_THRESHOLD:
            self.target_brightness = MIN_BRIGHTNESS
            self.target_hue = (
                self.jazz.hue
                if (self.vibe.current_vibe == "JAZZ" and self.jazz_color_override)
                else READING_HUE
            )
            self.target_sat = READING_SAT
            return

        self.avg_bass = (self.avg_bass * 0.99) + (e_bass * 0.01)
        bass_ratio = e_bass / max(self.avg_bass, 0.1)

        mode = self.vibe.current_vibe
        if mode in ("CHILL", "PARTY", "RAGE"):
            mode = self.vibe.analyze(bass_ratio)

        if mode == "KCD2":
            e_rain = np.sum(fft_data[(freqs > 2000) & (freqs < 8000)])
            detected_wet = e_rain > (self.avg_bass * 1.5) and e_rain > 0.5
            if detected_wet:
                self.weather_accumulator = min(1.0, self.weather_accumulator + 0.05)
            else:
                self.weather_accumulator = max(0.0, self.weather_accumulator - 0.02)
            is_wet = self.weather_accumulator > 0.5
            e_steel = np.sum(fft_data[freqs > 4000])
            e_hooves = np.sum(fft_data[(freqs >= 60) & (freqs < 200)])
            e_thunder = np.sum(fft_data[freqs < 60])
            if e_steel > (self.avg_bass * 6.0) and e_steel > 0.6:
                self.target_hue, self.target_sat, self.target_brightness = 0.6, 0.1, 1.0
                return
            elif e_hooves > (self.avg_bass * 1.5):
                self.target_hue, self.target_sat, self.target_brightness = (
                    0.05,
                    0.8,
                    MIN_BRIGHTNESS + 0.3,
                )
                return
            else:
                self.target_hue, self.target_sat = (
                    (0.55, 0.3) if is_wet else (0.08, 0.9)
                )
                thunder_mod = (
                    (np.sin(time.time() * 15) * 0.1)
                    if e_thunder > (self.avg_bass * 2.0)
                    else 0
                )
                self.target_brightness = np.clip(
                    MIN_BRIGHTNESS
                    + thunder_mod
                    + (random.uniform(-0.03, 0.03) if is_wet else 0),
                    0,
                    1.0,
                )
            return

        SCAPES = {
            "WAR_ZONE": {
                "ambient": (0.33, 1.0),
                "events": [
                    (2000, 20000, 3.0, 0.0, 0.0, 1.0),
                    (0, 200, 3.0, 0.03, 1.0, 0.8),
                ],
            }
        }
        if mode in SCAPES:
            s = SCAPES[mode]
            self.target_hue, self.target_sat = s["ambient"]
            self.target_brightness = MIN_BRIGHTNESS + (bass_ratio * 0.2)
            for fmin, fmax, thr, h, sat, bri in s["events"]:
                e_val = np.sum(fft_data[(freqs > fmin) & (freqs < fmax)])
                if e_val > (self.avg_bass * thr):
                    self.target_hue, self.target_sat, self.target_brightness = (
                        h,
                        sat,
                        bri,
                    )
                    break
            return

        self.target_brightness = MIN_BRIGHTNESS + (
            np.clip((bass_ratio - 0.5) / 2.0, 0, 1)
            * (MAX_AUDIO_BRIGHTNESS - MIN_BRIGHTNESS)
        )
        if mode == "JAZZ":
            if self.jazz_color_override:
                self.target_hue = self.jazz.hue
            else:
                jazz_triad = (0.08, 0.10, 0.05)
                idx = int(np.clip(bass_ratio * 0.5 * 2.99, 0, 2))
                self.target_hue = jazz_triad[idx % len(jazz_triad)]
            self.target_sat = 1.0
        elif mode in FIXED_PALETTES:
            triad = FIXED_PALETTES[mode]
            idx = (
                int(np.clip(bass_ratio, 0, 2))
                if mode == "WARM_COLD"
                else int(np.clip(bass_ratio * 0.5 * 2.99, 0, 2))
            )
            self.target_hue = triad[idx % len(triad)]
            self.target_sat = 0.5 if mode == "LOFI" else 1.0
        else:
            # Continuous spectral hue mapping (master df38ecd behavior):
            # maps 250Hz..4000Hz log centroid smoothly across the full color wheel.
            self.target_hue = self.harmonic_position(fft_data, freqs)
            self.target_sat = 1.0

    def audio_callback(self, indata, frames, time_info, status):
        try:
            self.process_audio(indata)
        except Exception as exc:
            print(f"⚠️ Audio callback: {exc}")

    # --- LED output ------------------------------------------------------------

    async def led_control_loop(self):
        while self.running:
            if self.override_mode:
                await asyncio.sleep(0.05)
                continue
            if self.led:
                if self.static_mode:
                    self.target_brightness, self.target_hue, self.target_sat = (
                        MIN_BRIGHTNESS,
                        READING_HUE,
                        READING_SAT,
                    )
                elif self.vibe.current_vibe == "AMBIENT":
                    t = time.monotonic()
                    shimmer = 0.04 * math.sin(t * 0.9) + 0.015 * math.sin(t * 2.3)
                    hue_drift = 0.012 * math.sin(t * 0.45)
                    self.target_brightness = float(
                        np.clip(MIN_BRIGHTNESS + 0.06 + shimmer, 0.12, 0.40)
                    )
                    self.target_hue = (READING_HUE + hue_drift) % 1.0
                    self.target_sat = READING_SAT
                if self.current_brightness <= (
                    MIN_BRIGHTNESS + 0.01
                ) and self.target_brightness > (MIN_BRIGHTNESS + 0.05):
                    self.current_hue = self.target_hue
                self.current_brightness = (self.current_brightness * 0.8) + (
                    self.target_brightness * 0.2
                )
                diff = self.target_hue - self.current_hue
                if diff > 0.5:
                    diff -= 1.0
                elif diff < -0.5:
                    diff += 1.0
                speed = (
                    0.05
                    if self.vibe.current_vibe
                    in ["WAR_ZONE", "KCD2", "ROCK", "PARTY", "RAGE", "DYNAMIC"]
                    else 0.02
                )
                self.current_hue = (self.current_hue + (diff * speed)) % 1.0
                self.current_sat = (self.current_sat * 0.8) + (self.target_sat * 0.2)
                r, g, b = colorsys.hsv_to_rgb(
                    self.current_hue, self.current_sat, self.current_brightness
                )
                await self.led.set_rgb((int(r * 255), int(g * 255), int(b * 255)))
            await asyncio.sleep(0.05)

    async def handle_ping(self, color_name):
        async with self.ping_lock:
            self.override_mode = True
            COLORS = {
                "green": (0, 255, 0),
                "red": (255, 0, 0),
                "blue": (0, 0, 255),
                "cyan": (0, 255, 255),
                "magenta": (255, 0, 255),
                "yellow": (255, 200, 0),
                "white": (255, 255, 255),
                "wine": (100, 0, 20),
                "gold": (255, 180, 0),
                "purple": (150, 0, 255),
            }
            rgb = COLORS.get(str(color_name).lower(), (0, 255, 0))
            white = (255, 255, 255)
            if self.led:
                # Original custom ping: two fast white flashes, then a long
                # pause before the colour fade — the "blinking" you remembered.
                for _ in range(2):
                    await self.led.set_rgb([int(x * PING_BRIGHTNESS) for x in white])
                    await asyncio.sleep(0.04)
                    await self.led.set_rgb((0, 0, 0))
                    await asyncio.sleep(0.06)
                    await self.led.set_rgb([int(x * PING_BRIGHTNESS) for x in white])
                    await asyncio.sleep(0.04)
                    await self.led.set_rgb((0, 0, 0))
                    await asyncio.sleep(0.25)
                # Hold (2.1s)
                for i in range(0, 101, 20):
                    factor = (i / 100.0) * PING_BRIGHTNESS
                    r, g, b = int(rgb[0] * factor), int(rgb[1] * factor), int(rgb[2] * factor)
                    await self.led.set_rgb((r, g, b))
                    await asyncio.sleep(0.03)
                await asyncio.sleep(2.1)
                # Fade out (0.5s)
                for i in range(100, -1, -10):
                    factor = (i / 100.0) * PING_BRIGHTNESS
                    r, g, b = int(rgb[0] * factor), int(rgb[1] * factor), int(rgb[2] * factor)
                    await self.led.set_rgb((r, g, b))
                    await asyncio.sleep(0.05)
            self.override_mode = False

    # --- Local control channels ------------------------------------------------

    async def server_loop(self):
        if os.path.exists(SOCKET_PATH):
            os.remove(SOCKET_PATH)
        server = await asyncio.start_unix_server(self.handle_client, SOCKET_PATH)
        async with server:
            await server.serve_forever()

    async def handle_client(self, reader, writer):
        data = await reader.read(100)
        parts = data.decode().strip().split()
        if not parts:
            writer.close()
            return
        command = parts[0].upper()
        if command == "PING":
            self.request_ping(parts[1] if len(parts) > 1 else "green")
        elif command == "MODE":
            self.set_mode(parts[1] if len(parts) > 1 else "JAZZ")
        elif command == "COLOR":
            self.set_jazz_color(parts[1] if len(parts) > 1 else "gold")
        elif command == "SET" and len(parts) >= 4:
            self.set_reading(parts[1], parts[2], parts[3])
        writer.close()

    def start_rest_api(self):
        VibeAPIHandler.app = self
        self.rest_server = ThreadingHTTPServer((REST_HOST, REST_PORT), VibeAPIHandler)
        threading.Thread(
            target=self.rest_server.serve_forever,
            name="vibe-rest-api",
            daemon=True,
        ).start()
        print(f"🌐 REST API: http://{REST_HOST}:{REST_PORT}/api/v1/status")

    # --- Main loop -------------------------------------------------------------

    @staticmethod
    def _default_sink_hints():
        hints = []
        try:
            proc = subprocess.run(
                ["wpctl", "inspect", "@DEFAULT_AUDIO_SINK@"],
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if proc.returncode == 0:
                for key in ("node.description", "node.nick"):
                    match = re.search(rf'{key}\s*=\s*"([^"]+)"', proc.stdout)
                    if match:
                        hints.append(match.group(1).lower())
        except Exception:
            pass
        return hints

    @staticmethod
    def pick_audio_input():
        devices = sd.query_devices()
        sink_hints = AudioReactive._default_sink_hints()

        # 1. Exact PipeWire/JACK monitor of the active default output sink
        for hint in sink_hints:
            for index, device in enumerate(devices):
                name = device["name"].lower()
                if (
                    device.get("max_input_channels", 0) > 0
                    and device.get("max_output_channels", 0) > 0
                    and hint in name
                ):
                    return index, device

        # 2. Explicit hardware monitor or Easy Effects sink
        names = (
            lambda d: "monitor" in d["name"].lower()
            and "easyeffects" not in d["name"].lower(),
            lambda d: "easy effects sink" in d["name"].lower(),
            lambda d: "easyeffects_sink" in d["name"].lower(),
            lambda d: "easy effects source" in d["name"].lower(),
            lambda d: "easy effects" in d["name"].lower(),
        )
        for wanted in names:
            for index, device in enumerate(devices):
                if device.get("max_input_channels", 0) > 0 and wanted(device):
                    return index, device

        # 3. Any duplex PipeWire/JACK output monitor (e.g. HDMI/analog sink)
        hostapis = []
        try:
            hostapis = sd.query_hostapis()
        except Exception:
            pass
        for index, device in enumerate(devices):
            host_idx = device.get("hostapi")
            host_name = (
                hostapis[host_idx]["name"].lower()
                if isinstance(host_idx, int) and 0 <= host_idx < len(hostapis)
                else ""
            )
            if (
                "jack" in host_name
                and device.get("max_input_channels", 0) > 0
                and device.get("max_output_channels", 0) > 0
            ):
                return index, device

        index = sd.default.device[0]
        return index, sd.query_devices(index, "input")

    async def main(self):
        global SAMPLE_RATE
        self.loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            self.loop.add_signal_handler(sig, lambda: asyncio.create_task(self.shutdown()))

        asyncio.create_task(self.server_loop())
        self.start_rest_api()

        in_progress_streak = 0
        while self.running:
            try:
                device = await BleakScanner.find_device_by_address(
                    DEVICE_ADDRESS, timeout=5.0
                )
                if device:
                    self.led = LEDBLE(device)
                    await self.led.connect()
                    in_progress_streak = 0
                    target_id, dev_info = self.pick_audio_input()
                    SAMPLE_RATE = int(dev_info.get("default_samplerate", SAMPLE_RATE))
                    self.audio_device = dev_info["name"]
                    print(f"✅ Audio: {self.audio_device} @ {SAMPLE_RATE}Hz")
                    with sd.InputStream(
                        callback=self.audio_callback,
                        device=target_id,
                        channels=1,
                        blocksize=BLOCK_SIZE,
                        samplerate=SAMPLE_RATE,
                    ):
                        await self.led_control_loop()
            except Exception as exc:
                msg = str(exc) or repr(exc)
                print(f"⚠️ Vibe loop: {msg}; reconectando...")
                if self.led:
                    await self.led.disconnect()
                    self.led = None
                if "InProgress" in msg:
                    in_progress_streak += 1
                    if in_progress_streak >= 3:
                        print("🔄 BlueZ travado em InProgress — reiniciando adaptador Bluetooth...")
                        try:
                            subprocess.run(
                                ["bluetoothctl", "power", "off"],
                                capture_output=True,
                                timeout=5,
                                check=False,
                            )
                            await asyncio.sleep(1)
                            subprocess.run(
                                ["bluetoothctl", "power", "on"],
                                capture_output=True,
                                timeout=5,
                                check=False,
                            )
                        except Exception:
                            pass
                        in_progress_streak = 0
                elif "TimeoutError" in msg:
                    try:
                        subprocess.run(
                            ["bluetoothctl", "disconnect", DEVICE_ADDRESS],
                            capture_output=True,
                            timeout=3,
                            check=False,
                        )
                    except Exception:
                        pass
            await asyncio.sleep(5)

    async def shutdown(self):
        self.running = False
        if self.led:
            try:
                await self.led.set_rgb((0, 0, 0))
            except Exception:
                pass
            await self.led.disconnect()
            self.led = None
        if os.path.exists(SOCKET_PATH):
            os.remove(SOCKET_PATH)
        if self.rest_server:
            self.rest_server.shutdown()
            self.rest_server.server_close()


if __name__ == "__main__":
    asyncio.run(AudioReactive().main())
