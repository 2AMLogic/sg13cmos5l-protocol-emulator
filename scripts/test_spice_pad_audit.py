#!/usr/bin/env python3
"""Unit tests for the transistor-level ngspice SG13CMOS5L pad audit (#304).

Verifies:
  1. `docs/data/spice_pad_audit.json` schema completeness, PDK SHA-256 & commit
     provenance (`e73adb4045731ddec21634146d536380057f6a26`), upstream Tiny
     Tapeout `ttihp27a` padring cell provenance, and zero leaked home paths.
  2. Complete 3-corner (`slow`, `typ`, `fast`) coverage across all four suites.
  3. Physical monotonicity laws: open-drain rise time `t_r` strictly increases
     with `R_pu` and `C_bus`; `V_OL` strictly decreases with `R_pu` and drive
     strength (`4mA > 16mA > 30mA`); active pull-low and push-pull delays follow
     `fast < typ < slow` and increase monotonically with `C_load`.
  4. UM10204 Table 10 Fast-Mode `70/55` positive `t_LOW` & `t_HIGH` margins
     across all 3 PVT corners vs legacy `62/63` `t_LOW` violations, plus
     Standard-Mode (`100 kHz`) and 1-Wire (`15.4 kbps`) operating envelopes.
  5. DR 0020 open-drain release glitch-freedom (`c2p = 0` zero HV PMOS turn-on
     across all corners vs unpatched `c2p -> c2p_en` skew contention spikes).
  6. High-speed push-pull protocols (`SPI 12.5 MHz` half-period eye opening,
     `WS2812B 800 kbps` `T0H` +/-150 ns window margin, `UART 1 Mbaud` /
     `CAN 2.0A 1 Mbps` UI distortion).
  7. Low-Speed USB 1.1 (`1.515 Mbit/s`, `660 ns` UI) differential crossover
     `V_CRS` (`1.3 V .. 2.0 V`) and 10%-90% rise/fall bounds.
  8. Pure waveform extraction helpers in `scripts/run_spice_pad_audit.py`
     (including negative controls).

Standard library only; wired into `scripts/lint-manifest.txt`.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))
import run_spice_pad_audit as audit  # noqa: E402

AUDIT_JSON = REPO_ROOT / "docs" / "data" / "spice_pad_audit.json"
SHA64_RE = re.compile(r"^[0-9a-f]{64}$")
HOME_PATH_RE = re.compile(r"/(?:Users|home)/[A-Za-z0-9._-]+")


def _load_doc() -> dict:
    assert AUDIT_JSON.is_file(), f"missing {AUDIT_JSON}"
    return json.loads(AUDIT_JSON.read_text(encoding="utf-8"))


def test_schema_provenance_and_hygiene() -> None:
    raw = AUDIT_JSON.read_text(encoding="utf-8")
    assert not HOME_PATH_RE.search(raw), "spice_pad_audit.json leaked an absolute home path"
    assert "hostname" not in raw.lower(), "spice_pad_audit.json must not carry hostnames"

    doc = json.loads(raw)
    assert doc["schema_version"] == 1
    assert doc["issue"] == "#304"

    pdk = doc["pdk_provenance"]
    assert pdk["pdk_name"] == "ihp-sg13cmos5l"
    assert pdk["pdk_commit"] == "e73adb4045731ddec21634146d536380057f6a26"
    assert pdk["simulator"].lower().startswith("ngspice-47")
    assert SHA64_RE.fullmatch(pdk["io_spice_sha256"])
    assert set(pdk["model_files_sha256"]) == set(audit.MODEL_FILES)
    for digest in pdk["model_files_sha256"].values():
        assert SHA64_RE.fullmatch(digest)

    pf = doc["padframe_provenance"]
    assert pf["shuttle_repo"] == "TinyTapeout/tinytapeout-ihp-27a"
    assert pf["shuttle_id"] == "ttihp27a"
    assert pf["multiplexer_repo"] == "TinyTapeout/tt-multiplexer"
    assert pf["wrapper_verilog"] == "ol2/tt_top/tt_ihp_wrapper.v"
    assert pf["gpio_verilog"] == "rtl/tt_ihp_gpio.v"
    cells = pf["instantiated_pad_cells"]
    assert cells["uio[7:0]"]["cell"] == "sg13cmos5l_IOPadInOut30mA"
    assert cells["uo_out[7:0]"]["cell"] == "sg13cmos5l_IOPadOut30mA"
    assert cells["ui_in[7:0], clk, rst_n"]["cell"] == "sg13cmos5l_IOPadIn"


def test_three_pvt_corners_completeness() -> None:
    doc = _load_doc()
    corners = {c["name"]: c for c in doc["corners"]}
    assert set(corners) == {"slow", "typ", "fast"}

    assert (corners["slow"]["vdd_v"], corners["slow"]["iovdd_v"], corners["slow"]["temp_c"]) == (
        1.08,
        3.00,
        125.0,
    )
    assert corners["slow"]["mos_lv_corner"] == "mos_ss"
    assert corners["slow"]["res_semantic_corner"] == "res_high"

    assert (corners["typ"]["vdd_v"], corners["typ"]["iovdd_v"], corners["typ"]["temp_c"]) == (
        1.20,
        3.30,
        25.0,
    )
    assert corners["typ"]["mos_lv_corner"] == "mos_tt"
    assert corners["typ"]["res_semantic_corner"] == "res_typ"

    assert (corners["fast"]["vdd_v"], corners["fast"]["iovdd_v"], corners["fast"]["temp_c"]) == (
        1.32,
        3.60,
        -40.0,
    )
    assert corners["fast"]["mos_lv_corner"] == "mos_ff"
    assert corners["fast"]["res_semantic_corner"] == "res_low"

    s1 = doc["suites"]["open_drain_i2c_1wire"]["measurements"]
    assert len(s1) == 3 * 3 * 5  # 3 corners x 3 R_pu x 5 C_bus = 45

    s2 = doc["suites"]["dr0020_glitch_audit"]["measurements"]
    assert len(s2) == 3 * 2 * 4  # 3 corners x 2 pad cells x 4 skew cases = 24

    s3 = doc["suites"]["push_pull_protocols"]
    assert len(s3["tx_measurements"]) == 3 * 4 * 3  # 3 corners x 4 pad cells x 3 C_load = 36
    assert len(s3["rx_measurements"]) == 3 * 2  # 3 corners x 2 RX pad cells = 6

    s4 = doc["suites"]["usb_low_speed_tx"]["measurements"]
    assert len(s4) == 3 * 5 * 3  # 3 corners x 5 configs x 3 C_load = 45


def test_open_drain_physical_monotonicity_and_drive_scaling() -> None:
    doc = _load_doc()
    s1 = doc["suites"]["open_drain_i2c_1wire"]
    by_key = {
        (m["corner"], m["r_pu_ohm"], m["c_bus_pf"]): m
        for m in s1["measurements"]
    }

    # 1. t_r increases strictly with C_bus for every (corner, R_pu)
    for corner in ("slow", "typ", "fast"):
        for r_pu in audit.R_PU_OHMS:
            trs = [by_key[(corner, r_pu, c)]["t_r_ns"] for c in audit.C_BUS_PF]
            assert all(
                trs[i] < trs[i + 1] for i in range(len(trs) - 1)
            ), f"non-monotonic t_r vs C_bus at {corner}, R_pu={r_pu}: {trs}"

    # 2. t_r increases strictly with R_pu and V_OL decreases strictly with R_pu
    for corner in ("slow", "typ", "fast"):
        for c_bus in audit.C_BUS_PF:
            trs = [by_key[(corner, r, c_bus)]["t_r_ns"] for r in audit.R_PU_OHMS]
            vols = [by_key[(corner, r, c_bus)]["v_ol_v"] for r in audit.R_PU_OHMS]
            assert all(
                trs[i] < trs[i + 1] for i in range(len(trs) - 1)
            ), f"non-monotonic t_r vs R_pu at {corner}, C_bus={c_bus}: {trs}"
            assert all(
                vols[i] > vols[i + 1] for i in range(len(vols) - 1)
            ), f"non-monotonic V_OL vs R_pu at {corner}, C_bus={c_bus}: {vols}"

    # 3. Active pull-low delay t_pd_fall follows fast < typ < slow
    for r_pu in audit.R_PU_OHMS:
        for c_bus in audit.C_BUS_PF:
            t_fast = by_key[("fast", r_pu, c_bus)]["t_pd_fall_ns"]
            t_typ = by_key[("typ", r_pu, c_bus)]["t_pd_fall_ns"]
            t_slow = by_key[("slow", r_pu, c_bus)]["t_pd_fall_ns"]
            assert t_fast < t_typ < t_slow, (r_pu, c_bus, t_fast, t_typ, t_slow)

    # 4. Drive strength comparison at C_bus = 100 pF: V_OL(4mA) > V_OL(16mA) > V_OL(30mA)
    cmp_key = {
        (m["corner"], m["pad_cell"], m["r_pu_ohm"]): m
        for m in s1["drive_strength_comparison_c100pf"]
    }
    for corner in ("slow", "typ", "fast"):
        for r_pu in audit.R_PU_OHMS:
            v4 = cmp_key[(corner, "sg13cmos5l_IOPadInOut4mA", r_pu)]["v_ol_v"]
            v16 = cmp_key[(corner, "sg13cmos5l_IOPadInOut16mA", r_pu)]["v_ol_v"]
            v30 = by_key[(corner, r_pu, 100)]["v_ol_v"]
            assert v4 > v16 > v30, (corner, r_pu, v4, v16, v30)
            assert v30 <= 0.4, f"TT 30mA pad exceeded 0.4V V_OL: {v30}"


def test_i2c_um10204_fast_mode_70_55_vs_legacy_62_63_and_1wire() -> None:
    doc = _load_doc()
    s1 = doc["suites"]["open_drain_i2c_1wire"]
    env = {(e["r_pu_ohm"], e["c_bus_pf"]): e for e in s1["operating_envelope_3corner"]}

    # Every (R_pu, C_bus) point whose 3-corner t_r <= 300 ns must pass Fast-Mode under 70/55
    tr_valid = [k for k, e in env.items() if e["worst_t_r_ns"] <= 300.0]
    assert len(tr_valid) >= 6, f"expected >= 6 Fast-Mode RC combinations, got {tr_valid}"
    for pair in tr_valid:
        e = env[pair]
        assert e["fast_mode_70_55_all_corners_pass"], f"70/55 failed at {pair}: {e}"
        assert e["fast_mode_70_55_min_t_low_ns"] >= 1300.0
        assert e["fast_mode_70_55_min_t_high_ns"] >= 600.0

    # Points with t_r > 300 ns must fail Fast-Mode (negative control on heavy RC)
    for pair, e in env.items():
        if e["worst_t_r_ns"] > 300.0:
            assert not e["fast_mode_70_55_all_corners_pass"], f"expected fail at {pair}"

    # Legacy 62/63 (1240/1260 ns) violates t_LOW >= 1300 ns at light/moderate RC loads
    # where 70/55 passes across all 3 corners!
    assert env[(1500, 15)]["fast_mode_70_55_all_corners_pass"] is True
    assert env[(1500, 15)]["fast_mode_legacy_62_63_all_corners_pass"] is False
    assert env[(1500, 15)]["fast_mode_legacy_62_63_min_t_low_ns"] < 1300.0
    assert env[(2200, 50)]["fast_mode_70_55_all_corners_pass"] is True
    assert env[(2200, 50)]["fast_mode_legacy_62_63_all_corners_pass"] is False
    assert env[(2200, 50)]["fast_mode_legacy_62_63_min_t_low_ns"] < 1300.0
    assert (
        s1["envelope_summary"]["fast_mode_70_55_pass_count"]
        > s1["envelope_summary"]["fast_mode_legacy_62_63_pass_count"]
    )

    # 1-Wire (15.4 kbps) passes all 15/15 (R_pu, C_bus) points across all 3 corners
    assert s1["envelope_summary"]["onewire_15p4kbps_pass_count"] == 15
    for c_bus in audit.C_BUS_PF:
        assert env[(4700, c_bus)]["onewire_15p4kbps_all_corners_pass"] is True


def test_standard_mode_scl_high_at_rise_time_qualified_loads() -> None:
    s1 = _load_doc()["suites"]["open_drain_i2c_1wire"]
    env = {(e["r_pu_ohm"], e["c_bus_pf"]): e for e in s1["operating_envelope_3corner"]}

    # Recompute the qualified Standard-mode SCL-high failures at the bus
    # thresholds. A load can meet the rise-time limit and still miss t_HIGH.
    limits = s1["um10204_table10_limits"]["standard_mode"]
    assert limits["t_r_max_ns"] == 1000.0 and limits["t_high_min_ns"] == 4000.0
    qualified = {pair for pair, load in env.items() if load["worst_t_r_ns"] <= 1000.0}
    assert set(env) - qualified == {(4700, 400)}
    short_high = set()
    for sample in s1["measurements"]:
        pair = (sample["r_pu_ohm"], sample["c_bus_pf"])
        if pair not in qualified:
            continue
        pulse = sample["i2c_std_258_242"]
        margin = round(pulse["t_high_bus_ns"] - 4000.0, 3)
        assert pulse["t_high_margin_ns"] == margin, (pair, sample["corner"])
        if margin < 0:
            assert not pulse["um10204_std_mode_pass"]
            short_high.add((pair, sample["corner"]))
    assert short_high == {
        (pair, corner) for pair in [(2200, 400), (4700, 200)] for corner in ("slow", "typ", "fast")
    }
    passing = {pair for pair, load in env.items() if load["std_mode_258_242_all_corners_pass"]}
    assert passing == qualified - {pair for pair, _ in short_high}
    assert s1["envelope_summary"]["standard_mode_258_242_pass_count"] == len(passing) == 12


def test_dr0020_open_drain_glitch_freedom() -> None:
    doc = _load_doc()
    s2 = doc["suites"]["dr0020_glitch_audit"]
    assert s2["summary"]["dr0020_zero_pmos_turn_on_all_corners"] is True

    fixed = [r for r in s2["measurements"] if r["case"] == "dr0020_tied_low"]
    assert len(fixed) == 6
    for r in fixed:
        assert r["pmos_turned_on"] is False
        assert r["v_pgate_dip_mv"] < 5.0
        assert r["i_iovdd_peak_ma"] < 0.6
        assert r["v_pad_spike_mv"] < 1.5

    # Unpatched chip-wide mux+spine skew (1200 ps) on TT's 30mA pad turns on the
    # HV PMOS clamp and produces a multi-mA contention spike
    mux_skew_30 = [
        r
        for r in s2["measurements"]
        if r["pad_cell"] == "sg13cmos5l_IOPadInOut30mA"
        and r["case"] == "unpatched_skew_1200ps"
    ]
    assert any(r["pmos_turned_on"] and r["i_iovdd_peak_ma"] > 10.0 for r in mux_skew_30)
    assert any(r["v_pad_spike_mv"] > 500.0 for r in mux_skew_30)


def test_high_speed_push_pull_protocols() -> None:
    doc = _load_doc()
    s3 = doc["suites"]["push_pull_protocols"]
    assert s3["summary"]["ttihp27a_spi_12p5mhz_all_pass"] is True
    assert s3["summary"]["ttihp27a_ws2812b_all_pass"] is True
    assert s3["summary"]["ttihp27a_uart_can_1mbps_all_pass"] is True

    by_tx = {
        (r["corner"], r["pad_cell"], r["c_load_pf"]): r
        for r in s3["tx_measurements"]
    }
    for pad_cell in ("sg13cmos5l_IOPadInOut30mA", "sg13cmos5l_IOPadOut30mA"):
        for corner in ("slow", "typ", "fast"):
            tplhs = [by_tx[(corner, pad_cell, c)]["t_plh_ns"] for c in audit.C_LOAD_PUSHPULL_PF]
            assert tplhs[0] < tplhs[1] < tplhs[2]
            for cload in audit.C_LOAD_PUSHPULL_PF:
                row = by_tx[(corner, pad_cell, cload)]
                assert row["skew_abs_ns"] < 1.5
                assert row["spi_12p5mhz"]["half_period_eye_margin_ns"] >= 36.0
                assert row["spi_12p5mhz"]["sclk_plus_miso_pad_roundtrip_ns"] < 20.0
                assert row["ws2812b_800kbps"]["margin_to_150ns_window_ns"] > 145.0
                assert abs(row["uart_1mbaud_can_1mbps"]["bit_width_distortion_ns"]) < 2.0


def test_usb_low_speed_crossover_and_edge_bounds() -> None:
    doc = _load_doc()
    s4 = doc["suites"]["usb_low_speed_tx"]
    assert s4["cycles_per_bit_at_50mhz"] == 33
    assert s4["ui_ns"] == 660.0
    assert s4["summary"]["ttihp27a_30mA_rs33_vcrs_all_pass"] is True
    assert s4["summary"]["ttihp27a_30mA_rs33_eye_le_300ns_all_pass"] is True

    for row in s4["measurements"]:
        if row["config"] in ("30mA_rs0", "30mA_rs33"):
            assert 1.3 <= row["v_crs_jk_v"] <= 2.0
            assert 1.3 <= row["v_crs_kj_v"] <= 2.0
            assert row["static_vol_voh_pass"] is True
            assert row["slew_ratio_80_125_pass"] is True
            assert max(row["t_lr_dp_ns"], row["t_lf_dp_ns"], row["t_lr_dm_ns"], row["t_lf_dm_ns"]) <= 300.0
        elif row["config"] == "30mA_rs270_cp100p":
            assert row["vcrs_in_1p3_to_2p0v"] is True
            assert row["edge_ge_75ns_ls_emi_pass"] is True
            if row["c_cable_load_pf"] in (50, 200):
                assert row["edge_le_300ns_eye_pass"] is True
            assert row["slew_ratio_80_125_pass"] is True
            assert row["static_vol_voh_pass"] is False


def test_waveform_extraction_helpers() -> None:
    ts = [0.0, 1.0, 2.0, 3.0, 4.0]
    vs = [0.0, 1.0, 3.0, 2.0, 0.0]
    c_rise = audit.find_crossing(ts, vs, 2.0, "rise")
    assert c_rise is not None and abs(c_rise - 1.5) < 1e-12
    c_fall = audit.find_crossing(ts, vs, 1.0, "fall")
    assert c_fall is not None and abs(c_fall - 3.5) < 1e-12
    assert audit.find_crossing(ts, vs, 3.5, "rise") is None
    assert abs(audit.interp_at(ts, vs, 1.25) - 1.5) < 1e-12

    crs = audit.find_diff_crossover([0.0, 1.0, 2.0], [0.0, 1.5, 3.0], [3.0, 1.5, 0.0], 0.0, 2.0)
    assert crs is not None
    assert abs(crs[0] - 1.0) < 1e-12 and abs(crs[1] - 1.5) < 1e-12


def main() -> int:
    tests = [
        (name, fn)
        for name, fn in sorted(globals().items())
        if name.startswith("test_") and callable(fn)
    ]
    for name, fn in tests:
        fn()
        print(f"PASS {name}")
    print(f"PASS: {len(tests)} SPICE pad audit tests")
    return 0


if __name__ == "__main__":
    sys.exit(main())
