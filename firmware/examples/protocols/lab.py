#!/usr/bin/env python3
"""Assemble, test and export the protocol examples. No dependencies outside the repo."""
import argparse
import hashlib
import importlib
import json
from pathlib import Path
import re
import sys

from engine import HERE, Trace, simulate
import loadseq

GROUPS = {
    "interfaces": "Sensors and buses",
    "instruments": "Instruments",
    "measurements": "Measurement",
    "controllers": "Controllers",
    "keyboards": "Keyboards",
    "parallel": "Parallel and terminal links",
    "heritage": "Retro computing",
    "telegraph": "Telegraphy and time",
    "industrial": "Industrial",
}


def inventory(group=None):
    entries, tests = {}, {}
    for name in ([group] if group else GROUPS):
        mod = importlib.import_module(name)
        for ex in mod.examples():
            if not re.fullmatch("[a-z][a-z0-9_]*", ex.key) or ex.key in entries:
                raise ValueError(f"invalid or duplicate key {ex.key}")
            entries[ex.key] = ex
        cases = importlib.import_module("check_" + name).cases()
        if set(cases) & tests.keys():
            raise ValueError(f"duplicate case in {name}")
        tests.update(cases)
    tested = {k.split(".")[0] for k in tests}
    if tested != set(entries):
        raise ValueError(f"missing or orphan examples {tested ^ set(entries)}")
    return entries, tests


def image(words):
    return "".join(f"{w:04X}\n" for w in words)


def digest(words):
    return hashlib.sha256(image(words).encode("ascii")).hexdigest()


def stuck(events, column, mask, high, start=0):
    """Force one external signal and coalesce changes hidden by the fault."""
    result = []
    if start:
        result.append(events[0])
        events = [(start, *events[0][1:]), *events[1:]]
    for event in events:
        state = list(event)
        state[column] = (state[column] & ~mask) | (mask if high else 0)
        if not result or state[1:] != list(result[-1][1:]):
            result.append(tuple(state))
    return result


def damage_test(check, trace):
    """All mutations must trip the decoder. A crash is a verifier error."""
    events = trace.events
    counts = {"stuck": 0, "after_reset": 0, "speed": 0, "drop": 0, "invert": 0}

    def reject(kind, broken, where):
        try:
            check(Trace(broken))
        except AssertionError:
            counts[kind] += 1
            return
        raise AssertionError(f"decoder accepted {kind}: {where}")

    # Every output bit that toggled, including open-drain enables and the
    # preloaded latch. Also inject high after the mode drop to retain edge 0.
    for col, port in enumerate(("UO", "UIO", "OE"), 1):
        for bit in range(8):
            mask = 1 << bit
            if not any(e[col] & mask for e in events):
                continue
            for level in (0, 1):
                reject("stuck", stuck(events, col, mask, level), f"{port}{bit}={level}")
            reject("after_reset", stuck(events, col, mask, 1, start=1), f"{port}{bit}=1")
    if not counts["stuck"]:
        raise AssertionError("no changing output pin")
    for scale in (0.85, 1.15):
        reject("speed", [(round(n*scale), *pins) for n, *pins in events], scale)
    for i in sorted({1, len(events) // 2, len(events) - 1}):
        reject("drop", events[:i] + events[i+1:], i)
        inverted = (events[i][0], *(v ^ 255 for v in events[i][1:]))
        reject("invert", events[:i] + [inverted] + events[i+1:], i)
    return counts


def single_bit_sweep(check, trace):
    """Flip each pin separately on up to 32 evenly distributed changes.

    Include both ends of long captures. Each mutation spans just one
    interval, leaving all other states and edge times unchanged.
    """
    events = trace.events
    last = len(events) - 1
    steps = min(last, 32)
    indices = [1] if steps == 1 else [1 + (last - 1)*i//(steps - 1) for i in range(steps)]
    for index in indices:
        for column, port in enumerate(("UO", "UIO", "OE"), 1):
            for bit in range(8):
                state = list(events[index])
                state[column] ^= 1 << bit
                broken = events.copy()
                broken[index] = tuple(state)
                try:
                    check(Trace(broken))
                except AssertionError:
                    continue
                raise AssertionError(f"decoder accepted a flipped {port}{bit} at edge {state[0]}")
    return 24 * steps


def verify(words, case):
    trace = simulate(words, case)
    case.check(trace)
    return trace, damage_test(case.check, trace)


def export(ex, target):
    target.mkdir(parents=True, exist_ok=True)
    for i, src in enumerate(ex.sources):
        (target / f"p{i}.asm").write_text(src.rstrip() + "\n")
    words = ex.words()
    (target / f"{ex.key}.hex").write_text(image(words))
    print(f"{ex.key}  {len(words)} words  {digest(words)}")


def captures(group):
    """Yield current images and their validated, previously captured RTL cases."""
    if not __debug__:
        raise RuntimeError("the pin validators need Python assertions")
    examples, tests = inventory(group)
    data = json.loads((HERE / "records" / f"{group}.json").read_text())
    if data.keys() != tests.keys():
        raise ValueError(f"capture list differs for {group}: {data.keys() ^ tests.keys()}")
    for key, ex in examples.items():
        words = ex.words()
        results = {}
        for name, case in tests.items():
            if name.split(".")[0] != key:
                continue
            result = data[name]
            if (result["words"] != len(words) or result["image"] != digest(words)
                    or result["cycles"] != case.cycles
                    or result["inputs"] != {str(k): list(v) for k, v in case.inputs.items()}):
                raise ValueError(f"{name}: stale image, duration or stimulus")
            events = [tuple(event) for event in result["events"]]
            if (not events or events[0] != (0, 0, 0, 0)
                    or any(len(e) != 4 or any(not isinstance(x, int) or not 0 <= x <= 255 for x in e[1:])
                           for e in events)
                    or any(not a[0] < b[0] <= case.cycles or a[1:] == b[1:]
                           for a, b in zip(events, events[1:]))):
                raise ValueError(f"{name}: invalid pin record")
            trace = Trace(events)
            case.check(trace)
            if damage_test(case.check, trace) != result["rejected"]:
                raise ValueError(f"{name}: damage test changed")
            results[name] = result
        yield ex, words, results


def table():
    lines = ["# Firmware example index", "",
             "Each row links to the generator and its reference. Select a group’s pin record for the exact "
             "stimulus and transitions. A rate describes the example at a 50 MHz clock. "
             "See the [guide](README.md) for scope, assembly and verification.", "",
             "Regenerate this index with `python3 lab.py table > TABLE.md` in this directory."]
    for group, label in GROUPS.items():
        lines += ["", f"## {label}", "",
                  f"[Pin records](records/{group}.json) · [Decoders](check_{group}.py)", "",
                  "| Program | Rate or timing | Tested operation | Pins | Words | Cases |",
                  "|---|---|---|---|---:|---:|"]
        for ex, words, tests in captures(group):
            name = f"[{ex.name}]({ex.source})<br>[`{ex.key}`]({group}.py)"
            cols = [name, ex.rate, ex.role, ex.pins, str(len(words)), str(len(tests))]
            lines.append("| " + " | ".join(c.replace("|", r"\|") for c in cols) + " |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["list", "check", "audit", "sweep", "build", "table"])
    parser.add_argument("name", nargs="?", help="example key or group (default all)")
    parser.add_argument("--out", type=Path, help="output directory for build")
    args = parser.parse_args()
    if args.command == "build" and not args.out:
        parser.error("build needs --out DIRECTORY")
    if not __debug__:
        parser.error("assertions must be enabled for verification")
    if args.command == "table":
        if args.name:
            parser.error("table always covers all groups")
        print(table(), end="")
        return
    group = args.name if args.name in GROUPS else None
    entries, cases = inventory(group)
    if args.command in ("audit", "sweep"):
        captured = {k: v for g in ([group] if group else GROUPS)
                    for _, _, records in captures(g) for k, v in records.items()}
        if args.command == "audit" and args.name is None and (HERE / "TABLE.md").read_text() != table():
            parser.error("TABLE.md is stale, regenerate with the table command")
    if args.name and args.name not in GROUPS:
        if args.name not in entries:
            parser.error(f"unknown example {args.name}")
        entries = {args.name: entries[args.name]}
    for key, ex in entries.items():
        if args.command == "build":
            export(ex, args.out / key)
        elif args.command == "sweep":
            for name, result in captured.items():
                if name.split(".")[0] == key:
                    trace = Trace([tuple(event) for event in result["events"]])
                    try:
                        count = single_bit_sweep(cases[name].check, trace)
                    except Exception:
                        print(f"FAIL {name}", file=sys.stderr)
                        raise
                    print(f"PASS {name}: rejected {count} single-bit faults")
        elif args.command == "list":
            print(f"{key:22} {ex.name:30} {ex.rate}  {ex.role}")
        else:
            words = ex.words()
            if loadseq.simulate_load(loadseq.generate_steps(words)) != words:
                raise ValueError(f"{key}: serial load round trip failed")
            for name, case in cases.items():
                if name.split(".")[0] == key:
                    try:
                        trace, damage = verify(words, case)
                        if args.command == "audit" and [list(e) for e in trace.events] != captured[name]["events"]:
                            raise ValueError(f"{name}: recorded RTL differs from instruction model")
                    except Exception:
                        print(f"FAIL {name}", file=sys.stderr)
                        raise
                    print(f"PASS {name}: {len(words)} words, {len(trace.events)-1} edges, rejected {sum(damage.values())} faults")


if __name__ == "__main__":
    main()
