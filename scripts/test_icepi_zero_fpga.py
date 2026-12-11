#!/usr/bin/env python3
"""Unit and integration test suite for the Icepi Zero ECP5 FPGA Twin (`fpga/icepi_zero/`).

Checks:
  1. `icepi_zero.lpf` physical pin uniqueness, IOBUF completeness, `PULLMODE=UP` on
     all `uio_io[0..7]` open-drain/bidirectional pads, 50.0 MHz `clk_50mhz` frequency
     constraint on ball `M1`, FT231X UART balls `K15`/`K16`, and 1-to-1 port parity
     with `icepi_zero_top.v`.
  2. `sram_256x16_ecp5.v` exact 17-port signature parity with the vendored IHP foundry
     SRAM macro (`rtl/vendor/RM_IHPSG13_1P_256x16_c2_bm_bist.v`) plus the passive
     `tt_2am_owl_emblem` no-op shim.
  3. Committed `fpga/icepi_zero/build_metrics.json` and `docs/data/icepi_zero_fpga.json`
     resource & timing gates on the DR 0027 4-engine top (`LFE5U-25F-6BG256C`,
     `latch_count == 0`, `dp16kd_ebr == 11` covering all 4 engine SRAMs + boot ROM +
     host-bridge staging & RLE trace EBRs, `fmax_mhz >= 50.0`).
  4. `HostBridgeCodec` binary framing (including DR 0027 `CMD_STAGE_BANK`), folded
     multi-bank CRC-16/XMODEM parity, XOR checksum tamper rejection, and 24-bit RLE
     waveform reconstruction.
  5. Full end-to-end `iverilog` `--sim-loopback` execution over real 8N1 serial
     `usb_rx`/`usb_tx` wires (`uart_tx`, `spi_mode0`, `i2c_fast`, `usb_ls`,
     concurrent 2-engine `Engine 0 + Engine 1` banked `ui_in[3:2]` bidirectional
     loopback + mailbox round-trip, and negative-control `PM_CRC` mismatch abort).
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
FPGA_DIR = REPO_ROOT / "fpga" / "icepi_zero"
DOCS_DATA_JSON = REPO_ROOT / "docs" / "data" / "icepi_zero_fpga.json"

sys.path.insert(0, str(FPGA_DIR))
import run_icepi_zero as runner  # noqa: E402

ALLOW_NO_IVERILOG = False

# Official Icepi Zero v1.3 / v1.4 PCB netlist ball assignments (`cheyao/icepi-zero`)
EXPECTED_OFFICIAL_BALLS = {
    "clk_50mhz": "M1",
    "usb_tx": "K15",
    "usb_rx": "K16",
    "btn_n[0]": "C4",
    "btn_n[1]": "C5",
    "led[0]": "E13",
    "led[1]": "D14",
    "led[2]": "E12",
    "led[3]": "C13",
    "led[4]": "D13",
    "ui_ext_in[0]": "G3",
    "ui_ext_in[1]": "K3",
    "ui_ext_in[2]": "T2",
    "ui_ext_in[3]": "R2",
    "ui_ext_in[4]": "R1",
    "ui_ext_in[5]": "E1",
    "ui_ext_in[6]": "F3",
    "ui_ext_in[7]": "G1",
    "uo_out_pad[0]": "H2",
    "uo_out_pad[1]": "J1",
    "uo_out_pad[2]": "L2",
    "uo_out_pad[3]": "G2",
    "uo_out_pad[4]": "J3",
    "uo_out_pad[5]": "E3",
    "uo_out_pad[6]": "P1",
    "uo_out_pad[7]": "N1",
    "uio_io[0]": "H3",
    "uio_io[1]": "R3",
    "uio_io[2]": "N4",
    "uio_io[3]": "E4",
    "uio_io[4]": "F1",
    "uio_io[5]": "F2",
    "uio_io[6]": "P2",
    "uio_io[7]": "M2",
    "probe_run_phase": "L1",
    "probe_rst_n": "J2",
    "probe_cap_active": "D4",
    "probe_clk_div2": "P3",
}


def expand_top_ports(top_v_text: str) -> set[str]:
    """Extract all top-level scalar and vector port bit names from `icepi_zero_top.v`."""
    m = re.search(r"module\s+icepi_zero_top\b.*?\((.*?)\)\s*;", top_v_text, re.S)
    if not m:
        raise AssertionError("could not parse module icepi_zero_top header")
    header = m.group(1)
    ports: set[str] = set()
    decl_re = re.compile(
        r"^\s*(?:input|output|inout)\s+(?:wire|reg)?\s*(?:\[(\d+):(\d+)\])?\s*([A-Za-z_][A-Za-z0-9_]*)",
        re.M,
    )
    for hit in decl_re.finditer(header):
        hi_s, lo_s, name = hit.groups()
        if hi_s is None:
            ports.add(name)
        else:
            hi, lo = int(hi_s), int(lo_s)
            for idx in range(min(hi, lo), max(hi, lo) + 1):
                ports.add(f"{name}[{idx}]")
    return ports


class IcepiZeroFpgaTests(unittest.TestCase):
    def test_lpf_pin_uniqueness_and_hardware_map(self) -> None:
        lpf_path = FPGA_DIR / "icepi_zero.lpf"
        self.assertTrue(lpf_path.exists(), f"missing {lpf_path}")
        text = lpf_path.read_text(encoding="utf-8")

        locate_re = re.compile(r'^\s*LOCATE\s+COMP\s+"([^"]+)"\s+SITE\s+"([^"]+)"\s*;', re.M)
        iobuf_re = re.compile(r'^\s*IOBUF\s+PORT\s+"([^"]+)"\s+([^;]+);', re.M)
        freq_re = re.compile(r'^\s*FREQUENCY\s+PORT\s+"([^"]+)"\s+([0-9.]+)\s+MHz\s*;', re.M | re.I)

        locates = locate_re.findall(text)
        self.assertEqual(len(locates), 38, f"expected 38 LOCATE COMP entries, got {len(locates)}")

        port_to_site: dict[str, str] = {}
        site_to_port: dict[str, str] = {}
        for port, site in locates:
            self.assertNotIn(port, port_to_site, f"duplicate LOCATE COMP for port {port}")
            self.assertNotIn(
                site, site_to_port, f"CABGA256 ball {site} assigned to both {site_to_port.get(site)} and {port}"
            )
            port_to_site[port] = site
            site_to_port[site] = port

        self.assertEqual(port_to_site, EXPECTED_OFFICIAL_BALLS)

        iobufs = dict(iobuf_re.findall(text))
        self.assertEqual(set(iobufs.keys()), set(port_to_site.keys()))
        for port, attrs in iobufs.items():
            self.assertIn("IO_TYPE=LVCMOS33", attrs, f"{port} missing LVCMOS33")
        for bit in range(8):
            uio_port = f"uio_io[{bit}]"
            self.assertIn("PULLMODE=UP", iobufs[uio_port], f"{uio_port} must enable PULLMODE=UP for open-drain")

        freqs = dict(freq_re.findall(text))
        self.assertIn("clk_50mhz", freqs)
        self.assertAlmostEqual(float(freqs["clk_50mhz"]), 50.0)

        top_ports = expand_top_ports((FPGA_DIR / "icepi_zero_top.v").read_text(encoding="utf-8"))
        self.assertEqual(top_ports, set(port_to_site.keys()))

    def test_sram_and_artwork_shims_match_foundry_signatures(self) -> None:
        shim_text = (FPGA_DIR / "sram_256x16_ecp5.v").read_text(encoding="utf-8")
        vendor_text = (
            REPO_ROOT / "rtl" / "vendor" / "RM_IHPSG13_1P_256x16_c2_bm_bist.v"
        ).read_text(encoding="utf-8")

        port_re = re.compile(r"\b(A_(?:BIST_)?(?:CLK|MEN|WEN|REN|ADDR|DIN|DLY|DOUT|BM|EN))\b")
        shim_ports = set(port_re.findall(shim_text))
        vendor_ports = set(port_re.findall(vendor_text))
        self.assertEqual(len(vendor_ports), 17)
        self.assertEqual(shim_ports, vendor_ports)
        self.assertRegex(shim_text, r"\bmodule\s+tt_2am_owl_emblem\s*\(\s*\)\s*;")

    def test_build_metrics_and_docs_data_meet_4engine_50mhz(self) -> None:
        metrics_path = FPGA_DIR / "build_metrics.json"
        self.assertTrue(metrics_path.exists(), f"missing {metrics_path}")
        self.assertTrue(DOCS_DATA_JSON.exists(), f"missing {DOCS_DATA_JSON}")

        metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
        docs_metrics = json.loads(DOCS_DATA_JSON.read_text(encoding="utf-8"))
        self.assertEqual(metrics, docs_metrics, "docs/data/icepi_zero_fpga.json drifted from build_metrics.json")

        self.assertEqual(metrics["device"], "LFE5U-25F-6BG256C")
        self.assertEqual(metrics["package"], "CABGA256")
        self.assertEqual(metrics["speed_grade"], 6)
        self.assertEqual(metrics["top_module"], "icepi_zero_top")
        self.assertEqual(metrics["dut_module"], "tt_um_2amlogic_protocol_emulator")

        clk = metrics["clock"]
        self.assertEqual(clk["port"], "clk_50mhz")
        self.assertEqual(clk["site"], "M1")
        self.assertAlmostEqual(float(clk["target_mhz"]), 50.0)
        self.assertGreaterEqual(
            float(clk["fmax_mhz"]),
            50.0,
            f"achieved 4-engine fmax {clk['fmax_mhz']} MHz < 50.0 MHz target",
        )
        self.assertTrue(clk["meets_50mhz"])

        summary = metrics["summary"]
        self.assertEqual(summary["latch_count"], 0)
        # 4 engine 256x16 SRAMs + 1 boot ROM + 1 staging BRAM + 5 RLE trace BRAMs = 11 DP16KDs
        self.assertEqual(summary["dp16kd_ebr"], 11)
        self.assertGreater(summary["lut4"], 3000)
        self.assertGreater(summary["trellis_ff"], 1000)
        self.assertEqual(summary["trellis_io"], 38)

        bit = metrics["bitstream"]
        self.assertEqual(bit["path"], "fpga/icepi_zero/build/icepi_zero.bit")
        self.assertGreater(bit["size_bytes"], 50_000)
        self.assertRegex(bit["sha256"], r"^[0-9a-f]{64}$")

    def test_host_bridge_codec_multibank_crc_and_rle(self) -> None:
        codec = runner.HostBridgeCodec
        self.assertEqual(
            codec.decode_ping(b"\x5a\x81ICP2\x02\x13"),
            ("ICP2", 2, 0x13),
        )
        pkt_b1 = codec.encode_stage_bank(1, [0x1234, 0xABCD], clear_others=True)
        self.assertEqual(pkt_b1[:5], bytes([0xA5, 0x11, 0x81, 0x00, 0x02]))
        self.assertEqual(
            codec.decode_stage_bank(bytes([0x5A, 0x91, 0x01, 0x00, 0x02, 0xBE, 0xEF])),
            (1, 2, 0xBEEF),
        )
        # Single-bank folded CRC equals plain PM_CRC; 2-bank folds second CRC big-endian
        w0 = [0x1401, 0xF000]
        w1 = [0x105A, 0xF000]
        c0 = runner.compute_pm_crc(w0)
        self.assertEqual(runner.compute_multibank_pm_crc({0: w0}), c0)
        self.assertNotEqual(runner.compute_multibank_pm_crc({0: w0, 1: w1}), c0)

        rle_pkt = bytearray([0x5A, 0xB0, 0x00, 0x03])
        for run_c, oe, out, uo in ((3, 0, 0, 1), (50, 0, 0, 0), (50, 0, 0, 1)):
            rle_pkt.extend([(run_c >> 8) & 0xFF, run_c & 0xFF, oe, out, uo])
        cksum = 0
        for b in rle_pkt[2:]:
            cksum ^= b
        rle_pkt.append(cksum)

        decoded = codec.decode_read_trace(bytes(rle_pkt))
        pins = runner.reconstruct_captured_pins(decoded, clk_period_ns=20.0)
        self.assertEqual(pins["uo0"].transition_cycles, [3, 53])

        tampered = bytearray(rle_pkt)
        tampered[-1] ^= 0x01
        with self.assertRaises(ValueError):
            codec.decode_read_trace(bytes(tampered))

    def test_iverilog_sim_loopback_single_and_multi_engine(self) -> None:
        has_iverilog = bool(
            shutil.which("iverilog") or Path("/opt/homebrew/bin/iverilog").exists()
        )
        if not has_iverilog and ALLOW_NO_IVERILOG:
            self.skipTest("iverilog not installed in this tool-light environment")

        loop_dir = REPO_ROOT / "verification" / "cocotb" / "multi_engine_loopback"
        jobs = [
            runner.SimJob(
                label="uart_tx_1mbaud",
                hex_path=REPO_ROOT / "firmware" / "build" / "uart_tx.hex",
                protocol="uart_tx",
                capture_cycles=runner.DEFAULT_CAPTURE_CYCLES["uart_tx"],
            ),
            runner.SimJob(
                label="spi_mode0_full",
                hex_path=REPO_ROOT / "firmware" / "build" / "spi_mode0.hex",
                protocol="spi_mode0",
                capture_cycles=runner.DEFAULT_CAPTURE_CYCLES["spi_mode0"],
            ),
            runner.SimJob(
                label="i2c_fast_400khz",
                hex_path=REPO_ROOT / "firmware" / "build" / "i2c_fast.hex",
                protocol="i2c_fast",
                capture_cycles=runner.DEFAULT_CAPTURE_CYCLES["i2c_fast"],
            ),
            runner.SimJob(
                label="usb_ls_setup_data0",
                hex_path=REPO_ROOT / "firmware" / "build" / "usb_ls_tx.hex",
                protocol="usb_ls",
                capture_cycles=runner.DEFAULT_CAPTURE_CYCLES["usb_ls"],
            ),
            runner.SimJob(
                label="multi_engine_eng0_eng1_loopback",
                bank_programs={
                    0: loop_dir / "eng0_bidir_controller.hex",
                    1: loop_dir / "eng1_bidir_target.hex",
                },
                protocol="multi_engine_loopback",
                capture_cycles=runner.DEFAULT_CAPTURE_CYCLES["multi_engine_loopback"],
            ),
            runner.SimJob(
                label="negative_crc_abort",
                hex_path=REPO_ROOT / "firmware" / "build" / "demo_roundtrip.hex",
                protocol=None,
                capture_cycles=64,
                corrupt_expected_crc=True,
            ),
        ]
        summary = runner.run_iverilog_loopback(jobs)
        self.assertTrue(summary["all_passed"])
        self.assertEqual(summary["bridge_magic"], "ICP2")
        self.assertEqual(summary["bridge_version"], 2)
        self.assertEqual(len(summary["results"]), 6)
        for item in summary["results"]:
            if item.get("negative_control"):
                self.assertTrue(item["aborted_before_run"])
            else:
                self.assertTrue(item["grade"]["pass"])


def main(argv: list[str] | None = None) -> int:
    global ALLOW_NO_IVERILOG
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--allow-no-iverilog",
        action="store_true",
        help="skip only the iverilog subprocess leg when iverilog is absent (CI lint runner)",
    )
    args, _remaining = ap.parse_known_args(argv)
    ALLOW_NO_IVERILOG = args.allow_no_iverilog
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(IcepiZeroFpgaTests)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if res.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
