#!/usr/bin/env python3
"""Serially load real Icepi Zero hardware and archive its raw trace pages."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import struct
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(HERE.parent), str(ROOT / "firmware/examples/protocols")]
import run_icepi_zero as hw  # noqa: E402
from engine import Trace  # noqa: E402
from lab import digest, inventory  # noqa: E402
from rtl import compare  # noqa: E402

C = hw.HostBridgeCodec
CLOCK = 50_000_000
STAMPS = {"pulse_width", "interval", "reciprocal"}


def stimulus(case, offset):
    """Encode just the external inputs for replay_top, with the first sample at edge 1."""
    raw = bytearray(struct.pack("<I", offset))
    start, pins = 1, (0, 0)
    for tick, pair in sorted(case.inputs.items()):
        if pair == pins:
            continue
        tick = max(1, tick)
        while start < tick:
            n = min(65535, tick-start)
            raw.extend(struct.pack("<BBH", pins[1], pins[0], n-1))
            start += n
        pins = pair
    raw.extend(struct.pack("<BBH", pins[1], pins[0], 65535))
    if len(raw) > 16384:
        raise ValueError("input sequence exceeds replay RAM")
    return bytes(raw)


def windows(name, case):
    # SD clocks toggle every five cycles. Reserve room for the status pins.
    if name in ("sd_1bit", "sd_1bit.bad_data"):
        return [(max(0, first - 128), min(first + 7999, case.cycles))
                for first in range(0, case.cycles+1, 8000)]
    return [(0, case.cycles)]


def exchange(ser, tx, n):
    ser.write(tx)
    result = ser.read(n)
    if len(result) != n:
        raise RuntimeError(f"short reply to {tx[1]:02x}: {len(result)}/{n}")
    return result


def take(ser, words, payload, first, last, *, features=None):
    multi = isinstance(words, dict)
    largest = max(map(len, words.values())) if multi else len(words)
    if features is None and largest > 256:
        _, _, features = C.decode_ping(exchange(ser, C.encode_ping(), 8))
    hw.check_program_capacity(largest, features or 0)
    expected = hw.compute_multibank_pm_crc(words) if multi else hw.compute_pm_crc(words)
    if payload:
        reply = exchange(ser, C.encode_stage_flash(0, payload), 6)
        if C.decode_stage_flash(reply) != (len(payload), hw.compute_bytes_crc16(payload)):
            raise ValueError("stimulus BRAM load failed")
    if multi:
        stage = []
        for i, bank in sorted(words.items()):
            response = exchange(ser, C.encode_stage_bank(i, bank, clear_others=not stage), 7)
            if C.decode_stage_bank(response) != (i, len(bank), hw.compute_pm_crc(bank)):
                raise ValueError(f"bank {i} BRAM load failed")
            stage.append(response.hex())
    else:
        response = exchange(ser, C.encode_stage_prog(words), 6)
        if C.decode_stage_prog(response) != (len(words), expected):
            raise ValueError("program BRAM load failed")
        stage = response.hex()
    report = exchange(ser, C.encode_exec(expected, last, hold_reset_after=True), 7)
    status, actual, count = C.decode_exec(report)
    if status != 0x13 or actual != expected or not 1 <= count <= 2048:
        raise ValueError(f"invalid EXEC status={status:#04x} CRC={actual:#06x}/{expected:#06x} records={count}")
    pages = []
    for pos in range(0, count, 256):
        size = min(count-pos, 256)
        raw = exchange(ser, C.encode_read_trace(pos, size), 5*size+5)
        if len(C.decode_read_trace(raw)) != size:
            raise ValueError("truncated trace page")
        pages.append(raw.hex())
    return dict(first=first, last=last, stage=stage, run=report.hex(), pages=pages,
                stimulus_reply=reply.hex() if payload else None,
                stimulus_sha256=hashlib.sha256(payload).hexdigest() if payload else None)


def unpack(part, words, payload):
    multi = isinstance(words, dict)
    expected = hw.compute_multibank_pm_crc(words) if multi else hw.compute_pm_crc(words)
    if payload:
        assert part["stimulus_sha256"] == hashlib.sha256(payload).hexdigest()
        assert C.decode_stage_flash(bytes.fromhex(part["stimulus_reply"])) == (
            len(payload), hw.compute_bytes_crc16(payload))
    else:
        assert part["stimulus_reply"] is None and part["stimulus_sha256"] is None
    if multi:
        assert [C.decode_stage_bank(bytes.fromhex(stage)) for stage in part["stage"]] == [
            (i, len(bank), hw.compute_pm_crc(bank)) for i, bank in sorted(words.items())]
    else:
        assert C.decode_stage_prog(bytes.fromhex(part["stage"])) == (len(words), expected)
    status, crc, count = C.decode_exec(bytes.fromhex(part["run"]))
    assert status == 0x13 and crc == expected and 0 < count <= 2048
    rows = [r for page in part["pages"] for r in C.decode_read_trace(bytes.fromhex(page))]
    assert len(rows) == count
    edge, events = 0, []
    for r in rows:
        assert r.run_cycles > 0
        state = r.uo_out, r.uio_out, r.uio_oe
        if not events or state != events[-1][1:]:
            events.append((edge, *state))
        edge += r.run_cycles
    assert edge == part["last"]+1, (edge, part["last"]+1)
    return Trace(events)


def grade(name, result, case, words, fixture, reference):
    """Decode the raw RLE packets first, compare to RTL only after assembling the trace."""
    assert result["image"] == digest(words) == reference["image"]
    assert result["cycles"] == case.cycles == reference["cycles"]
    assert reference["inputs"] == {str(n): list(pair) for n, pair in case.inputs.items()}
    assert fixture == "replay" or (fixture == "stock" and not case.inputs)
    assert [(p["first"], p["last"]) for p in result["windows"]] == windows(name, case)
    merged = Trace([])
    end = -1
    for part in result["windows"]:
        first = part["first"]
        payload = stimulus(case, first) if fixture == "replay" else None
        captured = unpack(part, words, payload)
        if first:
            assert first < end and captured.at(first) == merged.at(first)
            assert [(n, *v) for n, *v in captured.events if first < n <= end] == [
                e for e in merged.events if first < e[0] <= end]
        merged.events.extend(e for e in captured.events if e[0] > end)
        end = part["last"]
    assert end == case.cycles
    events = reference["events"]
    if name in STAMPS:
        # ICP2 spends two extra clocks reading PM_CRC before dropping MODE.
        # Compare the untouched counter bytes against independent RTL loaded
        # that way and check both absolute stamps and the interval.
        import check_measurements
        case = check_measurements.cases(crc_clocks=2)[name]
        events = json.loads((HERE / "icp2_stamps.json").read_text())[name]
    case.check(merged)
    compare(Trace([tuple(e) for e in events]), merged)
    return merged


def records():
    return {n: v for p in (ROOT / "firmware/examples/protocols/records").glob("*.json")
            for n, v in json.loads(p.read_text()).items()}


def capture(port, fixture, bitstream, target, names, unit):
    if not __debug__:
        raise RuntimeError("assertions required")
    examples, cases = inventory()
    refs = records()
    allowed = [k for k, c in cases.items() if fixture == "replay" or not c.inputs]
    selected = names or allowed
    if not selected or set(selected)-set(allowed):
        raise ValueError(f"unavailable cases: {set(selected)-set(allowed)}")
    report = dict(schema=1, unit=unit, board="Icepi Zero", fixture=fixture, is_silicon=False, clock_hz=CLOCK,
                  started=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  bitstream=hashlib.sha256(bitstream.read_bytes()).hexdigest(), cases={})
    if target.exists():
        raise FileExistsError(target)
    with hw.open_serial_port(port, hw.DEFAULT_BAUD, timeout=6) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        info = C.decode_ping(exchange(ser, C.encode_ping(), 8))
        if info[:2] != ("ICP2", 3):
            raise RuntimeError(f"unsupported bridge {info}")
        report["bridge"] = info
        try:
            if C.decode_soft_reset(exchange(ser, C.encode_soft_reset(True), 3)) != 1:
                raise RuntimeError("failed to hold reset")
            if exchange(ser, bytes.fromhex("a50600"), 3) != bytes.fromhex("5a8600"):
                raise RuntimeError("failed to disable lane link")
            if C.decode_set_bench(exchange(ser, C.encode_set_bench(0), 3)) != 0:
                raise RuntimeError("failed to isolate bench")
            if C.decode_set_cfg(exchange(ser, C.encode_set_cfg(), 5)) != (0, 0, 255):
                raise RuntimeError("unexpected input configuration")
            failures = []
            for name in selected:
                case = cases[name]
                words = examples[name.split(".")[0]].words()
                packets = []
                print("CAPTURE", name, flush=True)
                for first, last in windows(name, case):
                    payload = stimulus(case, first) if fixture == "replay" else None
                    packets.append(take(ser, words, payload, first, last, features=info[2]))
                result = dict(image=digest(words), cycles=case.cycles, windows=packets)
                report["cases"][name] = result
                try:
                    trace = grade(name, result, case, words, fixture, refs[name])
                except (AssertionError, ValueError) as exc:
                    failures.append(name)
                    print(f"FAIL {name} {exc}", flush=True)
                    continue
                print(f"PASS {name} {len(words)} words {case.cycles} clocks {len(trace.events)-1} changes", flush=True)
        finally:
            if C.decode_soft_reset(exchange(ser, C.encode_soft_reset(True), 3)) != 1:
                raise RuntimeError("failed to leave board in reset")
    report["finished"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    path = target.with_suffix(".failed.json") if failures else target
    with path.open("x") as f:
        f.write(json.dumps(report, separators=(",", ":")) + "\n")
    if failures:
        raise RuntimeError(f"mismatches in {failures}")


def regrade_run(report):
    if not __debug__:
        raise RuntimeError("assertions required")
    assert report["schema"] == 1 and report["clock_hz"] == CLOCK and report["is_silicon"] is False
    assert report["unit"] in ("A", "B")
    assert datetime.fromisoformat(report["started"]) <= datetime.fromisoformat(report["finished"])
    assert report["board"] == "Icepi Zero" and report["bridge"][:2] == ["ICP2", 3]
    assert len(bytes.fromhex(report["bitstream"])) == 32 and report["cases"]
    examples, cases = inventory()
    refs = records()
    traces = {}
    for name, result in report["cases"].items():
        words = examples[name.split(".")[0]].words()
        traces[name] = grade(name, result, cases[name], words, report["fixture"], refs[name])
    return traces


def archive(runs):
    """Rebuild labels from the actual firmware and check every capture."""
    examples, _ = inventory()
    programs = {}
    units = set()
    for run in runs:
        key = run["unit"], run["fixture"]
        if key in units:
            raise ValueError(f"duplicate capture set {key}")
        units.add(key)
        for name in regrade_run(run):
            key = name.split(".")[0]
            ex = examples[key]
            programs[key] = dict(name=ex.name, rate=ex.rate, role=ex.role, pins=ex.pins)
    if not programs:
        raise ValueError("empty capture set")
    return {"programs": programs, "runs": runs}


def regrade(path):
    data = json.loads(path.read_text())
    if "runs" not in data:
        return regrade_run(data)
    if archive(data["runs"]) != data:
        raise ValueError("stale program details")
    return {name for run in data["runs"] for name in run["cases"]}



def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--regrade", type=Path)
    p.add_argument("--archive", type=Path, nargs="+", help="combine raw reports into a verified site archive")
    p.add_argument("--unit", choices=["A", "B"], default="A", help="public board label")
    p.add_argument("--port")
    p.add_argument("--fixture", choices=["stock", "replay"])
    p.add_argument("--bitstream", type=Path, help="actual loaded image, for provenance")
    p.add_argument("--out", type=Path)
    p.add_argument("names", nargs="*")
    args = p.parse_args(argv)
    if not __debug__:
        p.error("assertions must be enabled")
    if args.archive:
        if not args.out:
            p.error("supply --out for the combined archive")
        data = archive([json.loads(p.read_text()) for p in args.archive])
        args.out.write_text(json.dumps(data, separators=(",", ":")) + "\n")
    elif args.regrade:
        print(f"PASS {len(regrade(args.regrade))} physical captures")
    else:
        if not all((args.port, args.fixture, args.bitstream, args.out)):
            p.error("capture needs --port, --fixture, --bitstream and --out")
        capture(args.port, args.fixture, args.bitstream, args.out, args.names, args.unit)


if __name__ == "__main__":
    main()
