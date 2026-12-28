#!/usr/bin/env python3
"""Phase 1 large model, modular compression steps, verified rules, and distillation (#918).

Builds directly on the `#917` study harness (`harness.py`, `export.py`,
`equivalence.py`) without duplicating split generation, word counting, contest
fencing, or `isa.py::Machine` step verification:

1. `LargeModelMethod` / `LargeClassifierModel`: unconstrained multi-unit model
   trained via `TuningTracker` on `TrainSplits` (`train` and `validation` only;
   never `test` or `#869`'s held-out contest sets) using only unlabelled
   `waveform` inputs, establishing the validation ceiling score.
2. Modular compression steps (`prune_inputs`, `prune_units`, `apply_rules`,
   `quantise`, `repair`) that can each be switched on and off independently in
   `CompressionConfig` or via `--disable-step`.
3. Reproducible step-by-step log (`step_log.json`) keeping pre-export model
   size (`param_count`, `param_bits`) in separate fields/columns from measured
   `firmware/tools/asm.py` instruction words (`measured_total_words` once
   exportable), and logging validation-split scores only.
4. Exhaustive enumeration rule verifier (`verify_rule_by_enumeration`) proving
   whether each rule is `"exact"` (0 disagreements across every quantised input
   and state of the replaced sub-computation) or `"approximate"` (recording the
   validation disagreement rate, e.g. when wire glitches break a protocol
   heuristic).
5. Shared `CompressionRule` interface (`DirectWithRulesMethod`) giving the
   direct-trained control arm the exact same rules with assembled rule
   instructions counted in its `word_budget`.
6. `DistilledScoreTableMethod` training a budget-compliant integer score table
   on the large model's soft outputs on `splits.train` only.

Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import classifier_study  # noqa: F401
from classifier_study import equivalence, export, harness  # noqa: E402
from reference_models import isa  # noqa: E402

STEP_LOG_FORMAT = "classifier-compression-step-log 1"
RULE_MANIFEST_FORMAT = "classifier-compression-rules 1"
ALL_STEPS: Tuple[str, ...] = (
    "prune_inputs",
    "prune_units",
    "apply_rules",
    "quantise",
    "repair",
)
DEFAULT_PHASE1_SEED = 918_001
COMMITTED_STEP_LOG_PATH = Path(__file__).resolve().with_name("phase1_step_log.json")
COMMITTED_RULES_PATH = Path(__file__).resolve().with_name("phase1_rules.json")


# ------------------------------------------------ task feature schemas


@dataclass(frozen=True)
class InputFeatureSpec:
    """One discrete power-of-two input feature extracted per step from `waveform`."""

    name: str
    radix: int
    bits: int
    description: str


@dataclass(frozen=True)
class FeatureSchema:
    """Task-specific discrete step-feature layout with bit-clean subset projection."""

    task: str
    features: Tuple[InputFeatureSpec, ...]

    @property
    def num_features(self) -> int:
        return len(self.features)

    @property
    def all_indices(self) -> Tuple[int, ...]:
        return tuple(range(len(self.features)))

    def feature_index(self, name: str) -> int:
        for idx, spec in enumerate(self.features):
            if spec.name == name:
                return idx
        raise KeyError(f"unknown feature {name!r} for task {self.task!r}")

    def num_tokens(self, active_indices: Sequence[int]) -> int:
        prod = 1
        for idx in active_indices:
            prod *= self.features[idx].radix
        return prod

    def encode_token(
        self,
        feat_values: Tuple[int, ...],
        active_indices: Sequence[int],
    ) -> int:
        tok = 0
        for idx in active_indices:
            spec = self.features[idx]
            tok = (tok << spec.bits) | (feat_values[idx] & (spec.radix - 1))
        return tok

    def decode_token(
        self,
        tok: int,
        active_indices: Sequence[int],
    ) -> Dict[int, int]:
        out: Dict[int, int] = {}
        rem = tok
        for idx in reversed(tuple(active_indices)):
            spec = self.features[idx]
            out[idx] = rem & (spec.radix - 1)
            rem >>= spec.bits
        return out

    def project_feature_conditions(
        self,
        feature_equals: Sequence[Tuple[str, int]],
        active_indices: Sequence[int],
    ) -> Optional[Tuple[int, int]]:
        """Project `(feature_name == value)` pairs onto `(mask, match)` over `active_indices`.

        Returns `None` if a cited feature was pruned out of `active_indices`.
        """
        active_tuple = tuple(active_indices)
        active_set = set(active_tuple)
        cond_by_idx: Dict[int, int] = {}
        for fname, val in feature_equals:
            fidx = self.feature_index(fname)
            if fidx not in active_set:
                return None
            spec = self.features[fidx]
            if not 0 <= val < spec.radix:
                raise ValueError(f"feature {fname!r} value {val} outside 0..{spec.radix - 1}")
            cond_by_idx[fidx] = val

        mask = 0
        match = 0
        for idx in active_tuple:
            spec = self.features[idx]
            mask <<= spec.bits
            match <<= spec.bits
            if idx in cond_by_idx:
                mask |= spec.radix - 1
                match |= cond_by_idx[idx]
        return mask, match

    def extract_feature_stream(
        self,
        waveform: object,
        max_observations: int = 64,
    ) -> List[Tuple[Tuple[int, ...], int]]:
        """Extract `((f_0, ..., f_{F-1}), time_ns)` steps from an unlabelled `waveform`."""
        if isinstance(waveform, harness.SequenceWaveform):
            out_seq: List[Tuple[Tuple[int, ...], int]] = []
            levels = max(2, int(waveform.levels))
            prev_vals: Optional[Tuple[int, ...]] = None
            spike_thresh = max(2, levels // 3)
            for step_idx, values in enumerate(waveform.steps[:max_observations]):
                v0 = int(values[0]) if len(values) >= 1 else 0
                v1 = int(values[1]) if len(values) >= 2 else 0
                v2 = int(values[2]) if len(values) >= 3 else 0
                ch0_band = min(3, max(0, (v0 * 4) // levels))
                ch1_high = min(1, max(0, (v1 * 2) // levels))
                if prev_vals is None:
                    motion_spike = 0
                else:
                    l1_jump = sum(
                        abs(int(a) - int(b)) for a, b in zip(values[:3], prev_vals[:3])
                    )
                    motion_spike = 1 if l1_jump >= spike_thresh else 0
                prev_vals = tuple(int(x) for x in values[:3])
                ch2_lsb = v2 & 1
                t_ns = (step_idx + 1) * waveform.sample_period_ns
                out_seq.append(((ch0_band, ch1_high, motion_spike, ch2_lsb), t_ns))
            return out_seq

        # Protocol `contest_traces.Waveform` (wires only, no labels or metadata).
        wires = getattr(waveform, "wires", ())
        merged: List[Tuple[int, int]] = []
        for w_idx, wire in enumerate(wires):
            for t_ns, _level in wire.edges:
                merged.append((int(t_ns), w_idx))
        if not merged:
            return []
        merged.sort()
        if len(merged) == 1:
            t0, w0 = merged[0]
            return [((0, 0, 0, w0 & 1), t0)]

        active_mask = 1 << merged[0][1]
        prev_t = merged[0][0]
        prev_dt: Optional[int] = None
        out_proto: List[Tuple[Tuple[int, ...], int]] = []
        for t_ns, w_idx in merged[1 : max_observations + 1]:
            active_mask |= 1 << w_idx
            dt = max(1, t_ns - prev_t)
            prev_t = t_ns
            if dt < 350:
                pulse_band = 0
            elif dt < 1_600:
                pulse_band = 1
            elif dt < 12_000:
                pulse_band = 2
            else:
                pulse_band = 3
            multi_wire = 1 if (active_mask & (active_mask - 1)) != 0 else 0
            if prev_dt is None:
                asym_jump = 0
            else:
                asym_jump = 1 if (dt >= 2 * prev_dt or prev_dt >= 2 * dt) else 0
            prev_dt = dt
            wire_slot_lsb = w_idx & 1
            out_proto.append(((pulse_band, multi_wire, asym_jump, wire_slot_lsb), t_ns))
        return out_proto

    def extract_token_stream(
        self,
        waveform: object,
        active_indices: Sequence[int],
        max_observations: int = 64,
    ) -> List[Tuple[int, int]]:
        raw_steps = self.extract_feature_stream(waveform, max_observations=max_observations)
        return [
            (self.encode_token(feats, active_indices), t_ns)
            for feats, t_ns in raw_steps
        ]


PROTOCOL_SCHEMA = FeatureSchema(
    task=harness.PROTOCOLS_TASK,
    features=(
        InputFeatureSpec("pulse_band", 4, 2, "4-band inter-edge pulse width (<350ns..>=12us)"),
        InputFeatureSpec("multi_wire", 2, 1, "1 once >=2 wires have transitioned"),
        InputFeatureSpec("asym_jump", 2, 1, "1 when adjacent pulse widths differ by >=2x"),
        InputFeatureSpec("wire_slot_lsb", 2, 1, "LSB of logical wire index carrying the edge"),
    ),
)


def schema_for_task(task: str) -> FeatureSchema:
    if task == harness.PROTOCOLS_TASK:
        return PROTOCOL_SCHEMA
    return FeatureSchema(
        task=task,
        features=(
            InputFeatureSpec("ch0_band", 4, 2, "Quartile of channel 0"),
            InputFeatureSpec("ch1_high", 2, 1, "Upper-half indicator of channel 1"),
            InputFeatureSpec("motion_spike", 2, 1, "Step-to-step multi-channel L1 jump indicator"),
            InputFeatureSpec("ch2_lsb", 2, 1, "Fine LSB parity of channel 2"),
        ),
    )


# ------------------------------------------- rules & ISA rule firmware


@dataclass(frozen=True)
class CompressionRule:
    """Task-agnostic step rule shared by compressed and direct-control arms."""

    name: str
    kind: str  # "skip_step" | "remap_token" | "override_delta"
    description: str
    replaced_part: str
    source: str = "task"  # "task" | "extracted"
    feature_equals: Tuple[Tuple[str, int], ...] = ()
    mask: Optional[int] = None
    match: Optional[int] = None
    target_token: int = 0
    class_name: Optional[str] = None
    delta_value: int = 0
    token_layout: Optional[Tuple[int, ...]] = None

    def __post_init__(self):
        if self.kind not in ("skip_step", "remap_token", "override_delta"):
            raise ValueError(f"unsupported rule kind {self.kind!r}")
        if self.kind == "override_delta" and not -32 <= self.delta_value <= 31:
            raise ValueError(f"override_delta value {self.delta_value} outside -32..31")

    def bind_layout(self, active_indices: Sequence[int]) -> "CompressionRule":
        """Raw masks and remap destinations refer to positions in the originating token."""
        if self.token_layout is None and (not self.feature_equals or self.kind == "remap_token"):
            return replace(self, token_layout=tuple(active_indices))
        return self

    def _token_condition(
        self,
        schema: FeatureSchema,
        active_indices: Sequence[int],
    ) -> Tuple[Optional[Tuple[int, int]], Optional[str]]:
        """Return `((mask, match), None)`, or `(None, reason)` if not expressible."""
        if self.token_layout is not None and tuple(active_indices) != self.token_layout:
            return None, f"requires originating token layout {self.token_layout}"
        cap = max(0, schema.num_tokens(active_indices) - 1)
        if self.kind == "remap_token" and not 0 <= self.target_token <= cap:
            return None, f"target lies outside the {cap + 1}-token layout"
        if self.feature_equals:
            proj = schema.project_feature_conditions(self.feature_equals, active_indices)
            if proj is None:
                active = {schema.features[i].name for i in active_indices}
                pruned = [n for n, _v in self.feature_equals if n not in active]
                return None, f"cites feature(s) pruned from the active inputs: {', '.join(pruned)}"
            return proj, None
        if self.mask is None or self.match is None:
            raise ValueError(f"rule {self.name!r} requires feature_equals or (mask, match)")
        mask_val = int(self.mask)
        match_val = int(self.match) & int(self.mask)
        if mask_val & ~cap:
            return None, f"token condition lies outside the {cap + 1}-token layout"
        return (mask_val, match_val), None

    def drop_reason(
        self,
        schema: FeatureSchema,
        active_indices: Sequence[int],
        classes: Sequence[str],
    ) -> Optional[str]:
        """Why this rule cannot run on this layout, or `None` if it can."""
        _cond, reason = self._token_condition(schema, active_indices)
        if reason is None and self.kind == "override_delta" and self.class_name not in classes:
            return f"class {self.class_name!r} is not one of the task classes"
        return reason

    def resolve(
        self,
        schema: FeatureSchema,
        active_indices: Sequence[int],
        classes: Sequence[str],
    ) -> Optional["ResolvedRule"]:
        """Bind to a token layout; `None` (never a substitute condition) if impossible."""
        if self.drop_reason(schema, active_indices, classes) is not None:
            return None
        (mask_val, match_val), _reason = self._token_condition(schema, active_indices)

        cls_idx = 0
        if self.kind == "override_delta":
            cls_idx = list(classes).index(self.class_name)

        return ResolvedRule(
            name=self.name,
            kind=self.kind,
            mask=mask_val,
            match=match_val,
            target_token=self.target_token,
            class_index=cls_idx,
            delta_value=int(self.delta_value),
        )

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "kind": self.kind,
            "description": self.description,
            "replaced_part": self.replaced_part,
            "source": self.source,
            "feature_equals": [[k, v] for k, v in self.feature_equals],
            "token_layout": list(self.token_layout) if self.token_layout is not None else None,
            "mask": self.mask,
            "match": self.match,
            "target_token": self.target_token,
            "class_name": self.class_name,
            "delta_value": self.delta_value,
        }


@dataclass(frozen=True)
class ResolvedRule:
    """Concrete integer rule bound to a specific `(num_tokens, num_classes)` layout."""

    name: str
    kind: str
    mask: int
    match: int
    target_token: int = 0
    class_index: int = 0
    delta_value: int = 0


def apply_token_rules(
    raw_tok: int,
    rules: Sequence[ResolvedRule],
) -> Tuple[bool, int]:
    """Execute `skip_step` and `remap_token` rules sequentially, matching ISA assembly."""
    tok = raw_tok
    for r in rules:
        if r.kind == "skip_step":
            if (tok & r.mask) == r.match:
                return True, tok
        elif r.kind == "remap_token":
            if (tok & r.mask) == r.match:
                tok = r.target_token
    return False, tok


def apply_delta_override_rules(
    eff_tok: int,
    class_idx: int,
    base_delta: int,
    rules: Sequence[ResolvedRule],
) -> int:
    """Execute `override_delta` rules sequentially for `(eff_tok, class_idx)`."""
    delta = base_delta
    for r in rules:
        if r.kind == "override_delta" and r.class_index == class_idx:
            if (eff_tok & r.mask) == r.match:
                delta = r.delta_value
    return delta


def default_rules_for_task(
    task: str,
    classes: Sequence[str],
) -> Tuple[CompressionRule, ...]:
    """Task-supplied domain rules (no protocol assumption in the pipeline)."""
    cls_set = set(classes)
    if task == harness.PROTOCOLS_TASK:
        out: List[CompressionRule] = []
        if "i2c" in cls_set:
            out.append(
                CompressionRule(
                    name="i2c_sub350ns_pulse_penalty",
                    kind="override_delta",
                    description=(
                        "Sub-350 ns pulse (pulse_band==0) is shorter than nominal I2C "
                        "Fast-mode t_LOW (1,250 ns); penalise i2c score by -15 "
                        "(approximate because channel glitches can trigger short pulses)."
                    ),
                    replaced_part="score_delta_subtable[class=i2c, pulse_band==0]",
                    source="task",
                    feature_equals=(("pulse_band", 0),),
                    class_name="i2c",
                    delta_value=-15,
                )
            )
        return tuple(out)

    # Second-task (#920) time-series rules (e.g. UCI HAR / synthetic HAR).
    target_cls: Optional[str] = None
    for preferred in ("LAYING", "SITTING", "STANDING"):
        if preferred in cls_set:
            target_cls = preferred
            break
    if target_cls is None and classes:
        target_cls = classes[-1]
    if target_cls is None:
        return ()
    return (
        CompressionRule(
            name="motion_spike_static_class_penalty",
            kind="override_delta",
            description=(
                f"High multi-channel step jump (motion_spike==1) penalises static "
                f"class {target_cls!r} with fixed delta -15."
            ),
            replaced_part=f"score_delta_subtable[class={target_cls}, motion_spike==1]",
            source="task",
            feature_equals=(("motion_spike", 1),),
            class_name=target_cls,
            delta_value=-15,
        ),
    )


def _render_ruled_score_table_asm(
    *,
    num_classes: int,
    num_tokens: int,
    init_score: int,
    max_score: int,
    scratch_base: int,
    table_base: int,
    token_rules: Sequence[ResolvedRule],
    delta_rules: Sequence[ResolvedRule],
) -> str:
    """Render DR 0001 / DR 0012 assembly for a rule-augmented integer score table."""
    if not token_rules and not delta_rules:
        return export._render_score_table_asm(
            num_classes=num_classes,
            num_tokens=num_tokens,
            init_score=init_score,
            max_score=max_score,
            scratch_base=scratch_base,
            table_base=table_base,
        )

    scratch_ptr = scratch_base + num_classes
    scratch_state = scratch_base + num_classes + 1
    scratch_tok = scratch_base + num_classes + 2
    has_skip_rules = any(r.kind == "skip_step" for r in token_rules)
    tb_imm = table_base & 0xFF
    tb_kq_imm = (table_base + (num_classes // 2)) & 0xFF
    sb_imm = scratch_base & 0xFF
    sptr_imm = scratch_ptr & 0xFF
    sstate_imm = scratch_state & 0xFF
    stok_imm = scratch_tok & 0xFF

    lines = [
        "; Generated rule-augmented integer score-table firmware (issue #918).",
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
        f"        LDI   R1, {export.EOF_TOKEN_MASK}",
        "        AND   R1, R0",
        "        BNZ   done",
    ]

    if token_rules:
        lines.extend([
            ".cyclesec substep_rules",
            "        LDI   R3, 0",
        ])
        for idx, r in enumerate(token_rules):
            nxt = f"tok_rule_{idx}_next"
            lines.extend([
                "        MOV   R1, R0",
                f"        LDI   R2, {r.mask & 0xFF}",
                "        AND   R1, R2",
                f"        LDI   R2, {r.match & 0xFF}",
                "        SUB   R1, R2",
                f"        BNZ   {nxt}",
            ])
            if r.kind == "skip_step":
                lines.extend([
                    "        LDI   R3, 1",
                    "        JMP   rules_done",
                ])
            else:
                lines.append(f"        LDI   R0, {r.target_token & 0xFF}")
            lines.append(f"{nxt}:")
        lines.extend([
            ".endcyclesec",
            "rules_done:",
        ])

    # A skip bypasses the score-table lookup, but threshold arbitration still
    # runs on the unchanged score. Save the skip flag for every class update.
    if has_skip_rules:
        lines.extend([
            f"        LDI   R1, {stok_imm}",
            "        WCTL  PM_ADDR, R1",
            "        WCTL  PM_DATA_HI, R0",
            "        WCTL  PM_DATA_LO, R3",
        ])
    elif delta_rules:
        lines.extend([
            f"        LDI   R3, {stok_imm}",
            "        WCTL  PM_ADDR, R3",
            "        WCTL  PM_DATA_HI, R0",
            "        WCTL  PM_DATA_LO, R0",
        ])

    lines.extend([
        "        MOV   R1, R0",
        "        SHF   R1, RIGHT",
        "        LDI   R2, 1",
        "        AND   R0, R2",
        f"        LDI   R2, {tb_kq_imm}",
        "        ADD   R1, R2",
    ])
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
    ])
    if has_skip_rules:
        lines.extend([
            f"        LDI   R2, {stok_imm}",
            "        WCTL  PM_ADDR, R2",
            "        RCTL  R1, PM_DATA_HI",
            "        RCTL  R1, PM_DATA_LO",
            "        OR    R1, R1",
            "        BZ    lookup_delta",
            f"        LDI   R2, {sstate_imm}",
            "        WCTL  PM_ADDR, R2",
            "        RCTL  R0, PM_DATA_HI",
            "        LDI   R1, 0",
            "        JMP   update_score",
            "lookup_delta:",
        ])
    lines.extend([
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

    for idx, r in enumerate(delta_rules):
        nxt = f"ov_rule_{idx}_next"
        lines.extend([
            f"        LDI   R2, {r.class_index & 0xFF}",
            "        SUB   R2, R0",
            f"        BNZ   {nxt}",
            f"        LDI   R2, {stok_imm}",
            "        WCTL  PM_ADDR, R2",
            "        RCTL  R2, PM_DATA_HI",
            f"        LDI   R3, {r.mask & 0xFF}",
            "        AND   R2, R3",
            f"        LDI   R3, {r.match & 0xFF}",
            "        SUB   R2, R3",
            f"        BNZ   {nxt}",
            f"        LDI   R1, {r.delta_value & 0xFF}",
            f"{nxt}:",
        ])

    if has_skip_rules:
        lines.append("update_score:")
    lines.extend([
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
        f"        LDI   R1, {export.TIE_MARKER}",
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
    ])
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
        f"        LDI   R2, {export.TIE_MARKER}",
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
    scratch_words = num_classes + 2 + (1 if delta_rules or has_skip_rules else 0)
    for _ in range(scratch_words):
        lines.append("        NOP")
    return "\n".join(lines) + "\n"


def ruled_score_table_code_words(
    num_classes: int,
    num_tokens: int,
    resolved_rules: Sequence[ResolvedRule],
) -> int:
    token_rules = tuple(r for r in resolved_rules if r.kind in ("skip_step", "remap_token"))
    delta_rules = tuple(r for r in resolved_rules if r.kind == "override_delta")
    probe = _render_ruled_score_table_asm(
        num_classes=num_classes,
        num_tokens=num_tokens,
        init_score=16,
        max_score=63,
        scratch_base=0,
        table_base=0,
        token_rules=token_rules,
        delta_rules=delta_rules,
    )
    return export.count_instruction_lines(probe)


def generate_ruled_score_table_firmware(
    *,
    num_classes: int,
    num_tokens: int,
    init_score: int,
    max_score: int,
    thresholds: Sequence[int],
    weights: Sequence[Sequence[int]],
    resolved_rules: Sequence[ResolvedRule],
    word_budget: int,
) -> export.FirmwareArtifact:
    """Build firmware, packed table words, and exhaustive sub-steps with compiled rules."""
    if not resolved_rules:
        return export.generate_score_table_firmware(
            num_classes=num_classes,
            num_tokens=num_tokens,
            init_score=init_score,
            max_score=max_score,
            thresholds=thresholds,
            weights=weights,
            word_budget=word_budget,
        )

    if not 1 <= num_classes <= 8:
        raise ValueError(f"num_classes must be in 1..8, got {num_classes}")
    if not 1 <= num_tokens <= 127:
        raise ValueError(f"num_tokens must be in 1..127, got {num_tokens}")
    if max_score != 63:
        raise ValueError("score-table firmware requires max_score == 63")
    if not 0 <= init_score <= max_score:
        raise ValueError(f"init_score must be in 0..{max_score}, got {init_score}")
    if len(thresholds) != num_classes:
        raise ValueError("thresholds length mismatch")
    export.check_score_table_shape(num_classes, num_tokens, weights)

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

    token_rules = tuple(r for r in resolved_rules if r.kind in ("skip_step", "remap_token"))
    delta_rules = tuple(r for r in resolved_rules if r.kind == "override_delta")
    has_skip_rules = any(r.kind == "skip_step" for r in token_rules)

    code_words = ruled_score_table_code_words(num_classes, num_tokens, resolved_rules)
    scratch_words = num_classes + 2 + (1 if delta_rules or has_skip_rules else 0)
    scratch_base = code_words - scratch_words
    table_base = code_words
    scratch_ptr = scratch_base + num_classes
    scratch_state = scratch_base + num_classes + 1
    scratch_tok = scratch_base + num_classes + 2

    asm_source = _render_ruled_score_table_asm(
        num_classes=num_classes,
        num_tokens=num_tokens,
        init_score=init_score,
        max_score=max_score,
        scratch_base=scratch_base,
        table_base=table_base,
        token_rules=token_rules,
        delta_rules=delta_rules,
    )

    weights_tup = tuple(tuple(int(d) for d in row) for row in weights)
    thresholds_tup = tuple(int(t) for t in thresholds)
    winner_domain = tuple(range(0, num_classes + 1)) + (export.TIE_MARKER,)

    def byte_ptr_for(c: int, tok: int) -> Tuple[int, int]:
        byte_off = num_classes + c * num_tokens + tok
        return table_base + (byte_off >> 1), byte_off & 1

    substeps_list: List[export.SubStepSpec] = []

    if token_rules:
        def cfg_rules(m, inp, _st):
            m.regs[0] = inp["raw_tok"] & 0xFF
            return (0, 0)

        def ext_rules(m, _inp, _st):
            return (bool(m.regs[3]), m.regs[0] & 0xFF)

        def ref_rules(inp, _st):
            return apply_token_rules(inp["raw_tok"], token_rules)

        substeps_list.append(
            export.SubStepSpec(
                name="token_rules",
                section_name="substep_rules",
                input_domain={"raw_tok": tuple(range(num_tokens))},
                state_domain={"tick": (0,)},
                configure_machine=cfg_rules,
                extract_machine=ext_rules,
                reference_step=ref_rules,
                max_step_cycles=512,
            )
        )

    def cfg_score(m, inp, st):
        w_addr, w_par = byte_ptr_for(st["c"], inp["tok"])
        m.pm[scratch_ptr] = ((w_addr & 0xFF) << 8) | (w_par & 0xFF)
        m.pm[scratch_state] = ((st["c"] & 0xFF) << 8)
        m.pm[scratch_base + st["c"]] = st["score"] & 0xFF
        if delta_rules or has_skip_rules:
            t_byte = inp["tok"] & 0xFF
            flag_or_token = inp["skip"] if has_skip_rules else t_byte
            m.pm[scratch_tok] = (t_byte << 8) | flag_or_token
        return (0, 0)

    def ext_score(m, _inp, st):
        c = st["c"]
        return (m.pm[scratch_base + c] & 0xFF, m.regs[0], m.regs[3])

    def ref_score(inp, st):
        c = st["c"]
        tok = inp["tok"]
        eff_delta = (
            0 if inp.get("skip", 0)
            else apply_delta_override_rules(tok, c, weights_tup[c][tok], delta_rules)
        )
        raw = st["score"] + eff_delta
        clamped = 0 if raw < 0 else (max_score if raw > max_score else raw)
        return (clamped, c, clamped)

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
            nxt = (c + 1) if prev == 0 else export.TIE_MARKER
        else:
            nxt = prev
        return (c, nxt)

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

    score_inputs = {"tok": tuple(range(num_tokens))}
    if has_skip_rules:
        score_inputs["skip"] = (0, 1)
    substeps_list.extend([
        export.SubStepSpec(
            name="score_update",
            section_name="substep_score",
            input_domain=score_inputs,
            state_domain={
                "c": tuple(range(num_classes)),
                "score": tuple(range(max_score + 1)),
            },
            configure_machine=cfg_score,
            extract_machine=ext_score,
            reference_step=ref_score,
            max_step_cycles=512,
        ),
        export.SubStepSpec(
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
        export.SubStepSpec(
            name="pointer_advance",
            section_name="substep_advance",
            input_domain={"tok": tuple(range(num_tokens))},
            state_domain={"c": tuple(range(num_classes))},
            configure_machine=cfg_adv,
            extract_machine=ext_adv,
            reference_step=ref_adv,
        ),
        export.SubStepSpec(
            name="emit_verdict",
            section_name="substep_emit",
            input_domain={"tick": (0,)},
            state_domain={"winner": winner_domain},
            configure_machine=cfg_emit,
            extract_machine=ext_emit,
            reference_step=ref_emit,
        ),
    ])

    return export.build_firmware(
        asm_source,
        bytes(table),
        word_budget=word_budget,
        substeps=tuple(substeps_list),
    )


@dataclass(frozen=True)
class RuledIntegerScoreTableModel(harness.ExportedIntegerModel):
    """Exported integer score-table classifier with compiled ISA rules."""

    method_name: str
    task: str
    classes: Tuple[str, ...]
    schema: FeatureSchema
    active_indices: Tuple[int, ...]
    init_score: int
    max_score: int
    thresholds: Tuple[int, ...]
    weights: Tuple[Tuple[int, ...], ...]
    rules: Tuple[CompressionRule, ...] = ()
    resolved_rules: Tuple[ResolvedRule, ...] = ()
    max_observations: int = 64

    @property
    def num_tokens(self) -> int:
        return self.schema.num_tokens(self.active_indices)

    @property
    def base_code_words(self) -> int:
        return export.score_table_code_words(len(self.classes), self.num_tokens)

    @property
    def rule_code_words(self) -> int:
        return (
            ruled_score_table_code_words(len(self.classes), self.num_tokens, self.resolved_rules)
            - self.base_code_words
        )

    def to_dict(self) -> dict:
        return {
            "method": self.method_name,
            "task": self.task,
            "classes": list(self.classes),
            "active_features": [self.schema.features[i].name for i in self.active_indices],
            "active_indices": list(self.active_indices),
            "num_tokens": self.num_tokens,
            "init_score": self.init_score,
            "max_score": self.max_score,
            "max_observations": self.max_observations,
            "rule_code_words": self.rule_code_words,
            "rules": [r.to_dict() for r in self.rules],
            "thresholds": list(self.thresholds),
            "weights": [list(row) for row in self.weights],
        }

    def classify_token_stream(
        self, token_stream: Sequence[Tuple[int, int]]
    ) -> Tuple[Optional[str], Optional[int]]:
        if not token_stream:
            return (None, None)
        token_rules = tuple(
            r for r in self.resolved_rules if r.kind in ("skip_step", "remap_token")
        )
        delta_rules = tuple(r for r in self.resolved_rules if r.kind == "override_delta")
        scores = [self.init_score] * len(self.classes)
        for raw_tok, t_ns in token_stream[: self.max_observations]:
            skipped, tok = apply_token_rules(raw_tok, token_rules)
            winner = 0
            for c in range(len(self.classes)):
                eff_delta = (
                    0 if skipped else apply_delta_override_rules(
                        tok, c, self.weights[c][tok], delta_rules
                    )
                )
                raw = scores[c] + eff_delta
                scores[c] = 0 if raw < 0 else (self.max_score if raw > self.max_score else raw)
                if scores[c] >= self.thresholds[c]:
                    winner = (c + 1) if winner == 0 else export.TIE_MARKER
            if 1 <= winner <= len(self.classes):
                return (self.classes[winner - 1], t_ns)
        return (None, None)

    def classify(self, waveform: object) -> Tuple[Optional[str], Optional[int]]:
        stream = self.schema.extract_token_stream(
            waveform, self.active_indices, max_observations=self.max_observations
        )
        return self.classify_token_stream(stream)

    def build_firmware(self, word_budget: int) -> export.FirmwareArtifact:
        return generate_ruled_score_table_firmware(
            num_classes=len(self.classes),
            num_tokens=self.num_tokens,
            init_score=self.init_score,
            max_score=self.max_score,
            thresholds=self.thresholds,
            weights=self.weights,
            resolved_rules=self.resolved_rules,
            word_budget=word_budget,
        )

    def run_firmware_on_isa(
        self,
        firmware: export.FirmwareArtifact,
        waveform: object,
        *,
        max_edges: int = 250_000,
    ) -> Tuple[Optional[str], Optional[int]]:
        """Execute the assembled image from `PC = 0` to `HALT` on `isa.py::Machine`."""
        if firmware.image is None:
            raise ValueError("firmware has no deployable <= 256-word image")
        stream = self.schema.extract_token_stream(
            waveform, self.active_indices, max_observations=self.max_observations
        )
        in_word = isa.encode("IN", rd=0, port=isa.PORT_UI_IN)
        in_addrs = {addr for addr, w in enumerate(firmware.image) if w == in_word}
        if len(in_addrs) != 1:
            raise AssertionError(f"expected one IN R0, UI_IN in firmware, found {len(in_addrs)}")
        in_addr = next(iter(in_addrs))

        m = isa.Machine(firmware.image)
        feed_idx = 0
        last_time_ns: Optional[int] = None
        while not m.halted:
            if m.edge >= max_edges:
                raise isa.ModelError(f"firmware did not HALT within {max_edges} edges")
            ui_val = 0xFF
            if m.primed and m._remaining == 0 and m.pc == in_addr:
                if feed_idx < len(stream):
                    ui_val, last_time_ns = stream[feed_idx]
                    feed_idx += 1
                else:
                    ui_val = 0xFF
            m.step(ui_in=ui_val, uio_in=0)

        out_code = m.row.uo_out
        if 1 <= out_code <= len(self.classes):
            return (self.classes[out_code - 1], last_time_ns)
        return (None, None)


# ------------------------------------ unconstrained large model (ceiling)


@dataclass(frozen=True)
class HiddenUnitSpec:
    """One hidden basis unit in the unconstrained large model."""

    unit_id: int
    name: str
    kind: str  # "joint" | "marginal" | "pairwise" | "relu" | "temporal"
    required_inputs: Tuple[int, ...]
    cond_pairs: Tuple[Tuple[int, int], ...] = ()
    proj_weights: Tuple[Tuple[int, int, float], ...] = ()
    proj_bias: float = 0.0
    prev_coarse: int = -1
    curr_coarse: int = -1
    late_window: int = -1  # -1 any, 0 early (step < 8), 1 sustained (step >= 8)

    @property
    def is_temporal(self) -> bool:
        return self.kind == "temporal"

    @property
    def extra_float_params(self) -> int:
        if self.kind == "relu":
            return len(self.proj_weights) + 1
        return 0

    def activate(
        self,
        feats: Tuple[int, ...],
        prev_feats: Optional[Tuple[int, ...]],
        step_idx: int,
    ) -> float:
        if self.kind in ("joint", "marginal", "pairwise"):
            for f_idx, val in self.cond_pairs:
                if feats[f_idx] != val:
                    return 0.0
            return 1.0
        if self.kind == "relu":
            s = -self.proj_bias
            for f_idx, val, w in self.proj_weights:
                if feats[f_idx] == val:
                    s += w
            return s if s > 0.0 else 0.0
        if self.kind == "temporal":
            if self.late_window == 0 and step_idx >= 8:
                return 0.0
            if self.late_window == 1 and step_idx < 8:
                return 0.0
            if self.curr_coarse >= 0 and feats[0] != self.curr_coarse:
                return 0.0
            if self.prev_coarse >= 0:
                if prev_feats is None or prev_feats[0] != self.prev_coarse:
                    return 0.0
            return 1.0
        raise ValueError(f"unknown hidden unit kind {self.kind!r}")


def _build_hidden_units(schema: FeatureSchema, seed: int) -> Tuple[HiddenUnitSpec, ...]:
    """Construct the hidden units (106 for the protocol schema) spanning fine joint, marginal, pairwise, ReLU, and temporal."""
    units: List[HiddenUnitSpec] = []
    uid = 0

    # 1) 32 fine joint-input indicator units over all 4 features.
    all_idx = schema.all_indices
    for tok in range(schema.num_tokens(all_idx)):
        decoded = schema.decode_token(tok, all_idx)
        pairs = tuple((i, decoded[i]) for i in all_idx)
        units.append(
            HiddenUnitSpec(
                unit_id=uid,
                name=f"joint_{tok:02d}",
                kind="joint",
                required_inputs=all_idx,
                cond_pairs=pairs,
            )
        )
        uid += 1

    # 2) 10 single-feature marginal units.
    for i, spec in enumerate(schema.features):
        for v in range(spec.radix):
            units.append(
                HiddenUnitSpec(
                    unit_id=uid,
                    name=f"marg_{spec.name}_{v}",
                    kind="marginal",
                    required_inputs=(i,),
                    cond_pairs=((i, v),),
                )
            )
            uid += 1

    # 3) 22 pairwise feature-conjunction units across pairs of features.
    for i in range(schema.num_features):
        for j in range(i + 1, schema.num_features):
            for vi in range(min(2, schema.features[i].radix)):
                for vj in range(schema.features[j].radix):
                    units.append(
                        HiddenUnitSpec(
                            unit_id=uid,
                            name=f"pair_f{i}v{vi}_f{j}v{vj}",
                            kind="pairwise",
                            required_inputs=(i, j),
                            cond_pairs=((i, vi), (j, vj)),
                        )
                    )
                    uid += 1

    # 4) 16 seeded random-projection ReLU interaction units.
    rng = random.Random(seed ^ 0x5A17_9180)
    atom_pool = [
        (i, v)
        for i, spec in enumerate(schema.features)
        for v in range(spec.radix)
    ]
    for r_i in range(16):
        chosen = rng.sample(atom_pool, k=min(6, len(atom_pool)))
        p_weights = tuple((i, v, round(rng.uniform(-1.25, 1.5), 4)) for i, v in chosen)
        req = tuple(sorted({i for i, _v, _w in p_weights}))
        units.append(
            HiddenUnitSpec(
                unit_id=uid,
                name=f"relu_{r_i:02d}",
                kind="relu",
                required_inputs=req,
                proj_weights=p_weights,
                proj_bias=round(rng.uniform(0.05, 0.45), 4),
            )
        )
        uid += 1

    # 5) 16 temporal bigram transition units + 8 temporal horizon units (24 temporal total).
    for prev_c in range(schema.features[0].radix):
        for curr_c in range(schema.features[0].radix):
            units.append(
                HiddenUnitSpec(
                    unit_id=uid,
                    name=f"bigram_{prev_c}_to_{curr_c}",
                    kind="temporal",
                    required_inputs=(0,),
                    prev_coarse=prev_c,
                    curr_coarse=curr_c,
                )
            )
            uid += 1
    for win in (0, 1):
        for curr_c in range(schema.features[0].radix):
            units.append(
                HiddenUnitSpec(
                    unit_id=uid,
                    name=f"window_{win}_band_{curr_c}",
                    kind="temporal",
                    required_inputs=(0,),
                    curr_coarse=curr_c,
                    late_window=win,
                )
            )
            uid += 1

    return tuple(units)


@dataclass(frozen=True)
class LargeClassifierModel(harness.ExportedIntegerModel):
    """Unconstrained floating-point (or partially compressed) multi-unit classifier."""

    method_name: str
    task: str
    classes: Tuple[str, ...]
    schema: FeatureSchema
    active_indices: Tuple[int, ...]
    units: Tuple[HiddenUnitSpec, ...]
    unit_weights: Tuple[Tuple[float, ...], ...]  # shape: K x len(units)
    init_score: float
    max_score: float
    thresholds: Tuple[float, ...]
    train_split_sha256: str
    rules: Tuple[CompressionRule, ...] = ()
    resolved_rules: Tuple[ResolvedRule, ...] = ()
    replaced_cells: int = 0
    is_quantised: bool = False
    quantised_table: Optional[Tuple[Tuple[int, ...], ...]] = None
    max_observations: int = 64

    @property
    def has_temporal_units(self) -> bool:
        return any(u.is_temporal for u in self.units)

    def is_exportable_firmware(self) -> bool:
        return self.is_quantised and not self.has_temporal_units and self.quantised_table is not None

    @property
    def param_count(self) -> int:
        # Count the stored representation. A rule covering a projected cell
        # neither removes a readout weight nor shortens the dense table.
        scores = len(self.thresholds) + 1
        if self.is_exportable_firmware():
            return sum(len(row) for row in self.quantised_table) + scores
        return sum(len(row) for row in self.unit_weights) + self.projection_params + scores

    @property
    def projection_params(self) -> int:
        return sum(unit.extra_float_params for unit in self.units)

    @property
    def param_bits(self) -> int:
        if not self.is_quantised:
            return self.param_count * 64
        # Temporal ablations quantise the readout but retain float ReLU projections.
        floats = 0 if self.is_exportable_firmware() else self.projection_params
        return (self.param_count - floats) * 6 + floats * 64

    def to_exported_integer_model(self) -> RuledIntegerScoreTableModel:
        if not self.is_exportable_firmware() or self.quantised_table is None:
            raise ValueError("model is not yet exportable as integer score-table firmware")
        return RuledIntegerScoreTableModel(
            method_name=self.method_name,
            task=self.task,
            classes=self.classes,
            schema=self.schema,
            active_indices=self.active_indices,
            init_score=int(round(self.init_score)),
            max_score=int(round(self.max_score)),
            thresholds=tuple(int(round(t)) for t in self.thresholds),
            weights=self.quantised_table,
            rules=self.rules,
            resolved_rules=self.resolved_rules,
            max_observations=self.max_observations,
        )

    def to_dict(self) -> dict:
        if self.is_exportable_firmware():
            return self.to_exported_integer_model().to_dict()
        return {
            "method": self.method_name,
            "task": self.task,
            "classes": list(self.classes),
            "active_features": [self.schema.features[i].name for i in self.active_indices],
            "num_units": len(self.units),
            "has_temporal_units": self.has_temporal_units,
            "is_quantised": self.is_quantised,
            "param_count": self.param_count,
            "param_bits": self.param_bits,
            "rules": [r.to_dict() for r in self.rules],
        }

    def _hidden_deltas(
        self, feats: Tuple[int, ...], prev_feats: Optional[Tuple[int, ...]], step_idx: int
    ) -> Tuple[float, ...]:
        """Compute the update for one observation, retaining raw history across remaps."""
        raw_tok = self.schema.encode_token(feats, self.active_indices)
        skipped, tok = apply_token_rules(raw_tok, self.resolved_rules)
        if skipped:
            return (0.0,) * len(self.classes)
        if tok != raw_tok:
            decoded = self.schema.decode_token(tok, self.active_indices)
            feats = tuple(decoded.get(i, value) for i, value in enumerate(feats))
        acts = [unit.activate(feats, prev_feats, step_idx) for unit in self.units]
        deltas = []
        for c, weights in enumerate(self.unit_weights):
            delta = sum(w * a for w, a in zip(weights, acts) if a != 0.0)
            delta = apply_delta_override_rules(tok, c, delta, self.resolved_rules)
            if self.is_quantised:
                delta = max(-32, min(31, round(delta)))
            deltas.append(delta)
        return tuple(deltas)

    def _run_trajectory(
        self, waveform: object
    ) -> Tuple[Optional[str], Optional[int], List[float]]:
        if self.is_exportable_firmware() and self.quantised_table is not None:
            int_model = self.to_exported_integer_model()
            ans, commit_ns = int_model.classify(waveform)
            # Also compute final integer scores for soft-target inspection if needed.
            stream = self.schema.extract_token_stream(
                waveform, self.active_indices, max_observations=self.max_observations
            )
            tok_rules = tuple(
                r for r in self.resolved_rules if r.kind in ("skip_step", "remap_token")
            )
            del_rules = tuple(r for r in self.resolved_rules if r.kind == "override_delta")
            scores = [float(int_model.init_score)] * len(self.classes)
            for raw_tok, _t in stream:
                skipped, tok = apply_token_rules(raw_tok, tok_rules)
                if skipped:
                    continue
                for c in range(len(self.classes)):
                    d = apply_delta_override_rules(
                        tok, c, int_model.weights[c][tok], del_rules
                    )
                    scores[c] = max(0.0, min(float(int_model.max_score), scores[c] + d))
            return ans, commit_ns, scores

        steps = self.schema.extract_feature_stream(waveform, max_observations=self.max_observations)
        if not steps:
            return None, None, [self.init_score] * len(self.classes)

        scores = [float(self.init_score)] * len(self.classes)
        prev_feats: Optional[Tuple[int, ...]] = None
        committed_ans: Optional[str] = None
        committed_ns: Optional[int] = None

        for step_idx, (feats, t_ns) in enumerate(steps):
            deltas = self._hidden_deltas(feats, prev_feats, step_idx)
            prev_feats = feats

            winner = 0
            for c, delta in enumerate(deltas):
                nxt = scores[c] + delta
                scores[c] = 0.0 if nxt < 0.0 else (self.max_score if nxt > self.max_score else nxt)
                if scores[c] >= self.thresholds[c]:
                    winner = (c + 1) if winner == 0 else export.TIE_MARKER
            if committed_ans is None and 1 <= winner <= len(self.classes):
                committed_ans = self.classes[winner - 1]
                committed_ns = t_ns

        return committed_ans, committed_ns, scores

    def classify(self, waveform: object) -> Tuple[Optional[str], Optional[int]]:
        ans, commit_ns, _ = self._run_trajectory(waveform)
        return ans, commit_ns

    def predict_soft_targets(
        self,
        waveform: object,
        temperature: float = 4.0,
    ) -> Dict[str, float]:
        """Return softmax class distribution from the large model's evidence trajectory."""
        if temperature <= 0:
            raise ValueError("temperature must be positive")
        ans, _commit_ns, final_scores = self._run_trajectory(waveform)
        logits = [s / temperature for s in final_scores]
        if ans is not None and ans in self.classes:
            logits[self.classes.index(ans)] += 1.5 / max(0.5, temperature / 4.0)
        m = max(logits)
        exps = [math.exp(x - m) for x in logits]
        z = sum(exps)
        return {cls_name: val / z for cls_name, val in zip(self.classes, exps)}

    def project_static_table_float(self) -> Tuple[Tuple[float, ...], ...]:
        """Collapse non-temporal active units onto the `K x M_active` input token grid."""
        num_tokens = self.schema.num_tokens(self.active_indices)
        static_pairs = [
            (u_idx, u) for u_idx, u in enumerate(self.units) if not u.is_temporal
        ]
        rows: List[Tuple[float, ...]] = []
        table_cache: List[List[float]] = []
        for tok in range(num_tokens):
            decoded = self.schema.decode_token(tok, self.active_indices)
            feats = tuple(decoded.get(i, 0) for i in range(self.schema.num_features))
            table_cache.append([u.activate(feats, None, 0) for _u_idx, u in static_pairs])

        for c in range(len(self.classes)):
            w_row = self.unit_weights[c]
            row: List[float] = []
            for tok in range(num_tokens):
                acts = table_cache[tok]
                val = sum(
                    w_row[u_idx] * act
                    for (u_idx, _u), act in zip(static_pairs, acts)
                    if act != 0.0
                )
                row.append(val)
            rows.append(tuple(row))
        return tuple(rows)

    def project_quantised_table(self) -> Tuple[Tuple[int, ...], ...]:
        """Project static pathways to clamped 6-bit integer deltas in `-32..31`."""
        float_tbl = self.project_static_table_float()
        return tuple(
            tuple(max(-32, min(31, int(round(v)))) for v in row)
            for row in float_tbl
        )


class LargeModelMethod(harness.StudyMethod):
    """Unconstrained large multi-unit trainer establishing the ceiling score."""

    name = "large-unconstrained-ceiling"

    def __init__(self, max_observations: int = 64):
        self.max_observations = max_observations

    def train_large(
        self,
        splits: harness.TrainSplits,
        seed: int,
        budget: harness.TuningTracker,
    ) -> LargeClassifierModel:
        harness.assert_not_contest_seed(seed)
        harness.assert_not_contest_split(splits.train)
        harness.assert_not_contest_split(splits.validation)

        schema = schema_for_task(splits.task)
        units = _build_hidden_units(schema, seed=seed)
        classes = splits.train.classes
        num_classes = len(classes)
        num_units = len(units)
        class_to_idx = {c: i for i, c in enumerate(classes)}

        rng = random.Random(seed)
        train_items = list(splits.train.items)
        rng.shuffle(train_items)

        # Precompute per-example unit activation sums on `splits.train` (waveform only).
        ex_unit_sums: List[Tuple[Optional[int], int, List[float]]] = []
        pos_unit = [[0.0] * num_units for _ in range(num_classes)]
        neg_unit = [[0.0] * num_units for _ in range(num_classes)]
        pos_steps = [0.0] * num_classes
        neg_steps = [0.0] * num_classes

        for ex in train_items:
            steps = schema.extract_feature_stream(
                ex.waveform(), max_observations=self.max_observations
            )
            target_idx = class_to_idx.get(ex.label)
            summed = [0.0] * num_units
            prev_f: Optional[Tuple[int, ...]] = None
            for s_idx, (feats, _t_ns) in enumerate(steps):
                for u_idx, u in enumerate(units):
                    a = u.activate(feats, prev_f, s_idx)
                    if a != 0.0:
                        summed[u_idx] += a
                prev_f = feats
            n_st = len(steps)
            ex_unit_sums.append((target_idx, n_st, summed))
            if n_st > 0:
                for c in range(num_classes):
                    if c == target_idx:
                        pos_steps[c] += n_st
                        for u_idx, val in enumerate(summed):
                            pos_unit[c][u_idx] += val
                    else:
                        neg_steps[c] += n_st
                        for u_idx, val in enumerate(summed):
                            neg_unit[c][u_idx] += val

        grid = [
            (1.5, 2.2, 0.18, 38.0, 0.4, 2),
            (1.0, 2.8, 0.25, 42.0, 0.6, 3),
            (2.0, 1.8, 0.15, 34.0, 0.3, 2),
            (1.2, 3.2, 0.20, 45.0, 0.8, 3),
            (2.5, 2.5, 0.12, 40.0, 0.5, 2),
            (0.8, 2.0, 0.22, 36.0, 0.4, 3),
        ]
        if len(grid) < budget.max_trials:
            for extra in range(len(grid), budget.max_trials):
                grid.append(
                    (
                        1.0 + 0.4 * (extra % 4),
                        1.8 + 0.35 * (extra % 5),
                        0.12 + 0.04 * (extra % 4),
                        34.0 + 2.0 * (extra % 7),
                        0.3 + 0.15 * (extra % 4),
                        2 + (extra % 2),
                    )
                )
        order = list(range(len(grid)))
        rng.shuffle(order)

        n_to_run = min(budget.remaining_trials, len(order))
        if n_to_run < 1:
            with budget.trial():
                pass

        init_score = 16.0
        max_score = 63.0
        best_model: Optional[LargeClassifierModel] = None
        best_val_key: Optional[Tuple[int, int, int]] = None

        for idx in order[:n_to_run]:
            alpha, log_scale, lr, thresh, drift, epochs = grid[idx]
            with budget.trial():
                # Initialise unit weights from smoothed log-odds, scaled per unit group.
                w_mat = [[0.0] * num_units for _ in range(num_classes)]
                for c in range(num_classes):
                    dp = pos_steps[c] + alpha * 8.0
                    dn = neg_steps[c] + alpha * 8.0
                    for u_idx, u in enumerate(units):
                        group_gain = 1.0 if u.kind == "joint" else (0.55 if u.kind != "relu" else 0.4)
                        p = (pos_unit[c][u_idx] + alpha) / dp
                        q = (neg_unit[c][u_idx] + alpha) / dn
                        w_mat[c][u_idx] = group_gain * log_scale * math.log(p / q) - (
                            drift / max(1, num_units // 4)
                        )

                # Margin perceptron refinement on `splits.train` example summaries.
                margin_target = thresh - init_score
                for _ep in range(epochs):
                    for target_idx, n_st, summed in ex_unit_sums:
                        if n_st == 0:
                            continue
                        norm = 1.0 / max(1.0, float(n_st))
                        active_u = [(u_i, v) for u_i, v in enumerate(summed) if v != 0.0]
                        for c in range(num_classes):
                            pred_gain = sum(w_mat[c][u_i] * v for u_i, v in active_u)
                            if c == target_idx:
                                if pred_gain < margin_target:
                                    step = lr * norm
                                    for u_i, v in active_u:
                                        w_mat[c][u_i] += step * v
                            else:
                                if pred_gain > 0.35 * margin_target:
                                    step = lr * norm
                                    for u_i, v in active_u:
                                        w_mat[c][u_i] -= step * v

                cand = LargeClassifierModel(
                    method_name=self.name,
                    task=splits.task,
                    classes=classes,
                    schema=schema,
                    active_indices=schema.all_indices,
                    units=units,
                    unit_weights=tuple(tuple(r) for r in w_mat),
                    init_score=init_score,
                    max_score=max_score,
                    thresholds=tuple([thresh] * num_classes),
                    train_split_sha256=splits.train.sha256,
                    max_observations=self.max_observations,
                )
                val_summary = harness.score_model_on_split(cand, splits.validation)
                val_key = (
                    val_summary["correct"] - 3 * val_summary["wrong"],
                    -val_summary["wrong"],
                    val_summary["correct"],
                )
                if best_val_key is None or val_key > best_val_key:
                    best_val_key = val_key
                    best_model = cand

        assert best_model is not None
        return best_model

    def train(
        self,
        splits: harness.TrainSplits,
        seed: int,
        budget: harness.TuningTracker,
        word_budget: int,
    ) -> LargeClassifierModel:
        del word_budget  # unconstrained ceiling model has no size cap
        return self.train_large(splits, seed=seed, budget=budget)


# -------------------------- rule verification by exhaustive enumeration


@dataclass(frozen=True)
class RuleVerification:
    """Enumeration proof (`exact`) or quantified mismatch (`approximate`) for one rule."""

    rule: CompressionRule
    resolved_rule: ResolvedRule
    exactness: str  # "exact" | "approximate"
    enumerated_combinations: Optional[int]
    enumerated_disagreements: Optional[int]
    validation_steps_checked: int
    validation_step_disagreements: int
    validation_disagreement_rate: float
    replaced_cells: int
    before_quantised_weights: Tuple[Tuple[int, ...], ...]
    active_model_validation: Optional[dict] = None

    def to_dict(self) -> dict:
        return {
            "rule": self.rule.to_dict(),
            "resolved": {
                "kind": self.resolved_rule.kind,
                "mask": self.resolved_rule.mask,
                "match": self.resolved_rule.match,
                "target_token": self.resolved_rule.target_token,
                "class_index": self.resolved_rule.class_index,
                "delta_value": self.resolved_rule.delta_value,
            },
            "replaced_part": self.rule.replaced_part,
            "exactness": self.exactness,
            "enumeration_status": (
                "unavailable_temporal_state" if self.enumerated_combinations is None else "complete"
            ),
            "enumerated_combinations": self.enumerated_combinations,
            "enumerated_disagreements": self.enumerated_disagreements,
            "validation_representation": (
                "quantised_temporal_model" if self.enumerated_combinations is None
                else "quantised_score_table"
            ),
            "validation_steps_checked": self.validation_steps_checked,
            "validation_step_disagreements": self.validation_step_disagreements,
            "validation_disagreement_rate": round(self.validation_disagreement_rate, 6),
            "active_model_validation": self.active_model_validation,
            "matched_table_cells": self.replaced_cells,
        }


def _ruled_update(
    table: Tuple[Tuple[int, ...], ...],
    raw_tok: int,
    rules: Sequence[ResolvedRule],
) -> Tuple[int, ...]:
    """Per-class deltas the ruled firmware applies for one raw token."""
    skipped, dest = apply_token_rules(raw_tok, rules)
    if skipped:
        # Skipping a lookup is a zero-delta update. Both implementations still
        # arbitrate every class against its threshold at the end of the step.
        return (0,) * len(table)
    return tuple(apply_delta_override_rules(dest, c, row[dest], rules) for c, row in enumerate(table))


def verify_rule_by_enumeration(
    *,
    rule: CompressionRule,
    schema: FeatureSchema,
    active_indices: Sequence[int],
    classes: Sequence[str],
    before_quantised_weights: Tuple[Tuple[int, ...], ...],
    validation_split: harness.TaskSplit,
    max_score: int = 63,
    init_score: int = 16,
    has_unmodelled_temporal_state: bool = False,
    max_observations: int = 64,
    temporal_model: Optional[LargeClassifierModel] = None,
    prior_rules: Sequence[ResolvedRule] = (),
) -> RuleVerification:
    """Enumerate static updates or measure a temporal model on validation histories.

    The comparison is incremental: `prior_rules` alone against `prior_rules`
    followed by `rule`, so the verdict describes what accepting `rule` changes.
    """
    harness.assert_split_role(validation_split, "validation")
    harness.assert_not_contest_split(validation_split)
    rule = rule.bind_layout(active_indices)
    if has_unmodelled_temporal_state and temporal_model is None:
        raise ValueError("temporal disagreement requires the pre-rule model, not just its static projection")
    if temporal_model is not None:
        if not temporal_model.has_temporal_units or temporal_model.resolved_rules:
            raise ValueError("expected an unruled model with temporal units")
        if (
            temporal_model.schema != schema
            or temporal_model.active_indices != tuple(active_indices)
            or temporal_model.classes != tuple(classes)
        ):
            raise ValueError("temporal model does not match the rule's input layout and classes")
        if not temporal_model.is_quantised:
            temporal_model = _step_quantise(temporal_model)
        max_score = int(temporal_model.max_score)
        init_score = int(temporal_model.init_score)
        max_observations = temporal_model.max_observations
    resolved = rule.resolve(schema, active_indices, classes)
    if resolved is None:
        reason = rule.drop_reason(schema, active_indices, classes)
        raise ValueError(f"rule {rule.name!r} could not resolve: {reason}")

    num_classes = len(classes)
    num_tokens = schema.num_tokens(active_indices)
    # No proof for a table that omits a declared class or token.
    export.check_score_table_shape(
        num_classes, num_tokens,
        before_quantised_weights if temporal_model is None
        else temporal_model.project_quantised_table(),
    )
    prior = tuple(prior_rules)
    composed = prior + (resolved,)

    def clamp(score: float) -> float:
        return max(0, min(max_score, score))

    matching_tokens = [tok for tok in range(num_tokens) if (tok & resolved.mask) == resolved.match]
    replaced_cells = len(matching_tokens) * (1 if resolved.kind == "override_delta" else num_classes)

    # Temporal updates additionally depend on trace history and observation index.
    if temporal_model is None:
        combinations = disagreements = 0
        updates = []
        for tok in range(num_tokens):
            before, after = (
                _ruled_update(before_quantised_weights, tok, active_rules)
                for active_rules in (prior, composed)
            )
            updates.append((before, after))
            for base, changed in zip(before, after):
                for score in range(max_score + 1):
                    combinations += 1
                    if clamp(score + base) != clamp(score + changed):
                        disagreements += 1
    else:
        combinations = disagreements = None
        ruled_model = replace(temporal_model, resolved_rules=composed)
        temporal_model = replace(temporal_model, resolved_rules=prior)

    # Use the accepted-rules trajectory's incoming score for both updates, so a
    # single mismatch is counted only where it occurs.
    val_steps = 0
    val_disagree = 0
    for item in validation_split.items:
        scores = [init_score] * num_classes
        previous = None
        stream = schema.extract_feature_stream(item.waveform(), max_observations=max_observations)
        for step, (features, _) in enumerate(stream):
            if temporal_model is None:
                before, after = updates[schema.encode_token(features, active_indices)]
            else:
                before = temporal_model._hidden_deltas(features, previous, step)
                after = ruled_model._hidden_deltas(features, previous, step)
                previous = features

            next_scores = [clamp(score + delta) for score, delta in zip(scores, before)]
            if next_scores != [clamp(score + delta) for score, delta in zip(scores, after)]:
                val_disagree += 1
            scores = next_scores
            val_steps += 1

    exactness = "exact" if disagreements == 0 else "approximate"
    val_rate = val_disagree / val_steps if val_steps else 0.0

    return RuleVerification(
        rule=rule,
        resolved_rule=resolved,
        exactness=exactness,
        enumerated_combinations=combinations,
        enumerated_disagreements=disagreements,
        validation_steps_checked=val_steps,
        validation_step_disagreements=val_disagree,
        validation_disagreement_rate=val_rate,
        replaced_cells=replaced_cells,
        before_quantised_weights=before_quantised_weights,
    )


def extract_exact_rules_from_table(
    *,
    schema: FeatureSchema,
    active_indices: Sequence[int],
    classes: Sequence[str],
    quantised_table: Tuple[Tuple[int, ...], ...],
    max_exact_rules: int = 2,
) -> Tuple[CompressionRule, ...]:
    """Extract algebraic rules whose step output equals the table on 100% of `(tok, c, score)`."""
    num_classes = len(classes)
    num_tokens = schema.num_tokens(active_indices)
    tok_full_mask = max(0, num_tokens - 1)
    found: List[CompressionRule] = []
    covered_tokens: set[int] = set()

    # 1) Zero-delta columns -> exact `skip_step`.
    for tok in range(num_tokens):
        if len(found) >= max_exact_rules:
            return tuple(found)
        if all(quantised_table[c][tok] == 0 for c in range(num_classes)):
            found.append(
                CompressionRule(
                    name=f"exact_zero_step_tok_{tok:02d}",
                    kind="skip_step",
                    description=f"All {num_classes} class score deltas are 0 at token {tok}; skip update.",
                    replaced_part=f"score_update_column[tok=={tok}]",
                    source="extracted",
                    token_layout=tuple(active_indices),
                    mask=tok_full_mask,
                    match=tok,
                )
            )
            covered_tokens.add(tok)

    # 2) Duplicate token columns -> exact `remap_token`.
    seen_cols: Dict[Tuple[int, ...], int] = {}
    for tok in range(num_tokens):
        if tok in covered_tokens:
            continue
        col = tuple(quantised_table[c][tok] for c in range(num_classes))
        if col in seen_cols and len(found) < max_exact_rules:
            base_tok = seen_cols[col]
            found.append(
                CompressionRule(
                    name=f"exact_equiv_tok_{tok:02d}_to_{base_tok:02d}",
                    kind="remap_token",
                    description=(
                        f"Token {tok} has identical {num_classes}-class delta vector to "
                        f"token {base_tok}; remap before table lookup."
                    ),
                    replaced_part=f"score_update_column[tok=={tok} -> tok=={base_tok}]",
                    source="extracted",
                    token_layout=tuple(active_indices),
                    mask=tok_full_mask,
                    match=tok,
                    target_token=base_tok,
                )
            )
            covered_tokens.add(tok)
        else:
            seen_cols.setdefault(col, tok)

    if len(found) >= max_exact_rules:
        return tuple(found)

    # 3) Single- or two-feature constant sub-cube for a class -> exact `override_delta`.
    best_cube: Optional[Tuple[int, CompressionRule]] = None
    feature_combos: List[Tuple[Tuple[str, int], ...]] = []
    for f_idx in active_indices:
        spec = schema.features[f_idx]
        for val in range(spec.radix):
            feature_combos.append(((spec.name, val),))
    for pos_a, f_a in enumerate(active_indices):
        spec_a = schema.features[f_a]
        for f_b in active_indices[pos_a + 1 :]:
            spec_b = schema.features[f_b]
            for va in range(spec_a.radix):
                for vb in range(spec_b.radix):
                    feature_combos.append(((spec_a.name, va), (spec_b.name, vb)))

    for cond_pairs in feature_combos:
        proj = schema.project_feature_conditions(cond_pairs, active_indices)
        if proj is None:
            continue
        mask_v, match_v = proj
        toks = [
            t
            for t in range(num_tokens)
            if (t & mask_v) == match_v and t not in covered_tokens
        ]
        all_toks = [t for t in range(num_tokens) if (t & mask_v) == match_v]
        if len(all_toks) < 2 or len(toks) != len(all_toks):
            continue
        cond_label = " & ".join(f"{n}=={v}" for n, v in cond_pairs)
        name_suffix = "_".join(f"{n}{v}" for n, v in cond_pairs)
        for c, cls_name in enumerate(classes):
            vals = {quantised_table[c][t] for t in all_toks}
            if len(vals) == 1:
                d_const = next(iter(vals))
                rule = CompressionRule(
                    name=f"exact_const_{cls_name}_{name_suffix}",
                    kind="override_delta",
                    description=(
                        f"Class {cls_name!r} has constant quantised delta {d_const} across "
                        f"all {len(all_toks)} tokens with {cond_label}."
                    ),
                    replaced_part=f"score_delta_subtable[class={cls_name}, {cond_label}]",
                    source="extracted",
                    feature_equals=cond_pairs,
                    class_name=cls_name,
                    delta_value=d_const,
                )
                cand = (len(all_toks), rule)
                if best_cube is None or cand[0] > best_cube[0]:
                    best_cube = cand
    if best_cube is not None and len(found) < max_exact_rules:
        found.append(best_cube[1])

    # 4) Fallback single-cell exact representation if every multi-token cube varied.
    if not found and num_tokens >= 1 and classes:
        d0 = quantised_table[0][0]
        found.append(
            CompressionRule(
                name=f"exact_cell_{classes[0]}_tok_00",
                kind="override_delta",
                description=f"Exact constant replacement for class {classes[0]!r} at token 0.",
                replaced_part=f"score_delta_subtable[class={classes[0]}, tok==0]",
                source="extracted",
                token_layout=tuple(active_indices),
                mask=tok_full_mask,
                match=0,
                class_name=classes[0],
                delta_value=d0,
            )
        )

    return tuple(found)


# ------------------------------------ modular compression step pipeline


@dataclass(frozen=True)
class CompressionConfig:
    """Independent on/off switches for every compression step."""

    prune_inputs: bool = True
    prune_units: bool = True
    apply_rules: bool = True
    quantise: bool = True
    repair: bool = True
    step_order: Tuple[str, ...] = ALL_STEPS
    target_active_inputs: int = 3  # 3 features -> 16 tokens (vs 4 features -> 32 tokens)
    max_static_units: int = 24
    max_extracted_exact_rules: int = 1
    exact_rules_only: bool = False
    custom_task_rules: Optional[Tuple[CompressionRule, ...]] = None

    def __post_init__(self):
        for s in self.step_order:
            if s not in ALL_STEPS:
                raise ValueError(f"unknown compression step {s!r}; expected one of {ALL_STEPS}")
        order = self.step_order
        # Rule masks and proofs are bound to the token layout and table, and
        # both prune steps discard a table that `quantise` has already built.
        for later in ("apply_rules", "quantise"):
            for earlier in ("prune_inputs", "prune_units"):
                if (
                    getattr(self, earlier)
                    and getattr(self, later)
                    and earlier in order
                    and later in order
                    and order.index(later) < order.index(earlier)
                ):
                    raise ValueError(f"{later} must run after {earlier}")

    def is_enabled(self, step_name: str) -> bool:
        return bool(getattr(self, step_name))

    @classmethod
    def with_step_disabled(cls, step_name: str) -> "CompressionConfig":
        if step_name not in ALL_STEPS:
            raise ValueError(f"unknown compression step {step_name!r}")
        return cls(**{step_name: False})

    def to_dict(self) -> dict:
        return {
            "prune_inputs": self.prune_inputs,
            "prune_units": self.prune_units,
            "apply_rules": self.apply_rules,
            "quantise": self.quantise,
            "repair": self.repair,
            "step_order": list(self.step_order),
            "target_active_inputs": self.target_active_inputs,
            "max_static_units": self.max_static_units,
            "max_extracted_exact_rules": self.max_extracted_exact_rules,
            "exact_rules_only": self.exact_rules_only,
        }


@dataclass(frozen=True)
class StepLogEntry:
    """One row of the step-by-step size and validation-score log.

    Pre-export parameter counts/bits and measured `asm.py` firmware instruction
    words live in strictly separate fields (`model_parameters` vs
    `firmware_words`) and are never mixed in one column.
    """

    step_index: int
    step_name: str
    enabled: bool
    active_features: Tuple[str, ...]
    num_units: int
    num_rules: int
    is_quantised: bool
    param_count: int
    param_bits: int
    covered_table_cells: int
    exportable: bool
    non_exportable_reason: Optional[str]
    word_count: Optional[export.WordCount]
    rule_code_words: Optional[int]
    isa_equivalence_passed: Optional[bool]
    isa_combinations_checked: Optional[int]
    validation_score: dict
    model_sha256: str
    firmware_sha256: Optional[str]
    # Tuning trials this step itself spent; `improved` is set only when `repair` ran.
    tuning_trials_used: int = 0
    improved: Optional[bool] = None

    @property
    def measured_firmware_words(self) -> Optional[int]:
        if self.exportable and self.word_count is not None and self.word_count.deployable:
            return self.word_count.total_words
        return None

    def to_dict(self) -> dict:
        fw_block: dict
        if self.word_count is None:
            fw_block = {
                "exportable": False,
                "reason": self.non_exportable_reason,
                "measured_total_words": None,
                "measured_code_words": None,
                "measured_rule_code_words": None,
                "measured_table_words": None,
                "modelled_total_words": None,
                "count_kind": None,
            }
        elif self.word_count.deployable:
            fw_block = {
                "exportable": True,
                "reason": None,
                "measured_total_words": self.word_count.total_words,
                "measured_code_words": self.word_count.code_words,
                "measured_rule_code_words": self.rule_code_words,
                "measured_table_words": self.word_count.table_words,
                "modelled_total_words": None,
                "count_kind": self.word_count.count_kind,
            }
        else:
            fw_block = {
                "exportable": False,
                "reason": self.non_exportable_reason or "exceeds 256-word single-engine limit",
                "measured_total_words": None,
                "measured_code_words": None,
                "measured_rule_code_words": None,
                "measured_table_words": None,
                "modelled_total_words": self.word_count.total_words,
                "count_kind": self.word_count.count_kind,
            }

        return {
            "step_index": self.step_index,
            "step_name": self.step_name,
            "enabled": self.enabled,
            "tuning_trials_used": self.tuning_trials_used,
            "improved": self.improved,
            "active_features": list(self.active_features),
            "num_units": self.num_units,
            "num_rules": self.num_rules,
            "is_quantised": self.is_quantised,
            "covered_table_cells": self.covered_table_cells,
            "model_parameters": {
                "unit": "parameters_and_bits",
                "param_count": self.param_count,
                "param_bits": self.param_bits,
            },
            "firmware_words": fw_block,
            "isa_equivalence": {
                "checked": self.isa_equivalence_passed is not None,
                "passed": self.isa_equivalence_passed,
                "combinations_checked": self.isa_combinations_checked,
                "target": equivalence.TARGET_DESCRIPTION,
            },
            "validation_score": self.validation_score,
            "model_sha256": self.model_sha256,
            "firmware_sha256": self.firmware_sha256,
        }


@dataclass(frozen=True)
class CompressionPipelineResult:
    task: str
    seed: int
    word_budget: int
    schema: FeatureSchema
    config: CompressionConfig
    large_ceiling_model: LargeClassifierModel
    final_state_model: LargeClassifierModel
    exported_model: Optional[RuledIntegerScoreTableModel]
    exported_firmware: Optional[export.FirmwareArtifact]
    active_indices: Tuple[int, ...]
    applied_rules: Tuple[CompressionRule, ...]
    rule_verifications: Tuple[RuleVerification, ...]
    rejected_rules: Tuple[dict, ...]
    step_entries: Tuple[StepLogEntry, ...]
    trials_used: int
    max_trials: int
    ceiling_trials_used: int
    ceiling_max_trials: int
    repair_trials_used: int
    cpu_seconds: float
    wall_seconds: float
    ceiling_cpu_seconds: float
    ceiling_wall_seconds: float
    isa_verification_cpu_seconds: float
    isa_verification_wall_seconds: float

    @property
    def final_num_active_inputs(self) -> int:
        return len(self.active_indices)


def _validation_score_summary(model: harness.ExportedIntegerModel, val_split: harness.TaskSplit) -> dict:
    raw = harness.score_model_on_split(model, val_split)
    return {
        "split": "validation",
        "scorer": raw["scorer"],
        "total": raw["total"],
        "correct": raw["correct"],
        "wrong": raw["wrong"],
        "unknown": raw["unknown"],
        "rates": raw["rates"],
        "times": raw["times"],
    }


class _ISAVerificationTimer:
    """Accumulate the exhaustive checker cost on the same clocks as fitting."""

    def __init__(self, budget: harness.TuningBudget):
        self.budget = budget
        self.cpu_seconds = 0.0
        self.wall_seconds = 0.0

    def check(self, firmware: export.FirmwareArtifact) -> equivalence.EquivalenceReport:
        cpu_start = self.budget.cpu_clock()
        wall_start = self.budget.wall_clock()
        try:
            return equivalence.check_equivalence(firmware)
        finally:
            self.cpu_seconds += max(0.0, self.budget.cpu_clock() - cpu_start)
            self.wall_seconds += max(0.0, self.budget.wall_clock() - wall_start)


def _snapshot_step_entry(
    *,
    step_index: int,
    step_name: str,
    enabled: bool,
    state: LargeClassifierModel,
    val_split: harness.TaskSplit,
    word_budget: int,
    check_isa_equivalence: bool = True,
    verification_timer: Optional[_ISAVerificationTimer] = None,
) -> Tuple[StepLogEntry, Optional[RuledIntegerScoreTableModel], Optional[export.FirmwareArtifact]]:
    # The public pre-export summary omits weights. Hash the full hidden model
    # in memory and only the deployed representation once a table exists.
    predictive_state = state.to_dict() if state.is_exportable_firmware() else asdict(state)
    model_bytes = (json.dumps(predictive_state, indent=2, sort_keys=True) + "\n").encode("utf-8")
    model_sha = hashlib.sha256(model_bytes).hexdigest()

    exported_int: Optional[RuledIntegerScoreTableModel] = None
    fw: Optional[export.FirmwareArtifact] = None
    wc: Optional[export.WordCount] = None
    rule_cw: Optional[int] = None
    eq_passed: Optional[bool] = None
    eq_combos: Optional[int] = None
    fw_sha: Optional[str] = None
    reason: Optional[str] = None

    if not state.is_quantised:
        reason = "unquantised 64-bit floating-point parameters"
    elif state.has_temporal_units:
        reason = "temporal hidden units still active (prune_units disabled)"
    else:
        exported_int = state.to_exported_integer_model()
        rule_cw = exported_int.rule_code_words
        try:
            fw = exported_int.build_firmware(word_budget=word_budget)
            wc = fw.word_count
            fw_sha = fw.sha256()
            if wc.deployable and check_isa_equivalence:
                eq = (
                    verification_timer.check(fw) if verification_timer is not None
                    else equivalence.check_equivalence(fw)
                )
                eq_passed = eq.passed
                eq_combos = eq.combinations_checked
            elif not wc.deployable:
                reason = f"requires {wc.total_words} words (> 256-word single-engine limit)"
        except export.WordBudgetExceededError as exc:
            reason = str(exc)

    exportable = bool(wc is not None and wc.deployable)
    val_score = _validation_score_summary(
        exported_int if exported_int is not None else state,
        val_split,
    )
    entry = StepLogEntry(
        step_index=step_index,
        step_name=step_name,
        enabled=enabled,
        active_features=tuple(state.schema.features[i].name for i in state.active_indices),
        num_units=len(state.units),
        num_rules=len(state.rules),
        is_quantised=state.is_quantised,
        param_count=state.param_count,
        param_bits=state.param_bits,
        covered_table_cells=state.replaced_cells,
        exportable=exportable,
        non_exportable_reason=None if exportable else reason,
        word_count=wc,
        rule_code_words=rule_cw if exportable else None,
        isa_equivalence_passed=eq_passed,
        isa_combinations_checked=eq_combos,
        validation_score=val_score,
        model_sha256=model_sha,
        firmware_sha256=fw_sha if exportable else None,
    )
    # A table that failed the budget check can still be scored, but cannot be
    # returned as an export to the budgeted study method.
    return entry, exported_int if fw is not None else None, fw


def _choose_fitting_input_count(
    schema: FeatureSchema,
    ranked_indices: Sequence[int],
    num_classes: int,
    word_budget: int,
    estimated_rule_words: int,
    requested_inputs: int,
) -> Tuple[int, ...]:
    """Choose the largest top-ranked subset of inputs (<= requested_inputs) fitting `word_budget`."""
    max_k = min(len(ranked_indices), max(1, requested_inputs))
    for k in range(max_k, 0, -1):
        cand_idx = tuple(sorted(ranked_indices[:k]))
        m = schema.num_tokens(cand_idx)
        code_w = export.score_table_code_words(num_classes, m) + estimated_rule_words
        table_w = (num_classes * (m + 1) + 1) // 2
        if code_w + table_w <= word_budget:
            return cand_idx
    return (ranked_indices[0],)


def _step_prune_inputs(
    state: LargeClassifierModel,
    splits: harness.TrainSplits,
    config: CompressionConfig,
    word_budget: int,
) -> LargeClassifierModel:
    schema = state.schema
    if len(state.active_indices) <= 1:
        return state

    # Rank active input features by total L1 readout weight on units that depend on them,
    # weighted by empirical feature activation variance on `splits.train`.
    feat_var: Dict[int, float] = {}
    for f_idx in state.active_indices:
        counts = [0] * schema.features[f_idx].radix
        total = 0
        for ex in splits.train.items:
            for feats, _t in schema.extract_feature_stream(
                ex.waveform(), max_observations=state.max_observations
            ):
                counts[feats[f_idx]] += 1
                total += 1
        if total == 0:
            feat_var[f_idx] = 0.0
        else:
            probs = [c / total for c in counts]
            entropy = -sum(p * math.log(p + 1e-12) for p in probs if p > 0)
            feat_var[f_idx] = entropy + 0.1

    scores_by_feat: List[Tuple[float, int]] = []
    for f_idx in state.active_indices:
        w_l1 = 0.0
        for u_pos, u in enumerate(state.units):
            if f_idx in u.required_inputs:
                share = 1.0 / max(1, len(u.required_inputs))
                w_l1 += share * sum(abs(state.unit_weights[c][u_pos]) for c in range(len(state.classes)))
        # Keep primary pulse/channel band (feature 0) slightly tie-broken upward when equal.
        score = w_l1 * feat_var[f_idx] + (1e-6 if f_idx == 0 else 0.0)
        scores_by_feat.append((score, f_idx))

    scores_by_feat.sort(key=lambda item: (-item[0], item[1]))
    ranked = [f_idx for _sc, f_idx in scores_by_feat]
    # Reserved whether or not `apply_rules` is on, so a paired ablation of
    # that step starts from the same pruned layout.
    est_rule_words = 26
    kept_indices = _choose_fitting_input_count(
        schema,
        ranked,
        len(state.classes),
        word_budget=word_budget,
        estimated_rule_words=est_rule_words,
        requested_inputs=min(config.target_active_inputs, len(state.active_indices) - 1),
    )
    kept_set = set(kept_indices)

    kept_unit_positions = [
        pos for pos, u in enumerate(state.units) if set(u.required_inputs).issubset(kept_set)
    ]
    new_units = tuple(state.units[pos] for pos in kept_unit_positions)
    new_weights = tuple(
        tuple(row[pos] for pos in kept_unit_positions) for row in state.unit_weights
    )
    return LargeClassifierModel(
        method_name=state.method_name,
        task=state.task,
        classes=state.classes,
        schema=state.schema,
        active_indices=kept_indices,
        units=new_units,
        unit_weights=new_weights,
        init_score=state.init_score,
        max_score=state.max_score,
        thresholds=state.thresholds,
        train_split_sha256=state.train_split_sha256,
        rules=state.rules,
        resolved_rules=state.resolved_rules,
        replaced_cells=state.replaced_cells,
        is_quantised=state.is_quantised,
        quantised_table=None,
        max_observations=state.max_observations,
    )


def _step_prune_units(
    state: LargeClassifierModel,
    splits: harness.TrainSplits,
    config: CompressionConfig,
) -> LargeClassifierModel:
    """Drop temporal units and low-attribution static units."""
    num_units = len(state.units)
    act_totals = [0.0] * num_units
    total_steps = 0
    for ex in splits.train.items:
        steps = state.schema.extract_feature_stream(
            ex.waveform(), max_observations=state.max_observations
        )
        prev_f: Optional[Tuple[int, ...]] = None
        for s_idx, (feats, _t) in enumerate(steps):
            total_steps += 1
            for pos, u in enumerate(state.units):
                a = u.activate(feats, prev_f, s_idx)
                if a != 0.0:
                    act_totals[pos] += abs(a)
            prev_f = feats

    denom = max(1.0, float(total_steps))
    static_candidates: List[Tuple[float, int]] = []
    for pos, u in enumerate(state.units):
        if u.is_temporal:
            continue
        l1_w = sum(abs(state.unit_weights[c][pos]) for c in range(len(state.classes)))
        mean_act = (act_totals[pos] / denom) + 0.02
        static_candidates.append((l1_w * mean_act, pos))

    static_candidates.sort(key=lambda item: (-item[0], item[1]))
    cap = min(max(4, config.max_static_units), max(1, len(static_candidates) - 1))
    kept_positions = sorted(pos for _imp, pos in static_candidates[:cap])

    new_units = tuple(state.units[pos] for pos in kept_positions)
    new_weights = tuple(
        tuple(row[pos] for pos in kept_positions) for row in state.unit_weights
    )
    return LargeClassifierModel(
        method_name=state.method_name,
        task=state.task,
        classes=state.classes,
        schema=state.schema,
        active_indices=state.active_indices,
        units=new_units,
        unit_weights=new_weights,
        init_score=state.init_score,
        max_score=state.max_score,
        thresholds=state.thresholds,
        train_split_sha256=state.train_split_sha256,
        rules=state.rules,
        resolved_rules=state.resolved_rules,
        replaced_cells=state.replaced_cells,
        is_quantised=state.is_quantised,
        quantised_table=None,
        max_observations=state.max_observations,
    )


def _step_apply_rules(
    state: LargeClassifierModel,
    splits: harness.TrainSplits,
    config: CompressionConfig,
    word_budget: int,
) -> Tuple[LargeClassifierModel, Tuple[RuleVerification, ...], Tuple[dict, ...]]:
    # An already-quantised table may have been repaired. Use that deployed
    # representation for extraction, the proof and baking, as well as scoring.
    before_q_table = state.quantised_table
    if before_q_table is None:
        before_q_table = state.project_quantised_table()
    extracted = extract_exact_rules_from_table(
        schema=state.schema,
        active_indices=state.active_indices,
        classes=state.classes,
        quantised_table=before_q_table,
        max_exact_rules=config.max_extracted_exact_rules,
    )
    task_rules = (
        config.custom_task_rules
        if config.custom_task_rules is not None
        else default_rules_for_task(splits.task, state.classes)
    )

    kept_rules: List[CompressionRule] = []
    kept_resolved: List[ResolvedRule] = []
    verifications: List[RuleVerification] = []
    rejected: List[dict] = []

    num_classes = len(state.classes)
    num_tokens = state.schema.num_tokens(state.active_indices)
    table_words = (num_classes * (num_tokens + 1) + 1) // 2

    for candidate in (*extracted, *task_rules):
        rule = candidate.bind_layout(state.active_indices)
        resolved = rule.resolve(state.schema, state.active_indices, state.classes)
        if resolved is None:
            reason = rule.drop_reason(state.schema, state.active_indices, state.classes)
            rejected.append(_dropped_rule(rule, reason))
            continue
        rv = verify_rule_by_enumeration(
            rule=rule,
            schema=state.schema,
            active_indices=state.active_indices,
            classes=state.classes,
            before_quantised_weights=before_q_table,
            validation_split=splits.validation,
            max_score=int(round(state.max_score)),
            init_score=int(round(state.init_score)),
            temporal_model=state if state.has_temporal_units else None,
            max_observations=state.max_observations,
            prior_rules=tuple(kept_resolved),
        )
        if config.exact_rules_only and rv.exactness != "exact":
            rejected.append(_dropped_rule(rule, "approximate rule with exact_rules_only set"))
            continue
        trial_resolved = tuple(kept_resolved + [resolved])
        code_w = ruled_score_table_code_words(num_classes, num_tokens, trial_resolved)
        if code_w + table_words > word_budget:
            rejected.append(
                _dropped_rule(
                    rule,
                    f"needs {code_w + table_words} words, over word_budget={word_budget}",
                )
            )
            continue
        # The proof is about a quantised representation. If the active model
        # is floating point, even a provably exact integer override can affect
        # its predictions. Measure that effect before moving to the next rule.
        active_validation = _active_rule_validation(
            state, splits.validation, tuple(kept_resolved), trial_resolved
        )
        kept_rules.append(rule)
        kept_resolved.append(resolved)
        verifications.append(replace(rv, active_model_validation=active_validation))

    next_q_table = state.quantised_table
    if state.is_quantised and not state.has_temporal_units:
        next_q_table = _bake_rules_into_table(before_q_table, tuple(kept_resolved))

    locked = _locked_cell_mask(num_classes, num_tokens, kept_resolved)
    new_state = replace(
        state,
        rules=tuple(kept_rules),
        resolved_rules=tuple(kept_resolved),
        replaced_cells=sum(sum(row) for row in locked),
        quantised_table=next_q_table,
    )
    return new_state, tuple(verifications), tuple(rejected)


def _active_rule_validation(
    state: LargeClassifierModel,
    validation: harness.TaskSplit,
    prior_rules: Tuple[ResolvedRule, ...],
    trial_rules: Tuple[ResolvedRule, ...],
) -> dict:
    """Compare answer and commit time on the representation scored at apply_rules."""
    before = replace(state, resolved_rules=prior_rules)
    after = replace(state, resolved_rules=trial_rules)
    disagreements = 0
    for example in validation.items:
        waveform = example.waveform()
        if before.classify(waveform) != after.classify(waveform):
            disagreements += 1
    checked = len(validation.items)
    if state.is_exportable_firmware():
        representation = "quantised_score_table"
    elif state.is_quantised:
        representation = "quantised_temporal_model"
    else:
        representation = "floating_point_hidden_model"
    return {
        "representation": representation,
        "examples_checked": checked,
        "prediction_disagreements": disagreements,
        "prediction_disagreement_rate": round(disagreements / checked, 6) if checked else 0.0,
    }


def _dropped_rule(rule: CompressionRule, reason: str) -> dict:
    return {
        "name": rule.name,
        "source": rule.source,
        "replaced_part": rule.replaced_part,
        "reason": reason,
    }


def _bake_rules_into_table(
    table: Tuple[Tuple[int, ...], ...],
    resolved_rules: Sequence[ResolvedRule],
) -> Tuple[Tuple[int, ...], ...]:
    """Preserve every reachable lookup and materialise its final override, if any."""
    locked = _locked_cell_mask(len(table), len(table[0]), resolved_rules)
    return tuple(
        tuple(
            apply_delta_override_rules(tok, c, 0, resolved_rules) if locked[c][tok] else delta
            for tok, delta in enumerate(row)
        )
        for c, row in enumerate(table)
    )


def _step_quantise(state: LargeClassifierModel) -> LargeClassifierModel:
    if state.is_quantised:
        return state
    state = replace(
        state,
        init_score=float(max(0, min(63, round(state.init_score)))),
        max_score=63.0,
        thresholds=tuple(float(max(1, min(63, round(t)))) for t in state.thresholds),
        is_quantised=True,
    )
    if state.has_temporal_units:
        weights = tuple(
            tuple(float(max(-32, min(31, round(w)))) for w in row)
            for row in state.unit_weights
        )
        return replace(state, unit_weights=weights, quantised_table=None)

    return replace(
        state,
        method_name="compressed-ruled-score-table",
        quantised_table=_bake_rules_into_table(state.project_quantised_table(), state.resolved_rules),
    )


def _locked_cell_mask(
    num_classes: int,
    num_tokens: int,
    resolved_rules: Sequence[ResolvedRule],
) -> List[List[bool]]:
    """A column can be read even when its own raw token remaps elsewhere."""
    locked = [[True] * num_tokens for _ in range(num_classes)]
    for raw in range(num_tokens):
        skipped, dest = apply_token_rules(raw, resolved_rules)
        if not skipped:
            for row in locked:
                row[dest] = False
    for rule in resolved_rules:
        if rule.kind == "override_delta":
            for tok in range(num_tokens):
                if (tok & rule.mask) == rule.match:
                    locked[rule.class_index][tok] = True
    return locked


def _step_repair(
    state: LargeClassifierModel,
    splits: harness.TrainSplits,
    seed: int,
    budget: harness.TuningTracker,
) -> LargeClassifierModel:
    """Repair accuracy on `splits.train` (validated on `splits.validation`) keeping pruned structure & rules fixed."""
    rng = random.Random(seed ^ 0x918_BEEF)
    classes = state.classes
    num_classes = len(classes)
    class_to_idx = {c: i for i, c in enumerate(classes)}

    if not state.is_exportable_firmware() or state.quantised_table is None:
        # Float / temporal repair fallback when `quantise` or `prune_units` was toggled off.
        if budget.remaining_trials < 1:
            return state
        best_state = state
        best_val = harness.score_model_on_split(state, splits.validation)
        best_key = (
            best_val["correct"] - 3 * best_val["wrong"],
            -best_val["wrong"],
            best_val["correct"],
        )
        with budget.trial():
            w_mut = [list(row) for row in state.unit_weights]
            for ex in splits.train.items:
                ans, _t = state.classify(ex.waveform())
                if ans == ex.label:
                    continue
                target_idx = class_to_idx.get(ex.label)
                steps = state.schema.extract_feature_stream(
                    ex.waveform(), max_observations=state.max_observations
                )
                prev_f = None
                for s_i, (feats, _tns) in enumerate(steps):
                    for pos, u in enumerate(state.units):
                        a = u.activate(feats, prev_f, s_i)
                        if a == 0.0:
                            continue
                        if target_idx is not None:
                            w_mut[target_idx][pos] += 0.08 * a
                        if ans in class_to_idx:
                            w_mut[class_to_idx[ans]][pos] -= 0.10 * a
                    prev_f = feats
            if state.is_quantised:
                w_tup = tuple(
                    tuple(float(max(-32, min(31, int(round(v))))) for v in row) for row in w_mut
                )
            else:
                w_tup = tuple(tuple(row) for row in w_mut)
            cand = LargeClassifierModel(
                method_name=state.method_name,
                task=state.task,
                classes=state.classes,
                schema=state.schema,
                active_indices=state.active_indices,
                units=state.units,
                unit_weights=w_tup,
                init_score=state.init_score,
                max_score=state.max_score,
                thresholds=state.thresholds,
                train_split_sha256=state.train_split_sha256,
                rules=state.rules,
                resolved_rules=state.resolved_rules,
                replaced_cells=state.replaced_cells,
                is_quantised=state.is_quantised,
                quantised_table=None,
                max_observations=state.max_observations,
            )
            v = harness.score_model_on_split(cand, splits.validation)
            k = (v["correct"] - 3 * v["wrong"], -v["wrong"], v["correct"])
            if k > best_key:
                best_state = cand
        return best_state

    # Exportable quantised score-table repair: fit free integer table weights & thresholds
    # on `splits.train` with rules active, choosing best candidate on `splits.validation`.
    num_tokens = state.schema.num_tokens(state.active_indices)
    locked = _locked_cell_mask(num_classes, num_tokens, state.resolved_rules)
    tok_rules = tuple(
        r for r in state.resolved_rules if r.kind in ("skip_step", "remap_token")
    )

    pos_counts = [[0] * num_tokens for _ in range(num_classes)]
    neg_counts = [[0] * num_tokens for _ in range(num_classes)]
    pos_totals = [0] * num_classes
    neg_totals = [0] * num_classes

    train_items = list(splits.train.items)
    rng.shuffle(train_items)
    train_streams: List[Tuple[Optional[int], List[Tuple[int, int]]]] = []
    for ex in train_items:
        stream = state.schema.extract_token_stream(
            ex.waveform(), state.active_indices, max_observations=state.max_observations
        )
        t_idx = class_to_idx.get(ex.label)
        train_streams.append((t_idx, stream))
        for raw_tok, _t_ns in stream:
            skipped, tok = apply_token_rules(raw_tok, tok_rules)
            if skipped:
                continue
            for c in range(num_classes):
                if c == t_idx:
                    pos_counts[c][tok] += 1
                    pos_totals[c] += 1
                else:
                    neg_counts[c][tok] += 1
                    neg_totals[c] += 1

    best_state = state
    base_val = harness.score_model_on_split(state.to_exported_integer_model(), splits.validation)
    best_key = (
        base_val["correct"] - 3 * base_val["wrong"],
        -base_val["wrong"],
        base_val["correct"],
    )

    repair_grid = [
        (0.55, 6.5, int(round(state.thresholds[0])), 1),
        (0.35, 7.5, max(24, min(58, int(round(state.thresholds[0])) - 4)), 1),
        (0.75, 5.5, max(24, min(58, int(round(state.thresholds[0])) + 4)), 2),
        (0.0, 7.0, 38, 1),
    ]
    n_repair = min(budget.remaining_trials, len(repair_grid))
    for blend, scale, thresh_val, drift in repair_grid[:n_repair]:
        with budget.trial():
            new_tbl = [list(row) for row in state.quantised_table]
            for c in range(num_classes):
                dp = pos_totals[c] + 1.5 * num_tokens
                dn = neg_totals[c] + 1.5 * num_tokens
                for tok in range(num_tokens):
                    if locked[c][tok]:
                        continue
                    p = (pos_counts[c][tok] + 1.5) / dp
                    q = (neg_counts[c][tok] + 1.5) / dn
                    data_delta = int(round(scale * math.log(p / q))) - drift
                    blended = int(round(blend * state.quantised_table[c][tok] + (1.0 - blend) * data_delta))
                    new_tbl[c][tok] = max(-32, min(31, blended))

            # One pass of integer mistake-driven repair on `splits.train`.
            cand_thresh = tuple([max(1, min(63, thresh_val))] * num_classes)
            probe_model = RuledIntegerScoreTableModel(
                method_name=state.method_name,
                task=state.task,
                classes=classes,
                schema=state.schema,
                active_indices=state.active_indices,
                init_score=int(round(state.init_score)),
                max_score=63,
                thresholds=cand_thresh,
                weights=tuple(tuple(r) for r in new_tbl),
                rules=state.rules,
                resolved_rules=state.resolved_rules,
                max_observations=state.max_observations,
            )
            for t_idx, stream in train_streams:
                ans, _t = probe_model.classify_token_stream(stream)
                expected_label = classes[t_idx] if t_idx is not None else None
                if ans == expected_label:
                    continue
                wrong_idx = class_to_idx.get(ans) if ans is not None else None
                for raw_tok, _tns in stream[:16]:
                    skipped, tok = apply_token_rules(raw_tok, tok_rules)
                    if skipped:
                        continue
                    if t_idx is not None and not locked[t_idx][tok]:
                        new_tbl[t_idx][tok] = max(-32, min(31, new_tbl[t_idx][tok] + 1))
                    if wrong_idx is not None and not locked[wrong_idx][tok]:
                        new_tbl[wrong_idx][tok] = max(-32, min(31, new_tbl[wrong_idx][tok] - 1))

            repaired_q = _bake_rules_into_table(
                tuple(tuple(r) for r in new_tbl), state.resolved_rules
            )
            cand_state = replace(
                state,
                thresholds=tuple(float(t) for t in cand_thresh),
                quantised_table=repaired_q,
            )
            v = harness.score_model_on_split(
                cand_state.to_exported_integer_model(), splits.validation
            )
            k = (v["correct"] - 3 * v["wrong"], -v["wrong"], v["correct"])
            if k > best_key:
                best_key = k
                best_state = cand_state

    return best_state


def run_compression_pipeline(
    splits: harness.TrainSplits,
    *,
    seed: int,
    word_budget: int = 256,
    tuning_budget: Optional[harness.TuningBudget] = None,
    tracker: Optional[harness.TuningTracker] = None,
    config: Optional[CompressionConfig] = None,
    max_observations: int = 64,
) -> CompressionPipelineResult:
    """Train the large ceiling model and execute configured modular compression steps."""
    harness.assert_not_contest_seed(seed)
    harness.assert_not_contest_split(splits.train)
    harness.assert_not_contest_split(splits.validation)

    cfg = config or CompressionConfig()
    if tracker is None:
        tb = tuning_budget or harness.TuningBudget(max_trials=4, max_cpu_seconds=45.0)
        tracker = harness.TuningTracker(tb)
    verification_timer = _ISAVerificationTimer(tracker.budget)

    # Split trials cleanly between ceiling search and post-quantisation repair.
    total_avail = max(1, tracker.remaining_trials)
    # The repair ablation leaves its reserved trials unused.
    repair_reserve = min(2, total_avail - 1)
    large_trial_cap = total_avail - repair_reserve

    large_trainer = LargeModelMethod(max_observations=max_observations)
    # Mirror sub-tracker trials onto outer `tracker` so `TuningTracker` enforces one cap.
    trials_before = tracker.trials_used
    cpu_before, wall_before = tracker.cpu_seconds, tracker.wall_seconds
    ceiling_model = _train_large_with_outer_tracker(
        large_trainer, splits, seed=seed, outer=tracker, max_sub_trials=large_trial_cap
    )
    ceiling_trials = tracker.trials_used - trials_before
    ceiling_cpu = tracker.cpu_seconds - cpu_before
    ceiling_wall = tracker.wall_seconds - wall_before
    repair_trials = 0

    entries: List[StepLogEntry] = []
    # Per-step snapshots are for reporting. Unlike candidate scoring in the
    # training steps, they do not participate in search or spend its budget.
    with tracker.exclude_time():
        entry0, exp_int, exp_fw = _snapshot_step_entry(
            step_index=0,
            step_name="large_ceiling",
            enabled=True,
            state=ceiling_model,
            val_split=splits.validation,
            word_budget=word_budget,
            verification_timer=verification_timer,
        )
    entries.append(replace(entry0, tuning_trials_used=ceiling_trials))

    state = ceiling_model
    verifications: Tuple[RuleVerification, ...] = ()
    rejected_rules: Tuple[dict, ...] = ()

    for idx, step_name in enumerate(cfg.step_order, start=1):
        enabled = cfg.is_enabled(step_name)
        step_trials = 0
        improved: Optional[bool] = None
        if enabled:
            if step_name == "prune_inputs":
                state = _step_prune_inputs(state, splits, cfg, word_budget=word_budget)
            elif step_name == "prune_units":
                state = _step_prune_units(state, splits, cfg)
            elif step_name == "apply_rules":
                state, verifications, rejected_rules = _step_apply_rules(
                    state, splits, cfg, word_budget=word_budget
                )
            elif step_name == "quantise":
                state = _step_quantise(state)
            elif step_name == "repair":
                before_state, before_trials = state, tracker.trials_used
                state = _step_repair(state, splits, seed=seed, budget=tracker)
                step_trials = tracker.trials_used - before_trials
                repair_trials += step_trials
                # `_step_repair` returns its input unless a candidate scores strictly better.
                improved = state is not before_state
        with tracker.exclude_time():
            step_entry, exp_int, exp_fw = _snapshot_step_entry(
                step_index=idx,
                step_name=step_name,
                enabled=enabled,
                state=state,
                val_split=splits.validation,
                word_budget=word_budget,
                verification_timer=verification_timer,
            )
        entries.append(replace(step_entry, tuning_trials_used=step_trials, improved=improved))

    tracker.check_time()
    return CompressionPipelineResult(
        task=splits.task,
        seed=seed,
        word_budget=word_budget,
        schema=state.schema,
        config=cfg,
        large_ceiling_model=ceiling_model,
        final_state_model=state,
        exported_model=exp_int,
        exported_firmware=exp_fw,
        active_indices=state.active_indices,
        applied_rules=state.rules,
        rule_verifications=verifications,
        rejected_rules=rejected_rules,
        step_entries=tuple(entries),
        trials_used=tracker.trials_used,
        max_trials=tracker.max_trials,
        ceiling_trials_used=ceiling_trials,
        ceiling_max_trials=large_trial_cap,
        repair_trials_used=repair_trials,
        cpu_seconds=tracker.cpu_seconds,
        wall_seconds=tracker.wall_seconds,
        ceiling_cpu_seconds=ceiling_cpu,
        ceiling_wall_seconds=ceiling_wall,
        isa_verification_cpu_seconds=verification_timer.cpu_seconds,
        isa_verification_wall_seconds=verification_timer.wall_seconds,
    )


def _train_large_with_outer_tracker(
    trainer: LargeModelMethod,
    splits: harness.TrainSplits,
    *,
    seed: int,
    outer: harness.TuningTracker,
    max_sub_trials: int,
) -> LargeClassifierModel:
    """Run `LargeModelMethod` while charging every trial directly to `outer`."""

    class _CappedView:
        def __init__(self, parent: harness.TuningTracker, cap: int):
            self._parent = parent
            self._cap = cap
            self._used = 0

        @property
        def max_trials(self) -> int:
            return self._cap

        @property
        def remaining_trials(self) -> int:
            return min(self._parent.remaining_trials, max(0, self._cap - self._used))

        def trial(self):
            self._used += 1
            return self._parent.trial()

    view = _CappedView(outer, max_sub_trials)
    return trainer.train_large(splits, seed=seed, budget=view)  # type: ignore[arg-type]


# ---------------- StudyMethod arms: compressed, direct+rules, distilled


class CompressedModelMethod(harness.StudyMethod):
    """`StudyMethod` wrapper around the modular Phase 1 compression pipeline."""

    name = "compressed-ruled-score-table"

    def __init__(
        self,
        config: Optional[CompressionConfig] = None,
        max_observations: int = 64,
    ):
        self.config = config or CompressionConfig()
        self.max_observations = max_observations

    def train(
        self,
        splits: harness.TrainSplits,
        seed: int,
        budget: harness.TuningTracker,
        word_budget: int,
    ) -> RuledIntegerScoreTableModel:
        res = run_compression_pipeline(
            splits,
            seed=seed,
            word_budget=word_budget,
            tracker=budget,
            config=self.config,
            max_observations=self.max_observations,
        )
        if res.exported_model is None:
            raise export.WordBudgetExceededError(
                f"compressed pipeline state is not exportable within word_budget={word_budget}"
            )
        return res.exported_model


class DirectWithRulesMethod(harness.StudyMethod):
    """Direct score-table arm given the exact same rules (`rule_code_words` in `word_budget`)."""

    name = "direct-with-rules"

    def __init__(
        self,
        rules: Sequence[CompressionRule] = (),
        active_indices: Optional[Sequence[int]] = None,
        max_observations: int = 64,
    ):
        self.rules = tuple(rules)
        self.requested_active_indices = (
            tuple(active_indices) if active_indices is not None else None
        )
        self.max_observations = max_observations

    def _choose_active_indices(
        self,
        schema: FeatureSchema,
        classes: Sequence[str],
        word_budget: int,
    ) -> Tuple[Tuple[int, ...], Tuple[ResolvedRule, ...]]:
        def resolve_all(idx: Tuple[int, ...]) -> Tuple[ResolvedRule, ...]:
            bound = (rule.resolve(schema, idx, classes) for rule in self.rules)
            return tuple(r for r in bound if r is not None)

        layouts = {rule.token_layout for rule in self.rules if rule.token_layout is not None}
        if layouts:
            if len(layouts) != 1:
                raise ValueError("shared rules require different token layouts")
            (layout,) = layouts
            if self.requested_active_indices is not None and self.requested_active_indices != layout:
                raise ValueError("requested inputs conflict with the shared rules' token layout")
            resolved = resolve_all(layout)
            if len(resolved) != len(self.rules):
                raise ValueError("cannot resolve every shared rule on its originating layout")
            return layout, resolved

        if self.requested_active_indices is not None:
            idx_tup = self.requested_active_indices
            return idx_tup, resolve_all(idx_tup)

        num_classes = len(classes)
        # Try decreasing prefixes of schema features so `code_words (incl. rules) + table_words <= word_budget`.
        candidates: List[Tuple[int, ...]] = [
            tuple(range(k)) for k in range(schema.num_features, 0, -1)
        ]
        # Also include single-bit feature `(1,)` (`M = 2`) for very tight budgets where feature 0 has radix 4.
        if schema.num_features >= 2 and schema.features[1].radix < schema.features[0].radix:
            candidates.append((1,))
        # The smallest layout that keeps every feature-citing rule.
        cited = tuple(
            sorted({schema.feature_index(n) for rule in self.rules for n, _v in rule.feature_equals})
        )
        if cited and cited not in candidates:
            candidates.append(cited)
        # The control must run the shared rules: never shrink the table by dropping one.
        candidates = [
            idx
            for idx in candidates
            if all(rule._token_condition(schema, idx)[1] is None for rule in self.rules)
        ]
        if not candidates:
            raise export.WordBudgetExceededError("no input layout can express every shared rule")

        for cand_idx in candidates:
            resolved = resolve_all(cand_idx)
            m = schema.num_tokens(cand_idx)
            code_w = ruled_score_table_code_words(num_classes, m, resolved)
            table_w = (num_classes * (m + 1) + 1) // 2
            if code_w + table_w <= word_budget:
                return cand_idx, resolved

        raise export.WordBudgetExceededError(
            f"no input layout fits the shared rules and score table in {word_budget} words"
        )

    def train(
        self,
        splits: harness.TrainSplits,
        seed: int,
        budget: harness.TuningTracker,
        word_budget: int,
    ) -> RuledIntegerScoreTableModel:
        harness.assert_not_contest_seed(seed)
        harness.assert_not_contest_split(splits.train)
        harness.assert_not_contest_split(splits.validation)

        schema = schema_for_task(splits.task)
        classes = splits.train.classes
        num_classes = len(classes)
        class_to_idx = {c: i for i, c in enumerate(classes)}
        active_indices, resolved_rules = self._choose_active_indices(
            schema, classes, word_budget
        )
        num_tokens = schema.num_tokens(active_indices)
        # The model manifest must list only rules that actually run.
        run_names = {r.name for r in resolved_rules}
        run_rules = tuple(r for r in self.rules if r.name in run_names)
        locked = _locked_cell_mask(num_classes, num_tokens, resolved_rules)
        tok_rules = tuple(
            r for r in resolved_rules if r.kind in ("skip_step", "remap_token")
        )

        rng = random.Random(seed)
        train_items = list(splits.train.items)
        rng.shuffle(train_items)

        pos_counts = [[0] * num_tokens for _ in range(num_classes)]
        neg_counts = [[0] * num_tokens for _ in range(num_classes)]
        pos_totals = [0] * num_classes
        neg_totals = [0] * num_classes

        for ex in train_items:
            stream = schema.extract_token_stream(
                ex.waveform(), active_indices, max_observations=self.max_observations
            )
            t_idx = class_to_idx.get(ex.label)
            for raw_tok, _t_ns in stream:
                skipped, tok = apply_token_rules(raw_tok, tok_rules)
                if skipped:
                    continue
                for c in range(num_classes):
                    if c == t_idx:
                        pos_counts[c][tok] += 1
                        pos_totals[c] += 1
                    else:
                        neg_counts[c][tok] += 1
                        neg_totals[c] += 1

        grid = [
            (1.0, 6.0, 38, 1),
            (2.0, 7.0, 42, 1),
            (1.0, 5.0, 32, 0),
            (2.0, 8.0, 46, 2),
            (3.0, 6.0, 36, 1),
            (1.5, 7.0, 44, 1),
        ]
        if len(grid) < budget.max_trials:
            for extra in range(len(grid), budget.max_trials):
                grid.append(
                    (1.0 + (extra % 4), 5.0 + (extra % 4), 30 + 2 * (extra % 10), extra % 3)
                )
        order = list(range(len(grid)))
        rng.shuffle(order)

        n_to_run = min(budget.remaining_trials, len(order))
        if n_to_run < 1:
            with budget.trial():
                pass

        best_model: Optional[RuledIntegerScoreTableModel] = None
        best_key: Optional[Tuple[int, int, int]] = None

        for idx in order[:n_to_run]:
            alpha, scale, thresh_val, drift = grid[idx]
            with budget.trial():
                raw_rows: List[Tuple[int, ...]] = []
                for c in range(num_classes):
                    dp = pos_totals[c] + alpha * num_tokens
                    dn = neg_totals[c] + alpha * num_tokens
                    row: List[int] = []
                    for tok in range(num_tokens):
                        if locked[c][tok]:
                            row.append(0)
                            continue
                        p = (pos_counts[c][tok] + alpha) / dp
                        q = (neg_counts[c][tok] + alpha) / dn
                        d = int(round(scale * math.log(p / q))) - drift
                        row.append(max(-16, min(16, d)))
                    raw_rows.append(tuple(row))

                baked = _bake_rules_into_table(tuple(raw_rows), resolved_rules)
                cand = RuledIntegerScoreTableModel(
                    method_name=self.name,
                    task=splits.task,
                    classes=classes,
                    schema=schema,
                    active_indices=active_indices,
                    init_score=16,
                    max_score=63,
                    thresholds=tuple([max(1, min(63, thresh_val))] * num_classes),
                    weights=baked,
                    rules=run_rules,
                    resolved_rules=resolved_rules,
                    max_observations=self.max_observations,
                )
                # Enforce `word_budget` WITH `rule_code_words` included!
                cand.build_firmware(word_budget=word_budget)
                val_summary = harness.score_model_on_split(cand, splits.validation)
                key = (
                    val_summary["correct"] - 3 * val_summary["wrong"],
                    -val_summary["wrong"],
                    val_summary["correct"],
                )
                if best_key is None or key > best_key:
                    best_key = key
                    best_model = cand

        assert best_model is not None
        return best_model


class DistilledScoreTableMethod(harness.StudyMethod):
    """Small integer score-table arm distilled from the large model on `splits.train` ONLY."""

    name = "distilled-score-table"

    def __init__(
        self,
        teacher: Optional[object] = None,
        num_tokens: Optional[int] = None,
        max_observations: int = 64,
    ):
        self.teacher = teacher
        self.requested_num_tokens = num_tokens
        self.max_observations = max_observations

    def _choose_num_tokens(self, num_classes: int, word_budget: int) -> int:
        if self.requested_num_tokens is not None:
            return self.requested_num_tokens
        for cand in (32, 24, 16, 12, 8, 4, 2):
            code_w = export.score_table_code_words(num_classes, cand)
            table_w = (num_classes * (cand + 1) + 1) // 2
            if code_w + table_w <= word_budget:
                return cand
        return 2

    def train(
        self,
        splits: harness.TrainSplits,
        seed: int,
        budget: harness.TuningTracker,
        word_budget: int,
    ) -> harness.IntegerScoreTableModel:
        harness.assert_not_contest_seed(seed)
        harness.assert_not_contest_split(splits.train)
        harness.assert_not_contest_split(splits.validation)

        classes = splits.train.classes
        num_classes = len(classes)
        num_tokens = self._choose_num_tokens(num_classes, word_budget)

        teacher = self.teacher
        if teacher is None:
            total_avail = max(1, budget.remaining_trials)
            teacher_cap = max(1, total_avail // 2) if total_avail >= 2 else 1
            teacher = _train_large_with_outer_tracker(
                LargeModelMethod(max_observations=self.max_observations),
                splits,
                seed=seed,
                outer=budget,
                max_sub_trials=teacher_cap,
            )
            if budget.remaining_trials < 1:
                # Single-trial budget case: distil deterministically inside that trial's teacher targets.
                return self._fit_from_teacher_without_extra_trial(
                    teacher, splits, seed=seed, num_tokens=num_tokens, word_budget=word_budget
                )
        else:
            t_sha = getattr(teacher, "train_split_sha256", None)
            if t_sha != splits.train.sha256:
                raise ValueError(
                    f"distillation teacher train_split_sha256 ({t_sha!r}) does not match "
                    f"splits.train.sha256 ({splits.train.sha256!r})"
                )

        rng = random.Random(seed)
        train_items = list(splits.train.items)
        rng.shuffle(train_items)

        # Query teacher soft outputs STRICTLY on `splits.train` (never validation or test).
        train_streams_and_wfs = [
            (
                ex.waveform(),
                harness.quantise_waveform_tokens(ex.waveform(), num_tokens)[
                    : self.max_observations
                ],
            )
            for ex in train_items
        ]

        grid = [
            (3.0, 1.0, 7.0, 38, 1),
            (5.0, 1.5, 8.0, 40, 1),
            (2.0, 1.0, 6.0, 34, 0),
            (4.0, 2.0, 7.5, 44, 1),
            (6.0, 1.0, 9.0, 36, 1),
            (3.5, 2.0, 6.5, 42, 2),
        ]
        if len(grid) < budget.max_trials:
            for extra in range(len(grid), budget.max_trials):
                grid.append(
                    (
                        2.0 + float(extra % 5),
                        1.0 + 0.5 * (extra % 3),
                        6.0 + float(extra % 4),
                        32 + 2 * (extra % 8),
                        extra % 3,
                    )
                )
        order = list(range(len(grid)))
        rng.shuffle(order)

        n_to_run = min(budget.remaining_trials, len(order))
        if n_to_run < 1:
            with budget.trial():
                pass

        best_student: Optional[harness.IntegerScoreTableModel] = None
        best_key: Optional[Tuple[int, int, int]] = None

        for idx in order[:n_to_run]:
            temp, alpha, scale, thresh_val, drift = grid[idx]
            with budget.trial():
                cand = self._distil_one_candidate(
                    teacher=teacher,
                    train_streams_and_wfs=train_streams_and_wfs,
                    task=splits.task,
                    classes=classes,
                    num_tokens=num_tokens,
                    temperature=temp,
                    alpha=alpha,
                    scale=scale,
                    thresh_val=thresh_val,
                    drift=drift,
                    word_budget=word_budget,
                )
                val_summary = harness.score_model_on_split(cand, splits.validation)
                key = (
                    val_summary["correct"] - 3 * val_summary["wrong"],
                    -val_summary["wrong"],
                    val_summary["correct"],
                )
                if best_key is None or key > best_key:
                    best_key = key
                    best_student = cand

        assert best_student is not None
        return best_student

    def _distil_one_candidate(
        self,
        *,
        teacher: object,
        train_streams_and_wfs: Sequence[Tuple[object, List[Tuple[int, int]]]],
        task: str,
        classes: Tuple[str, ...],
        num_tokens: int,
        temperature: float,
        alpha: float,
        scale: float,
        thresh_val: int,
        drift: int,
        word_budget: int,
    ) -> harness.IntegerScoreTableModel:
        num_classes = len(classes)
        soft_pos = [[0.0] * num_tokens for _ in range(num_classes)]
        soft_neg = [[0.0] * num_tokens for _ in range(num_classes)]
        pos_tot = [0.0] * num_classes
        neg_tot = [0.0] * num_classes

        for wf, toks in train_streams_and_wfs:
            if not toks:
                continue
            probs = teacher.predict_soft_targets(wf, temperature=temperature)  # type: ignore[attr-defined]
            for tok, _t_ns in toks:
                for c, cls_name in enumerate(classes):
                    p_c = float(probs[cls_name])
                    q_c = max(0.0, 1.0 - p_c)
                    soft_pos[c][tok] += p_c
                    soft_neg[c][tok] += q_c
                    pos_tot[c] += p_c
                    neg_tot[c] += q_c

        weights: List[Tuple[int, ...]] = []
        for c in range(num_classes):
            dp = pos_tot[c] + alpha * num_tokens
            dn = neg_tot[c] + alpha * num_tokens
            row: List[int] = []
            for tok in range(num_tokens):
                p = (soft_pos[c][tok] + alpha) / dp
                q = (soft_neg[c][tok] + alpha) / dn
                delta = int(round(scale * math.log(p / q))) - drift
                row.append(max(-16, min(16, delta)))
            weights.append(tuple(row))

        cand = harness.IntegerScoreTableModel(
            method_name=self.name,
            task=task,
            classes=classes,
            num_tokens=num_tokens,
            init_score=16,
            max_score=63,
            thresholds=tuple([max(1, min(63, thresh_val))] * num_classes),
            weights=tuple(weights),
            max_observations=self.max_observations,
        )
        cand.build_firmware(word_budget=word_budget)
        return cand

    def _fit_from_teacher_without_extra_trial(
        self,
        teacher: object,
        splits: harness.TrainSplits,
        *,
        seed: int,
        num_tokens: int,
        word_budget: int,
    ) -> harness.IntegerScoreTableModel:
        rng = random.Random(seed)
        items = list(splits.train.items)
        rng.shuffle(items)
        pairs = [
            (
                ex.waveform(),
                harness.quantise_waveform_tokens(ex.waveform(), num_tokens)[
                    : self.max_observations
                ],
            )
            for ex in items
        ]
        return self._distil_one_candidate(
            teacher=teacher,
            train_streams_and_wfs=pairs,
            task=splits.task,
            classes=splits.train.classes,
            num_tokens=num_tokens,
            temperature=3.0,
            alpha=1.0,
            scale=7.0,
            thresh_val=38,
            drift=1,
            word_budget=word_budget,
        )


# ------------------------------- plain-data step log & rule manifests


def build_phase1_artifacts(
    *,
    dataset: harness.StudyDataset | harness.TrainSplits,
    seed: int,
    word_budget: int,
    max_trials: int,
    max_cpu_seconds: float,
    config_name: str,
    compression_config: CompressionConfig,
    dataset_seed: Optional[int] = None,
) -> Tuple[dict, dict, dict, CompressionPipelineResult, harness.IntegerScoreTableModel, RuledIntegerScoreTableModel]:
    """Run ceiling + modular compression + distilled + direct-with-rules on `TrainSplits` only."""
    if isinstance(dataset, harness.StudyDataset):
        train_splits = dataset.train_splits()
        dataset_seed = dataset.seed
    else:
        train_splits = dataset
        if dataset_seed is None:
            dataset_seed = dataset.train.seed

    comp_budget = harness.TuningBudget(max_trials=max_trials, max_cpu_seconds=max_cpu_seconds)
    comp_res = run_compression_pipeline(
        train_splits,
        seed=seed,
        word_budget=word_budget,
        tuning_budget=comp_budget,
        config=compression_config,
    )

    # Distilled arm trained strictly on the ceiling model's soft outputs on `splits.train`.
    distill_tracker = harness.TuningTracker(
        harness.TuningBudget(max_trials=max_trials, max_cpu_seconds=max_cpu_seconds)
    )
    distilled_model = DistilledScoreTableMethod(
        teacher=comp_res.large_ceiling_model
    ).train(train_splits, seed=seed, budget=distill_tracker, word_budget=word_budget)
    # The trackers are live clocks: read each one as its arm's training ends.
    distill_tracker.check_time()
    distill_cpu, distill_wall = distill_tracker.cpu_seconds, distill_tracker.wall_seconds
    distilled_fw = distilled_model.build_firmware(word_budget=word_budget)
    distill_verification = _ISAVerificationTimer(distill_tracker.budget)
    distilled_eq = (
        distill_verification.check(distilled_fw) if distilled_fw.word_count.deployable else None
    )
    distilled_val = _validation_score_summary(distilled_model, train_splits.validation)

    # Direct-with-rules control arm given the exact same rules as the compressed model.
    direct_tracker = harness.TuningTracker(
        harness.TuningBudget(max_trials=max_trials, max_cpu_seconds=max_cpu_seconds)
    )
    direct_ruled_model = DirectWithRulesMethod(rules=comp_res.applied_rules).train(
        train_splits, seed=seed, budget=direct_tracker, word_budget=word_budget
    )
    direct_tracker.check_time()
    direct_cpu, direct_wall = direct_tracker.cpu_seconds, direct_tracker.wall_seconds
    direct_fw = direct_ruled_model.build_firmware(word_budget=word_budget)
    direct_verification = _ISAVerificationTimer(direct_tracker.budget)
    direct_eq = (
        direct_verification.check(direct_fw) if direct_fw.word_count.deployable else None
    )
    direct_val = _validation_score_summary(direct_ruled_model, train_splits.validation)

    commit_sha, git_dirty = harness._git_commit_info()
    settings = {
        "config": config_name,
        "task": dataset.task,
        "seed": seed,
        "dataset_seed": dataset_seed,
        "word_budget": word_budget,
        "max_trials": max_trials,
        "max_cpu_seconds": max_cpu_seconds,
        "evaluation_split": "validation",
        "contest_test_set_touched": False,
        # The arms do not get equal search: the ceiling shares `max_trials` with `repair`.
        "tuning_trials_by_arm": {
            "ceiling": comp_res.ceiling_trials_used,
            "repair": comp_res.repair_trials_used,
            "direct_with_rules": direct_tracker.trials_used,
            "distilled": distill_tracker.trials_used,
        },
        "compression_config": compression_config.to_dict(),
        "splits": {
            "train": {
                "count": len(train_splits.train.items),
                "sha256": train_splits.train.sha256,
            },
            "validation": {
                "count": len(train_splits.validation.items),
                "sha256": train_splits.validation.sha256,
            },
        },
    }

    ceiling_entry = comp_res.step_entries[0]
    final_entry = comp_res.step_entries[-1]
    smaller_beats_ceiling = (
        final_entry.validation_score["correct"] > ceiling_entry.validation_score["correct"]
        or (
            final_entry.validation_score["correct"] == ceiling_entry.validation_score["correct"]
            and final_entry.validation_score["wrong"] < ceiling_entry.validation_score["wrong"]
        )
    )

    step_log_doc = {
        "format": STEP_LOG_FORMAT,
        "commit": commit_sha,
        "git_dirty": git_dirty,
        "settings": settings,
        "ceiling": {
            "method": comp_res.large_ceiling_model.method_name,
            "input_information": "unlabelled_waveform_only",
            "tuning_trials_used": comp_res.ceiling_trials_used,
            "tuning_max_trials": comp_res.ceiling_max_trials,
            "model_parameters": {
                "unit": "parameters_and_bits",
                "param_count": ceiling_entry.param_count,
                "param_bits": ceiling_entry.param_bits,
            },
            "validation_score": ceiling_entry.validation_score,
            "smaller_compressed_model_beats_ceiling_on_validation": smaller_beats_ceiling,
        },
        "pipeline_tuning_trials": {
            "used": comp_res.trials_used,
            "max": comp_res.max_trials,
        },
        "steps_executed_in_order": [
            e.step_name for e in comp_res.step_entries[1:] if e.enabled
        ],
        "steps": [e.to_dict() for e in comp_res.step_entries],
        "controls": {
            "direct_with_same_rules": {
                "method": direct_ruled_model.method_name,
                "tuning_trials_used": direct_tracker.trials_used,
                "rules_shared": [r.name for r in direct_ruled_model.rules],
                "rule_code_words": direct_ruled_model.rule_code_words,
                "word_count": direct_fw.word_count.to_dict(),
                "isa_equivalence_passed": direct_eq.passed if direct_eq is not None else None,
                "isa_combinations_checked": (
                    direct_eq.combinations_checked if direct_eq is not None else None
                ),
                "validation_score": direct_val,
                "model_sha256": hashlib.sha256(
                    (json.dumps(direct_ruled_model.to_dict(), indent=2, sort_keys=True) + "\n").encode(
                        "utf-8"
                    )
                ).hexdigest(),
                "firmware_sha256": direct_fw.sha256(),
            },
            "distilled_from_large": {
                "method": distilled_model.method_name,
                "targets_source": "large_model_soft_outputs_on_train_split_only",
                "teacher_train_split_sha256": comp_res.large_ceiling_model.train_split_sha256,
                "student_tuning_trials_used": distill_tracker.trials_used,
                "word_count": distilled_fw.word_count.to_dict(),
                "isa_equivalence_passed": distilled_eq.passed if distilled_eq is not None else None,
                "isa_combinations_checked": (
                    distilled_eq.combinations_checked if distilled_eq is not None else None
                ),
                "validation_score": distilled_val,
                "model_sha256": hashlib.sha256(
                    (json.dumps(distilled_model.to_dict(), indent=2, sort_keys=True) + "\n").encode(
                        "utf-8"
                    )
                ).hexdigest(),
                "firmware_sha256": distilled_fw.sha256(),
            },
        },
    }

    rules_doc = {
        "format": RULE_MANIFEST_FORMAT,
        "commit": commit_sha,
        "git_dirty": git_dirty,
        "settings": settings,
        "exact_definition": (
            "enumerated across every possible quantised input token and class score state "
            "of the replaced sub-computation with zero disagreements"
        ),
        "rules": [rv.to_dict() for rv in comp_res.rule_verifications],
        "rejected_rules": list(comp_res.rejected_rules),
    }

    timing_doc = {
        "compression_pipeline_cpu_seconds": comp_res.cpu_seconds,
        "compression_pipeline_wall_seconds": comp_res.wall_seconds,
        "compression_isa_verification_cpu_seconds": comp_res.isa_verification_cpu_seconds,
        "compression_isa_verification_wall_seconds": comp_res.isa_verification_wall_seconds,
        "compression_trials_used": comp_res.trials_used,
        "ceiling_cpu_seconds": comp_res.ceiling_cpu_seconds,
        "ceiling_wall_seconds": comp_res.ceiling_wall_seconds,
        "ceiling_trials_used": comp_res.ceiling_trials_used,
        "distilled_student_cpu_seconds": distill_cpu,
        "distilled_student_wall_seconds": distill_wall,
        "distilled_student_isa_verification_cpu_seconds": distill_verification.cpu_seconds,
        "distilled_student_isa_verification_wall_seconds": distill_verification.wall_seconds,
        "distilled_student_trials_used": distill_tracker.trials_used,
        "direct_with_rules_cpu_seconds": direct_cpu,
        "direct_with_rules_wall_seconds": direct_wall,
        "direct_with_rules_isa_verification_cpu_seconds": direct_verification.cpu_seconds,
        "direct_with_rules_isa_verification_wall_seconds": direct_verification.wall_seconds,
        "direct_with_rules_trials_used": direct_tracker.trials_used,
    }

    return step_log_doc, rules_doc, timing_doc, comp_res, distilled_model, direct_ruled_model


def _strip_volatile_commit_fields(doc: Mapping[str, object]) -> dict:
    return {k: v for k, v in doc.items() if k not in ("commit", "git_dirty")}


def check_committed_manifests() -> None:
    """Regenerate default Phase 1 tiny run and verify committed plain-data manifests match."""
    if not COMMITTED_STEP_LOG_PATH.is_file():
        raise FileNotFoundError(f"missing committed step log: {COMMITTED_STEP_LOG_PATH}")
    if not COMMITTED_RULES_PATH.is_file():
        raise FileNotFoundError(f"missing committed rules manifest: {COMMITTED_RULES_PATH}")

    committed_log = json.loads(COMMITTED_STEP_LOG_PATH.read_text(encoding="utf-8"))
    committed_rules = json.loads(COMMITTED_RULES_PATH.read_text(encoding="utf-8"))

    for label, doc in (("phase1_step_log.json", committed_log), ("phase1_rules.json", committed_rules)):
        if not isinstance(doc.get("commit"), str) or not doc["commit"]:
            raise AssertionError(f"{label} missing non-empty 'commit' field")
        if not isinstance(doc.get("settings"), dict):
            raise AssertionError(f"{label} missing 'settings' dictionary")

    settings = committed_log["settings"]
    seed = int(settings["seed"])
    dataset = harness.build_protocol_train_splits(
        seed=seed,
        per_kind=harness.TINY_PER_KIND if settings["config"] == "tiny" else None,
    )
    regen_log, regen_rules, *_ = build_phase1_artifacts(
        dataset=dataset,
        seed=seed,
        word_budget=int(settings["word_budget"]),
        max_trials=int(settings["max_trials"]),
        max_cpu_seconds=float(settings["max_cpu_seconds"]),
        config_name=str(settings["config"]),
        compression_config=CompressionConfig(
            **dict(
                settings["compression_config"],
                step_order=tuple(settings["compression_config"]["step_order"]),
            )
        ),
        dataset_seed=int(settings["dataset_seed"]),
    )
    if _strip_volatile_commit_fields(regen_log) != _strip_volatile_commit_fields(committed_log):
        raise AssertionError("regenerated step_log.json disagrees with committed phase1_step_log.json")
    if _strip_volatile_commit_fields(regen_rules) != _strip_volatile_commit_fields(committed_rules):
        raise AssertionError("regenerated rules.json disagrees with committed phase1_rules.json")


# ------------------------------------------------------------------ CLI


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--config",
        choices=("tiny", "study"),
        default="tiny",
        help="preset split size ('tiny' finishes in seconds; 'study' uses full study splits)",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_PHASE1_SEED)
    parser.add_argument("--word-budget", type=int, default=256)
    parser.add_argument("--max-trials", type=int, default=4)
    parser.add_argument("--max-cpu-seconds", type=float, default=45.0)
    parser.add_argument(
        "--disable-step",
        action="append",
        choices=ALL_STEPS,
        default=[],
        help="switch off one or more modular compression steps independently",
    )
    parser.add_argument(
        "--exact-rules-only",
        action="store_true",
        help="keep only rules proven exact across every quantised input and state",
    )
    parser.add_argument(
        "--second-task-dir",
        type=Path,
        default=None,
        help="directory holding train.txt and validation.txt (#920)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="output directory for step_log.json, rules.json, models, program.asm, timing.json",
    )
    parser.add_argument(
        "--write-committed",
        action="store_true",
        help="refresh verification/classifier_study/phase1_step_log.json and phase1_rules.json",
    )
    parser.add_argument(
        "--check-committed",
        action="store_true",
        help="verify committed phase1_step_log.json and phase1_rules.json reproduce identically",
    )
    args = parser.parse_args(argv)

    if args.check_committed:
        check_committed_manifests()
        print("committed Phase 1 step log and rule manifest: OK")
        return 0

    if not args.write_committed and args.out is None:
        parser.error("pass --out DIR, --write-committed, or --check-committed")

    if args.second_task_dir is not None:
        if args.write_committed:
            parser.error("--write-committed records the protocol task only")
        dataset = harness.load_second_task_train_splits(args.second_task_dir)
        dataset_seed = None
    else:
        dataset = harness.build_protocol_train_splits(
            seed=args.seed,
            per_kind=harness.TINY_PER_KIND if args.config == "tiny" else None,
        )
        dataset_seed = args.seed

    disabled = set(args.disable_step)
    cfg = CompressionConfig(
        prune_inputs="prune_inputs" not in disabled,
        prune_units="prune_units" not in disabled,
        apply_rules="apply_rules" not in disabled,
        quantise="quantise" not in disabled,
        repair="repair" not in disabled,
        exact_rules_only=args.exact_rules_only,
    )

    try:
        step_log_doc, rules_doc, timing_doc, comp_res, distilled_model, direct_ruled_model = (
            build_phase1_artifacts(
                dataset=dataset,
                seed=args.seed,
                word_budget=args.word_budget,
                max_trials=args.max_trials,
                max_cpu_seconds=args.max_cpu_seconds,
                config_name=args.config,
                compression_config=cfg,
                dataset_seed=dataset_seed,
            )
        )
    except export.WordBudgetExceededError as exc:
        print(f"error: --word-budget {args.word_budget} is too small: {exc}", file=sys.stderr)
        return 2

    if args.write_committed:
        import subprocess as _sp

        try:
            head_sha = _sp.run(
                ["git", "rev-parse", "HEAD"],
                cwd=harness.REPO_ROOT,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
            other_dirty = bool(
                _sp.run(
                    [
                        "git",
                        "status",
                        "--porcelain",
                        "--",
                        ".",
                        ":(exclude)verification/classifier_study/phase1_step_log.json",
                        ":(exclude)verification/classifier_study/phase1_rules.json",
                    ],
                    cwd=harness.REPO_ROOT,
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.strip()
            )
            step_log_doc = dict(step_log_doc, commit=head_sha, git_dirty=other_dirty)
            rules_doc = dict(rules_doc, commit=head_sha, git_dirty=other_dirty)
        except (OSError, _sp.SubprocessError):
            pass
        COMMITTED_STEP_LOG_PATH.write_text(
            json.dumps(step_log_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        COMMITTED_RULES_PATH.write_text(
            json.dumps(rules_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )

    if args.out is not None:
        out_path = Path(args.out)
        out_path.mkdir(parents=True, exist_ok=True)
        (out_path / "step_log.json").write_text(
            json.dumps(step_log_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        (out_path / "rules.json").write_text(
            json.dumps(rules_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        (out_path / "timing.json").write_text(
            json.dumps(timing_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        (out_path / "compressed_model.json").write_text(
            json.dumps(comp_res.final_state_model.to_dict(), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        (out_path / "distilled_model.json").write_text(
            json.dumps(distilled_model.to_dict(), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        (out_path / "direct_with_rules_model.json").write_text(
            json.dumps(direct_ruled_model.to_dict(), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        if comp_res.exported_firmware is not None:
            (out_path / "compressed_program.asm").write_text(
                comp_res.exported_firmware.asm_source, encoding="utf-8"
            )
        else:
            (out_path / "compressed_program.asm").write_text(
                "; Model is not exportable to single-engine ISA firmware under current step toggles.\n",
                encoding="utf-8",
            )

    final_e = comp_res.step_entries[-1]
    size_desc = (
        f"words={final_e.measured_firmware_words}/{args.word_budget} (measured)"
        if final_e.exportable
        else f"params={final_e.param_count} ({final_e.param_bits} bits, non-exportable)"
    )
    print(
        f"{dataset.task} [{args.config}] seed={args.seed} "
        f"ceiling={comp_res.step_entries[0].validation_score['correct']}/{comp_res.step_entries[0].validation_score['total']} "
        f"final={final_e.validation_score['correct']}/{final_e.validation_score['total']} "
        f"rules={len(comp_res.rule_verifications)} {size_desc}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
