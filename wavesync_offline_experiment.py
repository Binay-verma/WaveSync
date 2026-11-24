"""Score the offline decoder on deterministic continuous synthetic raw logs."""

import argparse
import csv
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from wavesync_offline import BIT_RATE, decode_capture, load_capture
from wavesync_synth import (
    FRAME_BITS, FRAME_NUMBER_BITS, GUARD_BITS, PAYLOAD_BITS, PREAMBLE, SAMPLE_HZ, SWING_RANGE,
    adc_counts, optical_levels, prbs15, word_bits,
)

SEEDS = tuple(range(10, 15))
CASES = (
    ("steady_two_tone", 199), ("steady_two_tone", 50), ("steady_two_tone", 25),
    ("payload_onset", 199), ("payload_onset", 50), ("payload_onset", 25),
    ("led_off", 0),
)
FRAMES = 24
CALIBRATION = (0.0, 0.75)
FIRMWARE_PRBS_SEED = 0x5A3D
MATCH_TOLERANCE_S = 0.5 / BIT_RATE


@dataclass(frozen=True)
class Truth:
    start_s: float
    number: int
    payload: np.ndarray


def simulate(path, seed, case, jump):
    rng = np.random.default_rng(seed)
    # The ADC logger clock and the transmitter clock are independent.
    sample_hz = SAMPLE_HZ * (1 + rng.uniform(-0.001, 0.001))
    drift_ppm = rng.uniform(600, 1800) * (1 if seed % 2 else -1)
    bit_s = 1 / (BIT_RATE * (1 + drift_ppm * 1e-6))
    # Preserve the original draw order so this revision changes only the payloads.
    rng.integers(1, 32768)
    state = FIRMWARE_PRBS_SEED
    initial_number = 65529 if seed == SEEDS[0] else int(rng.integers(0, 65536))
    start = CALIBRATION[1] + rng.uniform(0.04, 0.26)
    minimum_gap = max(0.018, GUARD_BITS * bit_s)
    truth = []
    for index in range(FRAMES):
        payload, state = prbs15(state)
        truth.append(Truth(start, (initial_number + index) % 65536, payload))
        start += FRAME_BITS * bit_s + rng.uniform(minimum_gap, 0.090)

    count = int(np.ceil((start + rng.uniform(0.05, 0.18)) * sample_hz))
    time_s = np.arange(count) / sample_hz
    # Outside preamble, frame number and payload the LED stays off, including
    # at least the firmware's eight guard symbols before every preamble.
    level = np.zeros(count, dtype=np.uint8)
    swing = rng.uniform(*SWING_RANGE)
    phase, second_phase = rng.uniform(0, 2 * np.pi, 2)
    primary = np.sin(2 * np.pi * 99.7 * time_s + phase)
    secondary = 0.7 * np.sin(2 * np.pi * 137.2 * time_s + second_phase)
    if case == "payload_onset":
        second_start = truth[FRAMES // 2].start_s + (FRAME_BITS - PAYLOAD_BITS / 2) * bit_s
        secondary[time_s < second_start] = 0
    if case == "led_off":
        truth = []
    for frame in truth:
        left, right = np.searchsorted(time_s, (frame.start_s, frame.start_s + FRAME_BITS * bit_s))
        bits = np.concatenate((PREAMBLE, word_bits(frame.number, FRAME_NUMBER_BITS), frame.payload))
        level[left:right], _ = optical_levels((time_s[left:right] - frame.start_s) / bit_s, bits)
    background = 55 + swing * (primary + secondary) / 3.4 + rng.normal(0, 2, count)
    adc = adc_counts(background + jump * level)
    # Timestamp origin and headers exercise the configurable raw logger adapter.
    timestamp_origin = int(rng.integers(1_000_000, 30_000_000))
    timestamp = timestamp_origin + np.rint(time_s * 1e6).astype(int)
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(("sample_index", "micros", "adc_raw"))
        writer.writerows(zip(range(count), timestamp, adc))
    return truth, drift_ppm


def same_frame(truth, detection):
    return (detection.number == truth.number
            and abs(detection.start_s - truth.start_s) <= MATCH_TOLERANCE_S)


def score(truth, detected, duration_s):
    """Match once by number and time, then classify remaining detections."""
    remaining = list(detected)
    matched = bit_errors = corrupt = 0
    for frame in truth:
        candidates = [
            (abs(candidate.start_s - frame.start_s), i)
            for i, candidate in enumerate(remaining)
            if same_frame(frame, candidate)
        ]
        if not candidates:
            continue
        _, i = min(candidates)
        candidate = remaining.pop(i)
        errors = int(np.count_nonzero(candidate.payload != frame.payload))
        matched += 1
        bit_errors += errors
        corrupt += bool(errors)
    # An extra candidate for an already matched frame is a duplicate, while
    # any remaining candidate with no corresponding truth is a false detection.
    duplicates = sum(any(same_frame(frame, detection) for frame in truth)
                     for detection in remaining)
    missed = len(truth) - matched
    frame_errors = missed + corrupt
    matched_bits = matched * PAYLOAD_BITS
    return {
        "true_frames": len(truth), "detections": len(detected), "matched_frames": matched,
        "missed_frames": missed, "false_detections": len(remaining) - duplicates,
        "duplicate_detections": duplicates,
        "bit_errors": bit_errors, "matched_bits": matched_bits,
        "matched_ber": bit_errors / matched_bits if matched_bits else "",
        "frame_errors": frame_errors, "fer": frame_errors / len(truth) if truth else "",
        "capture_s": duration_s, "correct_payload_bits": (matched - corrupt) * PAYLOAD_BITS,
        "goodput_bps": (matched - corrupt) * PAYLOAD_BITS / duration_s,
    }


def run(output):
    with TemporaryDirectory(prefix="wavesync-offline-") as directory:
        raw_log = Path(directory) / "uno_samples.csv"
        rows = []
        for (case, jump), seed in product(CASES, SEEDS):
            truth, drift_ppm = simulate(raw_log, seed, case, jump)
            capture = load_capture(raw_log, time_column="micros", adc_column="adc_raw")
            detected = decode_capture(capture, CALIBRATION)
            rows.append({
                "case": case, "led_jump_adc": jump, "seed": seed,
                "transmitter_drift_ppm": drift_ppm,
                **score(truth, detected, capture.duration_s),
            })
        with output.open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-o", "--output", type=Path, default=Path("wavesync_offline.csv"))
    run(parser.parse_args().output)


if __name__ == "__main__":
    main()
