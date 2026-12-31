"""Cocotb RTL bench for `firmware/asm/supervisor.asm` (issue #866, epic #862
phase 1; DR 0027 multi-engine runtime loader on DR 0030's pin map & flash
layout).

Cold power-up contract (ZERO testbench writes into program memory)
------------------------------------------------------------------
Every DUT run starts from cold power-up with `rst_n` low, `MODE` (`ui_in[7]`)
low, boot strap `ui_in[6:5] = 01` (SPI-flash boot), and an external
four-wire SPI NOR flash (`verification/reference_models/spi_flash.py`,
`SpiFlashModel`) wired through `verification/uio_pads.py` (`UioPads`) to the
upper `uio` row (`uio[0]` = CS, `uio[1]` = MOSI, `uio[2]` = MISO,
`uio[3]` = SCK). No `MODE = 1` serial load and no hierarchical testbench
writes into any SRAM ever occur (`serial_loaded == 0` across all four
engines).

How the second engine (Engine 1) gets its program without testbench memory
writes:
1. On `rst_n` release, Engine 0's boot ROM (`boot_rom.asm`, `spi_boot:`)
   reads Slot 0 (`address = 0x000000`, 512 bytes = `supervisor.hex` padded to
   255 words + word 255 CRC-16/XMODEM, built by `mkflash.build`) over SPI
   mode 0, verifies the boot CRC != 0 and signature != 0, releases `uio[3:0]`,
   and hands over via `WCTL RUN` after 58,793 core cycles.
2. `supervisor.asm` on Engine 0 configures its DR 0015 hardware CRC-16/XMODEM
   unit (`poly = 0x1021`, `init = 0x0000`, unreflected, no final XOR) and
   immediately bootstraps DR 0030's Slot 1 (`address = 0x000400`, 1024-byte
   classifier slot: 256 words + word 256 CRC-16/XMODEM, built by
   `mkflash.build_image`) into stopped Engine 1 via `SEC_PM_LO` (`0x1F`) with
   `PIN_UIO_MASK = 0x00` and `PIN_UO_MASK = 0x00`. On a valid non-zero CRC-16,
   Engine 1 starts from `PC = 0` with no driven pins (`uio_oe[7:4] == 0`,
   DR 0030 section 4) while Engine 0 enters its mailbox polling loop
   (`MBOX_STATUS` bit 7 valid -> `MBOX_DATA`).
3. Engine 1 sets its mailbox destination to Engine 0 (`WCTL MBOX_STATUS, 0`)
   and sends mailbox command bytes (`WCTL MBOX_DATA, cmd`) requesting slot
   loads or stops.

Mailbox command byte encoding (`supervisor.asm`):
  * `cmd[7:6]`: target engine select (`00` or `10` -> Engine 2, `01` ->
    Engine 1, `11` -> Engine 3). Plain slot numbers `1..63` therefore load
    into Engine 2 by default; `0x00` stops Engine 2 and releases its pins.
  * `cmd[5:0]`: flash slot index `k` (`0..63`, flash byte address `1024 * k`).
    - `k == 0`: stop target engine (preserving sibling running engines) and
      clear its `PIN_UIO_MASK` / `PIN_UO_MASK` to `0x00`.
    - `k in 1..63`: stop target engine, clear its pin masks, stream 256 words
      + word 256 CRC-16/XMODEM from `1024 * k`, refuse bad or `0x0000` CRCs
      (leaving target stopped and `uio_oe[7:4] == 0`), and on a valid CRC
      assign `PIN_UIO_MASK = 0xF0` (`uio[7:4]`, wires `W0..W3`) for protocol
      engines 2/3 (`0x00` for classifier Engine 1) and set target's run bit.
"""

from __future__ import annotations

import binascii
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import (
    ClockCycles,
    First,
    ReadOnly,
    RisingEdge,
    Timer,
    ValueChange,
)
from cocotb.utils import get_sim_time

try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(__file__)
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))

import asm  # noqa: E402
import mkflash  # noqa: E402
from firmware_artifacts import parse_cycle_sections, parse_hex_image, total_cycles  # noqa: E402
from reference_models import isa  # noqa: E402
from reference_models.spi_flash import SpiFlashModel  # noqa: E402
from uio_pads import UioPads, resolve_pin  # noqa: E402

CLK_PERIOD_NS = 20
STRAP_SPI_UI_IN = 0x01 << 5  # MODE=0 (ui_in[7]=0), strap=01 (ui_in[6:5]=01)
STEP_TRIGGER_BIT = 4         # ui_in[4]: DR 0030 spare input used by Slot-1 sequencer

# DR 0030 pin map on uio[7:0]:
CS0, MOSI, MISO, SCK = 0, 1, 2, 3
W0, W1, W2, W3 = 4, 5, 6, 7
FLASH_DRIVE_MASK = (1 << CS0) | (1 << MOSI) | (1 << SCK)  # 0x0B
BUS_ROW_MASK = 0xF0

SUPERVISOR_ASM = REPO_ROOT / "firmware" / "asm" / "supervisor.asm"
SUPERVISOR_HEX = REPO_ROOT / "firmware" / "build" / "supervisor.hex"
SUPERVISOR_CYCLES = REPO_ROOT / "firmware" / "build" / "supervisor.cycles.txt"
FLASH_LAYOUT_JSON = REPO_ROOT / "firmware" / "flash_layout.json"

# Expected assembler data-dependent-branch warnings on supervisor.asm, listed
# in its header: 5 on mailbox polling, command decoding and SPI address bits,
# 1 on the PM_ADDR counter wrap, 2 on the engine selected in ENG_CTRL, and 2 on
# the CRC verdict that decides whether the loaded image may run. None paces a
# protocol pin.
EXPECTED_SUPERVISOR_WARNINGS = 10


def start_clock(dut) -> None:
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())


def assemble_words(source: str, name: str = "<inline>") -> list[int]:
    return list(asm.assemble_text(source, source_name=name).words)


def build_multi_slot_flash(
    boot_words: list[int],
    slots: dict[int, bytes],
) -> bytes:
    """Assemble a byte-accurate DR 0030 multi-slot flash image:
      * Slot 0 (`0..511`): 512-byte boot image via `mkflash.build(boot_words)`.
      * Slot `k >= 1` (`1024*k .. 1024*k + 1023`): 1024-byte slot payload.
      * Unpopulated regions: `0xFF` (erased NOR flash)."""
    boot_img = mkflash.build(boot_words)
    max_slot = max([0] + list(slots.keys()))
    total_len = max(1024, (max_slot + 1) * mkflash.SLOT_BYTES)
    image = bytearray([mkflash.ERASED]) * total_len
    image[0 : len(boot_img)] = boot_img
    for slot_idx, raw_slot in sorted(slots.items()):
        assert slot_idx >= 1, f"slot {slot_idx} overlaps boot slot 0"
        assert len(raw_slot) == mkflash.SLOT_BYTES, (
            f"slot {slot_idx} is {len(raw_slot)} bytes, expected {mkflash.SLOT_BYTES}"
        )
        at = slot_idx * mkflash.SLOT_BYTES
        image[at : at + mkflash.SLOT_BYTES] = raw_slot
    return bytes(image)


def zero_crc_slot_bytes() -> bytes:
    """1024-byte slot whose 256 words have valid CRC-16/XMODEM == 0x0000 and
    whose word 256 is 0x0000 (the dead-MISO / Finding-F1 hazard DR 0030 §5
    requires both `mkflash.py` and `supervisor.asm` to refuse)."""
    # Non-trivial program that would drive 0xF0 on uio[7:4] if erroneously started.
    prefix = assemble_words(
        """
        LDI   R0, 0xF0
        OUT   UIO_OUT, R0
        WCTL  UIO_DIR, R0
        HALT
        """,
        name="zero_crc_canary.asm",
    )
    body = list(prefix) + [0x0000] * (mkflash.WORDS - len(prefix))
    for filler in range(0x10000):
        body[200] = filler
        raw_512 = mkflash.words_to_bytes(body)
        if binascii.crc_hqx(raw_512, 0x0000) == 0x0000:
            tail = bytes([mkflash.ERASED]) * (mkflash.SLOT_BYTES - 514)
            slot = raw_512 + b"\x00\x00" + tail
            assert binascii.crc_hqx(slot[:514], 0x0000) == 0x0000
            return slot
    raise AssertionError("unreachable: CRC-16/XMODEM is a bijection over one 16-bit word")


def make_slot1_toggle_sequencer(commands: list[int]) -> list[int]:
    """Assemble an Engine-1 Slot-1 program that sends `commands` to Engine 0's
    mailbox one by one:
      * Command 0 is sent immediately on startup (autonomous cold power-up!).
      * Each subsequent command waits for `ui_in[4]` (`STEP_TRIGGER_BIT`) to
        toggle (`0 -> 1`, or `1 -> 0` alternating) so the bench can inspect
        steady-state pins and engine masks before advancing, with ZERO
        testbench memory writes.
      * After the final command, Engine 1 loops forever (never halts) so the
        bench can verify Engine 0 preserves Engine 1's run bit across every
        stop/reload of Engine 2 or Engine 3."""
    assert 1 <= len(commands) <= 12
    lines = [
        "        LDI   R0, 0x00",
        "        WCTL  MBOX_STATUS, R0       ; point Engine 1 mailbox -> Engine 0",
        f"        LDI   R0, 0x{commands[0]:02X}",
        "        WCTL  MBOX_DATA, R0",
    ]
    want_high = True
    for idx, cmd in enumerate(commands[1:], start=1):
        branch_while_waiting = "BZ" if want_high else "BNZ"
        lines.extend(
            [
                f"wait_step_{idx}:",
                "        IN    R1, UI_IN",
                f"        LDI   R2, 0x{1 << STEP_TRIGGER_BIT:02X}",
                "        AND   R1, R2",
                f"        {branch_while_waiting}   wait_step_{idx}",
                f"        LDI   R0, 0x{cmd:02X}",
                "        WCTL  MBOX_DATA, R0",
            ]
        )
        want_high = not want_high
    lines.extend(
        [
            "alive_loop:",
            "        NOP",
            "        JMP   alive_loop",
        ]
    )
    return assemble_words("\n".join(lines) + "\n", name="slot1_sequencer.asm")


def line_level(uio_out: int, uio_oe: int, pin: int, pulls: dict[int, str]) -> int:
    level, _ = resolve_pin(
        str((uio_oe >> pin) & 1),
        str((uio_out >> pin) & 1),
        None,
        pulls.get(pin),
    )
    assert level in "01z", level
    return 1 if level == "1" else 0


class ColdBootRig:
    """Event-driven cold power-up harness driving `SpiFlashModel` through
    `UioPads` on `uio[0..3]` while recording every output transition on
    `uo_out`, `uio_out`, and `uio_oe`."""

    def __init__(self, dut, flash_bytes: bytes, *, bus_pulls: dict[int, str] | None = None):
        self.dut = dut
        pulls = {CS0: "up"}
        if bus_pulls:
            pulls.update(bus_pulls)
        self.pulls = pulls
        self.pads = UioPads(dut, pulls=pulls, name="dr0030-emulator-board")
        self.flash = SpiFlashModel(flash_bytes)
        self.events: list[dict] = []
        self.t_edge0_ns: float = 0.0
        self._task = None
        self._step_level = 0

    def edge_of(self, t_ns: float) -> int:
        return round((t_ns - self.t_edge0_ns) / CLK_PERIOD_NS)

    async def power_up(self) -> None:
        dut = self.dut
        await Timer(1, unit="ns")  # leave ReadOnly if caller ended prior check there
        dut.ena.value = 1
        self._step_level = 0
        dut.ui_in.value = STRAP_SPI_UI_IN  # MODE=0, strap=01, ui_in[4]=0
        dut.rst_n.value = 0
        await ClockCycles(dut.clk, 10)
        self.pads.start()
        await RisingEdge(dut.clk)
        dut.rst_n.value = 1
        await RisingEdge(dut.clk)  # edge 0: mode-sampling edge
        await ReadOnly()
        self.t_edge0_ns = float(get_sim_time("ns"))
        self._record_snapshot(self.t_edge0_ns)
        await Timer(1, unit="ns")
        self._task = cocotb.start_soon(self._monitor_and_drive_flash())

    def _record_snapshot(self, t_ns: float) -> dict:
        dut = self.dut
        uo = int(dut.uo_out.value)
        uio_o = int(dut.uio_out.value)
        uio_oe = int(dut.uio_oe.value)
        snap = {
            "t_ns": t_ns,
            "edge": self.edge_of(t_ns),
            "uo_out": uo,
            "uio_out": uio_o,
            "uio_oe": uio_oe,
            "lines": "".join(self.pads.line(p) for p in range(8)),
        }
        self.events.append(snap)
        return snap

    async def _monitor_and_drive_flash(self) -> None:
        dut = self.dut
        while True:
            await First(
                ValueChange(dut.uio_out),
                ValueChange(dut.uio_oe),
                ValueChange(dut.uo_out),
            )
            await ReadOnly()
            t_ns = float(get_sim_time("ns"))
            snap = self._record_snapshot(t_ns)
            out_v, oe_v = snap["uio_out"], snap["uio_oe"]
            self.flash.step(
                t_ns,
                line_level(out_v, oe_v, CS0, self.pulls),
                line_level(out_v, oe_v, SCK, self.pulls),
                line_level(out_v, oe_v, MOSI, self.pulls),
            )
            pending = self.flash.miso(t_ns + CLK_PERIOD_NS)
            await Timer(1, unit="ns")
            if pending is None:
                self.pads.release(MISO)
            else:
                self.pads.drive(MISO, pending)

    async def trigger_next_step(self) -> None:
        """Toggle `ui_in[4]` (DR 0030 spare input) to release Engine 1's next
        queued mailbox command."""
        await Timer(1, unit="ns")  # leave ReadOnly before driving ui_in
        self._step_level ^= 1
        self.dut.ui_in.value = STRAP_SPI_UI_IN | (self._step_level << STEP_TRIGGER_BIT)
        await RisingEdge(self.dut.clk)

    def assert_zero_serial_loads(self) -> None:
        """White-box check: no testbench `MODE=1` serial load occurred on any
        of the four SRAM banks."""
        dut = self.dut
        for bank_name, pm in (
            ("eng0", dut.u_prog_mem),
            ("eng1", dut.u_eng1_pm),
            ("eng2", dut.u_eng2_pm),
            ("eng3", dut.u_eng3_pm),
        ):
            assert int(pm.serial_loaded.value) == 0, (
                f"{bank_name}: serial_loaded == 1 (bench must use SPI flash boot only)"
            )

    def stop(self) -> None:
        if self._task is not None:
            # cocotb 2.1 reports `cancel()` on a task parked in `First(...)` as
            # "cancelled, but continued running" (same workaround as UioPads.stop).
            self._task.kill()
            self._task = None
        self.pads.stop()
        self.pads.assert_no_contention()
        assert self.flash.violations == [], (
            f"SpiFlashModel violations: {self.flash.violations[:5]}"
        )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@cocotb.test()
async def test_static_budget_and_committed_layout(dut):
    """`supervisor.asm` fits within the 255-word SPI-boot cap (word 255 is the
    boot CRC-16/XMODEM signature), matches `firmware/build/supervisor.hex` and
    `supervisor.cycles.txt`, and builds cleanly as Slot 0 of
    `firmware/flash_layout.json` via `mkflash.py --layout`."""
    start_clock(dut)
    assert SUPERVISOR_ASM.is_file(), f"missing {SUPERVISOR_ASM}"
    assert SUPERVISOR_HEX.is_file(), f"missing {SUPERVISOR_HEX}"
    assert SUPERVISOR_CYCLES.is_file(), f"missing {SUPERVISOR_CYCLES}"

    prog = asm.assemble_file(SUPERVISOR_ASM)
    committed_words = parse_hex_image(SUPERVISOR_HEX)
    assert list(prog.words) == committed_words, "supervisor.hex drifted from supervisor.asm"
    assert len(committed_words) <= mkflash.BODY_WORDS, (
        f"supervisor is {len(committed_words)} words; at most {mkflash.BODY_WORDS} fit in SPI-boot slot 0"
    )
    assert len(prog.warnings) == EXPECTED_SUPERVISOR_WARNINGS, (
        f"expected {EXPECTED_SUPERVISOR_WARNINGS} documented lint warnings, got {len(prog.warnings)}: {prog.warnings}"
    )

    cyc_text = SUPERVISOR_CYCLES.read_text(encoding="utf-8")
    assert total_cycles(cyc_text) == prog.total_cycles
    sections = parse_cycle_sections(cyc_text)
    assert "spi_read_bit" in sections, f"expected .cyclesec spi_read_bit in {sections}"
    assert sections["spi_read_bit"][2] == 11, f"expected 11-cycle SPI read bit loop, got {sections['spi_read_bit']}"

    # Verify committed flash_layout.json now populates Slot 0 from supervisor.hex
    slots = mkflash.read_layout(FLASH_LAYOUT_JSON)
    assert slots[0]["name"] == "boot" and slots[0]["pending"] is None, slots[0]
    flash_bin, report = mkflash.build_layout(FLASH_LAYOUT_JSON)
    assert mkflash.check_layout(FLASH_LAYOUT_JSON, flash_bin) == []
    assert mkflash.check(flash_bin[:512]) == []
    dut._log.info(
        f"supervisor.asm: {len(committed_words)} / {mkflash.BODY_WORDS} words "
        f"({mkflash.BODY_WORDS - len(committed_words)} spare); report[0]={report[0].strip()}"
    )
    await ClockCycles(dut.clk, 2)


@cocotb.test()
async def test_powerup_mailbox_load_starts_engine_and_drives_bus_pins_with_measured_cycles(dut):
    """From cold power-up with only `SpiFlashModel` attached (zero testbench
    memory writes):
      1. Boot ROM loads `supervisor.hex` (Slot 0) into Engine 0.
      2. Supervisor loads Slot 1 into Engine 1 with `PIN_UIO_MASK = 0x00` and
         starts Engine 1; `uio_oe[7:4]` stays 0 throughout boot and listening.
      3. Engine 1 sends image number `2` through the mailbox -> Engine 0 loads
         Slot 2 (`0x000800`) into Engine 2, checks CRC-16, assigns
         `PIN_UIO_MASK = 0xF0` (`W0..W3 = uio[7:4]`), and starts Engine 2 while
         keeping Engine 1 running.
      4. Measures exact load time in core cycles from Engine 1's mailbox write
         edge to Engine 2's first executed instruction (and first bus-pin
         output), cross-checked against `MultiEngineEmulator`.
      5. Engine 1 then sends `0xC3` (`target = Engine 3`, `slot = 3`) ->
         Engine 0 loads Slot 3 (`0x000C00`) into Engine 3, hands `uio[7:4]` to
         Engine 3, and starts Engine 3 while Engines 1 and 2 stay running."""
    start_clock(dut)
    sup_words = parse_hex_image(SUPERVISOR_HEX)

    # Slot 1: autonomous send of Slot 2 (default Engine 2), then on ui_in[4]=1
    # sends 0xC3 (explicit target = Engine 3, Slot 3).
    slot1_words = make_slot1_toggle_sequencer([0x02, 0xC0 | 0x03])

    # Slot 2 (Engine 2 program): verify clean reset state (R0..R3 == 0, Z == 0)
    # then drive 0x50 -> 0xA0 on uio[7:4] push-pull (UIO_DIR = 0xF0).
    slot2_words = assemble_words(
        """
        BZ    bad_state
        OR    R0, R1
        OR    R0, R2
        OR    R0, R3
        BNZ   bad_state
        LDI   R0, 0x50
        OUT   UIO_OUT, R0
        LDI   R1, 0xF0
        WCTL  UIO_DIR, R1
        WAIT  9
        LDI   R0, 0xA0
        OUT   UIO_OUT, R0
hold_ok:
        NOP
        JMP   hold_ok
bad_state:
        HALT
        """,
        name="slot2_bus_beacon_eng2.asm",
    )

    # Slot 3 (Engine 3 program): drive 0x60 on uio[7:4] push-pull (UIO_DIR = 0x60).
    slot3_words = assemble_words(
        """
        LDI   R0, 0x60
        OUT   UIO_OUT, R0
        WCTL  UIO_DIR, R0
hold_e3:
        NOP
        JMP   hold_e3
        """,
        name="slot3_bus_beacon_eng3.asm",
    )

    flash_bytes = build_multi_slot_flash(
        sup_words,
        {
            1: mkflash.build_image(slot1_words),
            2: mkflash.build_image(slot2_words),
            3: mkflash.build_image(slot3_words),
        },
    )

    rig = ColdBootRig(dut, flash_bytes)
    await rig.power_up()

    # Wait for Boot ROM (58,795 edges) + Slot 1 bootstrap (~53,000 edges) up to
    # Engine 1's mailbox write (`mbox_valid[0]` rising from 0 -> 1).
    edge_sup_entry = None
    edge_eng1_first_exec = None
    edge_mbox_send = None
    for _ in range(130_000):
        await RisingEdge(dut.clk)
        await ReadOnly()
        cur_edge = rig.edge_of(float(get_sim_time("ns")))
        if edge_sup_entry is None and int(dut.u_core.fetch_rom.value) == 0:
            edge_sup_entry = cur_edge
        if (
            edge_eng1_first_exec is None
            and int(dut.eng1_active.value) == 1
            and int(dut.u_eng1_core.fetch_valid.value) == 1
        ):
            edge_eng1_first_exec = cur_edge
        if int(dut.mbox_valid.value) & 0x1:
            edge_mbox_send = cur_edge
            break

    assert edge_sup_entry is not None, "Engine 0 never exited boot ROM into supervisor"
    assert edge_eng1_first_exec is not None, "Engine 1 never started from Slot 1"
    assert edge_mbox_send is not None, "Engine 1 never wrote MBOX_DATA to Engine 0"

    # Step cycle-by-cycle from `edge_mbox_send` until Engine 2 executes its
    # first instruction (`eng2_active == 1` and `u_eng2_core.fetch_valid == 1`,
    # `u_eng2_core.pc == 0`) to measure the exact runtime load latency in core
    # cycles on the klt-flow Icarus RTL simulation!
    edge_eng2_first_exec = None
    for _ in range(70_000):
        await RisingEdge(dut.clk)
        await ReadOnly()
        cur_edge = rig.edge_of(float(get_sim_time("ns")))
        # Until Engine 2 starts, uio_oe[7:4] MUST stay 0 on every single edge!
        if edge_eng2_first_exec is None:
            assert (int(dut.uio_oe.value) & BUS_ROW_MASK) == 0, (
                f"edge {cur_edge}: uio_oe={int(dut.uio_oe.value):#04x} drove unknown bus before Engine 2 started"
            )
            if (
                int(dut.eng2_active.value) == 1
                and int(dut.u_eng2_core.fetch_valid.value) == 1
            ):
                assert int(dut.u_eng2_core.pc.value) == 0
                edge_eng2_first_exec = cur_edge
                break

    assert edge_eng2_first_exec is not None, "Engine 2 never started after mailbox load"
    measured_load_cycles = edge_eng2_first_exec - edge_mbox_send

    # Run 40 more cycles for Engine 2 to drive 0x50 then 0xA0 on uio[7:4].
    await ClockCycles(dut.clk, 40)
    await ReadOnly()
    assert int(dut.uio_oe.value) == BUS_ROW_MASK, f"uio_oe={int(dut.uio_oe.value):#04x}"
    assert int(dut.uio_out.value) == 0xA0, f"uio_out={int(dut.uio_out.value):#04x}"
    assert int(dut.eng_run_mask.value) == 0b0111, (
        f"Engine 1 must stay running alongside Engine 2: eng_run_mask={int(dut.eng_run_mask.value):#03x}"
    )
    assert int(dut.uio_mask_0.value) == 0x0F, "Engine 0 must keep flash pins uio[3:0]"
    assert int(dut.uio_mask_1.value) == 0x00, "Classifier Engine 1 must own no uio pins"
    assert int(dut.uio_mask_2.value) == BUS_ROW_MASK, "Engine 2 must own bus row uio[7:4]"

    # Verify every recorded event prior to Engine 2's first execution never
    # drove any bus wire uio[7:4] and kept uo_out == 0.
    for ev in rig.events:
        if ev["edge"] <= edge_eng2_first_exec:
            assert (ev["uio_oe"] & BUS_ROW_MASK) == 0, f"bus driven early: {ev}"
            assert (ev["uio_oe"] & ~FLASH_DRIVE_MASK) == 0, f"non-flash pin driven during boot/load: {ev}"
        assert ev["uo_out"] == 0, f"unexpected uo_out activity: {ev}"

    # Verify bus transition sequence 0x50 -> 0xA0 on Engine 2.
    bus_patterns = [
        ev["uio_out"] & BUS_ROW_MASK
        for ev in rig.events
        if (ev["uio_oe"] & BUS_ROW_MASK) == BUS_ROW_MASK
    ]
    assert 0x50 in bus_patterns and bus_patterns[-1] == 0xA0, f"bus_patterns={bus_patterns}"

    # Cross-check exact load latency against MultiEngineEmulator golden model!
    emu = isa.MultiEngineEmulator({0: sup_words})
    emu_flash = SpiFlashModel(flash_bytes)
    emu_miso = 0
    emu_mbox_edge = None
    emu_eng2_first_exec_edge = None
    for step_idx in range(1, 200_000):
        pre_valid0 = emu.mbox_valid & 0x1
        row = emu.step(STRAP_SPI_UI_IN, (1 << CS0) | (emu_miso << MISO))
        if not pre_valid0 and (row.mbox_valid & 0x1) and emu_mbox_edge is None:
            emu_mbox_edge = step_idx
        if (
            emu_mbox_edge is not None
            and emu_eng2_first_exec_edge is None
            and (row.eng_run_mask & 0x4)
            and emu.engines[2].primed
        ):
            # `primed` turns True on the fetch-priming edge; instruction 0
            # executes on the very next edge!
            emu_eng2_first_exec_edge = step_idx + 1
            break
        t_emu = step_idx * float(CLK_PERIOD_NS)
        emu_flash.step(
            t_emu,
            line_level(row.uio_out, row.uio_oe, CS0, {CS0: "up"}),
            line_level(row.uio_out, row.uio_oe, SCK, {CS0: "up"}),
            line_level(row.uio_out, row.uio_oe, MOSI, {CS0: "up"}),
        )
        m_val = emu_flash.miso(t_emu + CLK_PERIOD_NS)
        emu_miso = 0 if m_val is None else m_val

    assert emu_mbox_edge is not None and emu_eng2_first_exec_edge is not None
    emu_load_cycles = emu_eng2_first_exec_edge - emu_mbox_edge
    # Allow at most the 5-cycle poll_mbox phase offset between RTL and non-ROM ISS entry:
    assert abs(measured_load_cycles - emu_load_cycles) <= 5, (
        f"RTL load cycles {measured_load_cycles} vs MultiEngineEmulator {emu_load_cycles}"
    )

    # Step 2: trigger Engine 1 to send 0xC3 (load Slot 3 into chosen Engine 3!).
    await rig.trigger_next_step()
    await ClockCycles(dut.clk, 65_000)
    await ReadOnly()
    assert int(dut.uio_oe.value) == 0x60, f"Engine 3 uio_oe={int(dut.uio_oe.value):#04x}"
    assert int(dut.uio_out.value) == 0x60, f"Engine 3 uio_out={int(dut.uio_out.value):#04x}"
    assert int(dut.uio_mask_3.value) == BUS_ROW_MASK
    assert int(dut.uio_mask_2.value) == 0x00, "PIN_UIO_MASK steal-and-clear must transfer 0xF0 from Engine 2 to Engine 3"
    assert int(dut.eng_run_mask.value) == 0b1111, (
        f"Engines 0..3 all running: eng_run_mask={int(dut.eng_run_mask.value):#03x}"
    )

    rig.assert_zero_serial_loads()
    rig.stop()

    # Check all 4 SPI flash transactions (Slot 0 boot + Slot 1 + Slot 2 + Slot 3):
    assert len(rig.flash.transactions) == 4, rig.flash.transactions
    expected_tx = [
        (0x03, 0x000000, 512),
        (0x03, 0x000400, 514),
        (0x03, 0x000800, 514),
        (0x03, 0x000C00, 514),
    ]
    actual_tx = [
        (tx["opcode"], tx["address"], tx["bytes_read"])
        for tx in rig.flash.transactions
    ]
    assert actual_tx == expected_tx, f"flash transactions {actual_tx} != {expected_tx}"

    dut._log.info(
        f"MEASURED LOAD TIME (klt-flow Icarus 13.0 RTL cocotb): "
        f"{measured_load_cycles} core cycles "
        f"({measured_load_cycles * CLK_PERIOD_NS / 1e6:.6f} ms at 50 MHz nominal 20 ns clock) "
        f"from Engine 1 MBOX_DATA send (edge {edge_mbox_send}) to Engine 2 first instruction "
        f"(edge {edge_eng2_first_exec}); MultiEngineEmulator={emu_load_cycles} cycles"
    )


@cocotb.test()
async def test_bad_crc_and_zero_crc_refused_and_recovered_by_good_load(dut):
    """Refuses every class of bad flash slot (payload bit flip, CRC high-byte
    flip, CRC low-byte flip, valid-residue `0x0000` CRC word, and blank `0xFFFF`
    erased slot), leaving Engine 2 stopped (`eng_run_mask[2] == 0`) with
    `uio_oe[7:4] == 0` throughout, and then succeeds cleanly when a valid image
    is requested afterward (proving Engine 0's DR 0015 `CRC_STATE` check is
    immune to `eng2_pm_crc` accumulation across rejected loads)."""
    start_clock(dut)
    sup_words = parse_hex_image(SUPERVISOR_HEX)

    good_words = assemble_words(
        """
        LDI   R0, 0x90
        OUT   UIO_OUT, R0
        LDI   R1, 0xF0
        WCTL  UIO_DIR, R1
loop_good:
        NOP
        JMP   loop_good
        """,
        name="good_after_reject.asm",
    )
    good_slot = bytearray(mkflash.build_image(good_words))

    bad_payload = bytearray(good_slot)
    bad_payload[4] ^= 0x01  # flip 1 bit in word 2

    bad_crc_hi = bytearray(good_slot)
    bad_crc_hi[512] ^= 0x80  # flip MSB of CRC high byte ONLY (catches 8-bit SEC_PM_LO check!)

    bad_crc_lo = bytearray(good_slot)
    bad_crc_lo[513] ^= 0x01  # flip LSB of CRC low byte ONLY

    zero_crc = zero_crc_slot_bytes()
    erased_slot = bytes([mkflash.ERASED]) * mkflash.SLOT_BYTES

    # Engine 1 requests slots 2, 3, 4, 5, 6 (all invalid), then slot 7 (valid!).
    slot1_words = make_slot1_toggle_sequencer([2, 3, 4, 5, 6, 7])
    flash_bytes = build_multi_slot_flash(
        sup_words,
        {
            1: mkflash.build_image(slot1_words),
            2: bytes(bad_payload),
            3: bytes(bad_crc_hi),
            4: bytes(bad_crc_lo),
            5: zero_crc,
            6: erased_slot,
            7: bytes(good_slot),
        },
    )

    rig = ColdBootRig(dut, flash_bytes)
    await rig.power_up()

    # Boot ROM + Slot 1 bootstrap + first bad load (Slot 2):
    await ClockCycles(dut.clk, 185_000)
    await ReadOnly()
    assert int(dut.eng_run_mask.value) == 0b0011, "Slot 2 (bad payload) must not start Engine 2"
    assert int(dut.uio_mask_2.value) == 0x00
    assert (int(dut.uio_oe.value) & BUS_ROW_MASK) == 0

    for bad_slot_num, label in (
        (3, "bad CRC high byte"),
        (4, "bad CRC low byte"),
        (5, "0x0000 CRC word"),
        (6, "erased 0xFFFF slot"),
    ):
        await rig.trigger_next_step()
        await ClockCycles(dut.clk, 65_000)
        await ReadOnly()
        assert int(dut.eng_run_mask.value) == 0b0011, (
            f"Slot {bad_slot_num} ({label}) must leave Engine 2 stopped: "
            f"eng_run_mask={int(dut.eng_run_mask.value):#03x}"
        )
        assert int(dut.uio_mask_2.value) == 0x00, f"Slot {bad_slot_num} ({label}) assigned pins!"
        assert int(dut.uio_oe.value) == 0x00, f"Slot {bad_slot_num} ({label}) drove pins!"

    # Confirm zero bus-pin output enable across ALL 5 rejected loads!
    for ev in rig.events:
        assert (ev["uio_oe"] & BUS_ROW_MASK) == 0, f"bus wire driven during rejected loads: {ev}"

    # Now request Slot 7 (valid image after 5 rejected loads!):
    await rig.trigger_next_step()
    await ClockCycles(dut.clk, 65_000)
    await ReadOnly()
    assert int(dut.eng_run_mask.value) == 0b0111, "Good load after rejected loads failed to start Engine 2"
    assert int(dut.uio_mask_2.value) == BUS_ROW_MASK
    assert int(dut.uio_oe.value) == BUS_ROW_MASK
    assert int(dut.uio_out.value) == 0x90

    rig.assert_zero_serial_loads()
    rig.stop()
    assert len(rig.flash.transactions) == 8  # boot + slot 1 + slots 2..7


@cocotb.test()
async def test_load_a_stop_and_reload_b_and_reject_corrupt_reload(dut):
    """Exercises runtime stop & program replacement on a live engine:
      1. Load Program A (push-pull `0xA0` on `uio[7:4]`) -> running & driving.
      2. Send `cmd = 0x00` (image/slot 0 = stop & release, proving `MBOX_STATUS`
         bit-7 valid handling for `0x00`) -> Engine 2 stops and `uio_oe[7:4]`
         returns to `0x00` (bus wires pulled high by bench pull-ups).
      3. Reload Program A -> running & driving `0xA0` again.
      4. Directly send `cmd = 3` (Program B, open-drain `UIO_OD = 0xC0` pulling
         `W2` low (`0x80` -> `uio_oe = 0x40, uio_out = 0x00`)) WITHOUT a prior
         stop command -> Engine 0 stops Engine 2 first, keeps `uio_oe[7:4] == 0`
         throughout the flash stream, and starts Program B from `PC = 0`!
      5. While Program B is running, send `cmd = 4` (corrupted image) ->
         Engine 0 stops Engine 2, releases its pins, rejects the bad CRC, and
         leaves Engine 2 stopped with `uio_oe == 0x00`."""
    start_clock(dut)
    sup_words = parse_hex_image(SUPERVISOR_HEX)

    prog_a = assemble_words(
        """
        LDI   R0, 0xA0
        OUT   UIO_OUT, R0
        LDI   R1, 0xF0
        WCTL  UIO_DIR, R1
loop_a:
        NOP
        JMP   loop_a
        """,
        name="prog_a_pushpull.asm",
    )

    # Open-drain Program B on W2..W3 (uio[6..7]): release first, enable UIO_OD=0xC0,
    # then pull W2 (uio[6]) low (`UIO_OUT = 0x80` -> W2 pulled low, W3 released high -> uio_oe = 0x40, uio_out = 0x00 per DR 0020!).
    prog_b = assemble_words(
        """
        LDI   R0, 0xC0
        OUT   UIO_OUT, R0
        WCTL  UIO_OD, R0
        LDI   R0, 0x80
        OUT   UIO_OUT, R0
loop_b:
        NOP
        JMP   loop_b
        """,
        name="prog_b_opendrain.asm",
    )

    bad_slot4 = bytearray(mkflash.build_image(prog_a))
    bad_slot4[20] ^= 0x40

    # Sequence: load A (2) -> stop (0) -> load A (2) -> hot-swap to B (3) -> bad reload (4)
    slot1_words = make_slot1_toggle_sequencer([2, 0, 2, 3, 4])
    flash_bytes = build_multi_slot_flash(
        sup_words,
        {
            1: mkflash.build_image(slot1_words),
            2: mkflash.build_image(prog_a),
            3: mkflash.build_image(prog_b),
            4: bytes(bad_slot4),
        },
    )

    rig = ColdBootRig(dut, flash_bytes, bus_pulls={W2: "up", W3: "up"})
    await rig.power_up()

    # 1. Program A starts and drives push-pull 0xA0 on uio[7:4]:
    await ClockCycles(dut.clk, 185_000)
    await ReadOnly()
    assert int(dut.eng_run_mask.value) == 0b0111
    assert int(dut.uio_oe.value) == BUS_ROW_MASK
    assert int(dut.uio_out.value) == 0xA0

    # 2. Send cmd = 0x00 (stop & release): no flash transaction is issued,
    #    Engine 2 stops, Engine 1 stays running, and uio_oe drops to 0x00!
    tx_before_stop = len(rig.flash.transactions)
    await rig.trigger_next_step()
    await ClockCycles(dut.clk, 200)
    await ReadOnly()
    assert len(rig.flash.transactions) == tx_before_stop, "cmd=0x00 must not read flash"
    assert int(dut.eng_run_mask.value) == 0b0011, "Engine 2 must stop while Engine 1 keeps running"
    assert int(dut.uio_mask_2.value) == 0x00
    assert int(dut.uio_oe.value) == 0x00
    assert rig.pads.line(W2) == "1" and rig.pads.line(W3) == "1"

    # 3. Reload Program A (Slot 2):
    await rig.trigger_next_step()
    await ClockCycles(dut.clk, 65_000)
    await ReadOnly()
    assert int(dut.eng_run_mask.value) == 0b0111
    assert int(dut.uio_oe.value) == BUS_ROW_MASK and int(dut.uio_out.value) == 0xA0

    # 4. Hot-swap running Program A -> Program B (Slot 3, open-drain):
    events_before_swap = len(rig.events)
    await rig.trigger_next_step()
    await ClockCycles(dut.clk, 65_000)
    await ReadOnly()
    assert int(dut.eng_run_mask.value) == 0b0111
    assert int(dut.uio_oe.value) == 0x40, f"Program B open-drain W2 low: expected uio_oe=0x40, got {int(dut.uio_oe.value):#04x}"
    assert int(dut.uio_out.value) == 0x00, "DR 0020 open-drain pad data must stay 0x00"
    assert rig.pads.line(W2) == "0" and rig.pads.line(W3) == "1"

    # Verify that while Slot 3 was streaming from flash (CS0 low), uio_oe[7:4] was 0x00!
    swap_events = rig.events[events_before_swap:]
    streaming_events = [
        ev for ev in swap_events
        if (ev["uio_oe"] & (1 << CS0)) and not (ev["uio_out"] & (1 << CS0))
    ]
    assert len(streaming_events) > 500
    for ev in streaming_events:
        assert (ev["uio_oe"] & BUS_ROW_MASK) == 0, f"bus remained driven during reload stream: {ev}"

    # 5. Request corrupted Slot 4 while Program B is running -> stops Engine 2
    #    and leaves it stopped with pins undriven!
    await rig.trigger_next_step()
    await ClockCycles(dut.clk, 65_000)
    await ReadOnly()
    assert int(dut.eng_run_mask.value) == 0b0011, "Corrupted reload must leave Engine 2 stopped"
    assert int(dut.uio_mask_2.value) == 0x00
    assert int(dut.uio_oe.value) == 0x00
    assert rig.pads.line(W2) == "1" and rig.pads.line(W3) == "1"

    rig.assert_zero_serial_loads()
    rig.stop()


@cocotb.test()
async def test_negative_controls_catch_supervisor_crc_and_mask_mutants(dut):
    """Negative controls on the real RTL from cold power-up: three single-site
    mutations of `supervisor.asm` (assembled in memory and signed into Slot 0)
    each defeat one guard and MUST be caught by the bench's assertions:
      1. `skip_crc_verdict`: replacing `BNZ poll_mbox` on the 16-bit CRC compare
         with `NOP` allows a 1-bit-corrupted Slot 2 image to start and drive
         `uio[7:4]`.
      2. `skip_zero_crc_guard`: replacing `BZ poll_mbox` on the `0x0000` CRC
         guard with `NOP` allows a `0x0000`-CRC Slot 2 image to start and drive
         `uio[7:4]`.
      3. `low_byte_crc_only`: replacing `XOR R1, R3` (high-byte CRC compare)
         with `XOR R1, R1` allows a high-byte-corrupted CRC image to start and
         drive `uio[7:4]`."""
    start_clock(dut)
    src_text = SUPERVISOR_ASM.read_text(encoding="utf-8")

    slot1_words = make_slot1_toggle_sequencer([2])
    canary_words = assemble_words(
        """
        LDI   R0, 0xF0
        OUT   UIO_OUT, R0
        WCTL  UIO_DIR, R0
        HALT
        """,
        name="mutant_canary.asm",
    )
    valid_canary_slot = bytearray(mkflash.build_image(canary_words))

    corrupt_payload_slot = bytearray(valid_canary_slot)
    corrupt_payload_slot[0] ^= 0x01

    corrupt_hi_crc_slot = bytearray(valid_canary_slot)
    corrupt_hi_crc_slot[512] ^= 0x40  # only CRC high byte corrupted!

    zero_crc_slot = zero_crc_slot_bytes()

    cases = [
        (
            "skip_crc_verdict",
            "        BNZ   poll_mbox             ; CRC mismatch: leave target stopped",
            "        NOP                         ; MUTANT: skip 16-bit CRC verdict",
            bytes(corrupt_payload_slot),
        ),
        (
            "skip_zero_crc_guard",
            "        BZ    poll_mbox             ; refuse 0x0000 CRC word",
            "        NOP                         ; MUTANT: skip zero-CRC refusal",
            zero_crc_slot,
        ),
        (
            "low_byte_crc_only",
            "        XOR   R1, R3                ; high-byte CRC diff",
            "        XOR   R1, R1                ; MUTANT: ignore high byte of CRC-16",
            bytes(corrupt_hi_crc_slot),
        ),
    ]

    for name, target_line, replacement_line, bad_slot2 in cases:
        assert src_text.count(target_line) == 1, (
            f"mutant anchor {target_line!r} not unique in supervisor.asm"
        )
        mutated_src = src_text.replace(target_line, replacement_line, 1)
        mutant_words = assemble_words(mutated_src, name=f"supervisor_{name}.asm")
        assert len(mutant_words) <= mkflash.BODY_WORDS

        flash_bytes = build_multi_slot_flash(
            mutant_words,
            {
                1: mkflash.build_image(slot1_words),
                2: bad_slot2,
            },
        )
        rig = ColdBootRig(dut, flash_bytes)
        await rig.power_up()
        await ClockCycles(dut.clk, 185_000)
        await ReadOnly()
        erroneously_started = (int(dut.eng_run_mask.value) & 0x4) != 0 and (
            int(dut.uio_oe.value) & BUS_ROW_MASK
        ) == BUS_ROW_MASK
        rig.stop()
        assert erroneously_started, (
            f"negative control {name!r} did NOT fail the bad-image refusal check!"
        )
        dut._log.info(f"negative control {name}: bad image started as expected (caught)")
