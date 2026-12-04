"""Record WaveSync Uno samples to CSV. Requires Python 3.9+ and pyserial."""

import argparse
import binascii
import csv
from dataclasses import dataclass
import math
from pathlib import Path
import struct
import sys
import time
from contextlib import suppress


MAGIC = b"WS\xa5\x5a"
HEADER = struct.Struct("<4sBBHHIB")
CRC = struct.Struct("<H")
PACKET_SAMPLES = 64
ADC10 = struct.Struct(f"<{PACKET_SAMPLES}H")
SINGLE, ADC8, AMBIENT = 1, 2, 4
IDLE_END, PREAMBLE_END, NUMBER_END, FRAME_SYMBOLS = 8, 24, 40, 168
PREAMBLE, PRBS_SEED = 0xD5CB, 0x5A3D

# Idle-only sensor replies use a different magic, so sample parsing skips them.
REPLY_MAGIC = bytes((ord("W"), ord("R"), 0xA5, 0x5A))
REPLY_PAYLOAD = {ord("L"): struct.Struct("<BH"), ord("U"): struct.Struct("<BHH")}


class FrameSequence:
    """Optical bit for each symbol, as sent by the firmware from a reset.

    Each 168-symbol frame has 8 LED-off symbols, preamble 0xD5CB, a 16-bit
    frame number (both MSB first) and 128 PRBS15 payload bits. The PRBS starts
    at 0x5A3D and advances only through payload bits, across frames.
    """

    def __init__(self):
        self.symbol = -1
        self.bit = 0
        self.prbs = PRBS_SEED

    def bit_at(self, symbol):
        if symbol < self.symbol:
            raise ValueError("symbols must be requested in increasing order")
        while self.symbol < symbol:
            self.symbol += 1
            frame, position = divmod(self.symbol, FRAME_SYMBOLS)
            if position < IDLE_END:
                self.bit = 0
            elif position < PREAMBLE_END:
                self.bit = (PREAMBLE >> (PREAMBLE_END - 1 - position)) & 1
            elif position < NUMBER_END:
                self.bit = ((frame % 65536) >> (NUMBER_END - 1 - position)) & 1
            else:
                self.bit = self.prbs & 1
                feedback = (self.prbs ^ (self.prbs >> 1)) & 1
                self.prbs = (self.prbs >> 1) | (feedback << 14)
        return self.bit


def parse_reply(buffer, command):
    """Return the payload fields of a checksummed sensor reply, or None if incomplete."""
    layout = REPLY_PAYLOAD[command]
    start = buffer.find(REPLY_MAGIC)
    if start == -1:
        return None
    size = len(REPLY_MAGIC) + 1 + layout.size + CRC.size
    packet = bytes(buffer[start:start + size])
    if len(packet) < size:
        return None
    crc_offset = size - CRC.size
    if binascii.crc_hqx(packet[:crc_offset], 0xFFFF) != CRC.unpack_from(packet, crc_offset)[0]:
        raise RuntimeError("Sensor reply failed its checksum.")
    if packet[len(REPLY_MAGIC)] != command:
        raise RuntimeError("Sensor reply has the wrong type.")
    return layout.unpack_from(packet, len(REPLY_MAGIC) + 1)


def query_sensor(port, command, timeout=2.0):
    """Send 'L' or 'U' to an idle receiver and return its decoded reading.

    L returns {"lux", "raw"} with lux = raw / 1.2 (BH1750 high-resolution mode).
    U returns {"distance_cm", "valid", "echo_us"} from the median of five HC-SR04 echoes.
    """
    code = ord(command)
    port.reset_input_buffer()
    port.write(command.encode("ascii"))
    port.flush()
    buffer = bytearray()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        buffer.extend(port.read(max(1, port.in_waiting)))
        fields = parse_reply(buffer, code)
        if fields is None:
            continue
        if command == "L":
            status, raw = fields
            if status != 1:
                raise RuntimeError("BH1750 did not answer. Check SDA A4, SCL A5 and address 0x23.")
            return {"lux": raw / 1.2, "raw": raw}
        valid, echo_us, distance_mm = fields
        if valid == 0:
            raise RuntimeError("HC-SR04 returned no echo. Check Trig D9, Echo D10 and the card.")
        return {"distance_cm": distance_mm / 10, "valid": valid, "echo_us": echo_us}
    raise RuntimeError(f"No reply to '{command}'. Is the receiver sketch current and idle?")


@dataclass(frozen=True)
class Packet:
    flags: int
    sample_hz: int
    bit_rate: int
    first_sample: int
    adc: tuple
    labels: bytes


class PacketReader:
    def __init__(self):
        self.buffer = bytearray()
        self.rejected = 0

    def feed(self, chunk):
        self.buffer.extend(chunk)
        while True:
            start = self.buffer.find(MAGIC)
            if start == -1:
                # Preserve a possible partial magic sequence across USB reads.
                del self.buffer[:-len(MAGIC) + 1]
                return
            del self.buffer[:start]
            if len(self.buffer) < HEADER.size:
                return

            _, version, flags, sample_hz, bit_rate, index, count = (
                HEADER.unpack_from(self.buffer)
            )
            if (version != 1 or flags & ~(SINGLE | ADC8 | AMBIENT)
                    or sample_hz == 0 or count != PACKET_SAMPLES):
                self.rejected += 1
                del self.buffer[0]
                continue

            adc_size = count if flags & ADC8 else count * 2
            labels_size = count // 8 if flags & SINGLE else 0
            crc_offset = HEADER.size + adc_size + labels_size
            packet_size = crc_offset + CRC.size
            if len(self.buffer) < packet_size:
                return
            expected = CRC.unpack_from(self.buffer, crc_offset)[0]
            if binascii.crc_hqx(self.buffer[:crc_offset], 0xFFFF) != expected:
                self.rejected += 1
                del self.buffer[0]
                continue

            if flags & ADC8:
                adc = tuple(self.buffer[HEADER.size:HEADER.size + adc_size])
            else:
                adc = ADC10.unpack_from(self.buffer, HEADER.size)
            labels = bytes(self.buffer[HEADER.size + adc_size:crc_offset])
            del self.buffer[:packet_size]
            yield Packet(flags, sample_hz, bit_rate, index, adc, labels)


def read_packets(port, reader):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        available = min(4096, max(1, port.in_waiting))
        for packet in reader.feed(port.read(available)):
            yield packet
            deadline = time.monotonic() + 5
    raise RuntimeError(
        f"No valid packet for 5 seconds ({reader.rejected} rejected). "
        "Check the port, baud and uploaded sketch."
    )


def symbol_role(symbol):
    if symbol < IDLE_END:
        return "idle"
    if symbol < PREAMBLE_END:
        return "preamble"
    if symbol < NUMBER_END:
        return "frame_number"
    return "payload"


def write_samples(writer, packets, args):
    first = next(packets)
    if bool(first.flags & SINGLE) != (args.mode == "single"):
        raise RuntimeError("The uploaded sketch disagrees with --mode.")
    if bool(first.flags & AMBIENT) != args.ambient:
        raise RuntimeError("The board reported the wrong capture mode.")
    expected_rate = args.bit_rate if args.mode == "single" else 0
    if first.bit_rate != expected_rate:
        raise RuntimeError("The board's bit rate disagrees with --bit-rate.")
    if first.sample_hz % args.bit_rate:
        raise RuntimeError("Sample rate must be a whole multiple of bit rate.")

    target = math.ceil(args.seconds * first.sample_hz)
    sample_index = 0
    samples_per_symbol = first.sample_hz // args.bit_rate
    adc_bits = 8 if first.flags & ADC8 else 10
    expected = FrameSequence()
    blocked = getattr(args, "blocked", False)
    capture = "ambient" if args.ambient else ("blocked" if blocked else "signal")
    metadata = (args.mode, capture,
                args.lamp, args.lux, args.distance_cm, args.bit_rate, args.session,
                first.sample_hz, adc_bits)
    writer.writerow((
        "mode", "capture", "lamp", "lux", "distance_cm", "bit_rate_bps", "session",
        "sample_rate_hz", "adc_bits", "sample_index", "time_us", "adc",
        "true_bit", "frame_number", "symbol_in_frame", "sample_in_symbol",
        "symbol_role",
    ))

    print("Capture started.", file=sys.stderr, flush=True)

    packet = first
    while True:
        if (packet.flags, packet.sample_hz, packet.bit_rate) != (
                first.flags, first.sample_hz, first.bit_rate):
            raise RuntimeError("Board settings changed during capture.")
        if packet.first_sample != sample_index:
            raise RuntimeError(
                f"Sample stream gap or reset at index {sample_index}. "
                f"Next packet begins at {packet.first_sample}."
            )
        for offset, value in enumerate(packet.adc[:target - sample_index]):
            truth = frame = symbol = phase = role = ""
            if packet.labels:
                truth = (packet.labels[offset // 8] >> (offset % 8)) & 1
                symbol_index, symbol_phase = divmod(sample_index, samples_per_symbol)
                # The board labels every sample with the bit it is driving.
                wanted = 0 if args.ambient else expected.bit_at(symbol_index)
                if truth != wanted:
                    raise RuntimeError(
                        f"Board truth label {truth} at sample {sample_index} disagrees with "
                        f"the expected bit {wanted} (frame {symbol_index // FRAME_SYMBOLS}, "
                        f"symbol {symbol_index % FRAME_SYMBOLS}). Check the sketch and --bit-rate."
                    )
                if not args.ambient:
                    phase = symbol_phase
                    frame, symbol = divmod(symbol_index, FRAME_SYMBOLS)
                    frame %= 65536
                    role = symbol_role(symbol)
            # Relative to the first sample aperture, using the nominal timer rate.
            timestamp = sample_index * 1_000_000 // first.sample_hz
            writer.writerow((*metadata, sample_index, timestamp, value,
                             truth, frame, symbol, phase, role))
            sample_index += 1
        if sample_index == target:
            return sample_index
        packet = next(packets)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, help="Logger COM port, e.g. COM5")
    parser.add_argument("--mode", choices=("single", "raw"), required=True)
    parser.add_argument("--baud", type=int, choices=(500000, 1000000), default=500000)
    parser.add_argument("--bit-rate", type=int, choices=(250, 500), required=True)
    parser.add_argument("--lamp", required=True, help="Lamp type and fixture ID")
    parser.add_argument("--lux", type=float, required=True)
    parser.add_argument("--distance-cm", type=float, required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--ambient", action="store_true",
                        help="Record with the transmitter LED off")
    parser.add_argument("--blocked", action="store_true",
                        help="Label a single-Uno run whose optical path is blocked")
    parser.add_argument("--output", type=Path, required=True, help="New CSV path")
    args = parser.parse_args()
    if not math.isfinite(args.lux) or args.lux < 0:
        parser.error("--lux must be finite and non-negative")
    if not math.isfinite(args.distance_cm) or args.distance_cm <= 0:
        parser.error("--distance-cm must be finite and positive")
    if not math.isfinite(args.seconds) or not 0 < args.seconds <= 86400:
        parser.error("--seconds must be greater than 0 and at most 86400")
    if args.blocked and (args.ambient or args.mode != "single"):
        parser.error("--blocked is a single-mode signal run without --ambient")
    if args.output.suffix.lower() != ".csv":
        parser.error("--output must end in .csv")
    return args


def main():
    args = parse_args()
    try:
        import serial
    except ImportError:
        print("Install pyserial with: python -m pip install pyserial", file=sys.stderr)
        return 2

    partial = args.output.with_name(args.output.name + ".partial")
    opened = False
    reader = PacketReader()
    try:
        if args.output.exists():
            raise FileExistsError(f"Output already exists: {args.output}")
        with partial.open("x", encoding="utf-8", newline="") as csv_file:
            opened = True
            with serial.Serial(args.port, args.baud, timeout=0.1,
                               write_timeout=1) as port:
                time.sleep(2)  # Opening the Uno port may reset it.
                try:
                    port.write(b"X")  # Stop a prior capture if the board kept running.
                    port.flush()
                    time.sleep(0.15)
                    port.reset_input_buffer()
                    port.write(b"D" if args.ambient else b"S")
                    written = write_samples(csv.writer(csv_file),
                                            read_packets(port, reader), args)
                finally:
                    with suppress(OSError):
                        port.write(b"X")
        if args.output.exists():
            raise FileExistsError(f"Output already exists: {args.output}")
        partial.rename(args.output)
    except (OSError, RuntimeError, KeyboardInterrupt) as error:
        print(f"Capture incomplete. {error or 'Stopped by user.'}", file=sys.stderr)
        if opened:
            print(f"Partial data kept in {partial}", file=sys.stderr)
        return 1

    print(f"{written:,} samples saved to {args.output}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
