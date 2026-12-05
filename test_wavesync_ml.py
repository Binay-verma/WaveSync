import csv
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from wavesync_labels import transmitted_bits
from wavesync_ml import (
    PARAMETER_LIMIT, BACKGROUND_SAMPLES, Recording, assert_disjoint, build_models, make_windows,
    parameter_count, select_recordings, split_by_session, uno_memory_estimate, window_length, windows_for,
)


def fake_recording(session, number, rate=500):
    return Recording(recording_id=f"{session}|L|10cm|{rate}bps|two_uno|signal#{number}", session=session,
                     lamp="L", room="A", orientation="", distance_cm=10.0, bit_rate=rate, file=f"{session}_{number}.csv")


def fake_data(rate=500, seed=0):
    """A clean synthetic recording in the label tool's format."""
    rng = np.random.default_rng(seed)
    bits, _ = transmitted_bits()
    per_bit = 4000 / rate
    first = 10_000.3
    index = np.arange(int(first + per_bit * bits.size) + 2000)
    bit_index = np.floor((index - first) / per_bit).astype(int)
    inside = (bit_index >= 0) & (bit_index < bits.size)
    label = np.where(inside, bits[np.clip(bit_index, 0, bits.size - 1)], 0).astype(np.uint8)
    switch = first + per_bit * np.flatnonzero(np.r_[bits[0] != 0, bits[1:] != bits[:-1]])
    nearest = np.min(np.abs(index[:, None] - switch[None, :]), axis=1)
    uncertain = (nearest < 1).astype(np.uint8)
    adc = (40 + 100 * label + rng.normal(0, 2, index.size)).astype(np.int16)
    return {"adc": adc, "label": label, "uncertain": uncertain,
            "bit_centre": first + per_bit * (np.arange(bits.size) + 0.5),
            "bit_value": bits.astype(np.uint8), "samples_per_bit": np.array(per_bit)}


class SplitTests(unittest.TestCase):
    def setUp(self):
        self.recordings = [fake_recording(s, n) for s in ("E1", "E2", "S1") for n in range(3)]

    def test_split_keeps_whole_sessions_on_one_side(self):
        train, test = split_by_session(self.recordings, ["E1"], ["E2"])
        self.assertEqual({r.session for r in train}, {"E1"})
        self.assertEqual({r.session for r in test}, {"E2"})
        self.assertEqual(len(train) + len(test), 6)

    def test_a_session_on_both_sides_is_refused(self):
        with self.assertRaises(ValueError):
            split_by_session(self.recordings, ["E1", "E2"], ["E2"])

    def test_a_recording_on_both_sides_is_refused(self):
        with self.assertRaises(ValueError):
            assert_disjoint(self.recordings[:2], self.recordings[1:3])

    def test_windows_of_one_recording_never_reach_both_sides(self):
        train, test = split_by_session(self.recordings, ["E1", "S1"], ["E2"])
        loader = lambda recording, cache: fake_data(seed=hash(recording.recording_id) % 1000)
        train_windows = windows_for(train, loader=loader)
        test_windows = windows_for(test, loader=loader)
        train_ids, test_ids = set(train_windows["recording_id"]), set(test_windows["recording_id"])
        self.assertFalse(train_ids & test_ids)
        self.assertEqual(train_ids, {r.recording_id for r in train})
        self.assertEqual(test_ids, {r.recording_id for r in test})
        bits, _ = transmitted_bits()
        self.assertEqual(len(test_windows["bit"]), bits.size * len(test))


class WindowTests(unittest.TestCase):
    def test_window_is_one_and_a_half_bits_centred_on_the_bit(self):
        for rate, length in ((500, 12), (250, 24)):
            self.assertEqual(window_length(rate), length)
            data = fake_data(rate)
            windows = make_windows(data, rate)
            self.assertEqual(windows["x"].shape[1], length)
            # The centre sample carries the bit's own label in a clean recording.
            centre_labels = windows["y"][:, windows["centre"]]
            np.testing.assert_array_equal(centre_labels, windows["bit"])

    def test_uncertain_samples_are_masked_out_of_the_loss(self):
        data = fake_data()
        windows = make_windows(data, 500)
        starts = windows["start"][:, None] + np.arange(windows["x"].shape[1])
        np.testing.assert_array_equal(windows["mask"], 1 - data["uncertain"][starts])
        self.assertTrue((windows["mask"] == 0).any())
        self.assertTrue((windows["mask"][:, windows["centre"]] == 1).all())

    def test_normalisation_uses_only_samples_before_the_window(self):
        data = fake_data()
        windows = make_windows(data, 500)
        changed = dict(data)
        changed["adc"] = data["adc"].copy()
        start, length = windows["start"][100], windows["x"].shape[1]
        changed["adc"][start + length:] += 500  # Change only the future.
        np.testing.assert_allclose(make_windows(changed, 500)["x"][100], windows["x"][100])
        history = data["adc"][start - BACKGROUND_SAMPLES:start].astype(np.float32)
        expected = (data["adc"][start:start + length] - history.mean()) / history.std()
        np.testing.assert_allclose(windows["x"][100], expected, rtol=1e-5, atol=1e-5)


class ModelTests(unittest.TestCase):
    def test_models_are_under_the_parameter_limit_and_fit_the_uno(self):
        for rate in (500, 250):
            length = window_length(rate)
            for name, model in build_models(length).items():
                self.assertLess(parameter_count(model), PARAMETER_LIMIT, (rate, name))
                memory = uno_memory_estimate(name, model, length)
                self.assertLess(memory["sram_total_bytes_int8"], 2048)
                import torch
                self.assertEqual(model(torch.zeros(3, length)).shape, (3, length))


class SelectionTests(unittest.TestCase):
    def test_only_recordings_passing_a_b_and_c_and_not_pending_are_selected(self):
        with TemporaryDirectory() as folder:
            folder = Path(folder)
            fields = ["key", "attempt", "status", "setup", "capture", "session", "lamp",
                      "ruler_distance_cm", "bit_rate_bps", "file"]
            rows, abc = [], []
            for name, passes in (("good", True), ("bad", False), ("pend", True)):
                key = f"E1|{name}|20cm|250bps|two_uno|signal"
                rows.append(dict(key=key, attempt="1", status="ok", setup="two_uno", capture="signal",
                                 session="E1", lamp=name, ruler_distance_cm="20", bit_rate_bps="250",
                                 file=f"{name}.csv"))
                abc.append({"key": key, "attempt": "1", "A_pass": passes, "B_pass": True, "C_pass": True,
                            "ABC_pass": passes})
            rows.append(dict(rows[0], key="E1|good|20cm|250bps|two_uno|led_off", capture="led_off",
                             file="good_off.csv"))
            rows.append(dict(rows[0], attempt="2", status="rejected_by_user", file="good_a2.csv"))
            with (folder / "meta.csv").open("w", encoding="utf-8", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
            (folder / "val.json").write_text(json.dumps({"flicker": "idle", "abc": abc}), encoding="utf-8")
            (folder / "progress.json").write_text(json.dumps({"phases": [{}, {}, {"expansion_L3": {"label_status": {
                "E1|pend|20cm|250bps|two_uno|signal a1": "pending: ..."}}}]}), encoding="utf-8")
            selected, excluded = select_recordings([folder / "meta.csv"], folder / "val.json", folder / "progress.json")
            self.assertEqual([r.lamp for r in selected], ["good"])
            self.assertEqual(selected[0].led_off_files, ["good_off.csv"])
            reasons = {e["recording_id"].split("|")[1]: e["reason"] for e in excluded}
            self.assertEqual(reasons, {"bad": "label check(s) A failed", "pend": "labels pending"})

            (folder / "val.json").write_text(json.dumps({"flicker": "burst", "abc": abc}), encoding="utf-8")
            with self.assertRaises(ValueError):
                select_recordings([folder / "meta.csv"], folder / "val.json", folder / "progress.json")


if __name__ == "__main__":
    unittest.main()
