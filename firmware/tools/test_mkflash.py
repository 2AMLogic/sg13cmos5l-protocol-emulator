#!/usr/bin/env python3
"""Self-test for `firmware/tools/mkflash.py` (issue #140): the flash image
the SPI-flash boot loads, and (issue #865, DR 0030) the multi-image emulator
layout. Stdlib only. Exit 0 = all pass."""

from __future__ import annotations

import binascii
import contextlib
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import mkflash  # noqa: E402

REPO = SCRIPT_DIR.parent.parent
FAILURES = []


def check(name, fn):
    try:
        fn()
    except (AssertionError, SystemExit) as err:
        FAILURES.append(name)
        print(f"FAIL {name}: {err}")
    else:
        print(f"ok   {name}")


def expect_exit(fn, needle):
    try:
        fn()
    except SystemExit as err:
        assert needle in str(err), f"{err!r} does not mention {needle!r}"
        return
    raise AssertionError(f"expected a refusal mentioning {needle!r}")


def t_layout():
    words = [0x1234, 0xABCD, 0x0001]
    data = mkflash.build(words)
    assert len(data) == 512
    assert data[:6] == bytes([0x12, 0x34, 0xAB, 0xCD, 0x00, 0x01]), "words are high byte first"
    assert data[6:510] == bytes(504), "default filler is zero words"
    assert int.from_bytes(data[510:], "big") == binascii.crc_hqx(data[:510], 0), "word 255 = CRC of words 0..254"
    assert binascii.crc_hqx(data, 0) == 0, "the whole image runs the CRC to zero (what the boot checks)"
    assert mkflash.check(data) == []


def t_filler():
    data = mkflash.build([0x1111], filler=0xBEEF)
    assert data[2:4] == bytes([0xBE, 0xEF]) and data[508:510] == bytes([0xBE, 0xEF])
    assert mkflash.check(data) == []


def t_committed_images():
    for hex_path in sorted((REPO / "firmware" / "build").glob("*.hex")):
        words = mkflash.read_hex(hex_path)
        if len(words) > mkflash.BODY_WORDS:
            continue
        assert mkflash.check(mkflash.build(words)) == [], hex_path


def t_too_long():
    expect_exit(lambda: mkflash.build([0] * 256), "at most 255")
    mkflash.build([0x0001] * 255)


def t_zero_signature_refused():
    # find a one-word program whose padded image has CRC 0x0000
    for value in range(0x10000):
        body = [value] + [0] * 254
        if mkflash.crc16(body) == 0:
            expect_exit(lambda: mkflash.build([value]), "0x0000")
            break
    else:
        raise AssertionError("no word gives a zero signature")
    data = bytearray(mkflash.build([0x4242]))
    data[510:] = b"\x00\x00"
    assert any("0x0000" in p or "signature" in p for p in mkflash.check(bytes(data)))


def t_check_catches_damage():
    data = bytearray(mkflash.build([0x1234, 0x5678]))
    for index in (0, 100, 509, 511):
        bad = bytearray(data)
        bad[index] ^= 0x10
        assert mkflash.check(bytes(bad)), f"damage at byte {index} not seen"
    assert mkflash.check(bytes(data[:-1])), "a short image passed"
    assert mkflash.check(bytes(data) + b"\x00"), "a long image passed"


def t_cli():
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "p.hex"
        src.write_text("1234\nabcd\n\n", encoding="utf-8")
        out = Path(tmp) / "p.bin"
        with contextlib.redirect_stdout(io.StringIO()):
            assert mkflash.main([str(src), "-o", str(out)]) == 0
            assert mkflash.main(["--check", str(out)]) == 0
        assert out.read_bytes()[:4] == bytes([0x12, 0x34, 0xAB, 0xCD])
        out.write_bytes(out.read_bytes()[:-1] + b"\x00")
        with contextlib.redirect_stderr(io.StringIO()):
            assert mkflash.main(["--check", str(out)]) == 1
        src.write_text("12zz\n", encoding="utf-8")
        expect_exit(lambda: mkflash.read_hex(src), "malformed")


# ---- the emulator layout (DR 0030, issue #865) ---------------------------
HEXES = REPO / "firmware" / "build"
PAGED = {"classifier_decide", "classifier_measure", "classifier_replay", "swd_target"}


def slot_crc(words):
    return mkflash.crc16(list(words) + [0] * (mkflash.WORDS - len(words)))


def write_layout(dir_: Path, slots: list) -> Path:
    path = dir_ / "layout.json"
    path.write_text(json.dumps({"schema": mkflash.LAYOUT_SCHEMA, "slots": slots}), encoding="utf-8")
    return path


def three_slots(dir_: Path) -> list:
    """boot (uart_tx, 71 words), classifier (uart_rx), protocol (can_2a), the
    hex files copied next to the layout."""
    for stem in ("uart_tx", "uart_rx", "can_2a"):
        shutil.copy2(HEXES / f"{stem}.hex", dir_ / f"{stem}.hex")
    return [
        {"name": "boot", "role": "boot", "address": 0, "image": "uart_tx.hex"},
        {"name": "classifier", "role": "classifier", "address": 1024, "image": "uart_rx.hex"},
        {"name": "can", "role": "protocol", "protocol": "can", "address": 2048, "image": "can_2a.hex"},
    ]


def t_image_slot():
    full = [0x0001 + i for i in range(256)]
    data = mkflash.build_image(full)
    assert len(data) == mkflash.SLOT_BYTES, "an image slot is 1024 bytes"
    assert data[:512] == mkflash.words_to_bytes(full), "a 256-word image keeps all 256 words"
    assert int.from_bytes(data[512:514], "big") == binascii.crc_hqx(data[:512], 0), "word 256 = CRC of words 0..255"
    assert data[514:] == bytes([mkflash.ERASED]) * (1024 - 514), "the rest of the slot is erased"
    assert mkflash.check_image(data) == []
    short = mkflash.build_image([0x1234, 0xABCD], filler=0xBEEF)
    assert short[:4] == bytes([0x12, 0x34, 0xAB, 0xCD]) and short[4:512] == bytes([0xBE, 0xEF]) * 254
    assert int.from_bytes(short[512:514], "big") == mkflash.crc16([0x1234, 0xABCD] + [0xBEEF] * 254)
    assert mkflash.check_image(short) == []
    expect_exit(lambda: mkflash.build_image([0] * 257), "at most 256")
    for value in range(0x10000):
        if mkflash.crc16([value] * 256) == 0:
            expect_exit(lambda: mkflash.build_image([value] * 256), "0x0000")
            break
    else:
        raise AssertionError("no word gives a zero CRC")
    bad = bytearray(short)
    bad[10] ^= 0x01
    assert any("CRC" in p for p in mkflash.check_image(bytes(bad))), "damage inside the image is not seen"
    bad = bytearray(short)
    bad[513] ^= 0x01
    assert mkflash.check_image(bytes(bad)), "a damaged CRC word passed"
    assert mkflash.check_image(short[:512]) and mkflash.check_image(short + b"\x00")


def t_committed_images_fit_slots():
    # Programs that use several DR 0037 pages are loaded through the serial pins, not from a flash slot.
    paged = set()
    for hex_path in sorted(HEXES.glob("*.hex")):
        words = mkflash.read_hex(hex_path)
        if len(words) > mkflash.WORDS:
            paged.add(hex_path.stem)
            try:
                mkflash.build_image(words)
            except SystemExit:
                continue
            raise AssertionError(f"{hex_path.name} is {len(words)} words and was not refused")
        assert mkflash.check_image(mkflash.build_image(words)) == [], hex_path
    assert paged == PAGED, f"images longer than a slot: {sorted(paged)}"
    for stem in ("i2s_tx", "swd_probe"):
        words = mkflash.read_hex(HEXES / f"{stem}.hex")
        assert len(words) == 256, f"{stem} was the 256-word case"
        assert mkflash.check_image(mkflash.build_image(words)) == [], stem


def t_layout_offsets_and_crcs():
    with tempfile.TemporaryDirectory() as tmp:
        layout = write_layout(Path(tmp), three_slots(Path(tmp)))
        data, report = mkflash.build_layout(layout)
        assert len(data) == 2048 + 1024, "the flash ends where the last slot does"
        assert data[512:1024] == bytes([mkflash.ERASED]) * 512, "bytes no slot covers are erased"
        boot = mkflash.read_hex(Path(tmp) / "uart_tx.hex")
        assert data[:512] == mkflash.build(boot), "slot 0 is the boot image, built as for the boot"
        assert mkflash.check(data[:512]) == [], "the boot image at address 0 is one the boot accepts"
        assert binascii.crc_hqx(data[:512], 0) == 0
        for slot, stem in ((1, "uart_rx"), (2, "can_2a")):
            words = mkflash.read_hex(Path(tmp) / f"{stem}.hex")
            at = 1024 * slot
            assert data[at:at + 1024] == mkflash.build_image(words), f"slot {slot} is at byte {at}"
            assert int.from_bytes(data[at + 512:at + 514], "big") == slot_crc(words)
        assert mkflash.check_layout(layout, data) == []
        assert [line.split()[0] for line in report] == ["boot", "classifier", "can"]
        can_crc = f"0x{slot_crc(mkflash.read_hex(Path(tmp) / 'can_2a.hex')):04x}"
        assert can_crc in report[2], report[2]


def t_layout_check_catches_damage():
    with tempfile.TemporaryDirectory() as tmp:
        layout = write_layout(Path(tmp), three_slots(Path(tmp)))
        data, _report = mkflash.build_layout(layout)
        for index, name in ((5, "boot"), (511, "boot"), (1024, "classifier"), (1500, "classifier"),
                            (2048, "can"), (2555, "can"), (2561, "can")):
            bad = bytearray(data)
            bad[index] ^= 0x10
            problems = mkflash.check_layout(layout, bytes(bad))
            assert problems and all(f"slot {name}" in p for p in problems), f"damage at byte {index}: {problems}"
        assert mkflash.check_layout(layout, data[:-1]), "a truncated flash passed"
        # the tail of a slot is erased on a flash the layout builds: a stray
        # byte there is not what the layout names either
        tail = bytearray(data)
        tail[3071] ^= 0x10
        problems = mkflash.check_layout(layout, bytes(tail))
        assert problems and all("slot can" in p for p in problems), problems
        bad = bytearray(data)
        bad[509:511] = b"\x00\x00"
        assert mkflash.check_layout(layout, bytes(bad)), "a zeroed CRC word passed"


def t_layout_check_names_swapped_slots():
    """A slot whose CRC is sound is not enough (issue #984): the check
    compares each slot with the image the layout names."""
    with tempfile.TemporaryDirectory() as tmp:
        layout = write_layout(Path(tmp), three_slots(Path(tmp)))
        data, _report = mkflash.build_layout(layout)
        swapped = bytearray(data)
        swapped[1024:2048], swapped[2048:3072] = data[2048:3072], data[1024:2048]
        for p in mkflash.check_layout(layout, bytes(swapped)):
            assert "CRC" not in p, p  # each chunk is sound on its own
        problems = mkflash.check_layout(layout, bytes(swapped))
        assert [p.split(":")[0] for p in problems] == ["slot classifier at 0x000400 (uart_rx.hex)",
                                                       "slot can at 0x000800 (can_2a.hex)"], problems
        assert "holds the image of slot can (0x000800)" in problems[0], problems[0]
        assert "holds the image of slot classifier (0x000400)" in problems[1], problems[1]
        # the boot slot holding another sound boot image
        other_boot = mkflash.build(mkflash.read_hex(Path(tmp) / "uart_rx.hex"))
        assert mkflash.check(other_boot) == []
        wrong_boot = bytearray(data)
        wrong_boot[:512] = other_boot
        problems = mkflash.check_layout(layout, bytes(wrong_boot))
        assert len(problems) == 1 and problems[0].startswith("slot boot at 0x000000 (uart_tx.hex)"), problems
        # a sound image with a different filler is not the layout's either
        padded = bytearray(data)
        padded[2048:3072] = mkflash.build_image(mkflash.read_hex(Path(tmp) / "can_2a.hex"), filler=0xBEEF)
        assert mkflash.check_image(bytes(padded[2048:3072])) == []
        problems = mkflash.check_layout(layout, bytes(padded))
        assert len(problems) == 1 and "slot can" in problems[0], problems
        beefed, _report = mkflash.build_layout(layout, filler=0xBEEF)
        assert beefed != data
        assert mkflash.check_layout(layout, beefed, 0xBEEF) == [], "the filler the flash was built with"
        assert len(mkflash.check_layout(layout, beefed)) == len(mkflash.check_layout(layout, data, 0xBEEF)) == 3
    committed = REPO / "firmware" / "flash_layout.json"
    data, _report = mkflash.build_layout(committed)
    slots = {s["name"]: s for s in mkflash.read_layout(committed)}
    for a, b in (("uart_rx", "can_2a"), ("midi_rx", "uart_rx"), ("swd_probe", "spi_mode0")):
        sa, sb = slots[a], slots[b]
        swapped = bytearray(data)
        swapped[sa["address"]:sa["address"] + sa["size"]], swapped[sb["address"]:sb["address"] + sb["size"]] = \
            data[sb["address"]:sb["address"] + sb["size"]], data[sa["address"]:sa["address"] + sa["size"]]
        problems = mkflash.check_layout(committed, bytes(swapped))
        named = [p.split(":")[0].split(" (")[0] for p in problems]
        first = min((sa, sb), key=lambda s: s["address"])
        assert named == [f"slot {first['name']} at 0x{first['address']:06x}"] + [
            f"slot {s['name']} at 0x{s['address']:06x}" for s in (sa, sb) if s is not first], (a, b, problems)
    assert mkflash.check_layout(committed, data) == []


def t_layout_check_pending_and_erased():
    with tempfile.TemporaryDirectory() as tmp:
        slots = three_slots(Path(tmp))
        slots[0] = {"name": "boot", "role": "boot", "address": 0,
                    "image": "supervisor.hex", "pending": "#866"}
        slots[1] = {"name": "classifier", "role": "classifier", "address": 1024,
                    "image": "classifier.hex", "pending": "#867"}
        layout = write_layout(Path(tmp), slots)
        data, _report = mkflash.build_layout(layout)
        assert mkflash.check_layout(layout, data) == []
        filled = bytearray(data)
        filled[0:512] = bytes([0x12]) * 512
        problems = mkflash.check_layout(layout, bytes(filled))
        assert problems == ["slot boot at 0x000000 (pending #866): not erased, byte 0 (0x000000) is 0x12"], problems
        # a pending slot holding a sound image is still not erased
        filled = bytearray(data)
        image = mkflash.build_image(mkflash.read_hex(Path(tmp) / "uart_rx.hex"))
        filled[1024:2048] = image
        assert mkflash.check_image(image) == []
        problems = mkflash.check_layout(layout, bytes(filled))
        assert len(problems) == 1 and problems[0].startswith("slot classifier at 0x000400 (pending #867): not erased"), problems
        assert "holds the image of slot classifier" not in problems[0]
        filled[1024] = mkflash.ERASED
        problems = mkflash.check_layout(layout, bytes(filled))
        assert "byte 1 (0x000401)" in problems[0], problems
        # what no slot covers, and what follows the last slot, is erased too
        stray = bytearray(data)
        stray[700] = 0x00
        assert mkflash.check_layout(layout, bytes(stray)) == [
            "bytes 0x000200..0x0003ff, which no slot covers: byte 188 (0x0002bc) is 0x00, expected 0xff"]
        assert mkflash.check_layout(layout, data + bytes([mkflash.ERASED]) * (16 * 1024 * 1024 - len(data))) == [], \
            "a whole-chip readback passes"
        assert mkflash.check_layout(layout, data + bytes([mkflash.ERASED]) * 100 + b"\x00") == [
            "bytes after the last slot (from 0x000c00): byte 100 (0x000c64) is 0x00, expected 0xff"]
        problems = mkflash.check_layout(layout, data[:2048])
        assert problems[0] == "2048 bytes; the layout ends at 0x000c00 (3072 bytes)", problems
        assert problems[1:] == ["slot can at 0x000800 (can_2a.hex): 0 bytes, expected 1024"], problems


def t_layout_pending():
    with tempfile.TemporaryDirectory() as tmp:
        slots = three_slots(Path(tmp))
        slots[0] = {"name": "boot", "role": "boot", "address": 0,
                    "image": "supervisor.hex", "pending": "#866"}
        slots[1] = {"name": "classifier", "role": "classifier", "address": 1024,
                    "image": "classifier.hex", "pending": "#867"}
        layout = write_layout(Path(tmp), slots)
        data, report = mkflash.build_layout(layout)
        assert data[:2048] == bytes([mkflash.ERASED]) * 2048, "a pending slot is built erased"
        assert "erased (pending #866)" in report[0] and "pending #867" in report[1]
        assert mkflash.check_layout(layout, data) == []
        (Path(tmp) / "classifier.hex").write_text("0001\n", encoding="utf-8")
        expect_exit(lambda: mkflash.build_layout(layout), "drop the marker")
        slots[1].pop("pending")
        layout = write_layout(Path(tmp), slots)
        data, _report = mkflash.build_layout(layout)
        assert data[1024:1026] == bytes([0x00, 0x01]), "the image that landed is built"
        assert mkflash.check_layout(layout, data) == []
        slots[0].pop("pending")
        layout = write_layout(Path(tmp), slots)
        expect_exit(lambda: mkflash.build_layout(layout), "not on the tree")


def t_layout_refusals():
    with tempfile.TemporaryDirectory() as tmp:
        base = three_slots(Path(tmp))
        path = Path(tmp) / "layout.json"
        for doc in ({}, {"schema": "other", "slots": base}, {"schema": mkflash.LAYOUT_SCHEMA},
                    {"schema": mkflash.LAYOUT_SCHEMA, "slots": {}},
                    {"schema": mkflash.LAYOUT_SCHEMA, "slots": [dict(base[0], image="missing.hex")]}):
            path.write_text(json.dumps(doc), encoding="utf-8")
            expect_exit(lambda: mkflash.read_layout(path), "")
        shutil.copy2(HEXES / "swd_probe.hex", Path(tmp) / "swd_probe.hex")
        bad_layouts = [
            (lambda s: s.pop(0), "first slot is the boot slot"),
            (lambda s: s[0].__setitem__("role", "protocol"), "first slot is the boot slot"),
            (lambda s: s[1].__setitem__("role", "boot"), "boot slot is the first"),
            (lambda s: s[0].__setitem__("address", 1024), "boot image is at address 0"),
            (lambda s: s[2].pop("protocol"), "names its protocol"),
            (lambda s: s[1].__setitem__("address", 512), "multiple of 1024"),
            (lambda s: s[2].__setitem__("address", 1024), "overlaps"),
            (lambda s: s[2].__setitem__("address", -1), "non-negative"),
            (lambda s: s[2].__setitem__("name", "classifier"), "duplicate slot name"),
            (lambda s: s[2].__setitem__("role", "other"), "role must be one of"),
            (lambda s: s[2].__setitem__("pending", ""), "pending must name"),
            (lambda s: s[0].__setitem__("image", "swd_probe.hex"), "at most 255"),
        ]
        for n, (mutate, needle) in enumerate(bad_layouts):
            slots = json.loads(json.dumps(base))
            mutate(slots)
            case = Path(tmp) / f"case{n}"
            case.mkdir()
            for stem in ("uart_tx", "uart_rx", "can_2a", "swd_probe"):
                shutil.copy2(HEXES / f"{stem}.hex", case / f"{stem}.hex")
            expect_exit(lambda: mkflash.build_layout(write_layout(case, slots)), needle)


def t_committed_layout():
    layout = REPO / "firmware" / "flash_layout.json"
    slots = mkflash.read_layout(layout)
    data, report = mkflash.build_layout(layout)
    assert len(report) == len(slots) == 12
    assert report[0].startswith("  boot ") and "CRC 0x" in report[0]
    assert mkflash.check(data[:512]) == [], "slot 0 supervisor image is accepted by SPI boot"
    assert report[1].startswith("  classifier ") and "pending" in report[1]
    assert mkflash.check_layout(layout, data) == []
    protocols = [s["protocol"] for s in slots if s["role"] == "protocol"]
    assert len(protocols) == 10 and all(s["path"].is_file() for s in slots if not s["pending"])


def t_cli_layout():
    with tempfile.TemporaryDirectory() as tmp:
        layout = write_layout(Path(tmp), three_slots(Path(tmp)))
        out = Path(tmp) / "emu.bin"
        with contextlib.redirect_stdout(io.StringIO()) as captured:
            assert mkflash.main(["--layout", str(layout), "-o", str(out)]) == 0
            assert mkflash.main(["--layout", str(layout), "--check", str(out)]) == 0
        assert "ok (every slot holds the image" in captured.getvalue()
        assert out.read_bytes() == mkflash.build_layout(layout)[0]
        default_out = Path(tmp) / "layout.flash.bin"
        with contextlib.redirect_stdout(io.StringIO()):
            assert mkflash.main(["--layout", str(layout)]) == 0
        assert default_out.is_file(), "no -o: the flash is written next to the layout"
        damaged = bytearray(out.read_bytes())
        damaged[2500] ^= 0x01
        out.write_bytes(bytes(damaged))
        with contextlib.redirect_stderr(io.StringIO()) as captured:
            assert mkflash.main(["--layout", str(layout), "--check", str(out)]) == 1
        assert captured.getvalue().startswith(f"{out}: slot can at 0x000800 (can_2a.hex): byte 452"), captured.getvalue()
        swapped = bytearray(mkflash.build_layout(layout)[0])
        swapped[1024:2048], swapped[2048:3072] = swapped[2048:3072], swapped[1024:2048]
        out.write_bytes(bytes(swapped))
        with contextlib.redirect_stderr(io.StringIO()) as captured:
            assert mkflash.main(["--layout", str(layout), "--check", str(out)]) == 1
        assert "slot classifier at 0x000400" in captured.getvalue() and "slot can at 0x000800" in captured.getvalue()
        for argv in ([], ["--layout", str(layout), "extra.hex"], ["--layout", str(layout), "--check"]):
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    mkflash.main(argv)
            except SystemExit as err:
                assert err.code == 2, f"{argv}: a usage error (2) was expected, got {err.code}"
            else:
                raise AssertionError(f"{argv}: accepted")


for name, fn in sorted(globals().items()):
    if name.startswith("t_"):
        check(name[2:], fn)
if FAILURES:
    print(f"{len(FAILURES)} FAILED")
    sys.exit(1)
print("all passed")
