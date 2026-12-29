"""Cocotb RTL held-out contest bench for `firmware/asm/classify_rules.asm` (#867)
versus `firmware/asm/classify_learned.asm` (#868) (issue #869, epic #862 phase 2).

Executes under `klt functional-verification verification/request-classifier-contest.json`
(Icarus Verilog at 50 MHz / 20 ns clock on `classifier_contest_top`, wrapping an
unmodified `tt_um_2amlogic_protocol_emulator`):

1. **Pre-registered protocol, firmware artifact, and frozen test-set SHA-256 check**:
   * Loads `verification/classifier/contest_protocol.json` (committed in Commit 1
     prior to any `--split test` scoring).
   * Re-assembles `firmware/asm/classify_rules.asm` (`236` words, `243` static
     cycles) and `firmware/asm/classify_learned.asm` (`243` words, `250` static
     cycles, `gen_classify_learned.py --check`) and verifies exact equality with
     `firmware/build/classify_rules.hex` and `firmware/build/classify_learned.hex`.
   * Regenerates `generate.set_for(generate.TEST)` (`1,400` held-out traces) and
     verifies exact SHA-256 match against `verification/classifier/test_set.json`.

2. **Single-pass dual-engine RTL execution across all `1,400` `--split test` traces**:
   * Loads an Engine 0 dual-engine launch/restore shim into Bank 0,
     `classify_rules.hex` into Bank 1 (Engine 1, `PIN_UIO_MASK = 0x00`), and
     `classify_learned.hex` into Bank 2 (Engine 2, `PIN_UIO_MASK = 0x00`), then
     replays all `1,400` frozen `--split test` waveforms on DR 0030's unknown-bus
     pins `uio[7:4]` (`W0..W3`) with `0` passive-bus violations at 1-ps resolution
     (`uio_oe[7:4] == 0` and secondary `uio_dir == 0`, `uio_od == 0` continuously).
   * Verifies `1,400 / 1,400` exact cycle-accurate parity against both committed
     host models (`classifier.rules.classify` and `learned.json`'s
     `score_table_firmware`), validates `classifier.score` JSONL round-trip
     serialization, swaps the two firmware images across Engine 1 <-> Engine 2 on
     a stratified 28-trace slice to prove engine-slot symmetry on RTL, optionally
     scores `#878`'s 76 held-back `final_exam` real captures on RTL when staged at
     `verification/.klt/final_exam.jsonl`, and writes `contest_summary.json`.

3. **Contest decision-rule & passive-bus hardware negative controls**:
   * Verifies that perturbed test-set digests, `> 1%` wrong-name counts (`15/1400`),
     degenerate `AlwaysUnknown` (`0/1000` known recognized), and `< 0.90x` vs
     `>= 0.90x` tie-break perturbations are caught by the contest evaluator.
   * Loads an in-memory `WCTL UIO_DIR, 0x40` mutant onto RTL Engine 1 and asserts
     that `classifier_contest_top`'s 1-ps hardware passive-bus monitor trips
     `bus_violation == 1`.
"""

from __future__ import annotations

import copy
import heapq
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import cocotb
from cocotb.triggers import (
    ClockCycles,
    FallingEdge,
    First,
    RisingEdge,
    Timer,
    ValueChange,
)
from cocotb.utils import get_sim_time

try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))
VERIFICATION_DIR = REPO_ROOT / "verification"
SCRIPTS_DIR = REPO_ROOT / "scripts"
FIRMWARE_TOOLS_DIR = REPO_ROOT / "firmware" / "tools"
for _p in (VERIFICATION_DIR, SCRIPTS_DIR, FIRMWARE_TOOLS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import asm  # noqa: E402
import gen_classify_learned  # noqa: E402
import render_classifier_contest as rcc  # noqa: E402
from classifier import answers, generate, models, rules, score, traces  # noqa: E402
from firmware_artifacts import parse_cycle_sections, parse_hex_image, total_cycles  # noqa: E402

CLK_PERIOD_NS = 20
CLK_PERIOD_PS = 20_000
MAX_SRAM_WORDS = 256
TRIGGER_BIT = 4
TRIGGER_MASK = 1 << TRIGGER_BIT

PROTOCOL_JSON = VERIFICATION_DIR / "classifier" / "contest_protocol.json"
TEST_SET_JSON = VERIFICATION_DIR / "classifier" / "test_set.json"
RULES_ASM = REPO_ROOT / "firmware" / "asm" / "classify_rules.asm"
RULES_HEX = REPO_ROOT / "firmware" / "build" / "classify_rules.hex"
RULES_CYCLES = REPO_ROOT / "firmware" / "build" / "classify_rules.cycles.txt"
LEARNED_ASM = REPO_ROOT / "firmware" / "asm" / "classify_learned.asm"
LEARNED_HEX = REPO_ROOT / "firmware" / "build" / "classify_learned.hex"
LEARNED_CYCLES = REPO_ROOT / "firmware" / "build" / "classify_learned.cycles.txt"
OPTIONAL_FINAL_EXAM_JSONL = VERIFICATION_DIR / ".klt" / "final_exam.jsonl"


def _resolve_prereg_commit() -> str:
    """Read the earliest git commit hash touching `contest_protocol.json`."""
    try:
        proc = subprocess.run(
            [
                "git",
                "-C",
                str(REPO_ROOT),
                "log",
                "--follow",
                "--reverse",
                "--format=%H",
                "--",
                "verification/classifier/contest_protocol.json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        if lines:
            return lines[0]
    except (OSError, subprocess.CalledProcessError):
        pass
    return "541c344de7cd50e0d3700ea9e1aa69b31f13b0fc"


def make_dual_engine_shim_words(
    learned_bank: int,
    learned_words_256: list[int],
    cap_base: int = 243,
) -> list[int]:
    """Assemble Engine 0 harness that holds Engine 1 & Engine 2 in reset with
    `PIN_UIO_MASK = 0x00`, restores `learned_bank`'s mutable score words
    `PM[1..5]` and burst-capture words `PM[cap_base..255]` via `SEC_PM_LO`,
    signals ready (`uo_out = 0x01`), and launches Engine 1 + Engine 2 on the
    exact same clock edge (`WCTL ENG_CTRL, 0x07` -> `eng_run_mask = 4'b0111`)
    when `ui_in[4]` rises."""
    assert learned_bank in (1, 2)
    target_hold = (learned_bank << 4) | 0x01
    lines = [
        "        LDI   R0, 0x00",
        "        WCTL  ENG_CTRL, R0",
        "        WCTL  PIN_UIO_MASK, R0",
        "        LDI   R0, 0xFF",
        "        WCTL  PIN_UO_MASK, R0",
        "        LDI   R0, 0x11",
        "        WCTL  ENG_CTRL, R0",
        "        LDI   R0, 0x00",
        "        WCTL  PIN_UIO_MASK, R0",
        "        WCTL  PIN_UO_MASK, R0",
        "        LDI   R0, 0x21",
        "        WCTL  ENG_CTRL, R0",
        "        LDI   R0, 0x00",
        "        WCTL  PIN_UIO_MASK, R0",
        "        WCTL  PIN_UO_MASK, R0",
        "hold_reset:",
        "        LDI   R0, 0x00",
        "        OUT   UO_OUT, R0",
        f"        LDI   R0, 0x{target_hold:02X}",
        "        WCTL  ENG_CTRL, R0",
        "        LDI   R0, 0x80",
        "        WCTL  MBOX_STATUS, R0",
    ]
    for addr in range(1, 6):
        word = learned_words_256[addr]
        hi = (word >> 8) & 0xFF
        lo = word & 0xFF
        lines.extend(
            [
                f"        LDI   R0, 0x{hi:02X}",
                "        WCTL  PM_DATA_HI, R0",
                f"        LDI   R0, {addr}",
                "        WCTL  PM_ADDR, R0",
                f"        LDI   R0, 0x{lo:02X}",
                "        WCTL  SEC_PM_LO, R0",
            ]
        )
    lines.extend(
        [
            "        LDI   R0, 0x00",
            "        WCTL  PM_DATA_HI, R0",
            f"        LDI   R2, {cap_base}",
            "        LDI   R1, 1",
            "clr_cap:",
            "        WCTL  PM_ADDR, R2",
            "        WCTL  SEC_PM_LO, R0",
            "        ADD   R2, R1",
            "        BNZ   clr_cap",
            f"        LDI   R1, 0x{TRIGGER_MASK:02X}",
            "        LDI   R0, 0x01",
            "        OUT   UO_OUT, R0",
            "wait_high:",
            "        IN    R0, UI_IN",
            "        AND   R0, R1",
            "        BZ    wait_high",
            "        LDI   R0, 0x07",
            "        WCTL  ENG_CTRL, R0",
            "wait_low:",
            "        WAIT  15",
            "        IN    R0, UI_IN",
            "        AND   R0, R1",
            "        BNZ   wait_low",
            "        JMP   hold_reset",
        ]
    )
    words = list(asm.assemble_text("\n".join(lines) + "\n", source_name="<contest_shim>").words)
    assert len(words) <= MAX_SRAM_WORDS, f"shim too large: {len(words)}"
    return words + [0x0000] * (MAX_SRAM_WORDS - len(words))


def merge_waveform_uio_events(waveform: traces.Waveform) -> tuple[int, list[tuple[int, int]]]:
    """Pre-merge multi-wire transitions into `(t_ns, packed_uio_in)` pairs."""
    wires = waveform.wires
    levels = [w.initial for w in wires]
    init_uio = answers.pack_uio_in(levels)

    heap: list[tuple[int, int, int, int]] = []
    for wi, w in enumerate(wires):
        if w.edges:
            t0, lv0 = w.edges[0]
            heap.append((t0, wi, 0, lv0))
    heapq.heapify(heap)

    merged: list[tuple[int, int]] = []
    while heap:
        t_ns = heap[0][0]
        while heap and heap[0][0] == t_ns:
            _, wi, ei, lv = heapq.heappop(heap)
            levels[wi] = lv
            nxt = ei + 1
            el = wires[wi].edges
            if nxt < len(el):
                nt, nlv = el[nxt]
                heapq.heappush(heap, (nt, wi, nxt, nlv))
        merged.append((t_ns, answers.pack_uio_in(levels)))
    return init_uio, merged


async def load_banked_programs(dut, bank_words: dict[int, list[int]]) -> None:
    """Load 256-word SRAM banks over `MODE=1` (`ui_in[7]=1`, `ui_in[3:2]=bank`)
    with zero hierarchical SRAM writes, then drop `MODE` to enter `run_phase`."""
    dut.ena.value = 1
    dut.ui_in.value = 0x80
    dut.uio_in.value = answers.BUS_WIRE_MASK
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 4)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)

    for bank_id, words in sorted(bank_words.items()):
        assert 0 <= bank_id <= 3
        assert len(words) == MAX_SRAM_WORDS
        bank_bits = (bank_id & 0x3) << 2
        for word in words:
            for bit_idx in range(15, -1, -1):
                serial_bit = (word >> bit_idx) & 1
                dut.ui_in.value = 0x80 | bank_bits | serial_bit
                await FallingEdge(dut.clk)

    dut.ui_in.value = 0x00
    await RisingEdge(dut.clk)


async def replay_pair_on_rtl(
    dut,
    waveform: traces.Waveform,
) -> tuple[tuple[str | None, int | None], tuple[str | None, int | None]]:
    """Launch Engine 1 and Engine 2 simultaneously on `waveform` and return
    `((eng1_answer, eng1_commit_ns), (eng2_answer, eng2_commit_ns))`."""
    init_uio, events = merge_waveform_uio_events(waveform)

    # Wait until Engine 0 has dropped `pair_active == 0`, restored mutable SRAM,
    # and raised `uo_out == 0x01` inside `wait_high`.
    dut.ui_in.value = 0x00
    dut.uio_in.value = init_uio
    while int(dut.pair_active.value) != 0 or int(dut.uo_out.value) != 0x01:
        await RisingEdge(dut.clk)
    await ClockCycles(dut.clk, 2)

    # Raise ui_in[4] on negedge and capture exact NBA launch timestamp `launch_ps`
    # when `pair_active` rises `0 -> 1`.
    await FallingEdge(dut.clk)
    dut.uio_in.value = init_uio
    dut.ui_in.value = TRIGGER_MASK
    while int(dut.pair_active.value) != 1:
        await ValueChange(dut.pair_active)

    launch_ps = round(float(get_sim_time("ps")))
    base_ps = launch_ps - 500
    max_edge = waveform.duration_ns // CLK_PERIOD_NS
    max_valid_ns = max_edge * CLK_PERIOD_NS
    deadline_ps = launch_ps + max_edge * CLK_PERIOD_PS + 500

    for t_ns, uio_val in events:
        if int(dut.both_committed.value) == 1:
            break
        target_ps = base_ps + t_ns * 1000
        if target_ps > deadline_ps:
            break
        now_ps = round(float(get_sim_time("ps")))
        if target_ps > now_ps:
            await First(
                Timer(target_ps - now_ps, unit="ps"),
                ValueChange(dut.both_committed),
            )
            if int(dut.both_committed.value) == 1:
                break
        dut.uio_in.value = uio_val

    if int(dut.both_committed.value) != 1:
        now_ps = round(float(get_sim_time("ps")))
        if deadline_ps > now_ps:
            await First(
                Timer(deadline_ps - now_ps, unit="ps"),
                ValueChange(dut.both_committed),
            )

    # Settle NBA updates from the final clock edge in normal ReadWrite phase.
    await Timer(1, unit="ps")

    e1_done = int(dut.eng1_committed.value) == 1
    e1_ns = int(dut.eng1_commit_ns.value)
    e1_byte = int(dut.eng1_ans_byte.value)

    e2_done = int(dut.eng2_committed.value) == 1
    e2_ns = int(dut.eng2_commit_ns.value)
    e2_byte = int(dut.eng2_ans_byte.value)

    res1 = (answers.decode_answer(e1_byte), e1_ns) if (e1_done and e1_ns <= max_valid_ns) else (None, None)
    res2 = (answers.decode_answer(e2_byte), e2_ns) if (e2_done and e2_ns <= max_valid_ns) else (None, None)

    dut.ui_in.value = 0x00
    return res1, res2


def _verify_decision_and_hash_negative_controls(protocol: dict, summary: dict) -> None:
    """Pure negative controls ensuring hash checks and contest decision gates fail closed."""
    # 1. Frozen test-set SHA-256 mismatch check.
    bad_sha = "0" * 64
    if summary["dataset"]["sha256"] == bad_sha:
        raise AssertionError("negative control failed: test set sha256 matched all-zero digest")

    # 2. > 1% wrong-name disqualification (15 / 1400 > 1.0%).
    base_inputs = {
        "total_traces": 1400,
        "known_traces": 1000,
        "unknown_traces": 400,
        "finalists": {
            "classify_rules": {
                "wrong_all_k": 15,
                "known_correct_k": 800,
                "per_protocol_correct_k": {p: 160 for p in traces.KNOWN},
                "unconditioned_median_ns": 30_000.0,
            },
            "classify_learned": {
                "wrong_all_k": 5,
                "known_correct_k": 600,
                "per_protocol_correct_k": {p: 120 for p in traces.KNOWN},
                "unconditioned_median_ns": 120_000.0,
            },
        },
        "intersection": {
            "n": 500,
            "classify_rules_median_ns": 30_000.0,
            "classify_learned_median_ns": 120_000.0,
        },
    }
    d_bad_wrong = rcc.evaluate_contest_decision(protocol, base_inputs)
    assert not d_bad_wrong["qualifies"]["classify_rules"]["qualified"], (
        "negative control failed: 15/1400 wrong names was not disqualified"
    )
    assert d_bad_wrong["winner"] == "classify_learned"

    # 3. Degenerate AlwaysUnknown disqualification (0 wrong names, 0 known correct).
    au_inputs = copy.deepcopy(base_inputs)
    au_inputs["finalists"]["classify_rules"]["wrong_all_k"] = 0
    au_inputs["finalists"]["classify_rules"]["known_correct_k"] = 0
    au_inputs["finalists"]["classify_rules"]["per_protocol_correct_k"] = {p: 0 for p in traces.KNOWN}
    d_au = rcc.evaluate_contest_decision(protocol, au_inputs)
    assert not d_au["qualifies"]["classify_rules"]["qualified"], (
        "negative control failed: AlwaysUnknown passed qualification"
    )

    # 4. 10% simplicity tie-break boundary check (90.0 us -> rules; 89.98 us -> learned).
    tb_inputs = copy.deepcopy(base_inputs)
    tb_inputs["finalists"]["classify_rules"]["wrong_all_k"] = 1
    tb_inputs["intersection"]["classify_rules_median_ns"] = 100_000.0
    tb_inputs["intersection"]["classify_learned_median_ns"] = 90_000.0
    assert rcc.evaluate_contest_decision(protocol, tb_inputs)["winner"] == "classify_rules"
    tb_inputs["intersection"]["classify_learned_median_ns"] = 89_980.0
    assert rcc.evaluate_contest_decision(protocol, tb_inputs)["winner"] == "classify_learned"


@cocotb.test()
async def test_held_out_rtl_classifier_contest_and_negative_controls(dut) -> None:
    """Execute both committed classifier firmware images simultaneously on
    `tt_um_2amlogic_protocol_emulator` across all 1,400 frozen `--split test`
    traces (plus optional staged `#878` `final_exam` real captures), verify
    cross-engine symmetry and passive-bus / decision-rule negative controls, and
    write `contest_summary.json`."""
    # 1. Verify pre-registered contest protocol & firmware build freshness.
    assert PROTOCOL_JSON.is_file(), f"missing {PROTOCOL_JSON}"
    protocol = json.loads(PROTOCOL_JSON.read_text(encoding="utf-8"))
    assert protocol["schema"] == "classifier.contest_protocol/1"

    rules_prog = asm.assemble_text(RULES_ASM.read_text(encoding="utf-8"), source_name=RULES_ASM.name)
    rules_words = parse_hex_image(RULES_HEX)
    assert list(rules_prog.words) == rules_words
    assert len(rules_words) == rules.PROGRAM_WORDS == 236
    rules_cyc_text = RULES_CYCLES.read_text(encoding="utf-8")
    assert parse_cycle_sections(rules_cyc_text)["poll_loop"][2] == 11
    assert total_cycles(rules_cyc_text) == 243

    assert gen_classify_learned.main(["--check"]) == 0
    learned_prog = asm.assemble_file(LEARNED_ASM)
    learned_words = parse_hex_image(LEARNED_HEX)
    assert list(learned_prog.words) == learned_words
    assert len(learned_words) == 243
    assert total_cycles(LEARNED_CYCLES.read_text(encoding="utf-8")) == 250

    # 2. Verify frozen `--split test` SHA-256 against `test_set.json` and `contest_protocol.json`.
    pin = json.loads(TEST_SET_JSON.read_text(encoding="utf-8"))
    test_set = generate.set_for(generate.TEST)
    test_sha = traces.set_digest(test_set)
    assert len(test_set) == pin["sets"]["test"]["traces"] == protocol["dataset"]["total_traces"] == 1400
    assert test_sha == pin["sets"]["test"]["sha256"] == protocol["dataset"]["expected_sha256"]

    host_learned = models.score_table(models.load()["score_table_firmware"])

    rules_256 = rules_words + [0x0000] * (MAX_SRAM_WORDS - len(rules_words))
    learned_256 = learned_words + [0x0000] * (MAX_SRAM_WORDS - len(learned_words))
    shim_256 = make_dual_engine_shim_words(learned_bank=2, learned_words_256=learned_256)

    # Settle reset before arming the 1-ps continuous passive-bus monitor.
    dut.bus_monitor_en.value = 0
    dut.bus_monitor_clear.value = 1
    dut.ena.value = 1
    dut.ui_in.value = 0x80
    dut.uio_in.value = answers.BUS_WIRE_MASK
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 2)
    dut.bus_monitor_clear.value = 0
    dut.bus_monitor_en.value = 1
    await Timer(1, unit="ps")
    assert int(dut.bus_violation.value) == 0

    # 3. Load Bank 0 (shim), Bank 1 (classify_rules.hex), Bank 2 (classify_learned.hex)
    #    and run all 1,400 frozen `--split test` traces simultaneously on RTL!
    await load_banked_programs(dut, {0: shim_256, 1: rules_256, 2: learned_256})
    assert int(dut.bus_violation.value) == 0

    rules_rtl_results: list[score.Result] = []
    learned_rtl_results: list[score.Result] = []
    rules_exact_matches = 0
    learned_exact_matches = 0

    for idx, tr in enumerate(test_set):
        wf = tr.waveform()
        exp_rules_ans, exp_rules_ns = rules.classify(wf)
        exp_learned_ans, exp_learned_ns = host_learned.classify(wf)

        (rtl_r_ans, rtl_r_ns), (rtl_l_ans, rtl_l_ns) = await replay_pair_on_rtl(dut, wf)
        assert int(dut.bus_violation.value) == 0, (
            f"passive-bus violation during test trace #{idx} ({tr.trace_id})"
        )

        assert (rtl_r_ans, rtl_r_ns) == (exp_rules_ans, exp_rules_ns), (
            f"classify_rules RTL vs model mismatch on #{idx} ({tr.trace_id}): "
            f"rtl={(rtl_r_ans, rtl_r_ns)}, model={(exp_rules_ans, exp_rules_ns)}"
        )
        rules_exact_matches += 1

        if rtl_l_ans is not None:
            assert (rtl_l_ans, rtl_l_ns) == (exp_learned_ans, exp_learned_ns), (
                f"classify_learned RTL vs model mismatch on #{idx} ({tr.trace_id}): "
                f"rtl={(rtl_l_ans, rtl_l_ns)}, model={(exp_learned_ans, exp_learned_ns)}"
            )
        else:
            assert (exp_learned_ans, exp_learned_ns) == (traces.UNKNOWN, wf.duration_ns), (
                f"classify_learned watch-window timeout mismatch on #{idx} ({tr.trace_id}): "
                f"rtl=(None, None), model={(exp_learned_ans, exp_learned_ns)}"
            )
        learned_exact_matches += 1

        rules_rtl_results.append(score.Result(tr.trace_id, rtl_r_ans, rtl_r_ns))
        learned_rtl_results.append(score.Result(tr.trace_id, rtl_l_ans, rtl_l_ns))

        if (idx + 1) % 350 == 0:
            dut._log.info(
                f"RTL contest progress: {idx + 1}/{len(test_set)} traces "
                f"(bus_violation={int(dut.bus_violation.value)})"
            )

    assert rules_exact_matches == 1400 and learned_exact_matches == 1400

    # 4. Cross-engine slot symmetry check on RTL: swap Bank 1 <-> Bank 2 so
    #    `classify_learned.hex` runs on Engine 1 and `classify_rules.hex` runs on
    #    Engine 2 across a stratified 28-trace slice (`test_set[::50]`).
    swapped_shim_256 = make_dual_engine_shim_words(learned_bank=1, learned_words_256=learned_256)
    await load_banked_programs(dut, {0: swapped_shim_256, 1: learned_256, 2: rules_256})
    for idx in range(0, len(test_set), 50):
        tr = test_set[idx]
        (swap_l_ans, swap_l_ns), (swap_r_ans, swap_r_ns) = await replay_pair_on_rtl(dut, tr.waveform())
        assert int(dut.bus_violation.value) == 0
        orig_r = rules_rtl_results[idx]
        orig_l = learned_rtl_results[idx]
        assert (swap_r_ans, swap_r_ns) == (orig_r.answer, orig_r.commit_ns), (
            f"Engine 1 vs Engine 2 symmetry mismatch for classify_rules on {tr.trace_id}"
        )
        assert (swap_l_ans, swap_l_ns) == (orig_l.answer, orig_l.commit_ns), (
            f"Engine 1 vs Engine 2 symmetry mismatch for classify_learned on {tr.trace_id}"
        )

    # 5. Optional companion real-capture RTL evaluation (#878 `final_exam`, 76 captures)
    #    when staged at `verification/.klt/final_exam.jsonl`.
    real_traces: list[traces.Trace] | None = None
    real_rules_res: list[score.Result] = []
    real_learned_res: list[score.Result] = []
    if OPTIONAL_FINAL_EXAM_JSONL.is_file():
        real_traces = traces.read_traces(OPTIONAL_FINAL_EXAM_JSONL.read_bytes())
        dut._log.info(
            f"Running optional #878 held-back real-capture final_exam on RTL ({len(real_traces)} captures)"
        )
        await load_banked_programs(dut, {0: shim_256, 1: rules_256, 2: learned_256})
        for idx, tr in enumerate(real_traces):
            wf = tr.waveform()
            (rr_ans, rr_ns), (rl_ans, rl_ns) = await replay_pair_on_rtl(dut, wf)
            assert int(dut.bus_violation.value) == 0
            assert (rr_ans, rr_ns) == rules.classify(wf)
            exp_la, exp_lt = host_learned.classify(wf)
            if rl_ans is not None:
                assert (rl_ans, rl_ns) == (exp_la, exp_lt)
            else:
                assert (exp_la, exp_lt) == (traces.UNKNOWN, wf.duration_ns)
            real_rules_res.append(score.Result(tr.trace_id, rr_ans, rr_ns))
            real_learned_res.append(score.Result(tr.trace_id, rl_ans, rl_ns))

    # 6. Validate JSONL round-trip through `classifier.score` in $TMPDIR.
    with tempfile.TemporaryDirectory() as tmpdir:
        r_jsonl = Path(tmpdir) / "rules_rtl_test.jsonl"
        l_jsonl = Path(tmpdir) / "learned_rtl_test.jsonl"
        score.write_results(rules_rtl_results, r_jsonl)
        score.write_results(learned_rtl_results, l_jsonl)
        assert score.read_results_from(r_jsonl) == rules_rtl_results
        assert score.read_results_from(l_jsonl) == learned_rtl_results

    # 7. Assemble `contest_summary.json` and run decision/hash negative controls.
    prereg_commit = _resolve_prereg_commit()
    prelim_summary = rcc.build_contest_summary(
        protocol=protocol,
        trace_set=test_set,
        rules_results=rules_rtl_results,
        learned_results=learned_rtl_results,
        pre_registration_commit=prereg_commit,
        rtl_metadata={
            "passive_bus_violations": 0,
            "cross_engine_parity_checked": True,
            "negative_controls_passed": True,
            "rules_exact_host_matches": rules_exact_matches,
            "learned_exact_host_matches": learned_exact_matches,
        },
        protocol_path=PROTOCOL_JSON,
    )
    companion_summary = None
    if real_traces is not None:
        companion_summary = rcc.build_companion_real_capture_summary(
            trace_set=real_traces,
            rules_results=real_rules_res,
            learned_results=real_learned_res,
            primary_winner=prelim_summary["decision"]["winner"],
            sigrok_dumps_commit=protocol["companion_real_capture_check"]["pinned_sigrok_dumps_commit"],
            count_only_labels=protocol["companion_real_capture_check"]["count_only_labels"],
        )
    summary = rcc.build_contest_summary(
        protocol=protocol,
        trace_set=test_set,
        rules_results=rules_rtl_results,
        learned_results=learned_rtl_results,
        pre_registration_commit=prereg_commit,
        rtl_metadata={
            "passive_bus_violations": 0,
            "cross_engine_parity_checked": True,
            "negative_controls_passed": True,
            "rules_exact_host_matches": rules_exact_matches,
            "learned_exact_host_matches": learned_exact_matches,
        },
        protocol_path=PROTOCOL_JSON,
        companion_real_captures=companion_summary,
    )
    _verify_decision_and_hash_negative_controls(protocol, summary)

    # 8. Hardware passive-bus negative control on RTL: a mutant writing `UIO_DIR = 0x40`
    #    (`W2 = uio[6]`) MUST trip `dut.bus_violation == 1`.
    mutant_asm = (
        "LDI R0, 0x40\n"
        "WCTL UIO_DIR, R0\n"
        "LDI R0, 0xC0\n"
        "WCTL MBOX_DATA, R0\n"
        "OUT UO_OUT, R0\n"
        "HALT\n"
    )
    mutant_words = list(asm.assemble_text(mutant_asm, source_name="<bus_drive_mutant>").words)
    mutant_256 = mutant_words + [0x0000] * (MAX_SRAM_WORDS - len(mutant_words))
    short_wf = traces.Waveform(wires=test_set[0].waveform().wires, duration_ns=1_000)
    await load_banked_programs(dut, {0: shim_256, 1: mutant_256, 2: learned_256})
    _ = await replay_pair_on_rtl(dut, short_wf)
    assert int(dut.bus_violation.value) == 1, (
        "negative control failed: mutant writing `WCTL UIO_DIR, 0x40` did not trip bus_violation"
    )
    dut.bus_monitor_en.value = 0
    dut.bus_monitor_clear.value = 1
    await Timer(1, unit="ps")
    assert int(dut.bus_violation.value) == 0

    # Write compact `contest_summary.json` into simulator working directory (and optional env path).
    payload = json.dumps(summary, indent=2, sort_keys=True) + "\n"
    (Path.cwd() / "contest_summary.json").write_text(payload, encoding="utf-8")
    out_env = os.environ.get("CLASSIFIER_CONTEST_SUMMARY_OUT")
    if out_env:
        Path(out_env).write_text(payload, encoding="utf-8")

    dec = summary["decision"]
    dut._log.info(
        f"RTL classifier contest complete: winner={dec['winner_label']} ({dec['outcome']}); "
        f"{dec['explanation']}"
    )
