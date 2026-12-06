"""Real-time comparison for the demo page: the receiver Uno streams raw light samples, and the
laptop decodes them as they arrive with two streaming receivers that differ in one thing only:

  improved - hardware/ws_stream/ws_stream.h with 10 mains harmonics: removes the lamp flicker
             (the streaming form of the through-burst harmonic receiver; on the 25 pilot
             recordings it found 599/600 frames, wavesync_uno_feasibility.json);
  normal   - the same code with 0 harmonics: flicker removal off (same offset tracking, swing
             tracking, threshold and frame search). On the pilot recordings: 504/600, 0/96 on
             the L3 bulb at 20 cm (website/data/live_receivers_check.json).

Both run sample by sample, so the transmitter can move: each receiver tracks the LED level
itself, and no distance is entered. The transmitter (hardware/demo/WaveSync_TEXT_TX: the pilot
frame format at 500 bits/s, nonstop) sends numbered frames whose 128-bit payload is 16
characters of the text typed on the page; each decoded frame is checked bit by bit (frame number
and payload, 144 bits) against what was sent, and shown as the text each receiver read. The
receiver Uno runs WaveSync_RawLogger (4,000 samples/s). The offline check above used the pilot
recordings, whose payload is the PRBS15 pattern.

Start-up follows the pilot's rule: the first 0.75 s of samples must be LED-off (the receivers
measure the room light there). Resetting the transmitter keeps its LED off while it boots
(1.52 s in every pilot recording), and recording starts at that reset.
"""
import re
import subprocess
import threading
import time
from datetime import datetime
from collections import deque
from pathlib import Path

import numpy as np

from compare_core import ROOT
from hardware import wavesync_pilot_run as pilot
from hardware.wavesync_log import PacketReader, query_sensor

RATE = 500
SPB = 4000 // RATE                     # 8 samples per bit
FRAME_SAMPLES = 168 * SPB              # 1,344 samples (0.336 s) per frame
CAL_SAMPLES = 3000                     # 0-0.75 s LED-off, as for every receiver
GO_AFTER_S = 1.0                       # LED starts after 1 s of room light only (more than 0.75 s)
DPHI = int(round(100.0 / 4000 * 2 ** 32))   # nominal 100 Hz flicker fundamental
TEXT_LEN = 16
DEFAULT_TEXT = "WAVESYNC LIVE".ljust(TEXT_LEN)   # WaveSync_TEXT_TX.ino: text[] at reset
TEXT_LINE = re.compile(r"^WSTX text from=(\d+) (.*)$")
SCOPE = 400                            # samples in the live trace (100 ms)
KEEP_FRAMES = 48                       # frame boxes shown
HOST_SRC = Path(__file__).resolve().parent / "stream_host" / "ws_live_host.c"
DEFAULT_DATA_DIR = Path(r"C:\Users\Binay\WaveSync_live")
RECEIVERS = {"normal": 0, "improved": 10}   # name -> mains harmonics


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


# ---------------------------------------------------------------- what was sent
def _prbs15():
    seq, prbs = np.zeros(32767, dtype=bool), 0x5A3D
    for i in range(32767):
        seq[i] = prbs & 1
        feedback = (prbs ^ (prbs >> 1)) & 1
        prbs = (prbs >> 1) | (feedback << 14)
    return seq


PRBS = _prbs15()


def sent_bits(n):
    """Frame number (16 bits) and payload (128 bits) of frame n, as WaveSync_PRBS_TX sends them."""
    number = [(n % 65536) >> (15 - i) & 1 for i in range(16)]
    return np.r_[np.array(number, dtype=bool), PRBS[(128 * n + np.arange(128)) % 32767]]


def number_bits(n):
    return np.array([(n % 65536) >> (15 - i) & 1 for i in range(16)], dtype=bool)


def text_bits(text):
    return np.unpackbits(np.frombuffer(text.encode("ascii"), dtype=np.uint8)).astype(bool)


def bits_text(bits):
    """128 payload bits -> 16 characters (non-printable shown as a middle dot)."""
    data = np.packbits(bits.astype(np.uint8))
    return "".join(chr(b) if 32 <= b <= 126 else "\u00b7" for b in data)


class TextBook:
    """Which text the transmitter sent in each frame (it reports every change)."""

    def __init__(self):
        self.changes = [(0, DEFAULT_TEXT)]          # (first frame, text), in order

    def add(self, first_frame, text):
        self.changes.append((first_frame, text.ljust(TEXT_LEN)[:TEXT_LEN]))
        self.changes.sort(key=lambda c: c[0])      # stable: same frame keeps the order sent

    def text(self, n):
        current = self.changes[0][1]
        for first, text in self.changes:
            if first <= n:
                current = text
        return current

    def bits(self, n):
        return np.r_[number_bits(n), text_bits(self.text(n))]


# ---------------------------------------------------------------- receivers
def build_hosts(build_dir):
    build_dir = Path(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    sine = ROOT / "hardware" / "ws_stream" / "ws_sine.c"
    header = ROOT / "hardware" / "ws_stream" / "ws_stream.h"
    exes = {}
    for name, nh in RECEIVERS.items():
        exe = build_dir / f"ws_live_host_nh{nh}.exe"
        newest = max(p.stat().st_mtime for p in (HOST_SRC, sine, header))
        if not exe.exists() or exe.stat().st_mtime < newest:
            r = subprocess.run(["gcc", "-O2", "-std=gnu99", f"-DWS_NH={nh}", "-DWS_SPLIT=1", "-o", str(exe),
                                str(HOST_SRC), str(sine)], capture_output=True, text=True)
            if r.returncode:
                raise RuntimeError(f"Could not build the live receiver (gcc): {r.stderr.strip()[-300:]}")
        exes[name] = exe
    return exes


class StreamReceiver:
    def __init__(self, exe):
        self.p = subprocess.Popen([str(exe), str(SPB), str(CAL_SAMPLES), str(DPHI)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)

    def _read(self, size):
        out = b""
        while len(out) < size:
            chunk = self.p.stdout.read(size - len(out))
            if not chunk:
                raise RuntimeError("the live receiver program stopped")
            out += chunk
        return out

    def feed(self, adc):
        """adc: uint16 array (<= 4096). Returns residual (ADC counts), swing (counts), frames."""
        adc = np.asarray(adc, dtype="<u2")
        self.p.stdin.write(np.uint16(adc.size).tobytes() + adc.tobytes())
        res = np.frombuffer(self._read(2 * adc.size), dtype="<i2").astype(float) / 16
        swing = int.from_bytes(self._read(4), "little", signed=True) / 65536 / 16
        count = int.from_bytes(self._read(2), "little")
        frames = []
        for _ in range(count):
            rec = self._read(22)
            start = int.from_bytes(rec[:4], "little")
            bits = np.unpackbits(np.frombuffer(rec[4:], dtype=np.uint8)).astype(bool)
            frames.append((start, bits))
        return res, swing, frames

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=2)
        except Exception:
            self.p.kill()


class Scorer:
    """Matches decoded frames to sent frames and keeps per-frame results for both receivers.

    A decoded frame is placed at a sent frame by its time: frame index = anchor number +
    round((start - anchor start) / 1344 samples). The anchor is the latest frame (from either
    receiver) whose 144 bits all equal what was sent for the number it carries, so a wrong
    number field cannot misplace later frames. Score = bits that differ from what was sent.
    """

    def __init__(self, expected=None):
        self.expected = expected or sent_bits   # frame number -> the 144 bits sent
        self.anchor = None             # (frame number, start sample)
        self.pending = []              # (receiver, start, bits) before the first anchor
        self.results = {}              # frame index -> {receiver: wrong bits}

    def _place(self, start):
        n0, s0 = self.anchor
        return n0 + int(round((start - s0) / FRAME_SAMPLES))

    def add(self, receiver, start, bits):
        number = int("".join("1" if b else "0" for b in bits[:16]), 2)
        exact = not np.any(bits != self.expected(number))
        if exact and (self.anchor is None or self._place(start) % 65536 == number):
            self.anchor = (self._unwrap(number, start), start)
        if self.anchor is None:
            self.pending.append((receiver, start, bits))
            return
        for r, s, b in self.pending + [(receiver, start, bits)]:
            idx = self._place(s)
            if idx < 0:
                continue
            wrong = int(np.count_nonzero(b != self.expected(idx)))
            self.results.setdefault(idx, {})
            # keep the best decode if a receiver reports the same frame twice
            prev = self.results[idx].get(r)
            if prev is None or wrong < prev[0]:
                self.results[idx][r] = (wrong, b[16:], s, b)
        self.pending = []

    def _unwrap(self, number, start):
        if self.anchor is None:
            return number
        guess = self._place(start)
        return guess + ((number - guess) % 65536 if (number - guess) % 65536 < 32768 else (number - guess) % 65536 - 65536)

    def summary(self, now_sample):
        """Every frame sent so far (from frame 0), with 2 frames of decoding margin, latest last."""
        if self.anchor is None:
            return [], {r: {"ok": 0, "bad": 0, "missed": 0} for r in RECEIVERS}
        last = self._place(now_sample) - 2
        rows, totals = [], {r: {"ok": 0, "bad": 0, "missed": 0} for r in RECEIVERS}
        for idx in range(0, last + 1):          # the transmitter starts at frame 0 after its reset
            got = self.results.get(idx, {})
            row = {"frame": idx}
            for r in RECEIVERS:
                if r not in got:
                    row[r] = None
                    totals[r]["missed"] += 1
                else:
                    row[r] = got[r][0]
                    row[r + "_payload"] = got[r][1]
                    totals[r]["ok" if got[r][0] == 0 else "bad"] += 1
            rows.append(row)
        return rows, totals


# ---------------------------------------------------------------- live session
class LiveStream:
    def __init__(self, tx_port, rx_port, data_dir=DEFAULT_DATA_DIR):
        self.tx_port, self.rx_port = tx_port, rx_port
        self.data_dir = Path(data_dir)
        self.lock = threading.Lock()
        self.running = False
        self.stop_flag = threading.Event()
        self.thread = None
        self.status, self.error = "Stopped.", None
        self.text = DEFAULT_TEXT.rstrip()
        self.text_queue = []
        self.report = None
        self._reset_view()

    def _reset_view(self):
        self.book = TextBook()
        self.scorer = Scorer(self.book.bits)
        self.n = 0
        self.raw = deque(maxlen=4000)
        self.res = {r: deque(maxlen=4000) for r in RECEIVERS}
        self.swing = {r: 0.0 for r in RECEIVERS}
        self.lux = None
        self.tx_led_off_s = None
        self.started = None
        self.ratio_hist = deque(maxlen=240)       # (seconds, ratio) every 0.25 s, for the page
        # Whole run, for the report written after Stop.
        self.rec = {"raw": [], "normal": [], "improved": []}
        self.hist = []                            # every 0.25 s: t, ratio, LED level, flicker, swings
        self.tx_lines = []
        self.go_sample = None                     # sample index when the transmitter was told to start
        self.led_off_confirmed = None             # the transmitter answered "WSTX stopped" to X

    # ---- boards ----
    def install_sketches(self, say):
        build = self.data_dir / ".build"
        say(f"Uploading the raw logger to the receiver ({self.rx_port}) ...")
        upload(ROOT / "hardware" / "WaveSync_RawLogger", self.rx_port, "", build)
        say(f"Uploading the text transmitter to {self.tx_port} ...")
        upload(ROOT / "hardware" / "demo" / "WaveSync_TEXT_TX", self.tx_port, "", build)
        say("Building the live receivers ...")
        build_hosts(build)

    # ---- control ----
    def start(self):
        with self.lock:
            if self.running:
                raise ValueError("Already running.")
            self.running = True
            self.error = None
            self.stop_flag.clear()
            self.report = None
            self._reset_view()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_flag.set()

    def set_text(self, text):
        text = (text or "").strip()
        if not text:
            raise ValueError("Type a message first.")
        if len(text) > TEXT_LEN:
            raise ValueError(f"One frame carries {TEXT_LEN} characters. Use at most {TEXT_LEN}.")
        if any(ord(c) < 32 or ord(c) > 126 for c in text):
            raise ValueError("Use plain English letters, digits and punctuation only (ASCII).")
        self.text = text
        if self.running:
            self.text_queue.append(text)

    def _run(self):
        import serial
        rx = tx = None
        hosts = {}
        try:
            exes = build_hosts(self.data_dir / ".build")
            self.status = "Opening the receiver and reading the room light ..."
            rx = serial.Serial(self.rx_port, pilot.RX_BAUD, timeout=0.05, write_timeout=1)
            try:
                rx.set_buffer_size(rx_size=1 << 18)
            except Exception:
                pass
            time.sleep(pilot.BOOT_WAIT_S)
            rx.write(b"X")
            rx.flush()
            time.sleep(0.15)
            rx.reset_input_buffer()
            try:
                self.lux = round(query_sensor(rx, "L")["lux"], 1)
            except Exception:
                self.lux = None
            if self.lux is None:
                raise RuntimeError(f"The receiver on {self.rx_port} did not answer. Is the raw logger sketch on it? "
                                   f"Press 'Switch to live comparison' to upload it.")
            rx.reset_input_buffer()
            hosts = {r: StreamReceiver(exe) for r, exe in exes.items()}

            # Open the transmitter (this resets it; it waits with the LED off until it gets "G").
            self.status = "Starting the transmitter (LED off) ..."
            tx = serial.Serial(self.tx_port, pilot.TX_BAUD, timeout=0.1)
            deadline = time.monotonic() + 5
            seen = b""
            while b"WSTX ready" not in seen and time.monotonic() < deadline:
                seen += tx.read(64)
            if b"WSTX ready" not in seen:
                raise RuntimeError(f"The transmitter on {self.tx_port} did not say 'WSTX ready'. Press "
                                   f"'Switch to live comparison' to upload the text transmitter.")
            tx.timeout = 0
            # Record first; the LED starts after GO_AFTER_S of room light only.
            self.status = "Measuring the room light with the LED off ..."
            rx.write(b"S")
            rx.flush()
            go_sent = False
            reader = PacketReader()
            tx_buf = b""
            capture_at = None
            pending = []
            last_feed = time.monotonic()
            last_packet = time.monotonic()
            while not self.stop_flag.is_set():
                data = rx.read(max(1, min(65536, rx.in_waiting)))
                for packet in reader.feed(data):
                    if capture_at is None:
                        capture_at = time.monotonic()
                        self.started = time.time()
                    if packet.flags & 1 or packet.flags & 4:
                        raise RuntimeError("The receiver is not in raw two-board mode. Upload the raw logger again.")
                    if packet.first_sample != self.n + sum(len(p) for p in pending):
                        raise RuntimeError(f"Samples were lost at sample {self.n} (USB too slow?). Press Start again.")
                    pending.append(np.asarray(packet.adc, dtype=np.uint16))
                    last_packet = time.monotonic()
                if time.monotonic() - last_packet > 5:
                    raise RuntimeError("No samples from the receiver for 5 s. Check the USB cable and press Start again.")
                if capture_at is not None and not go_sent and time.monotonic() - capture_at >= GO_AFTER_S:
                    if self.text != DEFAULT_TEXT.rstrip():
                        tx.write(("T" + self.text + "\n").encode("ascii"))   # carried from frame 0 on
                        tx.flush()
                        time.sleep(0.02)
                    self.text_queue.clear()
                    tx.write(b"G\n")
                    go_sent = True
                    self.go_sample = self.n + sum(len(p) for p in pending)
                    self.status = "Running."
                if tx.in_waiting:
                    tx_buf += tx.read(tx.in_waiting)
                    while b"\n" in tx_buf:
                        line, tx_buf = tx_buf.split(b"\n", 1)
                        self.tx_lines.append((round(self.n / 4000, 2), line.decode("ascii", "replace").rstrip("\r")))
                        m = TEXT_LINE.match(line.decode("ascii", "replace").rstrip("\r"))
                        if m:   # "WSTX text from=<frame> <text>": the text sent from that frame on
                            with self.lock:
                                self.book.add(int(m.group(1)), m.group(2))
                        if line.startswith(b"WSTX start") and capture_at is not None and self.tx_led_off_s is None:
                            self.tx_led_off_s = round(time.monotonic() - capture_at, 2)
                            if self.tx_led_off_s < CAL_SAMPLES / 4000:
                                raise RuntimeError(f"The LED came on {self.tx_led_off_s} s after recording started; "
                                                   f"the receivers need 0.75 s of room light only. Press Start again.")
                if self.text_queue and self.tx_led_off_s is not None:
                    tx.write(("T" + self.text_queue.pop(0) + "\n").encode("ascii"))
                if pending and time.monotonic() - last_feed >= 0.05:
                    block = np.concatenate(pending)
                    pending = []
                    last_feed = time.monotonic()
                    self._process(hosts, block)
        except Exception as exc:
            self.error = str(exc)
        finally:
            if tx is not None:
                try:
                    tx.write(b"X\n")          # LED off
                    tx.flush()
                    tx.timeout = 0.1
                    reply, deadline = b"", time.monotonic() + 1.0
                    while b"WSTX stopped" not in reply and time.monotonic() < deadline:
                        reply += tx.read(64)
                    for line in reply.decode("ascii", "replace").splitlines():
                        if line.strip():
                            self.tx_lines.append((round(self.n / 4000, 2), line.strip()))
                    self.led_off_confirmed = b"WSTX stopped" in reply
                except Exception:
                    pass
                tx.close()
            if rx is not None:
                try:
                    rx.write(b"X")
                    rx.flush()
                except Exception:
                    pass
                rx.close()
            for h in hosts.values():
                h.close()
            self.running = False
            self._write_report()

    def _write_report(self):
        """Save the run (outside Git) and build its report."""
        self._write_report_inner()
        if self.led_off_confirmed is False:
            self.status += " Warning: the transmitter did not confirm LED off; press Start and Stop again."
        elif self.led_off_confirmed:
            self.status += " LED off."

    def _write_report_inner(self):
        if self.n < CAL_SAMPLES + 2 * FRAME_SAMPLES or self.scorer.anchor is None:
            self.status = ("Stopped." if not self.error else "Stopped (see the message).") + \
                " No report: no frame was decoded in this run."
            self.report = None
            return
        self.status = "Stopped. Writing the report ..."
        try:
            import live_report
            run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
            run_dir = self.data_dir / "runs" / run_id
            live_report.save_run(self, run_dir)
            live_report.build(run_dir)
            self.report = run_id
            self.status = "Stopped. Report ready."
        except Exception as exc:
            self.report = None
            self.status = f"Stopped. The report failed: {exc}"

    def _process(self, hosts, block):
        for i in range(0, block.size, 4096):
            part = block[i:i + 4096]
            out = {r: hosts[r].feed(part) for r in RECEIVERS}
            with self.lock:
                start_n = self.n
                self.raw.extend(part.tolist())
                self.rec["raw"].append(part.copy())
                for r, (res, swing, frames) in out.items():
                    self.res[r].extend(res.tolist())
                    self.rec[r].append(np.round(res * 16).astype(np.int16))
                    self.swing[r] = swing
                    for start, bits in frames:
                        self.scorer.add(r, start, bits)
                self.n = start_n + part.size
                if self.n // 1000 != start_n // 1000:          # every 0.25 s
                    ratio = self._ratio()
                    if ratio is not None:
                        self.ratio_hist.append((round(self.n / 4000, 2), ratio))
                    flicker = self._flicker()
                    self.hist.append({"t": round(self.n / 4000, 2), "ratio": ratio, "flicker": flicker,
                                      "swing_normal": round(self.swing["normal"], 2),
                                      "swing_improved": round(self.swing["improved"], 2)})

    def _flicker(self):
        if self.n < CAL_SAMPLES + 1000:
            return None
        a = np.fromiter(list(self.raw)[-1000:], dtype=float)
        b = np.fromiter(list(self.res["improved"])[-1000:], dtype=float)
        return round(float(np.ptp(a - b)), 1)

    def _ratio(self):
        """LED level tracked by the improved receiver / lamp flicker it removed (last 0.25 s)."""
        if self.n < CAL_SAMPLES + 1000:
            return None
        raw = np.fromiter(list(self.raw)[-1000:], dtype=float)
        res = np.fromiter(list(self.res["improved"])[-1000:], dtype=float)
        flicker = np.ptp(raw - res)
        return round(self.swing["improved"] / flicker, 2) if flicker > 0 else None

    def state(self):
        with self.lock:
            rows, totals = self.scorer.summary(self.n)
            raw = list(self.raw)[-SCOPE:]
            res = {r: [round(v, 1) for v in list(self.res[r])[-SCOPE:]] for r in RECEIVERS}
            flicker = None
            if self.n > CAL_SAMPLES + 1000:
                a = np.fromiter(list(self.raw)[-1000:], dtype=float)
                b = np.fromiter(list(self.res["improved"])[-1000:], dtype=float)
                flicker = round(float(np.ptp(a - b)), 1)
            texts = []
            for row in rows[-10:]:
                t = {"frame": row["frame"], "sent": self.book.text(row["frame"])}
                for r in RECEIVERS:
                    t[r] = None if row[r] is None else bits_text(row[r + "_payload"])
                    t[r + "_wrong"] = row[r]
                texts.append(t)
            rows = [{k: v for k, v in row.items() if not k.endswith("_payload")} for row in rows]
            return {"running": self.running, "status": self.status, "error": self.error, "report": self.report,
                    "text": self.text, "texts": texts,
                    "seconds": round(self.n / 4000, 1), "lux": self.lux, "led_off_s": self.tx_led_off_s,
                    "calibrating": self.n < CAL_SAMPLES,
                    "totals": totals, "frames": rows[-KEEP_FRAMES:],
                    "led_level": round(self.swing["improved"], 1), "flicker": flicker,
                    "ratio": self._ratio(), "ratio_hist": list(self.ratio_hist),
                    "scope": {"raw": raw, "normal": res["normal"], "improved": res["improved"],
                              "thr_normal": round(self.swing["normal"] / 2, 1),
                              "thr_improved": round(self.swing["improved"] / 2, 1)}}


def replay(path, chunk=200):
    """Feed a recorded capture through the live path in small chunks (offline check)."""
    from wavesync_ml import load_adc
    exes = build_hosts(DEFAULT_DATA_DIR / ".build")
    hosts = {r: StreamReceiver(e) for r, e in exes.items()}
    scorer = Scorer()
    adc = load_adc(path).astype(np.uint16)
    found = {r: [] for r in RECEIVERS}
    for i in range(0, adc.size, chunk):
        for r in RECEIVERS:
            _, _, frames = hosts[r].feed(adc[i:i + chunk])
            for start, bits in frames:
                found[r].append((start, bits))
                scorer.add(r, start, bits)
    for h in hosts.values():
        h.close()
    return found, scorer, adc.size
