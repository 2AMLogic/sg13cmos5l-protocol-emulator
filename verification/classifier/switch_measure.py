"""Protocol switches and steady traffic through the watch chain (issue #886,
DR 0034 sections 3 and 5).

Scores the host model of the watch chain (`watch.py`: `classify_watch.asm`
keeping posting, `supervisor_watch.asm` judging) on seeded traffic and writes
the table of DR 0034 section 5:

    python3 verification/classifier/switch_measure.py --write-switch  # refresh switches, retain steady provenance
    python3 verification/classifier/switch_measure.py --write         # fresh measurements of both sets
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
  three rates and CAN at three, `STEADY_TRACES_PER_RATE` of `STEADY_SECONDS`
  each (30 minutes per protocol). Every drop of a correctly held name is
  counted over the simulated bus time.

Nothing here is run on the RTL; `test_firmware_protocol_switch.py` compares
the firmware with this model on the RTL for one switch per pair.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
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
STEADY_TRACES_PER_RATE = 10                  # 10 min a rate: 30 min a protocol (DR 0034 section 3)
STEADY_JOBS = 2                              # shared hosts: no more than two
STEADY_RATES = {"uart": (9600, 19200, 38400), "can": (125_000, 500_000, 1_000_000)}
LOAD_NS = watch.LOAD_NS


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
    """`seconds` of clean back-to-back traffic at one rate on the receive
    wire W2, the other three bus wires high. The supervisor's UART framing
    check reads W2, so traffic on any other wire would never exercise it."""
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
            bits, tail = can_2a.encode_frame(rng.randrange(0x800), bytes(rng.randrange(256) for _ in range(rng.randint(0, 8))))
            tail = tail[:1] + [0] + tail[2:] if rng.random() < 0.8 else tail
            for b in bits + tail + [1, 1, 1]:
                line.add(t, b)
                t += period
            t += rng.uniform(3.0, 20.0) * period
    idle = (1, ())
    wire = (1, tuple((int(round(tt)), lv) for tt, lv in line.transitions))
    return traces.make_trace(f"steady-{kind}-{rate}-{index:02d}", kind, [idle, idle, wire, idle], int(end) + 1_000_000,
                             bit_time_ns=period, source="generator:steady", time_resolution_ns=1)


def steady_jobs(seed: int = STEADY_SEED) -> list[tuple[str, int, int, int]]:
    """`[(kind, rate, trace_seed, index)]`, in the master seed's order."""
    master = random.Random(seed)
    return [(kind, rate, master.getrandbits(64), index)
            for kind, rates in STEADY_RATES.items() for rate in rates
            for index in range(STEADY_TRACES_PER_RATE)]


def spec() -> dict:
    return {
        "schema": "classifier.switch_set/1",
        "decision_record": "spec/decision-records/0034-protocol-switch-rejection.md",
        "switch": {"seed": SWITCH_SEED, "per_pair": SWITCH_PER_PAIR, "pairs": [list(p) for p in PAIRS],
                   "halves": "generate.one(TEST) from both sources, spliced by generate.splice"},
        "steady": {"seed": STEADY_SEED, "seconds_per_trace": STEADY_SECONDS, "traces_per_rate": STEADY_TRACES_PER_RATE,
                   "rates": {k: list(v) for k, v in STEADY_RATES.items()}, "channel": "none (clean)",
                   "rx_wire": "W2, the other three high"},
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
    held = {}                                # switches at which the old name was held
    for t, r in zip(switched, results):
        at, new = t.switches[0]
        if new != t.label:
            key = f"{t.label} to {new}"
            held[key] = held.get(key, 0) + (score._answer_at(score._timeline(r), at) == t.label)
    # the same-protocol pairs: score_switches has no rejection to time, so count them
    same = [(t, r) for t, r in zip(switched, results) if t.switches[0][1] == t.label]
    after = [drops(t, r, t.switches[0][0]) for t, r in same]
    same_rejected = sum(d for d, _ in after)
    same_corrected = sum(c for _, c in after)
    return switched, {
        "switch_traces": len(switched),
        "pairs": {p.name: {"n": p.n, "defined": p.defined, "median_ns": p.median_ns, "p95_ns": p.p95_ns}
                  for p in report.pairs},
        "held_at_switch": held,
        "wrong_names": report.wrong, "committed_names": report.committed,
        "same_protocol_rejections": same_rejected, "same_protocol_traces": len(same),
        "same_protocol_corrections": same_corrected,
    }


def steady_one(job: tuple[str, int, int, int]) -> tuple[str, int, float]:
    """One trace's `(rate key, drops, hours)`; one large waveform per process."""
    kind, rate, seed, index = job
    t = steady_trace(kind, rate, STEADY_SECONDS, random.Random(seed), index)
    result = watch.result(t, watch.chain(t.waveform(), load_ns=LOAD_NS))
    n, h = steady_drops([t], [result])
    return f"steady-{kind}-{rate}", n, h


def measure_steady() -> dict:
    per_rate = {}
    with multiprocessing.Pool(STEADY_JOBS, maxtasksperchild=1) as pool:
        for key, n, h in pool.imap(steady_one, steady_jobs(), chunksize=1):
            d = per_rate.setdefault(key, {"traces": 0, "false_rejections": 0, "hours": 0.0})
            d["traces"] += 1
            d["false_rejections"] += n
            d["hours"] += h
            print(f"switch_measure: {key} trace {d['traces']}: {n} drops", file=sys.stderr, flush=True)
    return {"status": "current", "seed": STEADY_SEED, "per_rate": per_rate,
            "false_rejections": sum(d["false_rejections"] for d in per_rate.values()),
            "hours": sum(d["hours"] for d in per_rate.values())}


def format(numbers: dict) -> str:
    us = lambda ns: "n/a" if ns is None else f"{ns / 1000:.1f}"
    out = ["| switch | traces | old name held | rejection: seen | missed | median µs | 95th µs "
           "| acceptance: seen | missed | median µs | 95th µs |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    pairs = numbers["pairs"]
    for name in sorted({k.split(":")[0] for k in pairs}):
        r, a = pairs[f"{name}: reject"], pairs[f"{name}: accept"]
        held = numbers["held_at_switch"].get(name)
        rejection = (f"- | - | - | - | - " if held is None else       # same protocol: nothing to reject
                     f"{held} | {r['defined']} | {held - r['defined']} | {us(r['median_ns'])} | {us(r['p95_ns'])} ")
        out.append(f"| {name} | {r['n']} | {rejection}| "
                   f"{a['defined']} | {a['n'] - a['defined']} | {us(a['median_ns'])} | {us(a['p95_ns'])} |")
    out += ["",
            f"Wrong names on the switched traces: {numbers['wrong_names']} of {numbers['committed_names']} committed names, "
            f"over {numbers['switch_traces']} traces.",
            f"Same protocol at a new rate ({numbers['same_protocol_traces']} traces): {numbers['same_protocol_rejections']} drops of a correctly held name "
            f"after the switch. Rejections correcting an earlier wrong name: {numbers['same_protocol_corrections']}."]
    steady = numbers["steady"]
    if steady["status"] == "historical":
        out += ["", f"**Historical steady traffic.** These rows were measured at `{steady['revision'][:9]}` "
                f"using `{steady['scorer']}`. They describe that revision only."]
    else:
        out += ["", f"Steady traffic, seed {steady['seed']}."]
    out += ["", "| steady traffic | traces | false rejections | simulated hours |", "|---|---|---|---|"]
    for key in sorted(steady["per_rate"]):
        d = steady["per_rate"][key]
        out.append(f"| {key} | {d['traces']} | {d['false_rejections']} | {d['hours']:.4f} |")
    n, h = steady["false_rejections"], steady["hours"]
    bound = f"with none seen, the 95 % upper bound is about {3.0 / h:.1f} per hour" if n == 0 else f"{n / h:.1f} per hour"
    out += ["", f"False rejections on steady traffic: {n} in {h:.4f} h of simulated bus time ({bound}).", ""]
    return "\n".join(out)


def header() -> str:
    return (f"# Protocol switches through the watch chain (issue #886, DR 0034 section 5)\n\n"
            f"Host model (`classifier/watch.py`) at the 20 ns clock; {SWITCH_PER_PAIR} switches per pair, "
            f"seeds in `switch_set.json`, numbers in `switch_results.json`. Regenerate with "
            f"`python3 verification/classifier/switch_measure.py --write-switch`. "
            f"`--check-switch` verifies the switch measurements and table. "
            f"`--write` also remeasures steady traffic.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="regenerate switch and steady measurements")
    mode.add_argument("--write-switch", action="store_true", help="regenerate switches, retaining the attributed steady record")
    mode.add_argument("--check", action="store_true", help="verify published results, recomputing current measurements")
    mode.add_argument("--check-switch", action="store_true", help="verify switch results and the published table")
    args = ap.parse_args(argv)
    _, numbers = measure_switches()
    prior = json.loads(NUMBERS.read_text(encoding="utf-8")) if NUMBERS.exists() else {}
    steady = prior.get("steady")
    if args.write or steady is None or (args.check and steady["status"] == "current"):
        steady = measure_steady()
    numbers["steady"] = steady
    table = header() + "\n\n" + format(numbers)
    files = {HERE: json.dumps(spec(), indent=2, sort_keys=True) + "\n",
             NUMBERS: json.dumps(numbers, indent=2, sort_keys=True) + "\n", TABLE: table}
    if args.check or args.check_switch:
        bad = [path for path, expected in files.items() if path.read_text(encoding="utf-8") != expected]
        for path in bad:
            print(f"switch_measure: {path.name} does not reproduce", file=sys.stderr)
        return int(bool(bad))
    if args.write or args.write_switch:
        for path, content in files.items():
            path.write_text(content, encoding="utf-8")
    print(table)
    return 0


if __name__ == "__main__":
    sys.exit(main())
