"""The streaming C receiver (hardware/ws_stream/ws_stream.h, laptop build) on synthetic recordings."""

import os
import tempfile
import unittest

import numpy as np

from test_wavesync_classical import growing_sharp_flicker, recording, truth
from wavesync_classical import FRAME_TOTAL, PAYLOAD_OFFSET, score_a, score_b
from wavesync_labels import transmitted_bits
import wavesync_stream as ws

BUILD = os.environ.get("WAVESYNC_BUILD") or tempfile.gettempdir()
VARIANTS = ((10, 1), (5, 2))


class StreamTests(unittest.TestCase):
    def test_clean_link_decodes_at_both_levels_and_rates(self):
        for harmonics, split in VARIANTS:
            exe = ws.build(BUILD, harmonics, split)
            for rate in (500, 250):
                adc, start, period = recording(rate, samples=80_000 if rate == 500 else 100_000)
                residual, frames = ws.run(adc, rate, exe)
                a = score_a(ws.level_a_decisions(residual, start, period), truth(), adc.size / 4000)
                b = score_b(frames, adc.size / 4000)
                self.assertEqual((a["correct_frames"], b["correct_frames"], b["detected_frames"]), (24, 24, 24),
                                 (harmonics, split, rate))

    def test_a_corrupted_bit_gives_an_error(self):
        adc, start, period = recording()
        bit = 5 * FRAME_TOTAL + PAYLOAD_OFFSET + 10
        low, high = int(start + bit * period), int(start + (bit + 1) * period)
        value = transmitted_bits()[0][bit]
        adc[low:high] = 40 + (0 if value else 150)
        residual, frames = ws.run(adc, 500, ws.build(BUILD))
        a = score_a(ws.level_a_decisions(residual, start, period), truth(), adc.size / 4000)
        self.assertEqual((a["bit_errors"], a["correct_frames"]), (1, 23))
        self.assertEqual(score_b(frames, adc.size / 4000)["bit_errors"], 1)

    @unittest.expectedFailure
    def test_flicker_that_doubles_after_calibration_is_tracked(self):
        """Known limitation (found 2026-12-06, after the design was frozen for the stress tests).

        Flicker that doubles between the LED-off calibration window and the burst crosses the
        low starting threshold before the LED has ever been on; the decision-directed loop
        locks onto wrong LED-on decisions. Streaming: 4/24 frames at level (a), 5-7/24 at (b);
        the batch through-burst receiver gets 24/24 (test_wavesync_classical).
        """
        adc, start, period = recording(swing=45, flicker=growing_sharp_flicker(80_000))
        residual, frames = ws.run(adc, 500, ws.build(BUILD))
        self.assertEqual(score_b(frames, adc.size / 4000)["correct_frames"], 24)


if __name__ == "__main__":
    unittest.main()
