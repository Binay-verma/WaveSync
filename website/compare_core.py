"""Normal vs improved receiver on one recording: shared by make_comparison.py (committed
recordings) and live_compare.py (a recording made live in the demo).

Uses the committed Phase 3 code: wavesync_classical.level_a gives every receiver the same
bit timing and returns its payload decisions. The extra signals (raw samples, flicker-removed
samples, thresholds) are rebuilt with the same steps, only for the trace figure.
"""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wavesync_classical import (FLICKER_PASSES, FRAME_COUNT, FRAME_TOTAL, PAYLOAD_OFFSET, bit_values,  # noqa: E402
                                burst_cleaned, frame_decisions, idle_corrected, level_a)
from wavesync_labels import flicker_fundamental, transmitted_bits  # noqa: E402
from wavesync_ml import SAMPLE_HZ  # noqa: E402

NORMAL, PHASE1, IMPROVED = "fixed threshold", "adaptive midpoint", "through-burst harmonic"


def analyse(adc, first, period):
    """Decisions and bit errors per frame for every receiver, plus the signals they look at."""
    bits, _ = transmitted_bits()
    truth = bits.reshape(FRAME_COUNT, FRAME_TOTAL)[:, PAYLOAD_OFFSET:].astype(bool)
    decisions = level_a(adc, first, period)
    errors = {n: np.count_nonzero(d != truth, axis=1).tolist() for n, d in decisions.items()}

    starts = first + period * FRAME_TOTAL * np.arange(FRAME_COUNT)
    raw = adc.astype(float)
    _, fixed_thr = frame_decisions(bit_values(raw, starts[0], period, FRAME_TOTAL, middle_half=False))
    two_tone = idle_corrected(adc, "tones")
    current = [frame_decisions(bit_values(two_tone, s, period, FRAME_TOTAL))[0] for s in starts]
    fundamental = flicker_fundamental(raw, SAMPLE_HZ)
    for _ in range(FLICKER_PASSES):
        cleaned = burst_cleaned(raw, [(s, period, d) for s, d in zip(starts, current)], fundamental)
        current = [frame_decisions(bit_values(cleaned, s, period, FRAME_TOTAL))[0] for s in starts]
    return {"truth": truth, "decisions": decisions, "errors": errors, "raw": raw, "cleaned": cleaned,
            "starts": starts, "period": period, "fixed_threshold": float(fixed_thr)}


def correct_frames(an):
    return {n: sum(1 for x in e if x == 0) for n, e in an["errors"].items()}


def example(an, frame):
    return {"frame": frame, "sent": an["truth"][frame].astype(int).tolist(),
            "decided": {n: an["decisions"][n][frame].astype(int).tolist() for n in an["decisions"]}}


def trace(an, frame, start_bit, nbits):
    """Raw and flicker-removed samples of `nbits` payload bits of one frame."""
    period, starts = an["period"], an["starts"]
    cleaned = an["cleaned"]
    clean_thr = frame_decisions(bit_values(cleaned, starts[frame], period, FRAME_TOTAL))[1]
    pay0 = starts[frame] + period * (PAYLOAD_OFFSET + start_bit)
    lo, hi = int(np.floor(pay0)), int(np.ceil(pay0 + period * nbits))
    sel = slice(start_bit, start_bit + nbits)
    return {"t0_sample": lo, "first_payload_bit": start_bit, "samples_per_bit": period,
            "first_bit_sample": pay0 - lo,
            "raw": an["raw"][lo:hi].round(1).tolist(), "cleaned": cleaned[lo:hi].round(1).tolist(),
            "fixed_threshold": round(an["fixed_threshold"], 1), "cleaned_threshold": round(float(clean_thr), 1),
            "sent": an["truth"][frame][sel].astype(int).tolist(),
            "fixed": an["decisions"][NORMAL][frame][sel].astype(int).tolist(),
            "harmonic": an["decisions"][IMPROVED][frame][sel].astype(int).tolist()}


def busiest_window(an, nbits=40, step=8):
    """(frame, start bit) of the stretch where the normal receiver made the most errors."""
    wrong = an["decisions"][NORMAL] != an["truth"]
    best = (0, 0, -1)
    for f in range(wrong.shape[0]):
        for s in range(0, wrong.shape[1] - nbits + 1, step):
            n = int(wrong[f, s:s + nbits].sum())
            if n > best[2]:
                best = (f, s, n)
    return best[0], best[1]
