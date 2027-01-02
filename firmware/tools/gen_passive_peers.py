"""Assemble the DR 0036 classifier-load variants outside the signed build set."""

import argparse
from pathlib import Path

import asm
import gen_can_peer

ROOT = Path(__file__).resolve().parents[1]


def images():
    for name in ("uart_peer", "spi_device_mode0"):
        yield name, asm.assemble_file(ROOT / "asm" / "passive" / f"{name}.asm")
    can = asm.assemble_text(gen_can_peer.generate_peer(passive=True), "can_peer.asm")
    if len(can.words) > gen_can_peer.SCRATCH_BASE:
        raise ValueError("CAN peer overlaps its transmit scratch")
    yield "can_peer", can


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for name, program in images():
        path = ROOT / "passive" / f"{name}.hex"
        text = asm.render_hex(program)
        if args.check:
            if path.read_text(encoding="utf-8") != text:
                raise SystemExit(f"{path} differs from the assembled peer")
        else:
            path.write_text(text, encoding="utf-8")
        print(f"{name} {len(program.words)} words")


if __name__ == "__main__":
    main()
