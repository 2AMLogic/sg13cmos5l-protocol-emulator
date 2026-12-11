#!/usr/bin/env python3
"""Host runner & reference-model waveform grader for the Icepi Zero ECP5 FPGA Twin.

Targets the DR 0027 4-engine concurrent `tt_um_2amlogic_protocol_emulator` top
synthesized onto the Icepi Zero (`LFE5U-25F-6BG256C`, 50.000 MHz native clock).

Supports three execution modes over the identical binary host-bridge UART protocol:

1. Flash / Load Bitstream (`--flash`):
     openFPGALoader -b icepi-zero build/icepi_zero.bit [--write-flash]

2. Live Single-Cable Hardware Bench (`--port /dev/cu.usbserial-* --program ... --grade ...`):
     Connects to the Icepi Zero's onboard FT231X USB-UART (`1,000,000` baud default),
     stages single-engine or multi-engine (`--bank1`, `--bank2`, `--bank3`) `.hex`
     firmware images into the 4x256x16 FPGA staging BRAM, pulses `rst_n` to shift
     all staged banks into `tt_um_2amlogic_protocol_emulator` via DR 0027's banked
     `ui_in[3:2]` protocol at 50 MHz, verifies each bank's hardware `PM_CRC` read
     back off `uo_out`, captures a cycle-exact 24-bit (`uo_out`, `uio_out`, `uio_oe`)
     RLE waveform trace into ECP5 `DP16KD` BRAM, streams the trace back over
     USB-UART, and grades the physical hardware waveform using
     `verification/reference_models/*.py`.

3. Full RTL Digital-Twin Loopback Simulation (`--sim-loopback`):
     Compiles and runs the exact synthesizable 4-engine `icepi_zero_top.v` +
     `host_bridge.v` + `sram_256x16_ecp5.v` + unmodified `rtl/protocol_engine_shim.v`
     + `tt_um_2amlogic_protocol_emulator.v` under `iverilog`/`vvp` over the real 8N1
     serial `usb_rx`/`usb_tx` wires at 1,000,000 baud @ 50 MHz — zero mocks, zero
     SRAM backdoors — and grades UART, SPI, I2C, USB-LS, WS2812, a concurrent
     2-engine (`Engine 0 + Engine 1`) bidirectional controller/target + mailbox
     loopback, and a negative-control `PM_CRC` mismatch abort end-to-end.
"""

from __future__ import annotations

import argparse
import binascii
import importlib
import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent

sys.path.insert(0, str(REPO_ROOT / "verification"))
from reference_models.i2c import check_transfer as check_i2c_transfer  # noqa: E402
from reference_models.spi import MODES as SPI_MODES, check_burst as check_spi_burst  # noqa: E402
from reference_models.uart import MAX_FRAME_DRIFT_PCT, UartDecoder  # noqa: E402
from reference_models.usb_ls import UsbLsReceiver  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402
from reference_models.ws2812 import Ws2812Decoder  # noqa: E402
from spi_mosi_timing import grade_mosi_timing, min_setup_hold_cycles  # noqa: E402


class CapturedPin:
    """Stdlib pin-trace container (`Signal` + per-edge core-clock cycle indices)."""

    def __init__(self, name: str, initial: int):
        self.signal = Signal(initial, name=name)
        self.transition_cycles: List[int] = []

    def observe(self, cycle: int, t_ns: float, value: int) -> None:
        if value != self.signal.current():
            self.signal.add(t_ns, value)
            self.transition_cycles.append(cycle)


CLK_PERIOD_NS = 20.0
F_CLK_HZ = 50_000_000.0
DEFAULT_BAUD = 1_000_000

SYNC_REQ = 0xA5
SYNC_RSP = 0x5A
CMD_PING = 0x01
CMD_SET_CFG = 0x02
CMD_STAGE_PROG = 0x10
CMD_STAGE_BANK = 0x11
CMD_EXEC = 0x20
CMD_READ_TRACE = 0x30
CMD_SOFT_RESET = 0x40

FLAG_SERIAL_LOAD = 0x01
FLAG_CHECK_CRC = 0x02
FLAG_RUN_CAPTURE = 0x04
FLAG_HOLD_RST_AFTER = 0x08

DEFAULT_CAPTURE_CYCLES: Dict[str, int] = {
    "uart_tx": 2200,
    "uart_115200": 9500,
    "uart_9600": 110000,
    "spi_mode0": 320,
    "spi_mode1": 320,
    "spi_mode2": 320,
    "spi_mode3": 320,
    "i2c_fast": 3200,
    "i2c_std": 12000,
    "ws2812": 62000,
    "dmx512": 18000,
    "usb_ls": 5200,
    "multi_engine_loopback": 3500,
}


# ===========================================================================
# Firmware `.hex` Loader & Single/Multi-Bank CRC-16/XMODEM Oracles
# ===========================================================================


def parse_hex_words(hex_path: Path) -> List[int]:
    """Read a firmware `.hex` image (one 16-bit hex word per non-comment line)."""
    words: List[int] = []
    for raw in hex_path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].split("//", 1)[0].strip()
        if not line:
            continue
        word = int(line, 16)
        if not 0 <= word <= 0xFFFF:
            raise ValueError(f"{hex_path}: word 0x{word:x} out of 16-bit range")
        words.append(word)
    if not words:
        raise ValueError(f"{hex_path}: empty firmware image")
    if len(words) > 256:
        raise ValueError(f"{hex_path}: {len(words)} words exceeds 256-word engine SRAM bank")
    return words


def compute_pm_crc(words: Sequence[int]) -> int:
    """CRC-16/XMODEM over big-endian 16-bit words (`rtl/protocol_program_memory.v`)."""
    payload = b"".join(w.to_bytes(2, "big") for w in words)
    return binascii.crc_hqx(payload, 0)


def compute_multibank_pm_crc(bank_words: Mapping[int, Sequence[int]]) -> int:
    """Fold per-bank `PM_CRC` values in ascending bank order (`host_bridge.v`).

    For a single non-empty bank, returns that bank's 16-bit `PM_CRC` unchanged.
    For >= 2 banks, folds each subsequent bank's big-endian 16-bit `PM_CRC`
    through CRC-16/XMODEM so a single 16-bit digest checks every loaded bank.
    """
    acc: Optional[int] = None
    for bank_id in sorted(bank_words):
        words = bank_words[bank_id]
        if not words:
            continue
        b_crc = compute_pm_crc(words)
        if acc is None:
            acc = b_crc
        else:
            acc = binascii.crc_hqx(b_crc.to_bytes(2, "big"), acc)
    if acc is None:
        raise ValueError("no non-empty bank words provided")
    return acc


# ===========================================================================
# Binary Host-Bridge Packet Codec & Waveform Reconstructor
# ===========================================================================


@dataclass
class RleRecord:
    run_cycles: int
    uio_oe: int
    uio_out: int
    uo_out: int

    @property
    def resolved_uio(self) -> int:
        """Pad-resolved `uio[7:0]` level under `PULLMODE=UP` when no external bench
        driver overrides the pin: `uio_oe[i]=1` drives `uio_out[i]`, else pulled high."""
        return (self.uio_out & self.uio_oe) | (~self.uio_oe & 0xFF)


@dataclass
class ExecResult:
    program_name: str
    word_count: int
    expected_crc: int
    staged_crc: int
    hw_crc: int
    status: int
    rle_records: List[RleRecord]
    loaded_banks: Tuple[int, ...] = (0,)

    @property
    def crc_match(self) -> bool:
        return bool(self.status & 0x01)

    @property
    def ran(self) -> bool:
        return bool(self.status & 0x02)

    @property
    def trace_overflow(self) -> bool:
        return bool(self.status & 0x04)

    @property
    def crc_aborted(self) -> bool:
        return bool(self.status & 0x08)

    @property
    def total_captured_cycles(self) -> int:
        return sum(r.run_cycles for r in self.rle_records)


class HostBridgeCodec:
    """Pure binary packet builder and parser for `fpga/icepi_zero/host_bridge.v`."""

    @staticmethod
    def encode_ping() -> bytes:
        return bytes([SYNC_REQ, CMD_PING])

    @staticmethod
    def decode_ping(rsp: bytes) -> Tuple[str, int, int]:
        if len(rsp) != 8 or rsp[0] != SYNC_RSP or rsp[1] != 0x81:
            raise ValueError(f"invalid PING response: {rsp.hex()}")
        magic = rsp[2:6].decode("ascii", errors="replace")
        if magic != "ICP2":
            raise ValueError(f"unexpected bridge magic {magic!r}")
        return magic, rsp[6], rsp[7]

    @staticmethod
    def encode_set_cfg(load_ui: int = 0x00, run_ui: int = 0x00, host_mask: int = 0xFF) -> bytes:
        return bytes([SYNC_REQ, CMD_SET_CFG, load_ui & 0xFF, run_ui & 0xFF, host_mask & 0xFF])

    @staticmethod
    def decode_set_cfg(rsp: bytes) -> Tuple[int, int, int]:
        if len(rsp) != 5 or rsp[0] != SYNC_RSP or rsp[1] != 0x82:
            raise ValueError(f"invalid SET_CFG response: {rsp.hex()}")
        return rsp[2], rsp[3], rsp[4]

    @staticmethod
    def encode_stage_prog(words: Sequence[int]) -> bytes:
        n = len(words)
        out = bytearray([SYNC_REQ, CMD_STAGE_PROG, (n >> 8) & 0xFF, n & 0xFF])
        for w in words:
            out.append((w >> 8) & 0xFF)
            out.append(w & 0xFF)
        return bytes(out)

    @staticmethod
    def decode_stage_prog(rsp: bytes) -> Tuple[int, int]:
        if len(rsp) != 6 or rsp[0] != SYNC_RSP or rsp[1] != 0x90:
            raise ValueError(f"invalid STAGE_PROG response: {rsp.hex()}")
        count = (rsp[2] << 8) | rsp[3]
        crc = (rsp[4] << 8) | rsp[5]
        return count, crc

    @staticmethod
    def encode_stage_bank(bank_id: int, words: Sequence[int], *, clear_others: bool = False) -> bytes:
        if not 0 <= bank_id <= 3:
            raise ValueError(f"bank_id {bank_id} out of range 0..3")
        n = len(words)
        bank_flags = (0x80 if clear_others else 0x00) | (bank_id & 0x03)
        out = bytearray([SYNC_REQ, CMD_STAGE_BANK, bank_flags, (n >> 8) & 0xFF, n & 0xFF])
        for w in words:
            out.append((w >> 8) & 0xFF)
            out.append(w & 0xFF)
        return bytes(out)

    @staticmethod
    def decode_stage_bank(rsp: bytes) -> Tuple[int, int, int]:
        if len(rsp) != 7 or rsp[0] != SYNC_RSP or rsp[1] != 0x91:
            raise ValueError(f"invalid STAGE_BANK response: {rsp.hex()}")
        bank_id = rsp[2]
        count = (rsp[3] << 8) | rsp[4]
        crc = (rsp[5] << 8) | rsp[6]
        return bank_id, count, crc

    @staticmethod
    def encode_exec(
        expected_crc: int,
        capture_cycles: int,
        *,
        serial_load: bool = True,
        check_crc: bool = True,
        run_capture: bool = True,
        hold_reset_after: bool = False,
    ) -> bytes:
        flags = (
            (FLAG_SERIAL_LOAD if serial_load else 0)
            | (FLAG_CHECK_CRC if check_crc else 0)
            | (FLAG_RUN_CAPTURE if run_capture else 0)
            | (FLAG_HOLD_RST_AFTER if hold_reset_after else 0)
        )
        return bytes([
            SYNC_REQ,
            CMD_EXEC,
            flags,
            (expected_crc >> 8) & 0xFF,
            expected_crc & 0xFF,
            (capture_cycles >> 24) & 0xFF,
            (capture_cycles >> 16) & 0xFF,
            (capture_cycles >> 8) & 0xFF,
            capture_cycles & 0xFF,
        ])

    @staticmethod
    def decode_exec(rsp: bytes) -> Tuple[int, int, int]:
        if len(rsp) != 7 or rsp[0] != SYNC_RSP or rsp[1] != 0xA0:
            raise ValueError(f"invalid EXEC response: {rsp.hex()}")
        status = rsp[2]
        hw_crc = (rsp[3] << 8) | rsp[4]
        rle_count = (rsp[5] << 8) | rsp[6]
        return status, hw_crc, rle_count

    @staticmethod
    def encode_read_trace(start: int = 0, count: int = 2048) -> bytes:
        return bytes([
            SYNC_REQ,
            CMD_READ_TRACE,
            (start >> 8) & 0xFF,
            start & 0xFF,
            (count >> 8) & 0xFF,
            count & 0xFF,
        ])

    @staticmethod
    def decode_read_trace(rsp: bytes) -> List[RleRecord]:
        if len(rsp) < 5 or rsp[0] != SYNC_RSP or rsp[1] != 0xB0:
            raise ValueError(f"invalid READ_TRACE header: {rsp[:4].hex()}")
        count = (rsp[2] << 8) | rsp[3]
        expected_len = 4 + 5 * count + 1
        if len(rsp) != expected_len:
            raise ValueError(
                f"READ_TRACE length mismatch: got {len(rsp)} bytes, expected {expected_len}"
            )
        cksum = 0
        for b in rsp[2:-1]:
            cksum ^= b
        if cksum != rsp[-1]:
            raise ValueError(
                f"READ_TRACE XOR checksum mismatch: computed 0x{cksum:02x}, packet 0x{rsp[-1]:02x}"
            )
        records: List[RleRecord] = []
        offset = 4
        for _ in range(count):
            run = (rsp[offset] << 8) | rsp[offset + 1]
            oe = rsp[offset + 2]
            out = rsp[offset + 3]
            uo = rsp[offset + 4]
            records.append(RleRecord(run, oe, out, uo))
            offset += 5
        return records


def reconstruct_captured_pins(
    records: Sequence[RleRecord],
    clk_period_ns: float = CLK_PERIOD_NS,
) -> Dict[str, CapturedPin]:
    """Reconstruct cycle-exact `CapturedPin` waveforms (`uo0..7`, `uio_out0..7`,
    `uio_oe0..7`, and pad-resolved `uio0..7`) from the FPGA's 40-bit RLE stream."""
    if not records:
        raise ValueError("cannot reconstruct waveforms from an empty RLE trace")

    first = records[0]
    pins: Dict[str, CapturedPin] = {}
    for bit in range(8):
        pins[f"uo{bit}"] = CapturedPin(f"uo_out[{bit}]", (first.uo_out >> bit) & 1)
        pins[f"uio_out{bit}"] = CapturedPin(f"uio_out[{bit}]", (first.uio_out >> bit) & 1)
        pins[f"uio_oe{bit}"] = CapturedPin(f"uio_oe[{bit}]", (first.uio_oe >> bit) & 1)
        pins[f"uio{bit}"] = CapturedPin(f"uio[{bit}]", (first.resolved_uio >> bit) & 1)

    cycle = 0
    for idx, rec in enumerate(records):
        if idx > 0:
            t_ns = cycle * clk_period_ns
            res_uio = rec.resolved_uio
            for bit in range(8):
                pins[f"uo{bit}"].observe(cycle, t_ns, (rec.uo_out >> bit) & 1)
                pins[f"uio_out{bit}"].observe(cycle, t_ns, (rec.uio_out >> bit) & 1)
                pins[f"uio_oe{bit}"].observe(cycle, t_ns, (rec.uio_oe >> bit) & 1)
                pins[f"uio{bit}"].observe(cycle, t_ns, (res_uio >> bit) & 1)
        cycle += rec.run_cycles

    return pins


def uo_byte_at_cycle(pins: Dict[str, CapturedPin], cycle: int) -> int:
    value = 0
    for bit in range(8):
        cap = pins[f"uo{bit}"]
        lvl = cap.signal.initial
        for (_t, v), c in zip(cap.signal.transitions, cap.transition_cycles):
            if c <= cycle:
                lvl = v
            else:
                break
        value |= lvl << bit
    return value


# ===========================================================================
# Independent Reference-Model Protocol Graders
# ===========================================================================


def grade_trace(protocol: str, exec_res: ExecResult) -> Dict[str, object]:
    """Grade an FPGA-captured RLE waveform trace using `verification/reference_models/*.py`."""
    if not exec_res.crc_match or exec_res.hw_crc != exec_res.expected_crc:
        raise AssertionError(
            f"[{protocol}] hardware PM_CRC mismatch: "
            f"hw=0x{exec_res.hw_crc:04x} != expected=0x{exec_res.expected_crc:04x}"
        )
    if not exec_res.ran:
        raise AssertionError(f"[{protocol}] DUT did not enter run_phase (status=0x{exec_res.status:02x})")
    if exec_res.trace_overflow:
        raise AssertionError(f"[{protocol}] RLE trace buffer overflowed")

    pins = reconstruct_captured_pins(exec_res.rle_records)

    if protocol in ("uart_tx", "uart_115200", "uart_9600"):
        baud = {"uart_tx": 1_000_000, "uart_115200": 115_200, "uart_9600": 9_600}[protocol]
        tx = pins["uo0"].signal
        decoder = UartDecoder(baud)
        reports = decoder.decode(tx)
        expected_bytes = [0x5A, 0xA5]
        decoded_bytes = [r.data for r in reports]
        if decoded_bytes != expected_bytes:
            raise AssertionError(
                f"[{protocol}] UART decoded {[hex(b) for b in decoded_bytes]}, expected {[hex(b) for b in expected_bytes]}"
            )
        for rep in reports:
            if not decoder.check_frame(rep):
                raise AssertionError(
                    f"[{protocol}] UART frame drift {rep.drift_pct:.3f}% exceeded {MAX_FRAME_DRIFT_PCT}%: {rep}"
                )
        return {
            "protocol": protocol,
            "pass": True,
            "baud": baud,
            "frames": [f"0x{r.data:02x}" for r in reports],
            "max_drift_pct": round(max(r.drift_pct for r in reports), 4),
        }

    if protocol in ("spi_mode0", "spi_mode1", "spi_mode2", "spi_mode3"):
        mode_num = int(protocol[-1])
        mode = SPI_MODES[mode_num]
        cs, mosi, miso, sclk = pins["uio0"], pins["uio1"], pins["uio2"], pins["uio3"]
        windows: List[Tuple[float, float, int, int]] = []
        fall: Optional[Tuple[float, int]] = None
        for (t, v), c in zip(cs.signal.transitions, cs.transition_cycles):
            if v == 0:
                fall = (t, c)
            elif v == 1 and fall is not None:
                windows.append((fall[0], t, fall[1], c))
                fall = None
        if len(windows) < 2:
            raise AssertionError(f"[{protocol}] expected 2 SPI CS-low bursts, saw {len(windows)}")

        burst_summaries = []
        for idx, (exp_mosi, per_bit, label) in enumerate(((0xA5, 4, "ceiling"), (0x3C, 10, "functional"))):
            tf, tr, _cf, _cr = windows[idx]
            rep = check_spi_burst(
                sclk.signal, mosi.signal, miso.signal, cs.signal, mode, F_CLK_HZ, t0=tf, t1=tr
            )
            if not rep.ok:
                raise AssertionError(f"[{protocol}] {label} burst failed spi.check_burst: {rep.violations}")
            if rep.mosi_bytes != [exp_mosi]:
                raise AssertionError(
                    f"[{protocol}] {label} MOSI decoded {rep.mosi_bytes!r}, expected [0x{exp_mosi:02x}]"
                )
            timing = grade_mosi_timing(sclk, mosi, mode, windows[idx], min_setup_hold_cycles(per_bit))
            if not timing.ok or timing.mosi_bytes != [exp_mosi]:
                raise AssertionError(
                    f"[{protocol}] {label} MOSI setup/hold failed: {timing.violations}"
                )
            burst_summaries.append({
                "burst": label,
                "mosi": f"0x{rep.mosi_bytes[0]:02x}",
                "miso": f"0x{rep.miso_bytes[0]:02x}",
                "sclk_period_ns": rep.sclk_period_ns,
            })

        echo_byte = uo_byte_at_cycle(pins, exec_res.total_captured_cycles - 1)
        expected_miso = int(burst_summaries[1]["miso"], 16)
        if echo_byte != expected_miso:
            raise AssertionError(
                f"[{protocol}] echoed RX byte on uo_out 0x{echo_byte:02x} != sampled MISO 0x{expected_miso:02x}"
            )
        return {
            "protocol": protocol,
            "pass": True,
            "mode": mode_num,
            "bursts": burst_summaries,
            "echo_uo_out": f"0x{echo_byte:02x}",
        }

    if protocol in ("i2c_fast", "i2c_std"):
        fast = protocol == "i2c_fast"
        scl = pins["uio2"].signal
        sda = pins["uio3"].signal
        rep = check_i2c_transfer(scl, sda, fast_mode=fast)
        if not rep.ok:
            raise AssertionError(f"[{protocol}] I2C UM10204 Table 10 violation(s): {rep.violations}")
        if rep.address != 0x50 or bool(rep.read_bit):
            raise AssertionError(f"[{protocol}] unexpected I2C address/rw in {rep}")
        return {
            "protocol": protocol,
            "pass": True,
            "address": f"0x{rep.address:02x}W",
            "data_bytes": [f"0x{b:02x}" for b in rep.data_bytes],
            "acks": rep.acks,
            "measurements_ns": {k: round(v, 2) for k, v in rep.measurements.items()},
        }

    if protocol == "ws2812":
        din = pins["uo7"].signal
        t_end = (exec_res.total_captured_cycles - 1) * CLK_PERIOD_NS
        dec = Ws2812Decoder().decode(din, 0.0, t_end)
        if dec.violations:
            raise AssertionError(f"[ws2812] timing violations: {dec.violations[:5]}")
        if len(dec.latched_frames) < 1:
            raise AssertionError("[ws2812] no latched WS2812B frame captured")
        px = dec.latched_frames[0].pixels()
        if len(px) != 8:
            raise AssertionError(f"[ws2812] expected 8 pixels, decoded {len(px)}")
        return {
            "protocol": protocol,
            "pass": True,
            "latched_frames": len(dec.latched_frames),
            "pixels_per_frame": len(px),
        }

    if protocol == "usb_ls":
        # Expand RLE records into `[(cycle, dp, dm), ...]` (`USB_DP = uo_out[0]`, `USB_DM = uo_out[1]`)
        # and grade directly with `verification/reference_models/usb_ls.py` (`UsbLsReceiver`).
        samples: List[Tuple[int, int, int]] = []
        cyc = 0
        for rec in exec_res.rle_records:
            if rec.uio_oe != 0:
                raise AssertionError(f"[usb_ls] unexpected uio_oe=0x{rec.uio_oe:02x}")
            dp = rec.uo_out & 1
            dm = (rec.uo_out >> 1) & 1
            for _ in range(rec.run_cycles):
                samples.append((cyc, dp, dm))
                cyc += 1
        res = UsbLsReceiver().decode(samples)
        if res.violations:
            raise AssertionError(f"[usb_ls] reference model violations: {res.violations}")
        if len(res.packets) != 2:
            raise AssertionError(f"[usb_ls] expected 2 packets (SETUP + DATA0), got {len(res.packets)}")
        tok, dat = res.packets
        if (tok.pid, tok.pid_name, tok.crc_ok) != (0x2D, "SETUP", True):
            raise AssertionError(f"[usb_ls] bad SETUP token packet: {tok}")
        if (dat.pid, dat.pid_name, dat.crc_ok) != (0xC3, "DATA0", True):
            raise AssertionError(f"[usb_ls] bad DATA0 payload packet: {dat}")
        return {
            "protocol": "usb_ls",
            "pass": True,
            "packets": [
                {"pid": tok.pid_name, "addr": f"0x{tok.addr:02x}", "endp": tok.endp, "crc5": f"0x{tok.crc:02x}"},
                {"pid": dat.pid_name, "bytes": len(dat.data), "crc16": f"0x{dat.crc:04x}"},
            ],
        }

    if protocol == "multi_engine_loopback":
        # Concurrent 2-engine DR 0027 controller + target loopback (`Engine 0` + `Engine 1`):
        #   - Engine 0 (`PIN_UO_MASK = 0x7F`, `PIN_UIO_MASK = 0x03`):
        #       * `uio[0]` push-pull 1.25 Mbaud 8N1 UART TX (40 cycles/bit)
        #       * `uio[1]` DR 0020 glitch-free open-drain frame envelope
        #       * `uo_out[6:0]` mailbox-verified round-trip badge `[0x00, 0x01, 0x02, 0x03, 0x04, 0x44]`
        #   - Engine 1 (`PIN_UO_MASK = 0x80`, `PIN_UIO_MASK = 0x00`):
        #       * concurrently samples physical `uio_io[1:0]` pads, toggles `uo_out[7]` 4 times,
        #         and returns `(decoded_byte ^ 0x5A)` to Engine 0 over 1-cycle `MBOX_DATA`.
        for rec in exec_res.rle_records:
            if (rec.uio_oe & rec.uio_out & 0x02) != 0:
                raise AssertionError("DR 0020 open-drain uio[1] illegally drove pad high")

        uart_dec = UartDecoder(1_250_000)  # 40 cycles/bit @ 50 MHz = 1,250,000 baud
        frames = uart_dec.decode(pins["uio0"].signal)
        expected_tx = [0xA5, 0x3C, 0x96, 0x0F]
        got_tx = [f.data for f in frames]
        if got_tx != expected_tx:
            raise AssertionError(
                f"[multi_engine_loopback] uio[0] UART decoded {[hex(x) for x in got_tx]}, "
                f"expected {[hex(x) for x in expected_tx]}"
            )
        for rep in frames:
            if not uart_dec.check_frame(rep):
                raise AssertionError(f"[multi_engine_loopback] frame drift failed: {rep}")

        eng1_toggles = len(pins["uo7"].transition_cycles)
        if eng1_toggles != 4:
            raise AssertionError(
                f"[multi_engine_loopback] expected 4 Engine 1 status toggles on uo_out[7], got {eng1_toggles}"
            )

        eng0_progress: List[int] = []
        for rec in exec_res.rle_records:
            low7 = rec.uo_out & 0x7F
            if not eng0_progress or eng0_progress[-1] != low7:
                eng0_progress.append(low7)
        if eng0_progress != [0x00, 0x01, 0x02, 0x03, 0x04, 0x44]:
            raise AssertionError(
                f"[multi_engine_loopback] unexpected Engine 0 mailbox round-trip progress "
                f"{[hex(x) for x in eng0_progress]}"
            )
        return {
            "protocol": "multi_engine_loopback",
            "pass": True,
            "loaded_banks": list(exec_res.loaded_banks),
            "uio0_uart_frames": [f"0x{x:02x}" for x in got_tx],
            "max_drift_pct": round(max(f.drift_pct for f in frames), 4),
            "eng1_uo7_toggles": eng1_toggles,
            "eng0_mbox_progress": [f"0x{x:02x}" for x in eng0_progress],
        }

    if protocol == "dmx512":
        dmx_mod = importlib.import_module("reference_models.dmx512")
        rep = dmx_mod.Dmx512Decoder().decode(pins["uo0"].signal)
        if getattr(rep, "violations", None):
            raise AssertionError(f"[dmx512] violations: {rep.violations}")
        return {"protocol": protocol, "pass": True}

    raise ValueError(f"unsupported --grade protocol {protocol!r}")


# ===========================================================================
# Live Hardware USB-UART Runner (`--port`) & OpenFPGALoader Flash (`--flash`)
# ===========================================================================


def detect_openfpgaloader_board(loader_bin: str) -> str:
    proc = subprocess.run(
        [loader_bin, "--list-boards"], capture_output=True, text=True, check=False
    )
    if "icepi-zero" in proc.stdout:
        return "icepi-zero"
    return "icepi_zero"


def flash_bitstream(bitstream: Path, write_flash: bool = False) -> None:
    if not bitstream.exists():
        raise FileNotFoundError(
            f"bitstream not found at {bitstream}; run ./fpga/icepi_zero/build.sh first"
        )
    loader = shutil.which("openFPGALoader") or "/opt/homebrew/bin/openFPGALoader"
    if not Path(loader).exists():
        raise FileNotFoundError("openFPGALoader not found on PATH")
    board = detect_openfpgaloader_board(loader)
    cmd = [loader, "-b", board, str(bitstream)]
    if write_flash:
        cmd.append("--write-flash")
    print(f"==> Running: {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, check=True)


def run_on_serial_hardware(
    port: str,
    baud: int,
    bank_hex_paths: Mapping[int, Path],
    capture_cycles: int,
    run_ui: int = 0x00,
    host_mask: int = 0xFF,
) -> ExecResult:
    try:
        import serial  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "pyserial is required for --port live hardware access (`pip install pyserial`)"
        ) from exc

    bank_words = {b: parse_hex_words(p) for b, p in sorted(bank_hex_paths.items())}
    exp_crc = compute_multibank_pm_crc(bank_words)

    with serial.Serial(port=port, baudrate=baud, timeout=3.0) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()

        ser.write(HostBridgeCodec.encode_ping())
        HostBridgeCodec.decode_ping(ser.read(8))

        ser.write(HostBridgeCodec.encode_set_cfg(0x00, run_ui, host_mask))
        HostBridgeCodec.decode_set_cfg(ser.read(5))

        for idx, (bank_id, words) in enumerate(sorted(bank_words.items())):
            b_crc = compute_pm_crc(words)
            ser.write(HostBridgeCodec.encode_stage_bank(bank_id, words, clear_others=(idx == 0)))
            rbank, cnt, staged_crc = HostBridgeCodec.decode_stage_bank(ser.read(7))
            if rbank != bank_id or cnt != len(words) or staged_crc != b_crc:
                raise RuntimeError(
                    f"staging BRAM bank {bank_id} CRC mismatch over UART: "
                    f"count={cnt}/{len(words)}, crc=0x{staged_crc:04x}/0x{b_crc:04x}"
                )

        ser.write(HostBridgeCodec.encode_exec(exp_crc, capture_cycles))
        status, hw_crc, rle_cnt = HostBridgeCodec.decode_exec(ser.read(7))

        ser.write(HostBridgeCodec.encode_read_trace(0, rle_cnt))
        hdr = ser.read(4)
        if len(hdr) != 4:
            raise RuntimeError("timeout reading READ_TRACE header")
        eff_cnt = (hdr[2] << 8) | hdr[3]
        body = ser.read(5 * eff_cnt + 1)
        records = HostBridgeCodec.decode_read_trace(hdr + body)

    names = "+".join(f"b{b}:{p.name}" for b, p in sorted(bank_hex_paths.items()))
    return ExecResult(
        program_name=names,
        word_count=sum(len(w) for w in bank_words.values()),
        expected_crc=exp_crc,
        staged_crc=exp_crc,
        hw_crc=hw_crc,
        status=status,
        rle_records=records,
        loaded_banks=tuple(sorted(bank_words.keys())),
    )


# ===========================================================================
# `iverilog` Digital-Twin Serial UART Loopback Runner (`--sim-loopback`)
# ===========================================================================


def find_sim_tool(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for prefix in ("/opt/homebrew/bin", str(Path.home() / "pdks" / "tools" / "oss-cad-suite" / "bin")):
        candidate = Path(prefix) / name
        if candidate.exists():
            return str(candidate)
    raise FileNotFoundError(f"required simulator '{name}' not found on PATH")


@dataclass
class SimJob:
    label: str
    protocol: Optional[str]
    capture_cycles: int
    hex_path: Optional[Path] = None
    bank_programs: Optional[Dict[int, Path]] = None
    corrupt_expected_crc: bool = False

    def resolved_banks(self) -> Dict[int, Path]:
        if self.bank_programs is not None:
            return dict(sorted(self.bank_programs.items()))
        if self.hex_path is not None:
            return {0: self.hex_path}
        raise ValueError(f"SimJob({self.label!r}) requires hex_path or bank_programs")


def run_iverilog_loopback(jobs: Optional[Sequence[SimJob]] = None) -> Dict[str, object]:
    """Compile the 4-engine `icepi_zero_top` + `sram_256x16_ecp5` + `protocol_engine_shim`
    + `tt_um_2amlogic_protocol_emulator` under `iverilog` and execute a multi-program
    (single-engine + multi-engine) UART host-bridge session over `usb_rx`/`usb_tx`."""
    iverilog = find_sim_tool("iverilog")
    vvp = find_sim_tool("vvp")

    loop_dir = REPO_ROOT / "verification" / "cocotb" / "multi_engine_loopback"
    if jobs is None:
        jobs = [
            SimJob(
                label="uart_tx_1mbaud",
                hex_path=REPO_ROOT / "firmware" / "build" / "uart_tx.hex",
                protocol="uart_tx",
                capture_cycles=DEFAULT_CAPTURE_CYCLES["uart_tx"],
            ),
            SimJob(
                label="spi_mode0_full",
                hex_path=REPO_ROOT / "firmware" / "build" / "spi_mode0.hex",
                protocol="spi_mode0",
                capture_cycles=DEFAULT_CAPTURE_CYCLES["spi_mode0"],
            ),
            SimJob(
                label="i2c_fast_400khz",
                hex_path=REPO_ROOT / "firmware" / "build" / "i2c_fast.hex",
                protocol="i2c_fast",
                capture_cycles=DEFAULT_CAPTURE_CYCLES["i2c_fast"],
            ),
            SimJob(
                label="usb_ls_setup_data0",
                hex_path=REPO_ROOT / "firmware" / "build" / "usb_ls_tx.hex",
                protocol="usb_ls",
                capture_cycles=DEFAULT_CAPTURE_CYCLES["usb_ls"],
            ),
            SimJob(
                label="multi_engine_eng0_eng1_loopback",
                bank_programs={
                    0: loop_dir / "eng0_bidir_controller.hex",
                    1: loop_dir / "eng1_bidir_target.hex",
                },
                protocol="multi_engine_loopback",
                capture_cycles=DEFAULT_CAPTURE_CYCLES["multi_engine_loopback"],
            ),
            SimJob(
                label="ws2812_8px",
                hex_path=REPO_ROOT / "firmware" / "build" / "ws2812.hex",
                protocol="ws2812",
                capture_cycles=62000,
            ),
            SimJob(
                label="negative_crc_abort",
                hex_path=REPO_ROOT / "firmware" / "build" / "demo_roundtrip.hex",
                protocol=None,
                capture_cycles=64,
                corrupt_expected_crc=True,
            ),
        ]

    verilog_sources = [
        SCRIPT_DIR / "icepi_zero_top.v",
        SCRIPT_DIR / "host_bridge.v",
        SCRIPT_DIR / "sram_256x16_ecp5.v",
        REPO_ROOT / "rtl" / "protocol_boot_rom.v",
        REPO_ROOT / "rtl" / "protocol_core.v",
        REPO_ROOT / "rtl" / "protocol_engine_shim.v",
        REPO_ROOT / "rtl" / "protocol_program_memory.v",
        REPO_ROOT / "src" / "tt_um_2amlogic_protocol_emulator.v",
        SCRIPT_DIR / "tb_icepi_zero_loopback.v",
    ]

    with tempfile.TemporaryDirectory(prefix="icepi_zero_sim_") as tmp:
        tmp_dir = Path(tmp)
        vvp_bin = tmp_dir / "icepi_zero_loopback.vvp"
        script_file = tmp_dir / "uart_script.txt"
        resp_file = tmp_dir / "uart_resp.txt"

        subprocess.run(
            [iverilog, "-g2012", "-Wall", "-s", "tb_icepi_zero_loopback", "-o", str(vvp_bin)]
            + [str(s) for s in verilog_sources],
            check=True,
        )

        script_lines: List[str] = []

        def emit_tx(pkt: bytes) -> None:
            for b in pkt:
                script_lines.append(f"T {b:02x}")

        emit_tx(HostBridgeCodec.encode_ping())
        script_lines.append("R 8")
        emit_tx(HostBridgeCodec.encode_set_cfg(0x00, 0x00, 0xFF))
        script_lines.append("R 5")

        job_specs = []
        for job in jobs:
            banks_map = job.resolved_banks()
            bank_words = {b: parse_hex_words(p) for b, p in banks_map.items()}
            true_crc = compute_multibank_pm_crc(bank_words)
            sent_exp_crc = (true_crc ^ 0xFFFF) if job.corrupt_expected_crc else true_crc

            use_bank_cmd = list(bank_words.keys()) != [0]
            if not use_bank_cmd:
                emit_tx(HostBridgeCodec.encode_stage_prog(bank_words[0]))
                script_lines.append("R 6")
            else:
                for idx, (bank_id, words) in enumerate(bank_words.items()):
                    emit_tx(HostBridgeCodec.encode_stage_bank(bank_id, words, clear_others=(idx == 0)))
                    script_lines.append("R 7")

            emit_tx(
                HostBridgeCodec.encode_exec(
                    sent_exp_crc,
                    job.capture_cycles,
                    serial_load=True,
                    check_crc=True,
                    run_capture=True,
                )
            )
            script_lines.append("R 7")

            if not job.corrupt_expected_crc:
                emit_tx(HostBridgeCodec.encode_read_trace(0, 2048))
                script_lines.append("X")

            job_specs.append((job, banks_map, bank_words, use_bank_cmd, true_crc, sent_exp_crc))

        script_file.write_text("\n".join(script_lines) + "\n", encoding="utf-8")

        subprocess.run(
            [vvp, str(vvp_bin), f"+SCRIPT={script_file}", f"+RESP={resp_file}"],
            check=True,
        )

        raw_lines = resp_file.read_text(encoding="utf-8").splitlines()

    rx_bytes = bytearray()
    pad_comment = ""
    for ln in raw_lines:
        ln = ln.strip()
        if not ln:
            continue
        if ln.startswith("#"):
            pad_comment = ln
        else:
            rx_bytes.append(int(ln, 16))

    cursor = 0

    def take(n: int) -> bytes:
        nonlocal cursor
        if cursor + n > len(rx_bytes):
            raise RuntimeError(f"UART response truncated: needed {n} bytes at {cursor}, total {len(rx_bytes)}")
        chunk = bytes(rx_bytes[cursor : cursor + n])
        cursor += n
        return chunk

    magic, ver, _st = HostBridgeCodec.decode_ping(take(8))
    cfg_tuple = HostBridgeCodec.decode_set_cfg(take(5))
    if cfg_tuple != (0x00, 0x00, 0xFF):
        raise AssertionError(f"SET_CFG echo mismatch: {cfg_tuple}")

    results = []
    for job, banks_map, bank_words, use_bank_cmd, true_crc, sent_exp_crc in job_specs:
        if not use_bank_cmd:
            staged_cnt, staged_crc = HostBridgeCodec.decode_stage_prog(take(6))
            if staged_cnt != len(bank_words[0]) or staged_crc != true_crc:
                raise AssertionError(
                    f"[{job.label}] STAGE_PROG mismatch: cnt={staged_cnt}/{len(bank_words[0])}, "
                    f"crc=0x{staged_crc:04x}/0x{true_crc:04x}"
                )
        else:
            for bank_id, words in bank_words.items():
                b_exp_crc = compute_pm_crc(words)
                rbank, staged_cnt, staged_crc = HostBridgeCodec.decode_stage_bank(take(7))
                if rbank != bank_id or staged_cnt != len(words) or staged_crc != b_exp_crc:
                    raise AssertionError(
                        f"[{job.label}] STAGE_BANK[{bank_id}] mismatch: bank={rbank}, "
                        f"cnt={staged_cnt}/{len(words)}, crc=0x{staged_crc:04x}/0x{b_exp_crc:04x}"
                    )

        status, hw_crc, rle_cnt = HostBridgeCodec.decode_exec(take(7))
        if hw_crc != true_crc:
            raise AssertionError(
                f"[{job.label}] DUT uo_out PM_CRC readback 0x{hw_crc:04x} != 0x{true_crc:04x}"
            )

        if job.corrupt_expected_crc:
            if not (status & 0x08) or (status & 0x02) or rle_cnt != 0:
                raise AssertionError(
                    f"[{job.label}] negative CRC control failed to abort run_phase: "
                    f"status=0x{status:02x}, rle_cnt={rle_cnt}"
                )
            results.append({
                "job": job.label,
                "negative_control": True,
                "hw_crc": f"0x{hw_crc:04x}",
                "sent_bad_crc": f"0x{sent_exp_crc:04x}",
                "aborted_before_run": True,
                "pass": True,
            })
            continue

        hdr = take(4)
        eff_cnt = (hdr[2] << 8) | hdr[3]
        if eff_cnt != rle_cnt:
            raise AssertionError(f"[{job.label}] RLE count mismatch: {eff_cnt} vs {rle_cnt}")
        body = take(5 * eff_cnt + 1)
        records = HostBridgeCodec.decode_read_trace(hdr + body)

        prog_label = "+".join(
            p.name if len(banks_map) == 1 else f"b{b}:{p.name}"
            for b, p in banks_map.items()
        )
        total_words = sum(len(w) for w in bank_words.values())
        exec_res = ExecResult(
            program_name=prog_label,
            word_count=total_words,
            expected_crc=true_crc,
            staged_crc=true_crc,
            hw_crc=hw_crc,
            status=status,
            rle_records=records,
            loaded_banks=tuple(bank_words.keys()),
        )
        verdict = grade_trace(job.protocol, exec_res) if job.protocol else {"pass": True}
        results.append({
            "job": job.label,
            "program": prog_label,
            "banks": list(bank_words.keys()),
            "words": total_words,
            "pm_crc": f"0x{hw_crc:04x}",
            "rle_records": len(records),
            "captured_cycles": exec_res.total_captured_cycles,
            "grade": verdict,
        })

    if cursor != len(rx_bytes):
        raise AssertionError(f"unconsumed trailing UART bytes: {len(rx_bytes) - cursor}")

    if "uo=0 " in pad_comment or "uio=0 " in pad_comment or "run=0 " in pad_comment:
        raise AssertionError(f"40-pin GPIO header outputs did not toggle during loopback: {pad_comment}")

    return {
        "mode": "sim-loopback",
        "bridge_magic": magic,
        "bridge_version": ver,
        "gpio_header_monitor": pad_comment,
        "results": results,
        "all_passed": True,
    }


# ===========================================================================
# CLI Entrypoint
# ===========================================================================


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--flash",
        action="store_true",
        help="program build/icepi_zero.bit onto a connected Icepi Zero via openFPGALoader",
    )
    ap.add_argument(
        "--write-flash",
        action="store_true",
        help="with --flash, write persistently to the onboard SPI flash",
    )
    ap.add_argument(
        "--bitstream",
        type=Path,
        default=SCRIPT_DIR / "build" / "icepi_zero.bit",
        help="path to ECP5 bitstream (default: fpga/icepi_zero/build/icepi_zero.bit)",
    )
    ap.add_argument(
        "--port",
        help="serial device for single-cable USB-UART execution (e.g. /dev/cu.usbserial-*)",
    )
    ap.add_argument(
        "--baud",
        type=int,
        default=DEFAULT_BAUD,
        help=f"USB-UART baud rate (default: {DEFAULT_BAUD})",
    )
    ap.add_argument(
        "--program",
        type=Path,
        help="Engine 0 (bank 0) firmware .hex file to load and execute",
    )
    ap.add_argument("--bank1", type=Path, help="optional Engine 1 (bank 1) firmware .hex file")
    ap.add_argument("--bank2", type=Path, help="optional Engine 2 (bank 2) firmware .hex file")
    ap.add_argument("--bank3", type=Path, help="optional Engine 3 (bank 3) firmware .hex file")
    ap.add_argument(
        "--grade",
        choices=sorted(DEFAULT_CAPTURE_CYCLES.keys()),
        help="grade captured hardware waveform against verification/reference_models/",
    )
    ap.add_argument(
        "--cycles",
        type=int,
        default=None,
        help="override capture duration in 50 MHz core cycles",
    )
    ap.add_argument(
        "--strap",
        type=int,
        choices=(0, 1, 2, 3),
        default=0,
        help="ui_in[6:5] boot strap value driven during run_phase (0..3)",
    )
    ap.add_argument(
        "--sim-loopback",
        action="store_true",
        help="run full end-to-end iverilog UART loopback + reference-model grading",
    )
    args = ap.parse_args(argv)

    if not (args.flash or args.port or args.sim_loopback):
        ap.error("specify at least one action: --sim-loopback, --flash, or --port <dev>")

    if args.flash:
        flash_bitstream(args.bitstream, write_flash=args.write_flash)

    bank_map: Dict[int, Path] = {}
    if args.program:
        bank_map[0] = args.program
    if args.bank1:
        bank_map[1] = args.bank1
    if args.bank2:
        bank_map[2] = args.bank2
    if args.bank3:
        bank_map[3] = args.bank3

    if args.sim_loopback:
        if bank_map:
            proto = args.grade
            cap = args.cycles or (DEFAULT_CAPTURE_CYCLES[proto] if proto else 4096)
            summary = run_iverilog_loopback([
                SimJob(
                    label="+".join(p.stem for p in bank_map.values()),
                    bank_programs=bank_map,
                    protocol=proto,
                    capture_cycles=cap,
                )
            ])
        else:
            summary = run_iverilog_loopback()
        print(json.dumps(summary, indent=2))

    if args.port:
        if not bank_map:
            ap.error("--port requires --program <firmware.hex> (and optional --bank1..3)")
        cap = args.cycles or (
            DEFAULT_CAPTURE_CYCLES[args.grade] if args.grade else 4096
        )
        run_ui = (args.strap & 0x03) << 5
        exec_res = run_on_serial_hardware(
            port=args.port,
            baud=args.baud,
            bank_hex_paths=bank_map,
            capture_cycles=cap,
            run_ui=run_ui,
        )
        out: Dict[str, object] = {
            "mode": "hardware-serial",
            "port": args.port,
            "program": exec_res.program_name,
            "banks": list(exec_res.loaded_banks),
            "words": exec_res.word_count,
            "expected_crc": f"0x{exec_res.expected_crc:04x}",
            "hw_pm_crc": f"0x{exec_res.hw_crc:04x}",
            "rle_records": len(exec_res.rle_records),
            "captured_cycles": exec_res.total_captured_cycles,
        }
        if args.grade:
            out["grade"] = grade_trace(args.grade, exec_res)
        print(json.dumps(out, indent=2))

    return 0


if __name__ == "__main__":
    sys.exit(main())
