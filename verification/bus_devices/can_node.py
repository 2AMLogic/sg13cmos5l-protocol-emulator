"""Independent reactive CAN 2.0A bus node (issue #879).

Built directly from ISO 11898-1 standard-frame rules with its own serializer,
CRC-15 polynomial tap engine, bit stuffer, and live bit-by-bit receiver/transmitter
state machine. Shares **no** encoder, stuffer, or CRC code with
`verification/reference_models/can_2a.py`, so grading this node's output with
`CanReceiver.decode` (and using its recordings as an independent waveform source)
is genuinely non-circular.

Behaviour:
- Remains passive while `!port.is_ready()` (reset or serial load on `ui_in[0]`).
- Receives frames live, resynchronizing on recessive-to-dominant edges using its
  own `DeviceTimebase`, checking bit timing, destuffing bit-by-bit, verifying the
  15-bit CRC and CRC delimiter, and driving a dominant (`0`) wired-AND ACK pulse
  during the ACK slot **only** when the frame is error-free. Never helps a broken
  frame; reports `crc`, `stuff`, `form`, and `bit-timing` errors.
- Transmits queued frames on its own seeded `DeviceTimebase` (clock offset +
  per-edge jitter in picoseconds), arbitrates non-destructively bit-by-bit
  (switching seamlessly into live reception of the winning frame on arbitration
  loss), checks the ACK slot at 75%, and retries automatically until acknowledged
  or `max_attempts` is exhausted.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .timebase import DeviceTimebase

# CAN 2.0A polynomial x^15 + x^14 + x^10 + x^8 + x^7 + x^4 + x^3 + 1.
_CAN_CRC_TAPS = (14, 10, 8, 7, 4, 3, 0)
_CAN_CRC_MASK = sum(1 << t for t in _CAN_CRC_TAPS)
_SAMPLE_PCT = 75.0

_VALID_FAULTS = frozenset({
    None,
    "bad_crc",
    "no_stuff",
    "dominant_delimiter",
    "timing_stretch",
})


def _can_crc15_step(reg: int, bit: int) -> int:
    feedback = ((reg >> 14) ^ (bit & 1)) & 1
    shifted = (reg << 1) & 0x7FFF
    return (shifted ^ _CAN_CRC_MASK) if feedback else shifted


def _can_crc15_bits(payload_bits: list[int]) -> list[int]:
    reg = 0
    for b in payload_bits:
        reg = _can_crc15_step(reg, b)
    return [(reg >> shift) & 1 for shift in range(14, -1, -1)]


def _serialize_header_and_data(can_id: int, data: bytes, rtr: int = 0) -> list[int]:
    if not (0 <= can_id <= 0x7FF):
        raise ValueError(f"11-bit CAN ID out of range: {can_id:#x}")
    if len(data) > 8:
        raise ValueError(f"classic CAN payload length must be 0..8, got {len(data)}")
    dlc = len(data)
    bits = [0]  # SOF (dominant)
    for shift in range(10, -1, -1):
        bits.append((can_id >> shift) & 1)
    bits.append(1 if rtr else 0)  # RTR
    bits.append(0)  # IDE = 0 (standard 11-bit frame)
    bits.append(0)  # r0 reserved dominant
    for shift in range(3, -1, -1):
        bits.append((dlc >> shift) & 1)
    for byte_val in data:
        for shift in range(7, -1, -1):
            bits.append((byte_val >> shift) & 1)
    return bits


def _apply_bit_stuffing(unstuffed: list[int]) -> list[int]:
    wired: list[int] = []
    streak = 0
    prev: int | None = None
    for bit in unstuffed:
        if streak == 5:
            complement = 1 - (prev if prev is not None else 0)
            wired.append(complement)
            prev = complement
            streak = 1
        wired.append(bit)
        if bit == prev:
            streak += 1
        else:
            prev = bit
            streak = 1
    return wired


@dataclass
class CanQueuedFrame:
    can_id: int
    data: bytes
    rtr: int = 0
    max_attempts: int = 5
    corrupt_crc_attempts: set[int] = field(default_factory=set)


@dataclass
class CanRxFrame:
    can_id: int
    rtr: int
    dlc: int
    data: bytes
    t_start_ns: float
    t_end_ns: float
    acked_by_self: bool


@dataclass
class CanFrameTxResult:
    can_id: int
    data: bytes
    rtr: int
    acked: bool
    attempts: int
    arb_losses: int
    t_first_sof_ns: float
    t_done_ns: float


@dataclass
class CanProtocolError:
    kind: str  # "no-ack" | "crc" | "stuff" | "form" | "bit-timing"
    detail: str
    t_ns: float


class CanBusNode:
    """Reactive CAN 2.0A peer node with independent time-base and retry logic."""

    def __init__(
        self,
        timebase: DeviceTimebase,
        *,
        name: str = "can_node",
        ack_enabled: bool = True,
        fault_mode: str | None = None,
        max_bit_dev_pct: float = 15.0,
    ) -> None:
        if fault_mode not in _VALID_FAULTS:
            raise ValueError(f"unknown CAN fault_mode {fault_mode!r}")
        self.timebase = timebase
        self.name = name
        self.ack_enabled = bool(ack_enabled)
        self.fault_mode = fault_mode
        self.max_bit_dev_pct = float(max_bit_dev_pct)

        self._tx_queue: deque[CanQueuedFrame] = deque()
        self._busy: bool = False
        self._port: Any | None = None
        self.received_frames: list[CanRxFrame] = []
        self.tx_results: list[CanFrameTxResult] = []
        self.protocol_errors: list[CanProtocolError] = []

    @property
    def is_idle(self) -> bool:
        return not self._busy and not self._tx_queue

    def queue_frame(
        self,
        can_id: int,
        data: bytes | bytearray | list[int],
        *,
        rtr: int = 0,
        max_attempts: int = 5,
        corrupt_crc_attempts: set[int] | None = None,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        self._tx_queue.append(
            CanQueuedFrame(
                can_id=int(can_id),
                data=bytes(data),
                rtr=1 if rtr else 0,
                max_attempts=int(max_attempts),
                corrupt_crc_attempts=set(corrupt_crc_attempts or ()),
            )
        )
        if self._port is not None and hasattr(self._port, "wake"):
            self._port.wake()

    def _build_wire_frame(self, req: CanQueuedFrame, attempt: int) -> tuple[list[int], list[int]]:
        body = _serialize_header_and_data(req.can_id, req.data, req.rtr)
        crc = _can_crc15_bits(body)
        if self.fault_mode == "bad_crc" or attempt in req.corrupt_crc_attempts:
            crc[-1] ^= 1
        raw = body + crc
        if self.fault_mode == "no_stuff":
            stuffed = list(raw)
        else:
            stuffed = _apply_bit_stuffing(raw)
        crc_delim = 0 if self.fault_mode == "dominant_delimiter" else 1
        # Tail: CRC delimiter (1), ACK slot (1, recessive from transmitter),
        # ACK delimiter (1), 7 EOF bits (1).
        tail = [crc_delim] + [1] * 9
        return stuffed, tail

    async def run(self, port: Any) -> None:
        """Main reactive coroutine attached to a `VirtualCanEndpoint` or `CocotbCanEndpoint`."""
        self._port = port
        # Yield 1 ps if already marked ready so any same-tick VPI reset/load writes settle first.
        if port.is_ready():
            await port.sleep_ps(1)
        await port.wait_until(lambda: port.is_stopped() or port.is_ready())
        if port.is_stopped():
            return
        port.set_tx(1)

        # Wait 3 recessive bit times after reset/load release before starting any TX,
        # while still reacting immediately if the chip asserts SOF significantly earlier.
        startup_idle_done = False

        while not port.is_stopped():
            if not port.is_ready():
                self._busy = False
                port.set_tx(1)
                await port.wait_until(lambda: port.is_stopped() or port.is_ready())
                startup_idle_done = False
                continue

            if not startup_idle_done:
                # ISO 11898-1 bus integration: ensure bus has reached recessive idle (1)
                # before arming SOF edge detection or starting queued transmissions.
                if port.read_bus() == 0:
                    await port.wait_until(
                        lambda: port.is_stopped() or (not port.is_ready()) or port.read_bus() == 1
                    )
                    if port.is_stopped() or not port.is_ready():
                        continue

            if self._tx_queue and not startup_idle_done:
                bit_ps = self.timebase.bit_period_ps()
                sync_win_ps = max(1000, bit_ps // 10)
                idle_target_ps = port.now_ps() + 3 * bit_ps
                fell = await port.wait_until(
                    lambda: port.is_stopped() or port.read_bus() == 0,
                    timeout_ps=3 * bit_ps,
                )
                if port.is_stopped():
                    return
                startup_idle_done = True
                if fell and (idle_target_ps - port.now_ps()) > sync_win_ps:
                    self._busy = True
                    await self._receive_from_sof(port, sof_ps=port.now_ps())
                    self._busy = False
                    continue

            if self._tx_queue:
                self._busy = True
                await self._process_head_tx(port)
                self._busy = False
                continue

            # No queued TX: wait passively for a falling SOF edge or new queued TX.
            await port.wait_until(
                lambda: (
                    port.is_stopped()
                    or (not port.is_ready())
                    or port.read_bus() == 0
                    or bool(self._tx_queue)
                )
            )
            if port.is_stopped() or not port.is_ready():
                continue
            if port.read_bus() == 0:
                self._busy = True
                await self._receive_from_sof(port, sof_ps=port.now_ps())
                startup_idle_done = True
                self._busy = False

    async def _process_head_tx(self, port: Any) -> None:
        req = self._tx_queue[0]
        attempts = 0
        arb_losses = 0
        t_first_sof_ns: float | None = None
        period_scale = 1.22 if self.fault_mode == "timing_stretch" else 1.0
        bit_ps = self.timebase.bit_period_ps(period_scale=period_scale)
        sync_window_ps = max(1000, bit_ps // 10)

        while attempts < req.max_attempts:
            if port.is_stopped() or not port.is_ready():
                return

            # If bus is already dominant unless it just fell within our Sync_Seg window,
            # yield and receive the ongoing peer frame first.
            last_fall = port.last_fall_ps()
            if port.read_bus() == 0 and (
                last_fall is None or (port.now_ps() - last_fall) > sync_window_ps
            ):
                await self._receive_from_sof(
                    port,
                    sof_ps=last_fall if last_fall is not None else port.now_ps(),
                )
                await self._wait_intermission(port)
                continue

            sof_anchor_ps = (
                last_fall
                if (port.read_bus() == 0 and last_fall is not None)
                else port.now_ps()
            )
            if t_first_sof_ns is None:
                t_first_sof_ns = sof_anchor_ps / 1000.0

            next_attempt_num = attempts + 1
            stuffed, tail = self._build_wire_frame(req, next_attempt_num)
            full_bits = stuffed + tail
            ack_bit_index = len(stuffed) + 1
            edges_ps = self.timebase.schedule_frame_edges_ps(
                sof_anchor_ps,
                len(full_bits),
                period_scale=period_scale,
            )

            lost_arb = False
            observed_prefix: list[int] = []
            acked = False

            for idx, bit_val in enumerate(full_bits):
                b_start = edges_ps[idx]
                b_end = edges_ps[idx + 1]
                if b_start > port.now_ps():
                    await port.sleep_ps(b_start - port.now_ps())
                port.set_tx(bit_val)

                sample_ps = b_start + max(1, round((b_end - b_start) * (_SAMPLE_PCT / 100.0)))
                if sample_ps > port.now_ps():
                    await port.sleep_ps(sample_ps - port.now_ps())
                bus_sample = port.read_bus()

                # Bitwise arbitration applies throughout the stuffed body (SOF..CRC);
                # focus on header + body recessive bits before the CRC delimiter.
                if idx < len(stuffed) and bit_val == 1 and bus_sample == 0:
                    # Lost arbitration! Stay recessive, hand prefix to live receiver.
                    port.set_tx(1)
                    arb_losses += 1
                    lost_arb = True
                    observed_prefix.append(0)
                    await self._continue_receiving_after_arb_loss(
                        port,
                        sof_ps=sof_anchor_ps,
                        prefix_wire_bits=observed_prefix,
                        current_bit_start_ps=b_start,
                    )
                    break

                observed_prefix.append(bus_sample)
                if idx == ack_bit_index:
                    acked = (bus_sample == 0)

                if b_end > port.now_ps():
                    await port.sleep_ps(b_end - port.now_ps())

            port.set_tx(1)
            if lost_arb:
                await self._wait_intermission(port)
                continue

            attempts = next_attempt_num
            if acked:
                await self._wait_intermission(port)
                self._tx_queue.popleft()
                self.tx_results.append(
                    CanFrameTxResult(
                        can_id=req.can_id,
                        data=req.data,
                        rtr=req.rtr,
                        acked=True,
                        attempts=attempts,
                        arb_losses=arb_losses,
                        t_first_sof_ns=t_first_sof_ns,
                        t_done_ns=port.now_ps() / 1000.0,
                    )
                )
                return

            self.protocol_errors.append(
                CanProtocolError(
                    kind="no-ack",
                    detail=f"frame id=0x{req.can_id:03x} unacknowledged on attempt {attempts}",
                    t_ns=port.now_ps() / 1000.0,
                )
            )
            await self._wait_intermission(port)

        # Exhausted max_attempts without ACK.
        self._tx_queue.popleft()
        self.tx_results.append(
            CanFrameTxResult(
                can_id=req.can_id,
                data=req.data,
                rtr=req.rtr,
                acked=False,
                attempts=attempts,
                arb_losses=arb_losses,
                t_first_sof_ns=t_first_sof_ns if t_first_sof_ns is not None else (port.now_ps() / 1000.0),
                t_done_ns=port.now_ps() / 1000.0,
            )
        )

    async def _wait_intermission(self, port: Any) -> None:
        """Wait 3 recessive intermission bit times; abort early if a peer asserts SOF."""
        bit_ps = self.timebase.bit_period_ps()
        await port.wait_until(lambda: port.read_bus() == 0, timeout_ps=3 * bit_ps)

    async def _receive_from_sof(self, port: Any, *, sof_ps: int) -> None:
        await self._receive_core(
            port,
            sof_ps=sof_ps,
            initial_wire_bits=[],
            first_bit_start_ps=sof_ps,
        )

    async def _continue_receiving_after_arb_loss(
        self,
        port: Any,
        *,
        sof_ps: int,
        prefix_wire_bits: list[int],
        current_bit_start_ps: int,
    ) -> None:
        bit_ps = self.timebase.bit_period_ps()
        nominal_end = current_bit_start_ps + bit_ps
        rem = nominal_end - port.now_ps()
        next_start = nominal_end
        if rem > 0:
            # Current bit sampled 0, so a 1->0 edge inside Phase_Seg2 would require a rise first.
            await port.sleep_ps(rem)
        await self._receive_core(
            port,
            sof_ps=sof_ps,
            initial_wire_bits=prefix_wire_bits,
            first_bit_start_ps=next_start,
        )

    async def _sample_one_rx_bit(self, port: Any, bit_start_ps: int) -> tuple[int, int, int]:
        """Sample one wire bit with ISO 11898-1 Phase_Seg1 / Phase_Seg2 resync.

        Returns `(sampled_level, effective_bit_start_ps, next_bit_start_ps)`.
        """
        bit_ps = self.timebase.bit_period_ps()
        sample_off = self.timebase.sample_offset_ps(_SAMPLE_PCT)
        eff_start = bit_start_ps

        # Phase_Seg1: watch for a late 1->0 transition after bit_start_ps and before sample.
        prev_lvl = port.read_bus()
        target_sample = eff_start + sample_off
        while port.now_ps() < target_sample:
            rem = target_sample - port.now_ps()
            if prev_lvl == 1:
                fell = await port.wait_until(lambda: port.read_bus() == 0, timeout_ps=rem)
                if fell and port.now_ps() < target_sample:
                    eff_start = port.now_ps()
                    target_sample = eff_start + sample_off
                    prev_lvl = 0
                    continue
            else:
                changed = await port.wait_until(lambda: port.read_bus() == 1, timeout_ps=rem)
                if changed:
                    prev_lvl = 1
                    continue
            break

        if target_sample > port.now_ps():
            await port.sleep_ps(target_sample - port.now_ps())
        sampled = port.read_bus()

        # Phase_Seg2: watch for an early 1->0 transition of the *next* bit.
        nominal_next = eff_start + bit_ps
        prev_lvl = sampled
        next_start = nominal_next
        while port.now_ps() < nominal_next:
            rem = nominal_next - port.now_ps()
            if prev_lvl == 1:
                fell = await port.wait_until(lambda: port.read_bus() == 0, timeout_ps=rem)
                if fell and port.now_ps() < nominal_next:
                    next_start = port.now_ps()
                    break
            else:
                rose = await port.wait_until(lambda: port.read_bus() == 1, timeout_ps=rem)
                if rose:
                    prev_lvl = 1
                    continue
            break

        return sampled, eff_start, next_start

    async def _receive_core(
        self,
        port: Any,
        *,
        sof_ps: int,
        initial_wire_bits: list[int],
        first_bit_start_ps: int,
    ) -> None:
        destuffed: list[int] = []
        crc_reg = 0
        run_len = 0
        last_wire: int | None = None
        need_destuffed = 19  # SOF(1) + ID(11) + RTR(1) + IDE(1) + r0(1) + DLC(4)
        dlc = 0
        stuff_error = False
        timing_flagged = False

        def ingest_wire_bit(b: int, t_ns: float) -> bool:
            """Return True while still inside the stuffed body, False on stuff error."""
            nonlocal crc_reg, run_len, last_wire, need_destuffed, dlc, stuff_error
            if run_len == 5:
                if b == last_wire:
                    stuff_error = True
                    self.protocol_errors.append(
                        CanProtocolError(
                            kind="stuff",
                            detail="six consecutive equal bits on CAN bus",
                            t_ns=t_ns,
                        )
                    )
                    return False
                last_wire = b
                run_len = 1
                return True
            destuffed.append(b)
            crc_reg = _can_crc15_step(crc_reg, b)
            if b == last_wire:
                run_len += 1
            else:
                last_wire = b
                run_len = 1
            if len(destuffed) == 19:
                raw_dlc = (
                    (destuffed[15] << 3)
                    | (destuffed[16] << 2)
                    | (destuffed[17] << 1)
                    | destuffed[18]
                )
                dlc = min(raw_dlc, 8)
                need_destuffed = 19 + 8 * dlc + 15
            return True

        for wb in initial_wire_bits:
            if not ingest_wire_bit(wb, sof_ps / 1000.0):
                break

        bit_start = first_bit_start_ps
        prev_eff_start: int | None = None
        nom_bit_ps = self.timebase.effective_bit_period_ps

        while not stuff_error and len(destuffed) < need_destuffed:
            if port.is_stopped() or not port.is_ready():
                return
            lvl, eff_start, next_start = await self._sample_one_rx_bit(port, bit_start)
            if prev_eff_start is not None and not timing_flagged:
                span = eff_start - prev_eff_start
                dev_pct = abs(span - nom_bit_ps) / nom_bit_ps * 100.0
                if dev_pct > self.max_bit_dev_pct:
                    timing_flagged = True
                    self.protocol_errors.append(
                        CanProtocolError(
                            kind="bit-timing",
                            detail=f"measured bit period {span / nom_bit_ps:.3f}x expected",
                            t_ns=eff_start / 1000.0,
                        )
                    )
            prev_eff_start = eff_start
            bit_start = next_start
            ingest_wire_bit(lvl, eff_start / 1000.0)

        if stuff_error:
            # Never ACK a stuff-corrupted frame; wait for 11 consecutive recessive bits.
            await self._wait_bus_recovery(port)
            return

        crc_ok = (crc_reg == 0)
        if not crc_ok:
            self.protocol_errors.append(
                CanProtocolError(
                    kind="crc",
                    detail=f"nonzero CRC-15 remainder 0x{crc_reg:04x}",
                    t_ns=sof_ps / 1000.0,
                )
            )

        # Tail bit 0: CRC delimiter (must be recessive 1).
        crc_delim_lvl, delim_eff_start, ack_slot_start = await self._sample_one_rx_bit(
            port, bit_start
        )
        if prev_eff_start is not None and not timing_flagged:
            span = delim_eff_start - prev_eff_start
            dev_pct = abs(span - nom_bit_ps) / nom_bit_ps * 100.0
            if dev_pct > self.max_bit_dev_pct:
                timing_flagged = True
                self.protocol_errors.append(
                    CanProtocolError(
                        kind="bit-timing",
                        detail=f"measured bit period {span / nom_bit_ps:.3f}x expected",
                        t_ns=delim_eff_start / 1000.0,
                    )
                )

        form_ok = True
        if crc_delim_lvl != 1:
            form_ok = False
            self.protocol_errors.append(
                CanProtocolError(
                    kind="form",
                    detail="CRC delimiter sampled dominant (must be recessive)",
                    t_ns=delim_eff_start / 1000.0,
                )
            )

        raw_dlc = (
            (destuffed[15] << 3)
            | (destuffed[16] << 2)
            | (destuffed[17] << 1)
            | destuffed[18]
        )
        ide_bit = destuffed[13]
        if raw_dlc > 8 or ide_bit != 0:
            form_ok = False
            self.protocol_errors.append(
                CanProtocolError(
                    kind="form",
                    detail=f"invalid standard header (IDE={ide_bit}, DLC={raw_dlc})",
                    t_ns=sof_ps / 1000.0,
                )
            )

        # Tail bit 1: ACK slot — drive dominant 0 ONLY when CRC and form are clean!
        should_ack = self.ack_enabled and crc_ok and form_ok
        ack_edges = self.timebase.schedule_frame_edges_ps(ack_slot_start, 1)
        if ack_edges[0] > port.now_ps():
            await port.sleep_ps(ack_edges[0] - port.now_ps())
        if should_ack:
            port.set_tx(0)
        ack_end_ps = ack_edges[1]
        if ack_end_ps > port.now_ps():
            await port.sleep_ps(ack_end_ps - port.now_ps())
        port.set_tx(1)

        # Tail bits 2..9: ACK delimiter (1) + 7 EOF bits (all must read recessive 1).
        cur_start = ack_end_ps
        for tail_idx in range(2, 10):
            lvl, eff_s, nxt_s = await self._sample_one_rx_bit(port, cur_start)
            cur_start = nxt_s
            if lvl != 1 and form_ok:
                form_ok = False
                self.protocol_errors.append(
                    CanProtocolError(
                        kind="form",
                        detail=f"tail bit {tail_idx} sampled dominant during ACK-delim/EOF",
                        t_ns=eff_s / 1000.0,
                    )
                )

        if crc_ok and form_ok:
            can_id = 0
            for k in range(11):
                can_id = (can_id << 1) | destuffed[1 + k]
            rtr = destuffed[12]
            payload = bytes(
                sum(destuffed[19 + 8 * m + k] << (7 - k) for k in range(8))
                for m in range(dlc)
            )
            self.received_frames.append(
                CanRxFrame(
                    can_id=can_id,
                    rtr=rtr,
                    dlc=dlc,
                    data=payload,
                    t_start_ns=sof_ps / 1000.0,
                    t_end_ns=cur_start / 1000.0,
                    acked_by_self=should_ack,
                )
            )
        # ISO 11898-1: 3 recessive intermission bits follow the 7-bit EOF.
        await self._wait_intermission(port)

    async def _wait_bus_recovery(self, port: Any) -> None:
        """Wait until 11 consecutive bit periods read recessive."""
        bit_ps = self.timebase.bit_period_ps()
        recessive_run = 0
        while recessive_run < 11 and port.is_ready() and not port.is_stopped():
            await port.sleep_ps(bit_ps)
            if port.read_bus() == 1:
                recessive_run += 1
            else:
                recessive_run = 0
