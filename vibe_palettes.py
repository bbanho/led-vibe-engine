#!/usr/bin/env python3
"""Pure color/vibe logic for the LED engine.

No audio, Bluetooth or network dependencies here: this module is safe to
import in tests and from the REST API handler.
"""

from __future__ import annotations

import time

# HSV hues: gold ~= 0.13, purple ~= 0.75.
HUE_GOLD = 0.13
HUE_PURPLE = 0.75

# Flat hue triads (low/mid/high harmonic energy). Keeping these flat is what
# makes target_hue a float instead of a list -- see commit d11b791.
PALETTES = {
    "OCEAN": (0.55, 0.60, 0.65),
    "GOLD": (0.00, 0.05, HUE_GOLD),
    "PURPLE": (HUE_PURPLE, 0.80, 0.90),
    "FOREST": (0.25, 0.35, 0.40),
    "TROPICAL": (0.10, 0.60, 0.80),
}
PALETTE_ORDER = ("OCEAN", "GOLD", "PURPLE", "FOREST", "TROPICAL")

# Modes with a fixed triad; AUTO_VIBES use the rotating palettes above.
FIXED_PALETTES = {
    "WARM_COLD": (0.00, 0.12, 0.66),
    "VAPORWAVE": (0.85, 0.75, 0.50),
    "ROCK": (0.60, 0.15, 0.00),
    "TECHNO": (0.50, 0.33, 0.85),
    "LOFI": (0.75, 0.10, 0.08),
}
AUTO_VIBES = ("CHILL", "PARTY", "RAGE", "DYNAMIC")

JAZZ_COLORS = {"gold": HUE_GOLD, "purple": HUE_PURPLE}
JAZZ_SEQUENCE = ("gold", "purple")

MODES = (
    "AMBIENT", "STATIC", "DYNAMIC", "WARM_COLD", "VAPORWAVE", "WAR_ZONE", "ROCK",
    "JAZZ", "TECHNO", "LOFI", "KCD2", "GTA4",
)


def hue_from_triad(triad, intensity):
    """Map harmonic intensity (0..1) to one hue of a flat hue triad."""
    if intensity < 1 / 3:
        return triad[0]
    if intensity < 2 / 3:
        return triad[1]
    return triad[2]


class PaletteCycler:
    """Rotate palettes after a long quiet stretch, like the pre-vibe engine."""

    def __init__(self, interval=60.0, clock=time.monotonic):
        self.interval = interval
        self.index = 0
        self.last_switch = clock()
        self._clock = clock

    @property
    def name(self):
        return PALETTE_ORDER[self.index]

    @property
    def hues(self):
        return PALETTES[self.name]

    def update(self, energy_ratio, now=None):
        """Advance the palette when audio stays quiet for `interval` seconds."""
        now = self._clock() if now is None else now
        if energy_ratio < 0.3 and now - self.last_switch >= self.interval:
            self.index = (self.index + 1) % len(PALETTE_ORDER)
            self.last_switch = now
            return True
        return False

    def hue_for(self, intensity):
        return hue_from_triad(self.hues, intensity)


class JazzAlternator:
    """Alternate gold/purple on bass onsets coming from the audio output."""

    def __init__(self, min_gap=0.25, clock=time.monotonic):
        self.min_gap = min_gap
        self.index = 0
        self.last_toggle = float("-inf")
        self._clock = clock

    @property
    def color(self):
        return JAZZ_SEQUENCE[self.index]

    @property
    def hue(self):
        return JAZZ_COLORS[self.color]

    def on_onset(self, now=None):
        now = self._clock() if now is None else now
        if now - self.last_toggle < self.min_gap:
            return self.hue
        self.index = (self.index + 1) % len(JAZZ_SEQUENCE)
        self.last_toggle = now
        return self.hue

    def set_color(self, color):
        color = str(color).strip().lower()
        if color not in JAZZ_COLORS:
            return False
        self.index = JAZZ_SEQUENCE.index(color)
        return True


class VibeEngine:
    """Detect vibe from bass-onset density, with onsets that actually expire."""

    def __init__(self, clock=time.time):
        self.onsets = []
        self.current_vibe = "AMBIENT"
        self.last_switch = 0.0
        self.last_onset = False
        self._clock = clock

    def analyze(self, energy_ratio):
        now = self._clock()
        self.onsets = [t for t in self.onsets if now - t < 5.0]
        self.last_onset = False
        if energy_ratio > 1.5 and (not self.onsets or now - self.onsets[-1] > 0.1):
            self.onsets.append(now)
            self.last_onset = True

        density = len(self.onsets) / 5.0
        if now - self.last_switch > 10.0:
            if density > 4.0:
                self.current_vibe = "RAGE"
            elif density > 1.0:
                self.current_vibe = "PARTY"
            else:
                self.current_vibe = "JAZZ"
            self.last_switch = now
        return self.current_vibe
