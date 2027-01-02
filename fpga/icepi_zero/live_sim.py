#!/usr/bin/env python3
"""Record the two asynchronous Icepi wrappers' USB replies for an offline live rehearsal."""
import argparse
import json
import subprocess
import time
from io import BytesIO
from pathlib import Path

import follow_demo as demo
from live_capture import LIVE_A, LIVE_B

SLOTS = (("spi", 3), ("i2c", 4), ("uart", 25), ("can", 30))
KINDS = [kind for kind, _ in SLOTS]


class ReplayPort:
    """Serve the captured bytes through the same Link and read-only B interface."""
    def __init__(self, board, transactions):
        self.board = board
        self.transactions = transactions
        self.buffer = BytesIO()
        self.reporting = False

    def reset_input_buffer(self):
        self.buffer = BytesIO()

    def write(self, data):
        if self.reporting:
            raise AssertionError("write to B after setup")
        try:
            board, command, response, reports = next(self.transactions)
        except StopIteration as exc:
            raise RuntimeError("simulated USB stream ended early") from exc
        if board != self.board or data.hex() != command:
            raise ValueError("setup or slot command differs from the simulated pair")
        self.buffer = BytesIO(bytes.fromhex(response))
        if reports:
            self.peer.buffer = BytesIO(bytes.fromhex(reports))
        self.reporting = data == LIVE_B
        return len(data)

    def read(self, count):
        data = self.buffer.read(count)
        time.sleep(len(data) * 10 / demo.runner.DEFAULT_BAUD)
        return data


def ports(recording):
    transactions = iter(recording["replies"])
    a, b = (ReplayPort(name, transactions) for name in "ab")
    a.peer = b
    return {"a": a, "b": b}


def simulate(slots=SLOTS, seed=901):
    script = ["W 01"]
    commands = []

    def send(board, transactions):
        for cmd, n in transactions:
            script.extend(f"{board.upper()} {x:02x}" for x in cmd)
            if n:
                script.append(f"{board} {n}")
            commands.append((board, cmd, n))

    send("a", demo.a_setup() + [LIVE_A])
    send("b", demo.b_setup())
    script.append("D 200000")
    send("b", [(LIVE_B, 0)])
    script += ["P", "D 600000"]  # B's first heartbeat, then no further host input to B
    for (kind, ms), value in zip(slots, demo.values(seed, len(slots)), strict=True):
        stage, switch = demo.slot_start(kind, value)
        send("a", stage + switch)
        script.append(f"D {ms * 50000}")
        send("a", [LIVE_A])
        send("a", [(demo.C.encode_read_trace(0, 2048), 0)])
        script.append("X")
        send("a", demo.SLOT_END)
        script.append("J")
    a, b = demo.runner._run_twoboard_iverilog_script(script)
    replies = []
    last = 0
    for board, cmd, n in commands:
        reports = b""
        if cmd[1] == demo.runner.CMD_READ_TRACE:
            head = a.take(4)
            reply = head + a.take(5 * int.from_bytes(head[2:], "big") + 1)
        else:
            reply = (a if board == "a" else b).take(n)
        if cmd[1] == demo.CMD_LOG_STATUS:
            end = int.from_bytes(a.take(2), "big")
            reports = b.take(end - last)
            last = end
        replies.append([board, cmd.hex(), reply.hex(), reports.hex()])
    a.assert_done()
    return {
        "seed": seed, "slots": [kind for kind, _ in slots], "replies": replies,
        "git_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=demo.ROOT, text=True).strip(),
        "date_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"{args.out} already exists")
    result = simulate()
    with args.out.open("x") as out:
        json.dump(result, out)
