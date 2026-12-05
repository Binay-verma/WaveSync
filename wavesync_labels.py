"""Per-sample bit labels for a two-Uno capture by aligning the known transmitted burst.

The transmitter sends frames 0-23 once after a reset: each frame has 8 LED-off
symbols, preamble 0xD5CB, a 16-bit frame number and 128 PRBS15 payload bits
(seed 0x5A3D, advancing only through payloads). This tool

1. removes the lamp flicker fitted on the designated LED-off window,
2. finds the start time and transmitter bit period that maximise the
   correlation between the whole known burst and the recording,
3. measures where the ADC crosses halfway between its off and on levels at
   every LED switch, and fits one straight line (one bit period, separate
   offsets for switching on and off) through those crossing times,
4. labels every sample with the LED state the fitted line predicts, marking
   samples within --uncertain-samples of a switch as uncertain.

No receiver decisions are used. The report gives the crossing residuals and
checks that the labels reproduce all 24 payloads from the recorded ADC values.

--flicker burst (added 2026-12-05 for lamps with sharp flicker such as L3) replaces
step 1 after a first alignment: the mains flicker is modelled as 10 harmonics of
the 100 Hz line (frequency measured on the whole recording, 95-105 Hz) and re-fitted
in 0.25 s segments through the whole recording, with the known LED pattern from the
first alignment as an extra term so the LED steps are not fitted away. The
alignment then runs again on the cleaned signal (two passes). The default
(--flicker idle) is the original method.
"""

import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np

from wavesync_baselines import fit_idle_tones, tone_design
from wavesync_synth import FRAME_NUMBER_BITS, GUARD_BITS, PAYLOAD_BITS, PREAMBLE, prbs15, word_bits

FRAMES = 24
SEED = 0x5A3D
FRAME_SYMBOLS = GUARD_BITS + PREAMBLE.size + FRAME_NUMBER_BITS + PAYLOAD_BITS
PAYLOAD_OFFSET = FRAME_SYMBOLS - PAYLOAD_BITS
RATE_TOLERANCE = 0.005  # Search transmitter clock errors up to +/-0.5%.
RATE_STEPS = 201
# --flicker burst settings. 50 Hz mains gives flicker at about 100 Hz and its multiples.
FLICKER_BAND_HZ = (95.0, 105.0)
FLICKER_HARMONICS = 10        # 100 Hz to about 1 kHz; the L3 lamp showed lines up to 1 kHz.
FLICKER_SEGMENT_S = 0.25      # The mains frequency wanders slowly; re-fit phase and size often.
FLICKER_PASSES = 2
# Constrained alignment (protocol revision v3.6): priors narrow the coarse search only; the
# final line fit through the switch crossings is unconstrained. Both windows are wider than
# label checks A (+/-10 ppm) and B (13.5-17.0 ms) so the checks still test the result.
CLOCK_PRIOR_PPM = (-321.5, 50.0)      # Median clock of the strong recordings, +/-50 ppm.
CLOCK_PRIOR_STEPS = 21                # 5 ppm steps.
START_PRIOR_S = (0.010, 0.020)        # Burst start after the transmitter's start report.


def transmitted_bits(frames=FRAMES):
    """Optical state of every symbol in one burst, and the payloads."""
    state = SEED
    symbols, payloads = [], []
    for number in range(frames):
        payload, state = prbs15(state)
        payloads.append(payload)
        symbols.extend((np.zeros(GUARD_BITS, dtype=np.uint8), PREAMBLE,
                        word_bits(number, FRAME_NUMBER_BITS), payload))
    return np.concatenate(symbols).astype(np.uint8), payloads


def remove_flicker(adc, sample_hz, calibration):
    time_s = np.arange(adc.size) / sample_hz
    window = (time_s >= calibration[0]) & (time_s < calibration[1])
    tones, coefficients = fit_idle_tones(adc[window], sample_hz)
    origin = time_s[np.argmax(window)]
    return adc - tone_design(time_s - origin, tones) @ coefficients


def burst_template(bits, sample_hz, bit_s):
    """LED state at each sample when the burst starts exactly at sample 0."""
    count = int(np.ceil(bits.size * bit_s * sample_hz))
    position = np.arange(count) / sample_hz / bit_s
    return bits[np.minimum(position.astype(int), bits.size - 1)].astype(float)


def flicker_fundamental(adc, sample_hz):
    """Frequency of the strongest line in FLICKER_BAND_HZ over the whole recording."""
    x = adc - adc.mean()
    size = 4 * (1 << int(np.ceil(np.log2(x.size))))
    power = np.abs(np.fft.rfft(x * np.hanning(x.size), n=size)) ** 2
    frequencies = np.fft.rfftfreq(size, d=1 / sample_hz)
    search = np.flatnonzero((frequencies >= FLICKER_BAND_HZ[0]) & (frequencies <= FLICKER_BAND_HZ[1]))
    peak = search[np.argmax(power[search])]
    left, middle, right = power[peak - 1:peak + 2]
    curvature = left - 2 * middle + right
    shift = 0 if curvature >= 0 else 0.5 * (left - right) / curvature
    return float((peak + np.clip(shift, -0.5, 0.5)) * sample_hz / size)


def placed_template(size, sample_hz, bits, start_s, bit_s):
    """LED state (0/1) at every sample of a recording for a burst at start_s."""
    led = np.zeros(size)
    template = burst_template(bits, sample_hz, bit_s)
    first = int(round(start_s * sample_hz))
    end = min(first + template.size, size)
    if end > first:
        led[first:end] = template[:end - first]
    return led


def remove_flicker_through_burst(adc, sample_hz, led, fundamental_hz,
                                 harmonics=FLICKER_HARMONICS, segment_s=FLICKER_SEGMENT_S):
    """Subtract an offset and mains harmonics fitted per segment, with the LED as a regressor."""
    adc = adc.astype(float)
    time_s = np.arange(adc.size) / sample_hz
    frequencies = [k * fundamental_hz for k in range(1, harmonics + 1) if k * fundamental_hz < sample_hz / 2]
    segment = int(round(segment_s * sample_hz))
    bounds = list(range(0, adc.size, segment)) + [adc.size]
    if len(bounds) > 2 and bounds[-1] - bounds[-2] < segment // 2:
        del bounds[-2]  # Join a short last piece to the segment before it.
    cleaned = np.empty_like(adc)
    for low, high in zip(bounds[:-1], bounds[1:]):
        flicker = tone_design(time_s[low:high], np.array(frequencies))  # offset, sines, cosines
        design = np.column_stack((led[low:high], flicker))
        coefficients, *_ = np.linalg.lstsq(design, adc[low:high], rcond=None)
        cleaned[low:high] = adc[low:high] - flicker @ coefficients[1:]
    return cleaned


def coarse_align(signal, sample_hz, bits, bit_rate, start_window_s=None, clock_prior_ppm=None):
    """Best (start_s, bit_s, pearson_r) over integer-sample starts and clock rates.

    clock_prior_ppm=(centre, half_width) limits the clock search to that range (constrained
    alignment, protocol revision v3.6) in CLOCK_PRIOR_STEPS steps.
    """
    x = signal - signal.mean()
    cumulative = np.r_[0.0, np.cumsum(x)]
    cumulative_sq = np.r_[0.0, np.cumsum(x * x)]
    best = (0.0, 1 / bit_rate, -np.inf)
    if clock_prior_ppm is None:
        relatives = np.linspace(-RATE_TOLERANCE, RATE_TOLERANCE, RATE_STEPS)
    else:
        centre, half = clock_prior_ppm
        relatives = np.linspace(centre - half, centre + half, CLOCK_PRIOR_STEPS) * 1e-6
    for relative in relatives:
        bit_s = 1 / (bit_rate * (1 + relative))
        template = burst_template(bits, sample_hz, bit_s)
        template -= template.mean()
        length = template.size
        if length >= x.size:
            continue
        size = 1 << int(np.ceil(np.log2(x.size + length)))
        products = np.fft.irfft(np.fft.rfft(x, size) * np.conj(np.fft.rfft(template, size)), size)
        lags = np.arange(x.size - length + 1)
        if start_window_s is not None:
            low, high = (int(round(edge * sample_hz)) for edge in start_window_s)
            lags = lags[(lags >= max(low, 0)) & (lags <= high)]
        if not lags.size:
            continue
        sums = cumulative[lags + length] - cumulative[lags]
        centred = cumulative_sq[lags + length] - cumulative_sq[lags] - sums ** 2 / length
        r = products[lags] / np.sqrt(np.maximum(centred, 1e-12) * (template @ template))
        index = int(np.argmax(r))
        if r[index] > best[2]:
            best = (lags[index] / sample_hz, bit_s, float(r[index]))
    return best


def find_crossings(signal, sample_hz, bits, start_s, bit_s, low, high):
    """Measured mid-level crossing time for every LED switch in the burst."""
    middle = (low + high) / 2
    previous = np.r_[0, bits[:-1]]
    edges = np.flatnonzero(bits != previous).tolist() + [bits.size]  # Final switch-off.
    rows = []
    for k in edges:
        rising = k < bits.size and bits[k] == 1
        predicted = (start_s + k * bit_s) * sample_hz
        left = max(int(np.floor(predicted - 0.5 * bit_s * sample_hz)), 1)
        right = min(int(np.ceil(predicted + 0.5 * bit_s * sample_hz)), signal.size - 1)
        best = None
        for j in range(left, right + 1):
            a, b = signal[j - 1], signal[j]
            if (a < middle <= b) if rising else (a >= middle > b):
                crossing = j - 1 + (middle - a) / (b - a)
                if best is None or abs(crossing - predicted) < abs(best - predicted):
                    best = crossing
        if best is not None:
            rows.append((k, rising, best))
    return rows


def fit_line(crossings):
    """Sample position = offset(direction) + slope * bit index, by least squares."""
    k = np.array([row[0] for row in crossings], float)
    rising = np.array([row[1] for row in crossings])
    position = np.array([row[2] for row in crossings])
    design = np.column_stack((rising.astype(float), (~rising).astype(float), k))
    (rise_offset, fall_offset, slope), *_ = np.linalg.lstsq(design, position, rcond=None)
    residual = position - design @ np.array((rise_offset, fall_offset, slope))
    return rise_offset, fall_offset, slope, residual, rising


def align(adc, sample_hz, bit_rate, calibration, start_window_s=None, uncertain_samples=1.0,
          flicker="idle", tx_start_s=None):
    """tx_start_s (the transmitter's start report) switches on the constrained alignment."""
    bits, payloads = transmitted_bits()
    clock_prior = None
    if tx_start_s is not None:
        start_window_s = (tx_start_s + START_PRIOR_S[0], tx_start_s + START_PRIOR_S[1])
        clock_prior = CLOCK_PRIOR_PPM
    signal = remove_flicker(adc.astype(float), sample_hz, calibration)
    start_s, bit_s, r = coarse_align(signal, sample_hz, bits, bit_rate, start_window_s, clock_prior)
    flicker_report = {"flicker_method": flicker, "constrained": tx_start_s is not None}
    if flicker == "burst":
        fundamental = flicker_fundamental(adc.astype(float), sample_hz)
        for _ in range(FLICKER_PASSES):
            led = placed_template(adc.size, sample_hz, bits, start_s, bit_s)
            signal = remove_flicker_through_burst(adc, sample_hz, led, fundamental)
            start_s, bit_s, r = coarse_align(signal, sample_hz, bits, bit_rate, start_window_s, clock_prior)
        flicker_report.update(flicker_fundamental_hz=round(fundamental, 4),
                              flicker_harmonics=FLICKER_HARMONICS, flicker_segment_s=FLICKER_SEGMENT_S)
    elif flicker != "idle":
        raise ValueError(f"unknown flicker method {flicker!r}")
    template = burst_template(bits, sample_hz, bit_s)
    window = signal[int(round(start_s * sample_hz)):][:template.size]
    low = float(np.median(window[template[:window.size] == 0]))
    high = float(np.median(window[template[:window.size] == 1]))
    crossings = find_crossings(signal, sample_hz, bits, start_s, bit_s, low, high)
    rise_offset, fall_offset, slope, residual, rising = fit_line(crossings)

    # Labels: state after the last fitted switch at or before each sample.
    previous = np.r_[0, bits[:-1]]
    edges = np.array(np.flatnonzero(bits != previous).tolist() + [bits.size])
    edge_rising = np.r_[bits[edges[:-1]] == 1, False]
    edge_position = np.where(edge_rising, rise_offset, fall_offset) + slope * edges
    after = np.r_[bits[edges[:-1]], 0]
    index = np.arange(adc.size, dtype=float)
    last = np.searchsorted(edge_position, index, side="right") - 1
    label = np.where(last >= 0, after[np.maximum(last, 0)], 0).astype(np.uint8)
    following = np.clip(np.searchsorted(edge_position, index), 1, edge_position.size - 1)
    nearest = np.minimum(np.abs(index - edge_position[following - 1]),
                         np.abs(edge_position[following] - index))
    uncertain = nearest < uncertain_samples
    centre = (rise_offset + fall_offset) / 2
    bit_index = np.floor((index - centre) / slope).astype(int)

    # Check: every payload bit read from the certain samples labelled with it.
    middle = (low + high) / 2
    frame_errors = []
    for number, payload in enumerate(payloads):
        decided = np.empty(PAYLOAD_BITS, dtype=np.uint8)
        for bit in range(PAYLOAD_BITS):
            chosen = (bit_index == number * FRAME_SYMBOLS + PAYLOAD_OFFSET + bit) & ~uncertain
            decided[bit] = signal[chosen].mean() > middle if chosen.any() else 255
        frame_errors.append(int(np.count_nonzero(decided != payload)))
    inside = (bit_index >= 0) & (bit_index < bits.size)
    agree = (signal > middle) == label.astype(bool)
    report = {
        **flicker_report,
        "coarse_correlation_r": round(r, 4),
        "start_s": round(start_s, 6),
        "bit_period_us": round(slope / sample_hz * 1e6, 4),
        "transmitter_clock_error_ppm": round((1 / bit_rate) / (slope / sample_hz) * 1e6 - 1e6, 1),
        "led_low_adc": round(low, 1), "led_high_adc": round(high, 1),
        "switches_expected": int(edges.size), "switches_measured": len(crossings),
        "switch_on_minus_off_delay_samples": round(rise_offset - fall_offset, 3),
        "residual_rms_samples": round(float(np.sqrt(np.mean(residual ** 2))), 3),
        "residual_p99_abs_samples": round(float(np.percentile(np.abs(residual), 99)), 3),
        "residual_max_abs_samples": round(float(np.max(np.abs(residual))), 3),
        "residual_rms_switch_on": round(float(np.sqrt(np.mean(residual[rising] ** 2))), 3),
        "residual_rms_switch_off": round(float(np.sqrt(np.mean(residual[~rising] ** 2))), 3),
        "uncertain_within_samples": uncertain_samples,
        "samples_in_burst": int(np.count_nonzero(inside)),
        "uncertain_samples_in_burst": int(np.count_nonzero(uncertain & inside)),
        "certain_sample_agreement": round(float(np.mean(agree[inside & ~uncertain])), 6),
        "uncertain_sample_agreement": round(float(np.mean(agree[inside & uncertain])), 6),
        "payload_bit_errors_per_frame": frame_errors,
        "payloads_reproduced": sum(error == 0 for error in frame_errors),
        "frame_preamble_starts_s": [round((centre + slope * (n * FRAME_SYMBOLS + GUARD_BITS)) / sample_hz, 6)
                                    for n in range(FRAMES)],
    }
    columns = {"label_bit": label, "label_uncertain": uncertain.astype(np.uint8), "bit_index": bit_index}
    return report, columns


def read_capture(path):
    with path.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    adc = np.array([int(row["adc"]) for row in rows])
    meta = rows[0]
    return adc, float(meta["sample_rate_hz"]), int(meta["bit_rate_bps"]), rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("capture", type=Path, help="two-Uno raw signal CSV from hardware/wavesync_log.py")
    parser.add_argument("--calibration", nargs=2, type=float, default=(0.0, 0.75), metavar=("START_S", "END_S"))
    parser.add_argument("--uncertain-samples", type=float, default=1.0)
    parser.add_argument("--flicker", choices=("idle", "burst"), default="idle",
                        help="idle: tones fitted on the calibration window (original); "
                             "burst: mains harmonics re-fitted through the burst")
    parser.add_argument("--labels-out", type=Path, help="write a per-sample label CSV (keep outside Git)")
    args = parser.parse_args()
    adc, sample_hz, bit_rate, rows = read_capture(args.capture)
    report, columns = align(adc, sample_hz, bit_rate, args.calibration, uncertain_samples=args.uncertain_samples,
                            flicker=args.flicker)
    report = {"file": args.capture.name, **report}
    if args.labels_out:
        with args.labels_out.open("x", encoding="utf-8", newline="") as file:
            writer = csv.writer(file, lineterminator="\n")
            writer.writerow(("sample_index", "adc", "label_bit", "label_uncertain", "bit_index"))
            for i, row in enumerate(rows):
                writer.writerow((row["sample_index"], row["adc"], columns["label_bit"][i],
                                 columns["label_uncertain"][i], columns["bit_index"][i]))
        report["labels_out"] = str(args.labels_out)
    json.dump(report, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
