"""Frozen inputs and schedule for the full-roster follow experiment (#902)."""
from __future__ import annotations

import hashlib
import json
import random
import re
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FPGA = ROOT / "fpga/icepi_zero"
BUILD = ROOT / "firmware/build"
sys.path[:0] = [str(FPGA), str(ROOT / "scripts"), str(ROOT / "verification")]

import follow_demo as demo  # noqa: E402

# Order matches Route in hop.cpp. Only the sending fixture sees a route.
ROUTES = "direct cross can serial lowPads swd stereo usb envelope pixel mute".split()
SEEDS = range(902001, 902013)
CONTROLS = ("silence", "noise")
EXCLUDED = {"jtag", "dali", "10base_t"}
LOADED = {2: "uart", 4: "can_2a", 5: "i2c", 6: "spi"}
NAMES = {**LOADED, 3: "ws2812"}
RTL = [
    HERE / "hop_board.v", FPGA / "spi_flash_bram.v", FPGA / "sram_1024x16_ecp5.v",
    *(ROOT / f"rtl/protocol_{x}.v" for x in ("boot_rom", "core", "engine_shim", "extension", "program_memory")),
    ROOT / "src/tt_um_2amlogic_protocol_emulator.v",
]


@dataclass(frozen=True)
class Case:
    sender: Path | None
    route: str
    cycles: int
    mode: str = "one_way"
    repeat: int = 1


def follow(name, cycles):
    sender, mux, _ = demo.SENDERS[name]
    return Case(sender, ROUTES[mux >> 4], cycles, "round_trip")


CASES = {
    "uart": follow("uart", 1_500_000),
    "can_2a": follow("can", 1_500_000),
    "i2c": follow("i2c", 300_000),
    "spi": follow("spi", 300_000),
    "midi": Case(BUILD / "midi_tx.hex", "serial", 200_000),
    "dmx512": Case(BUILD / "dmx512_tx.hex", "serial", 1_200_000),
    "ws2812": Case(BUILD / "ws2812.hex", "pixel", 300_000),
    "i2s": Case(BUILD / "i2s_tx.hex", "stereo", 50_000),
    "modbus_rtu": Case(BUILD / "modbus_client.hex", "cross", 500_000, "round_trip"),
    "ps2": Case(BUILD / "ps2_host.hex", "lowPads", 300_000, "round_trip"),
    "onewire": Case(BUILD / "onewire_master.hex", "lowPads", 1_000_000),
    "swd": Case(BUILD / "swd_probe.hex", "swd", 20_000, repeat=10),
    "nec_ir": Case(BUILD / "nec_ir.hex", "envelope", 3_600_000),
    "usb_ls": Case(BUILD / "usb_ls_tx.hex", "usb", 20_000, repeat=10),
    "noise": Case(demo.SENDERS["noise"][0], "cross", 50_000, "none"),
    "silence": Case(None, "mute", 250_000, "none"),
}
FAMILIES = tuple(name for name in CASES if name not in CONTROLS)


def schedule(seed):
    """Hierholzer tour. Odd and even seeds cover complementary directed edges."""
    rng = random.Random(seed)
    n = len(FAMILIES)
    steps = range(1, n // 2 + 1) if seed % 2 else range(n // 2 + 1, n)
    edges = [[(i + k) % n for k in steps] for i in range(n)]
    for targets in edges:
        rng.shuffle(targets)
    stack, tour = [rng.randrange(n)], []
    while stack:
        targets = edges[stack[-1]]
        if targets:
            stack.append(targets.pop())
        else:
            tour.append(FAMILIES[stack.pop()])
    out = []
    for i, name in enumerate(reversed(tour)):
        if i and i % 7 == 0:
            out.extend(rng.choice([["noise"], ["silence"], ["silence", "noise"]]))
        out.append(name)
    return out


def program(name, value):
    if name in LOADED.values():
        return demo.program("can" if name == "can_2a" else name, value)
    path = CASES[name].sender
    return demo.runner.parse_hex_words(path) if path else []


def trials(seed, names):
    for name, value in zip(names, demo.values(seed, len(names))):
        yield name, CASES[name], program(name, value)


def stream(seed, names, broken=False):
    flash = bytearray(demo.flash_image())
    if broken:
        # Re-sign a real mutant so it loads and replies with the wrong value.
        words = demo.runner.parse_hex_words(demo.FLASH_SLOTS[2])
        if words.count(0x185A) != 1:
            raise ValueError("UART peer XOR constant moved")
        words[words.index(0x185A)] ^= 1
        image = demo.mkflash.build_image(words)
        flash[2048:2048 + len(image)] = image
    lines = [" ".join(map(str, flash))]
    for name, case, words in trials(seed, names):
        fields = [name, ROUTES.index(case.route), case.cycles, case.repeat,
                  int(name in LOADED.values()), len(words), *words]
        lines.append(" ".join(map(str, fields)))
    return ("\n".join(lines) + "\n").encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inputs():
    """Check both inventory and actual image hashes against the cited RTL evidence."""
    roster = ROOT / "firmware/roster.json"
    families = json.loads(roster.read_text())["families"]
    if {row["id"] for row in families} != set(FAMILIES) | EXCLUDED or EXCLUDED.intersection(FAMILIES):
        raise ValueError("review changed roster")
    peers = {BUILD / f"{stem}.hex" for stem in (
        "midi_rx", "dmx512_rx", "ws2812_rx", "i2s_rx", "modbus_rtu", "ps2_device",
        "onewire_device", "swd_target", "nec_ir_rx")}
    usb = ROOT / "verification/cocotb/usb_ls_rx"
    peers.update(p.with_suffix(".hex") for p in usb.glob("usb_ls_rx_e*.asm"))
    images = peers | {c.sender for c in CASES.values() if c.sender} | set(demo.FLASH_SLOTS.values())
    evidence = []
    pinned = set()
    for slug, key in re.findall(r"^[A-Z] ([\w-]+)/(\d{8}-\d{6}-[a-f\d]{7})$", (HERE / "PLAN.md").read_text(), re.M):
        record = ROOT / f"verification/records/{slug}/records/{key}.md"
        evidence.append(record)
        meta = json.loads(record.read_text().split("<!-- record-meta")[1].split("-->")[0])
        pinned.update((item["path"], item["content_hash"]) for item in meta["provenance"]["inputs"])
    for path in images:
        if (path.relative_to(ROOT).as_posix(), "sha256:" + digest(path.read_bytes())) not in pinned:
            raise ValueError(f"no matching evidence for {path.name}")
    paths = [*RTL, *evidence, *images, roster, HERE / "hop.cpp", HERE / "PLAN.md", HERE / "experiment.py",
             HERE / "run.py", HERE / "export.py", FPGA / "follow_demo.py", FPGA / "run_icepi_zero.py",
             ROOT / "firmware/tools/mkflash.py", ROOT / "scripts/export_follow_demo_run_log.py",
             ROOT / "scripts/run_log.py", ROOT / "scripts/check_run_log.py",
             ROOT / "verification/reference_models/can_2a.py", ROOT / "verification/reference_models/waveform.py"]
    return {p.relative_to(ROOT).as_posix(): digest(p.read_bytes()) for p in sorted(paths)}
