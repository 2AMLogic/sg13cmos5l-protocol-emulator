"""Independent reactive WS2812B LED strip receiver (issue #884).

Written directly from the Worldsemi WS2812B datasheet timing table (T0H=400ns,
T1H=800ns, T0L=850ns, T1L=450ns, +-150ns pulse tolerances, 1250ns +-600ns bit
period, >=50us reset latch, 24-bit G7..G0 R7..R0 B7..B0 pixel packing). Shares
**no** code or imports with `verification/reference_models/ws2812.py`, so the
reference model and `Ws2812Strip` form an independent receiver-equivalence
pair on both healthy and malformed waveforms.

Key properties:
- Measures every pulse width and reset latch timeout on the strip's own seeded
  `DeviceTimebase` (`clock_offset_ppm` + `jitter_ns`).
- Latches frames live when DIN stays low across the strip's 50 us local reset
  timer — no post-capture flush required.
- Checks chip output for leading-reset Violations (`leading-reset`), illegal
  high pulse widths (`high-width`), illegal inter-bit low widths (`low-width`),
  out-of-range bit periods (`bit-period`), and non-24-bit pixel counts
  (`partial-pixel`), refusing to latch corrupted frames onto `current_pixels`
  ("never helps the chip").
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .timebase import DeviceTimebase

# Worldsemi WS2812B datasheet pulse windows in picoseconds.
_T0H_MIN_PS, _T0H_MAX_PS = 250_000, 550_000
_T1H_MIN_PS, _T1H_MAX_PS = 650_000, 950_000
_T0L_MIN_PS, _T0L_MAX_PS = 700_000, 1_000_000
_T1L_MIN_PS, _T1L_MAX_PS = 300_000, 600_000
_PER_MIN_PS, _PER_MAX_PS = 650_000, 1_850_000
_RES_MIN_PS = 50_000_000

_STRIP_FAULTS = frozenset({
    None,
    "rgb_order",
    "miscalibrated_clock_40pct",
})


@dataclass
class Ws2812ProtocolError:
    kind: str  # "idle-high" | "leading-reset" | "high-width" | "low-width" | "bit-period" | "partial-pixel"
    detail: str
    t_ns: float


class Ws2812Strip:
    """Reactive WS2812B LED chain receiver with independent seeded oscillator."""

    def __init__(
        self,
        timebase: DeviceTimebase,
        *,
        num_pixels: int | None = None,
        require_leading_reset: bool = True,
        name: str = "ws2812_strip",
        fault_mode: str | None = None,
    ) -> None:
        if fault_mode not in _STRIP_FAULTS:
            raise ValueError(f"unknown Ws2812Strip fault_mode {fault_mode!r}")
        if num_pixels is not None and num_pixels < 1:
            raise ValueError("num_pixels must be >= 1 or None")
        self.timebase = timebase
        self.num_pixels = num_pixels
        self.require_leading_reset = bool(require_leading_reset)
        self.name = name
        self.fault_mode = fault_mode

        self.current_pixels: list[tuple[int, int, int]] = (
            [(0, 0, 0)] * num_pixels if num_pixels is not None else []
        )
        self.latched_frames: list[list[tuple[int, int, int]]] = []
        self.latch_timestamps_ps: list[int] = []
        self.measured_high_widths_ps: list[int] = []
        self.measured_low_widths_ps: list[int] = []
        self.protocol_errors: list[Ws2812ProtocolError] = []
        self._in_frame: bool = False

    @property
    def is_idle(self) -> bool:
        return not self._in_frame

    def _freq_scale(self) -> float:
        scale = 1.0 + self.timebase.clock_offset_ppm * 1e-6
        if self.fault_mode == "miscalibrated_clock_40pct":
            scale *= 1.45
        return scale

    def _perceive_interval_ps(self, wire_delta_ps: int) -> int:
        scaled = round(wire_delta_ps * self._freq_scale())
        return max(1, scaled + self.timebase.draw_jitter_ps())

    def _next_reset_timeout_wire_ps(self) -> int:
        """Actual wire duration (ps) at which the strip's local 50 us timer fires."""
        local_target_ps = _RES_MIN_PS + self.timebase.draw_jitter_ps()
        return max(1_000, round(local_target_ps / self._freq_scale()))

    def _unpack_pixels(self, bits: list[int]) -> list[tuple[int, int, int]]:
        pixels: list[tuple[int, int, int]] = []
        n_px = len(bits) // 24
        if self.num_pixels is not None:
            n_px = min(n_px, self.num_pixels)
        for p in range(n_px):
            word = 0
            for b in bits[p * 24 : (p + 1) * 24]:
                word = (word << 1) | b
            c0 = (word >> 16) & 0xFF
            c1 = (word >> 8) & 0xFF
            c2 = word & 0xFF
            if self.fault_mode == "rgb_order":
                # Deliberate fault: interprets wire bytes as R,G,B instead of G,R,B
                pixels.append((c1, c0, c2))
            else:
                pixels.append((c0, c1, c2))
        return pixels

    async def run(self, port: Any) -> None:
        if port.is_ready():
            await port.sleep_ps(1)
        await port.wait_until(lambda: port.is_stopped() or port.is_ready())
        if port.is_stopped():
            return

        ready_start_ps = port.now_ps()
        cursor = port.event_cursor()
        prev_din = port.read_din()
        if prev_din != 0:
            self.protocol_errors.append(
                Ws2812ProtocolError(
                    kind="idle-high",
                    detail="DIN was high at run start (WS2812 line must idle low)",
                    t_ns=ready_start_ps / 1000.0,
                )
            )

        saw_any_rise = False
        last_rise_ps: int | None = None
        last_fall_ps: int | None = None
        last_bit_val: int | None = None
        last_high_measured_ps: int = 0
        open_bits: list[int] = []
        frame_tainted = False
        latch_deadline_ps: int | None = None

        while not port.is_stopped():
            if not port.is_ready():
                self._in_frame = False
                open_bits.clear()
                latch_deadline_ps = None
                await port.wait_until(lambda: port.is_stopped() or port.is_ready())
                if port.is_stopped():
                    return
                ready_start_ps = port.now_ps()
                cursor = port.event_cursor()
                prev_din = port.read_din()
                saw_any_rise = False
                last_rise_ps = None
                last_fall_ps = None
                continue

            cursor, events = port.bus_events_since(cursor)
            for t_ps, din in events:
                if din == prev_din:
                    continue

                # If a reset latch deadline already passed BEFORE this edge, fire it first!
                if (
                    latch_deadline_ps is not None
                    and prev_din == 0
                    and t_ps >= latch_deadline_ps
                ):
                    self._finish_reset_latch(
                        latch_deadline_ps,
                        open_bits,
                        frame_tainted,
                    )
                    open_bits = []
                    frame_tainted = False
                    last_fall_ps = None
                    last_bit_val = None
                    latch_deadline_ps = None
                    self._in_frame = False

                if prev_din == 0 and din == 1:
                    # Rising edge: start of a bit's high pulse
                    if not saw_any_rise:
                        saw_any_rise = True
                        lead_ps = self._perceive_interval_ps(t_ps - ready_start_ps)
                        if self.require_leading_reset and lead_ps < _RES_MIN_PS:
                            self.protocol_errors.append(
                                Ws2812ProtocolError(
                                    kind="leading-reset",
                                    detail=(
                                        f"leading low {lead_ps / 1000.0:.0f} ns < "
                                        f"{_RES_MIN_PS / 1000.0:.0f} ns RES minimum"
                                    ),
                                    t_ns=t_ps / 1000.0,
                                )
                            )
                    elif last_fall_ps is not None:
                        # Inter-bit low (shorter than reset threshold, otherwise latched above)
                        low_meas_ps = self._perceive_interval_ps(t_ps - last_fall_ps)
                        self.measured_low_widths_ps.append(low_meas_ps)
                        if last_bit_val == 0 and not (_T0L_MIN_PS <= low_meas_ps <= _T0L_MAX_PS):
                            frame_tainted = True
                            self.protocol_errors.append(
                                Ws2812ProtocolError(
                                    kind="low-width",
                                    detail=f"T0L {low_meas_ps / 1000.0:.0f} ns outside [700, 1000] ns",
                                    t_ns=last_fall_ps / 1000.0,
                                )
                            )
                        elif last_bit_val == 1 and not (_T1L_MIN_PS <= low_meas_ps <= _T1L_MAX_PS):
                            frame_tainted = True
                            self.protocol_errors.append(
                                Ws2812ProtocolError(
                                    kind="low-width",
                                    detail=f"T1L {low_meas_ps / 1000.0:.0f} ns outside [300, 600] ns",
                                    t_ns=last_fall_ps / 1000.0,
                                )
                            )
                        period_ps = last_high_measured_ps + low_meas_ps
                        if not (_PER_MIN_PS <= period_ps <= _PER_MAX_PS):
                            frame_tainted = True
                            self.protocol_errors.append(
                                Ws2812ProtocolError(
                                    kind="bit-period",
                                    detail=f"bit period {period_ps / 1000.0:.0f} ns outside [650, 1850] ns",
                                    t_ns=(last_rise_ps or t_ps) / 1000.0,
                                )
                            )

                    self._in_frame = True
                    last_rise_ps = t_ps
                    latch_deadline_ps = None

                elif prev_din == 1 and din == 0:
                    # Falling edge: classify bit's high pulse and arm 50 us reset latch timer
                    if last_rise_ps is not None:
                        high_meas_ps = self._perceive_interval_ps(t_ps - last_rise_ps)
                        self.measured_high_widths_ps.append(high_meas_ps)
                        last_high_measured_ps = high_meas_ps
                        if _T0H_MIN_PS <= high_meas_ps <= _T0H_MAX_PS:
                            last_bit_val = 0
                            open_bits.append(0)
                        elif _T1H_MIN_PS <= high_meas_ps <= _T1H_MAX_PS:
                            last_bit_val = 1
                            open_bits.append(1)
                        else:
                            last_bit_val = None
                            open_bits.append(0)
                            frame_tainted = True
                            self.protocol_errors.append(
                                Ws2812ProtocolError(
                                    kind="high-width",
                                    detail=(
                                        f"high pulse {high_meas_ps / 1000.0:.0f} ns fits neither "
                                        "T0H [250, 550] ns nor T1H [650, 950] ns"
                                    ),
                                    t_ns=last_rise_ps / 1000.0,
                                )
                            )
                        last_fall_ps = t_ps
                        latch_deadline_ps = t_ps + self._next_reset_timeout_wire_ps()

                prev_din = din

            now = port.now_ps()
            if latch_deadline_ps is not None and prev_din == 0 and now >= latch_deadline_ps:
                self._finish_reset_latch(latch_deadline_ps, open_bits, frame_tainted)
                open_bits = []
                frame_tainted = False
                last_fall_ps = None
                last_bit_val = None
                latch_deadline_ps = None
                self._in_frame = False
                continue

            timeout = None if latch_deadline_ps is None else max(0, latch_deadline_ps - now)
            cur_snap = cursor
            await port.wait_until(
                lambda c=cur_snap: (
                    port.is_stopped()
                    or (not port.is_ready())
                    or port.event_cursor() != c
                ),
                timeout_ps=timeout,
            )

    def _finish_reset_latch(
        self,
        latch_ps: int,
        open_bits: list[int],
        frame_tainted: bool,
    ) -> None:
        if not open_bits:
            return
        self.latch_timestamps_ps.append(latch_ps)
        if len(open_bits) % 24 != 0:
            self.protocol_errors.append(
                Ws2812ProtocolError(
                    kind="partial-pixel",
                    detail=f"frame of {len(open_bits)} bits is not a whole number of 24-bit pixels",
                    t_ns=latch_ps / 1000.0,
                )
            )
            return
        if frame_tainted:
            return
        pixels = self._unpack_pixels(open_bits)
        self.latched_frames.append(pixels)
        if self.num_pixels is not None:
            updated = list(self.current_pixels)
            for idx, px in enumerate(pixels):
                if idx < len(updated):
                    updated[idx] = px
            self.current_pixels = updated
        else:
            self.current_pixels = list(pixels)
