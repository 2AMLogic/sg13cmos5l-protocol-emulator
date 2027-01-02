#!/usr/bin/env python3
"""Two-board follow demo over the two CAN jumpers (issues #874 and #886).

Board A switches protocol at random. Board B is told nothing: it names what it
hears, drops it when it changes, loads the matching program and answers. Every
time comes from Board A's event log, one 20 ns clock. Board B's status reaches
that log over the same wire, `LINK_NS` after it happens.

    follow_demo.py --sim --slots uart,can,i2c,spi --slot-ms 8
    follow_demo.py --setup-b /dev/ttyUSB0                 on Board B's host, once
    follow_demo.py --run-a /dev/ttyUSB0 --seed 1 --count 1000 --slot-s 10 --out run.jsonl
    follow_demo.py --report run.jsonl
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path[:0] = [str(HERE), str(ROOT / "firmware" / "tools")]

import mkflash  # noqa: E402
import run_icepi_zero as runner  # noqa: E402

C = runner.HostBridgeCodec
FW, BUILD = HERE / "firmware", ROOT / "firmware" / "build"
CMD_MARKER, CMD_SET_LINK, CMD_LOG_STATUS = 0x05, 0x06, 0x07
LANES, FLASH = 0x08, 0x02
DIRECT, UART_CROSS, CAN_SHARED, MUTE = 0x00, 0x10, 0x20, 0x30
HOLD_RESET = 0x40
LINK_NS = 533                 # lane_link.v: fixed delay, +-10 ns (tb_lane_link.v)
NAMES = {0: None, 2: "uart", 3: "ws2812", 4: "can", 5: "i2c", 6: "spi"}
#: what Board A plays: program, lane mapping, whether the protocol has a reply
SENDERS = {
    "uart": (FW / "uart_sender_38400.hex", UART_CROSS, True),
    "can": (FW / "can_sender_step.hex", CAN_SHARED, True),
    "i2c": (FW / "i2c_sender.hex", DIRECT, True),
    "spi": (FW / "spi_sender.hex", DIRECT, True),
    "ws2812": (FW / "ws2812_sender.hex", DIRECT, False),
    "noise": (FW / "board_a_noise.hex", UART_CROSS, None),
    "silence": (None, MUTE, None),
}
#: Board B's flash: slot -> image (slot number = the classifier's answer byte)
FLASH_SLOTS = {
    0: FW / "follower.hex",
    1: BUILD / "classify_rules.hex",
    2: FW / "uart_peer_38400.hex",
    4: BUILD / "can_peer.hex",
    5: FW / "i2c_target_one_byte.hex",
    6: BUILD / "spi_device_mode0.hex",
    7: FW / "classify_rules_no_w1.hex",
}


def flash_image() -> bytes:
    out = bytearray(b"\xff" * 8192)
    for slot, path in FLASH_SLOTS.items():
        words = runner.parse_hex_words(path)
        img = mkflash.build(words) if slot == 0 else mkflash.build_image(words)
        out[1024 * slot:1024 * slot + len(img)] = img
    return bytes(out)


def b_setup():
    """(command, reply length) pairs; the last one starts Board B's cold boot."""
    img = flash_image()
    cmds = [(C.encode_ping(), 8), (C.encode_soft_reset(True), 3), (bytes([0xA5, CMD_SET_LINK, 3]), 3),
            (C.encode_set_bench(LANES | FLASH | DIRECT), 3), (C.encode_set_cfg(0, 0x20, 0xFF), 5)]
    for a in range(0, len(img), 1024):
        cmds.append((C.encode_stage_flash(a, img[a:a + 1024]), 6))
    cmds.append((C.encode_exec(0, 0, serial_load=False, check_crc=False, run_capture=False, hold_reset_after=False), 7))
    return cmds


def a_setup():
    return [(C.encode_ping(), 8), (C.encode_soft_reset(True), 3), (C.encode_set_bench(LANES | MUTE), 3),
            (bytes([0xA5, CMD_SET_LINK, 3]), 3)]


def program(kind, value):
    """Board A's program with `value` as the first byte of the conversation."""
    words = list(runner.parse_hex_words(SENDERS[kind][0]))
    if kind == "can":              # header chunks and value where can_sender.asm keeps them
        if len(words) > 250:
            raise RuntimeError("can_sender_step overlaps its data")
        words += [0] * (256 - len(words))
        words[0xFA], words[0xFB], words[0xFF] = 0x1008, 0x2003, value << 8
    elif kind in ("uart", "i2c", "spi"):
        k = words.index(0x1000)    # LDI R0, 0x00: the first value
        words[k] |= value if kind == "uart" else value & 0x7F
    return words


def slot_start(kind, value):
    """(before the switch, the switch): staging the program first keeps the gap short."""
    path, mux, _ = SENDERS[kind]
    marker = (bytes([0xA5, CMD_MARKER, LANES | mux | HOLD_RESET]), 4)
    if path is None:
        return [], [marker]
    words = program(kind, value)
    crc = runner.compute_pm_crc(words)
    return [(C.encode_stage_prog(words), 6)], [marker, (C.encode_exec(crc, 0, hold_reset_after=False), 7)]


SLOT_END = [(bytes([0xA5, CMD_LOG_STATUS]), 8)]      # then READ_TRACE


def decode_status(rsp):
    if rsp[:2] != b"\x5a\x87":
        raise RuntimeError(f"bad log status {rsp.hex()}")
    return dict(good=int.from_bytes(rsp[2:5], "big"), bad=int.from_bytes(rsp[5:7], "big"), link_errors=rsp[7])


def log_records(raw):
    """Check a READ_TRACE reply before interpreting either event layout."""
    if raw[:2] != b"\x5a\xb0":
        raise RuntimeError(f"bad log header {raw[:4].hex()}")
    n = int.from_bytes(raw[2:4], "big")
    x = 0
    for b in raw[2:4 + 5 * n]:
        x ^= b
    if len(raw) != 5 + 5 * n or x != raw[-1]:
        raise RuntimeError("log reply damaged")
    return [raw[4 + 5 * i:9 + 5 * i] for i in range(n)]


def decode_log(raw):
    """[(time ns, flags, peer status)] from a READ_TRACE reply."""
    ev, wrap, last = [], 0, None
    for r in log_records(raw):
        t = int.from_bytes(r[:4], "big")
        if last is not None and t < last:
            wrap += 1 << 32
        last = t
        ev.append(((t + wrap) * 20, r[4] >> 4, r[4] & 15))
    return ev


def split_damaged(ev, limit_ns=20_000):
    """Take out status readings that go back to the status before them within 20 us.

    Board B cannot do that: a name is taken only after four classifier answers, some
    85 us each. It is a damaged status frame that passed the parity bit, put right by
    the next refresh. Returns (events, [(time, damaged, true status)]).
    """
    runs = []
    for i, e in enumerate(ev):
        if not runs or e[2] != runs[-1][1]:
            runs.append([i, e[2]])
    out, damaged = list(ev), []
    for a, b, c in zip(runs, runs[1:], runs[2:]):
        if a[1] == c[1] and ev[c[0]][0] - ev[b[0]][0] <= limit_ns:
            damaged.append((ev[b[0]][0], b[1], a[1]))
            for i in range(b[0], c[0]):
                out[i] = (ev[i][0], ev[i][1], a[1])
    return out, damaged


def analyse(kind, ev, counts, prev_status=None):
    """One slot. `prev_status` is Board B's status at the end of the slot before;
    a change between that read and this marker is reported in `between`.
 Times in ns from the first edge of the new protocol on the wire.

    `held` is the name Board B already had. `reject` is when that name is
    dropped; `accept` the first correct name; `talk` the first correct reply.
    """
    if not ev or not ev[0][1] & 8:
        raise RuntimeError("log does not start with the switch marker")
    first = next((t for t, f, _ in ev if f & 4), None)
    zero = first if first is not None else ev[0][0]
    names, prev = [], NAMES.get(ev[0][2] & 7, "?")
    between = None if prev_status is None or (prev_status ^ ev[0][2]) & 7 == 0 else [NAMES.get(prev_status & 7), prev]
    held = prev
    for t, _, s in ev:
        n = NAMES.get(s & 7, "?")
        if n != prev:
            # what Board B decided reaches this log one link delay later; so does what it heard
            names.append((t - LINK_NS - zero, n))
            prev = n
    r = dict(kind=kind, held=held, names=names, last_status=ev[-1][2], between=between, first_edge_ns=None if first is None else first - ev[0][0],
             events=len(ev), **counts)
    if held == kind:                       # same name still held through silence or noise
        r["accept_ns"] = None
        r["dropped"] = sum(n != kind for _, n in names)
    else:
        r["accept_ns"] = next((t for t, n in names if n == kind), None)
        r["dropped"] = sum(1 for t, n in names if r["accept_ns"] is not None and t > r["accept_ns"] and n != kind)
    r["reject_ns"] = names[0][0] if held not in (None, kind) and names else None
    r["wrong"] = [n for _, n in names if n not in (None, kind)]
    r["talk_ns"] = next((t - zero for t, f, _ in ev if f & 2), None)
    return r


def choose(seed, count, kinds):
    rng, out, prev = random.Random(seed), [], None
    for _ in range(count):
        prev = rng.choice([k for k in kinds if k != prev])
        out.append(prev)
    return out


def values(seed, count):
    rng = random.Random(f"{seed}/value")
    return [rng.randrange(256) for _ in range(count)]


def run_sim(kinds, slot_ms, seed=1):
    lines = ["W 01"]
    expect = {"a": [], "b": []}

    def send(board, cmds):
        for cmd, n in cmds:
            lines.extend(f"{board.upper()} {x:02x}" for x in cmd)
            lines.append(f"{board} {n}")
            expect[board].append(n)

    send("a", a_setup())
    send("b", b_setup())
    lines.append("D 200000")                                     # Board B's cold boot
    first = values(seed, len(kinds))
    for k, v in zip(kinds, first):
        before, switch = slot_start(k, v)
        send("a", before + switch)
        lines.append(f"D {int(slot_ms * 50_000)}")
        send("a", SLOT_END)
        lines.extend(f"A {x:02x}" for x in C.encode_read_trace(0, 2048))
        lines.append("X")
        expect["a"].append("trace")
    cur_a, _ = runner._run_twoboard_iverilog_script(lines)
    rows, status, replies = [], 0, []
    for n in expect["a"]:
        if n == "trace":
            head = cur_a.take(4)
            replies.append(head + cur_a.take(5 * int.from_bytes(head[2:4], "big") + 1))
        else:
            replies.append(cur_a.take(n))
    it = iter(replies[len(a_setup()):])
    for k, v in zip(kinds, first):
        before, switch = slot_start(k, v)
        for _ in before + switch:
            next(it)
        counts = decode_status(next(it))
        ev = decode_log(next(it))
        rows.append(analyse(k, ev, counts, status))
        status = rows[-1]["last_status"]
    return rows


def check_stage_capacity(cmd, features):
    if cmd[1] in (runner.CMD_STAGE_PROG, runner.CMD_STAGE_BANK):
        # STAGE_BANK inserts a bank ID before the two-byte word count.
        offset = 3 if cmd[1] == runner.CMD_STAGE_BANK else 2
        runner.check_program_capacity(int.from_bytes(cmd[offset:offset + 2], "big"), features)


def check_reply(cmd, rsp, n):
    if len(rsp) != n or rsp[0] != 0x5A or rsp[1] != (cmd[1] | 0x80):
        raise RuntimeError(f"command {cmd[:4].hex()}: reply {rsp[:8].hex() or 'none'}")
    if cmd[1] == CMD_SET_LINK and rsp[2] != cmd[2]:
        raise RuntimeError(f"SET_LINK requested 0x{cmd[2]:02x}, bridge applied 0x{rsp[2]:02x}")


class Link:
    """Host-bridge transactions on a real port."""

    def __init__(self, port, *, serial=None):
        if serial is None:
            serial = runner.open_serial_port(port=port, baud=runner.DEFAULT_BAUD, timeout=3.0).__enter__()
        self.ser = serial
        self.ser.reset_input_buffer()
        self.retries = 0
        self.features = 0

    def resync(self):
        """After lost USB bytes the bridge still waits for the rest of a command: fill it up, then ping."""
        self.retries += 1
        self.ser.write(bytes(600))
        time.sleep(0.05)
        self.ser.reset_input_buffer()
        self.xfer(C.encode_ping(), 8)

    def xfer(self, cmd, n):
        if cmd[1] in (runner.CMD_STAGE_PROG, CMD_LOG_STATUS):      # safe to repeat
            for _ in range(2):
                try:
                    return self.once(cmd, n)
                except RuntimeError:
                    self.resync()
        return self.once(cmd, n)

    def once(self, cmd, n):
        check_stage_capacity(cmd, self.features)
        self.ser.write(cmd)
        rsp = self.ser.read(n)
        check_reply(cmd, rsp, n)
        if cmd[1] == runner.CMD_PING:
            _, _, self.features = C.decode_ping(rsp)
        if cmd[1] == runner.CMD_STAGE_PROG:
            words = [int.from_bytes(cmd[i:i + 2], "big") for i in range(4, len(cmd), 2)]
            if int.from_bytes(rsp[4:6], "big") != runner.compute_pm_crc(words):
                raise RuntimeError("program damaged on the way to Board A")
        return rsp

    def all(self, cmds):
        return [self.xfer(c, n) for c, n in cmds]

    def log(self):
        for attempt in range(3):
            try:
                raw = self.read_log()
                decode_log(raw)
                return raw
            except RuntimeError:
                if attempt == 2:
                    raise
                self.resync()

    def read_log(self, start=0):
        self.ser.write(C.encode_read_trace(start, 2048))
        head = self.ser.read(4)
        if len(head) != 4:
            raise RuntimeError("no log reply")
        return head + self.ser.read(5 * int.from_bytes(head[2:4], "big") + 1)


def load_b(link):
    for cmd, n in b_setup():
        rsp = link.xfer(cmd, n)
        if cmd[1] == runner.CMD_STAGE_FLASH:
            staged, crc = C.decode_stage_flash(rsp)
            size = int.from_bytes(cmd[4:6], "big")
            if staged != size or crc != runner.compute_bytes_crc16(cmd[6:6 + size]):
                raise RuntimeError("Board B flash image damaged on the way")
        if cmd[1] == runner.CMD_EXEC:
            C.check_exec_started(rsp, board="B", expected_crc=None)
    time.sleep(0.05)


def setup_b(port):
    link = Link(port)
    load_b(link)
    pins = C.decode_read_pins(link.xfer(C.encode_read_pins(), 8))
    print(json.dumps(dict(board_b="running", pins=pins)))


def live_line(kind, row, status):
    name = NAMES.get(status & 7, "?") or "-"
    ms = lambda v: "      -" if v is None else f"{v / 1e6:7.2f}"  # noqa: E731
    return (f"A sends {kind:8}| B thinks {name:7}| dropped {ms(row['reject_ns'])}  named {ms(row['accept_ns'])}  "
            f"first reply {ms(row['talk_ns'])} ms | round trips {row['good']:7}")


def wait_until(link, t, kind, live):
    """Wait; with `live`, show the running slot from Board A's log about four times a second."""
    while live and time.monotonic() < t - 0.3:
        ev, counts = decode_log(link.log()), decode_status(link.all(SLOT_END)[0])
        print("\r" + live_line(kind, analyse(kind, ev, counts), ev[-1][2]), end="", flush=True)
        time.sleep(0.2)
    time.sleep(max(0, t - time.monotonic()))


def run_a(port, seed, count, mean_s, kinds, out, meta, live=False):
    link = Link(port)
    link.all(a_setup())
    rng = random.Random(f"{seed}/interval")
    order, first = choose(seed, count, kinds), values(seed, count)
    status = None
    with open(out, "w", encoding="utf-8") as f:
        head = dict(type="header", seed=seed, count=count, mean_slot_s=mean_s, kinds=kinds, platform="fpga",
                    is_silicon=False, clock_ns=20, link_ns=LINK_NS, started=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **meta)
        f.write(json.dumps(head) + "\n")
        before, switch = slot_start(order[0], first[0])
        link.all(before)
        for i, kind in enumerate(order):
            t0 = time.monotonic()
            rsp = link.all(switch)
            if SENDERS[kind][0] is not None:
                runner.HostBridgeCodec.check_exec_started(rsp[-1], board="A", expected_crc=int.from_bytes(switch[-1][0][3:5], "big"))
            length = mean_s * rng.uniform(0.75, 1.25)
            wait_until(link, t0 + length / 2, kind, live)
            half = decode_status(link.all(SLOT_END)[0])
            if i + 1 < count:                          # upload the next program while this one still runs
                before, switch = slot_start(order[i + 1], first[i + 1])
                link.all(before)
            wait_until(link, t0 + length, kind, live)
            raw = link.log()
            counts = decode_status(link.all(SLOT_END)[0])
            row = analyse(kind, decode_log(raw), counts, status)
            status = row["last_status"]
            row.update(type="slot", slot=i, host_retries=link.retries, first_value=first[i], length_s=round(length, 3),
                       good_second_half=counts["good"] - half["good"], bad_second_half=counts["bad"] - half["bad"], log=raw[4:-1].hex())
            f.write(json.dumps(row) + "\n")
            f.flush()
            print("\r" + live_line(kind, row, status) if live else f"{i} {show(row)}", flush=True)
        link.all([(bytes([0xA5, CMD_MARKER, LANES | MUTE | HOLD_RESET]), 4)])
        f.write(json.dumps(dict(type="end", slots=count, ended=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))) + "\n")


def pct(v, p):
    v = sorted(v)
    return v[max(0, -(-len(v) * p // 100) - 1)] if v else None


def report(paths):
    """Every number is recomputed from the raw logs, not read from the stored analysis."""
    rows, ended = [], 0
    for p in paths:
        status = None
        for line in open(p, encoding="utf-8"):
            r = json.loads(line)
            ended += r["type"] == "end"
            if r["type"] != "slot":
                continue
            raw = bytes.fromhex(r["log"])
            n = len(raw) // 5
            body = bytes([n >> 8, n & 255]) + raw
            x = 0
            for b in body:
                x ^= b
            ev, damaged = split_damaged(decode_log(b"\x5a\xb0" + body + bytes([x])))
            a = analyse(r["kind"], ev, {k: r[k] for k in ("good", "bad", "link_errors")}, status)
            status = a["last_status"]
            a.update(damaged=[(p.name, r["slot"], round((t - ev[0][0]) / 1e6, 3), bad, true) for t, bad, true in damaged], good2=r["good_second_half"], bad2=r["bad_second_half"], length_s=r["length_s"])
            rows.append(a)
    ms = lambda v: "-" if v is None else f"{v / 1e6:.2f}"  # noqa: E731
    known = [k for k, v in SENDERS.items() if v[2] is not None]
    out = [f"Runs {len(paths)} (finished {ended}), slots {len(rows)}, link errors {sum(r['link_errors'] for r in rows)}, "
           f"hours {sum(r['length_s'] for r in rows) / 3600:.2f}", "",
           "| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for k in known:
        q = [r for r in rows if r["kind"] == k]
        new = [r for r in q if r["held"] != k]
        acc = [r["accept_ns"] for r in new if r["accept_ns"] is not None]
        talk = [r["talk_ns"] for r in new if r["talk_ns"] is not None]
        reply = SENDERS[k][2]
        out.append(f"| {k} | {len(q)} | {len(q) - len(new)} | {len(acc)} | {len(new) - len(acc)} | {sum(len(r['wrong']) for r in q)} | "
                   f"{sum(r['dropped'] for r in q)} | {ms(pct(acc, 50))} / {ms(pct(acc, 95))} / {ms(max(acc, default=None))} | "
                   + (f"{ms(pct(talk, 50))} / {ms(pct(talk, 95))} / {ms(max(talk, default=None))} | {sum(r['talk_ns'] is None for r in q)} | "
                      f"{sum(r['good2'] for r in q)} / {sum(r['bad2'] for r in q)} |" if reply else "one way | - | - |"))
    rej = [r["reject_ns"] for r in rows if r["reject_ns"] is not None and r["kind"] in known]
    out += ["", f"Old name dropped after the first new edge, ms: median {ms(pct(rej, 50))}, 95% {ms(pct(rej, 95))}, worst {ms(max(rej, default=None))} (n = {len(rej)})", ""]
    for k in ("noise", "silence"):
        q = [r for r in rows if r["kind"] == k]
        out.append(f"{k}: {len(q)} slots, {sum(bool(r['wrong']) for r in q)} with a name accepted, {sum(any(n is None for _, n in r['names']) for r in q)} where the held name was dropped")
    out += [f"Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): {[d for r in rows for d in r['damaged']]}", ""]
    out += [f"Changes between two slots, outside the logs: {[r['between'] for r in rows if r['between']]}", "",
            "| From / to | " + " | ".join(known) + " |", "|---|" + "---|" * len(known)]
    for a in known + [None]:
        cells = []
        for b in known:
            v = [r["accept_ns"] for r in rows if r["held"] == a and r["kind"] == b and a != b and r["accept_ns"] is not None]
            cells.append(f"{ms(pct(v, 50))} / {ms(pct(v, 95))} / {ms(max(v))} ({len(v)})" if v else "-")
        out.append(f"| {a or 'no name'} | " + " | ".join(cells) + " |")
    return "\n".join(out) + "\n\nPair cells: name time in ms, median / 95% / worst (switches).\n"


def show(r):
    ms = lambda v: "     -" if v is None else f"{v / 1e6:6.2f}"  # noqa: E731
    return (f"{r['kind']:8} held={str(r['held']):7} drop {ms(r['reject_ns'])}  name {ms(r['accept_ns'])}  reply {ms(r['talk_ns'])} ms  "
            f"good {r['good']} bad {r['bad']} link_err {r['link_errors']}  wrong {r['wrong']} dropped {r['dropped']}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sim", action="store_true")
    ap.add_argument("--slots", help="comma-separated protocols instead of a random sequence")
    ap.add_argument("--slot-ms", type=float, default=8)
    ap.add_argument("--setup-b", metavar="PORT")
    ap.add_argument("--status-b", metavar="PORT", help="damaged frames Board B has seen since its setup (stops at 255)")
    ap.add_argument("--run-a", metavar="PORT")
    ap.add_argument("--kinds", default=",".join(SENDERS))
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--count", type=int, default=20)
    ap.add_argument("--slot-s", type=float, default=2.0)
    ap.add_argument("--live", action="store_true", help="two-column display: what A sends, what B thinks it is")
    ap.add_argument("--meta", type=json.loads, default={}, help="JSON object copied into the run header")
    ap.add_argument("--report", nargs="+", type=Path)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    if a.setup_b:
        setup_b(a.setup_b)
    elif a.status_b:
        rsp = Link(a.status_b).xfer(*SLOT_END[0])
        print(json.dumps(dict(board_b_link_errors=decode_status(rsp)["link_errors"])))
    elif a.run_a:
        run_a(a.run_a, a.seed, a.count, a.slot_s, a.kinds.split(","), a.out, a.meta, a.live)
    elif a.report:
        text = report(a.report)
        print(text)
        if a.out:
            a.out.write_text(text)
    elif a.sim:
        rows = run_sim(a.slots.split(",") if a.slots else choose(a.seed, a.count, a.kinds.split(",")), a.slot_ms, a.seed)
        for r in rows:
            print(show(r))
        if a.out:
            a.out.write_text(json.dumps(rows, indent=1))
    else:
        ap.error("nothing to do")


if __name__ == "__main__":
    main()
