"""Cocotb RTL equivalence bench for `classify_roster.asm`, the roster-capable
one-step candidate, on the full-roster set (issue #891).

Replays every trace of the pinned set (`roster.py`, `roster_set.json`,
SHA-256 verified first) on `tt_um_2amlogic_protocol_emulator` with the
committed `firmware/roster_tree/classify_roster.hex` on Engine 1, under
`klt functional-verification`
(`verification/request-firmware-classify-roster-tree.json`), and asserts exact
`(answer, commit_ns)` agreement with the host model
`classifier/roster_tree.py` on every trace, with the bus row never driven.

No accuracy is computed here: score the JSONL this bench writes
(`CLASSIFY_ROSTER_RESULTS_JSONL`) with
`roster_members.py --results FILE`.
`CLASSIFY_ROSTER_SHARD=i/n` replays every n-th trace from the i-th.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import cocotb
import json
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
from classifier import answers, roster, roster_members, roster_tree, score, traces  # noqa: E402
from firmware_artifacts import parse_hex_image  # noqa: E402
# helpers only: no test is imported, so this module's tests are the only ones run
from test_firmware_classify_rules import (  # noqa: E402
    BUS_ROW_MASK,
    CLK_PERIOD_NS,
    ENGINE0_TRIGGER_SHIM,
    load_banked_programs,
    mbox_commit_watcher,
    passive_bus_watchdog,
    replay_waveform_on_rtl,
    start_clock,
)

CLASSIFY_HEX = REPO_ROOT / "firmware" / "roster_tree" / "classify_roster.hex"


@cocotb.test()
async def test_roster_tree_equivalence_and_negative_controls(dut) -> None:
    """Every roster trace: the firmware on the RTL gives the host model's answer
    at the host model's cycle, and never drives the bus row."""
    words = parse_hex_image(CLASSIFY_HEX)
    pin = json.loads(roster.MANIFEST.read_text(encoding="utf-8"))["sets"][roster.ROSTER]
    trace_set = roster.generate_roster()
    assert len(trace_set) == pin["traces"] == 1000
    assert roster.set_digest(trace_set) == pin["sha256"]
    shard = os.environ.get("CLASSIFY_ROSTER_SHARD")
    if shard:
        index, count = map(int, shard.split("/"))
        if not 0 <= index < count <= len(trace_set):
            raise ValueError(f"invalid shard {shard!r}, expected zero-based index/count")
        trace_set = trace_set[index::count]

    # The replay helper decodes the mailbox byte with `answers.decode_answer`,
    # which knows the five-name table only.  Give this simulation process the
    # roster's table instead.
    answers.BYTE_TO_ANSWER.clear()
    answers.BYTE_TO_ANSWER.update(roster_tree.BYTE_TO_ANSWER)

    start_clock(dut)
    shim_words = list(asm.assemble_text(ENGINE0_TRIGGER_SHIM, source_name="<trigger_shim>").words)
    dut.ena.value = 1
    dut.ui_in.value = 0x80
    dut.uio_in.value = answers.BUS_WIRE_MASK
    dut.rst_n.value = 0
    await Timer(1, unit="ps")
    assert (int(dut.uio_oe.value) & BUS_ROW_MASK) == 0
    bus_state = {"active": True, "bus_mask": BUS_ROW_MASK, "violations": []}
    mbox_state = {"active": True, "armed": False, "commit_ps": None, "commit_byte": None,
                  "event": cocotb.triggers.Event()}
    cocotb.start_soon(passive_bus_watchdog(dut, bus_state))
    cocotb.start_soon(mbox_commit_watcher(dut, mbox_state))
    await load_banked_programs(dut, {0: shim_words, 1: words})

    rtl_results = []
    mismatches = []
    for tr in trace_set:
        wf = tr.waveform()
        expected = roster_tree.classify(wf)
        got = await replay_waveform_on_rtl(dut, wf, mbox_state)
        assert not bus_state["violations"], f"passive-bus violation on {tr.trace_id}: {bus_state['violations'][:3]}"
        if got != expected:
            mismatches.append((tr.trace_id, expected, got))
            if len(mismatches) >= 5:
                break
        rtl_results.append(roster_members.MemberResult(tr.trace_id, got[0], got[1]))
    assert not mismatches, f"model <-> RTL mismatches (model, rtl): {mismatches}"
    assert len(rtl_results) == len(trace_set)

    out_env = os.environ.get("CLASSIFY_ROSTER_RESULTS_JSONL")
    if out_env:
        score.write_results(rtl_results, out_env)
        assert roster_members.read_results(out_env) == rtl_results

    # Comparator negative control: a ten-edge pulse train commits; a changed
    # answer or a one-cycle change of commit time must not compare equal.
    edges = tuple((20_000 + 2_000 * k, k % 2) for k in range(10))
    control = traces.Waveform((traces.Wire(1, edges),), 5_000_000)
    expected = roster_tree.classify(control)
    answer, commit_ns = await replay_waveform_on_rtl(dut, control, mbox_state)
    assert (answer, commit_ns) == expected and commit_ns is not None
    assert ("usb_ls" if answer != "usb_ls" else "uart", commit_ns) != expected
    assert (answer, commit_ns + CLK_PERIOD_NS) != expected

    # Passive-bus hardware negative control on the real RTL.
    mutant = list(asm.assemble_text(
        "LDI R0, 0x40\nWCTL UIO_DIR, R0\nLDI R0, 0xC0\nWCTL MBOX_DATA, R0\nOUT UO_OUT, R0\nHALT\n",
        source_name="<bus_drive_mutant>").words)
    await load_banked_programs(dut, {0: shim_words, 1: mutant})
    await replay_waveform_on_rtl(dut, traces.Waveform(control.wires, 1000), mbox_state)
    assert bus_state["violations"], "negative control failed: WCTL UIO_DIR, 0x40 did not trip the monitor"

    bus_state["active"] = False
    mbox_state["active"] = False
    await ClockCycles(dut.clk, 2)
