"""Replay the frozen roster candidates on the test-only independent source (#891).

    python3 verification/classifier/independent_roster.py --check

The pin is mandatory even without --check. No split or seed argument:
fitting and selection use only the existing generator and their own seeds.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from classifier import independent_traffic, roster, roster_members, roster_tree, traces, two_step

MANIFEST = Path(__file__).with_name("independent_roster_set.json")
SPLIT = "independent-roster-v1"
SEED = 891_002


def generate() -> list:
    master = random.Random(SEED)
    rows = []
    for kind, count in roster.COMPOSITION.items():
        label = traces.UNKNOWN if kind in roster.UNKNOWN_KINDS else kind
        for i in range(count):
            rng = random.Random(master.getrandbits(64))
            wires, bit, duration, params = independent_traffic.traffic(kind, rng)
            rows.append(roster.RosterTrace(
                f"{SPLIT}-{kind}-{i:05d}", label,
                tuple(traces.Wire(v, tuple(edges)) for v, edges in wires),
                duration, bit_time_ns=bit, time_resolution_ns=1, source="independent",
                params=tuple(sorted(dict(params, kind=kind).items()))))
    return rows


def pin(rows) -> dict:
    return dict(split=SPLIT, seed=SEED, traces=len(rows), sha256=traces.set_digest(rows),
                composition=dict(Counter(t.param("kind") for t in rows)))


def pinned_set() -> list:
    rows = generate()
    if pin(rows) != json.loads(MANIFEST.read_text(encoding="utf-8")):
        raise ValueError("independent roster set moved")
    return rows
