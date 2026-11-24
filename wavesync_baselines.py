"""Score classical WaveSync receivers with nominal frame timing supplied."""

import argparse
from pathlib import Path

import numpy as np

from wavesync_synth import FRAME_BITS, PAYLOAD_BITS, PAYLOAD_START, PREAMBLE


def adaptive(values):
    pilot = values[:PREAMBLE.size]
    off = pilot[PREAMBLE == 0].mean()
    on = pilot[PREAMBLE == 1].mean()
    threshold = (off + on) / 2
    return values[PAYLOAD_START:] > threshold


def middle_half_mean(windows):
    trim = windows.shape[1] // 4
    return windows[:, trim:windows.shape[1] - trim].mean(axis=1)


def idle_waveform(idle_adc, target_index, sample_hz):
    """Fit a repeating lamp template from LED-off samples near 100 Hz."""
    idle = idle_adc.astype(np.float64)
    centered = idle - idle.mean()
    if not np.any(centered):
        return np.full(target_index.shape, idle.mean()), np.nan

    fft_size = 16 * idle.size
    magnitude = np.abs(np.fft.rfft(centered * np.hanning(idle.size), n=fft_size))
    frequencies = np.fft.rfftfreq(fft_size, d=1 / sample_hz)
    search = np.flatnonzero((frequencies >= 90) & (frequencies <= 110))
    peak = search[np.argmax(magnitude[search])]
    left, middle, right = magnitude[peak - 1:peak + 2]
    curvature = left - 2 * middle + right
    shift = 0 if curvature >= 0 else 0.5 * (left - right) / curvature
    frequency = (peak + np.clip(shift, -0.5, 0.5)) * sample_hz / fft_size

    bins = 32
    idle_phase = (np.arange(idle.size) * frequency / sample_hz) % 1
    phase_bin = np.floor(idle_phase * bins).astype(int)
    counts = np.bincount(phase_bin, minlength=bins)
    sums = np.bincount(phase_bin, weights=idle, minlength=bins)
    observed = counts > 0
    centers = (np.arange(bins) + 0.5) / bins
    target_phase = (target_index * frequency / sample_hz) % 1
    template = np.interp(
        target_phase, centers[observed], sums[observed] / counts[observed], period=1
    )
    return template, frequency


TWO_TONE_RECEIVER = "OOK up-to-two-tone subtraction + average"


def strongest_idle_frequency(residual, sample_hz):
    """Locate the strongest in-band FFT peak with sub-bin interpolation."""
    fft_size = 16 * residual.size
    centered = residual - residual.mean()
    power = np.abs(np.fft.rfft(centered * np.hanning(residual.size), n=fft_size)) ** 2
    frequencies = np.fft.rfftfreq(fft_size, d=1 / sample_hz)
    search = np.flatnonzero(
        (frequencies >= 70) & (frequencies <= 200) & (frequencies < sample_hz / 2)
    )
    peak = search[np.argmax(power[search])]
    left, middle, right = power[peak - 1:peak + 2]
    curvature = left - 2 * middle + right
    shift = 0 if curvature >= 0 else 0.5 * (left - right) / curvature
    return float(np.clip((peak + np.clip(shift, -0.5, 0.5)) * sample_hz / fft_size, 70, 200))


def tone_design(time_s, frequencies):
    phase = 2 * np.pi * time_s[:, None] * frequencies
    return np.column_stack((np.ones(time_s.size), np.sin(phase), np.cos(phase)))


def fit_idle_tones(idle_adc, sample_hz):
    """Fit up to two sinusoids, adding a tone only when idle BIC improves."""
    idle = idle_adc.astype(np.float64)
    time_s = np.arange(idle.size) / sample_hz
    frequencies = ()
    coefficients = np.array([idle.mean()])
    residual = idle - coefficients[0]
    # A tone adds three parameters: frequency and two quadrature coefficients.
    bic_ratio = np.exp(-3 * np.log(idle.size) / idle.size)
    # Below the variance of one-count ADC rounding, residual reductions
    # should not justify a more complex model.
    rss_floor = idle.size / 12
    for _ in range(2):
        candidate = (*frequencies, strongest_idle_frequency(residual, sample_hz))
        design = tone_design(time_s, candidate)
        fitted, _, _, _ = np.linalg.lstsq(design, idle, rcond=None)
        updated = idle - design @ fitted
        if max(updated @ updated, rss_floor) >= bic_ratio * max(
            residual @ residual, rss_floor
        ):
            break
        frequencies, coefficients, residual = candidate, fitted, updated
    return frequencies, coefficients


def decode_two_tone(ook_adc, sample_hz, bit_rate, idle_samples, start):
    samples_per_bit = sample_hz // bit_rate
    stop = start + FRAME_BITS * samples_per_bit
    frequencies, coefficients = fit_idle_tones(ook_adc[:idle_samples], sample_hz)
    target_time = np.arange(start, stop) / sample_hz
    lamp = tone_design(target_time, frequencies) @ coefficients
    corrected = (ook_adc[start:stop] - lamp).reshape(-1, samples_per_bit)
    return adaptive(middle_half_mean(corrected)), frequencies


def decode(ook_adc, manchester_adc, sample_hz, bit_rate, idle_samples, start):
    samples_per_bit = sample_hz // bit_rate
    stop = start + FRAME_BITS * samples_per_bit
    ook = ook_adc[start:stop].astype(np.float64).reshape(-1, samples_per_bit)
    manchester = manchester_adc[start:stop].reshape(-1, samples_per_bit)
    center_samples = ook[:, samples_per_bit // 2]
    lamp, frequency = idle_waveform(
        ook_adc[:idle_samples], np.arange(start, stop), sample_hz
    )
    corrected = ook - lamp.reshape(ook.shape)
    half = samples_per_bit // 2
    first_half = manchester[:, :half].mean(axis=1)
    second_half = manchester[:, half:].mean(axis=1)

    return {
        "OOK fixed midpoint (150 ADC)": center_samples[PAYLOAD_START:] > 150,
        "OOK adaptive midpoint": adaptive(center_samples),
        "OOK adaptive bit average": adaptive(middle_half_mean(ook)),
        "OOK idle subtraction + average": adaptive(middle_half_mean(corrected)),
        "Manchester half-bit decision": (first_half > second_half)[PAYLOAD_START:],
    }, frequency


def evaluate(path):
    with np.load(path, allow_pickle=False) as data:
        ook = data["ook_adc"]
        manchester = data["manchester_adc"]
        truth = data["payload"]
        sample_hz = int(data["sample_hz"].item())
        bit_rate = int(data["bit_rate_bps"].item())
        idle_samples = int(data["idle_samples"].item())
        start = int(data["preamble_start_sample"].item())
        ceiling = int(data["adc_ceiling"].item())

    if ook.ndim != 2 or not ook.shape[0] or ook.shape != manchester.shape:
        raise ValueError("Expected non-empty, paired OOK and Manchester sample arrays")
    if truth.shape != (ook.shape[0], PAYLOAD_BITS):
        raise ValueError("Expected one 128-bit payload per pair of captures")
    if bit_rate <= 0 or sample_hz % (2 * bit_rate) or sample_hz <= 220:
        raise ValueError("Expected an even number of samples per bit and a sample rate above 220 Hz")
    samples_per_bit = sample_hz // bit_rate
    stop = start + FRAME_BITS * samples_per_bit
    if not 0 < idle_samples <= start < stop <= ook.shape[1] or idle_samples < sample_hz / 20:
        raise ValueError("Capture lacks the required LED-off and nominal frame samples")

    counts = {}
    estimated_frequencies = []
    for ook_frame, manchester_frame, payload in zip(ook, manchester, truth):
        estimates, frequency = decode(
            ook_frame, manchester_frame, sample_hz, bit_rate, idle_samples, start
        )
        if np.isfinite(frequency):
            estimated_frequencies.append(frequency)
        for name, decoded in estimates.items():
            errors = int(np.count_nonzero(decoded != payload))
            totals = counts.setdefault(name, [0, 0])
            totals[0] += errors
            totals[1] += int(errors > 0)

    payload_start = start + PAYLOAD_START * samples_per_bit
    print(f"{truth.shape[0]} synthetic frames, {truth.size} bits per receiver, {bit_rate} bps")
    print(f"{'Receiver':36} {'Bit errors':>10} {'BER':>10} {'Frame errors':>12} {'FER':>10}")
    for name, (bits, frames) in counts.items():
        print(
            f"{name:36} {bits:10d} {bits / truth.size:10.3%} "
            f"{frames:12d} {frames / len(truth):10.3%}"
        )
    for label, adc in (("OOK", ook), ("Manchester", manchester)):
        at_ceiling = (adc[:, payload_start:stop] == ceiling).mean()
        print(f"{label} nominal payload samples at ceiling: {at_ceiling:.2%}")
    if estimated_frequencies:
        print(f"Median idle flicker estimate: {np.median(estimated_frequencies):.2f} Hz")
    else:
        print("Idle flicker estimate unavailable: the idle recordings are constant.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    args = parser.parse_args()
    try:
        evaluate(args.capture)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
