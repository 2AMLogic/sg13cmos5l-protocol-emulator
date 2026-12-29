#!/usr/bin/env python3
"""Clock difference between two linked boards, from each board's own event log.

    clock_diff.py <port A> <port B> [--seconds 4] [--out result.json]
    clock_diff.py --sim          (Board B's clock is 1000 ppm fast there)

Board B runs clock_beacon.hex, which toggles a status bit every N of its cycles,
and Board A's log times the toggles with its own clock. Then the roles swap.
T_AB = N * fA / fB and T_BA = N * fB / fA, so fB / fA = sqrt(T_BA / T_AB): N and
the fixed link delay cancel. Log resolution 20 ns; the link adds up to 20 ns.
"""
import argparse
import json
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import follow_demo as F  # noqa: E402

BEACON = F.FW / "clock_beacon.hex"
QUIET = F.LANES | F.MUTE


def beacon_cmds():
    words = F.runner.parse_hex_words(BEACON)
    crc = F.runner.compute_pm_crc(words)
    return [(F.C.encode_ping(), 8), (F.C.encode_soft_reset(True), 3), (bytes([0xA5, F.CMD_SET_LINK, 3]), 3),
            (F.C.encode_set_bench(QUIET), 3), (F.C.encode_stage_prog(words), 6), (F.C.encode_exec(crc, 0, hold_reset_after=False), 7)]


LISTEN = [(F.C.encode_ping(), 8), (F.C.encode_soft_reset(True), 3), (F.C.encode_set_bench(QUIET), 3),
          (bytes([0xA5, F.CMD_SET_LINK, 3]), 3)]
MARK = [(bytes([0xA5, F.CMD_MARKER, QUIET | F.HOLD_RESET]), 4)]


def period(raw):
    """Mean toggle period in the listener's clock cycles, and the worst single deviation."""
    ev, t, last = F.decode_log(raw), [], None
    for when, _, status in ev[1:]:
        if status != last and status in (0, 1):
            t.append(when / 20)
            last = status
    t = t[1:]
    if len(t) < 3:
        raise RuntimeError(f"only {len(t)} toggles logged")
    p = (t[-1] - t[0]) / (len(t) - 1)
    return p, len(t) - 1, max(abs(x - (t[0] + i * p)) for i, x in enumerate(t))


def measure(a, b, seconds):
    out = {}
    for name, listener, beacon in (("B_seen_by_A", a, b), ("A_seen_by_B", b, a)):
        listener.all(LISTEN)
        beacon.all(beacon_cmds())
        listener.all(MARK)
        time.sleep(seconds)
        p, n, dev = period(listener.log())
        out[name] = dict(period_cycles=p, periods=n, worst_deviation_cycles=round(dev, 3))
        beacon.all(LISTEN)
    return out


def result(m):
    ab, ba = m["B_seen_by_A"], m["A_seen_by_B"]
    ppm = (math.sqrt(ba["period_cycles"] / ab["period_cycles"]) - 1) * 1e6
    res = max(2 * x["worst_deviation_cycles"] / (x["periods"] * x["period_cycles"]) for x in (ab, ba)) * 1e6
    return dict(**m, board_b_minus_board_a_ppm=round(ppm, 3), resolution_ppm=round(res, 4))


def simulate():
    lines, order = ["W 01"], []

    def send(board, cmds):
        for cmd, n in cmds:
            lines.extend(f"{board.upper()} {x:02x}" for x in cmd)
            lines.append(f"{board} {n}")
            order.append((board, n))

    for listener, beacon in (("a", "b"), ("b", "a")):
        send(listener, LISTEN)
        send(beacon, beacon_cmds())
        send(listener, MARK)
        lines.append("D 2500000")
        lines.extend(f"{listener.upper()} {x:02x}" for x in F.C.encode_read_trace(0, 2048))
        lines.append("X" if listener == "a" else "Y")
        order.append((listener, "trace"))
        send(beacon, LISTEN)
    cur = dict(zip("ab", F.runner._run_twoboard_iverilog_script(lines)))
    m = {}
    for board, n in order:
        if n == "trace":
            head = cur[board].take(4)
            p, k, dev = period(head + cur[board].take(5 * int.from_bytes(head[2:4], "big") + 1))
            m["B_seen_by_A" if board == "a" else "A_seen_by_B"] = dict(period_cycles=p, periods=k, worst_deviation_cycles=round(dev, 3))
        else:
            cur[board].take(n)
    return m


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ports", nargs="*")
    ap.add_argument("--sim", action="store_true")
    ap.add_argument("--seconds", type=float, default=4)
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    if args.sim:
        res = result(simulate())
    elif len(args.ports) == 2:
        res = result(measure(F.Link(args.ports[0]), F.Link(args.ports[1]), args.seconds))
    else:
        ap.error("two ports or --sim")
    text = json.dumps(res, indent=1)
    print(text)
    if args.out:
        args.out.write_text(text + "\n")
