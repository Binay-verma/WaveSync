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


if __name__ == "__main__":
    unittest.main()
