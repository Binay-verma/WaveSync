"""Generate paired synthetic OOK and Manchester captures for WaveSync."""

import argparse
import math
from pathlib import Path

import numpy as np

SAMPLE_HZ = 4000
ADC_MAX = 1023
LM358_CEILING = 715
IDLE_SAMPLES = 1600
GUARD_BITS = 8
FRAME_NUMBER_BITS = 16
PAYLOAD_BITS = 128
BIT_RATES = (100, 250, 500, 1000)
SWING_RANGE = (46, 67)  # Peak-to-peak ADC counts.
LED_JUMP_RANGE = (199, 650)


def word_bits(value, width):
    return np.array(
        [(value >> shift) & 1 for shift in range(width - 1, -1, -1)],
        dtype=np.uint8,
    )


PREAMBLE = word_bits(0xD5CB, 16)
PAYLOAD_START = PREAMBLE.size + FRAME_NUMBER_BITS
FRAME_BITS = PAYLOAD_START + PAYLOAD_BITS


def prbs15(state):
    payload = np.empty(PAYLOAD_BITS, dtype=np.uint8)
    for i in range(PAYLOAD_BITS):
        payload[i] = state & 1
        feedback = (state ^ (state >> 1)) & 1
        state = (state >> 1) | (feedback << 14)
    return payload, state


def optical_levels(position, bits):
    """Convert positions in bit periods from the preamble to LED states."""
    active = (position >= 0) & (position < bits.size)
    active_position = position[active]
    bit_index = active_position.astype(np.int64)
    first_half = active_position - bit_index < 0.5

    ook = np.zeros(position.size, dtype=np.uint8)
    manchester = np.zeros_like(ook)
    ook[active] = bits[bit_index]
    manchester[active] = np.where(
        first_half, bits[bit_index], 1 - bits[bit_index]
    )
    return ook, manchester


def adc_counts(analog):
    amplifier_output = np.clip(analog, 0, LM358_CEILING)
    return np.clip(np.rint(amplifier_output), 0, ADC_MAX).astype(np.uint16)


def generate(args, interference=None):
    """Generate paired captures, optionally replacing the analog flicker waveform."""
    rng = np.random.default_rng(args.seed)
    prbs_seed = int(rng.integers(1, 32768))
    state = prbs_seed
    samples_per_bit = SAMPLE_HZ // args.bit_rate
    preamble_start = IDLE_SAMPLES + GUARD_BITS * samples_per_bit
    nominal_frame_samples = FRAME_BITS * samples_per_bit
    slow_ratio = 1 - args.drift_ppm * 1e-6
    # Include the last bit even when the simulated transmitter runs slowly.
    sample_count = preamble_start + math.ceil(nominal_frame_samples / slow_ratio) + 1
    sample_index = np.arange(sample_count)
    time_s = sample_index / SAMPLE_HZ

    shape = (args.frames, sample_count)
    ook_adc = np.empty(shape, dtype=np.uint16)
    manchester_adc = np.empty_like(ook_adc)
    ook_tx = np.empty(shape, dtype=np.uint8)
    manchester_tx = np.empty_like(ook_tx)
    payloads = np.empty((args.frames, PAYLOAD_BITS), dtype=np.uint8)
    conditions = np.empty((args.frames, 5), dtype=np.float64)

    for frame in range(args.frames):
        payload, state = prbs15(state)
        payloads[frame] = payload
        bits = np.concatenate(
            (PREAMBLE, word_bits(frame & 0xFFFF, FRAME_NUMBER_BITS), payload)
        )

        swing = rng.uniform(*SWING_RANGE) if args.swing is None else args.swing
        jump = rng.uniform(*LED_JUMP_RANGE) if args.led_jump is None else args.led_jump
        phase = rng.uniform(0, 2 * np.pi)
        drift_ppm = rng.uniform(-args.drift_ppm, args.drift_ppm)
        offset = rng.uniform(-0.5, 0.5)
        conditions[frame] = swing, jump, phase, drift_ppm, offset

        # Positive drift advances the transmitter faster on the receiver clock.
        clock_ratio = 1 + drift_ppm * 1e-6
        position = (sample_index - preamble_start + offset) * clock_ratio / samples_per_bit
        ook_tx[frame], manchester_tx[frame] = optical_levels(position, bits)

        # The measured swing is peak-to-peak, twice the sine's amplitude.
        flicker = (swing / 2) * np.sin(2 * np.pi * args.flicker_hz * time_s + phase)
        if interference is not None:
            payload_start = preamble_start + PAYLOAD_START * samples_per_bit
            payload_stop = preamble_start + nominal_frame_samples
            flicker = interference(flicker, time_s, slice(payload_start, payload_stop))
        noise = rng.normal(0, args.noise_std, size=sample_count)
        background = args.ambient_dc + flicker + noise
        ook_adc[frame] = adc_counts(background + jump * ook_tx[frame])
        manchester_adc[frame] = adc_counts(background + jump * manchester_tx[frame])

    with args.output.open("xb") as file:
        np.savez_compressed(
            file,
            ook_adc=ook_adc,
            manchester_adc=manchester_adc,
            ook_tx_level=ook_tx,
            manchester_tx_level=manchester_tx,
            payload=payloads,
            sample_hz=SAMPLE_HZ,
            bit_rate_bps=args.bit_rate,
            idle_samples=IDLE_SAMPLES,
            preamble_start_sample=preamble_start,
            adc_ceiling=LM358_CEILING,
            seed=args.seed,
            prbs_seed=prbs_seed,
            ambient_dc=args.ambient_dc,
            flicker_hz=args.flicker_hz,
            noise_std=args.noise_std,
            conditions=conditions,
            condition_columns=np.array([
                "swing_adc", "led_jump_adc", "lamp_phase_rad",
                "clock_drift_ppm", "launch_offset_samples",
            ]),
        )
    print(f"Saved {args.frames} paired frames to {args.output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--bit-rate", type=int, choices=BIT_RATES, default=250)
    parser.add_argument("--frames", type=int, default=24)
    parser.add_argument("--seed", type=int, default=10)
    parser.add_argument("--ambient-dc", type=float, default=55)
    parser.add_argument("--flicker-hz", type=float, default=100)
    parser.add_argument("--swing", type=float, help="Override peak-to-peak ADC swing")
    parser.add_argument("--led-jump", type=float, help="Override LED-on ADC jump")
    parser.add_argument("--noise-std", type=float, default=2)
    parser.add_argument("--drift-ppm", type=float, default=500, help="Maximum absolute drift")
    args = parser.parse_args()

    if args.frames < 1 or args.seed < 0:
        parser.error("frames must be positive and seed must be non-negative")
    for name in ("ambient_dc", "noise_std", "drift_ppm", "swing", "led_jump"):
        value = getattr(args, name)
        if value is not None and (not math.isfinite(value) or value < 0):
            parser.error(f"{name} must be finite and non-negative")
    if not 0 <= args.flicker_hz < SAMPLE_HZ / 2:
        parser.error("flicker-hz must be non-negative and below half the sample rate")
    if args.drift_ppm > 10000:
        parser.error("drift-ppm must be at most 10000")
    if args.output.suffix.lower() != ".npz":
        parser.error("output must end in .npz")

    try:
        generate(args)
    except OSError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
