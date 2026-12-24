"""What one engine can measure of a waveform, and the buckets it sorts it into (issue #868).

The learned classifiers of #868 are meant to run as firmware on one engine
of the frozen ISA (DR 0017): four 8-bit registers, addition and subtraction,
branches on zero only, no timer.  So their input is not the exact edge times
of a ``Waveform`` but what a polling loop can measure in software.  This
module does that measurement on the host, so that every host model here is
trained on the kind of input the firmware will have and not on a finer one.

The poll loop the features assume
---------------------------------

With the port read into ``R0``, the previous read in ``R1`` and the poll
counter in ``R2`` (low byte) and ``R3`` (high byte), a change is
``XOR R0, R1`` being non-zero and a wrap of ``R2`` is the zero flag after
``ADD R2, one``.  Since a branch reads the flag of the instruction before
it, the loop tests the change first and counts only when there was none::

    poll: IN   R0, 01
          XOR  R0, R1        ; zero while the port is unchanged
          BZ   quiet
          ...                ; a change: R0 is the mask of bits that moved
          JMP  poll
    quiet: ADD R2, one
          BNZ  poll
          ADD  R3, one       ; the low byte wrapped
          JMP  poll

Five cycles per poll, and all four registers are in use, so an engine that
counts this way keeps no other state between changes: what it knows of the
past is where it is in its own program.  The features below are therefore
only what one change gives: the width it ended, how many wires moved and
which way the lowest of them went.  An "active wires" count would need a
fifth register and is not among them; the bigram table in ``models.py`` is
how the sequence of changes carries the multi-wire evidence instead.

The sampler
-----------
``sample`` polls the packed port (wire ``i`` is bit ``i``) at ``0, POLL_NS,
2 * POLL_NS, ...`` and reports each poll whose value differs from the one
before: ``(t_ns, value)``.  An edge is seen at the first poll at or after
it; two changes inside one poll are seen as one, or not at all when the
level is back to what it was.  That is what a 3 to 60 ns glitch is to a
100 ns poll, and a clock faster than the poll is aliased.  The time of an
event is therefore late by less than one poll, and a width in polls is the
exact width over ``POLL_NS``, rounded down or up by one depending on where
the polls fall.  No host model can predict which, so the buckets below put
their edges where few widths fall, and ``jitter_events`` shows what the ones
near an edge cost.

The firmware's loop runs a few more cycles after each change it sees.  That
moves every width by the same whole number of polls, which the firmware adds
back; the host sampler has no such overhead.  The sampling phase (where the
polls fall relative to time zero) is zero here and is whatever reset gives
the firmware.  That is the one difference the port has to close, by giving
the model the firmware's own events.

Events
------
``events`` turns the samples into what the models consume:

* ``widths``: polls since the previous change (since time zero for the
  first), stopped at ``COUNT_MAX`` as the two-byte counter would;
* ``bits``: how many wires changed at this change, 1 to 4;
* ``dirs``: the level the lowest changed wire took, 0 or 1.

``width_bucket`` sorts a width into ``N_WIDTH_BUCKETS`` buckets, bucket
``i`` holding ``2 ** (i / 2)`` up to just under ``2 ** ((i + 1) / 2)``
polls, from one poll to ``COUNT_MAX``.  Everything here is whole numbers; the
models add them.

Standard library only.
"""

from __future__ import annotations

from bisect import bisect_right

#: Cycles in one pass of the poll loop above.
POLL_CYCLES = 5
#: The design's target clock period (spec row 4: 50 MHz, unconfirmed on silicon).
CYCLE_NS = 20
POLL_NS = POLL_CYCLES * CYCLE_NS
#: What the two-byte poll counter holds.
COUNT_MAX = 65535
#: Where each width bucket ends, in polls: the largest whole number
#: below ``2 ** ((i + 1) / 2)``.  A width is in bucket
#: ``bisect_right(WIDTH_EDGES, polls)``: bucket ``i`` holds
#: ``WIDTH_EDGES[i - 1]`` up to just under ``WIDTH_EDGES[i]``, and bucket 0
#: holds one poll.
WIDTH_EDGES = (2, 3, 5, 7, 11, 15, 22, 31, 44, 63, 90, 127, 180, 255, 361, 511, 723,
               1023, 1447, 2047, 2895, 4095, 5792, 8191, 11584, 16383, 23169, 32767, 46340)
N_WIDTH_BUCKETS = len(WIDTH_EDGES) + 1
#: The bucket of an event that never came; the tree uses it for a trace
#: with fewer events than it looks at.
NO_EVENT = N_WIDTH_BUCKETS


class Events:
    """The measured changes of one waveform, as parallel lists."""

    __slots__ = ("times", "values", "widths", "bits", "dirs", "active", "multiples", "duration_ns")

    def __init__(self, times, values, widths, bits, dirs, active, multiples, duration_ns):
        self.times = times
        self.values = values
        self.widths = widths
        self.bits = bits
        self.dirs = dirs
        #: How many wires have changed so far.  A host-only figure: the
        #: poll loop above has no register to keep it, so no candidate
        #: model reads it; the ceiling does.
        self.active = active
        #: This width in units of ``unit``, rounded and capped at 15; 0
        #: until a unit is known.  See ``units``.
        self.multiples = multiples
        self.duration_ns = duration_ns

    def __len__(self):
        return len(self.times)


def popcount(x: int) -> int:
    return bin(x).count("1")


def _initial(waveform) -> int:
    value = 0
    for i, wire in enumerate(waveform.wires):
        value |= wire.initial << i
    return value


def units(widths, share: int = 8, keep: int = 8):
    """The running time unit under each width in ``widths``: the smallest
    width seen at least twice, two widths within an eighth of each other
    (and always within a poll) counting as the same one.  A width seen
    once may be a glitch, a lead-in or a gap; the bit time of a line comes
    back.  The ``keep`` smallest distinct widths are remembered.  0 until
    one is known."""
    out = []
    seen = []
    for w in widths:
        hit = None
        for c in seen:
            if abs(c[0] - w) <= max(1, min(c[0], w) // share):
                hit = c
                break
        if hit is None:
            seen.append([w, 1])
            seen.sort()
            del seen[keep:]
        else:
            hit[0] = min(hit[0], w)
            hit[1] += 1
        confirmed = [c[0] for c in seen if c[1] >= 2]
        out.append(min(confirmed) if confirmed else 0)
    return out


def multiples_of(widths, cap: int = 15):
    """``units`` turned into the rounded multiple each width is of the
    unit at the time, capped at ``cap``; 0 with no unit."""
    return [min(max(round(w / u), 1), cap) if u else 0 for w, u in zip(widths, units(widths))]


def sample(waveform, poll_ns: int = POLL_NS):
    """``[(t_ns, value)]``: each poll whose port value differs from the
    previous poll's.  Wire ``i`` is bit ``i``.  Polls after the end of the
    capture do not happen."""
    changes = []
    for i, wire in enumerate(waveform.wires):
        changes.extend((t, i, v) for t, v in wire.edges)
    changes.sort()
    value = seen = _initial(waveform)
    out = []
    pending_k = pending_v = None
    n = len(changes)
    j = 0
    while j < n:
        t = changes[j][0]
        while j < n and changes[j][0] == t:
            _, i, v = changes[j]
            value = (value & ~(1 << i)) | (v << i)
            j += 1
        k = -(-t // poll_ns)
        if pending_k == k:
            pending_v = value
            continue
        if pending_k is not None and pending_v != seen:
            out.append((pending_k * poll_ns, pending_v))
            seen = pending_v
        pending_k, pending_v = k, value
    if pending_k is not None and pending_v != seen:
        out.append((pending_k * poll_ns, pending_v))
    return [e for e in out if e[0] < waveform.duration_ns]


def events(waveform, poll_ns: int = POLL_NS) -> Events:
    """The ``Events`` a polling engine measures on ``waveform``."""
    times, values, widths, bits, dirs, active = [], [], [], [], [], []
    previous_k = 0
    previous_v = _initial(waveform)
    changed = 0
    for t, v in sample(waveform, poll_ns):
        diff = v ^ previous_v
        changed |= diff
        times.append(t)
        values.append(v)
        widths.append(min(max(t // poll_ns - previous_k, 1), COUNT_MAX))
        bits.append(popcount(diff))
        dirs.append(1 if v & diff & -diff else 0)
        active.append(popcount(changed))
        previous_k, previous_v = t // poll_ns, v
    return Events(times, values, widths, bits, dirs, active, multiples_of(widths),
                  waveform.duration_ns)


def width_bucket(polls: int) -> int:
    """The bucket of a width in polls."""
    return bisect_right(WIDTH_EDGES, polls)


def buckets(ev: Events):
    """``[width_bucket(w) for w in ev.widths]``."""
    return [bisect_right(WIDTH_EDGES, w) for w in ev.widths]


def jitter_events(ev: Events, delta: int) -> Events:
    """The same events with every width moved by ``delta`` polls, as a poll
    phase that rounds the other way would give it.  Widths stay at least
    one poll and at most ``COUNT_MAX``."""
    widths = [min(max(w + delta, 1), COUNT_MAX) for w in ev.widths]
    return Events(ev.times, ev.values, widths, ev.bits, ev.dirs, ev.active, multiples_of(widths),
                  ev.duration_ns)
