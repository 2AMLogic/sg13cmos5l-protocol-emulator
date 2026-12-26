"""Two-chip I2C controller-against-target RTL bench (issue #986, #876 follow-up).

Runs our committed I2C controller images (`firmware/build/i2c_{fast,std}_sr_poll.hex`
and `firmware/build/i2c_{fast,std}_sr.hex`, plus single-literal payload/address
variants emitted through `firmware/tools/gen_i2c_sr.py` in memory) on
`u_controller` (`uio[2]` = SCL, `uio[3]` = SDA) against the unmodified committed
target image (`firmware/build/i2c_target.hex`, 183 words, running forever) on
`u_target` (`uio[6]` = SCL, `uio[7]` = SDA) across a shared pulled-up open-drain
two-wire bus (`verification/duts/i2c_pair_top.v`).

What is verified on two independent RTL chip instances
------------------------------------------------------
1. **Unstretched write + repeated-START read, both speed grades (`Fast` and
   `Standard`)**: `i2c_{fast,std}_sr_poll.hex` writes `0x5A` to `0x50`, issues a
   repeated START, reads back `~0x5A = 0xA5` from `i2c_target.hex`, NACKs the
   9th read clock, STOPs, and publishes `0xA5` on `uo_out_ctl`. The shared
   open-drain bus waveform (`scl_line`, `sda_line`) is graded directly by the
   independent UM10204 Table 10 checker `reference_models/i2c.py::check_transfer`,
   and cross-checked against the ISA co-simulation `i2c_target_cosim.py`.
2. **Stretched read (`bit 7 = 1` convert command `0xDA -> ~0xDA = 0x25`), both
   speed grades and under asynchronous board clocks (`phase = 5 ns`, `+5,000 ppm`
   target period offset)**: `u_target` holds `SCL` low after the `0xA1`
   read-address ACK (`>= 513` target cycles measured directly on `uio_oe_tgt[6]`,
   plus the controller's actual `SCL` wait time measured on the wire),
   `check_transfer` grades the transfer conformant with `stretched_clocks == 1`,
   and `u_controller` still reads and publishes `0x25` on `uo_out_ctl`.
3. **Negative controls**:
   - Non-polling `i2c_{fast,std}_sr` passes unstretched (`0x5A -> 0xA5`) and
     **fails** the stretched `0xDA` read (target stretches `SCL`, non-polling
     controller clocks over the held-low `SCL`, `uo_out_ctl != 0x25`, and
     `check_transfer` rejects the waveform).
   - Foreign address `0x23` is NACKed on every byte (`acks == [False, False,
     False, False]`), `uo_out_ctl == 0xFF`, and `u_target` preserves its stored
     register value (`PM_ADDR == 0xDA` immediately after the foreign transaction).
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
import sys
from pathlib import Path
from typing import Optional

import cocotb
from cocotb.clock import Clock
from cocotb.handle import Force, Release
from cocotb.types import LogicArray
from cocotb.triggers import ClockCycles, First, ReadOnly, RisingEdge, Timer, ValueChange
from cocotb.utils import get_sim_time

try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))
VERIFICATION_DIR = REPO_ROOT / "verification"
for _p in (str(VERIFICATION_DIR), str(REPO_ROOT / "firmware" / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import asm  # noqa: E402
import gen_i2c_sr  # noqa: E402
import i2c_target_cosim as cosim  # noqa: E402
from reference_models.i2c import I2cReport, check_transfer  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402
from uio_pads import _bits, resolve_pin  # noqa: E402

CLK_PERIOD_NS = 20.0

CTL_SCL_BIT, CTL_SDA_BIT = 2, 3
CTL_MASK = (1 << CTL_SCL_BIT) | (1 << CTL_SDA_BIT)  # 0x0C

TGT_SCL_BIT, TGT_SDA_BIT = 6, 7
TGT_MASK = (1 << TGT_SCL_BIT) | (1 << TGT_SDA_BIT)  # 0xC0

ADDRESS = 0x50
DEFAULT_PAYLOAD = 0x5A
CONVERT_PAYLOAD = 0xDA
FOREIGN_ADDRESS = 0x23

STRETCH_CYCLES = 513
STRETCH_MIN_WAIT_NS = {True: 8_000.0, False: 4_500.0}


async def serial_load_chip(clk, rst_n, ena, ui_in, words: list[int]) -> None:
    """DR 0001 serial load over a chip instance's dedicated control/input pins
    without perturbing the shared `uio` bus."""
    assert 0 < len(words) <= 256
    ena.value = 1
    ui_in.value = 0x80  # MODE=1, serial_in=0, bank 0
    rst_n.value = 0
    await ClockCycles(clk, 10)
    rst_n.value = 1
    await RisingEdge(clk)  # mode-sampling edge
    for word in words:
        for bit in range(15, -1, -1):
            ui_in.value = 0x80 | ((word >> bit) & 1)
            await RisingEdge(clk)
    ui_in.value = 0x00  # drop MODE -> enter run_phase (edge 0)
    await RisingEdge(clk)


@dataclass
class PadAudit:
    oe_seen: int = 0
    drove_low: int = 0
    drove_high: int = 0
    drove_unknown: int = 0
    oe_unknown: int = 0


class PairBusMonitor:
    """1-ps event monitor over `i2c_pair_top`'s shared open-drain lines and
    both chips' `uio_oe`/`uio_out` pad signals."""

    def __init__(self, dut):
        self.dut = dut
        self.scl = Signal(1, "scl")
        self.sda = Signal(1, "sda")
        self.ctl_pads = PadAudit()
        self.tgt_pads = PadAudit()
        self.contention_times: list[float] = []
        self.bad_bus_levels: list[tuple[float, str, str]] = []
        self.tgt_scl_pull_ns: float = 0.0
        self.ctl_stretch_wait_ns: float = 0.0
        self._tgt_scl_t0: Optional[float] = None
        self._wait_t0: Optional[float] = None
        self._prev_ctl_scl_low: bool = False
        self._task = None

    def start(self) -> "PairBusMonitor":
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    @staticmethod
    def _audit_chip(audit: PadAudit, oe_bits: str, out_bits: str) -> None:
        for pin in range(8):
            o = oe_bits[7 - pin]
            v = out_bits[7 - pin]
            if o == "1":
                audit.oe_seen |= 1 << pin
                if v == "0":
                    audit.drove_low |= 1 << pin
                elif v == "1":
                    audit.drove_high |= 1 << pin
                else:
                    audit.drove_unknown |= 1 << pin
            elif o != "0":
                audit.oe_unknown |= 1 << pin

    async def _run(self) -> None:
        dut = self.dut
        await ReadOnly()
        self._sample()
        while True:
            await First(
                ValueChange(dut.scl_line),
                ValueChange(dut.sda_line),
                ValueChange(dut.uio_oe_ctl),
                ValueChange(dut.uio_out_ctl),
                ValueChange(dut.uio_oe_tgt),
                ValueChange(dut.uio_out_tgt),
                ValueChange(dut.bus_contention),
            )
            await ReadOnly()
            self._sample()

    def _sample(self) -> None:
        dut = self.dut
        t = round(float(get_sim_time("ns")), 3)
        oe_c, out_c = _bits(dut.uio_oe_ctl.value), _bits(dut.uio_out_ctl.value)
        oe_t, out_t = _bits(dut.uio_oe_tgt.value), _bits(dut.uio_out_tgt.value)
        self._audit_chip(self.ctl_pads, oe_c, out_c)
        self._audit_chip(self.tgt_pads, oe_t, out_t)

        if str(dut.bus_contention.value) == "1":
            self.contention_times.append(t)

        scl_s = str(dut.scl_line.value).lower()
        sda_s = str(dut.sda_line.value).lower()
        if scl_s not in ("0", "1") or sda_s not in ("0", "1"):
            self.bad_bus_levels.append((t, scl_s, sda_s))
            return

        scl_v, sda_v = int(scl_s), int(sda_s)
        self.scl.add(t, scl_v)
        self.sda.add(t, sda_v)

        tgt_scl_low = oe_t[7 - TGT_SCL_BIT] == "1" and out_t[7 - TGT_SCL_BIT] == "0"
        if tgt_scl_low and self._tgt_scl_t0 is None:
            self._tgt_scl_t0 = t
        elif not tgt_scl_low and self._tgt_scl_t0 is not None:
            self.tgt_scl_pull_ns = max(self.tgt_scl_pull_ns, round(t - self._tgt_scl_t0, 3))
            self._tgt_scl_t0 = None

        ctl_scl_low = oe_c[7 - CTL_SCL_BIT] == "1" and out_c[7 - CTL_SCL_BIT] == "0"
        if self._prev_ctl_scl_low and not ctl_scl_low and scl_v == 0:
            self._wait_t0 = t
        elif self._wait_t0 is not None and (scl_v == 1 or ctl_scl_low):
            self.ctl_stretch_wait_ns = max(
                self.ctl_stretch_wait_ns, round(t - self._wait_t0, 3)
            )
            self._wait_t0 = None
        self._prev_ctl_scl_low = ctl_scl_low


def assert_pair_open_drain(
    mon: PairBusMonitor,
    tag: str,
    *,
    target_drove_sda: bool = True,
    target_stretched: bool = False,
) -> None:
    for chip, pads in (("controller", mon.ctl_pads), ("target", mon.tgt_pads)):
        assert pads.oe_unknown == 0, f"{tag}: {chip} uio_oe unknown 0x{pads.oe_unknown:02x}"
        assert pads.drove_unknown == 0, f"{tag}: {chip} drove X/Z on 0x{pads.drove_unknown:02x}"
        assert pads.drove_high == 0, f"{tag}: {chip} drove HIGH on 0x{pads.drove_high:02x}"
    assert not mon.contention_times, f"{tag}: bus contention at {mon.contention_times[:4]}"
    assert not mon.bad_bus_levels, f"{tag}: X/Z on I2C lines: {mon.bad_bus_levels[:4]}"

    c = mon.ctl_pads
    assert c.oe_seen == CTL_MASK and c.drove_low == CTL_MASK, (
        f"{tag}: controller drove oe=0x{c.oe_seen:02x} low=0x{c.drove_low:02x}, want 0x{CTL_MASK:02x}"
    )

    t = mon.tgt_pads
    assert (t.oe_seen & ~TGT_MASK) == 0, (
        f"{tag}: target enabled non-bus-row pins 0x{t.oe_seen:02x}"
    )
    want_tgt = (
        TGT_MASK
        if target_stretched
        else ((1 << TGT_SDA_BIT) if target_drove_sda else 0)
    )
    assert t.drove_low == want_tgt, (
        f"{tag}: target pulled 0x{t.drove_low:02x} low, expected 0x{want_tgt:02x}"
    )


def controller_run_cycles(mode: str, *, stretched: bool = False) -> int:
    p = gen_i2c_sr.MODES[mode]
    base = 40 * (p["L"] + p["H"] + 10) + 2 * (p["SUSTA"] + p["HD"] + p["SUSTO"]) + 1000
    return base + (STRETCH_CYCLES + 200 if stretched else 0)


async def boot_target_once(dut) -> None:
    """Reset both chips, serially load `i2c_target.hex` onto `u_target`, and
    give it 20 cycles to execute its `UIO_OD = 0xC0` setup and reach `free:`."""
    dut.rst_n_ctl.value = 0
    dut.ena_ctl.value = 1
    dut.ui_in_ctl.value = 0x80

    dut.rst_n_tgt.value = 0
    dut.ena_tgt.value = 1
    dut.ui_in_tgt.value = 0x80

    await serial_load_chip(
        dut.clk_tgt, dut.rst_n_tgt, dut.ena_tgt, dut.ui_in_tgt, cosim.target_words()
    )
    await ClockCycles(dut.clk_tgt, 20)
    await ReadOnly()
    assert int(dut.uio_oe_tgt.value) == 0x00
    assert int(dut.scl_line.value) == 1 and int(dut.sda_line.value) == 1
    await Timer(1, unit="ns")


async def run_controller_transaction(
    dut,
    mode: str,
    ctl_words: list[int],
    *,
    stretched: bool = False,
) -> tuple[PairBusMonitor, int, Optional[I2cReport], Optional[str]]:
    """Load `ctl_words` onto `u_controller` while `u_target` stays live on the
    shared open-drain bus, run until `u_controller` halts, and grade the wire
    waveform with `check_transfer`."""
    await serial_load_chip(
        dut.clk_ctl, dut.rst_n_ctl, dut.ena_ctl, dut.ui_in_ctl, ctl_words
    )
    await ReadOnly()
    assert int(dut.uio_oe_ctl.value) == 0x00, (
        f"u_controller enabled uio_oe=0x{int(dut.uio_oe_ctl.value):02x} during load"
    )
    await Timer(1, unit="ns")

    mon = PairBusMonitor(dut).start()
    await ClockCycles(dut.clk_ctl, controller_run_cycles(mode, stretched=stretched))
    await ReadOnly()
    uo_ctl = int(dut.uo_out_ctl.value)
    assert int(dut.u_controller.u_core.halted.value) == 1, "u_controller did not reach HALT"
    assert int(dut.scl_line.value) == 1 and int(dut.sda_line.value) == 1, (
        "shared I2C bus did not return to idle high after STOP"
    )
    mon.stop()
    await Timer(1, unit="ns")

    report: Optional[I2cReport] = None
    err: Optional[str] = None
    try:
        report = check_transfer(mon.scl, mon.sda, fast_mode=(mode == "fast"))
    except ValueError as exc:
        err = str(exc)
    return mon, uo_ctl, report, err


# =======================================================================
# Cocotb tests
# =======================================================================


@cocotb.test()
async def test_four_state_pair_resolution(dut):
    """Compare both wires and definite contention to the pad model from each side."""
    ctl = (dut.uio_oe_ctl, dut.uio_out_ctl, CTL_MASK)
    tgt = (dut.uio_oe_tgt, dut.uio_out_tgt, TGT_MASK)
    try:
        for chip, peer in ((ctl, tgt), (tgt, ctl)):
            oe_bus, out_bus, mask = chip
            peer_oe, peer_out, peer_mask = peer
            for ext, oe, out in product((None, 0, 1), "01xz", "01xz"):
                peer_oe.value = Force(peer_mask if ext is not None else 0)
                peer_out.value = Force(peer_mask if ext == 1 else 0)
                oe_bus.value = Force(LogicArray(format(mask, "08b").replace("1", oe)))
                out_bus.value = Force(LogicArray(format(mask, "08b").replace("1", out)))
                await Timer(1, unit="ns")

                level, fight = resolve_pin(oe, out, ext, "up")
                observed = (str(dut.scl_line.value).lower(), str(dut.sda_line.value).lower(),
                            int(dut.bus_contention.value))
                assert observed == (level, level, fight), (mask, oe, out, ext, observed)
                if oe == "1" and out in "xz":
                    monitor = PairBusMonitor(dut)
                    monitor._sample()
                    pads = monitor.ctl_pads if chip is ctl else monitor.tgt_pads
                    assert pads.drove_unknown == mask
    finally:
        for oe_bus, out_bus, _ in (ctl, tgt):
            oe_bus.value = Release()
            out_bus.value = Release()
        await Timer(1, unit="ns")


@cocotb.test()
async def test_committed_images_and_variants_fresh(dut):
    """Committed target and controller `.asm` / `.hex` / `.cycles.txt` artifacts
    are fresh against `asm.py` and `gen_i2c_sr.py`, and the bit-7 stretching
    payload variant moves strictly the single `LDI R0, ~payload` word."""
    tgt_prog = asm.assemble_file(REPO_ROOT / "firmware" / "asm" / "i2c_target.asm")
    assert not asm.check_against(tgt_prog, REPO_ROOT / "firmware" / "build")
    assert [(s.name, s.cycles) for s in tgt_prog.sections] == [
        ("target_stretch", STRETCH_CYCLES)
    ]

    for mode in ("fast", "std"):
        for poll in (True, False):
            stem = f"i2c_{mode}_sr" + ("_poll" if poll else "")
            src_path = REPO_ROOT / "firmware" / "asm" / f"{stem}.asm"
            name, regen, _sites = gen_i2c_sr.build(mode, poll)
            assert name == stem and regen == src_path.read_text(encoding="utf-8")
            prog = asm.assemble_file(src_path)
            assert not asm.check_against(prog, REPO_ROOT / "firmware" / "build")

            base = cosim.controller_words(mode, poll=poll, payload=DEFAULT_PAYLOAD)
            conv = cosim.controller_words(mode, poll=poll, payload=CONVERT_PAYLOAD)
            moved = [i for i, (a, b) in enumerate(zip(base, conv)) if a != b]
            assert len(moved) == 1 and base[moved[0]] == 0x10A5 and conv[moved[0]] == 0x1025


@cocotb.test()
async def test_two_chip_unstretched_both_grades(dut):
    """Both speed grades (`Fast` and `Standard`): unmodified
    `i2c_{fast,std}_sr_poll.hex` on `u_controller` and unmodified
    `i2c_target.hex` on `u_target` exchange write `0x5A` + repeated-START read
    `~0x5A = 0xA5`, graded by `check_transfer` and matching the ISA co-sim."""
    clk_c = Clock(dut.clk_ctl, CLK_PERIOD_NS, unit="ns")
    clk_t = Clock(dut.clk_tgt, CLK_PERIOD_NS, unit="ns")
    t_c = cocotb.start_soon(clk_c.start())
    t_t = cocotb.start_soon(clk_t.start())

    await boot_target_once(dut)

    for mode in ("fast", "std"):
        tag = f"two-chip unstretched {mode}"
        words = cosim.controller_words(mode, poll=True, payload=DEFAULT_PAYLOAD)
        mon, uo_ctl, report, err = await run_controller_transaction(
            dut, mode, words, stretched=False
        )
        assert err is None and report is not None, f"{tag}: decode failed: {err}"
        dut._log.info(
            f"{tag}: {report} uo_out_ctl=0x{uo_ctl:02X} "
            f"meas={ {k: round(v, 1) for k, v in report.measurements.items()} }"
        )
        assert report.ok, f"{tag}: {report}"
        assert (
            report.address,
            report.read_bit,
            report.data_bytes,
            report.acks,
            report.stretched_clocks,
        ) == (ADDRESS, 0, [0x5A, 0xA1, 0xA5], [True, True, True, False], 0)
        assert uo_ctl == 0xA5, f"{tag}: uo_out_ctl=0x{uo_ctl:02X}, want 0xA5"
        assert mon.tgt_scl_pull_ns == 0.0
        assert_pair_open_drain(mon, tag, target_drove_sda=True, target_stretched=False)

        isa_res = cosim.cosim_two_chip(mode, poll=True, payload=DEFAULT_PAYLOAD)
        assert isa_res.uo_out == uo_ctl == 0xA5
        assert isa_res.report is not None and isa_res.report.data_bytes == report.data_bytes

    t_c.cancel()
    t_t.cancel()
    await Timer(2, unit="ns")


@cocotb.test()
async def test_two_chip_stretched_read_both_grades_and_async_clocks(dut):
    """Both speed grades (`Fast` and `Standard`) plus an asynchronous board
    clock setup (`5 ns` phase offset, `+5,000 ppm` target period): writing
    convert byte `0xDA` (`bit 7 = 1`) makes `u_target` hold `SCL` low `>= 513`
    target cycles after the `0xA1` ACK, `u_controller` polls `SCL` and waits,
    `check_transfer` passes with `stretched_clocks == 1`, and `uo_out_ctl`
    publishes `~0xDA = 0x25`."""
    # 1. Synchronous clocks, both speed grades, continuous target operation.
    t_c = cocotb.start_soon(Clock(dut.clk_ctl, CLK_PERIOD_NS, unit="ns").start())
    t_t = cocotb.start_soon(Clock(dut.clk_tgt, CLK_PERIOD_NS, unit="ns").start())

    await boot_target_once(dut)

    for mode in ("fast", "std"):
        tag = f"two-chip stretched {mode}"
        fast_mode = mode == "fast"
        words = cosim.controller_words(mode, poll=True, payload=CONVERT_PAYLOAD)
        mon, uo_ctl, report, err = await run_controller_transaction(
            dut, mode, words, stretched=True
        )
        assert err is None and report is not None, f"{tag}: decode failed: {err}"
        dut._log.info(
            f"{tag}: {report} uo_out_ctl=0x{uo_ctl:02X} "
            f"tgt_scl_pull_ns={mon.tgt_scl_pull_ns} "
            f"ctl_wait_ns={mon.ctl_stretch_wait_ns}"
        )
        assert report.ok, f"{tag}: {report}"
        assert (
            report.address,
            report.read_bit,
            report.data_bytes,
            report.acks,
            report.stretched_clocks,
        ) == (ADDRESS, 0, [0xDA, 0xA1, 0x25], [True, True, True, False], 1)
        assert uo_ctl == 0x25, f"{tag}: uo_out_ctl=0x{uo_ctl:02X}, want 0x25"
        assert mon.tgt_scl_pull_ns >= STRETCH_CYCLES * CLK_PERIOD_NS, (
            f"{tag}: target held SCL low {mon.tgt_scl_pull_ns} ns "
            f"(< {STRETCH_CYCLES * CLK_PERIOD_NS} ns)"
        )
        assert mon.ctl_stretch_wait_ns >= STRETCH_MIN_WAIT_NS[fast_mode], (
            f"{tag}: controller waited {mon.ctl_stretch_wait_ns} ns "
            f"(< {STRETCH_MIN_WAIT_NS[fast_mode]} ns)"
        )
        assert_pair_open_drain(mon, tag, target_drove_sda=True, target_stretched=True)

    t_c.cancel()
    t_t.cancel()
    await Timer(5, unit="ns")

    # 2. Asynchronous two-board clocks: clk_tgt delayed by 5 ns and 5,000 ppm slower.
    tgt_period_ns = round(CLK_PERIOD_NS * 1.005, 3)  # 20.100 ns
    dut.clk_ctl.value = 0
    dut.clk_tgt.value = 0
    t_c2 = cocotb.start_soon(Clock(dut.clk_ctl, CLK_PERIOD_NS, unit="ns").start())

    async def _start_shifted_tgt():
        await Timer(5, unit="ns")
        await Clock(dut.clk_tgt, tgt_period_ns, unit="ns").start()

    t_t2 = cocotb.start_soon(_start_shifted_tgt())
    await Timer(10, unit="ns")

    await boot_target_once(dut)
    words_fast = cosim.controller_words("fast", poll=True, payload=CONVERT_PAYLOAD)
    mon_a, uo_a, rep_a, err_a = await run_controller_transaction(
        dut, "fast", words_fast, stretched=True
    )
    assert err_a is None and rep_a is not None and rep_a.ok, f"async fast: {err_a} {rep_a}"
    assert rep_a.data_bytes == [0xDA, 0xA1, 0x25] and rep_a.stretched_clocks == 1
    assert uo_a == 0x25
    assert mon_a.tgt_scl_pull_ns >= STRETCH_CYCLES * tgt_period_ns
    assert mon_a.ctl_stretch_wait_ns >= STRETCH_MIN_WAIT_NS[True]
    assert_pair_open_drain(mon_a, "two-chip stretched async fast", target_stretched=True)
    dut._log.info(
        f"two-chip stretched async fast (+5000 ppm, +5 ns): uo_out_ctl=0x{uo_a:02X} "
        f"tgt_scl_pull_ns={mon_a.tgt_scl_pull_ns} ctl_wait_ns={mon_a.ctl_stretch_wait_ns}"
    )

    t_c2.cancel()
    t_t2.cancel()
    await Timer(2, unit="ns")


@cocotb.test()
async def test_two_chip_negative_controls(dut):
    """Negative controls on the two-chip bus:
    1. Non-polling `i2c_fast_sr.hex` passes unstretched (`0x5A -> 0xA5`), proving
       it interoperates when no stretch occurs, then both non-polling
       `i2c_{fast,std}_sr` convert (`0xDA`) runs fail when `u_target` stretches
       `SCL` for 513 cycles.
    2. Foreign address `0x23` is NACKed on every byte (`uo_out_ctl == 0xFF`) and
       does not overwrite `u_target`'s stored `0xDA` register."""
    t_c = cocotb.start_soon(Clock(dut.clk_ctl, CLK_PERIOD_NS, unit="ns").start())
    t_t = cocotb.start_soon(Clock(dut.clk_tgt, CLK_PERIOD_NS, unit="ns").start())

    await boot_target_once(dut)

    # 1. Seed 0xDA cleanly, then verify foreign address 0x23 NACKs every byte
    #    (uo_out_ctl == 0xFF, target silent) and preserves u_target's 0xDA register.
    mon_seed, uo_seed, rep_seed, err_seed = await run_controller_transaction(
        dut,
        "fast",
        cosim.controller_words("fast", poll=True, payload=CONVERT_PAYLOAD),
        stretched=True,
    )
    assert err_seed is None and rep_seed is not None and rep_seed.ok and uo_seed == 0x25
    assert int(dut.u_target.u_core.pm_addr_r.value) == CONVERT_PAYLOAD
    assert_pair_open_drain(mon_seed, "seed 0xDA before NACK check", target_stretched=True)

    mon_nack, uo_nack, rep_nack, err_nack = await run_controller_transaction(
        dut,
        "fast",
        cosim.controller_words(
            "fast", poll=True, payload=0x11, address=FOREIGN_ADDRESS
        ),
        stretched=False,
    )
    assert err_nack is None and rep_nack is not None and rep_nack.ok
    assert rep_nack.address == FOREIGN_ADDRESS
    assert rep_nack.acks == [False, False, False, False]
    assert uo_nack == 0xFF
    assert_pair_open_drain(
        mon_nack, "negative foreign address 0x23", target_drove_sda=False
    )

    stored = int(dut.u_target.u_core.pm_addr_r.value)
    assert stored == CONVERT_PAYLOAD, f"foreign write changed target PM_ADDR to 0x{stored:02X}"
    dut._log.info(f"After foreign-address NACKs, target PM_ADDR=0x{stored:02X}")

    # 2a. Control for the stretch negative control: non-polling i2c_fast_sr passes unstretched.
    mon_ok, uo_ok, rep_ok, err_ok = await run_controller_transaction(
        dut,
        "fast",
        cosim.controller_words("fast", poll=False, payload=DEFAULT_PAYLOAD),
        stretched=False,
    )
    assert err_ok is None and rep_ok is not None and rep_ok.ok
    assert uo_ok == 0xA5 and rep_ok.data_bytes == [0x5A, 0xA1, 0xA5]
    assert_pair_open_drain(mon_ok, "non-polling unstretched control", target_stretched=False)

    # 2b. Non-polling i2c_{fast,std}_sr against stretched convert read MUST fail.
    #     Re-boot u_target cleanly before each run because losing clocks during a
    #     stretched read leaves an unclocked I2C target mid-byte (standard I2C).
    for mode in ("fast", "std"):
        await boot_target_once(dut)
        tag = f"negative non-polling {mode}_sr vs stretch"
        mon_bad, uo_bad, rep_bad, err_bad = await run_controller_transaction(
            dut,
            mode,
            cosim.controller_words(mode, poll=False, payload=CONVERT_PAYLOAD),
            stretched=True,
        )
        assert mon_bad.tgt_scl_pull_ns >= STRETCH_CYCLES * CLK_PERIOD_NS, (
            f"{tag}: target did not stretch SCL ({mon_bad.tgt_scl_pull_ns} ns)"
        )
        bus_failed = (
            err_bad is not None
            or rep_bad is None
            or not rep_bad.ok
            or rep_bad.data_bytes != [0xDA, 0xA1, 0x25]
        )
        dut._log.info(
            f"{tag}: uo_out_ctl=0x{uo_bad:02X} err={err_bad!r} rep={rep_bad!r} "
            f"tgt_scl_pull_ns={mon_bad.tgt_scl_pull_ns}"
        )
        assert uo_bad != 0x25, f"NEGATIVE CONTROL FAILED TO FAIL ({tag}): uo_out_ctl=0x25"
        assert bus_failed, f"NEGATIVE CONTROL FAILED TO FAIL ({tag}): {rep_bad}"
        assert_pair_open_drain(mon_bad, tag, target_stretched=True)

    t_c.cancel()
    t_t.cancel()
    await Timer(2, unit="ns")
