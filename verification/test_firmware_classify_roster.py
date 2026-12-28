"""Cocotb RTL equivalence bench for `classify_rules.asm` on the full-roster set
(issue #891, epic #888).

Replays every trace of the `roster-v2` set (`verification/classifier/roster.py`,
`roster_set.json`, SHA-256 verified before execution) on
`tt_um_2amlogic_protocol_emulator` under `klt functional-verification`
(`verification/request-firmware-classify-roster.json`, Icarus Verilog at 50 MHz /
20 ns clock) with the 236-word `firmware/build/classify_rules.hex` on Engine 1,
reusing the single-run replay helpers of `test_firmware_classify_rules.py`, and
asserts exact `(answer, commit_ns)` agreement with the host model
`verification/classifier/rules.py::classify` on every trace, with `uio_oe[7:4]`,
Engine 1 `uio_dir` and `uio_od` held at 0 throughout at 1-ps resolution.

The bench deliberately computes no accuracy: the scoring lives in
`roster.score_roster` and runs on the JSONL this bench writes
(`CLASSIFY_ROSTER_RESULTS_JSONL`), so the same scorer reads the host model and
the RTL.

Negative controls: a perturbed answer or commit time is caught by the
comparator, a duplicate trace id by `score._pair`, and a mutant image that
writes `WCTL UIO_DIR, 0x40` trips the passive-bus monitor on the real RTL.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, Timer

try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))
VERIFICATION_DIR = REPO_ROOT / "verification"
for p in (str(VERIFICATION_DIR), str(REPO_ROOT / "firmware" / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import asm  # noqa: E402
from classifier import answers, roster, rules, score  # noqa: E402
from firmware_artifacts import parse_hex_image  # noqa: E402
# helpers only: no test is imported, so this module's tests are the only ones run
from test_firmware_classify_rules import (  # noqa: E402
    BUS_ROW_MASK,
    CLK_PERIOD_NS,
    ENGINE0_TRIGGER_SHIM,
    _chip,
    load_banked_programs,
    mbox_commit_watcher,
    passive_bus_watchdog,
    replay_waveform_on_rtl,
    start_clock,
)

CLASSIFY_HEX = REPO_ROOT / "firmware" / "build" / "classify_rules.hex"


@cocotb.test()
async def test_roster_set_1000_equivalence_and_negative_controls(dut) -> None:
    """Every roster trace: the firmware on the RTL gives the host model's answer
    at the host model's cycle, and never drives the bus row."""
    words = parse_hex_image(CLASSIFY_HEX)
    assert len(words) == rules.PROGRAM_WORDS == 236
    pin = json.loads(roster.MANIFEST.read_text(encoding="utf-8"))["sets"][roster.ROSTER]
    trace_set = roster.generate_roster()
    assert len(trace_set) == pin["traces"] == 1000
    assert roster.set_digest(trace_set) == pin["sha256"]

    # Independent runs can share the replay work. Each verifies the entire pin first.
    shard = os.environ.get("CLASSIFY_ROSTER_SHARD")
    if shard:
        index, count = map(int, shard.split("/"))
        if not 0 <= index < count <= len(trace_set):
            raise ValueError(f"invalid shard {shard!r}, expected zero-based index/count")
        trace_set = trace_set[index::count]

    start_clock(dut)
    shim_words = list(asm.assemble_text(ENGINE0_TRIGGER_SHIM, source_name="<trigger_shim>").words)
    dut.ena.value = 1
    dut.ui_in.value = 0x80
    dut.uio_in.value = answers.BUS_WIRE_MASK
    dut.rst_n.value = 0
    await Timer(1, unit="ps")
    assert (int(dut.uio_oe.value) & BUS_ROW_MASK) == 0
    bus_state = {"active": True, "bus_mask": BUS_ROW_MASK, "violations": []}
    mbox_state = {"active": True, "armed": False, "commit_ps": None, "commit_byte": None, "event": cocotb.triggers.Event()}
    cocotb.start_soon(passive_bus_watchdog(dut, bus_state))
    cocotb.start_soon(mbox_commit_watcher(dut, mbox_state))
    await load_banked_programs(dut, {0: shim_words, 1: words})

    rtl_results: list[score.Result] = []
    for tr in trace_set:
        wf = tr.waveform()
        expected = rules.classify(wf)
        got = await replay_waveform_on_rtl(dut, wf, mbox_state)
        assert not bus_state["violations"], f"passive-bus violation on {tr.trace_id}: {bus_state['violations'][:3]}"
        assert got == expected, f"Model <-> RTL mismatch on {tr.trace_id}: model={expected}, rtl={got}"
        rtl_results.append(score.Result(tr.trace_id, got[0], got[1]))
    assert len(rtl_results) == len(trace_set)

    out_env = os.environ.get("CLASSIFY_ROSTER_RESULTS_JSONL")
    with tempfile.TemporaryDirectory() as tmpdir:
        jsonl = Path(out_env) if out_env else Path(tmpdir) / "classify_roster_rtl.jsonl"
        score.write_results(rtl_results, jsonl)
        assert score.read_results_from(jsonl) == rtl_results

    # Comparator negative controls: a perturbed answer, a perturbed commit time
    # and a duplicate trace id must all be refused.
    first = trace_set[0]
    exp = rules.classify(first.waveform())
    other = "can" if exp[0] != "can" else "uart"
    assert (other, exp[1]) != exp
    committed = next(r for r in rtl_results if r.commit_ns is not None)
    assert (committed.answer, committed.commit_ns + CLK_PERIOD_NS) != rules.classify(
        next(t for t in trace_set if t.trace_id == committed.trace_id).waveform())
    try:
        score._pair([rtl_results[0], rtl_results[0]])
    except ValueError:
        pass
    else:
        raise AssertionError("negative control failed: score._pair accepted a duplicate trace_id")

    # Passive-bus hardware negative control on the real RTL.
    mutant = list(asm.assemble_text(
        "LDI R0, 0x40\nWCTL UIO_DIR, R0\nLDI R0, 0xC0\nWCTL MBOX_DATA, R0\nOUT UO_OUT, R0\nHALT\n",
        source_name="<bus_drive_mutant>").words)
    await load_banked_programs(dut, {0: shim_words, 1: mutant})
    _ = await replay_waveform_on_rtl(dut, wf.__class__(first.waveform().wires, 1000), mbox_state)
    assert bus_state["violations"], "negative control failed: WCTL UIO_DIR, 0x40 did not trip the monitor"

    bus_state["active"] = False
    mbox_state["active"] = False
    await ClockCycles(dut.clk, 2)
