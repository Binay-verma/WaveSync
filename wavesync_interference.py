"""Compare WaveSync receivers under steady and payload-onset interference."""

import argparse
from contextlib import redirect_stdout
import csv
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from wavesync_sweep import COLUMNS, FRAMES, SEEDS, score_capture
from wavesync_synth import generate

BIT_RATE = 500
LED_JUMPS = (25, 50, 199)
CASES = ("steady_100", "steady_100_plus_137", "payload_onset_137")


def matched_interference(case, primary, time_s, payload):
    """Match the control's sampled analog peak-to-peak swing per frame."""
    if case == "steady_100":
        return primary

    target_swing = np.ptp(primary[payload])
    # Start the added sinusoid at a zero crossing at nominal payload onset.
    secondary = (target_swing / 2) * np.sin(
        2 * np.pi * 137 * (time_s - time_s[payload.start])
    )
    combined = primary + secondary
    scale = target_swing / np.ptp(combined[payload])
    combined *= scale
    if case == "payload_onset_137":
        # Keep the primary tone's gain continuous across the onset.
        combined[:payload.start] = primary[:payload.start] * scale
    np.testing.assert_allclose(np.ptp(combined[payload]), target_swing, rtol=1e-12)
    return combined


def run(output):
    with TemporaryDirectory(prefix="wavesync-interference-") as directory:
        capture = Path(directory) / "paired.npz"
        with output.open("w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file, lineterminator="\n")
            writer.writerow((
                *COLUMNS[:4], "interference", *COLUMNS[4:],
                "selected_tone_counts", "selected_frequencies_hz",
            ))
            for jump, case, seed in product(LED_JUMPS, CASES, SEEDS):
                args = argparse.Namespace(
                    output=capture, bit_rate=BIT_RATE, frames=FRAMES, seed=seed,
                    ambient_dc=55, flicker_hz=100, swing=None, led_jump=jump,
                    noise_std=2, drift_ppm=500,
                )
                with redirect_stdout(None):
                    generate(
                        args,
                        interference=lambda primary, time_s, payload: (
                            matched_interference(case, primary, time_s, payload)
                        ),
                    )
                jump_range = (
                    "measured-range reference" if jump == 199
                    else "synthetic stress (outside measured range)"
                )
                for metrics in score_capture(capture, include_two_tone=True):
                    writer.writerow((BIT_RATE, jump, jump_range, 100, case, seed, *metrics))
                capture.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "-o", "--output", type=Path, default=Path("wavesync_interference.csv")
    )
    run(parser.parse_args().output)


if __name__ == "__main__":
    main()
