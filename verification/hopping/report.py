"""Recompute the full roster experiment from the published v1 shards."""
from __future__ import annotations

import argparse
import gzip
import json
import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import permutations
from pathlib import Path

import experiment as exp
import check_run_log
import run_log


@dataclass
class Trial:
    metrics: check_run_log.WindowMetrics
    observed: str
    pair: tuple[str, str] | None
    gaps: tuple[str, ...]
    decode_ns: int | None
    wrong: int
    reply_timeouts: int
    no_byte: int

    @property
    def truth(self):
        return self.metrics.protocol or self.metrics.slot_kind

    @property
    def timeout(self):
        if self.metrics.interaction == "round_trip":
            return self.metrics.conversation_ns is None
        return self.metrics.interaction == "one_way" and self.decode_ns is None


def summarize(records):
    checked = check_run_log.check_log(records, publish=True)
    if not checked.ok:
        raise ValueError(checked.errors)
    switches, events = [], defaultdict(list)
    for record in records[1:]:
        if record["type"] == "protocol_switch":
            switches.append(record)
        else:
            events[len(switches) - 1].append(record)

    rows, last, gaps = [], None, []
    for w, sw in zip(checked.windows, switches, strict=True):
        if (w.first_edge_t_ns is None) != (w.slot_kind == "silence"):
            raise ValueError(f"missing or unexpected stimulus in slot {w.slot}")
        pair = None
        if w.protocol:
            if sw["previous"] != last or sw["intervening"] != gaps:
                raise ValueError(f"bad transition history at slot {w.slot}")
            if last and last != w.protocol:
                pair = last, w.protocol
            last = w.protocol
        else:
            gaps.append(w.slot_kind)
        observation = sw["mailbox"]
        if (observation is None) != (sw["mailbox_writes"] == 0):
            raise ValueError("missing classifier evidence")
        if observation is None:
            observed = "no answer"
        else:
            t, byte = observation
            anchor = w.first_edge_t_ns if w.first_edge_t_ns is not None else w.switch_t_ns
            if not anchor <= t < sw["end_t_ns"]:
                raise ValueError("mailbox observation outside window")
            observed = {**exp.LOADED, 128: "ws2812", 192: "unknown"}.get(byte, f"0x{byte:02x}")

        counts = Counter()
        decode = None
        for event in events[w.slot]:
            if event["type"] == "round_trip":
                counts[event["verdict"]] += 1
            if (event["type"] == "one_way_decode" and event["protocol"] == w.protocol
                    and event["verdict"] == "ok" and decode is None
                    and w.first_edge_t_ns is not None and event["t_ns"] >= w.first_edge_t_ns):
                decode = event["t_ns"] - w.first_edge_t_ns
        rows.append(Trial(w, observed, pair, tuple(gaps), decode, counts["wrong_reply"],
                          counts["timeout"], sw.get("results_without_request_byte", 0)))
        if w.protocol:
            gaps = []
    return rows


def coverage(rows, families=exp.FAMILIES, repeats=6):
    counts = Counter(row.pair for row in rows if row.pair)
    expected = Counter({pair: repeats for pair in permutations(families, 2)})
    if counts != expected:
        raise ValueError(f"ordered pair coverage: missing {expected - counts}, extra {counts - expected}")
    return counts


def reconstruct(path):
    t = 0
    raw = bytearray()
    with gzip.open(path, "rb") as f:
        for line in f:
            delta, event = line.split(b" ", 1)
            t += int(delta)
            raw.extend(str(t).encode() + b" " + event)
    return bytes(raw)


def verify(directory, replay=False):
    plan = json.loads((directory / "plan.json").read_text())
    runtime = json.loads((directory / "runtime.json").read_text())
    seeds = list(exp.SEEDS)
    if plan["seeds"] != seeds or [s["seed"] for s in runtime["shards"]] != seeds:
        raise ValueError("missing, duplicated or unexpected seed")
    for suffix in (".jsonl", ".trace.gz"):
        if {p.name for p in directory.glob("*" + suffix)} != {f"{s}{suffix}" for s in seeds}:
            raise ValueError("missing or unexpected shard " + suffix)
    if plan["inputs"] != exp.inputs() or plan["flash_sha256"] != exp.digest(exp.demo.flash_image()):
        raise ValueError("experiment inputs differ from run revision")
    all_rows = []
    for shard in runtime["shards"]:
        seed = shard["seed"]
        names = exp.schedule(seed)
        raw = reconstruct(directory / f"{seed}.trace.gz")
        data = (directory / f"{seed}.jsonl").read_bytes()
        if (exp.digest(data) != shard["log_sha256"] or exp.digest(raw) != shard["raw_sha256"]
                or exp.digest(exp.stream(seed, names)) != shard["input_sha256"]):
            raise ValueError(f"shard {seed} changed")
        records = run_log.parse_jsonl(data.decode())
        meta = dict(seed=seed, git_commit=plan["git_commit"], date_utc=plan["date_utc"])
        if records[0]["source_kind"] != "simulation" or any(records[0][k] != v for k, v in meta.items()):
            raise ValueError(f"wrong provenance for {seed}")
        if replay:
            from export import export_log
            if export_log(raw, names, **meta) != records:
                raise ValueError(f"wire replay disagrees for {seed}")
        rows = summarize(records)
        if [r.truth for r in rows] != names or len(rows) != shard["trials"]:
            raise ValueError(f"missing or unexpected trial in {seed}")
        if any(r.metrics.interaction != exp.CASES[r.truth].mode for r in rows):
            raise ValueError(f"wrong interaction in {seed}")
        all_rows.extend(rows)
    coverage(all_rows)
    return all_rows


def distribution(values):
    samples = sorted(x for x in values if x is not None)
    if not samples:
        return 0, None, None, None, len(values)
    n = len(samples)
    return n, statistics.median(samples), samples[math.ceil(.95 * n) - 1], samples[-1], len(values) - n


def admission(rows):
    n = len(rows)
    named = sum(not r.metrics.missed_switch for r in rows)
    success = sum(not r.timeout for r in rows)
    faults = sum(bool(r.metrics.wrong_name_count or r.metrics.false_rejection_count) for r in rows)
    passed = n > 0 and min(named, success) * 100 >= 95 * n and faults * 100 <= n
    return n, named, success, faults, "pass" if passed else "fail"
