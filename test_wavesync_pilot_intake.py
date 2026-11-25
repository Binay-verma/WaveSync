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
from wavesync_offline import Frame
from wavesync_pilot_intake import inspect_capture, read_raw_bench_capture, score_bench_frames
from wavesync_synth import FRAME_NUMBER_BITS, GUARD_BITS, PREAMBLE, prbs15, word_bits


def write_logger_fixture(path, adc):
    packets = (
        Packet(0, 4000, 0, start, tuple(adc[start:start + PACKET_SAMPLES]), b"")
        for start in range(0, len(adc), PACKET_SAMPLES)
    )
    args = Namespace(mode="raw", ambient=False, bit_rate=500, seconds=len(adc) / 4000,
                     lamp="LED-test", lux=120, distance_cm=10, session="test")
    with path.open("w", newline="", encoding="utf-8") as file, redirect_stderr(StringIO()):
        write_samples(csv.writer(file), packets, args)


class IntakeTests(unittest.TestCase):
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
