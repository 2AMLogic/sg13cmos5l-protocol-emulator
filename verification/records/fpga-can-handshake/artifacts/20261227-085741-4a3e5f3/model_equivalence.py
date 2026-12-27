#!/usr/bin/env python3
"""Does the CAN model change after the bench run affect this bench's frame?

Run from the repo root:
    python3 verification/records/fpga-can-handshake/artifacts/20261227-085741-4a3e5f3/model_equivalence.py

Compares the model used on the bench (read from git) with the working tree's,
on the one frame the bench graded (ID 0x5A5, data 11 1F 22). The waveforms are
synthesized here: the bench's captured traces were not saved.
"""
import hashlib
import subprocess
import sys
import types
from dataclasses import asdict
from pathlib import Path

MODEL = "verification/reference_models/can_2a.py"
BENCH_REV = "582146cb20a133bdd6d2111f60a1210c6a1fdd55"

root = Path.cwd()
sys.path.insert(0, str(root / "verification"))
from reference_models.waveform import Signal  # noqa: E402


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

period = 8000.0  # nominal 125 kbit/s
for ack in (1, 0):  # recessive (no acknowledge), dominant (acknowledge)
    levels = wire_new + [tail[0], ack] + tail[2:]
    results = []
    for model in (old, new):
        sig = Signal(name="tx", initial=1)
        level = 1
        for i, bit in enumerate(levels):
            if bit != level:
                sig.transitions.append((period * (4 + i), bit))
                level = bit
        res = model.CanReceiver(period).decode(sig, 0.0, period * (len(levels) + 20))
        results.append(([asdict(f) for f in res.frames],
                        [asdict(v) for v in res.violations]))
    assert results[0] == results[1], "decodes differ"
    frames, violations = results[1]
    assert len(frames) == 1 and not violations and frames[0]["crc_ok"]
    assert (frames[0]["can_id"], bytes(frames[0]["data"])) == frame
    assert frames[0]["ack_slot_level"] == ack
    print(f"ack slot {ack}: identical decode, crc_ok, no violations")
print("PASS")
