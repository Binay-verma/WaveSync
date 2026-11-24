"""Sweep the five WaveSync receivers using supplied nominal frame timing."""

import argparse
import csv
import json
from itertools import product
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np

from wavesync_baselines import TWO_TONE_RECEIVER, decode, decode_two_tone
from wavesync_synth import FRAME_BITS, LED_JUMP_RANGE, PAYLOAD_START

BIT_RATES = (250, 500)
LED_JUMPS = (25, 50, 100, 199, 650)
FLICKER_FREQUENCIES = (97, 100, 103)
SEEDS = (10, 11, 12, 13, 14)
FRAMES = 24
GENERATOR = Path(__file__).with_name("wavesync_synth.py")
COLUMNS = (
    "bit_rate_bps", "led_jump_adc", "case", "flicker_hz", "seed",
    "receiver", "bit_errors", "total_bits", "ber", "frame_errors",
    "total_frames", "fer", "payload_ceiling_fraction",
)


def score_capture(path, *, include_two_tone=False):
    with np.load(path, allow_pickle=False) as capture:
        ook = capture["ook_adc"]
        manchester = capture["manchester_adc"]
        truth = capture["payload"]
        sample_hz = int(capture["sample_hz"].item())
        bit_rate = int(capture["bit_rate_bps"].item())
        idle_samples = int(capture["idle_samples"].item())
        start = int(capture["preamble_start_sample"].item())
        ceiling = int(capture["adc_ceiling"].item())

    samples_per_bit = sample_hz // bit_rate
    payload_window = slice(
        start + PAYLOAD_START * samples_per_bit,
        start + FRAME_BITS * samples_per_bit,
    )
    ceiling_fractions = {
        "OOK": (ook[:, payload_window] == ceiling).mean(),
        "Manchester": (manchester[:, payload_window] == ceiling).mean(),
    }
    counts = {}
    selected_frequencies = []
    for ook_frame, manchester_frame, payload in zip(ook, manchester, truth):
        estimates, _ = decode(
            ook_frame, manchester_frame, sample_hz, bit_rate, idle_samples, start
        )
        if include_two_tone:
            decoded, frequencies = decode_two_tone(
                ook_frame, sample_hz, bit_rate, idle_samples, start
            )
            estimates[TWO_TONE_RECEIVER] = decoded
            selected_frequencies.append([round(frequency, 6) for frequency in frequencies])
        for receiver, decoded in estimates.items():
            errors = int(np.count_nonzero(decoded != payload))
            totals = counts.setdefault(receiver, [0, 0])
            totals[0] += errors
            totals[1] += int(errors > 0)

    for receiver, (bit_errors, frame_errors) in counts.items():
        modulation = receiver.split(maxsplit=1)[0]
        metrics = (
            receiver, bit_errors, truth.size, bit_errors / truth.size,
            frame_errors, len(truth), frame_errors / len(truth),
            ceiling_fractions[modulation],
        )

        if include_two_tone:
            if receiver == TWO_TONE_RECEIVER:
                metrics += (
                    json.dumps([len(tones) for tones in selected_frequencies]),
                    json.dumps(selected_frequencies),
                )
            else:
                metrics += ("", "")
        yield metrics


def run_sweep(output):
    with TemporaryDirectory(prefix="wavesync-sweep-") as directory:
        capture = Path(directory) / "paired.npz"
        with output.open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file, lineterminator="\n")
            writer.writerow(COLUMNS)
            for bit_rate, jump, flicker, seed in product(
                BIT_RATES, LED_JUMPS, FLICKER_FREQUENCIES, SEEDS
            ):
                # Use the generator CLI so all unspecified settings use its defaults.
                subprocess.run(
                    [
                        sys.executable, str(GENERATOR), "-o", str(capture),
                        "--bit-rate", str(bit_rate), "--led-jump", str(jump),
                        "--flicker-hz", str(flicker), "--seed", str(seed),
                        "--frames", str(FRAMES),
                    ],
                    check=True,
                    stdout=subprocess.DEVNULL,
                )
                case = (
                    "synthetic stress (outside measured range)"
                    if jump < LED_JUMP_RANGE[0] else "within measured jump range"
                )
                condition = (bit_rate, jump, case, flicker, seed)
                for metrics in score_capture(capture):
                    writer.writerow((*condition, *metrics))
                capture.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-o", "--output", type=Path, default=Path("wavesync_sweep.csv"))
    args = parser.parse_args()
    run_sweep(args.output)


if __name__ == "__main__":
    main()
