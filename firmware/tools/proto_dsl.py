#!/usr/bin/env python3
"""Cycle-verified structured protocol DSL compiling to frozen DR 0017 assembly.

Targets the ratified 16-opcode protocol-emulator ISA (`DR 0001`), its control
space and runtime `uio` pin-direction registers (`DR 0012`), the protocol-neutral
CRC/LFSR and NRZI/bit-stuffing primitives (`DR 0015`), and the 4-engine
concurrency control indices (`DR 0027`), without modifying `rtl/`, `src/`,
`firmware/tools/asm.py`, or `verification/reference_models/isa.py`.

Core compile-time guarantees:
  1. Symbolic register bindings (`R0..R3`) with deterministic lowest-index
     allocation and compile-time conflict / use-after-free detection
     (`RegisterConflictError`).
  2. Cycle-balanced conditionals (`if_zero`, `if_not_zero`, `if_bit_set`,
     `if_bit_clear`) accounting for the 1-cycle `BZ`/`BNZ` and the fall-through
     arm's 1-cycle `JMP` join, auto-padding the shorter arm with minimal
     `NOP`/`WAIT` instructions when `pad=True` (default inside timed blocks) or
     failing with per-arm cycle counts (`BranchImbalanceError`).
  3. Exact-period `timed_slot(cycles=N, name=...)` solving residual delay
     `rem = N - body_cycles` into minimal `NOP` / `WAIT` sequences (including
     multi-`WAIT 255` decomposition for `rem > 256`), emitting `.cyclesec` /
     `.endcyclesec`, and rejecting over-budget or data-dependent blocks
     (`CycleBudgetExceededError`).
  4. Constant-trip-count `repeat(trips=K)` loops (`1..256` trips, with exact
     `setup + K * (body + 2)` cycle accounting and optional `iter_cycles`
     per-iteration pacing) composable inside `timed_slot`.
  5. Control-flow-graph DR 0012 pin-direction safety verification refusing any
     reachable `WCTL UIO_DIR` or `WCTL UIO_OD` not dominated on all paths from
     reset by an `OUT UIO_OUT` pad-latch preload (`PinSafetyError`), unless
     `PIN_UIO_MASK == 0` scratch mode is explicitly declared.

Python 3 standard library only.

CLI usage:
    python3 firmware/tools/proto_dsl.py --list-examples
    python3 firmware/tools/proto_dsl.py --emit <example> [-o FILE]
    python3 firmware/tools/proto_dsl.py --assemble <example> [--out-dir DIR]
    python3 firmware/tools/proto_dsl.py --verify
"""

from __future__ import annotations

import argparse
import re
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Set, Tuple, Union

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
EXAMPLES_DIR = REPO_ROOT / "firmware" / "examples" / "dsl"

WORD_LIMIT = 256
PHYS_REGS: Tuple[str, ...] = ("R0", "R1", "R2", "R3")
IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

READ_PORTS = frozenset({"UI_IN", "UIO_IN"})
WRITE_PORTS = frozenset({"UO_OUT", "UIO_OUT"})

# Exact DR 0001 / 0012 / 0015 / 0027 / 0037 control-register map:
#   name -> (index, writable, readable, write_cycles, read_cycles)
CTL_SPECS: Dict[str, Tuple[int, bool, bool, int, int]] = {
    "UIO_DIR": (0x00, True, True, 1, 1),
    "UIO_OD": (0x01, True, True, 1, 1),
    "PM_ADDR": (0x02, True, True, 1, 1),
    "PM_DATA_HI": (0x03, True, True, 1, 2),
    "PM_DATA_LO": (0x04, True, True, 2, 1),
    "RUN": (0x05, True, False, 2, 1),
    "PM_CRC_LO": (0x06, True, True, 1, 1),
    "PM_CRC_HI": (0x07, True, True, 1, 1),
    "BOOT_STATUS": (0x08, False, True, 1, 1),
    "HW_ID": (0x09, False, True, 1, 1),
    # DR 0015 P1 / P2
    "CRC_CFG": (0x10, True, True, 1, 1),
    "CRC_POLY": (0x11, True, True, 1, 1),
    "CRC_STATE": (0x12, True, True, 1, 1),
    "CRC_BIT": (0x13, True, False, 1, 1),
    "CRC_BYTE": (0x14, True, False, 9, 1),
    "CRC_NEXT": (0x15, False, True, 1, 1),
    "LINE_CFG": (0x16, True, True, 1, 1),
    "LINE_PUT": (0x17, True, False, 1, 1),
    "LINE_OUT": (0x18, False, True, 1, 1),
    "LINE_STUF": (0x19, False, True, 1, 1),
    # DR 0027 4-engine control space
    "ENG_CTRL": (0x1A, True, True, 1, 1),
    "PIN_UO_MASK": (0x1B, True, True, 1, 1),
    "PIN_UIO_MASK": (0x1C, True, True, 1, 1),
    "MBOX_DATA": (0x1D, True, True, 1, 1),
    "MBOX_STATUS": (0x1E, True, True, 1, 1),
    "SEC_PM_LO": (0x1F, True, True, 1, 1),
    # DR 0037 program pages, shared buffer and cycle counter
    "PM_PAGE": (0x20, True, True, 1, 1),
    "BUF_CFG": (0x21, True, True, 1, 1),
    "BUF_WLO": (0x22, True, True, 1, 1),
    "BUF_WHI": (0x23, True, True, 1, 1),
    "BUF_RLO": (0x24, True, True, 1, 1),
    "BUF_RHI": (0x25, True, True, 1, 1),
    "BUF_HI": (0x26, True, True, 1, 1),
    "BUF_LO": (0x27, True, True, 1, 1),
    "CYC_LO": (0x28, False, True, 1, 1),
    "CYC_HI": (0x29, False, True, 1, 1),
    # DR 0039 second shared buffer, pin-change capture, and watch timer
    "CAP_CFG": (0x2A, True, True, 1, 1),
    "CAP_MASK": (0x2B, True, True, 1, 1),
    "WATCH_CFG": (0x2C, True, True, 1, 1),
    "WATCH_MASK": (0x2D, True, True, 1, 1),
    "WATCH_LO": (0x2E, True, True, 1, 1),
    "WATCH_HI": (0x2F, True, True, 1, 1),
    "BUF2_CFG": (0x31, True, True, 1, 1),
    "BUF2_WLO": (0x32, True, True, 1, 1),
    "BUF2_WHI": (0x33, True, True, 1, 1),
    "BUF2_RLO": (0x34, True, True, 1, 1),
    "BUF2_RHI": (0x35, True, True, 1, 1),
    "BUF2_HI": (0x36, True, True, 1, 1),
    "BUF2_LO": (0x37, True, True, 1, 1),
    "CYC_TOP": (0x38, False, True, 1, 1),
    "MSG_COUNT": (0x39, True, True, 1, 1),
    "CAP2_CFG": (0x3A, True, True, 1, 1),
    "CAP2_MASK": (0x3B, True, True, 1, 1),
}
CTL_BY_INDEX: Dict[int, str] = {spec[0]: name for name, spec in CTL_SPECS.items()}

BASE_ONE_CYCLE_OPS = frozenset(
    {
        "NOP",
        "LDI",
        "MOV",
        "ADD",
        "SUB",
        "AND",
        "OR",
        "XOR",
        "SHF",
        "IN",
        "OUT",
        "JMP",
        "BZ",
        "BNZ",
        "HALT",
    }
)


# ---------------------------------------------------------------------------
# Compile-time Exception Hierarchy
# ---------------------------------------------------------------------------
class ProtoDSLError(Exception):
    """Base class for all compile-time protocol DSL errors."""


class RegisterConflictError(ProtoDSLError):
    """Raised on >4 live symbolic registers, register pin collisions, or use-after-free."""


class BranchImbalanceError(ProtoDSLError):
    """Raised when conditional branch arms have unequal cycle latency and `pad=False`."""

    def __init__(self, message: str, *, then_cycles: int, else_cycles: int):
        super().__init__(message)
        self.then_cycles = then_cycles
        self.else_cycles = else_cycles


class CycleBudgetExceededError(ProtoDSLError):
    """Raised when a timed block exceeds its cycle budget or contains non-static control flow."""

    def __init__(
        self,
        message: str,
        *,
        slot_name: str,
        budget_cycles: int,
        actual_cycles: int,
        breakdown: Tuple[Tuple[str, int], ...] = (),
    ):
        super().__init__(message)
        self.slot_name = slot_name
        self.budget_cycles = budget_cycles
        self.actual_cycles = actual_cycles
        self.breakdown = breakdown


class PinSafetyError(ProtoDSLError):
    """Raised when `WCTL UIO_DIR` or `WCTL UIO_OD` can execute before `OUT UIO_OUT`."""


class ISAConstraintError(ProtoDSLError):
    """Raised when an operand, trip count, program size, or flag query violates DR 0001/0017."""


# ---------------------------------------------------------------------------
# Latency Table Helper
# ---------------------------------------------------------------------------
def _resolve_ctl(
    ctl: Union[str, int], *, write: bool, allow_reserved: bool = False
) -> Tuple[int, str, int]:
    """Return `(index, canonical_text, cycles)` for a `WCTL` or `RCTL` operand."""
    op_name = "WCTL" if write else "RCTL"
    if isinstance(ctl, int) and not isinstance(ctl, bool):
        if not 0 <= ctl <= 255:
            raise ISAConstraintError(f"{op_name} control index {ctl} out of imm8 range 0..255")
        idx = ctl
        reg_name = CTL_BY_INDEX.get(idx)
    elif isinstance(ctl, str):
        key = ctl.strip().upper()
        if key in CTL_SPECS:
            idx = CTL_SPECS[key][0]
            reg_name = key
        else:
            raise ISAConstraintError(
                f"unknown DR 0012/0015/0027/0037 control register {ctl!r}"
            )
    else:
        raise ISAConstraintError(f"invalid {op_name} control operand {ctl!r}")

    if reg_name is None:
        if not allow_reserved:
            raise ISAConstraintError(
                f"{op_name} index {idx:#04x} is unassigned/reserved in DR 0012"
            )
        return idx, f"{idx:#04x}", 1

    _, writable, readable, wcyc, rcyc = CTL_SPECS[reg_name]
    if write and not writable:
        if not allow_reserved:
            raise ISAConstraintError(
                f"WCTL to read-only control register {reg_name} is reserved"
            )
        return idx, reg_name, 1
    if not write and not readable:
        if not allow_reserved:
            raise ISAConstraintError(
                f"RCTL from write-only control register {reg_name} is reserved"
            )
        return idx, reg_name, 1
    return idx, reg_name, (wcyc if write else rcyc)


def instruction_cycles(
    mnemonic: str,
    *,
    imm: int = 0,
    ctl: Optional[Union[str, int]] = None,
    allow_reserved: bool = False,
) -> int:
    """Exact cycle latency of one frozen DR 0017 instruction."""
    mn = mnemonic.strip().upper()
    if mn in BASE_ONE_CYCLE_OPS:
        return 1
    if mn == "WAIT":
        if isinstance(imm, bool) or not isinstance(imm, int) or not 0 <= imm <= 255:
            raise ISAConstraintError(f"WAIT immediate {imm!r} out of range 0..255")
        return imm + 1
    if mn == "WCTL":
        if ctl is None:
            raise ISAConstraintError("WCTL requires a control register operand")
        return _resolve_ctl(ctl, write=True, allow_reserved=allow_reserved)[2]
    if mn == "RCTL":
        if ctl is None:
            raise ISAConstraintError("RCTL requires a control register operand")
        return _resolve_ctl(ctl, write=False, allow_reserved=allow_reserved)[2]
    raise ISAConstraintError(f"unknown DR 0017 mnemonic {mnemonic!r}")


# ---------------------------------------------------------------------------
# Public Dataclasses & Symbolic Register Handle
# ---------------------------------------------------------------------------
@dataclass
class Reg:
    """Live symbolic binding to one physical GPR (`R0..R3`)."""

    name: str
    phys: str
    index: int
    _owner: "ProgramBuilder" = field(repr=False)
    alive: bool = True

    def __str__(self) -> str:
        return self.phys


@dataclass(frozen=True)
class BranchMetrics:
    """Cycle accounting report for a compiled conditional construct."""

    total_cycles: Optional[int]
    then_body_cycles: Optional[int]
    else_body_cycles: Optional[int]
    then_pad_cycles: int
    else_pad_cycles: int


@dataclass(frozen=True)
class SlotPrediction:
    """Static cycle prediction for one emitted `timed_slot`."""

    name: str
    start_addr: int
    end_addr: int
    predicted_cycles: int


@dataclass(frozen=True)
class CompiledProgram:
    """Compiled assembly output and static cycle-verification metadata."""

    name: str
    asm_text: str
    total_words: int
    static_total_cycles: Optional[int]
    slot_predictions: Tuple[SlotPrediction, ...]


# ---------------------------------------------------------------------------
# Structured IR Nodes
# ---------------------------------------------------------------------------
@dataclass
class _CommentItem:
    text: str


@dataclass
class _LabelItem:
    name: str


@dataclass
class _InstrItem:
    mnemonic: str
    operands: Tuple[str, ...]
    cycles: int
    comment: str = ""
    is_raw_branch: bool = False
    ctl_name: Optional[str] = None
    imm_value: Optional[int] = None


@dataclass
class _IfItem:
    skip_mnemonic: str  # "BNZ" for if_zero; "BZ" for if_not_zero
    label_else: str
    label_end: str
    emit_join_jmp: bool
    then_items: List["_IRItem"]
    else_items: List["_IRItem"]
    exact_cycles: Optional[int]
    summary_comment: str


@dataclass
class _RepeatItem:
    trips: int
    label_loop: str
    counter_phys: str
    one_phys: str
    setup_items: List["_IRItem"]
    body_items: List["_IRItem"]
    pad_items: List["_IRItem"]
    exact_cycles: int
    summary_comment: str


@dataclass
class _TimedSlotItem:
    name: str
    emit_cyclesec: bool
    body_items: List["_IRItem"]
    pad_items: List["_IRItem"]
    target_cycles: int


_IRItem = Union[
    _CommentItem,
    _LabelItem,
    _InstrItem,
    _IfItem,
    _RepeatItem,
    _TimedSlotItem,
]


@dataclass
class _BlockFrame:
    kind: str  # "root", "timed_slot", "repeat", "if_arm"
    timed: bool
    items: List[_IRItem] = field(default_factory=list)


@dataclass
class _FlatInstr:
    addr: int
    mnemonic: str
    operands: Tuple[str, ...]
    cycles: int
    ctl_name: Optional[str] = None
    imm_value: Optional[int] = None


def _decompose_delay_items(cycles: int, comment: str = "") -> List[_InstrItem]:
    """Decompose `cycles >= 0` into the minimal number of `WAIT`/`NOP` instructions."""
    if cycles < 0:
        raise ISAConstraintError(f"cannot decompose negative delay ({cycles} cycles)")
    if cycles == 0:
        return []
    items: List[_InstrItem] = []
    full_waits, rem = divmod(cycles, 256)
    for idx in range(full_waits):
        note = comment if (idx == 0 and rem == 0 and full_waits == 1) else (
            f"256 cycles ({idx + 1}/{full_waits} of {cycles}-cycle delay)"
            + (f" — {comment}" if idx == 0 and comment else "")
        )
        items.append(_InstrItem("WAIT", ("255",), 256, comment=note, imm_value=255))
    if rem == 1:
        note = comment or (
            f"1 cycle (completes {cycles}-cycle delay)" if full_waits else "1-cycle pad"
        )
        items.append(_InstrItem("NOP", (), 1, comment=note))
    elif rem >= 2:
        imm = rem - 1
        note = (
            f"{rem} cycles"
            + (f" (completes {cycles}-cycle delay)" if full_waits else "")
            + (f" — {comment}" if comment else "")
        )
        items.append(_InstrItem("WAIT", (str(imm),), rem, comment=note, imm_value=imm))
    return items


def _items_exact_cycles(items: Sequence[_IRItem]) -> Tuple[Optional[int], List[Tuple[str, int]]]:
    """Return `(exact_cycles_or_None, per_item_breakdown)`."""
    total = 0
    breakdown: List[Tuple[str, int]] = []
    for it in items:
        if isinstance(it, _CommentItem):
            continue
        if isinstance(it, _LabelItem):
            return None, breakdown
        if isinstance(it, _InstrItem):
            if it.is_raw_branch:
                return None, breakdown
            total += it.cycles
            op_str = f"{it.mnemonic} {', '.join(it.operands)}".strip()
            breakdown.append((op_str, it.cycles))
        elif isinstance(it, _IfItem):
            if it.exact_cycles is None:
                return None, breakdown
            total += it.exact_cycles
            breakdown.append((it.summary_comment, it.exact_cycles))
        elif isinstance(it, _RepeatItem):
            total += it.exact_cycles
            breakdown.append((it.summary_comment, it.exact_cycles))
        elif isinstance(it, _TimedSlotItem):
            total += it.target_cycles
            breakdown.append((f"timed_slot({it.name})", it.target_cycles))
    return total, breakdown


# ---------------------------------------------------------------------------
# Context-Manager Helper for `with prog.if_zero(...) as br:`
# ---------------------------------------------------------------------------
class _ConditionalBuilder:
    """Context-manager interface supporting `with br.then_(): ... with br.else_(): ...`."""

    def __init__(
        self,
        prog: "ProgramBuilder",
        *,
        skip_mnemonic: str,
        pad: Optional[bool],
        allow_unbalanced: bool,
        name: Optional[str],
        prefix_items: Optional[List[_IRItem]] = None,
    ):
        self._prog = prog
        self._skip_mnemonic = skip_mnemonic
        self._pad = pad
        self._allow_unbalanced = allow_unbalanced
        self._name = name
        self._prefix_items = list(prefix_items or [])
        self._then_items: Optional[List[_IRItem]] = None
        self._else_items: Optional[List[_IRItem]] = None
        self._in_timed = prog._in_timed_context()
        self.metrics: Optional[BranchMetrics] = None

    def __enter__(self) -> "_ConditionalBuilder":
        return self

    @contextmanager
    def then_(self) -> Iterator[None]:
        if self._then_items is not None:
            raise ProtoDSLError("duplicate then_() block in conditional")
        frame = _BlockFrame(kind="if_arm", timed=self._in_timed)
        self._prog._frames.append(frame)
        try:
            yield
        finally:
            self._prog._frames.pop()
        self._then_items = frame.items

    @contextmanager
    def else_(self) -> Iterator[None]:
        if self._then_items is None:
            raise ProtoDSLError("else_() must follow then_() in conditional")
        if self._else_items is not None:
            raise ProtoDSLError("duplicate else_() block in conditional")
        frame = _BlockFrame(kind="if_arm", timed=self._in_timed)
        self._prog._frames.append(frame)
        try:
            yield
        finally:
            self._prog._frames.pop()
        self._else_items = frame.items

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if exc_type is not None:
            return
        if self._then_items is None:
            raise ProtoDSLError("conditional block missing required then_() arm")
        self.metrics = self._prog._finalize_conditional(
            skip_mnemonic=self._skip_mnemonic,
            then_items=self._then_items,
            else_items=self._else_items,
            has_explicit_else=self._else_items is not None,
            pad=self._pad,
            allow_unbalanced=self._allow_unbalanced,
            name=self._name,
            prefix_items=self._prefix_items,
        )


# ---------------------------------------------------------------------------
# Main Structured Protocol DSL Compiler (`ProgramBuilder`)
# ---------------------------------------------------------------------------
class ProgramBuilder:
    """Structured DSL builder & static cycle-budget compiler for the frozen DR 0017 ISA."""

    def __init__(
        self,
        name: str = "program",
        *,
        header_lines: Sequence[str] = (),
        scratch_uio_mask_zero: bool = False,
        allow_reserved: bool = False,
    ):
        if not IDENT_RE.match(name):
            raise ISAConstraintError(f"program name {name!r} must be a valid identifier")
        self.name = name
        self.header_lines = tuple(header_lines)
        self.scratch_uio_mask_zero = scratch_uio_mask_zero
        self.allow_reserved = allow_reserved

        self._live_by_index: Dict[int, Reg] = {}
        self._live_by_name: Dict[str, Reg] = {}
        self._frames: List[_BlockFrame] = [_BlockFrame(kind="root", timed=False)]
        self._uid = 0
        self._used_labels: Set[str] = set()
        self._used_cyclesecs: Set[str] = set()

    # -- internal helpers ----------------------------------------------------
    def _cur(self) -> _BlockFrame:
        return self._frames[-1]

    def _in_timed_context(self) -> bool:
        return any(f.timed for f in self._frames)

    def _has_open_cyclesec(self) -> bool:
        return any(f.kind == "timed_slot" for f in self._frames)

    def _fresh_label(self, prefix: str) -> str:
        while True:
            cand = f"_{prefix}_{self._uid}"
            self._uid += 1
            if cand not in self._used_labels:
                self._used_labels.add(cand)
                return cand

    def _fresh_cyclesec(self, requested: Optional[str]) -> str:
        base = requested if requested is not None else f"{self.name}_slot"
        if not IDENT_RE.match(base):
            raise ISAConstraintError(f".cyclesec name {base!r} must be a valid identifier")
        if base not in self._used_cyclesecs:
            self._used_cyclesecs.add(base)
            return base
        idx = 2
        while f"{base}_{idx}" in self._used_cyclesecs:
            idx += 1
        unique = f"{base}_{idx}"
        self._used_cyclesecs.add(unique)
        return unique

    @staticmethod
    def _validate_imm8(val: int, what: str = "immediate") -> int:
        if isinstance(val, bool) or not isinstance(val, int) or not 0 <= val <= 255:
            raise ISAConstraintError(f"{what} {val!r} out of imm8 range 0..255")
        return val

    def _resolve_reg(self, r: Union[Reg, str]) -> str:
        if isinstance(r, Reg):
            if r._owner is not self:
                raise RegisterConflictError(
                    f"symbolic register {r.name!r} belongs to a different ProgramBuilder"
                )
            if not r.alive or self._live_by_index.get(r.index) is not r:
                raise RegisterConflictError(
                    f"use-after-free of symbolic register {r.name!r} (was {r.phys})"
                )
            return r.phys
        if isinstance(r, str):
            phys = r.strip().upper()
            if phys not in PHYS_REGS:
                raise ISAConstraintError(
                    f"bad register {r!r} (frozen DR 0001 ISA has only R0..R3)"
                )
            idx = int(phys[1])
            owner = self._live_by_index.get(idx)
            if owner is not None:
                raise RegisterConflictError(
                    f"raw register {phys} conflicts with live symbolic register "
                    f"{owner.name!r} ({phys}); pass the Reg handle instead"
                )
            return phys
        raise ISAConstraintError(f"invalid register operand {r!r}")

    # -- 1. Symbolic Register Allocator --------------------------------------
    def alloc(
        self,
        name: str,
        *,
        reg: Optional[str] = None,
        init: Optional[int] = None,
        comment: str = "",
    ) -> Reg:
        """Bind `name` to a free physical register in `R0..R3` (lowest free index
        by default, or `reg` when pinned). Optionally emits `LDI reg, init`."""
        if not IDENT_RE.match(name):
            raise ISAConstraintError(f"register name {name!r} must be a valid identifier")
        if name in self._live_by_name:
            existing = self._live_by_name[name]
            raise RegisterConflictError(
                f"symbolic register name {name!r} is already live on {existing.phys}"
            )
        if reg is not None:
            phys = reg.strip().upper()
            if phys not in PHYS_REGS:
                raise ISAConstraintError(f"bad physical register {reg!r} (expected R0..R3)")
            idx = int(phys[1])
            if idx in self._live_by_index:
                holder = self._live_by_index[idx]
                raise RegisterConflictError(
                    f"cannot pin {name!r} to {phys}: {phys} is already bound to live "
                    f"symbolic register {holder.name!r}"
                )
        else:
            free_indices = [i for i in range(4) if i not in self._live_by_index]
            if not free_indices:
                live_desc = ", ".join(
                    f"R{i}={self._live_by_index[i].name}" for i in range(4)
                )
                raise RegisterConflictError(
                    f"cannot allocate symbolic register {name!r}: all 4 DR 0001 GPRs "
                    f"are live ({live_desc})"
                )
            idx = free_indices[0]
            phys = f"R{idx}"

        handle = Reg(name=name, phys=phys, index=idx, _owner=self, alive=True)
        self._live_by_index[idx] = handle
        self._live_by_name[name] = handle
        if init is not None:
            note = comment or f"{name} ({phys}) := {init:#04x}"
            self.ldi(handle, init, comment=note)
        elif comment:
            self.comment(f"[reg] {phys} := {name} ({comment})")
        return handle

    def free(self, r: Reg) -> None:
        """Release symbolic register `r` back to the `R0..R3` pool."""
        if not isinstance(r, Reg) or r._owner is not self:
            raise RegisterConflictError(f"cannot free foreign register {r!r}")
        if not r.alive or self._live_by_index.get(r.index) is not r:
            raise RegisterConflictError(
                f"symbolic register {r.name!r} ({r.phys}) was already freed"
            )
        r.alive = False
        del self._live_by_index[r.index]
        del self._live_by_name[r.name]

    @contextmanager
    def reg(
        self,
        name: str,
        *,
        reg: Optional[str] = None,
        init: Optional[int] = None,
        comment: str = "",
    ) -> Iterator[Reg]:
        """Scoped symbolic register binding (`with prog.reg('mask', init=1) as r:`)."""
        handle = self.alloc(name, reg=reg, init=init, comment=comment)
        try:
            yield handle
        finally:
            if handle.alive:
                self.free(handle)

    # -- Base DR 0001 / DR 0012 / DR 0015 / DR 0027 Instructions -------------
    def comment(self, text: str) -> None:
        for line in text.splitlines() or [""]:
            self._cur().items.append(_CommentItem(line))

    def nop(self, comment: str = "") -> None:
        self._cur().items.append(_InstrItem("NOP", (), 1, comment=comment))

    def ldi(self, rd: Union[Reg, str], imm8: int, comment: str = "") -> None:
        p_rd = self._resolve_reg(rd)
        val = self._validate_imm8(imm8, "LDI immediate")
        self._cur().items.append(
            _InstrItem("LDI", (p_rd, f"0x{val:02X}"), 1, comment=comment, imm_value=val)
        )

    def mov(self, rd: Union[Reg, str], rs: Union[Reg, str], comment: str = "") -> None:
        p_rd, p_rs = self._resolve_reg(rd), self._resolve_reg(rs)
        self._cur().items.append(_InstrItem("MOV", (p_rd, p_rs), 1, comment=comment))

    def add(self, rd: Union[Reg, str], rs: Union[Reg, str], comment: str = "") -> None:
        p_rd, p_rs = self._resolve_reg(rd), self._resolve_reg(rs)
        self._cur().items.append(_InstrItem("ADD", (p_rd, p_rs), 1, comment=comment))

    def sub(self, rd: Union[Reg, str], rs: Union[Reg, str], comment: str = "") -> None:
        p_rd, p_rs = self._resolve_reg(rd), self._resolve_reg(rs)
        self._cur().items.append(_InstrItem("SUB", (p_rd, p_rs), 1, comment=comment))

    def and_(self, rd: Union[Reg, str], rs: Union[Reg, str], comment: str = "") -> None:
        p_rd, p_rs = self._resolve_reg(rd), self._resolve_reg(rs)
        self._cur().items.append(_InstrItem("AND", (p_rd, p_rs), 1, comment=comment))

    def or_(self, rd: Union[Reg, str], rs: Union[Reg, str], comment: str = "") -> None:
        p_rd, p_rs = self._resolve_reg(rd), self._resolve_reg(rs)
        self._cur().items.append(_InstrItem("OR", (p_rd, p_rs), 1, comment=comment))

    def xor(self, rd: Union[Reg, str], rs: Union[Reg, str], comment: str = "") -> None:
        p_rd, p_rs = self._resolve_reg(rd), self._resolve_reg(rs)
        self._cur().items.append(_InstrItem("XOR", (p_rd, p_rs), 1, comment=comment))

    def shf(self, rd: Union[Reg, str], direction: str, comment: str = "") -> None:
        p_rd = self._resolve_reg(rd)
        d = direction.strip().upper()
        if d not in ("LEFT", "RIGHT"):
            raise ISAConstraintError(f"bad SHF direction {direction!r} (expected LEFT or RIGHT)")
        self._cur().items.append(_InstrItem("SHF", (p_rd, d), 1, comment=comment))

    def shl(self, rd: Union[Reg, str], comment: str = "") -> None:
        self.shf(rd, "LEFT", comment=comment)

    def shr(self, rd: Union[Reg, str], comment: str = "") -> None:
        self.shf(rd, "RIGHT", comment=comment)

    def in_(self, rd: Union[Reg, str], port: str, comment: str = "") -> None:
        p_rd = self._resolve_reg(rd)
        p = port.strip().upper()
        if p not in READ_PORTS:
            raise ISAConstraintError(
                f"IN requires readable port UI_IN or UIO_IN, got {port!r}"
            )
        self._cur().items.append(_InstrItem("IN", (p_rd, p), 1, comment=comment))

    def out(self, port: str, rs: Union[Reg, str], comment: str = "") -> None:
        p = port.strip().upper()
        if p not in WRITE_PORTS:
            raise ISAConstraintError(
                f"OUT requires writable port UO_OUT or UIO_OUT, got {port!r}"
            )
        p_rs = self._resolve_reg(rs)
        self._cur().items.append(_InstrItem("OUT", (p, p_rs), 1, comment=comment))

    def wctl(
        self, ctl: Union[str, int], rs: Union[Reg, str], comment: str = ""
    ) -> None:
        _, ctl_text, cyc = _resolve_ctl(
            ctl, write=True, allow_reserved=self.allow_reserved
        )
        p_rs = self._resolve_reg(rs)
        self._cur().items.append(
            _InstrItem(
                "WCTL",
                (ctl_text, p_rs),
                cyc,
                comment=comment,
                ctl_name=ctl_text,
            )
        )

    def rctl(
        self, rd: Union[Reg, str], ctl: Union[str, int], comment: str = ""
    ) -> None:
        p_rd = self._resolve_reg(rd)
        _, ctl_text, cyc = _resolve_ctl(
            ctl, write=False, allow_reserved=self.allow_reserved
        )
        self._cur().items.append(
            _InstrItem(
                "RCTL",
                (p_rd, ctl_text),
                cyc,
                comment=comment,
                ctl_name=ctl_text,
            )
        )

    def wait(self, imm8: int, comment: str = "") -> None:
        val = self._validate_imm8(imm8, "WAIT immediate")
        self._cur().items.append(
            _InstrItem("WAIT", (str(val),), val + 1, comment=comment, imm_value=val)
        )

    def delay_cycles(self, cycles: int, comment: str = "") -> None:
        """Emit minimal `WAIT`/`NOP` instructions stalling for exactly `cycles` cycles."""
        if isinstance(cycles, bool) or not isinstance(cycles, int) or cycles < 0:
            raise ISAConstraintError(f"delay_cycles requires integer >= 0, got {cycles!r}")
        self._cur().items.extend(_decompose_delay_items(cycles, comment=comment))

    def label(self, name: str) -> None:
        if not IDENT_RE.match(name):
            raise ISAConstraintError(f"invalid label {name!r}")
        if name in self._used_labels:
            raise ISAConstraintError(f"duplicate label {name!r}")
        if self._in_timed_context():
            raise CycleBudgetExceededError(
                f"unstructured label {name!r} is forbidden inside a timed block; "
                "use if_zero/if_not_zero/if_bit_set or repeat()",
                slot_name=self._active_timed_name(),
                budget_cycles=0,
                actual_cycles=0,
            )
        self._used_labels.add(name)
        self._cur().items.append(_LabelItem(name))

    def _emit_raw_branch(
        self, mnemonic: str, target: Union[str, int], comment: str = ""
    ) -> None:
        if self._in_timed_context():
            raise CycleBudgetExceededError(
                f"unstructured {mnemonic} is forbidden inside a timed block; "
                "use cycle-balanced conditionals or repeat()",
                slot_name=self._active_timed_name(),
                budget_cycles=0,
                actual_cycles=0,
            )
        if isinstance(target, int) and not isinstance(target, bool):
            val = self._validate_imm8(target, f"{mnemonic} target")
            tok = f"0x{val:02X}"
        elif isinstance(target, str) and IDENT_RE.match(target):
            tok = target
        else:
            raise ISAConstraintError(f"invalid {mnemonic} target {target!r}")
        self._cur().items.append(
            _InstrItem(mnemonic, (tok,), 1, comment=comment, is_raw_branch=True)
        )

    def jmp(self, target: Union[str, int], comment: str = "") -> None:
        self._emit_raw_branch("JMP", target, comment=comment)

    def bz(self, target: Union[str, int], comment: str = "") -> None:
        self._emit_raw_branch("BZ", target, comment=comment)

    def bnz(self, target: Union[str, int], comment: str = "") -> None:
        self._emit_raw_branch("BNZ", target, comment=comment)

    def halt(self, comment: str = "") -> None:
        self._cur().items.append(_InstrItem("HALT", (), 1, comment=comment))

    def _active_timed_name(self) -> str:
        for f in reversed(self._frames):
            if f.timed:
                return f.kind
        return "<timed>"

    # -- 2. Cycle-Balanced Conditional Blocks --------------------------------
    def _finalize_conditional(
        self,
        *,
        skip_mnemonic: str,
        then_items: List[_IRItem],
        else_items: Optional[List[_IRItem]],
        has_explicit_else: bool,
        pad: Optional[bool],
        allow_unbalanced: bool,
        name: Optional[str],
        prefix_items: List[_IRItem],
    ) -> BranchMetrics:
        in_timed = self._in_timed_context()
        effective_pad = (in_timed if pad is None else bool(pad))
        if in_timed and allow_unbalanced:
            raise BranchImbalanceError(
                "allow_unbalanced=True is forbidden inside a timed_slot / timed repeat",
                then_cycles=0,
                else_cycles=0,
            )

        prefix_cycles, _ = _items_exact_cycles(prefix_items)
        assert prefix_cycles is not None

        then_body, _ = _items_exact_cycles(then_items)
        else_list = list(else_items) if else_items is not None else []
        else_body, _ = _items_exact_cycles(else_list)

        if (then_body is None or else_body is None) and (effective_pad or not allow_unbalanced or in_timed):
            raise CycleBudgetExceededError(
                "conditional arm contains unstructured/non-static control flow",
                slot_name=name or "conditional",
                budget_cycles=0,
                actual_cycles=0,
            )

        tag = name or ("if_zero" if skip_mnemonic == "BNZ" else "if_not_zero")
        lbl_else = self._fresh_label(f"{tag}_else")
        lbl_end = self._fresh_label(f"{tag}_end")

        # Determine whether a join JMP and else target exist.
        need_else_block = has_explicit_else or (effective_pad and (then_body or 0) > 0)
        then_pad_cycles = 0
        else_pad_cycles = 0

        if not need_else_block:
            # No else arm and no padding requested:
            #   then path = 1 (branch untaken) + then_body
            #   else path = 1 (branch taken straight to end)
            raw_then = (1 + then_body) if then_body is not None else None
            raw_else = 1
            if raw_then != raw_else and not allow_unbalanced:
                assert raw_then is not None
                raise BranchImbalanceError(
                    f"unbalanced {tag}: then-path takes {prefix_cycles + raw_then} cycle(s) "
                    f"(branch 1 + body {then_body}) vs. else-path {prefix_cycles + raw_else} "
                    f"cycle(s) (branch 1 + body 0); pass pad=True to auto-balance",
                    then_cycles=prefix_cycles + raw_then,
                    else_cycles=prefix_cycles + raw_else,
                )
            exact = (prefix_cycles + raw_then) if (raw_then == raw_else and raw_then is not None) else None
            self._cur().items.extend(prefix_items)
            self._cur().items.append(
                _IfItem(
                    skip_mnemonic=skip_mnemonic,
                    label_else=lbl_end,
                    label_end=lbl_end,
                    emit_join_jmp=False,
                    then_items=list(then_items),
                    else_items=[],
                    exact_cycles=(raw_then if raw_then == raw_else else None),
                    summary_comment=f"{tag}",
                )
            )
            return BranchMetrics(
                total_cycles=exact,
                then_body_cycles=then_body,
                else_body_cycles=0,
                then_pad_cycles=0,
                else_pad_cycles=0,
            )

        # With an else block + join JMP:
        #   then-path = 1 (branch untaken) + then_body + then_pad + 1 (JMP lbl_end) = then_body + 2 + then_pad
        #   else-path = 1 (branch taken)   + else_body + else_pad                   = else_body + 1 + else_pad
        if then_body is not None and else_body is not None:
            raw_then = then_body + 2
            raw_else = else_body + 1
            if effective_pad:
                target_arm = max(raw_then, raw_else)
                then_pad_cycles = target_arm - raw_then
                else_pad_cycles = target_arm - raw_else
                branch_exact: Optional[int] = target_arm
            else:
                if raw_then != raw_else:
                    if not allow_unbalanced:
                        raise BranchImbalanceError(
                            f"unbalanced {tag}: then-path takes {prefix_cycles + raw_then} cycle(s) "
                            f"(branch 1 + body {then_body} + JMP join 1) vs. else-path "
                            f"{prefix_cycles + raw_else} cycle(s) (branch 1 + body {else_body}); "
                            "pass pad=True to auto-balance",
                            then_cycles=prefix_cycles + raw_then,
                            else_cycles=prefix_cycles + raw_else,
                        )
                    branch_exact = None
                else:
                    branch_exact = raw_then
        else:
            branch_exact = None

        final_then = list(then_items) + _decompose_delay_items(
            then_pad_cycles, comment=f"auto-pad then-arm (+{then_pad_cycles} cyc)" if then_pad_cycles else ""
        )
        final_else = else_list + _decompose_delay_items(
            else_pad_cycles, comment=f"auto-pad else-arm (+{else_pad_cycles} cyc)" if else_pad_cycles else ""
        )

        self._cur().items.extend(prefix_items)
        self._cur().items.append(
            _IfItem(
                skip_mnemonic=skip_mnemonic,
                label_else=lbl_else,
                label_end=lbl_end,
                emit_join_jmp=True,
                then_items=final_then,
                else_items=final_else,
                exact_cycles=branch_exact,
                summary_comment=(
                    f"{tag} (balanced {branch_exact} cyc)"
                    if branch_exact is not None
                    else f"{tag} (unbalanced)"
                ),
            )
        )
        total_exact = (prefix_cycles + branch_exact) if branch_exact is not None else None
        return BranchMetrics(
            total_cycles=total_exact,
            then_body_cycles=then_body,
            else_body_cycles=else_body,
            then_pad_cycles=then_pad_cycles,
            else_pad_cycles=else_pad_cycles,
        )

    def _run_or_build_conditional(
        self,
        *,
        skip_mnemonic: str,
        then_: Optional[Callable[[], None]],
        else_: Optional[Callable[[], None]],
        pad: Optional[bool],
        allow_unbalanced: bool,
        name: Optional[str],
        prefix_items: Optional[List[_IRItem]] = None,
    ) -> Union[BranchMetrics, _ConditionalBuilder]:
        if then_ is None:
            if else_ is not None:
                raise ProtoDSLError("cannot pass else_ callback without then_ callback")
            return _ConditionalBuilder(
                self,
                skip_mnemonic=skip_mnemonic,
                pad=pad,
                allow_unbalanced=allow_unbalanced,
                name=name,
                prefix_items=prefix_items,
            )

        in_timed = self._in_timed_context()
        then_frame = _BlockFrame(kind="if_arm", timed=in_timed)
        self._frames.append(then_frame)
        try:
            then_()
        finally:
            self._frames.pop()

        else_items: Optional[List[_IRItem]] = None
        if else_ is not None:
            else_frame = _BlockFrame(kind="if_arm", timed=in_timed)
            self._frames.append(else_frame)
            try:
                else_()
            finally:
                self._frames.pop()
            else_items = else_frame.items

        return self._finalize_conditional(
            skip_mnemonic=skip_mnemonic,
            then_items=then_frame.items,
            else_items=else_items,
            has_explicit_else=else_ is not None,
            pad=pad,
            allow_unbalanced=allow_unbalanced,
            name=name,
            prefix_items=list(prefix_items or []),
        )

    def if_zero(
        self,
        then_: Optional[Callable[[], None]] = None,
        else_: Optional[Callable[[], None]] = None,
        *,
        pad: Optional[bool] = None,
        allow_unbalanced: bool = False,
        name: Optional[str] = None,
    ) -> Union[BranchMetrics, _ConditionalBuilder]:
        """Execute `then_` when `Z == 1` and `else_` when `Z == 0`."""
        return self._run_or_build_conditional(
            skip_mnemonic="BNZ",
            then_=then_,
            else_=else_,
            pad=pad,
            allow_unbalanced=allow_unbalanced,
            name=name,
        )

    def if_not_zero(
        self,
        then_: Optional[Callable[[], None]] = None,
        else_: Optional[Callable[[], None]] = None,
        *,
        pad: Optional[bool] = None,
        allow_unbalanced: bool = False,
        name: Optional[str] = None,
    ) -> Union[BranchMetrics, _ConditionalBuilder]:
        """Execute `then_` when `Z == 0` and `else_` when `Z == 1`."""
        return self._run_or_build_conditional(
            skip_mnemonic="BZ",
            then_=then_,
            else_=else_,
            pad=pad,
            allow_unbalanced=allow_unbalanced,
            name=name,
        )

    def _build_bit_test_prefix(
        self,
        reg: Union[Reg, str],
        mask: Union[int, Reg, str],
        scratch: Optional[Union[Reg, str]],
    ) -> List[_IRItem]:
        p_reg = self._resolve_reg(reg)
        temp_handle: Optional[Reg] = None
        if scratch is None:
            temp_handle = self.alloc("_bit_tmp")
            p_scr = temp_handle.phys
        else:
            p_scr = self._resolve_reg(scratch)
            if p_scr == p_reg:
                raise RegisterConflictError(
                    f"bit-test scratch register ({p_scr}) must differ from tested register ({p_reg})"
                )
        try:
            if isinstance(mask, int) and not isinstance(mask, bool):
                m_val = self._validate_imm8(mask, "bit-test mask")
                return [
                    _InstrItem(
                        "LDI",
                        (p_scr, f"0x{m_val:02X}"),
                        1,
                        comment=f"bit-test mask 0x{m_val:02X}",
                        imm_value=m_val,
                    ),
                    _InstrItem(
                        "AND",
                        (p_scr, p_reg),
                        1,
                        comment=f"test ({p_reg} & 0x{m_val:02X})",
                    ),
                ]
            p_mask = self._resolve_reg(mask)
            return [
                _InstrItem("MOV", (p_scr, p_reg), 1, comment="copy tested register"),
                _InstrItem("AND", (p_scr, p_mask), 1, comment=f"test ({p_reg} & {p_mask})"),
            ]
        finally:
            if temp_handle is not None and temp_handle.alive:
                self.free(temp_handle)

    def if_bit_set(
        self,
        reg: Union[Reg, str],
        mask: Union[int, Reg, str],
        then_: Optional[Callable[[], None]] = None,
        else_: Optional[Callable[[], None]] = None,
        *,
        scratch: Optional[Union[Reg, str]] = None,
        pad: Optional[bool] = None,
        allow_unbalanced: bool = False,
        name: Optional[str] = None,
    ) -> Union[BranchMetrics, _ConditionalBuilder]:
        """Non-destructively test `(reg & mask) != 0` (2 cycles) + balanced branch."""
        prefix = self._build_bit_test_prefix(reg, mask, scratch)
        return self._run_or_build_conditional(
            skip_mnemonic="BZ",
            then_=then_,
            else_=else_,
            pad=pad,
            allow_unbalanced=allow_unbalanced,
            name=name or "if_bit_set",
            prefix_items=prefix,
        )

    def if_bit_clear(
        self,
        reg: Union[Reg, str],
        mask: Union[int, Reg, str],
        then_: Optional[Callable[[], None]] = None,
        else_: Optional[Callable[[], None]] = None,
        *,
        scratch: Optional[Union[Reg, str]] = None,
        pad: Optional[bool] = None,
        allow_unbalanced: bool = False,
        name: Optional[str] = None,
    ) -> Union[BranchMetrics, _ConditionalBuilder]:
        """Non-destructively test `(reg & mask) == 0` (2 cycles) + balanced branch."""
        prefix = self._build_bit_test_prefix(reg, mask, scratch)
        return self._run_or_build_conditional(
            skip_mnemonic="BNZ",
            then_=then_,
            else_=else_,
            pad=pad,
            allow_unbalanced=allow_unbalanced,
            name=name or "if_bit_clear",
            prefix_items=prefix,
        )

    def if_carry(self, *args, **kwargs) -> None:
        """Explicitly rejects branch-on-carry: DR 0001/0016/0017 has no `BC` opcode."""
        raise ISAConstraintError(
            "frozen DR 0017 ISA has no branch-on-carry (BC): the C flag is write-only in "
            "protocol_core.v (only BZ and BNZ exist; see DR 0001 & DR 0016). Test the bit "
            "before shifting via prog.if_bit_set(...) / prog.if_bit_clear(...)."
        )

    def if_not_carry(self, *args, **kwargs) -> None:
        """Explicitly rejects branch-on-not-carry: DR 0001/0016/0017 has no `BNC` opcode."""
        raise ISAConstraintError(
            "frozen DR 0017 ISA has no branch-on-not-carry (BNC): the C flag is write-only "
            "in protocol_core.v (only BZ and BNZ exist; see DR 0001 & DR 0016). Test the bit "
            "before shifting via prog.if_bit_clear(...) / prog.if_bit_set(...)."
        )

    # -- 3. Exact-Period `timed_slot(cycles=N, name=...)` --------------------
    @contextmanager
    def timed_slot(
        self,
        cycles: int,
        name: Optional[str] = None,
    ) -> Iterator[None]:
        """Enforce an exact static execution duration of `cycles` core clocks.

        Solves `rem = cycles - body_cycles`, appends minimal `NOP`/`WAIT`
        instructions (chaining `WAIT 255` for `rem > 256`), and wraps the
        outermost timed section in `.cyclesec <name> ... .endcyclesec`.
        """
        if isinstance(cycles, bool) or not isinstance(cycles, int) or cycles < 1:
            raise ISAConstraintError(f"timed_slot cycles must be integer >= 1, got {cycles!r}")
        sec_name = self._fresh_cyclesec(name)
        emit_directive = not self._has_open_cyclesec()
        frame = _BlockFrame(kind="timed_slot", timed=True)
        self._frames.append(frame)
        try:
            yield
        finally:
            self._frames.pop()

        body_cycles, breakdown = _items_exact_cycles(frame.items)
        if body_cycles is None:
            raise CycleBudgetExceededError(
                f"timed_slot {sec_name!r} contains non-static or unbalanced control flow",
                slot_name=sec_name,
                budget_cycles=cycles,
                actual_cycles=0,
                breakdown=tuple(breakdown),
            )
        if body_cycles > cycles:
            detail = ", ".join(f"{op}={c}" for op, c in breakdown) or "empty"
            raise CycleBudgetExceededError(
                f"timed_slot {sec_name!r} exceeded budget: body takes {body_cycles} cycle(s) "
                f"> budget {cycles} cycle(s) ({detail})",
                slot_name=sec_name,
                budget_cycles=cycles,
                actual_cycles=body_cycles,
                breakdown=tuple(breakdown),
            )
        rem = cycles - body_cycles
        pad_items: List[_IRItem] = list(
            _decompose_delay_items(
                rem,
                comment=f"pad {sec_name} ({body_cycles} + {rem} = {cycles} cyc)" if rem else "",
            )
        )
        self._cur().items.append(
            _TimedSlotItem(
                name=sec_name,
                emit_cyclesec=emit_directive,
                body_items=frame.items,
                pad_items=pad_items,
                target_cycles=cycles,
            )
        )

    # -- 4. Constant-Trip-Count `repeat(trips=K, ...)` -----------------------
    @contextmanager
    def repeat(
        self,
        trips: int,
        *,
        counter: Optional[Union[Reg, str]] = None,
        one: Optional[Union[Reg, str]] = None,
        counter_preloaded: bool = False,
        one_preloaded: bool = False,
        iter_cycles: Optional[int] = None,
        name: Optional[str] = None,
    ) -> Iterator[Tuple[Union[Reg, str], Union[Reg, str]]]:
        """Emit an exact constant-trip countdown loop (`1..256` trips).

        Closed-form latency:
            `setup_cycles + trips * (body_cycles + pad_cycles + 2)`
        where `+2` is `SUB counter, one` (1 cyc) + `BNZ loop` (1 cyc, taken or not).
        Note: `trips == 256` loads `0x00` into the 8-bit counter so the first
        `SUB 1` wraps to `0xFF` (`Z = 0`) and exits after 256 iterations.
        """
        if isinstance(trips, bool) or not isinstance(trips, int) or not 1 <= trips <= 256:
            raise ISAConstraintError(
                f"repeat trips must be an integer in 1..256, got {trips!r}"
            )
        if iter_cycles is not None and (
            isinstance(iter_cycles, bool) or not isinstance(iter_cycles, int) or iter_cycles < 2
        ):
            raise ISAConstraintError(
                f"repeat iter_cycles must be integer >= 2, got {iter_cycles!r}"
            )

        owned_counter: Optional[Reg] = None
        owned_one: Optional[Reg] = None
        if counter is None:
            if counter_preloaded:
                raise ISAConstraintError("counter_preloaded=True requires explicit counter register")
            owned_counter = self.alloc("_rep_cnt")
            cnt_op: Union[Reg, str] = owned_counter
        else:
            cnt_op = counter

        if one is None:
            if one_preloaded:
                raise ISAConstraintError("one_preloaded=True requires explicit one register")
            owned_one = self.alloc("_rep_one")
            one_op: Union[Reg, str] = owned_one
        else:
            one_op = one

        p_cnt = self._resolve_reg(cnt_op)
        p_one = self._resolve_reg(one_op)
        if p_cnt == p_one:
            if owned_one is not None and owned_one.alive:
                self.free(owned_one)
            if owned_counter is not None and owned_counter.alive:
                self.free(owned_counter)
            raise RegisterConflictError(
                f"repeat counter and step-1 register cannot both be {p_cnt}"
            )

        tag = name or "repeat"
        lbl_loop = self._fresh_label(f"{tag}_loop")
        setup_items: List[_IRItem] = []
        if not counter_preloaded:
            imm_cnt = trips & 0xFF  # 256 -> 0x00 (256 iterations in 8-bit countdown)
            setup_items.append(
                _InstrItem(
                    "LDI",
                    (p_cnt, f"0x{imm_cnt:02X}"),
                    1,
                    comment=f"{tag}: {trips} trip(s)",
                    imm_value=imm_cnt,
                )
            )
        if not one_preloaded:
            setup_items.append(
                _InstrItem(
                    "LDI",
                    (p_one, "0x01"),
                    1,
                    comment=f"{tag}: decrement step = 1",
                    imm_value=1,
                )
            )

        frame = _BlockFrame(
            kind="repeat",
            timed=self._in_timed_context() or (iter_cycles is not None),
        )
        self._frames.append(frame)
        try:
            yield cnt_op, one_op
        finally:
            self._frames.pop()
            if owned_one is not None and owned_one.alive:
                self.free(owned_one)
            if owned_counter is not None and owned_counter.alive:
                self.free(owned_counter)

        body_cycles, breakdown = _items_exact_cycles(frame.items)
        if body_cycles is None:
            raise CycleBudgetExceededError(
                f"repeat {tag!r} body contains non-static or unbalanced control flow",
                slot_name=tag,
                budget_cycles=iter_cycles or 0,
                actual_cycles=0,
                breakdown=tuple(breakdown),
            )

        pad_cycles = 0
        if iter_cycles is not None:
            min_iter = body_cycles + 2
            if min_iter > iter_cycles:
                detail = ", ".join(f"{op}={c}" for op, c in breakdown) or "empty"
                raise CycleBudgetExceededError(
                    f"repeat {tag!r} iteration body + loop overhead ({min_iter} cyc = "
                    f"{body_cycles} + 2) exceeds iter_cycles={iter_cycles} ({detail})",
                    slot_name=tag,
                    budget_cycles=iter_cycles,
                    actual_cycles=min_iter,
                    breakdown=tuple(breakdown),
                )
            pad_cycles = iter_cycles - min_iter

        pad_items: List[_IRItem] = list(
            _decompose_delay_items(
                pad_cycles,
                comment=(
                    f"pad {tag} iter ({body_cycles} + {pad_cycles} + 2 = {iter_cycles} cyc/iter)"
                    if pad_cycles
                    else ""
                ),
            )
        )
        per_iter = body_cycles + pad_cycles + 2
        total_exact = len(setup_items) + trips * per_iter
        self._cur().items.append(
            _RepeatItem(
                trips=trips,
                label_loop=lbl_loop,
                counter_phys=p_cnt,
                one_phys=p_one,
                setup_items=setup_items,
                body_items=frame.items,
                pad_items=pad_items,
                exact_cycles=total_exact,
                summary_comment=f"repeat({tag}, {trips}x{per_iter}={trips * per_iter} + {len(setup_items)} setup)",
            )
        )

    # -- 5. Lowering, DR 0012 CFG Pin-Safety Check & `.asm` Emission ---------
    def compile(self) -> CompiledProgram:
        """Validate all static invariants and emit commented frozen DR 0017 `.asm`."""
        if len(self._frames) != 1:
            raise ProtoDSLError("cannot compile() while a nested block is still open")

        root_items = self._frames[0].items
        lines: List[str] = [
            f"; {self.name}.asm — generated by firmware/tools/proto_dsl.py (frozen DR 0017 ISA)"
        ]
        for h in self.header_lines:
            lines.append(f"; {h}" if h else ";")

        flat_instrs: List[_FlatInstr] = []
        labels_to_addr: Dict[str, int] = {}
        slot_preds: List[SlotPrediction] = []

        def fmt_instr(ins: _InstrItem) -> str:
            if ins.operands:
                base = f"        {ins.mnemonic:<5} {', '.join(ins.operands)}"
            else:
                base = f"        {ins.mnemonic}"
            if ins.comment:
                pad = max(1, 34 - len(base))
                return f"{base}{' ' * pad}; {ins.comment}"
            return base

        def emit_items(items: Sequence[_IRItem]) -> None:
            for it in items:
                if isinstance(it, _CommentItem):
                    lines.append(f"; {it.text}" if it.text else ";")
                elif isinstance(it, _LabelItem):
                    labels_to_addr[it.name] = len(flat_instrs)
                    lines.append(f"{it.name}:")
                elif isinstance(it, _InstrItem):
                    addr = len(flat_instrs)
                    flat_instrs.append(
                        _FlatInstr(
                            addr=addr,
                            mnemonic=it.mnemonic,
                            operands=it.operands,
                            cycles=it.cycles,
                            ctl_name=it.ctl_name,
                            imm_value=it.imm_value,
                        )
                    )
                    lines.append(fmt_instr(it))
                elif isinstance(it, _IfItem):
                    lines.append(f"        ; --- {it.summary_comment} ---")
                    emit_items(
                        [
                            _InstrItem(
                                it.skip_mnemonic,
                                (it.label_else,),
                                1,
                                comment="branch to else arm",
                            )
                        ]
                    )
                    emit_items(it.then_items)
                    if it.emit_join_jmp:
                        emit_items(
                            [
                                _InstrItem(
                                    "JMP",
                                    (it.label_end,),
                                    1,
                                    comment="join after balanced if",
                                )
                            ]
                        )
                        labels_to_addr[it.label_else] = len(flat_instrs)
                        lines.append(f"{it.label_else}:")
                        emit_items(it.else_items)
                    labels_to_addr[it.label_end] = len(flat_instrs)
                    lines.append(f"{it.label_end}:")
                elif isinstance(it, _RepeatItem):
                    lines.append(f"        ; --- {it.summary_comment} ---")
                    emit_items(it.setup_items)
                    labels_to_addr[it.label_loop] = len(flat_instrs)
                    lines.append(f"{it.label_loop}:")
                    emit_items(it.body_items)
                    emit_items(it.pad_items)
                    emit_items(
                        [
                            _InstrItem(
                                "SUB",
                                (it.counter_phys, it.one_phys),
                                1,
                                comment="countdown loop counter",
                            ),
                            _InstrItem(
                                "BNZ",
                                (it.label_loop,),
                                1,
                                comment=f"repeat {it.trips} trip(s)",
                            ),
                        ]
                    )
                elif isinstance(it, _TimedSlotItem):
                    start_addr = len(flat_instrs)
                    if it.emit_cyclesec:
                        lines.append(
                            f".cyclesec {it.name} ; exact runtime budget = {it.target_cycles} cycle(s)"
                        )
                    else:
                        lines.append(
                            f"        ; [inner timed_slot {it.name}: exact {it.target_cycles} cycle(s)]"
                        )
                    emit_items(it.body_items)
                    emit_items(it.pad_items)
                    end_addr = len(flat_instrs) - 1
                    if it.emit_cyclesec:
                        lines.append(".endcyclesec")
                    slot_preds.append(
                        SlotPrediction(
                            name=it.name,
                            start_addr=start_addr,
                            end_addr=end_addr,
                            predicted_cycles=it.target_cycles,
                        )
                    )

        emit_items(root_items)

        if not flat_instrs:
            raise ISAConstraintError(f"program {self.name!r} emitted zero instructions")
        if len(flat_instrs) > WORD_LIMIT:
            raise ISAConstraintError(
                f"program {self.name!r} uses {len(flat_instrs)} words, exceeding "
                f"DR 0001's {WORD_LIMIT}-word program memory"
            )

        self._verify_pin_safety(flat_instrs, labels_to_addr)

        exact_root, _ = _items_exact_cycles(root_items)
        halts_cleanly = flat_instrs[-1].mnemonic == "HALT" and all(
            ins.mnemonic != "HALT" for ins in flat_instrs[:-1]
        )
        static_total = exact_root if (exact_root is not None and halts_cleanly) else None
        if static_total is not None:
            lines.insert(
                1,
                f"; Static verification: {len(flat_instrs)} words, "
                f"{static_total} exact run-phase execution cycles",
            )
        else:
            lines.insert(1, f"; Static verification: {len(flat_instrs)} words")

        return CompiledProgram(
            name=self.name,
            asm_text="\n".join(lines) + "\n",
            total_words=len(flat_instrs),
            static_total_cycles=static_total,
            slot_predictions=tuple(slot_preds),
        )

    def _verify_pin_safety(
        self, flat_instrs: Sequence[_FlatInstr], labels_to_addr: Dict[str, int]
    ) -> None:
        """Forward CFG must-preload analysis enforcing DR 0012's pad-preload rule."""
        n = len(flat_instrs)

        def target_addr(tok: str) -> int:
            if tok in labels_to_addr:
                return labels_to_addr[tok]
            if tok.startswith(("0x", "0X")):
                return int(tok, 16)
            if tok.isdigit():
                return int(tok, 10)
            raise ISAConstraintError(f"undefined branch target {tok!r}")

        succs: List[List[int]] = [[] for _ in range(n)]
        for i, ins in enumerate(flat_instrs):
            mn = ins.mnemonic
            if mn == "HALT":
                succs[i] = []
            elif mn == "JMP":
                t = target_addr(ins.operands[0])
                if 0 <= t < n:
                    succs[i] = [t]
            elif mn in ("BZ", "BNZ"):
                out: List[int] = []
                if i + 1 < n:
                    out.append(i + 1)
                t = target_addr(ins.operands[0])
                if 0 <= t < n and t not in out:
                    out.append(t)
                succs[i] = out
            elif mn == "WCTL" and ins.ctl_name == "RUN":
                succs[i] = list(range(n))
            else:
                if i + 1 < n:
                    succs[i] = [i + 1]

        # 1. Find all instructions reachable from PC = 0.
        reachable: Set[int] = set()
        work = [0]
        while work:
            u = work.pop()
            if u in reachable:
                continue
            reachable.add(u)
            for v in succs[u]:
                if v not in reachable:
                    work.append(v)

        preds: Dict[int, List[int]] = {u: [] for u in reachable}
        for u in reachable:
            for v in succs[u]:
                if v in reachable:
                    preds[v].append(u)

        # 2. Must-analysis over `(uio_preloaded, uio_mask_zero)`:
        #    Entry 0 starts at `(False, self.scratch_uio_mask_zero)`.
        #    Non-entry nodes start at `(True, True)` for maximal fixed-point intersection.
        in_state: Dict[int, Tuple[bool, bool]] = {}
        out_state: Dict[int, Tuple[bool, bool]] = {}
        # Track straight-line known-zero registers within basic blocks for `WCTL PIN_UIO_MASK`.
        merge_points = {0} | {u for u in reachable if len(preds[u]) != 1}

        def transfer(u: int, st: Tuple[bool, bool], reg_zero: Dict[str, bool]) -> Tuple[bool, bool]:
            preloaded, mask_zero = st
            ins = flat_instrs[u]
            if ins.mnemonic == "OUT" and ins.operands[0] == "UIO_OUT":
                preloaded = True
            elif ins.mnemonic == "WCTL" and ins.ctl_name == "PIN_UIO_MASK":
                src = ins.operands[1]
                mask_zero = bool(reg_zero.get(src, False))
            return preloaded, mask_zero

        # Precompute simple within-block known-zero register state at each instruction.
        known_zero_at: Dict[int, Dict[str, bool]] = {}
        cur_zero: Dict[str, bool] = {}
        for i, ins in enumerate(flat_instrs):
            if i in merge_points:
                cur_zero = {r: (i == 0) for r in PHYS_REGS}
            known_zero_at[i] = dict(cur_zero)
            if ins.mnemonic == "LDI":
                cur_zero[ins.operands[0]] = ins.imm_value == 0
            elif ins.mnemonic == "MOV":
                cur_zero[ins.operands[0]] = cur_zero.get(ins.operands[1], False)
            elif ins.mnemonic in ("ADD", "SUB", "AND", "OR", "XOR", "SHF", "IN", "RCTL"):
                cur_zero[ins.operands[0]] = False

        for u in reachable:
            in_state[u] = (False, self.scratch_uio_mask_zero) if u == 0 else (True, True)
            out_state[u] = transfer(u, in_state[u], known_zero_at[u])

        changed = True
        while changed:
            changed = False
            for u in sorted(reachable):
                if u == 0:
                    new_in = (False, self.scratch_uio_mask_zero)
                else:
                    new_pre = all(out_state[p][0] for p in preds[u])
                    new_m0 = all(out_state[p][1] for p in preds[u])
                    new_in = (new_pre, new_m0)
                new_out = transfer(u, new_in, known_zero_at[u])
                if new_in != in_state[u] or new_out != out_state[u]:
                    in_state[u] = new_in
                    out_state[u] = new_out
                    changed = True

        for u in sorted(reachable):
            ins = flat_instrs[u]
            if ins.mnemonic == "WCTL" and ins.ctl_name in ("UIO_DIR", "UIO_OD"):
                preloaded, mask_zero = in_state[u]
                if not (preloaded or mask_zero):
                    raise PinSafetyError(
                        f"DR 0012 pin-direction hazard at word 0x{u:02X} "
                        f"(`WCTL {ins.ctl_name}, {ins.operands[1]}`): reachable from reset "
                        "before `OUT UIO_OUT` preloads the port-11 pad latch (would glitch "
                        "the reset-0x00 latch onto the uio pads for >= 1 cycle). Preload "
                        "`OUT UIO_OUT` on all paths first, or set scratch_uio_mask_zero=True "
                        "when PIN_UIO_MASK == 0x00."
                    )


# ---------------------------------------------------------------------------
# Worked Parameterized Protocol Generators (DR 0010 & DR 0030 Bus-Row Pins)
# ---------------------------------------------------------------------------
def build_uart_tx(
    *,
    frames: Sequence[int] = (0x5A, 0xA5),
    bit_cycles: int = 50,
    pin_target: str = "dr0010",
    idle_cycles: int = 100,
) -> CompiledProgram:
    """Parameterized 8N1 UART transmitter across DR 0010 (`uo_out[0]`) and
    DR 0030 bus-row (`W1 = uio[5]`) pin maps and arbitrary bit periods (`>= 10` cycles).
    """
    if not frames:
        raise ISAConstraintError("build_uart_tx requires at least one payload byte")
    if bit_cycles < 10:
        raise ISAConstraintError(f"build_uart_tx requires bit_cycles >= 10, got {bit_cycles}")
    for b in frames:
        ProgramBuilder._validate_imm8(b, "UART frame byte")

    if pin_target == "dr0010":
        port, tx_bit, is_uio = "UO_OUT", 0, False
    elif pin_target == "dr0030":
        port, tx_bit, is_uio = "UIO_OUT", 5, True  # DR 0030 bus-row W1 = uio[5]
    else:
        raise ISAConstraintError(
            f"unknown pin_target {pin_target!r} (expected 'dr0010' or 'dr0030')"
        )
    tx_mask = 1 << tx_bit

    prog = ProgramBuilder(
        f"uart_tx_{pin_target}_{bit_cycles}c",
        header_lines=(
            f"8N1 UART TX ({len(frames)} back-to-back frame(s): "
            f"{', '.join(f'0x{b:02X}' for b in frames)})",
            f"Bit period: {bit_cycles} cycles/bit | Pin target: {pin_target} ({port}[{tx_bit}])",
        ),
    )

    with prog.reg("payload") as r_pay, prog.reg(
        "one", init=1
    ) as r_one, prog.reg("pin", init=tx_mask) as r_pin, prog.reg("cnt") as r_cnt:
        prog.out(port, r_pin, comment=f"TX idles HIGH ({port}[{tx_bit}])")
        if is_uio:
            prog.wctl(
                "UIO_DIR",
                r_pin,
                comment="DR 0012/0030: push-pull enable on W1 after idle preload",
            )
        prog.delay_cycles(idle_cycles, comment="idle-high preamble before first START")
        prog.ldi(r_pay, frames[0], comment="preload frame 0 payload")
        prog.ldi(r_pin, 0x00, comment="preload frame 0 START bit (low)")

        for fi, _byte in enumerate(frames):
            # 1. START bit (exact bit_cycles): drives low at cycle 0, prepares D0 + loop counter.
            with prog.timed_slot(cycles=bit_cycles, name=f"uart_f{fi}_start"):
                prog.out(port, r_pin, comment=f"frame {fi}: START bit (0)")
                prog.ldi(r_cnt, 7, comment="7 looped data bits (D0..D6)")
                prog.if_bit_set(
                    r_pay,
                    0x01,
                    scratch=r_pin,
                    then_=lambda: prog.ldi(r_pin, tx_mask, comment="next bit = 1"),
                    else_=lambda: prog.ldi(r_pin, 0x00, comment="next bit = 0"),
                )
                prog.shr(r_pay, comment="shift D1 into LSB")

            # 2. Data bits D0..D6 (7 constant-trip iterations of exact bit_cycles each).
            with prog.repeat(
                trips=7,
                counter=r_cnt,
                one=r_one,
                counter_preloaded=True,
                one_preloaded=True,
                iter_cycles=bit_cycles,
                name=f"uart_f{fi}_d0_d6",
            ):
                prog.out(port, r_pin, comment="drive data bit Dk")
                prog.if_bit_set(
                    r_pay,
                    0x01,
                    scratch=r_pin,
                    then_=lambda: prog.ldi(r_pin, tx_mask, comment="next bit = 1"),
                    else_=lambda: prog.ldi(r_pin, 0x00, comment="next bit = 0"),
                )
                prog.shr(r_pay, comment="advance shift register")

            # 3. Data bit D7 (exact bit_cycles): drives D7 at cycle 0, preloads STOP high.
            with prog.timed_slot(cycles=bit_cycles, name=f"uart_f{fi}_d7"):
                prog.out(port, r_pin, comment="drive data bit D7")
                prog.ldi(r_pin, tx_mask, comment="preload STOP bit (1)")

            # 4. STOP bit (exact bit_cycles): drives STOP at cycle 0, preloads next frame if any.
            with prog.timed_slot(cycles=bit_cycles, name=f"uart_f{fi}_stop"):
                prog.out(port, r_pin, comment="drive STOP bit (1)")
                if fi + 1 < len(frames):
                    prog.ldi(r_pay, frames[fi + 1], comment=f"preload frame {fi + 1} payload")
                    prog.ldi(r_pin, 0x00, comment=f"preload frame {fi + 1} START bit (0)")

        prog.delay_cycles(idle_cycles, comment="post-frame idle-high hold")
    prog.halt(comment="done with TX held idle HIGH")
    return prog.compile()


def build_spi_controller(
    *,
    tx_byte: int = 0x3C,
    cpol: int = 0,
    cpha: int = 0,
    half_cycles: int = 10,
    pin_target: str = "dr0010",
) -> CompiledProgram:
    """Parameterized full-duplex SPI controller across all four modes `(CPOL, CPHA)`
    and DR 0010 (`uio[0..3]`) vs. DR 0030 bus-row (`W0..W3 = uio[4..7]`) pins.

    Moves MOSI on the mode's data edge and holds it across the sampling edge for
    full half-period setup and hold, while sampling MISO and echoing the
    assembled RX byte on `UO_OUT`.
    """
    ProgramBuilder._validate_imm8(tx_byte, "SPI tx_byte")
    if cpol not in (0, 1) or cpha not in (0, 1):
        raise ISAConstraintError(f"invalid SPI mode (cpol={cpol}, cpha={cpha})")
    if pin_target == "dr0010":
        cs_b, mosi_b, miso_b, sclk_b = 0, 1, 2, 3
    elif pin_target == "dr0030":
        cs_b, mosi_b, miso_b, sclk_b = 4, 5, 6, 7  # DR 0030 W0..W3
    else:
        raise ISAConstraintError(
            f"unknown pin_target {pin_target!r} (expected 'dr0010' or 'dr0030')"
        )
    min_half = 4 + miso_b
    if half_cycles < min_half:
        raise ISAConstraintError(
            f"build_spi_controller({pin_target}) requires half_cycles >= {min_half}, got {half_cycles}"
        )

    cs_m, mosi_m, miso_m, sclk_m = 1 << cs_b, 1 << mosi_b, 1 << miso_b, 1 << sclk_b
    dir_mask = cs_m | mosi_m | sclk_m
    sclk_idle = sclk_m if cpol else 0
    sclk_act = 0 if cpol else sclk_m
    mode_num = 2 * cpol + cpha
    tx_bits = [(tx_byte >> (7 - i)) & 1 for i in range(8)]

    prog = ProgramBuilder(
        f"spi_mode{mode_num}_{pin_target}",
        header_lines=(
            f"Full-duplex SPI Mode {mode_num} (CPOL={cpol}, CPHA={cpha}), TX=0x{tx_byte:02X}",
            f"SCLK period: {2 * half_cycles} cycles ({half_cycles} cycles/half) | "
            f"Pin target: {pin_target} (CS=uio[{cs_b}], MOSI=uio[{mosi_b}], MISO=uio[{miso_b}], SCLK=uio[{sclk_b}])",
        ),
    )

    with prog.reg("rx_acc", init=0x00) as r_rx, prog.reg(
        "miso_mask", init=miso_m
    ) as r_miso, prog.reg("pin", init=cs_m | sclk_idle) as r_pin, prog.reg(
        "sample"
    ) as r_smp:
        prog.out("UIO_OUT", r_pin, comment="CS deasserted, SCLK at CPOL idle BEFORE UIO_DIR")
        prog.ldi(r_smp, dir_mask, comment="CS | MOSI | SCLK output mask")
        prog.wctl("UIO_DIR", r_smp, comment="DR 0012: enable push-pull drivers")
        prog.delay_cycles(16, comment="driven idle before CS assertion")

        if cpha == 0:
            # CPHA=0: data setup on CS fall & trailing edges; sample on leading edges.
            prog.ldi(
                r_pin,
                sclk_idle | (tx_bits[0] * mosi_m),
                comment="CS=0 + preload bit 0 on MOSI",
            )
            with prog.timed_slot(cycles=half_cycles, name="spi_cs_setup"):
                prog.out("UIO_OUT", r_pin, comment="assert CS with MOSI preloaded")
                prog.ldi(
                    r_pin,
                    sclk_act | (tx_bits[0] * mosi_m),
                    comment="preload bit 0 leading (sampling) image",
                )

            for i, b_val in enumerate(tx_bits):
                next_b = tx_bits[i + 1] if i < 7 else b_val
                with prog.timed_slot(cycles=half_cycles, name=f"spi_b{i}_lead"):
                    prog.out("UIO_OUT", r_pin, comment=f"bit {i}: leading (sampling) edge")
                    prog.in_(r_smp, "UIO_IN", comment=f"sample MISO bit {i}")
                    prog.and_(r_smp, r_miso, comment="isolate MISO bit")
                    for _ in range(miso_b):
                        prog.shr(r_smp)
                    prog.ldi(
                        r_pin,
                        sclk_idle | (next_b * mosi_m),
                        comment="preload trailing (data) image",
                    )
                with prog.timed_slot(cycles=half_cycles, name=f"spi_b{i}_trail"):
                    prog.out("UIO_OUT", r_pin, comment=f"bit {i}: trailing (data) edge")
                    prog.shl(r_rx, comment="rx_acc <<= 1")
                    prog.or_(r_rx, r_smp, comment="rx_acc |= MISO bit")
                    if i < 7:
                        prog.ldi(
                            r_pin,
                            sclk_act | (next_b * mosi_m),
                            comment=f"preload bit {i + 1} leading image",
                        )
                    else:
                        prog.ldi(r_pin, cs_m | sclk_idle, comment="preload CS release")

            with prog.timed_slot(cycles=half_cycles, name="spi_cs_hold"):
                prog.nop(comment="CS hold window after final trailing edge")
        else:
            # CPHA=1: data setup on leading edges; sample on trailing edges.
            prog.ldi(r_pin, sclk_idle, comment="CS=0, SCLK idle")
            with prog.timed_slot(cycles=half_cycles, name="spi_cs_setup"):
                prog.out("UIO_OUT", r_pin, comment="assert CS")
                prog.ldi(
                    r_pin,
                    sclk_act | (tx_bits[0] * mosi_m),
                    comment="preload bit 0 leading (data) image",
                )

            for i, b_val in enumerate(tx_bits):
                with prog.timed_slot(cycles=half_cycles, name=f"spi_b{i}_lead"):
                    prog.out("UIO_OUT", r_pin, comment=f"bit {i}: leading (data) edge")
                    if i > 0:
                        prog.shl(r_rx, comment="rx_acc <<= 1")
                        prog.or_(r_rx, r_smp, comment=f"merge MISO bit {i - 1}")
                    prog.ldi(
                        r_pin,
                        sclk_idle | (b_val * mosi_m),
                        comment=f"preload bit {i} trailing (sampling) image",
                    )
                with prog.timed_slot(cycles=half_cycles, name=f"spi_b{i}_trail"):
                    prog.out("UIO_OUT", r_pin, comment=f"bit {i}: trailing (sampling) edge")
                    prog.in_(r_smp, "UIO_IN", comment=f"sample MISO bit {i}")
                    prog.and_(r_smp, r_miso, comment="isolate MISO bit")
                    for _ in range(miso_b):
                        prog.shr(r_smp)
                    if i < 7:
                        prog.ldi(
                            r_pin,
                            sclk_act | (tx_bits[i + 1] * mosi_m),
                            comment=f"preload bit {i + 1} leading (data) image",
                        )

            with prog.timed_slot(cycles=half_cycles, name="spi_cs_hold"):
                prog.shl(r_rx, comment="rx_acc <<= 1 (bit 7)")
                prog.or_(r_rx, r_smp, comment="merge MISO bit 7")
                prog.ldi(r_pin, cs_m | sclk_idle, comment="preload CS release")

        prog.out("UIO_OUT", r_pin, comment="deassert CS, SCLK idle")
        prog.out("UO_OUT", r_rx, comment="publish assembled RX byte on UO_OUT")
        prog.delay_cycles(8, comment="hold echoed RX byte")
    prog.halt()
    return prog.compile()


def build_i2c_write(
    *,
    addr7: int = 0x50,
    data_bytes: Sequence[int] = (0x5A,),
    fast_mode: bool = True,
    pin_target: str = "dr0010",
) -> CompiledProgram:
    """Parameterized open-drain I2C controller write transfer across Fast-mode
    (400 kHz, 125-cycle SCL) and Standard-mode (100 kHz, 500-cycle SCL with
    `t_LOW = 258 > 256` multi-`WAIT` decomposition), targeting DR 0010 (`uio[2..3]`)
    or DR 0030 bus-row (`W2..W3 = uio[6..7]`) open-drain pads.
    """
    if not 0x08 <= addr7 <= 0x77:
        raise ISAConstraintError(f"I2C 7-bit address {addr7:#04x} outside 0x08..0x77")
    if not data_bytes:
        raise ISAConstraintError("build_i2c_write requires at least one data byte")
    for b in data_bytes:
        ProgramBuilder._validate_imm8(b, "I2C data byte")

    if pin_target == "dr0010":
        scl_b, sda_b = 2, 3
    elif pin_target == "dr0030":
        scl_b, sda_b = 6, 7  # DR 0030 bus-row W2=SCL=uio[6], W3=SDA=uio[7]
    else:
        raise ISAConstraintError(
            f"unknown pin_target {pin_target!r} (expected 'dr0010' or 'dr0030')"
        )

    scl_m, sda_m = 1 << scl_b, 1 << sda_b
    both_m = scl_m | sda_m
    if fast_mode:
        t_low, t_high, t_hd_sta, t_su_sto = 70, 55, 65, 60
        grade = "fast"
    else:
        t_low, t_high, t_hd_sta, t_su_sto = 258, 242, 205, 205
        grade = "std"

    tx_stream = [((addr7 << 1) | 0) & 0xFF, *data_bytes]
    idle_slot_cycles = 64 if fast_mode else 300  # >256 multi-WAIT slot in Standard-mode

    prog = ProgramBuilder(
        f"i2c_{grade}_{pin_target}",
        header_lines=(
            f"Open-drain I2C {grade}-mode controller write to 0x{addr7:02X}: "
            f"{', '.join(f'0x{b:02X}' for b in data_bytes)}",
            f"Budgets (cycles): t_LOW={t_low}, t_HIGH={t_high}, t_HD;STA={t_hd_sta}, "
            f"t_SU;STO={t_su_sto} | Pin target: {pin_target} (SCL=uio[{scl_b}], SDA=uio[{sda_b}])",
        ),
    )

    with prog.reg("inv_byte") as r_inv, prog.reg(
        "one", init=1
    ) as r_one, prog.reg("cnt") as r_cnt, prog.reg("pin", init=both_m) as r_pin:
        prog.out("UIO_OUT", r_pin, comment="release SCL|SDA high BEFORE UIO_OD")
        prog.wctl("UIO_OD", r_pin, comment="DR 0012: open-drain on SCL|SDA")
        with prog.timed_slot(cycles=idle_slot_cycles, name="i2c_bus_idle"):
            prog.ldi(r_pin, scl_m, comment="preload START (SCL=1, SDA=0)")

        with prog.timed_slot(cycles=t_hd_sta, name="i2c_start_hold"):
            prog.out("UIO_OUT", r_pin, comment="START: SDA falls while SCL high")
            prog.ldi(r_inv, (~tx_stream[0]) & 0xFF, comment="inverted byte 0")
            prog.ldi(r_cnt, 8, comment="8 data clocks")
            prog.if_bit_clear(
                r_inv,
                0x80,
                scratch=r_pin,
                then_=lambda: prog.ldi(r_pin, sda_m, comment="bit=1 -> SDA released"),
                else_=lambda: prog.ldi(r_pin, 0x00, comment="bit=0 -> SDA low"),
            )

        for bi in range(len(tx_stream)):
            with prog.repeat(
                trips=8,
                counter=r_cnt,
                one=r_one,
                counter_preloaded=True,
                one_preloaded=True,
                iter_cycles=t_low + t_high,
                name=f"i2c_b{bi}_bits",
            ):
                with prog.timed_slot(cycles=t_low, name=f"i2c_b{bi}_low"):
                    prog.out("UIO_OUT", r_pin, comment="SCL falls, SDA = data bit")
                    prog.if_bit_clear(
                        r_inv,
                        0x80,
                        scratch=r_pin,
                        then_=lambda: prog.ldi(r_pin, both_m, comment="SCL=1, SDA=1"),
                        else_=lambda: prog.ldi(r_pin, scl_m, comment="SCL=1, SDA=0"),
                    )
                prog.out("UIO_OUT", r_pin, comment="SCL rises: data bit valid")
                prog.shl(r_inv, comment="advance inverted byte (8th shift -> 0x00)")
                prog.if_bit_clear(
                    r_inv,
                    0x80,
                    scratch=r_pin,
                    then_=lambda: prog.ldi(r_pin, sda_m, comment="next SDA=1 / ACK release"),
                    else_=lambda: prog.ldi(r_pin, 0x00, comment="next SDA=0"),
                )

            with prog.timed_slot(cycles=t_low, name=f"i2c_b{bi}_ack_low"):
                prog.out("UIO_OUT", r_pin, comment="9th clock: SCL falls, SDA released")
                prog.ldi(r_pin, both_m, comment="preload ACK SCL rise (SDA released)")

            with prog.timed_slot(cycles=t_high, name=f"i2c_b{bi}_ack_high"):
                prog.out("UIO_OUT", r_pin, comment="9th clock: SCL rises (ACK window)")
                prog.delay_cycles(max(1, t_high // 2 - 1), comment="mid-high ACK sample offset")
                prog.in_(r_pin, "UIO_IN", comment="sample peripheral ACK mid-SCL-high")
                if bi + 1 < len(tx_stream):
                    prog.ldi(
                        r_inv,
                        (~tx_stream[bi + 1]) & 0xFF,
                        comment=f"inverted byte {bi + 1}",
                    )
                    prog.ldi(r_cnt, 8, comment="8 data clocks")
                    prog.if_bit_clear(
                        r_inv,
                        0x80,
                        scratch=r_pin,
                        then_=lambda: prog.ldi(r_pin, sda_m, comment="bit=1 -> SDA released"),
                        else_=lambda: prog.ldi(r_pin, 0x00, comment="bit=0 -> SDA low"),
                    )
                else:
                    prog.ldi(r_pin, sda_m, comment="SCL low, SDA released before STOP low")

        with prog.timed_slot(cycles=t_low, name="i2c_stop_low"):
            prog.out("UIO_OUT", r_pin, comment="SCL falls, peripheral releases SDA")
            prog.ldi(r_pin, 0x00, comment="pull SDA low while SCL low")
            prog.out("UIO_OUT", r_pin, comment="SDA low during STOP low phase")
            prog.ldi(r_pin, scl_m, comment="preload STOP setup (SCL=1, SDA=0)")

        with prog.timed_slot(cycles=t_su_sto, name="i2c_stop_setup"):
            prog.out("UIO_OUT", r_pin, comment="SCL rises: t_SU;STO begins")
            prog.ldi(r_pin, both_m, comment="preload STOP release (SCL=1, SDA=1)")

        prog.out("UIO_OUT", r_pin, comment="STOP: SDA rises while SCL high")
        prog.delay_cycles(64, comment="post-STOP bus-free hold")
    prog.halt()
    return prog.compile()


def build_dali_manchester_tx(
    *,
    frame16: int = 0xFE80,
    te_cycles: int = 40,
    pin_target: str = "dr0010",
) -> CompiledProgram:
    """Parameterized 16-bit DALI forward-frame Manchester transmitter (IEC 62386-101)
    with cycle-balanced data branches inside `timed_slot`, across DR 0010 (`uio[0]`)
    and DR 0030 bus-row (`W1 = uio[5]`) push-pull pads.
    """
    if isinstance(frame16, bool) or not isinstance(frame16, int) or not 0 <= frame16 <= 0xFFFF:
        raise ISAConstraintError(f"frame16 {frame16!r} out of 16-bit range 0x0000..0xFFFF")
    if te_cycles < 16:
        raise ISAConstraintError(f"build_dali_manchester_tx requires te_cycles >= 16, got {te_cycles}")

    if pin_target == "dr0010":
        tx_b = 0  # DR 0010 DALI TX = uio[0]
    elif pin_target == "dr0030":
        tx_b = 5  # DR 0030 bus-row W1 = uio[5]
    else:
        raise ISAConstraintError(
            f"unknown pin_target {pin_target!r} (expected 'dr0010' or 'dr0030')"
        )
    tx_m = 1 << tx_b
    hi_byte = (frame16 >> 8) & 0xFF
    lo_byte = frame16 & 0xFF

    prog = ProgramBuilder(
        f"dali_tx_{pin_target}_{te_cycles}c",
        header_lines=(
            f"DALI 16-bit Manchester forward frame 0x{frame16:04X} (1 start + 16 data + 2 stop)",
            f"Half-bit TE: {te_cycles} cycles | Pin target: {pin_target} (TX=uio[{tx_b}])",
        ),
    )

    def maybe_chunk_delay(budget: int, r_scratch: Reg, r_one_reg: Reg) -> None:
        """Use a compact constant-trip loop inside huge TE budgets (> 512 cycles)
        so 20,833-cycle 50 MHz DALI frames fit in ~60 words of the 256-word store."""
        reserve = 16
        avail = budget - reserve
        if avail >= 512:
            trips = min(256, avail // 254)
            with prog.repeat(
                trips=trips,
                counter=r_scratch,
                one=r_one_reg,
                one_preloaded=True,
                name="te_chunk",
            ):
                prog.wait(251, comment="252-cycle chunk body (254 cyc/iter)")

    with prog.reg("byte") as r_byte, prog.reg(
        "one", init=1
    ) as r_one, prog.reg("cnt") as r_cnt, prog.reg("work", init=tx_m) as r_work:
        prog.out("UIO_OUT", r_work, comment="DALI bus idles HIGH BEFORE UIO_DIR")
        prog.wctl("UIO_DIR", r_work, comment="DR 0012: enable push-pull on DALI TX")
        with prog.timed_slot(cycles=te_cycles, name="dali_idle_preamble"):
            maybe_chunk_delay(te_cycles, r_work, r_one)
            prog.ldi(r_work, 0x00, comment="preload START bit half 1 (low)")

        # Start bit (logical 1 -> low for TE, high for TE).
        with prog.timed_slot(cycles=te_cycles, name="dali_start_h1"):
            prog.out("UIO_OUT", r_work, comment="START bit half 1: low")
            maybe_chunk_delay(te_cycles, r_work, r_one)
            prog.ldi(r_work, tx_m, comment="preload START bit half 2 (high)")

        with prog.timed_slot(cycles=te_cycles, name="dali_start_h2"):
            prog.out("UIO_OUT", r_work, comment="START bit half 2: mid-bit rise to high")
            maybe_chunk_delay(te_cycles, r_work, r_one)
            prog.ldi(r_byte, hi_byte, comment="high byte of 16-bit DALI frame")
            prog.ldi(r_cnt, 7, comment="7 looped MSB data bits (bits 7..1)")
            prog.if_bit_set(
                r_byte,
                0x80,
                scratch=r_work,
                then_=lambda: prog.ldi(r_work, 0x00, comment="bit=1 -> half 1 low"),
                else_=lambda: prog.ldi(r_work, tx_m, comment="bit=0 -> half 1 high"),
            )

        for bi, next_b in ((0, lo_byte), (1, None)):
            # Bits 7..1 of byte `bi` (7 iterations x 2*te_cycles each).
            with prog.repeat(
                trips=7,
                counter=r_cnt,
                one=r_one,
                counter_preloaded=True,
                one_preloaded=True,
                iter_cycles=2 * te_cycles,
                name=f"dali_b{bi}_bits",
            ):
                with prog.timed_slot(cycles=te_cycles, name=f"dali_b{bi}_h1"):
                    prog.out("UIO_OUT", r_work, comment="drive Manchester half 1 (1 - bit)")
                    maybe_chunk_delay(te_cycles, r_work, r_one)
                    prog.if_bit_set(
                        r_byte,
                        0x80,
                        scratch=r_work,
                        then_=lambda: prog.ldi(r_work, tx_m, comment="bit=1 -> half 2 high"),
                        else_=lambda: prog.ldi(r_work, 0x00, comment="bit=0 -> half 2 low"),
                    )
                # Half 2 starts right at te_cycles and ends at 2*te_cycles on BNZ.
                prog.out("UIO_OUT", r_work, comment="drive Manchester half 2 (mid-bit edge)")
                maybe_chunk_delay(te_cycles, r_work, r_one)
                prog.shl(r_byte, comment="advance next MSB into bit 7")
                prog.if_bit_set(
                    r_byte,
                    0x80,
                    scratch=r_work,
                    then_=lambda: prog.ldi(r_work, 0x00, comment="next bit=1 -> half 1 low"),
                    else_=lambda: prog.ldi(r_work, tx_m, comment="next bit=0 -> half 1 high"),
                )

            # Bit 0 (8th bit) of byte `bi`: Half 1 + Half 2, seamlessly loading next byte or STOP.
            with prog.timed_slot(cycles=te_cycles, name=f"dali_b{bi}_lsb_h1"):
                prog.out("UIO_OUT", r_work, comment=f"byte {bi} LSB half 1")
                maybe_chunk_delay(te_cycles, r_work, r_one)
                prog.if_bit_set(
                    r_byte,
                    0x80,
                    scratch=r_work,
                    then_=lambda: prog.ldi(r_work, tx_m, comment="bit=1 -> half 2 high"),
                    else_=lambda: prog.ldi(r_work, 0x00, comment="bit=0 -> half 2 low"),
                )

            with prog.timed_slot(cycles=te_cycles, name=f"dali_b{bi}_lsb_h2"):
                prog.out("UIO_OUT", r_work, comment=f"byte {bi} LSB half 2 (mid-bit edge)")
                maybe_chunk_delay(te_cycles, r_work, r_one)
                if next_b is not None:
                    prog.ldi(r_byte, next_b, comment="low byte of 16-bit DALI frame")
                    prog.ldi(r_cnt, 7, comment="7 looped MSB data bits (bits 7..1)")
                    prog.if_bit_set(
                        r_byte,
                        0x80,
                        scratch=r_work,
                        then_=lambda: prog.ldi(r_work, 0x00, comment="bit=1 -> half 1 low"),
                        else_=lambda: prog.ldi(r_work, tx_m, comment="bit=0 -> half 1 high"),
                    )
                else:
                    prog.ldi(r_work, tx_m, comment="preload 2 idle-high STOP bits")

        # Two non-modulated idle-high stop bits (4 * TE cycles).
        for si in range(4):
            with prog.timed_slot(cycles=te_cycles, name=f"dali_stop_te{si}"):
                if si == 0:
                    prog.out("UIO_OUT", r_work, comment="STOP bits: hold bus HIGH (4 * TE)")
                else:
                    prog.nop(comment=f"STOP hold quarter {si + 1}/4")
                maybe_chunk_delay(te_cycles, r_work, r_one)
    prog.halt(comment="done with DALI bus held HIGH")
    return prog.compile()


# ---------------------------------------------------------------------------
# Catalog of Built-in Worked Examples & CLI
# ---------------------------------------------------------------------------
EXAMPLES: Dict[str, Tuple[str, Callable[[], CompiledProgram]]] = {
    "uart_tx_dr0010_50c": (
        "8N1 UART TX (0x5A, 0xA5) at 50 cycles/bit on DR 0010 uo_out[0]",
        lambda: build_uart_tx(frames=(0x5A, 0xA5), bit_cycles=50, pin_target="dr0010"),
    ),
    "uart_tx_dr0030_w1_434c": (
        "8N1 UART TX (0x5A, 0xA5) at 434 cycles/bit (>256 multi-WAIT) on DR 0030 W1 = uio[5]",
        lambda: build_uart_tx(frames=(0x5A, 0xA5), bit_cycles=434, pin_target="dr0030"),
    ),
    "spi_mode0_dr0030_bus": (
        "Full-duplex SPI Mode 0 controller (20 cycles/bit) on DR 0030 W0..W3 = uio[4..7]",
        lambda: build_spi_controller(
            tx_byte=0x3C, cpol=0, cpha=0, half_cycles=10, pin_target="dr0030"
        ),
    ),
    "spi_mode3_dr0010": (
        "Full-duplex SPI Mode 3 controller (20 cycles/bit) on DR 0010 uio[0..3]",
        lambda: build_spi_controller(
            tx_byte=0x3C, cpol=1, cpha=1, half_cycles=10, pin_target="dr0010"
        ),
    ),
    "i2c_fast_dr0030_bus": (
        "Open-drain I2C Fast-mode (400 kHz, 125 cyc) write on DR 0030 W2..W3 = uio[6..7]",
        lambda: build_i2c_write(
            addr7=0x50, data_bytes=(0x5A,), fast_mode=True, pin_target="dr0030"
        ),
    ),
    "i2c_std_dr0010": (
        "Open-drain I2C Standard-mode (100 kHz, 500 cyc, >256 multi-WAIT) write on DR 0010 uio[2..3]",
        lambda: build_i2c_write(
            addr7=0x50, data_bytes=(0x5A,), fast_mode=False, pin_target="dr0010"
        ),
    ),
    "dali_manchester_tx_dr0010": (
        "Balanced-branch DALI 16-bit Manchester TX (0xFE80, TE=20,833 cyc) on DR 0010 uio[0]",
        lambda: build_dali_manchester_tx(
            frame16=0xFE80, te_cycles=20833, pin_target="dr0010"
        ),
    ),
}

# Subset committed as worked `.asm` + `.hex` files under `firmware/examples/dsl/`.
COMMITTED_EXAMPLES: Tuple[str, ...] = (
    "uart_tx_dr0010_50c",
    "uart_tx_dr0030_w1_434c",
    "spi_mode0_dr0030_bus",
    "i2c_fast_dr0030_bus",
    "dali_manchester_tx_dr0010",
)


def _load_assembler():
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    import asm  # type: ignore

    return asm


def build_example(name: str) -> CompiledProgram:
    entry = EXAMPLES.get(name)
    if entry is None:
        valid = ", ".join(EXAMPLES)
        raise KeyError(f"unknown example {name!r} (available: {valid})")
    return entry[1]()


def write_committed_examples(out_dir: Path = EXAMPLES_DIR) -> None:
    """Write `.asm` and `.hex` pairs for `COMMITTED_EXAMPLES` into `out_dir`."""
    asm_mod = _load_assembler()
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in COMMITTED_EXAMPLES:
        compiled = build_example(name)
        assembled = asm_mod.assemble_text(compiled.asm_text, source_name=f"{name}.asm")
        if assembled.warnings:
            raise ProtoDSLError(
                f"{name}: unexpected assembler warning(s): {assembled.warnings}"
            )
        (out_dir / f"{name}.asm").write_text(compiled.asm_text, encoding="utf-8")
        (out_dir / f"{name}.hex").write_text(
            asm_mod.render_hex(assembled), encoding="utf-8"
        )


def verify_all_examples(examples_dir: Path = EXAMPLES_DIR) -> List[str]:
    """Compile + assemble every built-in example and check committed files for drift."""
    asm_mod = _load_assembler()
    errors: List[str] = []
    for name, (_desc, fn) in EXAMPLES.items():
        try:
            compiled = fn()
            assembled = asm_mod.assemble_text(compiled.asm_text, source_name=f"{name}.asm")
        except Exception as exc:
            errors.append(f"{name}: compile/assemble failed: {exc}")
            continue
        if assembled.warnings:
            errors.append(
                f"{name}: unexpected data-dependent-latency warning(s): {assembled.warnings}"
            )
        if len(assembled.words) != compiled.total_words:
            errors.append(
                f"{name}: word count mismatch ({len(assembled.words)} vs {compiled.total_words})"
            )

    for name in COMMITTED_EXAMPLES:
        compiled = build_example(name)
        assembled = asm_mod.assemble_text(compiled.asm_text, source_name=f"{name}.asm")
        asm_path = examples_dir / f"{name}.asm"
        hex_path = examples_dir / f"{name}.hex"
        if not asm_path.is_file():
            errors.append(f"missing committed example {asm_path}")
        elif asm_path.read_text(encoding="utf-8") != compiled.asm_text:
            errors.append(f"committed example drift: {asm_path}")
        if not hex_path.is_file():
            errors.append(f"missing committed example {hex_path}")
        elif hex_path.read_text(encoding="utf-8") != asm_mod.render_hex(assembled):
            errors.append(f"committed example drift: {hex_path}")
    return errors


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Cycle-verified structured protocol DSL for the frozen DR 0017 ISA."
    )
    ap.add_argument(
        "--list-examples",
        action="store_true",
        help="list built-in parameterized protocol examples",
    )
    ap.add_argument(
        "--emit",
        metavar="EXAMPLE",
        help="compile EXAMPLE and print (or write with -o) its commented .asm source",
    )
    ap.add_argument(
        "--assemble",
        metavar="EXAMPLE",
        help="compile and assemble EXAMPLE through firmware/tools/asm.py",
    )
    ap.add_argument(
        "--verify",
        action="store_true",
        help="compile and assemble all examples with zero warnings and check committed drift",
    )
    ap.add_argument(
        "--write-committed",
        action="store_true",
        help="write/refresh committed .asm and .hex examples under firmware/examples/dsl/",
    )
    ap.add_argument(
        "-o",
        "--output",
        type=Path,
        help="output file path for --emit",
    )
    ap.add_argument(
        "--out-dir",
        type=Path,
        help="directory to write <example>.asm, <example>.hex, <example>.cycles.txt for --assemble",
    )
    args = ap.parse_args(list(argv) if argv is not None else None)

    if not any(
        (
            args.list_examples,
            args.emit,
            args.assemble,
            args.verify,
            args.write_committed,
        )
    ):
        ap.print_help()
        return 2

    if args.list_examples:
        for name, (desc, fn) in EXAMPLES.items():
            comp = fn()
            cyc = (
                f"{comp.static_total_cycles} cyc"
                if comp.static_total_cycles is not None
                else "streaming"
            )
            tag = " [committed]" if name in COMMITTED_EXAMPLES else ""
            print(f"{name:<28} ({comp.total_words:3d} words, {cyc}){tag} — {desc}")

    if args.emit:
        if args.emit not in EXAMPLES:
            print(
                f"error: unknown example {args.emit!r} (try --list-examples)",
                file=sys.stderr,
            )
            return 1
        comp = build_example(args.emit)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(comp.asm_text, encoding="utf-8")
        else:
            sys.stdout.write(comp.asm_text)

    if args.assemble:
        if args.assemble not in EXAMPLES:
            print(
                f"error: unknown example {args.assemble!r} (try --list-examples)",
                file=sys.stderr,
            )
            return 1
        asm_mod = _load_assembler()
        comp = build_example(args.assemble)
        assembled = asm_mod.assemble_text(comp.asm_text, source_name=f"{args.assemble}.asm")
        if assembled.warnings:
            print(
                f"error: {args.assemble} produced warning(s): {assembled.warnings}",
                file=sys.stderr,
            )
            return 1
        hex_text = asm_mod.render_hex(assembled)
        rep_text = asm_mod.render_cycles_report(assembled)
        if args.out_dir:
            args.out_dir.mkdir(parents=True, exist_ok=True)
            (args.out_dir / f"{args.assemble}.asm").write_text(
                comp.asm_text, encoding="utf-8"
            )
            (args.out_dir / f"{args.assemble}.hex").write_text(
                hex_text, encoding="utf-8"
            )
            (args.out_dir / f"{args.assemble}.cycles.txt").write_text(
                rep_text, encoding="utf-8"
            )
            print(
                f"assembled {args.assemble}: {comp.total_words} words, "
                f"static_cycles={comp.static_total_cycles}, 0 warnings -> {args.out_dir}"
            )
        else:
            sys.stdout.write(rep_text)

    if args.write_committed:
        write_committed_examples(EXAMPLES_DIR)
        print(
            f"wrote {len(COMMITTED_EXAMPLES)} committed example pair(s) to {EXAMPLES_DIR}"
        )

    if args.verify:
        errs = verify_all_examples(EXAMPLES_DIR)
        if errs:
            for e in errs:
                print(f"FAIL: {e}", file=sys.stderr)
            return 1
        print(
            f"OK: {len(EXAMPLES)} DSL example(s) compiled & assembled cleanly "
            f"(0 warnings; {len(COMMITTED_EXAMPLES)} committed example pair(s) fresh)"
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
