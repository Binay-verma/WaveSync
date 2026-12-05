"""Label validation for two-Uno signal recordings (protocol revision v3.2, approved 2026-12-05).

Labels from wavesync_labels.py are usable only if every check passes. Thresholds were
frozen when the method was approved and must not be adjusted after seeing results.

A  Transmitter clock from the fitted line is within A_TOLERANCE_PPM of A_REFERENCE_PPM,
   the median of the 11 strong reference recordings (S1 and E1 kept signal recordings at
   10 and 20 cm, idle method, measured 2026-12-05). The transmitter is the same Uno.
B  Fitted burst start minus the transmitter's own start report (metadata
   led_off_before_tx_start_s) lies in B_RANGE_MS: the strong recordings' range
   14.536-15.979 ms widened by 1 ms on each side.
C  Lines fitted separately on the first and the second half of the LED-switch crossings
   predict every switch time of the burst within C_MAX_SAMPLES of each other.
D  Once per condition (lamp, session, distance, rate): the same-session 10 cm signal
   recording of that lamp and rate is scaled to the condition's LED swing and added to the
   condition's real LED-off recording. Alignment of that semi-synthetic recording must
   agree with the 10 cm recording's labels on at least D_MIN_AGREEMENT of its certain
   samples, and predict every switch within D_MAX_ERROR_SAMPLES. Needs an LED-off
   recording long enough for the whole burst (25 s from revision v3.3; 10 s LED-off
   recordings only cover 500 bps). With --ledoff-from S1=S2 (user decision 2026-12-05), a
   condition whose own LED-off recording is too short uses the 25 s LED-off recording of
   the same lamp, distance and rate from the named session (same room); the substitute
   and both orientations are reported.

Also reported, without a threshold: the same alignment on recordings with no LED light
reaching A0 (LED-off, blocked-light controls), whose correlation must stay at noise level;
this shows that the method does not create a burst where there is none.

Usage:
  python wavesync_label_validation.py --metadata META.csv [META.csv ...] \
      [--extra KEY ATTEMPT ...] --flicker idle|burst --out results.json
"""

import argparse
import csv
import json
from pathlib import Path

import numpy as np

from wavesync_labels import (
    align, burst_template, coarse_align, find_crossings, fit_line, flicker_fundamental,
    placed_template, remove_flicker, remove_flicker_through_burst, transmitted_bits,
    CLOCK_PRIOR_PPM, FLICKER_PASSES, START_PRIOR_S,
)

CONSTRAINED = False  # Set by --constrained (protocol revision v3.6).


def priors(tx_start_s):
    """Coarse-search limits for the constrained alignment, or (None, None)."""
    if not CONSTRAINED or tx_start_s is None:
        return None, None
    return (tx_start_s + START_PRIOR_S[0], tx_start_s + START_PRIOR_S[1]), CLOCK_PRIOR_PPM

# Frozen thresholds (revision v3.2). Do not change after seeing results.
A_REFERENCE_PPM = -321.5
A_TOLERANCE_PPM = 10.0
B_RANGE_MS = (13.536, 16.979)
C_MAX_SAMPLES = 0.5
D_MIN_AGREEMENT = 0.999
D_MAX_ERROR_SAMPLES = 0.5

RATE = 4000.0
CALIBRATION = (0.0, 0.75)
BITS, _ = transmitted_bits()
EDGES = np.array(np.flatnonzero(BITS != np.r_[0, BITS[:-1]]).tolist() + [BITS.size])
EDGE_RISING = np.r_[BITS[EDGES[:-1]] == 1, False]


def load(path):
    with open(path, encoding="utf-8") as file:
        return np.array([int(row["adc"]) for row in csv.DictReader(file)], dtype=float)


def cleaned_signal(adc, bit_rate, flicker, tx_start_s=None):
    """The label tool's flicker removal and coarse alignment, for either method."""
    window, clock = priors(tx_start_s)
    signal = remove_flicker(adc, RATE, CALIBRATION)
    start_s, bit_s, r = coarse_align(signal, RATE, BITS, bit_rate, window, clock)
    if flicker == "burst":
        fundamental = flicker_fundamental(adc, RATE)
        for _ in range(FLICKER_PASSES):
            led = placed_template(adc.size, RATE, BITS, start_s, bit_s)
            signal = remove_flicker_through_burst(adc, RATE, led, fundamental)
            start_s, bit_s, r = coarse_align(signal, RATE, BITS, bit_rate, window, clock)
    return signal, start_s, bit_s, r


def line_fit(adc, bit_rate, flicker, tx_start_s=None):
    signal, start_s, bit_s, r = cleaned_signal(adc, bit_rate, flicker, tx_start_s)
    template = burst_template(BITS, RATE, bit_s)
    window = signal[int(round(start_s * RATE)):][:template.size]
    low = float(np.median(window[template[:window.size] == 0]))
    high = float(np.median(window[template[:window.size] == 1]))
    crossings = find_crossings(signal, RATE, BITS, start_s, bit_s, low, high)
    rise, fall, slope, residual, _ = fit_line(crossings)
    return {"rise": rise, "fall": fall, "slope": slope, "r": r, "crossings": crossings,
            "residual_rms": float(np.sqrt(np.mean(residual ** 2))), "swing": high - low}


def edge_positions(fit):
    return np.where(EDGE_RISING, fit["rise"], fit["fall"]) + fit["slope"] * EDGES


def clock_ppm(fit, bit_rate):
    return (1 / bit_rate) / (fit["slope"] / RATE) * 1e6 - 1e6


def half_burst_difference(fit):
    middle = BITS.size / 2
    lines = []
    for part in ([c for c in fit["crossings"] if c[0] < middle],
                 [c for c in fit["crossings"] if c[0] >= middle]):
        rise, fall, slope, _, _ = fit_line(part)
        lines.append({"rise": rise, "fall": fall, "slope": slope})
    return float(np.max(np.abs(edge_positions(lines[0]) - edge_positions(lines[1]))))


def check_abc(row, flicker):
    rate = int(row["bit_rate_bps"])
    fit = line_fit(load(row["file"]), rate, flicker, tx_start(row))
    clock = clock_ppm(fit, rate)
    start_ms = ((fit["rise"] + fit["fall"]) / 2 / RATE - float(row["led_off_before_tx_start_s"])) * 1e3
    half = half_burst_difference(fit)
    result = {
        "key": row["key"], "attempt": row["attempt"], "status": row["status"],
        "swing_adc": round(fit["swing"], 1), "coarse_r": round(fit["r"], 4),
        "switches_found": f"{len(fit['crossings'])}/{EDGES.size}",
        "residual_rms_samples": round(fit["residual_rms"], 3),
        "A_clock_ppm": round(clock, 1),
        "A_pass": bool(abs(clock - A_REFERENCE_PPM) <= A_TOLERANCE_PPM),
        "B_start_minus_tx_report_ms": round(start_ms, 3),
        "B_pass": bool(B_RANGE_MS[0] <= start_ms <= B_RANGE_MS[1]),
        "C_half_burst_max_diff_samples": round(half, 3),
        "C_pass": bool(half < C_MAX_SAMPLES),
    }
    result["ABC_pass"] = result["A_pass"] and result["B_pass"] and result["C_pass"]
    return result


def burst_fits(strong_row, ledoff_row, crop_start_s=1.5):
    """True if the LED-off recording covers the strong recording's whole burst."""
    rate = int(strong_row["bit_rate_bps"])
    offset = int(crop_start_s * RATE)
    strong_size = int(float(strong_row["seconds"]) * RATE)
    ledoff_size = int(float(ledoff_row["seconds"]) * RATE)
    length = min(ledoff_size, strong_size - offset)
    burst_end = int((float(strong_row["led_off_before_tx_start_s"]) + 0.05) * RATE) +         burst_template(BITS, RATE, 1 / rate).size
    return offset + length >= burst_end


def check_d(strong_row, ledoff_row, target_swing, flicker, crop_start_s=1.5):
    rate = int(strong_row["bit_rate_bps"])
    strong = load(strong_row["file"])
    ledoff = load(ledoff_row["file"])
    offset = int(crop_start_s * RATE)
    length = min(ledoff.size, strong.size - offset)
    burst_end = int((float(strong_row["led_off_before_tx_start_s"]) + 0.05) * RATE) + \
        burst_template(BITS, RATE, 1 / rate).size
    if offset + length < burst_end:
        return {"D_status": "not run: the LED-off recording is too short for the whole burst",
                "ledoff_seconds": round(ledoff.size / RATE, 1)}
    tx = tx_start(strong_row)
    _, truth = align(strong, RATE, rate, CALIBRATION, flicker=flicker, tx_start_s=tx if CONSTRAINED else None)
    truth_fit = line_fit(strong, rate, flicker, tx)
    tx_synthetic = None if tx is None else tx - crop_start_s
    piece = strong[offset:offset + length]
    scale = target_swing / truth_fit["swing"]
    synthetic = np.rint(scale * (piece - piece[:int(CALIBRATION[1] * RATE)].mean()) + ledoff[:length])
    report, columns = align(synthetic, RATE, rate, CALIBRATION, flicker=flicker,
                            tx_start_s=tx_synthetic if CONSTRAINED else None)
    weak_fit = line_fit(synthetic, rate, flicker, tx_synthetic)
    true_label = truth["label_bit"][offset:offset + length]
    true_certain = truth["label_uncertain"][offset:offset + length] == 0
    true_index = truth["bit_index"][offset:offset + length]
    inside = (true_index >= 0) & (true_index < BITS.size) & true_certain
    agreement = float(np.mean(columns["label_bit"][inside] == true_label[inside]))
    error = float(np.max(np.abs(edge_positions(weak_fit) - (edge_positions(truth_fit) - offset))))
    return {
        "strong": strong_row["key"] + f" a{strong_row['attempt']}",
        "ledoff": ledoff_row["key"] + f" a{ledoff_row['attempt']}",
        "target_swing_adc": round(target_swing, 1), "scale": round(scale, 3),
        "label_agreement": round(agreement, 6), "max_switch_error_samples": round(error, 3),
        "rule_payloads_reproduced": report["payloads_reproduced"],
        "rule_residual_rms_samples": report["residual_rms_samples"],
        "D_pass": bool(agreement >= D_MIN_AGREEMENT and error < D_MAX_ERROR_SAMPLES),
        "ledoff_orientation": ledoff_row.get("orientation", ""),
        "strong_orientation": strong_row.get("orientation", ""),
    }


def tx_start(row):
    value = row.get("led_off_before_tx_start_s")
    return float(value) if value else None


def no_light(row, flicker):
    rate = int(row["bit_rate_bps"])
    adc = load(row["file"])
    if burst_template(BITS, RATE, 1 / rate).size >= adc.size:
        return {"key": row["key"], "attempt": row["attempt"],
                "coarse_r": None, "note": "recording shorter than one burst"}
    _, start_s, _, r = cleaned_signal(adc, rate, flicker, tx_start(row))
    return {"key": row["key"], "attempt": row["attempt"], "coarse_r": round(r, 4),
            "start_s": round(start_s, 3)}


def condition(row):
    return (row["session"], row["lamp"], row["ruler_distance_cm"], row["bit_rate_bps"])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--metadata", nargs="+", type=Path, required=True)
    parser.add_argument("--extra", nargs=2, action="append", default=[], metavar=("KEY", "ATTEMPT"),
                        help="also check this signal recording (e.g. a rejected test)")
    parser.add_argument("--no-light-extra", nargs=2, action="append", default=[], metavar=("KEY", "ATTEMPT"),
                        help="a recording known to have no LED light at A0")
    parser.add_argument("--flicker", choices=("idle", "burst"), default="idle")
    parser.add_argument("--ledoff-from", nargs="*", default=[], metavar="SESSION=OTHER",
                        help="use OTHER's same-lamp, same-room LED-off recording when SESSION's is too short")
    parser.add_argument("--constrained", action="store_true",
                        help="constrained alignment: transmitter start report and clock priors (v3.6)")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    global CONSTRAINED
    CONSTRAINED = args.constrained

    rows = []
    for path in args.metadata:
        with path.open(encoding="utf-8") as file:
            rows.extend(csv.DictReader(file))
    kept = [row for row in rows if row["status"] == "ok"]
    wanted = {tuple(item) for item in args.extra}
    signals = [row for row in kept if row["capture"] == "signal"] + \
        [row for row in rows if (row["key"], row["attempt"]) in wanted]
    results = {"method": "wavesync_label_validation.py (protocol revision v3.2)", "flicker": args.flicker,
               "constrained": args.constrained,
               "thresholds": {"A_reference_ppm": A_REFERENCE_PPM, "A_tolerance_ppm": A_TOLERANCE_PPM,
                              "B_range_ms": B_RANGE_MS, "C_max_samples": C_MAX_SAMPLES,
                              "D_min_agreement": D_MIN_AGREEMENT, "D_max_error_samples": D_MAX_ERROR_SAMPLES},
               "abc": [], "d": [], "no_light": []}
    mapping = dict(item.split("=", 1) for item in args.ledoff_from)
    results["ledoff_from"] = mapping
    swings = {}
    for row in signals:
        result = check_abc(row, args.flicker)
        results["abc"].append(result)
        if row["status"] == "ok":
            swings[condition(row)] = result["swing_adc"]
        print(json.dumps(result), flush=True)
    for cond, swing in swings.items():
        session, lamp, distance, rate = cond
        strong = [row for row in kept if row["capture"] == "signal" and row["session"] == session
                  and row["lamp"] == lamp and row["ruler_distance_cm"] == "10" and row["bit_rate_bps"] == rate
                  and "check-" not in row["key"]]
        ledoff = [row for row in kept if row["capture"] == "led_off" and condition(row) == cond]
        substitute = None
        if strong and ledoff and not burst_fits(strong[-1], ledoff[-1]) and session in mapping:
            other = (mapping[session], lamp, distance, rate)
            room = ledoff[-1].get("room", "")
            candidates = [row for row in kept if row["capture"] == "led_off" and condition(row) == other
                          and row.get("room", "") == room and burst_fits(strong[-1], row)]
            if candidates:
                substitute = candidates[-1]
        if not strong or not ledoff:
            outcome = {"D_status": "not run: no 10 cm signal or no LED-off recording"}
        else:
            outcome = check_d(strong[-1], substitute or ledoff[-1], swing, args.flicker)
            if substitute:
                outcome["ledoff_substituted_from_session"] = mapping[session]
        outcome = {"condition": "|".join(cond), **outcome}
        results["d"].append(outcome)
        print(json.dumps(outcome), flush=True)
    dark = [row for row in kept if row["capture"] in ("led_off", "blocked_light")] + \
        [row for row in rows if (row["key"], row["attempt"]) in {tuple(i) for i in args.no_light_extra}]
    for row in dark:
        outcome = no_light(row, args.flicker)
        results["no_light"].append(outcome)
        print(json.dumps(outcome), flush=True)
    args.out.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
