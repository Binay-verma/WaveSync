"""Serial link to the two Phase 1 demo boards (hardware/demo/WaveSync_TX and WaveSync_RX).

Both ports are opened once when the site starts and kept open. Opening a port restarts
that Uno, so the order matters:
  1. open the transmitter, wait for "WaveSync transmitter ready", send STOP (LED stays off);
  2. open the receiver: it measures the room light at start-up, with the LED off.
After that, nothing reopens a port unless the user presses Reconnect.

Both sketches talk at 9600 baud. The receiver prints one line per message:
  "LIFI   | OK  | distance: 11 cm"     (also BAD and MSG, distance "--" if no echo)
and a "----- TEST RESULT -----" block after a 50-message TEST.
"""
import re
import threading
import time
from collections import deque

import serial

BAUD = 9600
TX_BANNER = "WaveSync transmitter ready"
RX_BANNER = "WaveSync receiver ready"
LINE_RE = re.compile(r"^(?P<text>.*?)\s*\|\s*(?P<label>OK|BAD|MSG)\s*\|\s*distance:\s*(?P<dist>.*?)\s*$")
COMMANDS = ("STOP", "LIFI", "TEST")
MAX_LEN = 60  # WaveSync_TX.ino: MAX_LEN
# The receiver sketch labels every line starting with ">" as MSG without checking it. While a
# typed message is being sent, the site compares each received line with it: "typed_ok" = exactly
# ">" + the message, "typed_bad" = anything else (including BAD lines that lost the ">").
EMPTY_COUNTS = {"OK": 0, "BAD": 0, "MSG": 0, "typed_ok": 0, "typed_bad": 0}


def explain_open_error(port, exc):
    text = str(exc)
    low = text.lower()
    if "filenotfound" in low or "could not find" in low or "cannot find" in low or "does not exist" in low:
        return (f"{port} was not found. Check that the board's USB cable is plugged in and which COM "
                f"number Windows gave it (Device Manager > Ports, or 'arduino-cli board list').")
    if "access is denied" in low or "permission" in low or "busy" in low:
        return (f"{port} is busy: another program has it open. Close the Arduino IDE Serial Monitor, "
                f"arduino-cli monitor or any other copy of this site, then press Reconnect.")
    return f"{port} could not be opened: {text}"


class Board:
    def __init__(self, role, port, banner):
        self.role, self.port, self.banner = role, port, banner
        self.ser = None
        self.status = "not opened"
        self.message = ""
        self.lines = deque(maxlen=400)   # (seq, time, text)
        self.seen_banner = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self.on_line = None

    def open(self):
        self.close()
        self.seen_banner.clear()
        try:
            self.ser = serial.Serial(self.port, BAUD, timeout=0.2)
        except (serial.SerialException, OSError) as exc:
            self.ser = None
            self.status = "error"
            self.message = explain_open_error(self.port, exc)
            return False
        self.status = "starting"
        self.message = f"{self.port} open; waiting for the board to restart"
        self._thread = threading.Thread(target=self._read_loop, daemon=True)
        self._thread.start()
        return True

    def close(self):
        """Stop the reader thread first, then close the port. Closing a pyserial port on Windows
        while another thread is inside read() frees its handles under that read and can crash
        the whole process."""
        ser, self.ser = self.ser, None          # the read loop exits when self.ser changes
        if ser is None:
            return
        try:
            ser.cancel_read()                   # wake a read that is waiting
        except Exception:
            pass
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        self._thread = None
        try:
            ser.close()
        except Exception:
            pass

    def write_line(self, text):
        if self.ser is None or self.status not in ("ready", "starting"):
            raise RuntimeError(f"The {self.role} board ({self.port}) is not connected: {self.message}")
        with self._lock:
            self.ser.write((text + "\n").encode("ascii"))
            self.ser.flush()

    def _read_loop(self):
        ser = self.ser
        buf = b""
        while ser is self.ser and ser is not None:
            try:
                chunk = ser.read(256)
            except (serial.SerialException, OSError, AttributeError) as exc:
                if ser is not self.ser:         # closed on purpose (mode switch, reconnect)
                    return
                self.status = "error"
                self.message = (f"{self.port} stopped responding ({exc}). The USB cable may have been "
                                f"unplugged. Plug it back in and press Reconnect.")
                return
            if not chunk:
                continue
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                text = raw.decode("ascii", errors="replace").rstrip("\r")
                if self.banner in text:
                    self.seen_banner.set()
                    self.status = "ready"
                    self.message = f"{self.port}: {self.banner}"
                if self.on_line:
                    self.on_line(self, text)


class Demo:
    def __init__(self, tx_port, rx_port):
        self.tx = Board("transmitter", tx_port, TX_BANNER)
        self.rx = Board("receiver", rx_port, RX_BANNER)
        self.lock = threading.Lock()
        self.seq = 0
        self.events = deque(maxlen=600)   # dicts shown in the live panel
        self.counts = dict(EMPTY_COUNTS)
        self.test = {"running": False, "started": None, "result": None, "lines": []}
        self.typed = None   # the message the transmitter is repeating now (None for LIFI/TEST/STOP)
        self._result_block = None
        self.tx.on_line = self._on_tx
        self.rx.on_line = self._on_rx

    # ---- start-up ---------------------------------------------------------------------
    def connect(self):
        """Open the transmitter, stop it, then open the receiver (LED off while it calibrates)."""
        if self.tx.open():
            if self.tx.seen_banner.wait(6):
                try:
                    self.tx.write_line("STOP")
                except RuntimeError:
                    pass
                time.sleep(0.3)
            else:
                self.tx.status = "error"
                self.tx.message = (f"{self.tx.port} opened, but the board did not say '{TX_BANNER}' within 6 s. "
                                   f"It is probably running another sketch: upload hardware/demo/WaveSync_TX "
                                   f"(see README, 'Website and live demo').")
        if self.rx.open():
            if not self.rx.seen_banner.wait(8):
                self.rx.status = "error"
                self.rx.message = (f"{self.rx.port} opened, but the board did not say '{RX_BANNER}' within 8 s. "
                                   f"It is probably running another sketch: upload hardware/demo/WaveSync_RX "
                                   f"(see README, 'Website and live demo').")

    def reconnect(self):
        self.tx.close()
        self.rx.close()
        time.sleep(0.3)
        self.connect()

    # ---- incoming lines -----------------------------------------------------------------
    def _add(self, **ev):
        with self.lock:
            self.seq += 1
            ev["seq"] = self.seq
            ev["time"] = time.strftime("%H:%M:%S")
            self.events.append(ev)

    def _on_tx(self, board, text):
        if not text.strip():
            return
        if text.strip() == "TEST done":
            self.test["tx_done"] = True
        self._add(source="tx", kind="info", text=text)

    def _on_rx(self, board, text):
        if self._result_block is not None:
            self._result_block.append(text)
            if text.startswith("-----------------------"):
                self._finish_result(self._result_block)
                self._result_block = None
            return
        if text.startswith("----- TEST RESULT -----"):
            self._result_block = [text]
            return
        m = LINE_RE.match(text)
        if m:
            label = m.group("label")
            text = m.group("text")
            typed = None
            if self.typed is not None and label in ("MSG", "BAD"):
                typed = "exact" if text == ">" + self.typed else "corrupted"
            with self.lock:
                self.counts[label] += 1
                if typed:
                    self.counts["typed_ok" if typed == "exact" else "typed_bad"] += 1
            dist = m.group("dist")
            self._add(source="rx", kind="message", text=text, label=label, typed=typed,
                      distance=None if dist.startswith("--") else dist)
            return
        if text.strip():
            if text.startswith("[Incomplete run"):
                self.test["running"] = False
                self.test["result"] = {"incomplete": text.strip("[]")}
            self._add(source="rx", kind="info", text=text)

    def _finish_result(self, block):
        res = {"lines": block}
        for ln in block:
            if ln.startswith("Correct:"):
                res["correct"] = ln.split(":", 1)[1].strip()
            elif ln.startswith("Accuracy (%):"):
                res["accuracy"] = ln.split(":", 1)[1].strip()
            elif ln.startswith("Corrupted msgs:"):
                res["corrupted"] = ln.split(":", 1)[1].strip()
            elif ln.startswith("Avg distance (cm):"):
                res["distance"] = ln.split(":", 1)[1].strip()
            elif ln.startswith("Mode:"):
                res["mode"] = ln.split(":", 1)[1].strip()
        self.test["running"] = False
        self.test["result"] = res
        self._add(source="rx", kind="result", text="\n".join(block))

    # ---- actions ----------------------------------------------------------------------
    def send_text(self, text):
        text = text.strip()
        if not text:
            raise ValueError("Type a message first.")
        if len(text) > MAX_LEN:
            raise ValueError(f"The transmitter accepts at most {MAX_LEN} characters.")
        if any(ord(c) < 32 or ord(c) > 126 for c in text):
            raise ValueError("Use plain English letters, digits and punctuation only (ASCII).")
        if text.upper() in COMMANDS:
            raise ValueError(f"'{text}' is a transmitter command. Use the {text.upper()} button instead.")
        self._check_not_testing()
        self.tx.write_line(text)
        self.typed = text
        self._add(source="site", kind="info", text=f"Sent to transmitter: {text} (repeated until STOP)")

    def command(self, cmd):
        cmd = cmd.upper()
        if cmd not in COMMANDS:
            raise ValueError("Unknown command.")
        self._check_not_testing()
        self.tx.write_line(cmd)
        self.typed = None
        if cmd == "TEST":
            with self.lock:
                self.counts = dict(EMPTY_COUNTS)
            self.test = {"running": True, "started": time.time(), "result": None, "tx_done": False}
        self._add(source="site", kind="info", text=f"Command sent: {cmd}")

    def _check_not_testing(self):
        if self.test.get("running") and time.time() - (self.test.get("started") or 0) < 70:
            raise ValueError("A TEST is running (about 45 s). Wait for the result.")
        self.test["running"] = False

    def reset_counts(self):
        with self.lock:
            self.counts = dict(EMPTY_COUNTS)

    def state(self, since=0):
        with self.lock:
            events = [e for e in self.events if e["seq"] > since]
            counts = dict(self.counts)
        t = dict(self.test)
        if t.get("running") and t.get("started"):
            t["elapsed_s"] = round(time.time() - t["started"])
        return {"boards": {b.role: {"port": b.port, "status": b.status, "message": b.message}
                           for b in (self.tx, self.rx)},
                "events": events, "counts": counts, "test": t, "seq": self.seq}
