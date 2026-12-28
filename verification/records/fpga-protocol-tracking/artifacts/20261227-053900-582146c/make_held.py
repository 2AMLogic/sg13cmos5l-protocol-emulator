"""Seeded random protocol hops built from the recorded TRAIN traces."""
import json, random, struct, sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv.pop() + "/verification")   # last argument: repository root
from classifier import generate
seed, hops, seg_ms, out = int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3]), sys.argv[4]
BUS, MARK = (20, 21, 22, 23), 5
rng = random.Random(seed)
pool = {}
for t in generate.set_for(sys.argv[5]):
    kind = t.label if t.label != "unknown" else t.param("kind")
    if kind in ("idle", "stuck", "dali", "onewire"): continue
    pool.setdefault(kind, []).append(t)
names = ["i2c", "spi", "ws2812", "can", "uart", "noise", "silence"]
ev, truth, t, prev, mark = [], [], 1_000_000, None, 0
level = [1, 1, 1, 1]
def word(): return sum(level[i] << BUS[i] for i in range(4)) | (mark << MARK)
ev.append((0, word()))
for h in range(hops):
    kind = rng.choice([n for n in names if n != prev]); prev = kind
    mark ^= 1; ev.append((t, word())); start = t; end = t + int(seg_ms * 1e6 * rng.uniform(.75, 1.25)); ids = []
    t += 2000
    while t < end and kind != "silence":
        tr = rng.choice(pool[kind]); wf = tr.waveform(); ids.append(tr.trace_id)
        # one-wire protocols go on W2, two-wire on W2/W3: the wires the analyser sees
        off = {1: 2, 2: 2}.get(len(wf.wires), 0)
        init = [1] * 4
        for i, w in enumerate(wf.wires): init[i + off] = w.initial
        if init != level: level[:] = init; ev.append((t, word()))
        merged = sorted((tt, i + off, lv) for i, w in enumerate(wf.wires) for tt, lv in w.edges)
        for tt, i, lv in merged:
            if t + tt >= end: break
            level[i] = lv
            if ev[-1][0] == t + tt: ev[-1] = (t + tt, word())
            else: ev.append((t + tt, word()))
        t = min(t + wf.duration_ns + rng.randrange(100_000, 1_000_000), end)
    if kind == "silence":
        if level != [1]*4: level[:] = [1]*4; ev.append((t, word()))
    t = end
    truth.append(dict(kind=kind, start_ns=start, end_ns=end, traces=ids, first_edge_ns=next((x[0] for x in ev if x[0] > start), None)))
mark ^= 1; ev.append((t, word()))
last, buf = 0, bytearray()
for tt, w in ev: buf += struct.pack("<II", tt - last, w); last = tt
open(out + ".bin", "wb").write(buf); json.dump(dict(seed=seed, hops=truth), open(out + ".json", "w"))
print(len(ev), "events", t / 1e9, "s", {n: sum(x["kind"] == n for x in truth) for n in names})
