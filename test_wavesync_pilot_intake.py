"""Check the acquisition logger and first-bench intake together."""

from argparse import Namespace
from contextlib import redirect_stderr
import csv
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from hardware.wavesync_log import PACKET_SAMPLES, Packet, write_samples
from wavesync_offline import Frame, load_capture
from wavesync_pilot_intake import inspect_capture, read_raw_bench_capture, score_bench_frames
from wavesync_synth import FRAME_NUMBER_BITS, GUARD_BITS, PREAMBLE, prbs15, word_bits


def write_logger_fixture(path, adc, bit_rate=500, ambient=False, blocked=False):
    packets = (
        Packet(4 if ambient else 0, 4000, 0, start, tuple(adc[start:start + PACKET_SAMPLES]), b"")
        for start in range(0, len(adc), PACKET_SAMPLES)
    )
    args = Namespace(mode="raw", ambient=ambient, blocked=blocked, bit_rate=bit_rate,
                     seconds=len(adc) / 4000,
                     lamp="LED-test", lux=120, distance_cm=10, session="test")
    with path.open("w", newline="", encoding="utf-8") as file, redirect_stderr(StringIO()):
        write_samples(csv.writer(file), packets, args)


def bench_adc(bit_rate, samples=80_000, flip_payload_bit=None, swing=199, led_on_samples=None):
    """Flicker plus 24 frames from one transmitter reset, starting at 1.14 s.

    led_on_samples=(start, stop) also switches the LED on inside the calibration window."""
    state = 0x5A3D
    symbols = []
    for number in range(24):
        payload, state = prbs15(state)
        if number == 5 and flip_payload_bit is not None:
            payload = payload.copy()
            payload[flip_payload_bit] ^= 1
        symbols.extend((np.zeros(GUARD_BITS, dtype=np.uint8), PREAMBLE,
                        word_bits(number, FRAME_NUMBER_BITS), payload))
    signal = np.zeros(samples, dtype=np.uint8)
    optical = np.repeat(np.concatenate(symbols), 4000 // bit_rate)
    signal[4549:4549 + len(optical)] = optical
    if led_on_samples is not None:
        signal[slice(*led_on_samples)] = 1
    time_s = np.arange(signal.size) / 4000
    return np.rint(55 + 26 * np.sin(2 * np.pi * 100 * time_s) + swing * signal).astype(int)


class IntakeTests(unittest.TestCase):
    def test_250_bps_capture_decodes_and_a_flipped_payload_bit_is_counted(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "clean250.csv"
            write_logger_fixture(path, bench_adc(250, 100_000), bit_rate=250)
            report = inspect_capture(path, 25, (0, 0.75))
            self.assertEqual(report["metadata"]["bit_rate_bps"], "250")
            self.assertEqual(report["score"]["correct_frames"], 24)
            self.assertEqual(report["score"]["fer"], 0)
            self.assertTrue(report["calibration_led_off_check"])
            self.assertAlmostEqual(report["led_swing_adc_median"], 199, delta=3)

            path = Path(directory) / "corrupt250.csv"
            write_logger_fixture(path, bench_adc(250, 100_000, flip_payload_bit=40), bit_rate=250)
            score = inspect_capture(path, 25, (0, 0.75))["score"]
            self.assertEqual(score["bit_errors_in_matched_frames"], 1)
            self.assertEqual(score["corrupt_matched_frames"], 1)
            self.assertEqual(score["frames"][5]["status"], "corrupt")

    def test_calibration_check_ignores_flicker_but_catches_led_light_in_the_window(self):
        # Weak swing (40 counts) under 52 counts p-p flicker: the raw window range
        # exceeds half the swing, but after subtracting the fitted tones it does not.
        cases = {
            "weak swing, LED off in window": (dict(swing=40), True),
            "LED on 0.30-0.40 s": (dict(led_on_samples=(1200, 1600)), False),
            "one 2 ms LED pulse at 0.5 s": (dict(led_on_samples=(2000, 2008)), False),
            "weak swing, one 2 ms pulse": (dict(swing=40, led_on_samples=(2000, 2008)), False),
        }
        with TemporaryDirectory() as directory:
            for name, (options, passes) in cases.items():
                with self.subTest(name):
                    path = Path(directory) / f"{len(name)}_{passes}.csv"
                    write_logger_fixture(path, bench_adc(500, **options))
                    report = inspect_capture(path, 20, (0, 0.75))
                    self.assertEqual(report["calibration_led_off_check"], passes)
                    if passes:
                        self.assertEqual(report["score"]["correct_frames"], 24)
                    if "swing" in options and passes:
                        self.assertGreater(report["flicker_peak_to_peak_adc"], 20)

    def test_led_off_capture_reports_flicker_and_no_frames(self):
        time_s = np.arange(40_000) / 4000
        adc = np.rint(55 + 26 * np.sin(2 * np.pi * 120 * time_s)).astype(int)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "ambient.csv"
            write_logger_fixture(path, adc, ambient=True)
            report = inspect_capture(path, 10, (0, 0.75))
        self.assertEqual(report["metadata"]["capture"], "ambient")
        self.assertEqual(report["false_detections"], 0)
        self.assertAlmostEqual(report["strongest_frequency_hz"], 120, delta=0.5)
        self.assertNotIn("score", report)

    def test_blocked_light_capture_reports_no_frames_and_near_zero_correlation(self):
        time_s = np.arange(80_000) / 4000
        blocked = np.rint(55 + 26 * np.sin(2 * np.pi * 100 * time_s)).astype(int)  # Flicker, no LED.
        with TemporaryDirectory() as directory:
            path = Path(directory) / "blocked.csv"
            write_logger_fixture(path, blocked, blocked=True)
            report = inspect_capture(path, 20, (0, 0.75), tx_start_s=1.1)
            self.assertEqual(report["metadata"]["capture"], "blocked")
            self.assertEqual(report["decoded_frames"], 0)
            self.assertLess(abs(report["known_sequence_correlation"]["r"]), 0.1)

            path = Path(directory) / "signal.csv"
            write_logger_fixture(path, bench_adc(500))
            known = inspect_capture(path, 20, (0, 0.75), tx_start_s=1.1)["known_sequence_correlation"]
            self.assertGreater(known["r"], 0.9)
            self.assertAlmostEqual(known["start_s"], 4549 / 4000, delta=0.001)

    def test_decoder_cli_defaults_read_the_logger_columns(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "logger.csv"
            write_logger_fixture(path, bench_adc(500))
            capture = load_capture(path)
        self.assertEqual(capture.adc.size, 80_000)
        self.assertAlmostEqual(capture.sample_hz, 4000)

    def test_original_logger_csv_decodes_the_complete_bench_burst(self):
        state = 0x5A3D
        symbols = []
        for number in range(24):
            payload, state = prbs15(state)
            symbols.extend((np.zeros(GUARD_BITS, dtype=np.uint8), PREAMBLE,
                            word_bits(number, FRAME_NUMBER_BITS), payload))
        signal = np.zeros(80_000, dtype=np.uint8)
        optical = np.repeat(np.concatenate(symbols), 8)
        signal[4549:4549 + len(optical)] = optical
        time_s = np.arange(signal.size) / 4000
        adc = np.rint(55 + 26 * np.sin(2 * np.pi * 100 * time_s) + 199 * signal).astype(int)

        with TemporaryDirectory() as directory:
            path = Path(directory) / "original.csv"
            write_logger_fixture(path, adc)
            report = inspect_capture(path, 20, (0, 0.75))
        self.assertEqual(report["sample_rows"], 80_000)
        self.assertEqual(report["metadata"]["mode"], "raw")
        self.assertEqual(report["score"]["correct_frames"], 24)
        self.assertEqual(report["score"]["matched_ber"], 0)
        self.assertEqual(report["score"]["fer"], 0)
        self.assertEqual(report["score"]["unexpected_frame_numbers"], [])
        self.assertEqual(report["score"]["goodput_bps"], 153.6)

    def test_logger_schema_detects_a_missing_or_shifted_sample(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "short.csv"
            write_logger_fixture(path, np.full(64, 55))
            rows = path.read_text().splitlines()
            shifted = rows[2].split(",")
            shifted[rows[0].split(",").index("time_us")] = "251"
            path.write_text("\n".join([*rows[:2], ",".join(shifted), *rows[3:]]) + "\n")
            with self.assertRaisesRegex(ValueError, "unexpected nominal timestamp"):
                read_raw_bench_capture(path, 64 / 4000)

            path.write_text("\n".join(rows[:10] + rows[11:]) + "\n")
            with self.assertRaisesRegex(ValueError, "sample index gap or reset"):
                read_raw_bench_capture(path, 64 / 4000)

            rows = rows[:10]
            path.write_text("\n".join(rows) + "\n")
            with self.assertRaisesRegex(ValueError, "expected 64 samples"):
                read_raw_bench_capture(path, 64 / 4000)

    def test_number_matching_does_not_choose_the_better_payload(self):
        first, state = prbs15(0x5A3D)
        second, _ = prbs15(state)
        wrong = first.copy()
        wrong[0] ^= 1
        detections = [
            Frame(2.0, 0, first, 0.01),
            Frame(1.0, 0, wrong, 0.02),
            Frame(2.5, 1, second, 0.01),
            Frame(3.0, 25, second, 0.01),
        ]
        score = score_bench_frames(detections, 20)
        self.assertEqual(score["duplicate_frame_numbers"], [0])
        self.assertEqual(score["unexpected_frame_numbers"], [25])
        self.assertEqual(score["missed_frames"], 22)
        self.assertEqual(score["corrupt_matched_frames"], 1)
        self.assertEqual(score["bit_errors_in_matched_frames"], 1)
        self.assertEqual(score["matched_ber"], 1 / 256)
        self.assertEqual(score["fer"], 23 / 24)
        self.assertEqual(score["correct_frames"], 1)
        self.assertIsNone(score_bench_frames([], 20)["matched_ber"])


if __name__ == "__main__":
    unittest.main()
