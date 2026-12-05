"""Cycle count of the streaming receiver on an ATmega328P, offline.

A small instruction-level simulator (only the instructions avr-gcc emits for
hardware/ws_stream_bench) runs the benchmark program built from the same ws_stream.h that
is tested on the pilot recordings, feeding real ADC samples. It counts cycles of every
bench_sample() call (call to return, i.e. ws_sample() plus a call/ret overhead) and the
deepest stack use. Cycle counts follow the ATmega328P datasheet instruction table
(e.g. mul 2, ld/st 2, lpm 3, call 4, ret 4, taken branch 2). The sampling interrupt and
Serial output are not part of this count.

Usage:
  python wavesync_avr_cycles.py --elf-dis bench.s --bin bench.bin --nm "nm output file" \
      --adc samples.u16 --spb 8 --out result.json
"""

import argparse
import json
import re
from pathlib import Path

import numpy as np

LINE = re.compile(r"^\s+([0-9a-f]+):\s+((?:[0-9a-f]{2} )+)\s*\t(\S+)\s*([^;]*)")


def parse(dis_path):
    program = {}
    for line in Path(dis_path).read_text().splitlines():
        m = LINE.match(line)
        if m:
            address = int(m.group(1), 16)
            size = len(m.group(2).split()) // 2  # words
            operands = [x.strip() for x in m.group(4).split(",") if x.strip()]
            program[address] = (m.group(3), operands, size)
    return program


class AVR:
    def __init__(self, program, flash):
        self.p = program
        self.flash = flash
        self.r = [0] * 32
        self.mem = bytearray(0x900)
        self.pc = 0
        self.sp = 0x8FF
        self.C = self.Z = self.N = self.V = self.S = self.H = self.T = self.I = 0
        self.cycles = 0
        self.min_sp = self.sp

    # Helpers ---------------------------------------------------------------
    def reg(self, text):
        return int(text[1:])

    def imm(self, text):
        return int(text, 0) & 0xFF

    def pair(self, n):
        return self.r[n] | (self.r[n + 1] << 8)

    def set_pair(self, n, v):
        self.r[n] = v & 0xFF
        self.r[n + 1] = (v >> 8) & 0xFF

    def read(self, a):
        if a == 0x5D:
            return self.sp & 0xFF
        if a == 0x5E:
            return self.sp >> 8
        if a == 0x5F:
            return self.sreg()
        return self.mem[a]

    def write(self, a, v):
        v &= 0xFF
        if a == 0x5D:
            self.sp = (self.sp & 0xFF00) | v
        elif a == 0x5E:
            self.sp = (self.sp & 0xFF) | (v << 8)
        elif a == 0x5F:
            self.set_sreg(v)
        else:
            self.mem[a] = v

    def sreg(self):
        return self.C | self.Z << 1 | self.N << 2 | self.V << 3 | self.S << 4 | self.H << 5 | self.T << 6 | self.I << 7

    def set_sreg(self, v):
        self.C, self.Z, self.N, self.V = v & 1, v >> 1 & 1, v >> 2 & 1, v >> 3 & 1
        self.S, self.H, self.T, self.I = v >> 4 & 1, v >> 5 & 1, v >> 6 & 1, v >> 7 & 1

    def push(self, v):
        self.mem[self.sp] = v & 0xFF
        self.sp -= 1
        self.min_sp = min(self.min_sp, self.sp)

    def pop(self):
        self.sp += 1
        return self.mem[self.sp]

    def flags_logic(self, res):
        self.V = 0
        self.N = res >> 7 & 1
        self.Z = int(res == 0)
        self.S = self.N ^ self.V

    def flags_sub(self, a, b, res, keep_z=False):
        self.H = int(((~a & b) | (b & res) | (res & ~a)) >> 3 & 1)
        self.V = int(((a & ~b & ~res) | (~a & b & res)) >> 7 & 1)
        self.N = res >> 7 & 1
        self.Z = int(res == 0 and (self.Z if keep_z else 1))
        self.C = int(((~a & b) | (b & res) | (res & ~a)) >> 7 & 1)
        self.S = self.N ^ self.V

    def flags_add(self, a, b, res):
        self.H = int(((a & b) | (b & ~res) | (~res & a)) >> 3 & 1)
        self.V = int(((a & b & ~res) | (~a & ~b & res)) >> 7 & 1)
        self.N = res >> 7 & 1
        self.Z = int(res == 0)
        self.C = int(((a & b) | (b & ~res) | (~res & a)) >> 7 & 1)
        self.S = self.N ^ self.V

    def pointer(self, text):
        """(pointer register base, displacement, post-increment, pre-decrement)."""
        text = text.replace(" ", "")
        pre = text.startswith("-")
        text = text.lstrip("-")
        base = {"X": 26, "Y": 28, "Z": 30}[text[0]]
        post = text[1:2] == "+" and len(text) == 2
        disp = int(text[2:]) if len(text) > 2 and text[1] == "+" else 0
        return base, disp, post, pre

    def address(self, operand):
        base, disp, post, pre = self.pointer(operand)
        if pre:
            self.set_pair(base, self.pair(base) - 1)
        a = self.pair(base) + disp
        if post:
            self.set_pair(base, self.pair(base) + 1)
        return a

    def skip_size(self):
        nxt = self.pc + self.p[self.pc][2] * 2
        return self.p[nxt][2]

    # Execution -------------------------------------------------------------
    def step(self):
        mn, ops, size = self.p[self.pc]
        nxt = self.pc + size * 2
        r = self.r
        cyc = 1
        if mn in ("add", "adc"):
            d, s = self.reg(ops[0]), self.reg(ops[1])
            a, b = r[d], r[s]
            res = (a + b + (self.C if mn == "adc" else 0)) & 0xFF
            self.flags_add(a, b, res)
            r[d] = res
        elif mn in ("sub", "sbc", "cp", "cpc", "subi", "sbci", "cpi"):
            d = self.reg(ops[0])
            a = r[d]
            b = self.imm(ops[1]) if mn in ("subi", "sbci", "cpi") else r[self.reg(ops[1])]
            carry = self.C if mn in ("sbc", "cpc", "sbci") else 0
            res = (a - b - carry) & 0xFF
            self.flags_sub(a, b, res, keep_z=mn in ("sbc", "cpc", "sbci"))
            if mn not in ("cp", "cpc", "cpi"):
                r[d] = res
        elif mn in ("and", "andi", "or", "ori", "eor"):
            d = self.reg(ops[0])
            b = self.imm(ops[1]) if mn in ("andi", "ori") else r[self.reg(ops[1])]
            res = {"and": r[d] & b, "andi": r[d] & b, "or": r[d] | b, "ori": r[d] | b, "eor": r[d] ^ b}[mn]
            r[d] = res
            self.flags_logic(res)
        elif mn == "com":
            d = self.reg(ops[0])
            r[d] = (~r[d]) & 0xFF
            self.flags_logic(r[d])
            self.C = 1
        elif mn == "neg":
            d = self.reg(ops[0])
            a = r[d]
            res = (-a) & 0xFF
            self.flags_sub(0, a, res)
            r[d] = res
        elif mn == "dec":
            d = self.reg(ops[0])
            res = (r[d] - 1) & 0xFF
            self.V = int(r[d] == 0x80)
            r[d] = res
            self.N = res >> 7
            self.Z = int(res == 0)
            self.S = self.N ^ self.V
        elif mn in ("lsr", "asr", "ror"):
            d = self.reg(ops[0])
            a = r[d]
            top = {"lsr": 0, "asr": a & 0x80, "ror": self.C << 7}[mn]
            self.C = a & 1
            res = (a >> 1) | top
            r[d] = res
            self.N = res >> 7
            self.Z = int(res == 0)
            self.V = self.N ^ self.C
            self.S = self.N ^ self.V
        elif mn in ("adiw", "sbiw"):
            d = self.reg(ops[0])
            a = self.pair(d)
            k = int(ops[1], 0)
            res = (a + k if mn == "adiw" else a - k) & 0xFFFF
            if mn == "adiw":
                self.V = int((~a & res) >> 15 & 1)
                self.C = int((~res & a) >> 15 & 1)
            else:
                self.V = int((a & ~res) >> 15 & 1)
                self.C = int((res & ~a) >> 15 & 1)
            self.N = res >> 15
            self.Z = int(res == 0)
            self.S = self.N ^ self.V
            self.set_pair(d, res)
            cyc = 2
        elif mn == "mul":
            res = r[self.reg(ops[0])] * r[self.reg(ops[1])]
            r[0], r[1] = res & 0xFF, res >> 8
            self.C = res >> 15 & 1
            self.Z = int(res == 0)
            cyc = 2
        elif mn == "mov":
            r[self.reg(ops[0])] = r[self.reg(ops[1])]
        elif mn == "movw":
            d, s = self.reg(ops[0]), self.reg(ops[1])
            r[d], r[d + 1] = r[s], r[s + 1]
        elif mn == "ldi":
            r[self.reg(ops[0])] = self.imm(ops[1])
        elif mn in ("ld", "ldd"):
            r[self.reg(ops[0])] = self.read(self.address(ops[1]))
            cyc = 2
        elif mn in ("st", "std"):
            self.write(self.address(ops[0]), r[self.reg(ops[1])])
            cyc = 2
        elif mn == "lds":
            r[self.reg(ops[0])] = self.read(int(ops[1], 0) & 0xFFFF)
            cyc = 2
        elif mn == "sts":
            self.write(int(ops[0], 0) & 0xFFFF, r[self.reg(ops[1])])
            cyc = 2
        elif mn == "lpm":
            z = self.pair(30)
            dest = self.reg(ops[0]) if ops else 0
            r[dest] = self.flash[z]
            if len(ops) > 1 and ops[1].replace(" ", "") == "Z+":
                self.set_pair(30, z + 1)
            cyc = 3
        elif mn == "in":
            r[self.reg(ops[0])] = self.read(int(ops[1], 0) + 0x20)
        elif mn == "out":
            self.write(int(ops[0], 0) + 0x20, r[self.reg(ops[1])])
        elif mn == "push":
            self.push(r[self.reg(ops[0])])
            cyc = 2
        elif mn == "pop":
            r[self.reg(ops[0])] = self.pop()
            cyc = 2
        elif mn == "bst":
            self.T = r[self.reg(ops[0])] >> int(ops[1]) & 1
        elif mn == "bld":
            d, b = self.reg(ops[0]), int(ops[1])
            r[d] = (r[d] & ~(1 << b)) | (self.T << b)
        elif mn == "cli":
            self.I = 0
        elif mn == "sei":
            self.I = 1
        elif mn in ("sbrc", "sbrs", "cpse"):
            if mn == "cpse":
                skip = r[self.reg(ops[0])] == r[self.reg(ops[1])]
            else:
                bit = r[self.reg(ops[0])] >> int(ops[1]) & 1
                skip = bit == (1 if mn == "sbrs" else 0)
            if skip:
                n = self.skip_size()
                nxt += n * 2
                cyc = 1 + n
        elif mn.startswith("br"):
            cond = {"brne": not self.Z, "breq": self.Z, "brcc": not self.C, "brcs": self.C,
                    "brge": not self.S, "brlt": self.S, "brpl": not self.N, "brmi": self.N,
                    "brtc": not self.T, "brts": self.T, "brsh": not self.C, "brlo": self.C}[mn]
            if cond:
                nxt = self.pc + 2 + int(ops[0].replace(".", ""), 0)
                cyc = 2
        elif mn == "rjmp":
            nxt = self.pc + 2 + int(ops[0].replace(".", ""), 0)
            cyc = 2
        elif mn == "jmp":
            nxt = int(ops[0], 0)
            cyc = 3
        elif mn in ("call", "rcall"):
            ret = nxt // 2
            self.push(ret & 0xFF)
            self.push(ret >> 8)
            nxt = int(ops[0], 0) if mn == "call" else self.pc + 2 + int(ops[0].replace(".", ""), 0)
            cyc = 4 if mn == "call" else 3
        elif mn == "ijmp":
            nxt = self.pair(30) * 2
            cyc = 2
        elif mn == "ret":
            hi = self.pop()
            lo = self.pop()
            nxt = ((hi << 8) | lo) * 2
            cyc = 4
        elif mn == "nop":
            pass
        else:
            raise NotImplementedError(f"{mn} {ops} at {self.pc:#x}")
        self.pc = nxt
        self.cycles += cyc


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dis", type=Path, required=True)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--symbols", type=Path, required=True, help="avr-nm output")
    parser.add_argument("--adc", type=Path, required=True, help="uint16 little-endian ADC samples")
    parser.add_argument("--spb", type=int, required=True)
    parser.add_argument("--compare", type=Path, help="laptop build residual output (int16) for the same input")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    symbols = {}
    for line in args.symbols.read_text().splitlines():
        parts = line.split()
        if len(parts) == 3:
            symbols[parts[2]] = int(parts[0], 16)
    flash = bytearray(args.bin.read_bytes()) + bytearray(64)
    cpu = AVR(parse(args.dis), flash)
    data_start = symbols["__data_start"] & 0xFFFF
    load = symbols["__data_load_start"]
    for i in range((symbols["__data_load_end"] - load)):
        cpu.mem[data_start + i] = flash[load + i]
    spb_address = symbols["bench_spb"] & 0xFFFF
    input_address = symbols["bench_input"] & 0xFFFF
    entry = symbols["bench_sample"]
    adc = np.fromfile(args.adc, dtype="<u2")
    cpu.mem[spb_address] = args.spb
    cpu.pc = symbols["main"]
    cpu.mem[input_address] = int(adc[0]) & 0xFF
    cpu.mem[input_address + 1] = int(adc[0]) >> 8
    costs, outputs, index, start, entry_sp, depth = [], [], 0, None, None, 0
    while index < adc.size:
        if cpu.pc == entry and start is None:
            start, entry_sp, cpu.min_sp = cpu.cycles, cpu.sp, cpu.sp
        cpu.step()
        if cpu.pc not in cpu.p:
            raise RuntimeError(f"jumped outside the program to {cpu.pc:#x}")
        if start is not None and cpu.sp == entry_sp + 2:
            # Returned: entry to after ret (the caller's 4-cycle call is not included).
            costs.append(cpu.cycles - start)
            value = cpu.r[24] | (cpu.r[25] << 8)
            outputs.append(value - 65536 if value & 0x8000 else value)
            depth = max(depth, entry_sp - cpu.min_sp)
            start = None
            index += 1
            if index < adc.size:
                cpu.mem[input_address] = int(adc[index]) & 0xFF
                cpu.mem[input_address + 1] = int(adc[index]) >> 8
    if args.compare is not None:
        reference = np.fromfile(args.compare, dtype="<i2")[:len(outputs)]
        mismatches = int(np.count_nonzero(reference != np.array(outputs)))
    else:
        mismatches = None
    costs = np.array(costs)
    result = {"samples": int(costs.size), "spb": args.spb,
              "cycles_per_sample_mean": round(float(costs.mean()), 1),
              "cycles_per_sample_p99": int(np.percentile(costs, 99)),
              "cycles_per_sample_max": int(costs.max()),
              "budget_cycles_per_sample": 4000,
              "stack_bytes_inside_call": int(depth),
              "outputs_differing_from_laptop_build": mismatches}
    args.out.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
