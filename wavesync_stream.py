"""Run the streaming (Uno-style) stronger receiver, hardware/ws_stream/ws_stream.h, offline.

The C file is compiled for the laptop with gcc (MinGW) into the scratch folder given by
--build-dir or WAVESYNC_BUILD, then fed raw ADC samples. Level (a): the receiver's
flicker-corrected residual is decided with the same supplied timing and per-frame
preamble midpoint as wavesync_classical.level_a. Level (b): frames found by the C code's
own streaming preamble search, scored by the pilot intake rule.
"""

import os
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from wavesync_classical import FRAME_COUNT, FRAME_TOTAL, PAYLOAD_OFFSET, GUARD_BITS, bit_values, frame_decisions
from wavesync_offline import Frame

SOURCE = Path(__file__).with_name("hardware") / "ws_stream"
SAMPLE_HZ = 4000
CALIBRATION_SAMPLES = 3000          # 0-0.75 s LED-off window, as for every receiver
FUNDAMENTAL_HZ = 100.0              # nominal: twice the 50 Hz mains


def dphi(fundamental_hz=FUNDAMENTAL_HZ):
    return int(round(fundamental_hz / SAMPLE_HZ * 2 ** 32))


def build(build_dir=None, harmonics=10, split=1):
    build_dir = Path(build_dir or os.environ.get("WAVESYNC_BUILD") or tempfile.gettempdir())
    build_dir.mkdir(parents=True, exist_ok=True)
    exe = build_dir / f"ws_host_{harmonics}_{split}.exe"
    sources = [SOURCE.with_name("ws_stream_host") / "wavesync_stream_host.c", SOURCE / "ws_sine.c", SOURCE / "ws_stream.h"]
    if not exe.exists() or exe.stat().st_mtime < max(p.stat().st_mtime for p in sources):
        subprocess.run(["gcc", "-O2", "-std=c99", f"-DWS_NH={harmonics}", f"-DWS_SPLIT={split}", "-o", str(exe),
                        str(sources[0]), str(sources[1])], check=True, capture_output=True)
    return exe


def run(adc, bit_rate, exe):
    """(residual in ADC counts, list of Frame) from the C receiver."""
    with tempfile.TemporaryDirectory() as folder:
        source, target = Path(folder) / "in.u16", Path(folder) / "out.i16"
        np.clip(np.asarray(adc), 0, 1023).astype("<u2").tofile(source)
        spb = SAMPLE_HZ // bit_rate
        output = subprocess.run([str(exe), str(source), str(target), str(spb), str(CALIBRATION_SAMPLES), str(dphi())],
                                check=True, capture_output=True, text=True).stdout
        residual = np.fromfile(target, dtype="<i2").astype(float) / 16
    frames = []
    for line in output.splitlines():
        start, number, payload = line.split()
        bits = np.unpackbits(np.frombuffer(bytes.fromhex(payload), dtype=np.uint8)).astype(bool)
        frames.append(Frame(int(start) / SAMPLE_HZ, int(number), bits, 0.0))
    return residual, frames


def level_a_decisions(residual, first, period):
    starts = first + period * FRAME_TOTAL * np.arange(FRAME_COUNT)
    decided = [frame_decisions(bit_values(residual, s, period, FRAME_TOTAL))[0] for s in starts]
    return np.array([d[PAYLOAD_OFFSET - GUARD_BITS:] for d in decided])
