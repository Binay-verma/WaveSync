"""Check burst alignment labels against synthetic captures with known truth."""

import unittest

import numpy as np

from wavesync_labels import align, transmitted_bits


def synthetic(bit_rate, drift_ppm, start_sample, samples, swing=170.0, seed=1):
    """Flicker, noise and the known burst with a transmitter clock error."""
    rng = np.random.default_rng(seed)
    bits, _ = transmitted_bits()
    samples_per_bit = 4000 / bit_rate * (1 - drift_ppm * 1e-6)
    position = (np.arange(samples) - start_sample) / samples_per_bit
    inside = (position >= 0) & (position < bits.size)
    state = np.zeros(samples, dtype=np.uint8)
    state[inside] = bits[position[inside].astype(int)]
    time_s = np.arange(samples) / 4000
    adc = 55 + 20 * np.sin(2 * np.pi * 100 * time_s + 0.3) + rng.normal(0, 1.5, samples) + swing * state
    return np.rint(adc).astype(int), state


def sharp_flicker(samples, mains_hz=50.15, seed=2):
    """L3-like flicker: dark for part of each half-cycle, fast edges, size and mains
    frequency drifting slowly through the recording."""
    rng = np.random.default_rng(seed)
    time_s = np.arange(samples) / 4000
    drift_hz = mains_hz + 0.01 * np.sin(2 * np.pi * time_s / 30)  # Slow mains wander.
    phase = 2 * np.pi * np.cumsum(drift_hz) / 4000
    shape = np.clip(np.abs(np.sin(phase)) - 0.38, 0, None) / 0.62  # Off for about a quarter.
    size = 85 * (1 + 0.12 * time_s / time_s[-1])  # About 12% brighter by the end.
    return 7 + size * shape + rng.normal(0, 1.5, samples)


class AlignmentTests(unittest.TestCase):
    def check(self, bit_rate, drift_ppm, samples):
        adc, truth = synthetic(bit_rate, drift_ppm, 9137, samples)
        report, columns = align(adc, 4000, bit_rate, (0, 0.75))
        certain = columns["label_uncertain"] == 0
        self.assertEqual(report["payloads_reproduced"], 24)
        self.assertLess(report["residual_rms_samples"], 0.5)
        self.assertAlmostEqual(report["transmitter_clock_error_ppm"], drift_ppm, delta=30)
        # Every certain label equals the true LED state; mistakes only near switches.
        np.testing.assert_array_equal(columns["label_bit"][certain], truth[certain])
        self.assertLessEqual(np.count_nonzero(columns["label_bit"] != truth),
                             report["uncertain_samples_in_burst"])

    def test_500_bps_with_a_slow_transmitter_clock(self):
        self.check(500, -330, 80_000)

    def test_250_bps_with_a_fast_transmitter_clock(self):
        self.check(250, 800, 100_000)

    def test_led_off_recording_does_not_correlate_with_the_burst(self):
        adc, _ = synthetic(500, 0, 9137, 80_000, swing=0)
        report, _ = align(adc, 4000, 500, (0, 0.75))
        self.assertLess(abs(report["coarse_correlation_r"]), 0.1)

    def test_burst_flicker_option_recovers_labels_under_sharp_drifting_flicker(self):
        bits_truth = synthetic(250, -320, 9137, 100_000, swing=45, seed=3)[1]
        adc = np.rint(sharp_flicker(100_000) + 45 * bits_truth).astype(int)
        report, columns = align(adc, 4000, 250, (0, 0.75), flicker="burst")
        certain = columns["label_uncertain"] == 0
        np.testing.assert_array_equal(columns["label_bit"][certain], bits_truth[certain])
        self.assertLess(report["residual_rms_samples"], 0.5)
        self.assertAlmostEqual(report["transmitter_clock_error_ppm"], -320, delta=30)
        self.assertAlmostEqual(report["flicker_fundamental_hz"], 100.3, delta=0.1)

    def test_burst_flicker_option_does_not_create_a_burst_without_led_light(self):
        adc = np.rint(sharp_flicker(100_000)).astype(int)
        report, _ = align(adc, 4000, 250, (0, 0.75), flicker="burst")
        self.assertLess(abs(report["coarse_correlation_r"]), 0.1)

    def test_constrained_alignment_recovers_labels_with_the_start_report(self):
        # Burst at sample 9137 (2.284 s); the transmitter reports its start 15 ms earlier.
        adc, truth = synthetic(250, -320, 9137, 100_000, swing=45, seed=3)
        report, columns = align(adc, 4000, 250, (0, 0.75), tx_start_s=9137 / 4000 - 0.015)
        self.assertTrue(report["constrained"])
        certain = columns["label_uncertain"] == 0
        np.testing.assert_array_equal(columns["label_bit"][certain], truth[certain])
        self.assertAlmostEqual(report["transmitter_clock_error_ppm"], -320, delta=30)

    def test_constrained_alignment_does_not_create_a_burst_without_led_light(self):
        adc = np.rint(sharp_flicker(100_000)).astype(int)
        report, _ = align(adc, 4000, 250, (0, 0.75), tx_start_s=2.27)
        self.assertLess(abs(report["coarse_correlation_r"]), 0.1)


if __name__ == "__main__":
    unittest.main()
