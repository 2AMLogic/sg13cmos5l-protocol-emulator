#!/usr/bin/env python3
"""How far off can the sender's timing be? (issue #886)

Board A plays each protocol of `follow_demo.py` with its bit time multiplied by a
scale. Board B is not told, and nothing on it changes: same classifier, same
programs, all at nominal timing. Each switch shows two separate things: whether
Board B names the protocol, and whether it still answers correctly.

    timing_sweep.py --build variants.json          every program, with its bit time from the ISA model
    timing_sweep.py --run-a /dev/ttyUSB0 --variants variants.json --seed 1 --reps 40 --out sweep.jsonl
    timing_sweep.py --sim --variants variants.json --cells uart:1.05,spi:0.5
    timing_sweep.py --report sweep.jsonl
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))

import follow_demo as F  # noqa: E402

#: nominal bit time in 20 ns cycles, as the ISA model measures it on the committed senders
NOMINAL = {"uart": 1302, "can": 400, "i2c": 515, "spi": 318, "ws2812": 58}
#: wide steps show where the name fails, fine ones where the answer fails; CAN resynchronises
#: only at the start of a frame, so its answers need the finest steps
WIDE = (0.25, 0.33, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 2.0, 3.0)
FINE = {"uart": (0.93, 0.94, 0.95, 0.96, 0.97, 0.98, 1.02, 1.03, 1.04, 1.05, 1.06, 1.07),
        "can": (0.98, 0.99, 0.9925, 0.995, 0.9975, 1.0025, 1.005, 1.0075, 1.01, 1.02),
        "i2c": (0.27, 0.3), "spi": (0.36, 0.42, 0.45), "ws2812": (2.25, 2.5, 2.75)}
#: `can_sender_step.asm`: cycles of bit time that each run of WAITs stands for, in file order
CAN_SPANS = (20, 300, 100, 300, 100, 100, 100, 100, 700, 100, 200, 20, 300, 400, 0, 400, 100, 400, 200)
#: `ws2812_sender.asm`: high and low part of a 1, then of a 0; the reset gap stays
WS_SPANS = (40, 22, 20, 42, 0)


def extra(span, d):
    """Cycles to add to `span` cycles; a CAN bit's 300 + 100 cycle parts add up to a whole bit's."""
    if span == 100:
        return round(400 * d) - round(300 * d)
    if span == 700:
        return round(400 * d) + round(300 * d)
    return round(span * d)


def stretch(text, spans, scale):
    """Lengthen each run of consecutive WAITs by its span's share of the new bit time."""
    out, run, k = [], 0, 0

    def flush():
        nonlocal run, k
        if run:
            n = run + extra(spans[k], round(scale - 1, 6))
            if n < 1:
                raise ValueError(f"too fast: wait {k} would be {n} cycles")
            out.extend(gen().wait(n))
            run, k = 0, k + 1

    for line in text.splitlines():
        code = line.split(";")[0].split()
        if code[:1] == ["WAIT"]:
            run += int(code[1], 0) + 1
        else:
            flush()
            out.append(line)
    flush()
    if k != len(spans):
        raise ValueError(f"{k} waits, {len(spans)} spans")
    return "\n".join(out) + "\n"


def gen():
    sys.path.insert(0, str(HERE / "firmware"))
    import gen_follow
    return gen_follow


def source(kind, scale):
    """Assembly of one sender with every bit time multiplied by about `scale`."""
    g = gen()
    target = NOMINAL[kind] * scale
    if kind == "can":
        return stretch(g.can_sender(), CAN_SPANS, scale)
    if kind == "ws2812":
        return stretch(g.ws2812_sender(), WS_SPANS, scale)
    name, parts, make = {"uart": ("UART_BIT", 1, lambda: g.uart(True)), "spi": ("SPI_HALF", 2, g.spi_sender),
                         "i2c": ("I2C_QUARTER", 4, g.i2c_sender)}[kind]
    old = getattr(g, name)
    try:
        setattr(g, name, old + round((target - NOMINAL[kind]) / parts))
        return make()
    finally:
        setattr(g, name, old)


def assemble(text):
    import asm
    try:
        p = asm.assemble_text(text)
    except asm.AsmError as e:
        raise ValueError(str(e)) from e
    if len(p.words) > 250:                     # can_sender_step keeps its data from 0xFA on
        raise ValueError(f"{len(p.words)} words do not fit")
    return list(p.words)


def bit_cycles(kind, words):
    """Bit time on the wire, measured on the ISA model with nobody answering."""
    sys.path.insert(0, str(ROOT / "verification"))
    from reference_models import isa
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "p.hex"
        path.write_text("\n".join(f"{w:04X}" for w in words) + "\n")
        keep = F.SENDERS[kind]
        F.SENDERS[kind] = (path,) + keep[1:]
        try:
            image = F.program(kind, 0x55)
        finally:
            F.SENDERS[kind] = keep
    m = isa.Machine(image)
    wire, bit = 0xF0, {"uart": 5, "can": 5, "i2c": 6, "spi": 7, "ws2812": 6}[kind]
    rises, edges, prev = [], [], 1
    for t in range(60_000):
        row = m.step(0, wire)
        wire = (0xF0 & ~row.uio_oe | row.uio_out & row.uio_oe) & 0xF0
        level = wire >> bit & 1
        if level != prev:
            edges.append(t)
            if level:
                rises.append(t)
            prev = level
    gaps = [b - a for a, b in zip(edges, edges[1:])] if kind in ("uart", "can") else [b - a for a, b in zip(rises, rises[1:])]
    if kind == "ws2812":                       # a 1 and a 0 differ by a few cycles: the mean of one frame
        return round(sum(gaps[1:23]) / 22)
    return min(gaps[1:])


def build(path):
    out = {}
    for kind in NOMINAL:
        for s in sorted(WIDE + FINE[kind]):
            try:
                words = assemble(source(kind, s))
            except ValueError as e:
                print(f"{kind:7} {s:6.4f}  left out: {e}")
                continue
            got = bit_cycles(kind, words)
            out[f"{kind}:{s:g}"] = dict(kind=kind, scale=s, bit_cycles=got, real_scale=round(got / NOMINAL[kind], 4), words=words)
            print(f"{kind:7} {s:6.4f}  {got:5} cycles/bit = {got / NOMINAL[kind]:.4f}, {50e6 / got / 1e3:8.1f} kbit/s, {len(words)} words")
    committed = {k: F.runner.parse_hex_words(F.SENDERS[k][0]) for k in NOMINAL}
    for k, w in committed.items():
        if list(w) != out[f"{k}:1"]["words"]:
            raise SystemExit(f"{k} at scale 1 is not the committed program")
    path.write_text(json.dumps(out) + "\n")


def order(cells, reps, seed):
    """Every cell `reps` times, at random, the same protocol never twice in a row."""
    rng, left, out, prev = random.Random(seed), {c: reps for c in cells}, [], None
    while any(left.values()):
        load = {}
        for c, n in left.items():
            load[c.split(":")[0]] = load.get(c.split(":")[0], 0) + n
        total = sum(load.values())
        must = [k for k, n in load.items() if 2 * n > total and k != prev]
        pool = [c for c, n in left.items() for _ in range(n) if c.split(":")[0] != prev and (not must or c.split(":")[0] in must)]
        if not pool:
            raise ValueError("cannot avoid a repeat")
        c = rng.choice(pool)
        left[c] -= 1
        prev = c.split(":")[0]
        out.append(c)
    return out


class Variants:
    """Makes `follow_demo` play a scaled program under the protocol's own name."""

    def __init__(self, path):
        self.v, self.dir = json.loads(Path(path).read_text()), tempfile.TemporaryDirectory()
        for c, d in self.v.items():
            (Path(self.dir.name) / c.replace(":", "_")).write_text("\n".join(f"{w:04X}" for w in d["words"]) + "\n")
        self.base = dict(F.SENDERS)

    def start(self, cell, value):
        kind = self.v[cell]["kind"]
        F.SENDERS[kind] = (Path(self.dir.name) / cell.replace(":", "_"),) + self.base[kind][1:]
        return F.slot_start(kind, value)


def run_a(port, var, cells, seed, mean_s, out, meta):
    link = F.Link(port)
    link.all(F.a_setup())
    rng, first, status = random.Random(f"{seed}/interval"), F.values(seed, len(cells)), None
    stamp = lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())  # noqa: E731
    with open(out, "w", encoding="utf-8") as f:
        def put(**r):
            f.write(json.dumps(r) + "\n")
            f.flush()
        put(type="header", seed=seed, count=len(cells), mean_slot_s=mean_s, platform="fpga", is_silicon=False, clock_ns=20, link_ns=F.LINK_NS, started=stamp(), **meta)
        before, switch = var.start(cells[0], first[0])
        link.all(before)
        for i, cell in enumerate(cells):
            kind, t0 = cell.split(":")[0], time.monotonic()
            rsp = link.all(switch)
            F.C.check_exec_started(rsp[-1], board="A", expected_crc=int.from_bytes(switch[-1][0][3:5], "big"))
            length = mean_s * rng.uniform(0.75, 1.25)
            time.sleep(max(0, t0 + length / 2 - time.monotonic()))
            half = F.decode_status(link.all(F.SLOT_END)[0])
            if i + 1 < len(cells):
                before, switch = var.start(cells[i + 1], first[i + 1])
                link.all(before)
            time.sleep(max(0, t0 + length - time.monotonic()))
            raw = link.log()
            counts = F.decode_status(link.all(F.SLOT_END)[0])
            row = F.analyse(kind, F.decode_log(raw), counts, status)
            status = row["last_status"]
            put(type="slot", slot=i, cell=cell, kind=kind, host_retries=link.retries, first_value=first[i], length_s=round(length, 3), **counts,
                good_second_half=counts["good"] - half["good"], bad_second_half=counts["bad"] - half["bad"], log=raw[4:-1].hex())
            print(i, cell, F.show(row), flush=True)
        link.all([(bytes([0xA5, F.CMD_MARKER, F.LANES | F.MUTE | F.HOLD_RESET]), 4)])
        put(type="end", slots=len(cells), ended=stamp())


def run_sim(var, cells, slot_ms):
    """The same slots with both boards in RTL simulation."""
    todo, keep = iter(cells), F.slot_start
    F.slot_start = lambda kind, value: patched(next(todo), value)

    def patched(cell, value):
        F.slot_start = keep
        try:
            return var.start(cell, value)
        finally:
            F.slot_start = lambda kind, value: patched(next(todo), value)
    twice = [c for c in cells] * 2                # run_sim builds the script, then walks it again
    todo = iter(twice)
    try:
        return F.run_sim([c.split(":")[0] for c in cells], slot_ms)
    finally:
        F.slot_start = keep


def rows_of(paths):
    """Slots recomputed from the raw logs, damaged status readings taken out."""
    rows = []
    for p in paths:
        status = None
        for line in open(p, encoding="utf-8"):
            r = json.loads(line)
            if r["type"] != "slot":
                continue
            raw = bytes.fromhex(r["log"])
            n = len(raw) // 5
            body, x = bytes([n >> 8, n & 255]) + raw, 0
            for b in body:
                x ^= b
            ev, damaged = F.split_damaged(F.decode_log(b"\x5a\xb0" + body + bytes([x])))
            a = F.analyse(r["kind"], ev, {k: r[k] for k in ("good", "bad", "link_errors")}, status)
            status = a["last_status"]
            a.update(cell=r["cell"], damaged=len(damaged), good2=r["good_second_half"], bad2=r["bad_second_half"], length_s=r["length_s"])
            rows.append(a)
    return rows


def upper95(bad, n):
    """One-sided exact 95 % upper bound on a rate, in percent."""
    from math import comb
    lo, hi = bad / n, 1.0
    for _ in range(60):
        p = (lo + hi) / 2
        if sum(comb(n, k) * p**k * (1 - p)**(n - k) for k in range(bad + 1)) > 0.05:
            lo = p
        else:
            hi = p
    return 100 * hi


def report(paths, variants):
    v, rows = json.loads(Path(variants).read_text()), rows_of(paths)
    ms = lambda x: "-" if x is None else f"{x / 1e6:.2f}"  # noqa: E731
    out = [f"Slots {len(rows)}, damaged status readings {sum(r['damaged'] for r in rows)}, link errors {sum(r['link_errors'] for r in rows)}", "",
           "| Protocol | Bit time, % of nominal | kbit/s | Switches | Named | Not named | Switches with a wrong name | Dropped after naming | Name, ms: median / 95% / worst | Slots answered | Replies right / failed, second half | Right, % |",
           "|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---|---:|"]
    for cell, d in sorted(v.items(), key=lambda t: (list(NOMINAL).index(t[1]["kind"]), t[1]["scale"])):
        q = [r for r in rows if r["cell"] == cell]
        if not q:
            continue
        new = [r for r in q if r["held"] != d["kind"]]
        acc = [r["accept_ns"] for r in new if r["accept_ns"] is not None]
        g, b = sum(r["good2"] for r in q), sum(r["bad2"] for r in q)
        reply = F.SENDERS[d["kind"]][2]
        out.append(f"| {d['kind']} | {100 * d['real_scale']:.2f} | {50e3 / d['bit_cycles']:.1f} | {len(new)} | {len(acc)} | {len(new) - len(acc)} | {sum(bool(r['wrong']) for r in new)} | "
                   f"{sum(r['dropped'] for r in q)} | {ms(F.pct(acc, 50))} / {ms(F.pct(acc, 95))} / {ms(max(acc, default=None))} | "
                   + (f"{sum(r['talk_ns'] is not None for r in q)} | {g} / {b} | {100 * g / max(1, g + b):.2f} |" if reply else "one way | - | - |"))
    n, miss, wrong = len(rows), sum(r["held"] != r["kind"] and r["accept_ns"] is None for r in rows), sum(bool(r["wrong"]) for r in rows)
    out += ["", f"All cells: {n} switches, {miss} not named, {wrong} with a wrong name (one-sided 95 % upper bounds {upper95(miss, n):.3f} % and {upper95(wrong, n):.3f} %)."]
    seen = {}
    for r in rows:
        for w in r["wrong"]:
            seen[(r["cell"], w)] = seen.get((r["cell"], w), 0) + 1
    out += ["Wrong names (cell, name): " + (", ".join(f"{c} as {w} x{k}" for (c, w), k in sorted(seen.items())) or "none")]
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--build", type=Path)
    ap.add_argument("--variants", type=Path)
    ap.add_argument("--run-a", metavar="PORT")
    ap.add_argument("--sim", action="store_true")
    ap.add_argument("--report", nargs="+", type=Path)
    ap.add_argument("--cells", help="comma-separated kind:scale; for --run-a the set to draw from (default all)")
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--slot-s", type=float, default=1.0)
    ap.add_argument("--slot-ms", type=float, default=25)
    ap.add_argument("--meta", type=json.loads, default={})
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    if a.build:
        return build(a.build)
    if not a.variants:
        ap.error("--variants is needed")
    if a.report:
        text = report(a.report, a.variants)
        print(text)
        if a.out:
            a.out.write_text(text)
        return None
    var = Variants(a.variants)
    cells = a.cells.split(",") if a.cells else list(var.v)
    if a.sim:
        for c, r in zip(cells, run_sim(var, cells, a.slot_ms)):
            print(f"{c:12}", F.show(r))
        return None
    if a.run_a and a.out:
        return run_a(a.run_a, var, order(cells, a.reps, a.seed), a.seed, a.slot_s, a.out, a.meta)
    return ap.error("nothing to do")


if __name__ == "__main__":
    main()
