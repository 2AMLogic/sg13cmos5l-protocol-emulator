"""SPI 4-mode device bench (issue #893, epic #888 phase 2; roster #890).

Substantiates the protocol-firmware claim ("firmware is evidence") for the
four committed SPI device images (`firmware/asm/spi_device_mode{0..3}.asm`,
assembled to `firmware/build/spi_device_mode{0..3}.hex`) on DR 0030's bus
row (`uio[4]` CS, `uio[5]` MOSI, `uio[6]` MISO, `uio[7]` SCLK), leaving
`uio[0..3]` completely free for the SPI flash Pmod:

* **Model first.** The bench acts as the SPI controller using
  `verification/reference_models/spi.py` (`encode_burst`), driving changing
  single-byte and continuous multi-byte bursts across all four Motorola
  `(CPOL, CPHA)` modes at the stated fastest symmetric SCLK ceiling
  (**34 core cycles/bit** single-byte/CS across modes 0..3; **38** cycles/bit
  for modes 0 & 3 and **36** cycles/bit for modes 1 & 2 continuous
  multi-byte/CS). Every window is decoded by `check_burst`, checked for MOSI
  setup/hold via `spi_mosi_timing.grade_mosi_timing`, matched against
  `DeviceConversation` (`reply = prev_mosi ^ 0x5A`, initial `0x5A`, state
  carried across CS windows), and checked for clean MISO tri-state release
  via `check_device_miso_tristate`.
* **Tight ceiling negative check.** Driving SCLK faster than the stated
  symmetric ceiling (**32 core cycles/bit** = 16 low + 16 high) fails across
  all four modes, proving the stated rate ceiling is tight on the RTL.
* **Mid-traffic startup, truncated-frame recovery & mid-byte stop.** Starting
  while `CS` is already low mid-frame keeps `uio_oe == 0x00` throughout the
  partial frame and answers `0x5A` on the next clean `CS` high->low frame;
  aborting a frame after 3 clocks releases `uio_oe` to `0x00` without
  corrupting state; stopping the engine mid-byte via either DR 0027
  `ENG_CTRL` (secondary engine stopped by Engine 0) or chip `rst_n` drops
  `uio_oe` to `0x00` on the very next cycle.
* **Negative firmware mutants.** Three deliberately broken device variants
  assembled at test time (skipping `XOR 0x5A`, skipping `wait_cs_hi`, and
  leaving `UIO_DIR = 0x40` on release) are rejected on the RTL.
* **Two-ended on RTL.** Chip A of `verification/duts/spi_pair_top.v` runs our
  own bus-row SPI controller (`gen_spi_modes.build_bus_controller` at 34
  cycles/bit, sending changing bytes across CS windows) against Chip B
  running committed `spi_device_mode{0..3}.hex` across all four modes,
  verifying zero pad contention, full wire conformance, and Chip A's
  `uo_out[7:0]` echoed MISO bytes.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import First, ReadOnly, ReadWrite, RisingEdge, Timer, ValueChange
from cocotb.utils import get_sim_time

from reference_models import spi, spi_device
from reference_models.waveform import Signal

try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))

try:
    from firmware_artifacts import bit_period_header, parse_cycle_sections, parse_hex_image
    from spi_mosi_timing import CycleGridPin, grade_mosi_timing, min_setup_hold_cycles
    from uio_pads import UioPads
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from firmware_artifacts import bit_period_header, parse_cycle_sections, parse_hex_image
    from spi_mosi_timing import CycleGridPin, grade_mosi_timing, min_setup_hold_cycles
    from uio_pads import UioPads

sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import asm  # noqa: E402
import gen_spi_modes  # noqa: E402
from test_protocol_emulator import load_program  # noqa: E402

#: DR 0030 section 3 bus-row SPI pin map (`W0..W3` = `uio[4..7]`).
CS_BIT, MOSI_BIT, MISO_BIT, SCLK_BIT = 4, 5, 6, 7
CS_MASK = 1 << CS_BIT
MOSI_MASK = 1 << MOSI_BIT
MISO_MASK = 1 << MISO_BIT
SCLK_MASK = 1 << SCLK_BIT

CLK_PERIOD_NS = 20
F_CLK_HZ = 50_000_000.0
DRIVE_SKEW_NS = CLK_PERIOD_NS / 4.0  # 5 ns off posedge to avoid synchronizer edge ambiguity

#: Stated fastest symmetric SCLK rates in core cycles/bit.
CEILING_SINGLE_BYTE_CYC = 34
OVER_CEILING_SINGLE_BYTE_CYC = 32
CEILING_MULTIBYTE_CYC = {0: 38, 1: 36, 2: 36, 3: 38}

EXPECTED_WORDS = 60
CODE_WORD_CEILING = 0xE7
EXPECTED_WARNING_COUNT = 8
EXPECTED_POLL_SECTIONS = {
    0: ("spi_device_mode0_poll_lead", 6, "spi_device_mode0_poll_trail", 8),
    1: ("spi_device_mode1_poll_lead", 5, "spi_device_mode1_poll_trail", 6),
    2: ("spi_device_mode2_poll_lead", 6, "spi_device_mode2_poll_trail", 5),
    3: ("spi_device_mode3_poll_lead", 8, "spi_device_mode3_poll_trail", 6),
}
MAX_RELEASE_NS = 26 * CLK_PERIOD_NS


def now_ns() -> float:
    return float(get_sim_time("ns"))


def mode_paths(mode_num: int) -> tuple[Path, Path, Path]:
    stem = f"spi_device_mode{mode_num}"
    return (
        REPO_ROOT / "firmware" / "asm" / f"{stem}.asm",
        REPO_ROOT / "firmware" / "build" / f"{stem}.hex",
        REPO_ROOT / "firmware" / "build" / f"{stem}.cycles.txt",
    )


class Chip:
    """One chip instance of `spi_pair_top` under single-top port names."""

    def __init__(self, dut, suffix: str):
        for name in ("clk", "rst_n", "ena", "ui_in", "uio_in", "uo_out", "uio_out", "uio_oe"):
            setattr(self, name, getattr(dut, f"{name}{suffix}"))


def _hold_a(dut) -> Chip:
    a = Chip(dut, "_a")
    a.rst_n.value = 0
    a.ena.value = 1
    a.ui_in.value = 0
    a.uio_in.value = 0
    return a


def device_board(chip: Chip, mode: spi.SpiMode) -> UioPads:
    """Pad resolver for Chip B: CS pulled up, SCLK biased to CPOL, flash pins tied 0."""
    pads = UioPads(
        chip,
        pulls={CS_BIT: "up", MISO_BIT: "down"},
        tie={0: 0, 1: 0, 2: 0, 3: 0},
        name=f"spi-device-mode{mode.number}-board",
    )
    pads.drive(CS_BIT, 1)
    pads.drive(MOSI_BIT, 0)
    pads.drive(SCLK_BIT, mode.idle)
    return pads


class BusRecorder:
    """Event-driven recorder of resolved `uio_in` bits and Chip B's 8-bit `uio_oe`."""

    def __init__(self, chip: Chip, mode: spi.SpiMode, t0: float):
        self.chip = chip
        self.cs = Signal(1, "cs")
        self.mosi = Signal(0, "mosi")
        self.miso = Signal(0, "miso")
        self.sclk = Signal(mode.idle, "sclk")
        self.uio_oe_events: list[tuple[float, int]] = [(t0, 0x00)]
        self._last = (1, 0, 0, mode.idle, 0)
        self._t0 = t0
        self.task = None

    def start(self) -> BusRecorder:
        self.task = cocotb.start_soon(self._run())
        return self

    def stop(self) -> None:
        if self.task is not None:
            self.task.kill()
            self.task = None

    def _record_now(self) -> None:
        t = max(now_ns(), self._t0)
        uio_v = int(self.chip.uio_in.value)
        oe_v = int(self.chip.uio_oe.value)
        cur = (
            (uio_v >> CS_BIT) & 1,
            (uio_v >> MOSI_BIT) & 1,
            (uio_v >> MISO_BIT) & 1,
            (uio_v >> SCLK_BIT) & 1,
            oe_v,
        )
        for sig, new_v, old_v in zip(
            (self.cs, self.mosi, self.miso, self.sclk), cur[:4], self._last[:4]
        ):
            if new_v != old_v:
                sig.add(t, new_v)
        if oe_v != self._last[4]:
            self.uio_oe_events.append((t, oe_v))
        self._last = cur

    async def _run(self) -> None:
        await ReadWrite()
        self._record_now()
        while True:
            await First(ValueChange(self.chip.uio_in), ValueChange(self.chip.uio_oe))
            await ReadWrite()
            self._record_now()


class CycleGridRecorder:
    """Per-clock-edge sampler building `CycleGridPin` traces and CS windows for `grade_mosi_timing`."""

    def __init__(self, chip: Chip, mode: spi.SpiMode):
        self.chip = chip
        self.cs_sig = Signal(1, "cs_grid")
        self.mosi_sig = Signal(0, "mosi_grid")
        self.sclk_sig = Signal(mode.idle, "sclk_grid")
        self.cs_cycles: list[int] = []
        self.mosi_cycles: list[int] = []
        self.sclk_cycles: list[int] = []
        self.windows: list[tuple[float, float, int, int]] = []
        self._last = (1, 0, mode.idle)
        self._fall_c: int | None = None
        self.task = None

    def start(self) -> CycleGridRecorder:
        self.task = cocotb.start_soon(self._run())
        return self

    def stop(self) -> None:
        if self.task is not None:
            self.task.kill()
            self.task = None

    @property
    def sclk_pin(self) -> CycleGridPin:
        return CycleGridPin(self.sclk_sig, self.sclk_cycles)

    @property
    def mosi_pin(self) -> CycleGridPin:
        return CycleGridPin(self.mosi_sig, self.mosi_cycles)

    async def _run(self) -> None:
        cyc = 0
        while True:
            await RisingEdge(self.chip.clk)
            await ReadOnly()
            cyc += 1
            t_grid = cyc * float(CLK_PERIOD_NS)
            uio_v = int(self.chip.uio_in.value)
            cs_v = (uio_v >> CS_BIT) & 1
            mo_v = (uio_v >> MOSI_BIT) & 1
            sc_v = (uio_v >> SCLK_BIT) & 1
            if cs_v != self._last[0]:
                self.cs_sig.add(t_grid, cs_v)
                self.cs_cycles.append(cyc)
                if cs_v == 0:
                    self._fall_c = cyc
                elif self._fall_c is not None:
                    self.windows.append(
                        (
                            self._fall_c * float(CLK_PERIOD_NS),
                            t_grid,
                            self._fall_c,
                            cyc,
                        )
                    )
                    self._fall_c = None
            if mo_v != self._last[1]:
                self.mosi_sig.add(t_grid, mo_v)
                self.mosi_cycles.append(cyc)
            if sc_v != self._last[2]:
                self.sclk_sig.add(t_grid, sc_v)
                self.sclk_cycles.append(cyc)
            self._last = (cs_v, mo_v, sc_v)


async def load_banked_programs(chip: Chip, bank_words: dict[int, list[int]]) -> None:
    """Load one or more SRAM banks (0..3) in a single `MODE = 1` serial load phase."""
    chip.ena.value = 1
    chip.ui_in.value = 0x80
    chip.rst_n.value = 0
    for _ in range(10):
        await RisingEdge(chip.clk)
    chip.rst_n.value = 1
    await RisingEdge(chip.clk)  # latch MODE = 1
    for bank, words in sorted(bank_words.items()):
        bank_bits = (bank & 0x3) << 2
        for word in words:
            for shift in range(15, -1, -1):
                bit = (word >> shift) & 1
                chip.ui_in.value = 0x80 | bank_bits | bit
                await RisingEdge(chip.clk)
    chip.ui_in.value = 0x00  # drop MODE -> enter run_phase
    await RisingEdge(chip.clk)


async def boot_device(dut, words: list[int], mode: spi.SpiMode) -> tuple[Chip, UioPads]:
    _hold_a(dut)
    b = Chip(dut, "_b")
    cocotb.start_soon(Clock(b.clk, CLK_PERIOD_NS, unit="ns").start())
    await load_program(b, words)
    pads = device_board(b, mode)
    pads.start()
    # Let init -> wait_cs_hi -> wait_cs_lo settle while CS is high.
    for _ in range(28):
        await RisingEdge(b.clk)
    return b, pads


async def drive_model_bursts(
    pads: UioPads,
    mode: spi.SpiMode,
    bursts: list[list[int]],
    period_cyc: int,
    *,
    gap_cyc: int = 34,
    phase_offset_cyc: int = 0,
) -> list[tuple[float, float]]:
    """Schedule and drive `bursts` via `spi.encode_burst` onto `pads`."""
    if phase_offset_cyc:
        await Timer(phase_offset_cyc * CLK_PERIOD_NS, unit="ns")
    t_base = now_ns() + 4 * CLK_PERIOD_NS + DRIVE_SKEW_NS
    sclk_plan = Signal(mode.idle, "sclk_plan")
    mosi_plan = Signal(0, "mosi_plan")
    dummy_miso = Signal(0, "dummy_miso")
    cs_plan = Signal(1, "cs_plan")
    windows: list[tuple[float, float]] = []
    t_cur = t_base
    sclk_period_ns = period_cyc * CLK_PERIOD_NS
    for b_list in bursts:
        t_end = spi.encode_burst(
            b_list,
            [0] * len(b_list),
            mode,
            sclk_period_ns,
            sclk_plan,
            mosi_plan,
            dummy_miso,
            cs_plan,
            t0=t_cur,
        )
        windows.append((t_cur, t_end))
        t_cur = t_end + gap_cyc * CLK_PERIOD_NS

    events: dict[float, list[tuple[int, int]]] = {}
    for bit, sig in ((CS_BIT, cs_plan), (MOSI_BIT, mosi_plan), (SCLK_BIT, sclk_plan)):
        for t, level in sig.transitions:
            events.setdefault(round(t, 3), []).append((bit, level))

    for t in sorted(events):
        dt = round(t - now_ns(), 3)
        if dt > 0:
            await Timer(dt, unit="ns")
        for bit, level in events[t]:
            pads.drive(bit, level)

    await Timer(24 * CLK_PERIOD_NS, unit="ns")
    return windows


def mutate(source: str, old: str, new: str, what: str) -> str:
    assert source.count(old) == 1, f"mutant anchor {what!r} not found exactly once"
    return source.replace(old, new)


MUTANTS = {
    "skip_state_xor": (
        "        XOR   R0, R3\n",
        "        NOP\n",
    ),
    "skip_mid_frame_wait_cs_hi": (
        "        BZ    wait_cs_hi\n",
        "        NOP\n",
    ),
    "stuck_miso_driver_on_release": (
        "release_cs:\n        LDI   R2, 0x00\n",
        "release_cs:\n        LDI   R2, 0x40\n",
    ),
}


@cocotb.test()
async def test_committed_images_are_fresh(dut):
    """All four `spi_device_mode{0..3}` images match their committed build
    artifacts, fit in 60 words (`<= 256`, `< 0xE7`), loop forever (`0 HALT`),
    pin their polling `.cyclesec` spans, and state the 34-cycle/bit ceiling."""
    for mode in spi.MODES:
        src, hex_path, cycles_path = mode_paths(mode.number)
        program = asm.assemble_file(src)
        drift = asm.check_against(program, hex_path.parent)
        assert not drift, f"mode {mode.number} drifted: {drift}"
        assert len(program.instructions) == EXPECTED_WORDS <= CODE_WORD_CEILING, (
            f"mode {mode.number}: {len(program.instructions)} words"
        )
        assert len(program.warnings) == EXPECTED_WARNING_COUNT, (
            f"mode {mode.number}: expected {EXPECTED_WARNING_COUNT} warnings, "
            f"got {len(program.warnings)}: {program.warnings}"
        )
        assert not any(i.mnemonic == "HALT" for i in program.instructions), (
            f"mode {mode.number} must loop forever"
        )
        assert bit_period_header(src.read_text(encoding="utf-8")) == CEILING_SINGLE_BYTE_CYC
        sections = parse_cycle_sections(cycles_path.read_text(encoding="utf-8"))
        lead_name, lead_cyc, trail_name, trail_cyc = EXPECTED_POLL_SECTIONS[mode.number]
        assert sections[lead_name][2] == lead_cyc, (mode.number, sections[lead_name])
        assert sections[trail_name][2] == trail_cyc, (mode.number, sections[trail_name])

    a = _hold_a(dut)
    cocotb.start_soon(Clock(a.clk, CLK_PERIOD_NS, unit="ns").start())
    for _ in range(3):
        await RisingEdge(a.clk)
    await ReadOnly()
    assert int(a.uio_oe.value) == 0x00
    assert int(a.uo_out.value) == 0x00
    await Timer(1, unit="ns")


@cocotb.test()
async def test_model_first_all_modes_ceiling_and_multibyte(dut):
    """Independent model-first grading across modes 0..3:
    1. Six single-byte CS windows with changing MOSI bytes at the stated
       34-cycle/bit symmetric ceiling.
    2. Continuous multi-byte CS windows (4-byte then 2-byte) at the stated
       38/36-cycle/bit multi-byte ceiling, proving state persists within and
       across CS windows while MISO tri-states cleanly between windows."""
    single_bursts = [[0xA5], [0x3C], [0x00], [0xFF], [0x81], [0x7E]]
    multi_bursts = [[0x12, 0x34, 0x56, 0x78], [0x9A, 0xBC]]

    for mode in spi.MODES:
        _, hex_path, _ = mode_paths(mode.number)
        words = parse_hex_image(hex_path)

        # --- Part A: single-byte/CS at 34 cycles/bit ---
        b, pads = await boot_device(dut, words, mode)
        t_rec = now_ns()
        rec = BusRecorder(b, mode, t_rec).start()
        grid = CycleGridRecorder(b, mode).start()
        try:
            windows = await drive_model_bursts(
                pads, mode, single_bursts, CEILING_SINGLE_BYTE_CYC
            )
            t_done = now_ns()
        finally:
            grid.stop()
            rec.stop()
            pads.stop()

        conv = spi_device.DeviceConversation()
        half = min_setup_hold_cycles(CEILING_SINGLE_BYTE_CYC)
        assert len(grid.windows) == len(single_bursts), (mode.number, grid.windows)
        for (w0, w1), g_win, sent in zip(windows, grid.windows, single_bursts):
            rep = spi.check_burst(
                rec.sclk, rec.mosi, rec.miso, rec.cs, mode, F_CLK_HZ, t0=w0, t1=w1
            )
            assert rep.ok, f"mode {mode.number}: {rep.violations}"
            assert rep.mosi_bytes == sent, (mode.number, rep.mosi_bytes, sent)
            want_miso = conv.exchange_burst(sent)
            assert rep.miso_bytes == want_miso, (
                f"mode {mode.number}: got MISO {rep.miso_bytes}, want {want_miso}"
            )
            timing = grade_mosi_timing(grid.sclk_pin, grid.mosi_pin, mode, g_win, half)
            assert timing.ok, (mode.number, timing.violations)

        tristate_errs = spi_device.check_device_miso_tristate(
            rec.cs, rec.uio_oe_events, miso_bit=MISO_BIT, max_release_ns=MAX_RELEASE_NS,
            t0=t_rec, t1=t_done,
        )
        assert not tristate_errs, f"mode {mode.number} tri-state errors: {tristate_errs}"

        # --- Part B: multi-byte/CS at 38 (modes 0,3) / 36 (modes 1,2) cycles/bit ---
        mb_period = CEILING_MULTIBYTE_CYC[mode.number]
        b, pads = await boot_device(dut, words, mode)
        t_rec = now_ns()
        rec = BusRecorder(b, mode, t_rec).start()
        try:
            windows = await drive_model_bursts(pads, mode, multi_bursts, mb_period)
            t_done = now_ns()
        finally:
            rec.stop()
            pads.stop()

        conv = spi_device.DeviceConversation()
        for (w0, w1), sent in zip(windows, multi_bursts):
            rep = spi.check_burst(
                rec.sclk, rec.mosi, rec.miso, rec.cs, mode, F_CLK_HZ, t0=w0, t1=w1
            )
            assert rep.ok, f"mode {mode.number} multibyte: {rep.violations}"
            assert rep.mosi_bytes == sent
            want_miso = conv.exchange_burst(sent)
            assert rep.miso_bytes == want_miso, (
                f"mode {mode.number} multibyte: got {rep.miso_bytes}, want {want_miso}"
            )
        tristate_errs = spi_device.check_device_miso_tristate(
            rec.cs, rec.uio_oe_events, miso_bit=MISO_BIT, max_release_ns=MAX_RELEASE_NS,
            t0=t_rec, t1=t_done,
        )
        assert not tristate_errs, f"mode {mode.number} multibyte tri-state: {tristate_errs}"


@cocotb.test()
async def test_over_ceiling_sclk_fails_in_all_modes(dut):
    """Driving symmetric SCLK at 32 cycles/bit (16 low + 16 high, 2 cycles/bit
    faster than the stated 34-cycle ceiling) fails across all four modes on RTL."""
    probe_bursts = [[0xFF], [0xA5], [0x00], [0x7E], [0x81]]
    for mode in spi.MODES:
        _, hex_path, _ = mode_paths(mode.number)
        words = parse_hex_image(hex_path)
        saw_failure = False
        for phase in range(0, 8):
            b, pads = await boot_device(dut, words, mode)
            t_rec = now_ns()
            rec = BusRecorder(b, mode, t_rec).start()
            try:
                windows = await drive_model_bursts(
                    pads,
                    mode,
                    probe_bursts,
                    OVER_CEILING_SINGLE_BYTE_CYC,
                    phase_offset_cyc=phase,
                )
            finally:
                rec.stop()
                pads.stop()

            conv = spi_device.DeviceConversation()
            for (w0, w1), sent in zip(windows, probe_bursts):
                rep = spi.check_burst(
                    rec.sclk, rec.mosi, rec.miso, rec.cs, mode, F_CLK_HZ, t0=w0, t1=w1
                )
                want_miso = conv.exchange_burst(sent)
                if not rep.ok or rep.miso_bytes != want_miso:
                    saw_failure = True
                    break
            if saw_failure:
                break
        assert saw_failure, (
            f"mode {mode.number} unexpectedly passed at {OVER_CEILING_SINGLE_BYTE_CYC} "
            f"cycles/bit across all phase alignments; stated ceiling {CEILING_SINGLE_BYTE_CYC} "
            "would not be tight"
        )


@cocotb.test()
async def test_start_mid_frame_and_truncated_cs_recovery(dut):
    """Starting while CS is already low mid-frame drives zero uio_oe bits
    until CS returns high and falls cleanly; a subsequent 3-bit truncated CS
    assertion releases MISO cleanly without corrupting the reply state."""
    for mode in spi.MODES:
        _, hex_path, _ = mode_paths(mode.number)
        words = parse_hex_image(hex_path)
        _hold_a(dut)
        b = Chip(dut, "_b")
        cocotb.start_soon(Clock(b.clk, CLK_PERIOD_NS, unit="ns").start())
        await load_program(b, words)

        # Release into run phase with CS ALREADY LOW (0) and SCLK toggling!
        pads = UioPads(
            b,
            pulls={CS_BIT: "up", MISO_BIT: "down"},
            tie={0: 0, 1: 0, 2: 0, 3: 0},
            name=f"spi-midframe-mode{mode.number}",
        )
        pads.drive(CS_BIT, 0)
        pads.drive(MOSI_BIT, 1)
        pads.drive(SCLK_BIT, mode.idle)
        pads.start()
        t_rec = now_ns()
        rec = BusRecorder(b, mode, t_rec).start()
        try:
            # Clock 5 in-progress bits while CS is already low from boot.
            for _ in range(5):
                await Timer(17 * CLK_PERIOD_NS, unit="ns")
                pads.drive(SCLK_BIT, mode.active)
                await ReadOnly()
                assert int(b.uio_oe.value) == 0x00, (
                    f"mode {mode.number} drove MISO during mid-frame startup"
                )
                await Timer(17 * CLK_PERIOD_NS, unit="ns")
                pads.drive(SCLK_BIT, mode.idle)
                await ReadOnly()
                assert int(b.uio_oe.value) == 0x00

            # Now return CS high (end of interrupted frame).
            await Timer(10 * CLK_PERIOD_NS, unit="ns")
            pads.drive(CS_BIT, 1)
            pads.drive(MOSI_BIT, 0)
            await Timer(24 * CLK_PERIOD_NS, unit="ns")

            # Clean frame 1: MOSI = 0xC3 -> must return seed 0x5A!
            w_first = (
                await drive_model_bursts(pads, mode, [[0xC3]], CEILING_SINGLE_BYTE_CYC)
            )[0]

            # Truncated 3-bit CS window (aborted mid-byte): must release MISO & keep 0xC3!
            pads.drive(CS_BIT, 0)
            pads.drive(MOSI_BIT, 1)
            for _ in range(3):
                await Timer(17 * CLK_PERIOD_NS, unit="ns")
                pads.drive(SCLK_BIT, mode.active)
                await Timer(17 * CLK_PERIOD_NS, unit="ns")
                pads.drive(SCLK_BIT, mode.idle)
            await Timer(17 * CLK_PERIOD_NS, unit="ns")
            pads.drive(CS_BIT, 1)
            pads.drive(MOSI_BIT, 0)
            await Timer(24 * CLK_PERIOD_NS, unit="ns")
            await ReadOnly()
            assert int(b.uio_oe.value) == 0x00, (
                f"mode {mode.number} left MISO driven after 3-bit truncated CS"
            )
            await Timer(1, unit="ns")

            # Clean frame 2: MOSI = 0x3C -> must return 0xC3 ^ 0x5A = 0x99!
            w_second = (
                await drive_model_bursts(pads, mode, [[0x3C]], CEILING_SINGLE_BYTE_CYC)
            )[0]
        finally:
            rec.stop()
            pads.stop()

        conv = spi_device.DeviceConversation()
        rep1 = spi.check_burst(
            rec.sclk, rec.mosi, rec.miso, rec.cs, mode, F_CLK_HZ, t0=w_first[0], t1=w_first[1]
        )
        assert rep1.ok and rep1.miso_bytes == conv.exchange_burst([0xC3]) == [0x5A], (
            mode.number,
            rep1,
        )
        assert conv.exchange_burst([0xFF], completed_bits=3) == []
        rep2 = spi.check_burst(
            rec.sclk, rec.mosi, rec.miso, rec.cs, mode, F_CLK_HZ, t0=w_second[0], t1=w_second[1]
        )
        assert rep2.ok and rep2.miso_bytes == conv.exchange_burst([0x3C]) == [0x99], (
            mode.number,
            rep2,
        )


@cocotb.test()
async def test_stop_mid_byte_releases_pins(dut):
    """Stopping an active SPI device mid-byte while MISO is driven (`uio_oe == 0x40`)
    releases `uio_oe` to `0x00` immediately under BOTH:
    1. DR 0027 multi-engine supervisor stop (`Engine 0` writing `ENG_CTRL = 0x00`
       to stop `Engine 1` mid-byte after loading `spi_device_mode0.hex` into
       bank 1 and granting it `PIN_UIO_MASK = 0xF0`), and
    2. Chip-level `rst_n = 0`."""
    mode = spi.MODES[0]
    _, hex_path, _ = mode_paths(0)
    dev_words = parse_hex_image(hex_path)

    # --- 1. DR 0027 Engine 0 stopping Engine 1 mid-byte ---
    sup_src = """
        LDI   R0, 0x10
        WCTL  ENG_CTRL, R0      ; select Engine 1 (cfg_target_eng = 1, stopped)
        LDI   R1, 0xF0
        WCTL  PIN_UIO_MASK, R1  ; grant bus row uio[7:4] to Engine 1
        LDI   R0, 0x12
        WCTL  ENG_CTRL, R0      ; start Engine 1 (eng_run_mask[1] <- 1)
        LDI   R2, 0x01
wait_stop_cmd:
        IN    R3, UI_IN
        AND   R3, R2
        BZ    wait_stop_cmd
        LDI   R0, 0x10
        WCTL  ENG_CTRL, R0      ; stop Engine 1 mid-byte (eng_run_mask[1] <- 0)
spin:
        JMP   spin
"""
    sup_words = asm.assemble_text(sup_src, "<eng0_stop_harness>").words
    _hold_a(dut)
    b = Chip(dut, "_b")
    cocotb.start_soon(Clock(b.clk, CLK_PERIOD_NS, unit="ns").start())
    await load_banked_programs(b, {0: sup_words, 1: dev_words})
    b.ui_in.value = 0x00
    pads = device_board(b, mode)
    pads.start()
    try:
        # Wait for Engine 0 to assign PIN_UIO_MASK and start Engine 1.
        for _ in range(40):
            await RisingEdge(b.clk)
        # Assert CS low and clock 2 bits so Engine 1 actively drives MISO (0x40).
        pads.drive(CS_BIT, 0)
        pads.drive(MOSI_BIT, 1)
        for _ in range(2):
            await Timer(17 * CLK_PERIOD_NS, unit="ns")
            pads.drive(SCLK_BIT, mode.active)
            await Timer(17 * CLK_PERIOD_NS, unit="ns")
            pads.drive(SCLK_BIT, mode.idle)
        await ReadOnly()
        assert int(b.uio_oe.value) == MISO_MASK, (
            f"Engine 1 must be driving MISO (0x40), got 0x{int(b.uio_oe.value):02x}"
        )
        await Timer(1, unit="ns")
        # Command Engine 0 via ui_in[0] = 1 to stop Engine 1 mid-byte (CS still low!).
        b.ui_in.value = 0x01
        for _ in range(12):
            await RisingEdge(b.clk)
        await ReadOnly()
        assert int(b.uio_oe.value) == 0x00, (
            f"DR 0027 ENG_CTRL stop must clear uio_oe to 0x00, got 0x{int(b.uio_oe.value):02x}"
        )
        await Timer(1, unit="ns")
    finally:
        pads.stop()

    # --- 2. Chip-level rst_n = 0 mid-byte ---
    b, pads = await boot_device(dut, dev_words, mode)
    try:
        pads.drive(CS_BIT, 0)
        pads.drive(MOSI_BIT, 1)
        await Timer(20 * CLK_PERIOD_NS, unit="ns")
        await ReadOnly()
        assert int(b.uio_oe.value) == MISO_MASK
        await Timer(1, unit="ns")
        b.rst_n.value = 0
        for _ in range(4):
            await RisingEdge(b.clk)
            await ReadOnly()
            assert int(b.uio_oe.value) == 0x00, "rst_n=0 must release MISO immediately"
        await Timer(1, unit="ns")
    finally:
        pads.stop()


@cocotb.test()
async def test_negative_mutants_rejected(dut):
    """Three deliberately broken firmware variants assembled from
    `spi_device_mode0.asm` must each be rejected on the RTL."""
    mode = spi.MODES[0]
    src_path, hex_path, _ = mode_paths(0)
    source = src_path.read_text(encoding="utf-8")
    committed = parse_hex_image(hex_path)

    # 1. skip_state_xor: fails value-dependent reply check on window 2.
    old, new = MUTANTS["skip_state_xor"]
    m_words = asm.assemble_text(mutate(source, old, new, "skip_state_xor"), "<m1>").words
    assert m_words != committed
    b, pads = await boot_device(dut, m_words, mode)
    t_rec = now_ns()
    rec = BusRecorder(b, mode, t_rec).start()
    try:
        windows = await drive_model_bursts(pads, mode, [[0xA5], [0x3C]], CEILING_SINGLE_BYTE_CYC)
    finally:
        rec.stop()
        pads.stop()
    conv = spi_device.DeviceConversation()
    rep0 = spi.check_burst(rec.sclk, rec.mosi, rec.miso, rec.cs, mode, F_CLK_HZ, *windows[0])
    rep1 = spi.check_burst(rec.sclk, rec.mosi, rec.miso, rec.cs, mode, F_CLK_HZ, *windows[1])
    _ = conv.exchange_burst([0xA5])
    want1 = conv.exchange_burst([0x3C])
    assert rep1.miso_bytes != want1, f"skip_state_xor was not rejected: {rep1.miso_bytes}"

    # 2. skip_mid_frame_wait_cs_hi: illegally drives MISO when booting mid-frame.
    old, new = MUTANTS["skip_mid_frame_wait_cs_hi"]
    m_words = asm.assemble_text(mutate(source, old, new, "skip_mid_frame_wait_cs_hi"), "<m2>").words
    assert m_words != committed
    _hold_a(dut)
    b = Chip(dut, "_b")
    cocotb.start_soon(Clock(b.clk, CLK_PERIOD_NS, unit="ns").start())
    await load_program(b, m_words)
    pads = UioPads(
        b, pulls={CS_BIT: "up", MISO_BIT: "down"}, tie={0: 0, 1: 0, 2: 0, 3: 0}, name="m2"
    )
    pads.drive(CS_BIT, 0)
    pads.drive(MOSI_BIT, 1)
    pads.drive(SCLK_BIT, mode.idle)
    pads.start()
    drove_mid_frame = False
    try:
        for _ in range(30):
            await RisingEdge(b.clk)
            await ReadOnly()
            if int(b.uio_oe.value) != 0x00:
                drove_mid_frame = True
                break
        await Timer(1, unit="ns")
    finally:
        pads.stop()
    assert drove_mid_frame, "skip_mid_frame_wait_cs_hi mutant was not caught driving mid-frame"

    # 3. stuck_miso_driver_on_release: rejected by check_device_miso_tristate.
    old, new = MUTANTS["stuck_miso_driver_on_release"]
    m_words = asm.assemble_text(
        mutate(source, old, new, "stuck_miso_driver_on_release"), "<m3>"
    ).words
    assert m_words != committed
    b, pads = await boot_device(dut, m_words, mode)
    t_rec = now_ns()
    rec = BusRecorder(b, mode, t_rec).start()
    try:
        await drive_model_bursts(pads, mode, [[0xA5]], CEILING_SINGLE_BYTE_CYC)
        t_done = now_ns()
    finally:
        rec.stop()
        pads.stop()
    errs = spi_device.check_device_miso_tristate(
        rec.cs, rec.uio_oe_events, miso_bit=MISO_BIT, max_release_ns=MAX_RELEASE_NS,
        t0=t_rec, t1=t_done,
    )
    assert errs, "stuck_miso_driver_on_release mutant was not rejected by tri-state checker"


@cocotb.test()
async def test_two_chip_conversation_all_modes(dut):
    """Two-ended RTL test across all four SPI modes: Chip A runs our bus-row
    SPI controller (`gen_spi_modes.build_bus_controller` at 34 cycles/bit)
    sending changing bytes across five CS windows, wired directly to Chip B
    running committed `spi_device_mode{0..3}.hex` on `uio[4..7]`."""
    for mode in spi.MODES:
        _, ctl_src = gen_spi_modes.build_bus_controller(
            mode.cpol, mode.cpha, cycles_per_bit=CEILING_SINGLE_BYTE_CYC
        )
        ctl_words = asm.assemble_text(ctl_src, f"<bus_ctl_mode{mode.number}>").words
        _, dev_hex, _ = mode_paths(mode.number)
        dev_words = parse_hex_image(dev_hex)

        a, b = Chip(dut, "_a"), Chip(dut, "_b")
        cocotb.start_soon(Clock(a.clk, CLK_PERIOD_NS, unit="ns").start())
        cocotb.start_soon(Clock(b.clk, CLK_PERIOD_NS, unit="ns").start())

        # Hold A in reset with pull-up bus idle on B while B boots first.
        a.rst_n.value = 0
        a.ena.value = 1
        a.ui_in.value = 0
        a.uio_in.value = CS_MASK | (mode.idle << SCLK_BIT)
        b.uio_in.value = CS_MASK | (mode.idle << SCLK_BIT)
        await load_program(b, dev_words)
        b.uio_in.value = CS_MASK | (mode.idle << SCLK_BIT)
        for _ in range(28):
            await RisingEdge(b.clk)

        # Now load Chip A while holding B's uio_in at idle (CS=1, SCLK=CPOL).
        await load_program(a, ctl_words)

        cs_sig = Signal(1, "cs")
        mosi_sig = Signal(0, "mosi")
        miso_sig = Signal(0, "miso")
        sclk_sig = Signal(mode.idle, "sclk")
        t_start = now_ns()
        oe_b_events: list[tuple[float, int]] = [(t_start, 0x00)]
        windows: list[tuple[float, float]] = []
        echoes: list[int] = []
        contentions: list[str] = []

        async def wire_bus():
            nonlocal windows, echoes
            last = (1, 0, 0, mode.idle, 0)
            fall_t: float | None = None
            last_uo_a = 0
            await ReadWrite()
            while True:
                oe_a = int(a.uio_oe.value)
                oe_b = int(b.uio_oe.value)
                out_a = int(a.uio_out.value)
                out_b = int(b.uio_out.value)
                if oe_a & oe_b:
                    contentions.append(
                        f"t={now_ns()}ns: uio_oe_a=0x{oe_a:02x} & uio_oe_b=0x{oe_b:02x}"
                    )
                # Resolve each bus-row wire with bench pull-ups on CS, pull-down on MISO,
                # and CPOL bias on SCLK while undriven.
                defaults = {CS_BIT: 1, MOSI_BIT: 0, MISO_BIT: 0, SCLK_BIT: mode.idle}
                wire = 0
                cur_bits = []
                for bit in (CS_BIT, MOSI_BIT, MISO_BIT, SCLK_BIT):
                    if (oe_a >> bit) & 1:
                        v = (out_a >> bit) & 1
                    elif (oe_b >> bit) & 1:
                        v = (out_b >> bit) & 1
                    else:
                        v = defaults[bit]
                    wire |= v << bit
                    cur_bits.append(v)
                a.uio_in.value = wire
                b.uio_in.value = wire

                t = max(now_ns(), t_start)
                cur = (cur_bits[0], cur_bits[1], cur_bits[2], cur_bits[3], oe_b)
                if cur[0] != last[0]:
                    cs_sig.add(t, cur[0])
                    if cur[0] == 0:
                        fall_t = t
                    elif fall_t is not None:
                        windows.append((fall_t, t))
                        fall_t = None
                if cur[1] != last[1]:
                    mosi_sig.add(t, cur[1])
                if cur[2] != last[2]:
                    miso_sig.add(t, cur[2])
                if cur[3] != last[3]:
                    sclk_sig.add(t, cur[3])
                if cur[4] != last[4]:
                    oe_b_events.append((t, cur[4]))
                last = cur

                uo_a = int(a.uo_out.value)
                if uo_a != last_uo_a:
                    last_uo_a = uo_a
                    echoes.append(uo_a)

                await First(
                    ValueChange(a.uio_out),
                    ValueChange(a.uio_oe),
                    ValueChange(a.uo_out),
                    ValueChange(b.uio_out),
                    ValueChange(b.uio_oe),
                )
                await ReadWrite()

        bus_task = cocotb.start_soon(wire_bus())
        grid = CycleGridRecorder(a, mode).start()
        try:
            for _ in range(4500):
                await RisingEdge(a.clk)
                if len(windows) >= 5 and len(echoes) >= 5 and int(b.uio_oe.value) == 0:
                    break
            await Timer(28 * CLK_PERIOD_NS, unit="ns")
            t_end = now_ns()
        finally:
            grid.stop()
            bus_task.kill()

        assert not contentions, f"mode {mode.number} pad contention: {contentions}"
        assert len(windows) >= 5, f"mode {mode.number}: saw only {len(windows)} CS windows"
        assert len(grid.windows) >= 5, f"mode {mode.number}: saw only {len(grid.windows)} grid CS windows"
        assert len(echoes) >= 5, f"mode {mode.number}: saw only {len(echoes)} uo_out echoes"

        conv = spi_device.DeviceConversation()
        half = min_setup_hold_cycles(CEILING_SINGLE_BYTE_CYC)
        want_tx = 0xA5
        want_echoes: list[int] = []
        for (w0, w1), g_win in zip(windows[:5], grid.windows[:5]):
            rep = spi.check_burst(
                sclk_sig, mosi_sig, miso_sig, cs_sig, mode, F_CLK_HZ, t0=w0, t1=w1
            )
            assert rep.ok, f"mode {mode.number} two-chip violations: {rep.violations}"
            assert rep.mosi_bytes == [want_tx], (mode.number, rep.mosi_bytes, want_tx)
            exp_miso = conv.exchange_burst(rep.mosi_bytes)
            assert rep.miso_bytes == exp_miso, (mode.number, rep.miso_bytes, exp_miso)
            want_echoes.append(exp_miso[0])
            timing = grade_mosi_timing(grid.sclk_pin, grid.mosi_pin, mode, g_win, half)
            assert timing.ok, f"mode {mode.number} two-chip MOSI timing: {timing.violations}"
            want_tx = (want_tx + 0x37) & 0xFF

        assert echoes[:5] == want_echoes, (
            f"mode {mode.number}: Chip A uo_out echoes {echoes[:5]} != {want_echoes}"
        )
        tristate_errs = spi_device.check_device_miso_tristate(
            cs_sig, oe_b_events, miso_bit=MISO_BIT, max_release_ns=MAX_RELEASE_NS,
            t0=t_start, t1=t_end,
        )
        assert not tristate_errs, f"mode {mode.number} two-chip tri-state: {tristate_errs}"
