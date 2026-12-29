# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""The on-chip protocol classifier on the RTL: capture, measuring, deciding.

Engine 1 runs edge_capture.asm, engine 2 the measuring program, engine 3 the
deciding one; engine 0 only starts them. Signals come from the classifier's
own traffic generator and from hand-made corner cases. For every look the
bench takes the edges the capture engine really stored and works out with
verification/classifier/on_chip.py what row must be sent, what the three totals
must be and which answer, if any, must follow. All must match bit for bit.
"""
import json
import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, First, ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "classifier")]
import on_chip  # noqa: E402
from classifier import generate  # noqa: E402

BUILD = HERE.parent / "firmware/build"
IMAGES = {i: [int(x, 16) for x in (BUILD / f"{n}.hex").read_text().split()]
          for i, n in ((1, "edge_capture"), (2, "classifier_measure"), (3, "classifier_decide"))}
# Engine 0: BUF_CFG = writer 1, reader 2; run all four; stop.
IMAGES[0] = [0x1021, 0xA021, 0x100F, 0xA01A, 0xF000]
TABLES = json.loads((HERE / "classifier/on_chip_tables.json").read_text())
CODES = {"uart": 0x02, "can": 0x04, "i2c": 0x05, "spi": 0x06, "ws2812": 0x80, "unknown": 0xC0}
NS = 20
TOTALS = 3 * 256 + 238   # engine 3's memory


def signed(v):
    return v - 256 if v & 0x80 else v


class Run:
    """One signal from reset to the last look or the answer."""

    def __init__(self, dut):
        self.dut, self.records, self.rows, self.answer = dut, [], [], None
        self.memory = dut.u_eng3_pm.u_sram.i_SRAM_1P_behavioral_bm_bist.memory

    async def load(self):
        dut = self.dut
        dut.ena.value, dut.uio_in.value, dut.ui_in.value, dut.rst_n.value = 1, 0, 0x80, 0
        for _ in range(3):
            await FallingEdge(dut.clk)
        dut.rst_n.value = 1
        await FallingEdge(dut.clk)
        for eng in range(4):
            for w in IMAGES[eng]:
                for b in range(15, -1, -1):
                    dut.ui_in.value = 0x80 | eng << 2 | w >> b & 1
                    await FallingEdge(dut.clk)

    def length(self):
        """Edges in engine 2's list: it keeps the number in CRC_CFG."""
        core = self.dut.u_eng2_core
        return int(core.crc_inv.value) << 6 | int(core.crc_refl.value) << 5 | int(core.crc_wm1.value)

    def totals(self):
        return [signed(int(self.memory[TOTALS + k].value) >> 8) for k in range(3)]

    async def watch_records(self):
        low = None
        while True:
            await RisingEdge(self.dut.u_ext.mem_wen)
            await ReadOnly()
            if self.dut.u_ext.mem_wen.value != 1:
                continue
            word, now = int(self.dut.u_ext.wr_word.value), int(get_sim_time("ns")) // NS
            if low is None:
                low = word
            else:
                stamp = (low >> 8 | low << 8) & 0xFFFF
                # unwrap: the store follows the stamp by a few cycles
                age = int(self.dut.u_ext.cyc.value) - stamp & 0xFFFF
                self.records.append((now - age, word >> 12, word >> 4 & 15))
                low = None

    async def watch_rows(self):
        dut, left = self.dut, 0
        while True:
            await RisingEdge(dut.mbox_w2)
            await ReadOnly()
            if dut.mbox_w2.value != 1:
                continue
            v = int(dut.eng2_wdata.value)
            if not left:
                if self.rows:
                    self.rows[-1]["totals"] = self.totals()
                left = v & 127
                self.rows.append({"length": self.length(), "count": left, "last": v >> 7,
                                  "row": [], "at": int(get_sim_time("ns")) // NS})
            else:
                self.rows[-1]["row"].append(v)
                left -= 1

    async def watch_answer(self):
        while True:
            await RisingEdge(self.dut.mbox_w3)
            await ReadOnly()
            if self.dut.mbox_w3.value == 1:
                self.rows[-1]["totals"] = self.totals()
                self.answer = (int(self.dut.eng3_wdata.value), int(get_sim_time("ns")) // NS)
                return

    async def play(self, wires, settle=20000, limit=250_000):
        dut = self.dut
        await self.load()
        level = sum(v << i for i, (v, _) in enumerate(wires))
        dut.uio_in.value = level << 4
        dut.ui_in.value = 0
        tasks = [cocotb.start_soon(t) for t in (self.watch_records(), self.watch_rows())]
        answer = cocotb.start_soon(self.watch_answer())
        for _ in range(200):
            await FallingEdge(dut.clk)
        events = {}
        for i, (_, edges) in enumerate(wires):
            for t, v in edges:
                events.setdefault(int(t), []).append((i, v))
        now = 0
        first = min(events) if events else 0
        for t in sorted(events):
            if t - first > limit:
                break
            if t - first > now:
                await First(answer, Timer((t - first - now) * NS, "ns"))
                now = t - first
            if self.answer:
                break
            for i, v in events[t]:
                level = level & ~(1 << i) | v << i
            dut.uio_in.value = level << 4
        if not self.answer:
            await First(answer, Timer(settle * NS, "ns"))
        if not self.answer and self.rows:
            self.rows[-1]["totals"] = self.totals()
        for t in (*tasks, answer):
            t.cancel()
        await Timer(1, "ns")
        await FallingEdge(dut.clk)
        return self

    def check(self):
        kept, looks = on_chip.front_end(self.records), []
        for at, r in enumerate(self.rows):
            j = r["length"]
            assert 8 <= j <= len(kept), (j, len(kept))
            kind, row = on_chip.look(kept[:j])
            n, latest = r["row"][0], kept[j][0] - 1 if j < len(kept) else 127
            # a dropped glitch may already have been read when the row is sent
            assert row[0] <= n <= max(row[0], latest), (j, n, row[0], latest)
            row[0] = n
            assert r["count"] == len(row) + 1 and len(r["row"]) == r["count"], (j, r)
            assert r["row"][:-1] == row, (j, kind, r["row"][:-1], row, kept[:j])
            assert r["last"] == (j == on_chip.LIST)
            table = TABLES[kind]
            total = on_chip.scores(table["trees"], row)
            assert r["totals"][:len(total)] == total, (j, kind, r["totals"], total)
            who = on_chip.decide(total, table["limit"])
            names = on_chip.SINGLE_CLASSES if kind == "single" else on_chip.MULTI_CLASSES
            want = CODES[names[who]] if who is not None else CODES["unknown"] if r["last"] else None
            assert (self.answer[0] if self.answer and at == len(self.rows) - 1 else None) == want, (j, total, self.answer)
            looks.append(j)
        lengths = [k for k in on_chip.LOOKS if k <= len(kept)]
        if not self.answer:
            assert len(kept) < on_chip.LIST and (not lengths or looks), (len(kept), looks)
        assert looks == sorted(set(looks)) and (not looks or looks[0] >= 8)
        return looks


def trace(seed, kind, i):
    rng = random.Random(f"{seed}/{kind}/{i}")
    tr = generate.one(generate.TEST, kind, rng, generate.GENERATOR, i)
    return tr, [(w.initial, [(t / NS, v) for t, v in w.edges]) for w in tr.wires]


@cocotb.test()
async def test_protocols_match_the_model(dut):
    cocotb.start_soon(Clock(dut.clk, NS, unit="ns").start())
    right, bad = 0, []
    kinds = [k for k in generate.COMPOSITION[generate.TEST]]
    for kind in kinds:
        for i in range(3):
            tr, wires = trace("bench", kind, i)
            run = await Run(dut).play(wires)
            try:
                looks = run.check()
            except AssertionError as e:
                bad.append(f"{kind} {i}: {str(e)[:600]}")
                dut._log.error(bad[-1])
                continue
            code = run.answer[0] if run.answer else None
            last = run.records[-1][0] if run.records else 0
            took = f"{(run.answer[1] - run.records[on_chip.front_end(run.records)[run.rows[-1]['length'] - 1][0] - 1][0]) * NS / 1000:.1f} us after the last edge it counts" if run.answer else ""
            dut._log.info(f"{kind} {i} ({tr.label}): {len(run.records)} edges, looks {looks}, answer {code} {took}")
            right += code == CODES.get(tr.label)
    dut._log.info(f"{right} of {3 * len(kinds)} named as labelled")
    assert not bad, bad


def pulses(gaps, wire=0, start=0, level=0):
    t, out = start, []
    for g in gaps:
        t += g
        level ^= 1
        out.append((t, level))
    return out


@cocotb.test()
async def test_corner_cases_match_the_model(dut):
    """Counter wraps, gaps past the range, glitches, a shrinking shortest gap, all four wires."""
    cocotb.start_soon(Clock(dut.clk, NS, unit="ns").start())
    rng, bad = random.Random(7), []
    near = [65536 * k + d for k in (1, 2, 3) for d in (-300, -40, -3, 5, 40, 300)] + [32768 + d for d in (-300, -20, 20, 300)]
    cases = {
        "gaps near counter wraps": [(0, pulses([20, *near[:11]]))],
        "more of them": [(1, pulses([20, *near[11:], 900, 14], level=1))],
        "longest gaps": [(0, pulses([20, 40, 9 * 65536, 60, 8 * 65536 - 900, 90, 100, 60, 70, 80, 90]))],
        "glitches": [(0, pulses([20] + [g for _ in range(24) for g in (rng.randrange(60, 700), 11, rng.randrange(100, 300))]))],
        "ever shorter": [(0, pulses([int(9000 * 0.87 ** k) + 15 for k in range(60)]))],
        "four wires": [(rng.randrange(2), pulses([rng.randrange(20, 700) for _ in range(30)], start=w * 30)) for w in range(4)],
    }
    for name, wires in cases.items():
        wires = [(v0, [(t, (k + v0 + 1) & 1) for k, (t, _) in enumerate(e)]) for v0, e in wires]
        run = await Run(dut).play(wires, limit=10**9)
        try:
            dut._log.info(f"{name}: {len(run.records)} edges, looks {run.check()}, answer {run.answer and run.answer[0]}")
        except AssertionError as e:
            bad.append(f"{name}: {str(e)[:600]}")
            dut._log.error(bad[-1])
    assert not bad, bad
