"""Check the logger's truth-label check and its idle sensor replies."""

from argparse import Namespace
import binascii
from contextlib import redirect_stderr
import csv
from io import StringIO
import struct
import unittest

import numpy as np

from hardware.wavesync_log import (
    FRAME_SYMBOLS, PACKET_SAMPLES, REPLY_MAGIC, FrameSequence, Packet, parse_reply, write_samples,
)
from wavesync_synth import FRAME_NUMBER_BITS, GUARD_BITS, PREAMBLE, prbs15, word_bits

SAMPLE_HZ = 4000


def expected_symbols(frames, first_number=0):
    """Independent reference built from the simulator's PRBS15 and word helpers."""
    state = 0x5A3D
    symbols = []
    for index in range(frames):
        payload, state = prbs15(state)
        symbols.extend((np.zeros(GUARD_BITS, dtype=np.uint8), PREAMBLE,
                        word_bits((first_number + index) % 65536, FRAME_NUMBER_BITS), payload))
    return np.concatenate(symbols)


def single_packets(labels, ambient):
    flags = 1 | (4 if ambient else 0)
    for start in range(0, len(labels), PACKET_SAMPLES):
        chunk = labels[start:start + PACKET_SAMPLES]
        packed = np.packbits(chunk, bitorder="little").tobytes()
        yield Packet(flags, SAMPLE_HZ, 500, start, tuple([100] * len(chunk)), packed)


def run_single(labels, ambient=False, blocked=False):
    args = Namespace(mode="single", ambient=ambient, blocked=blocked, bit_rate=500,
                     seconds=len(labels) / SAMPLE_HZ, lamp="LED-test", lux=120,
                     distance_cm=10, session="test")
    output = StringIO()
    with redirect_stderr(StringIO()):
        write_samples(csv.writer(output), single_packets(labels, ambient), args)
    return list(csv.DictReader(StringIO(output.getvalue())))


def reply(command, payload):
    body = REPLY_MAGIC + command + payload
    return body + struct.pack("<H", binascii.crc_hqx(body, 0xFFFF))


class LoggerTests(unittest.TestCase):
    def test_frame_sequence_matches_the_simulator(self):
        sequence = FrameSequence()
        reference = expected_symbols(3)
        self.assertEqual(reference.size, 3 * FRAME_SYMBOLS)
        self.assertEqual([sequence.bit_at(i) for i in range(reference.size)], reference.tolist())

    def test_single_mode_accepts_correct_labels_and_stops_on_a_wrong_one(self):
        labels = np.repeat(expected_symbols(2), SAMPLE_HZ // 500).astype(np.uint8)
        rows = run_single(labels)
        self.assertEqual(len(rows), labels.size)
        self.assertEqual(rows[200]["symbol_role"], "frame_number")
        self.assertEqual(rows[328]["symbol_role"], "payload")
        self.assertEqual(run_single(labels, blocked=True)[0]["capture"], "blocked")

        broken = labels.copy()
        broken[1000] ^= 1
        with self.assertRaisesRegex(RuntimeError, "truth label .* sample 1000"):
            run_single(broken)

    def test_led_off_labels_must_stay_zero(self):
        labels = np.zeros(4 * PACKET_SAMPLES, dtype=np.uint8)
        rows = run_single(labels, ambient=True)
        self.assertEqual(rows[5]["sample_in_symbol"], "")
        labels[70] = 1
        with self.assertRaisesRegex(RuntimeError, "truth label 1 at sample 70"):
            run_single(labels, ambient=True)

    def test_sensor_replies_are_checksummed(self):
        lux = reply(b"L", struct.pack("<BH", 1, 144))
        self.assertIsNone(parse_reply(b"junk" + lux[:-1], ord("L")))
        self.assertEqual(parse_reply(b"junk" + lux, ord("L")), (1, 144))
        distance = reply(b"U", struct.pack("<BHH", 5, 583, 99))
        self.assertEqual(parse_reply(distance, ord("U")), (5, 583, 99))
        damaged = bytearray(distance)
        damaged[6] ^= 1
        with self.assertRaisesRegex(RuntimeError, "checksum"):
            parse_reply(damaged, ord("U"))


if __name__ == "__main__":
    unittest.main()
