#!/usr/bin/env python3
"""Unit and integration test suite for the Icepi Zero ECP5 FPGA Twin (`fpga/icepi_zero/`).

Checks:
  1. `icepi_zero.lpf` physical pin uniqueness, IOBUF completeness, `PULLMODE=UP` on
     all `uio_io[0..7]` open-drain/bidirectional pads, 50.0 MHz `clk_50mhz` frequency
     constraint on ball `M1`, FT231X UART balls `K15`/`K16`, and 1-to-1 port parity
     with `icepi_zero_top.v`.
  2. `sram_1024x16_ecp5.v` exact 17-port signature parity with the vendored IHP foundry
     SRAM macro (`rtl/vendor/RM_IHPSG13_1P_1024x16_c2_bm_bist.v`) plus the passive
     `tt_2am_owl_emblem` no-op shim.
  3. Committed `fpga/icepi_zero/build_metrics.json` and `docs/data/icepi_zero_fpga.json`
     resource & timing gates on the DR 0027 4-engine top (`LFE5U-25F-6BG256C`,
     `latch_count == 0`, `dp16kd_ebr == 24` covering 4 engine SRAMs, 2 shared
     buffers, boot ROM, host-bridge staging and RLE trace, and 16 KiB SPI flash,
     `fmax_mhz >= 50.0`).
  4. `HostBridgeCodec` binary framing (including DR 0027 `CMD_STAGE_BANK`), folded
     multi-bank CRC-16/XMODEM parity, XOR checksum tamper rejection, and 24-bit RLE
     waveform reconstruction.
  5. Full end-to-end `iverilog` `--sim-loopback` execution over real 8N1 serial
     `usb_rx`/`usb_tx` wires (`uart_tx`, `spi_mode0`, `i2c_fast`, `usb_ls`,
     concurrent 2-engine `Engine 0 + Engine 1` banked `ui_in[3:2]` bidirectional
     loopback + mailbox round-trip, DR 0039 dual-buffer pad capture, and
     negative controls for `PM_CRC` mismatch and swapped timestamp data).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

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


def install_local_ssh(directory: Path) -> None:
    """Use a local shell for the quoted remote command, preserving binary stdin/out."""
    ssh = directory / "ssh"
    ssh.write_text('#!/bin/sh\nfor command do :; done\nexec /bin/sh -c "$command"\n', encoding="utf-8")
    ssh.chmod(0o755)
    (directory / "python3").symlink_to(sys.executable)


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


@contextmanager
def replay_single_board_response(payload: bytes):
    """Stand in for Icarus and write a testbench response file for the runner."""
    def run(command, **kwargs):
        for arg in command:
            if arg.startswith("+RESP="):
                path = Path(arg.removeprefix("+RESP="))
                lines = ["# first monitor", "", *(f"{b:02x}" for b in payload), "  # last monitor  "]
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with mock.patch.object(runner, "find_sim_tool", side_effect=lambda name: name), mock.patch.object(
        subprocess, "run", side_effect=run
    ):
        yield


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
        driven_pins = re.findall(
            r'^LOCATE COMP "(?:uo_out_pad|uio_io|probe_)[^"]*".*# BCM GPIO(\d+)', text, re.MULTILINE
        )
        self.assertEqual(set(map(int, driven_pins)), set(runner.icepi_board.FPGA_HEADER_GPIOS))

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
        shim_text = (FPGA_DIR / "sram_1024x16_ecp5.v").read_text(encoding="utf-8")
        vendor_text = (
            REPO_ROOT / "rtl" / "vendor" / "RM_IHPSG13_1P_1024x16_c2_bm_bist.v"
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
        # 4 engine SRAMs + 2 shared buffers (DR 0039) + 1 boot ROM + 4 staging BRAMs + 5 RLE trace BRAMs + 8 16 KiB flash BRAMs
        self.assertEqual(summary["dp16kd_ebr"], 24)
        self.assertTrue((FPGA_DIR / "pre_place.py").exists(), "missing East-wing EBR floorplan pre_place.py")
        self.assertGreater(summary["lut4"], 3000)
        self.assertGreater(summary["trellis_ff"], 1000)
        self.assertEqual(summary["trellis_io"], 38)

        bit = metrics["bitstream"]
        self.assertEqual(bit["path"], "fpga/icepi_zero/build/icepi_zero.bit")
        self.assertGreater(bit["size_bytes"], 50_000)
        self.assertRegex(bit["sha256"], r"^[0-9a-f]{64}$")

    @unittest.skipUnless(os.environ.get("ICEPI_CHECK_BUILD") == "1", "requires a fresh ECP5 build")
    def test_metrics_match_placed_bitstream(self) -> None:
        metrics = json.loads((FPGA_DIR / "build_metrics.json").read_text())
        report = json.loads((FPGA_DIR / "build/nextpnr_report.json").read_text())
        clock = metrics["clock"]
        measured = report["fmax"][clock["net"]]
        self.assertEqual(measured["constraint"], 50.0)
        self.assertGreaterEqual(measured["achieved"], 50.0)
        self.assertEqual(clock["fmax_mhz"], round(measured["achieved"], 3))
        self.assertEqual(metrics["nextpnr_utilization"]["DP16KD"]["used"],
                         report["utilization"]["DP16KD"]["used"])
        bitstream = (REPO_ROOT / metrics["bitstream"]["path"]).read_bytes()
        self.assertEqual(metrics["bitstream"]["sha256"], hashlib.sha256(bitstream).hexdigest())
        self.assertEqual(metrics["bitstream"]["size_bytes"], len(bitstream))
        self.assertEqual(metrics["placement"]["script_sha256"],
                         hashlib.sha256((FPGA_DIR / "build.sh").read_bytes()).hexdigest())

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

    def test_loopback_transcript_monitor_and_trailing_byte(self) -> None:
        responses = bytes.fromhex("5a 81 49 43 50 32 03 00  5a 82 00 00 ff")
        with replay_single_board_response(responses):
            self.assertEqual(runner.run_iverilog_loopback([])["gpio_header_monitor"], "# last monitor")
        with replay_single_board_response(responses + b"\xff"), self.assertRaisesRegex(AssertionError, "unconsumed"):
            runner.run_iverilog_loopback([])

    def test_flash_transcript_truncation_and_trailing_byte(self) -> None:
        prefix = bytes.fromhex(
            "5a 81 49 43 50 32 03 00  5a 82 00 00 ff  5a 83 02  5a 90 00 01 00 00"
        )
        # Two readback bytes follow STAGE_PROG, then a seven-byte EXEC frame.
        with replay_single_board_response(prefix + b"\xa7"), self.assertRaisesRegex(
            RuntimeError, r"truncated: needed 2 bytes at 22, total 23"
        ):
            runner.run_iverilog_flash_bram_probe([0], [], capture_cycles=1, read_count=2)
        with replay_single_board_response(prefix + bytes.fromhex("a7 3c  5a a0 02 00 00 00 00  ff")):
            self.assertEqual(runner.run_iverilog_flash_bram_probe([0], [], 1, 2), b"\xa7\x3c")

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
        self.assertEqual(summary["bridge_version"], 3)
        self.assertEqual(len(summary["results"]), 6)
        for item in summary["results"]:
            if item.get("negative_control"):
                self.assertTrue(item["aborted_before_run"])
            else:
                self.assertTrue(item["grade"]["pass"])

    def test_iverilog_s6_buffer_loopback(self) -> None:
        """Stage the DR 0039 pad fixture via UART and grade both SRAMs from RLE."""
        if ALLOW_NO_IVERILOG and not (shutil.which("iverilog") or Path("/opt/homebrew/bin/iverilog").exists()):
            self.skipTest("iverilog not installed in this tool-light environment")
        import asm

        source = (FPGA_DIR / "examples" / "s6_buffer_loopback.asm").read_text(encoding="utf-8")
        protocol = "s6_buffer_loopback"
        with tempfile.TemporaryDirectory(prefix="icepi_s6_") as tmp:
            path = Path(tmp) / f"{protocol}.hex"

            def run_fixture(text):
                path.write_text(asm.render_hex(asm.assemble_text(text)), encoding="ascii")
                job = runner.SimJob(label=protocol, protocol=protocol, hex_path=path,
                                    capture_cycles=runner.DEFAULT_CAPTURE_CYCLES[protocol])
                return runner.run_iverilog_loopback([job])["results"][0]

            result = run_fixture(source)
            self.assertEqual(result["captured_cycles"], 4097)  # initial sample + 4096 clocks
            grade = result["grade"]
            self.assertEqual(grade["counts"], [3, 3])
            self.assertEqual(grade["snapshots"], [[0xEF, 0xAF], [0xAF, 0xBF], [0xAF, 0xAF]])
            self.assertEqual(grade["b_minus_a_cycles"], [8, -16, 0])

            # Stage a valid-CRC image that substitutes A's timestamp for B's.
            # The waveform and counts still match, so only the timing check fails.
            bad = source.replace("OUT  UO_OUT, R3", "OUT  UO_OUT, R1")
            self.assertNotEqual(bad, source)
            with self.assertRaisesRegex(AssertionError, "S.6 A/B timestamps"):
                run_fixture(bad)

    def test_iverilog_loads_and_runs_four_page_images(self) -> None:
        """1,024 words per bank stage, load and check, and page 3 of bank 0 runs (DR 0037)."""
        has_iverilog = shutil.which("iverilog") or Path("/opt/homebrew/bin/iverilog").exists()
        if not has_iverilog and ALLOW_NO_IVERILOG:
            self.skipTest("iverilog not installed in this tool-light environment")
        uart = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "uart_tx.hex")
        image = [(k * 0x9E37 ^ 0x1234) & 0xFFFF for k in range(1024)]
        # LDI R0, 0x30 / LDI R1, 0 / WCTL PM_PAGE, R0 / WCTL RUN, R1
        image[:4] = [0x1030, 0x1400, 0xA020, 0xA405]
        image[768:768 + len(uart)] = uart
        with tempfile.TemporaryDirectory(prefix="icepi_pages_") as tmp:
            bank0, bank3 = Path(tmp) / "b0.hex", Path(tmp) / "b3.hex"
            bank0.write_text("".join(f"{w:04x}\n" for w in image), encoding="utf-8")
            bank3.write_text("".join(f"{w ^ 0xA5A5:04x}\n" for w in image), encoding="utf-8")
            res = runner.run_iverilog_loopback([
                runner.SimJob(label="four_pages", bank_programs={0: bank0, 3: bank3},
                              protocol="uart_tx",
                              capture_cycles=runner.DEFAULT_CAPTURE_CYCLES["uart_tx"] + 16),
            ])
        self.assertTrue(res["all_passed"], res)
        self.assertTrue(res["ping_status"] & runner.PING_CAP_1024_WORD_BANKS)

    def test_iverilog_loads_every_bank_at_both_staging_depths(self) -> None:
        """Each bank keeps its own words with 256-word and 1,024-word banks."""
        has_iverilog = shutil.which("iverilog") or Path("/opt/homebrew/bin/iverilog").exists()
        if not has_iverilog and ALLOW_NO_IVERILOG:
            self.skipTest("iverilog not installed in this tool-light environment")
        for depth in (1024, 4096):
            with self.subTest(depth=depth), tempfile.TemporaryDirectory(prefix="icepi_depth_") as tmp:
                full = depth // 4
                jobs = []
                for name, sizes in (("one_word", {0: 1, 1: 1}), ("secondary_only", {2: 3}),
                                    ("full_banks", {0: 5, 1: full, 3: full})):
                    banks = {}
                    for bank, size in sizes.items():
                        banks[bank] = Path(tmp) / f"{name}{bank}.hex"
                        banks[bank].write_text("".join(
                            f"{(k * 0x9E37 ^ 0x1111 * (bank + 1)) & 0xFFFF:04x}\n" for k in range(size)))
                    jobs.append(runner.SimJob(label=name, bank_programs=banks, protocol=None,
                                              capture_cycles=64))
                res = runner.run_iverilog_loopback(jobs, prog_depth=depth)
                self.assertTrue(res["all_passed"], res)
                self.assertEqual(bool(res["ping_status"] & runner.PING_CAP_1024_WORD_BANKS), depth == 4096)

    def test_lpf_peer_can_and_uart_rx_pullups(self) -> None:
        lpf_text = (FPGA_DIR / "icepi_zero.lpf").read_text(encoding="utf-8")
        iobuf_re = re.compile(r'^\s*IOBUF\s+PORT\s+"([^"]+)"\s+([^;]+);', re.M)
        iobufs = dict(iobuf_re.findall(lpf_text))
        # Header Pin 3 (`ui_ext_in[2]`, peer CAN_TXD jumper input) and Pin 28
        # (`ui_ext_in[1]`, UART_RX jumper input) must pull up so an unplugged
        # jumper wire reads as recessive/idle `1` with zero floating inputs.
        self.assertIn("PULLMODE=UP", iobufs["ui_ext_in[2]"])
        self.assertIn("PULLMODE=UP", iobufs["ui_ext_in[1]"])
        # Boot straps (`ui_ext_in[6:5]`) and `PROG_MODE` (`ui_ext_in[7]`) must
        # remain pulled down so undriven pins default to MODE=0, strap=00.
        for bit in (5, 6, 7):
            self.assertIn("PULLMODE=DOWN", iobufs[f"ui_ext_in[{bit}]"])

    def test_cli_host_mask_default_and_override_without_board(self) -> None:
        """Verify `--host-mask` defaults to 0xFF and passes overrides to `--port` runs
        without requiring physical hardware or `pyserial`."""
        tx_log: list[bytes] = []

        class FakeSerial:
            def __init__(self, port: str, baudrate: int, timeout: float) -> None:
                self.port = port
                self.baudrate = baudrate
                self.timeout = timeout
                self._rx = bytearray()

            def __enter__(self) -> "FakeSerial":
                return self

            def __exit__(self, *exc: object) -> None:
                return None

            def reset_input_buffer(self) -> None:
                self._rx.clear()

            def reset_output_buffer(self) -> None:
                pass

            def write(self, data: bytes) -> int:
                tx_log.append(bytes(data))
                cmd = data[1]
                if cmd == runner.CMD_PING:
                    self._rx.extend(b"\x5a\x81ICP2\x02\x00")
                elif cmd == runner.CMD_SET_CFG:
                    self._rx.extend(bytes([0x5A, 0x82, data[2], data[3], data[4]]))
                elif cmd == getattr(runner, "CMD_SET_BENCH", 0x03):
                    self._rx.extend(bytes([0x5A, 0x83, data[2]]))
                elif cmd == runner.CMD_STAGE_BANK:
                    bank_id = data[2] & 0x03
                    cnt = (data[3] << 8) | data[4]
                    payload = data[5:]
                    words = [
                        (payload[i] << 8) | payload[i + 1]
                        for i in range(0, len(payload), 2)
                    ]
                    crc = runner.compute_pm_crc(words)
                    self._rx.extend(
                        bytes([
                            0x5A,
                            0x91,
                            bank_id,
                            (cnt >> 8) & 0xFF,
                            cnt & 0xFF,
                            (crc >> 8) & 0xFF,
                            crc & 0xFF,
                        ])
                    )
                elif cmd == runner.CMD_EXEC:
                    exp_crc = (data[3] << 8) | data[4]
                    self._rx.extend(
                        bytes([0x5A, 0xA0, 0x13, (exp_crc >> 8) & 0xFF, exp_crc & 0xFF, 0x00, 0x01])
                    )
                elif cmd == runner.CMD_READ_TRACE:
                    pkt = bytearray([0x5A, 0xB0, 0x00, 0x01, 0x00, 0x10, 0x00, 0x00, 0x01])
                    ck = 0
                    for b in pkt[2:]:
                        ck ^= b
                    pkt.append(ck)
                    self._rx.extend(pkt)
                return len(data)

            def read(self, n: int) -> bytes:
                out = bytes(self._rx[:n])
                del self._rx[:n]
                return out

        fake_serial_mod = type("FakeSerialModule", (), {"Serial": FakeSerial})
        hex_path = REPO_ROOT / "firmware" / "build" / "demo_roundtrip.hex"

        port = self.local_uart()
        with mock.patch.dict(sys.modules, {"serial": fake_serial_mod}):
            # 1. Default `--host-mask` must stay 0xFF
            tx_log.clear()
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = runner.main(["--port", port, "--program", str(hex_path), "--cycles", "16"])
            self.assertEqual(rc, 0)
            set_cfg_pkts = [p for p in tx_log if p[:2] == bytes([0xA5, runner.CMD_SET_CFG])]
            self.assertEqual(len(set_cfg_pkts), 1)
            self.assertEqual(set_cfg_pkts[0][4], 0xFF)

            # 2. Explicit `--host-mask 0xFE` clears bit 0 so `ui_in[0]` comes from header
            tx_log.clear()
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = runner.main([
                    "--port",
                    port,
                    "--program",
                    str(hex_path),
                    "--host-mask",
                    "0xFE",
                    "--cycles",
                    "16",
                ])
            self.assertEqual(rc, 0)
            set_cfg_pkts = [p for p in tx_log if p[:2] == bytes([0xA5, runner.CMD_SET_CFG])]
            self.assertEqual(len(set_cfg_pkts), 1)
            self.assertEqual(set_cfg_pkts[0][4], 0xFE)
            payload_json = json.loads(buf.getvalue())
            self.assertEqual(payload_json["host_mask"], "0xfe")

        with self.assertRaises(SystemExit):
            runner.main(["--port", port, "--program", str(hex_path), "--host-mask", "0x100"])

    def test_host_bridge_bench_and_flash_staging_codec(self) -> None:
        codec = runner.HostBridgeCodec
        pkt_bench = codec.encode_set_bench(runner.BENCH_CAN_WIRED_AND | runner.BENCH_FLASH_EMU_EN)
        self.assertEqual(pkt_bench, bytes([0xA5, 0x03, 0x03]))
        self.assertEqual(codec.decode_set_bench(bytes([0x5A, 0x83, 0x03])), 0x03)

        self.assertEqual(codec.encode_read_pins(), bytes([0xA5, 0x04]))
        pins_state = codec.decode_read_pins(bytes([0x5A, 0x84, 0xC1, 0x00, 0x00, 0x06, 0x01, 0x13]))
        self.assertEqual(pins_state["uo_out"], 0xC1)
        self.assertEqual(pins_state["ui_ext_sync"], 0x06)
        self.assertEqual(pins_state["bench_flags"], 0x01)

        flash_bytes = b"\x12\x34\x56\x78\x9a\xbc"
        stage_pkt = codec.encode_stage_flash(0x0000, flash_bytes)
        self.assertEqual(stage_pkt[:6], bytes([0xA5, 0x12, 0x00, 0x00, 0x00, 0x06]))
        exp_fcrc = runner.compute_bytes_crc16(flash_bytes)
        cnt, got_fcrc = codec.decode_stage_flash(
            bytes([0x5A, 0x92, 0x00, 0x06, (exp_fcrc >> 8) & 0xFF, exp_fcrc & 0xFF])
        )
        self.assertEqual((cnt, got_fcrc), (6, exp_fcrc))

    def test_bench_doc_and_unmodified_asic_rtl_invariants(self) -> None:
        bench_md = FPGA_DIR / "BENCH.md"
        self.assertTrue(bench_md.exists(), f"missing {bench_md}")
        text = bench_md.read_text(encoding="utf-8")
        required_markers = (
            "Raspberry Pi Zero 2 W",
            "Unstack",
            "Flash",
            "Pin 8",
            "GPIO14",
            "Pin 24",
            "Pin 3",
            "Pin 25",
            "W25Q128JV",
            "linux_spi",
            "DR 0010",
            "#865",
            "src/",
            "rtl/",
            "Photo Checklist",
            "Fault List",
            "--bench smoke",
            "--bench can-handshake",
            "--bench identify",
        )
        for marker in required_markers:
            self.assertIn(marker, text, f"BENCH.md missing required guidance {marker!r}")

    def test_bench_doc_flash_layout_and_flash_pin_statements(self) -> None:
        """#984 + #1017: the wrapper BRAM holds 16,384 bytes (fitting the 12,288-byte DR 0030
        layout), corrects the flash-versus-CAN pin statement, and offers no command that
        runs CAN with the external module wired."""
        text = (FPGA_DIR / "BENCH.md").read_text(encoding="utf-8")
        self.assertIn("16,384", text)
        self.assertIn("The `can_2a` image does not keep to that map", text)
        self.assertIn("`UIO_DIR`", text)
        self.assertIn("`DR 0030` section 6", text)
        for stale in ("can stay wired at the same time", "so it may remain wired alongside",
                      "in progress for `#874`", "boot512", "boot4k", "readback512",
                      "The full layout needs this module", "refuses a `--flash-image` over\n  4,096 bytes"):
            self.assertNotIn(stale, text, f"BENCH.md still says {stale!r}")
        for block in re.findall(r"```bash\n(.*?)```", text, re.S):
            for line in block.splitlines():
                if "--external-flash" in line:
                    self.assertTrue(line.lstrip().startswith("#"), f"a live command passes --external-flash: {line}")
        for command in ("--bench identify", "--bench can-handshake"):
            self.assertIn(command, text)

    def test_bench_doc_writes_and_compares_the_whole_layout(self) -> None:
        """Rehearses Section 4.3 without a programmer: its `python3 -c` snippet runs, its flashrom
        region is exactly the layout, and its `mkflash.py --layout --check` accepts a whole-chip
        readback of the layout and names a swapped slot (#984, #1017)."""
        text = (FPGA_DIR / "BENCH.md").read_text(encoding="utf-8")
        layout_path = REPO_ROOT / "firmware" / "flash_layout.json"
        block = next(b for b in re.findall(r"```bash\n(.*?)```", text, re.S) if "layout.layout" in b)
        snippet = re.search(r"python3 -c '\n(.*?)\n\s*'\n", block, re.S)
        self.assertIsNotNone(snippet, "Section 4.3 has no `python3 -c` step")
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "emulator.bin"
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(runner.mkflash.main(["--layout", str(layout_path), "-o", str(image)]), 0)
                self.assertEqual(runner.mkflash.main(["--layout", str(layout_path), "--check", str(image)]), 0)
            data = image.read_bytes()
            self.assertEqual(len(data), 0x3000)
            self.assertEqual(len(data) % 4096, 0, "the layout is whole 4 KiB sectors")
            self.assertEqual(runner.FLASH_BRAM_CAPACITY, 16384)
            self.assertLessEqual(len(data), runner.FLASH_BRAM_CAPACITY, "16 KiB wrapper BRAM must hold the 12 KiB layout")
            scope: dict = {}
            exec(compile(textwrap.dedent(snippet.group(1)).replace("/tmp/", tmp + "/"), "BENCH.md-4.3", "exec"), scope)
            self.assertEqual((Path(tmp) / "layout.layout").read_text(encoding="utf-8"),
                             f"00000000:{len(data) - 1:08x} layout\n")
            self.assertEqual((Path(tmp) / "full16m.bin").read_bytes(), data + b"\xff" * (16 * 1024 * 1024 - len(data)))
            cmp_n = int(re.search(r"cmp -n (\d+) ", block).group(1))
            self.assertEqual(cmp_n, len(data), "the byte-for-byte compare covers the whole layout")
            readback = Path(tmp) / "readback.bin"
            readback.write_bytes(data + b"\xff" * (16 * 1024 * 1024 - len(data)))
            with redirect_stdout(io.StringIO()) as captured:
                self.assertEqual(runner.mkflash.main(["--layout", str(layout_path), "--check", str(readback)]), 0)
            self.assertIn("ok (every slot holds the image", captured.getvalue())
            self.assertEqual(readback.read_bytes()[:cmp_n], data)
            slots = {s["name"]: s for s in runner.mkflash.read_layout(layout_path)}
            swapped = bytearray(data)
            a, b = slots["uart_rx"], slots["swd_probe"]
            swapped[a["address"]:a["address"] + a["size"]], swapped[b["address"]:b["address"] + b["size"]] = \
                data[b["address"]:b["address"] + b["size"]], data[a["address"]:a["address"] + a["size"]]
            readback.write_bytes(bytes(swapped) + b"\xff" * (16 * 1024 * 1024 - len(data)))
            with redirect_stderr(io.StringIO()) as captured:
                self.assertEqual(runner.mkflash.main(["--layout", str(layout_path), "--check", str(readback)]), 1)
            err = captured.getvalue()
            self.assertIn("slot uart_rx at 0x000800", err)
            self.assertIn("holds the image of slot swd_probe (0x002c00)", err)
            self.assertNotIn("ok (", err)

    def test_identify_refuses_external_flash(self) -> None:
        """`--external-flash` boots can_2a with the W25Q128JV module wired, and can_2a drives
        uio[0..3] after boot, so `--bench identify` refuses it before touching a port (#984)."""
        with tempfile.TemporaryDirectory(prefix="icepi_extflash_") as tmp:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = runner.main([
                    "--bench", "identify", "--sim-loopback", "--external-flash",
                    "--evidence-out", str(Path(tmp) / "identify"),
                ])
            self.assertEqual(rc, 1)
            self.assertIn(f"FAIL [identify] {runner.EXTERNAL_FLASH_REFUSED}", buf.getvalue())
            self.assertFalse(list(Path(tmp).iterdir()), "a refused run wrote evidence")
        with self.assertRaises(RuntimeError) as ctx:
            runner.run_turnkey_identify(
                sim_loopback=False,
                port_a="/dev/not-a-port",
                port_b="/dev/not-a-port-either",
                baud=runner.DEFAULT_BAUD,
                flash_image_path=None,
                external_flash=True,
                evidence_out=None,
            )
        for needle in ("uio[0..3]", "UIO_DIR", "DR 0030", "#870", "#866", "Pins 36/11/12/35"):
            self.assertIn(needle, str(ctx.exception))
        # The layout ships a boot image (#866): neither text may still call the slot erased.
        slots = runner.mkflash.read_layout(REPO_ROOT / "firmware" / "flash_layout.json")
        self.assertFalse(slots[0]["pending"])
        bench = (REPO_ROOT / "fpga" / "icepi_zero" / "BENCH.md").read_text(encoding="utf-8")
        for stale in ("erased until #866", "#866 is open", "erased boot slot"):
            self.assertNotIn(stale, str(ctx.exception))
            self.assertNotIn(stale, bench)

    def test_stage_flash_accepts_12k_layout_and_rejects_over_16k(self) -> None:
        codec = runner.HostBridgeCodec
        self.assertEqual(runner.FLASH_BRAM_CAPACITY, 16384)
        layout, _report = runner.mkflash.build_layout(REPO_ROOT / "firmware" / "flash_layout.json")
        self.assertEqual(len(layout), 12288)
        pkt = codec.encode_stage_flash(0x0000, layout)
        self.assertEqual(pkt[:6], bytes([0xA5, 0x12, 0x00, 0x00, 0x30, 0x00]))
        self.assertEqual(len(pkt), 6 + 12288)

        # High-slot staging at 0x2C00 (slot 11 in DR 0030) fits inside 16,384 bytes
        slot_pkt = codec.encode_stage_flash(0x2C00, b"\xAA" * 1024)
        self.assertEqual(slot_pkt[:6], bytes([0xA5, 0x12, 0x2C, 0x00, 0x04, 0x00]))

        # Payloads exceeding 16,384 bytes (or out-of-range start_addr) are rejected
        with self.assertRaises(ValueError):
            codec.encode_stage_flash(0x0000, b"\xFF" * 16385)
        with self.assertRaises(ValueError):
            codec.encode_stage_flash(0x3D00, b"\xFF" * 1024)
        with self.assertRaises(ValueError):
            codec.encode_stage_flash(16384, b"\x00")

    @unittest.skipUnless(os.name == "posix", "recording loader uses a POSIX shell")
    def test_flash_cli_ftdi_serial_selection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            bitstream = directory / "icepi_zero.bit"
            bitstream.write_bytes(b"test bitstream")
            loader = directory / "openFPGALoader"
            loader.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$0.log"\n', encoding="utf-8")
            loader.chmod(0o755)
            log = directory / "openFPGALoader.log"
            cli = [
                sys.executable, str(FPGA_DIR / "run_icepi_zero.py"),
                "--flash", "--write-flash", "--bitstream", str(bitstream),
            ]

            for serial in (None, "BOARD-B", ""):
                with self.subTest(serial=serial):
                    log.write_text("", encoding="utf-8")
                    selector = [] if serial is None else ["--ftdi-serial", serial]
                    result = subprocess.run(
                        cli + selector, env={**os.environ, "PATH": tmp}, capture_output=True, text=True,
                    )
                    recorded = log.read_text(encoding="utf-8").splitlines()
                    if serial == "":
                        self.assertEqual(recorded, [], "empty serial reached openFPGALoader")
                        self.assertNotEqual(result.returncode, 0)
                        self.assertRegex(result.stderr, r"--ftdi-serial[^\n]*empty")
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(
                            recorded,
                            ["--list-boards", "-c", "ft231X", "--pins=7:3:5:6",
                             *selector, str(bitstream), "--write-flash"],
                        )

    def test_openfpgaloader_board_and_legacy_ft231x_fallback(self) -> None:
        bit = Path("/tmp/fake_icepi.bit")
        with mock.patch("subprocess.run") as m_run:
            # 1. Modern openFPGALoader with `icepi-zero` board entry
            m_run.return_value = mock.Mock(stdout="icepi-zero           ft231X\n", returncode=0)
            cmd = runner.build_openfpgaloader_cmd("/usr/bin/openFPGALoader", bit)
            self.assertEqual(cmd, ["/usr/bin/openFPGALoader", "-b", "icepi-zero", str(bit)])

            # 2. Alternate `icepi_zero` spelling + `--ftdi-serial` + `--write-flash`
            m_run.return_value = mock.Mock(stdout="icepi_zero           ft231X\n", returncode=0)
            cmd = runner.build_openfpgaloader_cmd(
                "/usr/bin/openFPGALoader", bit, write_flash=True, ftdi_serial="FT231TEST"
            )
            self.assertEqual(
                cmd,
                [
                    "/usr/bin/openFPGALoader",
                    "-b",
                    "icepi_zero",
                    "--ftdi-serial",
                    "FT231TEST",
                    str(bit),
                    "--write-flash",
                ],
            )

            # 3. Legacy distro openFPGALoader (e.g. Debian 0.13.1) lacking `icepi-zero`
            m_run.return_value = mock.Mock(stdout="ulx3s                ft231X\n", returncode=0)
            cmd = runner.build_openfpgaloader_cmd(
                "/usr/bin/openFPGALoader", bit, write_flash=False, ftdi_serial="FT231LEGACY"
            )
            self.assertEqual(
                cmd,
                [
                    "/usr/bin/openFPGALoader",
                    "-c",
                    "ft231X",
                    "--pins=7:3:5:6",
                    "--ftdi-serial",
                    "FT231LEGACY",
                    str(bit),
                ],
            )

            # 4. Non-zero `--list-boards` exit emits a stderr warning instead of failing silently
            m_run.return_value = mock.Mock(
                stdout="icepi-zero\n", stderr="openFPGALoader: unknown option\n", returncode=1
            )
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                cmd = runner.build_openfpgaloader_cmd("/usr/bin/openFPGALoader", bit)
            self.assertEqual(cmd, ["/usr/bin/openFPGALoader", "-c", "ft231X", "--pins=7:3:5:6", str(bit)])
            self.assertIn("exited with status 1", err_buf.getvalue())

    def test_program_staging_respects_ping_bank_capacity(self) -> None:
        for features, size in ((0x20, 256), (0x20, 257), (0x20, 1024), (0x60, 256), (0x60, 1024)):
            with self.subTest(features=features, size=size), tempfile.TemporaryDirectory() as tmp:
                image = Path(tmp) / "program.hex"
                image.write_text("a501\n" * size)
                crc = runner.compute_pm_crc([0xa501] * size).to_bytes(2, "big")
                with mock.patch.object(runner, "open_serial_port") as port:
                    bridge = port.return_value.__enter__.return_value
                    bridge.read.side_effect = [
                        b"\x5a\x81ICP2" + bytes([3, features]), bytes.fromhex("5a820000ff"),
                        bytes.fromhex("5a8300"), bytes.fromhex("5a9103") + size.to_bytes(2, "big") + crc,
                        bytes.fromhex("5aa003") + crc + bytes(2), bytes.fromhex("5ab00000"), bytes(1),
                    ]
                    if features == 0x20 and size > 256:
                        with self.assertRaisesRegex(ValueError, "256-word bank"):
                            runner.run_on_serial_hardware("mock", 1_000_000, {3: image}, 0)
                        bridge.write.assert_called_once_with(runner.HostBridgeCodec.encode_ping())
                    else:
                        result = runner.run_on_serial_hardware("mock", 1_000_000, {3: image}, 0)
                        self.assertEqual(result.word_count, size)
                        self.assertIn(mock.call(runner.HostBridgeCodec.encode_stage_bank(
                            3, [0xa501] * size, clear_others=True)), bridge.write.call_args_list)

    def test_large_flash_requires_confirmed_capacity_before_writes(self) -> None:
        with mock.patch.object(runner, "open_serial_port") as port:
            with self.assertRaisesRegex(ValueError, "exceeds 16384"):
                runner.run_on_serial_hardware(
                    "fake", 1_000_000, {}, 16, flash_image_bytes=bytes(16385)
                )
            port.assert_not_called()

        for version in (2, 99):
            with self.subTest(version=version), mock.patch.object(runner, "open_serial_port") as port:
                bridge = port.return_value.__enter__.return_value
                bridge.read.return_value = b"\x5a\x81ICP2" + bytes([version, 0])
                with self.assertRaisesRegex(ValueError, "Reflash.*--flash"):
                    runner.run_on_serial_hardware(
                        "fake", 1_000_000, {}, 16, flash_image_bytes=bytes(4097)
                    )
                bridge.write.assert_called_once_with(runner.HostBridgeCodec.encode_ping())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux termios baud rates")
    def test_termios_rejects_4098_and_accepts_115200_baud(self) -> None:
        import os
        import termios

        master_fd, slave_fd = os.openpty()
        self.addCleanup(os.close, master_fd)
        self.addCleanup(os.close, slave_fd)
        slave_name = os.ttyname(slave_fd)

        with mock.patch.dict(sys.modules, {"serial": None}):
            # 4098 aliases B115200 on Linux systems with encoded speed constants.
            with self.assertRaisesRegex(ValueError, "unsupported baud rate 4098"):
                with runner.open_serial_port(slave_name, baud=4098, timeout=1):
                    self.fail("accepted 4098 as a baud rate")
            with runner.open_serial_port(slave_name, baud=115200, timeout=1):
                self.assertEqual(termios.tcgetattr(slave_fd)[4:6], [termios.B115200] * 2)

    def test_darwin_termios_requests_one_megabaud_via_iossiospeed(self) -> None:
        import os

        if os.name != "posix":
            self.skipTest("POSIX pty test")

        import fcntl
        import struct
        import termios

        master_fd, slave_fd = os.openpty()
        self.addCleanup(os.close, master_fd)
        self.addCleanup(os.close, slave_fd)
        slave_name = os.ttyname(slave_fd)

        # Exercise the hardware-only ioctl path without sending the ioctl to a PTY.
        with (
            mock.patch.dict(sys.modules, {"serial": None}),
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(termios, "B1000000", None, create=True),
            mock.patch.object(fcntl, "ioctl") as ioctl,
        ):
            with runner.open_serial_port(slave_name, baud=1_000_000, timeout=1):
                request = 0x80005402 | (struct.calcsize("L") << 16)
                ioctl.assert_called_once_with(mock.ANY, request, struct.pack("@L", 1_000_000))
                self.assertEqual(termios.tcgetattr(slave_fd)[4:6], [termios.B115200] * 2)

    def test_posix_termios_serial_fallback_over_pty_without_pyserial(self) -> None:
        """Exercise stdlib POSIX `termios` + `select` fallback over a real OS pty pair
        when `pyserial` (`import serial`) is unavailable."""

        if os.name != "posix":
            self.skipTest("POSIX pty test")

        import termios

        # Darwin PTYs support standard rates but lack the hardware serial ioctl.
        baud = 1_000_000 if hasattr(termios, "B1000000") else 115200
        master_fd, slave_fd = os.openpty()
        slave_name = os.ttyname(slave_fd)
        stop_evt = threading.Event()

        bridge_version = 2

        def bridge_responder() -> None:
            buf = bytearray()
            while not stop_evt.is_set():
                try:
                    chunk = os.read(master_fd, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                buf.extend(chunk)
                while len(buf) >= 2:
                    if buf[0] != 0xA5:
                        del buf[0]
                        continue
                    cmd = buf[1]
                    if cmd == runner.CMD_PING:
                        del buf[:2]
                        os.write(master_fd, b"\x5a\x81ICP2" + bytes([bridge_version, 0]))
                    elif cmd == runner.CMD_READ_PINS:
                        del buf[:2]
                        os.write(master_fd, bytes([0x5A, 0x84, 0xA5, 0x12, 0x34, 0x06, 0x02, 0x13]))
                    elif cmd == runner.CMD_SET_CFG and len(buf) >= 5:
                        pkt = bytes(buf[:5])
                        del buf[:5]
                        os.write(master_fd, bytes([0x5A, 0x82, pkt[2], pkt[3], pkt[4]]))
                    elif cmd == runner.CMD_SET_BENCH and len(buf) >= 3:
                        pkt = bytes(buf[:3])
                        del buf[:3]
                        os.write(master_fd, bytes([0x5A, 0x83, pkt[2]]))
                    elif cmd == runner.CMD_SOFT_RESET and len(buf) >= 3:
                        pkt = bytes(buf[:3])
                        del buf[:3]
                        os.write(master_fd, bytes([0x5A, 0xC0, pkt[2]]))
                    elif cmd == runner.CMD_STAGE_FLASH and len(buf) >= 6:
                        cnt = (buf[4] << 8) | buf[5]
                        if len(buf) < 6 + cnt:
                            break
                        payload = bytes(buf[6 : 6 + cnt])
                        del buf[: 6 + cnt]
                        crc = runner.compute_bytes_crc16(payload)
                        os.write(
                            master_fd,
                            bytes([0x5A, 0x92, (cnt >> 8) & 0xFF, cnt & 0xFF, (crc >> 8) & 0xFF, crc & 0xFF]),
                        )
                    elif cmd == runner.CMD_STAGE_BANK and len(buf) >= 5:
                        bank_id = buf[2] & 0x03
                        cnt = (buf[3] << 8) | buf[4]
                        if len(buf) < 5 + 2 * cnt:
                            break
                        payload = bytes(buf[5 : 5 + 2 * cnt])
                        del buf[: 5 + 2 * cnt]
                        words = [(payload[i] << 8) | payload[i + 1] for i in range(0, len(payload), 2)]
                        crc = runner.compute_pm_crc(words)
                        os.write(
                            master_fd,
                            bytes([0x5A, 0x91, bank_id, (cnt >> 8) & 0xFF, cnt & 0xFF, (crc >> 8) & 0xFF, crc & 0xFF]),
                        )
                    elif cmd == runner.CMD_EXEC and len(buf) >= 9:
                        exp_crc = (buf[3] << 8) | buf[4]
                        del buf[:9]
                        os.write(
                            master_fd,
                            bytes([0x5A, 0xA0, 0x13, (exp_crc >> 8) & 0xFF, exp_crc & 0xFF, 0x00, 0x01]),
                        )
                    elif cmd == runner.CMD_READ_TRACE and len(buf) >= 6:
                        del buf[:6]
                        rpkt = bytearray([0x5A, 0xB0, 0x00, 0x01, 0x00, 0x10, 0x00, 0x00, 0x01])
                        ck = 0
                        for b in rpkt[2:]:
                            ck ^= b
                        rpkt.append(ck)
                        os.write(master_fd, bytes(rpkt))
                    else:
                        break

        t = threading.Thread(target=bridge_responder, daemon=True)
        t.start()
        try:
            hex_path = REPO_ROOT / "firmware" / "build" / "demo_roundtrip.hex"
            layout_bytes, _ = runner.mkflash.build_layout(REPO_ROOT / "firmware" / "flash_layout.json")
            with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(sys.modules, {"serial": None}):
                install_local_ssh(Path(tmp))
                by_path = Path(tmp) / "pci-0000:00:14.0-usb-0:4:1.0-port0"
                by_path.symlink_to(slave_name)
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(runner.main(["--port", str(by_path), "--read-pins", "--baud", str(baud)]), 0)
                self.assertEqual(json.loads(output.getvalue())["uo_out"], "0xa5")
                with mock.patch.dict(os.environ, PATH=tmp):
                    for port in (slave_name, f"ssh://pi@bench{slave_name}"):
                        pins = runner.read_pins_on_serial_hardware(port, baud=baud)
                        self.assertEqual(pins["uo_out"], 0xA5)
                        runner.soft_reset_serial_hardware(port, baud, hold_rst=True, bench_flags=0x02)
                        for bridge_version, image in ((2, layout_bytes[:4096]), (3, layout_bytes)):
                            with self.subTest(bridge_version=bridge_version):
                                exec_res = runner.run_on_serial_hardware(
                                    port=port,
                                    baud=baud,
                                    bank_hex_paths={0: hex_path},
                                    capture_cycles=16,
                                    bench_flags=runner.BENCH_FLASH_EMU_EN,
                                    flash_image_bytes=image,
                                )
                                self.assertEqual(exec_res.hw_crc, exec_res.expected_crc)
                                self.assertEqual(len(exec_res.rle_records), 1)
        finally:
            stop_evt.set()
            os.close(slave_fd)
            os.close(master_fd)
            t.join(timeout=2.0)

    def _spi_readback(self, chunks: list[tuple[int, bytes]], address: int, count: int) -> bytes:
        if ALLOW_NO_IVERILOG and not shutil.which("iverilog"):
            self.skipTest("iverilog not installed in this tool-light environment")

        sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
        import asm as pe_asm  # noqa: E402

        # One continuous Mode 0 READ. Keep the byte strobe high
        # during the header and pulse it low after each assembled byte.
        lines = ["LDI R0, 0x11", "OUT UIO_OUT, R0", "LDI R1, 0x1B", "WCTL UIO_DIR, R1"]
        for byte in b"\x03" + address.to_bytes(3, "big"):
            for bit in reversed(range(8)):
                low = 0x10 | (((byte >> bit) & 1) << 1)
                lines.extend([f"LDI R0, {low}", "OUT UIO_OUT, R0",
                              f"LDI R0, {low | 8}", "OUT UIO_OUT, R0"])
        lines.extend("""
            LDI R3, 4
            LDI R2, 0x10
            OUT UIO_OUT, R2
        read_byte:
            LDI R1, 32
        read_bit:
            LDI R2, 0x18
            OUT UIO_OUT, R2
            IN R2, UIO_IN
            AND R2, R3
            SHF R2, RIGHT
            SHF R2, RIGHT
            SHF R0, LEFT
            OR R0, R2
            LDI R2, 0x10
            OUT UIO_OUT, R2
            SUB R1, R3
            BNZ read_bit
            OUT UO_OUT, R0
            OUT UIO_OUT, R3
            OUT UIO_OUT, R2
            JMP read_byte
        """.splitlines())
        words = pe_asm.assemble_text("\n".join(lines)).words
        self.assertLessEqual(len(words), 256)
        # 12 instructions per bit and five per byte, plus header and margin.
        return runner.run_iverilog_flash_bram_probe(
            words, chunks, capture_cycles=512 + 104 * count, read_count=count
        )

    def test_iverilog_full_layout_uart_to_spi(self) -> None:
        layout, _ = runner.mkflash.build_layout(REPO_ROOT / "firmware" / "flash_layout.json")
        self.assertEqual(len(layout), 0x3000)
        self.assertEqual(self._spi_readback([(0, layout)], 0, len(layout)), layout)

    def test_iverilog_16k_flash_bram_no_4k_wraparound(self) -> None:
        # Write the low address last so an aliased high read returns 0x3C.
        chunks = [(0x2C00, b"\xA7"), (0x0C00, b"\x3C")]
        self.assertEqual(self._spi_readback(chunks, 0x2C00, 1), b"\xA7")

    @unittest.skipUnless(os.name == "posix", "SSH subprocess stand-in uses a POSIX shell")
    def test_remote_programming_checks_gpio_before_sram_and_flash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            install_local_ssh(directory)
            bitstream = directory / "input.bit"
            bitstream.write_bytes(bytes(range(256)))
            log = directory / "calls"
            loader = directory / "openFPGALoader"
            # Record the received bytes and destination; the remote temp file is removed on exit.
            loader.write_text(f"#!{sys.executable}\n" + textwrap.dedent("""
                import os, sys
                from pathlib import Path
                if sys.argv[1:] == ["--list-boards"]:
                    print("icepi-zero")
                else:
                    bit = next(Path(x) for x in sys.argv[1:] if x.endswith(".bit"))
                    assert bit.read_bytes() == bytes(range(256))
                    with open(os.environ["CALLS"], "a") as out:
                        print("program", "flash" if "--write-flash" in sys.argv else "sram", file=out)
            """))
            loader.chmod(0o755)
            cli = [sys.executable, str(FPGA_DIR / "run_icepi_zero.py"), "--flash",
                   "--port", "ssh://pi@board/dev/ttyUSB0", "--bitstream", str(bitstream)]
            env = {**os.environ, "PATH": tmp, "CALLS": str(log)}
            for tool_name in ("pinctrl", "raspi-gpio"):
                tool = directory / tool_name
                tool.write_text(f"#!{sys.executable}\n" + textwrap.dedent("""
                    import os, sys
                    from pathlib import Path
                    with open(os.environ["CALLS"], "a") as out:
                        print(*sys.argv[1:], file=out)
                    if sys.argv[1] == "get":
                        print(os.environ["READBACK"])
                """))
                tool.chmod(0o755)
                for problem in ("", "output14", "alt10", "missing27", "unknown", "duplicate"):
                    with self.subTest(tool=tool_name, problem=problem):
                        states = []
                        for pin in range(8, 28):
                            if pin == 27 and problem == "missing27":
                                continue
                            if tool_name == "pinctrl":
                                mode = "op dh" if pin == 14 and problem == "output14" else "ip"
                                if pin == 10 and problem == "alt10":
                                    mode = "a0"
                                states.append(f"{pin:2}: {mode}    -- | hi // GPIO{pin}")
                            else:
                                mode = "OUTPUT" if pin == 14 and problem == "output14" else "INPUT"
                                if pin == 10 and problem == "alt10":
                                    mode = "SPI0_MOSI"
                                states.append(f"GPIO {pin}: level=1 func={mode}")
                        if problem == "unknown":
                            states[0] = "state unavailable"
                        if problem == "duplicate":
                            states.append(states[-1])
                        destination = "flash" if tool_name == "raspi-gpio" else "sram"
                        options = ["--write-flash"] if destination == "flash" else []
                        log.write_text("")
                        result = subprocess.run(cli + options, env={**env, "READBACK": "\n".join(states)},
                                                capture_output=True, text=True, timeout=10, check=False)
                        self.assertEqual(result.returncode == 0, not problem, result.stderr)
                        calls = ["set 14 ip pn", "get 8-27"]
                        if not problem:
                            calls.append(f"program {destination}")
                        self.assertEqual(log.read_text().splitlines(), calls)
                tool.unlink()
            log.write_text("")
            result = subprocess.run(cli, env=env, capture_output=True, text=True, timeout=10, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("requires pinctrl or raspi-gpio", result.stderr)
            self.assertFalse(log.read_text())

    def test_ssh_timeout_eof_and_nonzero_exit(self) -> None:
        import icepi_ssh

        for response, error in (
            ("os.write(1, b'x')", EOFError),
            ("time.sleep(30)", TimeoutError),
            ("os.write(1, b'xy'); sys.exit(9)", RuntimeError),
        ):
            with self.subTest(response=response):
                child = [sys.executable, "-c", "import os, sys, time; os.read(0, 5); " + response]
                with (
                    mock.patch.object(icepi_ssh, "ssh_command", return_value=child),
                    self.assertRaises(error),
                    icepi_ssh.SshSerial("pi", "/dev/ttyUSB0", 1_000_000, 0.5) as ser,
                ):
                    ser.read(2)

    def local_uart(self) -> str:
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        return os.ttyname(slave)

    def test_failed_pair_preserves_concurrent_peer(self) -> None:
        barrier = threading.Barrier(2, timeout=5)
        bad_port, b, good_port, d = (self.local_uart() for _ in range(4))

        def bench(args, port_a, port_b, *, publish, on_first_phase):
            barrier.wait()
            if port_a == bad_port:
                raise EOFError("short SSH serial reply")
            return {"bench": "smoke", "pm_crc": "0x1234", "grade": {"protocol": "uart_tx", "frames": ["0x5a", "0xa5"]}}

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(runner, "run_bench", side_effect=bench):
            stem = Path(tmp) / "pairs"
            rc = runner.main(["--bench", "smoke", "--pair", f"{bad_port},{b}", "--pair", f"{good_port},{d}",
                              "--evidence-out", str(stem)])
            self.assertEqual(rc, 1)
            summary = json.loads(stem.with_suffix(".json").read_text())
            self.assertEqual(summary["platform"], "fpga")
            self.assertEqual(summary["error_count"], 1)
            self.assertEqual(summary["verified_frames"], 2)
            bad, good = summary["pairs"]
            self.assertFalse(bad["pass"])
            self.assertIn("short SSH", bad["failure"]["message"])
            self.assertTrue(good["pass"])

    def test_missing_local_endpoint_never_selects_default_programmer(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(runner, "flash_bitstream") as program,
            mock.patch.object(runner, "read_pins_on_serial_hardware") as read_pins,
            redirect_stderr(io.StringIO()),
        ):
            for port in ("rig-1a/dev/ttyUSB0", tmp, ""):
                for extra in ([], ["--read-pins"]):
                    with self.subTest(port=port, extra=extra), self.assertRaises(SystemExit) as failure:
                        runner.main(["--flash", "--write-flash", "--port", port, *extra])
                    self.assertEqual(failure.exception.code, 2)
                    program.assert_not_called()
                    read_pins.assert_not_called()

    def test_single_bench_validates_board_targets_before_programming(self) -> None:
        board_a = "ssh://pi@board-a/dev/ttyUSB0"
        board_b = "ssh://pi@board-b/dev/ttyUSB0"
        invalid = (
            (["--port", "pi@rig-1a:/dev/ttyUSB0"], "invalid board endpoint"),
            (["--port", "rig-1a:/dev/ttyUSB0"], "invalid board endpoint"),
            (["--port", "ssh//rig-1a/dev/ttyUSB0"], "invalid board endpoint"),
            (["--bench", "identify", "--port", board_a], "requires --port <boardA> and --port-b <boardB>"),
            (["--bench", "can-handshake", "--port-b", board_b], "requires --port <boardA> and --port-b <boardB>"),
            (["--bench", "smoke"], "--port <dev>"),
            (["--read-pins"], "--read-pins requires --port"),
            (["--boot-rom"], "hardware capture requires --port"),
            (["--read-pins", "--port", board_a, "--port-b", board_b], "--port-b requires"),
            (["--bench", "smoke", "--port", board_a, "--port-b", board_b], "--port-b requires"),
            (["--bench", "smoke", "--sim-loopback", "--port", board_a], "--flash cannot be combined"),
            (["--bench", "identify", "--port", board_a, "--port-b", "ssh://broken"], "invalid board endpoint"),
            (["--bench", "identify", "--port", board_a, "--port-b", board_a], "separate boards"),
            (["--bench", "identify", "--port", board_a, "--port-b", "ssh://pi@board-a/dev/ttyUSB1"],
             "one Icepi per SSH host"),
            (["--bench", "identify", "--port", "/dev/ttyUSB0", "--port-b", "/dev/ttyUSB1"], "one Icepi per SSH host"),
        )
        for options, message in invalid:
            with (
                self.subTest(options=options),
                mock.patch.object(runner, "flash_bitstream") as program,
                mock.patch.object(runner, "run_bench"),
                mock.patch.object(runner, "ssh_target", side_effect=lambda host: (host, 22)),
                mock.patch.object(runner, "read_pins_on_serial_hardware"),
                redirect_stderr(io.StringIO()) as errors,
            ):
                try:
                    status = runner.main(["--flash", "--write-flash", *options])
                except SystemExit as exc:
                    status = exc.code
                program.assert_not_called()
                self.assertEqual(status, 2)
                self.assertIn(message, errors.getvalue())

        with (
            mock.patch.object(runner, "flash_bitstream") as program,
            mock.patch.object(runner, "read_pins_on_serial_hardware", return_value={}) as read_pins,
            mock.patch.object(runner, "run_bench") as bench,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(runner.main(["--flash", "--read-pins", "--port", board_a]), 0)
            self.assertEqual([call.kwargs["endpoint"] for call in program.call_args_list], [board_a])
            read_pins.assert_called_once_with(board_a, runner.DEFAULT_BAUD)
            program.reset_mock()
            self.assertEqual(runner.main(["--flash", "--bench", "identify", "--port", board_a, "--port-b", board_b]), 0)
            self.assertEqual([call.kwargs["endpoint"] for call in program.call_args_list], [board_a, board_b])
            self.assertEqual(bench.call_args.args[1:], (board_a, board_b))

    def test_ssh_programmer_aliases_rejected_before_any_write(self) -> None:
        a, b, c, alias = [f"ssh://pi@{host}/dev/ttyUSB0" for host in ("rig", "b", "c", "alias")]

        def config(command, **kwargs):
            self.assertEqual(command[:2], ["ssh", "-G"])
            host = command[-1].split("@")[-1]
            return f"hostname {'rig' if host == 'alias' else host}\nport 2222\n"

        for options in (["--port", a, "--port-b", alias], ["--pair", f"{a},{b}", "--pair", f"{c},{alias}"]):
            with (
                self.subTest(options=options),
                mock.patch("icepi_ssh.subprocess.check_output", side_effect=config),
                mock.patch.object(runner, "flash_bitstream") as program,
                redirect_stderr(io.StringIO()) as errors,
                self.assertRaises(SystemExit) as failure,
            ):
                runner.main(["--flash", "--write-flash", "--bench", "can-handshake", *options])
            self.assertEqual(failure.exception.code, 2)
            self.assertIn("separate boards", errors.getvalue())
            program.assert_not_called()

    def test_serial_only_checks_effective_uart_before_dispatch(self) -> None:
        a = "ssh://pi@rig/dev/ttyUSB0"
        alias = "ssh://other@alias/dev/ttyUSB0"
        b = "ssh://b/dev/ttyUSB0"
        c = "ssh://c/dev/ttyUSB0"

        def config(command, **kwargs):
            host = command[-1].split("@")[-1]
            name = "RIG." if host in ("alias", "alternate") else host
            port = 22 if host == "alternate" else 2222
            return f"hostname {name}\nport {port}\n"

        with (
            mock.patch("icepi_ssh.subprocess.check_output", side_effect=config),
            mock.patch.object(runner, "run_bench") as bench,
            mock.patch("icepi_pairs.run_pairs") as pairs,
            redirect_stderr(io.StringIO()) as errors,
        ):
            for options in (["--bench", "identify", "--port", a, "--port-b", alias],
                            ["--bench", "smoke", "--pair", f"{a},{b}", "--pair", f"{c},{alias}"]):
                with self.subTest(options=options), self.assertRaises(SystemExit) as failure:
                    runner.main(options)
                self.assertEqual(failure.exception.code, 2)
                self.assertIn("separate boards", errors.getvalue())
                bench.assert_not_called()
                pairs.assert_not_called()

            for other in (alias.replace("USB0", "USB1"), "ssh://pi@alternate/dev/ttyUSB0"):
                self.assertEqual(runner.main(["--bench", "identify", "--port", a, "--port-b", other]), 0)
                self.assertEqual(bench.call_args.args[1:], (a, other))

    def test_missing_ssh_config_prevents_programming(self) -> None:
        with (
            mock.patch("icepi_ssh.subprocess.check_output", return_value="port 22\n"),
            mock.patch.object(runner, "flash_bitstream") as program,
            redirect_stderr(io.StringIO()) as errors,
            self.assertRaises(SystemExit) as failure,
        ):
            runner.main(["--flash", "--bench", "can-handshake", "--pair",
                         "ssh://a/dev/ttyUSB0,ssh://b/dev/ttyUSB0"])
        self.assertEqual(failure.exception.code, 2)
        self.assertIn("cannot resolve SSH target", errors.getvalue())
        program.assert_not_called()

    def test_failed_second_phase_keeps_verified_first_phase(self) -> None:
        for bench, first, second, grade, calls in (
            ("can-handshake", "solo_no_ack", "connected_ack",
             {"protocol": "can_2a", "uo_status": "0x61", "data": ["0x11", "0x1f", "0x22"]}, 1),
            ("identify", "uart_slot", "can_flash_boot_slot",
             {"protocol": "uart_tx", "frames": ["0x5a", "0xa5"]}, 2),
        ):
            with (
                self.subTest(bench=bench),
                tempfile.TemporaryDirectory() as tmp,
                mock.patch.object(runner, "soft_reset_serial_hardware"),
                mock.patch.object(runner, "run_on_serial_hardware", side_effect=[None] * calls + [EOFError("arming B")]),
                mock.patch.object(runner, "grade_trace", return_value=grade),
                mock.patch.object(runner, "read_pins_on_serial_hardware", return_value={"uo_out": 0xa5, "uio_out": 0}),
            ):
                stem = Path(tmp) / "partial"
                pair_ports = f"{self.local_uart()},{self.local_uart()}"
                self.assertEqual(runner.main(["--bench", bench, "--pair", pair_ports, "--repeat", "2",
                                              "--evidence-out", str(stem)]), 1)
                _, transfer, summary = map(json.loads, stem.with_suffix(".jsonl").read_text().splitlines())
                self.assertFalse(summary["pass"])
                self.assertEqual(transfer["phase"], first)
                self.assertEqual(transfer["evidence"]["grade"], grade)
                self.assertEqual(summary["verified_frames"], calls)
                pair = summary["pairs"][0]
                self.assertEqual(pair["completed"], 0)
                self.assertEqual(pair["failure"], {"iteration": 1, "phase": second, "message": "arming B"})

    def test_pair_programming_once_per_board(self) -> None:
        endpoints = [f"ssh://pi@board{i}/dev/ttyUSB0" for i in range(4)]
        evidence = {"bench": "smoke", "pm_crc": "0x1234", "grade": {"protocol": "uart_tx", "frames": ["0xa5"]}}
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(runner, "flash_bitstream") as program,
            mock.patch.object(runner, "ssh_target", side_effect=lambda host: (host.split("@")[-1].lower(), 22)),
            mock.patch.object(runner, "run_bench", return_value=evidence),
        ):
            args = ["--flash", "--bench", "smoke", "--repeat", "2",
                    "--pair", ",".join(endpoints[:2]), "--pair", ",".join(endpoints[2:]),
                    "--evidence-out", str(Path(tmp) / "pairs")]
            self.assertEqual(runner.main(args), 0)
            self.assertCountEqual([call.kwargs["endpoint"] for call in program.call_args_list], endpoints)
            program.reset_mock()
            with self.assertRaises(SystemExit):
                runner.main(args + ["--sim-loopback"])
            with self.assertRaises(SystemExit):
                runner.main(args + ["--pair", "ssh://other@BOARD0/dev/ttyUSB0,ssh://pi@x/dev/ttyUSB0"])
            program.assert_not_called()

    def test_parallel_pair_rehearsal(self) -> None:
        if ALLOW_NO_IVERILOG and not shutil.which("iverilog"):
            self.skipTest("iverilog not installed")
        with tempfile.TemporaryDirectory() as tmp:
            stem = Path(tmp) / "pairs"
            rc = runner.main([
                "--bench", "smoke", "--sim-loopback", "--repeat", "2",
                "--pair", "a,b", "--pair", "c,d", "--evidence-out", str(stem),
            ])
            self.assertEqual(rc, 0)
            records = [json.loads(line) for line in stem.with_suffix(".jsonl").read_text().splitlines()]
            summary = json.loads(stem.with_suffix(".json").read_text())
            import check_run_log

            validated = check_run_log.check_log(records, publish=True)
            self.assertTrue(validated.ok, validated.errors)
            self.assertEqual(records[-1], summary)
            self.assertEqual(summary["verified_frames"], 8)
            self.assertEqual(summary["error_count"], 0)
            self.assertGreater(summary["frames_per_second"], 0)
            for pair_id in ("pair-1", "pair-2"):
                runs = [r for r in records if r.get("pair_id") == pair_id]
                self.assertEqual([r["iteration"] for r in runs], [1, 2])
                self.assertTrue(all(r["pass"] and r["platform"] == "fpga_rtl_sim_rehearsal" for r in runs))
                self.assertIn(pair_id, stem.with_suffix(".md").read_text())

    def test_turnkey_bench_commands_rehearsed_in_iverilog(self) -> None:
        has_iverilog = bool(
            shutil.which("iverilog") or Path("/opt/homebrew/bin/iverilog").exists()
        )
        if not has_iverilog and ALLOW_NO_IVERILOG:
            self.skipTest("iverilog not installed in this tool-light environment")

        with tempfile.TemporaryDirectory(prefix="icepi_bench_rehearsal_") as tmp:
            tmp_dir = Path(tmp)
            for mode in ("smoke", "can-handshake", "identify"):
                ev_base = tmp_dir / mode
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = runner.main([
                        "--bench",
                        mode,
                        "--sim-loopback",
                        "--evidence-out",
                        str(ev_base),
                    ])
                out_text = buf.getvalue()
                self.assertEqual(rc, 0, f"--bench {mode} failed:\n{out_text}")
                self.assertIn("PASS", out_text, f"--bench {mode} did not print PASS:\n{out_text}")

                json_path = tmp_dir / f"{mode}.json"
                md_path = tmp_dir / f"{mode}.md"
                self.assertTrue(json_path.exists(), f"missing {json_path}")
                self.assertTrue(md_path.exists(), f"missing {md_path}")

                ev = json.loads(json_path.read_text(encoding="utf-8"))
                self.assertTrue(ev["pass"])
                self.assertEqual(ev["bench"], mode)
                self.assertEqual(ev["platform"], "fpga_rtl_sim_rehearsal")
                self.assertFalse(ev["is_silicon"])
                self.assertFalse(ev["is_physical_fpga_run"])

                if mode == "can-handshake":
                    self.assertEqual(ev["solo_no_ack"]["board_a_status"], "0x61")
                    self.assertEqual(ev["connected_ack"]["board_a_status"], "0x41")
                    self.assertEqual(ev["connected_ack"]["board_b_status"], "0xc1")
                elif mode == "identify":
                    self.assertEqual(ev["uart_slot"]["board_b_rx_byte"], "0xa5")
                    self.assertEqual(ev["can_flash_boot_slot"]["board_a_status"], "0x41")
                    self.assertEqual(ev["can_flash_boot_slot"]["board_b_status"], "0xc1")
                    # the wrapper BRAM boots the 512-byte can_2a image, never the emulator layout (#984)
                    self.assertEqual(ev["flash_hardware"], "fpga_wrapper_dp16kd_0x03_spi_flash_bram")
                    self.assertEqual(ev["flash_image"]["bytes"], 512)
                    self.assertEqual(ev["flash_image"]["source"], "mkflash(firmware/build/can_2a.hex)")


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
