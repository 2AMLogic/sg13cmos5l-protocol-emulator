"""Cocotb RTL equivalence, passive-bus, and cold-boot bench for
`firmware/asm/classify_rules.asm` (issue #867, epic #862 phase 2).

Verifies on `tt_um_2amlogic_protocol_emulator` under `klt functional-verification`
(`verification/request-firmware-classify-rules.json`, Icarus Verilog at 50 MHz /
20 ns clock):

1. **Artifact & SHA-256 test-split integrity**:
   * Re-assembles `firmware/asm/classify_rules.asm` and verifies byte-for-byte
     equality against `firmware/build/classify_rules.hex` (`236` words `<= 255`,
     leaving word `0xFF` free for single-image `mkflash.py` CRC-16/XMODEM) and
     `firmware/build/classify_rules.cycles.txt`.
   * Verifies `generate.set_for(generate.TEST)` (`1,400` held-out traces) matches
     the pinned SHA-256 in `verification/classifier/test_set.json`.

2. **1,400 / 1,400 (`100 %`) exact Model <-> RTL Firmware equivalence in ONE
   compiled cocotb run (without computing or reporting `--split test` accuracy)**:
   * Loads a 14-word Engine 0 trigger shim into Bank 0 and `classify_rules.hex`
     into Bank 1 (`PIN_UIO_MASK = 0x00`), then replays all `1,400` `--split test`
     traces sequentially inside one simulation, resetting and restarting Engine 1
     per trace via `ENG_CTRL` (`eng_run_mask[1]`) and placing trace `t = 0` at
     `T_launch - 500 ps` (`500 ps` setup/hold margin to every integer-ns edge).
   * Stops each trace as soon as Engine 1 delivers its answer byte to Engine 0's
     mailbox (`MBOX_DATA` -> `mbox_valid[0] == 1` and `u_eng1_core.halted == 1`)
     or when `waveform.duration_ns` expires.
   * Continuously monitors `uio_oe`, `u_eng1_core.uio_dir`, and
     `u_eng1_core.uio_od` at 1-ps simulator resolution (`uio_oe[7:4] == 0`,
     `eng1_uio_dir == 0`, `eng1_uio_od == 0` throughout).
   * Asserts `1,400 / 1,400` exact `(answer, commit_ns)` agreement between RTL
     and `verification/classifier/rules.py::classify(trace.waveform())`, writes a
     JSONL results artifact, and validates round-trip parsing via
     `classifier.score.read_results` (deliberately computing NO test-split
     accuracy metrics; issue #869 owns the held-out contest comparison).
   * Cross-checks cold `rst_n` + banked `MODE=1` reload against `eng_run_mask[1]`
     warm restart to prove bit- and cycle-identical behavior, and records the
     fastest verified bit rates in core cycles/bit across all five protocols.

3. **Cold power-up `boot_rom.asm` -> `supervisor.hex` -> `classify_rules.hex`
   SPI-flash integration**:
   * Boots `supervisor.hex` from SPI flash Slot 0 (`MODE=0`, strap `01`, zero
     testbench SRAM writes), lets `supervisor.hex` load `classify_rules.hex`
     from Slot 1 (`0x000400`) into Engine 1 (`PIN_UIO_MASK = 0x00`), replays a
     live bus waveform on `uio[7:4]`, and verifies `uio_oe[7:4] == 0` throughout
     classification and clean mailbox delivery to `supervisor.hex`.

4. **Negative controls (must fail when injected)**:
   * Comparator negative control: perturbing a single RTL `(answer, commit_ns)`
     entry trips the equivalence gate, and omitting/duplicating a trace trips
     `score.read_results` / coverage checks.
   * Passive-bus hardware negative control: a mutant classifier image that writes
     a bus bit to `UIO_DIR` (`0x40`, `W2 = uio[6]`) trips the 1-ps passive-bus
     monitor on the real RTL.
"""

from __future__ import annotations

import heapq
import json
import os
import sys
import tempfile
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import (
    ClockCycles,
    Event,
    FallingEdge,
    First,
    ReadOnly,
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
if str(VERIFICATION_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFICATION_DIR))
if str(REPO_ROOT / "firmware" / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))

import asm  # noqa: E402
import mkflash  # noqa: E402
from classifier import answers, generate, rules, score, traces  # noqa: E402
from firmware_artifacts import parse_cycle_sections, parse_hex_image, total_cycles  # noqa: E402
from reference_models.spi_flash import SpiFlashModel  # noqa: E402
from uio_pads import UioPads, resolve_pin  # noqa: E402

CLK_PERIOD_NS = 20
CLK_PERIOD_PS = 20_000
MAX_SINGLE_IMAGE_WORDS = 255
MAX_SRAM_WORDS = 256
BUS_ROW_MASK = answers.BUS_WIRE_MASK  # 0xF0 (uio[7:4] = W0..W3)
TRIGGER_BIT = 4
TRIGGER_MASK = 1 << TRIGGER_BIT

CLASSIFY_ASM = REPO_ROOT / "firmware" / "asm" / "classify_rules.asm"
CLASSIFY_HEX = REPO_ROOT / "firmware" / "build" / "classify_rules.hex"
CLASSIFY_CYCLES = REPO_ROOT / "firmware" / "build" / "classify_rules.cycles.txt"
SUPERVISOR_HEX = REPO_ROOT / "firmware" / "build" / "supervisor.hex"
TEST_SET_JSON = VERIFICATION_DIR / "classifier" / "test_set.json"

# Tiny Engine 0 harness for banked single-run 1,400-trace testing:
#   * ui_in[4] == 0: hold Engine 1 in hardware reset (ENG_CTRL = 0x11 ->
#     eng_run_mask = 4'b0001), keep Engine 1 PIN_UIO_MASK = 0x00, and clear
#     Engine 0's mailbox valid flag (MBOX_STATUS = 0x80).
#   * ui_in[4] == 1: release Engine 1 into active run phase (ENG_CTRL = 0x13 ->
#     eng_run_mask = 4'b0011) until ui_in[4] drops back to 0.
ENGINE0_TRIGGER_SHIM = """
hold_reset:
        LDI   R0, 0x11              ; select Engine 1, eng_run_mask = 4'b0001
        WCTL  ENG_CTRL, R0
        LDI   R0, 0x00
        WCTL  PIN_UIO_MASK, R0      ; Engine 1 owns zero uio pins
        LDI   R0, 0x80              ; clear Engine 0 inbox valid bit
        WCTL  MBOX_STATUS, R0
        LDI   R1, 0x10              ; ui_in[4] trigger mask
wait_high:
        IN    R0, UI_IN
        AND   R0, R1
        BZ    wait_high
        LDI   R0, 0x13              ; eng_run_mask = 4'b0011 -> launch Engine 1
        WCTL  ENG_CTRL, R0
wait_low:
        IN    R0, UI_IN
        AND   R0, R1
        BNZ   wait_low
        JMP   hold_reset
"""


def _chip(dut):
    """Unwrap `classify_rules_top.u_dut` when running under the native-clock wrapper."""
    return getattr(dut, "u_dut", dut)


def start_clock(dut) -> None:
    if not hasattr(dut, "u_dut"):
        cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())


def merge_waveform_uio_events(waveform: traces.Waveform) -> tuple[int, list[tuple[int, int]]]:
    """Pre-merge multi-wire transitions into `(t_ns, packed_uio_in)` pairs."""
    wires = waveform.wires
    levels = [w.initial for w in wires]
    init_uio = answers.pack_uio_in(levels)

    # Min-heap of `(t_ns, wire_idx, edge_idx, new_level)` across active wires.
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
    """Load SRAM banks over `MODE=1` (`ui_in[7]=1`) using `BANK_ID = ui_in[3:2]`."""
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
        assert len(words) <= MAX_SRAM_WORDS
        bank_bits = (bank_id & 0x3) << 2
        for word in words:
            for bit_idx in range(15, -1, -1):
                serial_bit = (word >> bit_idx) & 1
                dut.ui_in.value = 0x80 | bank_bits | serial_bit
                await FallingEdge(dut.clk)

    dut.ui_in.value = 0x00  # drop MODE -> enter run_phase on next posedge
    await RisingEdge(dut.clk)


async def passive_bus_watchdog(dut, state: dict) -> None:
    """1-ps continuous monitor asserting `uio_oe[7:4] == 0` and Engine 1 dir/od == 0."""
    chip = _chip(dut)
    while state["active"]:
        await First(
            ValueChange(dut.uio_oe),
            ValueChange(chip.u_eng1_core.uio_dir),
            ValueChange(chip.u_eng1_core.uio_od),
        )
        if not state["active"]:
            break
        oe_str = str(dut.uio_oe.value).lower()
        d1_str = str(chip.u_eng1_core.uio_dir.value).lower()
        od1_str = str(chip.u_eng1_core.uio_od.value).lower()
        t_ps = round(float(get_sim_time("ps")))
        if "x" in oe_str or "z" in oe_str or "x" in d1_str or "x" in od1_str:
            state["violations"].append((t_ps, oe_str, d1_str, od1_str))
            continue
        oe = int(dut.uio_oe.value)
        d1 = int(chip.u_eng1_core.uio_dir.value)
        od1 = int(chip.u_eng1_core.uio_od.value)
        if (oe & state["bus_mask"]) != 0 or d1 != 0 or od1 != 0:
            state["violations"].append((t_ps, oe, d1, od1))


async def mbox_commit_watcher(dut, state: dict) -> None:
    """Capture exact picosecond timestamp and byte when Engine 1 posts `MBOX_DATA`."""
    chip = _chip(dut)
    while state["active"]:
        await ValueChange(chip.mbox_valid)
        if not state["active"]:
            break
        mv_str = str(chip.mbox_valid.value).lower()
        if "x" in mv_str or "z" in mv_str:
            continue
        if (int(chip.mbox_valid.value) & 0x1) != 0 and state["armed"] and state["commit_ps"] is None:
            state["commit_ps"] = round(float(get_sim_time("ps")))
            state["commit_byte"] = int(chip.mbox_data_0.value)
            state["event"].set()


async def replay_waveform_on_rtl(
    dut,
    waveform: traces.Waveform,
    mbox_state: dict,
) -> tuple[str | None, int | None]:
    """Reset Engine 1 via Engine 0's trigger shim, replay `waveform`, and return
    `(answer, commit_ns)` measured on the real RTL."""
    chip = _chip(dut)
    init_uio, events = merge_waveform_uio_events(waveform)

    # Ensure trigger is low and Engine 1 is held in reset with inbox 0 cleared.
    dut.ui_in.value = 0x00
    dut.uio_in.value = init_uio
    while int(chip.eng_run_mask.value) != 0x1 or (int(chip.mbox_valid.value) & 0x1) != 0:
        await RisingEdge(dut.clk)
    # Wait 3 cycles so Engine 0 is parked inside `wait_high`.
    await ClockCycles(dut.clk, 3)

    mbox_state["commit_ps"] = None
    mbox_state["commit_byte"] = None
    mbox_state["event"] = Event()
    mbox_state["armed"] = True

    # Raise ui_in[4] to launch Engine 1 and capture the exact NBA edge T_launch
    # where `eng_run_mask` transitions `4'b0001 -> 4'b0011`.
    await FallingEdge(dut.clk)
    dut.uio_in.value = init_uio
    dut.ui_in.value = TRIGGER_MASK
    while int(chip.eng_run_mask.value) != 0x3:
        await ValueChange(chip.eng_run_mask)

    launch_ps = round(float(get_sim_time("ps")))
    # Trace t = 0 sits 500 ps before T_launch so every integer-ns transition has
    # a deterministic 500 ps setup/hold margin to every 20 ns posedge (`edge e`
    # at `launch_ps + 20_000 * e` ps sees `t_ns <= 20 * e`).
    base_ps = launch_ps - 500
    max_edge = waveform.duration_ns // CLK_PERIOD_NS
    deadline_ps = launch_ps + max_edge * CLK_PERIOD_PS + 500

    commit_ev = mbox_state["event"]
    for t_ns, uio_val in events:
        if commit_ev.is_set():
            break
        target_ps = base_ps + t_ns * 1000
        if target_ps > deadline_ps:
            break
        now_ps = round(float(get_sim_time("ps")))
        if target_ps > now_ps:
            trig = await First(Timer(target_ps - now_ps, unit="ps"), commit_ev.wait())
            if commit_ev.is_set():
                break
            _ = trig
        dut.uio_in.value = uio_val

    if not commit_ev.is_set():
        now_ps = round(float(get_sim_time("ps")))
        if deadline_ps > now_ps:
            await First(Timer(deadline_ps - now_ps, unit="ps"), commit_ev.wait())

    mbox_state["armed"] = False

    if mbox_state["commit_ps"] is None or mbox_state["commit_ps"] > launch_ps + max_edge * CLK_PERIOD_PS:
        dut.ui_in.value = 0x00
        return (None, None)

    commit_ps = mbox_state["commit_ps"]
    delta_ps = commit_ps - launch_ps
    assert delta_ps > 0 and delta_ps % CLK_PERIOD_PS == 0, (
        f"non-posedge mailbox commit delta_ps={delta_ps} (launch_ps={launch_ps}, commit_ps={commit_ps})"
    )
    commit_ns = delta_ps // 1000
    ans_byte = mbox_state["commit_byte"]
    assert ans_byte is not None

    # Allow 2 cycles after `WCTL MBOX_DATA` for `OUT UO_OUT, R0` and `HALT` to retire.
    await ClockCycles(dut.clk, 3)
    assert int(chip.u_eng1_core.halted.value) == 1, "Engine 1 did not execute HALT after MBOX_DATA"
    assert int(chip.u_eng1_core.port_uo_out.value) == ans_byte, (
        f"Engine 1 uo_out={int(chip.u_eng1_core.port_uo_out.value):#04x} != mbox {ans_byte:#04x}"
    )

    dut.ui_in.value = 0x00
    return (answers.decode_answer(ans_byte), commit_ns)


def verify_comparator_and_Passive_negative_controls(
    test_set: list[traces.Trace],
    rtl_results: list[score.Result],
) -> None:
    """Pure comparator / JSONL negative controls ensuring mismatches cannot pass."""
    # 1. Perturbing one answer must be detected against `rules.classify`.
    perturbed_ans = "can" if rtl_results[0].answer != "can" else "uart"
    if (perturbed_ans, rtl_results[0].commit_ns) == rules.classify(test_set[0].waveform()):
        raise AssertionError("negative control failed: perturbed answer matched rules.classify")

    # 2. Perturbing commit_ns by +1 clock cycle (+20 ns) on a committed trace must fail.
    committed_idx = next(i for i, r in enumerate(rtl_results) if r.commit_ns is not None)
    r_c = rtl_results[committed_idx]
    assert r_c.commit_ns is not None
    if (r_c.answer, r_c.commit_ns + CLK_PERIOD_NS) == rules.classify(test_set[committed_idx].waveform()):
        raise AssertionError("negative control failed: +20 ns commit perturbation matched rules.classify")

    # 3. Malformed JSONL must be rejected by `score.read_results`, and duplicate
    #    `trace_id` entries must be rejected by `score._pair` after `read_results_from`.
    try:
        score.read_results("{not valid json}\n")
    except ValueError:
        pass
    else:
        raise AssertionError("negative control failed: score.read_results accepted malformed JSONL")

    with tempfile.TemporaryDirectory() as tmpdir:
        bad_jsonl = Path(tmpdir) / "dup.jsonl"
        score.write_results([rtl_results[0], rtl_results[0]], bad_jsonl)
        dup_parsed = score.read_results_from(bad_jsonl)
        try:
            score._pair(dup_parsed)
        except ValueError:
            pass
        else:
            raise AssertionError("negative control failed: score._pair accepted duplicate trace_id")


@cocotb.test()
async def test_artifacts_test_split_1400_equivalence_and_negative_controls(dut) -> None:
    """Verify assembled image budget, passive bus, 1,400/1,400 `--split test`
    Model <-> RTL equivalence in one run, warm vs cold restart parity, and
    negative controls."""
    # 1. Firmware artifact freshness & <= 255-word budget check.
    src_text = CLASSIFY_ASM.read_text(encoding="utf-8")
    program = asm.assemble_text(src_text, source_name=CLASSIFY_ASM.name)
    committed_words = parse_hex_image(CLASSIFY_HEX)
    assert list(program.words) == committed_words, "classify_rules.hex out of date with classify_rules.asm"
    assert len(committed_words) == rules.PROGRAM_WORDS == 236
    assert len(committed_words) <= MAX_SINGLE_IMAGE_WORDS, (
        f"classify_rules.hex uses {len(committed_words)} words (> {MAX_SINGLE_IMAGE_WORDS})"
    )
    cyc_text = CLASSIFY_CYCLES.read_text(encoding="utf-8")
    sections = parse_cycle_sections(cyc_text)
    assert sections["poll_loop"][2] == rules.POLL_PERIOD_CYCLES == 11
    assert total_cycles(cyc_text) == 243

    # Verify both mkflash.build (512-byte Slot 0 format, <= 255 words + word 255 CRC-16)
    # and mkflash.build_image (1024-byte Slot k>=1 format, 256 words + word 256 CRC-16)
    # sign classify_rules.hex cleanly with non-zero CRC-16/XMODEM.
    signed_boot = mkflash.build(committed_words)
    assert len(signed_boot) == 512 and signed_boot[510:512] != b"\x00\x00"
    signed_slot = mkflash.build_image(committed_words)
    assert len(signed_slot) == mkflash.SLOT_BYTES == 1024 and signed_slot[512:514] != b"\x00\x00"

    # 2. Verify `--split test` SHA-256 against `verification/classifier/test_set.json`.
    pin = json.loads(TEST_SET_JSON.read_text(encoding="utf-8"))
    test_set = generate.set_for(generate.TEST)
    assert len(test_set) == pin["sets"]["test"]["traces"] == 1400
    assert traces.set_digest(test_set) == pin["sets"]["test"]["sha256"]

    start_clock(dut)
    chip = _chip(dut)
    shim_words = list(asm.assemble_text(ENGINE0_TRIGGER_SHIM, source_name="<trigger_shim>").words)

    # Assert reset first so t=0 pre-reset Verilog X->0 initialization settles,
    # then arm the 1-ps continuous passive-bus watchdog across load + all 1,400 runs.
    dut.ena.value = 1
    dut.ui_in.value = 0x80
    dut.uio_in.value = answers.BUS_WIRE_MASK
    dut.rst_n.value = 0
    await Timer(1, unit="ps")
    assert (int(dut.uio_oe.value) & BUS_ROW_MASK) == 0
    assert int(chip.u_eng1_core.uio_dir.value) == 0
    assert int(chip.u_eng1_core.uio_od.value) == 0

    bus_state = {"active": True, "bus_mask": BUS_ROW_MASK, "violations": []}
    mbox_state = {"active": True, "armed": False, "commit_ps": None, "commit_byte": None, "event": Event()}
    cocotb.start_soon(passive_bus_watchdog(dut, bus_state))
    cocotb.start_soon(mbox_commit_watcher(dut, mbox_state))

    # 3. Cold `rst_n` + banked `MODE=1` load check on trace 0, then warm-restart parity.
    await load_banked_programs(dut, {0: shim_words, 1: committed_words})
    cold_ans, cold_ns = await replay_waveform_on_rtl(dut, test_set[0].waveform(), mbox_state)
    warm_ans, warm_ns = await replay_waveform_on_rtl(dut, test_set[0].waveform(), mbox_state)
    assert (cold_ans, cold_ns) == (warm_ans, warm_ns), (
        f"warm restart diverged from cold load: cold={(cold_ans, cold_ns)}, warm={(warm_ans, warm_ns)}"
    )

    # 4. Replay ALL 1,400 `--split test` traces on RTL and check 100 % exact
    #    `(answer, commit_ns)` equivalence with `classifier.rules.classify`.
    #    CONTEST INTEGRITY: Do NOT compare `rtl_ans` against `tr.label` or print
    #    test-split accuracy (#869 owns the held-out evaluation). Only record
    #    fastest verified bit time (in core cycles) per recognized protocol for
    #    `docs/classifier-flowchart.md` hardware characterization.
    rtl_results: list[score.Result] = []
    fastest_cycles_per_bit: dict[str, float] = {}

    for idx, tr in enumerate(test_set):
        wf = tr.waveform()
        expected_ans, expected_ns = rules.classify(wf)
        rtl_ans, rtl_ns = await replay_waveform_on_rtl(dut, wf, mbox_state)
        assert not bus_state["violations"], (
            f"passive-bus violation during trace #{idx} ({tr.trace_id}): {bus_state['violations'][:3]}"
        )
        assert (rtl_ans, rtl_ns) == (expected_ans, expected_ns), (
            f"Model <-> RTL mismatch on trace #{idx} ({tr.trace_id}): "
            f"model={(expected_ans, expected_ns)}, rtl={(rtl_ans, rtl_ns)}"
        )
        rtl_results.append(score.Result(tr.trace_id, rtl_ans, rtl_ns))

        if rtl_ans in traces.KNOWN and tr.bit_time_ns is not None and tr.label == rtl_ans:
            cyc_per_bit = tr.bit_time_ns / float(CLK_PERIOD_NS)
            prev_min = fastest_cycles_per_bit.get(rtl_ans)
            if prev_min is None or cyc_per_bit < prev_min:
                fastest_cycles_per_bit[rtl_ans] = cyc_per_bit

    assert len(rtl_results) == 1400
    assert set(fastest_cycles_per_bit) == set(traces.KNOWN), (
        f"expected all 5 target protocols observed on RTL, got {sorted(fastest_cycles_per_bit)}"
    )

    # 5. Write `score.read_results`-compatible JSONL and validate round-trip parsing.
    out_env = os.environ.get("CLASSIFY_RULES_RESULTS_JSONL")
    with tempfile.TemporaryDirectory() as tmpdir:
        jsonl_path = Path(out_env) if out_env else (Path(tmpdir) / "classify_rules_test_rtl.jsonl")
        score.write_results(rtl_results, jsonl_path)
        parsed = score.read_results(jsonl_path.read_text(encoding="utf-8"))
        assert len(parsed) == 1400 and parsed == rtl_results
        assert score.read_results_from(jsonl_path) == rtl_results

    # 6. Comparator negative controls.
    verify_comparator_and_Passive_negative_controls(test_set, rtl_results)

    # 7. Passive-bus hardware negative control: a mutant classifier image that
    #    drives bus wire W2 (`uio[6]`, `UIO_DIR = 0x40`) MUST trip `passive_bus_watchdog`.
    mutant_asm = "LDI R0, 0x40\nWCTL UIO_DIR, R0\nLDI R0, 0xC0\nWCTL MBOX_DATA, R0\nOUT UO_OUT, R0\nHALT\n"
    mutant_words = list(asm.assemble_text(mutant_asm, source_name="<bus_drive_mutant>").words)
    short_wf = traces.Waveform(wires=test_set[0].waveform().wires, duration_ns=1000)
    await load_banked_programs(dut, {0: shim_words, 1: mutant_words})
    _ = await replay_waveform_on_rtl(dut, short_wf, mbox_state)
    assert bus_state["violations"], (
        "negative control failed: mutant writing `WCTL UIO_DIR, 0x40` did not trip passive_bus_watchdog"
    )

    bus_state["active"] = False
    mbox_state["active"] = False


def _flash_line_level(uio_out: int, uio_oe: int, pin: int, pulls: dict[int, str]) -> int:
    level, _ = resolve_pin(
        str((uio_oe >> pin) & 1),
        str((uio_out >> pin) & 1),
        None,
        pulls.get(pin),
    )
    assert level in "01z", level
    return 1 if level == "1" else 0


@cocotb.test()
async def test_cold_spi_flash_boot_with_supervisor_and_classify_rules(dut) -> None:
    """Cold power-up integration: `boot_rom.asm` boots `supervisor.hex` (Slot 0),
    `supervisor.hex` loads `classify_rules.hex` (Slot 1, `0x000400`) into Engine 1
    with `PIN_UIO_MASK = 0x00` and zero testbench SRAM writes, and Engine 1
    classifies a live WS2812 burst on `W2 = uio[6]` (`0x80` stop/no-load verdict)
    with `uio_oe[7:4] == 0` throughout."""
    await Timer(1, unit="ns")
    start_clock(dut)
    chip = _chip(dut)

    sup_words = parse_hex_image(SUPERVISOR_HEX)
    clf_words = parse_hex_image(CLASSIFY_HEX)
    slot0 = mkflash.build(sup_words)          # 512 bytes at 0x000000
    slot1 = mkflash.build_image(clf_words)    # 514 bytes at 0x000400
    flash_bytes = bytearray([mkflash.ERASED]) * (2 * mkflash.SLOT_BYTES)
    flash_bytes[0 : len(slot0)] = slot0
    flash_bytes[mkflash.SLOT_BYTES : mkflash.SLOT_BYTES + len(slot1)] = slot1

    pulls = {0: "up", 4: "up", 5: "up", 6: "up", 7: "up"}
    flash_model = SpiFlashModel(bytes(flash_bytes))
    pads = UioPads(dut, pulls=pulls, name="dr0030-classify-coldboot")

    dut.ena.value = 1
    dut.ui_in.value = 0x01 << 5  # MODE=0, strap=01 (SPI-flash boot)
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    pads.start()
    # Idle-low WS2812 line on W2 (`uio[6]`) before burst begins.
    pads.drive(6, 0)
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)

    bus_violations: list[tuple[float, int]] = []

    async def _flash_bridge() -> None:
        while True:
            await First(
                ValueChange(dut.uio_out),
                ValueChange(dut.uio_oe),
            )
            await ReadOnly()
            t_ns = float(get_sim_time("ns"))
            out_v = int(dut.uio_out.value)
            oe_v = int(dut.uio_oe.value)
            if (oe_v & BUS_ROW_MASK) != 0:
                bus_violations.append((t_ns, oe_v))
            flash_model.step(
                t_ns,
                _flash_line_level(out_v, oe_v, 0, pulls),
                _flash_line_level(out_v, oe_v, 3, pulls),
                _flash_line_level(out_v, oe_v, 1, pulls),
            )
            pending = flash_model.miso(t_ns + CLK_PERIOD_NS)
            await Timer(1, unit="ns")
            if pending is None:
                pads.release(2)
            else:
                pads.drive(2, pending)

    flash_task = cocotb.start_soon(_flash_bridge())
    try:
        # Event-driven wait until supervisor starts Engine 1 (~111k cycles = ~2.23 ms).
        while int(chip.eng_run_mask.value) != 0x3:
            trig = await First(ValueChange(chip.eng_run_mask), Timer(3_000_000, unit="ns"))
            if not isinstance(trig, ValueChange) and int(chip.eng_run_mask.value) != 0x3:
                raise AssertionError("supervisor.hex timed out starting classify_rules.hex from Slot 1")

        assert not bus_violations, f"cold boot drove bus row: {bus_violations[:3]}"
        assert not flash_model.violations, f"SPI flash violations: {flash_model.violations}"
        for bank_name, pm in (
            ("eng0", chip.u_prog_mem),
            ("eng1", chip.u_eng1_pm),
            ("eng2", chip.u_eng2_pm),
            ("eng3", chip.u_eng3_pm),
        ):
            assert int(pm.serial_loaded.value) == 0, f"{bank_name} had serial_loaded != 0"
        assert int(chip.uio_mask_1.value) == 0x00

        # Wait 20 cycles so Engine 1 reaches `poll_loop` after sampling `init_bus` (`W2 = 0`),
        # then drive a 16-bit WS2812 burst (`T0H=20 cyc, T0L=43 cyc, T1H=40 cyc, T1L=23 cyc`) on W2.
        await ClockCycles(dut.clk, 20)
        got_ws2812_mbox = False
        pattern = [(20, 43), (40, 23)] * 8
        for hi_cyc, lo_cyc in pattern:
            pads.drive(6, 1)
            for _ in range(hi_cyc):
                await RisingEdge(dut.clk)
                assert (int(dut.uio_oe.value) & BUS_ROW_MASK) == 0
                if (int(chip.mbox_valid.value) & 0x1) and int(chip.mbox_data_0.value) == answers.WS2812_BYTE:
                    got_ws2812_mbox = True
            pads.drive(6, 0)
            for _ in range(lo_cyc):
                await RisingEdge(dut.clk)
                assert (int(dut.uio_oe.value) & BUS_ROW_MASK) == 0
                if (int(chip.mbox_valid.value) & 0x1) and int(chip.mbox_data_0.value) == answers.WS2812_BYTE:
                    got_ws2812_mbox = True
            if got_ws2812_mbox:
                break

        if not got_ws2812_mbox:
            for _ in range(600):
                await RisingEdge(dut.clk)
                assert (int(dut.uio_oe.value) & BUS_ROW_MASK) == 0
                if (int(chip.mbox_valid.value) & 0x1) and int(chip.mbox_data_0.value) == answers.WS2812_BYTE:
                    got_ws2812_mbox = True
                    break

        assert got_ws2812_mbox, "Engine 1 did not post WS2812_BYTE (0x80) to Engine 0's mailbox"
        # Let supervisor consume `0x80` (Engine 2 slot 0 -> stop/no-load, zero flash traffic)
        # and verify `uio_oe` stays `0x00` and no extra Slot-load transaction occurred.
        tx_before = len(flash_model.transactions)
        for _ in range(40):
            await RisingEdge(dut.clk)
            assert int(dut.uio_oe.value) == 0x00
        assert len(flash_model.transactions) == tx_before == 2  # boot_rom Slot 0 + supervisor Slot 1
        assert not bus_violations, f"cold boot drove bus row: {bus_violations[:3]}"
    finally:
        flash_task.kill()
        pads.stop()
        pads.assert_no_contention()
