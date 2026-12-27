#!/usr/bin/env python3
"""Name times from the simulated slots: sim_stats.py <directory of sim90?.json>"""
import json
import pathlib
import sys

rows = [r for f in sorted(pathlib.Path(sys.argv[1]).glob("sim9*.json")) for r in json.loads(f.read_text())]


def pct(v, p):
    v = sorted(v)
    return v[max(0, -(-len(v) * p // 100) - 1)]  # as follow_demo.py --report


print("| Protocol | Switches named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst |\n|---|---|---|---|---|---|")
for k in ("uart", "can", "i2c", "spi", "ws2812"):
    q = [r for r in rows if r["kind"] == k]
    new = [r for r in q if r["held"] != k]
    acc = [r["accept_ns"] / 1e6 for r in new if r["accept_ns"] is not None]
    print(f"| {k} | {len(acc)} | {len(new) - len(acc)} | {sum(len(r['wrong']) for r in q)} | {sum(r['dropped'] for r in q)} | "
          f"{pct(acc, 50):.2f} / {pct(acc, 95):.2f} / {max(acc):.2f} |")
q = [r for r in rows if r["kind"] in ("noise", "silence")]
print(f"\nslots {len(rows)}; noise or silence {len(q)}, {sum(bool(r['wrong']) for r in q)} with a name accepted")
