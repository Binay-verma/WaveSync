"""Validate and score a WaveSync two-Uno pilot capture (signal or LED-off)."""

import argparse
import csv
import json
import math
from pathlib import Path
import sys

import numpy as np

from wavesync_baselines import fit_idle_tones, tone_design
from wavesync_labels import coarse_align, remove_flicker, transmitted_bits, burst_template
from wavesync_offline import BIT_RATES, Capture, decode_capture
from wavesync_synth import ADC_MAX, LM358_CEILING, PAYLOAD_BITS, SAMPLE_HZ, prbs15


BENCH_FRAME_COUNT = 24
BENCH_SEED = 0x5A3D
METADATA_COLUMNS = (
    "mode", "capture", "lamp", "lux", "distance_cm", "bit_rate_bps",
    "session", "sample_rate_hz", "adc_bits",
)
SAMPLE_COLUMNS = ("sample_index", "time_us", "adc")
RAW_LABEL_COLUMNS = (
    "true_bit", "frame_number", "symbol_in_frame", "sample_in_symbol", "symbol_role",
)


def read_raw_bench_capture(path, seconds):
    """Validate the logger's original 250 or 500 bps, 10-bit raw CSV."""
    if path.suffix.lower() != ".csv":
        raise ValueError("use the finished .csv file from a successful capture")
    expected = math.ceil(seconds * SAMPLE_HZ)
    adc = []
    metadata = None
    check_settings = {
        "mode": "raw", "sample_rate_hz": str(SAMPLE_HZ), "adc_bits": "10",
    }
    allowed = {
        "capture": ("signal", "ambient", "blocked"),
        "bit_rate_bps": tuple(str(rate) for rate in BIT_RATES),
    }
    required = set(METADATA_COLUMNS + SAMPLE_COLUMNS)
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, strict=True)
        fields = reader.fieldnames or ()
        missing = required.difference(fields)
        if missing:
            raise ValueError(f"missing CSV columns: {', '.join(sorted(missing))}")
        if len(set(fields)) != len(fields):
            raise ValueError("CSV column names must be unique")
        for index, row in enumerate(reader):
            if index >= expected:
                raise ValueError(f"expected {expected:,} samples for {seconds:g} s, got more")
            measured = {name: row[name] for name in METADATA_COLUMNS}
            if metadata is None:
                metadata = measured
                for name, value in check_settings.items():
                    if metadata[name] != value:
                        raise ValueError(f"pilot capture requires {name}={value}")
                for name, values in allowed.items():
                    if metadata[name] not in values:
                        raise ValueError(f"pilot capture requires {name} in {', '.join(values)}")
                if not all((metadata[name] or "").strip() for name in ("lamp", "session")):
                    raise ValueError("lamp and session labels are required")
                try:
                    lux = float(metadata["lux"])
                    distance = float(metadata["distance_cm"])
                except (ValueError, TypeError) as error:
                    raise ValueError("lux and distance_cm must be numeric") from error
                if not (math.isfinite(lux) and lux >= 0 and math.isfinite(distance) and distance > 0):
                    raise ValueError("lux must be nonnegative and distance_cm positive")
            elif measured != metadata:
                raise ValueError(f"capture metadata changed at CSV line {reader.line_num}")

            if any(row.get(name) for name in RAW_LABEL_COLUMNS):
                raise ValueError(f"raw CSV contains transmitter labels at line {reader.line_num}")
            try:
                sample, time_us, value = (int(row[name]) for name in SAMPLE_COLUMNS)
            except (ValueError, TypeError) as error:
                raise ValueError(f"invalid sample at CSV line {reader.line_num}") from error
            if sample != index:
                raise ValueError(f"sample index gap or reset at CSV line {reader.line_num}: "
                                 f"expected {index}, got {sample}")
            if time_us != index * 1_000_000 // SAMPLE_HZ:
                raise ValueError(f"unexpected nominal timestamp at CSV line {reader.line_num}")
            if not 0 <= value <= ADC_MAX:
                raise ValueError(f"ADC outside 0–{ADC_MAX} at CSV line {reader.line_num}")
            adc.append(value)
    if len(adc) != expected:
        raise ValueError(f"expected {expected:,} samples for {seconds:g} s, got {len(adc):,}")
    return Capture(np.array(adc), SAMPLE_HZ, len(adc) / SAMPLE_HZ), metadata


def score_bench_frames(detections, duration_s):
    """Match by frame number before checking payloads against firmware PRBS truth."""
    matched = {}
    duplicates = []
    unexpected = []
    for frame in sorted(detections, key=lambda frame: frame.start_s):
        if not 0 <= frame.number < BENCH_FRAME_COUNT:
            unexpected.append(frame.number)
        elif frame.number in matched:
            duplicates.append(frame.number)
        else:
            matched[frame.number] = frame

    results = []
    state = BENCH_SEED
    for number in range(BENCH_FRAME_COUNT):
        payload, state = prbs15(state)
        frame = matched.get(number)
        if frame is None:
            results.append({"frame_number": number, "status": "missed"})
        else:
            errors = int(np.count_nonzero(frame.payload != payload))
            results.append({
                "frame_number": number,
                "status": "corrupt" if errors else "correct",
                "start_s": frame.start_s,
                "bit_errors": errors,
            })
    bit_errors = sum(row.get("bit_errors", 0) for row in results)
    correct = sum(row["status"] == "correct" for row in results)
    matched_bits = len(matched) * PAYLOAD_BITS
    return {
        "expected_frames": BENCH_FRAME_COUNT,
        "detected_frames": len(detections),
        "matched_frames": len(matched),
        "missed_frames": BENCH_FRAME_COUNT - len(matched),
        "corrupt_matched_frames": len(matched) - correct,
        "correct_frames": correct,
        "duplicate_frame_numbers": duplicates,
        "unexpected_frame_numbers": unexpected,
        "bit_errors_in_matched_frames": bit_errors,
        "bits_in_matched_frames": matched_bits,
        "matched_ber": bit_errors / matched_bits if matched_bits else None,
        "fer": (BENCH_FRAME_COUNT - correct) / BENCH_FRAME_COUNT,
        "goodput_bps": correct * PAYLOAD_BITS / duration_s,
        "frames": results,
    }


def strongest_frequency(values, sample_hz, low_hz=5.0):
    """Strongest spectral peak above low_hz, up to the Nyquist frequency."""
    centered = values - values.mean()
    power = np.abs(np.fft.rfft(centered * np.hanning(values.size))) ** 2
    frequencies = np.fft.rfftfreq(values.size, d=1 / sample_hz)
    band = np.flatnonzero(frequencies >= low_hz)
    return round(float(frequencies[band[np.argmax(power[band])]]), 2)


def known_sequence_correlation(capture, bit_rate, calibration, start_window_s):
    """Best Pearson r between the known 24-frame burst and the flicker-corrected trace."""
    trace = remove_flicker(capture.adc.astype(float), capture.sample_hz, calibration)
    bits, _ = transmitted_bits()
    start_s, bit_s, r = coarse_align(trace, capture.sample_hz, bits, bit_rate, start_window_s)
    template = burst_template(bits, capture.sample_hz, bit_s)
    window = trace[int(round(start_s * capture.sample_hz)):][:template.size]
    on = template[:window.size] == 1
    return {
        "r": round(r, 4), "start_s": round(start_s, 6),
        "bit_period_us": round(bit_s * 1e6, 3),
        "search_window_s": [round(edge, 3) for edge in start_window_s],
        "mean_on_minus_off_adc": round(float(window[on].mean() - window[~on].mean()), 2),
    }


def inspect_capture(path, seconds, calibration, tx_start_s=None):
    capture, metadata = read_raw_bench_capture(path, seconds)
    bit_rate = int(metadata["bit_rate_bps"])
    signal = metadata["capture"] == "signal"
    blocked = metadata["capture"] == "blocked"
    frames = decode_capture(capture, calibration, bit_rate)
    times = np.arange(capture.adc.size) / capture.sample_hz
    # An LED-off recording uses its whole length for the flicker measurement.
    transmitting = signal or blocked
    in_window = (times >= calibration[0]) & (times < calibration[1])
    idle = capture.adc[in_window] if transmitting else capture.adc
    tones, coefficients = fit_idle_tones(idle, capture.sample_hz)
    notes = [
        "Timestamps are derived from the logger sample counter at the nominal rate.",
        "The fitted tones are searched between 70 and 200 Hz only; "
        "strongest_frequency_hz searches the whole band from 5 Hz to the Nyquist frequency.",
        "The Phase 1 amplifier ceiling is a reference. Counts at or above it alone do not establish clipping.",
    ]
    if float(metadata["lux"]) == 0:
        notes.append("Check whether lux=0 represents a missing measurement.")
    report = {
        "file": path.name,
        "metadata": metadata,
        "sample_rows": int(capture.adc.size),
        "nominal_duration_s": capture.duration_s,
        "flicker_window_s": list(calibration) if transmitting else [0.0, capture.duration_s],
        "flicker_peak_to_peak_adc": int(np.ptp(idle)),
        "flicker_mean_adc": round(float(idle.mean()), 2),
        "flicker_fitted_tones_hz": [round(float(tone), 2) for tone in tones],
        "strongest_frequency_hz": strongest_frequency(idle.astype(float), capture.sample_hz),
        "adc_min": int(capture.adc.min()),
        "adc_max": int(capture.adc.max()),
        "samples_at_adc_zero": int(np.count_nonzero(capture.adc == 0)),
        "samples_at_adc_full_scale": int(np.count_nonzero(capture.adc == ADC_MAX)),
        "phase1_amplifier_ceiling_reference_adc": LM358_CEILING,
        "samples_at_or_above_phase1_ceiling": int(np.count_nonzero(capture.adc >= LM358_CEILING)),
    }
    if transmitting:
        burst_s = len(transmitted_bits()[0]) / bit_rate
        # The host's transmitter start time narrows the search; otherwise search after calibration.
        window = ((tx_start_s - 0.05, tx_start_s + 0.15) if tx_start_s is not None
                  else (calibration[1], capture.duration_s - burst_s))
        report["known_sequence_correlation"] = known_sequence_correlation(
            capture, bit_rate, calibration, window)
    if blocked:
        # The light path was blocked: decoded frames or a correlation clearly
        # above noise would mean the bits reach A0 by another path.
        report["decoded_frames"] = len(frames)
        report["decoded_frame_numbers"] = [frame.number for frame in frames]
        notes.append("Blocked-light control: expect no decoded frames and a correlation r near 0 "
                     "(noise level about 0.1 or less); compare mean_on_minus_off_adc with the signal run's LED swing.")
        report["notes"] = notes
        return report
    if not signal:
        # No light was sent, so every decoded frame is a false detection.
        report["false_detections"] = len(frames)
        report["false_detection_frame_numbers"] = [frame.number for frame in frames]
        report["notes"] = notes
        return report

    swings = [frame.swing_adc for frame in frames]
    first = min(frames, key=lambda frame: frame.start_s) if frames else None
    report["designated_calibration_s"] = list(calibration)
    report["led_swing_adc_median"] = round(float(np.median(swings)), 1) if swings else None
    report["first_frame"] = (None if first is None else
                             {"frame_number": first.number, "start_s": round(first.start_s, 6)})
    # The LED is first switched on at the leading 1 of frame 0's preamble. Light
    # inside the calibration window would also raise its peak-to-peak range.
    # Protocol revision (2026-12-05): the peak-to-peak rule is applied after
    # subtracting the lamp tones fitted on the window, so strong flicker at a
    # weak LED swing does not fail it, while an LED step still leaves a large residual.
    window_time = times[in_window] - times[in_window][0]
    residual = idle - tone_design(window_time, tones) @ coefficients
    report["calibration_residual_peak_to_peak_adc"] = round(float(np.ptp(residual)), 1)
    report["calibration_led_off_check"] = bool(
        first is not None and first.number == 0 and first.start_s >= calibration[1]
        and np.ptp(residual) < 0.5 * np.median(swings))
    report["score"] = score_bench_frames(frames, capture.duration_s)
    notes[1:1] = [
        "Frame scoring assumes one uninterrupted transmitter reset and frames 0–23 sent in full.",
        "Frame matching uses numbers only. There is no independent transmitter timing trace; "
        "plausible false detections can be counted as matches.",
        "calibration_led_off_check requires frame 0 to be the first detection, to start after the "
        "calibration window, and the window's peak-to-peak range after subtracting the fitted lamp tones "
        "(calibration_residual_peak_to_peak_adc) to be below half the median LED swing. "
        "The decoder only searches after the window, so a frame inside it would show up as a missed frame 0.",
    ]
    report["notes"] = notes
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--seconds", type=float, default=20, help="logger's requested duration")
    parser.add_argument("--tx-start-s", type=float,
                        help="host-measured transmitter start, seconds after capture start (narrows the search)")
    parser.add_argument("--calibration", nargs=2, type=float, default=(0.0, 0.75),
                        metavar=("START_S", "END_S"), help="designated LED-off interval (signal captures)")
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or not 0 < args.seconds <= 86400:
        parser.error("seconds must be positive and at most 86400")
    try:
        report = inspect_capture(args.capture, args.seconds, args.calibration, args.tx_start_s)
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(2, f"Capture check failed: {error}\n")
    json.dump(report, sys.stdout, indent=2, allow_nan=False)
    print()


if __name__ == "__main__":
    main()
