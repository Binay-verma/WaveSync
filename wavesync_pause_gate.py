"""Tune and evaluate a held-out-sample gate for pause refresh at 500 bps."""

import argparse
import csv
from dataclasses import dataclass
from itertools import product
from pathlib import Path

import numpy as np

from wavesync_pause_refresh import (
    BIT_RATE, BLOCK_COUNT, BLOCK_SAMPLES, CASES, FRAMES, LED_JUMPS, PAUSE_LENGTHS_MS,
    PAYLOAD_BITS, PAYLOAD_SAMPLE, SAMPLE_HZ, decode_pair, generate_capture,
)
from wavesync_sweep import SEEDS

TUNING_SEEDS = tuple(range(20, 25))
EVALUATION_SEEDS = SEEDS
MIN_GAINS = (0.10, 0.25, 0.50, 0.75, 0.90, 1.00)


@dataclass
class Totals:
    bit_errors: int = 0
    frame_errors: int = 0

    def add(self, decoded, payload):
        errors = int(np.count_nonzero(decoded != payload))
        self.bit_errors += errors
        self.frame_errors += int(errors != 0)


def measure(pause_ms, jump, case, seed, gates, compare_current):
    pause = SAMPLE_HZ * pause_ms // 1000
    starts = PAYLOAD_SAMPLE + np.arange(BLOCK_COUNT) * (BLOCK_SAMPLES + pause)
    onsets = (0, starts[0], starts[1] + BLOCK_SAMPLES // 2,
              starts[2] - pause // 2, starts[3])
    onset = onsets[CASES.index(case)]
    totals = {("gated_refresh", gain): Totals() for gain in gates}
    if compare_current:
        label = "current_refresh" if pause else "no_pause"
        totals[label, None] = Totals()

    samples = 0
    for adc, payload in generate_capture(seed, jump, pause, starts, onset):
        samples += len(adc)
        if compare_current:
            _, decoded = decode_pair(adc, starts, pause)
            totals[label, None].add(decoded, payload)
        for gain in gates:
            _, decoded = decode_pair(adc, starts, pause, min_gain=gain)
            totals["gated_refresh", gain].add(decoded, payload)
    return samples, totals


def run(output):
    columns = (
        "split", "bit_rate_bps", "led_jump_adc", "pause_ms", "onset_case", "seed",
        "receiver", "min_validation_gain", "selected", "bit_errors", "total_bits",
        "ber", "frame_errors", "total_frames", "fer", "correct_payload_bits",
        "airtime_samples", "airtime_s", "goodput_bps",
    )
    bits = FRAMES * PAYLOAD_BITS
    with output.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(columns)

        def write(split, condition, samples, totals, chosen):
            pause, jump, case, seed = condition
            for (receiver, gain), result in totals.items():
                correct_bits = (FRAMES - result.frame_errors) * PAYLOAD_BITS
                airtime = samples / SAMPLE_HZ
                writer.writerow((
                    split, BIT_RATE, jump, pause, case, seed, receiver, gain,
                    int(gain is not None and gain == chosen), result.bit_errors,
                    bits, result.bit_errors / bits, result.frame_errors, FRAMES,
                    result.frame_errors / FRAMES, correct_bits, samples,
                    airtime, correct_bits / airtime,
                ))

        training = []
        for condition in product(PAUSE_LENGTHS_MS, LED_JUMPS, CASES, TUNING_SEEDS):
            samples, totals = measure(*condition, MIN_GAINS, compare_current=False)
            training.append((condition, samples, totals))
        # Pool goodput over the tuning sweep, then prefer fewer bit errors and
        # the more conservative threshold on ties. Airtime is common to all gates.
        chosen = max(
            MIN_GAINS,
            key=lambda gain: (
                -sum(totals["gated_refresh", gain].frame_errors for _, _, totals in training),
                -sum(totals["gated_refresh", gain].bit_errors for _, _, totals in training),
                gain,
            ),
        )
        for condition, samples, totals in training:
            write("tuning", condition, samples, totals, chosen)
        for condition in product((0, *PAUSE_LENGTHS_MS), LED_JUMPS, CASES, EVALUATION_SEEDS):
            gates = (chosen,) if condition[0] else ()
            samples, totals = measure(*condition, gates, compare_current=True)
            write("evaluation", condition, samples, totals, chosen)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-o", "--output", type=Path, default=Path("wavesync_pause_gate.csv"))
    run(parser.parse_args().output)


if __name__ == "__main__":
    main()
