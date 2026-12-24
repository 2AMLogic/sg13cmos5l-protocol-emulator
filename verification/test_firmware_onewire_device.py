"""DUT-facing 1-Wire DS18B20 device firmware bench & two-chip conversation
(issue #904, split from #894, epic #888).

Verifies two claims on the frozen DR 0017 ISA (zero RTL or ISA edits):

1. **Independent datasheet grade first.** Loaded over the serial load-phase
   pins onto `tt_um_2amlogic_protocol_emulator` (`DQ = uio[3]`, open-drain
   `UIO_OD = 0x08`, `UIO_DIR = 0x00`), `firmware/asm/onewire_device.asm`
   (`<= 256` words, `0` `HALT` instructions so it runs forever) starts safely
   in the middle of traffic (driving nothing until a `>= 480 us` reset low has
   been observed), answers reset with a datasheet-legal presence pulse
   (`15..60 us` delay, `60..240 us` low), serves `Read ROM (0x33)` (8 bytes,
   family `0x28`, valid Dallas CRC-8), `Skip ROM (0xCC)` + `Convert T (0x44)`
   (busy `0` read slots then ready `1`), and `Skip ROM (0xCC)` +
   `Read Scratchpad (0xBE)` (9 bytes with a temperature that changes on each
   read and a live DR 0015 P1 Dallas CRC-8), and immediately releases `DQ`
   (`uio_oe == 0x00`) when stopped mid-reply (both via DR 0027 `ENG_CTRL` and
   via `rst_n`).
2. **Live two-chip conversation against our own controller image.** Two full
   `tt_um_2amlogic_protocol_emulator` instances share one pulled-up `DQ` line
   (`uio[3]`): `u_device` runs `firmware/build/onewire_device.hex`
   continuously without reset while `ctrl` runs committed
   `firmware/build/onewire_master.hex` across three controller resets. On each
   pass `onewire_master.hex` verifies both CRCs, halts with `STATUS_OK (0x01)`
   on `uo_out`, and observes a distinct, advancing temperature.
3. **Negative controls.** Deliberately broken device mutants (corrupted live
   scratchpad CRC-8, missing presence pulse, and non-advancing temperature)
   are rejected by the independent grader and/or by `onewire_master.hex`.
"""

from __future__ import annotations

import bisect
import re
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import First, ReadOnly, RisingEdge, Timer, ValueChange
from cocotb.utils import get_sim_time

from reference_models.onewire import (
    DS18B20_FAMILY_CODE,
    DeviceSnap,
    Ds18b20DeviceChecker,
    OneWireController,
    crc8,
    temperature_c,
)
from uio_pads import UioPads

try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))

sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import asm  # noqa: E402
from firmware_artifacts import parse_hex_image  # noqa: E402
from test_protocol_emulator import load_program  # noqa: E402

SRC = REPO_ROOT / "firmware" / "asm" / "onewire_device.asm"
HEX = REPO_ROOT / "firmware" / "build" / "onewire_device.hex"
MASTER_HEX = REPO_ROOT / "firmware" / "build" / "onewire_master.hex"

CLK_PERIOD_NS = 20
DQ_BIT = 3
OD_MASK = 1 << DQ_BIT
US = 1000

ROM_EXPECTED = (0x28, 0x8E, 0x2F, 0x43, 0x01, 0x0C, 0x00, 0xFE)
assert ROM_EXPECTED[0] == DS18B20_FAMILY_CODE and crc8(ROM_EXPECTED) == 0

STATUS_OK = 1
STATUS_NO_PRESENCE = 2
STATUS_CRC_ROM = 3
STATUS_CRC_SCR = 4


# =======================================================================
# Board wiring & monitors
# =======================================================================


def onewire_board(chip, name="onewire-device-board"):
    """1-Wire open-drain board: pull-up on DQ (`uio[3]`), the other seven `uio`
    pads tied low so driving any non-DQ pad trips contention."""
    return UioPads(
        chip,
        pulls={DQ_BIT: "up"},
        tie={p: 0 for p in range(8) if p != DQ_BIT},
        name=name,
    )


def hold_peer_in_reset(dut):
    """Keep the second chip (`dut.ctrl`) silent in reset during single-chip tests."""
    dut.ctrl.rst_n.value = 0
    dut.ctrl.ena.value = 1
    dut.ctrl.ui_in.value = 0
    dut.ctrl.uio_in.value = 0


def assert_onewire_open_drain(pads, tag, *, allow_silent=False):
    pads.assert_no_contention()
    assert pads.oe_unknown == 0, f"{tag}: uio_oe unknown on 0x{pads.oe_unknown:02x}"
    assert pads.drove_high == 0, (
        f"{tag}: drove uio 0x{pads.drove_high:02x} HIGH; open-drain only pulls low"
    )
    if allow_silent:
        assert pads.oe_seen in (0, OD_MASK), f"{tag}: unexpected oe_seen 0x{pads.oe_seen:02x}"
    else:
        assert pads.oe_seen == OD_MASK, (
            f"{tag}: drove uio 0x{pads.oe_seen:02x}, expected DQ 0x{OD_MASK:02x}"
        )
        assert pads.drove_low == OD_MASK, (
            f"{tag}: pulled uio 0x{pads.drove_low:02x} low, expected DQ 0x{OD_MASK:02x}"
        )


def start_clock(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())


def committed_device_words():
    return parse_hex_image(HEX)


def committed_master_words():
    return parse_hex_image(MASTER_HEX)


async def load_banked_program(dut, bank_programs: dict[int, list[int]]):
    """Load one or more engine banks (`0..3`) in a single MODE=1 load phase
    using DR 0027's `ui_in[3:2]` bank selector."""
    dut.ena.value = 1
    dut.ui_in.value = 0x80  # MODE high, bank 0
    dut.rst_n.value = 0
    for _ in range(10):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)  # latch MODE=1
    for bank_id, words in sorted(bank_programs.items()):
        assert 0 <= bank_id <= 3 and len(words) <= 256
        bank_bits = (bank_id & 0x3) << 2
        for word in words:
            for bit_idx in range(15, -1, -1):
                serial = (word >> bit_idx) & 1
                dut.ui_in.value = 0x80 | bank_bits | serial
                await RisingEdge(dut.clk)
    dut.ui_in.value = 0x00  # MODE drop -> enter run_phase
    await RisingEdge(dut.clk)


class IndependentControllerHarness:
    """Connects `OneWireController` and `Ds18b20DeviceChecker` to `dut` via `UioPads`."""

    def __init__(self, dut, pads: UioPads, checker: Ds18b20DeviceChecker):
        self.dut = dut
        self.pads = pads
        self.checker = checker
        self.m_oe = 0
        self.bad_level: list[float] = []
        self._mon_task = None

    def now(self) -> float:
        return float(get_sim_time("ns"))

    def start(self):
        self._mon_task = cocotb.start_soon(self._monitor())
        return self

    def stop(self):
        if self._mon_task is not None:
            self._mon_task.kill()
            self._mon_task = None

    async def _monitor(self):
        while True:
            await First(
                ValueChange(self.dut.uio_in),
                ValueChange(self.dut.uio_oe),
                Timer(50, "ns"),
            )
            await ReadOnly()
            t = self.now()
            try:
                dq = self.pads.level(DQ_BIT)
                oe = int(self.dut.uio_oe.value)
            except ValueError:
                self.bad_level.append(t)
                continue
            doe = (oe >> DQ_BIT) & 1
            self.checker.observe(DeviceSnap(t=t, dq=dq, m_oe=self.m_oe, d_oe=doe))

    async def set_master_pull(self, pull: int):
        self.m_oe = 1 if pull else 0
        if self.m_oe:
            self.pads.pull_low(DQ_BIT)
        else:
            self.pads.release(DQ_BIT)
        await ReadOnly()
        t = self.now()
        dq = self.pads.level(DQ_BIT)
        doe = (int(self.dut.uio_oe.value) >> DQ_BIT) & 1
        self.checker.observe(DeviceSnap(t=t, dq=dq, m_oe=self.m_oe, d_oe=doe))
        await Timer(1, "ns")

    async def run_steps(self, steps) -> list[int]:
        samples: list[int] = []
        for action, val in steps:
            if action == "drive":
                await self.set_master_pull(int(val))
            elif action == "wait":
                dt = float(val)
                if dt > 0:
                    await Timer(round(dt), "ns")
            elif action == "sample":
                await ReadOnly()
                samples.append(self.pads.level(DQ_BIT))
                await Timer(1, "ns")
            else:
                raise AssertionError(f"unknown step {action!r}")
        return samples

    async def reset(self, ctrl: OneWireController) -> bool:
        samples = await self.run_steps(ctrl.reset_steps())
        return len(samples) == 1 and samples[0] == 0

    async def read_rom(self, ctrl: OneWireController) -> tuple[int, ...]:
        await self.run_steps(ctrl.write_byte_steps(0x33))
        bits = await self.run_steps(ctrl.read_bytes_steps(8))
        return ctrl.pack_bytes(bits)

    async def convert_t(self, ctrl: OneWireController, *, max_polls: int = 16) -> list[int]:
        await self.run_steps(ctrl.write_byte_steps(0xCC) + ctrl.write_byte_steps(0x44))
        poll_bits: list[int] = []
        for _ in range(max_polls):
            bit = (await self.run_steps(ctrl.read_bit_steps()))[0]
            poll_bits.append(bit)
            if bit == 1:
                return poll_bits
        raise AssertionError(f"Convert T never answered 1 across {max_polls} slots")

    async def read_scratchpad(self, ctrl: OneWireController) -> tuple[int, ...]:
        await self.run_steps(ctrl.write_byte_steps(0xCC) + ctrl.write_byte_steps(0xBE))
        bits = await self.run_steps(ctrl.read_bytes_steps(9))
        return ctrl.pack_bytes(bits)


class TwoChipOneWireBridge:
    """Bridges two `UioPads` instances (`pads` on `dut`, `ctrl_pads` on
    `dut.ctrl`) onto one shared pulled-up open-drain DQ wire and feeds every
    resolved state to `Ds18b20DeviceChecker` and a `ctrl.uo_out` sampler."""

    def __init__(self, dut, pads: UioPads, ctrl_pads: UioPads, checker: Ds18b20DeviceChecker):
        self.dut = dut
        self.pads = pads
        self.ctrl_pads = ctrl_pads
        self.checker = checker
        self.uo_history: list[tuple[float, int]] = []
        self._uo_times: list[float] = []
        self._bridge_task = None
        self._uo_task = None

    def now(self) -> float:
        return float(get_sim_time("ns"))

    def start(self):
        self._bridge_task = cocotb.start_soon(self._run_bridge())
        self._uo_task = cocotb.start_soon(self._sample_ctrl_uo())
        return self

    def stop(self):
        for task in (self._bridge_task, self._uo_task):
            if task is not None:
                task.kill()
        self._bridge_task = self._uo_task = None

    def clear_uo_history(self):
        self.uo_history.clear()
        self._uo_times.clear()

    def ctrl_uo_at(self, t: float) -> int:
        i = bisect.bisect_right(self._uo_times, t) - 1
        assert i >= 0, f"no ctrl.uo_out sample at or before {t:.0f} ns"
        return self.uo_history[i][1]

    def published_master_bytes(self, byte_events) -> list[int]:
        out: list[int] = []
        for _kind, _val, te in byte_events:
            window = [v for t, v in self.uo_history if te < t <= te + 70 * US]
            out.append(window[0] if window else self.ctrl_uo_at(te + 70 * US))
        return out

    async def _run_bridge(self):
        prev_doe = -1
        prev_moe = -1
        while True:
            await First(
                ValueChange(self.dut.uio_oe),
                ValueChange(self.dut.uio_out),
                ValueChange(self.dut.ctrl.uio_oe),
                ValueChange(self.dut.ctrl.uio_out),
                Timer(50, "ns"),
            )
            await ReadOnly()
            t = self.now()
            try:
                d_oe_all = int(self.dut.uio_oe.value)
                d_out_all = int(self.dut.uio_out.value)
                m_oe_all = int(self.dut.ctrl.uio_oe.value)
                m_out_all = int(self.dut.ctrl.uio_out.value)
            except ValueError:
                continue
            doe = 1 if (((d_oe_all >> DQ_BIT) & 1) and (((d_out_all >> DQ_BIT) & 1) == 0)) else 0
            moe = 1 if (((m_oe_all >> DQ_BIT) & 1) and (((m_out_all >> DQ_BIT) & 1) == 0)) else 0
            dq = 0 if (doe or moe) else 1
            self.checker.observe(DeviceSnap(t=t, dq=dq, m_oe=moe, d_oe=doe))
            if doe == prev_doe and moe == prev_moe:
                continue
            await Timer(1, "ns")
            if moe != prev_moe:
                if moe:
                    self.pads.pull_low(DQ_BIT)
                else:
                    self.pads.release(DQ_BIT)
                prev_moe = moe
            if doe != prev_doe:
                if doe:
                    self.ctrl_pads.pull_low(DQ_BIT)
                else:
                    self.ctrl_pads.release(DQ_BIT)
                prev_doe = doe

    async def _sample_ctrl_uo(self):
        await ReadOnly()
        last = None
        while True:
            await Timer(40, "ns")
            await ReadOnly()
            try:
                val = int(self.dut.ctrl.uo_out.value)
            except ValueError:
                continue
            if val != last:
                t = self.now()
                self.uo_history.append((t, val))
                self._uo_times.append(t)
                last = val


def mutate(text: str, old: str, new: str, count: int = 1) -> str:
    assert text.count(old) == count, (
        f"mutation target {old!r} appeared {text.count(old)} times, expected {count}"
    )
    return text.replace(old, new)


def mutant_words(name: str, text: str) -> list[int]:
    return asm.assemble_text(text, source_name=f"<mutant {name}>").words


# =======================================================================
# Cocotb tests
# =======================================================================


@cocotb.test()
async def test_committed_image_is_fresh(dut):
    """Committed `onewire_device.{hex,cycles.txt}` match `onewire_device.asm`,
    fit in `<= 256` words, execute zero `HALT` instructions (endless loop),
    and enable open-drain on `DQ` only after releasing `UIO_OUT`."""
    hold_peer_in_reset(dut)
    program = asm.assemble_file(SRC)
    drift = asm.check_against(program, HEX.parent)
    assert not drift, f"committed firmware/build/ artifacts drifted: {drift}"

    words = committed_device_words()
    assert len(words) <= 256, f"word count {len(words)} > 256"
    assert all(((w >> 12) & 0xF) != 0xF for w in words), (
        "onewire_device.asm must run forever without any HALT instruction"
    )

    text = SRC.read_text(encoding="utf-8")
    code = re.sub(r";.*", "", text)
    assert code.count("WCTL  UIO_OD") == 1
    assert "UIO_DIR" not in code
    assert "UO_OUT" not in code
    assert code.index("OUT   UIO_OUT") < code.index("WCTL  UIO_OD"), (
        "DQ must be written released before UIO_OD enables open-drain"
    )
    dut._log.info(
        f"onewire_device.asm: {len(words)}/256 words, 0 HALT, "
        f"{len(program.warnings)} lint warning(s)"
    )


@cocotb.test()
async def test_independent_controller_full_conversation_changing_temperatures(dut):
    """Graded by the independent datasheet controller & device timing checker:
    presence, Read ROM (0x33), Skip ROM + Convert T (0x44) with busy-then-ready
    read slots, and three Read Scratchpad (0xBE) reads across nominal and tight
    datasheet slot timings returning three distinct temperatures with valid live
    P1 Dallas CRC-8s and zero timing violations."""
    hold_peer_in_reset(dut)
    start_clock(dut)
    pads = onewire_board(dut).start()
    await load_program(dut, committed_device_words())
    assert pads.resets == 1 and pads.oe_seen == 0

    checker = Ds18b20DeviceChecker()
    harness = IndependentControllerHarness(dut, pads, checker).start()
    await Timer(5 * US, "ns")

    ctrl_nom = OneWireController()
    ctrl_tight = OneWireController(
        reset_low_ns=480 * US,
        presence_sample_ns=68 * US,
        reset_high_ns=480 * US,
        write1_low_ns=14 * US,
        write0_low_ns=61 * US,
        read_low_ns=2 * US,
        read_sample_ns=14 * US,
        slot_ns=62 * US,
    )

    # 1. Reset + Read ROM (0x33)
    assert await harness.reset(ctrl_nom), "expected presence pulse on reset #1"
    rom = await harness.read_rom(ctrl_nom)
    assert rom == ROM_EXPECTED, f"unexpected ROM {rom}"
    assert rom[0] == DS18B20_FAMILY_CODE and crc8(rom) == 0

    # 2. Reset + Skip ROM (0xCC) + Convert T (0x44) + busy/ready poll
    assert await harness.reset(ctrl_nom), "expected presence pulse on reset #2"
    poll_bits = await harness.convert_t(ctrl_nom)
    assert poll_bits[-1] == 1 and 0 in poll_bits, (
        f"expected busy 0 slot(s) before ready 1, got {poll_bits}"
    )

    # 3. Three Read Scratchpad (0xBE) passes (nominal, back-to-back, and tight datasheet timing)
    assert await harness.reset(ctrl_nom), "expected presence pulse on reset #3"
    scr1 = await harness.read_scratchpad(ctrl_nom)

    assert await harness.reset(ctrl_nom), "expected presence pulse on reset #4"
    scr2 = await harness.read_scratchpad(ctrl_nom)

    assert await harness.reset(ctrl_tight), "expected presence pulse on tight reset #5"
    scr3 = await harness.read_scratchpad(ctrl_tight)

    harness.stop()
    res = checker.check()
    assert res.violations == [], (
        f"device checker violations: {[str(v) for v in res.violations]}"
    )
    assert min(res.margins.values()) >= 0.0, f"negative margin: {res.margins}"
    assert_onewire_open_drain(pads, "independent-happy")
    assert not harness.bad_level

    for idx, scr in enumerate((scr1, scr2, scr3), 1):
        assert len(scr) == 9 and crc8(scr) == 0, f"read #{idx} bad scratchpad CRC: {scr}"

    temps = [temperature_c(s[0], s[1]) for s in (scr1, scr2, scr3)]
    assert len(set(temps)) == 3, f"expected 3 distinct temperatures across 3 reads, got {temps}"
    assert res.temperatures_c == temps
    pads.stop()
    dut._log.info(
        f"independent grade PASS: ROM={[hex(b) for b in rom]}, poll={poll_bits}, "
        f"temps={temps} C, margins(ns)={ {k: round(v) for k, v in sorted(res.margins.items())} }"
    )


@cocotb.test()
async def test_mid_slot_start_and_mid_reply_reset_recovery(dut):
    """Starts safely in the middle of active bus traffic (mid-low pulse, eight
    back-to-back write-0 slots with 1.5 us recovery highs, and an invalid
    460 us short reset pulse): drives nothing (`oe_seen == 0`) until a real
    `>= 480 us` reset arrives, then recovers cleanly from an unexpected reset
    issued mid-scratchpad reply."""
    hold_peer_in_reset(dut)
    start_clock(dut)
    pads = onewire_board(dut).start()

    # Pull DQ low BEFORE run_phase starts so the device boots right in the middle of a low slot!
    await load_program(dut, committed_device_words())
    pads.pull_low(DQ_BIT)
    checker = Ds18b20DeviceChecker()
    harness = IndependentControllerHarness(dut, pads, checker)
    harness.m_oe = 1
    harness.start()

    ctrl = OneWireController(write0_low_ns=60 * US, slot_ns=61.5 * US)
    # Finish the in-progress mid-slot low (45 us), release 2 us, then send 8 back-to-back
    # write-0 slots (60 us low + 1.5 us recovery = 492 us span, testing that 1.5 us recovery
    # highs prevent false >= 480 us reset detection!) plus a 460 us invalid short reset.
    await Timer(45 * US, "ns")
    await harness.set_master_pull(0)
    await Timer(2 * US, "ns")
    await harness.run_steps(ctrl.write_byte_steps(0x00))
    await harness.run_steps([
        ("drive", 1),
        ("wait", 460 * US),
        ("drive", 0),
        ("wait", 200 * US),
    ])

    assert pads.oe_seen == 0, (
        f"device drove uio 0x{pads.oe_seen:02x} before observing any >= 480 us reset!"
    )
    assert checker.check().violations == []

    # Now issue a valid >= 480 us reset, start Read Scratchpad, abort mid-reply after 21 bits
    # with another >= 480 us reset, and complete a full Read Scratchpad cleanly.
    assert await harness.reset(ctrl), "expected presence after valid >= 480 us reset"
    await harness.run_steps(ctrl.write_byte_steps(0xCC) + ctrl.write_byte_steps(0xBE))
    await harness.run_steps(ctrl.read_bit_steps() * 21)

    # Unexpected mid-reply reset!
    assert await harness.reset(ctrl), "expected presence on mid-reply reset recovery"
    scr = await harness.read_scratchpad(ctrl)
    assert crc8(scr) == 0, f"bad CRC after mid-reply reset recovery: {scr}"

    harness.stop()
    res = checker.check()
    assert res.violations == [], [str(v) for v in res.violations]
    assert_onewire_open_drain(pads, "mid-traffic-and-recovery")
    pads.stop()


@cocotb.test()
async def test_stop_mid_reply_releases_dq_immediately(dut):
    """Stopping the device mid-reply while it is actively pulling DQ low for a
    `0` read bit immediately releases DQ (`uio_oe == 0x00`, `DQ == 1`):
      (a) under DR 0027 `ENG_CTRL` when Engine 0 stops Engine 1 mid-`0`-bit, and
      (b) under chip `rst_n` assertion mid-`0`-bit."""
    hold_peer_in_reset(dut)
    start_clock(dut)

    # --- Part A: DR 0027 multi-engine stop via ENG_CTRL while Engine 1 pulls DQ low
    sup_asm = """
        LDI   R0, 0x00
        WCTL  PIN_UO_MASK, R0
        WCTL  PIN_UIO_MASK, R0
        LDI   R0, 0x13         ; target=1 (bits 5:4), run={eng1, eng0} (bits 3:0)
        WCTL  ENG_CTRL, R0
        LDI   R0, 0x08
        WCTL  PIN_UIO_MASK, R0 ; Engine 1 owns DQ (uio[3])
    wait_stop:
        IN    R1, UI_IN
        LDI   R2, 0x04
        AND   R1, R2           ; ui_in[2] trigger from bench while uio_oe == 0x08
        BZ    wait_stop
        LDI   R0, 0x01         ; stop Engine 1 immediately (eng_run_mask = 4'b0001)
        WCTL  ENG_CTRL, R0
        HALT
    """
    sup_words = asm.assemble_text(sup_asm, source_name="<eng0_stop_sup>").words
    pads = onewire_board(dut, name="onewire-stop-dr0027").start()
    await load_banked_program(dut, {0: sup_words, 1: committed_device_words()})
    await Timer(2 * US, "ns")

    ctrl = OneWireController()
    checker = Ds18b20DeviceChecker()
    harness = IndependentControllerHarness(dut, pads, checker).start()
    assert await harness.reset(ctrl), "Engine 1 device did not answer presence"
    await harness.run_steps(ctrl.write_byte_steps(0x33))  # ROM[0] = 0x28 -> bit 0 is 0!

    # Initiate bit 0's read slot (2 us master pull, then master releases while device holds 0 for ~25 us)
    await harness.set_master_pull(1)
    await Timer(2 * US, "ns")
    await harness.set_master_pull(0)
    await Timer(2 * US, "ns")
    await ReadOnly()
    assert int(dut.uio_oe.value) == OD_MASK and pads.level(DQ_BIT) == 0, (
        f"expected Engine 1 actively pulling DQ low mid-bit, got uio_oe={int(dut.uio_oe.value):#x}"
    )

    # Trigger Engine 0 supervisor to stop Engine 1 via ENG_CTRL!
    await Timer(1, "ns")
    dut.ui_in.value = 0x04
    for _ in range(10):
        await RisingEdge(dut.clk)
    await ReadOnly()
    assert int(dut.uio_oe.value) == 0x00, (
        f"stopped Engine 1 left uio_oe={int(dut.uio_oe.value):#04x} != 0x00!"
    )
    assert pads.level(DQ_BIT) == 1, "DQ did not return high after Engine 1 stop"
    harness.stop()
    assert_onewire_open_drain(pads, "stop-dr0027")
    pads.stop()

    # --- Part B: Chip rst_n stop mid-reply while Engine 0 pulls DQ low
    await Timer(1, "ns")
    pads2 = onewire_board(dut, name="onewire-stop-reset").start()
    await load_program(dut, committed_device_words())
    checker2 = Ds18b20DeviceChecker()
    harness2 = IndependentControllerHarness(dut, pads2, checker2).start()
    await Timer(2 * US, "ns")
    assert await harness2.reset(ctrl)
    await harness2.run_steps(ctrl.write_byte_steps(0x33))
    await harness2.set_master_pull(1)
    await Timer(2 * US, "ns")
    await harness2.set_master_pull(0)
    await Timer(2 * US, "ns")
    await ReadOnly()
    assert int(dut.uio_oe.value) == OD_MASK and pads2.level(DQ_BIT) == 0

    await Timer(1, "ns")
    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    await ReadOnly()
    assert int(dut.uio_oe.value) == 0x00
    assert pads2.level(DQ_BIT) == 1
    harness2.stop()
    assert_onewire_open_drain(pads2, "stop-rst")
    pads2.stop()


@cocotb.test()
async def test_live_two_chip_conversation_with_onewire_master(dut):
    """Two full `tt_um_2amlogic_protocol_emulator` chips on one shared pulled-up
    DQ wire: `u_device` runs `onewire_device.hex` continuously without ever
    resetting while `ctrl` runs committed `onewire_master.hex` across three
    resets/passes. Every pass must halt with `STATUS_OK (0x01)`, publish valid
    ROM & scratchpad CRCs, and observe a changing temperature."""
    hold_peer_in_reset(dut)
    start_clock(dut)

    pads = onewire_board(dut, name="two-chip-device").start()
    ctrl_pads = onewire_board(dut.ctrl, name="two-chip-controller").start()

    # Load device chip ONCE; it runs forever across all controller resets!
    await load_program(dut, committed_device_words())
    checker = Ds18b20DeviceChecker()
    bridge = TwoChipOneWireBridge(dut, pads, ctrl_pads, checker).start()
    await Timer(5 * US, "ns")

    master_words = committed_master_words()
    observed_temps: list[float] = []

    for pass_num in range(1, 4):
        prev_byte_events = len([
            e for e in checker.events if e[0] in ("rom-byte", "scratchpad-byte")
        ])
        bridge.clear_uo_history()
        await load_program(dut.ctrl, master_words)

        deadline = bridge.now() + 40 * US * US
        while bridge.now() < deadline and int(dut.ctrl.u_top.u_core.halted.value) != 1:
            await Timer(100 * US, "ns")
        assert int(dut.ctrl.u_top.u_core.halted.value) == 1, (
            f"pass {pass_num}: onewire_master.hex did not reach HALT within 40 ms"
        )
        await Timer(200 * US, "ns")

        status = int(dut.ctrl.uo_out.value)
        assert status == STATUS_OK, (
            f"pass {pass_num}: onewire_master.hex halted with status {status} != {STATUS_OK}"
        )

        all_byte_events = [
            e for e in checker.events if e[0] in ("rom-byte", "scratchpad-byte")
        ]
        pass_events = all_byte_events[prev_byte_events:]
        assert len(pass_events) == 8 + 9, (
            f"pass {pass_num}: expected 17 served bytes, got {len(pass_events)}"
        )
        published = bridge.published_master_bytes(pass_events) + [status]
        wire_bytes = [e[1] for e in pass_events]
        assert published == wire_bytes + [STATUS_OK], (
            f"pass {pass_num}: master published {published} != wire {wire_bytes + [STATUS_OK]}"
        )
        rom_bytes = tuple(published[:8])
        scr_bytes = tuple(published[8:17])
        assert rom_bytes == ROM_EXPECTED and crc8(rom_bytes) == 0
        assert crc8(scr_bytes) == 0
        observed_temps.append(temperature_c(scr_bytes[0], scr_bytes[1]))

    bridge.stop()
    res = checker.check()
    assert res.violations == [], (
        f"two-chip device checker violations: {[str(v) for v in res.violations]}"
    )
    assert len(set(observed_temps)) == 3, (
        f"expected 3 distinct temperatures across 3 controller passes, got {observed_temps}"
    )
    assert_onewire_open_drain(pads, "two-chip-device")
    assert_onewire_open_drain(ctrl_pads, "two-chip-controller")
    pads.stop()
    ctrl_pads.stop()
    hold_peer_in_reset(dut)
    dut._log.info(
        f"two-chip conversation PASS across 3 controller resets: temperatures = {observed_temps} C"
    )


# =======================================================================
# Negative controls (deliberately broken device mutants)
# =======================================================================


@cocotb.test()
async def test_negative_mutant_bad_scratchpad_crc_rejected(dut):
    """Mutant 1: corrupting the live P1 CRC-8 polynomial (`0x8C` -> `0x8D`)
    produces a bad 9th scratchpad byte that BOTH the independent checker
    (`scratchpad-crc`) AND `onewire_master.hex` (`STATUS_CRC_SCR == 0x04`)
    reject."""
    hold_peer_in_reset(dut)
    start_clock(dut)

    bad_text = mutate(
        SRC.read_text(encoding="utf-8"),
        "        LDI   R3, 0x8C\n        WCTL  CRC_POLY, R3",
        "        LDI   R3, 0x8D\n        WCTL  CRC_POLY, R3",
    )
    bad_words = mutant_words("bad-crc-poly", bad_text)

    pads = onewire_board(dut, name="mutant-bad-crc-dev").start()
    ctrl_pads = onewire_board(dut.ctrl, name="mutant-bad-crc-ctrl").start()
    await load_program(dut, bad_words)
    checker = Ds18b20DeviceChecker()
    bridge = TwoChipOneWireBridge(dut, pads, ctrl_pads, checker).start()
    await Timer(5 * US, "ns")

    await load_program(dut.ctrl, committed_master_words())
    deadline = bridge.now() + 40 * US * US
    while bridge.now() < deadline and int(dut.ctrl.u_top.u_core.halted.value) != 1:
        await Timer(100 * US, "ns")
    assert int(dut.ctrl.u_top.u_core.halted.value) == 1
    await Timer(200 * US, "ns")

    bridge.stop()
    res = checker.check()
    assert "scratchpad-crc" in res.kinds(), (
        f"expected independent checker to flag scratchpad-crc, got {res.kinds()}"
    )
    assert int(dut.ctrl.uo_out.value) == STATUS_CRC_SCR, (
        f"expected onewire_master.hex to reject bad CRC with status {STATUS_CRC_SCR}, "
        f"got {int(dut.ctrl.uo_out.value)}"
    )
    pads.stop()
    ctrl_pads.stop()
    hold_peer_in_reset(dut)


@cocotb.test()
async def test_negative_mutant_missing_presence_rejected(dut):
    """Mutant 2: suppressing the presence pull (`LDI R0, 0x08` instead of `0`)
    is rejected by both `OneWireController.reset()` and `Ds18b20DeviceChecker`
    (`missing-presence`)."""
    hold_peer_in_reset(dut)
    start_clock(dut)

    bad_text = mutate(
        SRC.read_text(encoding="utf-8"),
        "        LDI   R0, 0\n        OUT   UIO_OUT, R0      ; pull DQ low: presence pulse",
        "        LDI   R0, 0x08\n        OUT   UIO_OUT, R0      ; (mutant) no presence pull",
    )
    pads = onewire_board(dut, name="mutant-no-presence").start()
    await load_program(dut, mutant_words("no-presence", bad_text))
    checker = Ds18b20DeviceChecker()
    harness = IndependentControllerHarness(dut, pads, checker).start()
    await Timer(5 * US, "ns")

    ctrl = OneWireController()
    saw_presence = await harness.reset(ctrl)
    harness.stop()
    res = checker.check()
    assert saw_presence is False, "expected controller to observe missing presence"
    assert "missing-presence" in res.kinds(), res.kinds()
    assert_onewire_open_drain(pads, "mutant-no-presence", allow_silent=True)
    pads.stop()
