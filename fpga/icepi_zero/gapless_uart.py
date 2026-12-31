#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""UART without pauses for `chip_classifier.py`: every stop bit is followed by a start bit.

The senders of `timing_sweep.py` wait for a reply after every byte. Here Board A
sends 64 bytes of text or random data round and round, 8N1, at eight usual rates.
The host sets where in the table a signal starts. Each program is run on the ISA
model before it is written out, and a plain UART receiver reads it back.

    gapless_uart.py variants-gapless.json
    chip_classifier.py --run-a /dev/ttyUSB0 --variants variants-gapless.json --reps 60 --out run.jsonl
"""
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import timing_sweep as T  # noqa: E402

BAUDS = (9600, 19200, 38400, 57600, 115200, 230400, 250000, 460800)
TABLE, SEED = 0xC0, "gapless-uart-1"
TEXT = b"The quick brown fox: T=21.5 C, U=3.30 V, ok\r\nid=0042 err=0 x=17\r\n"[:64]


def delay(cycles):
    """Exactly `cycles` cycles; changes R3 and the flags."""
    n = (cycles - 1) // 258 if cycles > 700 else 0
    if not n:
        return T.gen().wait(cycles)
    assert n < 256
    delay.label += 1
    here = f"d{delay.label}"
    return [f"        LDI   R3, {n}", f"{here}:", "        WAIT  255", "        SUB   R3, R1", f"        BNZ   {here}", *T.gen().wait(cycles - 1 - 258 * n)]


delay.label = 0


def source(bit):
    out = ["        LDI   R1, 0x20", "        OUT   UIO_OUT, R1", "        WCTL  UIO_DIR, R1          ; drive TXD, idle high", "        LDI   R1, 1",
           "        LDI   R0, 0x00             ; the host sets where to start",
           f"        LDI   R2, {TABLE}", "        OR    R0, R2", "        WCTL  PM_ADDR, R0", *delay(2 * bit),
           "byte:", "        LDI   R2, 0", "        OUT   UIO_OUT, R2          ; START",
           "        RCTL  R0, PM_DATA_HI", "        RCTL  R0, PM_DATA_LO       ; next byte; the address moves on", "        RCTL  R2, PM_ADDR",
           f"        LDI   R3, {TABLE}", "        OR    R2, R3               ; 0x00 after 0xFF: back to the table", "        WCTL  PM_ADDR, R2", *delay(bit - 15)]
    for k in range(8):
        out += ["        MOV   R2, R0", "        AND   R2, R1", *["        SHF   R2, LEFT"] * 5, "        OUT   UIO_OUT, R2", "        SHF   R0, RIGHT", *delay(bit - (9 if k < 7 else 3))]
    return "\n".join([*out, "        LDI   R2, 0x20", "        OUT   UIO_OUT, R2          ; STOP", *delay(bit - 3), "        JMP   byte"]) + "\n"


def program(bit, data):
    words = T.assemble(source(bit))
    assert len(words) <= TABLE and len(data) == 256 - TABLE, len(words)
    return words + [0] * (TABLE - len(words)) + list(data)


def levels(words, cycles):
    sys.path.insert(0, str(T.ROOT / "verification"))
    from reference_models import isa
    m, out = isa.Machine(words), []
    for _ in range(cycles):
        row = m.step(0, 0xF0)
        out.append(row.uio_out >> 5 & 1 if row.uio_oe >> 5 & 1 else 1)
    return out


def receive(wire, bit):
    """[(first cycle, byte)] of a plain 8N1 receiver that samples in the middle of each bit."""
    out, t = [], 1
    while t + 10 * bit < len(wire):
        if wire[t - 1] and not wire[t]:
            mid = [wire[t + bit // 2 + k * bit] for k in range(10)]
            assert mid[0] == 0 and mid[9] == 1, f"framing error at {t}"
            out.append((t, sum(b << i for i, b in enumerate(mid[1:9]))))
            t += 9 * bit + bit // 2
        t += 1
    return out


def check(words, bit, first=0):
    """The program sends its table in order, with each start bit exactly ten bit times after the last."""
    words = list(words)
    words[words.index(0x1000)] |= first
    got, table = receive(levels(words, 80 * bit), bit), words[TABLE:]
    assert len(got) >= 6 and {b[0] - a[0] for a, b in zip(got, got[1:])} == {10 * bit}, got
    assert [v for _, v in got] == [table[((first | TABLE) - TABLE + i) % len(table)] for i in range(len(got))], got


def main():
    rng, out = random.Random(SEED), {}
    for baud in BAUDS:
        bit = round(50e6 / baud)
        for name, data in (("text", TEXT), ("random", bytes(rng.randrange(256) for _ in range(64)))):
            words = program(bit, data)
            check(words, bit)
            check(words, bit, 61)
            scale = round(bit / T.NOMINAL["uart"] + (name == "random") * 1e-6, 6)
            out[f"uart:{baud}-{name}"] = dict(kind="uart", scale=scale, bit_cycles=bit, real_scale=round(bit / T.NOMINAL["uart"], 4), words=words)
    Path(sys.argv[1]).write_text(json.dumps(out) + "\n")
    print(f"{len(out)} programs checked")


if __name__ == "__main__":
    main()
