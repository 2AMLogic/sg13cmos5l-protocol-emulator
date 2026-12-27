"""Protocol switches and steady traffic through the watch chain (issue #886,
DR 0034 sections 3 and 5).

Scores the host model of the watch chain (`watch.py`: `classify_watch.asm`
keeping posting, `supervisor_watch.asm` judging) on seeded traffic and writes
the table of DR 0034 section 5:

    python3 verification/classifier/switch_measure.py --write         # table, seeds, numbers
    python3 verification/classifier/switch_measure.py --check-switch   # lint: the switch set
    python3 verification/classifier/switch_measure.py --check          # local: everything

Two sets, both from committed seeds (`switch_set.json`):

* **Switches**: for each ordered pair of the conversation protocols, and for
  each of them at a new rate, `SWITCH_PER_PAIR` traces spliced by
  `generate.splice` out of two test-like halves (`generate.one`, generator
  and independent source as in the test set). Scored with
  `score.score_switches`: time to rejection and to acceptance from the
  first edge of the new protocol, wrong names, and for the same-protocol
  pairs the rejections, which must be zero.
* **Steady traffic**: long, clean traces (no channel effects) of UART at
  three rates and CAN at three, each `STEADY_SECONDS` long. Counted with
  `score.false_rejections`'s rule over the simulated bus time behind it.

Nothing here is run on the RTL; `test_firmware_protocol_switch.py` compares
the firmware with this model on the RTL for one switch per pair.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from classifier import generate, score, traces, watch
from reference_models import can_2a, uart
from reference_models.waveform import Signal

HERE = Path(__file__).with_name("switch_set.json")
TABLE = Path(__file__).with_name("switch_results.md")
NUMBERS = Path(__file__).with_name("switch_results.json")

SWITCH_SEED = 886_001
STEADY_SEED = 886_002
SWITCH_PER_PAIR = 120
PAIRS = (("uart", "can"), ("can", "uart"), ("uart", "uart"), ("can", "can"))
STEADY_SECONDS = 60
STEADY_RATES = {"uart": (9600, 19200, 38400), "can": (125_000, 500_000, 1_000_000)}
#: `supervisor.asm`'s load, 52,495 cycles (record 20261224-191558-732e32e), at 20 ns.
LOAD_NS = 52_495 * watch.CLK_PERIOD_NS


def switch_set(seed: int = SWITCH_SEED) -> list:
    master = random.Random(seed)
    out = []
    for a, b in PAIRS:
        for index in range(SWITCH_PER_PAIR):
            rng = random.Random(master.getrandbits(64))
            halves = []
            for k, kind in enumerate((a, b)):
                source = generate.INDEPENDENT if rng.random() < 0.4 else "generator"
                halves.append(generate.one(generate.TEST, kind, rng, source, index))
            out.append(generate.splice(halves[0], halves[1], f"switch-{a}-to-{b}-{index:05d}"))
    return out


def steady_trace(kind: str, rate: int, seconds: int, rng: random.Random, index: int) -> traces.Trace:
    """`seconds` of clean back-to-back traffic at one rate on one wire."""
    period = 1e9 / rate
    line = Signal(1)
    t = 10.0 * period
    end = seconds * 1e9
    if kind == "uart":
        while t < end:
            t = uart.encode_frame(rng.randrange(256), rate, line, t)
            t += rng.uniform(0.0, 3.0) * period
    else:
        while t < end:
            bits, tail = can_2a.encode_frame(rng.randrange(0x800), bytes(rng.randrange(256) for _ in range(rng.randint(0, 8))),
                                             terminal_stuff=False)
            tail = tail[:1] + [0] + tail[2:] if rng.random() < 0.8 else tail
            for b in bits + tail + [1, 1, 1]:
                line.add(t, b)
                t += period
            t += rng.uniform(3.0, 20.0) * period
    wire = (1, tuple((int(round(tt)), lv) for tt, lv in line.transitions))
    return traces.make_trace(f"steady-{kind}-{rate}-{index:02d}", kind, [wire], int(end) + 1_000_000,
                             bit_time_ns=period, source="generator:steady", time_resolution_ns=1)


def steady_set(seed: int = STEADY_SEED) -> list:
    master = random.Random(seed)
    out = []
    for kind, rates in STEADY_RATES.items():
        for rate in rates:
            for index in range(2):
                out.append(steady_trace(kind, rate, STEADY_SECONDS, random.Random(master.getrandbits(64)), index))
    return out


def spec() -> dict:
    return {
        "schema": "classifier.switch_set/1",
        "decision_record": "spec/decision-records/0034-protocol-switch-rejection.md",
        "switch": {"seed": SWITCH_SEED, "per_pair": SWITCH_PER_PAIR, "pairs": [list(p) for p in PAIRS],
                   "halves": "generate.one(TEST) from both sources, spliced by generate.splice"},
        "steady": {"seed": STEADY_SEED, "seconds_per_trace": STEADY_SECONDS, "traces_per_rate": 2,
                   "rates": {k: list(v) for k, v in STEADY_RATES.items()}, "channel": "none (clean)"},
        "load_ns": LOAD_NS,
    }


def drops(trace, result, since_ns: int = 0) -> tuple[int, int]:
    """`(drops, corrections)` from `since_ns` on: every change away from the
    trace's own protocol while it was held, and every rejection of a name
    that was wrong. `score.false_rejections` counts at most one per trace and
    only after a right first answer; this counts each transition."""
    dropped = corrected = 0
    previous = None
    for t_ns, answer in score._timeline(result):
        if t_ns >= since_ns:
            if previous == trace.label and answer != trace.label:
                dropped += 1
            elif answer == traces.UNKNOWN and previous not in (None, trace.label):
                corrected += 1
        previous = answer
    return dropped, corrected


def steady_drops(trace_set, results) -> tuple[int, float]:
    by_id = {r.trace_id: r for r in results}
    count = sum(drops(t, by_id[t.trace_id])[0] for t in trace_set)
    return count, sum(t.duration_ns for t in trace_set) / 3.6e12


def measure_switches() -> tuple[list, dict]:
    switched = switch_set()
    results = [watch.result(t, watch.chain(t.waveform(), load_ns=LOAD_NS)) for t in switched]
    report = score.score_switches(switched, results)
    # the same-protocol pairs: score_switches has no rejection to time, so count them
    same = [(t, r) for t, r in zip(switched, results) if t.switches[0][1] == t.label]
    after = [drops(t, r, t.switches[0][0]) for t, r in same]
    same_rejected = sum(d for d, _ in after)
    same_corrected = sum(c for _, c in after)
    return switched, {
        "switch_traces": len(switched),
        "pairs": {p.name: {"n": p.n, "defined": p.defined, "median_ns": p.median_ns, "p95_ns": p.p95_ns}
                  for p in report.pairs},
        "wrong_names": report.wrong, "committed_names": report.committed,
        "same_protocol_rejections": same_rejected, "same_protocol_traces": len(same),
        "same_protocol_corrections": same_corrected,
    }


def measure() -> tuple[str, dict]:
    _switched, numbers = measure_switches()
    steady = steady_set()
    steady_results = [watch.result(t, watch.chain(t.waveform(), load_ns=LOAD_NS)) for t in steady]
    false_count, hours = steady_drops(steady, steady_results)
    per_rate = {}
    for t, r in zip(steady, steady_results):
        key = t.trace_id.rsplit("-", 1)[0]
        n, h = steady_drops([t], [r])
        d = per_rate.setdefault(key, {"traces": 0, "false_rejections": 0, "hours": 0.0})
        d["traces"] += 1
        d["false_rejections"] += n
        d["hours"] += h
    numbers.update({"false_rejections": false_count, "steady_hours": hours, "steady_per_rate": per_rate})
    return format(numbers, steady), numbers


def format(numbers: dict, steady) -> str:
    us = lambda ns: "n/a" if ns is None else f"{ns / 1000:.1f}"
    out = ["| switch | traces | time to rejection: defined | median µs | 95th µs | time to acceptance: defined | median µs | 95th µs |",
           "|---|---|---|---|---|---|---|---|"]
    pairs = numbers["pairs"]
    keys = list(pairs)
    for i in range(0, len(keys), 2):
        r, a = pairs[keys[i]], pairs[keys[i + 1]]
        out.append(f"| {keys[i].split(':')[0]} | {r['n']} | {r['defined']} | {us(r['median_ns'])} | {us(r['p95_ns'])} | "
                   f"{a['defined']} | {us(a['median_ns'])} | {us(a['p95_ns'])} |")
    out += ["",
            f"Wrong names on the switched traces: {numbers['wrong_names']} of {numbers['committed_names']} committed names, "
            f"over {numbers['switch_traces']} traces.",
            f"Same protocol at a new rate ({numbers['same_protocol_traces']} traces): {numbers['same_protocol_rejections']} drops of a correctly held name "
            f"after the switch, {numbers['same_protocol_corrections']} rejections correcting an earlier wrong name.",
            "", "| steady traffic | traces | false rejections | simulated hours |", "|---|---|---|---|"]
    for key in sorted(numbers["steady_per_rate"]):
        d = numbers["steady_per_rate"][key]
        out.append(f"| {key} | {d['traces']} | {d['false_rejections']} | {d['hours']:.4f} |")
    n, h = numbers["false_rejections"], numbers["steady_hours"]
    bound = f"with none seen, the 95 % upper bound is about {3.0 / h:.1f} per hour" if n == 0 else f"{n / h:.1f} per hour"
    out += ["", f"False rejections on steady traffic: {n} in {h:.4f} h of simulated bus time ({bound}).", ""]
    return "\n".join(out)


def header() -> str:
    return (f"# Protocol switches through the watch chain (issue #886, DR 0034 section 5)\n\n"
            f"Host model (`classifier/watch.py`) at the 20 ns clock; {SWITCH_PER_PAIR} switches per pair, "
            f"seeds in `switch_set.json`, numbers in `switch_results.json`. Regenerate with "
            f"`python3 verification/classifier/switch_measure.py --write`; `--check-switch` (the switch set) is in lint, "
            f"`--check` (everything, about a quarter of an hour) is a local run. No RTL was involved in this table.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--write", action="store_true", help="write switch_set.json and switch_results.md")
    ap.add_argument("--check", action="store_true",
                    help="recompute everything (about a quarter of an hour) and compare; exit 1 on drift")
    ap.add_argument("--check-switch", action="store_true",
                    help="recompute the switch set only (lint) and compare its numbers")
    args = ap.parse_args(argv)
    if args.check_switch:
        _, got = measure_switches()
        want = json.loads(NUMBERS.read_text(encoding="utf-8"))
        keys = ("switch_traces", "pairs", "wrong_names", "committed_names",
                "same_protocol_rejections", "same_protocol_traces",
                "same_protocol_corrections")
        bad = [k for k in keys if got[k] != want.get(k)]
        if json.loads(HERE.read_text(encoding="utf-8")) != spec():
            bad.append(str(HERE))
        for k in bad:
            print(f"switch_measure: {k} does not reproduce", file=sys.stderr)
        return 1 if bad else 0
    table, numbers = measure()
    text = header() + "\n\n" + table
    if args.write:
        HERE.write_text(json.dumps(spec(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
        TABLE.write_text(text, encoding="utf-8")
        NUMBERS.write_text(json.dumps(numbers, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(text)
        return 0
    if args.check:
        bad = []
        if json.loads(HERE.read_text(encoding="utf-8")) != spec():
            bad.append(f"{HERE} does not match the generator")
        if TABLE.read_text(encoding="utf-8") != text:
            bad.append(f"{TABLE} does not reproduce")
        if json.loads(NUMBERS.read_text(encoding="utf-8")) != numbers:
            bad.append(f"{NUMBERS} does not reproduce")
        for line in bad:
            print(line, file=sys.stderr)
        return 1 if bad else 0
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
