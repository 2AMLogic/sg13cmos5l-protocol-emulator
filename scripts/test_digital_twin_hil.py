#!/usr/bin/env python3
# Copyright (c) 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""Unit and End-to-End Integration Tests for S.2 Digital Twin HIL Co-Simulation.

Executes `scripts/run_digital_twin_hil.py` against real `iverilog`/`vvp`
simulation of the DR 0027 4-engine `8x4` die and verifies that every mission
phase (`spi_flash_boot`, `warm_start`, `corrupted_flash_reject`,
`uart_boot_nak_and_ack`, `serial_load_spi_full_duplex`,
`serial_load_i2c_open_drain`, `usb_ls` reference model hook, and Phase 6
`multi_engine_hotswap`) passes with zero errors, zero bus contention, zero
pin-ownership overlap, zero cross-engine jitter, and deterministic cycle counts.
"""

from __future__ import annotations

import binascii
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
sys.path.insert(0, str(REPO_ROOT / "verification"))

import loadseq  # noqa: E402
import mkflash  # noqa: E402
import run_digital_twin_hil as hil  # noqa: E402
import uart_boot_host  # noqa: E402

ALLOW_NO_SIMULATOR = False
HOME_PATH_RE = re.compile(r"/(?:Users|home)/[A-Za-z0-9._-]+")


def has_iverilog_and_vvp() -> bool:
    iverilog = shutil.which("iverilog") or "/opt/homebrew/bin/iverilog"
    vvp = shutil.which("vvp") or "/opt/homebrew/bin/vvp"
    return Path(iverilog).is_file() and Path(vvp).is_file()


class DigitalTwinHilUnitTests(unittest.TestCase):
    """Fast stdlib unit checks on flash-bank signing, static cycle budgets, and RTL twin wiring."""

    def test_flash_bank_builder_and_mkflash_contract(self) -> None:
        all_bytes, meta = hil.build_flash_banks(REPO_ROOT)
        self.assertEqual(len(all_bytes), 2048)
        banks = meta["banks_bytes"]
        self.assertEqual(len(banks), 4)
        # Bank 0 (ws2812.hex) and Bank 1 (spi_mode0.hex) must pass mkflash.check
        self.assertEqual(mkflash.check(banks[0]), [])
        self.assertEqual(mkflash.check(banks[1]), [])
        self.assertNotEqual((banks[0][-2] << 8) | banks[0][-1], 0)
        self.assertNotEqual((banks[1][-2] << 8) | banks[1][-1], 0)
        # Bank 2 (1-bit-corrupted negative control) and Bank 3 (blank 0xFF) must fail mkflash.check
        self.assertTrue(mkflash.check(banks[2]))
        self.assertTrue(mkflash.check(banks[3]))
        # Verify Bank 2 differs from Bank 0 by exactly 1 bit
        diffs = [i for i, (a, b) in enumerate(zip(banks[0], banks[2])) if a != b]
        self.assertEqual(diffs, [10])
        self.assertEqual(banks[0][10] ^ banks[2][10], 0x01)

    def test_ws2812_static_info_and_uart_framing_agreement(self) -> None:
        ws = hil.Ws2812StaticInfo(REPO_ROOT)
        self.assertEqual(len(ws.pixels), 8)
        self.assertEqual(ws.bit_cycles, 63)
        self.assertEqual(ws.t0h_cycles, 20)
        self.assertEqual(ws.t1h_cycles, 40)
        self.assertEqual(ws.first_din_rise_user_cycles, 15_493)

        uart_words = hil.parse_hex_image(REPO_ROOT / "firmware" / "build" / "uart_tx.hex")
        frame_a = uart_boot_host.frame(uart_words)
        frame_b = loadseq.uart_frame(uart_words)
        self.assertEqual(frame_a, frame_b)
        self.assertEqual(frame_a[0], 0xA5)
        self.assertEqual(frame_a[1], len(uart_words) - 1)
        self.assertEqual(frame_a[1] ^ frame_a[2], 0xFF)
        body = frame_a[3:-2]
        crc = binascii.crc_hqx(body, 0)
        self.assertEqual(crc, (frame_a[-2] << 8) | frame_a[-1])

    def test_verilog_twin_structure_and_tri_state_interconnect(self) -> None:
        twin_path = REPO_ROOT / "verification" / "hil_twin" / "tt_demo_board_twin.v"
        self.assertTrue(twin_path.is_file())
        text = twin_path.read_text(encoding="utf-8")
        for required_token in (
            "module tt_board_bus_interconnect",
            "module qspi_pmod_flash",
            "module ext_spi_peripheral",
            "module ext_i2c_target_0x50",
            "module tt_demo_board_twin",
            "tt_um_2amlogic_protocol_emulator u_dut",
            "bufif1 (strong0, strong1)",
            "bufif1 (weak0, weak1)",
            "wb_mask_overlap",
            "stat_mbox_xfer_cnt",
            "`ifdef GL_TEST",
        ):
            self.assertIn(required_token, text)


class DigitalTwinHilSimulationTests(unittest.TestCase):
    """Full end-to-end real `iverilog`/`vvp` simulation tests across all 4-engine HIL phases."""

    def setUp(self) -> None:
        if not has_iverilog_and_vvp():
            if ALLOW_NO_SIMULATOR:
                self.skipTest("iverilog/vvp not installed in tool-light environment")
            self.fail("iverilog and vvp are required for Digital Twin HIL simulation tests")

    def test_end_to_end_hil_mission_and_deterministic_cycles(self) -> None:
        script = REPO_ROOT / "scripts" / "run_digital_twin_hil.py"
        committed_report = REPO_ROOT / "docs" / "data" / "digital_twin_hil.json"
        legacy_report = REPO_ROOT / "docs" / "data" / "digital_twin_hil_summary.json"
        self.assertTrue(
            committed_report.is_file(),
            "docs/data/digital_twin_hil.json must exist",
        )
        self.assertTrue(
            legacy_report.is_file(),
            "docs/data/digital_twin_hil_summary.json must exist",
        )

        with tempfile.TemporaryDirectory(prefix="test_s2_hil_") as tmp_str:
            out_json = Path(tmp_str) / "summary.json"
            proc = subprocess.run(
                [sys.executable, str(script), "--output", str(out_json)],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"run_digital_twin_hil.py failed (rc={proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            raw_text = out_json.read_text(encoding="utf-8")
            self.assertIsNone(
                HOME_PATH_RE.search(raw_text),
                "Summary JSON must not leak absolute home-directory paths",
            )
            summary = json.loads(raw_text)

            self.assertEqual(summary["overall_status"], "pass")
            self.assertEqual(summary["simulation_target"], "rtl")
            self.assertTrue(summary["continuous_sram_instance"])
            self.assertEqual(summary["sram_banks_instantiated"], 4)
            self.assertEqual(summary["hot_swap_reset_cycles_executed"], 10)
            self.assertEqual(summary["total_simulation_clock_cycles"], 682_965)
            self.assertIn("rtl/protocol_engine_shim.v", summary["compiled_sources"])
            self.assertIn(
                "verification/reference_models/usb_ls.py",
                summary["reference_models_exercised"],
            )

            phases = summary["phases"]
            for required_phase in (
                "spi_flash_boot",
                "warm_start",
                "corrupted_flash_reject",
                "uart_boot_nak_and_ack",
                "serial_load_spi_full_duplex",
                "serial_load_i2c_open_drain",
                "multi_engine_hotswap",
            ):
                self.assertIn(required_phase, phases)
                self.assertEqual(phases[required_phase]["status"], "pass")

            # Phase 1: SPI-Flash Cold Boot (58,793 cycles)
            p1 = phases["spi_flash_boot"]
            self.assertEqual(p1["boot_rom_cycles"], 58_793)
            self.assertEqual(p1["pad_contention_count"], 0)
            self.assertEqual(p1["spi_flash_model"]["opcode_hex"], "0x03")
            self.assertEqual(p1["spi_flash_model"]["bytes_read"], 512)
            self.assertEqual(p1["spi_flash_model"]["violations"], [])
            self.assertEqual(p1["ws2812_model"]["latched_frames"], 2)
            self.assertEqual(p1["ws2812_model"]["pixels_per_frame"], 8)

            # Phase 2: Warm-Start Instant Resume (2,325 cycles on SAME SRAM)
            p2 = phases["warm_start"]
            self.assertEqual(p2["boot_rom_cycles"], 2_325)
            self.assertFalse(p2["sram_reloaded"])
            self.assertEqual(p2["uio_oe_seen_hex"], "0x00")
            self.assertEqual(p2["pad_contention_count"], 0)
            self.assertEqual(p2["ws2812_model"]["latched_frames"], 2)

            # Phase 3: Corrupted-Flash Negative Control (58,778 cycles -> HALT)
            p3 = phases["corrupted_flash_reject"]
            self.assertTrue(p3["is_negative_control"])
            self.assertEqual(p3["boot_rom_halt_cycles"], 58_778)
            self.assertEqual(p3["final_uio_oe_hex"], "0x00")
            self.assertEqual(p3["final_uo_out_hex"], "0x00")
            self.assertFalse(p3["user_code_executed"])
            self.assertEqual(p3["pad_contention_count"], 0)

            # Phase 4: UART Bootloader Hot-Swap (NAK 0x15 + 0x0000 -> ACK 0x06 + CRC -> 8N1)
            p4 = phases["uart_boot_nak_and_ack"]
            self.assertEqual(p4["boot_bit_period_cycles"], 434)
            self.assertEqual(p4["bad_header_negative_control"]["reply_hex"], "150000")
            self.assertEqual(p4["bad_header_negative_control"]["nak_byte_hex"], "0x15")
            self.assertEqual(p4["bad_header_negative_control"]["reported_pm_crc_hex"], "0x0000")
            self.assertEqual(p4["valid_stream"]["ack_byte_hex"], "0x06")
            self.assertEqual(p4["uart_model"]["program_bit_period_cycles"], 50)
            self.assertEqual(p4["uart_model"]["decoded_frames_hex"], ["0x5a", "0xa5"])
            self.assertEqual(p4["uart_model"]["max_drift_pct"], 0.0)

            # Phase 5a: Direct Serial Load SPI Mode-0 Full-Duplex + PM_CRC Check
            p5a = phases["serial_load_spi_full_duplex"]
            self.assertTrue(p5a["corrupted_load_negative_control"]["aborted_before_mode_drop"])
            self.assertEqual(p5a["echoed_miso_on_uo_out_hex"], "0x5a")
            self.assertEqual(p5a["uio_oe_seen_hex"], "0x0b")
            self.assertEqual(p5a["pad_contention_count"], 0)
            self.assertEqual(len(p5a["spi_model_bursts"]), 2)
            self.assertEqual(p5a["spi_model_bursts"][0]["sclk_cycles_per_bit"], 4)
            self.assertEqual(p5a["spi_model_bursts"][1]["sclk_cycles_per_bit"], 10)

            # Phase 5b: Direct Serial Load Open-Drain I2C 0x50 Write + Sr Readback + Stretch
            p5b = phases["serial_load_i2c_open_drain"]
            self.assertEqual(p5b["target_address_hex"], "0x50")
            w_tx = p5b["write_transaction"]
            self.assertEqual(w_tx["decoded_data_hex"], ["0x5a"])
            self.assertEqual(w_tx["acks"], [True, True])
            self.assertEqual(w_tx["t_low_min_ns"], 1400.0)
            self.assertEqual(w_tx["t_high_min_ns"], 1100.0)
            self.assertEqual(w_tx["t_scl_min_ns"], 2500.0)
            self.assertEqual(w_tx["uio_drove_high_hex"], "0x00")
            self.assertEqual(w_tx["pad_contention_count"], 0)

            sr_tx = p5b["repeated_start_readback_and_clock_stretch"]
            self.assertEqual(sr_tx["decoded_stream_hex"], ["0x5a", "0xa1", "0xb4"])
            self.assertEqual(sr_tx["acks"], [True, True, True, False])
            self.assertEqual(sr_tx["readback_echo_on_uo_out_hex"], "0xb4")
            self.assertGreaterEqual(sr_tx["stretched_clocks_detected"], 1)
            self.assertEqual(sr_tx["uio_drove_high_hex"], "0x00")
            self.assertEqual(sr_tx["pad_contention_count"], 0)

            # Hook A: Low-Speed USB 1.1 SETUP + DATA0 Reference Model
            usb = summary["optional_hooks"]["usb_ls"]
            self.assertEqual(usb["status"], "pass")
            self.assertEqual(usb["packets_decoded"], 2)
            self.assertEqual(usb["setup_token"]["pid_hex"], "0x2d")
            self.assertEqual(usb["setup_token"]["crc5_hex"], "0x0e")
            self.assertEqual(usb["data0_packet"]["pid_hex"], "0xc3")
            self.assertEqual(usb["data0_packet"]["crc16_hex"], "0xfbf4")
            self.assertEqual(usb["pad_contention_count"], 0)

            # Phase 6: DR 0027 4-Engine Hot-Swap Concurrency
            p6 = phases["multi_engine_hotswap"]
            self.assertEqual(p6["status"], "pass")
            self.assertEqual(p6["active_engines_mask_hex"], "0x0f")
            self.assertEqual(p6["pad_contention_count"], 0)
            self.assertEqual(p6["pin_ownership_partition"]["pin_mask_overlap_cycles"], 0)
            self.assertTrue(p6["banked_serial_load"]["bank3_uo_out_bit6_asserted"])
            self.assertEqual(p6["single_cycle_mailbox_transfers"], 12)
            self.assertEqual(p6["uart_rx_eng0"]["ack_toggles_on_uo_out0"], 6)
            self.assertEqual(
                p6["spi_mode0_eng1"]["spi_decoded_bytes_hex"],
                ["0xa5", "0x3c", "0x81", "0x5a", "0xf0", "0x0f"],
            )
            self.assertEqual(
                p6["spi_mode0_eng1"]["miso_decoded_bytes_hex"],
                ["0xc3", "0x5a", "0xc3", "0x5a", "0xc3", "0x5a"],
            )
            self.assertEqual(p6["spi_mode0_eng1"]["sclk_jitter_ns"], 0.0)
            self.assertEqual(p6["ws2812b_eng2"]["latched_frames"], 2)
            self.assertEqual(
                p6["ws2812b_eng2"]["decoded_grb_pixels"],
                [[0xA5, 0x3C, 0x81], [0x5A, 0xF0, 0x0F]],
            )
            self.assertEqual(p6["ws2812b_eng2"]["ws2812_jitter_ns"], 0.0)
            self.assertGreater(p6["concurrent_overlap_cycles"]["uart_and_spi"], 0)
            self.assertGreater(p6["concurrent_overlap_cycles"]["spi_and_ws2812"], 0)
            self.assertGreater(p6["concurrent_overlap_cycles"]["all_three_protocols"], 0)

            # Committed report freshness & determinism check
            self.assertEqual(
                committed_report.read_text(encoding="utf-8"),
                raw_text,
                "docs/data/digital_twin_hil.json drifted from fresh HIL output",
            )
            self.assertEqual(
                legacy_report.read_text(encoding="utf-8"),
                raw_text,
                "docs/data/digital_twin_hil_summary.json drifted from fresh HIL output",
            )

    def test_phase6_multi_engine_and_vcd_trace_export(self) -> None:
        script = REPO_ROOT / "scripts" / "run_digital_twin_hil.py"
        eng2_hex = (
            REPO_ROOT
            / "verification"
            / "cocotb"
            / "multi_engine_bridge"
            / "eng2_ws2812_tx.hex"
        )
        with tempfile.TemporaryDirectory(prefix="test_s2_hil_me_") as tmp_str:
            tmp = Path(tmp_str)
            out_json = tmp / "summary_me.json"
            out_vcd = tmp / "board.vcd"
            out_trace = tmp / "trace.json"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(script),
                    "--output",
                    str(out_json),
                    "--include-multi-engine",
                    "--multi-engine-hex",
                    str(eng2_hex),
                    "--vcd",
                    str(out_vcd),
                    "--trace-json",
                    str(out_trace),
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc.returncode,
                0,
                f"Phase 6 VCD/trace export run failed:\n{proc.stdout}\n{proc.stderr}",
            )
            summary = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(summary["overall_status"], "pass")
            self.assertEqual(summary["hot_swap_reset_cycles_executed"], 10)
            p6 = summary["phases"]["multi_engine_hotswap"]
            self.assertEqual(p6["status"], "pass")
            self.assertEqual(p6["pad_contention_count"], 0)
            self.assertEqual(p6["pin_ownership_partition"]["pin_mask_overlap_cycles"], 0)

            self.assertTrue(out_vcd.is_file())
            self.assertGreater(out_vcd.stat().st_size, 1024)
            with out_vcd.open("rb") as vcd_fh:
                vcd_header = vcd_fh.read(131072).decode("utf-8", errors="ignore")
            self.assertIn("tt_demo_board_twin", vcd_header)
            self.assertIn("u_eng1_core", vcd_header)
            self.assertIn("u_eng2_core", vcd_header)
            self.assertIn("u_eng3_core", vcd_header)

            trace_doc = json.loads(out_trace.read_text(encoding="utf-8"))
            self.assertIn("spi_flash_boot", trace_doc)
            self.assertIn("serial_load_i2c_sr_stretch", trace_doc)
            self.assertIn("usb_ls_serial_load", trace_doc)
            self.assertIn("multi_engine_hotswap", trace_doc)


def main(argv: list[str] | None = None) -> int:
    global ALLOW_NO_SIMULATOR
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if "--allow-no-simulator" in raw_args:
        ALLOW_NO_SIMULATOR = True
        raw_args.remove("--allow-no-simulator")
    prog = unittest.main(argv=[sys.argv[0], *raw_args], exit=False)
    return 0 if prog.result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
