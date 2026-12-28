import bisect, collections, json, sys
sys.path.insert(0, sys.argv.pop())   # last argument: the src directory of saleae-tools
from saleae_tools.binexport import read_digital
d, T = sys.argv[1], json.load(open(sys.argv[2])); truth = T["hops"]
ch = {n: read_digital(f"{d}/digital_{i}.bin").chunks[0] for n, i in dict(b3=0, b2=1, b1=2, b0=3, b7=6, b6=7, mark=14).items()}
N = {0: None, 2: "uart", 4: "can", 5: "i2c", 6: "spi", 0x80: "ws2812"}
def shown(t): return N.get(sum(ch[f"b{b}"].level_at(t) << b for b in (0, 1, 2, 7)), "?")
marks = list(ch["mark"].transitions)
if len(marks) == len(truth) + 2 and len(truth) % 2 == 0: marks.pop()
if len(marks) != len(truth) + 1: sys.exit(f"DISCARD marker count {len(marks)} for {len(truth)} hops")
acc = [(t, shown(t + 4e-7)) for t in ch["b3"].transitions]; rej = list(ch["b6"].transitions)
at = [t for t, _ in acc]; rows = []
for i, (h, a, b) in enumerate(zip(truth, marks, marks[1:])):
    z = a + ((h["first_edge_ns"] or h["start_ns"]) - h["start_ns"]) * 1e-9
    held = shown(a); ev = [(round((t - z) * 1e3, 5), n) for t, n in acc[bisect.bisect_left(at, a):bisect.bisect_left(at, b)]]
    rj = [round((t - z) * 1e3, 5) for t in rej if a <= t < b]
    rows.append(dict(kind=h["kind"], prev=truth[i-1]["kind"] if i else None, held=held, accepts=ev, rejects=rj, len_ms=(b - a) * 1e3))
json.dump(dict(seed=T["seed"], rows=rows), open(sys.argv[3], "w")); print("scored", len(rows), "accepts", len(acc), "rejects", len(rej))
