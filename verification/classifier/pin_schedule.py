"""Waveform-to-pin stimulus schedule shared by the classifier RTL benches (#1122).

The rules replay (`verification/test_firmware_classify_rules.py`) and the
held-out contest replay (`verification/test_classifier_contest_rtl.py`) both
drive a `traces.Waveform` onto DR 0030's unknown-bus row `uio[7:4]`
(`W0..W3`) of `tt_um_2amlogic_protocol_emulator`. This module is the one
place that turns a waveform into the sequence of packed `uio_in` values the
bench writes; each bench keeps its own launch, deadline, completion checks
and negative controls.

`merge_waveform_uio_events(waveform)` returns `(init_uio, events)`:

  * `init_uio` is the packed `uio_in` value at trace time zero, built from
    every wire's `initial` level with `answers.pack_uio_in` (any wire index
    the trace does not carry is pulled high, DR 0030 §4);
  * `events` is a list of `(t_ns, packed_uio_in)` with strictly ascending
    integer-nanosecond timestamps -- one entry per distinct edge time on any
    wire, holding the packed levels after every edge at that timestamp has
    been applied, so simultaneous edges on different wires reach the pins as a
    single update.

The merge is a min-heap over the wires' edge lists, so it is O(E log W) in
the number of edges and never materializes a level per nanosecond.

Simulator independent: standard library only, no cocotb. Imported as
`classifier.pin_schedule` with `verification/` on `sys.path`.
"""

from __future__ import annotations

import heapq

from classifier import answers, traces


def merge_waveform_uio_events(waveform: traces.Waveform) -> tuple[int, list[tuple[int, int]]]:
    """Pre-merge multi-wire transitions into `(t_ns, packed_uio_in)` pairs."""
    wires = waveform.wires
    levels = [w.initial for w in wires]
    init_uio = answers.pack_uio_in(levels)

    # Min-heap of `(t_ns, wire_idx, edge_idx, new_level)` across active wires.
    heap: list[tuple[int, int, int, int]] = []
    for wi, w in enumerate(wires):
        if w.edges:
            t0, lv0 = w.edges[0]
            heap.append((t0, wi, 0, lv0))
    heapq.heapify(heap)

    merged: list[tuple[int, int]] = []
    while heap:
        t_ns = heap[0][0]
        while heap and heap[0][0] == t_ns:
            _, wi, ei, lv = heapq.heappop(heap)
            levels[wi] = lv
            nxt = ei + 1
            el = wires[wi].edges
            if nxt < len(el):
                nt, nlv = el[nxt]
                heapq.heappush(heap, (nt, wi, nxt, nlv))
        merged.append((t_ns, answers.pack_uio_in(levels)))
    return init_uio, merged
