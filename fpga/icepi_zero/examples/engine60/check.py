#!/usr/bin/env python3
"""Check a complete ICP2 reply stream offline. No serial or programmer access."""
from argparse import ArgumentParser
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from run_icepi_zero import HostBridgeCodec as Codec  # noqa: E402

CAPTURE = 20_000
CLOCK = 60_000_000


def packets():
    """Requests and reply sizes in order, including the final trace checksum."""
    return [
        (Codec.encode_ping(), 8),
        (Codec.encode_soft_reset(True), 3),
        (Codec.encode_exec(0, CAPTURE, serial_load=False, check_crc=False,
                           hold_reset_after=True), 7),
        (Codec.encode_read_trace(0, 50), 255),
    ]


def verify(replies):
    """Decode 8N1 reply bytes without consulting the ROM or core state."""
    block = []
    offset = 0
    for _, size in packets():
        block.append(replies[offset:offset + size])
        offset += size
    if len(replies) != offset:
        raise ValueError(f"expected {offset} reply bytes, got {len(replies)}")
    ping, hold, run, trace = block
    magic, version, _ = Codec.decode_ping(ping)
    if (magic, version) != ("ICP2", 3) or Codec.decode_soft_reset(hold) != 1:
        raise ValueError("wrong bridge ID or reset reply")
    if Codec.decode_exec(run) != (0x12, 0, 50):
        raise ValueError(f"bad ROM EXEC status or record count {run.hex()}")
    rows = Codec.decode_read_trace(trace)
    if len(rows) != 50 or sum(r.run_cycles for r in rows) != CAPTURE + 1:
        raise ValueError("wrong RLE record count or capture duration")
    if any(r.uo_out or r.uio_out & ~0x40 or r.uio_oe != (0 if i == 0 else 0x40)
           for i, r in enumerate(rows)):
        raise ValueError("unexpected virtual pin or output enable")
    if [(r.run_cycles, r.uio_out) for r in rows[:2]] != [(5, 0), (1, 0)]:
        raise ValueError("wrong initial delay or idle level")
    pixel = 0
    for i in range(24):
        high, low = rows[2 + 2*i:4 + 2*i]
        if high.uio_out != 0x40 or low.uio_out != 0 or high.run_cycles not in (24, 48):
            raise ValueError(f"bad pulse at bit {i}")
        if i < 23 and high.run_cycles + low.run_cycles != 75:
            raise ValueError(f"wrong cell period at bit {i}")
        pixel = 2 * pixel + (high.run_cycles == 48)
    if pixel != 0x353535 or rows[-1].run_cycles < CLOCK * 300 // 1_000_000:
        raise ValueError("wrong GRB value or short reset low")
    return pixel


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", type=Path, default=HERE / "build/replies.hex")
    parser.add_argument("--binary", action="store_true", help="read raw bytes instead of hex")
    args = parser.parse_args()
    data = args.file.read_bytes() if args.binary else bytes.fromhex(args.file.read_text())
    pixel = verify(data)
    print(f"PASS ICP2 ROM EXEC, WS2812 GRB {pixel:06X}, 24 cells at 75 clocks/bit, "
          f"24/48 high, 800 kbit/s at nominal 60 MHz")


if __name__ == "__main__":
    main()
