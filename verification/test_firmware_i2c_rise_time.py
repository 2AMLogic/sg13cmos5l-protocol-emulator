"""DUT-facing I2C pull-up rise-time sweep across the committed I2C firmware
images (issue #304; target-spec rows 1 and 12).

Runs the three I2C firmware bench scenarios on the unmodified RTL top
(`tt_um_2amlogic_protocol_emulator`) through the finite-slew pad model
(`verification/uio_pads.py`, `i2c_board(..., rise_time_ns=t_r, fall_time_ns=t_f)`):

  1. Controller write (`i2c_fast.asm` 80/45, `i2c_std.asm` 258/242) with both
     address-ACK outcomes (`test_firmware_i2c.drive_peripheral`).
  2. Write -> repeated START -> read (`i2c_{fast,std}_sr.asm` fixed-count and
     `i2c_{fast,std}_sr_poll.asm` SCL-polling, unstretched and stretched;
     `test_firmware_i2c_sr.drive_peripheral_sr`).
  3. Early and late ACK responders (`i2c_fast.asm`, `i2c_std.asm`;
     `test_firmware_i2c_ack.drive_ack_responder`, white-box Z-flag readback).

Sweep points: `t_r = 0, 120 ns` and the UM10204 Table 11 maximums (`300 ns`
Fast-mode, `1000 ns` Standard-mode). Every run is graded by BOTH:

  * `verification/reference_models/i2c.py` (`check_transfer`, unchanged,
    grading the single-edge pad-resolved `uio_in` lines where `0 -> 1` lands
    at `t_release + t_r` and `1 -> 0` at `t_pull + t_f`), and
  * `verification/i2c_rise_time.py` (`check_transfer_thresholds`, grading the
    UM10204 Table 11 / Fig. 38 `0.3 V_DD` and `0.7 V_DD` threshold crossings,
    including `t_SU;DAT`, and exposing where single-edge binary grading
    over-counts `t_LOW` and `t_SU;STO` by `+t_r`).

A timing failure on a fixed-count image is a recorded finding, never masked by
relaxing a spec limit: this bench pins the exact pass/fail verdicts and signed
margins measured on the committed images.

Optional report output: if `I2C_RISE_TIME_REPORT` is set in the environment,
the bench writes the complete structured JSON summary there (default unset so
`scripts/run-rtl-benches.sh` writes nothing inside the repository).

Driven by `klt functional-verification`
(`verification/request-firmware-i2c-rise-time.json`). RTL simulation only;
no synthesis or timing flow is involved. Deterministic; no randomization.
"""

import json
import os
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, ReadOnly, Timer
from cocotb.utils import get_sim_time

try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))

import i2c_rise_time as irt
from firmware_artifacts import parse_hex_image
from reference_models.i2c import check_transfer
from test_i2c_fast_write_timing import BASELINE
from test_firmware_i2c import (
    ADDRESS,
    CAPTURE_MARGIN_CYCLES,
    CLK_PERIOD_NS,
    DATA_BYTE,
    FAST,
    MODES,
    READ_BIT,
    SCL_BIT,
    SDA_BIT,
    committed_total_cycles,
    drive_peripheral,
    load_committed_image,
    without_uio_od,
)
from test_firmware_i2c_ack import (
    ADDR_ACK_FALL,
    DATA_ACK_FALL,
    assert_controller_read,
    drive_ack_responder,
    late_ack_delays,
)
from test_firmware_i2c_sr import (
    ACK_FALLS,
    READ_BYTE,
    READ_FALLS,
    drive_peripheral_sr,
)
from test_firmware_i2c_sr import VARIANTS as SR_VARIANTS
from test_firmware_i2c_sr import assert_decode as assert_sr_decode
from test_firmware_i2c_sr import committed_words as sr_committed_words
from test_protocol_emulator import load_program
from uio_pads import assert_i2c_open_drain, i2c_board

_REPORT_ROWS: list[dict] = []


def _flush_report() -> None:
    out_path = os.environ.get("I2C_RISE_TIME_REPORT")
    if not out_path:
        return
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "schema_version": 1,
        "issue": "#304",
        "flow": "rtl-simulation (Icarus Verilog + cocotb via klt functional-verification; no synthesis or timing flow)",
        "nominal_clock_period_ns": CLK_PERIOD_NS,
        "threshold_model": "UM10204 Table 11 / Fig. 38 0.3 V_DD and 0.7 V_DD linear transport ramp",
        "runs": _REPORT_ROWS,
    }
    p.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def _record_run(
    *,
    suite: str,
    image: str,
    mode: str,
    scenario: str,
    rise_ns: float,
    fall_ns: float,
    rep_bin,
    rep_thr: irt.ThresholdReport,
    extra: dict | None = None,
) -> None:
    fast_mode = mode == "fast"
    entry = {
        "suite": suite,
        "image": image,
        "mode": mode,
        "scenario": scenario,
        "rise_ns": rise_ns,
        "fall_ns": fall_ns,
        "binary_reference_model": {
            "ok": rep_bin.ok,
            "parameters": irt.binary_margins(rep_bin, fast_mode=fast_mode),
            "violations": list(rep_bin.violations),
        },
        "thresholds_0p3_0p7_vdd": rep_thr.summary_dict(),
    }
    if extra:
        entry.update(extra)
    _REPORT_ROWS.append(entry)
    _flush_report()


async def _run_on_slew_board(
    dut,
    *,
    tag: str,
    words: list[int],
    run_cycles: int,
    rise_ns: float,
    fall_ns: float,
    start_peripheral,
    expect_open_drain: bool = True,
):
    assert len(words) <= 256
    dut.rst_n.value = 0
    await Timer(1, unit="ns")
    pads = i2c_board(
        dut,
        scl=SCL_BIT,
        sda=SDA_BIT,
        rise_time_ns=rise_ns,
        fall_time_ns=fall_ns,
    ).start()
    await load_program(dut, words)
    assert pads.resets == 1 and pads.oe_seen == 0, (
        f"{tag}: uio pads 0x{pads.oe_seen:02x} enabled during load"
    )
    t_run_start = float(get_sim_time("ns"))
    driver = cocotb.start_soon(start_peripheral(pads)) if start_peripheral else None
    await ClockCycles(dut.clk, run_cycles)
    await ReadOnly()
    uo_out = int(dut.uo_out.value)
    await Timer(1, unit="ns")
    if driver is not None:
        driver.kill()
    pads.stop()
    if expect_open_drain:
        assert_i2c_open_drain(pads, tag)
    return pads, t_run_start, uo_out


def _grade_pads(pads, t_run_start: float, rise_ns: float, fall_ns: float, fast_mode: bool):
    scl_bin = irt.signal_from_pad_transitions(
        pads.transitions[SCL_BIT], t_run_start, name="scl"
    )
    sda_bin = irt.signal_from_pad_transitions(
        pads.transitions[SDA_BIT], t_run_start, name="sda"
    )
    scl_lo, scl_hi = irt.threshold_signals_from_pad_transitions(
        pads.transitions[SCL_BIT], t_run_start, rise_ns, fall_ns, name="scl"
    )
    sda_lo, sda_hi = irt.threshold_signals_from_pad_transitions(
        pads.transitions[SDA_BIT], t_run_start, rise_ns, fall_ns, name="sda"
    )
    rep_bin = check_transfer(scl_bin, sda_bin, fast_mode=fast_mode)
    rep_thr = irt.check_transfer_thresholds(
        scl_lo, scl_hi, sda_lo, sda_hi, fast_mode=fast_mode
    )
    return rep_bin, rep_thr


def _poll_extra_cycles(rise_ns: float) -> int:
    return 45 * (int(rise_ns // CLK_PERIOD_NS) + 4)


@cocotb.test()
async def test_i2c_write_rise_time_sweep(dut):
    """Sweep `i2c_fast` (80/45) and `i2c_std` (258/242) at t_r = 0, 120 ns and
    UM10204 maximums (300 ns Fast, 1000 ns Standard), both ACK outcomes."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    for mode in MODES:
        words = load_committed_image(mode)
        base_cycles = committed_total_cycles(mode) + CAPTURE_MARGIN_CYCLES
        mode_label = "fast" if mode.fast_mode else "std"
        for t_r in irt.SWEEP_RISE_NS[mode.fast_mode]:
            run_cycles = base_cycles + int(t_r // CLK_PERIOD_NS) + 20
            for scenario, ack_falls, want_data, want_acks in (
                ("addr_ack_data_nack", {9}, [DATA_BYTE], [True, False]),
                ("addr_nack", set(), [], [False]),
            ):
                tag = f"{mode.name} {scenario} tr={t_r:g}ns"
                pads, t0, _uo = await _run_on_slew_board(
                    dut,
                    tag=tag,
                    words=words,
                    run_cycles=run_cycles,
                    rise_ns=t_r,
                    fall_ns=0.0,
                    start_peripheral=lambda p, af=ack_falls: drive_peripheral(dut, p, af),
                )
                rep_bin, rep_thr = _grade_pads(pads, t0, t_r, 0.0, mode.fast_mode)
                assert (rep_bin.address, rep_bin.read_bit, rep_bin.data_bytes, rep_bin.acks) == (
                    ADDRESS,
                    int(READ_BIT),
                    want_data,
                    want_acks,
                ), f"{tag}: binary decode {rep_bin}"
                assert (rep_thr.address, rep_thr.read_bit, rep_thr.data_bytes, rep_thr.acks) == (
                    ADDRESS,
                    int(READ_BIT),
                    want_data,
                    want_acks,
                ), f"{tag}: threshold decode {rep_thr}"

                if mode.fast_mode:
                    assert rep_bin.ok and rep_thr.ok, f"{tag}: unexpected failure {rep_bin} / {rep_thr}"
                    assert rep_thr.measurements["t_LOW(min)"] == 1600.0
                    assert rep_thr.measurements["t_HIGH(min)"] == 900.0 - t_r
                    assert rep_thr.measurements["t_HD;STA(min)"] == 1300.0
                    assert rep_thr.measurements["t_SU;STO"] == 1200.0 - t_r
                    assert rep_thr.measurements["t_SCL(min)"] == 2500.0
                    assert rep_thr.margins["t_SU;DAT(min)"] >= 1000.0
                else:
                    assert rep_thr.measurements["t_LOW(min)"] == 5160.0
                    assert rep_thr.measurements["t_HIGH(min)"] == 4840.0 - t_r
                    assert rep_thr.measurements["t_HD;STA(min)"] == 4100.0
                    assert rep_thr.measurements["t_SU;STO"] == 4100.0 - t_r
                    assert rep_thr.measurements["t_SCL(min)"] == 10000.0
                    if t_r == 0.0:
                        assert rep_bin.ok and rep_thr.ok
                    elif t_r == 120.0:
                        assert rep_bin.ok, f"{tag}: binary unexpectedly failed {rep_bin}"
                        assert not rep_thr.ok, f"{tag}: 0.7->0.3 t_SU;STO must fail at 3980 < 4000 ns"
                        assert len(rep_thr.violations) == 1 and rep_thr.violations[0].startswith("t_SU;STO")
                    elif t_r == 1000.0:
                        assert not rep_bin.ok and any(v.startswith("t_HIGH") for v in rep_bin.violations)
                        assert not rep_thr.ok
                        assert any(v.startswith("t_HIGH") for v in rep_thr.violations)
                        assert any(v.startswith("t_SU;STO") for v in rep_thr.violations)

                _record_run(
                    suite="test_firmware_i2c",
                    image=f"firmware/build/{mode.name}.hex",
                    mode=mode_label,
                    scenario=scenario,
                    rise_ns=t_r,
                    fall_ns=0.0,
                    rep_bin=rep_bin,
                    rep_thr=rep_thr,
                )
                dut._log.info(
                    f"{tag}: bin_ok={rep_bin.ok} thr_ok={rep_thr.ok} "
                    f"thr_margins={rep_thr.margins}"
                )


@cocotb.test()
async def test_i2c_sr_rise_time_sweep(dut):
    """Sweep all four repeated-START/read images (`i2c_{fast,std}_sr` and
    `i2c_{fast,std}_sr_poll`, unstretched and stretched) at t_r = 0, 120 ns
    and UM10204 maximums (300 ns Fast, 1000 ns Standard)."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    for v in SR_VARIANTS:
        words = sr_committed_words(v)
        scenarios = [("unstretched", {})]
        if v.poll:
            scenarios.append(("stretched", v.stretches()))
        for t_r in irt.SWEEP_RISE_NS[v.fast_mode]:
            for scen_name, stretches in scenarios:
                tag = f"{v.name} {scen_name} tr={t_r:g}ns"
                extra_cy = _poll_extra_cycles(t_r) if v.poll else int(t_r // CLK_PERIOD_NS) + 20
                run_cycles = v.run_cycles(stretches) + extra_cy
                pads, t0, uo_out = await _run_on_slew_board(
                    dut,
                    tag=tag,
                    words=words,
                    run_cycles=run_cycles,
                    rise_ns=t_r,
                    fall_ns=0.0,
                    start_peripheral=lambda p, st=stretches: drive_peripheral_sr(
                        dut, p, ACK_FALLS, READ_FALLS, st
                    ),
                )
                rep_bin, rep_thr = _grade_pads(pads, t0, t_r, 0.0, v.fast_mode)
                assert_sr_decode(rep_bin, f"{tag} binary")
                assert (rep_thr.address, rep_thr.read_bit, rep_thr.data_bytes, rep_thr.acks) == (
                    ADDRESS,
                    0,
                    [0x5A, 0xA1, READ_BYTE],
                    [True, True, True, False],
                ), f"{tag}: threshold decode {rep_thr}"
                assert uo_out == READ_BYTE, f"{tag}: core uo_out 0x{uo_out:02x} != 0x{READ_BYTE:02x}"

                if v.poll:
                    assert rep_bin.ok and rep_thr.ok, (
                        f"{tag}: polled variant failed under t_r={t_r}: bin={rep_bin} thr={rep_thr}"
                    )
                    assert rep_thr.margins["t_LOW(min)"] >= 0.0
                    assert rep_thr.margins["t_HIGH(min)"] >= 0.0
                    assert rep_thr.margins["t_SU;STA(min)"] >= 0.0
                    assert rep_thr.margins["t_SU;STO"] >= 0.0
                    assert rep_thr.margins["t_HD;STA(min)"] >= 0.0
                    assert rep_thr.margins["t_SU;DAT(min)"] >= 0.0
                elif v.fast_mode:
                    assert rep_thr.measurements["t_SU;STA(min)"] == 600.0 - t_r
                    assert rep_thr.measurements["t_HIGH(min)"] == 1100.0 - t_r
                    assert rep_thr.measurements["t_SU;STO"] == 1200.0 - t_r
                    if t_r == 0.0:
                        assert rep_bin.ok and rep_thr.ok
                    else:
                        assert not rep_bin.ok and len(rep_bin.violations) == 1
                        assert rep_bin.violations[0].startswith("t_SU;STA")
                        assert not rep_thr.ok and len(rep_thr.violations) == 1
                        assert rep_thr.violations[0].startswith("t_SU;STA")
                else:
                    assert rep_thr.measurements["t_SU;STA(min)"] == 4700.0 - t_r
                    assert rep_thr.measurements["t_HIGH(min)"] == 4840.0 - t_r
                    assert rep_thr.measurements["t_SU;STO"] == 4100.0 - t_r
                    if t_r == 0.0:
                        assert rep_bin.ok and rep_thr.ok
                    elif t_r == 120.0:
                        assert not rep_bin.ok and len(rep_bin.violations) == 1
                        assert rep_bin.violations[0].startswith("t_SU;STA")
                        assert not rep_thr.ok
                        assert any(x.startswith("t_SU;STA") for x in rep_thr.violations)
                        assert any(x.startswith("t_SU;STO") for x in rep_thr.violations)
                    elif t_r == 1000.0:
                        assert not rep_bin.ok
                        assert any(x.startswith("t_SU;STA") for x in rep_bin.violations)
                        assert any(x.startswith("t_HIGH") for x in rep_bin.violations)
                        assert not rep_thr.ok
                        assert any(x.startswith("t_SU;STA") for x in rep_thr.violations)
                        assert any(x.startswith("t_HIGH") for x in rep_thr.violations)
                        assert any(x.startswith("t_SU;STO") for x in rep_thr.violations)

                _record_run(
                    suite="test_firmware_i2c_sr",
                    image=str(v.hex),
                    mode=v.mode,
                    scenario=scen_name,
                    rise_ns=t_r,
                    fall_ns=0.0,
                    rep_bin=rep_bin,
                    rep_thr=rep_thr,
                    extra={"polled": v.poll, "uo_out_hex": f"0x{uo_out:02x}"},
                )
                dut._log.info(
                    f"{tag}: bin_ok={rep_bin.ok} thr_ok={rep_thr.ok} "
                    f"uo_out=0x{uo_out:02x} thr_margins={rep_thr.margins}"
                )


@cocotb.test()
async def test_i2c_ack_rise_time_sweep(dut):
    """Sweep `test_firmware_i2c_ack` early and late responders on `i2c_fast`
    (80/45) and `i2c_std` (258/242) at t_r = 0, 120 ns and UM10204 maximums
    (300 ns Fast, 1000 ns Standard), checking white-box Z-flag ACK sampling
    and `t_SU;DAT` margins. The latest responder exceeds the unstretched
    `t_VD;ACK` maximum and tests controller tolerance of a late ACK."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    for mode in MODES:
        words = load_committed_image(mode)
        base_cycles = committed_total_cycles(mode) + CAPTURE_MARGIN_CYCLES
        mode_label = "fast" if mode.fast_mode else "std"
        late_cases = [
            (
                "late-responder-stress" if label == "latest-legal" else label,
                {ADDR_ACK_FALL, DATA_ACK_FALL},
                delay,
                [DATA_BYTE],
                [True, True],
            )
            for label, delay in late_ack_delays(mode)
        ]
        cases = [
            ("early_both_ack", {ADDR_ACK_FALL, DATA_ACK_FALL}, 0, [DATA_BYTE], [True, True]),
            ("early_addr_nack", set(), 0, [], [False]),
        ] + late_cases

        for t_r in irt.SWEEP_RISE_NS[mode.fast_mode]:
            run_cycles = base_cycles + int(t_r // CLK_PERIOD_NS) + 20
            for label, ack_falls, ack_delay, want_data, want_acks in cases:
                tag = f"{mode.name} ack:{label} tr={t_r:g}ns"
                pads, t0, _uo = await _run_on_slew_board(
                    dut,
                    tag=tag,
                    words=words,
                    run_cycles=run_cycles,
                    rise_ns=t_r,
                    fall_ns=0.0,
                    start_peripheral=lambda p, af=ack_falls, ad=ack_delay: drive_ack_responder(
                        dut, p, af, ad
                    ),
                )
                rep_bin, rep_thr = _grade_pads(pads, t0, t_r, 0.0, mode.fast_mode)
                assert (rep_bin.address, rep_bin.read_bit, rep_bin.data_bytes, rep_bin.acks) == (
                    ADDRESS,
                    int(READ_BIT),
                    want_data,
                    want_acks,
                ), f"{tag}: binary decode {rep_bin}"
                assert (rep_thr.address, rep_thr.read_bit, rep_thr.data_bytes, rep_thr.acks) == (
                    ADDRESS,
                    int(READ_BIT),
                    want_data,
                    want_acks,
                ), f"{tag}: threshold decode {rep_thr}"
                assert_controller_read(dut, mode, f"{label} tr={t_r:g}ns", acked=want_acks[-1])
                assert rep_thr.margins["t_SU;DAT(min)"] >= 0.0, (
                    f"{tag}: t_SU;DAT below UM10204 floor: {rep_thr.measurements}"
                )

                if mode.fast_mode:
                    assert rep_bin.ok and rep_thr.ok, f"{tag}: {rep_bin} / {rep_thr}"
                elif t_r == 0.0:
                    assert rep_bin.ok and rep_thr.ok
                elif t_r == 120.0:
                    assert rep_bin.ok and not rep_thr.ok
                    assert len(rep_thr.violations) == 1 and rep_thr.violations[0].startswith("t_SU;STO")
                elif t_r == 1000.0:
                    assert not rep_bin.ok and not rep_thr.ok
                    assert any(v.startswith("t_HIGH") for v in rep_thr.violations)
                    assert any(v.startswith("t_SU;STO") for v in rep_thr.violations)

                _record_run(
                    suite="test_firmware_i2c_ack",
                    image=f"firmware/build/{mode.name}.hex",
                    mode=mode_label,
                    scenario=label,
                    rise_ns=t_r,
                    fall_ns=0.0,
                    rep_bin=rep_bin,
                    rep_thr=rep_thr,
                    extra={
                        "ack_delay_cycles": ack_delay,
                        "controller_z_flag": int(dut.u_core.flag_z.value),
                    },
                )
                dut._log.info(
                    f"{tag}: z={int(dut.u_core.flag_z.value)} "
                    f"t_SU;DAT={rep_thr.measurements['t_SU;DAT(min)']}ns "
                    f"thr_ok={rep_thr.ok}"
                )


@cocotb.test()
async def test_i2c_rise_time_negative_controls(dut):
    """Negative controls proving the rise/fall delay and dual-threshold checks
    genuinely reject failing buses on the real RTL."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    fast_words = load_committed_image(FAST)
    base_cycles = committed_total_cycles(FAST) + CAPTURE_MARGIN_CYCLES + 60

    pads_heavy, t0_h, _ = await _run_on_slew_board(
        dut,
        tag="negctl i2c_fast tr=550ns",
        words=fast_words,
        run_cycles=base_cycles,
        rise_ns=550.0,
        fall_ns=0.0,
        start_peripheral=lambda p: drive_peripheral(dut, p, {9}),
    )
    rep_bin_h, rep_thr_h = _grade_pads(pads_heavy, t0_h, 550.0, 0.0, True)
    assert not rep_bin_h.ok and any(v.startswith("t_HIGH") for v in rep_bin_h.violations)
    assert not rep_thr_h.ok and any(v.startswith("t_HIGH") for v in rep_thr_h.violations)
    assert rep_thr_h.measurements["t_HIGH(min)"] == 350.0
    assert rep_thr_h.margins["t_HIGH(min)"] == -250.0

    pads_tf_ok, t0_ok, _ = await _run_on_slew_board(
        dut,
        tag="control i2c_fast tr=120ns tf=20ns",
        words=fast_words,
        run_cycles=base_cycles,
        rise_ns=120.0,
        fall_ns=20.0,
        start_peripheral=lambda p: drive_peripheral(dut, p, {9}),
    )
    rep_bin_ok, rep_thr_ok = _grade_pads(pads_tf_ok, t0_ok, 120.0, 20.0, True)
    assert rep_bin_ok.ok and rep_thr_ok.ok
    assert rep_thr_ok.measurements["t_LOW(min)"] == 1580.0
    assert rep_thr_ok.measurements["t_HD;STA(min)"] == 1280.0
    assert rep_thr_ok.measurements["t_HIGH(min)"] == 780.0

    pads_tf_fail, t0_tf, _ = await _run_on_slew_board(
        dut,
        tag="negctl frozen 70/55 i2c_fast tr=120ns tf=120ns",
        words=parse_hex_image(BASELINE),
        run_cycles=base_cycles,
        rise_ns=120.0,
        fall_ns=120.0,
        start_peripheral=lambda p: drive_peripheral(dut, p, {9}),
    )
    rep_bin_tf, rep_thr_tf = _grade_pads(pads_tf_fail, t0_tf, 120.0, 120.0, True)
    assert rep_bin_tf.ok, "single-edge binary model hides symmetric tr=tf=120ns t_LOW erosion"
    assert not rep_thr_tf.ok and any(v.startswith("t_LOW") for v in rep_thr_tf.violations)
    assert rep_thr_tf.measurements["t_LOW(min)"] == 1280.0
    assert rep_thr_tf.margins["t_LOW(min)"] == -20.0

    pads_nood, t0_nood, _ = await _run_on_slew_board(
        dut,
        tag="negctl i2c_fast no-uio-od tr=120ns",
        words=without_uio_od(fast_words),
        run_cycles=base_cycles,
        rise_ns=120.0,
        fall_ns=0.0,
        start_peripheral=lambda p: drive_peripheral(dut, p, {9}),
        expect_open_drain=False,
    )
    assert pads_nood.oe_seen == 0
    try:
        _grade_pads(pads_nood, t0_nood, 120.0, 0.0, True)
    except ValueError as exc:
        assert "no START" in str(exc)
    else:
        raise AssertionError("UIO_OD left at reset under t_r=120ns decoded a transfer")
    dut._log.info("rise/fall negative controls all tripped as required")
