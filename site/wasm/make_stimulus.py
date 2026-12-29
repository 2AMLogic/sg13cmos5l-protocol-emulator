#!/usr/bin/env python3
"""Stimulus and flash images for the browser build's cycle check (issue #899).

Writes, from the committed firmware images only, into a directory:

  flash_watch.hex          board B's flash: `mkflash` on `firmware/flash_layout_watch.json`
  flash_empty.hex          board A's flash: erased, never read (A is loaded over its pins)
  stimulus_<name>.hex      one 32-bit word per cycle for the WebAssembly build and
                           `rtl/board_pair_tb.v`: `{can_shared, rst_n_b, rst_n_a, ui_in_b[7:0], ui_in_a[7:0]}`

With `--images DIR` (what `site/wasm/images/`, the files the page fetches, must
hold): the flash and byte-for-byte copies of board A's sender images.

A stimulus is the sequence the browser runs: both boards come out of reset
together, board A (MODE high) takes its program over the serial load-phase
pins, one bit per cycle, MSB first, exactly as `test_protocol_emulator.load_program`
shifts it in, then MODE drops and both boards run while board B boots from its
flash, identifies what A sends and answers.

    python3 site/wasm/make_stimulus.py --out site/wasm/stimulus [--cycles N]

Deterministic: fixed images, no clock offsets, no randomisation.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
sys.path.insert(0, str(REPO_ROOT / "verification"))

import mkflash  # noqa: E402
from firmware_artifacts import parse_hex_image  # noqa: E402

RESET_CYCLES = 10
STRAP_SPI_UI_IN = 0x01 << 5   # board B: MODE low, boot strap 01 (SPI flash)
MODE_UI_IN = 0x80             # board A while loading: MODE high, serial line low
FLASH_BYTES = 1 << 13         # what `spi_flash_model` holds

#: name -> (board A's image, run length in cycles after A's MODE drop)
STIMULI = {
    "uart": ("firmware/build/uart_sender.hex", 500_000),
    "can": ("firmware/build/can_sender.hex", 500_000),
}


def stimulus(program: str, words: list[int], cycles: int) -> list[int]:
    """Per-cycle input words: reset, the serial load of `words` into board A,
    then `cycles` of run."""
    wiring = (1 << 18) if program == "can" else 0

    def word(rst_n_a: int, rst_n_b: int, ui_in_a: int, ui_in_b: int) -> int:
        return wiring | (rst_n_b << 17) | (rst_n_a << 16) | (ui_in_b << 8) | ui_in_a

    out = [word(0, 0, MODE_UI_IN, STRAP_SPI_UI_IN) for _ in range(RESET_CYCLES)]
    out.append(word(1, 1, MODE_UI_IN, STRAP_SPI_UI_IN))       # the mode-sampling edge
    for w in words:
        for bit in range(15, -1, -1):
            out.append(word(1, 1, MODE_UI_IN | ((w >> bit) & 1), STRAP_SPI_UI_IN))
    out.append(word(1, 1, 0x00, STRAP_SPI_UI_IN))             # MODE drops: run-phase edge 0
    out.extend(word(1, 1, 0x00, STRAP_SPI_UI_IN) for _ in range(cycles - 1))
    return out


def bytes_hex(data: bytes) -> str:
    return "".join(f"{b:02x}\n" for b in data)


def words_hex(words: list[int]) -> str:
    return "".join(f"{w:08x}\n" for w in words)


def build(out_dir: Path, cycles_override: int | None) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    flash_b, _report = mkflash.build_layout(REPO_ROOT / "firmware" / "flash_layout_watch.json")
    assert mkflash.check_layout(REPO_ROOT / "firmware" / "flash_layout_watch.json", flash_b) == []
    assert len(flash_b) <= FLASH_BYTES
    (out_dir / "flash_watch.hex").write_text(bytes_hex(flash_b), encoding="utf-8")
    written.append(out_dir / "flash_watch.hex")
    (out_dir / "flash_empty.hex").write_text(bytes_hex(bytes([0xFF] * FLASH_BYTES)), encoding="utf-8")
    written.append(out_dir / "flash_empty.hex")
    for name, (image, cycles) in STIMULI.items():
        words = parse_hex_image(REPO_ROOT / image)
        path = out_dir / f"stimulus_{name}.hex"
        path.write_text(words_hex(stimulus(name, words, cycles_override or cycles)), encoding="utf-8")
        written.append(path)
    return written


def images(out_dir: Path) -> list[Path]:
    """What the page fetches (`site/wasm/images/`): board B's flash and board
    A's sender images, the latter copied byte for byte."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    flash_b, _report = mkflash.build_layout(REPO_ROOT / "firmware" / "flash_layout_watch.json")
    path = out_dir / "flash_watch.hex"
    path.write_text(bytes_hex(flash_b), encoding="utf-8")
    written.append(path)
    for name, (image, _cycles) in STIMULI.items():
        target = out_dir / f"{name}_sender.hex"
        target.write_bytes((REPO_ROOT / image).read_bytes())
        written.append(target)
    return written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "stimulus")
    ap.add_argument("--cycles", type=int, default=None,
                    help="run length after board A's load, for every stimulus (default: each one's own)")
    ap.add_argument("--images", type=Path, default=None,
                    help="write the page's files (the flash and board A's sender images) here instead")
    args = ap.parse_args(argv)
    for path in images(args.images) if args.images else build(args.out, args.cycles):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
