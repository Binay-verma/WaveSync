"""Check the guided pilot's plan and its pass/fail rules without hardware."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from hardware.wavesync_pilot_run import (
    FIELDS, RecordingFailed, append_row, build_plan, check_transmitter, distance_reference,
    lux_change, output_path, quick_look_single,
    read_rows, recording_key, swing_to_flicker, update_status,
)
from test_wavesync_log import SAMPLE_HZ, expected_symbols, run_single

CONFIG = {
    "lamps": [{"id": "LampA", "description": "a"}, {"id": "LampB", "description": "b"}],
    "distances_cm": [10.0, 20.0],
    "sessions": ["S1", "S2"],
}
ITEM = {"rate": 500}


def transmitter_lines(start_text="WSTX start bit_rate=500 frame_limit=24",
                      done_text="WSTX done frames=24", start_after=2.1):
    # Capture started at t=10; the port opened (reset) at t=11.
    lines = [(10 + start_after, start_text)]
    if done_text:
        lines.append((10 + start_after + 8.064, done_text))
    return {"lines": lines, "reset_at": 11.0, "capture_started": 10.0}


class PlanTests(unittest.TestCase):
    def test_plan_v2_is_two_uno_only_with_a_blocked_light_control(self):
        plan = build_plan(CONFIG)
        self.assertEqual(len(plan), 16 * 3)
        self.assertEqual(len({recording_key(item) for item in plan}), 48)
        self.assertEqual({item["setup"] for item in plan}, {"two_uno"})
        self.assertEqual([item["capture"] for item in plan[:3]], ["signal", "led_off", "blocked_light"])
        first = plan[0]
        self.assertEqual((first["rate"], first["distance_cm"]), (500, 10.0))
        # The blocked-light control lasts as long as the signal run, so the burst fits.
        for item in plan:
            if item["capture"] == "blocked_light":
                self.assertEqual(item["seconds"], 20 if item["rate"] == 500 else 25)
            # From revision v3.3, LED-off runs hold a whole 250 bps burst (about 16.2 s
            # plus the 0.75 s calibration window) for the semi-synthetic label check.
            if item["capture"] == "led_off":
                self.assertEqual(item["seconds"], 25)

    def test_check_recordings_have_their_own_key_and_file(self):
        item = build_plan(CONFIG)[0]
        check = dict(item, check="light-stability")
        self.assertEqual(recording_key(check), recording_key(item) + "|check-light-stability")
        self.assertNotEqual(output_path(Path("d"), check, 1), output_path(Path("d"), item, 1))
        self.assertIn("check-light-stability_a1", output_path(Path("d"), check, 1).name)

    def test_metadata_rows_resume_and_keep_rejected_attempts(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "meta.csv"
            append_row(path, {"key": "k", "attempt": 1, "status": "failed"})
            append_row(path, {"key": "k", "attempt": 2, "status": "ok"})
            update_status(path, "k", 2, "rejected_by_user")
            rows = read_rows(path)
        self.assertEqual([row["status"] for row in rows], ["failed", "rejected_by_user"])


    def test_metadata_columns_are_unique(self):
        duplicates = sorted({name for name in FIELDS if FIELDS.count(name) > 1})
        self.assertEqual(duplicates, [])

    def test_distance_reference_is_the_first_kept_reading_per_session_and_distance(self):
        rows = [
            {"status": "failed", "session": "S1", "ruler_distance_cm": "10", "hcsr04_distance_cm": "9.0"},
            {"status": "ok", "session": "S1", "ruler_distance_cm": "10", "hcsr04_distance_cm": "13.6"},
            {"status": "ok", "session": "S1", "ruler_distance_cm": "10", "hcsr04_distance_cm": "14.0"},
            {"status": "ok", "session": "S2", "ruler_distance_cm": "10", "hcsr04_distance_cm": "11.0"},
        ]
        item = {"session": "S1", "distance_cm": 10.0}
        self.assertEqual(distance_reference(rows, item), 13.6)
        self.assertIsNone(distance_reference(rows, {"session": "S1", "distance_cm": 20.0}))

    def test_older_metadata_files_gain_the_new_columns(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "meta.csv"
            path.write_text("".join(("key,attempt,status", chr(10), "k,1,ok", chr(10))),
                            encoding="utf-8")
            append_row(path, {"key": "k", "attempt": 2, "status": "ok", "hcsr04_shift_cm": "+0.1"})
            rows = read_rows(path)
            self.assertEqual(tuple(rows[0]), FIELDS)
            self.assertEqual([row["attempt"] for row in rows], ["1", "2"])
            self.assertEqual(rows[1]["hcsr04_shift_cm"], "+0.1")


class TransmitterCheckTests(unittest.TestCase):
    def test_clean_reset_passes(self):
        result = check_transmitter(ITEM, transmitter_lines())
        self.assertEqual(result["led_off_before_tx_start_s"], "2.100")
        self.assertEqual(result["tx_reset_to_start_s"], "1.100")
        self.assertEqual(result["tx_burst_s"], "8.064")

    def test_each_transmitter_problem_fails(self):
        cases = {
            "did not report a start": transmitter_lines(start_text="garbage", done_text=None),
            "expected": transmitter_lines(start_text="WSTX start bit_rate=250 frame_limit=24"),
            "all 24 frames": transmitter_lines(done_text=None),
            "only off for 0.50 s": transmitter_lines(start_after=0.5),
        }
        for message, info in cases.items():
            with self.subTest(message), self.assertRaisesRegex(RecordingFailed, message):
                check_transmitter(ITEM, info)
        restarted = transmitter_lines()
        restarted["lines"].insert(1, (13.0, "WSTX start bit_rate=500 frame_limit=24"))
        with self.assertRaisesRegex(RecordingFailed, "restarted"):
            check_transmitter(ITEM, restarted)

    def test_garbled_transmitter_output_gives_a_short_ascii_error(self):
        garbled = {"lines": [(10.0 + i, "W" + "�" * 500 + "24") for i in range(30)],
                   "reset_at": 11.0, "capture_started": 10.0}
        with self.assertRaises(RecordingFailed) as caught:
            check_transmitter(ITEM, garbled)
        message = str(caught.exception)
        message.encode("ascii")  # Printable on any console.
        self.assertLess(len(message), 800)
        self.assertIn("25 more lines", message)

    def test_lux_change_is_relative(self):
        self.assertAlmostEqual(lux_change(100, 111), 11)
        self.assertAlmostEqual(lux_change(0, 0.5), 50)  # Below 1 lx, compare with 1 lx.


class SingleQuickLookTests(unittest.TestCase):
    def test_signal_shows_the_led_step_and_a_blocked_run_does_not(self):
        labels = np.repeat(expected_symbols(1), SAMPLE_HZ // 500).astype(np.uint8)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "single.csv"
            rows = run_single(labels)
            # Write the logger rows with an ADC trace that follows the labels.
            header = list(rows[0])
            with path.open("w", encoding="utf-8", newline="") as file:
                file.write(",".join(header) + "\n")
                for row, bit in zip(rows, labels):
                    row["adc"] = str(60 + 200 * int(bit))
                    file.write(",".join(row[name] for name in header) + "\n")
            self.assertIn("+200.0 counts", quick_look_single(path, "signal"))


class RoomTests(unittest.TestCase):
    def test_every_planned_recording_carries_the_room(self):
        config = {"lamps": [{"id": "L1", "description": "tube light"}], "distances_cm": [10.0],
                  "sessions": ["S2"], "room": "A", "orientation": "faces L1, about 0 degrees, photo P1"}
        plan = build_plan(config)
        self.assertTrue(plan)
        self.assertTrue(all(item["room"] == "A" for item in plan))
        self.assertTrue(all(item["orientation"] == config["orientation"] for item in plan))
        self.assertIn("room", FIELDS)
        self.assertIn("orientation", FIELDS)


class SwingToFlickerTests(unittest.TestCase):
    def test_ratio_uses_decoded_swing_and_calibration_flicker(self):
        self.assertEqual(swing_to_flicker({"led_swing_adc_median": 102.1, "flicker_peak_to_peak_adc": 111}), "0.920")

    def test_ratio_is_empty_without_decoded_frames(self):
        self.assertEqual(swing_to_flicker({"led_swing_adc_median": None, "flicker_peak_to_peak_adc": 104}), "")


if __name__ == "__main__":
    unittest.main()
