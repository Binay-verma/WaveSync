"""Phase 3 receivers on synthetic recordings in the pilot's format (no real data needed)."""

import unittest

import numpy as np

from wavesync_classical import FRAME_COUNT, FRAME_TOTAL, PAYLOAD_OFFSET, level_a, level_b, score_a, score_b
from wavesync_labels import transmitted_bits

SAMPLE_HZ = 4000


def recording(bit_rate=500, swing=150.0, flicker=None, start=9137, samples=80_000, seed=0):
    """A burst with a -321 ppm clock, Gaussian noise and an optional flicker trace."""
    rng = np.random.default_rng(seed)
    bits, _ = transmitted_bits()
    period = SAMPLE_HZ / bit_rate * (1 + 321e-6)
    position = (np.arange(samples) - start) / period
    inside = (position >= 0) & (position < bits.size)
    led = np.zeros(samples)
    led[inside] = bits[position[inside].astype(int)]
    background = 40 + (flicker if flicker is not None else 0)
    adc = np.rint(background + swing * led + rng.normal(0, 1.5, samples)).astype(int)
    return adc, start, period


def truth():
    bits, _ = transmitted_bits()
    return bits.reshape(FRAME_COUNT, FRAME_TOTAL)[:, PAYLOAD_OFFSET:].astype(bool)


def growing_sharp_flicker(samples, mains_hz=50.1):
    """L3-like flicker (strong 100, 200 and 300 Hz parts) whose size doubles after calibration.

    Known limit, measured while writing this test: a pure square wave doubled to about twice
    the LED swing (edges beyond the 10 modelled harmonics) leaves the through-burst receiver
    at 20/24 frames (idle two-tone 0/24).
    """
    t = np.arange(samples) / SAMPLE_HZ
    f = 2 * mains_hz
    wave = 20 * np.sin(2 * np.pi * f * t) + 12 * np.sin(4 * np.pi * f * t + 1) + 10 * np.sin(6 * np.pi * f * t + 2)
    return wave * np.where(t < 1.0, 1.0, 2.0)


class CleanLinkTests(unittest.TestCase):
    def test_every_receiver_decodes_a_clean_link_at_both_levels(self):
        for rate in (500, 250):
            adc, start, period = recording(rate, samples=80_000 if rate == 500 else 100_000)
            for name, decisions in level_a(adc, start, period).items():
                score = score_a(decisions, truth(), adc.size / SAMPLE_HZ)
                self.assertEqual(score["correct_frames"], 24, (rate, name))
            for name, frames in level_b(adc, rate).items():
                score = score_b(frames, adc.size / SAMPLE_HZ)
                self.assertEqual(score["correct_frames"], 24, (rate, name))
                self.assertEqual(score["bit_errors"], 0)


class CorruptionTests(unittest.TestCase):
    def test_corrupted_samples_produce_errors(self):
        adc, start, period = recording()
        corrupted = adc.copy()
        # Hold one payload bit of frame 5 at the opposite level.
        bit = 5 * FRAME_TOTAL + PAYLOAD_OFFSET + 10
        low, high = int(start + bit * period), int(start + (bit + 1) * period)
        value = transmitted_bits()[0][bit]
        corrupted[low:high] = 40 + (0 if value else 150)
        score = score_a(level_a(corrupted, start, period)["idle two-tone"], truth(), adc.size / SAMPLE_HZ)
        self.assertEqual(score["bit_errors"], 1)
        self.assertEqual(score["correct_frames"], 23)


class StrongerReceiverTests(unittest.TestCase):
    def test_through_burst_model_handles_flicker_that_changes_after_calibration(self):
        flicker = growing_sharp_flicker(80_000)
        adc, start, period = recording(swing=45, flicker=flicker)
        decisions = level_a(adc, start, period)
        idle = score_a(decisions["idle two-tone"], truth(), adc.size / SAMPLE_HZ)
        burst = score_a(decisions["through-burst harmonic"], truth(), adc.size / SAMPLE_HZ)
        self.assertLess(idle["correct_frames"], 24)
        self.assertEqual(burst["correct_frames"], 24)


if __name__ == "__main__":
    unittest.main()
