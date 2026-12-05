"""Phase 4 training pipeline (preparation): data selection, windows, splits and tiny models.

No final models are trained and no results are reported here. The `sanity` command runs a
quick end-to-end pipeline check only.

Data
  Only two-Uno signal recordings kept in the pilot metadata whose labels pass label checks
  A, B and C (wavesync_label_validation.py, frozen thresholds) are used. The label method
  is the through-burst flicker method (--flicker burst), adopted for all recordings on
  2026-12-06 after it passed the semi-synthetic test (check D) and left the labels of all
  22 strong recordings unchanged (wavesync_label_method_check.json). The original method
  (idle) stays available for comparison; inclusion is reported under both. Recordings whose labels are
  "pending" in wavesync_progress.json are left out. Each recording's LED-off and
  blocked-light recordings of the same condition are listed in the manifest as metadata
  only; they are not loaded for training.

Splits
  By whole session: every recording of a session goes to one side. Windows are made after
  the split, per recording, so windows from one recording never reach both sides.

Windows (one per transmitted bit of the 24-frame burst)
  1.5 bit periods of raw ADC samples centred on the bit centre given by the label
  alignment (12 samples at 500 bps, 24 at 250 bps; one model per bit rate). Normalisation
  uses only samples before the window: the mean and standard deviation of the previous
  20 ms (80 samples; two 100 Hz flicker periods) are subtracted and divided out. Targets
  are the per-sample LED labels in the window; samples marked uncertain (within one sample
  of an LED switch) are left out of the loss. The bit decision is the model output at the
  window's centre sample.

Models (PyTorch, CPU), both under 2,000 parameters: TinyMLP (window -> 16 -> 16 -> window)
and TinyCNN (three 1D convolutions, 8 channels, output per sample).

Usage
  python wavesync_ml.py manifest --out wavesync_ml_manifest.json
  python wavesync_ml.py sanity --train E1 --test E2 --out wavesync_ml_pipeline_check.json
"""

import argparse
import csv
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from wavesync_labels import GUARD_BITS, align, transmitted_bits

SAMPLE_HZ = 4000.0
CALIBRATION = (0.0, 0.75)
WINDOW_BITS = 1.5
BACKGROUND_SAMPLES = 80  # 20 ms: two periods of 100 Hz mains flicker.
STD_FLOOR = 1.0          # ADC counts; avoids dividing by ~0 in a flat stretch.
PARAMETER_LIMIT = 2000

DEFAULT_METADATA = (Path(r"C:\Users\Binay\WaveSync_pilot_data\pilot_metadata.csv"),
                    Path(r"C:\Users\Binay\WaveSync_L3_data\pilot_metadata.csv"))
LABEL_METHOD = "burst"
DEFAULT_VALIDATION = {m: Path(__file__).with_name(f"wavesync_label_validation_{m}.json") for m in ("idle", "burst")}
DEFAULT_PROGRESS = Path(__file__).with_name("wavesync_progress.json")
DEFAULT_CACHE = Path(r"C:\Users\Binay\WaveSync_ml_cache")  # Outside Git: labels per recording.


# ---------------------------------------------------------------- data selection

@dataclass
class Recording:
    recording_id: str          # key + attempt: unique per recording file
    session: str
    lamp: str
    room: str
    orientation: str
    distance_cm: float
    bit_rate: int
    file: str
    led_off_files: list = field(default_factory=list)
    blocked_light_files: list = field(default_factory=list)


def condition(row):
    return (row["session"], row["lamp"], float(row["ruler_distance_cm"]), int(row["bit_rate_bps"]))


def pending_keys(progress_path):
    """Recording keys whose labels are 'pending' in the progress file."""
    data = json.loads(Path(progress_path).read_text(encoding="utf-8"))
    status = data["phases"][2].get("expansion_L3", {}).get("label_status", {})
    return {key.rsplit(" a", 1)[0] + "#" + key.rsplit(" a", 1)[1]
            for key, text in status.items() if text.startswith("pending") and " a" in key}


def select_recordings(metadata_paths=DEFAULT_METADATA, validation_path=None,
                      progress_path=DEFAULT_PROGRESS, method=LABEL_METHOD):
    """Recordings eligible for training/testing, and the excluded ones with reasons."""
    validation_path = validation_path or DEFAULT_VALIDATION[method]
    rows = []
    for path in metadata_paths:
        with Path(path).open(encoding="utf-8") as file:
            rows.extend(csv.DictReader(file))
    validation = json.loads(Path(validation_path).read_text(encoding="utf-8"))
    if validation.get("flicker") != method:
        raise ValueError(f"validation results are for --flicker {validation.get('flicker')}, not {method}")
    checks = {(r["key"], r["attempt"]): r for r in validation["abc"]}
    pending = pending_keys(progress_path)
    kept = [row for row in rows if row["status"] == "ok" and row["setup"] == "two_uno"]
    selected, excluded = [], []
    for row in kept:
        if row["capture"] != "signal":
            continue
        identity = f"{row['key']}#{row['attempt']}"
        check = checks.get((row["key"], row["attempt"]))
        if identity in pending:
            excluded.append({"recording_id": identity, "reason": "labels pending"})
        elif check is None:
            excluded.append({"recording_id": identity, "reason": "no label validation result"})
        elif not check["ABC_pass"]:
            failed = "".join(name for name in "ABC" if not check[f"{name}_pass"])
            excluded.append({"recording_id": identity, "reason": f"label check(s) {failed} failed"})
        else:
            same = [other for other in kept if condition(other) == condition(row)]
            selected.append(Recording(
                recording_id=identity, session=row["session"], lamp=row["lamp"], room=row.get("room", ""),
                orientation=row.get("orientation", ""),
                distance_cm=float(row["ruler_distance_cm"]), bit_rate=int(row["bit_rate_bps"]),
                file=row["file"],
                led_off_files=[Path(o["file"]).name for o in same if o["capture"] == "led_off"],
                blocked_light_files=[Path(o["file"]).name for o in same if o["capture"] == "blocked_light"]))
    return selected, excluded


# ---------------------------------------------------------------- splits

def split_by_session(recordings, train_sessions, test_sessions):
    """Whole recordings, by session. A session cannot be on both sides."""
    train_sessions, test_sessions = set(train_sessions), set(test_sessions)
    if train_sessions & test_sessions:
        raise ValueError(f"session(s) on both sides: {sorted(train_sessions & test_sessions)}")
    train = [r for r in recordings if r.session in train_sessions]
    test = [r for r in recordings if r.session in test_sessions]
    assert_disjoint(train, test)
    return train, test


def assert_disjoint(train, test):
    """No recording (or recording file) on both sides."""
    shared = {r.recording_id for r in train} & {r.recording_id for r in test}
    shared |= {r.file for r in train} & {r.file for r in test}
    if shared:
        raise ValueError(f"recording(s) on both sides of the split: {sorted(shared)}")


# ---------------------------------------------------------------- labels and windows

def load_adc(path):
    with open(path, encoding="utf-8") as file:
        return np.array([int(row["adc"]) for row in csv.DictReader(file)], dtype=np.int16)


def labelled_recording(recording, cache_dir=DEFAULT_CACHE, method=LABEL_METHOD):
    """ADC samples, per-sample labels and bit centres; cached outside Git."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / (Path(recording.file).stem + f".{method}.labels.npz")
    if cached.exists():
        data = np.load(cached)
        return {name: data[name] for name in data.files}
    adc = load_adc(recording.file)
    report, columns = align(adc, SAMPLE_HZ, recording.bit_rate, CALIBRATION, flicker=method)
    bits, _ = transmitted_bits()
    slope = report["bit_period_us"] * 1e-6 * SAMPLE_HZ
    first_bit = report["frame_preamble_starts_s"][0] * SAMPLE_HZ - slope * GUARD_BITS
    data = {"adc": adc, "label": columns["label_bit"], "uncertain": columns["label_uncertain"],
            "bit_centre": first_bit + slope * (np.arange(bits.size) + 0.5), "bit_value": bits.astype(np.uint8),
            "samples_per_bit": np.array(slope)}
    np.savez_compressed(cached, **data)
    return data


def window_length(bit_rate):
    return int(round(WINDOW_BITS * SAMPLE_HZ / bit_rate))


def make_windows(data, bit_rate):
    """Normalised windows, per-sample targets, loss mask, bit values and centre index."""
    adc = data["adc"].astype(np.float32)
    length = window_length(bit_rate)
    centre = length // 2
    starts = np.rint(data["bit_centre"]).astype(int) - centre
    keep = (starts >= BACKGROUND_SAMPLES) & (starts + length <= adc.size)
    starts = starts[keep]
    offsets = np.arange(length)
    raw = adc[starts[:, None] + offsets]
    history = adc[starts[:, None] - BACKGROUND_SAMPLES + np.arange(BACKGROUND_SAMPLES)]
    mean = history.mean(axis=1, keepdims=True)
    std = np.maximum(history.std(axis=1, keepdims=True), STD_FLOOR)
    return {
        "x": ((raw - mean) / std).astype(np.float32),
        "y": data["label"][starts[:, None] + offsets].astype(np.float32),
        "mask": (1 - data["uncertain"][starts[:, None] + offsets]).astype(np.float32),
        "bit": data["bit_value"][keep].astype(np.int64),
        "centre": centre,
        "start": starts,
    }


def windows_for(recordings, cache_dir=DEFAULT_CACHE, loader=labelled_recording):
    """Windows of several whole recordings, each tagged with its recording id."""
    parts = []
    for recording in recordings:
        windows = make_windows(loader(recording, cache_dir), recording.bit_rate)
        windows["recording_id"] = np.array([recording.recording_id] * len(windows["bit"]))
        parts.append(windows)
    if not parts:
        raise ValueError("no recordings")
    joined = {name: np.concatenate([p[name] for p in parts]) for name in ("x", "y", "mask", "bit", "start",
                                                                         "recording_id")}
    joined["centre"] = parts[0]["centre"]
    return joined


# ---------------------------------------------------------------- models

def build_models(length):
    import torch.nn as nn

    class TinyMLP(nn.Module):
        def __init__(self, hidden=16):
            super().__init__()
            self.net = nn.Sequential(nn.Linear(length, hidden), nn.ReLU(),
                                     nn.Linear(hidden, hidden), nn.ReLU(), nn.Linear(hidden, length))

        def forward(self, x):
            return self.net(x)

    class TinyCNN(nn.Module):
        def __init__(self, channels=8):
            super().__init__()
            kernel = length // 3 + 1 - (length // 3) % 2  # Odd; 5 at 500 bps, 9 at 250 bps.
            self.kernel = kernel
            self.net = nn.Sequential(
                nn.Conv1d(1, channels, kernel, padding=kernel // 2), nn.ReLU(),
                nn.Conv1d(channels, channels, kernel, padding=kernel // 2), nn.ReLU(),
                nn.Conv1d(channels, 1, 1))

        def forward(self, x):
            return self.net(x[:, None, :])[:, 0, :]

    return {"mlp": TinyMLP(), "cnn": TinyCNN()}


def parameter_count(model):
    return sum(p.numel() for p in model.parameters())


def uno_memory_estimate(name, model, length):
    """Bytes for int8 weights with int32 biases (flash) and buffers at run time (SRAM).

    An estimate from the layer sizes only: code, the runtime and the logger are not
    included. Phase 5 measures the real numbers on the ATmega328P (32 KB flash, 2 KB SRAM).
    """
    import torch.nn as nn
    weights = sum(m.weight.numel() for m in model.modules() if isinstance(m, (nn.Linear, nn.Conv1d)))
    biases = sum(m.bias.numel() for m in model.modules() if isinstance(m, (nn.Linear, nn.Conv1d)))
    ring = (BACKGROUND_SAMPLES + length) * 2  # Raw 10-bit samples kept as int16.
    if name == "mlp":
        widths = [length] + [m.out_features for m in model.modules() if isinstance(m, nn.Linear)]
        activations = max(a + b for a, b in zip(widths, widths[1:]))
    else:
        channels = [1] + [m.out_channels for m in model.modules() if isinstance(m, nn.Conv1d)]
        activations = max(a * length + b * length for a, b in zip(channels, channels[1:]))
    return {"flash_int8_bytes": weights + 4 * biases, "flash_float32_bytes": 4 * (weights + biases),
            "sram_sample_ring_bytes": ring, "sram_activation_bytes_int8": activations,
            "sram_total_bytes_int8": ring + activations}


# ---------------------------------------------------------------- training (pipeline check)

def train(model, windows, epochs=30, batch=256, learning_rate=0.01, seed=0):
    import torch
    torch.manual_seed(seed)
    x = torch.from_numpy(windows["x"])
    y = torch.from_numpy(windows["y"])
    mask = torch.from_numpy(windows["mask"])
    optimiser = torch.optim.Adam(model.parameters(), lr=learning_rate)
    loss_fn = torch.nn.BCEWithLogitsLoss(reduction="none")
    generator = torch.Generator().manual_seed(seed)
    history = []
    for _ in range(epochs):
        order = torch.randperm(len(x), generator=generator)
        total = 0.0
        for i in range(0, len(x), batch):
            pick = order[i:i + batch]
            loss = (loss_fn(model(x[pick]), y[pick]) * mask[pick]).sum() / mask[pick].sum()
            optimiser.zero_grad()
            loss.backward()
            optimiser.step()
            total += float(loss.detach()) * len(pick)
        history.append(total / len(x))
    return history


def evaluate(model, windows):
    import torch
    with torch.no_grad():
        logits = model(torch.from_numpy(windows["x"])).numpy()
    decided = (logits[:, windows["centre"]] > 0).astype(np.int64)
    errors = decided != windows["bit"]
    per_recording = {rid: {"bits": int(np.sum(windows["recording_id"] == rid)),
                           "bit_errors": int(np.sum(errors[windows["recording_id"] == rid]))}
                     for rid in np.unique(windows["recording_id"])}
    certain = windows["mask"] > 0
    sample_agreement = float(np.mean(((logits > 0) == (windows["y"] > 0.5))[certain]))
    return {"bits": int(errors.size), "bit_errors": int(errors.sum()),
            "bit_error_rate": float(errors.mean()), "certain_sample_agreement": sample_agreement,
            "per_recording": per_recording}


def sanity(args):
    import torch
    recordings, excluded = select_recordings()
    train_recs, test_recs = split_by_session(recordings, args.train, args.test)
    report = {"status": "PIPELINE CHECK ONLY - not a result; no tuning, one seed, fixed settings",
              "train_sessions": args.train, "test_sessions": args.test, "threads": torch.get_num_threads(),
              "by_rate": {}}
    for rate in sorted({r.bit_rate for r in train_recs} & {r.bit_rate for r in test_recs}, reverse=True):
        train_rate = [r for r in train_recs if r.bit_rate == rate]
        test_rate = [r for r in test_recs if r.bit_rate == rate]
        assert_disjoint(train_rate, test_rate)
        train_windows = windows_for(train_rate)
        test_windows = windows_for(test_rate)
        assert not set(train_windows["recording_id"]) & set(test_windows["recording_id"])
        length = window_length(rate)
        entry = {"window_samples": length, "train_recordings": [r.recording_id for r in train_rate],
                 "test_recordings": [r.recording_id for r in test_rate],
                 "train_windows": int(len(train_windows["bit"])), "test_windows": int(len(test_windows["bit"])),
                 "models": {}}
        for name in ("mlp", "cnn"):
            for control in (False, True):
                torch.manual_seed(0)
                model = build_models(length)[name]
                used = dict(train_windows)
                if control:  # Shuffled targets: the pipeline must then fail on the test set.
                    order = np.random.default_rng(0).permutation(len(used["y"]))
                    used["y"], used["mask"] = used["y"][order], used["mask"][order]
                started = time.perf_counter()
                losses = train(model, used, epochs=args.epochs)
                seconds = time.perf_counter() - started
                outcome = {"train_seconds": round(seconds, 1), "loss_first_epoch": round(losses[0], 4),
                           "loss_last_epoch": round(losses[-1], 4), "test": evaluate(model, test_windows)}
                if control:
                    entry["models"][name]["shuffled_label_control"] = outcome
                else:
                    entry["models"][name] = {"parameters": parameter_count(model),
                                             "uno_memory_estimate": uno_memory_estimate(name, model, length),
                                             **outcome}
                print(rate, name, "control" if control else "", outcome["train_seconds"], "s",
                      "test BER", round(outcome["test"]["bit_error_rate"], 5), flush=True)
        report["by_rate"][str(rate)] = entry
    report["excluded_recordings"] = excluded
    Path(args.out).write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")


def manifest(args):
    recordings, excluded = select_recordings()
    inclusion = {}
    for method in ("idle", "burst"):
        chosen, left_out = select_recordings(method=method)
        by_condition = {}
        for item in left_out:
            parts = item["recording_id"].split("|")
            by_condition.setdefault(f"{parts[0]} {parts[1]} {parts[2]} {parts[3]}", []).append(item["reason"])
        inclusion[method] = {"included": len(chosen), "excluded": len(left_out),
                             "excluded_by_condition": by_condition}
    sizes = {}
    for rate in (500, 250):
        length = window_length(rate)
        sizes[str(rate)] = {}
        for name, model in build_models(length).items():
            sizes[str(rate)][name] = {"window_samples": length, "parameters": parameter_count(model),
                                      "uno_memory_estimate": uno_memory_estimate(name, model, length)}
    data = {"label_method": f"wavesync_labels.py --flicker {LABEL_METHOD}",
            "label_checks": f"A, B and C pass (wavesync_label_validation_{LABEL_METHOD}.json)",
            "inclusion_by_method": inclusion,
            "selected": [vars(r) | {"file": Path(r.file).name} for r in recordings],
            "excluded": excluded, "model_sizes": sizes}
    Path(args.out).write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(sizes, indent=1))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    m = commands.add_parser("manifest")
    m.add_argument("--out", type=Path, required=True)
    s = commands.add_parser("sanity")
    s.add_argument("--train", nargs="+", required=True)
    s.add_argument("--test", nargs="+", required=True)
    s.add_argument("--epochs", type=int, default=30)
    s.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    {"manifest": manifest, "sanity": sanity}[args.command](args)


if __name__ == "__main__":
    main()
