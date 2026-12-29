"""Session waveform recorder exporting `#864` (`classifier.traces`) traces (issues #879, #884).

Trace contract (aligned with epic #862 / issue #864):
- Up to four logical wires (`0..3`), never chip pin numbers.
- Each logical wire is backed by `verification.reference_models.waveform.Signal`
  (`initial` in `{0, 1}` plus chronologically ordered `(time_ns, level)` transitions)
  for exact picosecond/float-ns reference-model grading, and converts cleanly to
  `verification.classifier.traces.Trace` / `Wire` / `Waveform` (whole-nanosecond
  edges, canonical `set_bytes` / `trace_bytes` JSONL format, and label-free
  `trace.waveform()` classifier views).
- Classifier inputs (`RecordedTrace.to_classifier_input()` and
  `RecordedTrace.to_classifier_waveform()`) expose **only** the logical wires,
  watch duration, and sample resolution — protocol label, bit rate, seed, and
  device parameters stay strictly separate on the label side.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from typing import Any, Sequence

from classifier import traces as clf_traces
from reference_models.waveform import Signal

from .pins import DEFAULT_PINS


def _is_valid_trace_param(value: Any) -> bool:
    if isinstance(value, (list, tuple)):
        return all(_is_valid_trace_param(v) for v in value)
    if value is None or isinstance(value, (bool, int, str)):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return False


def _signal_to_whole_ns_wire(sig: Signal) -> tuple[int, list[tuple[int, int]]]:
    """Quantize a float-nanosecond `Signal` onto `#864`'s whole-nanosecond grid.

    Transitions landing on the same integer nanosecond coalesce to the final level
    at that nanosecond, and any net no-op against the preceding level is dropped so
    `classifier.traces.Wire` invariants (strictly increasing integer `t >= 0` and
    alternating `0/1` levels) always hold.
    """
    initial = 1 if sig.initial else 0
    by_ns: dict[int, int] = {}
    for t_ns, lvl in sig.transitions:
        ti = max(0, round(float(t_ns)))
        by_ns[ti] = 1 if lvl else 0
    edges: list[tuple[int, int]] = []
    prev_lvl = initial
    for ti in sorted(by_ns):
        lvl = by_ns[ti]
        if lvl != prev_lvl:
            edges.append((ti, lvl))
            prev_lvl = lvl
    return initial, edges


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
        """Return the wire-only dict representation a classifier is allowed to see."""
        return TraceFormatAdapter.to_classifier_input(self)

    def to_classifier_trace(
        self,
        *,
        duration_ns: int | None = None,
        bit_time_ns: float | None = None,
        time_resolution_ns: int | None = 1,
        switches: Sequence[tuple[int, str]] = (),
    ) -> clf_traces.Trace:
        """Convert to `#864`'s canonical `verification.classifier.traces.Trace`."""
        return TraceFormatAdapter.to_classifier_trace(
            self,
            duration_ns=duration_ns,
            bit_time_ns=bit_time_ns,
            time_resolution_ns=time_resolution_ns,
            switches=switches,
        )

    def to_classifier_waveform(
        self,
        *,
        duration_ns: int | None = None,
        bit_time_ns: float | None = None,
        time_resolution_ns: int | None = 1,
    ) -> clf_traces.Waveform:
        """Return `#864`'s label-free `Waveform` view for protocol classifiers."""
        return self.to_classifier_trace(
            duration_ns=duration_ns,
            bit_time_ns=bit_time_ns,
            time_resolution_ns=time_resolution_ns,
        ).waveform()

    def to_classifier_bytes(
        self,
        *,
        duration_ns: int | None = None,
        bit_time_ns: float | None = None,
        time_resolution_ns: int | None = 1,
        switches: Sequence[tuple[int, str]] = (),
    ) -> bytes:
        """Serialize as one canonical `#864` JSON trace line (`traces.trace_bytes`)."""
        return clf_traces.trace_bytes(
            self.to_classifier_trace(
                duration_ns=duration_ns,
                bit_time_ns=bit_time_ns,
                time_resolution_ns=time_resolution_ns,
                switches=switches,
            )
        )

    @classmethod
    def from_classifier_trace(cls, trace: clf_traces.Trace) -> "RecordedTrace":
        """Reconstruct a `RecordedTrace` from `#864`'s `classifier.traces.Trace`."""
        return TraceFormatAdapter.from_classifier_trace(trace)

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
    """Single serialization boundary between `RecordedTrace` and `#864` traces."""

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
    def to_classifier_trace(
        cls,
        trace: RecordedTrace,
        *,
        duration_ns: int | None = None,
        bit_time_ns: float | None = None,
        time_resolution_ns: int | None = 1,
        switches: Sequence[tuple[int, str]] = (),
    ) -> clf_traces.Trace:
        label = trace.protocol_label if trace.protocol_label is not None else clf_traces.UNKNOWN
        wire_specs = [_signal_to_whole_ns_wire(sig) for sig in trace.wires]
        last_edge = max((edges[-1][0] for _init, edges in wire_specs if edges), default=0)

        resolved_bit_ns: float | None
        if label == clf_traces.UNKNOWN:
            resolved_bit_ns = None
        else:
            raw_bit = (
                bit_time_ns
                if bit_time_ns is not None
                else trace.metadata.get("bit_time_ns", trace.metadata.get("nominal_bit_period_ns"))
            )
            if raw_bit is None:
                raise ValueError(
                    f"protocol label {label!r} requires bit_time_ns (pass bit_time_ns=... "
                    "or set metadata['nominal_bit_period_ns'])"
                )
            resolved_bit_ns = float(raw_bit)

        if duration_ns is None:
            if label == "ws2812":
                pad_ns = 65_000
            else:
                pad_ns = max(1000, round(resolved_bit_ns)) if resolved_bit_ns else 1000
            resolved_duration_ns = int(last_edge + pad_ns)
        else:
            resolved_duration_ns = max(int(duration_ns), last_edge + 1, 1)

        clean_params = {
            str(k): v
            for k, v in trace.metadata.items()
            if isinstance(k, str) and k and _is_valid_trace_param(v)
        }
        if resolved_bit_ns is not None and label != clf_traces.UNKNOWN:
            clean_params.setdefault("nominal_bit_period_ns", resolved_bit_ns)

        return clf_traces.make_trace(
            trace_id=trace.trace_id or "session-0",
            label=label,
            wires=wire_specs,
            duration_ns=resolved_duration_ns,
            bit_time_ns=resolved_bit_ns,
            source=trace.source,
            time_resolution_ns=time_resolution_ns,
            switches=tuple((int(t), str(lbl)) for t, lbl in switches),
            params=clean_params,
        )

    @classmethod
    def from_classifier_trace(cls, trace: clf_traces.Trace) -> RecordedTrace:
        signals = [w.signal() for w in trace.wires]
        for idx, sig in enumerate(signals):
            sig.name = f"wire{idx}"
        meta = dict(trace.params)
        if trace.bit_time_ns is not None:
            meta.setdefault("bit_time_ns", trace.bit_time_ns)
        meta["duration_ns"] = trace.duration_ns
        return RecordedTrace(
            wires=signals,
            trace_id=trace.trace_id,
            source=trace.source or "bus_devices",
            time_resolution_ns=(
                None if trace.time_resolution_ns is None else float(trace.time_resolution_ns)
            ),
            protocol_label=trace.label,
            metadata=meta,
        )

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

    def export_classifier_trace(
        self,
        *,
        duration_ns: int | None = None,
        bit_time_ns: float | None = None,
        time_resolution_ns: int | None = 1,
        switches: Sequence[tuple[int, str]] = (),
    ) -> clf_traces.Trace:
        """Export directly into `#864`'s `verification.classifier.traces.Trace`."""
        return self.export_trace().to_classifier_trace(
            duration_ns=duration_ns,
            bit_time_ns=bit_time_ns,
            time_resolution_ns=time_resolution_ns,
            switches=switches,
        )
