"""The integer model of the on-chip protocol classifier (DR 0037 memories).

The firmware is checked against this file, bit for bit:

  * `capture`    what firmware/asm/edge_capture.asm stores: the pins every 3
    cycles, 11 cycles from one stored edge to the next sample.
  * `front_end`  the list of edges the measuring engine keeps in its own memory.
  * `row_single`, `row_multi`  the row of byte-sized measurements it hands over.
  * `scores`, `decide`  what the deciding engine adds up from its tables.

The deciding engine looks when the list reaches the lengths in `LOOKS`, or as soon
after that as it is free. Every look is a function of the list alone, so a
bench can check each one without knowing when it happened.

Times are clock cycles (20 ns). Four pins are watched, numbered 0 to 3.
"""
import bisect
import math

POLL, AFTER_RECORD = 3, 11
LOOKS = (8, 10, 12, 14, 16, 19, 22, 25, 29, 33, 38, 43, 49, 56, 64)
LIST = LOOKS[-1]    # edges the measuring engine keeps
NO_GAP = 154        # larger than any log8 by 2
SHORTEST = 28       # log8 of 11 cycles, the least there is; the first edge's gap counts as this

# Eighths of an octave. LOW is exact for a byte; HIGH is for the top bits of a
# longer time, so it uses the middle of the step.
LOW = [0] + [int(round(8 * math.log2(i))) for i in range(1, 256)]
HIGH = [int(round(8 * math.log2(i + 0.5))) for i in range(256)]
# r = log8(gap) - log8(shortest gap) + 1, at most 31, to histogram bin.
EDGES = (5, 8, 12, 16, 19, 21, 24, 27)
BIN = [bisect.bisect_right(EDGES, r) for r in range(32)]

SINGLE = ["n", "lo_max", "hi_max", "high_now"] + [f"L{i}" for i in range(9)] + [f"H{i}" for i in range(9)]
MULTI = ["n", "edges_a", "others_a_high", "others_a_low", "lo_max", "hi_max", "wires"]
SINGLE_CLASSES = ("uart", "can", "ws2812", "unknown")
MULTI_CLASSES = ("i2c", "spi", "unknown")


def log8(cycles):
    if cycles < 256:
        return LOW[cycles]
    if cycles < 2048:
        return HIGH[cycles >> 3] + 24
    if cycles < 16384:
        return HIGH[cycles >> 6] + 48
    if cycles < 65536:
        return HIGH[cycles >> 8] + 64
    return HIGH[cycles >> 11] + 88 if cycles < 8 * 65536 else 152


def capture(wires, phase=0, limit=255):
    """wires: [(initial level, [(cycle, level), ...])]. Returns (first state, [(cycle, state, changed)])."""
    state = sum(initial << i for i, (initial, _) in enumerate(wires))
    changes = sorted((t, i, v) for i, (_, edges) in enumerate(wires) for t, v in edges)
    times, states, s = [], [], state
    for t, i, v in changes:
        s = s & ~(1 << i) | v << i
        if times and times[-1] == t:
            states[-1] = s
        else:
            times.append(t)
            states.append(s)
    out, now, k, current = [], phase, 0, state
    while k < len(times) and len(out) < limit:
        if times[k] > now:
            now += -(-(times[k] - now) // POLL) * POLL
        j = bisect.bisect_right(times, now) - 1
        k = j + 1
        if states[j] != current:
            out.append((now, states[j], states[j] ^ current))
            current = states[j]
            now += AFTER_RECORD
    return state, out


def front_end(records, limit=None):
    """[(n, gap before, state, changed)] for each edge kept.

    n counts records read so far. A record that the next one undoes within one
    dead time is a glitch: both are dropped, and the gap runs on across them.
    The first entry's gap is 0."""
    out, k, prev = [], 0, None
    while k < len(records) and len(out) < (limit or LIST):
        t, state, changed = records[k]
        if k + 1 < len(records) and records[k + 1][0] - t <= AFTER_RECORD and records[k + 1][2] == changed:
            k += 2
            continue
        k += 1
        out.append((k, 0 if prev is None else t - prev, state, changed))
        prev = t
    return out


def follow_shortest(kept):
    """log8 of the shortest gap; it only follows a drop of 2 or more."""
    m = NO_GAP
    for _, gap, _, _ in kept[1:]:
        g = log8(gap)
        if g + 2 <= m:
            m = g
    return m


def is_multi(kept):
    seen = 0
    for _, _, _, changed in kept:
        seen |= changed
    return bool(seen & (seen - 1))


def row_single(kept):
    m, hist, longest = follow_shortest(kept), [[0] * 9, [0] * 9], [0, 0]
    for i, (_, gap, state, changed) in enumerate(kept):
        was_high = 0 if state & changed else 1
        r = (log8(gap) if i else SHORTEST) - m + 1  # 1 is as long as the shortest
        hist[was_high][BIN[r if 0 <= r < 32 else 31]] += 1
        longest[was_high] = max(longest[was_high], r)
    high_now = 1 if kept[-1][2] & kept[-1][3] else 0
    return [min(kept[-1][0], 127), *longest, high_now, *hist[0], *hist[1], m - SHORTEST]


def row_multi(kept):
    """a is the busiest wire in the first 8 kept edges; ties go to the lower wire.

    A pulse of a is taken as long as the longest gap inside it, which is at least
    half the truth when one other edge falls in it and needs no stamps."""
    busy = [sum(c >> i & 1 for _, _, _, c in kept[:8]) for i in range(4)]
    a = max(range(4), key=lambda i: (busy[i], -i))
    edges = seen = 0
    other, longest, m, longest_gap = [0, 0], [0, 0], NO_GAP, SHORTEST
    for _, gap, state, changed in kept:
        high = state >> a & 1
        seen |= changed
        longest_gap = max(longest_gap, log8(gap) if gap else SHORTEST)
        if changed >> a & 1:
            edges += 1
            if edges > 1:
                m = min(m, longest_gap)
                longest[1 - high] = max(longest[1 - high], longest_gap)
            longest_gap = SHORTEST
        else:
            other[1 - high] += 1
    return [min(kept[-1][0], 127), edges, *other, *(max(x - m, 0) for x in longest), seen.bit_count()]


def look(kept):
    return ("multi", row_multi(kept)) if is_multi(kept) else ("single", row_single(kept))


def scores(trees, row):
    """trees: [(feature numbers, thresholds, leaves)]; leaves hold one number per class but the last, whose score is 0."""
    total = [0] * len(trees[0][2][0])
    for features, limits, leaves in trees:
        at = 0
        for b, (f, limit) in enumerate(zip(features, limits)):
            at |= (row[f] > limit) << b
        total = [x + y for x, y in zip(total, leaves[at])]
    return total


def decide(total, limit):
    """Class number, or None while no class leads every other, 'unknown' included, by `limit`."""
    order = sorted([*total, 0], reverse=True)
    if order[0] - order[1] < limit or max(total) != order[0]:
        return None
    return total.index(order[0])
