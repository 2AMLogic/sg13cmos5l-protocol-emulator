#!/usr/bin/env python3
"""Simulate the two-board follow demo and save what its signals did as a run log (issue #898).

    python3 scripts/export_follow_demo_run_log.py --trace probe.txt.gz --out run.jsonl \\
        --git-commit $(git rev-parse HEAD)              # simulate (needs Icarus), then export
    python3 scripts/export_follow_demo_run_log.py --from-trace probe.txt.gz --out run.jsonl \\
        --git-commit SHA --date-utc 2026-01-01T00:00:00Z          # export a saved trace again

The simulation is `tb_icepi_zero_twoboard.v` (two FPGA wrappers around the unmodified
chip design) running the programs of `follow_demo.py`, with `tb_follow_probe.v` watching.
Every record comes from a probed signal:

- wire edges: the lanes as each board receives them, after the board-to-board link;
- protocol switches: board A's marker, with the protocol the script told it to play;
- bytes: decoded from the lanes, each at the moment its last bit is there: the middle of a UART
  stop bit, CS rising for SPI, the acknowledge clock for I2C. That time does not depend on
  which other signal made the probe write a line;
- board B's names: its status pins; its program load: the write strobe of engine 2 to the
  "program running" status pin;
- round trips: board A's right/wrong result pins. The senders change their byte after every
  attempt, so the bytes of each attempt are decoded here from the lanes during that attempt.
  None are worked out from the script's first value. The export fails if a "right" result has
  no decoded bytes or does not fit them. Two kinds of failed attempt have no byte to show and
  get no round trip; `header.notes` counts them. A result just before a switch or the end of the
  trace is settled with the lanes up to there; the export fails if its exchange is still open.

Nothing probed shows which engine board A's program runs in, so the log has no load of board A.

Every captured edge is in the log. Nothing is trimmed, so the log holds no `dropped_edge_span`;
a run too long for the browser's size limit fails instead.
"""

from __future__ import annotations

import argparse
import gzip
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import run_log

ROOT = Path(__file__).resolve().parents[1]
ICEPI = ROOT / "fpga" / "icepi_zero"
sys.path[:0] = [str(ICEPI), str(ROOT / "firmware" / "tools")]

import follow_demo  # noqa: E402
import run_icepi_zero as runner  # noqa: E402

SEED = 898
#: (protocol, how long board A plays it after its program starts, ms)
SLOTS = (("spi", 2.0), ("i2c", 3.0), ("uart", 15.0), ("spi", 3.0))
#: UART bit time of `uart_sender_38400.asm`: 1302 cycles of 20 ns
UART_BIT_NS = 26_040
#: A judges its own pins; the lanes are recorded as they arrive, one link delay (533 ns) later
SETTLE_NS = 2_000
MAX_BYTES = run_log.DEFAULT_BROWSER_MAX_BYTES


def simulate(slots, seed: int, trace: Path) -> None:
    lines = ["W 01"]

    def send(board, cmds):
        for cmd, n in cmds:
            lines.extend(f"{board.upper()} {x:02x}" for x in cmd)
            lines.append(f"{board} {n}")

    send("a", follow_demo.a_setup())
    send("b", follow_demo.b_setup())
    lines.append("D 200000")                                    # board B's cold boot
    for (kind, ms), value in zip(slots, follow_demo.values(seed, len(slots))):
        before, switch = follow_demo.slot_start(kind, value)
        send("a", before + switch)
        lines.append(f"D {int(ms * 50_000)}")
    with tempfile.TemporaryDirectory(prefix="follow_log_") as tmp:
        d = Path(tmp)
        sources = runner._common_verilog_sources() + [ICEPI / "tb_icepi_zero_twoboard.v", ICEPI / "tb_follow_probe.v"]
        subprocess.run([runner.find_sim_tool("iverilog"), "-g2012", "-s", "tb_icepi_zero_twoboard",
                        "-s", "tb_follow_probe", "-o", str(d / "sim.vvp")] + [str(s) for s in sources], check=True)
        (d / "script.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        subprocess.run([runner.find_sim_tool("vvp"), str(d / "sim.vvp"), f"+SCRIPT={d / 'script.txt'}",
                        f"+RESP_A={d / 'a.txt'}", f"+RESP_B={d / 'b.txt'}", f"+PROBE={d / 'probe.txt'}"], check=True)
        with open(trace, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as out:
            out.write((d / "probe.txt").read_bytes())


def read_trace(path: Path):
    """[(t ns, A->B lanes, B->A lanes, marker, A running, A result, B status, B write)]"""
    rows = []
    with gzip.open(path, "rt", encoding="ascii") as f:
        for line in f:
            t, ab, ba, marker, running, result, status, write = line.split()
            rows.append((int(t), int(ab, 16), int(ba, 16), int(marker), int(running), int(result, 16),
                         int(status, 16), int(write)))
    return rows


def bit(value: int, n: int) -> int:
    return (value >> n) & 1


class Uart:
    """8N1 on one lane: sample each bit at its middle."""

    def __init__(self, lane: int):
        self.lane, self.level, self.start, self.bits = lane, 1, None, []

    def step(self, t: int, lanes: int):
        """(start, middle of the stop bit, byte) of the frames that ended before `t`; `lanes` holds from `t` on."""
        done = []
        while self.start is not None and self.start + (len(self.bits) + 1.5) * UART_BIT_NS < t:
            self.bits.append(self.level)
            if len(self.bits) == 9:
                if self.bits[8]:
                    done.append((self.start, round(self.start + 9.5 * UART_BIT_NS),
                                 sum(b << i for i, b in enumerate(self.bits[:8]))))
                self.start, self.bits = None, []
        level = bit(lanes, self.lane)
        if self.start is None and self.level and not level:
            self.start = t
        self.level = level
        return done


class Spi:
    """Mode 0, MSB first: CS W0, MOSI W1, SCLK W3 from board A, MISO W2 from board B."""

    def __init__(self):
        self.cs, self.clk, self.mosi, self.miso, self.n, self.start = 1, 0, 0, 0, 0, 0

    def step(self, t: int, ab: int, ba: int):
        cs, clk = bit(ab, 0), bit(ab, 3)
        done = []
        if self.cs and not cs:
            self.mosi = self.miso = self.n = 0
            self.start = t
        if not cs and clk and not self.clk:
            self.mosi = (self.mosi << 1 | bit(ab, 1)) & 255
            self.miso = (self.miso << 1 | bit(ba, 2)) & 255
            self.n += 1
        if cs and not self.cs and self.n == 8:
            done.append((self.start, self.mosi, self.miso))
        self.cs, self.clk = cs, clk
        return done


class I2c:
    """SCL W2, SDA W3, open drain: the bus is low when either board pulls it low."""

    def __init__(self):
        self.scl, self.sda, self.bits, self.bytes, self.open = 1, 1, [], [], None

    def step(self, t: int, ab: int, ba: int):
        """(start, ((byte, acknowledged, time of the acknowledge clock), ...)) at a STOP."""
        scl, sda = bit(ab & ba, 2), bit(ab & ba, 3)
        done = []
        if scl and self.scl and self.sda and not sda:            # START or repeated START
            self.open = t if self.open is None else self.open
            self.bits = []
        elif scl and self.scl and sda and not self.sda:          # STOP
            if self.open is not None:
                done.append((self.open, tuple(self.bytes)))
            self.open, self.bytes, self.bits = None, [], []
        elif scl and not self.scl and self.open is not None:
            self.bits.append(sda)
            if len(self.bits) == 9:
                self.bytes.append((int("".join(map(str, self.bits[:8])), 2), not self.bits[8], t))
                self.bits = []
        self.scl, self.sda = scl, sda
        return done


def build(rows, slots, *, seed: int, git_commit: str, date_utc: str, uart_reply_lane: int = 1):
    """Run-log records from a probe trace."""
    origin = next(r[0] for r in rows if r[3]) - 1000
    builder = run_log.RunLogBuilder(
        source_kind="simulation", seed=seed, git_commit=git_commit, date_utc=date_utc,
        notes="Two-board RTL simulation (tb_icepi_zero_twoboard.v) of the follow demo's own firmware. Not silicon, not hardware.")
    for direction, name in (("a_to_b", "A->B"), ("b_to_a", "B->A")):
        for i in range(4):
            builder.add_lane(f"{direction}_{i}", direction, 1, description=f"Lane {i} {name}, as it arrives")
    builder.add_lane("sw_marker", "marker", 0, description="Board A switch marker")

    slot, kind = -1, None
    ab = ba = 15
    marker = result = status = write = 0
    held, loading = None, None          # B's name; (name) while B writes engine 2
    a_uart, b_uart, spi, i2c = None, None, None, None
    frames_a, frames_b, i2c_frames = [], [], []
    pending = None                      # A's verdict, waiting for the bytes to arrive
    no_byte = {"i2c": 0, "spi": 0}      # failed attempts that have no byte to show

    def moved(direction, value, at):
        builder.add_byte_transfer(at, board="a", direction=direction, protocol=kind, data=[value],
                                  observed_by="wire")

    def decode(t):
        if kind == "uart":
            for start, end, value in a_uart.step(t, ab):
                frames_a.append((start, value))
                moved("tx", value, end)
            for start, end, value in b_uart.step(t, ba):
                frames_b.append((start, value))
                moved("rx", value, end)
        elif kind == "spi":
            for start, mosi, miso in spi.step(t, ab, ba):
                frames_a.append((start, mosi))
                frames_b.append((start, miso))
                moved("tx", mosi, t)
                moved("rx", miso, t)
        elif kind == "i2c":
            for start, octets in i2c.step(t, ab, ba):         # address+W, value, address+R, read
                i2c_frames.append((start, octets))
                if len(octets) >= 2:
                    moved("tx", octets[1][0], octets[1][2])
                if len(octets) == 4 and octets[2][1]:
                    moved("rx", octets[3][0], octets[3][2])

    def judge(t, good, now):
        """Board A's verdict at `t`, with the bytes its exchange put on the lanes.

        `now` is when the next line, switch or end of the trace comes. If that is before the
        lanes have settled, the exchange must be complete by then."""
        decode(min(now, t + SETTLE_NS))
        if now < t + SETTLE_NS and (kind == "uart" and b_uart.start is not None or kind == "spi" and not spi.cs
                                    or kind == "i2c" and i2c.open is not None):
            raise ValueError(f"slot {slot} {kind} at {t} ns: the trace or slot ends inside the exchange of this result")
        sent = reply = None
        octets = ()
        if kind == "uart" and frames_a:
            sent_at, sent = frames_a[-1]
            reply = frames_b[-1][1] if frames_b and frames_b[-1][0] > sent_at else None
            expect = sent ^ 0x5A
        elif kind == "spi" and len(frames_a) > 1:
            # the reply in one CS window answers the byte of the window before
            sent_at, sent = frames_a[-2]
            reply = frames_b[-1][1]
            expect = sent ^ 0x5A
        elif kind == "i2c" and i2c_frames:
            sent_at, octets = i2c_frames.pop()
            if len(octets) >= 2:
                sent = octets[1][0]
                reply = octets[3][0] if len(octets) == 4 and octets[2][1] else None
                expect = sent ^ 0xFF
        if sent is None:
            unanswered = kind == "i2c" and [ack for _, ack, _ in octets] == [False]
            if good or not (unanswered or kind == "spi" and len(frames_a) == 1):
                raise ValueError(f"slot {slot} {kind} at {t} ns: a result with no decoded bytes")
            no_byte[kind] += 1
            return
        if good and reply != expect:
            raise ValueError(f"slot {slot} {kind} at {t} ns: result is right, decoded {sent:#04x} -> {reply}")
        verdict = "ok" if good else ("timeout" if reply is None else "wrong_reply")
        builder.add_round_trip(t, protocol=kind, sent_bytes=[sent], reply_bytes=None if reply is None else [reply],
                               verdict=verdict, sent_t_ns=max(0, sent_at))
        frames_b.clear()

    for t_abs, n_ab, n_ba, n_marker, running, n_result, n_status, n_write in rows:
        t = t_abs - origin
        switch = n_marker and not marker
        if pending is not None and (switch or t >= pending[0] + SETTLE_NS):
            judge(*pending, t)          # before this row's lane levels, which are later
            pending = None
        if switch:
            if slot >= 0:
                decode(t)               # bytes that ended before the switch
            slot += 1
            kind = slots[slot][0]
            builder.add_protocol_switch(t, slot=slot, protocol=kind,
                                        interaction="one_way" if kind == "ws2812" else "round_trip")
            builder.add_marker_pulse(t, slot=slot, lane="sw_marker", observed_by="sim_internal")
            a_uart, b_uart, spi, i2c = Uart(2), Uart(uart_reply_lane), Spi(), I2c()
            frames_a, frames_b, i2c_frames = [], [], []
        marker = n_marker
        if slot < 0:
            ab, ba, result, status, write = n_ab, n_ba, n_result, n_status, n_write
            held = follow_demo.NAMES.get(status & 7)
            continue

        for n in range(4):
            for name, old, new in (("a_to_b", ab, n_ab), ("b_to_a", ba, n_ba)):
                if bit(old, n) != bit(new, n):
                    builder.add_wire_edge(t, lane=f"{name}_{n}", level=bit(new, n), observed_by="sim_internal")
        ab, ba = n_ab, n_ba

        if running:
            decode(t)
        rose = n_result & ~result
        result = n_result
        if running and rose:
            if pending is not None:
                raise ValueError(f"slot {slot} {kind} at {t} ns: a second result before the lanes settled")
            pending = (t, bool(rose & 2))

        new_name = follow_demo.NAMES.get(n_status & 7)
        if new_name != held:
            if held is not None:
                builder.add_status_rejected(t, rejected_protocol=held, observed_by="board_b_pins")
            if new_name is not None:
                builder.add_status_accepted(t, protocol=new_name, observed_by="board_b_pins")
            held, loading = new_name, None
        if n_write and not write and held is not None and not n_status & 8 and loading is None:
            loading = held
            builder.add_engine_load(t, board="b", engine=2, phase="start", protocol=loading, observed_by="sim_internal")
        if n_status & 8 and not status & 8 and loading is not None:
            builder.add_engine_load(t, board="b", engine=2, phase="end", protocol=loading, observed_by="sim_internal")
            loading = None
        status, write = n_status, n_write

    if pending is not None:
        judge(*pending, t)
    if slot != len(slots) - 1:
        raise ValueError(f"the trace holds {slot + 1} switches, expected {len(slots)}")
    records = builder.build_records()
    records[0]["notes"] += (
        f" Failed attempts without a round_trip record, as they have no byte to show: {no_byte['i2c']} I2C"
        f" (address not acknowledged, no data sent) and {no_byte['spi']} SPI (first byte of a slot, nothing to answer).")
    return records


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--trace", type=Path, help="simulate and keep the probe trace here (gzip)")
    src.add_argument("--from-trace", type=Path, help="export a saved probe trace")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--git-commit", required=True)
    ap.add_argument("--date-utc", default=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    args = ap.parse_args()
    if args.trace:
        simulate(SLOTS, SEED, args.trace)
    records = build(read_trace(args.trace or args.from_trace), SLOTS, seed=SEED,
                    git_commit=args.git_commit, date_utc=args.date_utc)
    size = len(run_log.format_jsonl(records).encode("utf-8"))
    if size > MAX_BYTES:
        raise SystemExit(f"the run log is {size} bytes, over the browser's {MAX_BYTES}: shorten SLOTS")
    run_log.write_run_log(args.out, records)
    print(f"wrote {args.out}: {len(records)} records, {size} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
