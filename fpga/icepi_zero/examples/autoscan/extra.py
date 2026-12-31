"""Recheck follow-up trials from the same isolated 50 MHz fixture."""
from hashlib import sha256
import json
from pathlib import Path

from . import marine, observe, remotes, ring_tx, video_tx
from .common import project
from .sources import inventory
from capture_examples import digest, stimulus, take, unpack
from engine import Case
from recognize import isolated


def columns():
    # Classic 12-row ordering, bit zero = row 12, then 11, 0, 1, ..., 9.
    # 2AM LOGIC. Use the other columns for an original 12 × 12 test bitmap.
    codes = ((2,), (12, 1), (11, 4), (), (11, 3), (11, 6), (12, 7), (12, 9), (12, 3))
    order = (12, 11, *range(10))
    text = [sum(1 << order.index(n) for n in digits) for digits in codes]
    bitmap = (0x801, 0xC03, 0xFFF, 0x99C >> 1, 0xBBD >> 1, 0x99C >> 1,
              0x7FE, 0x3FC, 0x2B4, 0x174, 0x0F0, 0x198)
    return [*text, *bitmap]


def card_case():
    data = {}
    for i, v in enumerate(columns()):
        data[10+100*i] = (v & 255, 128 | (v >> 8))
        data[90+100*i] = (0, 0)
    return Case(100*len(columns())+10, None, data)


def read_card(trace):
    if any(b or e for _, _, b, e in trace.events):
        raise ValueError("card reader drove UIO")
    return [trace.at(t+15)[0] + 256*trace.at(t+33)[0] for t in range(10, len(columns())*100, 100)]


def run(report, ser=None):
    if not __debug__:
        raise RuntimeError("enable assertions")
    observations, seen = {}, set()
    def exchange(key, words, jobs):
        seen.add(key)
        if ser is not None:
            report["images"][key] = digest(words)
            report["pages"][key] = [take(ser, words, job, 0, last) for last, job in jobs]
        packets = report["pages"][key]
        if (report["images"][key] != digest(words) or
                [(p["first"], p["last"]) for p in packets] != [(0, v) for v, _ in jobs]):
            raise ValueError(f"invalid {key} recording")
        return packets

    def test(key, words, case):
        payload = stimulus(case, 0)
        packet, = exchange(key, words, [(case.cycles, payload)])
        return unpack(packet, words, payload)

    for module in (video_tx, ring_tx):
        for key, words, cycles, _ in module.programs():
            tx = test(key, words, Case(cycles, None))
            module.check(key, tx)
            observations[key] = project(module.PINS[key], tx.events, {})
    for module in (marine, remotes):
        for key, wave in module.fixtures():
            jobs = [(last, payload) for *_, last, payload in observe.pages(wave)]
            packets = exchange(key, observe.PROGRAM, jobs)
            observations[key] = observe.readback(wave, packets)
            if observations[key] != wave:
                raise ValueError(f"{key} edge mismatch")
    reader = test("cards", inventory()[0]["card"].words(), card_case())
    measured = read_card(reader)
    if measured != columns():
        raise ValueError("lost or misread columns")
    if report["pages"].keys() != seen or report["images"].keys() != seen:
        raise ValueError("unexpected extra trials")
    return observations, measured


def capture(port, board, bitstream, target):
    if target.exists():
        raise FileExistsError(target)
    report = dict(start=observe.utc(), unit=board, images={}, pages={},
                  bitstream=sha256(bitstream.read_bytes()).hexdigest())
    with isolated(port) as ser:
        waves, columns = run(report, ser)
        print("PASS", list(waves), columns, flush=True)
    report["finish"] = observe.utc()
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
