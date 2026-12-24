"""Session waveform recorder exporting `#864`-aligned `waveform.Signal` traces (issue #879).

Trace contract (aligned with epic #862 / issue #864):
- Up to four logical wires (`0..3`), never chip pin numbers.
- Each logical wire is backed by `verification.reference_models.waveform.Signal`
  (`initial` in `{0, 1}` plus chronologically ordered `(time_ns, level)` transitions).
- Optional `time_resolution_ns` and `source` fields travel with the wire payload
  (supporting both simulated sessions and sampled logic-analyser captures).
- Classifier inputs (`RecordedTrace.to_classifier_input()`) expose **only** the
  wires, `time_resolution_ns`, and `source` — protocol label, bit rate, seed, and
  device parameters are kept strictly separate in `protocol_label` / `metadata` so
  a classifier never sees ground-truth answers or generator settings.

Adapter boundary: `TraceFormatAdapter` centralizes JSON/dict serialization so if
`#864` introduces any additional top-level key in `verification/classifier/`,
adapting is a single-class hook.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any, Sequence

from reference_models.waveform import Signal

from .pins import DEFAULT_PINS


@dataclass
class RecordedTrace:
    """An exported multi-wire bus recording backed by `waveform.Signal`."""

    wires: list[Signal]
    trace_id: str = "session-0"
    source: str = "bus_devices"
    time_resolution_ns: float | None = 0.001
    protocol_label: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not (1 <= len(self.wires) <= DEFAULT_PINS.max_logical_wires):
            raise ValueError(
                f"trace must have 1..{DEFAULT_PINS.max_logical_wires} logical wires, "
                f"got {len(self.wires)}"
            )

    def signal(self, wire_index: int = 0) -> Signal:
        """Return the `waveform.Signal` for logical wire `wire_index`."""
        return self.wires[wire_index]

    def to_classifier_input(self) -> dict[str, Any]:
        """Return the wire-only representation a protocol classifier is allowed to see."""
        return TraceFormatAdapter.to_classifier_input(self)

    def to_trace_dict(self) -> dict[str, Any]:
        """Return the full labelled trace dictionary for training or scoring."""
        return TraceFormatAdapter.to_dict(self)

    def to_json(self, *, indent: int | None = 2) -> str:
        """Serialize the full labelled trace to deterministic JSON."""
        return json.dumps(self.to_trace_dict(), indent=indent, sort_keys=True) + "\n"

    @classmethod
    def from_trace_dict(cls, doc: dict[str, Any]) -> "RecordedTrace":
        return TraceFormatAdapter.from_dict(doc)

    @classmethod
    def from_json(cls, text: str) -> "RecordedTrace":
        return cls.from_trace_dict(json.loads(text))


class TraceFormatAdapter:
    """Single serialization boundary between `RecordedTrace` and `#864` JSON/dicts."""

    SCHEMA_VERSION = 1

    @staticmethod
    def _serialize_wire(sig: Signal, index: int) -> dict[str, Any]:
        return {
            "wire": index,
            "initial": int(sig.initial),
            "transitions": [[float(t), int(v)] for (t, v) in sig.transitions],
        }

    @classmethod
    def to_classifier_input(cls, trace: RecordedTrace) -> dict[str, Any]:
        return {
            "wires": [cls._serialize_wire(sig, idx) for idx, sig in enumerate(trace.wires)],
            "time_resolution_ns": trace.time_resolution_ns,
            "source": trace.source,
        }

    @classmethod
    def to_dict(cls, trace: RecordedTrace) -> dict[str, Any]:
        return {
            "schema_version": cls.SCHEMA_VERSION,
            "trace_id": trace.trace_id,
            "source": trace.source,
            "time_resolution_ns": trace.time_resolution_ns,
            "label": trace.protocol_label,
            "wires": [cls._serialize_wire(sig, idx) for idx, sig in enumerate(trace.wires)],
            "metadata": dict(trace.metadata),
        }

    @classmethod
    def from_dict(cls, doc: dict[str, Any]) -> RecordedTrace:
        raw_wires = doc.get("wires")
        if not isinstance(raw_wires, list) or not raw_wires:
            raise ValueError("trace dict missing non-empty 'wires' list")
        signals: list[Signal] = []
        for idx, entry in enumerate(raw_wires):
            sig = Signal(int(entry["initial"]), name=f"wire{idx}")
            for t_ns, level in entry.get("transitions", []):
                sig.add(float(t_ns), int(level))
            signals.append(sig)
        return RecordedTrace(
            wires=signals,
            trace_id=str(doc.get("trace_id", "session-0")),
            source=str(doc.get("source", "bus_devices")),
            time_resolution_ns=(
                None
                if doc.get("time_resolution_ns") is None
                else float(doc["time_resolution_ns"])
            ),
            protocol_label=doc.get("label"),
            metadata=dict(doc.get("metadata") or {}),
        )


class SessionRecorder:
    """Live multi-wire waveform recorder backed by `waveform.Signal`."""

    def __init__(
        self,
        *,
        num_wires: int = 2,
        initial_levels: Sequence[int] = (1, 1),
        trace_id: str = "session-0",
        source: str = "bus_devices",
        time_resolution_ns: float | None = 0.001,
        protocol_label: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if not (1 <= num_wires <= DEFAULT_PINS.max_logical_wires):
            raise ValueError(
                f"num_wires must be in 1..{DEFAULT_PINS.max_logical_wires}, got {num_wires}"
            )
        if len(initial_levels) != num_wires:
            raise ValueError(
                f"initial_levels length ({len(initial_levels)}) != num_wires ({num_wires})"
            )
        self.trace_id = trace_id
        self.source = source
        self.time_resolution_ns = time_resolution_ns
        self.protocol_label = protocol_label
        self.metadata: dict[str, Any] = dict(metadata or {})
        self._signals = [
            Signal(1 if lvl else 0, name=f"wire{i}")
            for i, lvl in enumerate(initial_levels)
        ]

    @property
    def num_wires(self) -> int:
        return len(self._signals)

    def record_ps(self, wire_index: int, time_ps: int, level: int) -> None:
        """Record a transition on logical `wire_index` at integer `time_ps`."""
        self._signals[wire_index].add(float(time_ps) / 1000.0, 1 if level else 0)

    def record_ns(self, wire_index: int, time_ns: float, level: int) -> None:
        """Record a transition on logical `wire_index` at `time_ns`."""
        self._signals[wire_index].add(float(time_ns), 1 if level else 0)

    def signal(self, wire_index: int = 0) -> Signal:
        return self._signals[wire_index]

    def export_trace(self) -> RecordedTrace:
        clones: list[Signal] = []
        for sig in self._signals:
            copy = Signal(sig.initial, name=sig.name)
            copy.transitions = list(sig.transitions)
            clones.append(copy)
        return RecordedTrace(
            wires=clones,
            trace_id=self.trace_id,
            source=self.source,
            time_resolution_ns=self.time_resolution_ns,
            protocol_label=self.protocol_label,
            metadata=dict(self.metadata),
        )
