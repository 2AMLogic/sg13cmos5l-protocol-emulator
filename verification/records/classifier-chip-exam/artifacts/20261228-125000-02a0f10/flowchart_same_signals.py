#!/usr/bin/env python3
"""The committed flowchart (classify_rules, host model) on the signals of an exam seed.

    python3 flowchart_same_signals.py REPOSITORY SEED SCALE
"""
import json
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT, SEED, SCALE = Path(sys.argv[1]).resolve(), sys.argv[2], int(sys.argv[3])
sys.path.insert(0, str(ROOT / "verification"))
from classifier import generate as g, rules, traces  # noqa: E402


def one(job):
    kind, i = job
    tr = g.one(g.TEST, kind, random.Random(f"{SEED}/{kind}/{i}"), g.source_for(g.TEST, kind, i), i)
    return tr.label, rules.classify(tr.waveform())[0]


if __name__ == "__main__":
    jobs = [(k, i) for k, c in g.COMPOSITION[g.TEST].items() for i in range(SCALE * c)]
    with ProcessPoolExecutor() as ex:
        got = list(ex.map(one, jobs, chunksize=32))
    known = [x for x in got if x[0] in traces.KNOWN]
    print(json.dumps({"seed": SEED, "signals": len(got), "of_the_five_protocols": len(known),
                      "named_correctly": sum(a == b for a, b in known), "wrong_name": sum(b in traces.KNOWN and a != b for a, b in got),
                      "per_protocol": {k: [sum(a == k == b for a, b in got), sum(a == k for a, _ in got)] for k in traces.KNOWN}}))
