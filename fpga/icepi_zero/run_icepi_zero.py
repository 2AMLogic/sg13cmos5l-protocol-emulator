#!/usr/bin/env python3
"""Host runner, turnkey bench harness & reference-model grader for the Icepi Zero ECP5 Twin.

Targets the DR 0027 4-engine concurrent `tt_um_2amlogic_protocol_emulator` top
synthesized onto the Icepi Zero (`LFE5U-25F-6BG256C`, 50.000 MHz native clock),
with `src/` and `rtl/` 100% unmodified.

Supports four execution modes over the identical binary host-bridge UART protocol:

1. Flash / Load Bitstream (`--flash` / `--verify-bitstream`):
     openFPGALoader -b icepi-zero build/icepi_zero.bit [--write-flash]

2. Live Single-Cable or Two-Board Hardware Bench (`--port /dev/ttyUSB0 ...`):
     Connects to the Icepi Zero's onboard FT231X USB-UART (`1,000,000` baud default
     on the USB-C port marked "Flash"), configures `--host-mask` (default `0xFF`;
     e.g. `0xFE` passes header `ui_in[0]` through, `0xFD` passes header `ui_in[1]`
     through) and optional FPGA-wrapper bench stand-ins (`--can-wired-and`,
     `--flash-image`), stages firmware `.hex` images, verifies hardware `PM_CRC`,
     streams checksummed 24-bit RLE waveform traces, and grades against
     `verification/reference_models/*.py`.

3. Turnkey One-Command Bench Checks (`--bench {smoke,can-handshake,identify}`):
     Runs the identical command-line path in either RTL simulation rehearsal
     (`--sim-loopback`) or on physical Icepi Zero board(s) (`--port` [+ `--port-b`]),
     prints `PASS` or `FAIL`, and writes structured `.json` + `.md` evidence
     explicitly labelled `fpga` (or `fpga_rtl_sim_rehearsal`), never silicon.

4. Full 7-Job RTL Digital-Twin Loopback Suite (`--sim-loopback` without `--bench`):
     Compiles and runs the synthesizable 4-engine `icepi_zero_top.v` under
     `iverilog`/`vvp` over 8N1 serial `usb_rx`/`usb_tx` wires at 1,000,000 baud.
"""

from __future__ import annotations

import argparse
import binascii
import hashlib
import importlib
import json
import shutil
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from uuid import uuid4
from typing import Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

import icepi_board
from icepi_board import _PosixTermiosSerial, nonempty_ftdi_serial
from icepi_ssh import SshSerial, flash_over_ssh, split_endpoint, ssh_target

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent

sys.path.insert(0, str(REPO_ROOT / "verification"))
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import mkflash  # noqa: E402
from reference_models.can_2a import CanReceiver  # noqa: E402
from reference_models.i2c import check_transfer as check_i2c_transfer  # noqa: E402
from reference_models.spi import MODES as SPI_MODES, check_burst as check_spi_burst  # noqa: E402
from reference_models.uart import MAX_FRAME_DRIFT_PCT, UartDecoder  # noqa: E402
from reference_models.usb_ls import UsbLsReceiver  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402
from reference_models.ws2812 import Ws2812Decoder  # noqa: E402
from spi_mosi_timing import grade_mosi_timing, min_setup_hold_cycles  # noqa: E402


# Keep the board-selection helpers available to existing runner callers.
detect_openfpgaloader_board = icepi_board.detect_openfpgaloader_board
build_openfpgaloader_cmd = icepi_board.build_openfpgaloader_cmd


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
CAN_BIT_PERIOD_NS = 400 * CLK_PERIOD_NS  # 400 clks * 20 ns = 8,000 ns (125 kbit/s)
LEGACY_FLASH_BRAM_CAPACITY = 4096  # ICP2 v2
FLASH_BRAM_CAPACITY = 16384  # 32 x 512-byte images (8 DP16KD EBRs); fits the 12,288-byte DR 0030 layout
EXTERNAL_FLASH_REFUSED = (
    "--external-flash is refused: this bench's flash-booted slot boots can_2a, and can_2a drives "
    "uio[0..3] (the flash's /CS, MOSI, MISO and SCK) after boot, because UIO_DIR is its scratch "
    "register (DR 0030, section 6). With the module wired to Pins 36/11/12/35 that is contention "
    "on MISO and arbitrary commands to the flash. No flash-safe CAN image exists until #870, and "
    "the layout's boot slot holds the supervisor (#866), not can_2a. Drop --external-flash to boot from the wrapper "
    "BRAM, and take the module's four signal wires off the board before any CAN run on it."
)

SYNC_REQ = 0xA5
SYNC_RSP = 0x5A
CMD_PING = 0x01
CMD_SET_CFG = 0x02
CMD_SET_BENCH = 0x03
CMD_READ_PINS = 0x04
CMD_STAGE_PROG = 0x10
CMD_STAGE_BANK = 0x11
CMD_STAGE_FLASH = 0x12
CMD_EXEC = 0x20
CMD_READ_TRACE = 0x30
CMD_SOFT_RESET = 0x40

BENCH_CAN_WIRED_AND = 0x01
BENCH_FLASH_EMU_EN = 0x02
BENCH_GATE_UO0_IDLE = 0x04

# PING feature bit: the bridge has the one-way inter-board lane wrapper.
PING_CAP_ONEWAY_LANES = 0x20
PING_CAP_1024_WORD_BANKS = 0x40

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
    "can_2a": 36000,
    "multi_engine_loopback": 3500,
    "s6_buffer_loopback": 4096,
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
    if len(words) > 1024:
        raise ValueError(f"{hex_path}: {len(words)} words exceeds 1,024-word engine SRAM bank")
    return words


def check_program_capacity(word_count: int, features: int) -> None:
    """Check one program bank against the capacity advertised by this bridge."""
    capacity = 1024 if features & PING_CAP_1024_WORD_BANKS else 256
    if word_count > capacity:
        raise ValueError(f"{word_count}-word program exceeds the bridge's {capacity}-word bank capacity")


def compute_bytes_crc16(payload: bytes) -> int:
    """CRC-16/XMODEM over a raw byte sequence (`host_bridge.v` `crc16_byte`)."""
    return binascii.crc_hqx(payload, 0)


def compute_pm_crc(words: Sequence[int]) -> int:
    """CRC-16/XMODEM over big-endian 16-bit words (`rtl/protocol_program_memory.v`)."""
    payload = b"".join(w.to_bytes(2, "big") for w in words)
    return binascii.crc_hqx(payload, 0)


def compute_multibank_pm_crc(bank_words: Mapping[int, Sequence[int]]) -> int:
    """Fold per-bank `PM_CRC` values in ascending bank order (`host_bridge.v`)."""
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


def repo_rel(path: Path) -> str:
    """Format a path relative to `REPO_ROOT` whenever possible (never leaking host paths)."""
    try:
        return str(path.resolve().relative_to(REPO_ROOT.resolve()))
    except ValueError:
        return path.name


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
    def encode_set_bench(bench_flags: int = 0x00) -> bytes:
        return bytes([SYNC_REQ, CMD_SET_BENCH, bench_flags & 0xFF])

    @staticmethod
    def decode_set_bench(rsp: bytes) -> int:
        if len(rsp) != 3 or rsp[0] != SYNC_RSP or rsp[1] != 0x83:
            raise ValueError(f"invalid SET_BENCH response: {rsp.hex()}")
        return rsp[2]

    @staticmethod
    def encode_read_pins() -> bytes:
        return bytes([SYNC_REQ, CMD_READ_PINS])

    @staticmethod
    def decode_read_pins(rsp: bytes) -> Dict[str, int]:
        if len(rsp) != 8 or rsp[0] != SYNC_RSP or rsp[1] != 0x84:
            raise ValueError(f"invalid READ_PINS response: {rsp.hex()}")
        return {
            "uo_out": rsp[2],
            "uio_out": rsp[3],
            "uio_oe": rsp[4],
            "ui_ext_sync": rsp[5],
            "bench_flags": rsp[6],
            "status": rsp[7],
        }

    @staticmethod
    def encode_soft_reset(hold_rst: bool = True) -> bytes:
        return bytes([SYNC_REQ, CMD_SOFT_RESET, 0x01 if hold_rst else 0x00])

    @staticmethod
    def decode_soft_reset(rsp: bytes) -> int:
        if len(rsp) != 3 or rsp[0] != SYNC_RSP or rsp[1] != 0xC0:
            raise ValueError(f"invalid SOFT_RESET response: {rsp.hex()}")
        return rsp[2]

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

    @classmethod
    def check_stage_prog(cls, rsp: bytes, *, board: str, words: Sequence[int]) -> None:
        count, crc = cls.decode_stage_prog(rsp)
        expected_crc = compute_pm_crc(words)
        if (count, crc) != (len(words), expected_crc):
            raise RuntimeError(
                f"Board {board} STAGE_PROG reported {count} words, CRC 0x{crc:04x}; "
                f"expected {len(words)} words, CRC 0x{expected_crc:04x}"
            )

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
    def encode_stage_flash(start_addr: int, payload: bytes) -> bytes:
        n = len(payload)
        if not 0 <= start_addr < FLASH_BRAM_CAPACITY:
            raise ValueError(f"flash start_addr {start_addr} out of range 0..{FLASH_BRAM_CAPACITY - 1}")
        if start_addr + n > FLASH_BRAM_CAPACITY:
            raise ValueError(
                f"flash image ({n} bytes @ 0x{start_addr:04x}) exceeds {FLASH_BRAM_CAPACITY}-byte wrapper BRAM "
                "(use an external W25Q128JV module for images larger than 16 KiB)"
            )
        hdr = bytes([
            SYNC_REQ,
            CMD_STAGE_FLASH,
            (start_addr >> 8) & 0xFF,
            start_addr & 0xFF,
            (n >> 8) & 0xFF,
            n & 0xFF,
        ])
        return hdr + bytes(payload)

    @staticmethod
    def decode_stage_flash(rsp: bytes) -> Tuple[int, int]:
        if len(rsp) != 6 or rsp[0] != SYNC_RSP or rsp[1] != 0x92:
            raise ValueError(f"invalid STAGE_FLASH response: {rsp.hex()}")
        count = (rsp[2] << 8) | rsp[3]
        crc = (rsp[4] << 8) | rsp[5]
        return count, crc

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

    @classmethod
    def check_exec_started(cls, rsp: bytes, *, board: str, expected_crc: Optional[int]) -> None:
        """Check RUN and, for a serial load, the bridge and DUT CRC results."""
        status, hw_crc, _ = cls.decode_exec(rsp)
        if status & 0x08 or not status & 0x02:
            raise RuntimeError(f"Board {board} EXEC did not enter RUN (status 0x{status:02x}, "
                               f"hardware CRC 0x{hw_crc:04x})")
        if expected_crc is not None and (not status & 0x01 or hw_crc != expected_crc):
            raise RuntimeError(f"Board {board} EXEC CRC check failed (status 0x{status:02x}, "
                               f"hardware CRC 0x{hw_crc:04x}, expected 0x{expected_crc:04x})")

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


def _grade_s6_buffer_loopback(result: ExecResult, pins: Dict[str, CapturedPin]) -> Dict[str, object]:
    """Check DR 0039 SRAM readback against the wrapper's independent drive trace."""
    # The fixture uses open drain on two otherwise unconnected, pulled-up pads.
    # Derive falling edges from the bridge. Rising pad delays are not measured.
    if any(r.uio_oe & ~0x50 or r.uio_oe & r.uio_out for r in result.rle_records):
        raise AssertionError("S.6 expected only low drives on UIO[4] and UIO[6]")
    a, b = (pins[f"uio{bit}"].transition_cycles for bit in (4, 6))
    if result.rle_records[0].uio_oe or len(a) != 6 or len(b) != 6 or a[1::2] != b[1::2]:
        raise AssertionError(f"S.6 expected three pulses with common releases, got {a}, {b}")
    falls = list(zip(a[::2], b[::2]))
    skew = [tb - ta for ta, tb in falls]
    if skew != [8, -16, 0]:
        raise AssertionError(f"S.6 incorrect B minus A drive intervals {skew}")
    for pair, released in zip(falls, [0] + a[1::2]):
        if min(pair) - released < 1024:
            raise AssertionError("S.6 pull-up recovery shorter than 1024 clocks")

    # The first UO transition starts the readback. Sample by clock because
    # adjacent identical bytes collapse to a single RLE record.
    start = min((t for bit in range(8) for t in pins[f"uo{bit}"].transition_cycles), default=0)
    if start <= a[-1] or start + 45 >= result.total_captured_cycles:
        raise AssertionError("S.6 missing or truncated SRAM readback")
    data = [uo_byte_at_cycle(pins, start + i) for i in range(46)]
    if data[:3] != [0xA6, 3, 3] or data[-1] != 0x5A:
        raise AssertionError(f"S.6 bad marker, record counts or end byte {data[:3]}, {data[-1]}")
    snapshots = [data[i:i + 4:2] for i in (12, 24, 36)]
    timestamps = [data[i + 1:i + 4:2] for i in (12, 24, 36)]
    if snapshots != [[0xEF, 0xAF], [0xAF, 0xBF], [0xAF, 0xAF]]:
        raise AssertionError(f"S.6 invalid A/B pin snapshots {snapshots}")

    # Both buffers share one clock. Remove the common load and synchronizer
    # offset, then check all six timestamps modulo 256, including the wrap.
    offset = timestamps[0][0] - falls[0][0]
    expected = [[(t + offset) & 0xFF for t in pair] for pair in falls]
    if timestamps != expected:
        raise AssertionError(f"S.6 A/B timestamps {timestamps} differ from drive timing {expected}")
    return {"protocol": "s6_buffer_loopback", "pass": True, "counts": data[1:3],
            "snapshots": snapshots, "timestamps": timestamps, "b_minus_a_cycles": skew}


def grade_trace(
    protocol: str,
    exec_res: ExecResult,
    *,
    require_pm_crc: bool = True,
) -> Dict[str, object]:
    """Grade an FPGA-captured RLE waveform trace using `verification/reference_models/*.py`."""
    if require_pm_crc and (not exec_res.crc_match or exec_res.hw_crc != exec_res.expected_crc):
        raise AssertionError(
            f"[{protocol}] hardware PM_CRC mismatch: "
            f"hw=0x{exec_res.hw_crc:04x} != expected=0x{exec_res.expected_crc:04x}"
        )
    if not exec_res.ran:
        raise AssertionError(f"[{protocol}] DUT did not enter run_phase (status=0x{exec_res.status:02x})")
    if exec_res.trace_overflow:
        raise AssertionError(f"[{protocol}] RLE trace buffer overflowed")

    pins = reconstruct_captured_pins(exec_res.rle_records)

    if protocol == "s6_buffer_loopback":
        return _grade_s6_buffer_loopback(exec_res, pins)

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

    if protocol == "can_2a":
        tx = pins["uo0"].signal
        t_end = exec_res.total_captured_cycles * CLK_PERIOD_NS
        dec = CanReceiver(CAN_BIT_PERIOD_NS).decode(tx, 0.0, t_end)
        if dec.violations:
            raise AssertionError(f"[can_2a] ISO 11898-1 violations: {dec.violations[:5]}")
        if len(dec.frames) < 1:
            raise AssertionError("[can_2a] no CAN 2.0A frame decoded on uo_out[0]")
        f0 = dec.frames[0]
        if (f0.can_id, f0.rtr, f0.dlc, f0.data, f0.crc_ok) != (
            0x5A5,
            0,
            3,
            [0x11, 0x1F, 0x22],
            True,
        ):
            raise AssertionError(f"[can_2a] unexpected CAN frame: {f0}")
        final_status = exec_res.rle_records[-1].uo_out
        return {
            "protocol": "can_2a",
            "pass": True,
            "bitrate_bps": 125_000,
            "can_id": f"0x{f0.can_id:03x}",
            "dlc": f0.dlc,
            "data": [f"0x{b:02x}" for b in f0.data],
            "crc_ok": bool(f0.crc_ok),
            "uo_status": f"0x{final_status:02x}",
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
        for rec in exec_res.rle_records:
            if (rec.uio_oe & rec.uio_out & 0x02) != 0:
                raise AssertionError("DR 0020 open-drain uio[1] illegally drove pad high")

        uart_dec = UartDecoder(1_250_000)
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


def compute_bitstream_sha256(bitstream: Path) -> Dict[str, object]:
    if not bitstream.exists():
        raise FileNotFoundError(
            f"bitstream not found at {bitstream}; run ./fpga/icepi_zero/build.sh or fetch CI artifact"
        )
    raw = bitstream.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    metrics_path = SCRIPT_DIR / "build_metrics.json"
    recorded_sha = None
    if metrics_path.exists():
        recorded_sha = (
            json.loads(metrics_path.read_text(encoding="utf-8"))
            .get("bitstream", {})
            .get("sha256")
        )
    return {
        "bitstream": repo_rel(bitstream),
        "size_bytes": len(raw),
        "sha256": digest,
        "recorded_metrics_sha256": recorded_sha,
    }


def local_device(device: str) -> Path:
    """Resolve symlinks before selecting a local programmer or comparing UARTs."""
    path = Path(device).resolve(strict=True)
    if not stat.S_ISCHR(path.stat().st_mode):
        raise ValueError(f"not a local serial device: {device!r}")
    return path


def flash_bitstream(
    bitstream: Path,
    write_flash: bool = False,
    ftdi_serial: Optional[str] = None,
    *,
    endpoint: str | None = None,
    stacked_pi_guard: bool = False,
) -> Dict[str, object]:
    host = None
    if endpoint is not None:
        host, device = split_endpoint(endpoint)
        if host is None:
            local_device(device)
    info = compute_bitstream_sha256(bitstream)
    print(f"==> Bitstream SHA-256: {info['sha256']} ({info['size_bytes']} bytes)", flush=True)
    if host is not None:
        flash_over_ssh(host, bitstream, str(info["sha256"]), write_flash, ftdi_serial)
    else:
        icepi_board.program_bitstream(bitstream, write_flash, ftdi_serial, stacked_pi_guard)
    return info


def open_serial_port(port: str, baud: int, timeout: float):
    host, device = split_endpoint(port)
    if host is not None:
        return SshSerial(host, device, baud, timeout)
    try:
        import serial  # type: ignore
    except ImportError:
        serial = None
    if serial is not None:
        return serial.Serial(port=port, baudrate=baud, timeout=timeout)
    import os

    if os.name == "posix":
        return _PosixTermiosSerial(port=port, baudrate=baud, timeout=timeout)
    raise RuntimeError(
        "pyserial is required for --port live hardware access on non-POSIX hosts (`pip install pyserial`)"
    )


def read_pins_on_serial_hardware(port: str, baud: int = DEFAULT_BAUD) -> Dict[str, int]:
    with open_serial_port(port=port, baud=baud, timeout=3.0) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        ser.write(HostBridgeCodec.encode_ping())
        HostBridgeCodec.decode_ping(ser.read(8))
        ser.write(HostBridgeCodec.encode_read_pins())
        return HostBridgeCodec.decode_read_pins(ser.read(8))


def soft_reset_serial_hardware(port: str, baud: int, *, hold_rst: bool, bench_flags: Optional[int] = None) -> None:
    with open_serial_port(port=port, baud=baud, timeout=3.0) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        ser.write(HostBridgeCodec.encode_ping())
        HostBridgeCodec.decode_ping(ser.read(8))
        if bench_flags is not None:
            ser.write(HostBridgeCodec.encode_set_bench(bench_flags))
            HostBridgeCodec.decode_set_bench(ser.read(3))
        ser.write(HostBridgeCodec.encode_soft_reset(hold_rst))
        HostBridgeCodec.decode_soft_reset(ser.read(3))


def run_on_serial_hardware(
    port: str,
    baud: int,
    bank_hex_paths: Mapping[int, Path],
    capture_cycles: int,
    run_ui: int = 0x00,
    host_mask: int = 0xFF,
    *,
    bench_flags: int = 0x00,
    flash_image_bytes: Optional[bytes] = None,
    serial_load: bool = True,
    check_crc: bool = True,
    hold_reset_after: bool = False,
) -> ExecResult:
    flash_packet = None
    if flash_image_bytes is not None:
        flash_packet = HostBridgeCodec.encode_stage_flash(0, flash_image_bytes)
    bank_words = {b: parse_hex_words(p) for b, p in sorted(bank_hex_paths.items())}
    exp_crc = compute_multibank_pm_crc(bank_words) if bank_words else 0x0000

    with open_serial_port(port=port, baud=baud, timeout=5.0) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()

        ser.write(HostBridgeCodec.encode_ping())
        _, version, features = HostBridgeCodec.decode_ping(ser.read(8))
        if serial_load:
            for words in bank_words.values():
                check_program_capacity(len(words), features)
        # STAGE_FLASH acknowledges the incoming CRC even if the write address wraps.
        if (
            flash_image_bytes is not None
            and len(flash_image_bytes) > LEGACY_FLASH_BRAM_CAPACITY
            and version != 3
        ):
            raise ValueError(
                f"ICP2 v{version} cannot confirm capacity for {len(flash_image_bytes)} bytes. "
                "Reflash the board with the 16 KiB bitstream (--flash) or use at most 4096 bytes."
            )

        ser.write(HostBridgeCodec.encode_set_cfg(0x00, run_ui, host_mask))
        cfg_echo = HostBridgeCodec.decode_set_cfg(ser.read(5))
        if cfg_echo != (0x00, run_ui & 0xFF, host_mask & 0xFF):
            raise RuntimeError(f"SET_CFG echo mismatch: {cfg_echo}")

        # A lane-capable bridge may still be in hopper mode and needs a zero
        # write. The original ICP2 v2 bridge has no SET_BENCH at all.
        if bench_flags != 0 or flash_image_bytes is not None or features & PING_CAP_ONEWAY_LANES:
            ser.write(HostBridgeCodec.encode_set_bench(bench_flags))
            eb = HostBridgeCodec.decode_set_bench(ser.read(3))
            if eb != (bench_flags & 0xFF):
                raise RuntimeError(f"SET_BENCH echo mismatch: 0x{eb:02x} != 0x{bench_flags & 0xFF:02x}")

        if flash_image_bytes is not None:
            exp_fcrc = compute_bytes_crc16(flash_image_bytes)
            ser.write(flash_packet)
            fcnt, fcrc = HostBridgeCodec.decode_stage_flash(ser.read(6))
            if fcnt != len(flash_image_bytes) or fcrc != exp_fcrc:
                raise RuntimeError(
                    f"STAGE_FLASH CRC mismatch over UART: count={fcnt}/{len(flash_image_bytes)}, "
                    f"crc=0x{fcrc:04x}/0x{exp_fcrc:04x}"
                )

        if serial_load:
            for idx, (bank_id, words) in enumerate(sorted(bank_words.items())):
                b_crc = compute_pm_crc(words)
                ser.write(HostBridgeCodec.encode_stage_bank(bank_id, words, clear_others=(idx == 0)))
                rbank, cnt, staged_crc = HostBridgeCodec.decode_stage_bank(ser.read(7))
                if rbank != bank_id or cnt != len(words) or staged_crc != b_crc:
                    raise RuntimeError(
                        f"staging BRAM bank {bank_id} CRC mismatch over UART: "
                        f"count={cnt}/{len(words)}, crc=0x{staged_crc:04x}/0x{b_crc:04x}"
                    )

        ser.write(
            HostBridgeCodec.encode_exec(
                exp_crc,
                capture_cycles,
                serial_load=serial_load,
                check_crc=check_crc and serial_load,
                run_capture=True,
                hold_reset_after=hold_reset_after,
            )
        )
        status, hw_crc, rle_cnt = HostBridgeCodec.decode_exec(ser.read(7))

        ser.write(HostBridgeCodec.encode_read_trace(0, rle_cnt))
        hdr = ser.read(4)
        if len(hdr) != 4:
            raise RuntimeError("timeout reading READ_TRACE header")
        eff_cnt = (hdr[2] << 8) | hdr[3]
        if eff_cnt != rle_cnt:
            raise ValueError(f"READ_TRACE returned {eff_cnt} of {rle_cnt} records")
        body = ser.read(5 * eff_cnt + 1)
        records = HostBridgeCodec.decode_read_trace(hdr + body)

    names = (
        "+".join(f"b{b}:{p.name}" for b, p in sorted(bank_hex_paths.items()))
        if bank_hex_paths
        else "boot_rom_strap01"
    )
    return ExecResult(
        program_name=names,
        word_count=sum(len(w) for w in bank_words.values()),
        expected_crc=exp_crc,
        staged_crc=exp_crc,
        hw_crc=hw_crc,
        status=status,
        rle_records=records,
        loaded_banks=tuple(sorted(bank_words.keys())) if bank_words else (),
    )


# ===========================================================================
# `iverilog` Digital-Twin Serial UART Loopback Runners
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


def _common_verilog_sources() -> List[Path]:
    return [
        SCRIPT_DIR / "icepi_zero_top.v",
        SCRIPT_DIR / "host_bridge.v",
        SCRIPT_DIR / "spi_flash_bram.v",
        SCRIPT_DIR / "lane_link.v",
        SCRIPT_DIR / "sram_1024x16_ecp5.v",
        REPO_ROOT / "rtl" / "protocol_boot_rom.v",
        REPO_ROOT / "rtl" / "protocol_core.v",
        REPO_ROOT / "rtl" / "protocol_engine_shim.v",
        REPO_ROOT / "rtl" / "protocol_extension.v",
        REPO_ROOT / "rtl" / "protocol_program_memory.v",
        REPO_ROOT / "src" / "tt_um_2amlogic_protocol_emulator.v",
    ]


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


def _read_single_board_response(path: Path) -> Tuple[bytes, str]:
    """Read hex bytes and the last monitor comment emitted by the loopback testbench."""
    payload = bytearray()
    monitor = ""
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("#"):
            monitor = line
        elif line:
            payload.append(int(line, 16))
    return bytes(payload), monitor


def run_iverilog_loopback(
    jobs: Optional[Sequence[SimJob]] = None, prog_depth: Optional[int] = None
) -> Dict[str, object]:
    """Compile the 4-engine `icepi_zero_top` under `iverilog` and execute a
    single-board UART host-bridge session over `usb_rx`/`usb_tx`.
    `prog_depth` overrides the bridge's staging depth (4096 in the board build)."""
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

    verilog_sources = _common_verilog_sources() + [SCRIPT_DIR / "tb_icepi_zero_loopback.v"]

    with tempfile.TemporaryDirectory(prefix="icepi_zero_sim_") as tmp:
        tmp_dir = Path(tmp)
        vvp_bin = tmp_dir / "icepi_zero_loopback.vvp"
        script_file = tmp_dir / "uart_script.txt"
        resp_file = tmp_dir / "uart_resp.txt"
        tops = ["-s", "tb_icepi_zero_loopback"]
        if prog_depth is not None:
            override = tmp_dir / "prog_depth.v"
            override.write_text(
                "module set_prog_depth;\n  defparam tb_icepi_zero_loopback.u_top."
                f"u_host_bridge.PROG_DEPTH = {int(prog_depth)};\nendmodule\n",
                encoding="utf-8",
            )
            verilog_sources.append(override)
            tops += ["-s", "set_prog_depth"]

        subprocess.run(
            [iverilog, "-g2012", "-Wall", *tops, "-o", str(vvp_bin)]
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

        rx_bytes, pad_comment = _read_single_board_response(resp_file)

    cursor = _ByteCursor(rx_bytes, "Loopback")
    magic, ver, ping_status = HostBridgeCodec.decode_ping(cursor.take(8))
    cfg_tuple = HostBridgeCodec.decode_set_cfg(cursor.take(5))
    if cfg_tuple != (0x00, 0x00, 0xFF):
        raise AssertionError(f"SET_CFG echo mismatch: {cfg_tuple}")

    results = []
    for job, banks_map, bank_words, use_bank_cmd, true_crc, sent_exp_crc in job_specs:
        if not use_bank_cmd:
            staged_cnt, staged_crc = HostBridgeCodec.decode_stage_prog(cursor.take(6))
            if staged_cnt != len(bank_words[0]) or staged_crc != true_crc:
                raise AssertionError(
                    f"[{job.label}] STAGE_PROG mismatch: cnt={staged_cnt}/{len(bank_words[0])}, "
                    f"crc=0x{staged_crc:04x}/0x{true_crc:04x}"
                )
        else:
            for bank_id, words in bank_words.items():
                b_exp_crc = compute_pm_crc(words)
                rbank, staged_cnt, staged_crc = HostBridgeCodec.decode_stage_bank(cursor.take(7))
                if rbank != bank_id or staged_cnt != len(words) or staged_crc != b_exp_crc:
                    raise AssertionError(
                        f"[{job.label}] STAGE_BANK[{bank_id}] mismatch: bank={rbank}, "
                        f"cnt={staged_cnt}/{len(words)}, crc=0x{staged_crc:04x}/0x{b_exp_crc:04x}"
                    )

        status, hw_crc, rle_cnt = HostBridgeCodec.decode_exec(cursor.take(7))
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

        hdr = cursor.take(4)
        eff_cnt = (hdr[2] << 8) | hdr[3]
        if eff_cnt != rle_cnt:
            raise AssertionError(f"[{job.label}] RLE count mismatch: {eff_cnt} vs {rle_cnt}")
        body = cursor.take(5 * eff_cnt + 1)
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

    cursor.assert_done()

    if len(jobs) > 1 and ("uo=0 " in pad_comment or "uio=0 " in pad_comment or "run=0 " in pad_comment):
        raise AssertionError(f"40-pin GPIO header outputs did not toggle during loopback: {pad_comment}")

    return {
        "mode": "sim-loopback",
        "bridge_magic": magic,
        "bridge_version": ver,
        "ping_status": ping_status,
        "gpio_header_monitor": pad_comment,
        "results": results,
        "all_passed": True,
    }


def run_iverilog_flash_bram_probe(
    prog_words: Sequence[int],
    staged_chunks: Sequence[Tuple[int, bytes]],
    capture_cycles: int,
    read_count: int,
) -> bytes:
    """Stage one or more `(start_addr, payload)` chunks into `spi_flash_bram` over
    the 8N1 UART `CMD_STAGE_FLASH` interface under `iverilog`, run `prog_words`
    with `BENCH_FLASH_EMU_EN` enabled. The streaming probe strobes
    each byte onto uo_out with a one-cycle active-low pulse on uio[4]."""
    iverilog = find_sim_tool("iverilog")
    vvp = find_sim_tool("vvp")
    verilog_sources = _common_verilog_sources() + [SCRIPT_DIR / "tb_icepi_zero_loopback.v"]

    with tempfile.TemporaryDirectory(prefix="icepi_flash16k_sim_") as tmp:
        tmp_dir = Path(tmp)
        vvp_bin = tmp_dir / "icepi_flash16k.vvp"
        script_file = tmp_dir / "uart_script.txt"
        resp_file = tmp_dir / "uart_resp.txt"

        # Scale UART clocks per bit for bulk staging in simulation.
        subprocess.run(
            [iverilog, "-g2012", "-Wall", "-s", "tb_icepi_zero_loopback",
             "-Ptb_icepi_zero_loopback.CLKS_PER_BIT=10", "-o", str(vvp_bin)]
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
        emit_tx(HostBridgeCodec.encode_set_bench(BENCH_FLASH_EMU_EN))
        script_lines.append("R 3")

        for addr, chunk in staged_chunks:
            emit_tx(HostBridgeCodec.encode_stage_flash(addr, chunk))
            script_lines.append("R 6")

        exp_crc = compute_pm_crc(prog_words)
        emit_tx(HostBridgeCodec.encode_stage_prog(prog_words))
        script_lines.append("R 6")
        emit_tx(
            HostBridgeCodec.encode_exec(
                exp_crc,
                capture_cycles,
                serial_load=True,
                check_crc=True,
                run_capture=True,
            )
        )
        script_lines.append(f"F {read_count}")
        script_lines.append("R 7")

        script_file.write_text("\n".join(script_lines) + "\n", encoding="utf-8")
        subprocess.run(
            [vvp, str(vvp_bin), f"+SCRIPT={script_file}", f"+RESP={resp_file}"],
            timeout=300,
            check=True,
        )
        rx_bytes, _ = _read_single_board_response(resp_file)

    cursor = _ByteCursor(rx_bytes, "Flash probe")
    HostBridgeCodec.decode_ping(cursor.take(8))
    HostBridgeCodec.decode_set_cfg(cursor.take(5))
    if HostBridgeCodec.decode_set_bench(cursor.take(3)) != BENCH_FLASH_EMU_EN:
        raise AssertionError("SET_BENCH mismatch")
    for _addr, chunk in staged_chunks:
        fcnt, fcrc = HostBridgeCodec.decode_stage_flash(cursor.take(6))
        if fcnt != len(chunk) or fcrc != compute_bytes_crc16(chunk):
            raise AssertionError("STAGE_FLASH CRC/count mismatch")
    pcnt, pcrc = HostBridgeCodec.decode_stage_prog(cursor.take(6))
    if pcnt != len(prog_words) or pcrc != exp_crc:
        raise AssertionError("STAGE_PROG CRC/count mismatch")
    readback = cursor.take(read_count)
    st, hw_crc, _rle = HostBridgeCodec.decode_exec(cursor.take(7))
    if hw_crc != exp_crc or not (st & 0x02):
        raise AssertionError(f"EXEC failed: status=0x{st:02x}, hw_crc=0x{hw_crc:04x}")
    return readback


class _ByteCursor:
    def __init__(self, raw: bytes, label: str):
        self.raw = raw
        self.label = label
        self.pos = 0

    def take(self, n: int) -> bytes:
        if self.pos + n > len(self.raw):
            raise RuntimeError(
                f"{self.label} UART response truncated: needed {n} bytes at {self.pos}, total {len(self.raw)}"
            )
        out = self.raw[self.pos : self.pos + n]
        self.pos += n
        return out

    def take_trace(self) -> List[RleRecord]:
        hdr = self.take(4)
        eff_cnt = (hdr[2] << 8) | hdr[3]
        body = self.take(5 * eff_cnt + 1)
        return HostBridgeCodec.decode_read_trace(hdr + body)

    def assert_done(self) -> None:
        if self.pos != len(self.raw):
            raise AssertionError(
                f"{self.label} has {len(self.raw) - self.pos} unconsumed UART response bytes"
            )


def _run_twoboard_iverilog_script(script_lines: Sequence[str]) -> Tuple[_ByteCursor, _ByteCursor]:
    iverilog = find_sim_tool("iverilog")
    vvp = find_sim_tool("vvp")
    verilog_sources = _common_verilog_sources() + [SCRIPT_DIR / "tb_icepi_zero_twoboard.v"]

    with tempfile.TemporaryDirectory(prefix="icepi_twoboard_sim_") as tmp:
        tmp_dir = Path(tmp)
        vvp_bin = tmp_dir / "icepi_twoboard.vvp"
        script_file = tmp_dir / "twoboard_script.txt"
        resp_a = tmp_dir / "resp_a.txt"
        resp_b = tmp_dir / "resp_b.txt"

        subprocess.run(
            [iverilog, "-g2012", "-Wall", "-s", "tb_icepi_zero_twoboard", "-o", str(vvp_bin)]
            + [str(s) for s in verilog_sources],
            check=True,
        )
        script_file.write_text("\n".join(script_lines) + "\n", encoding="utf-8")
        subprocess.run(
            [vvp, str(vvp_bin), f"+SCRIPT={script_file}", f"+RESP_A={resp_a}", f"+RESP_B={resp_b}"],
            check=True,
        )
        bytes_a = bytes(int(ln.strip(), 16) for ln in resp_a.read_text(encoding="utf-8").splitlines() if ln.strip())
        bytes_b = bytes(int(ln.strip(), 16) for ln in resp_b.read_text(encoding="utf-8").splitlines() if ln.strip())

    return _ByteCursor(bytes_a, "Board A"), _ByteCursor(bytes_b, "Board B")


# ===========================================================================
# Turnkey Bench Modes (`--bench smoke | can-handshake | identify`)
# ===========================================================================


def _resolve_evidence_paths(bench_mode: str, evidence_out: Optional[Path]) -> Tuple[Path, Path]:
    if evidence_out is None:
        base_dir = SCRIPT_DIR / "build" / "bench_evidence"
        base_dir.mkdir(parents=True, exist_ok=True)
        stem = base_dir / bench_mode
    else:
        parent = evidence_out.parent
        parent.mkdir(parents=True, exist_ok=True)
        if evidence_out.suffix in (".json", ".md", ".jsonl"):
            stem = evidence_out.with_suffix("")
        else:
            stem = evidence_out
    return Path(f"{stem}.json"), Path(f"{stem}.md")


def _write_bench_evidence(
    bench_mode: str,
    evidence: Dict[str, object],
    evidence_out: Optional[Path],
) -> Tuple[Path, Path]:
    json_path, md_path = _resolve_evidence_paths(bench_mode, evidence_out)
    json_path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")

    verdict = "PENDING" if evidence.get("pass") is None else ("PASS" if evidence["pass"] else "FAIL")
    platform = evidence.get("platform", "unknown")
    md_lines = [
        f"# Icepi Zero Bench Evidence: `{bench_mode}` — {verdict}",
        "",
        f"- **Platform:** `{platform}` (`is_silicon = false`, unmodified `src/` + `rtl/`)",
        f"- **Timestamp (UTC):** `{evidence.get('timestamp_utc', '')}`",
        f"- **Verdict:** **{verdict}**",
        f"- **Wrapper note:** {evidence.get('wrapper_disclosure', '')}",
        "",
        "## Summary Payload",
        "",
        "```json",
        json.dumps(evidence, indent=2),
        "```",
        "",
    ]
    md_path.write_text("\n".join(md_lines), encoding="utf-8")
    return json_path, md_path


def run_turnkey_smoke(
    *,
    sim_loopback: bool,
    port: Optional[str],
    baud: int,
    evidence_out: Optional[Path],
    publish: bool = True,
) -> Dict[str, object]:
    hex_path = REPO_ROOT / "firmware" / "build" / "uart_tx.hex"
    cap_cycles = DEFAULT_CAPTURE_CYCLES["uart_tx"]

    if sim_loopback:
        sim_res = run_iverilog_loopback([
            SimJob(
                label="smoke_uart_tx",
                hex_path=hex_path,
                protocol="uart_tx",
                capture_cycles=cap_cycles,
            )
        ])
        item = sim_res["results"][0]
        grade = item["grade"]
        pm_crc = item["pm_crc"]
    else:
        assert port is not None
        exec_res = run_on_serial_hardware(
            port=port,
            baud=baud,
            bank_hex_paths={0: hex_path},
            capture_cycles=cap_cycles,
            run_ui=0x00,
            host_mask=0xFF,
        )
        grade = grade_trace("uart_tx", exec_res)
        pm_crc = f"0x{exec_res.hw_crc:04x}"

    evidence: Dict[str, object] = {
        "schema": "icepi-zero-bench-evidence/v1",
        "bench": "smoke",
        "pass": True,
        "platform": "fpga_rtl_sim_rehearsal" if sim_loopback else "fpga",
        "is_silicon": False,
        "is_physical_fpga_run": not sim_loopback,
        "board": "Icepi Zero v1.3 (Lattice ECP5 LFE5U-25F-6BG256C @ 50.000 MHz)",
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "program": repo_rel(hex_path),
        "pm_crc": pm_crc,
        "grade": grade,
        "wrapper_disclosure": (
            "Single-cable USB-UART host bridge (`fpga/icepi_zero/host_bridge.v`) over "
            "the Icepi Zero 'Flash' USB-C port; zero header wires; `src/` and `rtl/` unmodified."
        ),
    }
    if not publish:
        return evidence
    json_path, md_path = _write_bench_evidence("smoke", evidence, evidence_out)
    print(
        f"PASS [smoke] platform={evidence['platform']} program={evidence['program']} "
        f"pm_crc={pm_crc} frames={grade['frames']} evidence={repo_rel(json_path)} ({repo_rel(md_path)})"
    )
    return evidence


def run_turnkey_can_handshake(
    *,
    sim_loopback: bool,
    port_a: Optional[str],
    port_b: Optional[str],
    baud: int,
    evidence_out: Optional[Path],
    on_first_phase=None,
    publish: bool = True,
) -> Dict[str, object]:
    can_hex = REPO_ROOT / "firmware" / "build" / "can_2a.hex"
    can_words = parse_hex_words(can_hex)
    can_crc = compute_pm_crc(can_words)
    cap_cycles = DEFAULT_CAPTURE_CYCLES["can_2a"]

    def verify_solo_no_ack(solo_grade):
        solo_status = solo_grade["uo_status"]
        if solo_status != "0x61":
            raise AssertionError(
                f"FAIL [can-handshake] expected solo/unplugged Board A status 0x61 (STAT_TX_NOACK), got {solo_status}"
            )
        result = {
            "board_a_status": solo_status,
            "grade": solo_grade,
        }
        if on_first_phase is not None:
            on_first_phase(result)
        return result

    if sim_loopback:
        lines: List[str] = []

        def tx(target: str, pkt: bytes) -> None:
            for b in pkt:
                lines.append(f"{target} {b:02x}")

        # Phase 1: Jumper wire unplugged (`W 00`) -> Board A reads recessive `1` via PULLMODE=UP -> 0x61
        lines.append("W 00")
        tx("A", HostBridgeCodec.encode_ping())
        lines.append("a 8")
        tx("A", HostBridgeCodec.encode_set_cfg(0x00, 0x00, 0xFE))
        lines.append("a 5")
        tx("A", HostBridgeCodec.encode_set_bench(BENCH_CAN_WIRED_AND))
        lines.append("a 3")
        tx("A", HostBridgeCodec.encode_stage_prog(can_words))
        lines.append("a 6")
        tx("A", HostBridgeCodec.encode_exec(can_crc, cap_cycles, hold_reset_after=False))
        lines.append("a 7")
        tx("A", HostBridgeCodec.encode_read_trace(0, 2048))
        lines.append("X")

        # Phase 2: Plug 3-wire direct CAN jumper (`W 01`: Pin 24 <-> Pin 3 + common GND).
        # Start Board B first so it finishes its solo TX (`0x61`) and waits in `rx_sof`,
        # then load & run Board A (verifying Board A's load/reset does not glitch Board B!).
        lines.append("W 01")
        tx("B", HostBridgeCodec.encode_ping())
        lines.append("b 8")
        tx("B", HostBridgeCodec.encode_set_cfg(0x00, 0x00, 0xFE))
        lines.append("b 5")
        tx("B", HostBridgeCodec.encode_set_bench(BENCH_CAN_WIRED_AND))
        lines.append("b 3")
        tx("B", HostBridgeCodec.encode_stage_prog(can_words))
        lines.append("b 6")
        tx("B", HostBridgeCodec.encode_exec(can_crc, cap_cycles, hold_reset_after=False))
        lines.append("b 7")

        tx("A", HostBridgeCodec.encode_exec(can_crc, cap_cycles, hold_reset_after=False))
        lines.append("a 7")
        tx("A", HostBridgeCodec.encode_read_trace(0, 2048))
        lines.append("X")
        tx("B", HostBridgeCodec.encode_read_pins())
        lines.append("b 8")

        cur_a, cur_b = _run_twoboard_iverilog_script(lines)

        HostBridgeCodec.decode_ping(cur_a.take(8))
        HostBridgeCodec.decode_set_cfg(cur_a.take(5))
        HostBridgeCodec.decode_set_bench(cur_a.take(3))
        cnt_a, scrc_a = HostBridgeCodec.decode_stage_prog(cur_a.take(6))
        if (cnt_a, scrc_a) != (len(can_words), can_crc):
            raise AssertionError("Board A CAN staging CRC mismatch")

        st_solo, hwcrc_solo, _ = HostBridgeCodec.decode_exec(cur_a.take(7))
        recs_solo = cur_a.take_trace()
        solo_exec = ExecResult("can_2a.hex", len(can_words), can_crc, can_crc, hwcrc_solo, st_solo, recs_solo)
        solo_grade = grade_trace("can_2a", solo_exec)
        solo_no_ack = verify_solo_no_ack(solo_grade)

        st_conn, hwcrc_conn, _ = HostBridgeCodec.decode_exec(cur_a.take(7))
        recs_conn = cur_a.take_trace()
        conn_exec = ExecResult("can_2a.hex", len(can_words), can_crc, can_crc, hwcrc_conn, st_conn, recs_conn)
        conn_grade = grade_trace("can_2a", conn_exec)
        cur_a.assert_done()

        HostBridgeCodec.decode_ping(cur_b.take(8))
        HostBridgeCodec.decode_set_cfg(cur_b.take(5))
        HostBridgeCodec.decode_set_bench(cur_b.take(3))
        cnt_b, scrc_b = HostBridgeCodec.decode_stage_prog(cur_b.take(6))
        if (cnt_b, scrc_b) != (len(can_words), can_crc):
            raise AssertionError("Board B CAN staging CRC mismatch")
        st_b, hwcrc_b, _ = HostBridgeCodec.decode_exec(cur_b.take(7))
        if hwcrc_b != can_crc or not (st_b & 0x02):
            raise AssertionError(f"Board B failed to enter run_phase: status=0x{st_b:02x}")
        b_pins = HostBridgeCodec.decode_read_pins(cur_b.take(8))
        cur_b.assert_done()

        conn_a_status = conn_grade["uo_status"]
        conn_b_status = f"0x{b_pins['uo_out']:02x}"
    else:
        assert port_a is not None
        if port_b is not None:
            soft_reset_serial_hardware(port_b, baud, hold_rst=True, bench_flags=BENCH_CAN_WIRED_AND)

        solo_exec = run_on_serial_hardware(
            port=port_a,
            baud=baud,
            bank_hex_paths={0: can_hex},
            capture_cycles=cap_cycles,
            run_ui=0x00,
            host_mask=0xFE,
            bench_flags=BENCH_CAN_WIRED_AND,
        )
        solo_grade = grade_trace("can_2a", solo_exec)
        solo_no_ack = verify_solo_no_ack(solo_grade)

        if port_b is None:
            raise RuntimeError(
                "--bench can-handshake on physical hardware requires --port <boardA> and --port-b <boardB>"
            )

        run_on_serial_hardware(
            port=port_b,
            baud=baud,
            bank_hex_paths={0: can_hex},
            capture_cycles=cap_cycles,
            run_ui=0x00,
            host_mask=0xFE,
            bench_flags=BENCH_CAN_WIRED_AND,
            hold_reset_after=False,
        )
        conn_exec = run_on_serial_hardware(
            port=port_a,
            baud=baud,
            bank_hex_paths={0: can_hex},
            capture_cycles=cap_cycles,
            run_ui=0x00,
            host_mask=0xFE,
            bench_flags=BENCH_CAN_WIRED_AND,
            hold_reset_after=False,
        )
        conn_grade = grade_trace("can_2a", conn_exec)
        b_pins = read_pins_on_serial_hardware(port_b, baud)
        conn_a_status = conn_grade["uo_status"]
        conn_b_status = f"0x{b_pins['uo_out']:02x}"

    if conn_a_status != "0x41" or conn_b_status != "0xc1":
        raise AssertionError(
            f"FAIL [can-handshake] expected connected statuses A=0x41 (STAT_TX_ACK) & B=0xc1 (STAT_RX_OK), "
            f"got A={conn_a_status}, B={conn_b_status}"
        )

    evidence = {
        "schema": "icepi-zero-bench-evidence/v1",
        "bench": "can-handshake",
        "pass": True,
        "platform": "fpga_rtl_sim_rehearsal" if sim_loopback else "fpga",
        "is_silicon": False,
        "is_physical_fpga_run": not sim_loopback,
        "board": "2x Icepi Zero v1.3 (Lattice ECP5 LFE5U-25F-6BG256C)",
        "clock_note": (
            "Board A = 50.000 MHz, Board B = 50.050 MHz (+1000 ppm offset) in simulation rehearsal"
            if sim_loopback
            else "Independent 50.000 MHz crystal oscillators on Board A and Board B"
        ),
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "program": repo_rel(can_hex),
        "pm_crc": f"0x{can_crc:04x}",
        "wiring": {
            "can_transceivers": "none (direct 3-wire female-to-female jumper harness)",
            "common_gnd": "Board A Header Pin 25 <-> Board B Header Pin 25",
            "a_to_b": "Board A Header Pin 24 (uo_out_pad[0] CAN_TXD) -> Board B Header Pin 3 (ui_ext_in[2] PULLMODE=UP)",
            "b_to_a": "Board B Header Pin 24 (uo_out_pad[0] CAN_TXD) -> Board A Header Pin 3 (ui_ext_in[2] PULLMODE=UP)",
        },
        "solo_no_ack": solo_no_ack,
        "connected_ack": {
            "board_a_status": conn_a_status,
            "board_b_status": conn_b_status,
            "grade": conn_grade,
        },
        "wrapper_disclosure": (
            "The wired-AND gate (`own_can_txd & ui_ext_in[2]`, with `own_can_txd` forced to `1` "
            "outside `run_phase`) and 2-FF input synchronizer live strictly in the FPGA bench wrapper "
            "(`fpga/icepi_zero/icepi_zero_top.v` + `host_bridge.v`), standing in for external CAN "
            "transceivers and a shared wired-AND bus while `src/` and `rtl/` remain 100% unmodified."
        ),
    }
    if not publish:
        return evidence
    json_path, md_path = _write_bench_evidence("can-handshake", evidence, evidence_out)
    print(
        f"PASS [can-handshake] platform={evidence['platform']} solo={solo_no_ack['board_a_status']} "
        f"connected_A={conn_a_status} connected_B={conn_b_status} "
        f"evidence={repo_rel(json_path)} ({repo_rel(md_path)})"
    )
    return evidence


def run_turnkey_identify(
    *,
    sim_loopback: bool,
    port_a: Optional[str],
    port_b: Optional[str],
    baud: int,
    flash_image_path: Optional[Path],
    external_flash: bool,
    evidence_out: Optional[Path],
    on_first_phase=None,
    publish: bool = True,
) -> Dict[str, object]:
    """Slot 1 is a crossed UART hop, slot 2 a CAN handshake with Board B
    booted (`strap = 01`) from the wrapper's flash BRAM at address 0.

    The flash holds the 512-byte `can_2a` boot image, not the emulator
    layout: the layout's boot slot is the supervisor's (#866), and the
    BRAM's 4,096 bytes hold less than the layout, which goes to the
    external module. `external_flash` is refused (issue #984): nothing may
    boot `can_2a` with that module wired, since the image drives the flash
    pins after boot (DR 0030, section 6)."""
    if external_flash:
        raise RuntimeError(EXTERNAL_FLASH_REFUSED)
    uart_tx_hex = REPO_ROOT / "firmware" / "build" / "uart_tx.hex"
    uart_rx_hex = REPO_ROOT / "firmware" / "build" / "uart_rx.hex"
    can_hex = REPO_ROOT / "firmware" / "build" / "can_2a.hex"

    uart_tx_words = parse_hex_words(uart_tx_hex)
    uart_rx_words = parse_hex_words(uart_rx_hex)
    can_words = parse_hex_words(can_hex)

    uart_tx_crc = compute_pm_crc(uart_tx_words)
    uart_rx_crc = compute_pm_crc(uart_rx_words)
    can_crc = compute_pm_crc(can_words)

    if flash_image_path is not None:
        flash_bytes = flash_image_path.read_bytes()
        flash_source = repo_rel(flash_image_path)
    else:
        flash_bytes = mkflash.build(can_words)
        problems = mkflash.check(flash_bytes)
        if problems:
            raise AssertionError(f"mkflash self-check failed on can_2a.hex: {problems}")
        flash_source = "mkflash(firmware/build/can_2a.hex)"

    flash_crc = compute_bytes_crc16(flash_bytes)
    flash_boot_listen_cycles = 95_000  # 58,793 SPI boot cycles + ~28,500 initial TX -> waiting in rx_sof

    def verify_uart_slot(uart_grade, b_uart_pins):
        b_rx_byte = f"0x{b_uart_pins['uo_out']:02x}"
        b_frame_err = bool(b_uart_pins["uio_out"] & 0x04)
        if b_rx_byte != "0xa5" or b_frame_err:
            raise AssertionError(
                f"FAIL [identify] Board B UART RX expected 0xa5 with frame_err=False, "
                f"got {b_rx_byte} (frame_err={b_frame_err})"
            )

        result = {
            "board_a_program": repo_rel(uart_tx_hex),
            "board_b_program": repo_rel(uart_rx_hex),
            "board_b_host_mask": "0xfd",
            "board_b_rx_byte": b_rx_byte,
            "board_b_framing_error": b_frame_err,
            "grade": uart_grade,
        }
        if on_first_phase is not None:
            on_first_phase(result)
        return result

    if sim_loopback:
        lines: List[str] = []

        def tx(target: str, pkt: bytes) -> None:
            for b in pkt:
                lines.append(f"{target} {b:02x}")

        # Slot 1: Crossed UART (`W 02`: Pin 24 -> Pin 28, `host_mask = 0xFD` on Board B)
        lines.append("W 02")
        tx("B", HostBridgeCodec.encode_ping())
        lines.append("b 8")
        tx("B", HostBridgeCodec.encode_set_cfg(0x00, 0x00, 0xFD))
        lines.append("b 5")
        tx("B", HostBridgeCodec.encode_set_bench(BENCH_GATE_UO0_IDLE))
        lines.append("b 3")
        tx("B", HostBridgeCodec.encode_stage_prog(uart_rx_words))
        lines.append("b 6")
        tx("B", HostBridgeCodec.encode_exec(uart_rx_crc, 400, hold_reset_after=False))
        lines.append("b 7")

        tx("A", HostBridgeCodec.encode_ping())
        lines.append("a 8")
        tx("A", HostBridgeCodec.encode_set_cfg(0x00, 0x00, 0xFF))
        lines.append("a 5")
        tx("A", HostBridgeCodec.encode_set_bench(BENCH_GATE_UO0_IDLE))
        lines.append("a 3")
        tx("A", HostBridgeCodec.encode_stage_prog(uart_tx_words))
        lines.append("a 6")
        tx("A", HostBridgeCodec.encode_exec(uart_tx_crc, DEFAULT_CAPTURE_CYCLES["uart_tx"], hold_reset_after=False))
        lines.append("a 7")
        tx("A", HostBridgeCodec.encode_read_trace(0, 2048))
        lines.append("X")
        tx("B", HostBridgeCodec.encode_read_pins())
        lines.append("b 8")

        # Slot 2: Switch to CAN 2.0A (`W 01`: Pin 24 <-> Pin 3) with Board B booting from
        # SPI flash (`strap = 01`, `0x03` READ) out of the wrapper's DP16KD flash responder!
        lines.append("W 01")
        tx("B", HostBridgeCodec.encode_set_cfg(0x00, 0x20, 0xFE))  # ui_in[6:5] = 01 (SPI flash boot)
        lines.append("b 5")
        tx("B", HostBridgeCodec.encode_set_bench(BENCH_CAN_WIRED_AND | BENCH_FLASH_EMU_EN))
        lines.append("b 3")
        tx("B", HostBridgeCodec.encode_stage_flash(0x0000, flash_bytes))
        lines.append("b 6")
        tx(
            "B",
            HostBridgeCodec.encode_exec(
                0x0000,
                flash_boot_listen_cycles,
                serial_load=False,
                check_crc=False,
                run_capture=True,
                hold_reset_after=False,
            ),
        )
        lines.append("b 7")

        tx("A", HostBridgeCodec.encode_set_cfg(0x00, 0x00, 0xFE))
        lines.append("a 5")
        tx("A", HostBridgeCodec.encode_set_bench(BENCH_CAN_WIRED_AND))
        lines.append("a 3")
        tx("A", HostBridgeCodec.encode_stage_prog(can_words))
        lines.append("a 6")
        tx("A", HostBridgeCodec.encode_exec(can_crc, DEFAULT_CAPTURE_CYCLES["can_2a"], hold_reset_after=False))
        lines.append("a 7")
        tx("A", HostBridgeCodec.encode_read_trace(0, 2048))
        lines.append("X")
        tx("B", HostBridgeCodec.encode_read_pins())
        lines.append("b 8")

        cur_a, cur_b = _run_twoboard_iverilog_script(lines)

        # Decode Board A responses
        HostBridgeCodec.decode_ping(cur_a.take(8))
        HostBridgeCodec.decode_set_cfg(cur_a.take(5))
        HostBridgeCodec.decode_set_bench(cur_a.take(3))
        HostBridgeCodec.decode_stage_prog(cur_a.take(6))
        st_uart_a, crc_uart_a, _ = HostBridgeCodec.decode_exec(cur_a.take(7))
        recs_uart_a = cur_a.take_trace()
        uart_exec_a = ExecResult(
            "uart_tx.hex", len(uart_tx_words), uart_tx_crc, uart_tx_crc, crc_uart_a, st_uart_a, recs_uart_a
        )
        uart_grade = grade_trace("uart_tx", uart_exec_a)

        # Decode Board B responses
        HostBridgeCodec.decode_ping(cur_b.take(8))
        HostBridgeCodec.decode_set_cfg(cur_b.take(5))
        HostBridgeCodec.decode_set_bench(cur_b.take(3))
        HostBridgeCodec.decode_stage_prog(cur_b.take(6))
        HostBridgeCodec.decode_exec(cur_b.take(7))
        b_uart_pins = HostBridgeCodec.decode_read_pins(cur_b.take(8))
        uart_slot = verify_uart_slot(uart_grade, b_uart_pins)

        HostBridgeCodec.decode_set_cfg(cur_a.take(5))
        HostBridgeCodec.decode_set_bench(cur_a.take(3))
        HostBridgeCodec.decode_stage_prog(cur_a.take(6))
        st_can_a, crc_can_a, _ = HostBridgeCodec.decode_exec(cur_a.take(7))
        recs_can_a = cur_a.take_trace()
        can_exec_a = ExecResult(
            "can_2a.hex", len(can_words), can_crc, can_crc, crc_can_a, st_can_a, recs_can_a
        )
        can_grade = grade_trace("can_2a", can_exec_a)
        cur_a.assert_done()

        HostBridgeCodec.decode_set_cfg(cur_b.take(5))
        HostBridgeCodec.decode_set_bench(cur_b.take(3))
        fcnt_b, fcrc_b = HostBridgeCodec.decode_stage_flash(cur_b.take(6))
        if (fcnt_b, fcrc_b) != (len(flash_bytes), flash_crc):
            raise AssertionError(f"Board B STAGE_FLASH mismatch: {(fcnt_b, fcrc_b)} != {(len(flash_bytes), flash_crc)}")
        st_boot_b, _, _ = HostBridgeCodec.decode_exec(cur_b.take(7))
        if not (st_boot_b & 0x02):
            raise AssertionError(f"Board B failed strap=01 SPI flash boot: status=0x{st_boot_b:02x}")
        b_can_pins = HostBridgeCodec.decode_read_pins(cur_b.take(8))
        cur_b.assert_done()
    else:
        if port_a is None or port_b is None:
            raise RuntimeError(
                "--bench identify on physical hardware requires --port <boardA> and --port-b <boardB>"
            )
        run_on_serial_hardware(
            port=port_b,
            baud=baud,
            bank_hex_paths={0: uart_rx_hex},
            capture_cycles=400,
            run_ui=0x00,
            host_mask=0xFD,
            bench_flags=BENCH_GATE_UO0_IDLE,
            hold_reset_after=False,
        )
        uart_exec_a = run_on_serial_hardware(
            port=port_a,
            baud=baud,
            bank_hex_paths={0: uart_tx_hex},
            capture_cycles=DEFAULT_CAPTURE_CYCLES["uart_tx"],
            run_ui=0x00,
            host_mask=0xFF,
            bench_flags=BENCH_GATE_UO0_IDLE,
            hold_reset_after=False,
        )
        uart_grade = grade_trace("uart_tx", uart_exec_a)
        b_uart_pins = read_pins_on_serial_hardware(port_b, baud)
        uart_slot = verify_uart_slot(uart_grade, b_uart_pins)

        run_on_serial_hardware(
            port=port_b,
            baud=baud,
            bank_hex_paths={},
            capture_cycles=flash_boot_listen_cycles,
            run_ui=0x20,  # strap = 01 (SPI flash boot)
            host_mask=0xFE,
            bench_flags=BENCH_CAN_WIRED_AND | BENCH_FLASH_EMU_EN,
            flash_image_bytes=flash_bytes,
            serial_load=False,
            check_crc=False,
            hold_reset_after=False,
        )
        can_exec_a = run_on_serial_hardware(
            port=port_a,
            baud=baud,
            bank_hex_paths={0: can_hex},
            capture_cycles=DEFAULT_CAPTURE_CYCLES["can_2a"],
            run_ui=0x00,
            host_mask=0xFE,
            bench_flags=BENCH_CAN_WIRED_AND,
            hold_reset_after=False,
        )
        can_grade = grade_trace("can_2a", can_exec_a)
        b_can_pins = read_pins_on_serial_hardware(port_b, baud)

    can_a_status = can_grade["uo_status"]
    can_b_status = f"0x{b_can_pins['uo_out']:02x}"
    if can_a_status != "0x41" or can_b_status != "0xc1":
        raise AssertionError(
            f"FAIL [identify] strap=01 SPI-flash-booted CAN handshake expected A=0x41 & B=0xc1, "
            f"got A={can_a_status}, B={can_b_status}"
        )

    evidence = {
        "schema": "icepi-zero-bench-evidence/v1",
        "bench": "identify",
        "pass": True,
        "platform": "fpga_rtl_sim_rehearsal" if sim_loopback else "fpga",
        "is_silicon": False,
        "is_physical_fpga_run": not sim_loopback,
        "sequencing_mode": (
            "custom_flash_image"
            if flash_image_path is not None
            else "two_protocol_uart_plus_strap01_spi_flash_can_rehearsal"
        ),
        "flash_hardware": "fpga_wrapper_dp16kd_0x03_spi_flash_bram",
        "flash_image": {
            "source": flash_source,
            "bytes": len(flash_bytes),
            "crc16_xmodem": f"0x{flash_crc:04x}",
        },
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "uart_slot": uart_slot,
        "can_flash_boot_slot": {
            "board_a_program": repo_rel(can_hex),
            "board_b_boot_strap": "01 (SPI Mode 0 0x03 READ from address 0x000000)",
            "board_a_status": can_a_status,
            "board_b_status": can_b_status,
            "grade": can_grade,
        },
        "wrapper_disclosure": (
            "CAN wired-AND (`own_can_txd & ui_ext_in[2]`) and optional `0x03` SPI flash BRAM "
            "live strictly in `fpga/icepi_zero/` outside `tt_um_2amlogic_protocol_emulator`; "
            "`src/` and `rtl/` are 100% unmodified."
        ),
    }
    if not publish:
        return evidence
    json_path, md_path = _write_bench_evidence("identify", evidence, evidence_out)
    print(
        f"PASS [identify] platform={evidence['platform']} uart_rx={uart_slot['board_b_rx_byte']} "
        f"flash_can_A={can_a_status} flash_can_B={can_b_status} "
        f"evidence={repo_rel(json_path)} ({repo_rel(md_path)})"
    )
    return evidence


@contextmanager
def _hop_evidence_attempt(
    evidence_json: Path, publish_status: Callable[..., Dict[str, object]], hop_trace: Optional[Path],
) -> Iterator[None]:
    """Serialize all status, schedule and truth writes for a shared evidence stem."""
    # Close releases the OS lock, including on an exception or process exit.
    # Unlinking the file could strand waiters on a different inode.
    with evidence_json.with_suffix(".lock").open("a+b") as lock:
        if sys.platform == "win32":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        publish_status("pending", None)
        try:
            yield
        except Exception as exc:
            diagnostic = str(exc) or type(exc).__name__
            publish_status("failed", False, error=diagnostic,
                           **({"analyzer_trace": repo_rel(hop_trace)} if hop_trace else {}))
            if not str(exc):
                raise RuntimeError(diagnostic) from exc
            raise


def run_turnkey_hop(
    *,
    sim_loopback: bool,
    port_a: Optional[str],
    port_b: Optional[str],
    hop_trace: Optional[Path],
    baud: int,
    seed: int,
    num_slots: int,
    mean_interval_s: float,
    reload_mode: str,
    evidence_out: Optional[Path],
) -> Dict[str, object]:
    """Turnkey Board A seeded random protocol-hopping run (`--bench hop`, Issue #887)."""
    import board_a_hopper as hopper

    json_path, md_path = _resolve_evidence_paths("hop", evidence_out)
    truth_path = json_path.with_suffix(".truth.jsonl")
    schedule_path = json_path.with_suffix(".schedule.json")
    la_path = json_path.with_suffix(".la.txt")
    if hop_trace and hop_trace.resolve() in {p.resolve() for p in (json_path, md_path, truth_path, schedule_path)}:
        raise ValueError("the analyzer input and hop evidence must use separate files")

    attempt_id = uuid4().hex
    evidence_header = {
        "schema": "icepi-zero-bench-evidence/v1",
        "bench": "hop",
        "attempt_id": attempt_id,
        "platform": "fpga_rtl_sim_rehearsal" if sim_loopback else "fpga",
        "is_silicon": False,
        "is_physical_fpga_run": not sim_loopback,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }

    def publish_status(status: str, passed: Optional[bool], **details: object) -> Dict[str, object]:
        evidence = {**evidence_header, **details, "status": status, "pass": passed}
        _write_bench_evidence("hop", evidence, evidence_out)
        truth_path.write_text(json.dumps({
            **details, "type": "attempt_status", "status": status, "attempt_id": attempt_id,
        }) + "\n", encoding="utf-8")
        return evidence

    with _hop_evidence_attempt(json_path, publish_status, hop_trace):
        if sim_loopback:
            if hop_trace or port_a or port_b:
                raise ValueError("--sim-loopback cannot be combined with physical hop options")
            with tempfile.TemporaryDirectory(prefix="icepi_hop_bench_") as tmp:
                sim_res = hopper.run_twoboard_seeded_hop_simulation(
                    seed=seed,
                    num_slots=num_slots,
                    reload_mode=reload_mode,
                    inject_wrong_uart_reply=False,
                    out_dir=Path(tmp),
                    attempt_id=attempt_id,
                )
                shutil.copyfile(sim_res["truth_log_path"], truth_path)
                shutil.copyfile(sim_res["la_trace_path"], la_path)
            res_body = sim_res
        elif hop_trace:
            if port_a or port_b:
                raise ValueError("--hop-trace decodes a completed capture without serial ports")
            la_path = hop_trace
            res_body = hopper.decode_hardware_hop_capture(
                schedule_path, hop_trace, truth_path, attempt_id=attempt_id,
            )
        else:
            if port_a is None or port_b is None:
                raise ValueError("a physical hop requires --port <boardA> and --port-b <boardB>")
            acquisition = hopper.run_hardware_board_a_hopper(
                port_a=port_a,
                port_b=port_b,
                baud=baud,
                seed=seed,
                num_slots=num_slots,
                mean_interval_s=mean_interval_s,
                jitter_pct=0.25,
                reload_mode=reload_mode,
                schedule_path=schedule_path,
            )
            print(f"CAPTURE PENDING [hop] schedule={repo_rel(schedule_path)}. "
                  "Export the continuous analyzer recording and supply it with --hop-trace.")
            return publish_status("capture_pending", None, acquisition_id=acquisition["acquisition_id"],
                                  schedule=repo_rel(schedule_path))

        evidence: Dict[str, object] = {
            **evidence_header,
            "status": "completed",
            "pass": bool(res_body["pass"]),
            "acquisition_id": res_body["acquisition_id"],
            "trace_sha256": res_body["trace_sha256"],
            "prng": res_body["prng"],
            "seed": res_body["seed"],
            "reload_mode": res_body["reload_mode"],
            "mean_interval_s": res_body["schedule_config"]["mean_interval_s"],
            "board_b_image": res_body.get("board_b_image"),
            "replies_correct": res_body["replies_correct"],
            "verifier_audit": res_body["verifier_audit"],
            "failure_reason": res_body["failure_reason"],
            "slots": res_body["slots"],
            "exchange_count": res_body["exchange_count"],
            "truth_log": repo_rel(truth_path),
            "analyzer_trace": repo_rel(la_path),
            "wrapper_disclosure": (
                "Zero-contention 4+4 one-way inter-board lanes (`uo_out_pad[7:4] -> ui_ext_in[4:1]`, "
                "`PULLMODE=UP`), Board B fixed protocol-blind lane combiner (`bench_cfg = 0x08`), and "
                "Board A's logic-analyzer-only switch-marker pin (`uo_out_pad[3]`, Header Pin 23) live "
                "strictly in `fpga/icepi_zero/` outside `tt_um_2amlogic_protocol_emulator`; "
                "`src/` and `rtl/` are 100% unmodified."
            ),
        }
        _write_bench_evidence("hop", evidence, evidence_out)
        label = "PASS" if evidence["pass"] else "FAIL"
        print(
            f"{label} [hop] platform={evidence['platform']} seed={evidence['seed']} reload={evidence['reload_mode']} "
            f"slots={len(res_body['slots'])} exchanges={res_body['exchange_count']} "
            f"truth_log={repo_rel(truth_path)} evidence={repo_rel(json_path)}"
            + (f" ({evidence['failure_reason']})" if evidence["failure_reason"] else "")
        )
        return evidence


# ===========================================================================
# CLI Entrypoint
# ===========================================================================


def parse_pair(raw: str) -> tuple[str, str]:
    endpoints = raw.split(",")
    if len(endpoints) != 2 or not all(endpoints):
        raise argparse.ArgumentTypeError("expected two board endpoints separated by a comma")
    return endpoints[0], endpoints[1]


def validate_endpoints(
    parser: argparse.ArgumentParser, endpoints: Sequence[str], *, simulate: bool, flash: bool
) -> None:
    """Check all boards before any worker can program or open a UART."""
    multiple = len(endpoints) > 1
    programmers = set()
    uarts = set()
    try:
        for endpoint in endpoints:
            if not endpoint:
                parser.error("board endpoints must not be empty")
            host, device = split_endpoint(endpoint)
            # Rehearsal labels need no local devices or SSH configuration.
            target = None
            if host is not None and multiple:
                target = host.rsplit("@", 1)[-1].lower() if simulate else ssh_target(host)
            if flash and multiple and target is None:
                parser.error("programming multiple boards requires one Icepi per SSH host; "
                             "program locally attached boards individually with --ftdi-serial")
            path = local_device(device) if host is None and not simulate else Path(device)
            uart = (target, path)
            if uart in uarts:
                parser.error("board endpoints must name separate boards")
            uarts.add(uart)
            if flash and multiple:
                if target in programmers:
                    parser.error("programming multiple boards requires one Icepi per SSH host")
                programmers.add(target)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))


def program_endpoint(args: argparse.Namespace, port: str | None) -> None:
    flash_bitstream(args.bitstream, write_flash=args.write_flash, ftdi_serial=args.ftdi_serial,
                    endpoint=port, stacked_pi_guard=args.stacked_pi_guard)


def run_bench(args: argparse.Namespace, port_a: str | None, port_b: str | None, *, publish: bool = True, on_first_phase=None) -> dict:
    options = {"sim_loopback": args.sim_loopback, "baud": args.baud, "evidence_out": args.evidence_out,
               "publish": publish}
    if args.bench == "smoke":
        return run_turnkey_smoke(port=port_a, **options)
    if args.bench == "hop":
        return run_turnkey_hop(
            sim_loopback=args.sim_loopback, port_a=port_a, port_b=port_b, hop_trace=args.hop_trace,
            baud=args.baud, seed=args.seed, num_slots=args.slots, mean_interval_s=args.mean_interval_s,
            reload_mode=args.reload_mode, evidence_out=args.evidence_out,
        )
    options["on_first_phase"] = on_first_phase
    if args.bench == "can-handshake":
        return run_turnkey_can_handshake(port_a=port_a, port_b=port_b, **options)
    if args.bench == "identify":
        return run_turnkey_identify(port_a=port_a, port_b=port_b, flash_image_path=args.flash_image,
                                   external_flash=args.external_flash, **options)
    raise ValueError(f"unknown bench {args.bench!r}")


def parse_u8_int(raw: str) -> int:
    try:
        val = int(raw, 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid integer {raw!r}") from exc
    if not 0 <= val <= 0xFF:
        raise argparse.ArgumentTypeError(f"byte value {raw!r} out of range 0x00..0xFF")
    return val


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
        help="with --flash, write persistently to the onboard SPI configuration flash",
    )
    ap.add_argument(
        "--ftdi-serial",
        type=nonempty_ftdi_serial,
        help="optional FT231X USB serial number passed as --ftdi-serial to openFPGALoader when multiple boards are attached",
    )
    ap.add_argument(
        "--verify-bitstream",
        action="store_true",
        help="compute and print SHA-256 of --bitstream against fpga/icepi_zero/build_metrics.json",
    )
    ap.add_argument(
        "--bitstream",
        type=Path,
        default=SCRIPT_DIR / "build" / "icepi_zero.bit",
        help="path to ECP5 bitstream (default: fpga/icepi_zero/build/icepi_zero.bit)",
    )
    ap.add_argument(
        "--port",
        help="serial device for Board A USB-UART ('Flash' USB-C port, local device or ssh://[user@]pi/dev/ttyUSB0)",
    )
    ap.add_argument(
        "--port-b",
        help="serial device for Board B USB-UART in two-board --bench can-handshake / identify runs",
    )
    ap.add_argument(
        "--read-pins",
        action="store_true",
        help="query live DUT + 40-pin header input levels over --port without resetting the DUT",
    )
    ap.add_argument(
        "--baud",
        type=int,
        default=DEFAULT_BAUD,
        help=f"USB-UART baud rate (default: {DEFAULT_BAUD})",
    )
    ap.add_argument(
        "--host-mask",
        type=parse_u8_int,
        default=0xFF,
        help="8-bit ui_in host override mask (1=host run_ui, 0=40-pin header ui_ext_in; default: 0xFF)",
    )
    ap.add_argument(
        "--can-wired-and",
        action="store_true",
        help="enable FPGA-wrapper CAN wired-AND (own run_phase CAN_TXD & Header Pin 3 ui_ext_in[2])",
    )
    ap.add_argument(
        "--flash-image",
        type=Path,
        default=None,
        help="optional .flash.bin image (up to 16,384 bytes, including the 12,288-byte DR 0030 layout) "
             "to stage at 0 of the wrapper's 0x03 SPI flash BRAM",
    )
    ap.add_argument(
        "--external-flash",
        action="store_true",
        help="refused for --bench identify (kept so an old command names the reason): can_2a drives "
             "uio[0..3] after boot, so it must not boot from a wired W25Q128JV module (#984, #870)",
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
        "--boot-rom",
        action="store_true",
        help="release DUT into on-chip Boot ROM (MODE=0) instead of shifting --program over serial load",
    )
    ap.add_argument(
        "--bench",
        choices=("smoke", "can-handshake", "identify", "hop"),
        default=None,
        help="run one-command turnkey bench verification (prints PASS/FAIL and saves .json + .md evidence)",
    )
    ap.add_argument(
        "--seed",
        type=int,
        default=887001,
        help="non-negative integer PRNG seed for --bench hop (default: 887001)",
    )
    ap.add_argument(
        "--slots",
        type=int,
        default=8,
        help="number of protocol/silence/noise hop slots for --bench hop (default: 8)",
    )
    ap.add_argument(
        "--mean-interval-s",
        type=float,
        default=60.0,
        help="mean seconds between switches for live --bench hop (default: 60.0; use 10.0 for long/video runs)",
    )
    ap.add_argument(
        "--reload-mode",
        choices=("supervisor", "host-bridge"),
        default="supervisor",
        help="Board A reload mechanism for --bench hop: 'supervisor' (#866 SPI flash) or 'host-bridge' (USB-UART)",
    )
    ap.add_argument(
        "--hop-trace", type=Path,
        help="grade a physical hop from the complete analyzer transition file and saved schedule",
    )
    ap.add_argument(
        "--build-board-a-flash",
        type=Path,
        default=None,
        help="write Board A's 5-slot SPI flash image (supervisor + director + uart_sender + can_sender + noise) to PATH",
    )
    ap.add_argument(
        "--evidence-out",
        type=Path,
        default=None,
        help="output path stem for --bench structured evidence (.json and .md)",
    )
    ap.add_argument(
        "--sim-loopback",
        action="store_true",
        help="run full end-to-end iverilog UART loopback + reference-model grading",
    )
    ap.add_argument("--pair", action="append", type=parse_pair, metavar="A,B",
                    help="run a bench worker for this pair of endpoints (repeatable)")
    ap.add_argument("--repeat", type=int, default=1, help="bench iterations per --pair")
    ap.add_argument("--stacked-pi-guard", action="store_true",
                    help="check GPIO8..27 on a local Pi before programming (automatic for SSH)")
    args = ap.parse_args(argv)

    # Reject impossible hop combinations before anything is written, programmed or opened.
    if args.hop_trace:
        if args.bench != "hop":
            ap.error("--hop-trace requires --bench hop")
        if (args.sim_loopback or args.flash or args.write_flash or args.read_pins
                or args.port is not None or args.port_b is not None):
            ap.error("--hop-trace decodes a completed capture offline; it cannot be combined with "
                     "--sim-loopback, serial ports or programming options")
    if args.bench == "hop" and args.sim_loopback and (args.port is not None or args.port_b is not None):
        ap.error("--sim-loopback cannot be combined with physical hop options")
    if args.bench == "hop" and args.flash:
        ap.error("--bench hop cannot be combined with --flash: reconfiguring Board B leaves its "
                 "detector in reset; program the boards and start B's image before the hop")

    if not (
        args.flash
        or args.verify_bitstream
        or args.port
        or args.sim_loopback
        or args.bench
        or args.build_board_a_flash
    ):
        ap.error(
            "specify at least one action: --bench <mode>, --sim-loopback, --flash, --verify-bitstream, "
            "--build-board-a-flash, or --port <dev>"
        )

    if args.build_board_a_flash:
        import board_a_hopper as hopper

        flash_img = hopper.build_board_a_flash_image(include_noise_slot=True)
        args.build_board_a_flash.parent.mkdir(parents=True, exist_ok=True)
        args.build_board_a_flash.write_bytes(flash_img)
        print(
            f"OK: wrote {len(flash_img)}-byte Board A supervisor flash image to {args.build_board_a_flash}"
        )
        if not (args.flash or args.verify_bitstream or args.port or args.sim_loopback or args.bench):
            return 0

    if args.verify_bitstream:
        print(json.dumps(compute_bitstream_sha256(args.bitstream), indent=2))

    if args.external_flash and args.bench == "identify":
        print(f"FAIL [identify] {EXTERNAL_FLASH_REFUSED}")
        return 1

    if args.pair:
        if not args.bench or args.port or args.port_b or args.read_pins or args.program or args.boot_rom:
            ap.error("--pair requires --bench and supplies both board endpoints")
        if args.repeat < 1:
            ap.error("--repeat must be positive")
        if args.bench == "hop":
            ap.error("--pair does not support --bench hop")
        endpoints = [port for pair in args.pair for port in pair]
        if args.flash and args.sim_loopback:
            ap.error("--flash cannot be combined with a --pair rehearsal")
        validate_endpoints(ap, endpoints, simulate=args.sim_loopback, flash=args.flash)
        from icepi_pairs import run_pairs

        json_path, md_path = _resolve_evidence_paths(f"{args.bench}-pairs", args.evidence_out)
        return run_pairs(
            args.pair, bench=args.bench, repeat=args.repeat, simulate=args.sim_loopback,
            program=partial(program_endpoint, args) if args.flash else None,
            run_bench=partial(run_bench, args, publish=False), json_path=json_path, md_path=md_path,
        )
    if args.repeat != 1:
        ap.error("--repeat requires --pair")

    # Resolve the board list for the selected operation before touching hardware.
    two_board_bench = (args.bench in ("can-handshake", "identify", "hop")
                       and not (args.sim_loopback or args.hop_trace))
    if args.port_b is not None and not two_board_bench:
        ap.error("--port-b requires a hardware --bench can-handshake, identify or hop run")
    if args.read_pins and not args.port:
        ap.error("--read-pins requires --port <dev>")
    if two_board_bench and not (args.port and args.port_b):
        ap.error(f"--bench {args.bench} requires --port <boardA> and --port-b <boardB>")
    if args.bench and not (args.sim_loopback or args.port or args.hop_trace):
        ap.error(f"--bench {args.bench} requires either --sim-loopback (rehearsal) or --port <dev> (hardware)")
    if args.flash and args.bench and args.sim_loopback:
        ap.error("--flash cannot be combined with a bench rehearsal")

    ports = [port for port in (args.port, args.port_b) if port is not None]
    rehearsal = args.sim_loopback and not (args.flash or args.read_pins)
    validate_endpoints(ap, ports, simulate=rehearsal, flash=args.flash)

    bank_map = {bank: path for bank, path in enumerate((args.program, args.bank1, args.bank2, args.bank3))
                if path is not None}
    capture = bool(bank_map) or args.boot_rom
    flash_only = args.flash and not (args.bench or capture or args.read_pins or args.sim_loopback)
    if capture and not (args.bench or args.sim_loopback or args.port):
        ap.error("a hardware capture requires --port <dev>")
    if args.port and not (flash_only or args.read_pins or args.bench or capture):
        ap.error("--port requires --program <firmware.hex> (or --boot-rom)")

    if args.flash:
        try:
            for port in ports or [None]:  # no endpoint selects the local FTDI programmer
                program_endpoint(args, port)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            print(f"FAIL [flash] {exc}", file=sys.stderr)
            return 1
        if flash_only:
            return 0

    if args.read_pins:
        pins = read_pins_on_serial_hardware(args.port, args.baud)
        print(json.dumps({k: f"0x{v:02x}" for k, v in pins.items()}, indent=2))
        if not (capture or args.bench):
            return 0

    if args.bench:
        try:
            result = run_bench(args, args.port, args.port_b)
            if args.bench == "hop" and result["pass"] is False:
                return 1
        except Exception as exc:
            print(f"FAIL [{args.bench}] {exc}")
            return 1
        return 0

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
        cap = args.cycles or (
            DEFAULT_CAPTURE_CYCLES[args.grade] if args.grade else 4096
        )
        run_ui = (args.strap & 0x03) << 5
        bench_flags = (
            (BENCH_CAN_WIRED_AND if args.can_wired_and else 0)
            | (BENCH_FLASH_EMU_EN if args.flash_image is not None else 0)
        )
        flash_bytes = args.flash_image.read_bytes() if args.flash_image is not None else None
        exec_res = run_on_serial_hardware(
            port=args.port,
            baud=args.baud,
            bank_hex_paths=bank_map,
            capture_cycles=cap,
            run_ui=run_ui,
            host_mask=args.host_mask,
            bench_flags=bench_flags,
            flash_image_bytes=flash_bytes,
            serial_load=not args.boot_rom,
            check_crc=not args.boot_rom,
        )
        out: Dict[str, object] = {
            "mode": "hardware-serial",
            "port": args.port,
            "program": exec_res.program_name,
            "banks": list(exec_res.loaded_banks),
            "words": exec_res.word_count,
            "host_mask": f"0x{args.host_mask:02x}",
            "bench_flags": f"0x{bench_flags:02x}",
            "expected_crc": f"0x{exec_res.expected_crc:04x}",
            "hw_pm_crc": f"0x{exec_res.hw_crc:04x}",
            "rle_records": len(exec_res.rle_records),
            "captured_cycles": exec_res.total_captured_cycles,
        }
        if args.grade:
            out["grade"] = grade_trace(
                args.grade, exec_res, require_pm_crc=not args.boot_rom
            )
        print(json.dumps(out, indent=2))

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, EOFError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"FAIL {exc}")
