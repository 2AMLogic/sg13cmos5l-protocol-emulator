#!/usr/bin/env python3
"""Recount every CAN transfer from the saved traces: score_can.py <directory>

A solo frame (Board B in reset) must end with A = 0x61. A connected frame must
end with A = 0x41 and B = 0xC1. Whether a frame is solo or connected is taken
from the order in the file: solo trace, connected trace, Board B status.
"""
import collections
import json
import pathlib
import sys

total = collections.Counter()
for pair in ("pair1", "pair2"):
    n, wrong, shapes = collections.Counter(), [], collections.Counter()
    files = sorted(pathlib.Path(sys.argv[1]).glob(pair + "_*.traces.jsonl"))
    for f in files:
        rows = [json.loads(line) for line in f.open()]
        assert [r["kind"] for r in rows] == ["trace", "trace", "board_b"] * (len(rows) // 3), f
        for i in range(0, len(rows), 3):
            solo, conn, b = rows[i:i + 3]
            a0, a1, bs = solo["records"][-1][3], conn["records"][-1][3], b["uo_out"]
            n["solo"] += 1
            n["solo right"] += a0 == 0x61 and solo["grade"]["pass"]
            n["connected"] += 1
            n["connected right"] += a1 == 0x41 and bs == 0xC1 and conn["grade"]["pass"]
            shapes["connected waveforms graded good"] += conn["grade"]["pass"]
            if a0 != 0x61 or a1 != 0x41 or bs != 0xC1:
                wrong.append(f"{f.name} round {i // 3 + 1}: solo A {a0:#x}, connected A {a1:#x}, B {bs:#x}")
    total.update(n)
    print(f"{pair}: {len(files)} batches; acknowledged {n['connected right']} of {n['connected']}; "
          f"alone, correctly not acknowledged {n['solo right']} of {n['solo']}; {dict(shapes)}")
    print("".join("  WRONG " + w + "\n" for w in wrong), end="")
print(f"both: acknowledged {total['connected right']} of {total['connected']}; "
      f"alone {total['solo right']} of {total['solo']}")
