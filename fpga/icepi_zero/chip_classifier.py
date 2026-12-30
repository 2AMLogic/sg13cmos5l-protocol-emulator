#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""The on-chip classifier of DR 0037 on two boards.

Board A plays the five protocols with the bit times of `timing_sweep.py`; Board B
runs `firmware/asm/classifier/listen.asm` and the three classifier programs and
sees only the wires. Before each signal Board A is silent for longer than the
17 ms after which Board B starts over, so every signal is a fresh decision. Times
come from Board A's event log.

    chip_classifier.py --setup-b /dev/ttyUSB0
    chip_classifier.py --run-a /dev/ttyUSB0 --variants variants.json --seed 1 --reps 40 --out run.jsonl
    chip_classifier.py --sim --variants variants.json --cells uart:1.0,spi:0.5
    chip_classifier.py --report run.jsonl --variants variants.json

The link between the boards repeats the four lanes in 480 ns frames, too coarse
for WS2812. With --raw (both boards) the wire carries lane 2 itself, and only
WS2812, which uses no other lane, is played.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import follow_demo as F  # noqa: E402
import timing_sweep as T  # noqa: E402

C, R = F.C, F.runner
IMAGES = ("classifier_listen", "edge_capture", "classifier_measure", "classifier_decide")
MUTE = (bytes([0xA5, F.CMD_MARKER, F.LANES | F.MUTE | F.HOLD_RESET]), 4)
SILENCE_S = 0.030
UNKNOWN = 7


def b_setup(raw=False):
    words = {i: R.parse_hex_words(F.BUILD / f"{n}.hex") for i, n in enumerate(IMAGES)}
    cmds = [(C.encode_ping(), 8), (C.encode_soft_reset(True), 3), (bytes([0xA5, F.CMD_SET_LINK, 0x0B if raw else 3]), 3),
            (C.encode_set_bench(F.LANES | F.DIRECT), 3), (C.encode_set_cfg(0, 0, 0xFF), 5)]
    cmds += [(C.encode_stage_bank(i, w, clear_others=i == 0), 7) for i, w in words.items()]
    return [*cmds, (C.encode_exec(R.compute_multibank_pm_crc(words), 0), 7)]


def a_setup(raw=False):
    cmds = F.a_setup()
    return [(bytes([0xA5, F.CMD_SET_LINK, 7]), n) if raw and c[1] == F.CMD_SET_LINK else (c, n) for c, n in cmds]


def setup_b(port, raw=False):
    link = F.Link(port)
    rsp = link.all(b_setup(raw))
    status, crc, _ = C.decode_exec(rsp[-1])
    want = int.from_bytes(b_setup()[-1][0][3:5], "big")
    if crc != want:
        raise RuntimeError(f"Board B loaded CRC 0x{crc:04x}, wanted 0x{want:04x} (status 0x{status:02x})")
    print(json.dumps({"board_b": "running", "pm_crc": f"0x{crc:04x}"}))


def run_a(port, var, cells, seed, run_s, out, meta, raw=False):
    link = F.Link(port)
    link.all(a_setup(raw))
    first = F.values(seed, len(cells))
    stamp = lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())  # noqa: E731
    with open(out, "w", encoding="utf-8") as f:
        def put(**r):
            f.write(json.dumps(r) + "\n")
        put(type="header", seed=seed, count=len(cells), run_s=run_s, silence_s=SILENCE_S, raw_lane=raw, platform="fpga", is_silicon=False,
            clock_ns=20, link_ns=F.LINK_NS, started=stamp(), **meta)
        for i, cell in enumerate(cells):
            before, switch = var.start(cell, first[i])
            link.all([MUTE])
            t0 = time.monotonic()
            link.all(before)
            time.sleep(max(0, t0 + SILENCE_S - time.monotonic()))
            rsp = link.all(switch)
            C.check_exec_started(rsp[-1], board="A", expected_crc=int.from_bytes(switch[-1][0][3:5], "big"))
            time.sleep(run_s)
            wire_reply = link.log()
            observed = answer(wire_reply)   # validate even the final read attempt before archiving
            put(type="signal", n=i, cell=cell, link_errors=F.decode_status(link.all(F.SLOT_END)[0])["link_errors"],
                log_reply=wire_reply.hex())
            if i % 100 == 0:
                f.flush()
                print(i, cell, observed, flush=True)
        link.all([MUTE])
        put(type="end", signals=len(cells), ended=stamp())


def order(cells, reps, seed):
    if len({c.split(":")[0] for c in cells}) > 1:
        return T.order(cells, reps, seed)
    out = [c for c in cells for _ in range(reps)]
    random.Random(seed).shuffle(out)
    return out


def answer(raw):
    """(first name, ns from the first edge, status at the start, later names) from a log reply."""
    ev, _ = F.split_damaged(F.decode_log(raw))
    if not ev or not ev[0][1] & 8:
        raise RuntimeError("log does not start with the marker")
    first = next((t for t, f, _ in ev if f & 4), None)
    names, prev = [], ev[0][2] & 7
    for t, _, s in ev:
        if s & 7 != prev:
            prev = s & 7
            names.append((None if first is None else t - F.LINK_NS - first, prev))
    name, ns = (names[0][1], names[0][0]) if names else (0, None)
    return "unknown" if name == UNKNOWN else F.NAMES.get(name, "?"), ns, ev[0][2] & 7, [n for _, n in names[1:]]


def rows(paths, *, allow_legacy_payload=False):
    for p in paths:
        for line in Path(p).read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if r["type"] == "signal":
                if "log_reply" in r:
                    wire_reply = bytes.fromhex(r["log_reply"])
                elif allow_legacy_payload:
                    # Historical archives discarded the wire checksum. Recount
                    # their saved readings only when explicitly requested.
                    payload = bytes.fromhex(r["log"])
                    body, x = (len(payload) // 5).to_bytes(2, "big") + payload, 0
                    for b in body:
                        x ^= b
                    wire_reply = b"\x5a\xb0" + body + bytes([x])
                else:
                    raise RuntimeError(f"{p}: signal {r['n']} lacks its original READ_TRACE reply; "
                                       "use --legacy-payload to recount an old archive")
                yield r, answer(wire_reply)


def report(paths, var, *, allow_legacy_payload=False):
    q = {}
    for r, a in rows(paths, allow_legacy_payload=allow_legacy_payload):
        q.setdefault(r["cell"], []).append((r, a))
    everything = [x for v in q.values() for x in v]
    kind = lambda r: r["cell"].split(":")[0]  # noqa: E731
    right = [a for r, a in everything if a[0] == kind(r)]
    wrong = [a for r, a in everything if a[0] not in (None, "unknown", kind(r))]
    out = [f"Signals {len(everything)}, named {len(right)}, wrong name {len(wrong)}, unknown {sum(a[0] == 'unknown' for _, a in everything)}, "
           f"no answer {sum(a[0] is None for _, a in everything)}; a name still held at the start {sum(a[2] != 0 for _, a in everything)}, "
           f"a second answer {sum(bool(a[3]) for _, a in everything)}, link errors {sum(r['link_errors'] for r, _ in everything)}", "",
           "| Protocol | Bit time, % of nominal | kbit/s | Signals | Named | Wrong | Unknown | No answer | Time to name, us: median / worst |",
           "|---|---:|---:|---:|---:|---:|---:|---:|---|"]
    for cell, d in sorted(var.v.items(), key=lambda t: (list(T.NOMINAL).index(t[1]["kind"]), t[1]["scale"])):
        if cell not in q:
            continue
        a = [x for _, x in q[cell]]
        ns = [x[1] / 1000 for x in a if x[0] == d["kind"]]
        out.append(f"| {d['kind']} | {100 * d['real_scale']:.2f} | {50e3 / d['bit_cycles']:.1f} | {len(a)} | {len(ns)} | "
                   f"{sum(x[0] not in (None, 'unknown', d['kind']) for x in a)} | {sum(x[0] == 'unknown' for x in a)} | {sum(x[0] is None for x in a)} | "
                   + (f"{statistics.median(ns):.0f} / {max(ns):.0f} |" if ns else "- |"))
    legacy = sum("log_reply" not in r for r, _ in everything)
    if legacy:
        out += ["", f"Historical recount: {legacy} signals lack the original wire checksum; "
                    "their transport integrity cannot be verified."]
    return "\n".join(out)


def run_sim(var, cells, ms, raw=False):
    """Both boards in RTL simulation; the first signal of a run follows Board B's load."""
    lines, take = ["W 01"], {"a": [], "b": []}

    def send(board, cmds):
        for cmd, n in cmds:
            lines.extend(f"{board.upper()} {x:02x}" for x in cmd)
            lines.append(f"{board} {n}")
            take[board].append(n)

    send("a", a_setup(raw))
    send("b", b_setup(raw))
    lines.append("D 1000000")
    for i, cell in enumerate(cells):
        before, switch = var.start(cell, F.values(1, len(cells))[i])
        send("a", [MUTE, *before])
        lines.append("D 1000000" if i else "D 1000")
        send("a", switch)
        lines.append(f"D {int(ms * 50_000)}")
        lines.extend(f"A {x:02x}" for x in C.encode_read_trace(0, 2048))
        lines.append("X")
        take["a"].append(None)
    cur, _ = R._run_twoboard_iverilog_script(lines)
    for n in take["a"]:
        if n is None:
            head = cur.take(4)
            yield answer(head + cur.take(5 * int.from_bytes(head[2:4], "big") + 1))
        else:
            cur.take(n)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--setup-b", metavar="PORT")
    ap.add_argument("--run-a", metavar="PORT")
    ap.add_argument("--sim", action="store_true")
    ap.add_argument("--report", nargs="+", type=Path)
    ap.add_argument("--legacy-payload", action="store_true", help="recount historical payload-only logs with an integrity caveat")
    ap.add_argument("--variants", type=Path)
    ap.add_argument("--raw", action="store_true")
    ap.add_argument("--cells", help="comma-separated kind:scale (default all)")
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--run-s", type=float, default=0.030, help="how long each signal plays")
    ap.add_argument("--ms", type=float, default=3, help="the same in simulation")
    ap.add_argument("--meta", type=json.loads, default={})
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    if a.setup_b:
        return setup_b(a.setup_b, a.raw)
    if not a.variants:
        ap.error("--variants is needed")
    var = T.Variants(a.variants)
    cells = a.cells.split(",") if a.cells else [c for c, d in var.v.items() if d["kind"] == "ws2812" or not a.raw]
    if a.report:
        print(report(a.report, var, allow_legacy_payload=a.legacy_payload))
    elif a.sim:
        for cell, x in zip(cells, run_sim(var, cells, a.ms, a.raw)):
            print(cell, x)
    elif a.run_a and a.out:
        run_a(a.run_a, var, order(cells, a.reps, a.seed), a.seed, a.run_s, a.out, a.meta, a.raw)
    else:
        ap.error("nothing to do")
    return None


if __name__ == "__main__":
    main()
