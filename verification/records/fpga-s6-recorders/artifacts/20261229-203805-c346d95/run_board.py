# SPDX-License-Identifier: Apache-2.0
"""Run s6_buffer_loopback N times on one board, then a wrong program once. Keeps every raw trace.

Run it from the repository root.
"""
import argparse
import hashlib
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

R = Path.cwd()
sys.path[:0] = [str(R / "fpga/icepi_zero"), str(R / "firmware/tools"), str(R / "verification")]
import asm  # noqa: E402
import run_icepi_zero as r  # noqa: E402

ap = argparse.ArgumentParser()
for k in ("board", "port", "out"):
    ap.add_argument("--" + k, required=True)
ap.add_argument("--repeat", type=int, default=20)
a = ap.parse_args()

P = "s6_buffer_loopback"
src = (R / f"fpga/icepi_zero/examples/{P}.asm").read_text()
bad = src.replace("OUT  UO_OUT, R3", "OUT  UO_OUT, R1")
assert bad != src
off_plan = 0
with open(a.out, "w") as f, tempfile.TemporaryDirectory() as t:
    for i in range(a.repeat + 1):
        wrong = i == a.repeat
        p = Path(t) / f"{P}.hex"
        p.write_text(asm.render_hex(asm.assemble_text(bad if wrong else src)))
        row = dict(board=a.board, run=i, program="wrong" if wrong else "as committed",
                   program_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
                   utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        try:
            x = r.run_on_serial_hardware(
                port=a.port, baud=r.DEFAULT_BAUD, bank_hex_paths={0: p},
                capture_cycles=r.DEFAULT_CAPTURE_CYCLES[P], run_ui=0, host_mask=0xFF,
                bench_flags=0, flash_image_bytes=None, serial_load=True, check_crc=True)
            row.update(status=x.status, expected_crc=x.expected_crc, hw_crc=x.hw_crc,
                       cycles=x.total_captured_cycles,
                       trace=[[q.run_cycles, q.uio_oe, q.uio_out, q.uo_out] for q in x.rle_records])
            row["grade"] = r.grade_trace(P, x)
            row["pass"] = True
        except Exception as e:  # every failure is kept as a result
            row.update({"pass": False, "error": f"{type(e).__name__}: {e}"})
        row["as_planned"] = (not row["pass"] and "S.6 A/B timestamps" in row["error"]) if wrong else row["pass"]
        off_plan += not row["as_planned"]
        f.write(json.dumps(row) + "\n")
print(f"board {a.board}: {a.repeat + 1 - off_plan} of {a.repeat + 1} runs as planned")
sys.exit(bool(off_plan))
