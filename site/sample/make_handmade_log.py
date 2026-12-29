#!/usr/bin/env python3
"""Write the hand-made sample log for the demo site (issue #897).

Every event in site/sample/handmade-log.json was made up by this script: no
simulator and no FPGA board produced them. The bit times are the real ones
(UART 115200 bit/s, CAN 500 kbit/s, I2C 400 kHz) and the event order follows
the demo's story, so the scene has something to play while #896 has no
recorded run. Its source label is "synthetic"; it is not a run.

Usage: python3 site/sample/make_handmade_log.py
Standard library only.
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).with_name("handmade-log.json")
UART_BIT = round(1e9 / 115200)
CAN_BIT = 2000
I2C_BIT = 2500
I2C_HIGH = 600
SETUP = 300
LOAD_NS = 256 * 16 * 20
A_OUT, A_SDA, B_OUT, B_SDA = ("a_to_b", 0), ("a_to_b", 1), ("b_to_a", 0), ("b_to_a", 1)
LANES = {A_OUT: 1, A_SDA: 1, B_OUT: 1, B_SDA: 1}


class Run:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.level = dict(LANES)

    def add(self, t: int, **fields) -> None:
        self.events.append({"t": int(t), **fields})

    def set(self, t: int, lane: tuple, level: int) -> None:
        if self.level[lane] != level:
            self.add(t, kind="edge", dir=lane[0], lane=lane[1], level=level, by="wire")
            self.level[lane] = level

    def send(self, t: int, lane: tuple, bits: list[tuple[int, int]]) -> int:
        for length, level in bits:
            self.set(t, lane, level)
            t += length
        return t

    def uart(self, t: int, lane: tuple, value: int) -> int:
        bits = [(UART_BIT, 0)] + [(UART_BIT, (value >> i) & 1) for i in range(8)] + [(UART_BIT, 1)]
        return self.send(t, lane, bits)

    def can(self, t: int, lane: tuple, ident: int, data: list[int]) -> int:
        raw = [0] + [(ident >> i) & 1 for i in range(10, -1, -1)] + [0, 0, 0]
        raw += [(len(data) >> i) & 1 for i in range(3, -1, -1)]
        for byte in data:
            raw += [(byte >> i) & 1 for i in range(7, -1, -1)]
        crc = 0x7FFF
        for bit in raw:
            top = (crc >> 14) & 1
            crc = (crc << 1) & 0x7FFF
            if top ^ bit:
                crc ^= 0x4599
        raw += [(crc >> i) & 1 for i in range(14, -1, -1)]
        bits: list[int] = []
        run = 0
        last = -1
        for bit in raw:
            if run == 5:
                bits.append(1 - last)
                run, last = 1, 1 - last
            bits.append(bit)
            run, last = (run + 1, last) if bit == last else (1, bit)
        bits += [1] * 13
        return self.send(t, lane, [(CAN_BIT, bit) for bit in bits])

    def i2c_clock(self, t: int) -> int:
        self.set(t, A_OUT, 0)
        self.set(t + I2C_BIT - I2C_HIGH, A_OUT, 1)
        return t + I2C_BIT

    def i2c_write(self, t: int, addr: int, value: int, ack: bool) -> int:
        self.set(t, A_SDA, 0)
        t += I2C_HIGH
        for byte in (addr, value):
            for i in range(7, -1, -1):
                self.set(t + SETUP, A_SDA, (byte >> i) & 1)
                t = self.i2c_clock(t)
            self.set(t + SETUP, A_SDA, 1)
            self.set(t + SETUP, B_SDA, 0 if ack else 1)
            t = self.i2c_clock(t)
            self.set(t + SETUP, B_SDA, 1)
        self.set(t + I2C_BIT - I2C_HIGH, A_OUT, 1)
        self.set(t + I2C_BIT, A_SDA, 1)
        return t + I2C_BIT + SETUP

    def i2c_read(self, t: int, addr: int, value: int | None, ack: bool) -> int:
        self.set(t, A_SDA, 0)
        t += I2C_HIGH
        for i in range(7, -1, -1):
            self.set(t + SETUP, A_SDA, (addr >> i) & 1)
            t = self.i2c_clock(t)
        self.set(t + SETUP, A_SDA, 1)
        self.set(t + SETUP, B_SDA, 0 if ack else 1)
        t = self.i2c_clock(t)
        self.set(t + SETUP, B_SDA, 1)
        for i in range(7, -1, -1):
            self.set(t + SETUP, B_SDA, (value >> i) & 1 if value is not None else 1)
            t = self.i2c_clock(t)
        self.set(t + SETUP, B_SDA, 1)
        self.set(t + SETUP, A_SDA, 0 if value is not None else 1)
        t = self.i2c_clock(t)
        self.set(t + SETUP, A_SDA, 1)
        self.set(t + I2C_BIT - I2C_HIGH, A_OUT, 1)
        self.set(t + I2C_BIT, A_SDA, 1)
        return t + I2C_BIT + SETUP

    def load(self, t: int, board: str, engine: int, program: str) -> int:
        self.add(t, kind="load_start", board=board, engine=engine, program=program, by="sim")
        self.add(t + LOAD_NS, kind="load_end", board=board, engine=engine, program=program, by="sim")
        return t + LOAD_NS

    def reply(self, t: int, value: int, ok: bool) -> None:
        self.add(t, kind="byte", dir="b_to_a", value=value if ok else 0xFF, by="a_log")
        self.add(t, kind="round_trip", sent=(value - 1) & 0xFF, reply=value if ok else None, ok=ok, by="a_log")

    def switch(self, marker: int, old: str, new: str) -> None:
        self.events.append({"t": marker, "kind": "switch", "from": old, "to": new, "by": "a_log"})
        self.load(marker, "A", 2, new)


def uart_slot(run: Run, t: int, end: int, values: list[int]) -> None:
    for value in values:
        done = run.uart(t, A_OUT, value)
        run.add(done, kind="byte", dir="a_to_b", value=value, by="a_log")
        done_b = run.uart(done + UART_BIT, B_OUT, value + 1 & 0xFF)
        run.reply(done_b, value + 1 & 0xFF, True)
        t = done_b + UART_BIT
        if t + 2 * 10 * UART_BIT > end:
            break


def can_slot(run: Run, first: int, end: int) -> None:
    loaded = run.load(first + 216_000, "B", 2, "can")
    t = first
    value = 0x10
    while True:
        done = run.can(t, A_OUT, 0x5A1, [value])
        run.add(done, kind="byte", dir="a_to_b", value=value, by="a_log")
        if t >= loaded:
            done_b = run.can(done + 3 * CAN_BIT, B_OUT, 0x5A2, [value + 1 & 0xFF])
            run.reply(done_b, value + 1 & 0xFF, True)
            if done_b + 260_000 > end:
                break
            t = done_b + 3 * CAN_BIT
        else:
            run.add(done + 150_000, kind="round_trip", sent=value, reply=None, ok=False, by="a_log")
            t = done + 3 * CAN_BIT
        value += 1
    run.add(first + 24_000, kind="rejected", protocol="uart", by="b_status")
    run.add(first + 212_000, kind="accepted", protocol="can", by="b_status")


def uart_switch_slot(run: Run, first: int, end: int) -> None:
    loaded = run.load(first + 179_000, "B", 2, "uart")
    t = first
    value = 0x20
    while True:
        done = run.uart(t, A_OUT, value)
        run.add(done, kind="byte", dir="a_to_b", value=value, by="a_log")
        if t >= loaded:
            done_b = run.uart(done + UART_BIT, B_OUT, value + 1 & 0xFF)
            run.reply(done_b, value + 1 & 0xFF, True)
            if done_b + 220_000 > end:
                break
        else:
            run.add(done + UART_BIT, kind="round_trip", sent=value, reply=None, ok=False, by="a_log")
        t = done + UART_BIT
        value += 1
    run.add(first + 30_000, kind="rejected", protocol="can", by="b_status")
    run.add(first + 175_000, kind="accepted", protocol="uart", by="b_status")


def i2c_slot(run: Run, first: int, end: int) -> None:
    loaded = run.load(first + 144_000, "B", 2, "i2c")
    t = first
    value = 0x30
    while True:
        talking = t >= loaded
        done = run.i2c_write(t, 0x20, value, talking)
        run.add(done, kind="byte", dir="a_to_b", value=value, by="a_log")
        reply = value + 1 & 0xFF if talking else None
        done_b = run.i2c_read(done + I2C_BIT, 0x20, reply, talking)
        run.add(done_b, kind="byte", dir="b_to_a", value=reply if reply is not None else 0xFF, by="a_log")
        run.add(done_b, kind="round_trip", sent=value, reply=reply, ok=reply is not None, by="a_log")
        if talking and done_b + 120_000 > end:
            break
        t = done_b + I2C_BIT
        value += 1
    run.add(first + 22_000, kind="rejected", protocol="uart", by="b_status")
    run.add(first + 140_000, kind="accepted", protocol="i2c", by="b_status")


def slot(run: Run, marker: int, slot_fn, *args) -> None:
    before = len(run.events)
    slot_fn(run, *args)
    latest = max(e["t"] for e in run.events[before:])
    if latest >= marker:
        raise SystemExit(f"slot before {marker} runs to {latest}")


def main() -> int:
    run = Run()
    slot(run, 420_000, uart_slot, 20_000, 420_000, [0x00, 0x01])
    run.switch(420_000, "uart", "can")
    slot(run, 1_700_000, can_slot, 504_000, 1_700_000)
    run.switch(1_700_000, "can", "uart")
    slot(run, 2_700_000, uart_switch_slot, 1_784_000, 2_700_000)
    run.switch(2_700_000, "uart", "i2c")
    i2c_slot(run, 2_784_000, 3_500_000)
    events = sorted(run.events, key=lambda e: e["t"])
    header = {
        "format": "protocol-emulator-run-log",
        "version": 1,
        "source": "synthetic",
        "label": "Hand-made sample, not a run",
        "note": "Made up by site/sample/make_handmade_log.py. No simulator and no board produced these events.",
        "seed": None,
        "commit": None,
        "date": "2026-12-24",
        "time_unit": "ns",
        "lanes": {"a_to_b": 4, "b_to_a": 4},
    }
    head = ",\n".join(f"  {json.dumps(k)}: {json.dumps(v)}" for k, v in header.items())
    body = "[\n" + ",\n".join("    " + json.dumps(e, separators=(",", ":")) for e in events) + "\n  ]"
    OUT.write_text("{\n" + head + ',\n  "events": ' + body + "\n}\n", encoding="utf-8")
    print(f"{OUT.name}: {len(events)} events, last at {events[-1]['t']} ns, {OUT.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
