"""Describe lamp flicker in LED-off raw logger captures: level, size, spectrum and the average waveform over one mains cycle.

Usage: python wavesync_flicker_profile.py OUT.png CAPTURE.csv [CAPTURE.csv ...]
"""
import csv
import sys
from pathlib import Path

import numpy as np

RATE = 4000.0


def load(path):
    with open(path, encoding="utf-8") as file:
        adc = np.array([int(row["adc"]) for row in csv.DictReader(file)], dtype=float)
    return adc


def spectrum(x):
    """One-sided amplitude spectrum: a sine of amplitude A shows as about A."""
    window = np.hanning(x.size)
    values = np.fft.rfft((x - x.mean()) * window)
    amplitude = 2 * np.abs(values) / window.sum()
    freqs = np.fft.rfftfreq(x.size, 1 / RATE)
    return freqs, amplitude


def amplitude_near(freqs, amplitude, target, half_width=1.0):
    near = (freqs > target - half_width) & (freqs < target + half_width)
    index = np.flatnonzero(near)[np.argmax(amplitude[near])]
    return freqs[index], amplitude[index]


def profile(path):
    adc = load(path)
    freqs, amp = spectrum(adc)
    band = freqs > 20
    order = np.argsort(amp[band])[::-1]
    peaks, used = [], []
    for index in order:
        f = freqs[band][index]
        if all(abs(f - g) > 3 for g in used):
            peaks.append((round(float(f), 1), round(float(amp[band][index]), 2)))
            used.append(f)
        if len(peaks) == 5:
            break
    # Mains frequency from the 100 Hz line (twice mains), then fold over one 50 Hz cycle.
    f100, a100 = amplitude_near(freqs, amp, 100.0)
    mains = f100 / 2
    phase = (np.arange(adc.size) / RATE * mains) % 1.0
    bins = np.minimum((phase * 80).astype(int), 79)
    cycle = np.array([adc[bins == b].mean() for b in range(80)])
    harmonics = {h: round(float(amplitude_near(freqs, amp, h * mains, 0.6)[1]), 2) for h in (1, 2, 3, 4, 6)}
    ac = adc - adc.mean()
    return {
        "file": Path(path).name,
        "mean_adc": round(float(adc.mean()), 1),
        "peak_to_peak_adc": int(np.ptp(adc)),
        "p1_to_p99_adc": round(float(np.percentile(adc, 99) - np.percentile(adc, 1)), 1),
        "ac_rms_adc": round(float(ac.std()), 2),
        "mains_hz_from_100hz_line": round(float(mains), 2),
        "amplitude_at_harmonics_of_mains": {f"{h * 50} Hz": v for h, v in harmonics.items()},
        "strongest_peaks_hz_amplitude": peaks,
        "cycle_peak_to_peak_adc": round(float(np.ptp(cycle)), 1),
        "cycle_fraction_above_midpoint": round(float(np.mean(cycle > (cycle.max() + cycle.min()) / 2)), 2),
    }, cycle


def main():
    out = Path(sys.argv[1])
    results = []
    for path in sys.argv[2:]:
        report, cycle = profile(path)
        results.append((report, cycle))
        print(report)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    figure, axis = plt.subplots(figsize=(8, 4.5))
    t_ms = (np.arange(80) + 0.5) / 80 * 20
    for report, cycle in results:
        axis.plot(t_ms, cycle - cycle.mean(), label=report["file"].replace("_two_uno", ""))
    axis.set_xlabel("time within one 50 Hz mains cycle (ms)")
    axis.set_ylabel("A0 minus its mean (ADC counts)")
    axis.set_title("Average lamp flicker over one mains cycle (LED off)")
    axis.legend(fontsize=7)
    axis.grid(alpha=0.3)
    figure.tight_layout()
    figure.savefig(out, dpi=120)
    print("plot", out)


if __name__ == "__main__":
    main()
