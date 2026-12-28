import collections, glob, json, math, sys
KN = ["i2c", "spi", "ws2812", "can", "uart"]
runs = [json.load(open(f)) for f in sorted(sys.argv[1:])]
pc = lambda v, p: sorted(v)[max(0, math.ceil(p * len(v)) - 1)] if v else None
f = lambda x: "-" if x is None else f"{x:.2f}"
R = [r for x in runs for r in x["rows"]]; print("runs", len(runs), "segments", len(R))
acc = collections.defaultdict(list); rej = collections.defaultdict(list); miss = collections.Counter(); n = collections.Counter(); held = collections.Counter(); wrong = collections.Counter(); quiet = []; drop = collections.Counter()
for r in R:
    k = r["kind"]; n[k] += 1; other = [a for a in r["accepts"] if a[1] != k]
    if k not in KN:
        if r["accepts"]: quiet.append((k, r["held"], r["accepts"]))
        continue
    wrong[k] += len(other)
    if r["held"] == k:                                     # came back to the name still held through noise/silence
        held[k] += 1; drop[k] += len(r["rejects"]); continue
    t = next((a[0] for a in r["accepts"] if a[1] == k), None)
    if t is None: miss[k] += 1
    else: acc[k].append(t); drop[k] += sum(x > t for x in r["rejects"])
    if r["held"] and r["rejects"]: rej[r["held"], k].append(r["rejects"][0])
print("protocol  switches  already-held  accepted  missed  accept ms median/95%/worst   wrong names  drops after acceptance")
for k in KN: v = acc[k]; print(f"{k:8} {n[k]:6} {held[k]:10} {len(v):11} {miss[k]:7}   {f(pc(v,.5)):>8} {f(pc(v,.95)):>8} {f(max(v,default=None)):>8} {wrong[k]:9} {drop[k]:9}")
a = [x for v in acc.values() for x in v]; j = [x for v in rej.values() for x in v]
print("all accept ms", f(pc(a,.5)), f(pc(a,.95)), f(max(a)), "n", len(a)); print("all reject ms", f(pc(j,.5)), f(pc(j,.95)), f(max(j)), "n", len(j))
print("noise", n["noise"], "silence", n["silence"], "names accepted there:", quiet)
print("steady seconds after acceptance", round(sum(r["len_ms"] for r in R if r["kind"] in KN) / 1e3, 1))
