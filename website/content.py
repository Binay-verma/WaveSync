"""Numbers shown on the website, read from the committed result files.

Nothing here is typed in by hand except text; every table value comes from one of:
wavesync_classical.json, wavesync_swing_flicker_summary.csv, wavesync_stress.json,
wavesync_uno_feasibility.json, wavesync_ml_pipeline_check.json, wavesync_progress.json.
"""
import csv
import json
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

RECEIVERS = ["fixed threshold", "adaptive midpoint", "adaptive bit average", "idle two-tone",
             "through-burst harmonic"]

LAMP_NAMES = {"L1-CFL": "L1 tube light", "L2-table": "L2 table lamp", "L3-Philips18W": "L3 Philips 18 W LED bulb"}

# Team shown on the References page (name only). The section is hidden while empty.
TEAM = []
# Acknowledgements shown on the Team page (one line each). The section is hidden while empty.
ACKNOWLEDGEMENTS = []


def _json(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def classical():
    d = _json("wavesync_classical.json")
    res = d["results"]
    totals = {}
    for lvl in ("level_a", "level_b"):
        totals[lvl] = {}
        for n in RECEIVERS:
            rows = [r[lvl][n] for r in res if n in r[lvl]]
            if rows:
                totals[lvl][n] = {"correct": sum(x["correct_frames"] for x in rows),
                                  "bit_errors": sum(x["bit_errors"] for x in rows),
                                  "frames": 24 * len(rows)}
    # Per-condition table (lamp, distance, rate), sessions in recording order.
    groups = {}
    for r in res:
        key = (r["lamp"], int(r["distance_cm"]), int(r["bit_rate"]))
        groups.setdefault(key, []).append(r)
    order = sorted(groups, key=lambda k: (k[0], k[1], -k[2]))
    table = []
    for k in order:
        rs = groups[k]
        row = {"lamp": LAMP_NAMES.get(k[0], k[0]), "room": rs[0]["room"], "cm": k[1], "bps": k[2],
               "sessions": ", ".join(r["session"] for r in rs),
               "ratios": ", ".join(f'{float(r["swing_to_flicker_ratio"]):.2f}' for r in rs),
               "a": {n: ", ".join(str(r["level_a"][n]["correct_frames"]) for r in rs) for n in RECEIVERS},
               "b": {n: ", ".join(str(r["level_b"][n]["correct_frames"]) for r in rs)
                     for n in RECEIVERS if n in rs[0]["level_b"]}}
        table.append(row)
    return {"recordings": len(res), "frames": 24 * len(res), "totals": totals, "table": table,
            "level_b_receivers": [n for n in RECEIVERS if n in totals["level_b"]],
            "excluded_burst": d["excluded_by_condition"]["burst"],
            "excluded_idle": d["excluded_by_condition"]["idle"],
            "reproduces_intake": d["level_b_idle_two_tone_reproduces_intake"]}


@lru_cache(maxsize=None)
def failure_rows():
    """Failure attribution table, parsed from the committed Phase 3 report."""
    rows = []
    lines = (ROOT / "wavesync_classical.md").read_text(encoding="utf-8").splitlines()
    i = lines.index("## Failure attribution (frames per recording)")
    for ln in lines[i + 4:]:  # skip blank line, header and separator
        if not ln.startswith("| "):
            break
        # Recording ids contain '|', so split from the right.
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        rid = "|".join(cells[:-5])
        ratio, acq, changing, still, clip = cells[-5:]
        rows.append({"recording": rid, "ratio": ratio, "acquisition": acq, "changing": changing,
                     "still_wrong": still, "clipped": clip})
    return rows


@lru_cache(maxsize=None)
def swing_rows():
    with open(ROOT / "wavesync_swing_flicker_summary.csv", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f)]
    out = []
    for r in rows:
        out.append({"session": r["session"], "lamp": LAMP_NAMES.get(r["lamp"], r["lamp"]), "room": r["room"],
                    "cm": r["ruler_distance_cm"], "bps": r["bit_rate_bps"], "status": r["status"],
                    "check": r["check"], "swing": r["led_swing_adc"], "flicker": r["flicker_peak_to_peak_adc"],
                    "ratio": r["swing_to_flicker_ratio"], "correct": r["correct_frames"]})
    out.sort(key=lambda r: float(r["ratio"]))
    return out


def flicker_ranges():
    """Flicker peak-to-peak and swing ranges per lamp over kept recordings."""
    res = {}
    for r in swing_rows():
        if r["status"] != "ok":
            continue
        d = res.setdefault(r["lamp"], {"flicker": [], "swing": []})
        d["flicker"].append(float(r["flicker"]))
        d["swing"].append(float(r["swing"]))
    return {k: {"flicker": (min(v["flicker"]), max(v["flicker"])), "swing": (min(v["swing"]), max(v["swing"]))}
            for k, v in res.items()}


@lru_cache(maxsize=None)
def uno():
    d = _json("wavesync_uno_feasibility.json")
    sr = d["streaming_receiver"]
    variants = [("10 harmonics, every update", "NH=10 split=1 spb=8", "NH=10", "NH=10 split=1"),
                ("10 harmonics, alternate updates", "NH=10 split=2 spb=8", "NH=10", "NH=10 split=2"),
                ("6 harmonics, every update", "NH=6 split=1 spb=8", "NH=6", "NH=6 split=1"),
                ("6 harmonics, alternate updates", "NH=6 split=2 spb=8", "NH=6", "NH=6 split=2"),
                ("5 harmonics, alternate updates", "NH=5 split=2 spb=8", "NH=5", "NH=5 split=2"),
                ("4 harmonics, alternate updates", "NH=4 split=2 spb=8", "NH=4", "NH=4 split=2")]
    rows = []
    for label, key, size_key, dec_key in variants:
        s = sr[key]
        size = d["receiver_only_build"][size_key]
        rows.append({"label": label, "mean": round(s["cycles_per_sample_mean"]), "max": s["cycles_per_sample_max"],
                     "fits": s["cycles_per_sample_mean"] + d["budget"]["sampling_isr_cycles_per_sample_estimate"]
                     < d["budget"]["cycles_per_sample"],
                     "flash": size["text"], "ram": size["bss_data"], "stack": s["stack_bytes_inside_call"],
                     "real": d["decoding_on_real_recordings"][dec_key]})
    ml = d["ml_inference_per_bit"]
    mlrows = []
    for label, key, size_key, bkey in [("MLP, 500 bps", "MLP 500 bps (L=12)", "MLP 500", "cycles_per_bit_500bps"),
                                       ("MLP, 250 bps", "MLP 250 bps (L=24)", "MLP 250", "cycles_per_bit_250bps"),
                                       ("CNN, 500 bps", "CNN centre-only 500 bps (L=12,k=5)", "CNN 500", "cycles_per_bit_500bps"),
                                       ("CNN, 250 bps", "CNN centre-only 250 bps (L=24,k=9)", "CNN 250", "cycles_per_bit_250bps")]:
        mlrows.append({"label": label, "cycles": round(ml[key]["cycles_per_sample_mean"]),
                       "budget": d["budget"][bkey], "flash": ml["sizes"][size_key]["text"],
                       "ram": ml["sizes"][size_key]["bss"]})
    s250 = d["streaming_receiver_250bps"]["NH=5 split=2 spb=16"]
    return {"budget": d["budget"], "rows": rows, "ml": mlrows, "eq": d["equivalence_check"],
            "sketch": d["uno_sketch_compile"], "cycles_250": round(s250["cycles_per_sample_mean"]),
            "design_history": d["design_history"]}


@lru_cache(maxsize=None)
def ml_check():
    d = _json("wavesync_ml_pipeline_check.json")
    m = d["by_rate"]["500"]["models"]
    return {"status": d["status"], "mlp_params": m["mlp"]["parameters"], "cnn_params": m["cnn"]["parameters"],
            "train": ", ".join(d["train_sessions"]), "test": ", ".join(d["test_sessions"])}


@lru_cache(maxsize=None)
def progress():
    d = _json("wavesync_progress.json")
    p2 = d["phases"][2]
    return {"review": p2["pilot_review"], "label_method": p2["label_method"], "limitations": p2["limitations"],
            "phases": [(p.get("name"), p.get("status")) for p in d["phases"]]}


@lru_cache(maxsize=None)
def stress():
    d = _json("wavesync_stress.json")
    by = {}
    for c in d["results"]:
        by.setdefault(c["scenario"], []).append(c)
    return {"cases": len(d["results"]), "scenarios": {k: len(v) for k, v in by.items()}}


COMPARE = {"normal": "fixed threshold", "phase1": "adaptive midpoint", "improved": "through-burst harmonic"}


@lru_cache(maxsize=None)
def compare():
    """Normal vs improved receiver: totals split into hard / other recordings, and the
    per-frame extract of two recordings (website/data/comparison.json, from make_comparison.py)."""
    res = _json("wavesync_classical.json")["results"]
    hard = [r for r in res if r["lamp"] == "L3-Philips18W" and int(r["distance_cm"]) == 20]
    other = [r for r in res if r not in hard]
    rows = []
    for role, name in COMPARE.items():
        def total(rs):
            return sum(r["level_a"][name]["correct_frames"] for r in rs)
        rows.append({"role": role, "name": name, "all": total(res), "hard": total(hard), "other": total(other)})
    ext = json.loads((ROOT / "website" / "data" / "comparison.json").read_text(encoding="utf-8"))
    cases = {}
    for key, c in ext["cases"].items():
        ex = c["example"]
        bits = []
        for i, sent in enumerate(ex["sent"]):
            bits.append({"sent": sent, "normal": ex["decided"][COMPARE["normal"]][i],
                         "improved": ex["decided"][COMPARE["improved"]][i]})
        cases[key] = {"lamp": LAMP_NAMES.get(c["lamp"], c["lamp"]), "session": c["session"],
                      "cm": int(float(c["distance_cm"])), "bps": int(c["bit_rate"]),
                      "ratio": f'{float(c["ratio"]):.2f}',
                      "frames": {role: c["errors_per_frame"][name] for role, name in COMPARE.items()},
                      "frame": ex["frame"], "bits": bits,
                      "wrong": {role: sum(1 for b in bits if b[role] != b["sent"]) for role in ("normal", "improved")}}
    return {"rows": rows, "frames_all": 24 * len(res), "frames_hard": 24 * len(hard),
            "frames_other": 24 * len(other), "n_hard": len(hard), "n_other": len(other), "cases": cases}


def all_context():
    return {"classical": classical(), "failures": failure_rows(), "swing": swing_rows(),
            "flicker_ranges": flicker_ranges(), "uno": uno(), "ml": ml_check(), "progress": progress(),
            "stress": stress(), "compare": compare(), "receivers": RECEIVERS, "team": TEAM,
            "acknowledgements": ACKNOWLEDGEMENTS}
