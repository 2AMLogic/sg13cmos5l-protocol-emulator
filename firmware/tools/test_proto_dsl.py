#!/usr/bin/env python3
"""Self-test and independent ISS / protocol-oracle cross-check for `proto_dsl.py`.

Stdlib only (no pytest, no simulator):
    python3 firmware/tools/test_proto_dsl.py

Wired into `scripts/lint-manifest.txt` (`npm run lint`). Verifies:
  1. Latency-table agreement across `proto_dsl.py`, `firmware/tools/asm.py`,
     and `verification/reference_models/isa.py` (`static_cost`).
  2. Symbolic register allocation over `R0..R3` and compile-time rejection of
     `>4` live symbolic bindings, explicit pin collisions, double-free, and
     use-after-free (`RegisterConflictError`).
  3. Cycle-balanced conditionals (`if_zero`, `if_not_zero`, `if_bit_set`,
     `if_bit_clear` in both callback and context-manager styles), 0-cycle
     lockstep parity on both arms in `isa.py`, compile-time rejection of
     unbalanced arms (`BranchImbalanceError`), and honest rejection of
     `if_carry`/`if_not_carry` on the frozen DR 0017 ISA (`ISAConstraintError`).
  4. Exact-period `timed_slot(cycles=N)` residual `NOP`/`WAIT` solver
     (including multi-`WAIT` decomposition > 256 cycles and multi-cycle
     `WCTL`/`RCTL`), `.cyclesec` emission, and compile-time rejection of
     over-budget or non-static slots (`CycleBudgetExceededError`).
  5. Constant-trip-count `repeat(trips=K)` loops (`1..256` trips, nested loops,
     `iter_cycles` pacing, and composition inside `timed_slot`) with 0-cycle
     discrepancy against `isa.py`.
  6. DR 0012 pin-direction safety check across straight-line and branching CFGs,
     rejecting `WCTL UIO_DIR` or `WCTL UIO_OD` reachable before `OUT UIO_OUT`
     (`PinSafetyError`), plus explicit `PIN_UIO_MASK == 0` scratch opt-out.
  7. Four parameterized protocol generators (8N1 UART TX, Modes 0-3 full-duplex
     SPI controller, Fast/Standard open-drain I2C controller write, and
     balanced-branch DALI Manchester transmitter) across DR 0010 and DR 0030
     bus-row (`W0..W3 = uio[4..7]`) pin maps:
       - zero `asm.py` warnings on timed sections,
       - 0-cycle discrepancy between compiler static predictions and `isa.py`
         execution (`Machine` + headless `UioPads`),
       - 100% protocol conformance against `reference_models/{uart,spi,i2c,dali}.py`
         and `spi_mosi_timing.py`.
  8. CLI (`--list-examples`, `--emit`, `--assemble`, `--verify`) and
     byte-for-byte freshness of committed examples in `firmware/examples/dsl/`.
"""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO_ROOT / "verification"))

import asm  # noqa: E402
import proto_dsl as dsl  # noqa: E402
from reference_models import dali as dali_model  # noqa: E402
from reference_models import i2c as i2c_model  # noqa: E402
from reference_models import isa  # noqa: E402
from reference_models import spi as spi_model  # noqa: E402
from reference_models import uart as uart_model  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402
from spi_mosi_timing import (  # noqa: E402
    captured_from_signal,
    grade_mosi_timing,
    min_setup_hold_cycles,
)
from uio_pads import (  # noqa: E402
    UioPads,
    assert_i2c_open_drain,
    assert_spi_push_pull,
    i2c_board,
    spi_board,
)

CLK_NS = 20.0  # Nominal 50 MHz core clock (20 ns/cycle)


def run_iss_trace(
    compiled: dsl.CompiledProgram,
    *,
    pads: Optional[UioPads] = None,
    on_edge: Optional[Callable[[int, float, isa.Machine, isa.Row], int]] = None,
    max_edges: int = 2_000_000,
) -> Tuple[isa.Machine, Dict[int, Signal], Dict[int, Signal], List[Tuple[str, int]]]:
    """Assemble `compiled` with `asm.py`, execute on `isa.Machine`, and check
    static cycle predictions to 0 cycles of discrepancy.

    Returns `(machine, uo_signals, uio_signals, observed_slot_runs)` where
    `observed_slot_runs` records `(slot_name, elapsed_cycles)` for every dynamic
    entry-to-exit traversal of each `SlotPrediction`.
    """
    program = asm.assemble_text(compiled.asm_text, source_name=f"{compiled.name}.asm")
    assert not program.warnings, (
        f"{compiled.name}: unexpected asm.py warning(s): {program.warnings}"
    )
    assert len(program.words) == compiled.total_words, (
        f"{compiled.name}: word count mismatch ({len(program.words)} vs {compiled.total_words})"
    )

    m = isa.Machine(program.words)
    uo_signals = {bit: Signal(0, name=f"uo_out[{bit}]") for bit in range(8)}
    if pads is not None:
        pads.start_headless(t_ns=0.0, uio_oe=0, uio_out=0)

    # Track active timed_slot dynamic traversals by start_addr / exit_addr.
    slots_by_start: Dict[int, List[dsl.SlotPrediction]] = {}
    for sp in compiled.slot_predictions:
        slots_by_start.setdefault(sp.start_addr, []).append(sp)
    active_slots: Dict[str, int] = {}  # slot.name -> entry_edge_before_first_ins
    slot_specs: Dict[str, dsl.SlotPrediction] = {
        sp.name: sp for sp in compiled.slot_predictions
    }
    observed_slots: List[Tuple[str, int]] = []

    # Edge 1 primes fetch (DR 0005 run-phase entry +1 cycle).
    ui_val = 0
    uio_val = pads.uio_in_int() if pads is not None else 0
    m.step(ui_in=ui_val, uio_in=uio_val)
    assert m.primed and not m.halted

    while not m.halted:
        if m.edge >= max_edges:
            raise AssertionError(
                f"{compiled.name}: failed to HALT within {max_edges} edges (pc={m.pc:#04x})"
            )
        # When not mid-stall (`_remaining == 0`), `m.pc` is about to start executing on `m.edge + 1`.
        if m._remaining == 0:
            # Close any active slot whose exit address (`end_addr + 1`) was reached.
            finished = [
                name
                for name, start_edge in active_slots.items()
                if m.pc == slot_specs[name].end_addr + 1
            ]
            for name in finished:
                elapsed = m.edge - active_slots.pop(name)
                observed_slots.append((name, elapsed))
            # Open any slot starting at `m.pc` (if not already active inside a loop back-edge).
            for sp in slots_by_start.get(m.pc, ()):
                if sp.name not in active_slots:
                    active_slots[sp.name] = m.edge

        uio_val = pads.uio_in_int() if pads is not None else 0
        row = m.step(ui_in=ui_val, uio_in=uio_val)
        t_ns = m.edge * CLK_NS

        for bit in range(8):
            uo_signals[bit].add(t_ns, (row.uo_out >> bit) & 1)
        if pads is not None:
            # DR 0020 top-level pad data rule: open-drain pins tie pad data low.
            top_uio_out = row.uio_out & ~m.uio_od
            pads.update_design(t_ns, row.uio_oe, top_uio_out)
        if on_edge is not None:
            ui_val = on_edge(m.edge, t_ns, m, row)

        if m.halted and active_slots:
            # If HALT itself closed or followed a slot at `end_addr + 1`.
            for name, start_edge in list(active_slots.items()):
                if m.pc == slot_specs[name].end_addr:
                    elapsed = m.edge - start_edge
                    observed_slots.append((name, elapsed))
                    del active_slots[name]

    assert not active_slots, f"{compiled.name}: unclosed timed slots at HALT: {active_slots}"

    exec_cycles = sum(ev.cost for ev in m.events)
    assert m.edge - 1 == exec_cycles, (
        f"{compiled.name}: ISS edge accounting mismatch ({m.edge - 1} vs {exec_cycles})"
    )
    if compiled.static_total_cycles is not None:
        assert compiled.static_total_cycles == exec_cycles, (
            f"{compiled.name}: static_total_cycles={compiled.static_total_cycles} != "
            f"isa.py executed cycles={exec_cycles}"
        )
    for name, elapsed in observed_slots:
        want = slot_specs[name].predicted_cycles
        assert elapsed == want, (
            f"{compiled.name}: timed_slot {name!r} predicted {want} cycles, "
            f"isa.py executed {elapsed} cycles"
        )

    uio_signals: Dict[int, Signal] = {}
    if pads is not None:
        for pin in range(8):
            hist = pads.transitions[pin]
            init_lvl = int(hist[0][1]) if hist and hist[0][0] == 0.0 else 0
            sig = Signal(init_lvl, name=f"uio[{pin}]")
            for t_tr, lvl in hist:
                if lvl in ("0", "1"):
                    sig.add(t_tr, int(lvl))
            uio_signals[pin] = sig
    return m, uo_signals, uio_signals, observed_slots


class TestProtoDSL(unittest.TestCase):
    # ------------------------------------------------------------------
    # 1. Exact Latency Table Equivalence
    # ------------------------------------------------------------------
    def test_latency_table_matches_asm_and_isa(self) -> None:
        one_cycle_lines = [
            ("NOP", "NOP"),
            ("LDI", "LDI R0, 0x42"),
            ("MOV", "MOV R0, R1"),
            ("ADD", "ADD R0, R1"),
            ("SUB", "SUB R0, R1"),
            ("AND", "AND R0, R1"),
            ("OR", "OR R0, R1"),
            ("XOR", "XOR R0, R1"),
            ("SHF", "SHF R0, LEFT"),
            ("IN", "IN R0, UI_IN"),
            ("OUT", "OUT UO_OUT, R0"),
            ("JMP", "JMP 0"),
            ("BZ", "BZ 0"),
            ("BNZ", "BNZ 0"),
            ("HALT", "HALT"),
        ]
        for mn, line in one_cycle_lines:
            prog = asm.assemble_text(line + "\n")
            word = prog.words[0]
            self.assertEqual(dsl.instruction_cycles(mn), 1)
            self.assertEqual(prog.instructions[0].cycles, 1)
            self.assertEqual(isa.static_cost(word), 1)

        for imm in (0, 1, 43, 127, 254, 255):
            prog = asm.assemble_text(f"WAIT {imm}\n")
            word = prog.words[0]
            want = imm + 1
            self.assertEqual(dsl.instruction_cycles("WAIT", imm=imm), want)
            self.assertEqual(prog.instructions[0].cycles, want)
            self.assertEqual(isa.static_cost(word), want)

        for name, (k, writable, readable, wcyc, rcyc) in asm.CTL_REGS.items():
            if writable:
                p_w = asm.assemble_text(f"WCTL {name}, R0\n")
                self.assertEqual(dsl.instruction_cycles("WCTL", ctl=name), wcyc)
                self.assertEqual(dsl.instruction_cycles("WCTL", ctl=k), wcyc)
                self.assertEqual(p_w.instructions[0].cycles, wcyc)
                self.assertEqual(isa.static_cost(p_w.words[0]), wcyc)
            else:
                with self.assertRaises(dsl.ISAConstraintError):
                    dsl.instruction_cycles("WCTL", ctl=name)
            if readable:
                p_r = asm.assemble_text(f"RCTL R0, {name}\n")
                self.assertEqual(dsl.instruction_cycles("RCTL", ctl=name), rcyc)
                self.assertEqual(dsl.instruction_cycles("RCTL", ctl=k), rcyc)
                self.assertEqual(p_r.instructions[0].cycles, rcyc)
                self.assertEqual(isa.static_cost(p_r.words[0]), rcyc)
            else:
                with self.assertRaises(dsl.ISAConstraintError):
                    dsl.instruction_cycles("RCTL", ctl=name)

    # ------------------------------------------------------------------
    # 2. Symbolic Register Allocator & Negative Checks (c)
    # ------------------------------------------------------------------
    def test_register_allocator_and_conflicts(self) -> None:
        prog = dsl.ProgramBuilder("reg_demo")
        with prog.reg("a", init=0x11) as ra:
            self.assertEqual(ra.phys, "R0")
            with prog.reg("b", reg="R2", init=0x22) as rb:
                self.assertEqual(rb.phys, "R2")
                rc = prog.alloc("c", init=0x33)
                self.assertEqual(rc.phys, "R1")
                rd = prog.alloc("d", init=0x44)
                self.assertEqual(rd.phys, "R3")

                # Negative check (c1): >4 live symbolic registers -> RegisterConflictError.
                with self.assertRaises(dsl.RegisterConflictError) as ctx_spill:
                    prog.alloc("e_spill")
                self.assertIn("R0", str(ctx_spill.exception))
                self.assertIn("R3", str(ctx_spill.exception))

                # Negative check (c3): explicit physical register collision while live.
                with self.assertRaises(dsl.RegisterConflictError):
                    prog.alloc("collide", reg="R2")

                prog.free(rc)
                # Double-free is caught.
                with self.assertRaises(dsl.RegisterConflictError):
                    prog.free(rc)
                # Negative check (c2): use-after-free on manual free.
                with self.assertRaises(dsl.RegisterConflictError):
                    prog.ldi(rc, 0x99)

                # Re-allocating takes the freed R1 deterministically.
                rc2 = prog.alloc("c2", init=0x55)
                self.assertEqual(rc2.phys, "R1")
                prog.add(ra, rc2)
                prog.free(rc2)
                prog.free(rd)

            # Negative check (c2): use-after-free after exiting `with prog.reg(...)`.
            with self.assertRaises(dsl.RegisterConflictError):
                prog.mov(ra, rb)
            prog.out("UO_OUT", ra)
        prog.halt()

        compiled = prog.compile()
        m, _, _, _ = run_iss_trace(compiled)
        self.assertEqual(m.row.uo_out, 0x66)

    # ------------------------------------------------------------------
    # 3. Cycle-Balanced Conditionals & Negative Checks (a)
    # ------------------------------------------------------------------
    def test_balanced_conditionals_and_imbalance(self) -> None:
        # Both callback style and context-manager style, executed across both Z=1 and Z=0.
        for input_val, expected_out in ((0x00, 0xAA), (0x01, 0x52)):
            prog = dsl.ProgramBuilder(f"cond_{input_val}")
            with prog.reg("val", init=input_val) as r_val, prog.reg(
                "mask", init=0x01
            ) as r_mask, prog.reg("out") as r_out:
                with prog.timed_slot(cycles=20, name="cond_slot"):
                    prog.and_(r_val, r_mask)  # sets Z=1 when input_val==0
                    # Context-manager style with asymmetric body lengths (1 cyc vs 4 cyc).
                    with prog.if_zero() as br:  # default pad=True inside timed_slot
                        with br.then_():
                            prog.ldi(r_out, 0xAA)  # 1 cycle
                        with br.else_():
                            prog.ldi(r_out, 0x50)  # 1 cycle
                            prog.add(r_out, r_mask)  # +1
                            prog.add(r_out, r_mask)  # +1
                            prog.wait(2)  # +3 -> 6 cycles in else body
                    prog.out("UO_OUT", r_out)
                # Also test if_bit_set with empty else_ and pad=True outside timed_slot.
                prog.if_bit_set(
                    r_out,
                    0x80,
                    then_=lambda: prog.nop(),
                    pad=True,
                )
            prog.halt()
            compiled = prog.compile()
            m, _, _, slots = run_iss_trace(compiled)
            self.assertEqual(m.row.uo_out, expected_out)
            self.assertEqual(slots, [("cond_slot", 20)])
            self.assertEqual(compiled.static_total_cycles, 28)

        # Negative check (a1): equal 2-cycle bodies with pad=False are STILL unbalanced
        # by 1 cycle because the fall-through arm executes `JMP join` (4 vs 3 cycles)!
        p_unbal = dsl.ProgramBuilder("unbalanced_join")
        with p_unbal.reg("x", init=1) as rx:
            p_unbal.and_(rx, rx)
            with self.assertRaises(dsl.BranchImbalanceError) as ctx_imb:
                p_unbal.if_zero(
                    then_=lambda: (p_unbal.nop(), p_unbal.nop()),
                    else_=lambda: (p_unbal.nop(), p_unbal.nop()),
                    pad=False,
                )
            self.assertEqual(ctx_imb.exception.then_cycles, 4)
            self.assertEqual(ctx_imb.exception.else_cycles, 3)
            self.assertIn("4", str(ctx_imb.exception))
            self.assertIn("3", str(ctx_imb.exception))

        # Negative check (a2): unbalanced branch inside a timed_slot raises BranchImbalanceError.
        p_slot_unbal = dsl.ProgramBuilder("slot_unbalanced")
        with p_slot_unbal.reg("x", init=1) as rx:
            with self.assertRaises(dsl.BranchImbalanceError):
                with p_slot_unbal.timed_slot(cycles=30, name="bad_slot"):
                    p_slot_unbal.and_(rx, rx)
                    p_slot_unbal.if_not_zero(
                        then_=lambda: p_slot_unbal.wait(4),
                        else_=lambda: p_slot_unbal.nop(),
                        pad=False,
                    )

        # Frozen DR 0017 ISA has no BC/BNC (C is write-only per DR 0001 / DR 0016).
        p_carry = dsl.ProgramBuilder("carry_check")
        with self.assertRaises(dsl.ISAConstraintError):
            p_carry.if_carry(then_=lambda: p_carry.nop())
        with self.assertRaises(dsl.ISAConstraintError):
            p_carry.if_not_carry(then_=lambda: p_carry.nop())

    # ------------------------------------------------------------------
    # 4. Exact-Period `timed_slot` & Multi-WAIT (>256) & Negative Checks (b)
    # ------------------------------------------------------------------
    def test_timed_slot_and_over_budget(self) -> None:
        prog = dsl.ProgramBuilder("slots_demo")
        with prog.reg("r", init=0xA5) as r:
            # Exact fit (rem = 0): 1-cycle OUT in a 1-cycle slot.
            with prog.timed_slot(cycles=1, name="exact_1"):
                prog.out("UO_OUT", r)
            # rem = 1 -> single NOP.
            with prog.timed_slot(cycles=2, name="pad_nop"):
                prog.out("UO_OUT", r)
            # Multi-WAIT > 256 cycles + 9-cycle WCTL CRC_BYTE + 2-cycle RCTL PM_DATA_HI:
            # body = 1 (WCTL CRC_CFG) + 9 (WCTL CRC_BYTE) + 2 (RCTL PM_DATA_HI) = 12 cycles;
            # target = 600 -> rem = 588 = 2 * 256 + 76 (WAIT 255, WAIT 255, WAIT 75).
            with prog.timed_slot(cycles=600, name="multi_wait_600"):
                prog.wctl("CRC_CFG", r)
                prog.wctl("CRC_BYTE", r)
                prog.rctl(r, "PM_DATA_HI")
            # Boundary rem = 513 = 2 * 256 + 1 (WAIT 255, WAIT 255, NOP).
            with prog.timed_slot(cycles=514, name="multi_wait_514"):
                prog.nop()
        prog.halt()

        compiled = prog.compile()
        self.assertIn(".cyclesec multi_wait_600", compiled.asm_text)
        self.assertIn("WAIT  255", compiled.asm_text)
        _, _, _, slots = run_iss_trace(compiled)
        self.assertEqual(
            slots,
            [
                ("exact_1", 1),
                ("pad_nop", 2),
                ("multi_wait_600", 600),
                ("multi_wait_514", 514),
            ],
        )

        # Negative check (b1): over-budget timed_slot -> CycleBudgetExceededError.
        p_over = dsl.ProgramBuilder("over_budget")
        with p_over.reg("r", init=0) as r:
            with self.assertRaises(dsl.CycleBudgetExceededError) as ctx_over:
                with p_over.timed_slot(cycles=10, name="too_small"):
                    p_over.wctl("CRC_BYTE", r)  # 9 cycles
                    p_over.rctl(r, "PM_DATA_HI")  # +2 = 11 cycles > 10!
            self.assertEqual(ctx_over.exception.budget_cycles, 10)
            self.assertEqual(ctx_over.exception.actual_cycles, 11)
            self.assertIn("too_small", str(ctx_over.exception))

        # Negative check (b2): unstructured jump/poll inside timed_slot -> CycleBudgetExceededError.
        p_raw = dsl.ProgramBuilder("raw_branch_in_slot")
        with p_raw.reg("r") as r:
            with self.assertRaises(dsl.CycleBudgetExceededError):
                with p_raw.timed_slot(cycles=20, name="non_static"):
                    p_raw.label("poll")
                    p_raw.in_(r, "UI_IN")
                    p_raw.bz("poll")

    # ------------------------------------------------------------------
    # 5. Constant-Trip-Count `repeat(trips=K)` & Composition
    # ------------------------------------------------------------------
    def test_repeat_loops_and_iss_lockstep(self) -> None:
        # Test trips=1, trips=8 (with iter_cycles), trips=256 (8-bit 0x00 wraparound!),
        # and nested repeat inside a 5,208-cycle (9,600-baud class) timed_slot!
        prog = dsl.ProgramBuilder("repeat_demo")
        with prog.reg("acc", init=0) as r_acc, prog.reg("one", init=1) as r_one:
            # 1-trip loop
            with prog.repeat(trips=1, one=r_one, one_preloaded=True):
                prog.add(r_acc, r_one)
            # 256-trip loop: 1 + 256 = 257 -> wraps 8-bit acc to 0x01!
            with prog.repeat(trips=256, one=r_one, one_preloaded=True):
                prog.add(r_acc, r_one)
            # Compact 5,208-cycle slot using repeat(trips=20) inside timed_slot!
            with prog.timed_slot(cycles=5208, name="baud_9600_bit"):
                with prog.repeat(trips=20, one=r_one, one_preloaded=True):
                    prog.wait(250)  # 251 + 2 = 253 * 20 + 1 = 5061; slot pads +147!
            prog.out("UO_OUT", r_acc)
        prog.halt()

        compiled = prog.compile()
        self.assertLess(compiled.total_words, 25)  # 5,208-cycle delay + 256-loop in <25 words!
        m, _, _, slots = run_iss_trace(compiled)
        self.assertEqual(m.row.uo_out, 0x01)
        self.assertEqual(slots, [("baud_9600_bit", 5208)])

    # ------------------------------------------------------------------
    # 6. DR 0012 Pin-Direction Safety Check & Negative Checks (d)
    # ------------------------------------------------------------------
    def test_pin_direction_safety(self) -> None:
        # Negative check (d1): WCTL UIO_DIR before OUT UIO_OUT.
        p_dir = dsl.ProgramBuilder("unsafe_dir")
        with p_dir.reg("r", init=0x0B) as r:
            p_dir.wctl("UIO_DIR", r)
        p_dir.halt()
        with self.assertRaises(dsl.PinSafetyError):
            p_dir.compile()

        # Negative check (d2): WCTL UIO_OD before OUT UIO_OUT.
        p_od = dsl.ProgramBuilder("unsafe_od")
        with p_od.reg("r", init=0x0C) as r:
            p_od.wctl("UIO_OD", r)
        p_od.halt()
        with self.assertRaises(dsl.PinSafetyError):
            p_od.compile()

        # Negative check (d3): CFG path where only ONE branch arm preloads UIO_OUT!
        p_branch = dsl.ProgramBuilder("unsafe_branch_preload")
        with p_branch.reg("r", init=0x0C) as r:
            p_branch.and_(r, r)
            p_branch.if_zero(
                then_=lambda: p_branch.out("UIO_OUT", r),
                else_=lambda: p_branch.nop(),
                pad=True,
            )
            p_branch.wctl("UIO_OD", r)
        p_branch.halt()
        with self.assertRaises(dsl.PinSafetyError):
            p_branch.compile()

        # Positive: BOTH branch arms preload UIO_OUT -> safe on all paths.
        p_safe_branch = dsl.ProgramBuilder("safe_branch_preload")
        with p_safe_branch.reg("r", init=0x0C) as r:
            p_safe_branch.and_(r, r)
            p_safe_branch.if_zero(
                then_=lambda: p_safe_branch.out("UIO_OUT", r),
                else_=lambda: p_safe_branch.out("UIO_OUT", r),
                pad=True,
            )
            p_safe_branch.wctl("UIO_OD", r)
        p_safe_branch.halt()
        run_iss_trace(p_safe_branch.compile())

        # Positive opt-out 1: explicit scratch_uio_mask_zero=True flag.
        p_scratch = dsl.ProgramBuilder("scratch_uio_dir", scratch_uio_mask_zero=True)
        with p_scratch.reg("r", init=0x55) as r:
            p_scratch.wctl("UIO_DIR", r)
        p_scratch.halt()
        run_iss_trace(p_scratch.compile())

        # Positive opt-out 2: runtime `WCTL PIN_UIO_MASK, Rz` with known 0x00 register.
        p_mask0 = dsl.ProgramBuilder("runtime_mask_zero")
        with p_mask0.reg("z", init=0x00) as rz, p_mask0.reg("v", init=0x55) as rv:
            p_mask0.wctl("PIN_UIO_MASK", rz)
            p_mask0.wctl("UIO_DIR", rv)
        p_mask0.halt()
        run_iss_trace(p_mask0.compile())

    # ------------------------------------------------------------------
    # 7. Worked Protocol 1: Parameterized 8N1 UART TX (DR 0010 & DR 0030)
    # ------------------------------------------------------------------
    def test_worked_uart_tx_dr0010_and_dr0030(self) -> None:
        cases = [
            ("dr0010", 50, (0x5A, 0xA5)),
            ("dr0010", 300, (0xC3, 0x3C)),  # >256 multi-WAIT decomposition
            ("dr0030", 434, (0x5A, 0xA5)),  # DR 0030 bus-row W1 = uio[5], 115,200-class
        ]
        for pin_target, bit_cycles, frames in cases:
            with self.subTest(pin_target=pin_target, bit_cycles=bit_cycles):
                compiled = dsl.build_uart_tx(
                    frames=frames,
                    bit_cycles=bit_cycles,
                    pin_target=pin_target,
                )
                pads = (
                    UioPads(None, pulls={5: "up"}, tie={p: 0 for p in range(8) if p != 5})
                    if pin_target == "dr0030"
                    else None
                )
                _, uo_sigs, uio_sigs, _ = run_iss_trace(compiled, pads=pads)
                if pads is not None:
                    pads.assert_no_contention()
                    self.assertEqual(pads.oe_seen, 0x20)
                    tx_line = uio_sigs[5]
                else:
                    tx_line = uo_sigs[0]

                baud = 1e9 / (bit_cycles * CLK_NS)
                decoder = uart_model.UartDecoder(baud=baud, back_to_back=True)
                t_decode_from = (
                    0.0
                    if tx_line.initial == 1
                    else next(t for t, v in tx_line.transitions if v == 1)
                )
                reports = decoder.decode(tx_line, t_from=t_decode_from)
                self.assertEqual([r.data for r in reports], list(frames))
                for rep in reports:
                    self.assertTrue(decoder.check_frame(rep), f"bad frame report: {rep}")
                    self.assertEqual(rep.drift_pct, 0.0)
                    if rep.pitch_drift_pct is not None:
                        self.assertEqual(rep.pitch_drift_pct, 0.0)

    # ------------------------------------------------------------------
    # 8. Worked Protocol 2: Full-Duplex SPI Modes 0-3 (DR 0010 & DR 0030)
    # ------------------------------------------------------------------
    def test_worked_spi_modes_dr0010_and_dr0030(self) -> None:
        tx_byte = 0x3C
        rx_byte = 0xA6
        half_cycles = 10
        period_cycles = 2 * half_cycles
        for pin_target, pins in (
            ("dr0010", (0, 3, 1, 2)),  # CS=0, SCLK=3, MOSI=1, MISO=2
            ("dr0030", (4, 7, 5, 6)),  # W0=CS=4, W3=SCLK=7, W1=MOSI=5, W2=MISO=6
        ):
            cs_pin, sclk_pin, mosi_pin, miso_pin = pins
            for mode in spi_model.MODES:
                with self.subTest(pin_target=pin_target, mode=mode.number):
                    compiled = dsl.build_spi_controller(
                        tx_byte=tx_byte,
                        cpol=mode.cpol,
                        cpha=mode.cpha,
                        half_cycles=half_cycles,
                        pin_target=pin_target,
                    )
                    pads = spi_board(
                        None,
                        cs=cs_pin,
                        sclk=sclk_pin,
                        mosi=mosi_pin,
                        miso=miso_pin,
                    )
                    prev_cs = [1]
                    prev_sclk = [mode.idle]
                    bit_idx = [0]

                    def peripheral_step(
                        _edge: int, _t_ns: float, _m: isa.Machine, _row: isa.Row
                    ) -> int:
                        cs_lvl = pads.level(cs_pin)
                        sclk_lvl = pads.level(sclk_pin)
                        if prev_cs[0] == 1 and cs_lvl == 0:
                            bit_idx[0] = 0
                            if mode.cpha == 0:
                                pads.drive(miso_pin, (rx_byte >> 7) & 1)
                        elif cs_lvl == 0 and sclk_lvl != prev_sclk[0]:
                            # Launch edge: trailing for CPHA=0, leading for CPHA=1.
                            is_leading = sclk_lvl == mode.active
                            if mode.cpha == 1 and is_leading:
                                if bit_idx[0] < 8:
                                    pads.drive(miso_pin, (rx_byte >> (7 - bit_idx[0])) & 1)
                                    bit_idx[0] += 1
                            elif mode.cpha == 0 and not is_leading:
                                bit_idx[0] += 1
                                if bit_idx[0] < 8:
                                    pads.drive(miso_pin, (rx_byte >> (7 - bit_idx[0])) & 1)
                        prev_cs[0] = cs_lvl
                        prev_sclk[0] = sclk_lvl
                        return 0

                    m, _, uio_sigs, _ = run_iss_trace(
                        compiled,
                        pads=pads,
                        on_edge=peripheral_step,
                    )
                    assert_spi_push_pull(pads, f"{pin_target}_mode{mode.number}")
                    self.assertEqual(m.row.uo_out, rx_byte)

                    sclk_sig = uio_sigs[sclk_pin]
                    mosi_sig = uio_sigs[mosi_pin]
                    miso_sig = uio_sigs[miso_pin]
                    cs_sig = uio_sigs[cs_pin]

                    cs_falls = [t for t, v in cs_sig.transitions if v == 0]
                    cs_rises = [
                        t for t, v in cs_sig.transitions if v == 1 and cs_falls and t > cs_falls[0]
                    ]
                    self.assertTrue(cs_falls and cs_rises)
                    t_fall, t_rise = cs_falls[0], cs_rises[0]

                    rep = spi_model.check_burst(
                        sclk_sig,
                        mosi_sig,
                        miso_sig,
                        cs_sig,
                        mode=mode,
                        f_clk_hz=50_000_000.0,
                        t0=t_fall,
                        t1=t_rise,
                    )
                    self.assertTrue(rep.ok, f"SPI violations: {rep}")
                    self.assertEqual(rep.mosi_bytes, [tx_byte])
                    self.assertEqual(rep.miso_bytes, [rx_byte])

                    window = (
                        t_fall,
                        t_rise,
                        int(round(t_fall / CLK_NS)),
                        int(round(t_rise / CLK_NS)),
                    )
                    mosi_rep = grade_mosi_timing(
                        captured_from_signal(sclk_sig, "sclk", CLK_NS),
                        captured_from_signal(mosi_sig, "mosi", CLK_NS),
                        mode,
                        window,
                        min_setup_hold_cycles(period_cycles),
                    )
                    self.assertTrue(mosi_rep.ok, f"MOSI setup/hold violations: {mosi_rep}")
                    self.assertEqual(mosi_rep.mosi_bytes, [tx_byte])

    # ------------------------------------------------------------------
    # 9. Worked Protocol 3: Open-Drain I2C Write (Fast & Std, DR 0010 & DR 0030)
    # ------------------------------------------------------------------
    def test_worked_i2c_dr0010_and_dr0030(self) -> None:
        for pin_target, (scl_pin, sda_pin) in (
            ("dr0010", (2, 3)),
            ("dr0030", (6, 7)),  # DR 0030 bus-row W2=SCL=6, W3=SDA=7
        ):
            for fast_mode in (True, False):
                with self.subTest(pin_target=pin_target, fast_mode=fast_mode):
                    compiled = dsl.build_i2c_write(
                        addr7=0x50,
                        data_bytes=(0x5A,),
                        fast_mode=fast_mode,
                        pin_target=pin_target,
                    )
                    pads = i2c_board(None, scl=scl_pin, sda=sda_pin)
                    started = [False]
                    prev_scl = [1]
                    prev_sda = [1]
                    fall_count = [0]

                    def i2c_peripheral(
                        _edge: int, _t_ns: float, _m: isa.Machine, _row: isa.Row
                    ) -> int:
                        scl_lvl = pads.level(scl_pin)
                        sda_lvl = pads.level(sda_pin)
                        if scl_lvl == 1 and prev_scl[0] == 1 and prev_sda[0] == 1 and sda_lvl == 0:
                            started[0] = True
                            fall_count[0] = 0
                        elif started[0] and prev_scl[0] == 1 and scl_lvl == 0:
                            fall_count[0] += 1
                            # Every 9th SCL falling edge starts an ACK clock low phase
                            # (fall 9 = address ACK start, fall 10 = release; fall 18 = data ACK start).
                            if fall_count[0] % 9 == 0:
                                pads.pull_low(sda_pin)
                            else:
                                pads.release(sda_pin)
                        prev_scl[0] = scl_lvl
                        prev_sda[0] = sda_lvl
                        return 0

                    _, _, uio_sigs, _ = run_iss_trace(
                        compiled,
                        pads=pads,
                        on_edge=i2c_peripheral,
                    )
                    assert_i2c_open_drain(pads, f"{pin_target}_fast={fast_mode}")
                    rep = i2c_model.check_transfer(
                        uio_sigs[scl_pin],
                        uio_sigs[sda_pin],
                        fast_mode=fast_mode,
                    )
                    self.assertTrue(rep.ok, f"I2C violations: {rep}")
                    self.assertEqual(rep.address, 0x50)
                    self.assertEqual(rep.read_bit, 0)
                    self.assertEqual(rep.data_bytes, [0x5A])
                    self.assertEqual(rep.acks, [True, True])

    # ------------------------------------------------------------------
    # 10. Worked Protocol 4: Balanced-Branch DALI Manchester TX
    # ------------------------------------------------------------------
    def test_worked_dali_manchester_tx(self) -> None:
        # Data-invariance proof across four distinct 16-bit payloads on DR 0010 and DR 0030.
        totals = set()
        for pin_target, tx_pin in (("dr0010", 0), ("dr0030", 5)):
            for payload in (0x0000, 0xFFFF, 0xFE80, 0xA55A):
                compiled = dsl.build_dali_manchester_tx(
                    frame16=payload,
                    te_cycles=40,
                    pin_target=pin_target,
                )
                pads = UioPads(
                    None,
                    pulls={tx_pin: "up"},
                    tie={p: 0 for p in range(8) if p != tx_pin},
                )
                _, _, _, _ = run_iss_trace(compiled, pads=pads)
                pads.assert_no_contention()
                totals.add(compiled.static_total_cycles)
        # All 8 runs (2 pin maps x 4 payloads) execute in the EXACT same cycle count!
        self.assertEqual(len(totals), 1, f"payload-dependent total cycles: {totals}")

        # Full-rate 50 MHz DALI forward frame (TE = 20,833 cycles = 416.66 us) graded
        # directly by `verification/reference_models/dali.py`!
        target_cmd = 0xFE80
        compiled_dali = dsl.build_dali_manchester_tx(
            frame16=target_cmd,
            te_cycles=20833,
            pin_target="dr0030",
        )
        pads_dali = UioPads(
            None,
            pulls={5: "up"},
            tie={p: 0 for p in range(8) if p != 5},
        )
        _, _, uio_sigs, _ = run_iss_trace(
            compiled_dali,
            pads=pads_dali,
            max_edges=1_200_000,
        )
        tx_sig = uio_sigs[5]
        # Extract constant-level run durations (in core cycles) from first falling start edge.
        falls = [(t, v) for t, v in tx_sig.transitions if v == 0]
        self.assertTrue(falls)
        t_start = falls[0][0]
        events = [(t, v) for t, v in tx_sig.transitions if t >= t_start]
        symbols: List[int] = []
        for (t0, lvl), (t1, _) in zip(events, events[1:]):
            dur_cycles = int(round((t1 - t0) / CLK_NS))
            n_half = dali_model.forward_run(dur_cycles)
            symbols.extend([lvl] * n_half)
        # If LSB of the 16-bit frame is 1, its trailing high half-bit merges smoothly
        # into the idle-high stop condition (no edge at symbol 34); pad active window to 34.
        if len(symbols) < 34:
            symbols.extend([1] * (34 - len(symbols)))
        decoded = dali_model.decode_forward(symbols)
        self.assertEqual(decoded, target_cmd)

    # ------------------------------------------------------------------
    # 11. CLI & Committed Examples Freshness (`firmware/examples/dsl/`)
    # ------------------------------------------------------------------
    def test_cli_and_committed_examples(self) -> None:
        buf_out = io.StringIO()
        with redirect_stdout(buf_out):
            rc = dsl.main(["--list-examples"])
        self.assertEqual(rc, 0)
        for name in dsl.COMMITTED_EXAMPLES:
            self.assertIn(name, buf_out.getvalue())

        first = dsl.COMMITTED_EXAMPLES[0]
        buf_emit = io.StringIO()
        with redirect_stdout(buf_emit):
            rc = dsl.main(["--emit", first])
        self.assertEqual(rc, 0)
        self.assertIn(".cyclesec", buf_emit.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            buf_asm = io.StringIO()
            with redirect_stdout(buf_asm):
                rc = dsl.main(["--assemble", first, "--out-dir", str(tmp_dir)])
            self.assertEqual(rc, 0)
            self.assertTrue((tmp_dir / f"{first}.asm").is_file())
            self.assertTrue((tmp_dir / f"{first}.hex").is_file())
            self.assertTrue((tmp_dir / f"{first}.cycles.txt").is_file())

        buf_ver = io.StringIO()
        with redirect_stdout(buf_ver):
            rc = dsl.main(["--verify"])
        self.assertEqual(rc, 0)

        # Unknown example returns non-zero cleanly.
        buf_err = io.StringIO()
        with redirect_stderr(buf_err):
            rc_bad = dsl.main(["--emit", "no_such_example"])
        self.assertNotEqual(rc_bad, 0)

        # Verify committed example .asm and .hex files exist under firmware/examples/dsl/
        # and match byte-for-byte.
        for name in dsl.COMMITTED_EXAMPLES:
            asm_path = dsl.EXAMPLES_DIR / f"{name}.asm"
            hex_path = dsl.EXAMPLES_DIR / f"{name}.hex"
            self.assertTrue(asm_path.is_file(), f"missing committed example {asm_path}")
            self.assertTrue(hex_path.is_file(), f"missing committed example {hex_path}")
            compiled = dsl.build_example(name)
            self.assertEqual(asm_path.read_text(encoding="utf-8"), compiled.asm_text)
            assembled = asm.assemble_text(compiled.asm_text, source_name=f"{name}.asm")
            self.assertEqual(hex_path.read_text(encoding="utf-8"), asm.render_hex(assembled))


if __name__ == "__main__":
    unittest.main()
