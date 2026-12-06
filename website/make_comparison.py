"""Normal vs improved receiver on two real recordings, for the website's Compare page.

Runs the committed Phase 3 code (wavesync_classical.level_a) on one easy and one hard
recording and saves a small extract to website/data/comparison.json:
  - bit errors per frame (24 frames) for every receiver;
  - one example frame: sent payload bits and what each receiver decided;
  - a 40-bit stretch of the raw samples and of the flicker-removed samples, with each
    receiver's threshold, for the trace figure.
The counts are checked against wavesync_classical.json, so the page cannot disagree with
the benchmark. Needs the raw pilot captures (kept outside Git); the website itself only
reads the JSON.

    py website/make_comparison.py
"""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wavesync_classical import (FLICKER_PASSES, FRAME_COUNT, FRAME_TOTAL, PAYLOAD_OFFSET, bit_values,  # noqa: E402
                                burst_cleaned, frame_decisions, level_a)
from wavesync_labels import flicker_fundamental, transmitted_bits  # noqa: E402
from wavesync_ml import SAMPLE_HZ, labelled_recording, select_recordings  # noqa: E402
from wavesync_classical import idle_corrected  # noqa: E402

OUT = Path(__file__).resolve().parent / "data" / "comparison.json"
# (label on the page, recording id prefix in wavesync_classical.json)
CASES = [("easy", "S2|L2-table|10cm|500bps|two_uno|signal"),
         ("hard", "E1|L3-Philips18W|20cm|500bps|two_uno|signal")]
EXAMPLE_FRAME = 5      # frame shown bit by bit
TRACE_START = 70       # first payload bit of EXAMPLE_FRAME shown in the trace figure
TRACE_BITS = 40        # payload bits shown in the trace figure


def run(prefix, committed):
    rec = [r for r in select_recordings()[0] if r.recording_id.startswith(prefix)]
    if len(rec) != 1:
        raise SystemExit(f"expected one recording for {prefix}, found {len(rec)}")
    rec = rec[0]
    ref = [r for r in committed["results"] if r["recording_id"] == rec.recording_id][0]

    data = labelled_recording(rec)
    adc = data["adc"]
    period = float(data["samples_per_bit"])
    first = float(data["bit_centre"][0]) - period / 2
    bits, _ = transmitted_bits()
    truth = bits.reshape(FRAME_COUNT, FRAME_TOTAL)[:, PAYLOAD_OFFSET:].astype(bool)

    decisions = level_a(adc, first, period)
    errors = {n: np.count_nonzero(d != truth, axis=1).tolist() for n, d in decisions.items()}
    for n, e in errors.items():
        got = sum(1 for x in e if x == 0)
        want = ref["level_a"][n]["correct_frames"]
        if got != want:
            raise SystemExit(f"{rec.recording_id} {n}: {got} correct here, {want} in wavesync_classical.json")

    # Signals each receiver looks at, rebuilt with the same steps as level_a.
    starts = first + period * FRAME_TOTAL * np.arange(FRAME_COUNT)
    raw = adc.astype(float)
    _, fixed_thr = frame_decisions(bit_values(raw, starts[0], period, FRAME_TOTAL, middle_half=False))
    two_tone = idle_corrected(adc, "tones")
    current = [frame_decisions(bit_values(two_tone, s, period, FRAME_TOTAL))[0] for s in starts]
    fundamental = flicker_fundamental(raw, SAMPLE_HZ)
    for _ in range(FLICKER_PASSES):
        cleaned = burst_cleaned(raw, [(s, period, d) for s, d in zip(starts, current)], fundamental)
        current = [frame_decisions(bit_values(cleaned, s, period, FRAME_TOTAL))[0] for s in starts]
    clean_thr = frame_decisions(bit_values(cleaned, starts[EXAMPLE_FRAME], period, FRAME_TOTAL))[1]

    pay0 = starts[EXAMPLE_FRAME] + period * (PAYLOAD_OFFSET + TRACE_START)   # first sample of the trace window
    lo, hi = int(np.floor(pay0)), int(np.ceil(pay0 + period * TRACE_BITS))
    f = EXAMPLE_FRAME
    return {
        "recording_id": rec.recording_id, "session": rec.session, "lamp": rec.lamp,
        "distance_cm": rec.distance_cm, "bit_rate": rec.bit_rate,
        "ratio": ref["swing_to_flicker_ratio"],
        "errors_per_frame": errors,
        "example": {"frame": f, "sent": truth[f].astype(int).tolist(),
                    "decided": {n: decisions[n][f].astype(int).tolist() for n in decisions}},
        "trace": {"t0_sample": lo, "first_payload_bit": TRACE_START, "samples_per_bit": period, "first_bit_sample": pay0 - lo,
                  "raw": raw[lo:hi].round(1).tolist(), "cleaned": cleaned[lo:hi].round(1).tolist(),
                  "fixed_threshold": round(float(fixed_thr), 1), "cleaned_threshold": round(float(clean_thr), 1),
                  "sent": truth[f][TRACE_START:TRACE_START + TRACE_BITS].astype(int).tolist(),
                  "fixed": decisions["fixed threshold"][f][TRACE_START:TRACE_START + TRACE_BITS].astype(int).tolist(),
                  "harmonic": decisions["through-burst harmonic"][f][TRACE_START:TRACE_START + TRACE_BITS].astype(int).tolist()},
    }


def main():
    committed = json.loads((ROOT / "wavesync_classical.json").read_text(encoding="utf-8"))
    out = {"source": "wavesync_classical.level_a on the raw pilot captures; counts checked against "
                     "wavesync_classical.json",
           "example_frame": EXAMPLE_FRAME, "cases": {}}
    for label, prefix in CASES:
        out["cases"][label] = run(prefix, committed)
        e = out["cases"][label]["errors_per_frame"]
        print(label, out["cases"][label]["recording_id"],
              {n: sum(1 for x in v if x == 0) for n, v in e.items()})
    OUT.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
