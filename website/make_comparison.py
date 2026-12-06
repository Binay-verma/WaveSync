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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare_core import ROOT, analyse, example, trace  # noqa: E402
from wavesync_ml import labelled_recording, select_recordings  # noqa: E402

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
    period = float(data["samples_per_bit"])
    an = analyse(data["adc"], float(data["bit_centre"][0]) - period / 2, period)
    for n, e in an["errors"].items():
        got = sum(1 for x in e if x == 0)
        want = ref["level_a"][n]["correct_frames"]
        if got != want:
            raise SystemExit(f"{rec.recording_id} {n}: {got} correct here, {want} in wavesync_classical.json")
    return {
        "recording_id": rec.recording_id, "session": rec.session, "lamp": rec.lamp,
        "distance_cm": rec.distance_cm, "bit_rate": rec.bit_rate,
        "ratio": ref["swing_to_flicker_ratio"],
        "errors_per_frame": an["errors"],
        "example": example(an, EXAMPLE_FRAME),
        "trace": trace(an, EXAMPLE_FRAME, TRACE_START, TRACE_BITS),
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
