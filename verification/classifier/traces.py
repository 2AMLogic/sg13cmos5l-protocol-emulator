"""The trace format every part of the classifier contest shares (issue #864).

A trace is what a logic analyser shows on the unknown bus: up to four
logical wires over a capture of known length.  A wire is an initial level
and the integer-nanosecond times at which it changed.  Wires are logical
(``wires[0]`` to ``wires[3]``); no trace names a chip pin, because which
pin carries which wire is #865's pin map.

The trace is split into two halves that must stay apart:

* ``Trace.waveform()`` is everything a classifier may see: the wires, how
  long they were watched and, for a sampled capture, the sample period.
* The rest of the ``Trace`` is the label side: the protocol name
  (``"uart"``, ``"can"``, ``"i2c"``, ``"spi"``, ``"ws2812"`` or
  ``"unknown"``), the transmitter's bit time, where the trace came from,
  any change of protocol and the generator's parameters.  A classifier that
  reads any of it is not classifying the wires.

Times are whole nanoseconds.  The reference models work in float
nanoseconds and ``Wire.signal()`` converts.  Whole nanoseconds keep a set
of traces byte-identical on every machine, which the committed test-set
hash needs.

Canonical bytes and the set hash
--------------------------------
``trace_bytes`` writes one JSON object per trace with sorted keys.  The
bytes of a set are a header line and then one line per trace in trace-id
order, and ``set_digest`` is the SHA-256 of those bytes.  A set is known
by its generator, its seed and that digest; the traces themselves are not
committed (DR 0022).

Optional fields, for the later users of the format
--------------------------------------------------
``time_resolution_ns`` (#878): a sampled capture's edge times are
multiples of its sample period and no sharper.  ``source`` says where a
trace came from (``"generator"``, ``"independent"`` or a capture folder).
``switches`` (#886) lists ``(time, label)`` pairs, the first edge of each
new protocol and its name; each time is an edge of the trace, and
``label`` is the protocol that preceded the first switch.

Standard library only, apart from ``Wire.signal()``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional, Tuple, Union

KNOWN = ("uart", "can", "i2c", "spi", "ws2812")
UNKNOWN = "unknown"
ANSWERS = KNOWN + (UNKNOWN,)
MAX_WIRES = 4
FORMAT_VERSION = 1

ParamValue = Union[int, float, str, bool, None]


class TraceError(ValueError):
    """A trace that breaks one of the format's invariants."""


@dataclass(frozen=True)
class Wire:
    """One logic wire: its level at time zero and every change after it.

    ``edges`` is a chronologically sorted tuple of ``(time_ns, level)``.
    Times are whole nanoseconds at least zero and strictly increasing, and
    each edge is a change: its level differs from the level before it.
    """

    initial: int
    edges: Tuple[Tuple[int, int], ...] = ()

    def __post_init__(self):
        if _bool_or_bad(self.initial) or self.initial not in (0, 1):
            raise TraceError(f"wire initial level must be 0 or 1, not {self.initial!r}")
        previous_t, previous_level = -1, self.initial
        for edge in self.edges:
            try:
                t, level = edge
            except (TypeError, ValueError):
                raise TraceError(f"wire edge {edge!r} is not a (time, level) pair") from None
            if _bool_or_bad(t) or t <= previous_t:
                raise TraceError(
                    f"wire edge at {t!r} is not a whole nanosecond after {previous_t}"
                )
            if _bool_or_bad(level) or level not in (0, 1):
                raise TraceError(f"wire edge level must be 0 or 1, not {level!r}")
            if level == previous_level:
                raise TraceError(f"wire edge at {t} repeats level {level}")
            previous_t, previous_level = t, level

    def level_at(self, t: int) -> int:
        """The level at time ``t``; an edge exactly at ``t`` reads as the
        level after it."""
        level = self.initial
        for tt, vv in self.edges:
            if tt <= t:
                level = vv
            else:
                break
        return level

    def first_edge_ns(self) -> Optional[int]:
        return self.edges[0][0] if self.edges else None

    def signal(self):
        """The same wire as a ``reference_models.waveform.Signal`` (float
        nanoseconds), for the reference decoders."""
        from reference_models.waveform import Signal

        sig = Signal(self.initial)
        for t, v in self.edges:
            sig.add(t, v)
        return sig


@dataclass(frozen=True)
class Waveform:
    """What a classifier is given: the wires and the length of the watch.

    It carries no label, no bit time and no generator parameter, so a
    classifier cannot read the answer from its input.
    """

    wires: Tuple[Wire, ...]
    duration_ns: int
    time_resolution_ns: Optional[int] = None

    def first_edge_ns(self) -> Optional[int]:
        """Time of the earliest edge on any wire, or None on a trace with
        no edge (which therefore has no time to recognition)."""
        firsts = [w.first_edge_ns() for w in self.wires]
        firsts = [t for t in firsts if t is not None]
        return min(firsts) if firsts else None

    def signals(self):
        """The wires as ``Signal`` objects, for the reference decoders."""
        return [w.signal() for w in self.wires]


@dataclass(frozen=True)
class Trace:
    """One labelled recording.

    ``bit_time_ns`` is the bit time as transmitted (the nominal one
    stretched by the transmitter's clock offset); it is required for the
    five known protocols and must be None for ``"unknown"``, whose traffic
    has no bit time.  ``params`` holds the generator's parameters for the
    record, as (name, value) pairs.
    """

    trace_id: str
    label: str
    wires: Tuple[Wire, ...]
    duration_ns: int
    bit_time_ns: Optional[float] = None
    source: str = ""
    time_resolution_ns: Optional[int] = None
    switches: Tuple[Tuple[int, str], ...] = ()
    params: Tuple[Tuple[str, ParamValue], ...] = ()

    def __post_init__(self):
        if not isinstance(self.trace_id, str) or not self.trace_id:
            raise TraceError("trace_id must be a non-empty string")
        if self.label not in ANSWERS:
            raise TraceError(f"label {self.label!r} is not one of {ANSWERS}")
        if not isinstance(self.wires, tuple) or not all(isinstance(w, Wire) for w in self.wires):
            raise TraceError("wires must be a tuple of Wire objects")
        if not 1 <= len(self.wires) <= MAX_WIRES:
            raise TraceError(f"a trace has 1 to {MAX_WIRES} wires, not {len(self.wires)}")
        if _bool_or_bad(self.duration_ns) or self.duration_ns <= 0:
            raise TraceError(f"duration_ns must be a positive whole number, not {self.duration_ns!r}")
        last = max((w.edges[-1][0] for w in self.wires if w.edges), default=None)
        if last is not None and last >= self.duration_ns:
            raise TraceError(
                f"edge at {last} ns is not before the end of the trace ({self.duration_ns} ns)"
            )
        if self.bit_time_ns is None:
            if self.label != UNKNOWN:
                raise TraceError(f"label {self.label!r} needs a bit_time_ns")
        else:
            if self.label == UNKNOWN:
                raise TraceError("bit times do not apply to unknown traffic: bit_time_ns must be None")
            if isinstance(self.bit_time_ns, bool) or not isinstance(self.bit_time_ns, (int, float)):
                raise TraceError(f"bit_time_ns must be a number, not {self.bit_time_ns!r}")
            if not self.bit_time_ns > 0:
                raise TraceError(f"bit_time_ns must be positive, not {self.bit_time_ns!r}")
            object.__setattr__(self, "bit_time_ns", float(self.bit_time_ns))
        if self.time_resolution_ns is not None and (
            _bool_or_bad(self.time_resolution_ns) or self.time_resolution_ns <= 0
        ):
            raise TraceError(
                f"time_resolution_ns must be a positive whole number or None, not {self.time_resolution_ns!r}"
            )
        if not isinstance(self.source, str):
            raise TraceError("source must be a string")
        previous_t = 0
        edge_times = {tt for w in self.wires for tt, _ in w.edges}
        for t, new_label in self.switches:
            if _bool_or_bad(t) or t <= previous_t or t >= self.duration_ns:
                raise TraceError(f"switch at {t!r} must lie inside the trace, in order")
            if t not in edge_times:
                raise TraceError(f"switch at {t} ns is not the time of an edge")
            if new_label not in ANSWERS:
                raise TraceError(f"switch label {new_label!r} is not one of {ANSWERS}")
            previous_t = t
        names = [name for name, _ in self.params]
        if len(set(names)) != len(names):
            raise TraceError("params has a repeated name")
        fixed = []
        for name, value in self.params:
            if not isinstance(name, str) or not name:
                raise TraceError(f"param name {name!r} must be a non-empty string")
            fixed.append((name, _param_value(name, value)))
        object.__setattr__(self, "params", tuple(fixed))

    def waveform(self) -> Waveform:
        """The classifier's whole input."""
        return Waveform(self.wires, self.duration_ns, self.time_resolution_ns)

    def param(self, name: str, default: Optional[ParamValue] = None) -> Optional[ParamValue]:
        return dict(self.params).get(name, default)


def _param_value(name: str, value):
    """A parameter is a plain scalar, or a tuple (or list) of them; lists
    are kept as tuples so a trace read back equals the one written."""
    if isinstance(value, (list, tuple)):
        return tuple(_param_value(name, item) for item in value)
    if value is None or isinstance(value, (bool, int, float, str)):
        if isinstance(value, float) and value != value:
            raise TraceError(f"param {name!r} is NaN")
        return value
    raise TraceError(f"param {name!r} is not a plain scalar or a list of them: {value!r}")


def _bool_or_bad(value) -> bool:
    """True when ``value`` is a bool, or not an int at all."""
    return isinstance(value, bool) or not isinstance(value, int)


def make_trace(trace_id, label, wires, duration_ns, bit_time_ns=None, source="",
               time_resolution_ns=None, switches=(), params=None) -> Trace:
    """Build a ``Trace`` from ``(initial, [(t_ns, level), ...])`` wires and
    a mapping of parameters; ``TraceError`` says what is wrong with one
    that breaks the format."""
    built = tuple(Wire(initial, tuple(edges)) for initial, edges in wires)
    pairs = tuple(sorted((params or {}).items()))
    return Trace(
        trace_id=trace_id,
        label=label,
        wires=built,
        duration_ns=int(duration_ns),
        bit_time_ns=bit_time_ns,
        source=source,
        time_resolution_ns=time_resolution_ns,
        switches=tuple(switches),
        params=pairs,
    )


# ----------------------------------------------------- canonical bytes
def _wire_obj(wire: Wire):
    return [wire.initial, [[t, v] for t, v in wire.edges]]


def _trace_obj(trace: Trace) -> dict:
    return {
        "id": trace.trace_id,
        "label": trace.label,
        "wires": [_wire_obj(w) for w in trace.wires],
        "duration_ns": trace.duration_ns,
        "bit_time_ns": trace.bit_time_ns,
        "source": trace.source,
        "time_resolution_ns": trace.time_resolution_ns,
        "switches": [[t, label] for t, label in trace.switches],
        "params": dict(trace.params),
    }


def _dump(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def trace_bytes(trace: Trace) -> bytes:
    """One trace as one canonical JSON object, without the newline."""
    return _dump(_trace_obj(trace))


def set_bytes(traces: Iterable[Trace]) -> bytes:
    """The canonical bytes of a set: a header line, then one line per
    trace in trace-id order.  Two sets with the same bytes hold the same
    traces under the same names."""
    ordered = sorted(traces, key=lambda t: t.trace_id)
    ids = [t.trace_id for t in ordered]
    if len(set(ids)) != len(ids):
        raise TraceError("a set has two traces with the same trace_id")
    out = [_dump({"format_version": FORMAT_VERSION}) + b"\n"]
    out.extend(trace_bytes(t) + b"\n" for t in ordered)
    return b"".join(out)


def set_digest(traces: Iterable[Trace]) -> str:
    """SHA-256 of ``set_bytes``, as 64 hex digits: the set's hash."""
    return hashlib.sha256(set_bytes(traces)).hexdigest()


def _trace_from_obj(obj: dict) -> Trace:
    try:
        wires = tuple(Wire(w[0], tuple((e[0], e[1]) for e in w[1])) for w in obj["wires"])
        params = tuple((k, v) for k, v in obj["params"].items())
        return Trace(
            trace_id=obj["id"],
            label=obj["label"],
            wires=wires,
            duration_ns=obj["duration_ns"],
            bit_time_ns=obj["bit_time_ns"],
            source=obj["source"],
            time_resolution_ns=obj["time_resolution_ns"],
            switches=tuple((s[0], s[1]) for s in obj["switches"]),
            params=params,
        )
    except (KeyError, TypeError, IndexError) as e:
        raise TraceError(f"not a trace object: {e!r}") from e


def read_traces(data: bytes) -> list:
    """Parse the bytes ``set_bytes`` (or a trace file) wrote."""
    lines = data.decode("ascii").splitlines()
    if not lines or json.loads(lines[0]) != {"format_version": FORMAT_VERSION}:
        raise TraceError(f"not a trace set: the first line must name format version {FORMAT_VERSION}")
    return [_trace_from_obj(json.loads(line)) for line in lines[1:] if line]


def write_traces(traces: Iterable[Trace], path) -> None:
    Path(path).write_bytes(set_bytes(traces))


def read_traces_from(path) -> list:
    return read_traces(Path(path).read_bytes())
