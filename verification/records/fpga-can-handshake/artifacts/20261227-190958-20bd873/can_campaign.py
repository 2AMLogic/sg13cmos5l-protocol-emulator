#!/usr/bin/env python3
"""can-handshake bench with every Board A trace saved before it is graded.

    can_campaign.py <traces.jsonl> <run_icepi_zero.py arguments...>

The runner is used as it is; only `grade_trace` and the Board B status read are
wrapped to write what they are given. One line per grade: thread (one per pair),
RLE records [run_cycles, uio_oe, uio_out, uo_out], then the verdict.
"""
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve()
while not (ROOT / "fpga" / "icepi_zero").is_dir():
    ROOT = ROOT.parent if ROOT != ROOT.parent else Path.cwd()
sys.path.insert(0, str(ROOT / "fpga" / "icepi_zero"))
import run_icepi_zero as runner  # noqa: E402

out, lock = open(sys.argv[1], "w", encoding="utf-8"), threading.Lock()
grade, pins = runner.grade_trace, runner.read_pins_on_serial_hardware


def write(**row):
    with lock:
        out.write(json.dumps(dict(thread=threading.current_thread().name, t=round(time.time(), 3), **row)) + "\n")
        out.flush()


def grade_trace(protocol, result, *a, **k):
    recs = [[r.run_cycles, r.uio_oe, r.uio_out, r.uo_out] for r in result.rle_records]
    try:
        g = grade(protocol, result, *a, **k)
    except Exception as exc:
        write(kind="trace", records=recs, error=str(exc))
        raise
    write(kind="trace", records=recs, grade=g)
    return g


def read_pins(*a, **k):
    p = pins(*a, **k)
    write(kind="board_b", uo_out=p["uo_out"])
    return p


runner.grade_trace, runner.read_pins_on_serial_hardware = grade_trace, read_pins
sys.argv = [runner.__file__, *sys.argv[2:]]
sys.exit(runner.main())
