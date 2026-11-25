import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from vibe_palettes import (  # noqa: E402
    HUE_GOLD,
    HUE_PURPLE,
    JazzAlternator,
    PaletteCycler,
    VibeEngine,
    hue_from_triad,
)


class Clock:
    def __init__(self, start=0.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class VibePaletteTests(unittest.TestCase):
    def test_hue_from_triad_returns_a_float_not_a_list(self):
        self.assertIsInstance(hue_from_triad((0.1, 0.5, 0.9), 0.1), float)
        self.assertEqual(hue_from_triad((0.1, 0.5, 0.9), 0.1), 0.1)
        self.assertEqual(hue_from_triad((0.1, 0.5, 0.9), 0.5), 0.5)
        self.assertEqual(hue_from_triad((0.1, 0.5, 0.9), 0.9), 0.9)

    def test_palette_rotates_only_after_a_long_quiet_stretch(self):
        clock = Clock()
        cycler = PaletteCycler(interval=60.0, clock=clock)
        start = cycler.name

        cycler.update(0.1, now=clock.now + 10)
        self.assertEqual(cycler.name, start)

        clock.advance(61)
        self.assertTrue(cycler.update(0.1))
        self.assertNotEqual(cycler.name, start)

    def test_jazz_alternates_gold_and_purple_on_onsets(self):
        clock = Clock()
        jazz = JazzAlternator(clock=clock)
        self.assertEqual(jazz.color, "gold")

        self.assertEqual(jazz.on_onset(), HUE_PURPLE)
        self.assertEqual(jazz.color, "purple")

        clock.advance(0.3)
        self.assertEqual(jazz.on_onset(), HUE_GOLD)
        self.assertEqual(jazz.color, "gold")

    def test_jazz_onsets_closer_than_min_gap_do_not_toggle(self):
        clock = Clock()
        jazz = JazzAlternator(min_gap=0.25, clock=clock)
        jazz.on_onset()
        self.assertEqual(jazz.color, "purple")

        clock.advance(0.05)
        self.assertEqual(jazz.on_onset(), HUE_PURPLE)
        self.assertEqual(jazz.color, "purple")

    def test_vibe_engine_drops_stale_onsets(self):
        clock = Clock()
        engine = VibeEngine(clock=clock)

        engine.analyze(2.0)
        self.assertTrue(engine.last_onset)
        self.assertEqual(len(engine.onsets), 1)

        clock.advance(6.0)
        engine.analyze(0.1)
        self.assertEqual(len(engine.onsets), 0)
        self.assertFalse(engine.last_onset)


if __name__ == "__main__":
    unittest.main()
