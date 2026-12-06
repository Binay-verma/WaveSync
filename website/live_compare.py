"""Live comparison for the demo page: record the real optical link now, then decode the same
samples with the normal receiver and the improved classical receiver.

One live run follows the pilot protocol for a two-Uno signal recording at 500 bits/s
(hardware/wavesync_pilot_run.py, reused here): read the room light (BH1750), start the raw
logger (WaveSync_RawLogger, 4,000 samples/s), reset the transmitter (WaveSync_PRBS_TX) over
USB so it sends its 24 frames after the LED has been off for the first second, record 20 s,
run the intake check. Then the bit timing is found by lining up the known test pattern
(wavesync_labels.align, as for the benchmark) and both receivers decide every bit with that
same timing (wavesync_classical.level_a, through compare_core). Nothing is tuned on the run.

Raw recordings go to a folder outside Git (default C:/Users/Binay/WaveSync_live).
"""
import json
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import compare_core as core
from compare_core import ROOT

from hardware import wavesync_pilot_run as pilot  # noqa: E402
from wavesync_labels import align  # noqa: E402
from wavesync_ml import CALIBRATION, SAMPLE_HZ, load_adc  # noqa: E402
from wavesync_synth import GUARD_BITS  # noqa: E402

RATE = 500
SECONDS = pilot.RECORDINGS[("two_uno", "signal")][RATE]      # 20 s, as in the pilot
SEEN_LED_R = pilot.BLOCKED_R_NOISE                           # 0.1: blocked-light runs give about 0.04
DEFAULT_DATA_DIR = Path(r"C:\Users\Binay\WaveSync_live")
TX_FLAGS = f"-DWAVESYNC_BIT_RATE={RATE} -DWAVESYNC_FRAME_LIMIT={pilot.FRAME_LIMIT}"


def upload(sketch_dir, port, flags="", build_dir=None):
    """Compile and upload one sketch with arduino-cli. Raises RuntimeError with its output."""
    cli = pilot.arduino_cli()
    build = Path(build_dir) / (Path(sketch_dir).name + ("_" + pilot.safe(flags) if flags else ""))
    compile_cmd = [cli, "compile", "--fqbn", pilot.FQBN, "--build-path", str(build)]
    if flags:
        compile_cmd += ["--build-property", f"compiler.cpp.extra_flags={flags}"]
    compile_cmd.append(str(sketch_dir))
    upload_cmd = [cli, "upload", "-p", port, "--fqbn", pilot.FQBN, "--input-dir", str(build), str(sketch_dir)]
    for cmd in (compile_cmd, upload_cmd):
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            text = (r.stdout + r.stderr).strip().splitlines()
            raise RuntimeError(f"Upload of {Path(sketch_dir).name} to {port} failed: " + " ".join(text[-3:]))


class LiveCompare:
    def __init__(self, tx_port, rx_port, data_dir=DEFAULT_DATA_DIR):
        self.tx_port, self.rx_port = tx_port, rx_port
        self.data_dir = Path(data_dir)
        self.lock = threading.Lock()
        self.running = False
        self.step = ""
        self.error = None
        self.result = None
        self.history = []          # short summaries of this session's runs
        self.tx_busy_until = 0.0   # the transmitter sends a 24-frame burst after every reset

    # ---- boards ------------------------------------------------------------------------
    def install_sketches(self, say):
        """Upload the pilot sketches: raw logger to the receiver, PRBS transmitter (500 bps, 24 frames)."""
        build = self.data_dir / ".build"
        say(f"Uploading the raw logger to the receiver ({self.rx_port}) ...")
        upload(ROOT / "hardware" / "WaveSync_RawLogger", self.rx_port, "", build)
        say(f"Uploading the test-pattern transmitter to {self.tx_port} ...")
        upload(ROOT / "hardware" / "WaveSync_PRBS_TX", self.tx_port, TX_FLAGS, build)
        self._mark_tx_reset()   # the new transmitter sketch starts a burst at once

    def _mark_tx_reset(self):
        self.tx_busy_until = time.monotonic() + pilot.BOOT_WAIT_S + pilot.burst_seconds(RATE) + 0.5

    # ---- one live run ------------------------------------------------------------------
    def start(self, distance_cm):
        try:
            distance_cm = float(distance_cm)
        except (TypeError, ValueError):
            raise ValueError("Enter the LED-to-sensor distance in cm (a number).")
        if not 1 <= distance_cm <= 200:
            raise ValueError("The distance should be between 1 and 200 cm.")
        with self.lock:
            if self.running:
                raise ValueError("A live recording is already running.")
            self.running, self.error, self.result = True, None, None
            self.started = time.time()
        threading.Thread(target=self._run, args=(distance_cm,), daemon=True).start()

    def _say(self, text):
        self.step = text

    def _run(self, distance_cm):
        try:
            self.result = self._record_and_decode(distance_cm)
            r = self.result
            self.history.insert(0, {"time": r["time"], "distance_cm": r["distance_cm"], "lux": r["lux"],
                                    "ratio": r["ratio"], "normal": r["correct"]["normal"],
                                    "improved": r["correct"]["improved"]})
            self._say("Done.")
        except Exception as exc:   # shown on the page
            self.error = str(exc)
            self._say("Stopped.")
        finally:
            self.running = False

    def _record_and_decode(self, distance_cm):
        args = SimpleNamespace(rx_port=self.rx_port, tx_port=self.tx_port)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        item = {"setup": "two_uno", "capture": "signal", "rate": RATE, "lamp": "live-demo",
                "distance_cm": distance_cm, "session": "LIVE", "seconds": SECONDS}
        self.data_dir.mkdir(parents=True, exist_ok=True)
        path = self.data_dir / f"live_{stamp}_{RATE}bps_{distance_cm:g}cm.csv"

        wait = self.tx_busy_until - time.monotonic()
        if wait > 0:
            self._say(f"Waiting {wait:.0f} s: the transmitter is still sending its last burst ...")
            time.sleep(wait)

        self._say("Reading the room light (BH1750) ...")
        try:
            lux, _ = pilot.read_room(self.rx_port, distance=False)
        except Exception as exc:
            raise RuntimeError(f"Could not talk to the receiver on {self.rx_port} ({exc}). Is the raw logger "
                               f"sketch on it? Press 'Switch to live comparison' to upload it.")
        if not lux:
            raise RuntimeError(f"The receiver on {self.rx_port} did not answer the light-sensor query. Is the raw "
                               f"logger sketch on it? Press 'Switch to live comparison' to upload it.")

        self._say(f"Recording {SECONDS} s: LED off for the first second (room light only), then the "
                  f"transmitter sends 24 frames ...")
        holder = {}
        try:
            _, info = pilot.run_logger(args, item, path, lux["lux"],
                                       on_started=pilot.transmitter_reset(args, item, holder))
        except pilot.RecordingFailed as exc:
            raise RuntimeError(str(exc))
        finally:
            if "link" in holder:
                holder["link"].close()
                self._mark_tx_reset()   # closing the port may reset the transmitter
        try:
            tx = pilot.check_transmitter(item, info)
        except pilot.RecordingFailed as exc:
            raise RuntimeError(f"{exc} Is the test-pattern transmitter sketch on {self.tx_port}?")

        self._say("Checking the recording (dropped samples, LED swing, flicker) ...")
        report, _ = pilot.intake(path, SECONDS, float(tx["led_off_before_tx_start_s"]))
        self._say("Finding the bit timing and decoding with both receivers ...")
        result = decode(path, report, lux["lux"], distance_cm)
        path.with_suffix(".compare.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
        return result

    def state(self):
        out = {"running": self.running, "step": self.step, "error": self.error, "result": self.result,
               "history": self.history, "seconds": SECONDS}
        if self.running:
            out["elapsed_s"] = round(time.time() - self.started)
        return out


def decode(path, report, lux, distance_cm):
    """Both receivers on one recording (CSV path + its intake report)."""
    adc = load_adc(path)
    rep, _ = align(adc, SAMPLE_HZ, RATE, CALIBRATION, flicker="burst")
    if rep["coarse_correlation_r"] < SEEN_LED_R:
        raise RuntimeError(f"The receiver did not see the LED's test pattern (correlation "
                           f"{rep['coarse_correlation_r']}, about 0.04 with the light blocked). "
                           f"Point the LED at the photodiode and try again.")
    period = rep["bit_period_us"] * 1e-6 * SAMPLE_HZ
    first = rep["frame_preamble_starts_s"][0] * SAMPLE_HZ - period * GUARD_BITS
    an = core.analyse(adc, first, period)
    frame, start_bit = core.busiest_window(an)
    roles = {"normal": core.NORMAL, "phase1": core.PHASE1, "improved": core.IMPROVED}
    result = {
        "time": datetime.now().strftime("%H:%M:%S"), "file": path.name,
        "distance_cm": distance_cm, "bit_rate": RATE, "lux": round(lux, 1),
        "led_swing_adc": report.get("led_swing_adc_median"),
        "flicker_adc": report.get("flicker_peak_to_peak_adc"),
        "flicker_hz": report.get("strongest_frequency_hz"),
        "ratio": pilot.swing_to_flicker(report),
        "sample_rows": report.get("sample_rows"), "expected_rows": int(SECONDS * SAMPLE_HZ),
        "samples_at_1023": report.get("samples_at_adc_full_scale"),
        "pattern_correlation": rep["coarse_correlation_r"],
        "frames": {k: an["errors"][n] for k, n in roles.items()},
        "correct": {k: sum(1 for x in an["errors"][n] if x == 0) for k, n in roles.items()},
        "trace": core.trace(an, frame, start_bit, 40), "trace_frame": frame,
    }
    return result
