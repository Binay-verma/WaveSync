"""Does the through-burst flicker method (--flicker burst) leave strong recordings' labels unchanged?

Step (1) of the user's decision of 2026-12-05: the burst method is applied to all recordings
only if it passes the semi-synthetic test (check D, frozen thresholds, in
wavesync_label_validation_burst.json) and leaves the labels of strong recordings unchanged.

Strong recording: a kept two-Uno signal recording whose labels from the approved method
(--flicker idle) reproduce all 24 payloads and pass checks A, B and C.

Unchanged, using check D's frozen thresholds (no new threshold): on the samples both methods
mark certain, the two label sets agree on at least D_MIN_AGREEMENT of them, and every LED
switch time from the two fitted lines differs by less than D_MAX_ERROR_SAMPLES.

Usage:
  python wavesync_label_method_check.py --metadata META.csv [...] --idle-results IDLE.json \
      --out wavesync_label_method_check.json
"""

import argparse
import csv
import json
from pathlib import Path

import numpy as np

from wavesync_label_validation import (
    CALIBRATION, D_MAX_ERROR_SAMPLES, D_MIN_AGREEMENT, RATE, edge_positions, line_fit, load,
)
from wavesync_labels import align


def compare(row):
    rate = int(row["bit_rate_bps"])
    adc = load(row["file"])
    reports, columns, fits = {}, {}, {}
    for method in ("idle", "burst"):
        reports[method], columns[method] = align(adc, RATE, rate, CALIBRATION, flicker=method)
        fits[method] = line_fit(adc, rate, method)
    both_certain = (columns["idle"]["label_uncertain"] == 0) & (columns["burst"]["label_uncertain"] == 0)
    inside = (columns["idle"]["bit_index"] >= 0) & (columns["idle"]["bit_index"] < 4032) & both_certain
    agreement = float(np.mean(columns["idle"]["label_bit"][inside] == columns["burst"]["label_bit"][inside]))
    shift = float(np.max(np.abs(edge_positions(fits["idle"]) - edge_positions(fits["burst"]))))
    return {
        "key": row["key"], "attempt": row["attempt"],
        "label_agreement": round(agreement, 6), "max_switch_difference_samples": round(shift, 3),
        "payloads": {m: reports[m]["payloads_reproduced"] for m in reports},
        "residual_rms_samples": {m: reports[m]["residual_rms_samples"] for m in reports},
        "clock_ppm": {m: reports[m]["transmitter_clock_error_ppm"] for m in reports},
        "unchanged": bool(agreement >= D_MIN_AGREEMENT and shift < D_MAX_ERROR_SAMPLES),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--metadata", nargs="+", type=Path, required=True)
    parser.add_argument("--idle-results", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = []
    for path in args.metadata:
        with path.open(encoding="utf-8") as file:
            rows.extend(csv.DictReader(file))
    idle = json.loads(args.idle_results.read_text(encoding="utf-8"))
    assert idle["flicker"] == "idle"
    strong_ids = {(r["key"], r["attempt"]) for r in idle["abc"]
                  if r["status"] == "ok" and r["ABC_pass"]}
    results = []
    for row in rows:
        if (row["key"], row["attempt"]) not in strong_ids:
            continue
        outcome = compare(row)
        if outcome["payloads"]["idle"] != 24:
            continue  # Not strong: the approved method does not reproduce every payload.
        results.append(outcome)
        print(json.dumps(outcome), flush=True)
    summary = {"strong_recordings": len(results), "unchanged": sum(r["unchanged"] for r in results),
               "thresholds": {"min_agreement": D_MIN_AGREEMENT, "max_switch_difference_samples": D_MAX_ERROR_SAMPLES},
               "results": results}
    args.out.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
