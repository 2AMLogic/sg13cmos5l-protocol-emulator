"""DUT-facing PS/2 host firmware bench (issue #903, epic #888; pairs with
`firmware/asm/ps2_device.asm` on the frozen DR 0017 16-opcode ISA).

The claim: the committed program `firmware/asm/ps2_host.asm` (image
`firmware/build/ps2_host.hex`), loaded over the real serial load-phase pins
onto the real top and run by the ISA core, behaves as a compliant PS/2 host on
an open-drain, pulled-up two-wire bus (`CLK = uio[2]`, `DATA = uio[3]`,
`UIO_OD = 0x0C`) and holds an ongoing, verified multi-byte conversation both
against an independent spec-derived device model and against a second
`tt_um_2amlogic_protocol_emulator` chip running unmodified
`firmware/build/ps2_device.hex`.

Three verification layers
-------------------------
1. **Independent device model (`IndependentDevice` on `UioPads`)**:
   Spec-derived timing from Adam Chapweske's "The PS/2 Mouse/Keyboard Protocol"
   (1999) chosen independently of both `.asm` files (34 us CLK low, 44 us CLK
   high, 14 us data setup, 12 us ACK setup, 75 us RTS response, 65 us reply
   hold-off). Exercises:
   - 8 consecutive rounds of fresh, changing conversation bytes (never `0xFE`),
     each echoed, verified, and published on `uo_out`;
   - `0xAA` startup BAT byte and `0xFE` resend reply handling (`uo_out` flags
     `0xFE`, host re-inhibits `>= 100 us` and resends the unverified byte,
     then advances once echoed);
   - missing-reply timeout recovery (device stays silent after ACK; host times
     out cleanly without hanging, flags `0xFE`, re-inhibits, and recovers);
   - mid-frame start (`ps2_host.asm` boots while the device is mid-frame on
     clock 4; host's `>= 100 us` CLK inhibit aborts the frame, device releases
     DATA, and the multi-byte conversation succeeds);
   - safe stop at any active-pull point (asserting `rst_n = 0` mid-inhibit,
     mid-RTS, and mid-0-data-bit immediately clears `uio_oe` to `0x00` and
     releases both open-drain pads).
2. **Live two-chip conversation (`tb_ps2_two_chip.v`)**:
   Two unmodified `tt_um_2amlogic_protocol_emulator` instances sharing one
   pulled-up open-drain `CLK`/`DATA` bus (`u_host` running `ps2_host.hex`,
   `u_dev` running unmodified `ps2_device.hex`), tested both from simultaneous
   boot and with `u_dev` given a head start into its `0xAA` BAT frame. Graded
   end-to-end by `reference_models.ps2.check_host` and pad-contention /
   open-drain checks on both chips.
3. **Negative controls**:
   Deliberately broken host variants assembled in memory -- wrong (even) parity
   bit, short `< 100 us` CLK inhibit before RTS, and push-pull `UIO_DIR`
   instead of open-drain `UIO_OD` -- are each rejected for their own reason.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import (
    ClockCycles,
    Event,
    First,
    ReadOnly,
    ReadWrite,
    RisingEdge,
    Timer,
    ValueChange,
)
from cocotb.types import LogicArray
from cocotb.utils import get_sim_time

from reference_models.ps2 import (
    Snap,
    check_host,
    retransmission_violations,
)
from uio_pads import Contention, PadContention, UioPads, _bits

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

SRC = REPO_ROOT / "firmware" / "asm" / "ps2_host.asm"
HEX = REPO_ROOT / "firmware" / "build" / "ps2_host.hex"
DEV_HEX = REPO_ROOT / "firmware" / "build" / "ps2_device.hex"

#: Simulation clock: target-spec row 4's 50 MHz (20 ns period).
CLK_PERIOD_NS = 20
#: PS/2 bus pins on the standard pulled-up I2C Pmod row (DR 0010 ps2 profile).
CLK_BIT, DATA_BIT = 2, 3
OD_MASK = (1 << CLK_BIT) | (1 << DATA_BIT)
US = 1000

#: First 8 fresh bytes emitted by ps2_host.asm (+0x37 mod 256 from 0x01, skipping 0xFE).
EXPECTED_SEQ_8 = (0x01, 0x38, 0x6F, 0xA6, 0xDD, 0x14, 0x4B, 0x82)

#: Documented protocol-handshake branches on IN-sampled data (never timing loops).
#: The last one skips the byte 0xFE: the next byte is loaded back from PM_ADDR.
EXPECTED_WARNINGS = (
    ("BZ", "got_fall"),
    ("BNZ", "round_err"),
    ("BNZ", "round_err"),
    ("BZ", "round_err"),
    ("BZ", "round_err"),
    ("BNZ", "got_rise"),
    ("BNZ", "rx_begin"),
    ("BNZ", "round_err"),
    ("BNZ", "save_next"),
)


# =======================================================================
# Single-chip board helpers (`u_dev` held in reset) & bus logger
# =======================================================================


def hold_second_chip_in_reset(dut) -> None:
    """Keep `u_dev` inert (`dev_uio_oe == 8'h00`) during single-chip tests."""
    dut.dev_ena.value = 0
    dut.dev_ui_in.value = 0
    dut.dev_uio_in.value = 0
    dut.dev_rst_n.value = 0


def start_clock(dut) -> None:
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())


def host_words() -> list[int]:
    return parse_hex_image(HEX)


def device_words() -> list[int]:
    return parse_hex_image(DEV_HEX)


def ps2_board(dut) -> UioPads:
    return UioPads(
        dut,
        pulls={CLK_BIT: "up", DATA_BIT: "up"},
        tie={p: 0 for p in range(8) if p not in (CLK_BIT, DATA_BIT)},
        name="ps2-host-board",
    )


def assert_ps2_open_drain(pads, tag: str) -> None:
    pads.assert_no_contention()
    assert pads.oe_unknown == 0, f"{tag}: uio_oe unknown on pins 0x{pads.oe_unknown:02x}"
    assert pads.oe_seen == OD_MASK, (
        f"{tag}: design drove uio pins 0x{pads.oe_seen:02x}; expected exactly "
        f"CLK|DATA = 0x{OD_MASK:02x}"
    )
    assert pads.drove_high == 0, (
        f"{tag}: design drove uio pins 0x{pads.drove_high:02x} HIGH; open-drain "
        "pads only ever pull low"
    )
    assert pads.drove_low == OD_MASK, (
        f"{tag}: design pulled pins 0x{pads.drove_low:02x} low; expected both "
        f"CLK and DATA (0x{OD_MASK:02x})"
    )


def _host_pulls_from_dut(dut) -> tuple[bool, bool]:
    """Extract `(hclk, hdata)` directly from `u_host`'s open-drain pad outputs."""
    oe = _bits(dut.uio_oe.value)
    out = _bits(dut.uio_out.value)
    clk_oe, clk_out = oe[7 - CLK_BIT], out[7 - CLK_BIT]
    dat_oe, dat_out = oe[7 - DATA_BIT], out[7 - DATA_BIT]
    hclk = clk_oe == "1" and clk_out == "0"
    hdata = dat_oe == "1" and dat_out == "0"
    return hclk, hdata


class HostBusLogger:
    """Passive bus logger recording `(t, clk, data, hclk, hdata)` where `hclk`
    and `hdata` are read directly from `u_host`'s `uio_oe`/`uio_out` pins."""

    def __init__(self, dut, pads: UioPads):
        self.dut = dut
        self.pads = pads
        self.snaps: list[Snap] = []
        self.bad_level: list[tuple[float, str, str]] = []
        self._ev = Event()
        self._task = None

    def start(self) -> "HostBusLogger":
        self._task = cocotb.start_soon(self._log())
        self._ev.set()
        return self

    def stop(self) -> None:
        if self._task is not None:
            self._task.kill()
            self._task = None

    def notify(self) -> None:
        self._ev.set()

    def now(self) -> float:
        return float(get_sim_time("ns"))

    async def _log(self) -> None:
        dut = self.dut
        while True:
            await First(
                ValueChange(dut.uio_in),
                ValueChange(dut.uio_oe),
                ValueChange(dut.uio_out),
                self._ev.wait(),
            )
            self._ev.clear()
            await ReadOnly()
            lv = self.pads.levels
            clk, data = lv[CLK_BIT], lv[DATA_BIT]
            t = float(get_sim_time("ns"))
            if clk not in ("0", "1") or data not in ("0", "1"):
                self.bad_level.append((t, clk, data))
                continue
            hclk, hdata = _host_pulls_from_dut(dut)
            snap = Snap(t, int(clk), int(data), hclk, hdata)
            if self.snaps and self.snaps[-1].t == t:
                self.snaps[-1] = snap
            else:
                self.snaps.append(snap)


class IndependentDevice:
    """Spec-derived PS/2 device model (Chapweske 1999) with timing constants
    chosen independently of both `ps2_host.asm` and `ps2_device.asm`."""

    CLK_LOW_NS = 34 * US
    CLK_HIGH_NS = 44 * US
    DATA_SETUP_NS = 14 * US
    ACK_SETUP_NS = 12 * US
    RTS_RESPONSE_NS = 75 * US
    REPLY_HOLDOFF_NS = 65 * US

    def __init__(self, dut, pads: UioPads, logger: HostBusLogger):
        self.dut = dut
        self.pads = pads
        self.logger = logger

    def now(self) -> float:
        return float(get_sim_time("ns"))

    def line(self, bit: int) -> int:
        return self.pads.level(bit)

    def pull_clk(self, low: bool) -> None:
        self.pads.set_open_drain(CLK_BIT, 0 if low else 1)
        self.logger.notify()

    def pull_data(self, low: bool) -> None:
        self.pads.set_open_drain(DATA_BIT, 0 if low else 1)
        self.logger.notify()

    def release_all(self) -> None:
        self.pads.release(CLK_BIT)
        self.pads.release(DATA_BIT)
        self.logger.notify()

    async def wait_condition(self, pred, timeout_ns: float) -> bool:
        deadline = self.now() + timeout_ns
        while not pred():
            rem = deadline - self.now()
            if rem <= 0:
                return False
            await First(
                ValueChange(self.dut.uio_in),
                ValueChange(self.dut.uio_oe),
                Timer(int(rem), "ns"),
            )
        return True

    async def wait_rts(self, timeout_ns: float = 4_000 * US) -> bool:
        """Wait for host inhibit (CLK low) followed by RTS (CLK high, DATA low)."""
        if not await self.wait_condition(lambda: self.line(CLK_BIT) == 0, timeout_ns):
            return False
        return await self.wait_condition(
            lambda: self.line(CLK_BIT) == 1 and self.line(DATA_BIT) == 0,
            timeout_ns,
        )

    async def _sleep_unless_inhibited(self, total_ns: int) -> bool:
        """Advance `total_ns` in 1 us steps while CLK is released; return False
        immediately (and release DATA) if the host pulls CLK low."""
        remaining = int(total_ns)
        while remaining > 0:
            if self.line(CLK_BIT) == 0:
                self.release_all()
                return False
            step = min(1 * US, remaining)
            await Timer(step, "ns")
            remaining -= step
        if self.line(CLK_BIT) == 0:
            self.release_all()
            return False
        return True

    async def receive_host_byte(
        self, *, send_ack: bool = True, timeout_ns: float = 4_000 * US
    ) -> tuple[int, bool, bool] | None:
        """Wait for RTS, clock 10 host bits + 11th ACK pulse, and return
        `(byte, parity_ok, stop_ok)` (or `None` if inhibited/timed out)."""
        if not await self.wait_rts(timeout_ns):
            return None
        if not await self._sleep_unless_inhibited(self.RTS_RESPONSE_NS):
            return None

        bits: list[int] = []
        for k in range(10):
            self.pull_clk(True)
            await Timer(self.CLK_LOW_NS, "ns")
            self.pull_clk(False)
            await Timer(1 * US, "ns")
            if self.line(CLK_BIT) == 0:
                self.release_all()
                return None
            bits.append(self.line(DATA_BIT))
            if k < 9:
                if not await self._sleep_unless_inhibited(self.CLK_HIGH_NS - 1 * US):
                    return None
            else:
                pre_ack = self.CLK_HIGH_NS - 1 * US - self.ACK_SETUP_NS
                if not await self._sleep_unless_inhibited(pre_ack):
                    return None
                if send_ack:
                    self.pull_data(True)
                await Timer(self.ACK_SETUP_NS, "ns")

        # 11th clock pulse (ACK low throughout CLK low, then release both).
        self.pull_clk(True)
        await Timer(self.CLK_LOW_NS, "ns")
        self.pull_clk(False)
        await Timer(4 * US, "ns")
        self.pull_data(False)

        byte = sum(bits[i] << i for i in range(8))
        parity_ok = (sum(bits[:9]) % 2) == 1
        stop_ok = bits[9] == 1
        return byte, parity_ok, stop_ok

    async def send_frame(self, byte: int, *, max_pulses: int = 11) -> str:
        """Wait `>= 50 us` continuous bus idle, then clock a `dev->host` frame.
        Returns `'sent'` on completion or `'inhibited'` if the host pulled CLK
        low before the 11th clock."""
        idle_elapsed = 0
        while idle_elapsed < self.REPLY_HOLDOFF_NS:
            if self.line(CLK_BIT) == 1 and self.line(DATA_BIT) == 1:
                await Timer(1 * US, "ns")
                idle_elapsed += 1 * US
            else:
                idle_elapsed = 0
                if not await self.wait_condition(
                    lambda: self.line(CLK_BIT) == 1 and self.line(DATA_BIT) == 1,
                    3_000 * US,
                ):
                    return "timeout"

        parity = 1 - (bin(byte).count("1") % 2)
        bits = [0] + [(byte >> i) & 1 for i in range(8)] + [parity, 1]

        for k in range(min(max_pulses, 11)):
            if k == 0:
                self.pull_data(bits[0] == 0)
                if not await self._sleep_unless_inhibited(self.DATA_SETUP_NS):
                    return "inhibited"
            else:
                after_rise = self.CLK_HIGH_NS - self.DATA_SETUP_NS - 1 * US
                if not await self._sleep_unless_inhibited(after_rise):
                    return "inhibited"
                self.pull_data(bits[k] == 0)
                if not await self._sleep_unless_inhibited(self.DATA_SETUP_NS):
                    return "inhibited"

            self.pull_clk(True)
            await Timer(self.CLK_LOW_NS, "ns")
            self.pull_clk(False)
            await Timer(1 * US, "ns")
            if self.line(CLK_BIT) == 0:
                self.release_all()
                return "inhibited"

        self.release_all()
        await Timer(2 * US, "ns")
        return "sent"


async def boot_single_host(dut, words: list[int]):
    """Hold `u_dev` in reset, load `words` onto `u_host`, and start the bus
    logger and independent device helper."""
    assert len(words) <= 256
    hold_second_chip_in_reset(dut)
    pads = ps2_board(dut).start()
    await load_program(dut, words)
    await Timer(1, "ns")  # let run_phase settle uo_out from CRC_READOUT to 0x00
    assert pads.resets == 1 and pads.oe_seen == 0, (
        f"uio pads 0x{pads.oe_seen:02x} enabled during reset/serial-load"
    )
    logger = HostBusLogger(dut, pads).start()
    dev = IndependentDevice(dut, pads, logger)
    return dev, logger, pads


def finish_single(
    dev: IndependentDevice,
    logger: HostBusLogger,
    pads: UioPads,
    tag: str,
    *,
    open_drain: bool = True,
):
    t_end = logger.now()
    dev.release_all()
    logger.stop()
    pads.stop()
    if open_drain:
        assert_ps2_open_drain(pads, tag)
        assert not logger.bad_level, (
            f"{tag}: unknown or floating bus level: {logger.bad_level[:3]}"
        )
    return check_host(logger.snaps, t_end)


async def wait_uo_change(dut, prev: int, timeout_ns: int = 4_000 * US) -> int | None:
    """Wait until `dut.uo_out` changes from `prev` and return the new byte."""
    deadline = float(get_sim_time("ns")) + timeout_ns
    while int(dut.uo_out.value) == prev:
        rem = deadline - float(get_sim_time("ns"))
        if rem <= 0:
            return None
        await First(ValueChange(dut.uo_out), Timer(int(rem), "ns"))
    await ReadOnly()
    val = int(dut.uo_out.value)
    await Timer(1, "ns")
    return val


def assert_clean_host(dut, tag: str, result) -> None:
    for v in result.violations[:10]:
        dut._log.error(f"[{tag}] DEV {v}")
    for v in result.host_violations[:10]:
        dut._log.error(f"[{tag}] HOST {v}")
    assert result.host_violations == [], (
        f"[{tag}] host broke PS/2 protocol: {[str(v) for v in result.host_violations[:5]]}"
    )
    assert result.violations == [], (
        f"[{tag}] device broke PS/2 protocol: {[str(v) for v in result.violations[:5]]}"
    )


# =======================================================================
# Two-chip shared open-drain bus (`u_host` <-> `u_dev`)
# =======================================================================


class ChipPadStats:
    """Per-chip pad-enable and contention tracker matching `UioPads`."""

    def __init__(self, name: str):
        self.name = name
        self.contention: list[Contention] = []
        self.resets = 0
        self.clear_stats()

    def clear_stats(self) -> None:
        self.oe_seen = 0
        self.drove_low = 0
        self.drove_high = 0
        self.oe_unknown = 0

    def assert_no_contention(self) -> None:
        if self.contention:
            raise PadContention(
                f"{self.name}: {len(self.contention)} contention episode(s): "
                + "; ".join(str(c) for c in self.contention)
            )


class TwoChipPs2Bus:
    """Shared open-drain PS/2 board wiring `u_host` and `u_dev` together:
    pull-ups on `CLK` (`uio[2]`) and `DATA` (`uio[3]`), strong ground tie-downs
    on the remaining six `uio` lines, settled `ReadWrite` resolution, and
    `ReadOnly` bus snapshot logging for `Ps2Monitor`."""

    def __init__(self, dut):
        self.dut = dut
        self.host_stats = ChipPadStats("u_host")
        self.dev_stats = ChipPadStats("u_dev")
        self.levels = ["x"] * 8
        self.snaps: list[Snap] = []
        self.bad_level: list[tuple[float, str, str]] = []
        self._contending = [False] * 8
        self._tasks: list = []
        self._logging = False

    def start(self) -> "TwoChipPs2Bus":
        self._refresh()
        self._tasks = [
            cocotb.start_soon(self._run()),
            cocotb.start_soon(self._watch_reset(self.dut.rst_n, self.host_stats)),
            cocotb.start_soon(self._watch_reset(self.dut.dev_rst_n, self.dev_stats)),
        ]
        return self

    def start_logging(self) -> None:
        self._logging = True
        self._tasks.append(cocotb.start_soon(self._log()))

    def stop(self) -> None:
        for t in self._tasks:
            t.kill()
        self._tasks = []

    def now(self) -> float:
        return float(get_sim_time("ns"))

    async def _watch_reset(self, rst_sig, stats: ChipPadStats) -> None:
        while True:
            await RisingEdge(rst_sig)
            await ReadWrite()
            stats.resets += 1
            stats.contention = []
            stats.clear_stats()
            self._refresh()

    async def _run(self) -> None:
        dut = self.dut
        while True:
            await First(
                ValueChange(dut.uio_out),
                ValueChange(dut.uio_oe),
                ValueChange(dut.uio_in),
                ValueChange(dut.dev_uio_out),
                ValueChange(dut.dev_uio_oe),
                ValueChange(dut.dev_uio_in),
            )
            await ReadWrite()
            self._refresh()

    def _refresh(self) -> None:
        dut = self.dut
        h_oe, h_out = _bits(dut.uio_oe.value), _bits(dut.uio_out.value)
        d_oe, d_out = _bits(dut.dev_uio_oe.value), _bits(dut.dev_uio_out.value)
        now_ns = self.now()

        for pin in range(8):
            idx = 7 - pin
            ho, hv = h_oe[idx], h_out[idx]
            do, dv = d_oe[idx], d_out[idx]

            for o, v, st in (
                (ho, hv, self.host_stats),
                (do, dv, self.dev_stats),
            ):
                if o == "1":
                    st.oe_seen |= 1 << pin
                    if v == "0":
                        st.drove_low |= 1 << pin
                    elif v == "1":
                        st.drove_high |= 1 << pin
                elif o != "0":
                    st.oe_unknown |= 1 << pin

            # Collect active drivers on this pin: host, device, and board tie-off.
            unknown = False
            drives: list[tuple[str, str]] = []
            for who, o, v in (("host", ho, hv), ("dev", do, dv)):
                if o == "0":
                    continue
                if o == "1" and v in ("0", "1"):
                    drives.append((who, v))
                else:
                    unknown = True
            if pin not in (CLK_BIT, DATA_BIT):
                drives.append(("tie", "0"))

            vals = {v for _w, v in drives}
            fight = ("0" in vals) and ("1" in vals)
            if fight and not self._contending[pin]:
                if ("host", "1") in drives:
                    self.host_stats.contention.append(Contention(now_ns, pin, 1, 0))
                if ("dev", "1") in drives:
                    self.dev_stats.contention.append(Contention(now_ns, pin, 1, 0))
            self._contending[pin] = fight

            if fight or unknown:
                self.levels[pin] = "x"
            elif "0" in vals:
                self.levels[pin] = "0"
            elif "1" in vals:
                self.levels[pin] = "1"
            else:
                # Pulled-up CLK / DATA with nobody driving.
                self.levels[pin] = "1"

        resolved = "".join(reversed(self.levels))
        if _bits(dut.uio_in.value) != resolved:
            dut.uio_in.value = LogicArray(resolved)
        if _bits(dut.dev_uio_in.value) != resolved:
            dut.dev_uio_in.value = LogicArray(resolved)

    async def _log(self) -> None:
        dut = self.dut
        # Capture initial snapshot immediately.
        await ReadOnly()
        self._record_snap()
        while True:
            await First(
                ValueChange(dut.uio_in),
                ValueChange(dut.uio_oe),
                ValueChange(dut.uio_out),
                ValueChange(dut.dev_uio_oe),
                ValueChange(dut.dev_uio_out),
            )
            await ReadOnly()
            self._record_snap()

    def _record_snap(self) -> None:
        if not self._logging:
            return
        clk, data = self.levels[CLK_BIT], self.levels[DATA_BIT]
        t = self.now()
        if clk not in ("0", "1") or data not in ("0", "1"):
            self.bad_level.append((t, clk, data))
            return
        hclk, hdata = _host_pulls_from_dut(self.dut)
        snap = Snap(t, int(clk), int(data), hclk, hdata)
        if self.snaps and self.snaps[-1].t == t:
            self.snaps[-1] = snap
        else:
            self.snaps.append(snap)


async def boot_two_chips(
    dut,
    h_words: list[int],
    d_words: list[int],
    *,
    dev_headstart_cycles: int = 0,
) -> TwoChipPs2Bus:
    """Load `d_words` onto `u_dev` and `h_words` onto `u_host` over their real
    serial load-phase pins (`ui_in` / `dev_ui_in`), giving `u_dev` an optional
    `dev_headstart_cycles` head start in run phase before `u_host` drops MODE."""
    bus = TwoChipPs2Bus(dut).start()
    dut.ena.value = 1
    dut.dev_ena.value = 1
    dut.ui_in.value = 0x80
    dut.dev_ui_in.value = 0x80
    dut.rst_n.value = 0
    dut.dev_rst_n.value = 0
    await ClockCycles(dut.clk, 10)

    if dev_headstart_cycles == 0:
        # Align serial loads in clock edges so both chips drop MODE on the
        # exact same rising edge: 1 (mode-sample edge) + 16 * len(words).
        h_edges = 1 + 16 * len(h_words)
        d_edges = 1 + 16 * len(d_words)
        total_edges = max(h_edges, d_edges)
        h_rel = total_edges - h_edges
        d_rel = total_edges - d_edges

        for e in range(total_edges):
            if e == h_rel:
                dut.rst_n.value = 1
                dut.ui_in.value = 0x80
            elif e > h_rel:
                bit_idx = e - h_rel - 1
                w_i, b_i = divmod(bit_idx, 16)
                dut.ui_in.value = 0x80 | ((h_words[w_i] >> (15 - b_i)) & 1)

            if e == d_rel:
                dut.dev_rst_n.value = 1
                dut.dev_ui_in.value = 0x80
            elif e > d_rel:
                bit_idx = e - d_rel - 1
                w_i, b_i = divmod(bit_idx, 16)
                dut.dev_ui_in.value = 0x80 | ((d_words[w_i] >> (15 - b_i)) & 1)

            await RisingEdge(dut.clk)

        bus.start_logging()
        dut.ui_in.value = 0x00
        dut.dev_ui_in.value = 0x00
        await RisingEdge(dut.clk)
        await Timer(1, "ns")  # let run_phase settle uo_out from CRC_READOUT to 0x00
    else:
        # Boot `u_dev` first while `u_host` stays in reset (`rst_n = 0`),
        # start logging at `u_dev` run-phase entry, then boot `u_host` so its
        # MODE drop lands `dev_headstart_cycles` after `u_dev` began running.
        h_edges = 1 + 16 * len(h_words)
        assert dev_headstart_cycles >= h_edges + 2, (
            f"dev_headstart_cycles ({dev_headstart_cycles}) must exceed host serial "
            f"load ({h_edges + 2} cycles)"
        )
        dut.dev_rst_n.value = 1
        dut.dev_ui_in.value = 0x80
        await RisingEdge(dut.clk)
        for word in d_words:
            for bit in range(15, -1, -1):
                dut.dev_ui_in.value = 0x80 | ((word >> bit) & 1)
                await RisingEdge(dut.clk)

        bus.start_logging()
        dut.dev_ui_in.value = 0x00
        await RisingEdge(dut.clk)  # u_dev enters run phase here (cycle 0)

        wait_before_host_load = dev_headstart_cycles - h_edges
        await ClockCycles(dut.clk, wait_before_host_load)

        dut.rst_n.value = 1
        dut.ui_in.value = 0x80
        await RisingEdge(dut.clk)
        for word in h_words:
            for bit in range(15, -1, -1):
                dut.ui_in.value = 0x80 | ((word >> bit) & 1)
                await RisingEdge(dut.clk)

        dut.ui_in.value = 0x00
        await RisingEdge(dut.clk)  # u_host enters run phase at dev_headstart_cycles
        await Timer(1, "ns")  # let run_phase settle uo_out from CRC_READOUT to 0x00

    assert bus.host_stats.resets == 1 and bus.host_stats.oe_seen == 0, (
        f"u_host drove uio 0x{bus.host_stats.oe_seen:02x} before run phase"
    )
    assert bus.dev_stats.resets == 1
    return bus


# =======================================================================
# Tests
# =======================================================================


@cocotb.test()
async def test_committed_image_is_fresh(dut):
    """Committed `ps2_host.{hex,cycles.txt}` match `ps2_host.asm`, fit in
    <= 256 words, emit only documented handshake warnings, use open-drain
    `UIO_OD` with no `UIO_DIR`, and generate all 255 non-`0xFE` bytes."""
    hold_second_chip_in_reset(dut)
    program = asm.assemble_file(SRC)
    drift = asm.check_against(program, HEX.parent)
    assert not drift, f"committed firmware/build/ artifacts drifted: {drift}"

    lines = SRC.read_text(encoding="utf-8").splitlines()
    got = []
    for w in program.warnings:
        m = re.match(r"line (\d+): (BNZ|BZ) ", w)
        assert m, w
        text = lines[int(m.group(1)) - 1]
        got.append((m.group(2), text.split(";")[0].split()[1]))
    assert tuple(got) == EXPECTED_WARNINGS, got

    words = host_words()
    assert len(words) <= 256, f"ps2_host is {len(words)} words (> 256)"
    text = SRC.read_text(encoding="utf-8")
    stripped = re.sub(r";.*", "", text)
    assert text.count("WCTL  UIO_OD, R3") == 1 and "UIO_DIR" not in stripped

    # Verify the +0x37 skipping-0xFE sequence visits every non-0xFE byte before
    # repeating and never transmits 0xFE.
    b = 0x01
    seq = []
    for _ in range(255):
        seq.append(b)
        b = (b + 0x37) & 0xFF
        if b == 0xFE:
            b = (b + 0x37) & 0xFF
    assert 0xFE not in seq
    assert len(set(seq)) == 255
    assert b == 0x01
    assert tuple(seq[:8]) == EXPECTED_SEQ_8
    dut._log.info(f"ps2_host: {len(words)} words, {len(program.warnings)} handshake warnings")


@cocotb.test()
async def test_independent_device_multi_byte_conversation(dut):
    """Test 1a: 8 consecutive rounds against the independent spec-derived
    PS/2 device model -- fresh changing bytes, verified echoes on `uo_out`,
    clean `check_host` bus grade, and strict open-drain pad compliance."""
    start_clock(dut)
    dev, logger, pads = await boot_single_host(dut, host_words())
    prev_uo = int(dut.uo_out.value)
    observed: list[int] = []

    for expected in EXPECTED_SEQ_8:
        rx = await dev.receive_host_byte()
        assert rx is not None, f"timed out waiting for host byte {expected:#04x}"
        byte, parity_ok, stop_ok = rx
        assert (byte, parity_ok, stop_ok) == (expected, True, True), rx
        assert await dev.send_frame(byte) == "sent"
        uo = await wait_uo_change(dut, prev_uo)
        assert uo == expected, f"uo_out published {uo}, expected {expected:#04x}"
        prev_uo = uo
        observed.append(uo)

    await Timer(30 * US, "ns")
    result = finish_single(dev, logger, pads, "indep-multi-byte")
    assert_clean_host(dut, "indep-multi-byte", result)
    assert tuple(observed) == EXPECTED_SEQ_8
    assert len(set(observed)) == len(EXPECTED_SEQ_8)
    assert 0xFE not in observed

    want_frames = []
    for b in EXPECTED_SEQ_8:
        want_frames.extend([("host->dev", b), ("dev->host", b)])
    assert [(f.direction, f.byte) for f in result.complete()] == want_frames


@cocotb.test()
async def test_independent_device_resend_and_bat_handling(dut):
    """Test 1b: independent device answers round 1 (`0x01`) with `0xAA` (BAT)
    first, then echoes `0x01` on retry; answers round 2 (`0x38`) with `0xFE`
    (resend) first, then echoes `0x38` on retry; round 3 (`0x6F`) echoes
    immediately. Host marks `0xFE` on `uo_out` on each non-matching/resend
    reply, retries the same byte, and advances only once verified."""
    start_clock(dut)
    dev, logger, pads = await boot_single_host(dut, host_words())
    prev_uo = int(dut.uo_out.value)

    # 1. Host sends 0x01; device replies 0xAA (startup BAT) -> host flags 0xFE and retries 0x01.
    rx = await dev.receive_host_byte()
    assert rx == (0x01, True, True), rx
    assert await dev.send_frame(0xAA) == "sent"
    uo = await wait_uo_change(dut, prev_uo)
    assert uo == 0xFE, f"expected 0xFE error marker after BAT mismatch, got {uo}"
    prev_uo = uo

    rx = await dev.receive_host_byte()
    assert rx == (0x01, True, True), rx
    assert await dev.send_frame(0x01) == "sent"
    uo = await wait_uo_change(dut, prev_uo)
    assert uo == 0x01, f"expected verified 0x01 on retry, got {uo}"
    prev_uo = uo

    # 2. Host advances to 0x38; device replies 0xFE (resend) -> host flags 0xFE and retries 0x38.
    rx = await dev.receive_host_byte()
    assert rx == (0x38, True, True), rx
    assert await dev.send_frame(0xFE) == "sent"
    uo = await wait_uo_change(dut, prev_uo)
    assert uo == 0xFE, f"expected 0xFE marker on resend request, got {uo}"
    prev_uo = uo

    rx = await dev.receive_host_byte()
    assert rx == (0x38, True, True), rx
    assert await dev.send_frame(0x38) == "sent"
    uo = await wait_uo_change(dut, prev_uo)
    assert uo == 0x38, f"expected verified 0x38 on retry, got {uo}"
    prev_uo = uo

    # 3. Host advances to 0x6F; device echoes cleanly.
    rx = await dev.receive_host_byte()
    assert rx == (0x6F, True, True), rx
    assert await dev.send_frame(0x6F) == "sent"
    uo = await wait_uo_change(dut, prev_uo)
    assert uo == 0x6F, f"expected verified 0x6F, got {uo}"

    await Timer(30 * US, "ns")
    result = finish_single(dev, logger, pads, "indep-resend-bat")
    assert_clean_host(dut, "indep-resend-bat", result)
    assert [(f.direction, f.byte) for f in result.complete()] == [
        ("host->dev", 0x01),
        ("dev->host", 0xAA),
        ("host->dev", 0x01),
        ("dev->host", 0x01),
        ("host->dev", 0x38),
        ("dev->host", 0xFE),
        ("host->dev", 0x38),
        ("dev->host", 0x38),
        ("host->dev", 0x6F),
        ("dev->host", 0x6F),
    ]


@cocotb.test()
async def test_independent_device_missing_reply_timeout_recovery(dut):
    """Test 1c: device ACKs `0x38` and then stays silent (no reply clocks).
    Host times out (~1.28 ms) without hanging, publishes `0xFE` on `uo_out`,
    applies a fresh `>= 100 us` CLK inhibit, resends `0x38`, and continues."""
    start_clock(dut)
    dev, logger, pads = await boot_single_host(dut, host_words())
    prev_uo = int(dut.uo_out.value)

    # Round 1: normal 0x01 echo.
    assert await dev.receive_host_byte() == (0x01, True, True)
    assert await dev.send_frame(0x01) == "sent"
    prev_uo = await wait_uo_change(dut, prev_uo)
    assert prev_uo == 0x01

    # Round 2 attempt 1: device clocks & ACKs 0x38, then sends NO reply at all.
    assert await dev.receive_host_byte() == (0x38, True, True)
    uo = await wait_uo_change(dut, prev_uo, timeout_ns=3_000 * US)
    assert uo == 0xFE, f"expected 0xFE after missing-reply timeout, got {uo}"
    prev_uo = uo

    # Round 2 attempt 2: host automatically re-inhibits and resends 0x38!
    assert await dev.receive_host_byte() == (0x38, True, True)
    assert await dev.send_frame(0x38) == "sent"
    prev_uo = await wait_uo_change(dut, prev_uo)
    assert prev_uo == 0x38

    # Round 3: host advances to 0x6F.
    assert await dev.receive_host_byte() == (0x6F, True, True)
    assert await dev.send_frame(0x6F) == "sent"
    prev_uo = await wait_uo_change(dut, prev_uo)
    assert prev_uo == 0x6F

    await Timer(30 * US, "ns")
    result = finish_single(dev, logger, pads, "indep-timeout")
    assert_clean_host(dut, "indep-timeout", result)
    assert [(f.direction, f.byte) for f in result.complete()] == [
        ("host->dev", 0x01),
        ("dev->host", 0x01),
        ("host->dev", 0x38),
        ("host->dev", 0x38),
        ("dev->host", 0x38),
        ("host->dev", 0x6F),
        ("dev->host", 0x6F),
    ]


@cocotb.test()
async def test_independent_device_mid_frame_start_resync(dut):
    """Test 1d: independent device is already transmitting pulse 4 of a
    `dev->host` frame at the moment `ps2_host.asm` enters run phase. Host's
    `>= 100 us` CLK inhibit aborts the device's in-progress frame, resyncs the
    bus, and completes a 4-byte echoed conversation with zero violations."""
    start_clock(dut)
    words = host_words()
    hold_second_chip_in_reset(dut)
    pads = ps2_board(dut).start()
    logger = HostBusLogger(dut, pads).start()
    dev = IndependentDevice(dut, pads, logger)

    # Load ps2_host over serial load phase; start an independent device frame
    # early enough during the load phase (while host pads are still Hi-Z) that
    # the device is mid-frame (around pulse 3..4) when MODE drops!
    dut.ena.value = 1
    dut.ui_in.value = 0x80
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)

    # Total serial load is 235 * 16 = 3,760 cycles = 75.2 us. Wait 55 us idle
    # first? Even simpler: shift the first 10 words, wait... no, MODE=1 shifts
    # 1 bit every clock! Start `dev.send_frame(0xAA)` on a background task after
    # 55 us into the load? 75.2 - 55 = 20.2 us (still in pulse 1). To land on
    # pulse 4 (~280 us into the device frame), let the device start 220 us
    # *before* reset release while `rst_n = 0` (`u_host` pads are `0x00` in reset)!
    dev_task = cocotb.start_soon(dev.send_frame(0xAA))
    # Hold u_host in reset for 260 us (65 us hold-off + ~195 us = pulse 3..4),
    # then serial-load (75.2 us -> lands at ~270 us = pulse 3..4!).
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 11_000)  # 220 us in reset while dev clocks 0xAA
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)
    for word in words:
        for bit in range(15, -1, -1):
            dut.ui_in.value = 0x80 | ((word >> bit) & 1)
            await RisingEdge(dut.clk)
    dut.ui_in.value = 0x00
    await RisingEdge(dut.clk)  # ps2_host starts mid-frame!
    await Timer(1, "ns")  # let run_phase settle uo_out from CRC_READOUT to 0x00

    outcome = await dev_task
    assert outcome == "inhibited", f"expected mid-frame device tx to be inhibited, got {outcome}"

    prev_uo = int(dut.uo_out.value)
    for expected in EXPECTED_SEQ_8[:4]:
        rx = await dev.receive_host_byte()
        assert rx == (expected, True, True), rx
        assert await dev.send_frame(expected) == "sent"
        prev_uo = await wait_uo_change(dut, prev_uo)
        assert prev_uo == expected

    await Timer(30 * US, "ns")
    result = finish_single(dev, logger, pads, "indep-mid-frame")
    assert_clean_host(dut, "indep-mid-frame", result)
    assert retransmission_violations(result) == []
    assert result.frames[0].direction == "dev->host" and result.frames[0].aborted


@cocotb.test()
async def test_safe_stop_mid_frame_releases_pads(dut):
    """Test 1e: stopping the host (`rst_n = 0`) at any active-pull point --
    (1) pulling CLK during inhibit (`uio_oe == 0x04`),
    (2) pulling CLK+DATA during RTS (`uio_oe == 0x0C`), and
    (3) pulling DATA during a `0` data bit (`uio_oe == 0x08`) --
    immediately clears `uio_oe` and `uio_out` to `0x00` and releases both pads."""
    start_clock(dut)
    words = host_words()

    # Case 1: stop while pulling CLK low during inhibit (uio_oe == 0x04).
    dev, logger, pads = await boot_single_host(dut, words)
    assert await dev.wait_condition(
        lambda: int(dut.uio_oe.value) == (1 << CLK_BIT) and dev.line(CLK_BIT) == 0,
        50 * US,
    )
    assert dev.line(CLK_BIT) == 0 and dev.line(DATA_BIT) == 1
    dut.rst_n.value = 0
    await Timer(1, "ns")
    await ReadOnly()
    assert int(dut.uio_oe.value) == 0x00 and int(dut.uio_out.value) == 0x00
    assert pads.level(CLK_BIT) == 1 and pads.level(DATA_BIT) == 1
    await Timer(1, "ns")
    logger.stop()
    pads.stop()
    pads.assert_no_contention()

    # Case 2: stop while pulling both CLK and DATA low during RTS (uio_oe == 0x0C).
    dev, logger, pads = await boot_single_host(dut, words)
    assert await dev.wait_condition(
        lambda: int(dut.uio_oe.value) == OD_MASK
        and dev.line(CLK_BIT) == 0
        and dev.line(DATA_BIT) == 0,
        250 * US,
    )
    assert dev.line(CLK_BIT) == 0 and dev.line(DATA_BIT) == 0
    dut.rst_n.value = 0
    await Timer(1, "ns")
    await ReadOnly()
    assert int(dut.uio_oe.value) == 0x00 and int(dut.uio_out.value) == 0x00
    assert pads.level(CLK_BIT) == 1 and pads.level(DATA_BIT) == 1
    await Timer(1, "ns")
    logger.stop()
    pads.stop()
    pads.assert_no_contention()

    # Case 3: stop while host pulls DATA low for bit 1 (= 0) of 0x01 after 2nd CLK fall.
    dev, logger, pads = await boot_single_host(dut, words)
    assert await dev.wait_rts()
    await Timer(dev.RTS_RESPONSE_NS, "ns")
    # Pulse 1 (bit 0 of 0x01 is 1 -> released)
    dev.pull_clk(True)
    await Timer(dev.CLK_LOW_NS, "ns")
    dev.pull_clk(False)
    await Timer(dev.CLK_HIGH_NS, "ns")
    # Pulse 2 (bit 1 of 0x01 is 0 -> host pulls DATA low!)
    dev.pull_clk(True)
    await Timer(15 * US, "ns")
    dev.pull_clk(False)
    await Timer(5 * US, "ns")
    assert int(dut.uio_oe.value) == (1 << DATA_BIT), f"expected DATA pulled, got {int(dut.uio_oe.value):#04x}"
    assert dev.line(DATA_BIT) == 0 and dev.line(CLK_BIT) == 1
    dut.rst_n.value = 0
    await Timer(1, "ns")
    await ReadOnly()
    assert int(dut.uio_oe.value) == 0x00 and int(dut.uio_out.value) == 0x00
    assert pads.level(CLK_BIT) == 1 and pads.level(DATA_BIT) == 1
    await Timer(1, "ns")
    dev.release_all()
    logger.stop()
    pads.stop()
    pads.assert_no_contention()


@cocotb.test()
async def test_two_chip_conversation_simultaneous_and_mid_bat(dut):
    """Test 2: live chip-to-chip conversation between `ps2_host.hex` (`u_host`)
    and unmodified `ps2_device.hex` (`u_dev`) on one shared open-drain PS/2 bus,
    verified both from simultaneous boot (6 distinct rounds) and with `u_dev`
    already mid-`0xAA`-BAT frame when `u_host` boots (4 distinct rounds)."""
    start_clock(dut)
    h_words = host_words()
    d_words = device_words()

    for tag, headstart, rounds in (
        ("two-chip-simultaneous", 0, 6),
        ("two-chip-mid-bat", 10_000, 4),
    ):
        bus = await boot_two_chips(
            dut, h_words, d_words, dev_headstart_cycles=headstart
        )
        prev_uo = int(dut.uo_out.value)
        observed: list[int] = []
        for expected in EXPECTED_SEQ_8[:rounds]:
            uo = await wait_uo_change(dut, prev_uo, timeout_ns=3_000 * US)
            assert uo == expected, (
                f"[{tag}] uo_out published {uo}, expected {expected:#04x}"
            )
            prev_uo = uo
            observed.append(uo)

        await Timer(30 * US, "ns")
        t_end = bus.now()
        bus.stop()

        assert_ps2_open_drain(bus.host_stats, f"{tag} u_host")
        assert_ps2_open_drain(bus.dev_stats, f"{tag} u_dev")
        assert not bus.bad_level, f"[{tag}] unknown bus level: {bus.bad_level[:3]}"

        result = check_host(bus.snaps, t_end)
        assert_clean_host(dut, tag, result)
        assert retransmission_violations(result) == []
        assert tuple(observed) == EXPECTED_SEQ_8[:rounds]

        want = []
        for b in EXPECTED_SEQ_8[:rounds]:
            want.extend([("host->dev", b), ("dev->host", b)])
        assert [(f.direction, f.byte) for f in result.complete()] == want
        if headstart > 0:
            assert result.frames[0].direction == "dev->host" and result.frames[0].aborted
        dut._log.info(
            f"[{tag}] {rounds} rounds verified ({[hex(x) for x in observed]}), "
            f"margins { {k: round(v) for k, v in sorted(result.margins.items())} }"
        )


# =======================================================================
# Test 3: Negative controls
# =======================================================================


def mutate(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"mutation site {old!r} found {text.count(old)} times"
    return text.replace(old, new)


def mutant_words(name: str, text: str) -> list[int]:
    return asm.assemble_text(text, source_name=f"<mutant {name}>").words


@cocotb.test()
async def test_negative_host_even_parity(dut):
    """Negative control 3a: a broken host that transmits even parity instead of
    odd parity is rejected by `check_host` (`host-parity` in `host_violations`)
    AND answered with `0xFE` resend by unmodified `ps2_device.asm`."""
    start_clock(dut)
    bad_src = mutate(
        SRC.read_text(encoding="utf-8"),
        "        XOR   R3, R2           ; bit 0 = odd parity bit\n",
        "",
    )
    bus = await boot_two_chips(dut, mutant_words("even-parity", bad_src), device_words())
    uo = await wait_uo_change(dut, int(dut.uo_out.value), timeout_ns=3_000 * US)
    assert uo == 0xFE, f"expected host to flag 0xFE when device answered 0xFE, got {uo}"
    await Timer(30 * US, "ns")
    t_end = bus.now()
    bus.stop()

    result = check_host(bus.snaps, t_end)
    host_kinds = {v.kind for v in result.host_violations}
    assert "host-parity" in host_kinds, (
        f"NEGATIVE CONTROL FAILED TO FAIL: expected host-parity, got {host_kinds}"
    )
    dev_replies = [f.byte for f in result.complete("dev->host")]
    assert dev_replies and dev_replies[0] == 0xFE, (
        f"expected ps2_device.asm to reply 0xFE to bad parity, got {dev_replies}"
    )


@cocotb.test()
async def test_negative_host_short_inhibit(dut):
    """Negative control 3b: a broken host that holds CLK low for only 15 us
    (< 100 us) before releasing CLK with DATA low (RTS) is rejected by
    `check_host` with `host-rts` in `host_violations`."""
    start_clock(dut)
    bad_src = mutate(
        SRC.read_text(encoding="utf-8"),
        "        LDI   R2, 28           ; 28 x 250 = 7,000 cycles (140.0 us at 20 ns)",
        "        LDI   R2, 2            ; (mutant) 10 us CLK low",
    )
    bad_src = mutate(
        bad_src,
        "        LDI   R2, 4            ; 4 x 250 = 1,000 cycles (160.0 us total CLK low)",
        "        LDI   R2, 1            ; (mutant) 5 us RTS (15 us total < 100 us)",
    )
    dev, logger, pads = await boot_single_host(dut, mutant_words("short-inhibit", bad_src))
    rx = await dev.receive_host_byte()
    assert rx == (0x01, True, True)
    await Timer(20 * US, "ns")
    result = finish_single(dev, logger, pads, "mutant-short-inhibit")
    host_kinds = {v.kind for v in result.host_violations}
    assert "host-rts" in host_kinds, (
        f"NEGATIVE CONTROL FAILED TO FAIL: expected host-rts, got {host_kinds}"
    )


@cocotb.test()
async def test_negative_host_push_pull_instead_of_open_drain(dut):
    """Negative control 3c: a broken host that configures `UIO_DIR` (push-pull)
    instead of `UIO_OD` (open-drain) fights the device when the device pulls
    CLK low, triggering pad contention and failing `assert_ps2_open_drain`."""
    start_clock(dut)
    bad_src = mutate(
        SRC.read_text(encoding="utf-8"),
        "        WCTL  UIO_OD, R3       ; open-drain on CLK (uio[2]) and DATA (uio[3])",
        "        WCTL  UIO_DIR, R3      ; (mutant) push-pull on CLK and DATA",
    )
    dev, logger, pads = await boot_single_host(dut, mutant_words("push-pull", bad_src))
    assert await dev.wait_rts()
    await Timer(20 * US, "ns")
    # Device pulls CLK low while push-pull host drives CLK high -> contention!
    dev.pull_clk(True)
    await Timer(10 * US, "ns")
    finish_single(dev, logger, pads, "mutant-push-pull", open_drain=False)
    assert pads.contention, "NEGATIVE CONTROL FAILED TO FAIL: pad model saw no contention"
    assert pads.drove_high & OD_MASK, "push-pull mutant should have driven CLK/DATA high"
    try:
        assert_ps2_open_drain(pads, "mutant-push-pull")
    except AssertionError:
        pass
    else:
        raise AssertionError("NEGATIVE CONTROL FAILED TO FAIL: open-drain check passed")
