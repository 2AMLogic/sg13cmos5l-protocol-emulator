#!/usr/bin/env python3
"""Test serially loaded images on the full Verilated Tiny Tapeout top."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from engine import ROOT, HERE, Trace
from lab import digest, inventory, verify

REQUEST = ROOT / "verification/request-protocol-examples.json"


def build(folder):
    req = json.loads(REQUEST.read_text())
    rtl = [(REQUEST.parent / f).resolve() for f in req["sources"]]
    subprocess.run(["verilator", "--cc", "--exe", "--build", "-j", "4",
                    "--prefix", "Vchip", "--top-module", req["hdl_toplevel"],
                    "--no-timing", "-Wno-STMTDLY", "-DFUNCTIONAL=1", "--timescale", "1ns/1ns",
                    "--Mdir", str(folder), *rtl, HERE / "pins.cpp"], check=True)
    return folder / "Vchip"


def run(binary, words, case, *, icp2=False):
    stream = [len(words), case.cycles, len(case.inputs), *words]
    for edge, (ui, io) in sorted(case.inputs.items()):
        if not (0 <= edge <= case.cycles and 0 <= ui <= 255 and 0 <= io <= 255):
            raise ValueError((edge, ui, io))
        stream.extend([edge, ui, io])
    cmd = [binary, "+icp2"] if icp2 else [binary]
    output = subprocess.check_output(cmd, input=" ".join(map(str, stream)).encode(), timeout=300)
    events = []
    for line in output.splitlines():
        edge, pins = map(int, line.split())
        events.append((edge, pins >> 16, pins >> 8 & 255, pins & 255))
    return Trace(events)


def compare(expected, actual):
    if expected.events != actual.events:
        for i, (a, b) in enumerate(zip(expected.events, actual.events)):
            if a != b:
                raise AssertionError(f"transition {i}: model {a}, RTL {b}")
        raise AssertionError(f"model {len(expected.events)} events, RTL {len(actual.events)}")


def item(binary, name, ex, case):
    words = ex.words()
    expected, damage = verify(words, case)
    actual = run(binary, words, case)
    compare(expected, actual)
    case.check(actual)
    print(f"PASS {name}  {len(words)} words  {case.cycles} cycles  {len(actual.events)-1} changes", flush=True)
    return {"image": digest(words), "words": len(words), "cycles": case.cycles,
            "inputs": case.inputs, "events": actual.events, "rejected": damage}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("group", nargs="?", help="limit the run to one firmware group")
    p.add_argument("--binary", type=Path, help="reuse a local test executable")
    p.add_argument("--out", type=Path, help="write a JSON pin record")
    args = p.parse_args()
    if not __debug__:
        p.error("assertions must be enabled")
    entries, cases = inventory(args.group)
    with tempfile.TemporaryDirectory() as tmp:
        binary = args.binary.resolve() if args.binary else build(Path(tmp))
        results = {}
        for name, case in cases.items():
            try:
                results[name] = item(binary, name, entries[name.split(".")[0]], case)
            except Exception:
                print(f"FAIL {name}")
                raise
    if args.out:
        args.out.write_text(json.dumps(results, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
