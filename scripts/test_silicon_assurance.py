#!/usr/bin/env python3
"""Unit tests for the S.1 6-Track Post-PnR Silicon Assurance Audit.

Verifies:
  1. `docs/data/silicon_assurance_summary.json` schema completeness, SHA-256
     artifact provenance, `docs/silicon-assurance-audit.md` presence & public
     hygiene, and zero leaked home/temp paths or hostnames.
  2. Track 1: 4-state (`0/1/X/Z`) 3-corner (`slow`, `typ`, `fast`) post-PnR SDF
     gate-level simulation coverage across all 16 canonical protocol suites
     (`48/48` PASS) and all 32 committed `firmware/build/*.hex` images
     (`96/96` SDF GLS PASS + `32/32` 4-state RTL PASS), zero X/Z output errors,
     zero RTL/ISS lockstep mismatches, monotonic `fast <= typ <= slow`
     `clk -> out` pin delays, and zero reference-decoder violations.
  3. Track 2: All 4 boot straps (`MODE=1` serial + `PM_CRC`, `MODE=0` `2'b00`
     UART loader NAK/ACK, `2'b01` SPI-flash `0x03` READ + corrupt `HALT`,
     `2'b10` warm-start signed SRAM + corrupt `HALT` + `2'b11` fallback) and
     all 10 swept async `rst_n` release offsets (`0.0 .. 19.8 ns`) across all
     3 SDF corners (`30/30` PASS, `0` X-lockups).
  4. Track 3: Cross-consistency with `docs/data/spice_pad_audit.json` (#304).
  5. Track 4: Whole-die SRAM pin capacitance, input slew, and `A_DOUT`
     buffering (`27` input + `16` `A_DOUT` `sg13cmos5l_buf_4` buffers, `0`
     `max_cap`/`max_slew`/`max_fanout` violations across all 3 corners, every
     `A_DOUT[15:0]` net `<= 64.0 fF` with fanout `1`).
  6. Track 5: Multi-corner 50 MHz setup & fast-corner hold slacks, `fmax`,
     live OpenSTA agreement, and endpoint path-class coverage (#522, #677).
  7. Track 6: Whole-die `Metal4` PDN IR-drop (`2.04 mV` worst, `0.60 mV` avg,
     `107` vertical strap columns), `0` Netgen LVS errors, `0` antenna
     violations, and `0` KLayout SG13CMOS5L PDK DRC violations (#350, #329,
     #365 / DR 0023).
  8. Pure netlist/SDF/waveform/STA/DEF helpers in `scripts/run_silicon_assurance.py`
     including negative controls.

Standard library only; registered in `scripts/lint-manifest.txt`.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))
import run_silicon_assurance as rsa  # noqa: E402

SUMMARY_JSON = REPO_ROOT / "docs" / "data" / "silicon_assurance_summary.json"
SPICE_JSON = REPO_ROOT / "docs" / "data" / "spice_pad_audit.json"
AUDIT_MD = REPO_ROOT / "docs" / "silicon-assurance-audit.md"
SHA64_RE = re.compile(r"^[0-9a-f]{64}$")
FORBIDDEN_PRIVATE_RE = re.compile(r"2AMLogic/2am\b", re.IGNORECASE)

EXPECTED_CORNERS = (
    "nom_slow_1p08V_125C",
    "nom_typ_1p20V_25C",
    "nom_fast_1p32V_m40C",
)

EXPECTED_CANONICAL_PROTOCOLS = {
    "uart_tx",
    "uart_rx",
    "spi_controller",
    "i2c_controller",
    "ws2812",
    "dmx512",
    "i2s_tx",
    "nec_ir",
    "nec_ir_rx",
    "ps2_host",
    "dali_tx",
    "swd_host",
    "modbus_rtu",
    "can_2a",
    "onewire",
    "usb_ls_tx",
}


def _load_summary() -> dict:
    assert SUMMARY_JSON.is_file(), f"missing {SUMMARY_JSON}"
    return json.loads(SUMMARY_JSON.read_text(encoding="utf-8"))


def test_schema_provenance_and_public_hygiene() -> None:
    raw_json = SUMMARY_JSON.read_text(encoding="utf-8")
    rsa.assert_public_hygiene(raw_json)
    assert not FORBIDDEN_PRIVATE_RE.search(raw_json), "private repo reference in summary JSON"

    assert AUDIT_MD.is_file(), f"missing {AUDIT_MD}"
    raw_md = AUDIT_MD.read_text(encoding="utf-8")
    assert not rsa.HOME_OR_TMP_PATH_RE.search(raw_md), "home/tmp path leaked in silicon-assurance-audit.md"
    assert not FORBIDDEN_PRIVATE_RE.search(raw_md), "private repo reference in silicon-assurance-audit.md"

    doc = json.loads(raw_json)
    assert doc["schema_version"] == 1
    assert doc["milestone"] == "S.1"
    assert doc["overall_status"] == "PASS"

    prov = doc["signoff_provenance"]
    assert prov["die_tiles"] == "8x4"
    assert prov["pdk_name"] == "ihp-sg13cmos5l"
    assert prov["pdk_commit"] == "e73adb4045731ddec21634146d536380057f6a26"
    assert prov["macro_cell"] == "RM_IHPSG13_1P_256x16_c2_bm_bist"
    assert prov["macro_instance_count"] == 1
    assert prov["sequential_ff_count"] == 264
    assert prov["stdcell_instance_count"] == 4227
    assert prov["fill_decap_instance_count"] == 90343

    shas = prov["artifacts_sha256"]
    for key in ("netlist_v", "spef_nom", "metrics_csv", "sdc"):
        assert SHA64_RE.fullmatch(shas[key]), f"invalid sha256 for {key}: {shas[key]}"
    if shas["gds"] is not None:
        assert SHA64_RE.fullmatch(shas["gds"])
    assert set(shas["sdf_raw"]) == set(EXPECTED_CORNERS)
    assert set(shas["sdf_normalized"]) == set(EXPECTED_CORNERS)
    for cname in EXPECTED_CORNERS:
        assert SHA64_RE.fullmatch(shas["sdf_raw"][cname])
        assert SHA64_RE.fullmatch(shas["sdf_normalized"][cname])

    hl = doc["headline_summary"]
    assert hl["total_tracks"] == 6
    assert hl["passed_tracks"] == 6
    assert hl["failed_tracks"] == 0
    assert hl["track1_x_propagation_errors"] == 0

    tracks = doc["tracks"]
    expected_track_keys = {
        "track1_post_pnr_sdf_protocols",
        "track2_boot_straps_and_reset_offsets",
        "track3_spice_pad_audit",
        "track4_sram_pin_cap_slew_and_buffering",
        "track5_multicorner_sta_setup_and_hold",
        "track6_pdn_irdrop_lvs_and_drc_signoff",
    }
    assert set(tracks) == expected_track_keys
    for tk, tv in tracks.items():
        assert tv["status"] == "PASS", f"track {tk} did not PASS"


def test_track1_all_protocols_and_firmware_images_3corner_sdf() -> None:
    doc = _load_summary()
    t1 = doc["tracks"]["track1_post_pnr_sdf_protocols"]
    assert tuple(t1["corners"]) == EXPECTED_CORNERS
    assert t1["sdf_triplet_flags"] == {
        "nom_slow_1p08V_125C": "-Tmax",
        "nom_typ_1p20V_25C": "-Ttyp",
        "nom_fast_1p32V_m40C": "-Tmin",
    }
    assert t1["shipped_protocol_count"] == 15
    assert t1["canonical_protocol_suite_count"] == 16
    assert t1["canonical_protocol_corner_runs"] == 48
    assert t1["canonical_protocol_corner_passes"] == 48
    assert t1["total_x_or_z_errors"] == 0
    assert t1["total_rtl_lockstep_mismatches"] == 0
    assert t1["total_iss_lockstep_mismatches"] == 0

    canon_by_id = {p["protocol_id"]: p for p in t1["canonical_protocols"]}
    assert set(canon_by_id) == EXPECTED_CANONICAL_PROTOCOLS
    for pid, pentry in canon_by_id.items():
        assert pentry["all_3_corners_pass"] is True, pid
        assert pentry["x_or_z_errors_total"] == 0, pid
        dlys = pentry["max_clk_to_out_ns_by_corner"]
        assert (
            dlys["nom_fast_1p32V_m40C"]
            <= dlys["nom_typ_1p20V_25C"]
            <= dlys["nom_slow_1p08V_125C"]
        ), (pid, dlys)

    disk_hex_files = sorted((REPO_ROOT / "firmware" / "build").glob("*.hex"))
    assert t1["firmware_image_count"] == len(disk_hex_files) == 32
    assert t1["total_sdf_corner_runs"] == len(disk_hex_files) * 3 == 96
    assert t1["passed_sdf_corner_runs"] == 96
    assert t1["total_rtl_reference_runs"] == 32

    fw_by_name = {e["image"]: e for e in t1["firmware_images"]}
    assert set(fw_by_name) == {p.stem for p in disk_hex_files}
    for hex_path in disk_hex_files:
        e = fw_by_name[hex_path.stem]
        assert e["hex_sha256"] == rsa.sha256_file(hex_path), f"stale hex hash for {hex_path.name}"
        rtl = e["rtl_reference"]
        assert rtl["pass"] is True
        assert rtl["sdf_annotated"] is False
        assert rtl["x_or_z_errors_run_phase"] == 0
        assert rtl["iss_lockstep_mismatches"] == 0
        assert rtl["load_pm_crc_observed_hex"] == e["expected_pm_crc_hex"]
        rtl_digest = rtl["samples_digest_sha256"]
        assert SHA64_RE.fullmatch(rtl_digest)

        corners = e["corners"]
        assert set(corners) == set(EXPECTED_CORNERS)
        for cname in EXPECTED_CORNERS:
            cr = corners[cname]
            assert cr["pass"] is True, (hex_path.stem, cname)
            assert cr["sdf_annotated"] is True
            assert cr["x_or_z_errors_run_phase"] == 0
            assert cr["iss_lockstep_mismatches"] == 0
            assert cr["rtl_lockstep_mismatches"] == 0
            assert cr["load_pm_crc_observed_hex"] == e["expected_pm_crc_hex"]
            assert cr["samples_digest_sha256"] == rtl_digest
            assert cr["output_transitions"] > 0
            assert 0.2 <= cr["max_clk_to_out_ns"] <= 5.0
            assert cr["setup_margin_to_16ns_sample_ns"] >= 11.0
            assert cr["protocol_check"]["violations"] == 0

        assert (
            corners["nom_fast_1p32V_m40C"]["max_clk_to_out_ns"]
            <= corners["nom_typ_1p20V_25C"]["max_clk_to_out_ns"]
            <= corners["nom_slow_1p08V_125C"]["max_clk_to_out_ns"]
        ), hex_path.stem


def test_track2_boot_straps_and_async_reset_offsets_3corner_sdf() -> None:
    doc = _load_summary()
    t2 = doc["tracks"]["track2_boot_straps_and_reset_offsets"]
    assert tuple(t2["corners"]) == EXPECTED_CORNERS
    assert t2["async_reset_offsets_ns"] == [0.0, 2.5, 5.0, 7.5, 10.0, 12.5, 15.0, 17.5, 19.0, 19.8]
    assert t2["total_offset_corner_runs"] == 30
    assert t2["passed_offset_corner_runs"] == 30
    assert t2["persistent_x_lockups"] == 0

    expected_boot_keys = {
        "mode1_serial_load_and_pm_crc",
        "mode0_strap00_uart_bad_complement",
        "mode0_strap00_uart_bad_crc",
        "mode0_strap00_uart_valid_ack_and_run",
        "mode0_strap01_spi_corrupt_halt",
        "mode0_strap01_spi_valid_0x03_and_run",
        "mode0_strap10_warm_corrupt_halt",
        "mode0_strap10_warm_valid_and_run",
        "mode0_strap11_fallback",
    }
    assert set(t2["boot_paths_verified"]) == expected_boot_keys

    for cname in EXPECTED_CORNERS:
        cdata = t2["per_corner"][cname]
        bp = cdata["boot_paths"]
        assert set(bp) == expected_boot_keys
        for bkey, bval in bp.items():
            assert bval["pass"] is True, (cname, bkey)
            assert bval["x_errors"] == 0, (cname, bkey)

        assert bp["mode1_serial_load_and_pm_crc"]["pm_crc_observed_hex"] == (
            bp["mode1_serial_load_and_pm_crc"]["pm_crc_expected_hex"]
        )
        assert bp["mode1_serial_load_and_pm_crc"]["run_phase_executed"] is True

        assert bp["mode0_strap00_uart_bad_complement"]["reply_hex"] == "150000"
        assert bp["mode0_strap00_uart_bad_complement"]["payload_executed"] is False
        assert bp["mode0_strap00_uart_bad_crc"]["reply_hex"].startswith("15")
        assert bp["mode0_strap00_uart_bad_crc"]["payload_executed"] is False
        assert bp["mode0_strap00_uart_valid_ack_and_run"]["reply_hex"].startswith("06")
        assert bp["mode0_strap00_uart_valid_ack_and_run"]["payload_executed"] is True

        assert bp["mode0_strap01_spi_corrupt_halt"]["payload_executed"] is False
        assert bp["mode0_strap01_spi_corrupt_halt"]["final_uio_oe_hex"] == "0x00"
        spi_ok = bp["mode0_strap01_spi_valid_0x03_and_run"]
        assert spi_ok["cmd_hex"] == "0x03"
        assert spi_ok["addr_hex"] == "0x000000"
        assert spi_ok["bytes_read"] == 512
        assert spi_ok["spi_violations"] == 0
        assert spi_ok["payload_executed"] is True

        assert bp["mode0_strap10_warm_corrupt_halt"]["payload_executed"] is False
        assert bp["mode0_strap10_warm_corrupt_halt"]["final_uio_oe_hex"] == "0x00"
        assert bp["mode0_strap10_warm_valid_and_run"]["payload_executed"] is True
        assert bp["mode0_strap11_fallback"]["idle_uo_out_hex"] == "0x01"
        assert bp["mode0_strap11_fallback"]["idle_uio_oe_hex"] == "0x00"

        offsets = cdata["async_reset_offsets"]
        assert [o["offset_ns"] for o in offsets] == t2["async_reset_offsets_ns"]
        prev_banner_cyc = 0
        for o in offsets:
            assert o["pass"] is True
            assert o["x_errors"] == 0
            assert o["banner_sequence_complete"] is True
            assert o["capture_edge_delta_cycles"] in (0, 1)
            assert o["first_banner_cycle"] in (2329, 2330)
            assert o["first_banner_cycle"] >= prev_banner_cyc
            prev_banner_cyc = o["first_banner_cycle"]


def test_track3_spice_pad_audit_cross_consistency() -> None:
    doc = _load_summary()
    t3 = doc["tracks"]["track3_spice_pad_audit"]
    assert t3["issue"] == "#304"
    assert t3["source_sha256"] == rsa.sha256_file(SPICE_JSON)
    assert t3["pdk_commit"] == "e73adb4045731ddec21634146d536380057f6a26"

    i2c_m = t3["i2c_fast_mode_400khz_um10204"]
    assert i2c_m["um10204_valid_rc_loads_tr_le_300ns"] == 9
    assert i2c_m["firmware_70_55_pass_count"] == 9
    assert i2c_m["firmware_70_55_pass_ratio"] == "9/9"
    assert i2c_m["legacy_62_63_fail_count_on_valid_loads"] == 6
    assert i2c_m["legacy_62_63_fail_ratio_on_valid_loads"] == "6/9"
    assert i2c_m["standard_mode_100khz_258_242_pass_ratio"] == "12/15"
    assert i2c_m["onewire_15p4kbps_pass_ratio"] == "15/15"

    dr20 = t3["dr0020_open_drain_glitch_audit"]
    assert dr20["dr0020_pmos_turn_on_events"] == 0
    assert dr20["dr0020_pmos_contention_current_ma"] == 0.0
    assert dr20["naive_unpatched_1200ps_mux_skew_peak_current_ma"] > 20.0

    spi_m = t3["spi_12p5mhz_and_push_pull"]
    assert spi_m["spi_12p5mhz_30mA_runs_total"] == 18
    assert spi_m["spi_12p5mhz_30mA_runs_passed"] == 18
    assert spi_m["ws2812b_800kbps_all_pass"] is True
    assert spi_m["uart_can_1mbps_all_pass"] is True

    usb_m = t3["usb_low_speed_1p5mbps_tx"]
    assert usb_m["rs33_runs_total"] == 9
    assert usb_m["rs33_vcrs_pass_count"] == 9
    vcrs_lo, vcrs_hi = usb_m["rs33_vcrs_range_v"]
    assert 1.3 <= vcrs_lo <= vcrs_hi <= 2.0


def test_track4_sram_buffering_and_drc_electrical_margins() -> None:
    doc = _load_summary()
    t4 = doc["tracks"]["track4_sram_pin_cap_slew_and_buffering"]
    assert t4["macro_cell"] == "RM_IHPSG13_1P_256x16_c2_bm_bist"
    assert t4["total_max_cap_violations_all_corners"] == 0
    assert t4["total_max_slew_violations_all_corners"] == 0
    assert t4["total_max_fanout_violations_all_corners"] == 0

    nb = t4["netlist_buffer_audit"]
    assert nb["input_driver_cell"] == "sg13cmos5l_buf_4"
    assert nb["input_driver_count"] == 27
    assert nb["output_isolation_cell"] == "sg13cmos5l_buf_4"
    assert nb["output_isolation_count"] == 16
    assert nb["total_explicit_sram_buffers"] == 43
    assert nb["sequential_dfrbpq_1_count"] == 264
    assert nb["sram_macro_count"] == 1

    for cname in EXPECTED_CORNERS:
        c4 = t4["per_corner"][cname]
        assert c4["max_cap_violations"] == 0
        assert c4["max_slew_violations"] == 0
        assert c4["max_fanout_violations"] == 0
        assert c4["whole_die_worst_slew_check"]["status"] == "MET"
        assert c4["whole_die_worst_slew_check"]["slack_ns"] > 0.0
        assert c4["whole_die_worst_cap_check"]["status"] == "MET"
        assert c4["whole_die_worst_cap_check"]["slack_ff"] > 0.0
        assert c4["whole_die_worst_fanout_check"]["status"] == "MET"
        assert c4["whole_die_worst_fanout_check"]["slack"] >= 0.0
        assert len(c4["a_dout_pins"]) == 16
        for pin_row in c4["a_dout_pins"]:
            assert pin_row["drivers"] == 1
            assert 1 <= pin_row["loads"] <= 2
            assert pin_row["total_cap_max_ff"] <= 64.0
            assert pin_row["slack_ff"] > 9.5


def test_track5_multicorner_sta_setup_hold_and_classification() -> None:
    doc = _load_summary()
    t5 = doc["tracks"]["track5_multicorner_sta_setup_and_hold"]
    assert t5["target_clock_mhz"] == 50.0
    assert t5["target_clock_period_ns"] == 20.0
    assert t5["total_setup_violations_all_corners"] == 0
    assert t5["total_hold_violations_all_corners"] == 0

    pc = t5["per_corner"]
    assert abs(pc["nom_slow_1p08V_125C"]["setup_ws_ns"] - 6.692056) < 0.002
    assert abs(pc["nom_typ_1p20V_25C"]["setup_ws_ns"] - 10.792004) < 0.002
    assert abs(pc["nom_fast_1p32V_m40C"]["setup_ws_ns"] - 11.114502) < 0.002

    assert abs(pc["nom_slow_1p08V_125C"]["hold_ws_ns"] - 0.612267) < 0.002
    assert abs(pc["nom_typ_1p20V_25C"]["hold_ws_ns"] - 0.276642) < 0.002
    assert abs(pc["nom_fast_1p32V_m40C"]["hold_ws_ns"] - 0.089151) < 0.002
    assert abs(pc["nom_fast_1p32V_m40C"]["hold_r2r_ws_ns"] - 0.089151) < 0.002

    assert abs(pc["nom_slow_1p08V_125C"]["fmax_mhz"] - 75.1431) < 0.05
    assert abs(pc["nom_typ_1p20V_25C"]["fmax_mhz"] - 120.1277) < 0.05
    assert abs(pc["nom_fast_1p32V_m40C"]["fmax_mhz"] - 184.0398) < 0.05

    for cname in EXPECTED_CORNERS:
        c5 = pc[cname]
        assert c5["setup_violations"] == 0
        assert c5["setup_r2r_violations"] == 0
        assert c5["hold_violations"] == 0
        assert c5["hold_r2r_violations"] == 0
        assert abs(c5["opensta_live_recheck_setup_ws_ns"] - c5["setup_ws_ns"]) < 0.002
        assert abs(c5["opensta_live_recheck_hold_ws_ns"] - c5["hold_ws_ns"]) < 0.002
        for cls_map in (c5["setup_endpoint_classes"], c5["hold_endpoint_classes"]):
            assert "flop->flop" in cls_map
            assert "in->async_flop" in cls_map
            assert cls_map["in->async_flop"]["path_count"] == 264
            for cls_entry in cls_map.values():
                assert cls_entry["violations"] == 0
                assert cls_entry["worst_slack_ns"] > 0.0


def test_track6_pdn_irdrop_lvs_and_foundry_drc() -> None:
    doc = _load_summary()
    t6 = doc["tracks"]["track6_pdn_irdrop_lvs_and_drc_signoff"]

    ir = t6["pdn_ir_drop"]
    assert ir["supply_voltage_v"] == 1.20
    assert abs(ir["vpwr_worst_drop_mv"] - 2.0375) < 0.02
    assert abs(ir["vpwr_worst_drop_pct"] - 0.1698) < 0.01
    assert abs(ir["vpwr_avg_drop_mv"] - 0.6012) < 0.02
    assert ir["power_grid_violations"] == 0

    geom = ir["pdn_geometry"]
    assert geom["metal_layer"] == "Metal4"
    assert geom["total_vertical_strap_columns"] == 107
    assert geom["core_grid_2p10um_columns"] == 67
    assert geom["sram_bridge_2p81um_columns"] == 40
    assert geom["sram_bridge_2p81um_segments"] == 56

    lvs = t6["lvs_and_antenna"]
    assert lvs["netgen_lvs_errors"] == 0
    assert lvs["lvs_device_differences"] == 0
    assert lvs["lvs_net_differences"] == 0
    assert lvs["lvs_property_failures"] == 0
    assert lvs["route_antenna_violations"] == 0
    assert lvs["tritonroute_drc_errors"] == 0

    drc = t6["foundry_drc_and_sram_exception"]
    assert drc["klayout_pdk_sg13cmos5l_drc_violations"] == 0
    assert drc["logic_and_routing_drc_violations_outside_sram"] == 0
    assert drc["magic_illegal_overlap_count"] == 0
    assert drc["klt_deck_sram_marker_25_0_findings"]["disclosed_exception_issue"] == "#365"
    assert drc["klt_deck_sram_marker_25_0_findings"]["decision_record"] == "DR 0023"


def test_runner_pure_helpers_and_negative_controls() -> None:
    # 1. Netlist preparation prunes 0-port physical filler/decap cells & renames escaped dotted instances
    sample_nl = (
        "module top;\n"
        " sg13cmos5l_fill_2 FILLER_0_0 ();\n"
        " sg13cmos5l_decap_8 PHY_EDGE_0 ();\n"
        " sg13cmos5l_buf_4 \\u_prog_mem.u_dout_buf_0 (.A(n1), .X(n2));\n"
        " RM_IHPSG13_1P_256x16_c2_bm_bist \\u_prog_mem.u_sram (.A_CLK(clk));\n"
        "endmodule\n"
    )
    sim_nl, renames, pruned = rsa.prepare_sim_netlist(sample_nl, prune_zero_port_physical_cells=True)
    assert pruned == 2
    assert "FILLER_0_0" not in sim_nl and "PHY_EDGE_0" not in sim_nl
    assert "u_prog_mem_u_dout_buf_0" in sim_nl
    assert "u_prog_mem_u_sram" in sim_nl

    # 2. SDF normalization fills header typ, drops zero interconnects & RM_* macro CELL blocks, renames instances
    sample_sdf = (
        "(DELAYFILE\n"
        " (VOLTAGE 1.08::1.08)\n"
        " (TEMPERATURE 125.00::125.00)\n"
        " (CELL\n"
        '  (CELLTYPE "tt_um_2amlogic_protocol_emulator")\n'
        "  (INSTANCE)\n"
        "  (DELAY\n"
        "   (ABSOLUTE\n"
        "    (INTERCONNECT tie0 _1_.A (0.000:0.000:0.000))\n"
        "    (INTERCONNECT u_prog_mem\\.u_sram.A_DOUT[0] u_prog_mem\\.u_dout_buf_0.A (0.045:0.045:0.045))\n"
        "    (INTERCONNECT u_prog_mem\\.u_dout_buf_0.X _2_.A (0.012:0.012:0.012))\n"
        "   )\n"
        "  )\n"
        " )\n"
        " (CELL\n"
        '  (CELLTYPE "RM_IHPSG13_1P_256x16_c2_bm_bist")\n'
        "  (INSTANCE u_prog_mem\\.u_sram)\n"
        " )\n"
        ")\n"
    )
    norm_sdf, stats = rsa.normalize_sdf_text(sample_sdf, renames)
    assert "(VOLTAGE 1.08:1.08:1.08)" in norm_sdf
    assert "(0.000:0.000:0.000)" not in norm_sdf
    assert "RM_IHPSG13_1P_256x16_c2_bm_bist" not in norm_sdf
    assert "u_prog_mem_u_dout_buf_0.X" in norm_sdf
    assert stats["header_triplets_typ_filled"] == 2
    assert stats["zero_delay_interconnects_dropped"] == 1
    assert stats["macro_cell_blocks_dropped"] == 1

    # 3. Cycle sample reconstruction + X-detection positive & negative controls
    clean_events = [
        (0, "00000000", "xxxxxxxx", "00000000"),      # undriven uio_out X with oe=0 is clean!
        (21200, "10100101", "xxxx0101", "00001111"),  # driven bits [3:0] are 0/1 -> clean!
        (41500, "01011010", "00000000", "00000000"),
    ]
    samples, x_errs, dlys = rsa.reconstruct_cycle_samples_from_events(clean_events, 3)
    assert x_errs == 0
    assert dlys == [1200, 1500]
    assert samples == [(0xA5, 0x05, 0x0F), (0x5A, 0x00, 0x00), (0x5A, 0x00, 0x00)]

    x_on_driven_events = [
        (0, "00000000", "00000000", "00000000"),
        (21000, "00000000", "0000000x", "00000001"),  # oe[0]==1 with uio_out[0]==x MUST fail!
    ]
    _, x_errs_bad, _ = rsa.reconstruct_cycle_samples_from_events(x_on_driven_events, 2)
    assert x_errs_bad == 2

    # 4. STA endpoint path classifier & DEF PDN strap counter
    fake_rpt = (
        "Startpoint: \\u_prog_mem.u_sram (rising edge-triggered flip-flop clocked by clk)\n"
        "Endpoint: _5001_ (rising edge-triggered flip-flop clocked by clk)\n"
        "Path Group: clk\n"
        "Path Type: max\n"
        "   7.125000   slack (MET)\n"
    )
    cls_out = rsa.classify_sta_report_paths(fake_rpt)
    assert cls_out["sram->flop"]["worst_slack_ns"] == 7.125
    assert cls_out["sram->flop"]["violations"] == 0

    fake_def = (
        "SPECIALNETS 2 ;\n"
        "- VPWR ( * VPWR ) + ROUTED Metal4 2100 + SHAPE STRIPE ( 10000 3920 ) ( * 706880 )\n"
        "  + NEW Metal4 2810 + SHAPE STRIPE ( 20000 3920 ) ( * 432200 ) ;\n"
        "- VGND ( * VGND ) + ROUTED Metal4 2100 + SHAPE STRIPE ( 15000 3920 ) ( * 706880 )\n"
        "  + NEW Metal4 2810 + SHAPE STRIPE ( 25000 3920 ) ( * 706880 ) ;\n"
        "END SPECIALNETS\n"
    )
    pdn = rsa.count_def_pdn_straps(fake_def)
    assert pdn["total_vertical_strap_columns"] == 4
    assert pdn["core_grid_2p10um_columns"] == 2
    assert pdn["sram_bridge_2p81um_columns"] == 2

    # 5. Public hygiene negative controls
    for bad_payload in (
        '{"p": "/" "Users/alice/work"}'.replace('" "', ""),
        '{"p": "/var/folders/0h/abc/T/run"}',
        '{"runner_hostname": "box01"}',
    ):
        try:
            rsa.assert_public_hygiene(bad_payload)
        except ValueError:
            pass
        else:
            raise AssertionError(f"assert_public_hygiene failed to reject {bad_payload!r}")


def main() -> int:
    tests = [
        test_schema_provenance_and_public_hygiene,
        test_track1_all_protocols_and_firmware_images_3corner_sdf,
        test_track2_boot_straps_and_async_reset_offsets_3corner_sdf,
        test_track3_spice_pad_audit_cross_consistency,
        test_track4_sram_buffering_and_drc_electrical_margins,
        test_track5_multicorner_sta_setup_hold_and_classification,
        test_track6_pdn_irdrop_lvs_and_foundry_drc,
        test_runner_pure_helpers_and_negative_controls,
    ]
    for fn in tests:
        fn()
    print(f"PASS: {len(tests)}/{len(tests)} S.1 silicon assurance unit test suites passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
