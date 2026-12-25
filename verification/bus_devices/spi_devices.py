"""Independent reactive SPI controller and peripheral devices (issue #884).

Written directly from Motorola/Freescale SPI Block Guide V03.06 (CPOL/CPHA modes
0..3, MSB-first full-duplex shift/sample conventions). Shares **no** code or
imports with `verification/reference_models/spi.py`, so the reference model
grades device waveforms without circularity.

Key properties:
- Passive during reset and `MODE=1` serial program loading.
- `SpiController` schedules CS, SCLK, and MOSI transitions on its own seeded
  `DeviceTimebase` (`clock_offset_ppm` + `jitter_ns`), and checks incoming MISO
  setup stability around each sampling edge (`miso-setup`).
- `SpiDevice` watches CS, SCLK, and MOSI edge-by-edge, launches MISO bits after
  a seeded clock-to-Q propagation delay (`miso_delay_ns` on its own
  `DeviceTimebase`), and checks controller traffic for CPOL idle errors
  (`cpol-idle`), non-byte-aligned CS framing (`partial-byte`), MOSI setup
  violations (`mosi-setup`), and SCLK overspeed (`sclk-overspeed`) — refusing to
  shift response bytes when CS asserts with SCLK in an illegal CPOL state.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from .timebase import DeviceTimebase

_CTRL_FAULTS = frozenset({
    None,
    "wrong_cpol_idle",
    "partial_byte_7bits",
    "zero_mosi_setup",
})

_DEV_FAULTS = frozenset({
    None,
    "bit_reversed_lsb_first",
    "wrong_cpha_shift",
})


@dataclass
class SpiProtocolError:
    kind: str  # "cpol-idle" | "partial-byte" | "mosi-setup" | "sclk-overspeed" | "miso-setup" | "rx-mismatch" | "miso-not-released"
    detail: str
    t_ns: float


@dataclass
class SpiBurstResult:
    tx_bytes: bytes
    rx_bytes: bytes
    ok: bool = True


class SpiController:
    """Reactive 4-wire SPI controller supporting Motorola modes 0..3."""

    def __init__(
        self,
        timebase: DeviceTimebase,
        *,
        mode: int = 0,
        name: str = "spi_ctrl",
        fault_mode: str | None = None,
        min_miso_setup_ns: float = 0.0,
    ) -> None:
        if mode not in (0, 1, 2, 3):
            raise ValueError(f"SPI mode must be 0..3, got {mode!r}")
        if fault_mode not in _CTRL_FAULTS:
            raise ValueError(f"unknown SpiController fault_mode {fault_mode!r}")
        self.timebase = timebase
        self.mode = int(mode)
        self.cpol = (self.mode >> 1) & 1
        self.cpha = self.mode & 1
        self.idle_sclk = self.cpol
        self.active_sclk = 1 - self.cpol
        self.name = name
        self.fault_mode = fault_mode
        self.min_miso_setup_ps = round(float(min_miso_setup_ns) * 1000.0)

        self._queue: deque[tuple[bytes, float, bytes | None]] = deque()
        self._busy: bool = False
        self._port: Any | None = None
        self.completed_bursts: list[SpiBurstResult] = []
        self.protocol_errors: list[SpiProtocolError] = []

    @property
    def is_idle(self) -> bool:
        return not self._busy and not self._queue

    def queue_burst(
        self,
        tx_bytes: bytes | Sequence[int],
        *,
        gap_periods: float = 2.0,
        expected_rx: bytes | Sequence[int] | None = None,
    ) -> None:
        payload = bytes(int(b) & 0xFF for b in tx_bytes)
        if not payload:
            raise ValueError("SPI burst must contain at least 1 byte")
        exp: bytes | None = None
        if expected_rx is not None:
            exp = bytes(int(b) & 0xFF for b in expected_rx)
            if len(exp) != len(payload):
                raise ValueError(
                    f"expected_rx length ({len(exp)}) must match tx_bytes length ({len(payload)})"
                )
        self._queue.append((payload, float(gap_periods), exp))
        if self._port is not None:
            self._port.wake()

    async def run(self, port: Any) -> None:
        self._port = port
        if port.is_ready():
            await port.sleep_ps(1)
        await port.wait_until(lambda: port.is_stopped() or port.is_ready())
        if port.is_stopped():
            return

        init_sclk = (1 - self.idle_sclk) if self.fault_mode == "wrong_cpol_idle" else self.idle_sclk
        port.set_cs(1)
        port.set_sclk(init_sclk)
        port.set_mosi(0)
        await port.sleep_ps(2 * self.timebase.bit_period_ps())

        while not port.is_stopped():
            if not port.is_ready():
                self._busy = False
                await port.wait_until(lambda: port.is_stopped() or port.is_ready())
                if port.is_stopped():
                    return
                port.set_cs(1)
                port.set_sclk(init_sclk)
                port.set_mosi(0)
                continue

            if not self._queue:
                self._busy = False
                await port.wait_until(
                    lambda: port.is_stopped() or (not port.is_ready()) or bool(self._queue)
                )
                continue

            payload, gap_periods, expected_rx = self._queue.popleft()
            self._busy = True
            await self._execute_burst(port, payload, gap_periods, expected_rx)
            self._busy = False

    async def _execute_burst(
        self,
        port: Any,
        payload: bytes,
        gap_periods: float,
        expected_rx: bytes | None = None,
    ) -> None:
        errors_before = len(self.protocol_errors)
        bits: list[int] = []
        for b in payload:
            for k in range(7, -1, -1):
                bits.append((b >> k) & 1)
        if self.fault_mode == "partial_byte_7bits" and len(bits) >= 8:
            bits = bits[:-1]

        n_bits = len(bits)
        # Schedule 2 * n_bits + 2 half-period boundaries from the seeded timebase:
        # index 0 = CS fall, indices 1..2*n_bits = leading/trailing SCLK edges,
        # index 2*n_bits + 1 = CS rise.
        half_edges = self.timebase.schedule_frame_edges_ps(
            port.now_ps(),
            2 * n_bits + 1,
            period_scale=0.5,
        )

        cursor = port.event_cursor()
        last_miso_change_ps = -10**12
        last_miso_val = port.read_miso()

        def sync_miso_history() -> None:
            nonlocal cursor, last_miso_change_ps, last_miso_val
            cursor, evs = port.bus_events_since(cursor)
            for t_ev, _sclk, _mosi, miso_v, _cs in evs:
                if miso_v != last_miso_val:
                    last_miso_val = miso_v
                    last_miso_change_ps = t_ev

        # Assert CS
        t_cs_fall = half_edges[0]
        if t_cs_fall > port.now_ps():
            await port.sleep_ps(t_cs_fall - port.now_ps())
        port.set_cs(0)
        if self.cpha == 0 and self.fault_mode != "zero_mosi_setup":
            port.set_mosi(bits[0])

        rx_bits: list[int] = []
        sample_times_ps: list[int] = []
        miso_change_times_ps: list[int] = []

        def sync_miso_changes() -> None:
            nonlocal cursor, last_miso_change_ps, last_miso_val
            cursor, evs = port.bus_events_since(cursor)
            for t_ev, _sclk, _mosi, miso_v, _cs in evs:
                if miso_v != last_miso_val:
                    last_miso_val = miso_v
                    last_miso_change_ps = t_ev
                    miso_change_times_ps.append(t_ev)

        for i in range(n_bits):
            t_lead = half_edges[1 + 2 * i]
            t_trail = half_edges[2 + 2 * i]

            # Leading edge (idle -> active)
            if t_lead > port.now_ps():
                await port.sleep_ps(t_lead - port.now_ps())
            if self.cpha == 1 and self.fault_mode != "zero_mosi_setup":
                port.set_mosi(bits[i])
            elif self.cpha == 0 and self.fault_mode == "zero_mosi_setup":
                port.set_mosi(bits[i])
            port.set_sclk(self.active_sclk)

            if self.cpha == 0:
                sync_miso_changes()
                now_ps = port.now_ps()
                sample_times_ps.append(now_ps)
                rx_bits.append(port.read_miso())

            # Trailing edge (active -> idle)
            if t_trail > port.now_ps():
                await port.sleep_ps(t_trail - port.now_ps())
            if self.cpha == 0 and self.fault_mode != "zero_mosi_setup" and (i + 1) < n_bits:
                port.set_mosi(bits[i + 1])
            elif self.cpha == 1 and self.fault_mode == "zero_mosi_setup":
                port.set_mosi(bits[i])
            port.set_sclk(self.idle_sclk)

            if self.cpha == 1:
                sync_miso_changes()
                now_ps = port.now_ps()
                sample_times_ps.append(now_ps)
                rx_bits.append(port.read_miso())

        t_cs_rise = half_edges[2 * n_bits + 1]
        if t_cs_rise > port.now_ps():
            await port.sleep_ps(t_cs_rise - port.now_ps())
        sync_miso_changes()
        if self.min_miso_setup_ps > 0:
            for idx_s, t_s in enumerate(sample_times_ps):
                for t_m in miso_change_times_ps:
                    if abs(t_s - t_m) < self.min_miso_setup_ps:
                        self.protocol_errors.append(
                            SpiProtocolError(
                                kind="miso-setup",
                                detail=(
                                    f"MISO changed {(t_m - t_s) / 1000.0:+.2f} ns from sample edge {idx_s} "
                                    f"(window +-{self.min_miso_setup_ps / 1000.0:.2f} ns)"
                                ),
                                t_ns=t_s / 1000.0,
                            )
                        )
                        break
        if self.fault_mode == "wrong_cpol_idle":
            port.set_sclk(1 - self.idle_sclk)
        port.set_cs(1)
        t_cs_done_ns = port.now_ps() / 1000.0

        rx_bytes = bytearray()
        for b_i in range(len(rx_bits) // 8):
            val = 0
            for k in range(8):
                val = (val << 1) | rx_bits[b_i * 8 + k]
            rx_bytes.append(val)
        rx_out = bytes(rx_bytes)
        if expected_rx is not None and rx_out != expected_rx:
            self.protocol_errors.append(
                SpiProtocolError(
                    kind="rx-mismatch",
                    detail=(
                        f"MISO reply 0x{rx_out.hex()} != expected 0x{expected_rx.hex()}"
                    ),
                    t_ns=t_cs_done_ns,
                )
            )

        gap_ps = max(1_000, round(gap_periods * self.timebase.effective_bit_period_ps))
        await port.sleep_ps(gap_ps)
        miso_driven_fn = getattr(port, "is_miso_driven", None)
        if (
            miso_driven_fn is not None
            and not port.is_stopped()
            and port.is_ready()
            and port.read_cs() == 1
            and miso_driven_fn() is True
        ):
            self.protocol_errors.append(
                SpiProtocolError(
                    kind="miso-not-released",
                    detail="peripheral kept MISO actively driven while CS=1",
                    t_ns=port.now_ps() / 1000.0,
                )
            )
        self.completed_bursts.append(
            SpiBurstResult(
                tx_bytes=payload,
                rx_bytes=rx_out,
                ok=(len(self.protocol_errors) == errors_before),
            )
        )


class SpiDevice:
    """Reactive edge-by-edge 4-wire SPI peripheral supporting Motorola modes 0..3."""

    def __init__(
        self,
        timebase: DeviceTimebase,
        *,
        mode: int = 0,
        name: str = "spi_device",
        fault_mode: str | None = None,
        tx_bytes: bytes | Sequence[int] = b"",
        default_tx_byte: int = 0xFF,
        miso_delay_ns: float = 12.0,
        min_mosi_setup_ns: float = 10.0,
        min_sclk_period_ns: float = 0.0,
    ) -> None:
        if mode not in (0, 1, 2, 3):
            raise ValueError(f"SPI mode must be 0..3, got {mode!r}")
        if fault_mode not in _DEV_FAULTS:
            raise ValueError(f"unknown SpiDevice fault_mode {fault_mode!r}")
        self.timebase = timebase
        self.mode = int(mode)
        self.cpol = (self.mode >> 1) & 1
        self.cpha = self.mode & 1
        self.idle_sclk = self.cpol
        self.active_sclk = 1 - self.cpol
        self.sample_on_rising = (self.cpol == 0) == (self.cpha == 0)
        self.name = name
        self.fault_mode = fault_mode
        self.default_tx_byte = int(default_tx_byte) & 0xFF
        self.miso_delay_ns = float(miso_delay_ns)
        self.min_mosi_setup_ps = round(float(min_mosi_setup_ns) * 1000.0)
        self.min_sclk_period_ps = round(float(min_sclk_period_ns) * 1000.0)

        self._tx_queue: deque[int] = deque(int(b) & 0xFF for b in tx_bytes)
        self.received_bursts: list[bytes] = []
        self.protocol_errors: list[SpiProtocolError] = []
        self._selected: bool = False

    @property
    def is_idle(self) -> bool:
        return not self._selected

    def queue_tx(self, data: bytes | Iterable[int]) -> None:
        for b in data:
            self._tx_queue.append(int(b) & 0xFF)

    def _draw_miso_delay_ps(self) -> int:
        freq_scale = 1.0 + self.timebase.clock_offset_ppm * 1e-6
        base_ps = round((self.miso_delay_ns * 1000.0) / freq_scale)
        return max(1_000, base_ps + self.timebase.draw_jitter_ps())

    def _peek_tx_byte(self) -> int:
        if self._tx_queue:
            return self._tx_queue[0]
        return self.default_tx_byte

    def _consume_tx_byte(self) -> None:
        if self._tx_queue:
            self._tx_queue.popleft()

    def _bit_of_byte(self, byte_val: int, bit_idx: int) -> int:
        if self.fault_mode == "bit_reversed_lsb_first":
            return (byte_val >> bit_idx) & 1
        return (byte_val >> (7 - bit_idx)) & 1

    async def run(self, port: Any) -> None:
        if port.is_ready():
            await port.sleep_ps(1)
        await port.wait_until(lambda: port.is_stopped() or port.is_ready())
        if port.is_stopped():
            return
        port.set_miso(0)

        cursor = port.event_cursor()
        prev_sclk = port.read_sclk()
        prev_mosi = port.read_mosi()
        prev_cs = port.read_cs()
        last_mosi_change_ps = -10**12

        burst_tainted = False
        sample_count = 0
        rx_bits: list[int] = []
        cur_tx_byte = self.default_tx_byte
        tx_bit_idx = 0
        last_sample_edge_ps: int | None = None
        pending_miso: tuple[int, int] | None = None  # (due_ps, level)

        while not port.is_stopped():
            if not port.is_ready():
                self._selected = False
                pending_miso = None
                await port.wait_until(lambda: port.is_stopped() or port.is_ready())
                if port.is_stopped():
                    return
                port.set_miso(0)
                cursor = port.event_cursor()
                prev_sclk = port.read_sclk()
                prev_mosi = port.read_mosi()
                prev_cs = port.read_cs()
                continue

            now = port.now_ps()
            if pending_miso is not None and pending_miso[0] <= now:
                port.set_miso(pending_miso[1])
                pending_miso = None

            cursor, events = port.bus_events_since(cursor)
            for t_ps, sclk, mosi, _miso, cs in events:
                if mosi != prev_mosi:
                    last_mosi_change_ps = t_ps

                # CS falling edge: select peripheral
                if prev_cs == 1 and cs == 0:
                    self._selected = True
                    sample_count = 0
                    rx_bits = []
                    last_sample_edge_ps = None
                    burst_tainted = (sclk != self.idle_sclk)
                    if burst_tainted:
                        self.protocol_errors.append(
                            SpiProtocolError(
                                kind="cpol-idle",
                                detail=f"CS asserted while SCLK={sclk}, expected CPOL={self.cpol}",
                                t_ns=t_ps / 1000.0,
                            )
                        )
                    else:
                        cur_tx_byte = self._peek_tx_byte()
                        tx_bit_idx = 0
                        if self.cpha == 0 and self.fault_mode != "wrong_cpha_shift":
                            bit0 = self._bit_of_byte(cur_tx_byte, 0)
                            tx_bit_idx = 1
                            pending_miso = (t_ps + self._draw_miso_delay_ps(), bit0)

                # Active burst SCLK edges
                elif prev_cs == 0 and cs == 0 and sclk != prev_sclk:
                    is_rising = (prev_sclk == 0 and sclk == 1)
                    is_sample_edge = (is_rising == self.sample_on_rising)

                    if is_sample_edge:
                        if (
                            self.min_sclk_period_ps > 0
                            and last_sample_edge_ps is not None
                            and (t_ps - last_sample_edge_ps) < self.min_sclk_period_ps - 1
                        ):
                            self.protocol_errors.append(
                                SpiProtocolError(
                                    kind="sclk-overspeed",
                                    detail=(
                                        f"SCLK period {(t_ps - last_sample_edge_ps) / 1000.0:.2f} ns "
                                        f"< {self.min_sclk_period_ps / 1000.0:.2f} ns minimum"
                                    ),
                                    t_ns=t_ps / 1000.0,
                                )
                            )
                        last_sample_edge_ps = t_ps

                        setup_ps = t_ps - last_mosi_change_ps
                        if self.min_mosi_setup_ps > 0 and setup_ps < self.min_mosi_setup_ps:
                            self.protocol_errors.append(
                                SpiProtocolError(
                                    kind="mosi-setup",
                                    detail=(
                                        f"MOSI setup {setup_ps / 1000.0:.2f} ns < "
                                        f"{self.min_mosi_setup_ps / 1000.0:.2f} ns at sample edge {sample_count}"
                                    ),
                                    t_ns=t_ps / 1000.0,
                                )
                            )
                        rx_bits.append(mosi)
                        sample_count += 1
                        if not burst_tainted and (sample_count % 8) == 1:
                            self._consume_tx_byte()

                        # Faulty peripheral clocks MISO ON the sampling edge (+ t_V propagation delay)
                        if not burst_tainted and self.fault_mode == "wrong_cpha_shift":
                            if tx_bit_idx >= 8:
                                cur_tx_byte = self._peek_tx_byte()
                                tx_bit_idx = 0
                            b_lvl = self._bit_of_byte(cur_tx_byte, tx_bit_idx)
                            tx_bit_idx += 1
                            pending_miso = (t_ps + min(5_000, self._draw_miso_delay_ps()), b_lvl)
                    else:
                        # Shift edge!
                        if not burst_tainted and self.fault_mode != "wrong_cpha_shift":
                            if tx_bit_idx >= 8:
                                cur_tx_byte = self._peek_tx_byte()
                                tx_bit_idx = 0
                            b_lvl = self._bit_of_byte(cur_tx_byte, tx_bit_idx)
                            tx_bit_idx += 1
                            pending_miso = (t_ps + self._draw_miso_delay_ps(), b_lvl)

                # CS rising edge: deselect peripheral
                elif prev_cs == 0 and cs == 1:
                    self._selected = False
                    pending_miso = None
                    if sclk != self.idle_sclk:
                        self.protocol_errors.append(
                            SpiProtocolError(
                                kind="cpol-idle",
                                detail=f"CS released while SCLK={sclk}, expected CPOL={self.cpol}",
                                t_ns=t_ps / 1000.0,
                            )
                        )
                    if sample_count == 0 or (sample_count % 8) != 0:
                        self.protocol_errors.append(
                            SpiProtocolError(
                                kind="partial-byte",
                                detail=f"CS window had {sample_count} sample edges (not a positive multiple of 8)",
                                t_ns=t_ps / 1000.0,
                            )
                        )
                    elif not burst_tainted:
                        out = bytearray()
                        for bi in range(sample_count // 8):
                            val = 0
                            for k in range(8):
                                val = (val << 1) | rx_bits[bi * 8 + k]
                            out.append(val)
                        self.received_bursts.append(bytes(out))

                prev_sclk = sclk
                prev_mosi = mosi
                prev_cs = cs

            now = port.now_ps()
            if pending_miso is not None and pending_miso[0] <= now:
                continue
            timeout = None if pending_miso is None else max(0, pending_miso[0] - now)
            cur_snap = cursor
            await port.wait_until(
                lambda c=cur_snap: (
                    port.is_stopped()
                    or (not port.is_ready())
                    or port.event_cursor() != c
                ),
                timeout_ps=timeout,
            )
