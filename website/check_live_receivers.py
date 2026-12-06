"""Offline check of the two live-demo receivers on the 25 pilot signal recordings.

Both are hardware/ws_stream/ws_stream.h built for the laptop (wavesync_stream.py): 10 mains
harmonics (improved, the committed streaming receiver) and 0 harmonics (normal: flicker
removal off, everything else the same). Each finds its own frames; frames are scored with the
Phase 3 level (b) rule (wavesync_classical.score_b). Writes website/data/live_receivers_check.json.
Needs gcc and the raw pilot captures (outside Git).

    py website/check_live_receivers.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import wavesync_stream as ws  # noqa: E402
from wavesync_classical import score_b  # noqa: E402
from wavesync_ml import SAMPLE_HZ, labelled_recording, select_recordings  # noqa: E402

OUT = Path(__file__).resolve().parent / "data" / "live_receivers_check.json"
RECEIVERS = {"improved (10 harmonics)": 10, "normal (0 harmonics)": 0}


def main():
    exes = {name: ws.build(harmonics=nh, split=1) for name, nh in RECEIVERS.items()}
    rows, totals = [], {name: {"all": 0, "hard": 0, "other": 0} for name in RECEIVERS}
    recordings, _ = select_recordings()
    for rec in recordings:
        adc = labelled_recording(rec)["adc"]
        hard = rec.lamp == "L3-Philips18W" and int(rec.distance_cm) == 20
        row = {"recording_id": rec.recording_id, "hard": hard}
        for name, exe in exes.items():
            _, frames = ws.run(adc, rec.bit_rate, exe)
            correct = score_b(frames, adc.size / SAMPLE_HZ)["correct_frames"]
            row[name] = correct
            totals[name]["all"] += correct
            totals[name]["hard" if hard else "other"] += correct
        rows.append(row)
        print(rec.recording_id, {n: row[n] for n in RECEIVERS})
    n_hard = sum(r["hard"] for r in rows)
    out = {"what": "streaming receiver (ws_stream.h) with and without flicker removal, own frame search, "
                   "scored with wavesync_classical.score_b (level b)",
           "frames": {"all": 24 * len(rows), "hard": 24 * n_hard, "other": 24 * (len(rows) - n_hard)},
           "hard_means": "L3-Philips18W at 20 cm", "totals": totals, "recordings": rows}
    OUT.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(totals)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
