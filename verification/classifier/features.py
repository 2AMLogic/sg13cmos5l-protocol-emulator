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

#: Canonical Engine 1 -> Engine 0 mailbox verdict bytes shared across
#: ``supervisor.asm`` (#866), the rule classifier (#867), and the learned
#: classifier (#868) on DR 0030's flash layout:
#:
#: * protocols with a DR 0030 flash slot emit their non-zero slot index
#:   (``cmd[7:6] = 00``, ``slot = 2..6`` -> load into Engine 2);
#: * ``ws2812`` (``0x80``: ``cmd[7:6] = 10, slot = 0``) and ``unknown``
#:   (``0xC0``: ``cmd[7:6] = 11, slot = 0``) emit distinct non-zero stop
#:   commands that leave ``uio_oe[7:4] == 0``.
VERDICT_MBOX_BYTES = {
    "uart": 0x02,
    "can": 0x04,
    "i2c": 0x05,
    "spi": 0x06,
    "ws2812": 0x80,
    "unknown": 0xC0,
}
MBOX_BYTE_VERDICTS = {byte: name for name, byte in VERDICT_MBOX_BYTES.items()}

#: Cycle-exact constants of ``firmware/asm/classify_learned.asm``.
FW_POLL_CYCLES = 7
FW_POLL_NS = FW_POLL_CYCLES * CYCLE_NS
FW_CHANGE_CYCLES = 14
FW_CAP_BASE = 243
FW_MAX_EVENTS = 256 - FW_CAP_BASE
FW_PRE_WRAPS = 120
FW_HI_MAX = 15
FW_INITIAL_PREV_WB = 30
FW_N_WIDTH_BUCKETS = 14
FW_N_ACTIVE = 4
FW_N_DELTA = 3
FW_COLUMNS = FW_N_WIDTH_BUCKETS + FW_N_ACTIVE + FW_N_DELTA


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


class FirmwareEvents:
    """Cycle-accurate events captured and scored by ``classify_learned.asm``."""

    __slots__ = ("captured", "columns", "base_edges", "end_unknown_cycles",
                 "timeout_ns", "duration_ns")

    def __init__(self, captured, columns, base_edges, end_unknown_cycles: int,
                 timeout_ns: int, duration_ns: int):
        self.captured = captured
        self.columns = columns
        self.base_edges = base_edges
        self.end_unknown_cycles = end_unknown_cycles
        self.timeout_ns = timeout_ns
        self.duration_ns = duration_ns

    def __len__(self):
        return len(self.columns)


def firmware_width_bucket(hi_code: int, lo: int) -> tuple[int, int, int]:
    """``(bucket, pre_cycles, fp_iters)`` matching ``wb_sh2`` / ``fp_lp`` in
    ``classify_learned.asm`` over ``hi_code in 0..15`` and ``lo in 0..255``."""
    if hi_code == 0:
        h, base, pre_cyc = (lo >> 2) + 2, 0, 6
    else:
        h, base, pre_cyc = (hi_code >> 2) + 2, 11, 8
    fp_iters = 0
    ht = h
    while (ht & 0xFC) != 0:
        ht >>= 1
        fp_iters += 1
    return base + 2 * fp_iters + ht - 2, pre_cyc, fp_iters


def firmware_delta_column(prev_wb: int, wb: int) -> tuple[int, int]:
    """``(column, cycles)`` matching ``fp_done`` .. ``got_del`` in
    ``classify_learned.asm``."""
    d = (prev_wb - wb) & 0xFF
    base = FW_N_WIDTH_BUCKETS + FW_N_ACTIVE
    if d == 0:
        return base, 3
    if ((d + 1) & 0xFF) == 0:
        return base + 1, 7
    if d == 1:
        return base + 1, 10
    return base + 2, 11


def build_bus_timeline(waveform) -> tuple[list[int], list[int]]:
    """``(times_ns, uio_in_bytes)`` placing logical wire ``i`` on DR 0030's
    unknown-bus pin ``uio[4 + i]`` (``W0..W3``), with unused bus wires pulled
    high as DR 0030 section 4 specifies."""
    changes = []
    for i, wire in enumerate(waveform.wires):
        changes.extend((t, i, v) for t, v in wire.edges)
    changes.sort()
    cur = 0xF0
    for i, wire in enumerate(waveform.wires):
        if not wire.initial:
            cur &= ~(1 << (4 + i))
    tl_times = [0]
    tl_vals = [cur]
    j = 0
    n = len(changes)
    while j < n:
        t = changes[j][0]
        while j < n and changes[j][0] == t:
            _, i, v = changes[j]
            if v:
                cur |= 1 << (4 + i)
            else:
                cur &= ~(1 << (4 + i))
            j += 1
        tl_times.append(t)
        tl_vals.append(cur)
    return tl_times, tl_vals


def firmware_events(waveform, cap_base: int = FW_CAP_BASE,
                    jitter_polls: int = 0) -> FirmwareEvents:
    """Exact cycle-by-cycle events and scoring timestamps of
    ``classify_learned.asm`` on ``waveform``."""
    cap_len = 256 - cap_base
    tl_times, tl_vals = build_bus_timeline(waveform)
    max_edge = waveform.duration_ns // CYCLE_NS
    if max_edge < 14:
        return FirmwareEvents((), (), (), 0, waveform.duration_ns, waveform.duration_ns)

    init_bus = tl_vals[bisect_right(tl_times, 14 * CYCLE_NS) - 1] & 0xF0
    r1_bus = init_bus
    hi_code = 0
    pre_wraps = FW_PRE_WRAPS
    r2 = 1
    edge = 20
    captured = []
    ev_start_edge = None

    while edge <= max_edge:
        t_now = edge * CYCLE_NS
        cur_bus = tl_vals[bisect_right(tl_times, t_now) - 1] & 0xF0
        if cur_bus == r1_bus:
            next_idx = bisect_right(tl_times, t_now)
            polls_to_wrap = (256 - r2) if r2 != 0 else 256
            if next_idx < len(tl_times):
                safe_p = min((tl_times[next_idx] - 1 - t_now) // FW_POLL_NS, polls_to_wrap - 1)
            else:
                safe_p = polls_to_wrap - 1
            step_p = min(safe_p, (max_edge - edge) // FW_POLL_CYCLES)
            if step_p > 0:
                edge += FW_POLL_CYCLES * step_p
                r2 = (r2 + step_p) & 0xFF
                t_now = edge * CYCLE_NS
                cur_bus = tl_vals[bisect_right(tl_times, t_now) - 1] & 0xF0

        if cur_bus != r1_bus:
            r1_bus = cur_bus
            captured.append((cur_bus, hi_code, r2))
            hi_code = 0
            if len(captured) == cap_len:
                ev_start_edge = edge + 11
                break
            r2 = 2
            edge += FW_CHANGE_CYCLES
        else:
            r2 = (r2 + 1) & 0xFF
            if r2 != 0:
                edge += FW_POLL_CYCLES
            else:
                if hi_code < FW_HI_MAX:
                    hi_code += 1
                    r2 = 1
                    edge += 16
                else:
                    if captured:
                        ev_start_edge = edge + 18
                        break
                    pre_wraps -= 1
                    if pre_wraps == 0:
                        timeout_ns = min((edge + 21) * CYCLE_NS, waveform.duration_ns)
                        return FirmwareEvents((), (), (), 0, timeout_ns, waveform.duration_ns)
                    r2 = 1
                    edge += 24

    if ev_start_edge is None:
        return FirmwareEvents(tuple(captured), (), (), 0, waveform.duration_ns,
                              waveform.duration_ns)

    if jitter_polls:
        jittered = []
        for new_bus, hi_c, lo in captured:
            total_polls = max(1, min((hi_c << 8) + lo + jitter_polls, (FW_HI_MAX << 8) | 0xFF))
            jittered.append((new_bus, total_polls >> 8, total_polls & 0xFF))
        captured = jittered

    cols_out = []
    edges_out = []
    prev_bus = init_bus
    changed = 0
    prev_wb = FW_INITIAL_PREV_WB
    cur_edge = ev_start_edge
    for new_bus, hi_c, lo in captured:
        diff = (new_bus ^ prev_bus) & 0xF0
        prev_bus = new_bus
        changed |= diff
        act = popcount(changed)
        wb, wb_pre_cyc, fp_iters = firmware_width_bucket(hi_c, lo)
        c_del, del_cyc = firmware_delta_column(prev_wb, wb)
        prev_wb = wb
        c_act = FW_N_WIDTH_BUCKETS + act - 1
        ev_body_cyc = (
            26 + 5 * act + 7 + wb_pre_cyc + (7 * fp_iters + 3) + 3 + del_cyc + 8 + 369 + 7
        )
        cur_edge += ev_body_cyc
        cols_out.append((wb, c_del, c_act))
        edges_out.append(cur_edge)

    end_unknown_cyc = 7 if len(captured) == cap_len else 17
    return FirmwareEvents(tuple(captured), tuple(cols_out), tuple(edges_out),
                          end_unknown_cyc, waveform.duration_ns, waveform.duration_ns)
