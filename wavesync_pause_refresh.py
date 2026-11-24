"""Compare preframe and pause-refreshed OOK interference fits at 500 bps."""

import argparse
import csv
from itertools import product
import math
from pathlib import Path

import numpy as np

from wavesync_baselines import adaptive, fit_idle_tones, middle_half_mean, tone_design
from wavesync_interference import BIT_RATE
from wavesync_sweep import FRAMES, SEEDS
from wavesync_synth import (
    FRAME_NUMBER_BITS, GUARD_BITS, IDLE_SAMPLES, PAYLOAD_BITS, PAYLOAD_START,
    PREAMBLE, SAMPLE_HZ, SWING_RANGE, adc_counts, optical_levels, prbs15, word_bits,
)

BLOCK_BITS = 32
SAMPLES_PER_BIT = SAMPLE_HZ // BIT_RATE
FRAME_START = IDLE_SAMPLES + GUARD_BITS * SAMPLES_PER_BIT
PAYLOAD_SAMPLE = FRAME_START + PAYLOAD_START * SAMPLES_PER_BIT
BLOCK_SAMPLES = BLOCK_BITS * SAMPLES_PER_BIT
BLOCK_COUNT = PAYLOAD_BITS // BLOCK_BITS
PAUSE_GUARD = 2  # Samples discarded at each edge to tolerate launch offset and drift.
LED_JUMPS = (25, 50)
PAUSE_LENGTHS_MS = (16, 32)
CASES = (
    "steady_two_tone", "block_1_start", "block_2_middle",
    "pause_2_middle", "block_4_start",
)
RECEIVERS = ("preframe_fit", "pause_refresh")


def generate_capture(seed, jump, pause_samples, block_starts, onset):
    rng = np.random.default_rng(seed)
    state = int(rng.integers(1, 32768))
    end = block_starts[-1] + BLOCK_SAMPLES
    sample_count = FRAME_START + math.ceil((end - FRAME_START) / (1 - 500e-6)) + 1
    index = np.arange(sample_count)
    time_s = index / SAMPLE_HZ
    pause_bits = pause_samples // SAMPLES_PER_BIT
    for frame in range(FRAMES):
        payload, state = prbs15(state)
        blocks = payload.reshape(BLOCK_COUNT, BLOCK_BITS)
        pieces = [PREAMBLE, word_bits(frame, FRAME_NUMBER_BITS), blocks[0]]
        for block in blocks[1:]:
            pieces.extend((np.zeros(pause_bits, dtype=np.uint8), block))
        bits = np.concatenate(pieces)

        swing = rng.uniform(*SWING_RANGE)
        phase = rng.uniform(0, 2 * np.pi)
        drift = rng.uniform(-500, 500)
        offset = rng.uniform(-0.5, 0.5)
        position = (index - FRAME_START + offset) * (1 + drift * 1e-6) / SAMPLES_PER_BIT
        ook, _ = optical_levels(position, bits)

        primary = (swing / 2) * np.sin(2 * np.pi * 100 * time_s + phase)
        secondary = (swing / 2) * np.sin(
            2 * np.pi * 137 * (time_s - time_s[PAYLOAD_SAMPLE])
        )
        # Use the same primary and post-onset amplitudes for all onset schedules.
        payload_span = slice(PAYLOAD_SAMPLE, end)
        scale = np.ptp(primary[payload_span]) / np.ptp((primary + secondary)[payload_span])
        secondary[:onset] = 0
        background = 55 + scale * (primary + secondary) + rng.normal(0, 2, sample_count)
        yield adc_counts(background + jump * ook), payload


def pause_basis(pause_samples, frequencies):
    """Prepare quadrature bases on the interior of a nominal LED-off pause."""
    time_s = np.arange(PAUSE_GUARD, pause_samples - PAUSE_GUARD) / SAMPLE_HZ
    phase = 2 * np.pi * frequencies[:, None] * time_s
    return np.stack((np.sin(phase), np.cos(phase)), axis=-1)


def pause_residual(adc, pause_start, pause_samples, frequencies, coefficients):
    primary = frequencies[:1]
    # In tone_design the sine columns precede the cosine columns.
    primary_coefficients = coefficients[[0, 1, 1 + len(frequencies)]]
    pause_index = pause_start + np.arange(PAUSE_GUARD, pause_samples - PAUSE_GUARD)
    residual = adc[pause_index] - tone_design(pause_index / SAMPLE_HZ, primary) @ primary_coefficients
    candidates = np.r_[np.arange(70.0, 201.0), frequencies[1:]]
    candidates = candidates[np.abs(candidates - primary[0]) >= SAMPLE_HZ / IDLE_SAMPLES]
    return pause_index, residual, primary, primary_coefficients, candidates


def best_secondary(bases, residual):
    transposed = bases.transpose(0, 2, 1)
    fits = np.linalg.solve(transposed @ bases, (transposed @ residual)[..., None])
    errors = residual - (bases @ fits)[..., 0]
    rss = np.einsum("ij,ij->i", errors, errors)
    best = int(np.argmin(rss))
    return best, fits[best, :, 0], rss[best]


def refresh_secondary(adc, pause_start, pause_samples, frequencies, coefficients, following):
    """Keep the idle DC and primary fit and reselect a secondary from this pause."""
    _, residual, primary, primary_coefficients, candidates = pause_residual(
        adc, pause_start, pause_samples, frequencies, coefficients
    )
    best, fit, rss = best_secondary(pause_basis(pause_samples, candidates), residual)

    template = tone_design(following / SAMPLE_HZ, primary) @ primary_coefficients
    size = residual.size
    penalty_ratio = np.exp(-3 * np.log(size) / size)
    if max(rss, size / 12) < penalty_ratio * max(residual @ residual, size / 12):
        time_s = (following - pause_start) / SAMPLE_HZ
        phase = 2 * np.pi * candidates[best] * time_s
        template += np.column_stack((np.sin(phase), np.cos(phase))) @ fit
    return template


def gated_refresh(adc, pause_start, pause_samples, frequencies, coefficients, current, min_gain):
    """Accept a pause-trained candidate only if it predicts held-out samples."""
    pause_index, residual, primary, primary_coefficients, candidates = pause_residual(
        adc, pause_start, pause_samples, frequencies, coefficients
    )
    bases = pause_basis(pause_samples, candidates)
    best, fit, _ = best_secondary(bases[:, ::2], residual[::2])
    held_out = pause_index[1::2]
    candidate_error = residual[1::2] - bases[best, 1::2] @ fit
    current_error = adc[held_out] - current(held_out)
    # Treat improvements below ADC rounding noise as inconclusive.
    current_rss = current_error @ current_error
    candidate_rss = max(candidate_error @ candidate_error, held_out.size / 12)
    if candidate_rss >= (1 - min_gain) * current_rss:
        return current

    # Keep the validated model itself, without fitting against held-out samples.
    frequency = candidates[best]

    def accepted(indices):
        template = tone_design(indices / SAMPLE_HZ, primary) @ primary_coefficients
        phase = 2 * np.pi * frequency * (indices - pause_start) / SAMPLE_HZ
        return template + np.column_stack((np.sin(phase), np.cos(phase))) @ fit

    return accepted


def decode_pair(adc, block_starts, pause_samples, *, min_gain=None):
    """Both receivers see only the ADC samples and the nominal schedule."""
    frequencies, coefficients = fit_idle_tones(adc[:IDLE_SAMPLES], SAMPLE_HZ)
    header = np.arange(FRAME_START, PAYLOAD_SAMPLE)
    blocks = [start + np.arange(BLOCK_SAMPLES) for start in block_starts]
    indices = np.concatenate((header, *blocks))
    def preframe_fit(samples):
        return tone_design(samples / SAMPLE_HZ, frequencies) @ coefficients

    current = preframe_fit
    preframe = adc[indices] - current(indices)
    refreshed = preframe.copy()
    # With no primary selected, retain the preframe model.
    if frequencies and pause_samples:
        for block_index, following in enumerate(blocks[1:], start=1):
            pause_start = block_starts[block_index] - pause_samples
            if min_gain is None:
                fit = refresh_secondary(
                    adc, pause_start, pause_samples, frequencies, coefficients, following
                )
            else:
                current = gated_refresh(
                    adc, pause_start, pause_samples, frequencies, coefficients,
                    current, min_gain,
                )
                fit = current(following)
            destination = PAYLOAD_START * SAMPLES_PER_BIT + block_index * BLOCK_SAMPLES
            refreshed[destination:destination + BLOCK_SAMPLES] = adc[following] - fit
    return [
        adaptive(middle_half_mean(values.reshape(-1, SAMPLES_PER_BIT)))
        for values in (preframe, refreshed)
    ]


def run(output):
    with output.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow((
            "bit_rate_bps", "led_jump_adc", "pause_ms", "onset_case", "seed", "receiver",
            "bit_errors", "total_bits", "ber", "frame_errors", "total_frames", "fer",
            "onset_sample", "first_refresh_payload_bit", "before_refresh_bit_errors",
            "before_refresh_total_bits", "after_refresh_bit_errors",
            "after_refresh_total_bits", "payload_throughput_bps", "framed_throughput_bps",
        ))
        for pause_ms in PAUSE_LENGTHS_MS:
            pause_samples = SAMPLE_HZ * pause_ms // 1000
            starts = PAYLOAD_SAMPLE + np.arange(BLOCK_COUNT) * (BLOCK_SAMPLES + pause_samples)
            onsets = (0, starts[0], starts[1] + BLOCK_SAMPLES // 2,
                      starts[2] - pause_samples // 2, starts[3])
            payload_samples = PAYLOAD_BITS * SAMPLES_PER_BIT + (BLOCK_COUNT - 1) * pause_samples
            throughput = PAYLOAD_BITS * SAMPLE_HZ / payload_samples
            framed = PAYLOAD_BITS * SAMPLE_HZ / (payload_samples + PAYLOAD_START * SAMPLES_PER_BIT)
            for jump, (case, onset), seed in product(LED_JUMPS, zip(CASES, onsets), SEEDS):
                first_refresh = np.searchsorted(starts[1:], onset, side="right") + 1
                split = first_refresh * BLOCK_BITS
                errors = np.zeros((len(RECEIVERS), 3), dtype=int)
                for adc, payload in generate_capture(seed, jump, pause_samples, starts, onset):
                    for totals, decoded in zip(errors, decode_pair(adc, starts, pause_samples)):
                        wrong = decoded != payload
                        totals += (np.count_nonzero(wrong[:split]),
                                   np.count_nonzero(wrong[split:]), int(wrong.any()))
                for receiver, (before, after, frames) in zip(RECEIVERS, errors):
                    total = before + after
                    writer.writerow((
                        BIT_RATE, jump, pause_ms, case, seed, receiver, total,
                        PAYLOAD_BITS * FRAMES, total / (PAYLOAD_BITS * FRAMES),
                        frames, FRAMES, frames / FRAMES, onset,
                        split if split < PAYLOAD_BITS else "", before, split * FRAMES,
                        after, (PAYLOAD_BITS - split) * FRAMES, throughput, framed,
                    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-o", "--output", type=Path, default=Path("wavesync_pause_refresh.csv"))
    run(parser.parse_args().output)


if __name__ == "__main__":
    main()
