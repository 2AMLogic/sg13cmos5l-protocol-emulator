"""Run a single passive input image on the isolated Icepi Zero replay fixture.

Each source tick is held for three physical clocks. Every page starts with
the same calibration pulse, and repeats the final level of the previous
page. More than eight channels require two passes over a repeatable input.
"""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

from .common import Wave
from .sources import HERE, generated, library
from capture_examples import CLOCK, digest, stimulus, take, unpack
from engine import Case
from recognize import isolated
import asm

PROGRAM = asm.assemble_file(HERE / "sampler.asm").words
STRIDE = 3
ORIGIN = 61
VERSION = 1


def chunks(w):
    """Leave room for long constant levels in the 2048-run RLE trace RAM."""
    start = i = 0
    while True:
        end = min(start + 16_000_000, w.events[min(len(w.events)-1, i+900)][0])
        yield start, end
        if end == w.events[-1][0]:
            break
        start = end
        while i+1 < len(w.events) and w.events[i+1][0] <= start:
            i += 1


def pages(w):
    for start, end in chunks(w):
        for shift in range(0, w.n, 8):
            inputs = {1: (0, 0), 19: (0, 0x5A), 40: (0, 0xA5),
                      ORIGIN: (0, w.at(start) >> shift & 255)}
            for t, v in w.events:
                if start < t <= end:
                    inputs[ORIGIN + STRIDE*(t-start)] = (0, v >> shift & 255)
            last = ORIGIN + STRIDE*(end-start) + 12
            yield start, end, shift, last, stimulus(Case(last, None, inputs), 0)


def samples(pins, span):
    """Recover the timing phase and the successive bytes purely from UO."""
    if any(b or e for _, _, b, e in pins.events):
        raise ValueError("sampler drove the observed wires")
    if len(pins.events) < 3 or [v for _, v, *_ in pins.events[:3]] != [0, 90, 165]:
        raise ValueError("missing calibration")
    phase = pins.events[1][0] - 19
    if not 1 <= phase <= 4 or pins.events[2][0] != 40 + phase:
        raise ValueError("clock calibration failed")
    zero = ORIGIN + phase
    yield 0, pins.at(zero)[0]
    for tick, byte, *_ in pins.events[3:]:
        t, rem = divmod(tick-zero, STRIDE)
        if rem or not 0 <= t <= span:
            raise ValueError("off-grid sample")
        if t:
            yield t, byte


def readback(w, parts):
    """Stitch the independently observed bytes before any classification."""
    changes, last_bytes = {}, {}
    for (start, end, shift, last, payload), part in zip(pages(w), parts, strict=True):
        if part["first"] != 0 or part["last"] != last:
            raise ValueError("wrong page length")
        trace = unpack(part, PROGRAM, payload)
        for dt, v in samples(trace, end-start):
            if dt == 0 and start and last_bytes[shift] != v:
                raise ValueError("seam mismatch")
            last_bytes[shift] = v
            chunk = changes.setdefault(start+dt, {})
            if shift in chunk and chunk[shift] != v:
                raise ValueError("inconsistent page boundary")
            chunk[shift] = v
    levels, out = 0, []
    for tick, updates in sorted(changes.items()):
        for shift, byte in updates.items():
            levels = (levels & ~(255 << shift)) | byte << shift
        if not out or out[-1][1] != levels:
            out.append((tick, levels))
    return Wave(w.n, tuple(out))


def suite(unit, small=False):
    yield from generated()
    if not small:
        from .detect import PINS
        yield from library(PINS, unit)
    yield "quiet", Wave(4, ((0, 15),))
    yield "glitch", Wave(1, ((0, 1), (100, 0), (101, 1)))


def verify(report):
    if not __debug__:
        raise RuntimeError("enable assertions")
    if (report["schema"] != VERSION or report["unit"] not in ("A", "B") or
            report["image"] != digest(PROGRAM) or report["clock"] != CLOCK or
            len(bytes.fromhex(report["bitstream"])) != 32 or
            datetime.fromisoformat(report["start"]) > datetime.fromisoformat(report["finish"])):
        raise ValueError("invalid bench metadata")
    expected = dict(suite(report["unit"]))
    if expected.keys() != report["pages"].keys():
        raise ValueError("incomplete sampler run")
    for name, w in expected.items():
        observed = readback(w, report["pages"][name])
        if observed != w:
            raise ValueError(f"{name}: edge mismatch")
        yield name, observed


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def capture(port, unit, bitstream, target, pilot=False):
    if target.exists():
        raise FileExistsError(target)
    report = dict(schema=VERSION, clock=CLOCK, unit=unit, image=digest(PROGRAM),
                  bitstream=sha256(bitstream.read_bytes()).hexdigest(), start=utc(), pages={})
    with isolated(port) as ser:
        for name, w in suite(unit, pilot):
            packets = [take(ser, PROGRAM, payload, 0, last) for _, _, _, last, payload in pages(w)]
            report["pages"][name] = packets
            observed = readback(w, packets)
            if observed != w:
                raise ValueError(f"{name} mismatch {w.events[:6]} {observed.events[:6]}")
            print(f"PASS {name}: {len(w.events)-1} changes, {len(packets)} pages", flush=True)
    report["finish"] = utc()
    with target.open("x") as f:
        f.write(json.dumps(report, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--unit", choices=("A", "B"), required=True)
    parser.add_argument("--bitstream", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    capture(args.port, args.unit, args.bitstream, args.out)
