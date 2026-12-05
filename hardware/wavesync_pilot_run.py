"""Guided WaveSync Phase 2 pilot: 2 lamps x 2 distances x 250/500 bps x 2 sessions.

Plan v2 (2026-12-05). For every combination it records, in this order:
  two-Uno signal, two-Uno LED-off, two-Uno blocked-light control
  (transmitter running, opaque barrier in the light path).
Plan v1 also recorded single-Uno signal, LED-off and blocked-light runs. It was
replaced because the single-Uno sketch drops samples while transmitting (see
wavesync_progress.json); training labels now come from two-Uno signal captures
aligned offline with wavesync_labels.py.
It prints the physical setup before each recording and waits for Enter, uploads
the right sketch with the right build flags, reads lux (BH1750) before and after
and distance (HC-SR04) before each recording, runs the logger, resets the
transmitter over USB (DTR) for signal and blocked-light runs, checks the result and writes
one metadata row per attempt. Restarting resumes at the first unfinished
recording. Raw captures go to --data-dir, outside Git.

Example (from the repository root):
  py hardware/wavesync_pilot_run.py --rx-port COM5 --tx-port COM6
  py hardware/wavesync_pilot_run.py --rx-port COM5 --tx-port COM6 \\
      --only two_uno/signal --rate 500 --distance 10 --limit 1
  py hardware/wavesync_pilot_run.py --plan        # print the order only
"""

import argparse
import csv
from datetime import datetime
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from hardware.wavesync_log import query_sensor  # noqa: E402
from wavesync_pilot_intake import strongest_frequency  # noqa: E402
from wavesync_synth import ADC_MAX, LM358_CEILING  # noqa: E402

FQBN = "arduino:avr:uno"
RATES = (500, 250)
FRAME_LIMIT = 24
FRAME_SYMBOLS = 168
SAMPLE_HZ = 4000
RX_BAUD = 500000
TX_BAUD = 115200
BOOT_WAIT_S = 2.0           # Opening a Uno port resets it; wait for the sketch.
TX_DELAY_S = 1.0            # Logger running this long before the transmitter reset.
CALIBRATION = (0.0, 0.75)   # Designated LED-off interval at the start of two-Uno signal runs.
LUX_TOLERANCE = 0.10
# The HC-SR04 echoes off whatever is nearest (for example the LED's breadboard), so
# it is not compared with the ruler. Each reading is compared with the first kept
# reading at the same session and ruler distance; a larger shift means the
# transmitter moved. The ruler distance stays the official distance.
DISTANCE_TOLERANCE_CM = 2.0
LUX_METHOD = ("BH1750 at 0x23 beside the BPW34, facing the same way; continuous "
              "high-resolution mode, lux = raw / 1.2; transmitter LED off")
DISTANCE_METHOD = "HC-SR04 median of 5 echoes, 343 m/s, flat card behind the transmitter LED"

# v1 (2026-12-04) included single-Uno recordings; see the module docstring. v2 recordings
# (S1, E1) used 10 s LED-off runs; from protocol revision v3.3 (S2, E2 on) they last 25 s,
# long enough to hold a whole 250 bps burst for the semi-synthetic label check (D).
PLAN_VERSION = "v3.3"
# (setup, capture): seconds recorded at each bit rate, in recording order.
RECORDINGS = {
    ("two_uno", "signal"): {500: 20, 250: 25},
    ("two_uno", "led_off"): {500: 25, 250: 25},
    ("two_uno", "blocked_light"): {500: 20, 250: 25},
}
BLOCKED_R_NOISE = 0.1  # Real LED-off recordings give r of about 0.04 in the same search.

FIELDS = (
    "key", "plan_version", "attempt", "status", "file", "setup", "capture", "lamp", "lamp_description", "room", "orientation",
    "session", "ruler_distance_cm", "hcsr04_distance_cm", "hcsr04_valid_echoes",
    "distance_diff_cm", "hcsr04_reference_cm", "hcsr04_shift_cm", "lux_before", "lux_after", "lux_change_pct", "lux_method",
    "distance_method", "bit_rate_bps", "seconds", "sample_rate_hz", "adc_bits",
    "calibration_start_s", "calibration_end_s", "started_at", "firmware_commit",
    "firmware_dirty", "rx_sketch", "rx_build_flags", "tx_build_flags",
    "tx_reported_settings", "tx_frames_reported", "tx_reset_to_start_s",
    "led_off_before_tx_start_s", "tx_burst_s", "intake_json", "summary", "swing_to_flicker_ratio",
    "warnings", "errors",
)


class RecordingFailed(RuntimeError):
    pass


# ---------------------------------------------------------------- planning

def build_plan(config):
    """Ordered recordings: every combination, then each recording type in order."""
    plan = []
    for session in config["sessions"]:
        for lamp in config["lamps"]:
            for distance in config["distances_cm"]:
                for rate in RATES:
                    for setup, capture in RECORDINGS:
                        plan.append({
                            "session": session, "lamp": lamp["id"],
                            "lamp_description": lamp["description"], "room": config.get("room", ""),
                            "orientation": config.get("orientation", ""),
                            "distance_cm": distance, "rate": rate,
                            "setup": setup, "capture": capture,
                            "seconds": RECORDINGS[setup, capture][rate],
                        })
    return plan


def recording_key(item):
    """Plan key; an extra check recording (--repeat-check NAME) adds |check-NAME."""
    parts = [item["session"], item["lamp"], f"{item['distance_cm']:g}cm",
             f"{item['rate']}bps", item["setup"], item["capture"]]
    if item.get("check"):
        parts.append(f"check-{item['check']}")
    return "|".join(parts)


def safe(text):
    return re.sub(r"[^A-Za-z0-9.-]+", "-", text).strip("-")


def output_path(data_dir, item, attempt):
    parts = [safe(item["session"]), safe(item["lamp"]), f"{item['distance_cm']:g}cm",
             f"{item['rate']}bps", item["setup"], item["capture"]]
    if item.get("check"):
        parts.append(f"check-{safe(item['check'])}")
    name = "_".join(parts + [f"a{attempt}"])
    return data_dir / safe(item["session"]) / f"{name}.csv"


def swing_to_flicker(report):
    """LED swing (median over the decoded frames) divided by the lamp flicker peak-to-peak in
    the calibration window; empty when no frame decoded or there is no flicker."""
    swing, flicker = report.get("led_swing_adc_median"), report.get("flicker_peak_to_peak_adc")
    return f"{swing / flicker:.3f}" if swing and flicker else ""


def read_rows(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def append_row(path, row):
    new = not path.exists()
    if not new:
        with path.open(encoding="utf-8", newline="") as file:
            header = next(csv.reader(file), [])
        if tuple(header) != FIELDS:
            # Older metadata files lack newer columns: rewrite them with the current header.
            rows = read_rows(path)
            with path.open("w", encoding="utf-8", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows({name: old.get(name, "") for name in FIELDS} for old in rows)
    with path.open("a", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        if new:
            writer.writeheader()
        writer.writerow({name: row.get(name, "") for name in FIELDS})


def distance_reference(rows, item):
    """HC-SR04 reading of the first kept recording at this session and ruler distance."""
    for row in rows:
        if (row["status"] == "ok" and row["session"] == item["session"]
                and row["hcsr04_distance_cm"]
                and math.isclose(float(row["ruler_distance_cm"]), item["distance_cm"])):
            return float(row["hcsr04_distance_cm"])
    return None


def update_status(path, key, attempt, status):
    rows = read_rows(path)
    for row in rows:
        if row["key"] == key and row["attempt"] == str(attempt):
            row["status"] = status
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def selected(item, args):
    return ((not args.only or f"{item['setup']}/{item['capture']}" in args.only)
            and (args.rate is None or item["rate"] == args.rate)
            and (args.distance is None or math.isclose(item["distance_cm"], args.distance))
            and (args.session is None or item["session"] == args.session)
            and (args.lamp is None or item["lamp"] == args.lamp))


# ---------------------------------------------------------------- tools

def arduino_cli():
    found = shutil.which("arduino-cli")
    default = Path(r"C:\Program Files\Arduino CLI\arduino-cli.exe")
    if found:
        return found
    if default.exists():
        return str(default)
    raise SystemExit("arduino-cli not found. Install it with: winget install ArduinoSA.CLI")


def firmware_state():
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True,
                            text=True, check=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", "hardware"], cwd=REPO,
                           capture_output=True, text=True, check=True).stdout.strip()
    return commit, bool(dirty)


def arduino_ide_running():
    if sys.platform != "win32":
        return False
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
    return "arduino ide.exe" in out.lower()


class Boards:
    """Uploads sketches and remembers what each board is running in this session."""

    def __init__(self, args, data_dir):
        self.cli = arduino_cli()
        self.args = args
        self.build_root = data_dir / ".build"
        self.rx = None
        self.tx = None
        self.tx_busy_until = 0.0

    def _upload(self, sketch, port, flags):
        build = self.build_root / (sketch + ("_" + safe(flags) if flags else ""))
        compile_cmd = [self.cli, "compile", "--fqbn", FQBN, "--build-path", str(build)]
        if flags:
            compile_cmd += ["--build-property", f"compiler.cpp.extra_flags={flags}"]
        compile_cmd.append(str(REPO / "hardware" / sketch))
        upload_cmd = [self.cli, "upload", "-p", port, "--fqbn", FQBN, "--input-dir", str(build),
                      str(REPO / "hardware" / sketch)]
        print(f"  Uploading {sketch} {flags or '(default settings)'} to {port} ...", flush=True)
        for command in (compile_cmd, upload_cmd):
            result = subprocess.run(command, capture_output=True, text=True)
            if result.returncode:
                raise RecordingFailed(f"{' '.join(command[:2])} failed:\n{result.stdout}{result.stderr}")

    def ensure_rx(self, setup, rate):
        want = ("WaveSync_RawLogger", "") if setup == "two_uno" else (
            "WaveSync_SingleCapture", f"-DWAVESYNC_BIT_RATE={rate}")
        if self.rx != want:
            self.rx = None
            self._upload(want[0], self.args.rx_port, want[1])
            self.rx = want
        return want

    def ensure_tx(self, rate):
        flags = f"-DWAVESYNC_BIT_RATE={rate} -DWAVESYNC_FRAME_LIMIT={FRAME_LIMIT}"
        if self.tx != flags:
            self.tx = None
            self._upload("WaveSync_PRBS_TX", self.args.tx_port, flags)
            self.tx = flags
            # The new sketch starts sending its 24 frames straight away.
            self.mark_tx_reset(rate)
        return flags

    def mark_tx_reset(self, rate):
        self.tx_busy_until = time.monotonic() + BOOT_WAIT_S + burst_seconds(rate) + 0.5

    def wait_tx_quiet(self):
        remaining = self.tx_busy_until - time.monotonic()
        if remaining > 0:
            print(f"  Waiting {remaining:.0f} s for the transmitter's 24-frame burst to end ...",
                  flush=True)
            time.sleep(remaining)


def burst_seconds(rate):
    return FRAME_LIMIT * FRAME_SYMBOLS / rate


def read_room(port, distance=True):
    import serial
    with serial.Serial(port, RX_BAUD, timeout=0.1, write_timeout=1) as link:
        time.sleep(BOOT_WAIT_S)
        lux = query_sensor(link, "L")
        sonar = query_sensor(link, "U") if distance else None
    return lux, sonar


# ---------------------------------------------------------------- prompts

def ask(prompt, choices=""):
    """Return '' for Enter or one of the single-letter choices."""
    while True:
        try:
            answer = input(prompt).strip().lower()
        except EOFError:  # No more input, e.g. when answers are piped in: quit safely.
            print("q")
            return "q"
        if answer == "" or (answer and answer in choices):
            return answer
        print(f"  Press Enter, or type one of: {', '.join(choices)}")


def setup_text(item, led_at, previous_led, previous_capture=None):
    move = ""
    if previous_led is not None and previous_led != led_at:
        move = "   <-- MOVE NOW"
    led_place = ("TRANSMITTER Uno D3 and its GND" if led_at == "tx"
                 else "RECEIVER Uno D3 and its GND")
    lines = [
        f"  Lamp:     {item['lamp']} ({item['lamp_description']}) on, at its fixed pilot setting.",
        f"  Distance: transmitter LED {item['distance_cm']:g} cm from the BPW34 on the ruler, "
        "same height, pointing straight at it.",
        f"  LED wire: LED's D3 and GND wires on the {led_place}.{move}",
    ]
    if item["capture"] == "blocked_light":
        lines.append("  Barrier:  you will be asked to place it after the distance reading.")
    elif previous_capture == "blocked_light":
        lines.append("  Barrier:  REMOVE the barrier now. Nothing between the LED and the BPW34.")
    else:
        lines.append("  Barrier:  none. Nothing between the LED and the BPW34.")
    lines.append("  Also:     BH1750 beside the BPW34, card behind the LED, Arduino IDE closed, "
                 "hands and body still and clear of the light path.")
    return "\n".join(lines)


# ---------------------------------------------------------------- checks

def lux_change(before, after):
    return 100 * (after - before) / max(before, 1.0)


def quick_look_single(path, capture):
    adc, labels = [], []
    with path.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            adc.append(int(row["adc"]))
            labels.append(int(row["true_bit"]))
    adc, labels = np.array(adc), np.array(labels, dtype=bool)
    clip = (f"ADC {adc.min()}-{adc.max()}, at 1023: {np.count_nonzero(adc == ADC_MAX)}, "
            f">= {LM358_CEILING}: {np.count_nonzero(adc >= LM358_CEILING)}")
    if capture == "led_off":
        freq = strongest_frequency(adc.astype(float), SAMPLE_HZ)
        return (f"rows {adc.size:,}; labels checked; flicker {np.ptp(adc)} counts p-p, "
                f"strongest {freq} Hz; {clip}")
    on, off = adc[labels].mean(), adc[~labels].mean()
    return (f"rows {adc.size:,}; labels checked; mean ADC LED-on minus LED-off "
            f"{on - off:+.1f} counts; {clip}")


def intake(path, seconds, tx_start_s=None):
    command = [sys.executable, str(REPO / "wavesync_pilot_intake.py"), str(path),
               "--seconds", f"{seconds:g}", "--calibration", *map(str, CALIBRATION)]
    if tx_start_s is not None:
        command += ["--tx-start-s", f"{tx_start_s:.3f}"]
    result = subprocess.run(command, cwd=REPO, capture_output=True, text=True)
    if result.returncode:
        raise RecordingFailed(f"Intake integrity check failed: {result.stderr.strip()}")
    report_path = path.with_suffix(".intake.json")
    report_path.write_text(result.stdout, encoding="utf-8")
    return json.loads(result.stdout), report_path


def intake_line(report):
    clip = (f"ADC {report['adc_min']}-{report['adc_max']}, at 1023: "
            f"{report['samples_at_adc_full_scale']}, >= {LM358_CEILING}: "
            f"{report['samples_at_or_above_phase1_ceiling']}")
    flicker = (f"flicker {report['flicker_peak_to_peak_adc']} counts p-p, "
               f"strongest {report['strongest_frequency_hz']} Hz")
    if report["metadata"]["capture"] == "blocked":
        known = report["known_sequence_correlation"]
        return (f"rows {report['sample_rows']:,}; decoded frames {report['decoded_frames']}; "
                f"correlation with sent bits r = {known['r']} (noise about 0.04); "
                f"LED-on minus LED-off {known['mean_on_minus_off_adc']} counts; {flicker}; {clip}")
    if "score" not in report:
        return f"rows {report['sample_rows']:,}; false detections {report['false_detections']}; {flicker}; {clip}"
    score = report["score"]
    ber = "n/a" if score["matched_ber"] is None else f"{score['matched_ber']:.4%}"
    return (f"rows {report['sample_rows']:,}; frames {score['correct_frames']}/24 correct "
            f"(missed {score['missed_frames']}, corrupt {score['corrupt_matched_frames']}, "
            f"unexpected {len(score['unexpected_frame_numbers'])}); BER {ber}; "
            f"LED swing {report['led_swing_adc_median']} counts; {flicker}; {clip}; "
            f"calibration LED-off check {'pass' if report['calibration_led_off_check'] else 'FAIL'}")


# ---------------------------------------------------------------- one recording

def run_logger(args, item, path, lux_before, on_started=None):
    command = [sys.executable, str(REPO / "hardware" / "wavesync_log.py"),
               "--port", args.rx_port, "--mode", "raw" if item["setup"] == "two_uno" else "single",
               "--bit-rate", str(item["rate"]), "--lamp", item["lamp"],
               "--lux", f"{lux_before:.2f}", "--distance-cm", f"{item['distance_cm']:g}",
               "--session", item["session"], "--seconds", f"{item['seconds']:g}",
               "--output", str(path)]
    if item["capture"] == "led_off":
        command.append("--ambient")
    elif item["capture"] == "blocked_light":
        command.append("--blocked")
    process = subprocess.Popen(command, cwd=REPO, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    messages = []
    started = threading.Event()
    state = {}

    def watch_stderr():
        for line in process.stderr:
            messages.append(line.rstrip())
            if line.startswith("Capture started"):
                state["started_at"] = time.monotonic()
                started.set()

    watcher = threading.Thread(target=watch_stderr, daemon=True)
    watcher.start()
    extra = {}
    try:
        if on_started is not None:
            if not started.wait(BOOT_WAIT_S + 10):
                process.kill()
                raise RecordingFailed("Logger never reported 'Capture started'. "
                                      + " ".join(messages))
            extra = on_started(state["started_at"], process)
        # Only the watcher thread reads stderr; the logger prints just one line to stdout.
        process.wait(timeout=item["seconds"] + 30)
        stdout = process.stdout.read()
    except BaseException:
        if process.poll() is None:
            process.kill()
        raise
    watcher.join(timeout=2)
    if process.returncode:
        raise RecordingFailed("Logger failed: " + " ".join(messages))
    return stdout.strip(), extra


def transmitter_reset(args, item, holder):
    """Open the transmitter port after the logger starts; DTR resets the board.

    The open port is kept in holder["link"] so the caller always closes it.
    """
    import serial

    def start(capture_started, logger):
        time.sleep(max(0.0, capture_started + TX_DELAY_S - time.monotonic()))
        lines = []
        link = holder["link"] = serial.Serial(args.tx_port, TX_BAUD, timeout=0.1)
        reset_at = time.monotonic()
        deadline = reset_at + BOOT_WAIT_S + burst_seconds(item["rate"]) + 3
        buffer = b""
        while time.monotonic() < deadline:
            buffer += link.read(link.in_waiting or 1)
            while b"\n" in buffer:
                raw, buffer = buffer.split(b"\n", 1)
                lines.append((time.monotonic(), raw.decode("ascii", "replace").strip()))
            if any(text.startswith("WSTX done") for _, text in lines):
                break
        return {"lines": lines, "reset_at": reset_at, "capture_started": capture_started}

    return start


def seen_lines(info, limit=5, width=80):
    """Transmitter lines for an error message: ASCII-escaped and shortened, so a garbled
    serial line cannot crash the console (Windows cp1252) or flood the metadata."""
    lines = [ascii(text)[1:-1][:width] for _, text in info["lines"][:limit]]
    extra = len(info["lines"]) - limit
    return lines + ([f"... {extra} more lines"] if extra > 0 else [])


def check_transmitter(item, info):
    start = [(t, text) for t, text in info["lines"] if text.startswith("WSTX start")]
    done = [(t, text) for t, text in info["lines"] if text.startswith("WSTX done")]
    if not start:
        raise RecordingFailed("The transmitter did not report a start after the DTR reset. "
                              f"Lines seen: {seen_lines(info)}")
    expected = f"WSTX start bit_rate={item['rate']} frame_limit={FRAME_LIMIT}"
    if start[0][1] != expected:
        raise RecordingFailed(f"Transmitter reported '{start[0][1]}', expected '{expected}'.")
    if len(start) > 1:
        raise RecordingFailed("The transmitter restarted during the recording.")
    if not done or done[0][1] != f"WSTX done frames={FRAME_LIMIT}":
        raise RecordingFailed("The transmitter did not report all 24 frames sent. "
                              f"Lines seen: {seen_lines(info)}")
    led_off = start[0][0] - info["capture_started"]
    if led_off < CALIBRATION[1]:
        raise RecordingFailed(f"The LED was only off for {led_off:.2f} s after the capture "
                              f"started; {CALIBRATION[1]} s is needed.")
    return {
        "tx_reported_settings": start[0][1],
        "tx_frames_reported": FRAME_LIMIT,
        "tx_reset_to_start_s": f"{start[0][0] - info['reset_at']:.3f}",
        "led_off_before_tx_start_s": f"{led_off:.3f}",
        "tx_burst_s": f"{done[0][0] - start[0][0]:.3f}",
    }


def record(args, boards, item, attempt, data_dir, row, reference_cm=None):
    path = output_path(data_dir, item, attempt)
    path.parent.mkdir(parents=True, exist_ok=True)
    row["file"] = str(path)
    warnings = []
    two_uno = item["setup"] == "two_uno"

    rx_sketch, rx_flags = boards.ensure_rx(item["setup"], item["rate"])
    row["rx_sketch"], row["rx_build_flags"] = rx_sketch, rx_flags
    if two_uno:
        row["tx_build_flags"] = boards.ensure_tx(item["rate"])
        boards.wait_tx_quiet()
    else:
        row["tx_build_flags"] = "not used (LED on receiver D3)"

    while arduino_ide_running():
        ask("  The Arduino IDE is open. Close it, then press Enter: ")

    # Distance first. For the blocked-light run the barrier would reflect the ultrasound.
    _, sonar = read_room(args.rx_port, distance=True)
    if item["capture"] == "blocked_light":
        ask("  Now place the opaque barrier upright about 1-2 cm in front of the transmitter LED,\n"
            "  fully covering it, without touching wires or shading the BPW34/BH1750 from the\n"
            "  room lamp. Press Enter when it is in place: ")
    lux_before, _ = read_room(args.rx_port, distance=False)
    row["hcsr04_distance_cm"] = f"{sonar['distance_cm']:.1f}"
    row["hcsr04_valid_echoes"] = sonar["valid"]
    # Kept for information only; the HC-SR04 may not see the LED tip.
    row["distance_diff_cm"] = f"{sonar['distance_cm'] - item['distance_cm']:+.1f}"
    if reference_cm is None:
        reference_cm = sonar["distance_cm"]  # This recording sets the reference.
    shift = sonar["distance_cm"] - reference_cm
    row["hcsr04_reference_cm"] = f"{reference_cm:.1f}"
    row["hcsr04_shift_cm"] = f"{shift:+.1f}"
    if abs(shift) > DISTANCE_TOLERANCE_CM:
        warnings.append(f"HC-SR04 {sonar['distance_cm']:.1f} cm moved {shift:+.1f} cm from the "
                        f"first reading at this distance ({reference_cm:.1f} cm): "
                        "the transmitter may have moved")
    if sonar["valid"] < 5:
        warnings.append(f"only {sonar['valid']}/5 HC-SR04 echoes")
    row["lux_before"] = f"{lux_before['lux']:.2f}"
    print(f"  Before: {lux_before['lux']:.1f} lx, HC-SR04 {sonar['distance_cm']:.1f} cm "
          f"(reference {reference_cm:.1f} cm, ruler {item['distance_cm']:g} cm). Recording {item['seconds']} s ...", flush=True)

    row["started_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    tx_info = None
    holder = {}
    try:
        if two_uno and item["capture"] in ("signal", "blocked_light"):
            row["calibration_start_s"], row["calibration_end_s"] = CALIBRATION
            _, tx_info = run_logger(args, item, path, lux_before["lux"],
                                    on_started=transmitter_reset(args, item, holder))
        else:
            run_logger(args, item, path, lux_before["lux"])
        # Lux after, with the transmitter port still open so it cannot reset again.
        lux_after, _ = read_room(args.rx_port, distance=False)
    finally:
        if "link" in holder:
            holder["link"].close()
            # Be safe in case closing the port reset the board and restarted a burst.
            boards.mark_tx_reset(item["rate"])
    row["lux_after"] = f"{lux_after['lux']:.2f}"
    change = lux_change(lux_before["lux"], lux_after["lux"])
    row["lux_change_pct"] = f"{change:+.1f}"
    if abs(change) > 100 * LUX_TOLERANCE:
        warnings.append(f"lux changed {change:+.1f}% ({lux_before['lux']:.1f} -> "
                        f"{lux_after['lux']:.1f} lx)")
    if tx_info is not None:
        row.update(check_transmitter(item, tx_info))

    if two_uno:
        tx_start = row.get("led_off_before_tx_start_s")
        report, report_path = intake(path, item["seconds"], float(tx_start) if tx_start else None)
        row["intake_json"] = str(report_path)
        row["summary"] = intake_line(report)
        if item["capture"] == "signal":
            row["swing_to_flicker_ratio"] = swing_to_flicker(report)
        if item["capture"] == "blocked_light" and (
                report["decoded_frames"] or report["known_sequence_correlation"]["r"] > BLOCKED_R_NOISE):
            warnings.append("blocked-light control shows the sent bits: possible leakage or a gap "
                            "in the barrier (see JSON)")
        if item["capture"] == "signal" and not report["calibration_led_off_check"]:
            warnings.append("intake calibration LED-off check failed (see JSON)")
    else:
        row["summary"] = quick_look_single(path, item["capture"])
    row["warnings"] = "; ".join(warnings)
    return row


# ---------------------------------------------------------------- main loop

def load_config(data_dir):
    path = data_dir / "pilot_config.json"
    if path.exists():
        config = json.loads(path.read_text(encoding="utf-8"))
        print("Saved pilot settings:")
        print(json.dumps(config, indent=2))
        if ask("Use these? Enter = yes, n = enter new ones: ", "n") == "":
            if not config.get("room"):
                raise SystemExit(f"{path} has no \"room\": add the room the lamps are in (e.g. \"A\").")
            if not config.get("orientation"):
                raise SystemExit(f"{path} has no \"orientation\": add the lamp the receiver window faces, "
                                 "the rough angle and a photo reference.")
            return config
    print("Enter the pilot conditions.")
    lamps = []
    for index in (1, 2):
        lamp_id = input(f"  Lamp {index} ID (e.g. LED-bulb-01): ").strip()
        description = input(f"  Lamp {index} type and setting (e.g. 9 W LED bulb, ceiling, full): ").strip()
        lamps.append({"id": lamp_id, "description": description})
    distances = [float(value) for value in
                 input("  Two ruler distances in cm, comma separated (e.g. 10,20): ").split(",")]
    sessions = [value.strip() for value in
                input("  Two session IDs, comma separated (e.g. S1,S2): ").split(",")]
    room = input("  Room the lamps are in (e.g. A): ").strip()
    orientation = input("  Receiver orientation: lamp the window faces, rough angle, photo reference: ").strip()
    if (len(distances) != 2 or len(sessions) != 2 or any(d <= 0 for d in distances)
            or not all(lamp["id"] for lamp in lamps) or not all(sessions) or not room or not orientation):
        raise SystemExit("Need two lamp IDs, two positive distances, two session IDs, a room and an orientation.")
    config = {"lamps": lamps, "distances_cm": distances, "sessions": sessions, "room": room,
              "orientation": orientation}
    data_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return config


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rx-port", help="receiver Uno COM port")
    parser.add_argument("--tx-port", help="transmitter Uno COM port")
    parser.add_argument("--data-dir", type=Path, default=REPO.parent / "WaveSync_pilot_data",
                        help="folder for captures and metadata, outside Git")
    parser.add_argument("--only", action="append",
                        choices=[f"{s}/{c}" for s, c in RECORDINGS],
                        help="run only this recording type (repeatable)")
    parser.add_argument("--rate", type=int, choices=RATES)
    parser.add_argument("--distance", type=float)
    parser.add_argument("--session")
    parser.add_argument("--lamp")
    parser.add_argument("--limit", type=int, help="stop after this many successful recordings")
    parser.add_argument("--plan", action="store_true", help="print the recording order and exit")
    parser.add_argument("--repeat-check", metavar="NAME",
                        help="record one extra, separately keyed repeat of a completed plan "
                             "recording (needs --session, --lamp, --distance, --rate and one --only); "
                             "it does not replace the plan recording")
    parser.add_argument("--allow-dirty", action="store_true",
                        help="allow uploading sketches with uncommitted changes")
    args = parser.parse_args()
    if not args.plan and not (args.rx_port and args.tx_port):
        parser.error("--rx-port and --tx-port are required")
    if args.rx_port and args.rx_port == args.tx_port:
        parser.error("receiver and transmitter ports must differ")
    return args


def main():
    args = parse_args()
    data_dir = args.data_dir.resolve()
    if REPO in data_dir.parents or data_dir == REPO:
        raise SystemExit("Keep --data-dir outside the Git repository.")
    config = load_config(data_dir)
    plan = build_plan(config)
    metadata = data_dir / "pilot_metadata.csv"

    if args.plan:
        led = None
        for number, item in enumerate(plan, 1):
            here = "tx" if item["setup"] == "two_uno" else "rx"
            note = "  [move LED wire]" if led is not None and here != led else ""
            led = here
            print(f"{number:2d}. {recording_key(item)}{note}")
        return 0

    commit, dirty = firmware_state()
    if dirty and not args.allow_dirty:
        raise SystemExit("hardware/ has uncommitted changes. Commit them first so each "
                         "recording names the exact firmware.")
    from serial.tools import list_ports
    present = {port.device.upper(): port.description for port in list_ports.comports()}
    for name, port in (("receiver", args.rx_port), ("transmitter", args.tx_port)):
        if port.upper() not in present:
            raise SystemExit(f"The {name} port {port} is not connected. Present: {present}")
        print(f"{name.capitalize()}: {port} ({present[port.upper()]})")
    boards = Boards(args, data_dir)
    print(f"Firmware commit {commit}{' (dirty)' if dirty else ''}. Data: {data_dir}")

    done = {row["key"] for row in read_rows(metadata) if row["status"] == "ok"}
    if args.repeat_check:
        chosen = [item for item in plan if selected(item, args)]
        if len(chosen) != 1:
            raise SystemExit(f"--repeat-check must select exactly one plan recording; it selects {len(chosen)}.")
        if recording_key(chosen[0]) not in done:
            raise SystemExit("--repeat-check repeats a completed recording; record the plan one first.")
        plan = plan + [dict(chosen[0], check=safe(args.repeat_check))]
        todo = [item for item in plan[-1:] if recording_key(item) not in done]
    else:
        todo = [item for item in plan if selected(item, args) and recording_key(item) not in done]
    print(f"{len(done)} recordings already complete; {len(todo)} to do in this run.")
    finished = 0
    previous_led = previous_capture = None
    for item in todo:
        key = recording_key(item)
        led_at = "tx" if item["setup"] == "two_uno" else "rx"
        while True:
            attempts = [row for row in read_rows(metadata) if row["key"] == key]
            attempt = len(attempts) + 1
            print("\n" + "=" * 78)
            print(f"Recording {plan.index(item) + 1}/{len(plan)}: {key}  (attempt {attempt})")
            print(setup_text(item, led_at, previous_led, previous_capture))
            choice = ask("Press Enter to record, s to skip, q to quit: ", "sq")
            if choice == "q":
                return 0
            if choice == "s":
                break
            previous_led, previous_capture = led_at, item["capture"]
            row = {
                "key": key, "plan_version": PLAN_VERSION, "attempt": attempt, "setup": item["setup"],
                "capture": item["capture"], "lamp": item["lamp"],
                "lamp_description": item["lamp_description"], "room": item["room"], "orientation": item["orientation"],
                "session": item["session"],
                "ruler_distance_cm": f"{item['distance_cm']:g}", "lux_method": LUX_METHOD,
                "distance_method": DISTANCE_METHOD, "bit_rate_bps": item["rate"],
                "seconds": item["seconds"], "sample_rate_hz": SAMPLE_HZ, "adc_bits": 10,
                "firmware_commit": commit, "firmware_dirty": dirty,
            }
            try:
                row = record(args, boards, item, attempt, data_dir, row,
                             distance_reference(read_rows(metadata), item))
                row["status"] = "ok"
            except (RecordingFailed, RuntimeError, OSError, ValueError, KeyboardInterrupt,
                    subprocess.TimeoutExpired) as error:
                row["status"] = "failed"
                row["errors"] = str(error) or type(error).__name__
                partial = Path(row.get("file", "") + ".partial")
                if partial.exists():
                    row["errors"] += f" (partial data kept in {partial})"
            append_row(metadata, row)
            print(f"  RESULT [{row['status']}]: {row.get('summary', '')}")
            if row.get("warnings"):
                print(f"  WARNING: {row['warnings']}")
            if row["status"] == "failed":
                print(f"  ERROR: {row['errors']}")
                answer = ask("Enter or r = retry, s = skip for now, q = quit: ", "rsq")
                if answer == "q":
                    return 1
                if answer == "s":
                    choice = "s"
                    break
                continue
            if row.get("warnings"):
                answer = ask("Keep this recording? Enter = keep, r = redo, q = keep and quit: ", "rq")
                if answer == "r":
                    update_status(metadata, key, attempt, "rejected_by_user")
                    continue
                if answer == "q":
                    return 0
            break
        if choice != "s":
            finished += 1
        if args.limit and finished >= args.limit:
            print("\nReached --limit. Stopping.")
            return 0
    print("\nAll selected recordings are complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
