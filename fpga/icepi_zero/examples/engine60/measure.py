#!/usr/bin/env python3
"""Record the 60 MHz single-engine demo and check the approximate execution rate."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from statistics import median
import sys
import time

if __package__:
    from .check import CLOCK, HERE, Codec, packets, verify
else:
    from check import CLOCK, HERE, Codec, packets, verify
sys.path.insert(0, str(HERE.parent))
from capture_examples import exchange, hw  # noqa: E402

# Both commands must take longer than a round trip to the instrument.
# Otherwise the short execution can be hidden by the serial write ACK.
BASE = 18_000_000
DELTA = 30_000_000


def valid(report):
    if (report["clock_hz"] != CLOCK or report["is_silicon"] is not False
            or report["base_clocks"] != BASE or report["delta_clocks"] != DELTA or len(report["elapsed_ns"]) != 5):
        raise ValueError("inconsistent experiment")
    pixel = verify(bytes.fromhex(report["replies"]))
    differences = [long - short for short, long in report["elapsed_ns"]]
    seconds = median(differences) / 1e9
    # Timing over USB and the host transport is only a coarse cross-check.
    if abs(seconds - DELTA/CLOCK) > 0.04:
        raise ValueError(f"unexpected duration for 30M clocks {seconds}")
    print(f"PASS pixel {pixel:06X}, median extra runtime {seconds:.4f} s")
    return seconds


def measure(port, bitstream, out, unit):
    report = dict(board="Icepi Zero", unit=unit, is_silicon=False, clock_hz=CLOCK, base_clocks=BASE, delta_clocks=DELTA,
                  bitstream=hashlib.sha256(bitstream.read_bytes()).hexdigest(),
                  started=datetime.now(timezone.utc).isoformat(timespec="seconds"), elapsed_ns=[])
    with hw.open_serial_port(port, hw.DEFAULT_BAUD, timeout=5) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        try:
            raw = b"".join(exchange(ser, tx, size) for tx, size in packets())
            verify(raw)
            report["replies"] = raw.hex()
            for _ in range(5):
                pair = []
                for cycles in (BASE, BASE + DELTA):
                    tx = Codec.encode_exec(0, cycles, serial_load=False, check_crc=False, hold_reset_after=True)
                    start = time.monotonic_ns()
                    rsp = exchange(ser, tx, 7)
                    pair.append(time.monotonic_ns()-start)
                    status, crc, count = Codec.decode_exec(rsp)
                    if status != 0x12 or crc or not 50 <= count < 2048:
                        raise ValueError(f"unexpected execution {rsp.hex()}")
                report["elapsed_ns"].append(pair)
        finally:
            if Codec.decode_soft_reset(exchange(ser, Codec.encode_soft_reset(True), 3)) != 1:
                raise RuntimeError("could not hold reset")
    with out.open("x") as dest:
        dest.write(json.dumps(report, indent=2)+"\n")
    valid(report)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--verify", type=Path)
    p.add_argument("--port")
    p.add_argument("--unit", choices=["A","B"], default="B")
    p.add_argument("--bitstream", type=Path)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    if args.verify:
        valid(json.loads(args.verify.read_text()))
    elif args.port and args.out and args.bitstream:
        measure(args.port, args.bitstream, args.out, args.unit)
    else:
        p.error("supply --verify or --port, --out, --bitstream")
