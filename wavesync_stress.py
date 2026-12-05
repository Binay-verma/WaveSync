"""Where does the stronger receiver break? Semi-synthetic stress tests built from real recordings.

Signal = real LED-off background + scaled real LED burst. The LED burst comes from the
cleanest pilot recordings (S2 L2 10 cm, swing about 216 counts, lamp flicker 8 counts
p-p), cropped 1.5 s so the 0-0.75 s calibration window stays LED-off, with its LED-off
mean removed; its bit timing and bits come from its labels (through-burst method, checks
A-D passed). The background is a real LED-off recording (25 s, S2/E2) or a 10 s check
recording; the all-lamps-off control is the dark background. Ratio = LED swing / flicker
peak-to-peak of the background's own 0-0.75 s window (the pilot's swing-to-flicker ratio).

Scenarios
  ratio     swing scaled to ratios 1.0 ... 0.2 on L1 10 cm, L3 10 cm, L3 20 cm and the
            L3+L4 mix (10 s, 500 bps only)
  switch_on / switch_off
            the lamp switches on (off) mid-burst: dark background before (after) the
            switch; ratio is relative to the lamp-on flicker. No tube start-up transient.
  shadow    the lamp light (background minus the dark level) dips by depth x a Gaussian
            (sigma 0.25 s, a person walking past; 0.05 s, a hand) centred mid-burst
  pwm       50 % duty square wave at a non-mains frequency added to a quiet background
            (L2 20 cm LED-off), peak-to-peak = factor x LED swing; LED swing 80 counts
  rate1000  1000 bps synthetic burst (ideal edges, fractional timing, -321 ppm clock),
            amplitude scaled to the ratio; payload, frame format and seed as the pilot

Receivers: idle two-tone and through-burst (batch, wavesync_classical), streaming C receiver
(10 harmonics, every update: the full design) and the deployable streaming variant (5
harmonics, alternate updates: fits the Uno, wavesync_avr_cycles.py). Levels (a) and (b)
as in Phase 3. Score: correct frames out of 24, payload bit errors in matched frames.

Usage:
  python wavesync_stress.py --out-json wavesync_stress.json --out-csv wavesync_stress.csv --out-md wavesync_stress.md
"""

import argparse
import csv
import json
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

SAMPLE_HZ = 4000
CROP_S = 1.5
CAL = 3000
DATA = Path(r"C:\Users\Binay\WaveSync_pilot_data")
DATA_L3 = Path(r"C:\Users\Binay\WaveSync_L3_data")
CHECKS = DATA / "checks"
STREAM_VARIANTS = {"streaming 10 harmonics": (10, 1), "streaming 5 harmonics, alternate (Uno)": (5, 2)}


def metadata():
    import csv as _csv
    rows = []
    for path in (DATA / "pilot_metadata.csv", DATA_L3 / "pilot_metadata.csv"):
        with path.open(encoding="utf-8") as file:
            rows.extend(_csv.DictReader(file))
    return [r for r in rows if r["status"] == "ok"]


def find(rows, session, lamp, distance, rate, capture):
    hits = [r for r in rows if r["session"] == session and r["lamp"].startswith(lamp)
            and float(r["ruler_distance_cm"]) == distance and int(r["bit_rate_bps"]) == rate
            and r["capture"] == capture and r["key"].count("|") == 5]
    return hits[-1]


def load_csv(path):
    from wavesync_ml import load_adc
    return load_adc(path).astype(float)


def led_source(rows, rate):
    """LED component, timing and swing of the strong source recording."""
    from wavesync_ml import Recording, labelled_recording
    row = find(rows, "S2", "L2", 10.0, rate, "signal")
    rec = Recording(recording_id=row["key"], session="S2", lamp=row["lamp"], room=row["room"], orientation="",
                    distance_cm=10.0, bit_rate=rate, file=row["file"])
    data = labelled_recording(rec)
    adc = data["adc"].astype(float)
    period = float(data["samples_per_bit"])
    first = float(data["bit_centre"][0]) - period / 2
    on = np.median(adc[data["label"] == 1])
    off = np.median(adc[(data["label"] == 0) & (np.arange(adc.size) > first)])
    offset = int(CROP_S * SAMPLE_HZ)
    piece = adc[offset:] - adc[offset:offset + CAL].mean()
    return {"led": piece, "first": first - offset, "period": period, "swing": on - off, "source": row["key"]}


def backgrounds(rows):
    def ledoff(session, lamp, distance, rate):
        return load_csv(find(rows, session, lamp, distance, rate, "led_off")["file"])
    out = {}
    for rate in (500, 250):
        out[("L1 tube 10 cm", rate)] = ledoff("S2", "L1", 10.0, rate)
        out[("L3 Philips 10 cm", rate)] = ledoff("E2", "L3", 10.0, rate)
        out[("L3 Philips 20 cm", rate)] = ledoff("E2", "L3", 20.0, rate)
        out[("L2 table 20 cm (quiet)", rate)] = ledoff("S2", "L2", 20.0, rate)
    out[("L3+L4 mix 10 cm", 500)] = load_csv(CHECKS / "roomB_L3+L4_mixed_check_2026-12-05_1.csv")
    return out


def dark(length):
    d = load_csv(CHECKS / "all_lamps_off_control_2026-12-05.csv")
    return np.resize(d, length)


def flicker_pp(background):
    return float(np.ptp(background[:CAL]))


def burst_1000(length, amplitude):
    """1000 bps burst with ideal edges: bit k occupies [first + k*period, first + (k+1)*period)."""
    from wavesync_labels import transmitted_bits
    bits, _ = transmitted_bits()
    period = SAMPLE_HZ / 1000 * (1 + 321e-6)
    first = 3400.37
    t = np.arange(length)
    # Fraction of each sample interval [n, n+1) during which the LED is on.
    edges = first + period * np.arange(bits.size + 1)
    level = np.zeros(length)
    for k in np.flatnonzero(bits):
        a, b = edges[k], edges[k + 1]
        lo, hi = int(np.floor(a)), int(np.ceil(b))
        idx = np.arange(max(lo, 0), min(hi, length))
        level[idx] += np.clip(np.minimum(idx + 1, b) - np.maximum(idx, a), 0, 1)
    return amplitude * level, first, period


def build_cases():
    rows = metadata()
    sources = {rate: led_source(rows, rate) for rate in (500, 250)}
    bgs = backgrounds(rows)
    cases = []

    def add(name, scenario, rate, adc, first, period, ratio, background, detail):
        cases.append({"name": name, "scenario": scenario, "rate": rate, "adc": np.clip(np.rint(adc), 0, 1023).astype(int),
                      "first": first, "period": period, "ratio": ratio, "background": background, "detail": detail})

    def combine(rate, background, swing):
        src = sources[rate]
        n = min(src["led"].size, background.size)
        return background[:n] + src["led"][:n] * (swing / src["swing"]), src["first"], src["period"], n

    for (bg_name, rate), bg in bgs.items():
        if bg_name.startswith("L2"):
            continue
        pp = flicker_pp(bg)
        for ratio in (1.0, 0.8, 0.6, 0.5, 0.4, 0.3, 0.2):
            adc, first, period, _ = combine(rate, bg, ratio * pp)
            add(f"ratio {ratio} {bg_name} {rate}", "ratio", rate, adc, first, period, ratio, bg_name, f"swing {ratio * pp:.1f}")

    for bg_name in ("L1 tube 10 cm", "L3 Philips 10 cm"):
        for rate in (500, 250):
            bg = bgs[(bg_name, rate)]
            pp = flicker_pp(bg)
            for ratio in (2.0, 1.0):
                src = sources[rate]
                n = min(src["led"].size, bg.size)
                mid = int(src["first"] + src["period"] * 4032 / 2)
                d = dark(n)
                on = np.where(np.arange(n) < mid, d, bg[:n])
                off = np.where(np.arange(n) < mid, bg[:n], d)
                for scenario, background in (("switch_on", on), ("switch_off", off)):
                    adc = background + src["led"][:n] * (ratio * pp / src["swing"])
                    add(f"{scenario} ratio {ratio} {bg_name} {rate}", scenario, rate, adc, src["first"], src["period"],
                        ratio, bg_name, f"switch at {mid / SAMPLE_HZ:.2f} s")
            for sigma, depths in ((0.25, (0.3, 0.6, 0.9)), (0.05, (0.6,))):
                for depth in depths:
                    src = sources[rate]
                    n = min(src["led"].size, bg.size)
                    mid = src["first"] + src["period"] * 4032 / 2
                    level = np.median(dark(CAL))
                    dip = 1 - depth * np.exp(-0.5 * ((np.arange(n) - mid) / (sigma * SAMPLE_HZ)) ** 2)
                    background = level + (bg[:n] - level) * dip
                    adc = background + src["led"][:n] * (1.0 * pp / src["swing"])
                    add(f"shadow depth {depth} sigma {sigma} s {bg_name} {rate}", "shadow", rate, adc, src["first"],
                        src["period"], 1.0, bg_name, f"depth {depth}, sigma {sigma} s")

    for rate in (500, 250):
        bg = bgs[("L2 table 20 cm (quiet)", rate)]
        swing = 80.0
        for freq in (137.0, 437.0, 1370.0, 1700.0):
            for factor in (0.5, 1.0, 2.0):
                src = sources[rate]
                n = min(src["led"].size, bg.size)
                t = np.arange(n) / SAMPLE_HZ
                square = factor * swing * (np.mod(t * freq + 0.123, 1.0) < 0.5)
                adc = bg[:n] + square + src["led"][:n] * (swing / src["swing"])
                add(f"pwm {freq:g} Hz x{factor} {rate}", "pwm", rate, adc, src["first"], src["period"],
                    round(swing / (np.ptp(bg[:CAL]) + factor * swing), 3), "L2 table 20 cm (quiet)",
                    f"{freq:g} Hz square, p-p {factor} x swing")

    for bg_name in ("L2 table 20 cm (quiet)", "L1 tube 10 cm", "L3 Philips 10 cm", "L3 Philips 20 cm"):
        bg = bgs[(bg_name, 500)]
        pp = flicker_pp(bg)
        for ratio in (2.0, 1.0, 0.7, 0.5):
            led, first, period = burst_1000(bg.size, ratio * pp)
            add(f"rate1000 ratio {ratio} {bg_name}", "rate1000", 1000, bg + led, first, period, ratio, bg_name,
                "ideal edges")
    return cases


def run_case(case):
    from wavesync_classical import FRAME_COUNT, FRAME_TOTAL, PAYLOAD_OFFSET, level_a, level_b, score_a, score_b
    from wavesync_labels import transmitted_bits
    import wavesync_stream as ws
    bits, _ = transmitted_bits()
    truth = bits.reshape(FRAME_COUNT, FRAME_TOTAL)[:, PAYLOAD_OFFSET:].astype(bool)
    adc, rate = case["adc"], case["rate"]
    duration = adc.size / SAMPLE_HZ
    out = {k: v for k, v in case.items() if k != "adc"}
    results = {}
    decisions = level_a(adc, case["first"], case["period"])
    for name in ("idle two-tone", "through-burst harmonic"):
        results[(name, "a")] = score_a(decisions[name], truth, duration)
    found = level_b(adc, rate)
    for name in ("idle two-tone", "through-burst harmonic"):
        results[(name, "b")] = score_b(found[name], duration)
    for name, (nh, split) in STREAM_VARIANTS.items():
        exe = ws.build(harmonics=nh, split=split)
        residual, frames = ws.run(adc, rate, exe)
        results[(name, "a")] = score_a(ws.level_a_decisions(residual, case["first"], case["period"]), truth, duration)
        results[(name, "b")] = score_b(frames, duration)
    out["results"] = {f"{name} | {level}": {k: s[k] for k in ("correct_frames", "missed_frames", "bit_errors", "matched_ber")}
                      for (name, level), s in results.items()}
    return out


RECEIVERS = ("idle two-tone", "through-burst harmonic") + tuple(STREAM_VARIANTS)


def write_outputs(results, out_json, out_csv, out_md):
    out_json.write_text(json.dumps({"crop_s": CROP_S, "results": results}, indent=1) + "\n", encoding="utf-8")
    with out_csv.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["case", "scenario", "rate", "background", "ratio", "detail", "receiver", "level",
                         "correct_frames", "missed_frames", "bit_errors"])
        for r in results:
            for key, s in r["results"].items():
                name, level = key.split(" | ")
                writer.writerow([r["name"], r["scenario"], r["rate"], r["background"], r["ratio"], r["detail"], name,
                                 level, s["correct_frames"], s["missed_frames"], s["bit_errors"]])
    lines = ["# Stress tests of the stronger receiver (semi-synthetic, from real recordings)", "",
             "Generated by `wavesync_stress.py`. Cells: correct frames out of 24 at level (a) / level (b). "
             "Semi-synthetic: real LED-off backgrounds plus a scaled real LED burst (S2 L2 10 cm); the 1000 bps "
             "burst is synthetic with ideal edges. Not a substitute for real recordings.", ""]
    for scenario in ("ratio", "switch_on", "switch_off", "shadow", "pwm", "rate1000"):
        group = [r for r in results if r["scenario"] == scenario]
        if not group:
            continue
        lines += [f"## {scenario}", "", "| Case | Ratio | " + " | ".join(RECEIVERS) + " |",
                  "| --- | ---: | " + " | ".join("---" for _ in RECEIVERS) + " |"]
        for r in group:
            cells = [f"{r['results'][f'{n} | a']['correct_frames']} / {r['results'][f'{n} | b']['correct_frames']}"
                     for n in RECEIVERS]
            lines.append(f"| {r['name']} | {r['ratio']} | " + " | ".join(cells) + " |")
        lines.append("")
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out-json", type=Path, required=True)
    parser.add_argument("--out-csv", type=Path, required=True)
    parser.add_argument("--out-md", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    args = parser.parse_args()
    import wavesync_stream as ws
    for nh, split in STREAM_VARIANTS.values():
        ws.build(harmonics=nh, split=split)
    cases = build_cases()
    print(len(cases), "cases", flush=True)
    with ProcessPoolExecutor(args.workers) as pool:
        results = []
        for result in pool.map(run_case, cases):
            results.append(result)
            print(result["name"], {k: v["correct_frames"] for k, v in result["results"].items()}, flush=True)
    write_outputs(results, args.out_json, args.out_csv, args.out_md)


if __name__ == "__main__":
    main()
