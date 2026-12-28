#!/usr/bin/env python3
"""Assemble, test and export the protocol examples. No dependencies outside the repo."""
import argparse
import hashlib
import importlib
from pathlib import Path
import re
import sys

from engine import Trace, simulate
import loadseq

GROUPS = {
    "interfaces": "Sensors and buses",
    "instruments": "Instruments",
    "measurements": "Measurement",
    "controllers": "Controllers",
    "keyboards": "Keyboards",
    "parallel": "Parallel and terminal links",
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


def damage_test(check, trace):
    """Require the same checker to fail on loss or corruption of a pin event."""
    events = trace.events
    for i in dict.fromkeys((len(events) // 2, 1, len(events) - 1)):
        if i < 1 or i >= len(events):
            continue
        for description, broken in [
            ("drop", events[:i] + events[i + 1:]),
            ("invert", events[:i] + [(events[i][0], *(x ^ 255 for x in events[i][1:]))] + events[i + 1:]),
        ]:
            try:
                check(Trace(broken))
            except AssertionError:
                return f"{description} event {i}"
    raise AssertionError("validator accepted every damaged trace")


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["list", "check", "build"])
    parser.add_argument("name", nargs="?", help="example key or group (default all)")
    parser.add_argument("--out", type=Path, help="output directory for build")
    args = parser.parse_args()
    if args.command == "build" and not args.out:
        parser.error("build needs --out DIRECTORY")
    if not __debug__:
        parser.error("assertions must be enabled for verification")
    entries, cases = inventory(args.name if args.name in GROUPS else None)
    if args.name and args.name not in GROUPS:
        if args.name not in entries:
            parser.error(f"unknown example {args.name}")
        entries = {args.name: entries[args.name]}
    for key, ex in entries.items():
        if args.command == "build":
            export(ex, args.out / key)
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
                    except Exception:
                        print(f"FAIL {name}", file=sys.stderr)
                        raise
                    print(f"PASS {name}: {len(words)} words, {len(trace.events)-1} edges, rejected {damage}")


if __name__ == "__main__":
    main()
