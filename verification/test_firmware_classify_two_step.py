"""Cocotb RTL bench for the two-step classifier (issue #891), on
`classify_rules_top` under `klt functional-verification`
(`verification/request-firmware-classify-two-step.json`).

1. **From flash.**  Cold power-up with only the SPI flash model: the boot ROM
   loads `supervisor.asm`, which loads step one from slot 1 into Engine 1.
   Step one's verdict byte makes the supervisor load that family's image into
   the same engine.  No testbench write reaches any program memory.  For each
   case both answers and commit cycles must equal the host model
   `classifier/two_step.py`, and the hand-over must take the model's
   `load_cycles` exactly, which depends on the supervisor's polling phase.  `uio_oe[7:4]`
   stays 0 throughout.
2. **Every trace.**  Each image replays, on the RTL, every trace of the pinned
   set that the model sends to it (step one: all 1,000), loaded directly into
   Engine 1.  Exact `(answer, commit_ns)` agreement with the host model.

No accuracy is computed here: score the JSONL (`CLASSIFY_TWO_STEP_RESULTS_JSONL`)
with `two_step.py --results FILE`.  `CLASSIFY_TWO_STEP_SHARD=i/n` replays every
n-th trace from the i-th; only shard 0 runs the from-flash test.
CLASSIFY_TWO_STEP_SET=independent-roster-v1 selects the independent source
for test_two_step_every_trace only. Cold boots always use roster-v4.
`CLASSIFY_TWO_STEP_LOAD_JSON` receives the from-flash measurements.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, Event, First, Timer, ValueChange
from cocotb.utils import get_sim_time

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
import mkflash  # noqa: E402
from classifier import answers, roster, roster_tree, traces, two_step  # noqa: E402
from firmware_artifacts import parse_hex_image  # noqa: E402
# helpers only: no test function is imported
from test_firmware_classify_rules import (  # noqa: E402
    BUS_ROW_MASK,
    CLK_PERIOD_NS,
    ENGINE0_TRIGGER_SHIM,
    load_banked_programs,
    mbox_commit_watcher,
    merge_waveform_uio_events,
    passive_bus_watchdog,
    replay_waveform_on_rtl,
    start_clock,
)
from test_firmware_supervisor import SUPERVISOR_HEX, ColdBootRig, build_multi_slot_flash  # noqa: E402

HEX_DIR = REPO_ROOT / "firmware" / "two_step"
#: Traces whose final answer changed with the supervisor's polling phase when
#: the model used one load time per family.
PHASE_CASES = ("roster-v4-swd-gen-00009", "roster-v4-swd-gen-00022", "roster-v4-ws2812-gen-00045")


def image(family=None) -> list:
    name = "step_one" if family is None else "step_two_" + family.replace("-", "_")
    return parse_hex_image(HEX_DIR / f"{name}.hex")


def pinned_set() -> list:
    pin = json.loads(roster.MANIFEST.read_text(encoding="utf-8"))["sets"][roster.ROSTER]
    trace_set = roster.generate_roster()
    assert len(trace_set) == pin["traces"] == 1000
    assert roster.set_digest(trace_set) == pin["sha256"]
    return trace_set


def shard():
    text = os.environ.get("CLASSIFY_TWO_STEP_SHARD")
    if not text:
        return 0, 1
    index, count = map(int, text.split("/"))
    assert 0 <= index < count, f"invalid shard {text!r}"
    return index, count


def flash_cases(trace_set, trees) -> list:
    """One shortest trace per family that the model names exactly, one unknown
    trace step one calls unknown, and the shortest USB low-speed trace (DR 0036
    decision 3 names it)."""
    cases, wanted = [], set(two_step.FAMILIES) | {"unknown"}
    for tr in sorted(trace_set, key=lambda t: (t.duration_ns, t.trace_id)):
        family = None if tr.label == traces.UNKNOWN else roster.FAMILY[tr.label]
        key = family or "unknown"
        if key not in wanted:
            continue
        got = two_step.classify(tr.waveform(), trees)
        if got.answer == tr.label and got.family == family:
            wanted.discard(key)
            cases.append(tr)
    assert not wanted, f"no trace for {wanted}"
    usb = min((t for t in trace_set if t.label == "usb_ls"), key=lambda t: (t.duration_ns, t.trace_id))
    if usb not in cases:
        cases.append(usb)
    by_id = {t.trace_id: t for t in trace_set}
    cases.extend(by_id[i] for i in PHASE_CASES)
    return cases


async def drive_stream(rig, waveform, base_ps: int) -> None:
    init, events = merge_waveform_uio_events(waveform)
    for t_ns, value in events:
        target = base_ps + t_ns * 1000
        now = round(float(get_sim_time("ps")))
        if target > now:
            await Timer(target - now, unit="ps")
        for pin in range(4, 8):
            rig.pads.drive(pin, (value >> pin) & 1)


async def engine1_run(chip, state: int) -> int:
    while (int(chip.eng_run_mask.value) >> 1) & 1 != state:
        await ValueChange(chip.eng_run_mask)
    return round(float(get_sim_time("ps")))


async def next_commit(mbox, limit_cycles: int):
    if mbox["commit_ps"] is None:
        await First(mbox["event"].wait(), Timer(limit_cycles * CLK_PERIOD_NS, unit="ns"))
    assert mbox["commit_ps"] is not None, "no verdict within the horizon"
    got = mbox["commit_ps"], mbox["commit_byte"]
    mbox.update(commit_ps=None, commit_byte=None, event=Event())
    return got


async def run_from_flash(dut, flash: bytes, trace, trees) -> dict:
    chip = dut.u_dut
    wf = trace.waveform()
    model = two_step.classify(wf, trees)
    assert model.one_ns is not None
    stream = two_step.scoring_trace(trace).waveform()
    rig = ColdBootRig(dut, flash)
    for pin, wire in zip(range(4, 8), list(wf.wires) + [None] * (4 - len(wf.wires))):
        rig.pads.drive(pin, 1 if wire is None else wire.initial)
    mbox = {"active": True, "armed": True, "commit_ps": None, "commit_byte": None, "event": Event()}
    bus = {"active": True, "bus_mask": BUS_ROW_MASK, "violations": []}
    tasks = []
    await rig.power_up()
    tasks.append(cocotb.start_soon(passive_bus_watchdog(dut, bus)))
    tasks.append(cocotb.start_soon(mbox_commit_watcher(dut, mbox)))

    launch_one = await engine1_run(chip, 1)
    tasks.append(cocotb.start_soon(drive_stream(rig, stream, launch_one - 500)))
    limit = two_step.step_one_view(wf).duration_ns // CLK_PERIOD_NS
    commit_one, byte_one = await next_commit(mbox, limit)
    one_ns = (commit_one - launch_one) // 1000
    assert one_ns == model.one_ns, (trace.trace_id, "step one commit", model.one_ns, one_ns)
    assert byte_one == two_step.step_one_byte(model.family), (trace.trace_id, model.family, hex(byte_one))

    row = {"trace": trace.trace_id, "label": trace.label, "family": model.family,
           "step_one_cycles": one_ns // CLK_PERIOD_NS, "load_cycles": None,
           "step_two_cycles": None, "answer": traces.UNKNOWN, "commit_ns": one_ns}
    if model.family is not None:
        await engine1_run(chip, 0)
        launch_two = await engine1_run(chip, 1)
        start_ns = (launch_two - launch_one) // 1000
        load = (launch_two - commit_one) // (CLK_PERIOD_NS * 1000)
        assert start_ns == model.start_ns, (trace.trace_id, "step two start", model.start_ns, start_ns)
        view = two_step.step_two_view(wf, start_ns)
        assert model.commit_ns is not None, (trace.trace_id, "model gives no step-two answer")
        commit_two, byte_two = await next_commit(mbox, view.duration_ns // CLK_PERIOD_NS)
        got = (roster_tree.BYTE_TO_ANSWER[byte_two], (commit_two - launch_two) // 1000)
        final = (got[0], start_ns + got[1])
        assert final == (model.answer, model.commit_ns), (trace.trace_id, "final", model, final)
        row.update(load_cycles=load, step_two_cycles=got[1] // CLK_PERIOD_NS, answer=got[0],
                   commit_ns=final[1])
        # Let the supervisor act on the member byte: its peer slot is erased
        # here, so the CRC check must leave Engine 2 stopped.
        await ClockCycles(dut.clk, 60_000)
    else:
        await ClockCycles(dut.clk, 200)

    assert (int(chip.eng_run_mask.value) >> 2) == 0, "a peer engine started from erased flash"
    assert not bus["violations"], bus["violations"][:3]
    assert (int(dut.uio_oe.value) & BUS_ROW_MASK) == 0
    for pm in (chip.u_prog_mem, chip.u_eng1_pm, chip.u_eng2_pm, chip.u_eng3_pm):
        assert int(pm.serial_loaded.value) == 0, "a program memory was loaded over serial"
    mbox["active"] = bus["active"] = False
    for task in tasks:
        task.kill()
    rig.stop()
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 4)
    return row


@cocotb.test()
async def test_two_step_from_flash(dut) -> None:
    if shard()[0] != 0:
        return
    trace_set = pinned_set()
    trees = two_step.load_trees()
    slots = {1: mkflash.build_image(image())}
    for index, family in enumerate(two_step.FAMILIES):
        slots[two_step.FIRST_SLOT + index] = mkflash.build_image(image(family))
    flash = build_multi_slot_flash(parse_hex_image(SUPERVISOR_HEX), slots)
    start_clock(dut)
    rows = []
    for trace in flash_cases(trace_set, trees):
        rows.append(await run_from_flash(dut, flash, trace, trees))
        dut._log.info(f"from flash: {rows[-1]}")
    out = os.environ.get("CLASSIFY_TWO_STEP_LOAD_JSON")
    if out:
        Path(out).write_text(json.dumps(rows, indent=1, sort_keys=True) + "\n", encoding="utf-8")


@cocotb.test()
async def test_two_step_every_trace(dut) -> None:
    """Every image on every trace the model sends to it, then negative controls."""
    from classifier import independent_roster

    source = os.environ.get("CLASSIFY_TWO_STEP_SET", roster.ROSTER)
    assert source in (roster.ROSTER, independent_roster.SPLIT), f"unknown set {source!r}"
    trace_set = pinned_set() if source == roster.ROSTER else independent_roster.pinned_set()
    dut._log.info(f"two-step replay on {source}")
    index, count = shard()
    trace_set = trace_set[index::count]
    trees = two_step.load_trees()
    models = {t.trace_id: two_step.classify(t.waveform(), trees) for t in trace_set}

    # Give the replay helper this simulation's byte table.
    table = dict(roster_tree.BYTE_TO_ANSWER)
    step_one_names = {two_step.step_one_byte(f): f for f in two_step.FAMILIES}
    step_one_names[answers.UNKNOWN_BYTE] = traces.UNKNOWN

    def use(names):
        answers.BYTE_TO_ANSWER.clear()
        answers.BYTE_TO_ANSWER.update(names)

    start_clock(dut)
    shim = list(asm.assemble_text(ENGINE0_TRIGGER_SHIM, source_name="<trigger_shim>").words)
    dut.ena.value = 1
    dut.ui_in.value = 0x80
    dut.uio_in.value = answers.BUS_WIRE_MASK
    dut.rst_n.value = 0
    await Timer(1, unit="ps")
    bus = {"active": True, "bus_mask": BUS_ROW_MASK, "violations": []}
    mbox = {"active": True, "armed": False, "commit_ps": None, "commit_byte": None, "event": Event()}
    cocotb.start_soon(passive_bus_watchdog(dut, bus))
    cocotb.start_soon(mbox_commit_watcher(dut, mbox))

    stages = {}
    use(step_one_names)
    await load_banked_programs(dut, {0: shim, 1: image()})
    for done, tr in enumerate(trace_set):
        if done % 50 == 0:
            dut._log.info(f"step one: {done}/{len(trace_set)}")
        want = models[tr.trace_id]
        got = await replay_waveform_on_rtl(dut, two_step.step_one_view(tr.waveform()), mbox)
        verdict = None if want.one_ns is None else (want.family or traces.UNKNOWN)
        assert got == (verdict, want.one_ns), (tr.trace_id, "step one", (verdict, want.one_ns), got)
        unknown = got[0] == traces.UNKNOWN
        stages[tr.trace_id] = two_step.TwoStep(None if unknown else got[0], got[1], None,
                                               got[0] if unknown else None, got[1] if unknown else None)

    use(table)
    for family in two_step.FAMILIES:
        dut._log.info(f"step two: {family}")
        await load_banked_programs(dut, {0: shim, 1: image(family)})
        for tr in trace_set:
            want = models[tr.trace_id]
            if want.family != family:
                continue
            view = two_step.step_two_view(tr.waveform(), want.start_ns)
            got = await replay_waveform_on_rtl(dut, view, mbox)
            rtl = (got[0], None if got[1] is None else want.start_ns + got[1])
            assert rtl == (want.answer, want.commit_ns), (tr.trace_id, family, want, rtl)
            # `start_ns` is applied by the harness; the from-flash test checks it.
            stages[tr.trace_id] = stages[tr.trace_id]._replace(
                start_ns=want.start_ns, answer=rtl[0], commit_ns=rtl[1])
    assert not bus["violations"], bus["violations"][:3]
    assert len(stages) == len(trace_set)

    out = os.environ.get("CLASSIFY_TWO_STEP_RESULTS_JSONL")
    if out:
        two_step.write_stages(stages, out)
        assert two_step.read_stages(out) == stages

    # Comparator negative control: a changed answer or a one-cycle shift of
    # the commit must not compare equal.
    edges = tuple((20_000 + 2_000 * k, k % 2) for k in range(20))
    control = traces.Waveform((traces.Wire(1, edges),), 5_000_000)
    tree = trees["step_two"][two_step.FAMILIES[-1]]
    expected = roster_tree.classify_with(tree, control)
    got = await replay_waveform_on_rtl(dut, control, mbox)
    assert got == expected and got[1] is not None
    assert ("usb_ls" if got[0] != "usb_ls" else "uart", got[1]) != expected
    assert (got[0], got[1] + CLK_PERIOD_NS) != expected

    # Passive-bus negative control on the real RTL.
    mutant = list(asm.assemble_text(
        "LDI R0, 0x40\nWCTL UIO_DIR, R0\nLDI R0, 0xC0\nWCTL MBOX_DATA, R0\nOUT UO_OUT, R0\nHALT\n",
        source_name="<bus_drive_mutant>").words)
    await load_banked_programs(dut, {0: shim, 1: mutant})
    await replay_waveform_on_rtl(dut, traces.Waveform(control.wires, 1000), mbox)
    assert bus["violations"], "negative control failed: the monitor did not trip"
    bus["active"] = mbox["active"] = False
    await ClockCycles(dut.clk, 2)
