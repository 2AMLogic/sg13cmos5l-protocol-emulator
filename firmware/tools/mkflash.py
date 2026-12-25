#!/usr/bin/env python3
"""mkflash.py -- turn a committed program image into the 512-byte flash image
that the SPI-flash boot (DR 0013 strap `01`, issue #140) loads, or build the
whole multi-image emulator flash (DR 0030, issue #865) from a layout.

    python3 firmware/tools/mkflash.py firmware/build/uart_tx.hex -o uart_tx.flash.bin
    python3 firmware/tools/mkflash.py --check uart_tx.flash.bin
    python3 firmware/tools/mkflash.py --layout firmware/flash_layout.json -o emulator.flash.bin
    python3 firmware/tools/mkflash.py --layout firmware/flash_layout.json --check emulator.flash.bin

The flash image is the program's 16-bit words, high byte first (the order
every image in this repository is laid out in, and the order the boot
program reads them), padded with a filler word up to word 254, then word
255 = the CRC-16/XMODEM (poly 0x1021, init 0x0000, no reflection, no final XOR)
of words 0..254, high byte first of each word. That is the signature format
of the warm start (strap `10`) too. Write the file to the QSPI Pmod's flash
at address 0; see docs/spi-flash-boot.md.

Refused, because the boot program would refuse the image:
  * a program longer than 255 words (word 255 is the signature);
  * a signature of 0x0000 (the SPI boot treats that as a dead MISO line,
    and the warm start refuses it too since issue #168 -- see the boot
    source); change the filler (`--filler 0x1234`) or the
    program and try again. Prints how likely that is: about 1 in 65,536.

The emulator layout (DR 0030) is one boot image and any number of image
slots, at fixed addresses:

  slot 0    0           512 bytes   the boot image: the supervisor, in the
                                     format above (the boot program reads
                                     exactly 512 bytes from address 0)
  slot k    1024 * k    1024 bytes  words 0..255: the image, padded with the
                                     filler to 256 words; word 256 = the
                                     CRC-16/XMODEM of words 0..255; the
                                     rest is 0xFF (erased)

A non-boot image may use all 256 words of an engine's program memory, which
is why its CRC sits after the image instead of in word 255. The CRC is the
one the target engine's `PM_CRC` accumulates over the words the supervisor
commits to it (DR 0027 `SEC_PM_LO`), so the supervisor can check the same
value twice: in full with the CRC unit over the bytes it read, and its low
byte through `RCTL SEC_PM_LO`. As with the boot image, a CRC of 0x0000 is
refused: with no flash answering, the supervisor would read 256 zero words,
and those are their own valid CRC.

The layout file lists the slots (`firmware/flash_layout.json`; schema
`mkflash.layout/1`). A slot whose image is not on the tree yet carries a
`pending` marker naming the issue that will bring it; it is built as erased
(0xFF) and reported. Bytes no slot covers are 0xFF as well.

`--layout --check` compares the flash with what `--layout` builds from the
same file (and the same `--filler`): every slot must hold the image the
layout names, a pending slot must be erased, and so must every byte no slot
covers and everything after the last slot. A slot whose CRC is sound is not
enough: two slots holding each other's image are refused, and so is a filled
pending slot. Every slot that differs is named, the first on the flash
first.

Needs only the Python 3 standard library. The CRC comes from
`binascii.crc_hqx`, not from this repository's own code.
"""

from __future__ import annotations

import argparse
import binascii
import json
import sys
from pathlib import Path

WORDS = 256
BODY_WORDS = WORDS - 1

# The emulator layout (DR 0030): checked against the record's table by
# scripts/check_protocol_pin_roles.py.
SLOT_BYTES = 1024
IMAGE_CRC_WORD = WORDS
ERASED = 0xFF          # a byte no slot covers
ERASED_WORD = 0xFFFF   # a word of a slot no image uses
LAYOUT_SCHEMA = "mkflash.layout/1"
SLOT_ROLES = ("boot", "classifier", "protocol")


def read_hex(path: Path) -> list:
    words = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            value = int(line, 16)
        except ValueError:
            raise SystemExit(f"{path}:{number}: malformed hex word {line!r}")
        if not 0 <= value <= 0xFFFF:
            raise SystemExit(f"{path}:{number}: {line!r} is not a 16-bit word")
        words.append(value)
    if not words:
        raise SystemExit(f"{path}: no words")
    return words


def words_to_bytes(words) -> bytes:
    return b"".join(bytes(((w >> 8) & 0xFF, w & 0xFF)) for w in words)


def crc16(words) -> int:
    return binascii.crc_hqx(words_to_bytes(words), 0x0000)


def _refuse_zero(signature: int, what: str) -> None:
    if signature == 0:
        raise SystemExit(
            f"the {what} of this image is 0x0000, which is refused (a dead MISO line "
            "reads as all zero words, and those are their own valid CRC). "
            "Change --filler or the program."
        )


def build(words, filler=0x0000) -> bytes:
    """The 512-byte boot image of a program of at most 255 words."""
    if len(words) > BODY_WORDS:
        raise SystemExit(
            f"program is {len(words)} words; at most {BODY_WORDS} fit (word 255 is the signature)"
        )
    if not 0 <= filler <= 0xFFFF:
        raise SystemExit("filler must be a 16-bit word")
    body = list(words) + [filler] * (BODY_WORDS - len(words))
    signature = crc16(body)
    if signature == 0:
        raise SystemExit(
            "the signature of this image is 0x0000, which the SPI boot refuses "
            "(it cannot tell it from a dead MISO line). Change --filler or the program."
        )
    return words_to_bytes(body + [signature])


def check(data: bytes) -> list:
    """Problems with a flash image, [] if the SPI boot would accept it."""
    problems = []
    if len(data) != 2 * WORDS:
        problems.append(f"{len(data)} bytes, expected {2 * WORDS}")
        return problems
    words = [(data[i] << 8) | data[i + 1] for i in range(0, len(data), 2)]
    want = crc16(words[:BODY_WORDS])
    if words[BODY_WORDS] != want:
        problems.append(f"signature word is 0x{words[BODY_WORDS]:04x}, the CRC of words 0..254 is 0x{want:04x}")
    if words[BODY_WORDS] == 0:
        problems.append("signature word is 0x0000: the SPI boot refuses it")
    return problems


def build_image(words, filler=0x0000) -> bytes:
    """One 1024-byte image slot of the emulator layout: the program padded
    to 256 words, its CRC in word 256, the rest erased."""
    if len(words) > WORDS:
        raise SystemExit(
            f"program is {len(words)} words; at most {WORDS} fit (an engine's program memory)"
        )
    if not 0 <= filler <= 0xFFFF:
        raise SystemExit("filler must be a 16-bit word")
    body = list(words) + [filler] * (WORDS - len(words))
    signature = crc16(body)
    _refuse_zero(signature, "CRC")
    tail = [ERASED_WORD] * (SLOT_BYTES // 2 - IMAGE_CRC_WORD - 1)
    return words_to_bytes(body + [signature] + tail)


def check_image(data: bytes) -> list:
    """Problems with an image slot of the emulator layout, [] if it is sound."""
    problems = []
    if len(data) != SLOT_BYTES:
        problems.append(f"{len(data)} bytes, expected {SLOT_BYTES}")
        return problems
    words = [(data[i] << 8) | data[i + 1] for i in range(0, len(data), 2)]
    want = crc16(words[:WORDS])
    if words[IMAGE_CRC_WORD] != want:
        problems.append(f"CRC word is 0x{words[IMAGE_CRC_WORD]:04x}, the CRC of words 0..255 is 0x{want:04x}")
    if words[IMAGE_CRC_WORD] == 0:
        problems.append("CRC word is 0x0000: refused (an all-zero read is its own valid CRC)")
    return problems


def slot_bytes(role: str) -> int:
    return 2 * WORDS if role == "boot" else SLOT_BYTES


def slot_crc_word(role: str) -> int:
    """Where a slot keeps the CRC of its image: word 255 in the boot image,
    the word after a full 256-word image elsewhere."""
    return BODY_WORDS if role == "boot" else IMAGE_CRC_WORD


def read_layout(path: Path) -> list:
    """The layout's slots, each a dict with name, role, address and the
    image path resolved against the layout file. Refuses a malformed
    layout, so the supervisor never reads a slot the record does not place."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"{path}: cannot read the layout: {exc}")
    if not isinstance(doc, dict) or doc.get("schema") != LAYOUT_SCHEMA:
        raise SystemExit(f"{path}: schema must be {LAYOUT_SCHEMA!r}")
    slots = doc.get("slots")
    if not isinstance(slots, list) or not slots:
        raise SystemExit(f"{path}: `slots` must be a non-empty list")
    out = []
    end = 0
    for i, ent in enumerate(slots):
        where = f"{path}: slots[{i}]"
        if not isinstance(ent, dict):
            raise SystemExit(f"{where}: must be an object")
        name, role = ent.get("name"), ent.get("role")
        if not isinstance(name, str) or not name:
            raise SystemExit(f"{where}: needs a name")
        if any(s["name"] == name for s in out):
            raise SystemExit(f"{where}: duplicate slot name {name!r}")
        if role not in SLOT_ROLES:
            raise SystemExit(f"{where}: role must be one of {', '.join(SLOT_ROLES)}")
        if role == "boot" and i != 0:
            raise SystemExit(f"{where}: the boot slot is the first slot")
        if role != "boot" and i == 0:
            raise SystemExit(f"{where}: the first slot is the boot slot")
        address = ent.get("address")
        if not isinstance(address, int) or isinstance(address, bool) or address < 0:
            raise SystemExit(f"{where}: address must be a non-negative integer")
        if role == "boot" and address != 0:
            raise SystemExit(f"{where}: the boot image is at address 0; the boot program reads no other")
        size = slot_bytes(role)
        if address % SLOT_BYTES:
            raise SystemExit(f"{where}: address {address} is not a multiple of {SLOT_BYTES}")
        if address < end:
            raise SystemExit(f"{where}: address {address} overlaps the slot before it")
        end = address + size
        if role == "protocol" and not isinstance(ent.get("protocol"), str):
            raise SystemExit(f"{where}: a protocol slot names its protocol (a phase of the pin map)")
        image = ent.get("image")
        if not isinstance(image, str) or not image:
            raise SystemExit(f"{where}: needs the image (a .hex path, relative to the layout file)")
        pending = ent.get("pending")
        if pending is not None and (not isinstance(pending, str) or not pending.strip()):
            raise SystemExit(f"{where}: pending must name the issue that brings the image")
        resolved = (path.parent / image).resolve()
        if pending and resolved.is_file():
            raise SystemExit(f"{where}: marked pending ({pending}) but {image} is on the tree; drop the marker")
        if not pending and not resolved.is_file():
            raise SystemExit(f"{where}: {image} is not on the tree; commit the image or mark the slot pending")
        out.append({**ent, "path": resolved, "pending": pending, "size": size})
    return out


def describe(slot: dict, words: list, signature: int) -> str:
    return (f"  {slot['name']:<14} 0x{slot['address']:06x}  {slot['size']:4d} bytes  "
            f"{len(words):3d} words  CRC 0x{signature:04x}")


def build_layout(layout_path: Path, filler=0x0000):
    """The emulator flash image of a layout, and one line of report per slot."""
    slots = read_layout(layout_path)
    end = max(s["address"] + s["size"] for s in slots)
    data = bytearray([ERASED]) * end
    report = []
    for slot in slots:
        if slot["pending"]:
            report.append(f"  {slot['name']:<14} 0x{slot['address']:06x}  {slot['size']:4d} bytes  "
                          f"erased (pending {slot['pending']})")
            continue
        words = read_hex(slot["path"])
        at = slot["address"]
        crc_at = 2 * slot_crc_word(slot["role"])
        if slot["role"] == "boot":
            image = build(words, filler)
        else:
            image = build_image(words, filler)
        data[at:at + len(image)] = image
        report.append(describe(slot, words, int.from_bytes(image[crc_at:crc_at + 2], "big")))
    return bytes(data), report


def _first_diff(got: bytes, expect: bytes) -> int:
    """Where `got` stops matching `expect`: the index of the first byte that
    differs or is missing, len(expect) if it matches whole."""
    return next((i for i in range(len(expect)) if i >= len(got) or got[i] != expect[i]), len(expect))


def check_layout(layout_path: Path, data: bytes, filler=0x0000) -> list:
    """Problems with an emulator flash image against a layout, [] if the
    flash is what `build_layout` makes of it: every slot holds the image
    the layout names (a pending slot: erased bytes), and so is every byte
    no slot covers. Anything after the last slot must be erased as well.
    Names every slot that differs, the first on the flash first."""
    slots = read_layout(layout_path)
    want, _report = build_layout(layout_path, filler)
    end = len(want)
    data = bytes(data)
    problems = []
    if len(data) < end:
        problems.append(f"{len(data)} bytes; the layout ends at 0x{end:06x} ({end} bytes)")
    regions = []
    cursor = 0
    for slot in slots:
        at = slot["address"]
        if cursor < at:
            regions.append((f"bytes 0x{cursor:06x}..0x{at - 1:06x}, which no slot covers",
                            cursor, want[cursor:at], None))
        regions.append((f"slot {slot['name']} at 0x{at:06x}", at, want[at:at + slot["size"]], slot))
        cursor = at + slot["size"]
    rest = data[end:].lstrip(bytes([ERASED]))
    if rest:
        off = len(data) - end - len(rest)
        problems.append(f"bytes after the last slot (from 0x{end:06x}): byte {off} (0x{end + off:06x}) "
                        f"is 0x{rest[0]:02x}, expected 0x{ERASED:02x}")
    for label, at, expect, slot in regions:
        got = data[at:at + len(expect)]
        off = _first_diff(got, expect)
        if off == len(expect):
            continue
        if slot is None:
            if len(got) < len(expect):
                continue
            problems.append(f"{label}: byte {off} (0x{at + off:06x}) is 0x{got[off]:02x}, expected 0x{expect[off]:02x}")
            continue
        if len(got) < len(expect):
            problems.append(f"{label} ({slot['image']}): {len(got)} bytes, expected {len(expect)}")
            continue
        if slot["pending"]:
            text = f"{label} (pending {slot['pending']}): not erased, byte {off} (0x{at + off:06x}) is 0x{got[off]:02x}"
        else:
            text = (f"{label} ({slot['image']}): byte {off} (0x{at + off:06x}) is 0x{got[off]:02x}, "
                    f"expected 0x{expect[off]:02x}")
        other = next((s for s in slots if s is not slot and s["size"] == len(got)
                      and want[s["address"]:s["address"] + s["size"]] == got), None)
        if other:
            text += f"; it holds the image of slot {other['name']} (0x{other['address']:06x})"
        problems.append(text)
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("input", nargs="?",
                    help="a .hex image (one 16-bit word per line); with --check a flash .bin; "
                         "with --layout, the .bin to --check")
    ap.add_argument("-o", "--output", help="flash image to write (default: <input stem>.flash.bin)")
    ap.add_argument("--filler", type=lambda s: int(s, 0), default=0x0000,
                    help="word that pads the program to the end of its image (default 0x0000, a NOP); "
                         "--layout --check expects the flash to be padded with it")
    ap.add_argument("--check", action="store_true", help="verify a flash image instead of building one")
    ap.add_argument("--layout", type=Path,
                    help=f"build or check the emulator flash of this layout file ({LAYOUT_SCHEMA})")
    args = ap.parse_args(argv)
    if args.layout is None and args.input is None:
        ap.error("an input .hex is needed unless --layout is given")
    if args.layout is not None and not args.check and args.input is not None:
        ap.error("--layout builds from the layout file; drop the input")
    if args.layout is not None:
        if args.check:
            if args.input is None:
                ap.error("--layout --check needs the flash .bin to check")
            problems = check_layout(args.layout, Path(args.input).read_bytes(), args.filler)
            for p in problems:
                print(f"{args.input}: {p}", file=sys.stderr)
            if not problems:
                print(f"{args.input}: ok (every slot holds the image {args.layout} names, "
                      "and the pending slots are erased)")
            return 1 if problems else 0
        data, report = build_layout(args.layout, args.filler)
        out = Path(args.output) if args.output else args.layout.with_suffix(".flash.bin")
        out.write_bytes(data)
        print(f"{args.layout}: {len(data)} bytes -> {out}")
        print("\n".join(report))
        return 0
    src = Path(args.input)
    if args.check:
        problems = check(src.read_bytes())
        for p in problems:
            print(f"{src}: {p}", file=sys.stderr)
        if not problems:
            print(f"{src}: ok (512 bytes, signature matches)")
        return 1 if problems else 0
    words = read_hex(src)
    data = build(words, args.filler)
    out = Path(args.output) if args.output else src.with_suffix(".flash.bin")
    out.write_bytes(data)
    print(f"{src}: {len(words)} words + {BODY_WORDS - len(words)} filler -> {out} (512 bytes, signature "
          f"0x{(data[-2] << 8) | data[-1]:04x})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
