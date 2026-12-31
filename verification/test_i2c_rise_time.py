#!/usr/bin/env python3
"""Simulator-free unit tests for UM10204 0.3/0.7 V_DD dual-threshold I2C
timing analysis (`verification/i2c_rise_time.py`, issue #304).

Standard library only (no cocotb); wired into `scripts/lint-manifest.txt`.
"""

from __future__ import annotations

import sys
from pathlib import Path

VERIF_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(VERIF_DIR))

import i2c_rise_time as irt
from reference_models import i2c
from reference_models.waveform import Signal
from uio_pads import i2c_board

SCL_BIT = 2
SDA_BIT = 3


def _drive_synthetic_transfer(
    *,
    fast_mode: bool,
    rise_ns: float,
    fall_ns: float = 0.0,
    t_low_ns: float,
    t_high_ns: float,
    t_hd_sta_ns: float,
    t_su_sto_ns: float,
    t_su_sta_ns: float | None = None,
    t_low_before_stop_ns: float | None = None,
    t_low_before_sr_ns: float | None = None,
    sda_offset_ns: float = 0.0,
    address: int = 0x50,
    payload: int = 0x5A,
):
    pads = i2c_board(
        None,
        scl=SCL_BIT,
        sda=SDA_BIT,
        rise_time_ns=rise_ns,
        fall_time_ns=fall_ns,
    )
    scl_m = 1 << SCL_BIT
    sda_m = 1 << SDA_BIT
    pads.start_headless(0.0, uio_oe=0x00, uio_out=0x00)
    t_start = 100.0
    pads.advance_to(t_start)
    t = 500.0

    pads.update_design(t, uio_oe=sda_m, uio_out=0x00)
    t += t_hd_sta_ns

    def send_byte(byte_val: int, ack: bool) -> None:
        nonlocal t
        for idx in range(8):
            bit = (byte_val >> (7 - idx)) & 1
            prev_sda = sda_m if pads._headless_oe[7 - SDA_BIT] == "1" else 0
            if sda_offset_ns > 0.0:
                pads.update_design(t, uio_oe=scl_m | prev_sda, uio_out=0x00)
                if idx == 0:
                    pads.release(SDA_BIT)
                pads.update_design(
                    t + sda_offset_ns,
                    uio_oe=scl_m | (0 if bit else sda_m),
                    uio_out=0x00,
                )
            else:
                pads.update_design(
                    t, uio_oe=scl_m | (0 if bit else sda_m), uio_out=0x00
                )
                if idx == 0:
                    pads.release(SDA_BIT)
            t += t_low_ns
            pads.update_design(t, uio_oe=(0 if bit else sda_m), uio_out=0x00)
            t += t_high_ns
        pads.update_design(t, uio_oe=scl_m, uio_out=0x00)
        if ack:
            pads.advance_to(t + 20.0)
            pads.pull_low(SDA_BIT)
        else:
            pads.advance_to(t + 20.0)
            pads.release(SDA_BIT)
        t += t_low_ns
        pads.update_design(t, uio_oe=0x00, uio_out=0x00)
        t += t_high_ns

    send_byte((address << 1) | 0, ack=True)
    send_byte(payload, ack=True)

    if t_su_sta_ns is not None:
        pads.update_design(t, uio_oe=scl_m, uio_out=0x00)
        pads.release(SDA_BIT)
        t += t_low_ns if t_low_before_sr_ns is None else t_low_before_sr_ns
        pads.update_design(t, uio_oe=0x00, uio_out=0x00)
        t += t_su_sta_ns
        pads.update_design(t, uio_oe=sda_m, uio_out=0x00)
        t += t_hd_sta_ns
        send_byte((address << 1) | 1, ack=True)
        send_byte(0xB4, ack=False)

    pads.update_design(t, uio_oe=scl_m | sda_m, uio_out=0x00)
    pads.release(SDA_BIT)
    t += t_low_ns if t_low_before_stop_ns is None else t_low_before_stop_ns
    pads.update_design(t, uio_oe=sda_m, uio_out=0x00)
    t += t_su_sto_ns
    pads.update_design(t, uio_oe=0x00, uio_out=0x00)
    pads.advance_to(t + rise_ns + fall_ns + 500.0)

    scl_bin = irt.signal_from_pad_transitions(
        pads.transitions[SCL_BIT], t_start, name="scl"
    )
    sda_bin = irt.signal_from_pad_transitions(
        pads.transitions[SDA_BIT], t_start, name="sda"
    )
    scl_lo, scl_hi = irt.threshold_signals_from_pad_transitions(
        pads.transitions[SCL_BIT], t_start, rise_ns, fall_ns, name="scl"
    )
    sda_lo, sda_hi = irt.threshold_signals_from_pad_transitions(
        pads.transitions[SDA_BIT], t_start, rise_ns, fall_ns, name="sda"
    )
    rep_bin = i2c.check_transfer(scl_bin, sda_bin, fast_mode=fast_mode)
    rep_thr = irt.check_transfer_thresholds(
        scl_lo, scl_hi, sda_lo, sda_hi, fast_mode=fast_mode
    )
    return rep_bin, rep_thr


def test_zero_delay_matches_reference_model() -> None:
    rep_bin, rep_thr = _drive_synthetic_transfer(
        fast_mode=True,
        rise_ns=0.0,
        fall_ns=0.0,
        t_low_ns=1400.0,
        t_high_ns=1100.0,
        t_hd_sta_ns=1300.0,
        t_su_sto_ns=1200.0,
        t_su_sta_ns=600.0,
    )
    assert rep_bin.ok and rep_thr.ok
    assert rep_thr.address == rep_bin.address == 0x50
    assert rep_thr.read_bit == rep_bin.read_bit == 0
    assert rep_thr.data_bytes == rep_bin.data_bytes == [0x5A, 0xA1, 0xB4]
    assert rep_thr.acks == rep_bin.acks == [True, True, True, False]
    assert rep_thr.measurements["t_LOW(min)"] == 1400.0
    assert rep_thr.measurements["t_HIGH(min)"] == 1100.0
    assert rep_thr.measurements["t_SCL(min)"] == 2500.0
    assert rep_thr.measurements["t_HD;STA(min)"] == 1300.0
    assert rep_thr.measurements["t_SU;STA(min)"] == 600.0
    assert rep_thr.measurements["t_SU;STO"] == 1200.0
    assert rep_thr.measurements["t_SU;DAT(min)"] == 1380.0
    assert rep_thr.margins["t_LOW(min)"] == 100.0
    assert rep_thr.margins["t_HIGH(min)"] == 500.0
    assert rep_thr.margins["t_SU;STA(min)"] == 0.0
    assert rep_thr.margins["t_SU;STO"] == 600.0
    assert rep_thr.margins["t_SU;DAT(min)"] == 1280.0


def test_dual_threshold_exposes_binary_overcount_on_t_low_and_t_su_sto() -> None:
    rep_bin, rep_thr = _drive_synthetic_transfer(
        fast_mode=True,
        rise_ns=300.0,
        fall_ns=0.0,
        t_low_ns=1400.0,
        t_high_ns=1100.0,
        t_hd_sta_ns=1300.0,
        t_su_sto_ns=1200.0,
    )
    assert rep_bin.ok and rep_thr.ok
    assert rep_bin.measurements["t_LOW(min)"] == 1700.0
    assert rep_thr.measurements["t_LOW(min)"] == 1400.0
    assert rep_bin.measurements["t_HIGH(min)"] == 800.0
    assert rep_thr.measurements["t_HIGH(min)"] == 800.0
    assert rep_bin.measurements["t_SU;STO"] == 1200.0
    assert rep_thr.measurements["t_SU;STO"] == 900.0
    assert rep_thr.measurements["t_HD;STA(min)"] == 1300.0
    assert rep_thr.measurements["t_SU;DAT(min)"] == 1100.0
    assert rep_thr.measurements["t_SCL(min)"] == 2500.0


def test_standard_mode_stop_setup_and_high_failures_at_um10204_max() -> None:
    rep_bin_120, rep_thr_120 = _drive_synthetic_transfer(
        fast_mode=False,
        rise_ns=120.0,
        fall_ns=0.0,
        t_low_ns=5160.0,
        t_high_ns=4840.0,
        t_hd_sta_ns=4100.0,
        t_su_sto_ns=4100.0,
    )
    assert rep_bin_120.ok
    assert not rep_thr_120.ok
    assert rep_thr_120.measurements["t_SU;STO"] == 3980.0
    assert rep_thr_120.margins["t_SU;STO"] == -20.0
    assert any("t_SU;STO" in v for v in rep_thr_120.violations)

    rep_bin_1000, rep_thr_1000 = _drive_synthetic_transfer(
        fast_mode=False,
        rise_ns=1000.0,
        fall_ns=0.0,
        t_low_ns=5160.0,
        t_high_ns=4840.0,
        t_hd_sta_ns=4100.0,
        t_su_sto_ns=4100.0,
    )
    assert not rep_bin_1000.ok
    assert any("t_HIGH" in v for v in rep_bin_1000.violations)
    assert not rep_thr_1000.ok
    assert rep_thr_1000.measurements["t_HIGH(min)"] == 3840.0
    assert rep_thr_1000.margins["t_HIGH(min)"] == -160.0
    assert rep_thr_1000.measurements["t_SU;STO"] == 3100.0
    assert rep_thr_1000.margins["t_SU;STO"] == -900.0
    assert any("t_HIGH" in v for v in rep_thr_1000.violations)
    assert any("t_SU;STO" in v for v in rep_thr_1000.violations)


def test_fall_time_reduces_t_low_and_t_hd_sta_at_03_07_thresholds() -> None:
    rep_bin, rep_thr = _drive_synthetic_transfer(
        fast_mode=True,
        rise_ns=120.0,
        fall_ns=20.0,
        t_low_ns=1400.0,
        t_high_ns=1100.0,
        t_hd_sta_ns=1300.0,
        t_su_sto_ns=1200.0,
    )
    assert rep_bin.ok and rep_thr.ok
    assert rep_thr.measurements["t_LOW(min)"] == 1380.0
    assert rep_thr.measurements["t_HIGH(min)"] == 980.0
    assert rep_thr.measurements["t_HD;STA(min)"] == 1280.0
    assert rep_thr.measurements["t_SU;STO"] == 1080.0
    assert rep_thr.measurements["t_SCL(min)"] == 2500.0

    _, rep_fail = _drive_synthetic_transfer(
        fast_mode=True,
        rise_ns=120.0,
        fall_ns=120.0,
        t_low_ns=1400.0,
        t_high_ns=1100.0,
        t_hd_sta_ns=1300.0,
        t_su_sto_ns=1200.0,
    )
    assert not rep_fail.ok
    assert rep_fail.measurements["t_LOW(min)"] == 1280.0
    assert rep_fail.margins["t_LOW(min)"] == -20.0
    assert any("t_LOW" in v for v in rep_fail.violations)


def test_data_setup_violation_caught_under_late_sda_rise() -> None:
    _, rep = _drive_synthetic_transfer(
        fast_mode=True,
        rise_ns=300.0,
        fall_ns=0.0,
        t_low_ns=1400.0,
        t_high_ns=1100.0,
        t_hd_sta_ns=1300.0,
        t_su_sto_ns=1200.0,
        sda_offset_ns=1050.0,
    )
    assert not rep.ok
    assert rep.measurements["t_SU;DAT(min)"] == 50.0
    assert rep.margins["t_SU;DAT(min)"] == -50.0
    assert any("t_SU;DAT" in v for v in rep.violations)


def test_binary_margins_summarizes_i2c_report() -> None:
    rep_bin, _ = _drive_synthetic_transfer(
        fast_mode=True,
        rise_ns=120.0,
        t_low_ns=1400.0,
        t_high_ns=1100.0,
        t_hd_sta_ns=1300.0,
        t_su_sto_ns=1200.0,
        t_su_sta_ns=600.0,
    )
    assert not rep_bin.ok
    summary = irt.binary_margins(rep_bin, fast_mode=True)
    assert summary["t_SU;STA(min)"]["measured_ns"] == 480.0
    assert summary["t_SU;STA(min)"]["limit_ns"] == 600.0
    assert summary["t_SU;STA(min)"]["margin_ns"] == -120.0
    assert summary["t_HIGH(min)"]["margin_ns"] == 380.0
    assert summary["t_LOW(min)"]["margin_ns"] == 220.0


def test_stop_setup_at_and_just_after_scl_rise() -> None:
    for setup_ns in (0.0, 1.0):
        _, report = _drive_synthetic_transfer(
            fast_mode=True,
            rise_ns=120.0,
            t_low_ns=1400.0,
            t_high_ns=1100.0,
            t_hd_sta_ns=1300.0,
            t_su_sto_ns=120.0 + setup_ns,
        )
        assert report.measurements["t_SU;STO"] == setup_ns
        assert report.margins["t_SU;STO"] == setup_ns - 600.0
        assert report.data_bytes == [0x5A]
        assert not report.ok


def test_repeated_start_setup_at_and_just_after_scl_rise() -> None:
    for setup_ns in (0.0, 1.0):
        _, report = _drive_synthetic_transfer(
            fast_mode=True,
            rise_ns=120.0,
            fall_ns=20.0,
            t_low_ns=1420.0,
            t_high_ns=1100.0,
            t_hd_sta_ns=1300.0,
            t_su_sto_ns=1200.0,
            t_su_sta_ns=120.0 + setup_ns,
        )
        assert report.measurements["t_SU;STA(min)"] == setup_ns
        assert report.margins["t_SU;STA(min)"] == setup_ns - 600.0
        assert report.data_bytes == [0x5A, 0xA1, 0xB4]
        assert not report.ok


def test_short_scl_low_before_stop_or_repeated_start() -> None:
    for setup_low in ("t_low_before_stop_ns", "t_low_before_sr_ns"):
        binary, report = _drive_synthetic_transfer(
            fast_mode=True,
            rise_ns=0.0,
            t_low_ns=1400.0,
            t_high_ns=1100.0,
            t_hd_sta_ns=1300.0,
            t_su_sto_ns=1200.0,
            t_su_sta_ns=600.0,
            **{setup_low: 20.0},
        )
        assert binary.ok
        assert report.measurements["t_LOW(min)"] == 20.0
        assert report.margins["t_LOW(min)"] == -1280.0
        assert report.data_bytes == binary.data_bytes == [0x5A, 0xA1, 0xB4]
        assert not report.ok


def test_invalid_inputs_rejected() -> None:
    try:
        irt.signal_from_pad_transitions([(10.0, "1"), (20.0, "x")], 15.0)
    except ValueError:
        pass
    else:
        raise AssertionError("non-logic level in pad transitions did not raise")

    try:
        irt.threshold_signals_from_pad_transitions([(0.0, "1")], 0.0, -1.0, 0.0)
    except ValueError:
        pass
    else:
        raise AssertionError("negative rise_ns did not raise")

    s = Signal(1, name="s")
    try:
        irt.check_transfer_thresholds(s, s, s, s, fast_mode=None)
    except ValueError:
        pass
    else:
        raise AssertionError("fast_mode=None did not raise")


def main() -> int:
    tests = [
        (name, fn)
        for name, fn in sorted(globals().items())
        if name.startswith("test_") and callable(fn)
    ]
    for name, fn in tests:
        fn()
        print(f"PASS {name}")
    print(f"PASS: {len(tests)} i2c_rise_time dual-threshold tests")
    return 0


if __name__ == "__main__":
    sys.exit(main())
