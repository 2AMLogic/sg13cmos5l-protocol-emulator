"""Independent reactive I2C controller and target bus devices (issue #884).

Written directly from NXP UM10204 Rev. 6 (2014) Table 10 Standard-mode (100 kHz)
and Fast-mode (400 kHz) timing rules. Shares **no** code or imports with
`verification/reference_models/i2c.py`, so the reference model grades device
waveforms without circularity.

Key properties:
- Open-drain only (`0` pulls low, `1` releases to pull-up); passive during reset
  and `MODE=1` serial program loading.
- Independent seeded `DeviceTimebase` (`clock_offset_ppm` + `jitter_ns`) on both
  `I2cController` (phase timing) and `I2cTarget` (SDA ACK/read-bit response
  delay and optional SCL clock-stretch hold time).
- `I2cTarget` checks incoming controller traffic for UM10204 Table-10 timing
  violations (`t_HD;STA`, `t_SU;STA`, `t_SU;STO`, `t_LOW`, `t_HIGH`, `f_SCL`
  period), partial-byte START/STOP framing errors, and missing read NACKs, and
  never helps a misaddressed or malformed transfer.
- `I2cController` checks target replies for unexpected NACKs (aborting remaining
  write bytes cleanly with STOP), SDA instability while SCL is high, stuck-low
  bus lines, and excessive target clock stretching (`stretch-timeout`).
"""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .timebase import DeviceTimebase

# UM10204 Rev. 6 Table 10 AC limits, keyed by fast_mode (False=Standard, True=Fast).
_MIN_T_LOW_NS = {False: 4700.0, True: 1300.0}
_MIN_T_HIGH_NS = {False: 4000.0, True: 600.0}
_MIN_T_HD_STA_NS = {False: 4000.0, True: 600.0}
_MIN_T_SU_STA_NS = {False: 4700.0, True: 600.0}
_MIN_T_SU_STO_NS = {False: 4000.0, True: 600.0}
_MIN_T_BUF_NS = {False: 4700.0, True: 1300.0}
_MIN_PERIOD_NS = {False: 10_000.0, True: 2500.0}
_MIN_T_SU_DAT_NS = {False: 250.0, True: 100.0}

_CTRL_FAULTS = frozenset({
    None,
    "short_stop_setup",
    "overspeed_clock",
    "short_start_hold",
})

_TGT_FAULTS = frozenset({
    None,
    "sda_change_while_scl_high",
    "stuck_sda_low",
})


@dataclass
class I2cProtocolError:
    kind: str  # "timing" | "partial-byte" | "missing-read-nack" | "unexpected-nack" | "sda-unstable-high" | "bus-stuck" | "stretch-timeout"
    detail: str
    t_ns: float


@dataclass
class I2cQueuedTransfer:
    address: int
    write_data: bytes
    read_len: int
    use_repeated_start: bool


@dataclass
class I2cTransferResult:
    address: int
    write_data: bytes
    acks: list[bool]
    read_data: bytes
    stretched_clocks: int
    ok: bool
    t_start_ns: float = 0.0
    t_stop_ns: float = 0.0


class I2cController:
    """Reactive open-drain I2C controller with independent seeded time-base."""

    def __init__(
        self,
        timebase: DeviceTimebase,
        *,
        fast_mode: bool = True,
        name: str = "i2c_ctrl",
        fault_mode: str | None = None,
        max_stretch_ns: float = 250_000.0,
    ) -> None:
        if fault_mode not in _CTRL_FAULTS:
            raise ValueError(f"unknown I2cController fault_mode {fault_mode!r}")
        self.timebase = timebase
        self.fast_mode = bool(fast_mode)
        self.name = name
        self.fault_mode = fault_mode
        self.max_stretch_ns = float(max_stretch_ns)

        self._queue: deque[I2cQueuedTransfer] = deque()
        self._busy: bool = False
        self._port: Any | None = None
        self.completed_transfers: list[I2cTransferResult] = []
        self.protocol_errors: list[I2cProtocolError] = []

    @property
    def is_idle(self) -> bool:
        return not self._busy and not self._queue

    def queue_write(self, address: int, data: bytes | Sequence[int]) -> None:
        self._validate_addr(address)
        self._queue.append(
            I2cQueuedTransfer(int(address), bytes(data), read_len=0, use_repeated_start=False)
        )
        if self._port is not None:
            self._port.wake()

    def queue_read(self, address: int, read_len: int) -> None:
        self._validate_addr(address)
        if read_len < 1:
            raise ValueError("read_len must be >= 1")
        self._queue.append(
            I2cQueuedTransfer(int(address), b"", read_len=int(read_len), use_repeated_start=False)
        )
        if self._port is not None:
            self._port.wake()

    def queue_write_read(
        self,
        address: int,
        write_data: bytes | Sequence[int],
        read_len: int,
    ) -> None:
        self._validate_addr(address)
        wbytes = bytes(write_data)
        if not wbytes or read_len < 1:
            raise ValueError("queue_write_read requires non-empty write_data and read_len >= 1")
        self._queue.append(
            I2cQueuedTransfer(
                int(address),
                wbytes,
                read_len=int(read_len),
                use_repeated_start=True,
            )
        )
        if self._port is not None:
            self._port.wake()

    @staticmethod
    def _validate_addr(address: int) -> None:
        if not (0x08 <= int(address) <= 0x77):
            raise ValueError(f"I2C static 7-bit address out of range 0x08..0x77: 0x{address:02x}")

    def _freq_scale(self) -> float:
        return 1.0 + self.timebase.clock_offset_ppm * 1e-6

    def _phase_ps(self, nominal_ns: float) -> int:
        scaled_ps = (nominal_ns * 1000.0) / self._freq_scale()
        return max(2_000, round(scaled_ps) + self.timebase.draw_jitter_ps())

    def _clock_timings_ns(self) -> tuple[float, float, float, float, float, float]:
        fm = self.fast_mode
        min_low = _MIN_T_LOW_NS[fm]
        min_high = _MIN_T_HIGH_NS[fm]
        min_per = _MIN_PERIOD_NS[fm]
        eff_per = max(self.timebase.nominal_bit_period_ns, min_per * 1.12)
        low_ns = max(min_low * 1.15, 0.54 * eff_per)
        high_ns = max(min_high * 1.20, eff_per - low_ns)
        hd_sta_ns = _MIN_T_HD_STA_NS[fm] * 1.22
        su_sta_ns = _MIN_T_SU_STA_NS[fm] * 1.22
        su_sto_ns = _MIN_T_SU_STO_NS[fm] * 1.22
        buf_ns = _MIN_T_BUF_NS[fm] * 1.20

        if self.fault_mode == "overspeed_clock":
            low_ns = min_low * 0.72
            high_ns = min_high * 0.85
        elif self.fault_mode == "short_stop_setup":
            su_sto_ns = _MIN_T_SU_STO_NS[fm] * 0.40
        elif self.fault_mode == "short_start_hold":
            hd_sta_ns = _MIN_T_HD_STA_NS[fm] * 0.40

        return low_ns, high_ns, hd_sta_ns, su_sta_ns, su_sto_ns, buf_ns

    async def run(self, port: Any) -> None:
        self._port = port
        if port.is_ready():
            await port.sleep_ps(1)
        await port.wait_until(lambda: port.is_stopped() or port.is_ready())
        if port.is_stopped():
            return
        port.set_scl(1)
        port.set_sda(1)
        await port.sleep_ps(self._phase_ps(_MIN_T_BUF_NS[self.fast_mode]))

        while not port.is_stopped():
            if not port.is_ready():
                self._busy = False
                await port.wait_until(lambda: port.is_stopped() or port.is_ready())
                if port.is_stopped():
                    return
                port.set_scl(1)
                port.set_sda(1)
                continue

            if not self._queue:
                self._busy = False
                await port.wait_until(
                    lambda: port.is_stopped() or (not port.is_ready()) or bool(self._queue)
                )
                continue

            xfer = self._queue.popleft()
            self._busy = True
            await self._execute_transfer(port, xfer)
            self._busy = False

    async def _release_scl_and_wait_high(self, port: Any) -> tuple[bool, bool]:
        """Release SCL and wait for open-drain pull-up (honouring target clock stretching).

        Returns `(ok, was_stretched)`.
        """
        t_rel_ps = port.now_ps()
        port.set_scl(1)
        if port.read_scl() == 1:
            return True, False
        max_wait_ps = max(1_000, round(self.max_stretch_ns * 1000.0))
        released = await port.wait_until(
            lambda: port.is_stopped() or (not port.is_ready()) or port.read_scl() == 1,
            timeout_ps=max_wait_ps,
        )
        held_ns = (port.now_ps() - t_rel_ps) / 1000.0
        was_stretched = held_ns >= 0.5 * _MIN_T_LOW_NS[self.fast_mode]
        if not released or port.read_scl() != 1:
            self.protocol_errors.append(
                I2cProtocolError(
                    kind="stretch-timeout",
                    detail=(
                        f"SCL held low for {held_ns:.1f} ns past release "
                        f"(limit {self.max_stretch_ns:.1f} ns)"
                    ),
                    t_ns=port.now_ps() / 1000.0,
                )
            )
            return False, True
        return True, was_stretched

    async def _clock_bit(
        self,
        port: Any,
        sda_drive: int,
        low_ns: float,
        high_ns: float,
        *,
        check_sda_stability: bool = False,
    ) -> tuple[int, bool, bool]:
        """Clock one bit (SCL low -> SDA set -> SCL high -> sample -> SCL low).

        Returns `(sampled_sda, stretched, ok)`.
        """
        port.set_scl(0)
        low_ps = self._phase_ps(low_ns)
        shift_ps = max(1_000, low_ps // 3)
        await port.sleep_ps(shift_ps)
        port.set_sda(sda_drive)
        await port.sleep_ps(max(1_000, low_ps - shift_ps))

        scl_ok, stretched = await self._release_scl_and_wait_high(port)
        if not scl_ok:
            return 1, stretched, False

        sda_at_rise = port.read_sda()
        cursor = port.event_cursor()
        high_ps = self._phase_ps(high_ns)
        half_high_ps = max(1_000, high_ps // 2)
        await port.sleep_ps(half_high_ps)
        sampled = port.read_sda()
        await port.sleep_ps(max(1_000, high_ps - half_high_ps))

        if check_sda_stability:
            _, evs = port.bus_events_since(cursor)
            sda_levels = {sda_at_rise, sampled, port.read_sda()}
            for _t, scl_v, sda_v in evs:
                if scl_v == 1:
                    sda_levels.add(sda_v)
            if len(sda_levels) > 1:
                self.protocol_errors.append(
                    I2cProtocolError(
                        kind="sda-unstable-high",
                        detail="target changed SDA while SCL was high",
                        t_ns=port.now_ps() / 1000.0,
                    )
                )
        port.set_scl(0)
        return sampled, stretched, True

    async def _send_byte(
        self,
        port: Any,
        byte_val: int,
        low_ns: float,
        high_ns: float,
    ) -> tuple[bool, int, bool]:
        stretched_cnt = 0
        for bit_i in range(7, -1, -1):
            bit = (byte_val >> bit_i) & 1
            _s, st, ok = await self._clock_bit(port, bit, low_ns, high_ns)
            stretched_cnt += int(st)
            if not ok:
                return False, stretched_cnt, False
        ack_lvl, st, ok = await self._clock_bit(port, 1, low_ns, high_ns)
        stretched_cnt += int(st)
        return (ack_lvl == 0), stretched_cnt, ok

    async def _read_byte(
        self,
        port: Any,
        drive_ack: bool,
        low_ns: float,
        high_ns: float,
    ) -> tuple[int, int, bool]:
        stretched_cnt = 0
        val = 0
        for _ in range(8):
            bit, st, ok = await self._clock_bit(
                port,
                1,
                low_ns,
                high_ns,
                check_sda_stability=True,
            )
            stretched_cnt += int(st)
            if not ok:
                return val, stretched_cnt, False
            val = (val << 1) | (1 if bit else 0)
        _s, st, ok = await self._clock_bit(port, 0 if drive_ack else 1, low_ns, high_ns)
        stretched_cnt += int(st)
        return val, stretched_cnt, ok

    async def _issue_stop(
        self, port: Any, low_ns: float, su_sto_ns: float, buf_ns: float
    ) -> tuple[bool, float]:
        port.set_scl(0)
        low_ps = self._phase_ps(low_ns)
        shift_ps = max(1_000, low_ps // 3)
        await port.sleep_ps(shift_ps)
        port.set_sda(0)
        await port.sleep_ps(max(1_000, low_ps - shift_ps))

        scl_ok, _ = await self._release_scl_and_wait_high(port)
        if not scl_ok:
            port.set_sda(1)
            return False, port.now_ps() / 1000.0
        await port.sleep_ps(self._phase_ps(su_sto_ns))
        port.set_sda(1)
        await port.sleep_ps(1_000)
        t_stop_ns = port.now_ps() / 1000.0
        if port.read_sda() != 1:
            self.protocol_errors.append(
                I2cProtocolError(
                    kind="bus-stuck",
                    detail="SDA remained low after controller released STOP",
                    t_ns=t_stop_ns,
                )
            )
            return False, t_stop_ns
        await port.sleep_ps(self._phase_ps(buf_ns))
        return True, t_stop_ns

    async def _execute_transfer(self, port: Any, xfer: I2cQueuedTransfer) -> None:
        low_ns, high_ns, hd_sta_ns, su_sta_ns, su_sto_ns, buf_ns = self._clock_timings_ns()
        acks: list[bool] = []
        read_out = bytearray()
        stretched_total = 0
        errors_before = len(self.protocol_errors)
        t_start_ns = port.now_ps() / 1000.0

        if port.read_scl() != 1 or port.read_sda() != 1:
            self.protocol_errors.append(
                I2cProtocolError(
                    kind="bus-stuck",
                    detail=f"bus not idle before START (SCL={port.read_scl()}, SDA={port.read_sda()})",
                    t_ns=t_start_ns,
                )
            )
            self.completed_transfers.append(
                I2cTransferResult(
                    xfer.address,
                    xfer.write_data,
                    acks,
                    b"",
                    0,
                    False,
                    t_start_ns=t_start_ns,
                    t_stop_ns=t_start_ns,
                )
            )
            return

        # START condition: SDA 1 -> 0 while SCL == 1, hold t_HD;STA
        port.set_sda(0)
        await port.sleep_ps(self._phase_ps(hd_sta_ns))
        port.set_scl(0)

        has_write_leg = bool(xfer.write_data) or xfer.read_len == 0
        aborted = False

        if has_write_leg:
            addr_w = (xfer.address << 1) | 0
            acked, st, ok = await self._send_byte(port, addr_w, low_ns, high_ns)
            stretched_total += st
            acks.append(acked)
            if not ok:
                aborted = True
            elif not acked:
                self.protocol_errors.append(
                    I2cProtocolError(
                        kind="unexpected-nack",
                        detail=f"address 0x{xfer.address:02x}W NACKed by target",
                        t_ns=port.now_ps() / 1000.0,
                    )
                )
                aborted = True
            else:
                for idx, b in enumerate(xfer.write_data):
                    acked_b, st_b, ok_b = await self._send_byte(port, b, low_ns, high_ns)
                    stretched_total += st_b
                    acks.append(acked_b)
                    if not ok_b:
                        aborted = True
                        break
                    if not acked_b:
                        self.protocol_errors.append(
                            I2cProtocolError(
                                kind="unexpected-nack",
                                detail=f"write byte {idx} (0x{b:02x}) NACKed by target",
                                t_ns=port.now_ps() / 1000.0,
                            )
                        )
                        aborted = True
                        break

        if not aborted and xfer.read_len > 0:
            if xfer.use_repeated_start:
                # Repeated START: release SDA high during SCL low, release SCL high,
                # hold t_SU;STA, pull SDA low, hold t_HD;STA.
                low_ps = self._phase_ps(low_ns)
                shift_ps = max(1_000, low_ps // 3)
                await port.sleep_ps(shift_ps)
                port.set_sda(1)
                await port.sleep_ps(max(1_000, low_ps - shift_ps))
                scl_ok, st_sr = await self._release_scl_and_wait_high(port)
                stretched_total += int(st_sr)
                if not scl_ok:
                    aborted = True
                else:
                    await port.sleep_ps(self._phase_ps(su_sta_ns))
                    port.set_sda(0)
                    await port.sleep_ps(self._phase_ps(hd_sta_ns))
                    port.set_scl(0)

            if not aborted:
                addr_r = (xfer.address << 1) | 1
                acked_r, st_r, ok_r = await self._send_byte(port, addr_r, low_ns, high_ns)
                stretched_total += st_r
                acks.append(acked_r)
                if not ok_r:
                    aborted = True
                elif not acked_r:
                    self.protocol_errors.append(
                        I2cProtocolError(
                            kind="unexpected-nack",
                            detail=f"address 0x{xfer.address:02x}R NACKed by target",
                            t_ns=port.now_ps() / 1000.0,
                        )
                    )
                    aborted = True
                else:
                    for r_idx in range(xfer.read_len):
                        drive_ack = r_idx < (xfer.read_len - 1)
                        r_val, st_rb, ok_rb = await self._read_byte(
                            port, drive_ack, low_ns, high_ns
                        )
                        stretched_total += st_rb
                        acks.append(drive_ack)
                        if not ok_rb:
                            aborted = True
                            break
                        read_out.append(r_val)

        stop_ok, t_stop_ns = await self._issue_stop(port, low_ns, su_sto_ns, buf_ns)
        ok_overall = (not aborted) and stop_ok and (len(self.protocol_errors) == errors_before)
        self.completed_transfers.append(
            I2cTransferResult(
                address=xfer.address,
                write_data=xfer.write_data,
                acks=acks,
                read_data=bytes(read_out),
                stretched_clocks=stretched_total,
                ok=ok_overall,
                t_start_ns=t_start_ns,
                t_stop_ns=t_stop_ns,
            )
        )


class I2cTarget:
    """Reactive edge-by-edge open-drain I2C target with independent seeded time-base."""

    def __init__(
        self,
        timebase: DeviceTimebase,
        *,
        address: int = 0x50,
        fast_mode: bool = True,
        name: str = "i2c_target",
        fault_mode: str | None = None,
        ack_address: bool = True,
        ack_write_data: bool | Sequence[bool] = True,
        register_map: dict[int, int] | None = None,
        tx_bytes: bytes | Sequence[int] | None = None,
        response_delay_ns: float | None = None,
        stretch_after_ack_ns: float = 0.0,
        stretch_falls_ns: dict[int, float] | None = None,
    ) -> None:
        if fault_mode not in _TGT_FAULTS:
            raise ValueError(f"unknown I2cTarget fault_mode {fault_mode!r}")
        if not (0x08 <= int(address) <= 0x77):
            raise ValueError(f"I2C target address out of range 0x08..0x77: 0x{address:02x}")
        self.timebase = timebase
        self.address = int(address)
        self.fast_mode = bool(fast_mode)
        self.name = name
        self.fault_mode = fault_mode
        self.ack_address = bool(ack_address)
        self._ack_write_data = ack_write_data
        self.registers: dict[int, int] = dict(register_map or {})
        self._tx_queue: deque[int] = deque(int(b) & 0xFF for b in (tx_bytes or b""))
        self.stretch_after_ack_ns = float(stretch_after_ack_ns)
        self.stretch_falls_ns: dict[int, float] = {
            int(k): float(v) for k, v in (stretch_falls_ns or {}).items()
        }
        if response_delay_ns is None:
            response_delay_ns = 260.0 if self.fast_mode else 900.0
        self.response_delay_ns = float(response_delay_ns)

        self.reg_ptr: int = 0
        self.received_writes: list[tuple[int, bytes]] = []
        self.transmitted_reads: list[int] = []
        self.protocol_errors: list[I2cProtocolError] = []
        self._active: bool = False

    @property
    def is_idle(self) -> bool:
        return not self._active

    def _freq_scale(self) -> float:
        return 1.0 + self.timebase.clock_offset_ppm * 1e-6

    def _draw_sda_delay_ps(self) -> int:
        min_low_ps = round(_MIN_T_LOW_NS[self.fast_mode] * 1000.0)
        su_dat_ps = round(_MIN_T_SU_DAT_NS[self.fast_mode] * 1000.0)
        max_legal_ps = max(2_000, min_low_ps - su_dat_ps - 80_000)
        raw_ps = round((self.response_delay_ns * 1000.0) / self._freq_scale())
        jitter = self.timebase.draw_jitter_ps()
        return max(1_000, min(max_legal_ps, raw_ps + jitter))

    def _draw_stretch_ps(self, nominal_stretch_ns: float) -> int:
        raw_ps = round((nominal_stretch_ns * 1000.0) / self._freq_scale())
        return max(2_000, raw_ps + self.timebase.draw_jitter_ps())

    def _should_ack_write(self, byte_index: int) -> bool:
        if isinstance(self._ack_write_data, bool):
            return self._ack_write_data
        if byte_index < len(self._ack_write_data):
            return bool(self._ack_write_data[byte_index])
        return True

    def _next_read_byte(self) -> int:
        if self._tx_queue:
            val = self._tx_queue.popleft()
        else:
            val = self.registers.get(self.reg_ptr, 0xFF) & 0xFF
            self.reg_ptr = (self.reg_ptr + 1) & 0xFF
        self.transmitted_reads.append(val)
        return val

    async def run(self, port: Any) -> None:
        if port.is_ready():
            await port.sleep_ps(1)
        await port.wait_until(lambda: port.is_stopped() or port.is_ready())
        if port.is_stopped():
            return
        port.set_scl(1)
        port.set_sda(1)

        cursor = port.event_cursor()
        prev_scl = port.read_scl()
        prev_sda = port.read_sda()

        state = "IDLE"  # "IDLE" | "ADDR" | "WRITE" | "READ" | "IGNORE"
        confirmed_bits = 0
        shift_reg = 0
        sampled_at_rise = 1
        saw_sda_while_high = False
        awaiting_first_fall = False
        start_event_ps: int | None = None
        last_scl_rise_ps: int | None = None
        last_scl_fall_ps: int | None = None
        prev_data_fall_ps: int | None = None
        scl_fall_count = 0

        write_buf = bytearray()
        write_byte_idx = 0
        had_write_leg = False
        cur_read_byte = 0xFF
        awaiting_more_read = False
        tainted_no_help = False
        fault_glitch_injected = False
        suppress_own_sda_high_until_ps = -1

        pending_actions: list[tuple[int, str, int]] = []  # (due_ps, "sda"|"scl", level)

        def schedule_action(due_ps: int, line: str, level: int) -> None:
            pending_actions[:] = [(t, ln, v) for (t, ln, v) in pending_actions if ln != line]
            pending_actions.append((due_ps, line, level))
            pending_actions.sort(key=lambda x: x[0])

        def flush_write_segment() -> None:
            nonlocal had_write_leg
            if had_write_leg:
                self.received_writes.append((self.address, bytes(write_buf)))
                write_buf.clear()
                had_write_leg = False

        fm = self.fast_mode

        while not port.is_stopped():
            if not port.is_ready():
                self._active = False
                state = "IDLE"
                pending_actions.clear()
                await port.wait_until(lambda: port.is_stopped() or port.is_ready())
                if port.is_stopped():
                    return
                port.set_scl(1)
                port.set_sda(1)
                cursor = port.event_cursor()
                prev_scl = port.read_scl()
                prev_sda = port.read_sda()
                continue

            now = port.now_ps()
            while pending_actions and pending_actions[0][0] <= now:
                _due, line, lvl = pending_actions.pop(0)
                if line == "sda":
                    port.set_sda(lvl)
                else:
                    port.set_scl(lvl)

            cursor, events = port.bus_events_since(cursor)
            for t_ps, scl, sda in events:
                # 1. Check SDA change while SCL == 1 (START, Sr, STOP, or own injected glitch)
                if scl == 1 and prev_scl == 1 and sda != prev_sda:
                    saw_sda_while_high = True
                    if t_ps <= suppress_own_sda_high_until_ps:
                        prev_sda = sda
                        continue

                    if prev_sda == 1 and sda == 0:
                        # START or repeated START
                        if state != "IDLE":
                            if state != "IGNORE" and confirmed_bits != 0:
                                self.protocol_errors.append(
                                    I2cProtocolError(
                                        kind="partial-byte",
                                        detail=f"repeated START mid-byte after {confirmed_bits} bit(s)",
                                        t_ns=t_ps / 1000.0,
                                    )
                                )
                            if last_scl_rise_ps is not None:
                                su_sta_ns = (t_ps - last_scl_rise_ps) / 1000.0
                                if su_sta_ns < _MIN_T_SU_STA_NS[fm] - 1e-6:
                                    self.protocol_errors.append(
                                        I2cProtocolError(
                                            kind="timing",
                                            detail=(
                                                f"t_SU;STA {su_sta_ns:.3f} ns < "
                                                f"{_MIN_T_SU_STA_NS[fm]:.3f} ns"
                                            ),
                                            t_ns=t_ps / 1000.0,
                                        )
                                    )
                            flush_write_segment()
                        else:
                            scl_fall_count = 0

                        self._active = True
                        state = "ADDR"
                        confirmed_bits = 0
                        shift_reg = 0
                        write_buf.clear()
                        write_byte_idx = 0
                        had_write_leg = False
                        awaiting_more_read = False
                        tainted_no_help = False
                        awaiting_first_fall = True
                        start_event_ps = t_ps
                        prev_data_fall_ps = None
                        pending_actions.clear()
                        port.set_sda(1)
                        port.set_scl(1)

                    elif prev_sda == 0 and sda == 1:
                        # STOP condition
                        if state != "IDLE":
                            if state != "IGNORE" and confirmed_bits != 0:
                                self.protocol_errors.append(
                                    I2cProtocolError(
                                        kind="partial-byte",
                                        detail=f"STOP mid-byte after {confirmed_bits} bit(s)",
                                        t_ns=t_ps / 1000.0,
                                    )
                                )
                            if state == "READ" and awaiting_more_read and confirmed_bits == 0:
                                self.protocol_errors.append(
                                    I2cProtocolError(
                                        kind="missing-read-nack",
                                        detail="controller ACKed read byte then issued STOP without NACK",
                                        t_ns=t_ps / 1000.0,
                                    )
                                )
                            if last_scl_rise_ps is not None:
                                su_sto_ns = (t_ps - last_scl_rise_ps) / 1000.0
                                if su_sto_ns < _MIN_T_SU_STO_NS[fm] - 1e-6:
                                    self.protocol_errors.append(
                                        I2cProtocolError(
                                            kind="timing",
                                            detail=(
                                                f"t_SU;STO {su_sto_ns:.3f} ns < "
                                                f"{_MIN_T_SU_STO_NS[fm]:.3f} ns"
                                            ),
                                            t_ns=t_ps / 1000.0,
                                        )
                                    )
                            flush_write_segment()
                        state = "IDLE"
                        self._active = False
                        confirmed_bits = 0
                        pending_actions.clear()
                        port.set_scl(1)
                        if self.fault_mode != "stuck_sda_low":
                            port.set_sda(1)

                # 2. SCL rising edge (0 -> 1)
                if prev_scl == 0 and scl == 1:
                    last_scl_rise_ps = t_ps
                    sampled_at_rise = sda
                    saw_sda_while_high = False
                    if state not in ("IDLE", "IGNORE") and last_scl_fall_ps is not None:
                        low_ns = (t_ps - last_scl_fall_ps) / 1000.0
                        if low_ns < _MIN_T_LOW_NS[fm] - 1e-6:
                            self.protocol_errors.append(
                                I2cProtocolError(
                                    kind="timing",
                                    detail=f"t_LOW {low_ns:.3f} ns < {_MIN_T_LOW_NS[fm]:.3f} ns",
                                    t_ns=t_ps / 1000.0,
                                )
                            )
                    # Deliberate target fault: toggle SDA while SCL is high during a read bit
                    if (
                        self.fault_mode == "sda_change_while_scl_high"
                        and state == "READ"
                        and not fault_glitch_injected
                        and confirmed_bits == 0
                    ):
                        fault_glitch_injected = True
                        suppress_own_sda_high_until_ps = t_ps + 400_000
                        schedule_action(t_ps + 150_000, "sda", 1)

                # 3. SCL falling edge (1 -> 0)
                if prev_scl == 1 and scl == 0 and state != "IDLE":
                    scl_fall_count += 1
                    if awaiting_first_fall:
                        awaiting_first_fall = False
                        if start_event_ps is not None:
                            hd_sta_ns = (t_ps - start_event_ps) / 1000.0
                            if hd_sta_ns < _MIN_T_HD_STA_NS[fm] - 1e-6:
                                self.protocol_errors.append(
                                    I2cProtocolError(
                                        kind="timing",
                                        detail=(
                                            f"t_HD;STA {hd_sta_ns:.3f} ns < "
                                            f"{_MIN_T_HD_STA_NS[fm]:.3f} ns"
                                        ),
                                        t_ns=t_ps / 1000.0,
                                    )
                                )
                        last_scl_fall_ps = t_ps
                        prev_data_fall_ps = t_ps
                    else:
                        if not saw_sda_while_high and last_scl_rise_ps is not None:
                            high_ns = (t_ps - last_scl_rise_ps) / 1000.0
                            if state != "IGNORE" and high_ns < _MIN_T_HIGH_NS[fm] - 1e-6:
                                self.protocol_errors.append(
                                    I2cProtocolError(
                                        kind="timing",
                                        detail=(
                                            f"t_HIGH {high_ns:.3f} ns < "
                                            f"{_MIN_T_HIGH_NS[fm]:.3f} ns"
                                        ),
                                        t_ns=t_ps / 1000.0,
                                    )
                                )
                            if state != "IGNORE" and prev_data_fall_ps is not None:
                                period_ns = (t_ps - prev_data_fall_ps) / 1000.0
                                if period_ns < _MIN_PERIOD_NS[fm] - 1e-6:
                                    self.protocol_errors.append(
                                        I2cProtocolError(
                                            kind="timing",
                                            detail=(
                                                f"t_SCL period {period_ns:.3f} ns < "
                                                f"{_MIN_PERIOD_NS[fm]:.3f} ns"
                                            ),
                                            t_ns=t_ps / 1000.0,
                                        )
                                    )
                            prev_data_fall_ps = t_ps
                            last_scl_fall_ps = t_ps

                            # Advance confirmed data/ACK clock machine (0..7 = data, 8 = ACK)
                            if confirmed_bits < 8:
                                shift_reg = ((shift_reg << 1) | sampled_at_rise) & 0xFF
                                confirmed_bits += 1
                                if confirmed_bits == 8:
                                    # Entering 9th clock low phase (ACK slot)
                                    d_ps = self._draw_sda_delay_ps()
                                    if state == "ADDR":
                                        addr7 = (shift_reg >> 1) & 0x7F
                                        if (
                                            addr7 == self.address
                                            and self.ack_address
                                            and not tainted_no_help
                                        ):
                                            schedule_action(t_ps + d_ps, "sda", 0)
                                        else:
                                            state = "IGNORE"
                                            schedule_action(t_ps + d_ps, "sda", 1)
                                    elif state == "WRITE":
                                        b_val = shift_reg & 0xFF
                                        if not had_write_leg:
                                            self.reg_ptr = b_val
                                            had_write_leg = True
                                        write_buf.append(b_val)
                                        do_ack = (
                                            self._should_ack_write(write_byte_idx)
                                            and not tainted_no_help
                                        )
                                        write_byte_idx += 1
                                        schedule_action(t_ps + d_ps, "sda", 0 if do_ack else 1)
                                    elif state == "READ":
                                        # Release SDA for controller ACK/NACK
                                        if self.fault_mode == "stuck_sda_low":
                                            schedule_action(t_ps + d_ps, "sda", 0)
                                        else:
                                            schedule_action(t_ps + d_ps, "sda", 1)
                                elif state == "READ":
                                    # Drive next read bit (confirmed_bits is 1..7)
                                    nxt_bit = (cur_read_byte >> (7 - confirmed_bits)) & 1
                                    schedule_action(
                                        t_ps + self._draw_sda_delay_ps(), "sda", nxt_bit
                                    )
                            else:
                                # Finished 9th clock (ACK/NACK); entering next byte's bit-0 low phase
                                confirmed_bits = 0
                                ack_was_low = (sampled_at_rise == 0)
                                d_ps = self._draw_sda_delay_ps()

                                # Optional clock stretching after ACK clock
                                stretch_ns = self.stretch_falls_ns.get(scl_fall_count, 0.0)
                                if stretch_ns <= 0.0 and self.stretch_after_ack_ns > 0.0 and state != "IGNORE":
                                    stretch_ns = self.stretch_after_ack_ns
                                if stretch_ns > 0.0 and state != "IGNORE":
                                    port.set_scl(0)
                                    schedule_action(
                                        t_ps + self._draw_stretch_ps(stretch_ns), "scl", 1
                                    )

                                if state == "ADDR":
                                    rw = shift_reg & 1
                                    if ack_was_low:
                                        if rw == 0:
                                            state = "WRITE"
                                            schedule_action(t_ps + d_ps, "sda", 1)
                                        else:
                                            state = "READ"
                                            cur_read_byte = self._next_read_byte()
                                            awaiting_more_read = False
                                            schedule_action(
                                                t_ps + d_ps,
                                                "sda",
                                                (cur_read_byte >> 7) & 1,
                                            )
                                    else:
                                        state = "IGNORE"
                                        schedule_action(t_ps + d_ps, "sda", 1)
                                elif state == "WRITE":
                                    if self.fault_mode == "stuck_sda_low":
                                        schedule_action(t_ps + d_ps, "sda", 0)
                                    else:
                                        schedule_action(t_ps + d_ps, "sda", 1)
                                    if not ack_was_low:
                                        state = "IGNORE"
                                elif state == "READ":
                                    if self.fault_mode == "stuck_sda_low":
                                        awaiting_more_read = False
                                        schedule_action(t_ps + d_ps, "sda", 0)
                                    elif ack_was_low:
                                        awaiting_more_read = True
                                        cur_read_byte = self._next_read_byte()
                                        schedule_action(
                                            t_ps + d_ps,
                                            "sda",
                                            (cur_read_byte >> 7) & 1,
                                        )
                                    else:
                                        awaiting_more_read = False
                                        schedule_action(t_ps + d_ps, "sda", 1)

                            if scl_fall_count in self.stretch_falls_ns and confirmed_bits != 0:
                                st_ns = self.stretch_falls_ns[scl_fall_count]
                                if st_ns > 0.0 and state != "IGNORE":
                                    port.set_scl(0)
                                    schedule_action(
                                        t_ps + self._draw_stretch_ps(st_ns), "scl", 1
                                    )

                prev_scl = scl
                prev_sda = sda

            # Fire any action whose deadline is already <= current time, else wait
            now = port.now_ps()
            if pending_actions and pending_actions[0][0] <= now:
                continue
            next_due = pending_actions[0][0] if pending_actions else None
            timeout = None if next_due is None else max(0, next_due - now)
            cur_snap = cursor
            await port.wait_until(
                lambda c=cur_snap: (
                    port.is_stopped()
                    or (not port.is_ready())
                    or port.event_cursor() != c
                ),
                timeout_ps=timeout,
            )
