"""Compact score-table kernel for the #910 pilot (DR 0001 / DR 0012 ISA).

``export.generate_score_table_firmware`` needs 139 code words for five classes,
so it cannot fit a 128-word budget. This kernel loops over the classes and every
pilot arm uses it unchanged: the arms differ only in the table values, the
layout and the threshold.

Semantics (host model ``KernelModel``; firmware matches it):

* one token per edge, at most ``MAX_OBSERVATIONS``;
* each class score starts at 16, adds its delta and saturates to 0..63;
* after a token, if any score is >= the (shared) threshold the engine commits
  and halts; if several cross together the highest class index wins (this
  differs from ``export``'s tie rule, which commits nothing).

Words = code (including the six mutable scratch words) + one word per table
cell, delta in the high byte.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

from . import compress, equivalence, export
from .harness import ExportedIntegerModel
from verification.reference_models import isa

NUM_CLASSES = 5
INIT_SCORE = 16
MAX_SCORE = 63
MAX_OBSERVATIONS = 64
EOF_TOKEN = 0x80
SCHEMA = compress.PROTOCOL_SCHEMA


def _source(scratch: int, table: int, threshold: int) -> str:
    winner = scratch + NUM_CLASSES
    lines = [
        "        LDI   R0, 0",
        "        OUT   UO_OUT, R0",
        f"        LDI   R0, {scratch}",
        "        WCTL  PM_ADDR, R0",
        "        LDI   R1, 0",
        "        WCTL  PM_DATA_HI, R1",
        f"        LDI   R2, {INIT_SCORE}",
    ]
    # Scores live in the high byte. PM_DATA_LO commits and post-increments.
    lines += ["        WCTL  PM_DATA_HI, R2"]
    lines += ["        WCTL  PM_DATA_LO, R2"] * NUM_CLASSES
    lines += [
        "        WCTL  PM_DATA_HI, R1",
        "        WCTL  PM_DATA_LO, R1",
        "step:",
        "        IN    R0, UI_IN",
        f"        LDI   R1, {EOF_TOKEN}",
        "        AND   R1, R0",
        "        BNZ   done",
        ".cyclesec pointer",
        "        MOV   R1, R0",
        "        SHF   R1, LEFT",
        "        SHF   R1, LEFT",
        "        ADD   R1, R0",
        f"        LDI   R0, {table}",
        "        ADD   R1, R0",
        "        LDI   R2, 0",
        ".endcyclesec",
        "class_loop:",
        "        WCTL  PM_ADDR, R1",
        "        RCTL  R0, PM_DATA_HI",
        f"        LDI   R3, {scratch}",
        "        ADD   R3, R2",
        "        WCTL  PM_ADDR, R3",
        "        RCTL  R3, PM_DATA_HI",
        ".cyclesec score",
        "        ADD   R3, R0",
        "        LDI   R0, 0x80",
        "        AND   R0, R3",
        "        BZ    no_underflow",
        "        LDI   R3, 0",
        "        JMP   store",
        "no_underflow:",
        "        LDI   R0, 0x40",
        "        AND   R0, R3",
        "        BZ    store",
        f"        LDI   R3, {MAX_SCORE}",
        "store:",
        "        WCTL  PM_DATA_HI, R3",
        "        WCTL  PM_DATA_LO, R3",
        ".endcyclesec",
        ".cyclesec arbitrate",
        f"        LDI   R0, {threshold}",
        "        SUB   R3, R0",
        "        LDI   R0, 0x80",
        "        AND   R3, R0",
        "        BNZ   next",
        "        MOV   R0, R2",
        "        LDI   R3, 1",
        "        ADD   R0, R3",
        f"        LDI   R3, {winner}",
        "        WCTL  PM_ADDR, R3",
        "        WCTL  PM_DATA_HI, R0",
        "        WCTL  PM_DATA_LO, R0",
        ".endcyclesec",
        "next:",
        "        LDI   R0, 1",
        "        ADD   R1, R0",
        "        ADD   R2, R0",
        f"        LDI   R0, {NUM_CLASSES}",
        "        MOV   R3, R2",
        "        SUB   R3, R0",
        "        BNZ   class_loop",
        f"        LDI   R3, {winner}",
        "        WCTL  PM_ADDR, R3",
        "        RCTL  R0, PM_DATA_HI",
        "        OR    R0, R0",
        "        BZ    step",
        "        OUT   UO_OUT, R0",
        "done:",
        "        HALT",
        "scratch:",
    ]
    lines += ["        NOP"] * (NUM_CLASSES + 1)
    return "\n".join(lines) + "\n"


CODE_WORDS = export.count_instruction_lines(_source(0, 0, 1))


def max_tokens(word_budget: int) -> int:
    return (word_budget - CODE_WORDS) // NUM_CLASSES


def step_scores(scores, deltas, threshold: int) -> int:
    """Update `scores` in place; return the 1-based winner or 0."""
    winner = 0
    for c in range(NUM_CLASSES):
        s = scores[c] + deltas[c]
        scores[c] = s = 0 if s < 0 else (MAX_SCORE if s > MAX_SCORE else s)
        if s >= threshold:
            winner = c + 1
    return winner


@dataclass(frozen=True)
class KernelModel(ExportedIntegerModel):
    classes: Tuple[str, ...]
    layout: Tuple[int, ...]
    threshold: int
    columns: Tuple[Tuple[int, ...], ...]  # columns[token][class]

    def __post_init__(self):
        if len(self.classes) != NUM_CLASSES:
            raise ValueError("the kernel is built for five classes")
        if len(self.columns) != SCHEMA.num_tokens(self.layout):
            raise ValueError("table does not match the layout")
        if not 1 <= self.threshold <= MAX_SCORE:
            raise ValueError("threshold outside 1..63")
        if any(len(col) != NUM_CLASSES or not all(-32 <= d <= 31 for d in col) for col in self.columns):
            raise ValueError("delta outside -32..31")

    def to_dict(self) -> dict:
        return {
            "classes": list(self.classes),
            "layout": list(self.layout),
            "threshold": self.threshold,
            "columns": [list(c) for c in self.columns],
        }

    def classify_tokens(self, stream) -> Tuple[Optional[str], Optional[int]]:
        scores = [INIT_SCORE] * NUM_CLASSES
        for token, t_ns in stream[:MAX_OBSERVATIONS]:
            winner = step_scores(scores, self.columns[token], self.threshold)
            if winner:
                return self.classes[winner - 1], t_ns
        return None, None

    def tokens(self, waveform):
        return SCHEMA.extract_token_stream(waveform, self.layout, max_observations=MAX_OBSERVATIONS)

    def classify(self, waveform) -> Tuple[Optional[str], Optional[int]]:
        return self.classify_tokens(self.tokens(waveform))

    def build_firmware(self, word_budget: int) -> export.FirmwareArtifact:
        table = bytearray()
        for column in self.columns:
            for delta in column:
                table += bytes((delta & 0xFF, 0))  # one cell per word
        scratch = CODE_WORDS - (NUM_CLASSES + 1)
        source = _source(scratch, CODE_WORDS, self.threshold)
        return export.build_firmware(
            source, bytes(table), word_budget=word_budget, substeps=self._substeps(scratch)
        )

    def _substeps(self, scratch: int):
        winner_addr = scratch + NUM_CLASSES
        threshold = self.threshold
        deltas = tuple(sorted({d for col in self.columns for d in col}))

        def cfg_pointer(m, inp, _st):
            m.regs[0] = inp["token"]
            return 0, 0

        def cfg_score(m, inp, st):
            m.regs[0] = inp["delta"] & 0xFF
            m.regs[3] = st["score"]
            m.pm_addr = scratch
            return 0, 0

        def cfg_arb(m, inp, st):
            m.regs[2] = inp["c"]
            m.regs[3] = inp["score"]
            m.pm[winner_addr] = st["winner"] << 8 | st["winner"]
            return 0, 0

        return (
            export.SubStepSpec(
                "pointer", "pointer",
                {"token": tuple(range(len(self.columns)))}, {"tick": (0,)},
                cfg_pointer,
                lambda m, i, s: (m.regs[1], m.regs[2]),
                lambda i, s: (CODE_WORDS + NUM_CLASSES * i["token"], 0),
            ),
            export.SubStepSpec(
                "score_update", "score",
                {"delta": deltas}, {"score": tuple(range(MAX_SCORE + 1))},
                cfg_score,
                lambda m, i, s: (m.pm[scratch] >> 8, m.regs[3]),
                lambda i, s: (min(63, max(0, s["score"] + i["delta"])),) * 2,
            ),
            export.SubStepSpec(
                "arbitrate", "arbitrate",
                {"score": tuple(range(MAX_SCORE + 1)), "c": tuple(range(NUM_CLASSES))},
                {"winner": tuple(range(NUM_CLASSES + 1))},
                cfg_arb,
                lambda m, i, s: m.pm[winner_addr] >> 8,
                lambda i, s: i["c"] + 1 if i["score"] >= threshold else s["winner"],
            ),
        )

    def verify_substeps(self, word_budget: int) -> int:
        """Exhaustive sub-step check on isa.py; returns the combinations checked."""
        return equivalence.check_equivalence(self.build_firmware(word_budget)).combinations_checked

    def run_image(self, firmware, waveform, max_edges: int = 200_000) -> Optional[str]:
        """Run the whole image from reset to HALT, feeding one token per `IN`."""
        stream = self.tokens(waveform)
        in_word = isa.encode("IN", rd=0, port=isa.PORT_UI_IN)
        in_addr = firmware.image.index(in_word)
        m = isa.Machine(firmware.image)
        fed = 0
        while not m.halted:
            if m.edge >= max_edges:
                raise isa.ModelError("kernel did not halt")
            value = EOF_TOKEN
            if m.primed and m._remaining == 0 and m.pc == in_addr and fed < len(stream):
                value = stream[fed][0]
                fed += 1
            m.step(ui_in=value, uio_in=0)
        code = m.row.uo_out
        return self.classes[code - 1] if code else None
