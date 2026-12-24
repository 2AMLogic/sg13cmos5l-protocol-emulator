"""Independent reactive UART 8N1 terminal (issue #879).

Implements its own 8N1 transmitter and live asynchronous start-edge receiver on
an independent seeded `DeviceTimebase`. Shares **no** code with
`verification/reference_models/uart.py`, so `UartDecoder.decode` + `check_frame`
act as an independent reference oracle.

Behaviour:
- Remains passive (holds TX idle-high only once `port.is_ready()`) during reset
  and serial program loading.
- Transmits queued bytes (1 start bit `0`, 8 data bits LSB-first, 1 stop bit `1`)
  with edges scheduled in picoseconds from `DeviceTimebase`.
- Monitors incoming chip replies live: checks start-bit stability at mid-bit,
  samples the 8 data bits and stop bit, measures actual in-frame edge drift
  against its local bit grid, reports `framing`, `timing`, and `false-start`
  protocol errors, and **never helps** a malformed frame (never masks framing
  errors and never emits `auto_reply` responses to framing-corrupted bytes).
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from .timebase import DeviceTimebase

_VALID_FAULTS = frozenset({
    None,
    "missing_stop_bit",
    "rate_error_slow",
    "rate_error_fast",
})


def _last_transition_slot(sampled_bits_10: list[int]) -> int:
    """Index `0..9` of the last level transition in `[start, d0..d7, stop]`
    starting from idle-high `1`."""
    prev = 1
    last_slot = 0
    for idx, bit in enumerate(sampled_bits_10):
        if bit != prev:
            last_slot = idx
        prev = bit
    return last_slot


@dataclass
class UartRxReport:
    data: int
    t_start_ns: float
    stop_ok: bool
    drift_pct: float


@dataclass
class UartProtocolError:
    kind: str  # "framing" | "timing" | "false-start"
    detail: str
    t_ns: float


class UartTerminal:
    """Reactive full-duplex 8N1 UART terminal with independent seeded clock."""

    def __init__(
        self,
        timebase: DeviceTimebase,
        *,
        name: str = "uart_term",
        fault_mode: str | None = None,
        max_drift_pct: float = 2.0,
        auto_reply: Callable[[int], bytes | None] | None = None,
    ) -> None:
        if fault_mode not in _VALID_FAULTS:
            raise ValueError(f"unknown UART fault_mode {fault_mode!r}")
        self.timebase = timebase
        self.name = name
        self.fault_mode = fault_mode
        self.max_drift_pct = float(max_drift_pct)
        self.auto_reply = auto_reply

        self._tx_queue: deque[tuple[int, float]] = deque()
        self._tx_busy: bool = False
        self._rx_busy: bool = False
        self._port: Any | None = None
        self.tx_count: int = 0
        self.received_frames: list[UartRxReport] = []
        self.protocol_errors: list[UartProtocolError] = []

    @property
    def is_idle(self) -> bool:
        return not self._tx_busy and not self._rx_busy and not self._tx_queue

    def queue_tx(
        self,
        data: bytes | bytearray | Iterable[int],
        *,
        gap_bits: float = 2.0,
    ) -> None:
        if gap_bits < 0.0:
            raise ValueError("gap_bits must be >= 0")
        for byte_val in data:
            b = int(byte_val)
            if not (0 <= b <= 0xFF):
                raise ValueError(f"UART byte out of range: {b}")
            self._tx_queue.append((b, float(gap_bits)))
        if self._port is not None and hasattr(self._port, "wake"):
            self._port.wake()

    def _tx_period_scale(self) -> float:
        if self.fault_mode == "rate_error_slow":
            return 1.025
        if self.fault_mode == "rate_error_fast":
            return 0.975
        return 1.0

    async def run(self, port: Any) -> None:
        """Run concurrent TX and RX loops against `port` without external runtime tasks."""
        self._port = port
        # Yield 1 ps if already marked ready so any same-tick VPI reset/load writes settle first.
        if port.is_ready():
            await port.sleep_ps(1)
        # Wait until reset and serial loading complete before touching the TX pin.
        await port.wait_until(lambda: port.is_stopped() or port.is_ready())
        if port.is_stopped():
            return
        port.set_tx(1)

        # Initial idle settle (2 bit periods) before sending queued bytes, while
        # immediately catching any start edge arriving from the chip.
        init_wait_ps = 2 * self.timebase.bit_period_ps()
        tx_ready_at_ps = port.now_ps() + init_wait_ps

        while not port.is_stopped():
            if not port.is_ready():
                self._tx_busy = False
                self._rx_busy = False
                await port.wait_until(lambda: port.is_stopped() or port.is_ready())
                if port.is_stopped():
                    return
                port.set_tx(1)
                tx_ready_at_ps = port.now_ps() + init_wait_ps
                continue

            # Coordinate concurrent full-duplex TX and RX in a single state machine
            # so no secondary coroutine needs to be spawned inside either scheduler.
            await self._step_duplex(port, tx_ready_at_ps)

    async def _step_duplex(self, port: Any, tx_ready_at_ps: int) -> None:
        """Drive scheduled TX transitions and RX bit-center samples concurrently."""
        tx_events: deque[tuple[int, int]] = deque()
        tx_done_ps: int | None = None

        rx_state = "SYNC_HIGH" if port.read_rx() == 0 else "IDLE"
        rx_start_ps = 0
        rx_samples: list[int] = []
        rx_next_sample_ps: int | None = None

        bit_ps = self.timebase.effective_bit_period_ps

        while port.is_ready() and not port.is_stopped():
            now = port.now_ps()

            # 1. Refill TX event schedule if idle and queue non-empty.
            if tx_done_ps is not None and now >= tx_done_ps:
                tx_done_ps = None
                self._tx_busy = False

            if not self._tx_busy and self._tx_queue and now >= tx_ready_at_ps:
                byte_val, gap_bits = self._tx_queue.popleft()
                self._tx_busy = True
                scale = self._tx_period_scale()
                edges = self.timebase.schedule_frame_edges_ps(now, 10, period_scale=scale)
                stop_lvl = 0 if self.fault_mode == "missing_stop_bit" else 1
                levels = [0] + [(byte_val >> i) & 1 for i in range(8)] + [stop_lvl]
                for edge_t, lvl in zip(edges[:10], levels):
                    tx_events.append((edge_t, lvl))
                # Release back to idle-high at end of stop slot, then hold gap_bits.
                tx_events.append((edges[10], 1))
                tx_done_ps = edges[10] + round(gap_bits * bit_ps * scale)
                self.tx_count += 1

            # 2. Fire any due TX transitions.
            while tx_events and tx_events[0][0] <= now:
                _t, lvl = tx_events.popleft()
                port.set_tx(lvl)

            # 3. Advance RX state machine.
            if rx_state == "SYNC_HIGH":
                if port.read_rx() == 1:
                    rx_state = "IDLE"
                    self._rx_busy = False
            if rx_state == "IDLE":
                if port.read_rx() == 0:
                    rx_state = "SAMPLING"
                    self._rx_busy = True
                    rx_start_ps = now
                    rx_samples = []
                    rx_next_sample_ps = rx_start_ps + round(0.5 * bit_ps)

            if rx_state == "SAMPLING" and rx_next_sample_ps is not None and now >= rx_next_sample_ps:
                lvl = port.read_rx()
                slot = len(rx_samples)
                if slot == 0 and lvl != 0:
                    # False start glitch!
                    self.protocol_errors.append(
                        UartProtocolError(
                            kind="false-start",
                            detail="start bit returned high before mid-bit sample",
                            t_ns=rx_start_ps / 1000.0,
                        )
                    )
                    rx_state = "IDLE" if lvl == 1 else "SYNC_HIGH"
                    self._rx_busy = (rx_state != "IDLE")
                    rx_next_sample_ps = None
                    continue

                rx_samples.append(lvl)
                if len(rx_samples) < 10:
                    k = len(rx_samples)
                    rx_next_sample_ps = rx_start_ps + round((k + 0.5) * bit_ps)
                else:
                    # All 10 slots [start, d0..d7, stop] sampled!
                    data = 0
                    for i in range(8):
                        data |= rx_samples[1 + i] << i
                    stop_ok = (rx_samples[9] == 1)
                    drift_pct = self._compute_rx_drift_pct(
                        port,
                        rx_start_ps=rx_start_ps,
                        stop_sample_ps=now,
                        sampled_bits_10=rx_samples,
                    )
                    self.received_frames.append(
                        UartRxReport(
                            data=data,
                            t_start_ns=rx_start_ps / 1000.0,
                            stop_ok=stop_ok,
                            drift_pct=drift_pct,
                        )
                    )
                    if not stop_ok:
                        self.protocol_errors.append(
                            UartProtocolError(
                                kind="framing",
                                detail=f"stop bit sampled 0 on byte 0x{data:02x}",
                                t_ns=rx_start_ps / 1000.0,
                            )
                        )
                        rx_state = "SYNC_HIGH"
                        rx_next_sample_ps = None
                    else:
                        if drift_pct > self.max_drift_pct:
                            self.protocol_errors.append(
                                UartProtocolError(
                                    kind="timing",
                                    detail=(
                                        f"in-frame edge drift {drift_pct:.3f}% exceeds "
                                        f"{self.max_drift_pct:.3f}% bound"
                                    ),
                                    t_ns=rx_start_ps / 1000.0,
                                )
                            )
                        elif self.auto_reply is not None:
                            reply = self.auto_reply(data)
                            if reply:
                                self.queue_tx(reply)
                        rx_state = "IDLE"
                        self._rx_busy = False
                        rx_next_sample_ps = None
                    continue

            # 4. Determine next wake instant or wait condition.
            deadlines: list[int] = []
            if tx_events:
                deadlines.append(tx_events[0][0])
            elif tx_done_ps is not None:
                deadlines.append(tx_done_ps)
            elif self._tx_queue and now < tx_ready_at_ps:
                deadlines.append(tx_ready_at_ps)

            if rx_next_sample_ps is not None:
                deadlines.append(rx_next_sample_ps)

            next_deadline = min(deadlines) if deadlines else None

            if rx_state == "SYNC_HIGH":
                timeout = None if next_deadline is None else max(0, next_deadline - now)
                await port.wait_until(
                    lambda: port.is_stopped() or (not port.is_ready()) or port.read_rx() == 1,
                    timeout_ps=timeout,
                )
            elif rx_state == "IDLE":
                if self._tx_queue and not self._tx_busy and now >= tx_ready_at_ps:
                    continue
                timeout = None if next_deadline is None else max(0, next_deadline - now)
                await port.wait_until(
                    lambda: (
                        port.is_stopped()
                        or (not port.is_ready())
                        or port.read_rx() == 0
                        or (bool(self._tx_queue) and not self._tx_busy and port.now_ps() >= tx_ready_at_ps)
                    ),
                    timeout_ps=timeout,
                )
            else:
                # SAMPLING: sleep until next RX sample or TX edge, whichever is sooner.
                assert next_deadline is not None
                if next_deadline > now:
                    await port.sleep_ps(next_deadline - now)

    def _compute_rx_drift_pct(
        self,
        port: Any,
        *,
        rx_start_ps: int,
        stop_sample_ps: int,
        sampled_bits_10: list[int],
    ) -> float:
        transitions = [
            t_ps
            for (t_ps, _lvl) in port.rx_transitions_since(rx_start_ps)
            if rx_start_ps < t_ps <= stop_sample_ps
        ]
        if not transitions:
            return 0.0
        last_edge_ps = transitions[-1]
        k = _last_transition_slot(sampled_bits_10)
        if k == 0:
            return 0.0
        bit_ps = self.timebase.effective_bit_period_ps
        residual_ps = last_edge_ps - (rx_start_ps + k * bit_ps)
        return 100.0 * abs(residual_ps) / bit_ps
