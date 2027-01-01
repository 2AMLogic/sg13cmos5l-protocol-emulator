#!/usr/bin/env python3
"""Build and validate the recording bundle for the identification demo."""
import argparse
import json
from pathlib import Path

from engine60.measure import valid
from recognize import verify


def combine(boards, pixels):
    if not __debug__:
        raise RuntimeError("enable assertions")
    for runs, frequency in [(boards, 50_000_000), (pixels, 60_000_000)]:
        if [r["unit"] for r in runs] != ["A", "B"] or runs[0]["started"] == runs[1]["started"]:
            raise ValueError("expected one independent recording on each board")
        if any(r["clock_hz"] != frequency for r in runs) or len({r["bitstream"] for r in runs}) != 1:
            raise ValueError("inconsistent build or clock")
    cases, repeat = map(verify, boards)
    if cases != repeat:
        raise ValueError("the chips did not agree")
    durations = [valid(r) for r in pixels]
    # PING byte 7 reports the state before reset, including the prior EXEC.
    # The independent validator above checks both PING signatures and versions.
    if bytes.fromhex(pixels[0]["replies"])[8:] != bytes.fromhex(pixels[1]["replies"])[8:]:
        raise ValueError("pixel traces disagree")
    return dict(cases=cases, boards=boards, pixels=pixels, elapsed=durations)


def check(path):
    data = json.loads(path.read_text())
    if data != combine(data["boards"], data["pixels"]):
        raise ValueError("the displayed records differ from raw captures")
    return data


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--boards", type=Path, nargs=2)
    p.add_argument("--pixels", type=Path, nargs=2)
    p.add_argument("--out", type=Path)
    p.add_argument("--check", type=Path)
    args = p.parse_args()
    if args.check:
        print("PASS", len(check(args.check)["cases"]), "cases per board")
    elif args.boards and args.pixels and args.out:
        data = combine([json.loads(p.read_text()) for p in args.boards],
                       [json.loads(p.read_text()) for p in args.pixels])
        args.out.write_text(json.dumps(data, separators=(",", ":")) + "\n")
    else:
        p.error("supply --check or --boards, --pixels and --out")
