"""Three cycles of four independent pulse trains, with one pin per engine."""
from hashlib import sha256
import json
from pathlib import Path

from .observe import utc
from capture_examples import digest, take, unpack, stimulus
from engine import Case, delay
from recognize import isolated
import asm

HITS = (3, 4, 5, 7)
CYCLE, HIGH = 42_000, 500
CASE = Case(3*CYCLE+1000, None)


def sources():
    select = ""
    for i in range(1, 4):
        select += f"LDI R0, {128+16*i}\nWCTL ENG_CTRL, R0\nLDI R0, {1<<i}\nWCTL PIN_UO_MASK, R0\n"
    select += "LDI R0, 15\nWCTL ENG_CTRL, R0\nNOP\n"  # match the other cores’ start latency
    for i, hits in enumerate(HITS):
        yield ((select if i == 0 else "") +
               f"loop: LDI R0, {1<<i}\nOUT UO_OUT, R0\n" + delay(HIGH-2, "mark") +
               "LDI R0, 0\nOUT UO_OUT, R0\n" + delay(CYCLE//hits-HIGH-3, "space") + "JMP loop\n")


def banks():
    return {i: asm.assemble_text(source).words for i, source in enumerate(sources())}


def grade(trace):
    if any(value > 15 or b or e for _, value, b, e in trace.events):
        raise ValueError("unexpected output")
    starts = []
    for i, hits in enumerate(HITS):
        edges = trace.edges(i)
        if not edges:
            raise ValueError(f"missing lane {i}")
        first = edges[0][0]
        starts.append(first)
        expected = [(first+j*(CYCLE//hits)+offset, value)
                    for j in range(3*hits+1) for offset, value in ((0, 1), (HIGH, 0))]
        if edges != expected:
            raise ValueError(f"unexpected pulse times on lane {i}: {edges[:5]}")
    if len(set(starts)) != 1:
        raise ValueError(f"offset starts {starts}")
    return [[t, v] for t, v, _, _ in trace.events]


def process(report, ser=None):
    programs = banks()
    ids = [digest(v) for v in programs.values()]
    payload = stimulus(CASE, 0)
    if ser is not None:
        report["images"] = ids
        report["raw"] = take(ser, programs, payload, 0, CASE.cycles)
    raw = report["raw"]
    if not __debug__ or ids != report["images"] or raw["first"] or raw["last"] != CASE.cycles:
        raise ValueError("pulse programs changed")
    return grade(unpack(raw, programs, payload))


def capture(port, board, bitstream, target):
    if target.exists():
        raise FileExistsError(target)
    report = dict(start=utc(), unit=board, bitstream=sha256(bitstream.read_bytes()).hexdigest())
    with isolated(port) as ser:
        print(process(report, ser)[:10])
    report["finish"] = utc()
    with target.open("x") as f:
        f.write(json.dumps(report, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", required=True)
    p.add_argument("--unit", choices=("A", "B"), required=True)
    p.add_argument("--bitstream", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    capture(args.port, args.unit, args.bitstream, args.out)
