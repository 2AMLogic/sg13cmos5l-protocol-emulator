# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""Regrade both Icepi boards offline, ignoring all stored verdicts.

Rebuild both programs, expand the raw RLE records, derive edges from the
open-drain output enables and compare them with the bytes read from SRAM.
No FPGA tools, hardware access or imports from the acquisition program.
"""

import binascii
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "firmware" / "tools"))
import asm  # noqa: E402

ARTIFACTS = ROOT / "verification/records/fpga-s6-recorders/artifacts/20261229-203805-c346d95"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def image(source):
    text = asm.render_hex(asm.assemble_text(source))
    return hashlib.sha256(text.encode()).hexdigest(), binascii.crc_hqx(bytes.fromhex(text), 0)


def decode(row, program, control):
    digest, crc = program
    require(row["program_sha256"] == digest and row["hw_crc"] == crc, "image or CRC mismatch")
    require((row["status"] & 0x0F) == 3, "bridge error")
    oe, uo = [], []
    for count, mask, drive, byte in row["trace"]:
        require(0 < count <= 4097 - len(oe), "invalid run length")
        require(0 <= drive <= 255 and 0 <= byte <= 255, "out-of-range pin byte")
        require(not (mask & ~0x50 or mask & drive), "unexpected drive")
        oe.extend([mask] * count)
        uo.extend([byte] * count)
    require(len(oe) == row["cycles"] == 4097 and oe[0] == 0, "incomplete capture")

    # Each board is its own pulse source. A set OE bit pulls a pin low.
    edges = [i for i in range(1, len(oe)) if oe[i] != oe[i - 1]]
    require([oe[i] for i in edges] == [0x10, 0x50, 0, 0x40, 0x50, 0, 0x50, 0], "pulse sequence")
    falls = [(edges[0], edges[1]), (edges[4], edges[3]), (edges[6], edges[6])]
    require([b - a for a, b in falls] == [8, -16, 0], "pulse spacing")
    for (a, b), release in zip(falls, (0, edges[2], edges[5])):
        require(min(a, b) - release >= 1024, "short pull-up recovery")

    start = next((i for i, byte in enumerate(uo) if byte), 0)
    require(edges[-1] < start and start + 45 < len(uo), "missing readback")
    require(uo[start:start + 3] == [0xA6, 3, 3] and uo[start + 45] == 0x5A, "header or end byte")
    stamps = []
    offset = uo[start + 13] - falls[0][0]
    for k, (a, b) in enumerate(falls, 1):
        pos = start + 12 * k
        pins_a, ta, pins_b, tb = uo[pos:pos + 4]
        require((pins_a, pins_b) == (0xFF ^ oe[a], 0xFF ^ oe[b]), "pin snapshot")
        # The control program substitutes A's timestamp for B's. Demand
        # that exact error, including the coincident pair that still matches.
        expected = ((a + offset) & 255, ((a if control else b) + offset) & 255)
        require((ta, tb) == expected, f"pair {k} timestamps {(ta, tb)}, expected {expected}")
        stamps.append((ta, tb))
    return tuple(stamps)


def main():
    source = (HERE / "examples/s6_buffer_loopback.asm").read_text()
    normal = image(source)
    control = image(source.replace("OUT  UO_OUT, R3", "OUT  UO_OUT, R1"))
    require(normal != control, "unchanged control image")
    observed = set()
    for board in "AB":
        lines = (ARTIFACTS / f"board-{board}.jsonl").read_text().splitlines()
        require(len(lines) == 21, f"board {board} needs 20 runs and one control")
        for i, line in enumerate(lines):
            row = json.loads(line)
            try:
                require((row["board"], row["run"]) == (board, i), "board or run order")
                if i == 20:
                    decode(row, control, True)
                else:
                    observed.add(decode(row, normal, False))
            except ValueError as exc:
                raise ValueError(f"board {board}, run {i}: {exc}") from exc
        print(f"Board {board} passed 20/20. The control duplicated A's timestamps.")
    require(len(observed) == 1, "absolute timestamps differ across runs")
    print("Timestamp pairs modulo 256 on all 40 runs", observed.pop())


if __name__ == "__main__":
    main()
