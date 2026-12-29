# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""Independent bench for the pin-change capture and the watch timer of DR 0039.

It drives `protocol_extension` directly and judges it by what a user of the
registers may rely on, not by a copy of its logic. The bench keeps the true
history of the pins and asks:

  - does every record state a pin value the pins really had at the recorded time?
  - if anything is missing or late, does CAP_OVF say so?
  - is a two-word record always whole, also when capture is stopped at any moment?
  - does WATCH report a reply exactly when one came inside the window?
  - does CONTEND stay clear when only our own, delayed output is on the pads?

One constant input delay (a synchronizer) is allowed. It is measured once and
must then hold for every record of both buffers.
"""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, Timer

BUFS = {
    1: dict(cfg=0x21, wlo=0x22, whi=0x23, rlo=0x24, rhi=0x25, hi=0x26, lo=0x27, cap=0x2A, mask=0x2B),
    2: dict(cfg=0x31, wlo=0x32, whi=0x33, rlo=0x34, rhi=0x35, hi=0x36, lo=0x37, cap=0x3A, mask=0x3B),
}
WATCH_CFG, WATCH_MASK, WATCH_LO, WATCH_HI = 0x2C, 0x2D, 0x2E, 0x2F
MAX_DELAY = 3


class Bench:
    def __init__(self, dut):
        self.dut, self.n = dut, 0
        self.pins = {0: 0, 1: 0}             # 0: uio_in, 1: ui_in
        self.hist = {0: [], 1: []}           # value sampled by clock edge n

    async def start(self):
        d = self.dut
        for s in (d.run_strobe, d.wctl, d.rctl, d.addr, d.wdata, d.pin_ui_in, d.pin_uio_in,
                  d.pin_uio_out, d.pin_uio_oe, d.pin_uio_od):
            s.value = 0
        d.eng_rst_n.value = 0xF
        d.rst_n.value = 0
        cocotb.start_soon(Clock(d.clk, 20, unit="ns").start())
        for _ in range(3):
            await FallingEdge(d.clk)
        d.rst_n.value = 1

    async def tick(self, count=1):
        """One clock edge at a time; the pins of the edge go into the history."""
        for _ in range(count):
            self.hist[0].append(self.pins[0])
            self.hist[1].append(self.pins[1])
            await FallingEdge(self.dut.clk)
            self.n += 1

    def set(self, src, value):
        self.pins[src] = value
        (self.dut.pin_ui_in if src else self.dut.pin_uio_in).value = value

    async def write(self, index, value, eng=0):
        d = self.dut
        d.wctl.value, d.addr.value, d.wdata.value = 1 << eng, index << (8 * eng), value << (8 * eng)
        await self.tick()
        d.wctl.value = 0

    async def read(self, index, eng=0):
        d = self.dut
        d.rctl.value, d.addr.value = 1 << eng, index << (8 * eng)
        await Timer(1, "ns")
        got = (int(d.rdata.value) >> (8 * eng)) & 0xFF
        await self.tick()
        d.rctl.value = 0
        return got

    def peek(self, index):
        """Combinational read on engine 3's port, without a strobe."""
        self.dut.addr.value = index << 24

    async def wptr(self, b):
        lo = await self.read(BUFS[b]["wlo"])
        return (await self.read(BUFS[b]["whi"]) << 8) | lo

    async def words(self, b, start, count):
        r = BUFS[b]
        await self.write(r["rlo"], start & 0xFF)
        await self.write(r["rhi"], start >> 8)
        out = []
        for _ in range(count):
            await self.tick(5)
            hi = await self.read(r["hi"])
            out.append((hi << 8) | await self.read(r["lo"]))
        return out

    async def begin(self, b, mode, src, mask):
        r = BUFS[b]
        await self.write(r["cap"], 0)
        await self.tick(6)
        await self.write(r["wlo"], 0)
        await self.write(r["whi"], 0)
        await self.write(r["mask"], mask)
        await self.write(r["cap"], mode | (src << 2))

    async def end(self, b):
        """Let the pins rest, read OVF, stop; returns (ovf, words)."""
        await self.tick(16)
        status = await self.read(BUFS[b]["cap"])
        assert not status & 0x80, f"capture {b} still busy after 16 quiet cycles"
        await self.write(BUFS[b]["cap"], 0)
        await self.tick(4)
        return bool(status & 0x40), await self.wptr(b)


def truth(hist, first, mask):
    """[(edge number, pins, changed)] of the masked changes from clock edge `first` on."""
    out, prev = [], hist[first - 1]
    for n in range(first, len(hist)):
        if (hist[n] ^ prev) & mask:
            out.append((n, hist[n], (hist[n] ^ prev) & mask))
        prev = hist[n] if (hist[n] ^ prev) & mask else (prev & mask) | (hist[n] & ~mask & 0xFF)
    return out


def swap(w):
    return ((w & 0xFF) << 8) | (w >> 8)


async def measure_delay(t, b=1, src=0):
    """The constant between a pin change and its recorded time, from one lone change."""
    t.set(src, 0)
    await t.begin(b, 1, src, 0xFF)
    await t.tick(10)
    t.set(src, 0x01)
    n = t.n
    ovf, end = await t.end(b)
    assert (ovf, end) == (False, 2)
    delay = (swap((await t.words(b, 0, 1))[0]) - n) & 0xFFFF
    assert delay <= MAX_DELAY, f"recorded {delay} cycles after the change"
    return delay


@cocotb.test()
async def spaced_changes_are_recorded_exactly(dut):
    """Both captures at once, two sources, noise on the unmasked pins, across the pointer wrap."""
    t, rng = Bench(dut), random.Random(3901)
    await t.start()
    delay = await measure_delay(t)
    assert delay == await measure_delay(t, 2, 1), "the two captures have different delays"
    for mode, gap, count in ((1, 6, 560), (2, 2, 1100), (1, 4, 100)):
        masks = {1: rng.randrange(1, 256), 2: rng.randrange(1, 256)}
        for b, src in ((1, 0), (2, 1)):
            t.set(src, 0)
        await t.tick(6)
        for b, src in ((1, 0), (2, 1)):
            await t.begin(b, mode, src, masks[b])
        await t.tick(MAX_DELAY + 1)
        first, due = t.n, {0: 0, 1: 0}
        changes = {0: 0, 1: 0}
        while min(changes.values()) < count:
            for b, src in ((1, 0), (2, 1)):
                flip = rng.randrange(256) & ~masks[b]
                if t.n >= due[src] and changes[src] < count:
                    bits = [i for i in range(8) if masks[b] >> i & 1]
                    flip |= sum(1 << i for i in rng.sample(bits, rng.randint(1, len(bits))))
                    changes[src] += 1
                    due[src] = t.n + gap + rng.choice((0, 0, 1, 2, 7))
                t.set(src, t.pins[src] ^ flip)
            await t.tick()
        for b, src in ((1, 0), (2, 1)):
            t.set(src, t.pins[src])
        for b, src in ((1, 0), (2, 1)):
            want = truth(t.hist[src], first, masks[b])
            ovf, end = await t.end(b)
            size = 2 if mode == 1 else 1
            assert len(want) == count and end == (count * size) % 1024, (b, mode, len(want), end)
            assert not ovf, f"buffer {b}, mode {mode}: OVF with changes {gap} or more cycles apart"
            keep = min(count, 1024 // size)
            got = await t.words(b, (end - keep * size) % 1024, keep * size)
            for i, (n, pins, changed) in enumerate(want[-keep:]):
                if mode == 1:
                    rec = (swap(got[2 * i]), got[2 * i + 1] & 0xFF, (got[2 * i + 1] >> 8) & masks[b])
                    ref = ((n + delay) & 0xFFFF, changed, pins & masks[b])
                else:
                    rec = (got[i] & 0xFF, (got[i] >> 8) & masks[b])
                    ref = ((n + delay) & 0xFF, pins & masks[b])
                assert rec == ref, f"buffer {b}, mode {mode}, record {i}: {rec} != {ref}"


@cocotb.test()
async def dense_changes_never_lie_silently(dut):
    """Changes faster than the buffer: records stay true, and OVF is set if any is missing or late."""
    t, rng = Bench(dut), random.Random(3902)
    await t.start()
    delay = await measure_delay(t)
    lost = 0
    for trial in range(400):
        mode, b, src = rng.choice((1, 2)), rng.choice((1, 2)), rng.choice((0, 1))
        mask = rng.randrange(1, 256)
        t.set(src, rng.randrange(256))
        await t.tick(6)
        await t.begin(b, mode, src, mask)
        await t.tick(MAX_DELAY + 1)
        first = t.n
        for _ in range(rng.randint(2, 14)):
            t.set(src, t.pins[src] ^ (rng.randrange(256) if rng.random() < 0.7 else 1 << rng.randrange(8)))
            await t.tick(rng.choice((1, 1, 2, 3, 4, 6)))
        hist = t.hist[src]
        ovf, end = await t.end(b)
        want = truth(hist, first, mask)
        got = await t.words(b, 0, end)
        where = f"trial {trial}, buffer {b}, mode {mode}, mask {mask:#04x}"
        prev, recs = hist[first - 1] & mask, []
        if mode == 1:
            assert end % 2 == 0, f"{where}: half a record"
            for i in range(0, end, 2):
                recs.append((swap(got[i]), got[i + 1] >> 8 & mask, got[i + 1] & 0xFF))
        else:
            base = first
            for w in got:                    # unwrap the 8-bit time
                stamp = base + ((w & 0xFF) - base) % 256
                recs.append((stamp, w >> 8 & mask, None))
                base = stamp
        for stamp, pins, changed in recs:
            n = stamp - delay
            assert hist[n] & mask == pins, f"{where}: at {n} the pins were {hist[n] & mask:#04x}, recorded {pins:#04x}"
            assert pins != prev, f"{where}: a record without a change"
            assert changed in (None, pins ^ prev), f"{where}: wrong change mask"
            prev = pins
        assert prev == hist[-1] & mask, f"{where}: the resting state was never recorded"
        exact = [(n + delay, p & mask) for n, p, _ in want] == [r[:2] for r in recs]
        lost += not exact
        assert exact or ovf, f"{where}: {len(want)} changes, {len(recs)} records, OVF clear"
    assert lost > 50, "the stimulus was not dense enough to lose anything"


@cocotb.test()
async def stopping_leaves_whole_records(dut):
    """CAP_CFG = 0 at every phase after a change: never half a record, and the next run is aligned."""
    t = Bench(dut)
    await t.start()
    delay = await measure_delay(t)
    for b in (1, 2):
        for parity in (0, 1):
            for phase in range(12):
                t.set(0, 0)
                await t.tick(8)
                if t.n % 2 != parity:
                    await t.tick()
                await t.begin(b, 1, 0, 0xFF)
                await t.tick(MAX_DELAY + 1)
                t.set(0, 0x01)
                n = t.n
                await t.tick(phase)
                await t.write(BUFS[b]["cap"], 0)
                await t.tick(8)
                end = await t.wptr(b)
                assert end in (0, 2), f"buffer {b}, stopped {phase} cycles after a change: pointer {end}"
                if end:
                    w = await t.words(b, 0, 2)
                    assert (swap(w[0]), w[1]) == (n + delay & 0xFFFF, 0x0101), f"buffer {b}, phase {phase}: {w}"
                await t.write(BUFS[b]["cap"], 1)          # go on where it stopped
                await t.tick(MAX_DELAY + 1)
                t.set(0, 0x81)
                n = t.n
                ovf, end2 = await t.end(b)
                assert end2 == end + 2 and not ovf
                w = await t.words(b, end, 2)
                assert (swap(w[0]), w[1]) == (n + delay & 0xFFFF, 0x8180), f"buffer {b}, phase {phase}, next record: {w}"


@cocotb.test()
async def capture_ignores_changes_made_while_masked(dut):
    """Pins that moved before they were unmasked give no record and no OVF; the next real change does."""
    t, rng = Bench(dut), random.Random(3907)
    await t.start()
    delay = await measure_delay(t)
    for trial in range(80):
        b, src, mode, bit = rng.choice((1, 2)), rng.choice((0, 1)), rng.choice((1, 2)), 1 << rng.randrange(8)
        await t.begin(b, mode, src, 0xFF & ~bit)
        await t.tick(MAX_DELAY + 1)
        t.set(src, t.pins[src] ^ bit)
        await t.tick(rng.randint(5, 9))
        await t.write(BUFS[b]["mask"], 0xFF)
        await t.tick(8)
        assert await t.wptr(b) == 0, f"trial {trial}: a record of a change made while masked"
        t.set(src, t.pins[src] ^ bit)
        n = t.n
        ovf, end = await t.end(b)
        assert (ovf, end) == (False, 2 if mode == 1 else 1), f"trial {trial}: OVF {ovf}, pointer {end}"
        w = await t.words(b, 0, end)
        if mode == 1:
            assert (swap(w[0]), w[1]) == (n + delay & 0xFFFF, t.pins[src] << 8 | bit), f"trial {trial}: {w}"
        else:
            assert w[0] == t.pins[src] << 8 | (n + delay & 0xFF), f"trial {trial}: {w}"


@cocotb.test()
async def watch_reports_a_reply_only_inside_the_window(dut):
    """Random windows and replies; within 4 cycles of a limit either answer is accepted."""
    t, rng = Bench(dut), random.Random(3904)
    await t.start()
    seen = {"reply": 0, "timeout": 0}
    for trial in range(500):
        ps, src, freeze = rng.choice((0, 0, 1)), rng.choice((0, 1)), rng.choice((0, 1))
        reload, mask = rng.randint(1, 90 if ps == 0 else 6), 1 << rng.randrange(8)
        length = reload * (16 if ps else 1)
        level = rng.choice((0, 1))
        t.set(src, 0xFF if level else rng.randrange(256))
        await t.tick(6)
        await t.write(WATCH_CFG, 3)
        await t.write(WATCH_MASK, mask)
        await t.write(WATCH_LO, reload)
        await t.write(WATCH_HI, 0)
        await t.write(WATCH_CFG, ps | src << 2 | freeze << 4 | level << 5)
        armed_at = t.n
        when = rng.randint(0, length + 30) if rng.random() < 0.7 else None
        done = None
        for i in range(length + 40):
            if when == i:
                t.set(src, t.pins[src] ^ mask)
            elif rng.random() < 0.5:                      # noise on the pins that are not watched
                t.set(src, t.pins[src] ^ (rng.randrange(256) & ~mask))
            t.peek(WATCH_CFG)
            await Timer(1, "ns")
            armed = int(dut.rdata.value) >> 24 & 1
            await t.tick()
            if not armed and done is None:
                done = t.n - 1 - armed_at
        status = await t.read(WATCH_CFG)
        got, timed = status >> 1 & 1, status >> 2 & 1
        where = f"trial {trial}: window {length}, reply {when}, freeze {freeze}, status {status:#04x}, disarmed {done}"
        assert not status & 1 and got != timed, where
        if when is None or when > length + 4:
            assert timed and abs(done - length) <= 1, where
            seen["timeout"] += 1
        elif when < length - 4:
            assert got, where
            assert (done <= when + 5) if freeze else abs(done - length) <= 1, where
            seen["reply"] += 1
    assert min(seen.values()) > 100, seen


@cocotb.test()
async def watch_ignores_changes_made_while_masked(dut):
    """A pin that moved before firmware unmasked it is no reply; one that moves afterwards is."""
    t, rng = Bench(dut), random.Random(3906)
    await t.start()
    for trial in range(60):
        src, bit, after = rng.choice((0, 1)), 1 << rng.randrange(8), trial % 2
        await t.write(WATCH_CFG, 3)
        await t.write(WATCH_MASK, 0)
        await t.write(WATCH_LO, 200)
        await t.write(WATCH_HI, 0)
        await t.tick(6)
        await t.write(WATCH_CFG, src << 2)
        t.set(src, t.pins[src] ^ bit)
        await t.tick(rng.randint(5, 12))
        await t.write(WATCH_MASK, bit)
        await t.tick(6)
        if after:
            t.set(src, t.pins[src] ^ bit)
            await t.tick(6)
        got = await t.read(WATCH_CFG) >> 1 & 1
        assert got == after, f"trial {trial}: reply {got}, a change after unmasking: {after}"


@cocotb.test()
async def contend_ignores_our_own_delayed_output(dut):
    """Pads echo our output after 0 to 30 ns: no CONTEND. A pin held by somebody else: CONTEND."""
    t, rng = Bench(dut), random.Random(3905)
    await t.start()
    d = dut
    fight = {"mask": 0, "value": 0, "delay": 0}

    async def pads():
        """What is on the pads: ours if we push, the pull-up otherwise, unless somebody else drives."""
        while True:
            await ReadOnly()
            oe, out, od = int(d.pin_uio_oe.value), int(d.pin_uio_out.value), int(d.pin_uio_od.value)
            push = oe & (~od | ~out) & 0xFF
            line = (out & push) | (~push & 0xFF)
            line = (line & ~fight["mask"]) | (fight["value"] & fight["mask"])
            cocotb.start_soon(land(line, fight["delay"]))
            await Timer(5, "ns")

    async def land(line, delay):
        await Timer(delay + 1, "ns")
        d.pin_uio_in.value = line

    async def arm():
        await t.write(WATCH_CFG, 3)
        await t.write(WATCH_MASK, 0)
        await t.write(WATCH_LO, 0xFF)
        await t.write(WATCH_HI, 0xFF)
        await t.write(WATCH_CFG, 0)

    cocotb.start_soon(pads())
    for trial in range(120):
        fight.update(mask=0, delay=rng.choice((0, 3, 8, 14, 20, 26, 30)))
        d.pin_uio_oe.value, d.pin_uio_od.value = rng.randrange(256), rng.randrange(256)
        await t.tick(6)
        await arm()
        for _ in range(60):
            d.pin_uio_out.value = rng.randrange(256)
            if rng.random() < 0.1:
                d.pin_uio_oe.value = rng.randrange(256)
            await t.tick(rng.choice((1, 1, 2, 3, 5, 9)))
        status = await t.read(WATCH_CFG)
        assert not status & 8, f"trial {trial}: CONTEND from our own output, pad delay {fight['delay']} ns"
        bit = 1 << rng.randrange(8)
        out = rng.randrange(256)
        d.pin_uio_oe.value, d.pin_uio_od.value, d.pin_uio_out.value = 0xFF, 0xFF & ~bit, out
        await t.tick(6)
        await arm()
        fight.update(mask=0xFF, value=out ^ 0xFF)
        await t.tick(14)
        status = await t.read(WATCH_CFG)
        assert status & 8, f"trial {trial}: a pin held at the other level for 14 cycles is not reported"
        d.pin_uio_od.value = 0xFF                          # open drain is never contention
        fight.update(mask=0)
        await t.tick(6)
        await arm()
        fight.update(mask=0xFF, value=out ^ 0xFF)
        await t.tick(14)
        assert not await t.read(WATCH_CFG) & 8, f"trial {trial}: CONTEND on an open-drain pin"
