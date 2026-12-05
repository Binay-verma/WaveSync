"""Phase 3: classical receivers on the real two-Uno OOK pilot recordings.

Question: per condition (lamp, distance, bit rate), what BER, FER and goodput do the
classical receivers reach on real interference, and do failures come from acquisition,
clipping, changing interference or weak signal?

Recordings: every kept two-Uno signal recording whose labels pass checks A-C with the
adopted label method (wavesync_ml.select_recordings, --flicker burst). Excluded recordings
are reported by condition with each method. Every receiver gets the same samples and the
same LED-off calibration window (0-0.75 s). Nothing is tuned on these recordings.

Two evaluation levels (protocol revision v3.6):
  (a) identical timing: every receiver gets the same bit timing (the label alignment's
      fitted line) and only decides bits. Frame boundaries are known.
  (b) end to end: each receiver finds its own frames with the Phase 1 preamble search
      (wavesync_offline.acquire); the pilot intake scoring rule matches frames by number.

OOK receivers (Manchester was not recorded in the pilot: no real Manchester result):
  fixed threshold        - centre sample against one threshold set from frame 0's
                           preamble and kept for the whole capture (level a only)
  adaptive midpoint      - centre sample against each frame's preamble midpoint (a only)
  adaptive bit average   - middle-half bit average, preamble midpoint, no flicker removal
  idle two-tone          - Phase 1/pilot receiver: up to two tones fitted in the LED-off
                           window and subtracted, then adaptive bit average
  through-burst harmonic - the stronger receiver: 10 harmonics of the mains line, offset
                           and an LED regressor re-fitted every 0.25 s through the whole
                           capture (wavesync_labels.remove_flicker_through_burst). The LED
                           regressor is built from the receiver's own decisions (protocol
                           guard and preamble plus decided number and payload bits); the
                           transmitted bits are never used. Starts from idle two-tone, two
                           passes.

Scores per recording: payload bit errors in matched frames, matched BER, correct frames,
FER over the 24 sent frames (misses count as failures), goodput = correct payload bits /
capture duration. Failure attribution per recording:
  acquisition  = frames correct at level (a) but not at level (b), same receiver
  changing interference = frames wrong with idle two-tone but correct with through-burst (a)
  weak signal  = frames still wrong with through-burst at level (a), with the
                 swing-to-flicker ratio reported
  clipping     = samples at 1023 (from the intake report)

Usage:
  python wavesync_classical.py --out-json wavesync_classical.json --out-csv wavesync_classical.csv \
      --out-md wavesync_classical.md
"""

import argparse
import csv
import json
from pathlib import Path

import numpy as np

from wavesync_baselines import fit_idle_tones, tone_design
from wavesync_labels import FLICKER_PASSES, flicker_fundamental, remove_flicker_through_burst, transmitted_bits
from wavesync_ml import CALIBRATION, SAMPLE_HZ, labelled_recording, load_adc, select_recordings
from wavesync_offline import Frame, acquire
from wavesync_pilot_intake import score_bench_frames
from wavesync_synth import GUARD_BITS, PAYLOAD_BITS, PREAMBLE

FRAME_COUNT = 24
FRAME_TOTAL = GUARD_BITS + PREAMBLE.size + 16 + PAYLOAD_BITS   # 168 symbols per frame
PAYLOAD_OFFSET = GUARD_BITS + PREAMBLE.size + 16               # 40
LEVEL_A = ("fixed threshold", "adaptive midpoint", "adaptive bit average", "idle two-tone",
           "through-burst harmonic")
LEVEL_B = ("adaptive bit average", "idle two-tone", "through-burst harmonic")


def idle_corrected(adc, mode):
    """ADC minus the LED-off calibration model: its mean only, or the idle tone fit."""
    adc = adc.astype(float)
    time_s = np.arange(adc.size) / SAMPLE_HZ
    window = (time_s >= CALIBRATION[0]) & (time_s < CALIBRATION[1])
    if mode == "mean":
        return adc - adc[window].mean()
    tones, coefficients = fit_idle_tones(adc[window], SAMPLE_HZ)
    return adc - tone_design(time_s - time_s[np.argmax(window)], tones) @ coefficients


def bit_values(signal, first, period, count, middle_half=True):
    """Centre sample or middle-half mean of `count` bits starting at sample `first`."""
    if not middle_half:
        centre = np.rint(first + period * (np.arange(count) + 0.5)).astype(int)
        return signal[np.clip(centre, 0, signal.size - 1)]
    integral = np.r_[0.0, np.cumsum(signal)]
    left = first + period * (np.arange(count) + 0.25)
    right = left + 0.5 * period
    grid = np.arange(integral.size)
    return (np.interp(right, grid, integral) - np.interp(left, grid, integral)) / (0.5 * period)


def frame_decisions(values, threshold=None):
    """Per-frame symbols -> (decided 160 bits after the guard, threshold used)."""
    frame = values[GUARD_BITS:]
    if threshold is None:
        off = frame[:PREAMBLE.size][PREAMBLE == 0].mean()
        on = frame[:PREAMBLE.size][PREAMBLE == 1].mean()
        threshold = (off + on) / 2
    return frame > threshold, threshold


def led_template(size, frames):
    """LED state per sample from (first_sample, period, 160 decided bits) per frame."""
    led = np.zeros(size)
    for first, period, decided in frames:
        bits = np.r_[np.zeros(GUARD_BITS), PREAMBLE, decided[PREAMBLE.size:]].astype(float)
        low = max(int(np.ceil(first)), 0)
        high = min(int(np.ceil(first + period * bits.size)), size)
        if high > low:
            index = ((np.arange(low, high) - first) / period).astype(int)
            led[low:high] = bits[np.clip(index, 0, bits.size - 1)]
    return led


def burst_cleaned(adc, frames, fundamental):
    return remove_flicker_through_burst(adc, SAMPLE_HZ, led_template(adc.size, frames), fundamental)


def level_a(adc, first, period):
    """Payload decisions (24 x 128) of each receiver with identical, supplied timing."""
    starts = first + period * FRAME_TOTAL * np.arange(FRAME_COUNT)
    raw = adc.astype(float)
    two_tone = idle_corrected(adc, "tones")
    decisions = {}

    centre = [bit_values(raw, s, period, FRAME_TOTAL, middle_half=False) for s in starts]
    _, fixed = frame_decisions(centre[0])
    decisions["fixed threshold"] = [frame_decisions(v, fixed)[0] for v in centre]
    decisions["adaptive midpoint"] = [frame_decisions(v)[0] for v in centre]
    decisions["adaptive bit average"] = [frame_decisions(bit_values(raw, s, period, FRAME_TOTAL))[0] for s in starts]
    current = [frame_decisions(bit_values(two_tone, s, period, FRAME_TOTAL))[0] for s in starts]
    decisions["idle two-tone"] = current
    fundamental = flicker_fundamental(raw, SAMPLE_HZ)
    for _ in range(FLICKER_PASSES):
        cleaned = burst_cleaned(raw, [(s, period, d)
                                      for s, d in zip(starts, current)], fundamental)
        current = [frame_decisions(bit_values(cleaned, s, period, FRAME_TOTAL))[0] for s in starts]
    decisions["through-burst harmonic"] = current
    return {name: np.array([d[PAYLOAD_OFFSET - GUARD_BITS:] for d in values])
            for name, values in decisions.items()}


def frames_to_template(frames, period):
    """Acquired frames -> (first guard sample, period, 160 bits) for the LED regressor."""
    out = []
    for frame in frames:
        number = np.array([int(b) for b in f"{frame.number:016b}"], dtype=bool)
        decided = np.r_[PREAMBLE.astype(bool), number, frame.payload]
        out.append((frame.start_s * SAMPLE_HZ - GUARD_BITS * period, period, decided))
    return out


def level_b(adc, bit_rate):
    """Frames found by each receiver's own acquisition."""
    raw = adc.astype(float)
    period = SAMPLE_HZ / bit_rate
    found = {"adaptive bit average": acquire(idle_corrected(adc, "mean"), SAMPLE_HZ, CALIBRATION[1], bit_rate),
             "idle two-tone": acquire(idle_corrected(adc, "tones"), SAMPLE_HZ, CALIBRATION[1], bit_rate)}
    frames = found["idle two-tone"]
    fundamental = flicker_fundamental(raw, SAMPLE_HZ)
    for _ in range(FLICKER_PASSES):
        cleaned = burst_cleaned(raw, frames_to_template(frames, period), fundamental)
        frames = acquire(cleaned, SAMPLE_HZ, CALIBRATION[1], bit_rate)
    found["through-burst harmonic"] = frames
    return found


def score_a(decisions, truth, duration_s):
    errors = np.count_nonzero(decisions != truth, axis=1)
    correct = int(np.sum(errors == 0))
    return {"bit_errors": int(errors.sum()), "matched_ber": float(errors.sum() / truth.size),
            "correct_frames": correct, "missed_frames": 0, "fer": (FRAME_COUNT - correct) / FRAME_COUNT,
            "goodput_bps": correct * PAYLOAD_BITS / duration_s,
            "correct_frame_numbers": [int(i) for i in np.flatnonzero(errors == 0)]}


def score_b(frames, duration_s):
    score = score_bench_frames(frames, duration_s)
    return {"bit_errors": score["bit_errors_in_matched_frames"], "matched_ber": score["matched_ber"],
            "correct_frames": score["correct_frames"], "missed_frames": score["missed_frames"],
            "fer": score["fer"], "goodput_bps": score["goodput_bps"],
            "detected_frames": score["detected_frames"],
            "duplicates": len(score["duplicate_frame_numbers"]), "unexpected": len(score["unexpected_frame_numbers"]),
            "correct_frame_numbers": [r["frame_number"] for r in score["frames"] if r["status"] == "correct"]}


def evaluate(recording, meta_row):
    data = labelled_recording(recording)
    adc = data["adc"]
    period = float(data["samples_per_bit"])
    first = float(data["bit_centre"][0]) - period / 2
    bits, _ = transmitted_bits()
    truth = bits.reshape(FRAME_COUNT, FRAME_TOTAL)[:, PAYLOAD_OFFSET:].astype(bool)
    duration = adc.size / SAMPLE_HZ
    result = {"recording_id": recording.recording_id, "session": recording.session, "lamp": recording.lamp,
              "room": recording.room, "distance_cm": recording.distance_cm, "bit_rate": recording.bit_rate,
              "swing_to_flicker_ratio": meta_row.get("swing_to_flicker_ratio", ""),
              "duration_s": duration}
    result["level_a"] = {name: score_a(d, truth, duration) for name, d in level_a(adc, first, period).items()}
    result["level_b"] = {name: score_b(f, duration) for name, f in level_b(adc, recording.bit_rate).items()}
    intake = json.loads(Path(meta_row["intake_json"]).read_text(encoding="utf-8"))
    result["samples_at_1023"] = intake["samples_at_adc_full_scale"]
    result["intake_correct_frames"] = intake["score"]["correct_frames"]
    a, b = result["level_a"], result["level_b"]
    result["attribution"] = {
        "acquisition_through_burst": len(set(a["through-burst harmonic"]["correct_frame_numbers"])
                                         - set(b["through-burst harmonic"]["correct_frame_numbers"])),
        "acquisition_idle_two_tone": len(set(a["idle two-tone"]["correct_frame_numbers"])
                                         - set(b["idle two-tone"]["correct_frame_numbers"])),
        "changing_interference": len(set(a["through-burst harmonic"]["correct_frame_numbers"])
                                     - set(a["idle two-tone"]["correct_frame_numbers"])),
        "weak_signal": FRAME_COUNT - a["through-burst harmonic"]["correct_frames"],
        "clipping_samples": result["samples_at_1023"],
    }
    return result


def metadata_rows():
    from wavesync_ml import DEFAULT_METADATA
    rows = {}
    for path in DEFAULT_METADATA:
        with Path(path).open(encoding="utf-8") as file:
            for row in csv.DictReader(file):
                rows[(row["file"])] = row
    return rows


def excluded_by_condition():
    out = {}
    for method in ("idle", "burst"):
        _, excluded = select_recordings(method=method)
        groups = {}
        for item in excluded:
            parts = item["recording_id"].split("|")
            groups.setdefault(" ".join(parts[:4]), []).append(item["reason"])
        out[method] = groups
    return out


def write_tables(results, csv_path, md_path, excluded):
    columns = ("recording_id", "session", "lamp", "room", "distance_cm", "bit_rate", "swing_to_flicker_ratio",
               "level", "receiver", "correct_frames", "missed_frames", "bit_errors", "matched_ber", "fer", "goodput_bps")
    with csv_path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        for r in results:
            for level in ("level_a", "level_b"):
                for name, s in r[level].items():
                    writer.writerow({**{k: r[k] for k in columns[:7]}, "level": level[-1], "receiver": name,
                                     "correct_frames": s["correct_frames"], "missed_frames": s["missed_frames"],
                                     "bit_errors": s["bit_errors"],
                                     "matched_ber": "" if s["matched_ber"] is None else f"{s['matched_ber']:.6f}",
                                     "fer": f"{s['fer']:.4f}", "goodput_bps": f"{s['goodput_bps']:.2f}"})
    conditions = {}
    for r in results:
        conditions.setdefault((r["lamp"], r["distance_cm"], r["bit_rate"]), []).append(r)
    lines = ["# Phase 3: classical receivers on the real pilot recordings", "",
             "Generated by `wavesync_classical.py`. OOK only (no Manchester recordings). Frames are out of 24 per "
             "recording; cells list correct frames per recording, session order. Level (a): identical timing from "
             "the label alignment for every receiver. Level (b): each receiver's own preamble search. "
             "Lamp and room are confounded (L1, L2 room A; L3 room B); orientation differs between sessions.", "",
             "Excluded recordings by condition: through-burst labels (adopted): "
             f"{excluded['burst'] or 'none'}; original labels: {excluded['idle'] or 'none'}.", ""]
    for level, names in (("level_a", LEVEL_A), ("level_b", LEVEL_B)):
        lines += [f"## Level ({level[-1]}): correct frames per recording", "",
                  "| Lamp | cm | bps | Sessions | Ratio | " + " | ".join(names) + " |",
                  "| --- | ---: | ---: | --- | --- | " + " | ".join("---" for _ in names) + " |"]
        for (lamp, distance, rate), group in sorted(conditions.items(), key=lambda kv: (kv[0][0], kv[0][1], -kv[0][2])):
            group.sort(key=lambda r: r["session"])
            ratios = ", ".join(r["swing_to_flicker_ratio"] or "-" for r in group)
            cells = [", ".join(str(r[level][n]["correct_frames"]) for r in group) for n in names]
            lines.append(f"| {lamp} | {distance:g} | {rate} | {', '.join(r['session'] for r in group)} | {ratios} | "
                         + " | ".join(cells) + " |")
        lines.append("")
        totals = {n: (sum(r[level][n]["correct_frames"] for r in results), sum(r[level][n]["bit_errors"] for r in results))
                  for n in names}
        lines += ["Totals over all recordings (" + str(len(results) * FRAME_COUNT) + " frames): " +
                  "; ".join(f"{n}: {c} correct, {e} payload bit errors in matched frames" for n, (c, e) in totals.items()), ""]
    lines += ["## Failure attribution (frames per recording)", "",
              "| Recording | Ratio | Acquisition (through-burst) | Changing interference | Still wrong at (a) | Samples at 1023 |",
              "| --- | --- | ---: | ---: | ---: | ---: |"]
    for r in results:
        f = r["attribution"]
        if f["acquisition_through_burst"] or f["changing_interference"] or f["weak_signal"] or f["clipping_samples"]:
            lines.append(f"| {r['recording_id']} | {r['swing_to_flicker_ratio']} | {f['acquisition_through_burst']} | "
                         f"{f['changing_interference']} | {f['weak_signal']} | {f['clipping_samples']} |")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out-json", type=Path, required=True)
    parser.add_argument("--out-csv", type=Path, required=True)
    parser.add_argument("--out-md", type=Path, required=True)
    args = parser.parse_args()
    recordings, _ = select_recordings()
    meta = metadata_rows()
    results = []
    for recording in recordings:
        result = evaluate(recording, meta[recording.file])
        results.append(result)
        print(recording.recording_id, {n: s["correct_frames"] for n, s in result["level_a"].items()},
              {n: s["correct_frames"] for n, s in result["level_b"].items()}, flush=True)
    excluded = excluded_by_condition()
    reproduction = all(r["level_b"]["idle two-tone"]["correct_frames"] == r["intake_correct_frames"] for r in results)
    args.out_json.write_text(json.dumps({"label_method": "burst", "calibration_s": CALIBRATION,
                                         "excluded_by_condition": excluded,
                                         "level_b_idle_two_tone_reproduces_intake": reproduction,
                                         "results": results}, indent=1) + "\n", encoding="utf-8")
    write_tables(results, args.out_csv, args.out_md, excluded)
    print("level (b) idle two-tone reproduces the pilot intake:", reproduction)


if __name__ == "__main__":
    main()
