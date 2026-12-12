"""UM10204 Rev. 7 Table 11 / Fig. 38 dual-threshold (0.3 / 0.7 V_DD) I2C timing
analysis over `UioPads` pull-up rise / pull-low fall transitions (issue #304).

`verification/reference_models/i2c.py` grades two binary (0/1) `Signal`
waveforms and is deliberately left unchanged so existing live evidence records
(including gate-level and SDF records) stay hash-fresh. Under finite pull-up
rise time `t_r` (`rise_time_ns`) and active pull-low fall time `t_f`
(`fall_time_ns`), a single binary transition on `uio_in` places `0 -> 1` at
`0.7 V_DD` (`t_release + t_r`) and `1 -> 0` at `0.3 V_DD` (`t_pull + t_f`).
Grading that single-edge waveform directly over-counts `t_LOW` (measuring to
`0.7 V_DD` instead of `0.3 V_DD`) and `t_SU;STO` (measuring to SDA `0.7 V_DD`
instead of `0.3 V_DD`) by `+t_r` each, and does not measure `t_SU;DAT`.

This module reconstructs the paired `0.3 V_DD` (`V_IL`) and `0.7 V_DD` (`V_IH`)
comparator waveforms under the linear transport-delay model:

  * open-drain pull-up release (`0 -> 1` completing at `t_ev` in `UioPads`):
      0.3 V_DD crossing at `t_ev - rise_ns`, 0.7 V_DD crossing at `t_ev`;
  * active pull-low (`1 -> 0` completing at `t_ev` in `UioPads`):
      0.7 V_DD crossing at `t_ev - fall_ns`, 0.3 V_DD crossing at `t_ev`.

The following UM10204 Table 11 / Fig. 38 timing parameters are measured between
standard-defined threshold crossings:

  * `t_LOW`:    SCL 0.3 V_DD fall -> SCL 0.3 V_DD rise
  * `t_HIGH`:   SCL 0.7 V_DD rise -> SCL 0.7 V_DD fall
  * `t_SCL`:    SCL 0.3 V_DD fall -> next SCL 0.3 V_DD fall (f_SCL ceiling)
  * `t_HD;STA`: SDA 0.3 V_DD fall -> SCL 0.7 V_DD fall
  * `t_SU;STA`: SCL 0.7 V_DD rise -> SDA 0.7 V_DD fall
  * `t_SU;STO`: SCL 0.7 V_DD rise -> SDA 0.3 V_DD rise
  * `t_SU;DAT`: SDA settled (0.7 V_DD rise / 0.3 V_DD fall) -> SCL 0.3 V_DD rise

Note on RC exponential pre-delay: on a physical RC pull-up starting at 0 V,
crossing 0.3 V_DD takes `ln(1/0.7) / ln(7/3) * t_r ~= 0.421 * t_r` after
release and 0.7 V_DD takes `1.421 * t_r`. The transport-delay model places
0.3 V_DD at release (`0` pre-delay) and 0.7 V_DD at `t_release + t_r`, which is
conservative for `t_LOW` (no free `+0.421 * t_r` bonus) and exact for
`t_LOW + t_r + t_HIGH + t_f = t_SCL`. Full transistor-level RC transients are
characterized separately in `docs/data/spice_pad_audit.json`.

Standard library only (no cocotb).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from reference_models.i2c import (
    STRETCH_DETECT_FACTOR,
    I2cReport,
    minimum_ns,
    minimum_period_ns,
)
from reference_models.waveform import Signal

T_SU_DAT_MIN_NS: dict[bool, float] = {
    False: 250.0,
    True: 100.0,
}

T_R_MAX_NS: dict[bool, float] = {
    False: 1000.0,
    True: 300.0,
}

SWEEP_RISE_NS: dict[bool, tuple[float, ...]] = {
    False: (0.0, 120.0, 1000.0),
    True: (0.0, 120.0, 300.0),
}

_EPS = 1e-9


def _r3(val: float) -> float:
    return round(float(val), 3)


def _validate_non_negative(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a non-negative finite number, got {value!r}")
    out = float(value)
    if not math.isfinite(out) or out < 0.0:
        raise ValueError(f"{name} must be finite and >= 0, got {value!r}")
    return out


def signal_from_pad_transitions(
    transitions: Sequence[tuple[float, str]],
    t_start_ns: float,
    *,
    initial_level: int = 1,
    name: str = "",
) -> Signal:
    """Build a binary `Signal` from `UioPads.transitions[pin]` after `t_start_ns`."""
    sig = Signal(1 if initial_level else 0, name=name)
    for t_ns, lvl in transitions:
        if t_ns <= t_start_ns + _EPS:
            continue
        if lvl not in ("0", "1"):
            raise ValueError(
                f"non-logic level {lvl!r} on {name or 'signal'} at {t_ns} ns"
            )
        sig.add(float(t_ns), int(lvl))
    return sig


def threshold_signals_from_pad_transitions(
    transitions: Sequence[tuple[float, str]],
    t_start_ns: float,
    rise_ns: float,
    fall_ns: float = 0.0,
    *,
    initial_level: int = 1,
    name: str = "",
) -> tuple[Signal, Signal]:
    """Derive `(sig_0p3vdd, sig_0p7vdd)` comparator `Signal` waveforms from
    `UioPads.transitions[pin]` after `t_start_ns`."""
    tr = _validate_non_negative(rise_ns, "rise_ns")
    tf = _validate_non_negative(fall_ns, "fall_ns")
    init = 1 if initial_level else 0
    prefix = name or "pin"
    sig_lo = Signal(init, name=f"{prefix}_0p3vdd")
    sig_hi = Signal(init, name=f"{prefix}_0p7vdd")
    prev = init
    for t_ns, lvl in transitions:
        if t_ns <= t_start_ns + _EPS:
            continue
        if lvl not in ("0", "1"):
            raise ValueError(f"non-logic level {lvl!r} on {prefix} at {t_ns} ns")
        v = int(lvl)
        if v == prev:
            continue
        t = float(t_ns)
        if v == 1:
            sig_lo.add(t - tr, 1)
            sig_hi.add(t, 1)
        else:
            sig_hi.add(t - tf, 0)
            sig_lo.add(t, 0)
        prev = v
    return sig_lo, sig_hi


@dataclass(frozen=True)
class ThresholdReport:
    """UM10204 0.3 / 0.7 V_DD dual-threshold decode and timing margin report."""

    address: int
    read_bit: int
    data_bytes: list[int]
    acks: list[bool]
    stretched_clocks: int
    measurements: dict[str, float]
    limits: dict[str, float]
    margins: dict[str, float]
    violations: list[str]

    @property
    def ok(self) -> bool:
        return not self.violations

    def summary_dict(self) -> dict:
        return {
            "ok": self.ok,
            "address": self.address,
            "read_bit": self.read_bit,
            "data_bytes": list(self.data_bytes),
            "acks": list(self.acks),
            "stretched_clocks": self.stretched_clocks,
            "parameters": {
                k: {
                    "measured_ns": self.measurements[k],
                    "limit_ns": self.limits[k],
                    "margin_ns": self.margins[k],
                }
                for k in self.measurements
            },
            "violations": list(self.violations),
        }


def check_transfer_thresholds(
    scl_lo: Signal,
    scl_hi: Signal,
    sda_lo: Signal,
    sda_hi: Signal,
    *,
    fast_mode: bool | None = None,
    t0: float = 0.0,
    t1: float = float("inf"),
) -> ThresholdReport:
    """Decode and grade one controller-role I2C transfer using UM10204
    Table 11 / Figure 38 `0.3 V_DD` (`*_lo`) and `0.7 V_DD` (`*_hi`)
    threshold crossings."""
    if fast_mode is None:
        raise ValueError("fast_mode must be stated (True=Fast-mode, False=Standard)")

    scl_lo_ev = [(t, v) for (t, v) in scl_lo.transitions if t0 <= t <= t1]
    scl_hi_ev = [(t, v) for (t, v) in scl_hi.transitions if t0 <= t <= t1]
    sda_lo_ev = [(t, v) for (t, v) in sda_lo.transitions if t0 <= t <= t1]
    sda_hi_ev = [(t, v) for (t, v) in sda_hi.transitions if t0 <= t <= t1]

    sda_lo_falls = [t for (t, v) in sda_lo_ev if v == 0]
    start_pairs: list[tuple[float, float]] = []
    for t_hi, v in sda_hi_ev:
        if v == 0 and scl_hi.value_at(t_hi) == 1:
            t_lo = next((t for t in sda_lo_falls if t >= t_hi - _EPS), None)
            if t_lo is None:
                raise ValueError(f"START/Sr at {t_hi} ns never crossed 0.3 V_DD")
            start_pairs.append((t_hi, t_lo))
    if not start_pairs:
        raise ValueError("no START in window")

    start_hi, start_lo = start_pairs[0]
    stop_candidates = [
        t for (t, v) in sda_lo_ev if v == 1 and t > start_hi and scl_hi.value_at(t) == 1
    ]
    if not stop_candidates:
        raise ValueError("no STOP in window")
    stop_lo = stop_candidates[0]
    repeated_starts = [(th, tl) for (th, tl) in start_pairs[1:] if th < stop_lo]

    scl_lo_edges = [(t, v) for t, v in scl_lo_ev if start_hi <= t <= stop_lo]
    scl_hi_edges = [(t, v) for t, v in scl_hi_ev if start_hi <= t <= stop_lo]
    scl_hi_rises = [t for t, v in scl_hi_edges if v == 1]
    scl_lo_rises = [t for t, v in scl_lo_edges if v == 1]
    scl_hi_falls = [t for t, v in scl_hi_edges if v == 0]
    scl_lo_falls = [t for t, v in scl_lo_edges if v == 0]

    rise_pairs: list[tuple[float, float]] = []
    for r_hi in scl_hi_rises:
        r_lo = next((t for t in reversed(scl_lo_rises) if t <= r_hi + _EPS), None)
        if r_lo is None:
            raise ValueError(f"SCL 0.7 V_DD rise at {r_hi} ns has no 0.3 V_DD rise")
        rise_pairs.append((r_lo, r_hi))

    fall_pairs: list[tuple[float, float]] = []
    for f_hi in scl_hi_falls:
        f_lo = next((t for t in scl_lo_falls if t >= f_hi - _EPS), None)
        if f_lo is None:
            raise ValueError(f"SCL 0.7 V_DD fall at {f_hi} ns has no 0.3 V_DD fall")
        fall_pairs.append((f_hi, f_lo))

    sr_hi_times = [th for (th, _tl) in repeated_starts]
    data_rises: list[tuple[float, float]] = []
    for r_lo, r_hi in rise_pairs:
        next_fall = next((fp for fp in fall_pairs if fp[0] > r_hi), None)
        window_end = stop_lo if next_fall is None else min(next_fall[0], stop_lo)
        has_sr = any(r_hi <= ts <= window_end for ts in sr_hi_times)
        has_stop = r_hi <= stop_lo <= window_end
        if has_sr or has_stop:
            continue
        if next_fall is None and r_hi == scl_hi_rises[-1]:
            continue
        data_rises.append((r_lo, r_hi))

    measurements: dict[str, float] = {}
    limits: dict[str, float] = {}
    margins: dict[str, float] = {}
    violations: list[str] = []

    def record_param(key: str, param_label: str, measured: float, limit: float) -> None:
        m_val = _r3(measured)
        l_val = _r3(limit)
        mg_val = _r3(measured - limit)
        measurements[key] = m_val
        limits[key] = l_val
        margins[key] = mg_val
        if measured < limit - _EPS:
            violations.append(
                f"{param_label} {measured:.3f}ns < {limit:.3f}ns minimum"
            )

    t_hd_sta_limit = minimum_ns("t_HD;STA", fast_mode)
    hd_sta_vals: list[float] = []
    for ev_hi, ev_lo in [(start_hi, start_lo)] + repeated_starts:
        nf = next((fp for fp in fall_pairs if fp[0] > ev_hi), None)
        if nf is not None:
            hd_sta_vals.append(nf[0] - ev_lo)
    if hd_sta_vals:
        record_param("t_HD;STA(min)", "t_HD;STA", min(hd_sta_vals), t_hd_sta_limit)

    if repeated_starts:
        t_su_sta_limit = minimum_ns("t_SU;STA", fast_mode)
        su_sta_vals: list[float] = []
        for sr_hi, _sr_lo in repeated_starts:
            pr = next((rp for rp in reversed(rise_pairs) if rp[1] <= sr_hi), None)
            if pr is not None:
                su_sta_vals.append(sr_hi - pr[1])
        if su_sta_vals:
            record_param("t_SU;STA(min)", "t_SU;STA", min(su_sta_vals), t_su_sta_limit)

    prev_stop_rise = next((rp for rp in reversed(rise_pairs) if rp[1] <= stop_lo), None)
    if prev_stop_rise is not None:
        record_param(
            "t_SU;STO",
            "t_SU;STO",
            stop_lo - prev_stop_rise[1],
            minimum_ns("t_SU;STO", fast_mode),
        )

    sda_settles = sorted(
        [t for (t, v) in sda_hi_ev if v == 1]
        + [t for (t, v) in sda_lo_ev if v == 0]
    )

    t_low_limit = minimum_ns("t_LOW", fast_mode)
    t_high_limit = minimum_ns("t_HIGH", fast_mode)
    period_limit = minimum_period_ns(fast_mode)
    t_su_dat_limit = T_SU_DAT_MIN_NS[fast_mode]

    # Measure complete low intervals, including setup before Sr and STOP.
    lows = [
        rise - fall
        for (fall, before), (rise, after) in zip(scl_lo_edges, scl_lo_edges[1:])
        if before == 0 and after == 1
    ]
    highs: list[float] = []
    periods: list[float] = []
    su_dats: list[float] = []
    stretched = 0

    for r_lo, r_hi in data_rises:
        pf = next((fp for fp in reversed(fall_pairs) if fp[0] < r_hi), None)
        nf = next((fp for fp in fall_pairs if fp[0] > r_hi), None)
        if pf is not None and r_lo - pf[1] >= STRETCH_DETECT_FACTOR * t_low_limit:
            stretched += 1
        if nf is not None:
            highs.append(nf[0] - r_hi)
        if pf is not None and nf is not None:
            periods.append(nf[1] - pf[1])
            settles_in_clock = [
                ts for ts in sda_settles if pf[0] - _EPS <= ts < nf[0] - _EPS
            ]
            if settles_in_clock:
                su_dats.append(r_lo - max(settles_in_clock))

    if lows:
        record_param("t_LOW(min)", "t_LOW", min(lows), t_low_limit)
    if highs:
        record_param("t_HIGH(min)", "t_HIGH", min(highs), t_high_limit)
    if periods:
        record_param(
            "t_SCL(min)", "t_SCL period (f_SCL max)", min(periods), period_limit
        )
    if su_dats:
        record_param("t_SU;DAT(min)", "t_SU;DAT", min(su_dats), t_su_dat_limit)

    bits: list[int] = []
    for _r_lo, r_hi in data_rises:
        v_lo = sda_lo.value_at(r_hi)
        v_hi = sda_hi.value_at(r_hi)
        if v_lo != v_hi:
            violations.append(
                f"SDA unsettled (0.3V={v_lo}, 0.7V={v_hi}) at SCL 0.7V rise {r_hi:.3f}ns"
            )
        bits.append(v_hi)

    if len(bits) % 9 != 0:
        raise ValueError(
            f"{len(bits)} data clocks is not a whole number of 9-clock bytes"
        )
    address = 0
    for i in range(7):
        address = (address << 1) | bits[i]
    read_bit = bits[7]
    acks = [bits[8] == 0]
    data_bytes = []
    for b in range(1, len(bits) // 9):
        value = 0
        for i in range(8):
            value = (value << 1) | bits[b * 9 + i]
        data_bytes.append(value)
        acks.append(bits[b * 9 + 8] == 0)

    return ThresholdReport(
        address=address,
        read_bit=read_bit,
        data_bytes=data_bytes,
        acks=acks,
        stretched_clocks=stretched,
        measurements=measurements,
        limits=limits,
        margins=margins,
        violations=violations,
    )


def binary_margins(report: I2cReport, fast_mode: bool) -> dict[str, dict[str, float]]:
    """Summarize an `i2c.I2cReport`'s minimum measurements and signed margins
    against UM10204 Table 10/11 minimums."""
    m = report.measurements
    out: dict[str, dict[str, float]] = {}

    def put(key: str, measured: float, limit: float) -> None:
        out[key] = {
            "measured_ns": _r3(measured),
            "limit_ns": _r3(limit),
            "margin_ns": _r3(measured - limit),
        }

    hd_vals = [v for k, v in m.items() if k.startswith("t_HD;STA@")]
    if hd_vals:
        put("t_HD;STA(min)", min(hd_vals), minimum_ns("t_HD;STA", fast_mode))
    su_sta_vals = [v for k, v in m.items() if k.startswith("t_SU;STA@")]
    if su_sta_vals:
        put("t_SU;STA(min)", min(su_sta_vals), minimum_ns("t_SU;STA", fast_mode))
    if "t_SU;STO" in m:
        put("t_SU;STO", m["t_SU;STO"], minimum_ns("t_SU;STO", fast_mode))
    if "t_LOW(min)" in m:
        put("t_LOW(min)", m["t_LOW(min)"], minimum_ns("t_LOW", fast_mode))
    if "t_HIGH(min)" in m:
        put("t_HIGH(min)", m["t_HIGH(min)"], minimum_ns("t_HIGH", fast_mode))
    if "t_SCL(min)" in m:
        put("t_SCL(min)", m["t_SCL(min)"], minimum_period_ns(fast_mode))
    return out
