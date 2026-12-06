"""Make the website's figures from committed WaveSync results.

    python website/make_figures.py              # plots from committed files only
    python website/make_figures.py --extract    # first re-cut the raw-trace excerpts
                                                # (needs the raw captures outside Git)

Inputs (all committed): wavesync_classical.json, wavesync_stress.json,
wavesync_uno_feasibility.json and website/data/trace_excerpts.csv.
The trace excerpts are short, unmodified slices of real pilot captures; --extract
rebuilds them from the raw CSV files listed in EXCERPTS.
"""
import argparse
import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "website" / "static" / "plots"
EXCERPT_CSV = ROOT / "website" / "data" / "trace_excerpts.csv"

# Colours: categorical slots 1-4 of the reference palette (light mode), text inks.
C1, C2, C3, C4 = "#257de0", "#f47230", "#00b894", "#6a4ce2"
INK, INK2, GRID = "#191919", "#666666", "#e4e4e4"

# name, raw capture, start (s), length (s). LED-off slices come from the LED-off recording
# of the same condition; signal slices are taken 1.5 s into the burst (burst starts ~2.52 s).
EXCERPTS = [
    ("L2 table lamp, LED off (S2, 10 cm)", "C:/Users/Binay/WaveSync_pilot_data/S2/S2_L2-table_10cm_500bps_two_uno_led_off_a1.csv", 0.10, 0.06),
    ("L1 tube light, LED off (S2, 10 cm)", "C:/Users/Binay/WaveSync_pilot_data/S2/S2_L1-CFL_10cm_500bps_two_uno_led_off_a1.csv", 0.10, 0.06),
    ("L3 Philips 18 W LED bulb, LED off (E1, 10 cm)", "C:/Users/Binay/WaveSync_L3_data/E1/E1_L3-Philips18W_10cm_500bps_two_uno_led_off_a1.csv", 0.10, 0.06),
    ("L2 table lamp, 500 bps signal (S2, 10 cm)", "C:/Users/Binay/WaveSync_pilot_data/S2/S2_L2-table_10cm_500bps_two_uno_signal_a1.csv", 4.00, 0.06),
    ("L3 Philips 18 W LED bulb, 500 bps signal (E1, 20 cm)", "C:/Users/Binay/WaveSync_L3_data/E1/E1_L3-Philips18W_20cm_500bps_two_uno_signal_a1.csv", 4.00, 0.06),
]

RECEIVERS = ["fixed threshold", "adaptive midpoint", "adaptive bit average", "idle two-tone", "through-burst harmonic"]


def style(ax, title=None):
    ax.set_facecolor("white")
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(INK2)
    ax.tick_params(colors=INK2, labelsize=9)
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    if title:
        ax.set_title(title, loc="left", fontsize=10, color=INK)


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / name, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print("wrote", (OUT / name).relative_to(ROOT))


def extract():
    rows = []
    for name, path, start, length in EXCERPTS:
        with open(path, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                t = int(r["time_us"]) / 1e6
                if start <= t < start + length:
                    rows.append({"excerpt": name, "source_file": Path(path).name,
                                 "time_s": f"{t:.6f}", "adc": r["adc"]})
                elif t >= start + length:
                    break
    EXCERPT_CSV.parent.mkdir(parents=True, exist_ok=True)
    with open(EXCERPT_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["excerpt", "source_file", "time_s", "adc"])
        w.writeheader()
        w.writerows(rows)
    print("wrote", EXCERPT_CSV.relative_to(ROOT), len(rows), "rows")


def load_excerpts():
    data = {}
    with open(EXCERPT_CSV, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            d = data.setdefault(r["excerpt"], ([], []))
            d[0].append(float(r["time_s"]))
            d[1].append(int(r["adc"]))
    return data


def fig_traces():
    data = load_excerpts()
    names = [e[0] for e in EXCERPTS]
    # Interference only (LED off): same y-span so the flicker sizes compare directly.
    fig, axes = plt.subplots(3, 1, figsize=(7.5, 6.0), sharex=True)
    for ax, name in zip(axes, names[:3]):
        t, a = data[name]
        t0 = t[0]
        ax.plot([(x - t0) * 1000 for x in t], a, color=C1, linewidth=1.6)
        mid = (max(a) + min(a)) / 2
        ax.set_ylim(mid - 70, mid + 70)
        style(ax, f"{name}: {max(a) - min(a)} counts peak-to-peak in this slice")
        ax.set_ylabel("ADC counts", color=INK2, fontsize=9)
    axes[-1].set_xlabel("time (ms), real recording, 4,000 samples/s", color=INK2, fontsize=9)
    fig.suptitle("Room light on the sensor with the transmitter LED off (real pilot data)",
                 x=0.01, ha="left", fontsize=11, color=INK)
    fig.tight_layout()
    save(fig, "flicker_traces.png")

    fig, axes = plt.subplots(2, 1, figsize=(7.5, 4.4), sharex=True)
    for ax, name in zip(axes, names[3:]):
        t, a = data[name]
        t0 = t[0]
        ax.plot([(x - t0) * 1000 for x in t], a, color=C1, linewidth=1.4)
        style(ax, name)
        ax.set_ylabel("ADC counts", color=INK2, fontsize=9)
    axes[-1].set_xlabel("time (ms), real recording; one bit = 2 ms = 8 samples", color=INK2, fontsize=9)
    fig.suptitle("The LED signal with the lamp's flicker on top (real pilot data)",
                 x=0.01, ha="left", fontsize=11, color=INK)
    fig.tight_layout()
    save(fig, "signal_traces.png")


def fig_results():
    d = json.loads((ROOT / "wavesync_classical.json").read_text(encoding="utf-8"))
    res = d["results"]
    series = [("adaptive bit average", C2, "s"), ("idle two-tone", C3, "^"), ("through-burst harmonic", C1, "o")]
    fig, axes = plt.subplots(1, 2, figsize=(9.5, 3.9), sharey=True)
    for ax, level, title in ((axes[0], "level_a", "Level (a): same timing for every receiver"),
                             (axes[1], "level_b", "Level (b): each receiver finds its own timing")):
        for name, col, mk in series:
            xs, ys = [], []
            for r in res:
                if name in r[level]:
                    xs.append(float(r["swing_to_flicker_ratio"]))
                    ys.append(r[level][name]["correct_frames"])
            ax.scatter(xs, ys, s=46, color=col, marker=mk, edgecolors="white", linewidths=1.2,
                       label=name, zorder=3)
        ax.set_xscale("log")
        ax.axvline(1.0, color=INK2, linewidth=1, linestyle="--")
        ax.text(1.03, 1, "swing = flicker", color=INK2, fontsize=8, va="bottom")
        ax.set_ylim(-1, 25.5)
        ax.set_xlabel("LED swing / lamp flicker (log scale)", color=INK2, fontsize=9)
        style(ax, title)
    axes[0].set_ylabel("correct frames (of 24)", color=INK2, fontsize=9)
    axes[1].legend(frameon=False, fontsize=8, loc="lower right")
    fig.suptitle("Real pilot recordings: 25 recordings x 24 frames (Phase 3)", x=0.01, ha="left",
                 fontsize=11, color=INK)
    fig.tight_layout()
    save(fig, "results_vs_ratio.png")

    fig, ax = plt.subplots(figsize=(7.5, 3.2))
    tot = {lvl: {n: sum(r[lvl][n]["correct_frames"] for r in res if n in r[lvl]) for n in RECEIVERS}
           for lvl in ("level_a", "level_b")}
    y = list(range(len(RECEIVERS)))[::-1]
    h = 0.36
    ax.barh([v + h / 2 for v in y], [tot["level_a"][n] for n in RECEIVERS], height=h - 0.04,
            color=C1, label="level (a)")
    lb = [tot["level_b"][n] if any(n in r["level_b"] for r in res) else 0 for n in RECEIVERS]
    ax.barh([v - h / 2 for v in y], lb, height=h - 0.04, color=C2, label="level (b)")
    for v, n, b in zip(y, RECEIVERS, lb):
        ax.text(tot["level_a"][n] + 4, v + h / 2, str(tot["level_a"][n]), va="center", fontsize=8, color=INK)
        ax.text((b or 0) + 4, v - h / 2, str(b) if b else "level (b) not run (level (a) only)", va="center", fontsize=8, color=INK)
    ax.set_yticks(y)
    ax.set_yticklabels(RECEIVERS, color=INK, fontsize=9)
    ax.set_xlim(0, 660)
    ax.axvline(600, color=INK2, linewidth=1, linestyle="--")
    ax.set_xlabel("correct frames out of 600", color=INK2, fontsize=9)
    style(ax, "Correct frames over all 25 pilot recordings (real data)")
    ax.grid(axis="y", visible=False)
    ax.legend(frameon=False, fontsize=8, loc="lower right", bbox_to_anchor=(1.0, 1.0), ncol=2)
    fig.tight_layout()
    save(fig, "totals.png")


def fig_stress():
    d = json.loads((ROOT / "wavesync_stress.json").read_text(encoding="utf-8"))
    rx = [("idle two-tone", C3, "^"), ("through-burst harmonic", C1, "o"),
          ("streaming 10 harmonics", C2, "s"), ("streaming 5 harmonics, alternate (Uno)", C4, "D")]
    backs = [("L1 tube 10 cm", 500), ("L3 Philips 10 cm", 500), ("L3 Philips 20 cm", 250), ("L3+L4 mix 10 cm", 500)]
    fig, axes = plt.subplots(1, 4, figsize=(11.5, 3.4), sharey=True)
    for ax, (bg, rate) in zip(axes, backs):
        cases = sorted([c for c in d["results"] if c["scenario"] == "ratio" and c["background"] == bg
                        and c["rate"] == rate], key=lambda c: c["ratio"])
        for name, col, mk in rx:
            key = f"{name} | a"
            ax.plot([c["ratio"] for c in cases], [c["results"][key]["correct_frames"] for c in cases],
                    color=col, marker=mk, markersize=6, linewidth=2, label=name)
        ax.set_xlabel("swing / flicker", color=INK2, fontsize=9)
        ax.set_ylim(-1, 25.5)
        style(ax, f"{bg}, {rate} bps")
    axes[0].set_ylabel("correct frames (of 24), level (a)", color=INK2, fontsize=9)
    axes[0].legend(frameon=False, fontsize=7.5, loc="lower right")
    fig.suptitle("SEMI-SYNTHETIC stress test: real LED-off backgrounds + a scaled real LED burst",
                 x=0.01, ha="left", fontsize=11, color=INK)
    fig.tight_layout()
    save(fig, "stress_ratio.png")


def fig_uno():
    d = json.loads((ROOT / "wavesync_uno_feasibility.json").read_text(encoding="utf-8"))
    sr = d["streaming_receiver"]
    rows = [("10 harmonics, every update", sr["NH=10 split=1 spb=8"]),
            ("10 harmonics, alternate", sr["NH=10 split=2 spb=8"]),
            ("6 harmonics, every update", sr["NH=6 split=1 spb=8"]),
            ("6 harmonics, alternate", sr["NH=6 split=2 spb=8"]),
            ("5 harmonics, alternate", sr["NH=5 split=2 spb=8"]),
            ("4 harmonics, alternate", sr["NH=4 split=2 spb=8"])]
    budget = d["budget"]["cycles_per_sample"]
    fig, ax = plt.subplots(figsize=(7.5, 3.2))
    y = list(range(len(rows)))[::-1]
    vals = [r[1]["cycles_per_sample_mean"] for r in rows]
    ax.barh(y, vals, height=0.6, color=[C2 if v > budget else C1 for v in vals])
    for v, val in zip(y, vals):
        ax.text(val + 80, v, f"{val:,.0f}" + ("  (over budget)" if val > budget else ""),
                va="center", fontsize=8, color=INK)
    ax.axvline(budget, color=INK, linewidth=1.2, linestyle="--")
    ax.text(budget + 60, 0.5, "budget: 4,000 cycles per sample", fontsize=8, color=INK, va="center")
    ax.set_yticks(y)
    ax.set_yticklabels([r[0] for r in rows], fontsize=9, color=INK)
    ax.set_xlim(0, 8400)
    ax.set_xlabel("mean CPU cycles per sample at 500 bps (SIMULATED, not measured on a board)",
                  color=INK2, fontsize=9)
    style(ax, "SIMULATED: streaming receiver on the ATmega328P (16 MHz, 4,000 samples/s)")
    ax.grid(axis="y", visible=False)
    fig.tight_layout()
    save(fig, "uno_cycles.png")

    ml = d["ml_inference_per_bit"]
    rows = [("MLP, 500 bps", ml["MLP 500 bps (L=12)"]["cycles_per_sample_mean"], d["budget"]["cycles_per_bit_500bps"]),
            ("CNN, 500 bps", ml["CNN centre-only 500 bps (L=12,k=5)"]["cycles_per_sample_mean"], d["budget"]["cycles_per_bit_500bps"]),
            ("MLP, 250 bps", ml["MLP 250 bps (L=24)"]["cycles_per_sample_mean"], d["budget"]["cycles_per_bit_250bps"]),
            ("CNN, 250 bps", ml["CNN centre-only 250 bps (L=24,k=9)"]["cycles_per_sample_mean"], d["budget"]["cycles_per_bit_250bps"])]
    fig, ax = plt.subplots(figsize=(7.5, 2.8))
    y = list(range(len(rows)))[::-1]
    ax.barh(y, [r[1] for r in rows], height=0.6, color=[C2 if r[1] > r[2] else C1 for r in rows])
    for v, (n, val, b) in zip(y, rows):
        ax.plot([b, b], [v - 0.38, v + 0.38], color=INK, linewidth=2)
        ax.text(max(val, b) + 1500, v, f"{val:,.0f} of {b:,} per bit" + (" (over)" if val > b else ""),
                va="center", fontsize=8, color=INK)
    ax.set_yticks(y)
    ax.set_yticklabels([r[0] for r in rows], fontsize=9, color=INK)
    ax.set_xlim(0, 160000)
    ax.set_xlabel("CPU cycles per bit decision (SIMULATED; black tick = the bit's whole time budget)",
                  color=INK2, fontsize=9)
    style(ax, "SIMULATED: tiny AI models in plain C int8 (unoptimised, placeholder weights)")
    ax.grid(axis="y", visible=False)
    fig.tight_layout()
    save(fig, "uno_ml.png")


def fig_compare():
    """Hard recording: raw samples (normal receiver) vs flicker-removed samples (improved receiver)."""
    d = json.loads((ROOT / "website" / "data" / "comparison.json").read_text(encoding="utf-8"))
    c = d["cases"]["hard"]
    t = c["trace"]
    spb, b0, start = t["samples_per_bit"], t["first_bit_sample"], t["first_payload_bit"]
    n = len(t["sent"])
    xs = [(i - b0) / spb + start for i in range(len(t["raw"]))]
    wrong = [start + i for i in range(n) if t["fixed"][i] != t["sent"][i]]
    fig, axes = plt.subplots(2, 1, figsize=(9.6, 5.4), sharex=True)
    panels = [(axes[0], t["raw"], t["fixed_threshold"], t["fixed"],
               f"Normal receiver (fixed threshold): raw samples - {len(wrong)} of these {n} bits wrong"),
              (axes[1], t["cleaned"], t["cleaned_threshold"], t["harmonic"],
               "Improved classical receiver: lamp flicker removed first - 0 of these bits wrong")]
    for ax, sig, thr, dec, title in panels:
        style(ax, title)
        for i, bit in enumerate(t["sent"]):
            if bit:
                ax.axvspan(start + i, start + i + 1, color="#eef3fb", linewidth=0)
        for i in range(n):
            if dec[i] != t["sent"][i]:
                ax.axvspan(start + i, start + i + 1, color=C2, alpha=0.28, linewidth=0)
        ax.plot(xs, sig, color=C1, linewidth=1.5)
        ax.axhline(thr, color=INK, linewidth=1.1, linestyle="--")
        ax.text(start + n + 0.3, thr, "threshold", fontsize=8, color=INK, va="center")
        ax.set_ylabel("ADC counts", color=INK2, fontsize=9)
        ax.set_xlim(start, start + n)
    # Centre samples are what the fixed-threshold receiver compares.
    cx = [start + i + 0.5 for i in range(n)]
    cy = [t["raw"][min(int(round(b0 + spb * (i + 0.5))), len(t["raw"]) - 1)] for i in range(n)]
    axes[0].scatter(cx, cy, s=22, color=INK, zorder=3)
    from matplotlib.patches import Patch
    axes[0].legend(handles=[Patch(color="#eef3fb", label="LED sent 1"),
                            Patch(color=C2, alpha=0.28, label="bit decided wrong")],
                   loc="upper right", fontsize=8, frameon=False, ncol=2, bbox_to_anchor=(1, 1.22))
    axes[1].set_xlabel(f"payload bit number in frame {c['example']['frame']} (one bit = 2 ms); "
                       f"real recording {c['session']} L3 LED bulb, {int(c['distance_cm'])} cm, {int(c['bit_rate'])} bps",
                       color=INK2, fontsize=9)
    fig.tight_layout()
    save(fig, "compare_trace.png")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--extract", action="store_true", help="re-cut the trace excerpts from raw captures")
    args = ap.parse_args()
    if args.extract:
        extract()
    fig_traces()
    fig_results()
    fig_stress()
    fig_uno()
    fig_compare()


if __name__ == "__main__":
    main()
