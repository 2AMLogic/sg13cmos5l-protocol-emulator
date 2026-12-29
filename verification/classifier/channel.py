"""What the channel does to a waveform, applied after any encoder (issue #864).

Both waveform sources use this module.  An encoder produces the traffic a
transmitter puts on the wires; ``finish`` then records it the way a real
capture is recorded.  The channel effects are the issue's list of things a
classifier has to survive: a capture that starts in the middle of a frame,
wires that are swapped or accompanied by unused ones, edge jitter, and
short glitches.

Everything here works on ``(initial, [(t_ns, level), ...])`` lists with
whole-nanosecond times and draws only from the ``random.Random`` it is
given, so the same seed gives the same trace.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from classifier import traces


@dataclass(frozen=True)
class Impairments:
    """How likely each channel effect is, and how strong.

    ``cut_p`` is the chance the capture starts inside the first frame.
    ``jitter_ns`` moves every edge by a uniform amount in
    ``[-jitter_ns, +jitter_ns]``.  ``glitch_p`` is the chance of one to
    ``glitch_count`` spurious pulses, each ``glitch_width_ns`` wide.
    ``swap_p`` (two or more wires) permutes the wires; ``pad_p`` adds flat
    wires, and for a single wire also moves it off ``wires[0]``.  The
    capture ends ``tail_ns`` after the last edge, or ``tail_bits`` bit
    times when the traffic has a bit time.
    """

    cut_p: float = 0.0
    jitter_ns: int = 0
    glitch_p: float = 0.0
    glitch_count: tuple = (1, 3)
    glitch_width_ns: tuple = (3, 30)
    swap_p: float = 0.0
    pad_p: float = 0.0
    tail_ns: tuple = (1_000, 200_000)
    tail_bits: Optional[tuple] = None


@dataclass
class RawTraffic:
    """A transmitter's output before the channel touches it.

    ``wires`` are ``(initial, [(t_ns, level), ...])`` with time zero at
    the start of the recording and the first frame after the idle lead-in.
    ``frame_start_ns`` / ``frame_end_ns`` bound the first frame, which is
    where a capture that starts mid-frame may cut.  ``duration_ns`` fixes
    the end of the capture for traffic with no edges of its own.
    """

    label: str
    wires: list
    bit_time_ns: Optional[float]
    frame_start_ns: int
    frame_end_ns: int
    params: dict = field(default_factory=dict)
    duration_ns: Optional[int] = None


def from_signal(sig) -> tuple:
    """``(initial, edges)`` in whole nanoseconds from a reference-model
    ``Signal``.  Times are rounded to the nearest nanosecond; two edges
    that fall on the same nanosecond are an error, not a silent merge."""
    edges = []
    previous = None
    for t, v in sig.transitions:
        ti = int(round(t))
        if previous is not None and ti <= previous:
            raise ValueError(f"edges at {previous} and {t} ns collapse onto one nanosecond")
        edges.append((ti, v))
        previous = ti
    return sig.initial, edges


def cut(wire, cut_ns: int) -> tuple:
    """Start the recording at ``cut_ns``: edges up to there go, the level
    they leave becomes the initial level and time zero moves to the cut."""
    initial, edges = wire
    level = initial
    kept = []
    for t, v in edges:
        if t <= cut_ns:
            level = v
        else:
            kept.append((t - cut_ns, v))
    return level, kept


def jitter(wire, amplitude_ns: int, rng) -> tuple:
    """Move every edge by a uniform whole number of nanoseconds in
    ``[-amplitude_ns, +amplitude_ns]``.  Edges must stay in order, which
    holds while the amplitude is well under the shortest pulse."""
    initial, edges = wire
    if amplitude_ns <= 0:
        return wire
    moved = [(t + rng.randint(-amplitude_ns, amplitude_ns), v) for t, v in edges]
    if any(moved[i][0] >= moved[i + 1][0] for i in range(len(moved) - 1)) or (
        moved and moved[0][0] < 0
    ):
        raise ValueError(f"jitter of {amplitude_ns} ns reordered the edges of a wire")
    return initial, moved


def add_glitch(wire, width_ns: int, rng, end_ns: int) -> tuple:
    """Add one spurious pulse ``width_ns`` wide in a gap between edges
    that is at least four widths long.  Returns the wire unchanged when
    no gap is long enough."""
    initial, edges = wire
    bounds = [0] + [t for t, _ in edges] + [end_ns]
    slot = rng.randrange(len(bounds) - 1)
    lo, hi = bounds[slot], bounds[slot + 1]
    if hi - lo < 4 * width_ns:
        return wire
    pos = lo + 2 * width_ns + rng.randrange(hi - lo - 3 * width_ns)
    level = initial if slot == 0 else edges[slot - 1][1]
    return initial, edges[:slot] + [(pos, 1 - level), (pos + width_ns, level)] + edges[slot:]


def place(wires, rng, swap_p: float, pad_p: float) -> tuple:
    """Put the protocol's wires where the capture finds them.

    Returns ``(wires, how)``.  ``how`` is ``"plain"`` or describes the
    permutation and the flat wires added, for the trace's parameters.
    With a swap, two or more wires are permuted (never left in order).
    With padding, flat wires at a random level are added up to four, and a
    single wire moves to a random position among them.
    """
    n = len(wires)
    order = list(range(n))
    swapped = False
    if n > 1 and rng.random() < swap_p:
        while True:
            rng.shuffle(order)
            if order != list(range(n)):
                break
        swapped = True
    moved = [wires[i] for i in order]
    how = "swapped" if swapped else "plain"
    if n < traces.MAX_WIRES and rng.random() < pad_p:
        total = rng.randint(n + 1, traces.MAX_WIRES)
        flat = [(rng.randrange(2), []) for _ in range(total - n)]
        if n == 1:
            at = rng.randrange(total)
            moved = flat[:at] + moved + flat[at:]
        else:
            moved = moved + flat
        how += "+padded"
    return moved, how


def finish(raw: RawTraffic, rng, imp: Impairments, trace_id: str, source: str) -> traces.Trace:
    """Record ``raw`` through the channel and label the result."""
    wires = [(initial, list(edges)) for initial, edges in raw.wires]
    params = dict(raw.params)
    cut_ns = None
    if imp.cut_p and rng.random() < imp.cut_p:
        span = raw.frame_end_ns - raw.frame_start_ns
        cut_ns = raw.frame_start_ns + int(span * rng.uniform(0.15, 0.85))
        wires = [cut(w, cut_ns) for w in wires]
        first = min((edges[0][0] for _, edges in wires if edges), default=None)
        if first is None:
            cut_ns = None
            wires = [(initial, list(edges)) for initial, edges in raw.wires]
        elif first <= imp.jitter_ns:
            shift = imp.jitter_ns + 1 - first
            wires = [(initial, [(t + shift, v) for t, v in edges]) for initial, edges in wires]
    params["cut_ns"] = cut_ns
    wires, layout = place(wires, rng, imp.swap_p, imp.pad_p)
    params["layout"] = layout
    if imp.jitter_ns:
        wires = [jitter(w, imp.jitter_ns, rng) for w in wires]
    params["jitter_ns"] = imp.jitter_ns
    last = max((t for _, edges in wires for t, _ in edges), default=0)
    if imp.tail_bits is not None and raw.bit_time_ns:
        duration = last + int(rng.uniform(*imp.tail_bits) * raw.bit_time_ns)
    else:
        duration = last + rng.randint(*imp.tail_ns)
    if raw.duration_ns is not None:
        if raw.duration_ns <= last:
            raise ValueError("the capture ends before the traffic does")
        duration = raw.duration_ns
    glitches = 0
    if imp.glitch_p and rng.random() < imp.glitch_p:
        for _ in range(rng.randint(*imp.glitch_count)):
            width = rng.randint(*imp.glitch_width_ns)
            i = rng.randrange(len(wires))
            before = len(wires[i][1])
            wires[i] = add_glitch(wires[i], width, rng, duration)
            glitches += len(wires[i][1]) != before
    params["glitches"] = glitches
    params["wires"] = len(wires)
    return traces.make_trace(
        trace_id, raw.label, wires, duration, bit_time_ns=raw.bit_time_ns, source=source,
        time_resolution_ns=1, params=params,
    )
