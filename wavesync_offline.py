"""Acquire and decode 250 or 500 bps no-pause OOK frames from a raw ADC CSV."""

import argparse
import csv
from dataclasses import dataclass
from pathlib import Path
import sys

import numpy as np

from wavesync_baselines import fit_idle_tones, tone_design
from wavesync_synth import FRAME_BITS, PAYLOAD_START, PREAMBLE

BIT_RATE = 500  # Default; the Phase 1 synthetic experiment uses this rate.
BIT_RATES = (250, 500)
CLOCK_TOLERANCE = 0.002
IDLE_CHECK_BITS = 3
PREAMBLE_OFF = PREAMBLE == 0
PREAMBLE_ON = PREAMBLE == 1
TIME_UNITS = {"s": 1.0, "ms": 1e-3, "us": 1e-6}


@dataclass(frozen=True)
class Capture:
    adc: np.ndarray
    sample_hz: float
    duration_s: float


@dataclass(frozen=True)
class Frame:
    start_s: float
    number: int
    payload: np.ndarray
    score: float
    # High minus low level of the two-level fit after flicker removal, in ADC counts.
    swing_adc: float = float("nan")


def load_capture(path, *, adc_column="adc", time_column="time_us", time_unit="us", sample_hz=None,
                 bit_rate=BIT_RATE):
    """Read named columns and put timestamped samples on a uniform time grid."""
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        required = {adc_column} if sample_hz is not None else {adc_column, time_column}
        if not required.issubset(reader.fieldnames or ()):
            raise ValueError(f"CSV requires columns {', '.join(sorted(required))}")
        adc = []
        timestamps = []
        for row in reader:
            try:
                adc.append(float(row[adc_column]))
                if sample_hz is None:
                    timestamps.append(float(row[time_column]))
            except (TypeError, ValueError) as error:
                raise ValueError(f"invalid sample on CSV line {reader.line_num}") from error

    adc = np.array(adc)
    if len(adc) < 2 or not np.all(np.isfinite(adc) & (adc >= 0) & (adc <= 1023)):
        raise ValueError("expected at least two finite 10-bit ADC samples")
    if sample_hz is not None:
        if not np.isfinite(sample_hz) or sample_hz < 4 * bit_rate:
            raise ValueError("sample rate must be at least four samples per bit")
        return Capture(adc, sample_hz, len(adc) / sample_hz)

    timestamps = np.array(timestamps)
    time_s = (timestamps - timestamps[0]) * TIME_UNITS[time_unit]
    steps = np.diff(time_s)
    if not np.all(np.isfinite(time_s)) or np.any(steps <= 0):
        raise ValueError("timestamps must be finite and strictly increasing")
    step = float(np.median(steps))
    if np.max(steps) > 1.75 * step:
        raise ValueError("timestamp gaps exceed the supported sample jitter")
    # Endpoints estimate the long-run cadence even if timestamps are quantized.
    grid = np.linspace(0, time_s[-1], len(adc))
    sample_hz = (len(adc) - 1) / time_s[-1]
    if sample_hz < 4 * bit_rate:
        raise ValueError("sample rate must be at least four samples per bit")
    return Capture(np.interp(grid, time_s, adc), sample_hz, time_s[-1] + 1 / sample_hz)


def average_bits(integral, starts, periods, offsets):
    """Average the middle half of each bit using a piecewise-constant ADC trace."""
    left = starts[:, None] + (offsets + 0.25) * periods[:, None] + 0.5
    right = left + 0.5 * periods[:, None]
    grid = np.arange(integral.size)
    return (np.interp(right, grid, integral) - np.interp(left, grid, integral)) / (
        0.5 * periods[:, None]
    )


def preamble_cost(preamble, idle):
    low = preamble[..., PREAMBLE_OFF].mean(axis=-1)
    high = preamble[..., PREAMBLE_ON].mean(axis=-1)
    span = np.maximum(high - low, 1)
    expected = low[..., None] + PREAMBLE * (high - low)[..., None]
    norm_error = np.sqrt(np.mean((preamble - expected) ** 2, axis=-1)) / span
    midpoint = (high + low) / 2
    valid = ((high - low >= 10)
             & np.all((preamble > midpoint[..., None]) == PREAMBLE, axis=-1)
             & (np.max(idle, axis=-1) < midpoint))
    return np.where(valid, norm_error, np.inf), low, high


def refine(integral, start, period, sample_hz):
    """Refine start and clock period using preamble and unsupervised two-level fit."""
    starts, periods = np.meshgrid(
        start + np.arange(-1.0, 1.01, 0.25),
        period * (1 + np.linspace(-CLOCK_TOLERANCE, CLOCK_TOLERANCE, 9)),
    )
    starts, periods = starts.ravel(), periods.ravel()
    available = ((starts - IDLE_CHECK_BITS * periods >= 0)
                 & (starts + FRAME_BITS * periods <= integral.size - 0.5))
    starts, periods = starts[available], periods[available]
    if not len(starts):
        return None
    samples = average_bits(integral, starts, periods, np.arange(-IDLE_CHECK_BITS, FRAME_BITS))
    pilot = samples[:, IDLE_CHECK_BITS:IDLE_CHECK_BITS + PREAMBLE.size]
    costs, low, high = preamble_cost(pilot, samples[:, :IDLE_CHECK_BITS])
    bits = samples[:, IDLE_CHECK_BITS:]
    midpoint = (low + high) / 2
    hard = bits > midpoint[:, None]
    error = bits - np.where(hard, high[:, None], low[:, None])
    fit_cost = np.sqrt(np.mean(error ** 2, axis=1)) / np.maximum(high - low, 1)
    cost = costs + fit_cost
    best = int(np.argmin(cost))
    if not np.isfinite(cost[best]):
        return None
    number = int("".join(map(str, hard[best, PREAMBLE.size:PAYLOAD_START].astype(int))), 2)
    return Frame(float(starts[best] / sample_hz), number, hard[best, PAYLOAD_START:],
                 float(cost[best]), float(high[best] - low[best]))


def sequence(candidates, bit_rate=BIT_RATE):
    """Prefer the longest time-feasible modulo frame-number progression."""
    lengths = [1] * len(candidates)
    scores = [frame.score for frame in candidates]
    parents = [None] * len(candidates)
    for i, frame in enumerate(candidates):
        for j, previous in enumerate(candidates[:i]):
            advance = (frame.number - previous.number) % 65536
            elapsed = frame.start_s - previous.start_s
            # Missing frames need at least their own airtime. Gaps may be arbitrary.
            if not 0 < advance <= (elapsed + 0.001) * bit_rate / (FRAME_BITS * (1 - CLOCK_TOLERANCE)):
                continue
            proposal = (lengths[j] + 1, -(scores[j] + frame.score))
            if proposal > (lengths[i], -scores[i]):
                lengths[i], scores[i], parents[i] = proposal[0], -proposal[1], j
    if not candidates:
        return []
    i = max(range(len(candidates)), key=lambda index: (lengths[index], -scores[index]))
    frames = []
    while i is not None:
        frames.append(candidates[i])
        i = parents[i]
    return frames[::-1]


def decode_capture(capture, calibration, bit_rate=BIT_RATE):
    """Return frames using only capture samples and an LED-off interval in seconds."""
    if bit_rate not in BIT_RATES:
        raise ValueError(f"bit rate must be one of {BIT_RATES}")
    begin, end = calibration
    if not 0 <= begin < end <= capture.duration_s:
        raise ValueError("calibration must lie inside the capture")
    sample_hz = capture.sample_hz
    time_s = np.arange(len(capture.adc)) / sample_hz
    idle = capture.adc[(time_s >= begin) & (time_s < end)]
    if len(idle) / sample_hz < 0.2:
        raise ValueError("calibration requires at least 0.2 seconds of LED-off samples")
    tones, coefficients = fit_idle_tones(idle, sample_hz)
    origin = time_s[np.searchsorted(time_s, begin)]
    corrected = capture.adc - tone_design(time_s - origin, tones) @ coefficients
    return acquire(corrected, sample_hz, end, bit_rate)


def acquire(corrected, sample_hz, search_from_s, bit_rate=BIT_RATE):
    """Preamble search and frame refinement on a flicker-corrected ADC trace."""
    end = search_from_s
    integral = np.r_[0.0, np.cumsum(corrected)]
    period = sample_hz / bit_rate
    # The preamble is short enough to scan at the nominal period, then
    # refine the full frame over candidate start offsets and periods.
    offset = np.arange(-IDLE_CHECK_BITS, PREAMBLE.size)
    starts = np.arange(max(end * sample_hz, IDLE_CHECK_BITS * period),
                       len(corrected) - FRAME_BITS * period * (1 - CLOCK_TOLERANCE), 0.5)
    peaks = []
    for batch in np.array_split(starts, max(1, (len(starts) + 8191) // 8192)):
        if not len(batch):
            continue
        values = average_bits(integral, batch, np.full(len(batch), period), offset)
        cost, _, _ = preamble_cost(values[:, IDLE_CHECK_BITS:], values[:, :IDLE_CHECK_BITS])
        peaks.extend((float(start), float(score)) for start, score in zip(batch, cost) if score <= 0.22)
    # Collapse the fractional phases of each preamble while retaining
    # distinct preambles for frame-number consistency checks.
    candidates = []
    for start, _ in sorted(peaks, key=lambda peak: peak[1]):
        if any(abs(start / sample_hz - frame.start_s) < 1 / bit_rate for frame in candidates):
            continue
        frame = refine(integral, start, period, sample_hz)
        if frame is not None:
            candidates.append(frame)
    return sequence(sorted(candidates, key=lambda frame: frame.start_s), bit_rate)


def write_frames(file, frames):
    writer = csv.writer(file, lineterminator="\n")
    writer.writerow(("start_s", "frame_number", "payload_hex", "fit_score"))
    for frame in frames:
        payload = np.packbits(frame.payload).tobytes().hex()
        writer.writerow((f"{frame.start_s:.9f}", frame.number, payload, f"{frame.score:.6f}"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--adc-column", default="adc")
    parser.add_argument("--time-column", default="time_us")
    parser.add_argument("--bit-rate", type=int, choices=BIT_RATES, default=BIT_RATE)
    parser.add_argument("--time-unit", choices=TIME_UNITS, default="us")
    parser.add_argument("--sample-hz", type=float, help="use a supplied cadence in place of timestamps")
    parser.add_argument("--calibration", type=float, nargs=2, required=True, metavar=("START_S", "END_S"),
                        help="designated LED-off interval, relative to the first logged sample")
    args = parser.parse_args()
    try:
        capture = load_capture(args.capture, adc_column=args.adc_column, time_column=args.time_column,
                               time_unit=args.time_unit, sample_hz=args.sample_hz,
                               bit_rate=args.bit_rate)
        write_frames(sys.stdout, decode_capture(capture, args.calibration, args.bit_rate))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
