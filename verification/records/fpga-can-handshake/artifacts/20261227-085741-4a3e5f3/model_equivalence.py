#!/usr/bin/env python3
"""Compare two CAN models on synthetic inputs for the FPGA handshake record.

Run from the repo root:
    python3 verification/records/fpga-can-handshake/artifacts/20261227-085741-4a3e5f3/model_equivalence.py

Compares the model used on the bench (read from git) with the working tree's,
on canonical waveforms and a counterexample with the same saved grade.
All waveforms are synthetic.
"""
import hashlib
import json
import subprocess
import sys
import types
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

MODEL = "verification/reference_models/can_2a.py"
BENCH_REV = "582146cb20a133bdd6d2111f60a1210c6a1fdd55"

root = Path.cwd()
sys.path.insert(0, str(root / "fpga/icepi_zero"))
import run_icepi_zero as runner  # noqa: E402


def load(name, source):
    module = types.ModuleType(name)
    module.__package__ = "reference_models"
    sys.modules[name] = module
    exec(compile(source, name, "exec"), module.__dict__)
    print(f"{name}: sha256:{hashlib.sha256(source).hexdigest()}")
    return module


old = load("reference_models._bench",
           subprocess.check_output(["git", "show", f"{BENCH_REV}:{MODEL}"]))
new = load("reference_models._tree", (root / MODEL).read_bytes())

frame = (0x5A5, bytes([0x11, 0x1F, 0x22]))
wire_old, tail = old.encode_frame(*frame)
wire_new, _ = new.encode_frame(*frame)
assert wire_old == wire_new, "encodings differ"
print(f"stuffed SOF..CRC: identical, {len(wire_new)} bits, last five {wire_new[-5:]}")
assert len(set(wire_new[-5:])) == 2, "frame ends in a run of five"


def synthetic_trace(wire, ack, final_status):
    """Generate a 36,000-cycle trace with 400 clocks per CAN bit."""
    levels = [1] * 4 + wire + [tail[0], ack] + tail[2:]
    records = [runner.RleRecord(400, 0, 0, bit) for bit in levels]
    idle_cycles = 36_000 - 400 * len(levels)
    records.append(runner.RleRecord(idle_cycles, 0, 0, final_status))
    return runner.ExecResult(program_name="synthetic", word_count=0, expected_crc=0,
                             staged_crc=0, hw_crc=0, status=3, rle_records=records)


connected = synthetic_trace(wire_old, ack=0, final_status=0x41)
solo = synthetic_trace(wire_old, ack=1, final_status=0x61)
for ack, trace in ((1, solo), (0, connected)):
    signal = runner.reconstruct_captured_pins(trace.rle_records)["uo0"].signal
    end_ns = trace.total_captured_cycles * runner.CLK_PERIOD_NS
    results = []
    for model in (old, new):
        receiver = model.CanReceiver(runner.CAN_BIT_PERIOD_NS)
        result = receiver.decode(signal, 0.0, end_ns)
        results.append(asdict(result))
    assert results[0] == results[1], "decodes differ"
    frames, violations = results[1]["frames"], results[1]["violations"]
    assert len(frames) == 1 and not violations and frames[0]["crc_ok"]
    assert (frames[0]["can_id"], bytes(frames[0]["data"])) == frame
    assert frames[0]["ack_slot_level"] == ack
    print(f"ack slot {ack}: identical decode, crc_ok, no violations")


run_log = Path(__file__).resolve().parents[1] / "20261227-043546-582146c" / "dual_can.jsonl"
events = [json.loads(line) for line in run_log.read_text().splitlines()]
saved = [e["evidence"]["grade"] for e in events if e.get("phase") == "connected_ack"]
canonical_grade = runner.grade_trace("can_2a", connected)
assert len(saved) == 6 and all(grade == canonical_grade for grade in saved)

bits = old.frame_bits(*frame)
bits[14] = 1  # Reserved r0, absent from the saved grade.
wire_r0 = old.stuff_bits(bits + old.crc_sequence(bits))
assert wire_r0[-5:] == [0] * 5
counterexample = synthetic_trace(wire_r0, ack=0, final_status=0x41)
with patch.object(runner, "CanReceiver", old.CanReceiver):
    assert runner.grade_trace("can_2a", connected) == canonical_grade
    assert runner.grade_trace("can_2a", counterexample) == canonical_grade
print("connected r0=0 and r0=1: both bench-model grades match all six saved connected grades")

try:
    runner.grade_trace("can_2a", counterexample)
except AssertionError as exc:
    if "tail bit 0 is dominant (must be recessive)" not in str(exc):
        raise
else:
    raise AssertionError("current grader accepted the missing terminal stuff bit")
print("connected r0=1: current grader rejects dominant tail bit 0")
print("PASS (synthetic comparison)")
