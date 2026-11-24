"""Focused checks for truth generation and offline scoring."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from wavesync_offline import Frame
from wavesync_offline_experiment import Truth, score, simulate
from wavesync_synth import PAYLOAD_BITS


class OfflineExperimentTests(unittest.TestCase):
    def test_score_counts_corruption_miss_duplicate_and_false(self):
        payload = np.zeros(PAYLOAD_BITS, dtype=bool)
        corrupted = payload.copy()
        corrupted[0] = True
        truth = [
            Truth(1.0, 65535, payload),
            Truth(1.4, 0, payload),
            Truth(1.8, 1, payload),
        ]
        detections = [
            Frame(1.0006, 65535, payload, 0.0),  # Duplicate, farther from the true start.
            Frame(1.0002, 65535, corrupted, 0.2),
            Frame(1.4002, 0, payload, 0.1),
            Frame(1.8, 42, payload, 0.1),  # Wrong frame number, despite correct timing.
            Frame(2.3, 1, payload, 0.1),  # Correct frame number at the wrong time.
        ]

        result = score(truth, detections, 3)
        self.assertEqual(result["matched_frames"], 2)
        self.assertEqual(result["missed_frames"], 1)
        self.assertEqual(result["false_detections"], 2)
        self.assertEqual(result["duplicate_detections"], 1)
        self.assertEqual(result["bit_errors"], 1)
        self.assertEqual(result["matched_ber"], 1 / (2 * PAYLOAD_BITS))
        self.assertEqual(result["frame_errors"], 2)
        self.assertEqual(result["fer"], 2 / 3)
        self.assertEqual(result["goodput_bps"], PAYLOAD_BITS / 3)

    def test_payload_prbs_starts_at_firmware_seed_and_carries_across_frames(self):
        expected = ("bc5b89d934d6baf79e3144a79bd158e7", "d250ede26c4d69af75e33c4a89bf3582")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "samples.csv"
            for seed in (10, 14):
                truth, _ = simulate(path, seed, "steady_two_tone", 199)
                payloads = tuple(np.packbits(frame.payload).tobytes().hex() for frame in truth[:2])
                self.assertEqual(payloads, expected)


if __name__ == "__main__":
    unittest.main()
