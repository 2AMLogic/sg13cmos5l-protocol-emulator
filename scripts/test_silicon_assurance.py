#!/usr/bin/env python3
"""Unit tests for the S.1 / S.2 6-Track Post-PnR Silicon Assurance Audit.

Verifies:
  1. `docs/data/silicon_assurance_summary.json` schema completeness (supporting
     both 1-engine `S.1` and 4-engine DR 0027 `S.2` summaries), SHA-256 artifact
     provenance, `docs/silicon-assurance-audit.md` presence & public hygiene,
     and zero leaked home/temp paths or hostnames.
  2. Track 1: 4-state (`0/1/X/Z`) 3-corner (`slow`, `typ`, `fast`) post-PnR SDF
     gate-level simulation coverage across all 17 canonical protocol suites
     (`51/51` PASS) and every audited `firmware/build/*.hex` image (three SDF corners
     and one 4-state RTL reference run per single-engine image,
     plus `2` DR 0029 60 MHz 10BASE-T lockstep images `eth_10bt_{p,n}.hex`
     bound by SHA-256 in `multi_engine_sdf`), covering all `4` concurrent
     multi-engine workloads (`3` DR 0027 50 MHz demos `multi_engine_bridge`,
     `multi_engine_loopback`, `multi_engine_sec_pm_reload_eng3` + `1` DR 0029
     60 MHz 2-engine lockstep `multi_engine_eth_10bt` -> `12/12` SDF PASS +
     `4/4` RTL PASS), zero X/Z output errors, zero RTL/ISS lockstep mismatches,
     monotonic `fast <= typ <= slow` `clk -> out` pin delays, and zero
     reference-decoder violations.
  3. Track 2: All 4 boot straps (`MODE=1` serial + `PM_CRC`, `MODE=0` `2'b00`
     UART loader NAK/ACK, `2'b01` SPI-flash `0x03` READ + corrupt `HALT`,
     `2'b10` warm-start signed SRAM + corrupt `HALT` + `2'b11` fallback) and
     all 10 swept async `rst_n` release offsets (`0.0 .. 19.8 ns`) across all
     3 SDF corners (`30/30` PASS, `0` X-lockups).
  4. Track 3: Cross-consistency with `docs/data/spice_pad_audit.json` (#304).
  5. Track 4: Whole-die SRAM pin capacitance, input slew, and `A_DOUT`
     buffering (`27 * N` input + `16 * N` `A_DOUT` explicit buffers across all
     `N` `RM_IHPSG13_1P_1024x16_c2_bm_bist` macros, `0` `max_cap`/`max_slew`/
     `max_fanout` violations across all 3 corners, every `A_DOUT` net `<= 64.0 fF`).
  6. Track 5: Multi-corner 50 MHz setup & fast-corner hold slacks, `fmax`,
     live OpenSTA agreement, and endpoint path-class coverage (#522, #677).
  7. Track 6: Whole-die `Metal4` PDN IR-drop, vertical `Metal4` strap & SRAM
     bridge inventory, `0` Netgen LVS errors, `0` antenna violations, and `0`
     KLayout SG13CMOS5L PDK DRC violations (#350, #329, #365 / DR 0023).
  8. Pure netlist/SDF/waveform/STA/DEF/multi-SRAM/multi-engine helpers in
     `scripts/run_silicon_assurance.py` including negative controls.

Standard library only; registered in `scripts/lint-manifest.txt`.
"""

from __future__ import annotations

import argparse
from contextlib import redirect_stderr
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from unittest import TestCase, mock

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))
import run_silicon_assurance as rsa  # noqa: E402
import run_verified_assurance as rva  # noqa: E402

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
    "jtag_controller",
}


def _load_summary(summary_path: Path = SUMMARY_JSON) -> dict:
    assert summary_path.is_file(), f"missing {summary_path}"
    return json.loads(summary_path.read_text(encoding="utf-8"))


def test_schema_provenance_and_public_hygiene(summary_path: Path = SUMMARY_JSON) -> None:
    raw_json = summary_path.read_text(encoding="utf-8")
    rsa.assert_public_hygiene(raw_json)
    assert not FORBIDDEN_PRIVATE_RE.search(raw_json), "private repo reference in summary JSON"

    assert AUDIT_MD.is_file(), f"missing {AUDIT_MD}"
    raw_md = AUDIT_MD.read_text(encoding="utf-8")
    assert not rsa.HOME_OR_TMP_PATH_RE.search(raw_md), "home/tmp path leaked in silicon-assurance-audit.md"
    assert not FORBIDDEN_PRIVATE_RE.search(raw_md), "private repo reference in silicon-assurance-audit.md"

    doc = json.loads(raw_json)
    assert doc["schema_version"] == 1
    assert doc["milestone"] in ("S.1", "S.2")
    assert doc["overall_status"] == "PASS"

    prov = doc["signoff_provenance"]
    assert prov["die_tiles"] == "8x4"
    assert prov["pdk_name"] == "ihp-sg13cmos5l"
    assert prov["pdk_commit"] == "e73adb4045731ddec21634146d536380057f6a26"
    assert prov["macro_cell"] == "RM_IHPSG13_1P_1024x16_c2_bm_bist"

    if doc["milestone"] == "S.1":
        assert prov["macro_instance_count"] == 1
        assert prov["sequential_ff_count"] == 264
        assert prov["stdcell_instance_count"] == 4227
        assert prov["fill_decap_instance_count"] == 90343
    else:
        assert prov["engine_count"] == 4
        assert prov["sram_macro_instance_count"] == 5
        assert prov["macro_instance_count"] == 6
        if prov.get("artwork_macro_instance_count", 0) > 0:
            assert prov["artwork_macro_cell"] == "tt_2am_owl_emblem"
        assert prov["sequential_ff_count"] >= 1000
        assert prov["stdcell_instance_count"] >= 12000
        assert prov["fill_decap_instance_count"] >= 30000

    shas = prov["artifacts_sha256"]
    for key in (
        "netlist_v",
        "spef_nom",
        "metrics_csv",
        "sdc",
        "gds",
        "foundry_drc_xml",
        "stdcell_verilog_v",
        "udp_verilog_v",
    ):
        assert SHA64_RE.fullmatch(shas.get(key, "")), f"invalid sha256 for {key}: {shas.get(key)}"
    if str(prov["ci_run_id"]) == "52359005000":
        assert "Cumulative S.5 results" in raw_md
        assert "final S.6 layout is run `52719069817`" in raw_md
        assert "on the final `8x4` sign-off database" not in raw_md
    assert raw_md == rsa.render_silicon_assurance_markdown(doc), (
        "docs/silicon-assurance-audit.md is out of sync with render_silicon_assurance_markdown(summary_json)"
    )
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


def test_track1_all_protocols_and_firmware_images_3corner_sdf(summary_path: Path = SUMMARY_JSON) -> None:
    doc = _load_summary(summary_path)
    t1 = doc["tracks"]["track1_post_pnr_sdf_protocols"]
    assert tuple(t1["corners"]) == EXPECTED_CORNERS
    assert t1["sdf_triplet_flags"] == {
        "nom_slow_1p08V_125C": "-Tmax",
        "nom_typ_1p20V_25C": "-Ttyp",
        "nom_fast_1p32V_m40C": "-Tmin",
    }
    assert t1["shipped_protocol_count"] == 16
    assert t1["canonical_protocol_suite_count"] == 17
    assert t1["canonical_protocol_corner_runs"] == 51
    assert t1["canonical_protocol_corner_passes"] == 51
    assert t1["total_x_or_z_errors"] == 0
    assert t1["total_rtl_lockstep_mismatches"] == 0
    assert t1["total_iss_lockstep_mismatches"] == 0

    canon_by_id = {p["protocol_id"]: p for p in t1["canonical_protocols"]}
    assert set(canon_by_id) == EXPECTED_CANONICAL_PROTOCOLS
    assert "i2s_rx" in canon_by_id["i2s_tx"]["verified_images"]
    assert "jtag_probe" in canon_by_id["jtag_controller"]["verified_images"]
    for pid, pentry in canon_by_id.items():
        assert pentry["all_3_corners_pass"] is True, pid
        assert pentry["x_or_z_errors_total"] == 0, pid
        dlys = pentry["max_clk_to_out_ns_by_corner"]
        assert (
            dlys["nom_fast_1p32V_m40C"]
            <= dlys["nom_typ_1p20V_25C"]
            <= dlys["nom_slow_1p08V_125C"]
        ), (pid, dlys)

    build_hex = sorted((REPO_ROOT / "firmware" / "build").glob("*.hex"))
    assert t1["firmware_inventory"] == [p.stem for p in build_hex]
    assert t1["pending_coverage_images"] == rsa.PENDING_COVERAGE_IMAGES == {"dali_gear": "#895"}
    assert "dali_gear" not in canon_by_id["dali_tx"]["verified_images"]
    assert "track1_all_firmware_image_corner_runs" not in doc["headline_summary"]
    audited = set(rsa.audited_images({p.stem for p in build_hex}))
    disk_hex_files = [p for p in build_hex if p.stem in audited]
    expected_sdf_runs = len(audited) * len(EXPECTED_CORNERS)
    assert t1["firmware_image_count"] == len(audited)
    assert t1["total_sdf_corner_runs"] == expected_sdf_runs
    assert t1["passed_sdf_corner_runs"] == expected_sdf_runs
    assert t1["total_rtl_reference_runs"] == len(audited)
    errors = rsa.track1_coverage_errors(
        t1, REPO_ROOT / "firmware/build", set(rsa.PENDING_COVERAGE_IMAGES), frozenset(rsa.IMAGES_CHECKED_ELSEWHERE)
    )
    assert not errors, errors

    expected_stdcell_sha = doc["signoff_provenance"]["artifacts_sha256"]["stdcell_verilog_v"]
    expected_udp_sha = doc["signoff_provenance"]["artifacts_sha256"]["udp_verilog_v"]
    assert SHA64_RE.fullmatch(expected_stdcell_sha)
    assert SHA64_RE.fullmatch(expected_udp_sha)

    fw_by_name = {e["image"]: e for e in t1["firmware_images"]}
    assert len(t1["firmware_images"]) == len(audited)
    assert set(fw_by_name) == audited
    for hex_path in disk_hex_files:
        e = fw_by_name[hex_path.stem]
        assert e["hex_sha256"] == rsa.sha256_file(hex_path), f"stale hex hash for {hex_path.name}"
        assert e.get("stdcell_verilog_sha256") == expected_stdcell_sha, (
            f"stdcell_verilog_sha256 mismatch for {hex_path.stem}: "
            f"{e.get('stdcell_verilog_sha256')} != {expected_stdcell_sha}"
        )
        assert e.get("udp_verilog_sha256") == expected_udp_sha, (
            f"udp_verilog_sha256 mismatch for {hex_path.stem}: "
            f"{e.get('udp_verilog_sha256')} != {expected_udp_sha}"
        )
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
            assert cr["sdf_corner"] == cname
            assert cr["sdf_triplet_flag"] == t1["sdf_triplet_flags"][cname]
            assert cr["x_or_z_errors_run_phase"] == 0
            assert cr["iss_lockstep_mismatches"] == 0
            assert cr["rtl_lockstep_mismatches"] == 0
            assert cr["load_pm_crc_observed_hex"] == e["expected_pm_crc_hex"]
            assert cr["samples_digest_sha256"] == rtl_digest
            assert cr["output_transitions"] > 0
            assert 0.2 <= cr["max_clk_to_out_ns"] <= 8.0
            assert cr["setup_margin_to_16ns_sample_ns"] >= 8.0
            assert cr["protocol_check"]["violations"] == 0

        assert (
            corners["nom_fast_1p32V_m40C"]["max_clk_to_out_ns"]
            <= corners["nom_typ_1p20V_25C"]["max_clk_to_out_ns"]
            <= corners["nom_slow_1p08V_125C"]["max_clk_to_out_ns"]
        ), hex_path.stem

    # Sub-nanosecond (1 ps) gate-level timing check: zero whole-ns refresh-pending exceptions remain
    assert rsa.whole_ns_timed_images(doc) == [], (
        f"Whole-ns 1 ns refresh-pending images remain in summary: {rsa.whole_ns_timed_images(doc)}"
    )
    if summary_path.resolve() == SUMMARY_JSON.resolve():
        assert "refresh pending" not in AUDIT_MD.read_text(encoding="utf-8"), (
            "docs/silicon-assurance-audit.md still carries a refresh-pending exception notice"
        )
    all_sdf_max_delays = [
        e["corners"][cname]["max_clk_to_out_ns"]
        for e in t1["firmware_images"]
        for cname in EXPECTED_CORNERS
    ]
    assert any(round(d, 3) != float(int(round(d))) for d in all_sdf_max_delays), (
        "All SDF max_clk_to_out_ns values are whole integers; expected sub-ns 1 ps event timestamps"
    )

    if doc["milestone"] == "S.2" or "multi_engine_sdf" in t1:
        assert "multi_engine_sdf" in t1, "S.2 4-engine summary missing multi_engine_sdf"
        me = t1["multi_engine_sdf"]
        assert me["status"] == "PASS"
        assert me["decision_record"] == "DR 0027 / DR 0029"
        assert me["decision_records"] == ["DR 0027", "DR 0029"]
        assert me["engine_count"] == 4
        assert me["demo_count"] == 4
        assert me["dr0027_demo_count"] == 3
        assert me["dr0029_demo_count"] == 1
        assert me["covered_firmware_images"] == ["eth_10bt_n", "eth_10bt_p"]
        assert me["total_sdf_corner_runs"] == me["demo_count"] * 3 == 12
        assert me["passed_sdf_corner_runs"] == me["total_sdf_corner_runs"] == 12
        assert me["total_rtl_reference_runs"] == me["demo_count"] == 4
        assert me["total_x_or_z_errors"] == 0
        assert me["total_rtl_lockstep_mismatches"] == 0
        assert me["total_iss_lockstep_mismatches"] == 0

        demos_by_id = {d["demo_id"]: d for d in me["demos"]}
        assert set(demos_by_id) == {
            "multi_engine_bridge",
            "multi_engine_loopback",
            "multi_engine_sec_pm_reload_eng3",
            "multi_engine_eth_10bt",
        }
        for demo_id, dentry in demos_by_id.items():
            expected_dr = "DR 0029" if demo_id == "multi_engine_eth_10bt" else "DR 0027"
            assert dentry["decision_record"] == expected_dr, (demo_id, dentry.get("decision_record"))
            assert dentry["stdcell_verilog_sha256"] == expected_stdcell_sha
            assert dentry["udp_verilog_sha256"] == expected_udp_sha
            assert dentry["logger_resolution_ps"] == 1
            assert dentry["all_3_corners_pass"] is True, demo_id
            assert dentry["x_or_z_errors_total"] == 0, demo_id
            assert dentry["rtl_lockstep_mismatches_total"] == 0, demo_id
            assert dentry["iss_lockstep_mismatches_total"] == 0, demo_id
            m_rtl = dentry["rtl_reference"]
            assert m_rtl["pass"] is True
            assert m_rtl["sdf_annotated"] is False
            assert m_rtl["x_or_z_errors_run_phase"] == 0
            assert m_rtl["iss_lockstep_mismatches"] == 0
            m_rtl_digest = m_rtl["samples_digest_sha256"]
            assert SHA64_RE.fullmatch(m_rtl_digest)

            mcorners = dentry["corners"]
            assert set(mcorners) == set(EXPECTED_CORNERS)
            sample_ns = dentry.get("sample_offset_ns", 16.0)
            min_expected_margin_ns = float(int(sample_ns)) - 8.0
            for cname in EXPECTED_CORNERS:
                mc = mcorners[cname]
                assert mc["pass"] is True, (demo_id, cname)
                assert mc["sdf_annotated"] is True
                assert mc["sdf_corner"] == cname
                assert mc["sdf_triplet_flag"] == t1["sdf_triplet_flags"][cname]
                assert mc["x_or_z_errors_run_phase"] == 0
                assert mc["rtl_lockstep_mismatches"] == 0
                assert mc["iss_lockstep_mismatches"] == 0
                assert mc["samples_digest_sha256"] == m_rtl_digest
                assert mc["output_transitions"] > 0
                assert 0.2 <= mc["max_clk_to_out_ns"] <= 8.0
                margin_ns = mc.get("setup_margin_to_sample_ns", mc.get("setup_margin_to_16ns_sample_ns"))
                assert margin_ns is not None and margin_ns >= min_expected_margin_ns, (
                    demo_id,
                    cname,
                    margin_ns,
                    min_expected_margin_ns,
                )
                assert mc["multi_engine_check"]["violations"] == 0

            assert (
                mcorners["nom_fast_1p32V_m40C"]["max_clk_to_out_ns"]
                <= mcorners["nom_typ_1p20V_25C"]["max_clk_to_out_ns"]
                <= mcorners["nom_slow_1p08V_125C"]["max_clk_to_out_ns"]
            ), demo_id

        b_chk = demos_by_id["multi_engine_bridge"]["corners"]["nom_slow_1p08V_125C"]["multi_engine_check"]
        assert b_chk["spi_bytes_hex"] == ["0xa5", "0x3c", "0x81", "0x5a", "0xf0", "0x0f"]
        assert b_chk["cycle_grid_jitter_ns"] == 0.0
        assert b_chk["all_three_engines_simultaneous_cycles"] >= 200

        l_chk = demos_by_id["multi_engine_loopback"]["corners"]["nom_slow_1p08V_125C"]["multi_engine_check"]
        assert l_chk["uart_frames_hex"] == ["0xa5", "0x3c", "0x96", "0x0f"]
        assert l_chk["dr0020_1ps_high_drive_glitches"] == 0
        assert l_chk["eng0_verified_progress_hex"][-1] == "0x44"

        eth_demo = demos_by_id["multi_engine_eth_10bt"]
        assert eth_demo["clock_freq_mhz"] == 60.0
        assert eth_demo["clock_period_ns"] == 16.666
        assert eth_demo["sample_offset_ns"] == 12.666
        assert eth_demo["engines_exercised"] == [0, 1]
        assert eth_demo["firmware_images"] == ["eth_10bt_p", "eth_10bt_n"]
        p_hex = REPO_ROOT / "firmware" / "build" / "eth_10bt_p.hex"
        n_hex = REPO_ROOT / "firmware" / "build" / "eth_10bt_n.hex"
        assert eth_demo["loaded_banks"]["0"]["image"] == "eth_10bt_p"
        assert eth_demo["loaded_banks"]["0"]["sha256"] == rsa.sha256_file(p_hex)
        assert eth_demo["loaded_banks"]["1"]["image"] == "eth_10bt_n"
        assert eth_demo["loaded_banks"]["1"]["sha256"] == rsa.sha256_file(n_hex)
        for tgt_rec in [eth_demo["rtl_reference"], *eth_demo["corners"].values()]:
            # 1 ps logger (#982): no TD+/TD- skew figure is derived from this check
            echk = tgt_rec["multi_engine_check"]
            assert echk["violations"] == 0
            assert echk["frame_octets"] == 64
            assert echk["udp_port"] == 4660
            assert echk["udp_payload_ascii"] == "HELLO JANE STREET!"
            assert echk["logger_resolution_ps"] == 1
            assert 0 <= echk["max_pin_edge_error_ps"] <= rsa.EDGE_TOLERANCE_PS
            for k in echk:
                assert "skew" not in k, f"unexpected skew field {k!r}"


def test_track2_boot_straps_and_async_reset_offsets_3corner_sdf(summary_path: Path = SUMMARY_JSON) -> None:
    doc = _load_summary(summary_path)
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
            assert o["capture_edge_delta_cycles"] == o["first_banner_cycle"] - 2329
            assert o["first_banner_cycle"] in rsa.reset_offset_banner_cycles(o["offset_ns"])
            assert o["first_banner_cycle"] >= prev_banner_cyc
            prev_banner_cyc = o["first_banner_cycle"]


def test_track3_spice_pad_audit_cross_consistency(summary_path: Path = SUMMARY_JSON) -> None:
    doc = _load_summary(summary_path)
    t3 = doc["tracks"]["track3_spice_pad_audit"]
    assert t3["issue"] == "#304"
    assert t3["source_sha256"] == rsa.sha256_file(SPICE_JSON)
    assert t3["pdk_commit"] == "e73adb4045731ddec21634146d536380057f6a26"

    i2c_m = t3["i2c_fast_mode_400khz_um10204"]
    assert i2c_m["um10204_valid_rc_loads_tr_le_300ns"] == 9
    assert i2c_m["firmware_write_80_55_pass_ratio"] == "9/9"
    assert i2c_m["rejected_80_45_pass_ratio"] == "8/9"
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


def test_track4_sram_buffering_and_drc_electrical_margins(summary_path: Path = SUMMARY_JSON) -> None:
    doc = _load_summary(summary_path)
    t4 = doc["tracks"]["track4_sram_pin_cap_slew_and_buffering"]
    assert t4["macro_cell"] == "RM_IHPSG13_1P_1024x16_c2_bm_bist"
    assert t4["total_max_cap_violations_all_corners"] == 0
    assert t4["total_max_slew_violations_all_corners"] == 0
    assert t4["total_max_fanout_violations_all_corners"] == 0

    nb = t4["netlist_buffer_audit"]
    sram_n = nb["sram_macro_count"]
    assert sram_n == (1 if doc["milestone"] == "S.1" else 5)
    assert nb["input_driver_cell"] == "sg13cmos5l_buf_4"
    assert nb["input_driver_count"] == 29 * sram_n
    assert nb["output_isolation_cell"] == "sg13cmos5l_buf_4"
    assert nb["output_isolation_count"] == 16 * sram_n
    assert nb["total_explicit_sram_buffers"] == 45 * sram_n
    if sram_n == 1:
        assert nb["sequential_dfrbpq_1_count"] == 264
    else:
        assert nb["sequential_dfrbpq_1_count"] >= 1000
        assert nb["sram_prefixes"] == ["u_prog_mem", "u_eng1_pm", "u_eng2_pm", "u_eng3_pm", "u_ext"]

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
        assert len(c4["a_dout_pins"]) == 16 * sram_n
        for pin_row in c4["a_dout_pins"]:
            assert pin_row["drivers"] == 1
            assert 1 <= pin_row["loads"] <= 2
            assert pin_row["total_cap_max_ff"] <= 64.0
            assert pin_row["slack_ff"] >= (9.5 if sram_n == 1 else 0.0)


def test_track5_multicorner_sta_setup_hold_and_classification(summary_path: Path = SUMMARY_JSON) -> None:
    doc = _load_summary(summary_path)
    t5 = doc["tracks"]["track5_multicorner_sta_setup_and_hold"]
    expected_ff_count = doc["tracks"]["track4_sram_pin_cap_slew_and_buffering"]["netlist_buffer_audit"][
        "sequential_dfrbpq_1_count"
    ]
    # The final layout was built and checked at 60 MHz, a fifth faster than the 50 MHz the chip runs at.
    assert t5["target_clock_mhz"] == 60.0
    assert t5["target_clock_period_ns"] == 16.6667
    assert t5["io_delay_ns"] == 3.3333
    assert t5["total_setup_violations_all_corners"] == 0
    assert t5["total_hold_violations_all_corners"] == 0

    pc = t5["per_corner"]
    if doc["milestone"] == "S.1":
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
    else:
        # Against a 16.67 ns period, not 20 ns.
        assert pc["nom_slow_1p08V_125C"]["setup_ws_ns"] > 0.0
        assert pc["nom_typ_1p20V_25C"]["setup_ws_ns"] >= 6.0
        assert pc["nom_fast_1p32V_m40C"]["setup_ws_ns"] >= 8.0
        assert pc["nom_fast_1p32V_m40C"]["hold_ws_ns"] >= 0.04
        assert pc["nom_fast_1p32V_m40C"]["hold_r2r_ws_ns"] >= 0.04
        assert (
            60.0
            <= pc["nom_slow_1p08V_125C"]["fmax_mhz"]
            < pc["nom_typ_1p20V_25C"]["fmax_mhz"]
            < pc["nom_fast_1p32V_m40C"]["fmax_mhz"]
        )

    for cname in EXPECTED_CORNERS:
        c5 = pc[cname]
        assert c5["setup_violations"] == 0
        assert c5["setup_r2r_violations"] == 0
        assert c5["hold_violations"] == 0
        assert c5["hold_r2r_violations"] == 0
        assert abs(c5["opensta_live_recheck_setup_ws_ns"] - c5["setup_ws_ns"]) < 0.002
        assert abs(c5["opensta_live_recheck_hold_ws_ns"] - c5["hold_ws_ns"]) < 0.002
        setup_cls = c5["setup_endpoint_classes"]
        hold_cls = c5["hold_endpoint_classes"]
        # At the slow corner the 1,000 worst paths all start at a memory, so in->out is not among them.
        slow = doc["milestone"] != "S.1" and cname == "nom_slow_1p08V_125C"
        for req_setup in ("sram->flop", "sram->sram", "in->async_flop") + (() if slow else ("in->out",)):
            assert req_setup in setup_cls, (cname, req_setup)
        for req_hold in ("flop->flop", "flop->sram", "in->async_flop"):
            assert req_hold in hold_cls, (cname, req_hold)
        if doc["milestone"] == "S.1":
            assert "flop->flop" in setup_cls
            assert setup_cls["in->async_flop"]["path_count"] == expected_ff_count
            assert hold_cls["in->async_flop"]["path_count"] == expected_ff_count
        else:
            # LibreLane reports top 1,000 paths per group (`-group_count 1000`)
            async_setup_total = setup_cls["in->async_flop"]["path_count"] + setup_cls.get(
                "flop->async_flop", {"path_count": 0}
            )["path_count"]
            assert async_setup_total == min(expected_ff_count, 1000)
            async_hold_total = hold_cls["in->async_flop"]["path_count"] + hold_cls.get(
                "flop->async_flop", {"path_count": 0}
            )["path_count"]
            assert async_hold_total == min(expected_ff_count, 1000)
        for cls_map in (setup_cls, hold_cls):
            for cls_entry in cls_map.values():
                assert cls_entry["violations"] == 0
                assert cls_entry["worst_slack_ns"] > 0.0


def test_track6_pdn_irdrop_lvs_and_foundry_drc(summary_path: Path = SUMMARY_JSON) -> None:
    doc = _load_summary(summary_path)
    t6 = doc["tracks"]["track6_pdn_irdrop_lvs_and_drc_signoff"]
    sram_n = 1 if doc["milestone"] == "S.1" else 5

    ir = t6["pdn_ir_drop"]
    assert ir["supply_voltage_v"] == 1.20
    assert ir["power_grid_violations"] == 0
    geom = ir["pdn_geometry"]
    assert geom["metal_layer"] == "Metal4"
    assert geom["sram_bridge_2p81um_columns"] == 40 * sram_n
    assert geom["sram_bridge_2p81um_segments"] == 56 * sram_n

    if sram_n == 1:
        assert abs(ir["vpwr_worst_drop_mv"] - 2.0375) < 0.02
        assert abs(ir["vpwr_worst_drop_pct"] - 0.1698) < 0.01
        assert abs(ir["vpwr_avg_drop_mv"] - 0.6012) < 0.02
        assert geom["total_vertical_strap_columns"] == 107
        assert geom["core_grid_2p10um_columns"] == 67
    else:
        assert 0.5 <= ir["vpwr_worst_drop_mv"] <= 15.0
        assert 0.04 <= ir["vpwr_worst_drop_pct"] <= 1.25
        assert 0.2 <= ir["vpwr_avg_drop_mv"] <= 10.0
        assert geom["total_vertical_strap_columns"] >= 180

    lvs = t6["lvs_and_antenna"]
    assert lvs["netgen_lvs_errors"] == 0
    assert lvs["lvs_device_differences"] == 0
    assert lvs["lvs_net_differences"] == 0
    assert lvs["lvs_property_failures"] == 0
    assert lvs["route_antenna_violations"] == 0
    assert lvs["tritonroute_drc_errors"] == 0

    drc = t6["foundry_drc_and_sram_exception"]
    gds_sha = doc["signoff_provenance"]["artifacts_sha256"]["gds"]
    drc_xml_sha = doc["signoff_provenance"]["artifacts_sha256"]["foundry_drc_xml"]
    assert drc["klayout_pdk_sg13cmos5l_drc_violations"] == 0
    assert drc["logic_and_routing_drc_violations_outside_sram"] == 0
    assert drc["magic_illegal_overlap_count"] == 0

    fdrc_rep = drc["foundry_drc_report"]
    assert fdrc_rep["report_sha256"] == drc_xml_sha
    assert fdrc_rep["bound_gds_sha256"] == gds_sha
    assert fdrc_rep["ci_run_id"] == doc["signoff_provenance"]["ci_run_id"]
    assert fdrc_rep["top_cell"] == rsa.HDL_TOPLEVEL
    assert fdrc_rep["rules_checked_categories"] > 0
    assert fdrc_rep["item_count"] == 0

    klt_sram = drc["klt_deck_sram_marker_25_0_findings"]
    assert klt_sram["total"] == 17540 * sram_n
    assert klt_sram["nwell.enclosing.pactiv.1"] == 17408 * sram_n
    assert klt_sram["nwell.space.2"] == 132 * sram_n
    assert klt_sram["bound_gds_sha256"] == gds_sha
    assert SHA64_RE.fullmatch(klt_sram["source_sha256"])
    src_art = REPO_ROOT / klt_sram["source_artifact"]
    src_rec = REPO_ROOT / klt_sram["source_record"]
    assert src_art.is_file(), f"missing klt DRC artifact {src_art}"
    assert src_rec.is_file(), f"missing klt DRC record {src_rec}"
    assert rsa.sha256_file(src_art) == klt_sram["source_sha256"]
    assert klt_sram["disclosed_exception_issue"] == "#365"
    assert klt_sram["decision_record"] == "DR 0023"


def test_runner_pure_helpers_and_negative_controls() -> None:
    # 0. Inventory accounts for the replacement gear separately from measured images.
    covered = set(rsa.IMAGE_TO_PROTOCOL_SUITE) - set(rsa.PENDING_COVERAGE_IMAGES)
    multi_covered = set(rsa.MULTI_ENGINE_FIRMWARE_IMAGES)
    pending = set(rsa.PENDING_COVERAGE_IMAGES)
    assert pending == {"dali_gear"}
    assert rsa.IMAGE_TO_PROTOCOL_SUITE["dali_gear"] == "dali_tx"
    assert multi_covered == {"eth_10bt_p", "eth_10bt_n"}
    elsewhere = set(rsa.IMAGES_CHECKED_ELSEWHERE)
    assert elsewhere == {
        "classifier_decide", "classifier_listen", "classifier_measure", "classifier_replay",
        "edge_capture", "swd_target",
    }
    all_expected_stems = covered | multi_covered | pending | elsewhere
    assert rsa.audited_images(all_expected_stems) == sorted(covered)
    for bad in (
        all_expected_stems | {"unlisted_image"},  # uncovered image on disk
        all_expected_stems - {"eth_10bt_p"},  # multi-engine image missing from disk
        all_expected_stems - {"uart_tx"},  # single-engine image missing from disk
    ):
        try:
            rsa.audited_images(bad)
        except RuntimeError as exc:
            assert "inventory drift" in str(exc)
        else:
            raise AssertionError(f"image inventory drift was accepted: {bad}")

    # Double-counting guard: an image listed in BOTH single-engine and multi-engine maps must fail
    orig_multi = dict(rsa.MULTI_ENGINE_FIRMWARE_IMAGES)
    try:
        rsa.MULTI_ENGINE_FIRMWARE_IMAGES["uart_tx"] = "multi_engine_bridge"
        try:
            rsa.audited_images(all_expected_stems)
        except RuntimeError as exc:
            assert "inventory drift" in str(exc) and "uart_tx" in str(exc)
        else:
            raise AssertionError("double-counted firmware image was accepted")
    finally:
        rsa.MULTI_ENGINE_FIRMWARE_IMAGES.clear()
        rsa.MULTI_ENGINE_FIRMWARE_IMAGES.update(orig_multi)

    # 1. Netlist preparation prunes 0-port physical filler/decap cells, keeps owl artwork,
    #    & renames escaped dotted instances across all SRAM macro hierarchies
    sample_nl = (
        "module top;\n"
        " sg13cmos5l_fill_2 FILLER_0_0 ();\n"
        " sg13cmos5l_decap_8 PHY_EDGE_0 ();\n"
        " sg13cmos5l_antennanp ANTENNA_8 (.A(ui_in[5]));\n"
        " tt_2am_owl_emblem u_owl_art ();\n"
        " sg13cmos5l_buf_4 \\u_prog_mem.u_dout_buf_0 (.A(n1), .X(n2));\n"
        " RM_IHPSG13_1P_1024x16_c2_bm_bist \\u_prog_mem.u_sram (.A_CLK(clk));\n"
        " RM_IHPSG13_1P_1024x16_c2_bm_bist \\u_eng2_pm.u_sram (.A_CLK(clk));\n"
        "endmodule\n"
    )
    sim_nl, renames, pruned = rsa.prepare_sim_netlist(sample_nl, prune_zero_port_physical_cells=True)
    assert pruned == 2
    assert "FILLER_0_0" not in sim_nl and "PHY_EDGE_0" not in sim_nl and "ANTENNA_8" not in sim_nl
    assert "tt_2am_owl_emblem u_owl_art ();" in sim_nl
    assert "u_prog_mem_u_dout_buf_0" in sim_nl
    assert "u_prog_mem_u_sram" in sim_nl
    assert "u_eng2_pm_u_sram" in sim_nl

    # 1b. Multi-SRAM + upsized buffer (`sg13cmos5l_buf_8`) + passive owl artwork netlist audit
    in_names = (
        ["u_ren_drv", "u_men_drv", "u_wen_drv"]
        + [f"u_addr_drv_{i}" for i in range(10)]
        + [f"u_din_drv_{i}" for i in range(16)]
    )
    nl_4sram_lines = ["module top;", " tt_2am_owl_emblem u_owl_art ();"]
    for pfx in ("u_prog_mem", "u_eng1_pm", "u_eng2_pm", "u_eng3_pm"):
        nl_4sram_lines.append(f" RM_IHPSG13_1P_1024x16_c2_bm_bist \\{pfx}.u_sram (.A_CLK(clk));")
        for nm in in_names:
            nl_4sram_lines.append(f" sg13cmos5l_buf_4 \\{pfx}.{nm} (.A(a), .X(x));")
        for bi in range(16):
            bcell = "sg13cmos5l_buf_8" if (pfx == "u_prog_mem" and bi in (1, 6, 12)) else "sg13cmos5l_buf_4"
            nl_4sram_lines.append(f" {bcell} \\{pfx}.u_dout_buf_{bi} (.A(a), .X(x));")
    nl_4sram_lines.append(" sg13cmos5l_dfrbpq_1 ff0 (.CLK(clk));")
    nl_4sram_lines.append("endmodule")
    buf_audit_4 = rsa._audit_sram_buffers_in_netlist("\n".join(nl_4sram_lines))
    assert buf_audit_4["sram_macro_count"] == 4
    assert buf_audit_4["sram_prefixes"] == ["u_prog_mem", "u_eng1_pm", "u_eng2_pm", "u_eng3_pm"]
    assert buf_audit_4["input_driver_count"] == 116
    assert buf_audit_4["output_isolation_count"] == 64
    assert buf_audit_4["total_explicit_sram_buffers"] == 180
    assert buf_audit_4["output_isolation_cell_breakdown"] == {"sg13cmos5l_buf_4": 61, "sg13cmos5l_buf_8": 3}
    assert buf_audit_4["artwork_macro_cell"] == "tt_2am_owl_emblem"
    assert buf_audit_4["artwork_macro_count"] == 1

    # 2. SDF normalization fills header typ, drops zero interconnects & RM_* macro CELL blocks, renames instances
    sram_delays = "".join(
        f"    (IOPATH A_CLK A_DOUT[{b}] (3.{b:02d}::3.{b:02d}) (3.{b:02d}::3.{b:02d}))\n" for b in range(16)
    )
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
        "    (INTERCONNECT ui_in[5] ANTENNA_8.A (0.041:0.043:0.046))\n"
        "    (INTERCONNECT ui_in[5] _1_.A (0.041:0.043:0.046))\n"
        "    (INTERCONNECT u_prog_mem\\.u_sram.A_DOUT[0] u_prog_mem\\.u_dout_buf_0.A (0.045:0.045:0.045))\n"
        "    (INTERCONNECT u_eng2_pm\\.u_sram.A_DOUT[4] _2_.A (0.052:0.052:0.052))\n"
        "    (INTERCONNECT u_prog_mem\\.u_dout_buf_0.X _2_.A (0.012:0.012:0.012))\n"
        "   )\n"
        "  )\n"
        " )\n"
        " (CELL\n"
        '  (CELLTYPE "RM_IHPSG13_1P_1024x16_c2_bm_bist")\n'
        "  (INSTANCE u_prog_mem\\.u_sram)\n"
        + sram_delays
        + " )\n"
        " (CELL\n"
        '  (CELLTYPE "RM_IHPSG13_1P_1024x16_c2_bm_bist")\n'
        "  (INSTANCE u_eng2_pm\\.u_sram)\n"
        + sram_delays
        + " )\n"
        ")\n"
    )
    norm_sdf, stats = rsa.normalize_sdf_text(sample_sdf, renames)
    assert "(VOLTAGE 1.08:1.08:1.08)" in norm_sdf
    assert "(0.000:0.000:0.000)" not in norm_sdf
    assert "ANTENNA_8.A" not in norm_sdf
    assert "(INTERCONNECT ui_in[5] _1_.A (0.041:0.043:0.046))" in norm_sdf
    assert "RM_IHPSG13_1P_1024x16_c2_bm_bist" not in norm_sdf
    assert "u_prog_mem_u_dout_buf_0.X" in norm_sdf
    # The memories' clock-to-output delays move to the 16 output buffers of each model.
    for inst in ("u_prog_mem_u_sram", "u_eng2_pm_u_sram"):
        for b in range(16):
            assert f"(INSTANCE {inst}.i_SRAM_1P_behavioral_bm_bist.b{b})" in norm_sdf
    assert norm_sdf.count("(IOPATH A X (3.07:") == 2
    with TestCase().assertRaisesRegex(ValueError, "not 0..15"):
        rsa.normalize_sdf_text(sample_sdf.replace("A_DOUT[7] (3.07", "A_DOUT[6] (3.07"), renames)
    assert "u_eng2_pm_u_sram.A_DOUT[4]" in norm_sdf
    assert stats["header_triplets_typ_filled"] == 2
    assert stats["zero_delay_interconnects_dropped"] == 1
    assert stats["antenna_diode_interconnects_dropped"] == 1
    assert stats["macro_cell_blocks_dropped"] == 2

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

    # 3b. 60 MHz (16,666 ps period, 12,666 ps sample strobe) with 1 ps event timestamps
    events_60mhz = [
        (0, "00000000", "00000000", "00000000"),
        (18666, "00000001", "00000000", "00000001"),  # cycle 1 edge (16.666 ns) + 2.0 ns
        (36332, "00000000", "00000001", "00000001"),  # cycle 2 edge (33.332 ns) + 3.0 ns
    ]
    samples_60, x_60, dlys_60 = rsa.reconstruct_cycle_samples_from_events(
        events_60mhz,
        2,
        clk_period_ps=16_666,
        sample_offset_ps=12_666,
    )
    assert x_60 == 0
    assert dlys_60 == [2000, 3000]
    assert samples_60 == [(0x01, 0x00, 0x01), (0x00, 0x01, 0x01)]

    # 4. STA endpoint path classifier (multi-SRAM aware) & DEF PDN strap counter
    fake_rpt = (
        "Startpoint: \\u_eng2_pm.u_sram (rising edge-triggered flip-flop clocked by clk)\n"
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

    # 5. DR 0027 + DR 0029 Multi-Engine plan builder & 60 MHz 10BASE-T ISS co-simulation
    me_plans = {p.demo_id: p for p in rsa.build_multi_engine_plans()}
    assert set(me_plans) == {
        "multi_engine_bridge",
        "multi_engine_loopback",
        "multi_engine_sec_pm_reload_eng3",
        "multi_engine_eth_10bt",
    }
    assert set(me_plans["multi_engine_bridge"].bank_programs) == {0, 1, 2}
    assert me_plans["multi_engine_bridge"].decision_record == "DR 0027"
    assert set(me_plans["multi_engine_loopback"].bank_programs) == {0, 1}
    assert me_plans["multi_engine_loopback"].loopback_pads is True
    assert set(me_plans["multi_engine_sec_pm_reload_eng3"].bank_programs) == {0}
    eth_plan = me_plans["multi_engine_eth_10bt"]
    assert eth_plan.decision_record == "DR 0029"
    assert eth_plan.clk_period_ps == 16_666
    assert eth_plan.sample_offset_ps == 12_666
    assert set(eth_plan.bank_programs) == {0, 1}
    assert eth_plan.firmware_images == {0: "eth_10bt_p", 1: "eth_10bt_n"}
    assert eth_plan.iss_expected is not None and len(eth_plan.iss_expected) == eth_plan.num_cycles
    # Skew the two measured pin arrivals on opposite sides of each transition.
    # Each mutant below still produces exactly the same 3,600 lockstep samples.
    events = [(0, "00000000", "00000000", "00000000")]
    previous = (0, 0, 0)
    for cycle, triple in enumerate(eth_plan.iss_expected, 1):
        if triple == previous:
            continue
        edge = cycle * eth_plan.clk_period_ps
        if triple[0] != previous[0] and triple[1] != previous[1]:
            events.append((edge + 1000, f"{triple[0]:08b}", f"{previous[1]:08b}", f"{triple[2]:08b}"))
        events.append((edge + 1400, *(f"{v:08b}" for v in triple)))
        previous = triple
    eth_grade = rsa.grade_multi_engine_waveform(eth_plan, events, eth_plan.iss_expected)
    assert eth_grade["violations"] == 0
    assert eth_grade["frame_octets"] == 64
    assert eth_grade["udp_payload_ascii"] == "HELLO JANE STREET!"

    # Delay the first differential reversal, on both pins or only the later pin.
    reversal = next(i for i in range(1, len(events))
                    if events[i][0] // eth_plan.clk_period_ps == events[i-1][0] // eth_plan.clk_period_ps)
    for indices in ([reversal - 1, reversal], [reversal]):
        mutated = events.copy()
        for i in indices:
            t, *values = mutated[i]
            mutated[i] = (t + 6500, *values)
        samples, x_errors, _ = rsa.reconstruct_cycle_samples_from_events(
            mutated, eth_plan.num_cycles, clk_period_ps=eth_plan.clk_period_ps,
            sample_offset_ps=eth_plan.sample_offset_ps,
        )
        assert x_errors == 0 and samples == eth_plan.iss_expected
        with TestCase().assertRaisesRegex(ValueError, "edge"):
            rsa.grade_multi_engine_waveform(eth_plan, mutated, samples)

    # 6. Public hygiene negative controls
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


def test_partial_refresh_outputs() -> None:
    """Exercise both CLI refresh paths, replaying simulation results at the Icarus boundary."""
    doc = _load_summary()
    track = doc["tracks"]["track1_post_pnr_sdf_protocols"]
    entries = {e["image"]: e for e in track["firmware_images"]}
    demos = {d["demo_id"]: d for d in track["multi_engine_sdf"]["demos"]}
    ethernet = "multi_engine_eth_10bt"
    single = "demo_roundtrip"
    reload_demo = "multi_engine_sec_pm_reload_eng3"

    def replay(binary, plan, programs, stimulus, work_dir, target):
        entry = demos[plan.demo_id] if isinstance(plan, rsa.MultiEngineSimPlan) else entries[plan.image_name]
        return entry["rtl_reference"] if target == "rtl" else entry["corners"][target]

    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        models = root / "ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog"
        models.mkdir(parents=True)
        output = root / "summary.json"
        audit = root / "doc" / "audit.md"
        shas = doc["signoff_provenance"]["artifacts_sha256"]
        for stem in ("stdcell", "udp"):
            path = models / f"sg13cmos5l_{stem}.v"
            path.write_text(f"// {stem} fixture\n")
            digest = rsa.sha256_file(path)
            shas[f"{stem}_verilog_v"] = digest
            for entry in [*entries.values(), *demos.values()]:
                entry[f"{stem}_verilog_sha256"] = digest
        netlist = root / f"{rsa.HDL_TOPLEVEL}.v"
        netlist.write_text("module top; endmodule\n")
        shas["netlist_v"] = rsa.sha256_file(netlist)
        for corner in rsa.CORNER_SPECS:
            sdf = root / f"{corner.name}.sdf"
            sdf.write_text("(DELAYFILE)\n")
            shas["sdf_raw"][corner.name] = shas["sdf_normalized"][corner.name] = rsa.sha256_file(sdf)

        def refresh(flag, target):
            argv = ["runner", "--output", str(output), "--doc-output", str(audit),
                    "--signoff-dir", str(root), "--pdk-root", str(root), flag, target]
            with (
                mock.patch.object(sys, "argv", argv),
                mock.patch.object(rsa, "_audit_sram_buffers_in_netlist", return_value={"sram_macro_count": 4}),
                mock.patch.object(rsa, "_compile_iverilog"),
                mock.patch.object(rsa, "_run_single_multi_engine_sim", side_effect=replay),
                mock.patch.object(rsa, "_run_single_protocol_sim", side_effect=replay),
                redirect_stderr(io.StringIO()),
            ):
                return rsa.main()

        for flag, target in (("--refresh-multi-engine", ethernet), ("--refresh-images", single)):
            stale_aggregates = deepcopy(doc)
            t1 = stale_aggregates["tracks"]["track1_post_pnr_sdf_protocols"]
            t1["total_rtl_reference_runs"] = 0
            t1["passed_sdf_corner_runs"] = 0
            t1["canonical_protocol_corner_passes"] = 0
            t1["canonical_protocols"][0]["max_clk_to_out_ns_by_corner"] = {}
            me = t1["multi_engine_sdf"]
            me["passed_sdf_corner_runs"] = 0
            me["total_rtl_reference_runs"] = 0
            for demo in me["demos"]:
                demo["max_clk_to_out_ns_by_corner"] = {}
            output.write_text(json.dumps(stale_aggregates))
            assert refresh(flag, target) == 0
            refreshed = json.loads(output.read_text())
            assert refreshed["tracks"]["track1_post_pnr_sdf_protocols"] == track
            assert f"all {track['shipped_protocol_count']} `50 MHz` shipped protocols" in audit.read_text()
            assert f"Canonical {track['canonical_protocol_suite_count']}-Suite Protocol Matrix" in audit.read_text()
            assert audit.read_text() == rsa.render_silicon_assurance_markdown(refreshed)
            audit.unlink()

        def rejected(changed, flag, target, error):
            before = json.dumps(changed)
            output.write_text(before)
            audit.parent.mkdir(exist_ok=True)
            audit.write_text("existing audit")
            with TestCase().assertRaisesRegex((ValueError, SystemExit), error):
                refresh(flag, target)
            assert output.read_text() == before
            assert audit.read_text() == "existing audit"
            audit.unlink()

        stale = deepcopy(doc)
        t1 = stale["tracks"]["track1_post_pnr_sdf_protocols"]
        t1["firmware_images"] = [e for e in t1["firmware_images"] if e["image"] != "i2s_rx"]
        t1["firmware_image_count"] -= 1
        rejected(stale, "--refresh-multi-engine", ethernet, "i2s_rx")

        stale = deepcopy(doc)
        del stale["tracks"]["track1_post_pnr_sdf_protocols"]["firmware_images"][0]["hex_sha256"]
        rejected(stale, "--refresh-images", single, "hex_sha256")

        for field, wrong in (("clock_period_ns", 20), ("sample_offset_ns", 16)):
            stale = deepcopy(doc)
            eth = next(d for d in stale["tracks"]["track1_post_pnr_sdf_protocols"]["multi_engine_sdf"]["demos"]
                       if d["demo_id"] == ethernet)
            eth[field] = wrong
            rejected(stale, "--refresh-multi-engine", reload_demo, field)

        for model in ("stdcell_verilog_v", "udp_verilog_v", "netlist_v"):
            stale = deepcopy(doc)
            stale["signoff_provenance"]["artifacts_sha256"][model] = "0" * 64
            rejected(stale, "--refresh-multi-engine", ethernet, model)


        def workload(changed, name, multi):
            t1 = changed["tracks"]["track1_post_pnr_sdf_protocols"]
            if multi:
                return next(d for d in t1["multi_engine_sdf"]["demos"] if d["demo_id"] == name)
            return next(e for e in t1["firmware_images"] if e["image"] == name)

        fast = EXPECTED_CORNERS[-1]
        # The Judge's incomplete host-supervisor and RTL-as-SDF substitution
        # must fail even though the inventory and sample digests still match.
        for name, multi, flag, target in (
            ("host_supervisor", False, "--refresh-multi-engine", reload_demo),
            (ethernet, True, "--refresh-images", single),
        ):
            for corner in (EXPECTED_CORNERS[0], fast):
                stale = deepcopy(doc)
                records = workload(stale, name, multi)["corners"]
                records[corner] = deepcopy(records[EXPECTED_CORNERS[1]])
                rejected(stale, flag, target, "sdf_corner")

            stale = deepcopy(doc)
            del workload(stale, name, multi)["corners"][fast]["sdf_corner"]
            rejected(stale, flag, target, "sdf_corner")

            stale = deepcopy(doc)
            workload(stale, name, multi)["corners"][fast]["sdf_triplet_flag"] = "-Ttyp"
            rejected(stale, flag, target, "sdf_triplet_flag")

            stale = deepcopy(doc)
            del workload(stale, name, multi)["rtl_reference"]
            rejected(stale, flag, target, "rtl_reference")

            stale = deepcopy(doc)
            retained = workload(stale, name, multi)
            retained["corners"][fast] = deepcopy(retained["rtl_reference"])
            rejected(stale, flag, target, "sdf_annotated")

            stale = deepcopy(doc)
            del workload(stale, name, multi)["corners"][fast]
            rejected(stale, flag, target, "corners")

            stale = deepcopy(doc)
            workload(stale, name, multi)["rtl_reference"]["pass"] = False
            rejected(stale, flag, target, "rtl.pass")

            stale = deepcopy(doc)
            grade_field = "multi_engine_check" if multi else "protocol_check"
            workload(stale, name, multi)["corners"][fast][grade_field]["violations"] = 1
            rejected(stale, flag, target, grade_field)

            for field, wrong in (
                ("pass", False),
                ("x_or_z_errors_run_phase", 1),
                ("rtl_lockstep_mismatches", 1),
                ("iss_lockstep_mismatches", 1),
                ("samples_digest_sha256", "0" * 64),
            ):
                stale = deepcopy(doc)
                workload(stale, name, multi)["corners"][fast][field] = wrong
                rejected(stale, flag, target, field)

        # A retained Ethernet record must describe the frame the live grader accepts.
        for tag in ("rtl", *EXPECTED_CORNERS):
            for field, wrong in (
                ("frame_octets", 0),
                ("udp_port", 0),
                ("udp_payload_ascii", ""),
                ("differential_pair_changes", 0),
                ("burst_end_cycle", 1),
            ):
                stale = deepcopy(doc)
                retained = workload(stale, ethernet, True)
                result = retained["rtl_reference"] if tag == "rtl" else retained["corners"][tag]
                result["multi_engine_check"][field] = wrong
                # RTL is the burst-shape reference, so a bad RTL value may surface at a corner.
                rejected(stale, "--refresh-images", single,
                         "differential_pair_changes|burst_end_cycle|decoded frame")

        # Match provenance per retained workload, not the summary-wide
        # hashes or the cycle sample digest (which cannot attest timing).
        bridge = "multi_engine_bridge"
        for field, wrong in (
            ("stdcell_verilog_sha256", "0" * 64),
            ("udp_verilog_sha256", "0" * 64),
            ("logger_resolution_ps", 1000),
        ):
            for remove in (False, True):
                stale = deepcopy(doc)
                retained = workload(stale, bridge, True)
                if remove:
                    del retained[field]
                else:
                    retained[field] = wrong
                rejected(stale, "--refresh-multi-engine", ethernet, field)

        stale = deepcopy(doc)
        retained = workload(stale, bridge, True)
        for corner, delay in zip(EXPECTED_CORNERS, (5, 3, 2)):
            retained["corners"][corner].update({
                "min_clk_to_out_ns": 1.0,
                "max_clk_to_out_ns": float(delay),
                "setup_margin_to_16ns_sample_ns": float(16 - delay),
            })
        rejected(stale, "--refresh-multi-engine", ethernet, "whole-ns")

        # Old DR 0027 results cannot be silently upgraded to new provenance.
        legacy = deepcopy(doc)
        for demo in legacy["tracks"]["track1_post_pnr_sdf_protocols"]["multi_engine_sdf"]["demos"]:
            for field in ("stdcell_verilog_sha256", "udp_verilog_sha256", "logger_resolution_ps"):
                del demo[field]
        rejected(legacy, "--refresh-images", single, "stdcell_verilog_sha256")
        output.write_text(json.dumps(legacy))
        assert refresh("--refresh-multi-engine", "all") == 0
        assert json.loads(output.read_text())["tracks"]["track1_post_pnr_sdf_protocols"] == track


def test_multi_engine_audit_rows_render_measured_bank_crcs() -> None:
    """A firmware refresh changes the loaded-bank CRCs; the audit rows must follow."""
    doc = _load_summary()
    demos = doc["tracks"]["track1_post_pnr_sdf_protocols"]["multi_engine_sdf"]["demos"]
    expected = []
    for demo in demos:
        for bank in demo["loaded_banks"].values():
            crc = 0xE000 + len(expected)
            bank["expected_pm_crc_hex"] = f"0x{crc:04x}"
            expected.append(f"`0x{crc:04X}`")
    rows = "\n".join(
        line for line in rsa.render_silicon_assurance_markdown(doc).splitlines()
        if line.startswith("| **`multi_engine_")
    )
    for crc in expected:
        assert crc in rows, f"audit rows do not render measured bank CRC {crc}"


def test_full_inventory_requires_multi_engine_images() -> None:
    """A single-engine netlist can measure every single-engine image and still miss the pair."""
    doc = _load_summary()
    doc["milestone"] = "S.1"
    track_key = "track1_post_pnr_sdf_protocols"
    doc["tracks"][track_key] = rsa._assemble_single_engine_summary(doc["tracks"][track_key]["firmware_images"])
    doc["headline_summary"].pop("track1b_multi_engine_sdf")
    missing = "unaccounted firmware/build images: eth_10bt_n, eth_10bt_p"

    with tempfile.TemporaryDirectory() as temp:
        output = Path(temp) / "summary.json"
        output.write_text("previous output")
        with TestCase().assertRaisesRegex(ValueError, missing):
            rsa.write_assurance_outputs(doc, output, None)
        assert output.read_text() == "previous output"

        # Also reject a previously published full-coverage claim at the test boundary.
        output.write_text(json.dumps(doc))
        with TestCase().assertRaisesRegex(AssertionError, missing):
            test_track1_all_protocols_and_firmware_images_3corner_sdf(output)

        # Explicit selection can publish the same measurements as a JSON-only trial.
        rsa.write_assurance_outputs(doc, output, None, image_trial=True)
        trial = json.loads(output.read_text())
        headline = trial["headline_summary"]
        runs = doc["tracks"][track_key]["total_sdf_corner_runs"]
        assert headline["track1_selected_image_corner_runs"] == f"{runs}/{runs} PASS"
        assert "track1_all_firmware_image_corner_runs" not in headline


def test_render_trial_summary() -> None:
    doc = _load_summary()
    track = doc["tracks"]["track1_post_pnr_sdf_protocols"]
    entries = {entry["image"]: entry for entry in track["firmware_images"]}
    for image, suites in (("spi_mode0", 1), ("demo_roundtrip", 0)):
        trial = rsa._assemble_single_engine_summary([entries[image]])
        trial["multi_engine_sdf"] = track["multi_engine_sdf"]
        doc["tracks"]["track1_post_pnr_sdf_protocols"] = trial
        with tempfile.TemporaryDirectory() as temp:
            summary = Path(temp) / "trial.json"
            audit = Path(temp) / "trial.md"
            summary.write_text(json.dumps(doc))
            argv = ["runner", "--render-doc-only", "--output", str(summary), "--doc-output", str(audit)]
            with (
                mock.patch.object(sys, "argv", argv),
                mock.patch.object(rsa, "firmware_inventory", return_value={image}),
                redirect_stderr(io.StringIO()),
            ):
                assert rsa.main() == 0
            rendered = audit.read_text()
        assert f"3/{len(track['firmware_inventory'])}" in rendered and "`20/20` PASS" in rendered
        assert f"--only-images {image}" in rendered
        assert f"{suites}/{track['canonical_protocol_suite_count']}" in rendered
        assert image in rendered
        assert "Full-Inventory" not in rendered
        assert "All Single-Engine Protocols" not in rendered
        assert f"all `{track['canonical_protocol_suite_count']}` canonical protocol suites" not in rendered
        assert f"all `{track['shipped_protocol_count']}` `50 MHz` shipped protocols" not in rendered


def test_render_archived_pre_ethernet_summary() -> None:
    """Render an archived DR 0027 summary without synthesizing Ethernet evidence."""
    doc = _load_summary()
    t1 = doc["tracks"]["track1_post_pnr_sdf_protocols"]
    # Replay the scope before the JTAG probe shipped.
    t1["firmware_images"] = [e for e in t1["firmware_images"] if e["image"] != "jtag_probe"]
    t1 = rsa._assemble_single_engine_summary(t1["firmware_images"]) | {"multi_engine_sdf": t1["multi_engine_sdf"]}
    t1["shipped_protocol_count"] = 15
    doc["tracks"]["track1_post_pnr_sdf_protocols"] = t1
    del t1["firmware_inventory"]
    me = t1["multi_engine_sdf"]
    me["demos"] = [d for d in me["demos"] if d["decision_record"] == "DR 0027"]
    me.update({"demo_count": 3, "total_sdf_corner_runs": 9,
               "passed_sdf_corner_runs": 9, "total_rtl_reference_runs": 3})
    for key in ("decision_records", "dr0027_demo_count", "dr0029_demo_count", "covered_firmware_images"):
        del me[key]
    for demo in me["demos"]:
        for key in ("decision_record", "clock_period_ns", "clock_freq_mhz", "sample_offset_ns",
                    "stdcell_verilog_sha256", "udp_verilog_sha256", "logger_resolution_ps"):
            del demo[key]
    with tempfile.TemporaryDirectory() as temp:
        summary = Path(temp) / "archive.json"
        audit = Path(temp) / "archive.md"
        t5 = doc["tracks"]["track5_multicorner_sta_setup_and_hold"]
        t5.update(target_clock_mhz=50.0, target_clock_period_ns=20.0)  # as for the layouts of that time
        del t5["io_delay_ns"]
        before = json.dumps(doc)
        summary.write_text(before)
        argv = ["runner", "--render-doc-only", "--output", str(summary), "--doc-output", str(audit)]
        with mock.patch.object(sys, "argv", argv), redirect_stderr(io.StringIO()):
            assert rsa.main() == 0
        assert summary.read_text() == before
        rendered = audit.read_text()
        assert "multi_engine_eth_10bt" not in rendered
        assert "60 MHz" not in rendered
        assert "all 15 shipped protocols (`16` canonical protocol suites" in rendered
        assert "Canonical 16-Suite Protocol Matrix" in rendered
        assert "**Not covered by Track 1:**" in rendered
        total = (t1["firmware_image_count"] + me["demo_count"]) * 4
        assert f"{total}/{total}" in rendered
        for demo in me["demos"]:
            assert f"| **`{demo['demo_id']}`** |" in rendered


def test_generated_runner_testbenches_elaborate() -> None:
    """Both generated Icarus TBs elaborate against a port-matched DUT stub (no PDK/SDF needed)."""
    if shutil.which("iverilog") is None:
        print("SKIP: testbench elaboration smoke test (iverilog not on PATH)")
        return
    stub = """`timescale 1ns/1ps
module tt_um_2amlogic_protocol_emulator (
  input wire clk, input wire ena, input wire rst_n,
  input wire [7:0] ui_in, input wire [7:0] uio_in,
  output wire [7:0] uio_oe, output wire [7:0] uio_out, output wire [7:0] uo_out
);
endmodule
"""
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        stub_v = work / "stub.v"
        stub_v.write_text(stub, encoding="utf-8")
        for writer in (rsa._write_protocol_runner_tb, rsa._write_multi_engine_runner_tb):
            for sdf_path in (None, work / "dummy.sdf"):
                tb = work / "tb.sv"
                writer(tb, sdf_path=sdf_path)
                if writer is rsa._write_multi_engine_runner_tb:
                    text = tb.read_text(encoding="utf-8")
                    # Clock held low for the PM_CRC read; the next inputs keep the SDC's 4.0 ns.
                    assert "wait (!hold_low)" in text and "#(2.0 * clk_half_ns - 4.0) hold_low = 1'b0;" in text
                proc = subprocess.run(
                    ["iverilog", "-g2012", "-t", "null", str(tb), str(stub_v)],
                    capture_output=True,
                    text=True,
                )
                assert proc.returncode == 0, f"{writer.__name__} (sdf={sdf_path}):\n{proc.stderr}"


def test_track6_foundry_drc_and_klt_record_negative_controls() -> None:
    """Missing foundry DRC report, planted `<item>` violation, unbound GDS SHA-256,
    and planted non-SRAM `klt` violation must each make Track 6 fail."""
    fake_gds_sha = "a" * 64
    fake_metrics = {
        "power__total": 0.0112252,
        "design_powergrid__drop__worst__net:VPWR__corner:nom_typ_1p20V_25C": 0.0069505,
        "design_powergrid__drop__average__net:VPWR__corner:nom_typ_1p20V_25C": 0.0026839,
        "design_powergrid__drop__worst__net:VGND__corner:nom_typ_1p20V_25C": 0.0053509,
        "design_powergrid__drop__average__net:VGND__corner:nom_typ_1p20V_25C": 0.0022775,
        "design__lvs_error__count": 0,
        "route__antenna_violation__count": 0,
        "route__drc_errors": 0,
        "design__power_grid_violation__count": 0,
        "design__lvs_device_difference__count": 0,
        "design__lvs_net_difference__count": 0,
        "design__lvs_property_fail__count": 0,
        "design__lvs_unmatched_device__count": 0,
        "design__lvs_unmatched_net__count": 0,
        "design__lvs_unmatched_pin__count": 0,
        "antenna__violating__nets": 0,
        "antenna__violating__pins": 0,
        "magic__illegal_overlap__count": 0,
    }
    fake_pdn_geom = {
        "metal_layer": "Metal4",
        "total_vertical_strap_columns": 203,
        "core_grid_2p10um_columns": 43,
        "sram_bridge_2p81um_columns": 160,
        "sram_bridge_2p81um_segments": 224,
    }

    clean_xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<report-database>\n"
        " <description>Main DRC Run Report</description>\n"
        " <original-file/>\n"
        " <generator>drc: script='/home/runner/pdk/ihp-sg13cmos5l/libs.tech/klayout/tech/drc/ihp-sg13cmos5l.drc'</generator>\n"
        f" <top-cell>{rsa.HDL_TOPLEVEL}</top-cell>\n"
        " <categories><category><name>NW.b</name></category><category><name>M1.a</name></category></categories>\n"
        f" <cells><cell><name>{rsa.HDL_TOPLEVEL}</name></cell></cells>\n"
        " <items>\n"
        " </items>\n"
        "</report-database>\n"
    )
    planted_xml = clean_xml.replace(
        " <items>\n </items>",
        " <items>\n"
        "  <item><category>'M1.a'</category><cell>tt_um_2amlogic_protocol_emulator</cell>"
        "<visited>false</visited><multiplicity>1</multiplicity>"
        "<values><value>polygon: (0,0;0,0.1;0.1,0.1;0.1,0)</value></values></item>\n"
        " </items>",
    )

    def _make_klt_drc(outside_vios: int = 0) -> dict:
        vios = [
            {
                "rule": "nwell.enclosing.pactiv.1",
                "cell": rsa.HDL_TOPLEVEL,
                "source_cell": "RM_IHPSG13_1P_BITKIT_CELL_2x1",
                "source_path": [rsa.MACRO_CELL, "RM_IHPSG13_1P_BITKIT_CELL_2x1"],
            },
            {
                "rule": "nwell.space.2",
                "cell": rsa.HDL_TOPLEVEL,
                "source_cell": "RM_IHPSG13_1P_COLUMN_64",
                "source_path": [rsa.MACRO_CELL, "RM_IHPSG13_1P_COLUMN_64"],
            },
        ]
        for k in range(outside_vios):
            vios.append(
                {
                    "rule": f"metal1.width.{k}",
                    "cell": rsa.HDL_TOPLEVEL,
                    "source_cell": rsa.HDL_TOPLEVEL,
                    "source_path": [rsa.HDL_TOPLEVEL],
                }
            )
        return {
            "schema_version": 3,
            "deck": "sg13cmos5l",
            "top": rsa.HDL_TOPLEVEL,
            "status": "violations",
            "violation_count": len(vios),
            "violations": vios,
            "provenance": {
                "klt_version": "0.10.0",
                "deck": {"name": "sg13cmos5l", "content_hash": "sha256:" + ("b" * 64)},
                "input": {"content_hash": f"sha256:{fake_gds_sha}", "role": "layout"},
            },
        }

    with tempfile.TemporaryDirectory(prefix="pe-test-t6-") as tmp_s:
        tdir = Path(tmp_s)
        clean_xml_p = tdir / "drc_clean.xml"
        clean_xml_p.write_text(clean_xml, encoding="utf-8")
        clean_sha = rsa.sha256_file(clean_xml_p)

        planted_xml_p = tdir / "drc_planted.xml"
        planted_xml_p.write_text(planted_xml, encoding="utf-8")
        planted_sha = rsa.sha256_file(planted_xml_p)

        klt_clean_p = tdir / "klt-drc-clean.json"
        klt_clean_p.write_text(json.dumps(_make_klt_drc(0)), encoding="utf-8")
        klt_rec_p = tdir / "20261228-204000-222e0d4.md"
        klt_rec_p.write_text("# stub record\n", encoding="utf-8")

        # (a) Clean bound report -> PASS
        t6_ok = rsa.build_track6_summary(
            metrics=fake_metrics,
            sram_n=4,
            pdn_geometry=fake_pdn_geom,
            gds_sha256=fake_gds_sha,
            ci_run_id="99999",
            signoff_git_commit="c" * 40,
            foundry_drc_xml_path=clean_xml_p,
            expected_foundry_drc_sha256=clean_sha,
            klt_drc_json_path=klt_clean_p,
            klt_drc_record_rel="verification/records/librelane-gds-signoff-check/records/20261228-204000-222e0d4.md",
            klt_drc_artifact_rel="verification/records/librelane-gds-signoff-check/artifacts/20261228-204000-222e0d4/klt-drc.json",
        )
        assert t6_ok["status"] == "PASS"
        assert t6_ok["foundry_drc_and_sram_exception"]["klayout_pdk_sg13cmos5l_drc_violations"] == 0
        assert "0 KLayout SG13CMOS5L DRC violations" in rsa.build_track6_headline(t6_ok)
        rsa.enforce_track6_pass(t6_ok)

        # (b) Missing foundry DRC report -> Track 6 MUST fail
        t6_missing = rsa.build_track6_summary(
            metrics=fake_metrics,
            sram_n=4,
            pdn_geometry=fake_pdn_geom,
            gds_sha256=fake_gds_sha,
            ci_run_id="99999",
            signoff_git_commit="c" * 40,
            foundry_drc_xml_path=tdir / "does_not_exist.xml",
            expected_foundry_drc_sha256=clean_sha,
            klt_drc_json_path=klt_clean_p,
            klt_drc_record_rel="verification/records/librelane-gds-signoff-check/records/20261228-204000-222e0d4.md",
            klt_drc_artifact_rel="verification/records/librelane-gds-signoff-check/artifacts/20261228-204000-222e0d4/klt-drc.json",
        )
        assert t6_missing["status"] == "FAIL"
        assert t6_missing["foundry_drc_and_sram_exception"]["klayout_pdk_sg13cmos5l_drc_violations"] is None
        assert "0 KLayout SG13CMOS5L DRC violations" not in rsa.build_track6_headline(t6_missing)
        try:
            rsa.enforce_track6_pass(t6_missing)
        except AssertionError:
            pass
        else:
            raise AssertionError("enforce_track6_pass must fail when foundry DRC report is missing")

        # (c) Planted `<item>` violation in foundry DRC XML -> Track 6 MUST fail
        t6_planted = rsa.build_track6_summary(
            metrics=fake_metrics,
            sram_n=4,
            pdn_geometry=fake_pdn_geom,
            gds_sha256=fake_gds_sha,
            ci_run_id="99999",
            signoff_git_commit="c" * 40,
            foundry_drc_xml_path=planted_xml_p,
            expected_foundry_drc_sha256=planted_sha,
            klt_drc_json_path=klt_clean_p,
            klt_drc_record_rel="verification/records/librelane-gds-signoff-check/records/20261228-204000-222e0d4.md",
            klt_drc_artifact_rel="verification/records/librelane-gds-signoff-check/artifacts/20261228-204000-222e0d4/klt-drc.json",
        )
        assert t6_planted["status"] == "FAIL"
        assert t6_planted["foundry_drc_and_sram_exception"]["klayout_pdk_sg13cmos5l_drc_violations"] == 1
        assert "1 KLayout SG13CMOS5L DRC violations" in rsa.build_track6_headline(t6_planted)
        try:
            rsa.enforce_track6_pass(t6_planted)
        except AssertionError:
            pass
        else:
            raise AssertionError("enforce_track6_pass must fail on planted foundry DRC <item>")

        # (d) Unbound / mismatched XML SHA-256 against audited GDS -> Track 6 MUST fail
        t6_bad_sha = rsa.build_track6_summary(
            metrics=fake_metrics,
            sram_n=4,
            pdn_geometry=fake_pdn_geom,
            gds_sha256=fake_gds_sha,
            ci_run_id="99999",
            signoff_git_commit="c" * 40,
            foundry_drc_xml_path=clean_xml_p,
            expected_foundry_drc_sha256="d" * 64,
            klt_drc_json_path=klt_clean_p,
            klt_drc_record_rel="verification/records/librelane-gds-signoff-check/records/20261228-204000-222e0d4.md",
            klt_drc_artifact_rel="verification/records/librelane-gds-signoff-check/artifacts/20261228-204000-222e0d4/klt-drc.json",
        )
        assert t6_bad_sha["status"] == "FAIL"
        try:
            rsa.enforce_track6_pass(t6_bad_sha)
        except AssertionError:
            pass
        else:
            raise AssertionError("enforce_track6_pass must fail when foundry DRC XML sha256 does not match GDS binding")

        # (e) Planted non-SRAM violation in klt-drc.json -> Track 6 MUST fail
        klt_bad_p = tdir / "klt-drc-outside.json"
        klt_bad_p.write_text(json.dumps(_make_klt_drc(outside_vios=1)), encoding="utf-8")
        t6_klt_bad = rsa.build_track6_summary(
            metrics=fake_metrics,
            sram_n=4,
            pdn_geometry=fake_pdn_geom,
            gds_sha256=fake_gds_sha,
            ci_run_id="99999",
            signoff_git_commit="c" * 40,
            foundry_drc_xml_path=clean_xml_p,
            expected_foundry_drc_sha256=clean_sha,
            klt_drc_json_path=klt_bad_p,
            klt_drc_record_rel="verification/records/librelane-gds-signoff-check/records/20261228-204000-222e0d4.md",
            klt_drc_artifact_rel="verification/records/librelane-gds-signoff-check/artifacts/20261228-204000-222e0d4/klt-drc.json",
        )
        assert t6_klt_bad["status"] == "FAIL"
        assert t6_klt_bad["foundry_drc_and_sram_exception"]["logic_and_routing_drc_violations_outside_sram"] == 1
        try:
            rsa.enforce_track6_pass(t6_klt_bad)
        except AssertionError:
            pass
        else:
            raise AssertionError("enforce_track6_pass must fail on non-SRAM klt DRC violation")

        # (f) No klt-drc.json to read (a store-held report that was not restored at its
        #     tree path, issue #1140) -> Track 6 MUST fail, never pass without the report
        t6_no_klt = rsa.build_track6_summary(
            metrics=fake_metrics,
            sram_n=4,
            pdn_geometry=fake_pdn_geom,
            gds_sha256=fake_gds_sha,
            ci_run_id="99999",
            signoff_git_commit="c" * 40,
            foundry_drc_xml_path=clean_xml_p,
            expected_foundry_drc_sha256=clean_sha,
            klt_drc_json_path=None,
            klt_drc_record_rel=None,
            klt_drc_artifact_rel=None,
        )
        assert t6_no_klt["status"] == "FAIL"
        try:
            rsa.enforce_track6_pass(t6_no_klt)
        except AssertionError as exc:
            assert "missing_klt_drc_report" in str(exc), exc
        else:
            raise AssertionError("enforce_track6_pass must fail when the klt DRC report is missing")


def test_whole_ns_timings_are_disclosed_as_pending_refresh() -> None:
    """An image still carrying integer-ns timings is named in the audit, and the
    blanket `1 ps` claim is qualified; a sub-ns value in any corner clears it."""
    doc = json.loads(SUMMARY_JSON.read_text(encoding="utf-8"))
    images = doc["tracks"]["track1_post_pnr_sdf_protocols"]["firmware_images"]
    keys = ("min_clk_to_out_ns", "max_clk_to_out_ns", "setup_margin_to_16ns_sample_ns")
    for entry in images:
        for corner in entry["corners"].values():
            corner.update(dict(zip(keys, (1.25, 2.25, 13.75))))
    clean = rsa.render_silicon_assurance_markdown(doc)
    assert rsa.whole_ns_timed_images(doc) == []
    assert "refresh pending" not in clean
    assert "All figures in this audit come from `1 ps`-logged" in clean

    for corner in images[0]["corners"].values():
        corner.update(dict(zip(keys, (1.0, 3.0, 13.0))))
    assert rsa.whole_ns_timed_images(doc) == [images[0]["image"]]
    stale = rsa.render_silicon_assurance_markdown(doc)
    assert f"**Exception, refresh pending:** `{images[0]['image']}`" in stale
    assert "All figures in this audit come from" not in stale


def test_sub_ns_event_loggers_keep_edges_under_1ns_distinct() -> None:
    """Verify all three testbench writers (protocol, boot, multi-engine) log 1 ps
    timestamps so two edges < 1 ns apart (+2.280 ns and +2.450 ns) stay distinct."""
    # Even when iverilog is absent (CI records job), verify the pure-Python waveform
    # builder preserves sub-ns transitions and all three writers emit $realtime / 1 ps
    # $timeformat(-12, ...) with zero integer-ns `$time` tokens.
    synth_events = [
        (0, "00000000", "00000000", "00000000"),
        (2280, "00000001", "00000000", "00000000"),
        (2450, "00000000", "00000000", "00000000"),
        (4725, "10100101", "00000000", "00000000"),
    ]
    sig_synth = rsa.signal_from_pin_events(synth_events, "uo_out", 0, t_start_ps=0)
    assert sig_synth.initial == 0
    assert [(round(t, 3), v) for t, v in sig_synth.transitions] == [
        (2.28, 1),
        (2.45, 0),
        (4.725, 1),
    ]

    iverilog_bin = shutil.which("iverilog")
    vvp_bin = shutil.which("vvp")

    stub_dut_sv = """`timescale 1ns/1ps
module tt_um_2amlogic_protocol_emulator (
  input  wire       clk,
  input  wire       ena,
  input  wire       rst_n,
  input  wire [7:0] ui_in,
  input  wire [7:0] uio_in,
  output reg  [7:0] uio_oe = 8'h00,
  output reg  [7:0] uio_out = 8'h00,
  output reg  [7:0] uo_out = 8'h00
);
  reg prev_mode = 1'b1;
  reg pulsed = 1'b0;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      prev_mode <= ui_in[7];
      pulsed <= 1'b0;
      uo_out <= 8'h00;
      uio_out <= 8'h00;
      uio_oe <= 8'h00;
    end else begin
      // Trigger two sub-ns transitions (+2.280 ns and +2.450 ns) right after run start
      if (!pulsed && ((prev_mode && !ui_in[7]) || (!ui_in[7] && ui_in[6:5] == 2'b00))) begin
        pulsed <= 1'b1;
        #2.280 uo_out <= 8'h01;
        #0.170 uo_out <= 8'h00; // +2.450 ns (170 ps pulse < 1 ns!)
        #2.275 uo_out <= 8'ha5; // +4.725 ns settled output
      end
      prev_mode <= ui_in[7];
    end
  end
endmodule
"""
    with tempfile.TemporaryDirectory(prefix="pe-test-1ps-tb-") as tmp_s:
        tdir = Path(tmp_s)
        dut_p = tdir / "stub_dut.sv"
        dut_p.write_text(stub_dut_sv, encoding="utf-8")
        hex_p = tdir / "prog.hex"
        hex_p.write_text("\n".join(["0000"] * 256) + "\n", encoding="utf-8")
        stim_p = tdir / "stim.txt"
        stim_p.write_text("0\n", encoding="utf-8")
        ustim_p = tdir / "uart.stim"
        ustim_p.write_text("1\n0 02\n", encoding="utf-8")
        fmem_p = tdir / "flash.mem"
        fmem_p.write_text("\n".join(["00"] * 512) + "\n", encoding="utf-8")
        img256_p = tdir / "img256.hex"
        img256_p.write_text("\n".join(["0000"] * 256) + "\n", encoding="utf-8")
        out_t2 = tdir / "t2_main.txt"
        ev_u_comp = tdir / "u_comp.ev"
        ev_u_crc = tdir / "u_crc.ev"
        ev_u_val = tdir / "u_val.ev"
        ev_spi = tdir / "spi.ev"

        tb_proto = tdir / "tb_proto.sv"
        rsa._write_protocol_runner_tb(tb_proto, sdf_path=None)
        tb_multi = tdir / "tb_multi.sv"
        rsa._write_multi_engine_runner_tb(tb_multi, sdf_path=None)
        tb_t2 = tdir / "tb_track2.sv"
        rsa._write_track2_runner_tb(
            tb_t2,
            sdf_path=None,
            out_log=out_t2,
            uart_bad_comp_stim=ustim_p,
            uart_bad_comp_ev=ev_u_comp,
            uart_bad_comp_cycles=2,
            uart_bad_crc_stim=ustim_p,
            uart_bad_crc_ev=ev_u_crc,
            uart_bad_crc_cycles=2,
            uart_valid_stim=ustim_p,
            uart_valid_ev=ev_u_val,
            uart_valid_cycles=2,
            flash_corrupt_mem=fmem_p,
            flash_valid_mem=fmem_p,
            spi_ev_valid=ev_spi,
            demo_hex=hex_p,
            demo_word_count=1,
            corrupt_hex=img256_p,
            signed_hex=img256_p,
            spi_boot_cycles=2,
            warm_corrupt_cycles=2,
            reset_offset_cycles=2,
            strap11_cycles=2,
            reset_offsets_ns=(0.0,),
        )
        for tb_file in (tb_proto, tb_multi, tb_t2):
            sv_src = tb_file.read_text(encoding="utf-8")
            assert '$timeformat(-12, 0, "", 0);' in sv_src, f"missing 1 ps $timeformat in {tb_file.name}"
            assert "$realtime" in sv_src, f"missing $realtime in {tb_file.name}"
            assert re.search(r"\$time\b", sv_src) is None, f"integer-ns $time remains in {tb_file.name}"

        if not (iverilog_bin and vvp_bin):
            return

        # 1. Single-image / protocol testbench writer
        vvp_proto = tdir / "proto.vvp"
        subprocess.run([iverilog_bin, "-g2012", "-o", str(vvp_proto), str(tb_proto), str(dut_p)], check=True)
        out_proto = tdir / "out_proto.txt"
        subprocess.run(
            [
                vvp_bin,
                str(vvp_proto),
                f"+HEX={hex_p}",
                "+NWORDS=1",
                "+NCYCLES=2",
                f"+STIM={stim_p}",
                f"+OUT={out_proto}",
            ],
            check=True,
        )
        evs_proto = [
            (int(p[1]), p[2], p[3], p[4])
            for line in out_proto.read_text(encoding="utf-8").splitlines()
            if (p := line.split()) and p[0] == "E"
        ]
        ts_proto = [t for t, *_ in evs_proto if t > 0]
        assert ts_proto[:3] == [2280, 2450, 4725], f"protocol TB failed 1ps logging: {evs_proto}"
        sig_proto = rsa.signal_from_pin_events(evs_proto, "uo_out", 0, t_start_ps=0)
        assert sig_proto.initial == 0
        assert [(round(t, 3), v) for t, v in sig_proto.transitions[:3]] == [
            (2.28, 1),
            (2.45, 0),
            (4.725, 1),
        ], f"sub-ns glitch collapsed in signal_from_pin_events: {sig_proto.transitions}"

        # 2. Multi-engine testbench writer
        vvp_multi = tdir / "multi.vvp"
        subprocess.run([iverilog_bin, "-g2012", "-o", str(vvp_multi), str(tb_multi), str(dut_p)], check=True)
        banks_p = tdir / "banks.txt"
        banks_p.write_text(f"1\n0 1 {hex_p}\n", encoding="utf-8")
        out_multi = tdir / "out_multi.txt"
        subprocess.run(
            [
                vvp_bin,
                str(vvp_multi),
                f"+BANKS={banks_p}",
                "+INIT_UI=00",
                "+LOOPBACK_PADS=0",
                "+NCYCLES=2",
                f"+STIM={stim_p}",
                f"+OUT={out_multi}",
            ],
            check=True,
        )
        evs_multi = [
            (int(p[1]), p[2], p[3], p[4])
            for line in out_multi.read_text(encoding="utf-8").splitlines()
            if (p := line.split()) and p[0] == "E"
        ]
        ts_multi = [t for t, *_ in evs_multi if t > 0]
        assert ts_multi[:3] == [2280, 2450, 4725], f"multi-engine TB failed 1ps logging: {evs_multi}"

        # 3. Track 2 boot testbench writer
        vvp_t2 = tdir / "track2.vvp"
        subprocess.run([iverilog_bin, "-g2012", "-o", str(vvp_t2), str(tb_t2), str(dut_p)], check=True)
        subprocess.run([vvp_bin, str(vvp_t2)], check=True)
        evs_t2 = [
            (int(p[0]), p[1], p[2], p[3])
            for line in ev_u_comp.read_text(encoding="utf-8").splitlines()
            if (p := line.split())
        ]
        ts_t2 = [t for t, *_ in evs_t2 if t > 0]
        assert ts_t2[:3] == [2280, 2450, 4725], f"Track 2 boot TB failed 1ps logging: {evs_t2}"


def test_jtag_pin_event_grading() -> None:
    plan = rsa.build_protocol_plan("jtag_probe")
    events = rsa.ideal_pin_events(plan.iss_expected)

    def grade(trace):
        samples, x_errors, _ = rsa.reconstruct_cycle_samples_from_events(trace, plan.num_cycles)
        assert x_errors == 0
        return rsa.grade_protocol_waveform(plan, trace, samples)

    assert grade(events)["tck_rising_edges"] == 77

    # Cross-check the catalog's full period range against every rise, including navigation.
    rises = [i for i in range(1, len(events))
             if events[i - 1][2][-4] == "0" and events[i][2][-4] == "1"]
    periods_ps = [events[b][0] - events[a][0] for a, b in zip(rises, rises[1:])]
    catalog = json.loads((REPO_ROOT / "firmware/protocol_catalog.json").read_text())
    limits = catalog["images"]["jtag_probe"]["cycles_per_unit"]
    assert [min(periods_ps), max(periods_ps)] == [cycles * rsa.CLK_PERIOD_PS for cycles in limits]

    # Release TMS to its pull-up just before the first navigation rise, then
    # re-enable its low driver at the rise. The cycle strobes miss the glitch.
    i = rises[5]
    t, uo, uio, oe = events[i - 1]
    rise = events[i][0]
    assert uio.endswith("0000") and oe.endswith("1011") and t < rise - 1000
    released = (rise - 1000, uo, uio, oe[:-1] + "0")
    for setup_events in ([released], [released, (rise, uo, uio, oe)]):
        late_tms = events[:i] + setup_events + events[i:]
        samples, _, _ = rsa.reconstruct_cycle_samples_from_events(late_tms, plan.num_cycles)
        assert samples == plan.iss_expected
        try:
            grade(late_tms)
        except AssertionError as exc:
            assert "tms-zero-setup" in str(exc), exc
        else:
            raise AssertionError("routed JTAG grader accepted zero TMS setup")

    # The first nine clocks reset and navigate. Just after the tenth falling
    # edge, insert a 3 ns TCK pulse inside the IDCODE scan, between ISS strobes.
    falls = [i for i in range(1, len(events))
             if events[i - 1][2][-4] == "1" and events[i][2][-4] == "0"]
    i = falls[9]
    t, uo, uio, oe = events[i]
    assert oe == "00001011" and events[i + 1][0] > t + 5000
    pulse = [(t + 2000, uo, f"{int(uio, 2) | 8:08b}", oe), (t + 5000, uo, uio, oe)]
    glitched = events[:i + 1] + pulse + events[i + 1:]
    samples, _, _ = rsa.reconstruct_cycle_samples_from_events(glitched, plan.num_cycles)
    assert samples == plan.iss_expected
    try:
        grade(glitched)
    except AssertionError as exc:
        assert "expected 77 TCK rises, got 78" in str(exc), exc
    else:
        raise AssertionError("routed JTAG grader missed an extra clock between strobes")

    # TMS and TDI are high together only for the final Shift-IR bit. Dropping
    # TDI for its setup, clock and hold preserves the decoded BYPASS alias.
    wrong_ir = [(t, uo, f"{int(uio, 2) & ~2:08b}" if uio.endswith("11") else uio, oe)
                for t, uo, uio, oe in events]
    try:
        grade(wrong_ir)
    except AssertionError as exc:
        assert "BYPASS Shift-IR TDI bits" in str(exc), exc
    else:
        raise AssertionError("routed JTAG grader accepted a low final BYPASS instruction bit")


def test_jtag_shift_ir_report_between_strobes() -> None:
    plan = rsa.build_protocol_plan("jtag_probe")
    events = rsa.ideal_pin_events(plan.iss_expected)
    rises = [
        i for i in range(1, len(events))
        if events[i - 1][2][-4] == "0" and events[i][2][-4] == "1"
    ]
    # The 49th TCK rise shifts out the third bit of the TAP's 0b10101 capture.
    i = rises[48]
    t, uo, uio, oe = events[i]
    assert uo == events[i - 1][1] == "00000100"
    assert events[i - 1][0] < t - 500 < t + 500 < events[i + 1][0]
    wrong_report = [
        (t - 500, "00000000", events[i - 1][2], oe),
        (t, "00000000", uio, oe),
        (t + 500, uo, uio, oe),
    ]
    trace = events[:i] + wrong_report + events[i + 1:]
    samples, x_errors, _ = rsa.reconstruct_cycle_samples_from_events(trace, plan.num_cycles)
    assert x_errors == 0 and samples == plan.iss_expected
    try:
        rsa.grade_protocol_waveform(plan, trace, samples)
    except AssertionError as exc:
        assert f"Shift-IR bit 3 at {t} ps: reported 0, TAP drove 1" in str(exc), exc
    else:
        raise AssertionError("routed JTAG grader missed a corrupted Shift-IR report between strobes")


def test_signoff_sdf_set_resolution() -> None:
    def write_flat_sdfs(directory: Path, corners: tuple[str, ...]) -> dict[str, Path]:
        directory.mkdir(parents=True, exist_ok=True)
        paths = {corner: directory / f"{corner}.sdf" for corner in corners}
        for path in paths.values():
            path.touch()
        return paths

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        netlist = root / f"{rsa.HDL_TOPLEVEL}.v"
        netlist.touch()
        archived = root / "archived"
        archived_sdfs = write_flat_sdfs(archived, EXPECTED_CORNERS)

        def resolve():
            return rsa._resolve_signoff_files(root, require_sta_inputs=False)

        assert resolve()["sdf_by_corner"] == archived_sdfs
        write_flat_sdfs(root / "backup", EXPECTED_CORNERS)
        try:
            resolve()
        except ValueError as exc:
            assert "Ambiguous signoff SDF sets" in str(exc), exc
        else:
            raise AssertionError("signoff resolver accepted two complete nested sets")

        root_sdfs = write_flat_sdfs(root, EXPECTED_CORNERS)
        (archived / netlist.name).touch()
        selected = resolve()
        assert selected["sdf_by_corner"] == root_sdfs
        assert selected["netlist"] == netlist

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / f"{rsa.HDL_TOPLEVEL}.v").touch()
        write_flat_sdfs(root, EXPECTED_CORNERS[:1])
        write_flat_sdfs(root / "other", EXPECTED_CORNERS[1:])
        assert rsa._resolve_signoff_files(root, require_sta_inputs=False)["sdf_by_corner"] == {}

        final_sdf = root / "run" / "final" / "sdf"
        paths = {corner: final_sdf / corner / f"{rsa.HDL_TOPLEVEL}.sdf" for corner in EXPECTED_CORNERS}
        for path in paths.values():
            path.parent.mkdir(parents=True)
            path.touch()
        assert rsa._resolve_signoff_files(root, require_sta_inputs=False)["sdf_by_corner"] == paths


def test_klt_drc_report_is_the_report_of_record_in_both_storage_modes() -> None:
    """`run_verified_assurance.py` hands the audit the live DRC report at its tree path only
    when its bytes are those of record (issue #1140): a tracked report is unchanged from git,
    and a store-held one matches its manifest entry, fetched first when it is absent. Track 6
    alone binds a report to its GDS by a field inside it, so one byte changed elsewhere is
    caught here, before the audit starts."""
    store = rva.artifact_store
    gds_sha = "ab" * 32
    report = json.dumps({"top": rsa.HDL_TOPLEVEL, "provenance": {
        "klt_version": "0.10.15", "input": {"content_hash": f"sha256:{gds_sha}"}}}).encode("utf-8")
    altered = report.replace(b"0.10.15", b"0.10.16")
    assert len(altered) == len(report) and altered != report
    rid = "20270102-000000-abc1234"
    tree_path = f"verification/records/{rva.EXPERIMENT}/artifacts/{rid}/klt-drc.json"
    rec_rel = f"verification/records/{rva.EXPERIMENT}/records/{rid}.md"
    sha = hashlib.sha256(report).hexdigest()
    entry = {"sha256": sha, "size": len(report), "kind": "evidence", "name": tree_path,
             "media_type": "application/json", "uri": f"artifact:evidence/owner__repo/{sha[:2]}/{sha}",
             "producer": {"tool": "klt", "version": "0", "loom.repo": "owner/repo", "commit": None}}

    def audit(*args: str) -> tuple[int, int]:
        """(exit code, number of times the audit itself was started)."""
        with mock.patch.object(rsa, "main", return_value=0) as started, \
                mock.patch.object(sys, "argv", ["run_verified_assurance.py", *args]), \
                redirect_stderr(io.StringIO()):
            return rva.main(), started.call_count

    for stored in (False, True):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(rsa, "REPO_ROOT", Path(tmp)), \
                mock.patch.object(store, "REPO_ROOT", Path(tmp)), \
                mock.patch.dict(os.environ, {"KLT_ARTIFACT_BROKER": ""}):
            root = Path(tmp)
            local = root / tree_path
            local.parent.mkdir(parents=True)
            (root / rec_rel).parent.mkdir(parents=True)
            (root / rec_rel).write_text("<!-- record-meta\n" + json.dumps(
                {"record_id": rid, "supersedes": None}) + "\n-->\n", encoding="utf-8")
            if stored:
                manifest = store.run_manifest_for(tree_path)
                manifest.parent.mkdir(parents=True)
                manifest.write_text(json.dumps({"schema_version": 1, "entries": [entry]}), encoding="utf-8")
            else:
                local.write_bytes(report)
            for cmd in (["init", "-q"], ["add", "-A"],
                        ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "x"]):
                subprocess.run(["git", *cmd], cwd=root, check=True)
            if stored:
                # Absent, and no broker to fetch it from: the audit does not start.
                assert rsa._resolve_committed_klt_drc_for_gds(gds_sha) == (None, None, None)
                assert audit() == (1, 0)
            local.write_bytes(report)
            assert audit("--dry-iss") == (0, 1), stored
            assert rsa._resolve_committed_klt_drc_for_gds(gds_sha) == (local, rec_rel, tree_path), stored
            assert audit("--klt-drc-json=other.json") == (2, 0)
            # One byte changed in the tool version: still bound to the GDS, so the audit would
            # resolve and read it, but it is not the report of record.
            local.write_bytes(altered)
            assert rsa._resolve_committed_klt_drc_for_gds(gds_sha)[0] == local
            assert audit() == (1, 0), stored
            if stored:
                # Absent with a broker: fetched, and read only if the fetched bytes verify.
                for data, want in ((report, (0, 1)), (altered, (1, 0))):
                    local.unlink(missing_ok=True)

                    def fetch(cmd, *args, **kwargs):
                        if "get" not in cmd:
                            return real_run(cmd, *args, **kwargs)
                        Path(cmd[cmd.index("-o") + 1]).write_bytes(data)
                        return subprocess.CompletedProcess(cmd, 0, "", "")

                    real_run = subprocess.run
                    with mock.patch.dict(os.environ, {"KLT_ARTIFACT_BROKER": "http://broker.invalid"}), \
                            mock.patch.object(store.subprocess, "run", fetch):
                        assert audit() == want


def test_full_rebuild_sdf_inputs() -> None:
    class StopBeforeSimulation(Exception):
        pass

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        signoff = root / "signoff"
        archived = signoff / "archived"
        archived.mkdir(parents=True)
        netlist = signoff / f"{rsa.HDL_TOPLEVEL}.v"
        netlist.touch()
        spef = signoff / f"{rsa.HDL_TOPLEVEL}.nom.spef"
        spef.touch()
        (signoff / "metrics.csv").write_text("Metric,Value\n", encoding="utf-8")

        pdk = root / "pdk"
        models = pdk / "ihp-sg13cmos5l" / "libs.ref" / "sg13cmos5l_stdcell" / "verilog"
        models.mkdir(parents=True)
        for name in ("stdcell", "udp"):
            (models / f"sg13cmos5l_{name}.v").touch()

        def sdf_text(source: str, corner: str) -> str:
            return f'(DELAYFILE (DESIGN "{source}:{corner}"))\n'

        def extract(corner, _openroad, _pdk, sta_netlist, sta_spef, _sdc, work_dir, _prefixes):
            assert sta_netlist == netlist and sta_spef == spef
            path = work_dir / f"{corner.name}.sdf"
            path.write_text(sdf_text("OpenSTA", corner.name), encoding="utf-8")
            return {"sdf_path": path, "setup_ws_ns": 0.0, "hold_ws_ns": 0.0}

        argv = [
            "run_silicon_assurance.py", "--only-images", "jtag_probe",
            "--signoff-dir", str(signoff), "--pdk-root", str(pdk),
            "--openroad-bin", str(root / "openroad"),
        ]

        def check_normalization(expected_source: str) -> None:
            with (
                mock.patch.object(sys, "argv", argv),
                mock.patch.object(
                    rsa, "_audit_sram_buffers_in_netlist",
                    return_value={"sram_macro_count": 0, "sram_prefixes": []},
                ),
                mock.patch.object(rsa, "_run_openroad_corner_sta_and_sdf", side_effect=extract),
                mock.patch.object(rsa, "normalize_sdf_text", wraps=rsa.normalize_sdf_text) as normalize,
                mock.patch.object(rsa, "_write_protocol_runner_tb", side_effect=StopBeforeSimulation),
                redirect_stderr(io.StringIO()),
            ):
                try:
                    rsa.main()
                except StopBeforeSimulation:
                    pass
                else:
                    raise AssertionError("full rebuild did not reach simulation setup")
            actual = [call.args[0] for call in normalize.call_args_list]
            expected = [sdf_text(expected_source, corner) for corner in EXPECTED_CORNERS]
            assert actual == expected, actual

        for corner in EXPECTED_CORNERS:
            (archived / f"{corner}.sdf").write_text(sdf_text("archived", corner), encoding="utf-8")
        check_normalization("OpenSTA")

        for corner in EXPECTED_CORNERS:
            directory = signoff / "final" / "sdf" / corner
            directory.mkdir(parents=True)
            (directory / f"{rsa.HDL_TOPLEVEL}.sdf").write_text(sdf_text("final", corner), encoding="utf-8")
        check_normalization("final")

        for corner in EXPECTED_CORNERS:
            (signoff / f"{corner}.sdf").write_text(sdf_text("root", corner), encoding="utf-8")
        check_normalization("root")


def test_dmx512_rx_grader_counts_every_strobe_edge() -> None:
    """Regrade the real ISS trace with a sub-cycle pulse in the rejected RDM packet."""
    plan = rsa.build_protocol_plan("dmx512_rx")
    events = [(0, "00000000", "00000000", "00000000")]
    for cycle, pins in enumerate(plan.iss_expected, start=1):
        uo, out, oe = (f"{pin:08b}" for pin in pins)
        if (uo, out, oe) != events[-1][1:]:
            events.append((cycle * rsa.CLK_PERIOD_PS + 1000, uo, out, oe))
    samples, x_errors, _ = rsa.reconstruct_cycle_samples_from_events(events, plan.num_cycles)
    assert samples == plan.iss_expected and x_errors == 0
    assert rsa.grade_protocol_waveform(plan, events, samples)["violations"] == 0

    pulse = 24_000 * rsa.CLK_PERIOD_PS + 2000
    _, data, out, oe = max(event for event in events if event[0] < pulse)
    assert out == "00000000" and oe == "11100000"
    ch1 = "00100000"
    ch1_edge = next(t for t, _, o, e in events if o == ch1 and e == oe)
    # Keep the first channel's real pulse; corrupt its setup or hold for 2 ns.
    for extra, reason in (
        # An OE glitch can drive a pulse before the first cycle sample.
        ([(2000, "00000000", ch1, oe), (6000, "00000000", out, "00000000")], "setup"),
        ([(pulse, data, ch1, oe), (pulse + 4000, data, out, oe)], "width"),
        ([(pulse, data, ch1, oe), (pulse + 40_000, data, out, oe)], "expected 6"),
        ([(ch1_edge - 4000, "11111111", out, oe), (ch1_edge - 2000, "00000000", out, oe)], "setup"),
        ([(ch1_edge + 2000, "11111111", ch1, oe), (ch1_edge + 4000, "00000000", ch1, oe)], "during"),
    ):
        mutated = sorted(events + extra)
        altered_samples, _, _ = rsa.reconstruct_cycle_samples_from_events(mutated, plan.num_cycles)
        if reason != "expected 6":  # only the full-width extra pulse crosses a sample
            assert altered_samples == samples
        try:
            rsa.grade_protocol_waveform(plan, mutated, altered_samples)
        except AssertionError as exc:
            assert reason in str(exc), exc
        else:
            raise AssertionError(f"DMX grader missed {reason} violation")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--summary",
        type=Path,
        default=SUMMARY_JSON,
        help="Path to silicon_assurance_summary.json to validate",
    )
    args = parser.parse_args()

    summary_tests = [
        test_schema_provenance_and_public_hygiene,
        test_track1_all_protocols_and_firmware_images_3corner_sdf,
        test_track2_boot_straps_and_async_reset_offsets_3corner_sdf,
        test_track3_spice_pad_audit_cross_consistency,
        test_track4_sram_buffering_and_drc_electrical_margins,
        test_track5_multicorner_sta_setup_hold_and_classification,
        test_track6_pdn_irdrop_lvs_and_foundry_drc,
    ]
    for fn in summary_tests:
        fn(args.summary)
    runner_tests = [
        test_runner_pure_helpers_and_negative_controls,
        test_partial_refresh_outputs,
        test_multi_engine_audit_rows_render_measured_bank_crcs,
        test_full_inventory_requires_multi_engine_images,
        test_render_trial_summary,
        test_render_archived_pre_ethernet_summary,
        test_generated_runner_testbenches_elaborate,
        test_track6_foundry_drc_and_klt_record_negative_controls,
        test_sub_ns_event_loggers_keep_edges_under_1ns_distinct,
        test_whole_ns_timings_are_disclosed_as_pending_refresh,
        test_jtag_pin_event_grading,
        test_jtag_shift_ir_report_between_strobes,
        test_signoff_sdf_set_resolution,
        test_klt_drc_report_is_the_report_of_record_in_both_storage_modes,
        test_full_rebuild_sdf_inputs,
        test_dmx512_rx_grader_counts_every_strobe_edge,
    ]
    for fn in runner_tests:
        fn()
    total = len(summary_tests) + len(runner_tests)
    print(f"PASS: {total}/{total} silicon assurance unit test suites passed ({args.summary.name})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
