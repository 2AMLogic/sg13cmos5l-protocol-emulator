"""RTL cocotb verification bench for the DALI control gear (`firmware/asm/dali_gear.asm`, issue #895).

Verifies:
  1. Model-first grading (`reference_models/dali_controller.py`):
     - Assembled image matches committed `firmware/build/dali_gear.hex`, fits in
       <= 256 words, executes 0 `HALT` instructions (loops forever), and boots
       to a power-on actual level != 0x54 (`0xFE`, IEC 62386-102 factory default).
     - Answers `QUERY ACTUAL LEVEL` (`0x01A0`) before any level command with its
       power-on level (`0xFE`).
     - Ignores commands addressed to other short addresses (`0x0233`, `0x03A0`),
       unimplemented commands on short address 0 (`0x0190`), `MASK` (`0x00FF`),
       and malformed forward frames without driving TX low or corrupting state.
     - Accepts >= 4 distinct direct arc power levels (`0x1B`, `0xA7`, `0x00`,
       `0x81`) across both ends of the forward timing tolerance (`ceil(TE_MIN)`
       and `floor(TE_MAX)` as well as nominal `round(TE)`) and answers
       `QUERY ACTUAL LEVEL` (`0x01A0`) within 7..22 Te with valid Manchester
       half-bits and two idle stop bits graded by `grade_backward_edges`.
  2. Mid-frame safe start & DR 0027 mid-frame stop pin release:
     - Starting in the middle of an active 16-bit forward frame drives nothing during
       the truncated frame, preserves power-on level `0xFE`, recovers cleanly in
       the idle gap, and accepts the next level + query pair (`0x6C`).
     - Running on Engine 1 (`PIN_UIO_MASK = 0x03`) and stopped by Engine 0 via
       `ENG_CTRL` while actively driving `uio[0]` low mid-backward-frame releases
       all `uio` pins (`uio_oe == 0x00`) immediately on the next clock edge.
  3. Two-chip conversation against committed `firmware/build/dali_master.hex`:
     - Chip-to-chip wired-AND (`RX = master_TX & gear_TX`, 0 wins):
       * Simultaneous start: `dali_master.hex` sends `0x0054` once and repeats
         `0x01A0`; `dali_gear` updates from `0xFE` -> `0x54` and answers two
         consecutive `0x01A0` queries so `dali_master` publishes `0x54`.
       * Late gear start (after `dali_master`'s one-time `0x0054`): `dali_gear`
         answers `0x01A0` with its power-on `0xFE != 0x54`, and `dali_master`
         publishes `0xFE` — proving a gear that ignores `0x0054` cannot pass.
  4. Negative controls (deliberately broken mutants rejected):
     - Early backward reply (< 7 Te after forward EOF) rejected by `grade_backward_edges`.
     - Ignored level command mutant rejected because replies stay at `0xFE`.
     - Shortened TX half-bit and one-clock TX enable glitch rejected by `grade_backward_edges`.
"""

from __future__ import annotations

import copy
from math import ceil, floor
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import First, ReadOnly, ReadWrite, RisingEdge, Timer, ValueChange, with_timeout
from cocotb.utils import get_sim_time

from firmware_artifacts import parse_hex_image
from reference_models import isa
from reference_models.dali import TE, TE_MAX, TE_MIN
from reference_models.dali_controller import (
    DIRECT_ARC_MASK,
    QUERY_ACTUAL_LEVEL_OPCODE,
    encode_command,
    encode_direct_arc,
    forward_waveform,
    grade_backward_edges,
)
from repo_root import find_repo_root
from test_protocol_emulator import load_program
from uio_pads import UioPads

ROOT = find_repo_root(__file__)
sys.path.insert(0, str(ROOT / "firmware" / "tools"))
import asm  # noqa: E402
import loadseq  # noqa: E402

SOURCE = ROOT / "firmware" / "asm" / "dali_gear.asm"
IMAGE = ROOT / "firmware" / "build" / "dali_gear.hex"
MASTER_IMAGE = ROOT / "firmware" / "build" / "dali_master.hex"

TX_BIT, RX_BIT = 0, 1
PERIOD_NS = 20
POWER_ON_LEVEL = 0xFE
# A query ends low. From the IN that observes the stop rise through the
# first TX low takes 312,865 clocks, plus 0..17 clocks of rise_poll phase.
REPLY_DELAY_CYCLES = (312_865, 312_882)
BACKWARD_HALF_BIT_CYCLES = (20_825, 20_836)


def cycle() -> int:
    return int(get_sim_time(unit="ns")) // PERIOD_NS


def delay(cycles: int) -> Timer:
    return Timer(cycles * PERIOD_NS, unit="ns")


def cfg_has_reachable_halt(words: list[int]) -> bool:
    reachable: set[int] = set()
    stack = [0] if words else []
    while stack:
        pc = stack.pop()
        if pc < 0 or pc >= len(words) or pc in reachable:
            continue
        reachable.add(pc)
        w = words[pc]
        op = (w >> 12) & 0xF
        imm = w & 0xFF
        if op == 0xF:
            return True
        if op == 0xC:
            stack.append(imm)
        elif op in (0xD, 0xE):
            stack.append(imm)
            stack.append(pc + 1)
        elif op == 0xA and ((w >> 8) & 0x3) == 0x0 and imm == 0x05:
            continue
        else:
            stack.append(pc + 1)
    return False


class ControllerModelDriver:
    """Drives DALI forward frames onto RX = uio[1] (wired-AND with gear's TX = uio[0])
    and records every transition of the gear's TX pin for `grade_backward_edges`."""

    def __init__(self, dut):
        self.dut = dut
        self.ctrl_tx = 1
        self.pads = UioPads(
            dut,
            pulls={TX_BIT: "up"},
            tie={i: 0 for i in range(8) if i not in (TX_BIT, RX_BIT)},
            name="dali-gear-board",
        ).start()
        self._apply_bus()
        self.edges: list[tuple[int, int]] = []
        self.monitor = cocotb.start_soon(self._monitor_tx())

    def stop(self) -> None:
        # As in UioPads.stop(), cocotb 2.1 cannot cancel a task in First.
        self.monitor.kill()
        self.pads.stop()

    async def _monitor_tx(self) -> None:
        # Watch the resolved TX throughout, including forward runs and idle
        # gaps. A direction change alone can release a driven low for a clock.
        previous = self.gear_tx()
        while True:
            await First(ValueChange(self.dut.uio_out), ValueChange(self.dut.uio_oe))
            await ReadWrite()
            current = self.gear_tx()
            if previous != current:
                self.edges.append((cycle(), current))
                self._apply_bus()
                previous = current

    def gear_tx(self) -> int:
        oe = int(self.dut.uio_oe.value)
        if (oe >> TX_BIT) & 1:
            return (int(self.dut.uio_out.value) >> TX_BIT) & 1
        return 1

    def _apply_bus(self) -> None:
        self.pads.drive(RX_BIT, self.ctrl_tx & self.gear_tx())

    async def send_forward(self, word: int, te_cycles: int | None = None) -> int:
        """Send a 16-bit forward frame (including its 4 * te_cycles stop bits),
        asserting the gear keeps TX released high throughout, and return the
        exact forward EOF cycle."""
        half = round(TE) if te_cycles is None else int(te_cycles)
        return await self.send_runs(forward_waveform(word, half))

    async def send_runs(self, runs: list[tuple[int, int]]) -> int:
        """Drive arbitrary runs, including invalid ones, and check intervening idle too."""
        await Timer(1, unit="ns")
        assert self.gear_tx() == 1
        for lvl, dur in runs:
            self.ctrl_tx = lvl
            self._apply_bus()
            await delay(dur)
        self.ctrl_tx = 1
        self._apply_bus()
        assert not self.edges, f"gear drove TX before forward EOF: {self.edges}"
        return cycle()

    async def capture_backward(self, forward_eof_cycle: int, window_te: int = 46) -> tuple[list[tuple[int, int]], int]:
        """Return every effective TX transition through the end of this window."""
        await delay(forward_eof_cycle + window_te * round(TE) - cycle())
        edges, self.edges = self.edges, []
        return edges, cycle()

    async def check_query(self, level: int, half: int = round(TE)) -> None:
        eof = await self.send_forward(encode_command(0, QUERY_ACTUAL_LEVEL_OPCODE), half)
        edges, end_c = await self.capture_backward(eof)
        got = grade_backward_edges(edges, eof, end_c)
        assert got == level, f"expected reply 0x{level:02x}, got 0x{got:02x}"
        reply_delay = edges[0][0] - (eof - 4 * half)
        half_bits = [
            (b[0] - a[0]) / round((b[0] - a[0]) / TE) for a, b in zip(edges, edges[1:])
        ]
        self.dut._log.info(
            "level 0x%02x (query Te=%d): reply delay %d cycles after end-of-data, half-bit %.1f..%.1f cycles",
            level, half, reply_delay, min(half_bits), max(half_bits),
        )
        assert REPLY_DELAY_CYCLES[0] <= reply_delay <= REPLY_DELAY_CYCLES[1], reply_delay
        lo, hi = BACKWARD_HALF_BIT_CYCLES
        assert all(lo <= h <= hi for h in half_bits), half_bits


async def boot_gear(dut, words: list[int]) -> ControllerModelDriver:
    await load_program(dut, words)
    ctrl = ControllerModelDriver(dut)
    await with_timeout(ValueChange(dut.uio_oe), 20, "us")
    await ReadOnly()
    assert int(dut.uio_oe.value) == (1 << TX_BIT)
    assert ((int(dut.uio_out.value) >> TX_BIT) & 1) == 1
    await Timer(1, unit="ns")
    ctrl._apply_bus()
    return ctrl


@cocotb.test()
async def test_model_controller_levels_and_tolerance_edges(dut):
    """Independent model controller sends queries, foreign-address / unknown
    commands, MASK, and 4 distinct direct arc levels across
    both ends of the forward timing tolerance, grading every reply."""
    words = parse_hex_image(IMAGE)
    program = asm.assemble_file(SOURCE)
    assert not asm.check_against(program, IMAGE.parent), "committed dali_gear artifacts drifted"
    assert words == program.words and len(words) <= 256
    assert not cfg_has_reachable_halt(words), "dali_gear must run forever (0 reachable HALT)"
    assert POWER_ON_LEVEL != 0x54

    Clock(dut.clk, PERIOD_NS, unit="ns", impl="gpi").start()
    ctrl = await boot_gear(dut, words)
    try:
        # Wait until power-on level is published on uo_out
        await delay(30)
        assert int(dut.uo_out.value) == POWER_ON_LEVEL

        # 1. Query before any level command -> must answer power-on level (0xFE != 0x54)
        await ctrl.check_query(POWER_ON_LEVEL)

        # 2. Commands for other short addresses or unimplemented opcodes -> silent, level unchanged
        for ignored_word in (
            encode_direct_arc(1, 0x33),
            encode_command(1, QUERY_ACTUAL_LEVEL_OPCODE),
            encode_command(0, 0x90),
        ):
            eof = await ctrl.send_forward(ignored_word, round(TE))
            edges, _ = await ctrl.capture_backward(eof, window_te=26)
            assert edges == [], f"unexpected reply to {ignored_word:#06x}: {edges}"
            assert int(dut.uo_out.value) == POWER_ON_LEVEL

        # 3. Four distinct direct arc power levels across ceil(TE_MIN), nominal, and floor(TE_MAX)
        cases = (
            (0x1B, ceil(TE_MIN), floor(TE_MAX)),
            (0xA7, floor(TE_MAX), ceil(TE_MIN)),
            (0x00, ceil(TE_MIN), ceil(TE_MIN)),
            (0x81, floor(TE_MAX), floor(TE_MAX)),
        )
        for level, cmd_te, qry_te in cases:
            await ctrl.send_forward(encode_direct_arc(0, level), cmd_te)
            await delay(round(8 * TE))
            assert int(dut.uo_out.value) == level
            await ctrl.check_query(level, qry_te)

        # 4. Direct arc 0xFF (MASK) must leave actual level unchanged (0x81)
        await ctrl.send_forward(encode_direct_arc(0, DIRECT_ARC_MASK), round(TE))
        await delay(round(8 * TE))
        await ctrl.check_query(0x81)

        ctrl.pads.assert_no_contention()
        assert ctrl.pads.oe_seen == (1 << TX_BIT)
    finally:
        ctrl.stop()


@cocotb.test()
async def test_malformed_forward_frames(dut):
    """A complete bad command must leave both the output and the queried level intact."""
    Clock(dut.clk, PERIOD_NS, unit="ns", impl="gpi").start()
    ctrl = await boot_gear(dut, parse_hex_image(IMAGE))
    try:
        await delay(30)
        for word in (encode_direct_arc(0, 0x54), encode_command(0, QUERY_ACTUAL_LEVEL_OPCODE)):
            runs = forward_waveform(word)
            # All remaining half-bits are valid, including both stop bits.
            for width in (18_700, 23_300):
                eof = await ctrl.send_runs([(0, width), *runs[1:]])
                edges, _ = await ctrl.capture_backward(eof, window_te=26)
                assert not edges, (word, width, edges)
                assert int(dut.uo_out.value) == POWER_ON_LEVEL

        for level, high in ((0x54, 75_600), (0x55, 94_500)):
            # Violate the final high just before 4 Te_min (5 for a merged
            # final one). Hold low long enough to be seen by the idle poll.
            runs = forward_waveform(encode_direct_arc(0, level))
            eof = await ctrl.send_runs([*runs[:-1], (1, high), (0, 5_000)])
            edges, _ = await ctrl.capture_backward(eof, window_te=26)
            assert not edges, (level, edges)
            assert int(dut.uo_out.value) == POWER_ON_LEVEL

        await ctrl.check_query(POWER_ON_LEVEL)
        ctrl.pads.assert_no_contention()
    finally:
        ctrl.stop()


@cocotb.test()
async def test_mid_frame_start_and_mid_frame_stop_pin_release(dut):
    """Run `dali_gear.hex` on Engine 1 (`PIN_UIO_MASK = 0x03`) under an Engine 0
    supervisor: start Engine 1 right in the middle of an active `0x0033` forward
    frame (verifying safe recovery and unchanged power-on level), update and
    query `0x6C`, then stop Engine 1 mid-backward-frame while `uio[0]` is driven
    low and verify immediate `uio_oe == 0x00` pin release (DR 0027)."""
    Clock(dut.clk, PERIOD_NS, unit="ns", impl="gpi").start()
    gear_words = parse_hex_image(IMAGE)

    # Tiny Engine 0 supervisor:
    # - Hands uio[1:0] (0x03) and uo_out[7:0] (0xFF) to Engine 1
    # - Waits until ui_in[2] == 1 to start Engine 1 (mid-frame start trigger!)
    # - Waits until ui_in[2] == 0 to stop Engine 1 (mid-frame stop trigger!)
    sup_words = asm.assemble_text(
        """
        LDI   R0, 0x90          ; CFG_TARGET_ONLY | target=1, eng_run_mask=0001 (Engine 1 stopped)
        WCTL  ENG_CTRL, R0
        LDI   R0, 0x03
        WCTL  PIN_UIO_MASK, R0
        LDI   R0, 0xFF
        WCTL  PIN_UO_MASK, R0
        LDI   R2, 0x04          ; ui_in[2] run gate
    wait_go:
        IN    R3, UI_IN
        AND   R3, R2
        BZ    wait_go
        LDI   R0, 0x13          ; target=1, eng_run_mask=0011 (start Engine 1!)
        WCTL  ENG_CTRL, R0
    wait_stop:
        IN    R3, UI_IN
        AND   R3, R2
        BNZ   wait_stop
        LDI   R0, 0x11          ; target=1, eng_run_mask=0001 (stop Engine 1!)
        WCTL  ENG_CTRL, R0
        HALT
        """,
        "<eng0_dali_sup>",
    ).words

    steps = loadseq.generate_multibank_steps({0: sup_words, 1: gear_words})
    for ui_in, uio_in, rst_n, ena in steps:
        dut.ui_in.value = ui_in
        dut.uio_in.value = uio_in
        dut.rst_n.value = rst_n
        dut.ena.value = ena
        await RisingEdge(dut.clk)

    ctrl = ControllerModelDriver(dut)
    pads = ctrl.pads
    try:
        await delay(20)
        assert int(dut.uio_oe.value) == 0x00, "stopped Engine 1 must not drive uio"

        # Start Engine 1 ten half-bits into an uninterrupted 16-bit frame.
        sending = cocotb.start_soon(ctrl.send_forward(encode_direct_arc(0, 0x33)))
        await delay(10 * round(TE))
        dut.ui_in.value = 0x04
        await sending
        await delay(round(10 * TE))
        assert int(dut.uo_out.value) == POWER_ON_LEVEL

        await ctrl.send_forward(encode_direct_arc(0, 0x6C), round(TE))
        await delay(round(8 * TE))
        assert int(dut.uo_out.value) == 0x6C

        await ctrl.check_query(0x6C)

        # Trigger a second QUERY ACTUAL LEVEL and stop Engine 1 mid-backward-frame while TX is actively LOW!
        eof2 = await ctrl.send_forward(encode_command(0, QUERY_ACTUAL_LEVEL_OPCODE), round(TE))
        # Wait for gear TX falling edge (uio_oe == 0x01 and uio_out[0] == 0)
        while True:
            await with_timeout(ValueChange(dut.uio_out), 25, "ms")
            await ReadOnly()
            if (int(dut.uio_oe.value) & 1) == 1 and (int(dut.uio_out.value) & 1) == 0:
                break
        assert cycle() > eof2
        # Walk 5,000 cycles into the low half-bit, then drop ui_in[2] -> Engine 0 stops Engine 1!
        await delay(5_000)
        await ReadOnly()
        assert int(dut.uio_oe.value) == 0x01 and (int(dut.uio_out.value) & 1) == 0
        await Timer(1, unit="ns")
        dut.ui_in.value = 0x00

        # Supervisor poll loop takes <= 6 cycles to write ENG_CTRL and reset Engine 1
        for _ in range(10):
            await RisingEdge(dut.clk)
            await ReadOnly()
            if int(dut.uio_oe.value) == 0x00:
                break
        assert int(dut.uio_oe.value) == 0x00, "stopping Engine 1 mid-frame failed to release uio_oe"
        assert pads.level(TX_BIT) == 1, "pull-up must restore released DALI TX line to idle high"
        assert int(dut.uo_out.value) == 0x00, "DR 0027: stopped engine uo_out resets to 0x00"
        pads.assert_no_contention()
    finally:
        ctrl.stop()


async def _run_against_master_machine(dut, gear_words: list[int], *, gear_start_delay_cycles: int = 0) -> int:
    """Run committed `dali_master.hex` on `isa.Machine` wired chip-to-chip
    (`RX = master_TX & gear_TX`) against `gear_words` on the RTL `dut`."""
    master = isa.Machine(parse_hex_image(MASTER_IMAGE))

    # Pre-advance master if testing a gear that joined after master's one-time 0x0054 command
    for _ in range(gear_start_delay_cycles):
        m_tx = (master.row.uio_out & 1) if (master.row.uio_oe & 1) else 1
        master.step(0x00, (m_tx << TX_BIT) | (m_tx << RX_BIT))

    pads = UioPads(
        dut,
        pulls={TX_BIT: "up"},
        tie={i: 0 for i in range(8) if i not in (TX_BIT, RX_BIT)},
        name="dali-two-chip",
    ).start()

    try:
        steps = loadseq.generate_steps(gear_words)
        for ui_in, _uio_in, rst_n, ena in steps:
            dut.ui_in.value = ui_in
            dut.rst_n.value = rst_n
            dut.ena.value = ena
            await RisingEdge(dut.clk)

        # Event-driven cycle-exact lockstep: batch constant-bus spans between
        # master TX changes and DUT uio_out edges (~200 cocotb wakeups vs 4M).
        def _master_tx(m: isa.Machine) -> int:
            return (m.row.uio_out & 1) if (m.row.uio_oe & 1) else 1

        def _gear_tx() -> int:
            oe = int(dut.uio_oe.value)
            return (int(dut.uio_out.value) & 1) if (oe & 1) else 1

        await ReadOnly()
        m_tx = _master_tx(master)
        g_tx = _gear_tx()
        bus = m_tx & g_tx
        await Timer(1, unit="ns")
        pads.drive(RX_BIT, bus)

        published: list[int] = []
        required = 1 if gear_start_delay_cycles else 2
        max_cycles = 2_600_000 if gear_start_delay_cycles else 5_000_000
        sim_elapsed = 0
        while sim_elapsed < max_cycles:
            master.events.clear()
            master.c_src_log.clear()  # omit trace history from the preview copy
            # Preview how many cycles the master keeps TX unchanged under the current bus
            probe = copy.deepcopy(master)
            const_in = (1 << TX_BIT) | (bus << RX_BIT)
            limit = min(25_000, max_cycles - sim_elapsed)
            span = 0
            while span < limit:
                r = probe.step(0x00, const_in)
                span += 1
                next_m_tx = (r.uio_out & 1) if (r.uio_oe & 1) else 1
                if next_m_tx != m_tx:
                    break

            c0 = cycle()
            await First(delay(span), ValueChange(dut.uio_out), ValueChange(dut.uio_oe))
            await ReadOnly()
            c1 = cycle()
            actual = max(0, c1 - c0)
            for _ in range(actual):
                master.step(0x00, const_in)
            sim_elapsed += actual
            m_tx = _master_tx(master)
            g_tx = _gear_tx()
            new_bus = m_tx & g_tx
            await Timer(1, unit="ns")
            if new_bus != bus:
                bus = new_bus
                pads.drive(RX_BIT, bus)
            elif actual == 0:
                await RisingEdge(dut.clk)
                master.step(0x00, (1 << TX_BIT) | (bus << RX_BIT))
                sim_elapsed += 1
                await ReadOnly()
                m_tx = _master_tx(master)
                g_tx = _gear_tx()
                await Timer(1, unit="ns")
                bus = m_tx & g_tx
                pads.drive(RX_BIT, bus)

            # Consecutive replies publish the same byte. Count retired
            # RESULT writes even when no output bit changes.
            for event in master.events:
                if event.mnemonic == "OUT" and event.info.get("port") == isa.PORT_UO_OUT:
                    published.append(master.row.uo_out)
            if len(published) >= required:
                break

        pads.assert_no_contention()
        assert len(published) == required and len(set(published)) == 1, published
        return published[-1]
    finally:
        pads.stop()


@cocotb.test()
async def test_against_dali_master_firmware(dut):
    """Chip-to-chip conversation against unmodified `firmware/build/dali_master.hex`:
    simultaneous boot updates gear 0xFE -> 0x54 and `dali_master` publishes `0x54`;
    starting gear after `dali_master`'s one-time `0x0054` command answers `0xFE`."""
    gear_words = parse_hex_image(IMAGE)

    Clock(dut.clk, PERIOD_NS, unit="ns", impl="gpi").start()
    # 1. Both chips start together: master sends 0x0054 then loops 0x01A0 -> master publishes 0x54
    got_sync = await _run_against_master_machine(dut, gear_words, gear_start_delay_cycles=0)
    assert got_sync == 0x54, f"expected master RESULT 0x54, got 0x{got_sync:02x}"
    assert int(dut.uo_out.value) == 0x54

    # 2. Gear started after master's initial 0x0054 (~1,500,000 cycles): answers power-on 0xFE != 0x54
    got_late = await _run_against_master_machine(dut, gear_words, gear_start_delay_cycles=1_500_000)
    assert got_late == POWER_ON_LEVEL and got_late != 0x54, (
        f"late-started gear should answer power-on 0x{POWER_ON_LEVEL:02x}, got 0x{got_late:02x}"
    )


@cocotb.test()
async def test_rejected_broken_mutants(dut):
    """Deliberately broken versions of `dali_gear.asm` must be rejected:
      1. Early reply mutant (settling wait < 7 Te after forward EOF).
      2. Level-ignoring mutant (direct arc store skipped, stays at 0xFE).
      3. Shortened backward TX half-bit mutant (outside Manchester tolerance).
      4. Release a driven low for one clock using only UIO_DIR.
    """
    Clock(dut.clk, PERIOD_NS, unit="ns", impl="gpi").start()
    src = SOURCE.read_text(encoding="utf-8")

    # Mutant 1: Early reply (< 7 Te settling time after forward EOF)
    site_settle = "        LDI   R0, 6            ; backward settling blocks (7..22 Te)"
    assert src.count(site_settle) == 1
    early_words = asm.assemble_text(
        src.replace(site_settle, "        LDI   R0, 1            ; (mutant) early reply < 7 Te"),
        "<mutant_early_reply>",
    ).words
    ctrl = await boot_gear(dut, early_words)
    try:
        await delay(30)
        eof = await ctrl.send_forward(encode_command(0, QUERY_ACTUAL_LEVEL_OPCODE), round(TE))
        edges, end_c = await ctrl.capture_backward(eof)
        try:
            grade_backward_edges(edges, eof, end_c)
        except ValueError as exc:
            assert "7..22 Te" in str(exc), str(exc)
            dut._log.info("Early-reply mutant rejected as expected: %s", exc)
        else:
            raise AssertionError("NEGATIVE CONTROL FAILED: early-reply mutant passed grade_backward_edges")
    finally:
        ctrl.stop()

    # Mutant 2: Ignores direct arc power command (address match corrupted)
    site_arc = "        OR    R2, R2           ; addr == 0x00 -> direct arc to short addr 0"
    assert src.count(site_arc) == 1
    ignore_words = asm.assemble_text(
        src.replace(site_arc, "        LDI   R2, 1\n        OR    R2, R2           ; (mutant) never matches 0x00"),
        "<mutant_ignore_level>",
    ).words
    ctrl2 = await boot_gear(dut, ignore_words)
    try:
        await delay(30)
        await ctrl2.send_forward(encode_direct_arc(0, 0x54), round(TE))
        await delay(round(8 * TE))
        eof = await ctrl2.send_forward(encode_command(0, QUERY_ACTUAL_LEVEL_OPCODE), round(TE))
        edges, end_c = await ctrl2.capture_backward(eof)
        got = grade_backward_edges(edges, eof, end_c)
        assert got != 0x54, "NEGATIVE CONTROL FAILED: level-ignoring mutant answered 0x54"
        dut._log.info("Level-ignoring mutant answered 0x%02x != 0x54 (rejected)", got)
    finally:
        ctrl2.stop()

    # Mutant 3: Shortened backward TX half-bit
    site_tx = "tx_a:   WAIT  255              ; backward TX first half"
    assert src.count(site_tx) == 1
    short_tx_words = asm.assemble_text(
        src.replace(site_tx, "tx_a:   WAIT  160              ; (mutant) shortened backward TX half"),
        "<mutant_short_tx_half>",
    ).words
    ctrl3 = await boot_gear(dut, short_tx_words)
    try:
        await delay(30)
        eof = await ctrl3.send_forward(encode_command(0, QUERY_ACTUAL_LEVEL_OPCODE), round(TE))
        edges, end_c = await ctrl3.capture_backward(eof)
        try:
            grade_backward_edges(edges, eof, end_c)
        except ValueError as exc:
            assert "outside timing tolerance" in str(exc), str(exc)
            dut._log.info("Shortened backward TX half-bit mutant rejected: %s", exc)
        else:
            raise AssertionError("NEGATIVE CONTROL FAILED: shortened TX half-bit passed")
    finally:
        ctrl3.stop()

    # Mutant 4: the data latch stays low, but the pad briefly floats high.
    site_low = "        OUT   UIO_OUT, R3\n        JMP   first_wait"
    assert src.count(site_low) == 1
    glitch_words = asm.assemble_text(
        src.replace(site_low, """        OUT   UIO_OUT, R3
        WCTL  UIO_DIR, R3
        WCTL  UIO_DIR, R1
        JMP   first_wait"""),
        "<mutant_tx_enable_glitch>",
    ).words
    ctrl = await boot_gear(dut, glitch_words)
    try:
        await delay(30)
        eof = await ctrl.send_forward(encode_command(0, QUERY_ACTUAL_LEVEL_OPCODE))
        edges, end_c = await ctrl.capture_backward(eof)
        start = edges[0][0]
        assert edges[:3] == [(start, 0), (start + 1, 1), (start + 2, 0)], edges
        try:
            grade_backward_edges(edges, eof, end_c)
        except ValueError as exc:
            assert "interval 1 cycles outside timing tolerance" in str(exc), str(exc)
            dut._log.info("TX enable glitch rejected: %s", exc)
        else:
            raise AssertionError("NEGATIVE CONTROL FAILED: one-clock TX enable glitch passed")
    finally:
        ctrl.stop()
