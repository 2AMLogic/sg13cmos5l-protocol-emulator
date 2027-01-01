#!/usr/bin/env python3
"""Identify unlabeled wire changes on a real board and recover the shared ring."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from capture_examples import C, CLOCK, HERE, ROOT, digest, exchange, hw, stimulus, take, unpack
import flow_cases
import asm
from engine import Case


@contextmanager
def isolated(port):
    if not __debug__:
        raise RuntimeError("enable assertions")
    with hw.open_serial_port(port, hw.DEFAULT_BAUD, timeout=6) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        if C.decode_ping(exchange(ser, C.encode_ping(), 8))[:2] != ("ICP2", 3):
            raise RuntimeError("wrong bridge")
        try:
            hold = C.decode_soft_reset(exchange(ser, C.encode_soft_reset(True), 3))
            link = exchange(ser, bytes.fromhex("a50600"), 3)
            bench = C.decode_set_bench(exchange(ser, C.encode_set_bench(0), 3))
            config = C.decode_set_cfg(exchange(ser, C.encode_set_cfg(), 5))
            if (hold, link.hex(), bench, config) != (1, "5a8600", 0, (0, 0, 255)):
                raise RuntimeError("unexpected bench configuration")
            yield ser
        finally:
            if C.decode_soft_reset(exchange(ser, C.encode_soft_reset(True), 3)) != 1:
                raise RuntimeError("failed to hold reset")


def banks():
    writer = hw.parse_hex_words(ROOT / "firmware/build/edge_capture.hex")
    classifier = hw.parse_hex_words(flow_cases.IMAGE)
    for name, words in [("edge_capture", writer), ("classify_rules", classifier)]:
        if words != asm.assemble_file(ROOT / f"firmware/asm/{name}.asm").words:
            raise ValueError(f"stale {name} image")
    return {0: asm.assemble_file(HERE / "replay_rules.asm").words, 1: writer, 2: classifier}


def sources():
    streams = {name: case for name, _, case in flow_cases.fixtures()}
    yield from streams.items()
    yield "silence", Case(250000, None, {1: (0, 240)})
    # Continue a recognized WS2812 burst with 324 more fast changes.
    # Check the guard trips before the writer can lap the reader.
    dense = streams["ws2812"].inputs.copy()
    dense.update({6000 + 14*i: (0, 240 if i % 2 == 0 else 224) for i in range(324)})
    yield "limit", Case(12000, None, dense)


def decode(trace, images):
    """Read only the pins and clocked output protocol of replay_rules.asm."""
    if any(io or oe for _, _, io, oe in trace.events):
        raise ValueError("the passive observer drove the bus")
    if trace.events[0] != (0, 0, 0, 0) or len(trace.events) < 2:
        raise ValueError("missing answer")
    tick, answer, _, _ = trace.events[1]
    if trace.events[-1][1] == 0xEE:
        return {"status": "limit", "tick": trace.events[-1][0]}
    if answer == 0xC0:
        assert len(trace.events) == 2
        return {"status": "unknown", "tick": tick}
    name = flow_cases.answers.decode_answer(answer)
    previous = trace.at(tick+4)[0]
    # CYC starts at reset release. Count serial shifts, two CRC reads per
    # bank, MODE sample and drop, and the three clocks between sampling
    # and the captured counter value. All five bursts fit one 16-bit epoch.
    offset = 16 * sum(map(len, images.values())) + 2 * len(images) + 2 + 3
    records = [[0, previous, tick+4]]
    for strobe, value, _, _ in trace.events:
        if value != 0x5A or trace.at(strobe-1)[0] != 0xA5 or trace.at(strobe-2)[0] == 0xA5:
            continue
        lo, hi, pins, changed = (trace.at(strobe+t)[0] for t in (2, 4, 10, 12))
        sample = ((lo | hi << 8) - offset) % 65536
        if not changed or (previous ^ pins) != changed or not records[-1][0] < sample < strobe:
            raise ValueError("bad change mask or unordered timestamps")
        records.append([sample, pins, strobe+12])
        previous = pins
    if not 1 < len(records) <= 384:
        raise ValueError("capture length invalid")
    return dict(status="ok", protocol=name, tick=tick, answer=answer, records=records)


def grade(name, case, raw, images):
    if (raw["first"], raw["last"]) != (0, case.cycles+6000):
        raise ValueError("incomplete record")
    result = decode(unpack(raw, images, stimulus(case, 0)), images)
    if name in ("limit", "silence"):
        assert result["status"] == ("limit" if name == "limit" else "unknown"), result["status"]
        return result
    assert result["status"] == "ok" and result["protocol"] == name, (name, result.get("protocol"))
    # Feed only what came back from the physical ring into the decoder.
    records = result["records"]
    recovered = [(t, levels) for t, levels, _ in records]
    message = flow_cases.decode_recorded(recovered, result["answer"], case.cycles)
    assert message == flow_cases.EXPECTED[name], (name, message)
    # Check identity, order, count, and timestamp error separately from the message.
    expected = [(t, io) for t, (_, io) in case.inputs.items()]
    expected[0] = (0, expected[0][1])
    assert len(expected) == len(recovered), (name, len(expected), len(recovered))
    for (sent, pins), (got, read) in zip(expected, recovered):
        assert pins == read and 0 <= got-sent <= 2, (name, sent, got, pins, read)
    result.update(payload=message, cycles=case.cycles, source=[list(r) for r in expected])
    return result


def verify(report):
    if not __debug__:
        raise RuntimeError("enable assertions")
    images = banks()
    assert report["clock_hz"] == CLOCK and report["is_silicon"] is False
    assert report["board"] == "Icepi Zero" and len(bytes.fromhex(report["bitstream"])) == 32
    assert report["images"] == [digest(words) for words in images.values()]
    assert set(report["cases"]) == {name for name, _ in sources()}
    return {n: grade(n, case, report["cases"][n], images) for n, case in sources()}


def capture(port, unit, bitstream, out):
    images = banks()
    report = dict(board="Icepi Zero", unit=unit, clock_hz=CLOCK, is_silicon=False,
                  bitstream=hashlib.sha256(bitstream.read_bytes()).hexdigest(),
                  images=[digest(words) for words in images.values()],
                  started=datetime.now(timezone.utc).isoformat(timespec="seconds"), cases={})
    with isolated(port) as ser:
        for name, case in sources():
            report["cases"][name] = take(ser, images, stimulus(case, 0), 0, case.cycles+6000)
    with out.open("x") as f:
        f.write(json.dumps(report, separators=(",", ":")) + "\n")
    for k, r in verify(report).items():
        print(k, r["status"], r["tick"], r.get("payload"))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port")
    p.add_argument("--unit", choices=("A", "B"), default="A")
    p.add_argument("--bitstream", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--verify", type=Path)
    args = p.parse_args()
    if args.verify:
        print("PASS", len(verify(json.loads(args.verify.read_text()))), "recognition and replay checks")
    elif args.port and args.bitstream and args.out:
        capture(args.port, args.unit, args.bitstream, args.out)
    else:
        p.error("supply --verify or --port, --bitstream and --out")
