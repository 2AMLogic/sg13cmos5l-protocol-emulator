#!/usr/bin/env python3
"""Study harness: train, count real firmware size, verify, and score (issue #917).

Every method in epic #909 goes through one pipeline:
1. Train on a study split (`TrainSplits`: `train` and `validation` only;
   never `test`, and strictly fenced off from `#869`'s contest sets/seeds)
   under an enforced trial and CPU-time `TuningBudget`. Score a host-only
   ceiling directly, or export an integer model (`export_integer_model()`).
2. Generate DR 0001 / DR 0012 ISA firmware + packed byte tables and measure
   the real word count with `firmware/tools/asm.py` (`export.py`), or mark
   `> 256`-word ablation candidates `"modelled"`.
3. When deployable (`<= 256` words), exhaustively compare the firmware's
   update step on `verification/reference_models/isa.py::Machine` against
   the exported integer model across every quantised input and state
   (`equivalence.py`).
4. Score the exported integer model on the study's evaluation split using
   `#864`'s `verification/classifier/score.py` (for protocol traces) or the
   matching Wilson-bounded sequence scorer (for `#920`'s second-task splits).
5. Write deterministic plain-data files (`result.json`, `model.json`,
   `answers.jsonl`, `program.asm`) stamped with git commit and settings,
   keeping timing measurements apart in `timing.json`.

Standard library only.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import math
import random
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import classifier_study  # noqa: F401
from classifier import generate as contest_generate  # noqa: E402
from classifier import score as contest_score  # noqa: E402
from classifier import traces as contest_traces  # noqa: E402
from classifier_study import equivalence, export  # noqa: E402
from reference_models import isa  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PROTOCOLS_TASK = "protocols"

# Disjoint study-only seed offsets; contest seeds (864001..864003) are refused.
DEFAULT_TINY_SEED = 917_001
TINY_PER_KIND = {"train": 4, "validation": 2, "test": 2}


class ContestFenceError(ValueError):
    """Raised when a caller attempts to use contest seeds or held-out sets."""


class TuningBudgetExceededError(RuntimeError):
    """Raised when a method exceeds its trial or CPU/wall time budget."""


# --------------------------------------------------------- contest fence


def _forbidden_contest_seeds() -> frozenset[int]:
    seeds = set(contest_generate.SEEDS.values())
    pinned = contest_generate.pinned()
    for entry in pinned.get("sets", {}).values():
        if "seed" in entry:
            seeds.add(int(entry["seed"]))
    return frozenset(seeds)


def _forbidden_contest_hashes() -> frozenset[str]:
    pinned = contest_generate.pinned()
    return frozenset(
        str(entry["sha256"]).lower()
        for entry in pinned.get("sets", {}).values()
        if "sha256" in entry
    )


def assert_not_contest_seed(seed: int) -> None:
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError(f"seed must be an integer, got {seed!r}")
    if seed in _forbidden_contest_seeds():
        raise ContestFenceError(
            f"seed {seed} belongs to the classifier contest (#864/#869) and is "
            "forbidden in the study harness"
        )


def assert_not_contest_traces(trace_list: Sequence[contest_traces.Trace]) -> str:
    """Verify `trace_list` is not the contest held-out test/switch set (or slice)."""
    forbidden_hashes = _forbidden_contest_hashes()
    digest = contest_traces.set_digest(trace_list)
    if digest.lower() in forbidden_hashes:
        raise ContestFenceError(
            f"trace set SHA-256 {digest} matches a frozen contest held-out set in test_set.json"
        )
    for tr in trace_list:
        if tr.trace_id.startswith(("test-", "switch-")):
            raise ContestFenceError(
                f"trace {tr.trace_id!r} carries a contest held-out trace prefix; "
                "study traces must come from study-only splits"
            )
    return digest


# ---------------------------------------------------- task & split types


@dataclass(frozen=True)
class SequenceWaveform:
    """Unlabelled input for a second-task sequence (#920).

    Carries only the channel names, quantisation level count, quantised
    samples per step, and sample period — never the class label or subject
    group.
    """

    channels: Tuple[str, ...]
    levels: int
    steps: Tuple[Tuple[int, ...], ...]
    sample_period_ns: int = 20_000_000  # 50 Hz default

    @property
    def duration_ns(self) -> int:
        return len(self.steps) * self.sample_period_ns


@dataclass(frozen=True)
class SplitExample:
    """One labelled example inside a `TaskSplit`."""

    example_id: str
    label: str
    waveform_fn: Callable[[], object]
    raw: object = None
    group: str = ""

    def waveform(self) -> object:
        return self.waveform_fn()


@dataclass(frozen=True)
class TaskSplit:
    """A single data split (`train`, `validation`, or `test`) for any task."""

    task: str
    split_name: str
    seed: int
    items: Tuple[SplitExample, ...]
    classes: Tuple[str, ...]
    sha256: str
    has_unknown: bool = False
    channels: Tuple[str, ...] = ()
    levels: int = 0

    @classmethod
    def from_protocol_traces(
        cls,
        split_name: str,
        *,
        seed: int,
        trace_list: Sequence[contest_traces.Trace],
    ) -> "TaskSplit":
        assert_not_contest_seed(seed)
        if split_name in ("contest", "contest-test", "contest_test", "switch"):
            raise ContestFenceError(f"forbidden contest split name {split_name!r}")
        digest = assert_not_contest_traces(trace_list)
        items = tuple(
            SplitExample(
                example_id=tr.trace_id,
                label=tr.label,
                waveform_fn=tr.waveform,
                raw=tr,
                group=tr.source,
            )
            for tr in trace_list
        )
        return cls(
            task=PROTOCOLS_TASK,
            split_name=split_name,
            seed=seed,
            items=items,
            classes=tuple(contest_traces.KNOWN),
            sha256=digest,
            has_unknown=True,
        )


def assert_not_contest_split(split: TaskSplit) -> None:
    assert_not_contest_seed(split.seed)
    if split.split_name in ("contest", "contest-test", "contest_test", "switch"):
        raise ContestFenceError(f"forbidden contest split name {split.split_name!r}")
    if split.sha256.lower() in _forbidden_contest_hashes():
        raise ContestFenceError(
            f"split {split.split_name!r} SHA-256 {split.sha256} matches a frozen contest set"
        )
    if split.task == PROTOCOLS_TASK:
        raw_traces = [it.raw for it in split.items if isinstance(it.raw, contest_traces.Trace)]
        if raw_traces:
            assert_not_contest_traces(raw_traces)


def assert_split_role(split: TaskSplit, role: str) -> None:
    """Check the declared role before a split is consumed for tuning."""
    if split.split_name != role:
        raise ContestFenceError(
            f"{role} slot holds a split declaring itself {split.split_name!r}"
        )


@dataclass(frozen=True)
class TrainSplits:
    """Training and validation splits exposed to `StudyMethod.train`.

    Intentionally holds no reference to the evaluation `test` split.
    """

    task: str
    train: TaskSplit
    validation: TaskSplit
    dataset_seed: int | None = None

    def __post_init__(self):
        # The training boundary: a held-out file renamed to `validation.txt`
        # still declares its own role, and must not be tuned on.
        for role, split in (("train", self.train), ("validation", self.validation)):
            assert_split_role(split, role)


@dataclass(frozen=True)
class StudyDataset:
    task: str
    seed: int
    train: TaskSplit
    validation: TaskSplit
    test: TaskSplit

    def train_splits(self) -> TrainSplits:
        return TrainSplits(self.task, self.train, self.validation, dataset_seed=self.seed)


def _derive_split_seed(master_seed: int, tag: str) -> int:
    digest = hashlib.sha256(f"study-split:{master_seed}:{tag}".encode("ascii")).digest()
    candidate = int.from_bytes(digest[:8], "big") % 1_000_000_000 + 1_000_000
    if candidate in _forbidden_contest_seeds():
        candidate += 97
    return candidate


def _generate_study_protocol_traces(
    split_name: str,
    *,
    regime: str,
    split_seed: int,
    count_per_kind: Mapping[str, int],
) -> List[contest_traces.Trace]:
    assert_not_contest_seed(split_seed)
    master = random.Random(split_seed)
    out: List[contest_traces.Trace] = []
    for kind, count in count_per_kind.items():
        for index in range(count):
            rng = random.Random(master.getrandbits(64))
            source = contest_generate.source_for(regime, kind, index)
            tr = contest_generate.one(regime, kind, rng, source, index)
            study_id = f"study-{split_name}-{kind}-{contest_generate.tag(source)}-{index:05d}"
            out.append(dataclasses.replace(tr, trace_id=study_id))
    return out


def _build_protocol_splits(
    seed: int,
    per_kind: Optional[Mapping[str, int]],
    roles: Sequence[Tuple[str, str]],
) -> Dict[str, TaskSplit]:
    assert_not_contest_seed(seed)
    splits_out: Dict[str, TaskSplit] = {}
    for split_name, regime in roles:
        sub_seed = _derive_split_seed(seed, split_name)
        if per_kind is not None:
            n = int(per_kind[split_name])
            comp = {kind: n for kind in contest_generate.COMPOSITION[regime]}
        else:
            base = contest_generate.COMPOSITION[regime]
            scale = 0.25 if split_name == "validation" else (0.75 if split_name == "train" else 1.0)
            comp = {kind: max(1, int(round(cnt * scale))) for kind, cnt in base.items()}
        trace_list = _generate_study_protocol_traces(
            split_name, regime=regime, split_seed=sub_seed, count_per_kind=comp
        )
        splits_out[split_name] = TaskSplit.from_protocol_traces(
            split_name, seed=sub_seed, trace_list=trace_list
        )
    return splits_out


def build_protocol_train_splits(
    *,
    seed: int,
    per_kind: Optional[Mapping[str, int]] = None,
) -> TrainSplits:
    """The same `train`/`validation` splits, without ever generating `test`."""
    splits = _build_protocol_splits(
        seed,
        per_kind,
        (("train", contest_generate.TRAIN), ("validation", contest_generate.TRAIN)),
    )
    return TrainSplits(PROTOCOLS_TASK, splits["train"], splits["validation"], dataset_seed=seed)


def build_protocol_study_dataset(
    *,
    seed: int,
    per_kind: Optional[Mapping[str, int]] = None,
) -> StudyDataset:
    """Build study-only `train`, `validation`, and `test` protocol trace splits.

    Imports `#864`'s `classifier.generate` without copying any encoder or
    channel logic, using seeds disjoint from the contest's frozen seeds.
    """
    splits_out = _build_protocol_splits(
        seed,
        per_kind,
        (
            ("train", contest_generate.TRAIN),
            ("validation", contest_generate.TRAIN),
            ("test", contest_generate.TEST),
        ),
    )
    return StudyDataset(
        task=PROTOCOLS_TASK,
        seed=seed,
        train=splits_out["train"],
        validation=splits_out["validation"],
        test=splits_out["test"],
    )


def load_protocol_split_file(path: Path, *, split_name: str, seed: int) -> TaskSplit:
    resolved = Path(path).resolve()
    if resolved == contest_generate.MANIFEST.resolve():
        raise ContestFenceError("refusing to open verification/classifier/test_set.json")
    trace_list = contest_traces.read_traces_from(resolved)
    return TaskSplit.from_protocol_traces(split_name, seed=seed, trace_list=trace_list)


def read_second_task_split(path: Path) -> TaskSplit:
    """Load one `#920` `second-task-split 1` file through `importer.read_split`."""
    from classifier_study.second_task.importer import read_split

    path = Path(path)
    header, sequences = read_split(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    channels = tuple(header["channels"])
    classes = tuple(header["classes"])
    levels = int(header["levels"])
    n_ch = len(channels)
    items: List[SplitExample] = []
    for seq_id, group, cls_idx, flat_values in sequences:
        if not 0 <= cls_idx < len(classes):
            raise ValueError(f"{path}: sequence {seq_id} class {cls_idx} outside 0..{len(classes) - 1}")
        steps = tuple(
            tuple(flat_values[i : i + n_ch]) for i in range(0, len(flat_values), n_ch)
        )
        wf = SequenceWaveform(channels=channels, levels=levels, steps=steps)
        items.append(
            SplitExample(
                example_id=seq_id,
                label=classes[cls_idx],
                waveform_fn=lambda w=wf: w,
                raw=wf,
                group=group,
            )
        )
    return TaskSplit(
        task=str(header["task"]),
        split_name=str(header["split"]),
        seed=int(header["seed"]),
        items=tuple(items),
        classes=classes,
        sha256=digest,
        has_unknown=False,
        channels=channels,
        levels=levels,
    )


def load_second_task_train_splits(split_dir: Path) -> TrainSplits:
    """Load the #920 training inputs without opening the held-out file."""
    split_dir = Path(split_dir)
    train = read_second_task_split(split_dir / "train.txt")
    validation = read_second_task_split(split_dir / "validation.txt")
    if train.task != validation.task:
        raise ValueError("second-task splits disagree on task name")
    return TrainSplits(train.task, train, validation, dataset_seed=train.seed)


def load_second_task_dataset(split_dir: Path) -> StudyDataset:
    splits = load_second_task_train_splits(split_dir)
    test = read_second_task_split(Path(split_dir) / "test.txt")
    if splits.task != test.task:
        raise ValueError("second-task splits disagree on task name")
    return StudyDataset(
        task=splits.task,
        seed=splits.train.seed,
        train=splits.train,
        validation=splits.validation,
        test=test,
    )


# --------------------------------------------------------- tuning budget


@dataclass(frozen=True)
class TuningBudget:
    max_trials: int
    max_cpu_seconds: float
    max_wall_seconds: Optional[float] = None
    cpu_clock: Callable[[], float] = time.process_time
    wall_clock: Callable[[], float] = time.monotonic

    def __post_init__(self):
        if isinstance(self.max_trials, bool) or not isinstance(self.max_trials, int) or self.max_trials < 1:
            raise ValueError(f"max_trials must be a positive integer, got {self.max_trials!r}")
        if self.max_cpu_seconds <= 0:
            raise ValueError(f"max_cpu_seconds must be positive, got {self.max_cpu_seconds!r}")
        if self.max_wall_seconds is not None and self.max_wall_seconds <= 0:
            raise ValueError(f"max_wall_seconds must be positive, got {self.max_wall_seconds!r}")


class TuningTracker:
    """Enforces `max_trials` and `max_cpu_seconds` without silently shortening runs."""

    def __init__(self, budget: TuningBudget):
        self.budget = budget
        self.trials_used = 0
        self._cpu_start = budget.cpu_clock()
        self._wall_start = budget.wall_clock()

    @property
    def max_trials(self) -> int:
        return self.budget.max_trials

    @property
    def remaining_trials(self) -> int:
        return max(0, self.budget.max_trials - self.trials_used)

    @property
    def cpu_seconds(self) -> float:
        return max(0.0, self.budget.cpu_clock() - self._cpu_start)

    @property
    def wall_seconds(self) -> float:
        return max(0.0, self.budget.wall_clock() - self._wall_start)

    def check_time(self) -> None:
        cpu = self.cpu_seconds
        if cpu > self.budget.max_cpu_seconds:
            raise TuningBudgetExceededError(
                f"tuning CPU time {cpu:.4f} s exceeded cap {self.budget.max_cpu_seconds:.4f} s"
            )
        if self.budget.max_wall_seconds is not None:
            wall = self.wall_seconds
            if wall > self.budget.max_wall_seconds:
                raise TuningBudgetExceededError(
                    f"tuning wall time {wall:.4f} s exceeded cap {self.budget.max_wall_seconds:.4f} s"
                )

    @contextmanager
    def exclude_time(self):
        """Exclude reporting and verification performed outside model selection."""
        self.check_time()
        cpu_start = self.budget.cpu_clock()
        wall_start = self.budget.wall_clock()
        try:
            yield
        finally:
            self._cpu_start += max(0.0, self.budget.cpu_clock() - cpu_start)
            self._wall_start += max(0.0, self.budget.wall_clock() - wall_start)

    @contextmanager
    def trial(self):
        self.check_time()
        if self.trials_used >= self.budget.max_trials:
            raise TuningBudgetExceededError(
                f"method attempted trial {self.trials_used + 1}, exceeding max_trials={self.budget.max_trials}"
            )
        self.trials_used += 1
        try:
            yield self.trials_used
        finally:
            self.check_time()


# ------------------------------------------------------ method interface


class StudyModel:
    """Prediction and serialization shared by host and firmware study arms."""

    def to_dict(self) -> dict:
        raise NotImplementedError

    def classify(self, waveform: object) -> Tuple[Optional[str], Optional[int]]:
        raise NotImplementedError


class HostOnlyModel(StudyModel):
    """A predictor measured in parameters and bits, scored directly on the host."""

    param_count: int
    param_bits: int

    def predictive_state(self) -> dict:
        """Full state to serialize if the model's public dictionary is a summary."""
        return self.to_dict()


class ExportedIntegerModel(StudyModel):
    """Uniform exported integer model contract."""

    def export_integer_model(self) -> ExportedIntegerModel:
        return self

    def build_firmware(self, word_budget: int) -> export.FirmwareArtifact:
        raise NotImplementedError


class StudyMethod:
    """Uniform training interface for every study arm."""

    name = "abstract"

    def train(
        self,
        splits: TrainSplits,
        seed: int,
        budget: TuningTracker,
        word_budget: int,
    ) -> ExportedIntegerModel | HostOnlyModel:
        raise NotImplementedError


# --------------------------------------- direct integer score-table arm


def protocol_edge_steps(
    waveform: object, max_observations: int | None = None
) -> Iterable[tuple[int, int, int | None, bool]]:
    """Yield (time, wire, inter-edge width, multi-wire) at each observed edge.

    The first edge always has an unknown width, for every continuation.
    Simultaneous edges are ordered by wire index.
    """
    edges = sorted(
        (int(t_ns), wire_idx)
        for wire_idx, wire in enumerate(getattr(waveform, "wires", ()))
        for t_ns, _level in wire.edges
    )
    prev_t = None
    active_mask = 0
    for t_ns, wire_idx in islice(edges, max_observations):
        active_mask |= 1 << wire_idx
        width = None if prev_t is None else max(1, t_ns - prev_t)
        yield t_ns, wire_idx, width, active_mask.bit_count() > 1
        prev_t = t_ns


def quantise_waveform_tokens(
    waveform: object,
    num_tokens: int,
) -> List[Tuple[int, int]]:
    """Convert an unlabelled `Waveform` or `SequenceWaveform` into `(token, time_ns)` pairs.

    Uses exact integer operations only (`bit_length`, bitmasks, integer buckets)
    so host evaluation and firmware token streams are machine-independent.
    An edge-free protocol trace yields `[]`.
    """
    if isinstance(waveform, SequenceWaveform):
        out: List[Tuple[int, int]] = []
        levels = max(2, waveform.levels)
        for step_idx, values in enumerate(waveform.steps):
            # Mix up to 4 quantised channel levels into 0..num_tokens-1 using integer bins.
            acc = 0
            for ch_idx, val in enumerate(values[:4]):
                coarse = (int(val) * 4) // levels  # 0..3
                acc = (acc * 4 + min(3, max(0, coarse)) + ch_idx) & 0x7FFF
            tok = acc % num_tokens
            t_ns = (step_idx + 1) * waveform.sample_period_ns
            out.append((tok, t_ns))
        return out

    wire_bins = 2 if num_tokens >= 8 else 1
    width_bins = max(1, num_tokens // wire_bins)
    tokens: List[Tuple[int, int]] = []
    for t_ns, w_idx, dt, multi_wire in protocol_edge_steps(waveform):
        if dt is None:
            tokens.append((w_idx % num_tokens, t_ns))
            continue
        # Integer log2 pulse-width bucket centred around 250 ns .. 250 us.
        octave = max(0, (dt >> 7).bit_length() - 1)
        w_bucket = min(width_bins - 1, octave * width_bins // 12 if width_bins < 12 else octave)
        multi = int(wire_bins == 2 and multi_wire)
        tok = min(num_tokens - 1, w_bucket * wire_bins + multi)
        tokens.append((tok, t_ns))
    return tokens


def _run_firmware_on_isa(
    image: Sequence[int],
    stream: Sequence[Tuple[int, int]],
    classes: Sequence[str],
    max_edges: int,
) -> Tuple[Optional[str], Optional[int]]:
    """Run the image to HALT, feeding each token at the input instruction."""
    # Locate the `IN R0, UI_IN` instruction inside `step_loop`.
    in_word = isa.encode("IN", rd=0, port=isa.PORT_UI_IN)
    in_addrs = {addr for addr, w in enumerate(image) if w == in_word}
    if len(in_addrs) != 1:
        raise AssertionError(f"expected one IN R0, UI_IN in firmware, found {len(in_addrs)}")
    in_addr = next(iter(in_addrs))

    m = isa.Machine(image)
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
    if 1 <= out_code <= len(classes):
        return (classes[out_code - 1], last_time_ns)
    return (None, None)


@dataclass(frozen=True)
class IntegerScoreTableModel(ExportedIntegerModel):
    """Exported integer score-table classifier whose step runs on `isa.py`."""

    method_name: str
    task: str
    classes: Tuple[str, ...]
    num_tokens: int
    init_score: int
    max_score: int
    thresholds: Tuple[int, ...]
    weights: Tuple[Tuple[int, ...], ...]
    max_observations: int = 64

    def to_dict(self) -> dict:
        return {
            "method": self.method_name,
            "task": self.task,
            "classes": list(self.classes),
            "num_tokens": self.num_tokens,
            "init_score": self.init_score,
            "max_score": self.max_score,
            "max_observations": self.max_observations,
            "thresholds": list(self.thresholds),
            "weights": [list(row) for row in self.weights],
        }

    def classify_token_stream(
        self, token_stream: Sequence[Tuple[int, int]]
    ) -> Tuple[Optional[str], Optional[int]]:
        if not token_stream:
            return (None, None)
        scores = [self.init_score] * len(self.classes)
        for tok, t_ns in token_stream[: self.max_observations]:
            winner = 0
            for c in range(len(self.classes)):
                raw = scores[c] + self.weights[c][tok]
                scores[c] = 0 if raw < 0 else (self.max_score if raw > self.max_score else raw)
                if scores[c] >= self.thresholds[c]:
                    winner = (c + 1) if winner == 0 else export.TIE_MARKER
            if 1 <= winner <= len(self.classes):
                return (self.classes[winner - 1], t_ns)
        return (None, None)

    def classify(self, waveform: object) -> Tuple[Optional[str], Optional[int]]:
        tokens = quantise_waveform_tokens(waveform, self.num_tokens)
        return self.classify_token_stream(tokens)

    def build_firmware(self, word_budget: int) -> export.FirmwareArtifact:
        return export.generate_score_table_firmware(
            num_classes=len(self.classes),
            num_tokens=self.num_tokens,
            init_score=self.init_score,
            max_score=self.max_score,
            thresholds=self.thresholds,
            weights=self.weights,
            word_budget=word_budget,
        )

    def run_firmware_on_isa(
        self,
        firmware: export.FirmwareArtifact,
        waveform: object,
        *,
        max_edges: int = 200_000,
    ) -> Tuple[Optional[str], Optional[int]]:
        """Execute the full assembled image from `PC = 0` to `HALT` on `isa.py::Machine`."""
        if firmware.image is None:
            raise ValueError("firmware has no deployable <= 256-word image")
        stream = quantise_waveform_tokens(waveform, self.num_tokens)[: self.max_observations]
        return _run_firmware_on_isa(firmware.image, stream, self.classes, max_edges)


class DirectScoreTableMethod(StudyMethod):
    """Simple direct integer score-table trainer using standard library only."""

    name = "direct-score-table"

    def __init__(self, num_tokens: Optional[int] = None, max_observations: int = 64):
        self.requested_num_tokens = num_tokens
        self.max_observations = max_observations

    def _choose_num_tokens(self, num_classes: int, word_budget: int) -> int:
        if self.requested_num_tokens is not None:
            return self.requested_num_tokens
        # Pick largest token table fitting within word_budget (capped at 32 for speed).
        best = None
        for cand in (32, 24, 16, 12, 8, 4, 2):
            code_w = export.score_table_code_words(num_classes, cand)
            table_w = (num_classes * (cand + 1) + 1) // 2
            if code_w + table_w <= word_budget:
                best = cand
                break
        if best is None:
            # Let build_firmware raise WordBudgetExceededError cleanly.
            return 2
        return best

    def train(
        self,
        splits: TrainSplits,
        seed: int,
        budget: TuningTracker,
        word_budget: int,
    ) -> IntegerScoreTableModel:
        assert_not_contest_seed(seed)
        classes = splits.train.classes
        num_classes = len(classes)
        class_to_idx = {c: i for i, c in enumerate(classes)}
        num_tokens = self._choose_num_tokens(num_classes, word_budget)
        init_score = 16
        max_score = 63

        rng = random.Random(seed)
        train_items = list(splits.train.items)
        rng.shuffle(train_items)

        # Count token frequencies per class (plus background/unknown pool).
        pos_counts = [[0] * num_tokens for _ in range(num_classes)]
        neg_counts = [[0] * num_tokens for _ in range(num_classes)]
        pos_totals = [0] * num_classes
        neg_totals = [0] * num_classes

        for ex in train_items:
            toks = quantise_waveform_tokens(ex.waveform(), num_tokens)[: self.max_observations]
            target_idx = class_to_idx.get(ex.label)
            for tok, _t_ns in toks:
                for c in range(num_classes):
                    if c == target_idx:
                        pos_counts[c][tok] += 1
                        pos_totals[c] += 1
                    else:
                        neg_counts[c][tok] += 1
                        neg_totals[c] += 1

        # Deterministic hyperparameter grid shuffled by `seed`, bounded by `budget.max_trials`.
        grid = [
            (1.0, 6.0, 38, 1),
            (2.0, 7.0, 42, 1),
            (1.0, 5.0, 32, 0),
            (2.0, 8.0, 46, 2),
            (3.0, 6.0, 36, 1),
            (1.5, 7.0, 44, 1),
            (2.5, 5.0, 30, 0),
            (4.0, 8.0, 48, 2),
        ]
        if len(grid) < budget.max_trials:
            for extra in range(len(grid), budget.max_trials):
                grid.append(
                    (1.0 + (extra % 5), 5.0 + (extra % 5), 30 + 2 * (extra % 11), extra % 3)
                )
        order = list(range(len(grid)))
        rng.shuffle(order)

        best_model: Optional[IntegerScoreTableModel] = None
        best_val_key: Optional[Tuple[int, int, int]] = None

        n_to_run = min(budget.remaining_trials, len(order))
        if n_to_run < 1:
            # Trigger budget enforcement on 0 remaining trials.
            with budget.trial():
                pass

        for idx in order[:n_to_run]:
            alpha, scale, threshold_val, drift = grid[idx]
            with budget.trial():
                weights: List[Tuple[int, ...]] = []
                for c in range(num_classes):
                    row: List[int] = []
                    denom_p = pos_totals[c] + alpha * num_tokens
                    denom_n = neg_totals[c] + alpha * num_tokens
                    for tok in range(num_tokens):
                        p = (pos_counts[c][tok] + alpha) / denom_p
                        q = (neg_counts[c][tok] + alpha) / denom_n
                        delta = int(round(scale * math.log(p / q))) - drift
                        delta = max(-16, min(16, delta))
                        row.append(delta)
                    weights.append(tuple(row))
                thresholds = tuple([min(max_score, max(1, threshold_val))] * num_classes)
                cand = IntegerScoreTableModel(
                    method_name=self.name,
                    task=splits.task,
                    classes=classes,
                    num_tokens=num_tokens,
                    init_score=init_score,
                    max_score=max_score,
                    thresholds=thresholds,
                    weights=tuple(weights),
                    max_observations=self.max_observations,
                )
                # Ensure candidate fits word_budget during tuning.
                cand.build_firmware(word_budget=word_budget)
                val_summary = score_model_on_split(cand, splits.validation)
                # Prefer fewest wrong names (3x penalty), then highest correct count.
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


# -------------------------------------------------------------- scoring


def evaluate_model_on_split(
    model: StudyModel,
    split: TaskSplit,
) -> Tuple[dict, List[dict]]:
    """Score `model` on `split`, returning `(score_dict, serialised_answers)`.

    Protocol splits delegate directly to `#864`'s `classifier.score`.
    """
    assert_not_contest_split(split)
    if split.task == PROTOCOLS_TASK:
        trace_set = [it.raw for it in split.items]
        results = contest_score.results_of(model, trace_set)
        report = contest_score.score(trace_set, results)
        correct = sum(o.verdict == contest_score.CORRECT for o in report.outcomes)
        unknown_verdicts = sum(o.verdict == contest_score.UNKNOWN_ANSWER for o in report.outcomes)
        summary = {
            "scorer": "verification/classifier/score.py",
            "total": len(report.outcomes),
            "correct": correct,
            "wrong": report.wrong,
            "unknown": unknown_verdicts,
            "matrix": report.matrix,
            "no_answer": report.no_answer,
            "rates": [
                {
                    "name": r.name,
                    "k": r.k,
                    "n": r.n,
                    "value": r.value,
                    "wilson_95": [r.lo, r.hi],
                }
                for r in report.rates
            ],
            "times": [
                {
                    "name": t.name,
                    "n": t.n,
                    "median_ns": t.median_ns,
                    "p95_ns": t.p95_ns,
                    "median_bt": t.median_bt,
                    "p95_bt": t.p95_bt,
                }
                for t in report.times
            ],
        }
        answers = [
            {
                "trace_id": r.trace_id,
                "answer": r.answer,
                "commit_ns": r.commit_ns,
                "events": [[t, a] for t, a in r.events],
            }
            for r in results
        ]
        return summary, answers

    # Second-task sequence split (#920).
    classes = split.classes
    matrix = {label: {ans: 0 for ans in classes + ("no_answer",)} for label in classes}
    correct = wrong = no_ans = 0
    decision_times_ns: List[int] = []
    answers = []
    for item in split.items:
        ans, commit_ns = model.classify(item.waveform())
        answers.append(
            {
                "trace_id": item.example_id,
                "answer": ans,
                "commit_ns": commit_ns,
                "events": [],
            }
        )
        if ans is None:
            no_ans += 1
            matrix[item.label]["no_answer"] += 1
        elif ans == item.label:
            correct += 1
            matrix[item.label][ans] += 1
            if commit_ns is not None:
                decision_times_ns.append(commit_ns)
        else:
            wrong += 1
            matrix[item.label][ans] += 1
    total = len(split.items)
    lo_c, hi_c = contest_score.wilson(correct, total)
    lo_w, hi_w = contest_score.wilson(wrong, total)
    med_ns = (
        sorted(decision_times_ns)[len(decision_times_ns) // 2]
        if decision_times_ns and len(decision_times_ns) % 2 == 1
        else (
            0.5
            * (
                sorted(decision_times_ns)[len(decision_times_ns) // 2 - 1]
                + sorted(decision_times_ns)[len(decision_times_ns) // 2]
            )
            if decision_times_ns
            else None
        )
    )
    summary = {
        "scorer": "classifier_study.second_task_sequence_scorer",
        "total": total,
        "correct": correct,
        "wrong": wrong,
        "unknown": no_ans,
        "matrix": matrix,
        "rates": [
            {
                "name": "correct class",
                "k": correct,
                "n": total,
                "value": (correct / total) if total else None,
                "wilson_95": [lo_c, hi_c],
            },
            {
                "name": "wrong class",
                "k": wrong,
                "n": total,
                "value": (wrong / total) if total else None,
                "wilson_95": [lo_w, hi_w],
            },
        ],
        "times": [
            {
                "name": "all classes",
                "n": len(decision_times_ns),
                "median_ns": med_ns,
                "p95_ns": contest_score.percentile(decision_times_ns, 95),
            }
        ],
    }
    return summary, answers


def score_model_on_split(model: StudyModel, split: TaskSplit) -> dict:
    summary, _ = evaluate_model_on_split(model, split)
    return summary


# --------------------------------------------------------- git & runner


def _git_commit_info() -> Tuple[str, bool]:
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        dirty = bool(
            subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
        )
        return head, dirty
    except (OSError, subprocess.SubprocessError):
        return "unknown", False


@dataclass(frozen=True)
class StudyRunOutcome:
    commit: str
    settings: dict
    model: StudyModel
    firmware: export.FirmwareArtifact | None
    word_count: export.WordCount | None
    equivalence: Optional[equivalence.EquivalenceReport]
    score: dict
    answers: Tuple[dict, ...]
    timing: dict


def run_study(
    *,
    dataset: StudyDataset,
    method: StudyMethod,
    seed: int,
    word_budget: int,
    tuning_budget: TuningBudget,
    config_name: str = "custom",
    equivalence_max_combinations: int = equivalence.DEFAULT_MAX_COMBINATIONS,
    out_dir: Optional[Path] = None,
) -> StudyRunOutcome:
    """Execute one full study run and optionally write plain-data output files."""
    assert_not_contest_seed(seed)
    assert_not_contest_split(dataset.train)
    assert_not_contest_split(dataset.validation)
    assert_not_contest_split(dataset.test)

    tracker = TuningTracker(tuning_budget)
    trained = method.train(
        dataset.train_splits(),
        seed=seed,
        budget=tracker,
        word_budget=word_budget,
    )
    tracker.check_time()
    tuning_cpu_seconds = tracker.cpu_seconds
    tuning_wall_seconds = tracker.wall_seconds
    if isinstance(trained, HostOnlyModel):
        model = trained
        fw = None
        model_data = model.predictive_state()
    else:
        model = trained.export_integer_model()
        fw = model.build_firmware(word_budget=word_budget)
        model_data = model.to_dict()

    eq_report: Optional[equivalence.EquivalenceReport] = None
    eq_cpu_s = eq_wall_s = 0.0
    if fw is not None and fw.word_count.deployable:
        eq_cpu_start = tuning_budget.cpu_clock()
        eq_wall_start = tuning_budget.wall_clock()
        eq_report = equivalence.check_equivalence(
            fw, max_combinations=equivalence_max_combinations
        )
        eq_cpu_s = max(0.0, tuning_budget.cpu_clock() - eq_cpu_start)
        eq_wall_s = max(0.0, tuning_budget.wall_clock() - eq_wall_start)

    val_score, _ = evaluate_model_on_split(model, dataset.validation)
    test_score, test_answers = evaluate_model_on_split(model, dataset.test)

    commit_sha, git_dirty = _git_commit_info()
    model_json_bytes = (
        json.dumps(model_data, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    model_sha256 = hashlib.sha256(model_json_bytes).hexdigest()

    settings = {
        "config": config_name,
        "task": dataset.task,
        "method": method.name,
        "seed": seed,
        "dataset_seed": dataset.seed,
        "word_budget": word_budget if fw is not None else None,
        "max_trials": tuning_budget.max_trials,
        "max_cpu_seconds": tuning_budget.max_cpu_seconds,
        "equivalence_max_combinations": equivalence_max_combinations,
        "splits": {
            "train": {"count": len(dataset.train.items), "sha256": dataset.train.sha256},
            "validation": {
                "count": len(dataset.validation.items),
                "sha256": dataset.validation.sha256,
            },
            "test": {"count": len(dataset.test.items), "sha256": dataset.test.sha256},
        },
    }

    eq_dict = (
        eq_report.to_dict()
        if eq_report is not None
        else {
            "checked": False,
            "passed": None,
            "target": equivalence.TARGET_DESCRIPTION,
            "reason": "host-only model" if fw is None else "non-deployable (> 256-word) modelled candidate",
        }
    )

    result_payload = {
        "commit": commit_sha,
        "git_dirty": git_dirty,
        "settings": settings,
        "tuning": {
            "trials_used": tracker.trials_used,
            "max_trials": tuning_budget.max_trials,
        },
        "word_count": fw.word_count.to_dict() if fw is not None else None,
        "equivalence": eq_dict,
        "validation_score": val_score,
        "score": test_score,
        "model_sha256": model_sha256,
        "firmware_sha256": fw.sha256() if fw is not None else None,
    }
    if isinstance(model, HostOnlyModel):
        result_payload["model_parameters"] = {"param_count": model.param_count, "param_bits": model.param_bits}

    timing_payload = {
        "cpu_seconds": tuning_cpu_seconds,
        "wall_seconds": tuning_wall_seconds,
        "equivalence_cpu_seconds": eq_cpu_s,
        "equivalence_wall_seconds": eq_wall_s,
        "max_cpu_seconds": tuning_budget.max_cpu_seconds,
        "trials_used": tracker.trials_used,
    }

    if out_dir is not None:
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        (out_path / "model.json").write_bytes(model_json_bytes)
        program_path = out_path / "program.asm"
        if fw is None:
            program_path.unlink(missing_ok=True)
        else:
            program_path.write_text(fw.asm_source, encoding="utf-8")
        (out_path / "answers.jsonl").write_text(
            "".join(json.dumps(row, sort_keys=True) + "\n" for row in test_answers),
            encoding="utf-8",
        )
        (out_path / "result.json").write_text(
            json.dumps(result_payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        (out_path / "timing.json").write_text(
            json.dumps(timing_payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    return StudyRunOutcome(
        commit=commit_sha,
        settings=settings,
        model=model,
        firmware=fw,
        word_count=fw.word_count if fw is not None else None,
        equivalence=eq_report,
        score=test_score,
        answers=tuple(test_answers),
        timing=timing_payload,
    )


# ------------------------------------------------------------------ CLI


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--config",
        choices=("tiny", "study"),
        default="tiny",
        help="preset split size ('tiny' finishes in a few seconds; 'study' uses full study splits)",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_TINY_SEED)
    parser.add_argument("--word-budget", type=int, default=256)
    parser.add_argument("--max-trials", type=int, default=4)
    parser.add_argument("--max-cpu-seconds", type=float, default=45.0)
    parser.add_argument(
        "--num-tokens",
        type=int,
        default=None,
        help="score-table token count (default: 8 for 'tiny', auto-fit for 'study')",
    )
    parser.add_argument(
        "--second-task-dir",
        type=Path,
        default=None,
        help="directory holding train.txt, validation.txt and test.txt (#920)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="directory for plain-data outputs (result.json, model.json, answers.jsonl, program.asm, timing.json)",
    )
    args = parser.parse_args(argv)

    if args.second_task_dir is not None:
        dataset = load_second_task_dataset(args.second_task_dir)
    elif args.config == "tiny":
        dataset = build_protocol_study_dataset(seed=args.seed, per_kind=TINY_PER_KIND)
    else:
        dataset = build_protocol_study_dataset(seed=args.seed, per_kind=None)

    num_tokens = args.num_tokens if args.num_tokens is not None else (8 if args.config == "tiny" else None)
    method = DirectScoreTableMethod(num_tokens=num_tokens)
    outcome = run_study(
        dataset=dataset,
        method=method,
        seed=args.seed,
        word_budget=args.word_budget,
        tuning_budget=TuningBudget(
            max_trials=args.max_trials,
            max_cpu_seconds=args.max_cpu_seconds,
        ),
        config_name=args.config,
        out_dir=args.out,
    )
    wc = outcome.word_count
    eq_str = (
        f"isa-eq={outcome.equivalence.combinations_checked} combos PASS"
        if outcome.equivalence is not None
        else "isa-eq=skipped (modelled >256w)"
    )
    print(
        f"{outcome.settings['task']} [{args.config}] seed={args.seed} "
        f"words={wc.total_words}/{wc.budget_words} ({wc.count_kind}) "
        f"correct={outcome.score['correct']}/{outcome.score['total']} "
        f"wrong={outcome.score['wrong']} {eq_str} -> {args.out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
