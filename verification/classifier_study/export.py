"""Firmware generation and measured word counting (issue #917, epic #909).

Word-counting rules (Curator notes on #917; DR 0001 / DR 0012 / DR 0017):
- `firmware/tools/asm.py` is frozen by hash in `spec/isa-freeze.json` and is
  imported unchanged.
- For a candidate that fits one engine (`total_words <= 256`), `asm.py`
  assembles the generated `.asm` source to measure `code_words`, and the
  harness packs `table_bytes` two 8-bit entries per 16-bit word, rounded up
  (`table_words = (len(table_bytes) + 1) // 2`).  Thefirmware reads both
  bytes back via DR 0012's `WCTL PM_ADDR`, `RCTL PM_DATA_HI` and
  `RCTL PM_DATA_LO`.  `count_kind` is `"measured"` and `deployable` is True.
- For ablation budgets above 256 words (`512`, `1024` in #911), `asm.py`
  cannot assemble images larger than 256 words.  The harness counts the
  generated instruction lines plus `table_words`, sets `deployable = False`,
  and marks `count_kind = "modelled"`.  When `code_words <= 256` the
  instruction lines are still checked against `asm.py` so the line count and
  syntax stay exact.
- Any candidate whose `total_words` exceeds `word_budget` (including 257
  words under a 256-word deployable budget) raises `WordBudgetExceededError`.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import classifier_study  # noqa: F401  (puts verification/ and firmware/tools/ on sys.path)
import asm  # type: ignore  # noqa: E402

DEPLOYABLE_MAX_WORDS = asm.WORD_COUNT  # 256 words (DR 0001)
LABEL_HEAD_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*")
VALID_MNEMONICS = frozenset(asm.OPCODES) | frozenset(asm.CTL_MNEMONICS)

TIE_MARKER = 0x80
EOF_TOKEN_MASK = 0x80


class WordBudgetExceededError(ValueError):
    """Raised when a model's code + table words exceed the allowed budget."""


@dataclass(frozen=True)
class SubStepSpec:
    """One exhaustive update sub-step inside an assembled firmware image.

    `section_name` names the `.cyclesec <section_name>` block in `asm_source`
    so `asm.py` itself resolves `start_addr` and `stop_addr = end_addr + 1`.
    `input_domain` and `state_domain` map variable names to non-empty tuples
    of every valid quantised integer value.
    """

    name: str
    section_name: str
    input_domain: Mapping[str, Tuple[int, ...]]
    state_domain: Mapping[str, Tuple[int, ...]]
    configure_machine: Callable[[object, Mapping[str, int], Mapping[str, int]], Tuple[int, int]]
    extract_machine: Callable[[object, Mapping[str, int], Mapping[str, int]], object]
    reference_step: Callable[[Mapping[str, int], Mapping[str, int]], object]
    max_step_cycles: int = 256


@dataclass(frozen=True)
class WordCount:
    code_words: int
    table_bytes: int
    table_words: int
    total_words: int
    budget_words: int
    deployable: bool
    count_kind: str
    budget_kind: str

    def to_dict(self) -> dict:
        return {
            "code_words": self.code_words,
            "table_bytes": self.table_bytes,
            "table_words": self.table_words,
            "total_words": self.total_words,
            "budget_words": self.budget_words,
            "deployable": self.deployable,
            "count_kind": self.count_kind,
            "budget_kind": self.budget_kind,
        }


@dataclass(frozen=True)
class FirmwareArtifact:
    asm_source: str
    table_bytes: bytes
    packed_table_words: Tuple[int, ...]
    image: Optional[Tuple[int, ...]]
    word_count: WordCount
    sections: Mapping[str, Tuple[int, int]]
    substeps: Tuple[SubStepSpec, ...] = ()

    def sha256(self) -> str:
        h = hashlib.sha256()
        h.update(self.asm_source.encode("utf-8"))
        h.update(b"\x00")
        h.update(self.table_bytes)
        return h.hexdigest()


def pack_table_words(table_bytes: bytes | bytearray | Sequence[int]) -> Tuple[int, ...]:
    """Pack 8-bit table entries two per 16-bit word `(hi << 8) | lo`, rounded up.

    An odd trailing byte sits in the high byte (`hi << 8`) with `0x00` in the
    low byte, matching DR 0012's `RCTL PM_DATA_HI` / `RCTL PM_DATA_LO` order.
    """
    raw = bytes(table_bytes)
    words = []
    for i in range(0, len(raw), 2):
        hi = raw[i]
        lo = raw[i + 1] if i + 1 < len(raw) else 0
        words.append(((hi & 0xFF) << 8) | (lo & 0xFF))
    return tuple(words)


def count_instruction_lines(asm_source: str) -> int:
    """Count instruction lines using `asm.py`'s exact comment/label/directive rules.

    Validates directives and mnemonics so malformed assembly is rejected even
    when `code_words > 256` prevents `asm.py` from assembling the full text.
    """
    count = 0
    open_section: Optional[str] = None
    seen_sections: set[str] = set()
    lines = asm_source.splitlines()
    for line_no, raw in enumerate(lines, start=1):
        line = raw.split(";", 1)[0].strip()
        if not line:
            continue
        while True:
            match = LABEL_HEAD_RE.match(line)
            if not match:
                break
            line = line[match.end():]
        if not line:
            continue
        if line.startswith("."):
            parts = line.split()
            directive = parts[0].lower()
            if directive == ".cyclesec":
                if open_section is not None:
                    raise asm.AsmError(line_no, ".cyclesec inside another .cyclesec")
                if len(parts) != 2 or not asm.IDENT_RE.match(parts[1]):
                    raise asm.AsmError(line_no, "usage: .cyclesec <name>")
                if parts[1] in seen_sections:
                    raise asm.AsmError(line_no, f"duplicate .cyclesec name {parts[1]!r}")
                open_section = parts[1]
            elif directive == ".endcyclesec":
                if open_section is None:
                    raise asm.AsmError(line_no, ".endcyclesec with no open .cyclesec")
                seen_sections.add(open_section)
                open_section = None
            else:
                raise asm.AsmError(line_no, f"unknown directive {parts[0]!r}")
            continue
        mnemonic = line.split(None, 1)[0].upper()
        if mnemonic not in VALID_MNEMONICS:
            raise asm.AsmError(line_no, f"unknown mnemonic {mnemonic!r}")
        count += 1
    if open_section is not None:
        raise asm.AsmError(len(lines), f".cyclesec {open_section!r} never closed")
    return count


def build_firmware(
    asm_source: str,
    table_bytes: bytes | bytearray | Sequence[int],
    *,
    word_budget: int,
    substeps: Sequence[SubStepSpec] = (),
) -> FirmwareArtifact:
    """Measure (or, above 256 words under an ablation budget, model) word count.

    Raises `WordBudgetExceededError` whenever `total_words > word_budget` or
    when `word_budget <= 256` and the program exceeds 256 words.
    """
    if isinstance(word_budget, bool) or not isinstance(word_budget, int) or word_budget < 1:
        raise ValueError(f"word_budget must be a positive integer, got {word_budget!r}")

    raw_table = bytes(table_bytes)
    packed = pack_table_words(raw_table)
    table_words = len(packed)
    line_code_words = count_instruction_lines(asm_source)
    budget_kind = "deployable" if word_budget <= DEPLOYABLE_MAX_WORDS else "modelled"

    if line_code_words <= DEPLOYABLE_MAX_WORDS:
        program = asm.assemble_text(asm_source)
        code_words = len(program.instructions)
        if code_words != line_code_words:
            raise AssertionError(
                f"line counter ({line_code_words}) disagreed with asm.py ({code_words})"
            )
        total_words = code_words + table_words
        if total_words > word_budget:
            raise WordBudgetExceededError(
                f"model needs {total_words} words ({code_words} code + {table_words} table), "
                f"exceeding word_budget={word_budget}"
            )
        if total_words <= DEPLOYABLE_MAX_WORDS:
            sections: Dict[str, Tuple[int, int]] = {
                sec.name: (sec.start_addr, sec.end_addr + 1) for sec in program.sections
            }
            wc = WordCount(
                code_words=code_words,
                table_bytes=len(raw_table),
                table_words=table_words,
                total_words=total_words,
                budget_words=word_budget,
                deployable=True,
                count_kind="measured",
                budget_kind=budget_kind,
            )
            return FirmwareArtifact(
                asm_source=asm_source,
                table_bytes=raw_table,
                packed_table_words=packed,
                image=tuple(program.words) + packed,
                word_count=wc,
                sections=sections,
                substeps=tuple(substeps),
            )
        # Fits code <= 256, but code + table > 256 under an ablation budget > 256.
        wc = WordCount(
            code_words=code_words,
            table_bytes=len(raw_table),
            table_words=table_words,
            total_words=total_words,
            budget_words=word_budget,
            deployable=False,
            count_kind="modelled",
            budget_kind=budget_kind,
        )
        return FirmwareArtifact(
            asm_source=asm_source,
            table_bytes=raw_table,
            packed_table_words=packed,
            image=None,
            word_count=wc,
            sections={},
            substeps=tuple(substeps),
        )

    # line_code_words > 256: asm.py rejects > 256 instructions.
    total_words = line_code_words + table_words
    if word_budget <= DEPLOYABLE_MAX_WORDS or total_words > word_budget:
        raise WordBudgetExceededError(
            f"model needs {total_words} words ({line_code_words} code + {table_words} table), "
            f"exceeding word_budget={word_budget}"
        )
    wc = WordCount(
        code_words=line_code_words,
        table_bytes=len(raw_table),
        table_words=table_words,
        total_words=total_words,
        budget_words=word_budget,
        deployable=False,
        count_kind="modelled",
        budget_kind=budget_kind,
    )
    return FirmwareArtifact(
        asm_source=asm_source,
        table_bytes=raw_table,
        packed_table_words=packed,
        image=None,
        word_count=wc,
        sections={},
        substeps=tuple(substeps),
    )


def _score_table_tail_lines(
    *,
    num_classes: int,
    num_tokens: int,
    max_score: int,
    sb_imm: int,
    tb_imm: int,
    sptr_imm: int,
    sstate_imm: int,
    scratch_words: int,
) -> List[str]:
    """Assembly tail shared by the plain and rule-enabled score-table renderers.

    Clamp, arbitrate, advance, commit and halt, then the scratch words.
    Expects the class index in R0 and the selected weight in R1.
    """
    lines = [
        f"        LDI   R2, {sb_imm}",
        "        ADD   R2, R0",
        "        WCTL  PM_ADDR, R2",
        "        RCTL  R3, PM_DATA_HI",
        "        RCTL  R3, PM_DATA_LO",
        "        ADD   R3, R1",
        "        LDI   R2, 0x80",
        "        MOV   R1, R3",
        "        AND   R1, R2",
        "        BZ    score_no_uf",
        "        LDI   R3, 0",
        "        JMP   score_clamped",
        "score_no_uf:",
        "        LDI   R2, 0x40",
        "        MOV   R1, R3",
        "        AND   R1, R2",
        "        BZ    score_clamped",
        f"        LDI   R3, {max_score}",
        "score_clamped:",
        f"        LDI   R2, {sb_imm}",
        "        ADD   R2, R0",
        "        WCTL  PM_ADDR, R2",
        "        LDI   R1, 0",
        "        WCTL  PM_DATA_HI, R1",
        "        WCTL  PM_DATA_LO, R3",
        ".endcyclesec",
        ".cyclesec substep_arb",
        "        MOV   R1, R0",
        "        SHF   R1, RIGHT",
        f"        LDI   R2, {tb_imm}",
        "        ADD   R1, R2",
        "        WCTL  PM_ADDR, R1",
        "        LDI   R2, 1",
        "        AND   R0, R2",
        "        RCTL  R1, PM_DATA_HI",
        "        RCTL  R2, PM_DATA_LO",
        "        BZ    pick_thresh_hi",
        "        MOV   R1, R2",
        "pick_thresh_hi:",
        "        MOV   R2, R3",
        "        SUB   R2, R1",
        "        LDI   R1, 0x80",
        "        AND   R2, R1",
        "        BNZ   arb_done",
        f"        LDI   R2, {sstate_imm}",
        "        WCTL  PM_ADDR, R2",
        "        RCTL  R0, PM_DATA_HI",
        "        RCTL  R1, PM_DATA_LO",
        "        OR    R1, R1",
        "        BNZ   arb_tie",
        "        LDI   R1, 1",
        "        ADD   R1, R0",
        "        JMP   arb_store",
        "arb_tie:",
        f"        LDI   R1, {TIE_MARKER}",
        "arb_store:",
        f"        LDI   R2, {sstate_imm}",
        "        WCTL  PM_ADDR, R2",
        "        WCTL  PM_DATA_HI, R0",
        "        WCTL  PM_DATA_LO, R1",
        ".endcyclesec",
        "arb_done:",
        ".cyclesec substep_advance",
        f"        LDI   R2, {sptr_imm}",
        "        WCTL  PM_ADDR, R2",
        "        RCTL  R1, PM_DATA_HI",
        "        RCTL  R0, PM_DATA_LO",
        f"        LDI   R2, {num_tokens // 2}",
        "        ADD   R1, R2",
    ]
    if num_tokens & 1:
        lines.extend([
            "        ADD   R1, R0",
            "        LDI   R2, 1",
            "        XOR   R0, R2",
        ])
    lines.extend([
        f"        LDI   R2, {sptr_imm}",
        "        WCTL  PM_ADDR, R2",
        "        WCTL  PM_DATA_HI, R1",
        "        WCTL  PM_DATA_LO, R0",
        "        RCTL  R0, PM_DATA_HI",
        "        RCTL  R1, PM_DATA_LO",
        "        LDI   R2, 1",
        "        ADD   R0, R2",
        f"        LDI   R2, {sstate_imm}",
        "        WCTL  PM_ADDR, R2",
        "        WCTL  PM_DATA_HI, R0",
        "        WCTL  PM_DATA_LO, R1",
        ".endcyclesec",
        f"        LDI   R2, {num_classes}",
        "        SUB   R0, R2",
        "        BNZ   class_loop",
        ".cyclesec substep_emit",
        f"        LDI   R2, {sstate_imm}",
        "        WCTL  PM_ADDR, R2",
        "        RCTL  R0, PM_DATA_HI",
        "        RCTL  R1, PM_DATA_LO",
        "        OR    R1, R1",
        "        BZ    no_commit",
        f"        LDI   R2, {TIE_MARKER}",
        "        AND   R2, R1",
        "        BNZ   no_commit",
        "        OUT   UO_OUT, R1",
        "        HALT",
        ".endcyclesec",
        "no_commit:",
        "        JMP   step_loop",
        "done:",
        "        HALT",
        "scratch:",
    ])
    lines.extend(["        NOP"] * scratch_words)
    return lines


def _render_score_table_asm(
    *,
    num_classes: int,
    num_tokens: int,
    init_score: int,
    max_score: int,
    scratch_base: int,
    table_base: int,
) -> str:
    """Render DR 0001 / DR 0012 ISA source for an integer score-table model."""
    scratch_ptr = scratch_base + num_classes
    scratch_state = scratch_base + num_classes + 1
    tb_imm = table_base & 0xFF
    tb_kq_imm = (table_base + (num_classes // 2)) & 0xFF
    sb_imm = scratch_base & 0xFF
    sptr_imm = scratch_ptr & 0xFF
    sstate_imm = scratch_state & 0xFF

    lines = [
        "; Generated integer score-table classifier firmware (issue #917).",
        "; Base DR 0001 ISA + DR 0012 program-memory table & scratch access.",
        "init:",
        "        LDI   R0, 0",
        "        OUT   UO_OUT, R0",
        f"        LDI   R0, {sb_imm}",
        "        WCTL  PM_ADDR, R0",
        "        LDI   R1, 0",
        "        WCTL  PM_DATA_HI, R1",
        f"        LDI   R2, {num_classes}",
        "        LDI   R3, 1",
        "init_loop:",
        f"        LDI   R0, {init_score}",
        "        WCTL  PM_DATA_LO, R0",
        "        SUB   R2, R3",
        "        BNZ   init_loop",
        "step_loop:",
        "        IN    R0, UI_IN",
        f"        LDI   R1, {EOF_TOKEN_MASK}",
        "        AND   R1, R0",
        "        BNZ   done",
        "        MOV   R1, R0",
        "        SHF   R1, RIGHT",
        "        LDI   R2, 1",
        "        AND   R0, R2",
        f"        LDI   R2, {tb_kq_imm}",
        "        ADD   R1, R2",
    ]
    if num_classes & 1:
        lines.extend([
            "        ADD   R1, R0",
            "        LDI   R2, 1",
            "        XOR   R0, R2",
        ])
    lines.extend([
        f"        LDI   R3, {sptr_imm}",
        "        WCTL  PM_ADDR, R3",
        "        WCTL  PM_DATA_HI, R1",
        "        WCTL  PM_DATA_LO, R0",
        "        LDI   R0, 0",
        "        WCTL  PM_DATA_HI, R0",
        "        WCTL  PM_DATA_LO, R0",
        "class_loop:",
        ".cyclesec substep_score",
        f"        LDI   R2, {sptr_imm}",
        "        WCTL  PM_ADDR, R2",
        "        RCTL  R1, PM_DATA_HI",
        "        RCTL  R0, PM_DATA_LO",
        "        RCTL  R3, PM_DATA_HI",
        "        WCTL  PM_ADDR, R1",
        "        LDI   R2, 1",
        "        AND   R0, R2",
        "        RCTL  R1, PM_DATA_HI",
        "        RCTL  R2, PM_DATA_LO",
        "        BZ    pick_weight_hi",
        "        MOV   R1, R2",
        "pick_weight_hi:",
        "        MOV   R0, R3",
    ])
    lines.extend(_score_table_tail_lines(
        num_classes=num_classes,
        num_tokens=num_tokens,
        max_score=max_score,
        sb_imm=sb_imm,
        tb_imm=tb_imm,
        sptr_imm=sptr_imm,
        sstate_imm=sstate_imm,
        scratch_words=num_classes + 2,
    ))
    return "\n".join(lines) + "\n"


def score_table_code_words(num_classes: int, num_tokens: int) -> int:
    """Exact code-word footprint (including scratch NOP words) for `(K, M)`."""
    probe = _render_score_table_asm(
        num_classes=num_classes,
        num_tokens=num_tokens,
        init_score=16,
        max_score=63,
        scratch_base=0,
        table_base=0,
    )
    return count_instruction_lines(probe)


def check_score_table_shape(
    num_classes: int, num_tokens: int, weights: Sequence[Sequence[float]]
) -> None:
    """Require one row per declared class and one cell per declared token."""
    if num_classes < 1 or num_tokens < 1:
        raise ValueError("num_classes and num_tokens must both be positive")
    if len(weights) != num_classes or any(len(row) != num_tokens for row in weights):
        raise ValueError("weights shape mismatch")


def check_score_domain(init_score: int, max_score: int) -> None:
    """Require the complete six-bit score range used by firmware and rule proofs."""
    if type(max_score) is not int or max_score != 63:
        raise ValueError("score-table firmware requires integer max_score == 63")
    if type(init_score) is not int or not 0 <= init_score <= max_score:
        raise ValueError(f"init_score must be an integer in 0..{max_score}, got {init_score}")


def generate_score_table_firmware(
    *,
    num_classes: int,
    num_tokens: int,
    init_score: int,
    max_score: int,
    thresholds: Sequence[int],
    weights: Sequence[Sequence[int]],
    word_budget: int,
) -> FirmwareArtifact:
    """Build firmware, packed table words, and exhaustive sub-step specs for a score table."""
    if not 1 <= num_classes <= 8:
        raise ValueError(f"num_classes must be in 1..8, got {num_classes}")
    if not 1 <= num_tokens <= 127:
        raise ValueError(f"num_tokens must be in 1..127, got {num_tokens}")
    check_score_domain(init_score, max_score)
    if len(thresholds) != num_classes:
        raise ValueError("thresholds length mismatch")
    check_score_table_shape(num_classes, num_tokens, weights)

    table = bytearray()
    for t in thresholds:
        if not 1 <= t <= max_score:
            raise ValueError(f"threshold {t} outside 1..{max_score}")
        table.append(t & 0xFF)
    for row in weights:
        for d in row:
            if not -32 <= d <= 31:
                raise ValueError(f"delta {d} outside -32..31")
            table.append(d & 0xFF)

    code_words = score_table_code_words(num_classes, num_tokens)
    scratch_words = num_classes + 2
    scratch_base = code_words - scratch_words
    table_base = code_words
    scratch_ptr = scratch_base + num_classes
    scratch_state = scratch_base + num_classes + 1

    asm_source = _render_score_table_asm(
        num_classes=num_classes,
        num_tokens=num_tokens,
        init_score=init_score,
        max_score=max_score,
        scratch_base=scratch_base,
        table_base=table_base,
    )

    weights_tup = tuple(tuple(int(d) for d in row) for row in weights)

    def byte_ptr_for(c: int, tok: int) -> Tuple[int, int]:
        byte_off = num_classes + c * num_tokens + tok
        return table_base + (byte_off >> 1), byte_off & 1

    # Score accumulation + saturation clamp over (tok, c, score).
    def cfg_score(m, inp, st):
        w_addr, w_par = byte_ptr_for(st["c"], inp["tok"])
        m.pm[scratch_ptr] = ((w_addr & 0xFF) << 8) | (w_par & 0xFF)
        m.pm[scratch_state] = ((st["c"] & 0xFF) << 8)
        m.pm[scratch_base + st["c"]] = st["score"] & 0xFF
        return (0, 0)

    def ext_score(m, _inp, st):
        c = st["c"]
        return (m.pm[scratch_base + c] & 0xFF, m.regs[0], m.regs[3])

    def ref_score(inp, st):
        c = st["c"]
        raw = st["score"] + weights_tup[c][inp["tok"]]
        clamped = 0 if raw < 0 else (max_score if raw > max_score else raw)
        return (clamped, c, clamped)

    substeps = (
        SubStepSpec(
            name="score_update",
            section_name="substep_score",
            input_domain={"tok": tuple(range(num_tokens))},
            state_domain={
                "c": tuple(range(num_classes)),
                "score": tuple(range(max_score + 1)),
            },
            configure_machine=cfg_score,
            extract_machine=ext_score,
            reference_step=ref_score,
        ),
        *_score_table_tail_substeps(
            num_classes=num_classes,
            num_tokens=num_tokens,
            max_score=max_score,
            thresholds=thresholds,
            scratch_ptr=scratch_ptr,
            scratch_state=scratch_state,
            byte_ptr_for=byte_ptr_for,
        ),
    )

    return build_firmware(asm_source, bytes(table), word_budget=word_budget, substeps=substeps)


def _score_table_tail_substeps(
    *,
    num_classes: int,
    num_tokens: int,
    max_score: int,
    thresholds: Sequence[int],
    scratch_ptr: int,
    scratch_state: int,
    byte_ptr_for: Callable[[int, int], Tuple[int, int]],
) -> Tuple[SubStepSpec, ...]:
    """Build the arbitration, pointer advance and verdict proofs for both exporters."""
    thresholds_tup = tuple(int(t) for t in thresholds)
    winner_domain = tuple(range(0, num_classes + 1)) + (TIE_MARKER,)

    # Threshold comparison + tie arbitration over (new_score, c, prev_winner).
    def cfg_arb(m, inp, st):
        c = st["c"]
        m.regs[0] = c
        m.regs[3] = inp["new_score"]
        m.pm[scratch_state] = ((c & 0xFF) << 8) | (st["prev_winner"] & 0xFF)
        return (0, 0)

    def ext_arb(m, _inp, _st):
        word = m.pm[scratch_state]
        return ((word >> 8) & 0xFF, word & 0xFF)

    def ref_arb(inp, st):
        c = st["c"]
        prev = st["prev_winner"]
        if inp["new_score"] >= thresholds_tup[c]:
            nxt = (c + 1) if prev == 0 else TIE_MARKER
        else:
            nxt = prev
        return (c, nxt)

    # Packed byte-pointer and class-index advance over (tok, c).
    def cfg_adv(m, inp, st):
        w_addr, w_par = byte_ptr_for(st["c"], inp["tok"])
        m.pm[scratch_ptr] = ((w_addr & 0xFF) << 8) | (w_par & 0xFF)
        m.pm[scratch_state] = ((st["c"] & 0xFF) << 8) | 0x01
        return (0, 0)

    def ext_adv(m, _inp, _st):
        ptr_w = m.pm[scratch_ptr]
        st_w = m.pm[scratch_state]
        return ((ptr_w >> 8) & 0xFF, ptr_w & 0xFF, (st_w >> 8) & 0xFF, st_w & 0xFF)

    def ref_adv(inp, st):
        next_addr, next_par = byte_ptr_for(st["c"] + 1, inp["tok"])
        return (next_addr & 0xFF, next_par & 0xFF, (st["c"] + 1) & 0xFF, 0x01)

    # Verdict emission / early commit over (winner).
    def cfg_emit(m, _inp, st):
        m.uo = 0
        m.pm[scratch_state] = st["winner"] & 0xFF
        return (0, 0)

    def ext_emit(m, _inp, _st):
        return (bool(m.halted), m.row.uo_out)

    def ref_emit(_inp, st):
        w = st["winner"]
        if 1 <= w <= num_classes:
            return (True, w)
        return (False, 0)

    return (
        SubStepSpec(
            name="threshold_arbitrate",
            section_name="substep_arb",
            input_domain={"new_score": tuple(range(max_score + 1))},
            state_domain={
                "c": tuple(range(num_classes)),
                "prev_winner": winner_domain,
            },
            configure_machine=cfg_arb,
            extract_machine=ext_arb,
            reference_step=ref_arb,
        ),
        SubStepSpec(
            name="pointer_advance",
            section_name="substep_advance",
            input_domain={"tok": tuple(range(num_tokens))},
            state_domain={"c": tuple(range(num_classes))},
            configure_machine=cfg_adv,
            extract_machine=ext_adv,
            reference_step=ref_adv,
        ),
        SubStepSpec(
            name="emit_verdict",
            section_name="substep_emit",
            input_domain={"tick": (0,)},
            state_domain={"winner": winner_domain},
            configure_machine=cfg_emit,
            extract_machine=ext_emit,
            reference_step=ref_emit,
        ),
    )
