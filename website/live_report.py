"""Report for one live comparison run, written automatically after Stop.

save_run() keeps everything the page showed, for the whole run, in a folder outside Git
(C:/Users/Binay/WaveSync_live/runs/<run id>):
  samples.npz  raw ADC samples and what each receiver compared with its threshold (its residual);
  run.json     every frame sent: time, text sent, and for each receiver the bits it decided
               (or "not found"), plus the LED signal, lamp flicker and ratio every 0.25 s.
build() turns that into report.json and figures, shown by the site at /live-reports/<run id>.

Everything in the report is measured in that run. The ratio (LED signal / lamp flicker) is the
improved receiver's own estimate: its tracked LED level divided by the peak-to-peak of the
flicker model it removed over the last 0.25 s.
"""
import json
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

from live_stream import FRAME_SAMPLES, RECEIVERS, SPB, bits_text  # noqa: E402

C1, C2 = "#257de0", "#f47230"
GREEN, RED, GREY = "#1e8e3e", "#c62828", "#c9c9c9"
INK, INK2, GRID = "#191919", "#666666", "#e4e4e4"
BUCKETS = [(0, 0.75), (0.75, 1.0), (1.0, 1.5), (1.5, 2.0), (2.0, 4.0), (4.0, None)]
PAYLOAD_OFFSET = 32 * SPB          # samples from the first preamble sample to the first payload sample
LABEL = {"normal": "Normal (flicker not removed)", "improved": "Improved (flicker removed)"}


# ---------------------------------------------------------------- saving
def save_run(live, run_dir):
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    with live.lock:
        raw = np.concatenate(live.rec["raw"]) if live.rec["raw"] else np.zeros(0, np.uint16)
        res = {r: (np.concatenate(live.rec[r]) if live.rec[r] else np.zeros(0, np.int16)) for r in RECEIVERS}
        n0, s0 = live.scorer.anchor
        last = live.scorer._place(live.n) - 2
        frames = []
        for idx in range(0, last + 1):
            sent = live.book.bits(idx)
            start = s0 + (idx - n0) * FRAME_SAMPLES
            row = {"frame": idx, "start": int(start), "t": round(start / 4000, 3),
                   "sent_text": live.book.text(idx),
                   "sent_bits": np.packbits(sent.astype(np.uint8)).tobytes().hex()}
            got = live.scorer.results.get(idx, {})
            for r in RECEIVERS:
                if r not in got:
                    row[r] = None
                else:
                    wrong, payload, dstart, bits = got[r]
                    row[r] = {"wrong": int(wrong), "start": int(dstart), "text": bits_text(payload),
                              "wrong_positions": [int(i) for i in np.flatnonzero(bits != sent)],
                              "bits": np.packbits(bits.astype(np.uint8)).tobytes().hex()}
            frames.append(row)
        meta = {"started": live.started, "lux": live.lux, "led_off_s": live.tx_led_off_s,
                "go_sample": live.go_sample, "samples": int(live.n), "seconds": round(live.n / 4000, 2),
                "error": live.error, "texts": live.book.changes, "tx_lines": live.tx_lines,
                "led_off_confirmed": live.led_off_confirmed,
                "receivers": {"normal": "ws_stream.h, 0 mains harmonics (flicker removal off)",
                              "improved": "ws_stream.h, 10 mains harmonics (flicker removed)"}}
        hist = list(live.hist)
    np.savez_compressed(run_dir / "samples.npz", raw=raw, normal=res["normal"], improved=res["improved"])
    (run_dir / "run.json").write_text(json.dumps({"meta": meta, "frames": frames, "hist": hist}, indent=0),
                                      encoding="utf-8")


# ---------------------------------------------------------------- analysis
def status(cell):
    if cell is None:
        return "missed"
    return "ok" if cell["wrong"] == 0 else "bad"


def ratio_at(hist, t):
    pts = [h for h in hist if h["ratio"] is not None]
    if not pts:
        return None
    return min(pts, key=lambda h: abs(h["t"] - t))["ratio"]


def bucket_name(lo, hi):
    return f"{lo}-{hi}" if hi is not None else f"{lo} and above"


def analyse(run):
    frames, hist = run["frames"], run["hist"]
    for f in frames:
        f["ratio"] = ratio_at(hist, f["t"] + FRAME_SAMPLES / 4000)   # end of the frame
        for r in RECEIVERS:
            f[r + "_status"] = status(f[r])
    n = len(frames)
    totals = {r: {k: sum(1 for f in frames if f[r + "_status"] == k) for k in ("ok", "bad", "missed")}
              for r in RECEIVERS}
    cats = {"both right": 0, "only improved right": 0, "only normal right": 0, "both wrong or missed": 0}
    for f in frames:
        a, b = f["normal_status"] == "ok", f["improved_status"] == "ok"
        cats["both right" if a and b else "only improved right" if b else "only normal right" if a
             else "both wrong or missed"] += 1
    buckets = []
    for lo, hi in BUCKETS:
        sel = [f for f in frames if f["ratio"] is not None and f["ratio"] >= lo and (hi is None or f["ratio"] < hi)]
        if not sel:
            continue
        row = {"range": bucket_name(lo, hi), "frames": len(sel), "lo": lo}
        for r in RECEIVERS:
            ok = sum(1 for f in sel if f[r + "_status"] == "ok")
            row[r] = {"ok": ok, "pct": round(100 * ok / len(sel), 1)}
        buckets.append(row)
    # bit errors: where in the frame (number field or text) and how many characters
    char_err = {r: 0 for r in RECEIVERS}
    number_err = {r: 0 for r in RECEIVERS}
    for f in frames:
        for r in RECEIVERS:
            c = f[r]
            if c is None or c["wrong"] == 0:
                continue
            number_err[r] += sum(1 for p in c["wrong_positions"] if p < 16)
            char_err[r] += sum(1 for a, b in zip(c["text"], f["sent_text"]) if a != b)
    # Ratio range while frames were being sent (after the first frame, once the LED level is tracked).
    t0 = frames[0]["t"] + FRAME_SAMPLES / 4000 if frames else 0
    ratios = [h["ratio"] for h in hist if h["ratio"] is not None and h["t"] >= t0]
    return {"frames_sent": n, "totals": totals, "categories": cats, "buckets": buckets,
            "char_errors": char_err, "number_bit_errors": number_err,
            "ratio_min": min(ratios) if ratios else None, "ratio_max": max(ratios) if ratios else None,
            "ratio_median": float(np.median(ratios)) if ratios else None}


def verdict(a):
    t, n = a["totals"], a["frames_sent"]
    no, io = t["normal"]["ok"], t["improved"]["ok"]
    lines = [f"Over {n} frames, the normal receiver got {no} right ({100 * no / n:.0f}%) and the improved receiver "
             f"{io} ({100 * io / n:.0f}%)."]
    low = [b for b in a["buckets"] if b["lo"] < 1.0]
    high = [b for b in a["buckets"] if b["lo"] >= 1.5]
    if low:
        fr = sum(b["frames"] for b in low)
        nl = sum(b["normal"]["ok"] for b in low)
        il = sum(b["improved"]["ok"] for b in low)
        lines.append(f"Where the LED signal was smaller than the lamp flicker (ratio below 1, {fr} frames): "
                     f"normal {nl}/{fr}, improved {il}/{fr}.")
    if high:
        fr = sum(b["frames"] for b in high)
        nh = sum(b["normal"]["ok"] for b in high)
        ih = sum(b["improved"]["ok"] for b in high)
        lines.append(f"Where the LED signal was at least 1.5 times the flicker ({fr} frames): normal {nh}/{fr}, "
                     f"improved {ih}/{fr}.")
    c = a["categories"]
    lines.append(f"Frames only the improved receiver got right: {c['only improved right']}. "
                 f"Frames only the normal receiver got right: {c['only normal right']}.")
    return lines


# ---------------------------------------------------------------- figures
def style(ax, title=None):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(INK2)
    ax.tick_params(colors=INK2, labelsize=9)
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    if title:
        ax.set_title(title, loc="left", fontsize=10, color=INK)


def fig_timeline(run, a, path):
    frames, hist = run["frames"], run["hist"]
    fig, axes = plt.subplots(3, 1, figsize=(10, 6.4), sharex=True, gridspec_kw={"height_ratios": [2.2, 1.6, 1.1]})
    ax = axes[0]
    style(ax, "LED signal / lamp flicker during the run (below 1 = flicker as big as the LED signal)")
    t = [h["t"] for h in hist if h["ratio"] is not None]
    v = [h["ratio"] for h in hist if h["ratio"] is not None]
    top = max([2.0] + v) * 1.08
    ax.axhspan(0, 1, color="#fde6dc", linewidth=0)
    ax.plot(t, v, color=C1, linewidth=1.8)
    ax.set_ylim(0, top)
    ax.set_ylabel("ratio", color=INK2, fontsize=9)

    ax = axes[1]
    style(ax)
    ax.plot([h["t"] for h in hist], [h["swing_improved"] for h in hist], color=C1, linewidth=1.6, label="LED signal")
    ax.plot([h["t"] for h in hist if h["flicker"] is not None], [h["flicker"] for h in hist if h["flicker"] is not None],
            color=C2, linewidth=1.6, label="lamp flicker (peak-to-peak)")
    ax.legend(fontsize=8, frameon=False, loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2)
    ax.set_title("LED signal and lamp flicker (ADC counts)", loc="right", fontsize=10, color=INK)
    ax.title.set_visible(True)

    ax = axes[2]
    style(ax, "Every frame: green = right, red = wrong bits, grey = not found")
    ax.grid(False)
    colours = {"ok": GREEN, "bad": RED, "missed": GREY}
    for y, r in ((1, "normal"), (0, "improved")):
        for f in frames:
            ax.barh(y, FRAME_SAMPLES / 4000 * 0.92, left=f["t"], height=0.7, color=colours[f[r + "_status"]], linewidth=0)
    ax.set_yticks([1, 0])
    ax.set_yticklabels(["Normal", "Improved"], fontsize=9, color=INK)
    ax.set_xlabel("time since Start (s)", color=INK2, fontsize=9)
    fig.tight_layout()
    fig.savefig(path, dpi=130, facecolor="white")
    plt.close(fig)


def fig_buckets(a, path):
    b = a["buckets"]
    if not b:
        return False
    fig, ax = plt.subplots(figsize=(9, 3.6))
    style(ax, "Frames right, by LED signal / lamp flicker at the time of the frame")
    x = np.arange(len(b))
    w = 0.38
    for k, (r, col) in enumerate((("normal", C2), ("improved", C1))):
        vals = [row[r]["pct"] for row in b]
        ax.bar(x + (k - 0.5) * w, vals, width=w - 0.04, color=col, label=LABEL[r])
        for xi, row in zip(x, b):
            ax.text(xi + (k - 0.5) * w, row[r]["pct"] + 1.5, f"{row[r]['ok']}", ha="center", fontsize=8, color=INK)
    ax.set_xticks(x)
    ax.set_xticklabels([f"{row['range']}\n({row['frames']} frames)" for row in b], fontsize=8, color=INK)
    ax.set_ylim(0, 112)
    ax.set_ylabel("% of frames right", color=INK2, fontsize=9)
    ax.legend(fontsize=8, frameon=False, loc="lower right", bbox_to_anchor=(1, 1.0), ncol=2)
    fig.tight_layout()
    fig.savefig(path, dpi=130, facecolor="white")
    plt.close(fig)
    return True


def pick_examples(run, k=4):
    """Frames the improved receiver got right and the normal one did not: decoded with errors first."""
    good = [f for f in run["frames"] if f["improved_status"] == "ok" and f["normal_status"] != "ok"]
    good.sort(key=lambda f: (f["normal_status"] != "bad", -(f["normal"] or {"wrong": 0})["wrong"]))
    picked, last_t = [], None
    for f in good:                       # spread over the run
        if last_t is None or abs(f["t"] - last_t) > 2:
            picked.append(f)
            last_t = f["t"]
        if len(picked) == k:
            break
    return sorted(picked, key=lambda f: f["frame"])


def fig_example(run, samples, f, path, nbits=40):
    hist = run["hist"]
    sent = np.unpackbits(np.frombuffer(bytes.fromhex(f["sent_bits"]), dtype=np.uint8))[16:].astype(int)
    wrong = set(p - 16 for p in (f["normal"] or {"wrong_positions": []})["wrong_positions"] if p >= 16)
    first = min(wrong) if wrong else 0
    start_bit = max(0, min(128 - nbits, first - 4))
    pay0 = f["start"] + PAYLOAD_OFFSET + start_bit * SPB
    lo, hi = int(pay0), int(pay0 + nbits * SPB)
    h = min(hist, key=lambda x: abs(x["t"] - f["t"]))
    fig, axes = plt.subplots(2, 1, figsize=(10, 4.6), sharex=True)
    for ax, r in zip(axes, ("normal", "improved")):
        sig = samples[r][lo:hi] / 16.0
        cell = f[r]
        dec = None
        if cell is not None:
            bits = np.unpackbits(np.frombuffer(bytes.fromhex(cell["bits"]), dtype=np.uint8))[16:].astype(int)
            dec = bits
        n_wrong = 0 if dec is None else int(np.sum(dec[start_bit:start_bit + nbits] != sent[start_bit:start_bit + nbits]))
        what = "frame not found (its start pattern was not recognised)" if dec is None else \
            f"{n_wrong} of these {nbits} bits wrong"
        style(ax, f"{LABEL[r]}: {what}")
        xs = start_bit + (np.arange(lo, hi) - pay0) / SPB
        for i in range(nbits):
            b = start_bit + i
            if sent[b]:
                ax.axvspan(b, b + 1, color="#eef3fb", linewidth=0)
            if dec is not None and dec[b] != sent[b]:
                ax.axvspan(b, b + 1, color=C2, alpha=0.3, linewidth=0)
        ax.plot(xs, sig, color=C1, linewidth=1.4)
        thr = h["swing_" + r] / 2
        ax.axhline(thr, color=INK, linewidth=1, linestyle="--")
        ax.text(start_bit + nbits + 0.3, thr, "threshold", fontsize=8, color=INK, va="center")
        ax.set_xlim(start_bit, start_bit + nbits)
        ax.set_ylabel("ADC counts", color=INK2, fontsize=9)
    axes[0].legend(handles=[Patch(color="#eef3fb", label="LED sent 1"), Patch(color=C2, alpha=0.3, label="bit decided wrong")],
                   loc="upper right", fontsize=8, frameon=False, ncol=2, bbox_to_anchor=(1, 1.25))
    axes[1].set_xlabel(f"payload bit of frame {f['frame']} (one bit = 2 ms), at {f['t']:.1f} s", color=INK2, fontsize=9)
    fig.tight_layout()
    fig.savefig(path, dpi=130, facecolor="white")
    plt.close(fig)


def build(run_dir):
    run_dir = Path(run_dir)
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    samples = {k: v for k, v in np.load(run_dir / "samples.npz").items()}
    a = analyse(run)
    fig_timeline(run, a, run_dir / "timeline.png")
    has_buckets = fig_buckets(a, run_dir / "buckets.png")
    examples = []
    for i, f in enumerate(pick_examples(run)):
        name = f"example_{i}.png"
        fig_example(run, samples, f, run_dir / name)
        examples.append({"frame": f["frame"], "t": f["t"], "ratio": f["ratio"], "sent": f["sent_text"],
                         "normal": f["normal"]["text"] if f["normal"] else None,
                         "normal_wrong": f["normal"]["wrong"] if f["normal"] else None,
                         "improved": f["improved"]["text"], "figure": name})
    table = [{"frame": f["frame"], "t": f["t"], "ratio": f["ratio"], "sent": f["sent_text"],
              "normal": f["normal"]["text"] if f["normal"] else None,
              "normal_wrong": f["normal"]["wrong"] if f["normal"] else None,
              "improved": f["improved"]["text"] if f["improved"] else None,
              "improved_wrong": f["improved"]["wrong"] if f["improved"] else None} for f in run["frames"]]
    report = {"run_id": run_dir.name, "meta": run["meta"], "analysis": a, "verdict": verdict(a),
              "has_buckets": has_buckets, "examples": examples, "table": table}
    (run_dir / "report.json").write_text(json.dumps(report, indent=0), encoding="utf-8")
    return report


def list_runs(data_dir):
    runs = []
    for d in sorted((Path(data_dir) / "runs").glob("*/report.json"), reverse=True):
        r = json.loads(d.read_text(encoding="utf-8"))
        t = r["analysis"]["totals"]
        runs.append({"run_id": r["run_id"], "seconds": r["meta"]["seconds"], "frames": r["analysis"]["frames_sent"],
                     "normal": t["normal"]["ok"], "improved": t["improved"]["ok"]})
    return runs
