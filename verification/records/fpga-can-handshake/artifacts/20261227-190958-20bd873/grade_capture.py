#!/usr/bin/env python3
"""Grade a logic analyser capture of Board A's CAN_TXD with reference_models/can_2a.py.

    grade_capture.py <digital export> <dir of binexport.py (saleae-tools)> [repository root]

The pin idles high between runs, so a frame starts at a falling edge after more than
1 ms high. Each run of can_2a.asm sends one frame.
"""
import collections, json, statistics, sys
sys.path[:0] = [sys.argv[2], (sys.argv[3] if len(sys.argv) > 3 else ".") + "/verification"]
from binexport import read_digital
from reference_models.can_2a import CanReceiver, encode_frame
from reference_models.waveform import Signal
ch = read_digital(sys.argv[1]).chunks[0]; tr = list(ch.transitions); lv = ch.level_at(tr[0] - 1e-9)
ev = []
for t in tr: lv ^= 1; ev.append((t * 1e9, lv))
starts = [i for i, (t, v) in enumerate(ev) if v == 0 and i and t - ev[i-1][0] > 1e6]
c = collections.Counter(); bits = []; fails = []
for a, b in zip(starts, starts[1:] + [len(ev)]):
    t0 = ev[a][0] - 8000; s = Signal(1)
    for t, v in ev[a:b]: s.add(t - t0, v)
    r = CanReceiver(8000).decode(s, 1.0, ev[b-1][0] - t0 + 20 * 8000)
    f = r.frames[0] if r.frames else None
    ok = not r.violations and len(r.frames) == 1 and (f.can_id, f.rtr, f.dlc, f.data, f.crc_ok) == (0x5A5, 0, 3, [0x11, 0x1F, 0x22], True)
    c["good" if ok else "bad"] += 1
    if not ok: fails.append((a, [str(x) for x in r.violations[:2]], len(r.frames), b - a))
    if ok:                                  # first SOF edge to the last falling edge, in whole bits
        last = [t for t, v in ev[a:b] if v == 0]; n = round((last[-1] - last[0]) / 8000)
        if n: bits.append((last[-1] - last[0]) / n)
print(json.dumps(dict(runs=len(starts), **c, bit_ns_median=round(statistics.median(bits), 4), bit_ns_min=round(min(bits), 3), bit_ns_max=round(max(bits), 3), failures=fails[:5]), indent=1))
