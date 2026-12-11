#!/usr/bin/env python3
# Copyright (c) 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""S.2 Full-Board Digital Twin Hardware-in-the-Loop Co-Simulation Runner.

Constructs and executes a zero-mock, continuous multi-reset `iverilog`/`vvp`
co-simulation of the Tiny Tapeout demo board (`verification/hil_twin/tt_demo_board_twin.v`)
around the real `tt_um_2amlogic_protocol_emulator` ASIC top (RTL + IHP
`RM_IHPSG13_1P_256x16_c2_bm_bist` 256x16 SRAM macro, or `--gl-netlist <path>`
post-PnR gate-level netlist).

All mission phases execute inside ONE unbroken `vvp` simulation process across
hot-swapped `rst_n` cycles on the SAME physical SRAM macro instance:
  * Phase 1 (`spi_flash_boot`): `MODE=0, strap=01` autonomous cold boot from
    the `mole99/qspi-pmod` flash (`mkflash.py` signed `ws2812.hex`, 58,793
    boot-ROM cycles) -> `WCTL RUN` -> live WS2812B frame stream graded by
    `verification/reference_models/spi_flash.py` and `ws2812.py`.
  * Phase 2 (`warm_start`): `MODE=0, strap=10` instant warm-start resume on
    the existing SRAM contents without reloading (2,325 boot-ROM cycles) ->
    live WS2812B frame stream graded by `ws2812.py`.
  * Phase 3 (`corrupted_flash_reject`): `MODE=0, strap=01` fault-injection
    negative control against a 1-bit-corrupted flash bank -> boot ROM detects
    `PM_CRC != 0`, releases all `uio` pins (`uio_oe == 0x00`), and enters
    `HALT` with zero user-code execution.
  * Phase 4 (`uart_boot_nak_and_ack`): `MODE=0, strap=00` UART bootloader
    hot-swap (`434` cycles/bit) -> bad count-complement negative control
    (`0x15` NAK + `PM_CRC = 0x0000`) -> valid `uart_tx.hex` signed frame
    (`0x06` ACK + matching `CRC-16/XMODEM`) -> live 8N1 UART output graded by
    `verification/reference_models/uart.py`.
  * Phase 5 (`serial_load_spi_full_duplex` & `serial_load_i2c_open_drain`):
    `MODE=1` direct serial-load hot-swap -> corrupted-stream `PM_CRC` negative
    control (aborted before dropping `MODE`) -> `spi_mode0.hex` full-duplex
    push-pull exchange graded by `spi.py` + `spi_mosi_timing.py` ->
    `i2c_fast.hex` and `i2c_fast_sr_poll.hex` open-drain transactions against
    the reactive `0x50` I2C target (with register readback `0xB4` and live
    `SCL` clock stretching) graded by `verification/reference_models/i2c.py`.
  * Phase 6 (`multi_engine_hot_swap` + `usb_ls` auto-detection hook):
    auto-detects `verification/reference_models/usb_ls.py` and S.2 DR 0027
    multi-engine artifacts (`rtl/protocol_multi_engine.v` / multi-engine `.hex`
    or `--multi-engine-hex`), executing an additional hot-swap verification
    pass whenever present.
"""

from __future__ import annotations

import argparse
import binascii
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
sys.path.insert(0, str(REPO_ROOT / "verification"))

import loadseq  # noqa: E402
import mkflash  # noqa: E402
import uart_boot_host  # noqa: E402
from firmware_artifacts import parse_cycle_sections, parse_hex_image, total_cycles  # noqa: E402
from reference_models.i2c import check_transfer  # noqa: E402
from reference_models.spi import MODES as SPI_MODES, check_burst  # noqa: E402
from reference_models.spi_flash import SpiFlashModel  # noqa: E402
from reference_models.uart import UartDecoder, UartFrameError  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402
from reference_models.ws2812 import RES_MIN_NS, Ws2812Decoder  # noqa: E402
from spi_mosi_timing import CycleGridPin, grade_mosi_timing, min_setup_hold_cycles  # noqa: E402

CLK_PERIOD_NS = 20.0
F_CLK_HZ = 1e9 / CLK_PERIOD_NS  # 50 MHz nominal board clock
RUN_ENTRY_EDGES = 2

EXPECTED_SPI_BOOT_CYCLES = 58_793
EXPECTED_WARM_START_CYCLES = 2_325
EXPECTED_SPI_FAIL_CYCLES = 58_778
UART_BOOT_BIT_CYCLES = 434

# Board Pmod mux modes matching verification/hil_twin/tt_demo_board_twin.v
PMOD_NONE = 0
PMOD_QSPI_FLASH = 1
PMOD_SPI_PERIPH = 2
PMOD_I2C_TARGET = 3

# Pin assignments (DR 0010 / DR 0013 / mole99 qspi-pmod)
QSPI_CS0_BIT = 0
QSPI_MOSI_BIT = 1
QSPI_MISO_BIT = 2
QSPI_SCK_BIT = 3

SPI_CS_BIT = 0
SPI_MOSI_BIT = 1
SPI_MISO_BIT = 2
SPI_SCLK_BIT = 3

I2C_SCL_BIT = 2
I2C_SDA_BIT = 3

WS2812_DIN_BIT = 7
UART_TX_BIT = 0

DEFAULT_SUMMARY_OUT = Path("docs/data/digital_twin_hil_summary.json")


@dataclass(frozen=True)
class PinEvent:
    """Single cycle-stamped board transition captured by `tt_demo_board_twin.v`."""

    phase_id: int
    global_cycle: int
    phase_edge: int
    ui_in: int
    uo_out: int
    uio_bin: int
    uio_oe: int
    uio_out: int
    uio_4state: str  # 8 chars MSB..LSB ('0','1','z','x'), uio_4state[7 - bit] is pin `bit`

    @property
    def t_ns(self) -> float:
        return self.phase_edge * CLK_PERIOD_NS

    def uo_bit(self, bit: int) -> int:
        return (self.uo_out >> bit) & 1

    def uio_bit(self, bit: int) -> int:
        return (self.uio_bin >> bit) & 1

    def uio_char(self, bit: int) -> str:
        return self.uio_4state[7 - bit]


def repo_rel(path: Path, repo_root: Path = REPO_ROOT) -> str:
    """Return a clean repo-relative POSIX path (never leaking home directories)."""
    resolved = path.resolve()
    root_resolved = repo_root.resolve()
    try:
        return resolved.relative_to(root_resolved).as_posix()
    except ValueError:
        return path.name


def resolve_pdk_root(explicit_pdk_root: Path | None, repo_root: Path = REPO_ROOT) -> Path:
    """Locate `PDK_ROOT` containing `ihp-sg13cmos5l/` for `--gl-netlist` runs."""
    candidates: list[Path] = []
    if explicit_pdk_root is not None:
        candidates.append(explicit_pdk_root)
    env_pdk = os.environ.get("PDK_ROOT")
    if env_pdk:
        candidates.append(Path(env_pdk))
    klt_bin = shutil.which(os.environ.get("KLT_BIN", "klt"))
    if klt_bin:
        proc = subprocess.run(
            [klt_bin, "pdk", "find", "--pdk", "ihp-sg13cmos5l", "--format", "json"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            try:
                info = json.loads(proc.stdout)
                for key in ("pdk_root", "root"):
                    val = info.get(key)
                    if isinstance(val, str) and val:
                        candidates.append(Path(val))
            except ValueError:
                pass
    for cand in candidates:
        stdcell = (
            cand
            / "ihp-sg13cmos5l"
            / "libs.ref"
            / "sg13cmos5l_stdcell"
            / "verilog"
            / "sg13cmos5l_stdcell.v"
        )
        if stdcell.is_file():
            return cand
        # Handle case where PDK_ROOT points directly at ihp-sg13cmos5l
        alt = cand / "libs.ref" / "sg13cmos5l_stdcell" / "verilog" / "sg13cmos5l_stdcell.v"
        if alt.is_file():
            return cand.parent
    raise RuntimeError(
        "Could not locate IHP SG13CMOS5L PDK Verilog cell models for --gl-netlist; "
        "pass --pdk-root or set PDK_ROOT."
    )


def compile_digital_twin(
    out_dir: Path,
    repo_root: Path = REPO_ROOT,
    gl_netlist: Path | None = None,
    pdk_root: Path | None = None,
) -> tuple[Path, list[str]]:
    """Compile `tt_demo_board_twin.v` + real ASIC RTL (or gate-level netlist) with `iverilog`."""
    iverilog = shutil.which("iverilog") or "/opt/homebrew/bin/iverilog"
    if not Path(iverilog).is_file():
        raise RuntimeError("iverilog not found on PATH or /opt/homebrew/bin/iverilog")

    out_vvp = out_dir / "tt_demo_board_twin.vvp"
    twin_v = repo_root / "verification" / "hil_twin" / "tt_demo_board_twin.v"
    sram_dir = repo_root / "rtl" / "vendor"
    sram_srcs = [
        sram_dir / "RM_IHPSG13_1P_256x16_c2_bm_bist.v",
        sram_dir / "RM_IHPSG13_1P_core_behavioral_bm_bist.v",
    ]

    cmd = [
        iverilog,
        "-g2005",
        "-DFUNCTIONAL",
        f"-I{repo_root / 'src'}",
        "-s",
        "tt_demo_board_twin",
        "-o",
        str(out_vvp),
        str(twin_v),
    ]

    used_sources: list[str] = [repo_rel(twin_v, repo_root)]
    if gl_netlist is not None:
        resolved_pdk = resolve_pdk_root(pdk_root, repo_root)
        ihp = resolved_pdk / "ihp-sg13cmos5l" / "libs.ref"
        gl_cells = [
            ihp / "sg13cmos5l_io" / "verilog" / "sg13cmos5l_io.v",
            ihp / "sg13cmos5l_stdcell" / "verilog" / "sg13cmos5l_stdcell.v",
            ihp / "sg13cmos5l_stdcell" / "verilog" / "sg13cmos5l_udp.v",
        ]
        cmd.extend(["-DGL_TEST", "-DSIM"])
        for cell_v in gl_cells:
            cmd.append(str(cell_v))
        for sv in sram_srcs:
            cmd.append(str(sv))
            used_sources.append(repo_rel(sv, repo_root))
        cmd.append(str(gl_netlist.resolve()))
        used_sources.append(repo_rel(gl_netlist, repo_root))
    else:
        rtl_srcs = [
            *sram_srcs,
            repo_root / "rtl" / "protocol_boot_rom.v",
            repo_root / "rtl" / "protocol_program_memory.v",
            repo_root / "rtl" / "protocol_core.v",
        ]
        # Auto-include S.2 multi-engine RTL module if present on branch
        multi_engine_v = repo_root / "rtl" / "protocol_multi_engine.v"
        if multi_engine_v.is_file():
            rtl_srcs.append(multi_engine_v)
        rtl_srcs.append(repo_root / "src" / "tt_um_2amlogic_protocol_emulator.v")
        for rv in rtl_srcs:
            cmd.append(str(rv))
            used_sources.append(repo_rel(rv, repo_root))

    proc = subprocess.run(cmd, cwd=repo_root, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"iverilog compilation failed (rc={proc.returncode}):\n{proc.stderr}\n{proc.stdout}"
        )
    return out_vvp, used_sources


def build_flash_banks(repo_root: Path = REPO_ROOT) -> tuple[bytes, dict[str, Any]]:
    """Build 4 x 512-byte flash banks using real `firmware/tools/mkflash.py`."""
    ws2812_hex = repo_root / "firmware" / "build" / "ws2812.hex"
    spi0_hex = repo_root / "firmware" / "build" / "spi_mode0.hex"

    ws_words = mkflash.read_hex(ws2812_hex)
    spi_words = mkflash.read_hex(spi0_hex)

    bank0 = mkflash.build(ws_words)
    assert mkflash.check(bank0) == [], f"Bank 0 mkflash check failed: {mkflash.check(bank0)}"

    bank1 = mkflash.build(spi_words)
    assert mkflash.check(bank1) == [], f"Bank 1 mkflash check failed: {mkflash.check(bank1)}"

    # Bank 2: 1-bit fault injection in payload byte 10 (word 5 high byte, bit 0)
    corrupted = bytearray(bank0)
    corrupted[10] ^= 0x01
    bank2 = bytes(corrupted)
    bank2_problems = mkflash.check(bank2)
    assert bank2_problems, "Corrupted flash bank unexpectedly passed mkflash.check!"

    # Bank 3: Unprogrammed 0xFF flash sector
    bank3 = bytes([0xFF]) * (2 * mkflash.WORDS)
    assert mkflash.check(bank3), "Blank 0xFF flash bank unexpectedly passed mkflash.check!"

    all_banks = bank0 + bank1 + bank2 + bank3
    assert len(all_banks) == 2048

    meta = {
        "bank0_ws2812_signature_hex": f"0x{(bank0[-2] << 8) | bank0[-1]:04x}",
        "bank1_spi_mode0_signature_hex": f"0x{(bank1[-2] << 8) | bank1[-1]:04x}",
        "bank2_corrupted_byte_offset": 10,
        "bank2_corrupted_bit_mask": "0x01",
        "bank2_mkflash_check_error": bank2_problems[0],
        "banks_bytes": [bank0, bank1, bank2, bank3],
    }
    return all_banks, meta


class Ws2812StaticInfo:
    """Static cycle-report metadata for `ws2812.hex` without importing cocotb."""

    _ADDR_RE = re.compile(r"^ADDR 0x([0-9A-F]{2}) WORD 0x([0-9A-F]{4}) (.*) cycles=(\d+)$")

    def __init__(self, repo_root: Path = REPO_ROOT) -> None:
        self.hex_path = repo_root / "firmware" / "build" / "ws2812.hex"
        self.cycles_path = repo_root / "firmware" / "build" / "ws2812.cycles.txt"
        self.words = parse_hex_image(self.hex_path)
        report_text = self.cycles_path.read_text(encoding="utf-8")
        rows = []
        for line in report_text.splitlines():
            m = self._ADDR_RE.match(line)
            if m:
                rows.append(
                    (int(m.group(1), 16), int(m.group(2), 16), m.group(3), int(m.group(4)))
                )
        sections = parse_cycle_sections(report_text)
        b0, b1, self.bit_cycles, _ = sections["ws2812_bit"]
        offset = 0
        outs: list[int] = []
        for _addr, _w, text, cyc in rows[b0 : b1 + 1]:
            if text.startswith("OUT UO_OUT"):
                outs.append(offset)
            offset += cyc
        assert len(outs) == 3
        self.t0h_cycles = outs[1] - outs[0]
        self.t1h_cycles = outs[2] - outs[0]

        wctl_idx = next(i for i, r in enumerate(rows) if r[2].startswith("WCTL PM_ADDR"))
        table_addr = rows[wctl_idx - 1][1] & 0xFF
        self.latch_count = rows[4][1] & 0xFF

        data_bytes: list[int] = []
        for w in self.words[table_addr:]:
            if w == 0xF000:
                break
            assert (w >> 8) == 0x10
            data_bytes.append(w & 0xFF)
        assert len(data_bytes) % 3 == 0
        self.pixels = [
            (data_bytes[i], data_bytes[i + 1], data_bytes[i + 2])
            for i in range(0, len(data_bytes), 3)
        ]

        # Exact cycle offset from user-program instruction 0 start to first DIN=1 edge:
        # 3 setup instructions + (2 + latch_count * 258 + 7) latch cycles + 1 OUT = 15,493
        self.latch_cycles = 2 + self.latch_count * 258 + 7
        self.first_din_rise_user_cycles = 3 + self.latch_cycles + 1
        pitch = (24 * len(self.pixels) - 1) * self.bit_cycles + 50 + self.latch_cycles
        self.capture_user_cycles = (3 + self.latch_cycles + 4) + 2 * pitch - 200


class LiveBoardTwinSession:
    """Interactive controller for ONE unbroken `vvp` simulation of `tt_demo_board_twin`."""

    def __init__(
        self,
        tmpdir: Path,
        vvp_img: Path,
        flash_bytes: bytes,
        dump_vcd: bool = False,
    ) -> None:
        self.tmpdir = tmpdir
        self.trace_path = tmpdir / "hil_pin_trace.txt"
        self.vcd_path = tmpdir / "hil_board.vcd"
        (tmpdir / "flash_banks.hex").write_text(
            "\n".join(f"{b:02x}" for b in flash_bytes) + "\n",
            encoding="utf-8",
        )
        vvp_bin = shutil.which("vvp") or "/opt/homebrew/bin/vvp"
        if not Path(vvp_bin).is_file():
            raise RuntimeError("vvp not found on PATH or /opt/homebrew/bin/vvp")

        cmd = [vvp_bin, "-N", str(vvp_img)]
        if dump_vcd:
            cmd.append("+DUMP_VCD=1")
        self._proc = subprocess.Popen(
            cmd,
            cwd=tmpdir,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        banner = self._readline()
        if banner != "READY":
            stderr_out = self._proc.stderr.read() if self._proc.stderr else ""
            raise RuntimeError(f"Unexpected vvp startup banner {banner!r}; stderr:\n{stderr_out}")
        self._trace_offset = 0
        self.reset_cycles_executed = 0

    def _readline(self) -> str:
        assert self._proc.stdout is not None
        while True:
            raw = self._proc.stdout.readline()
            if not raw:
                rc = self._proc.poll()
                stderr_out = self._proc.stderr.read() if self._proc.stderr else ""
                raise RuntimeError(f"vvp terminated unexpectedly (rc={rc}):\n{stderr_out}")
            line = raw.strip()
            if line.startswith(("READY", "OK ", "BYE", "ERR")):
                return line

    def _cmd(self, text: str) -> str:
        assert self._proc.stdin is not None
        self._proc.stdin.write(text + "\n")
        self._proc.stdin.flush()
        reply = self._readline()
        if reply.startswith("ERR"):
            raise RuntimeError(f"Board twin error on {text!r}: {reply}")
        return reply

    def configure_board(
        self,
        pmod_mode: int,
        flash_bank: int = 0,
        i2c_stretch_en: bool = False,
        i2c_pin_map: int = 0,
    ) -> None:
        self._cmd(
            f"C {pmod_mode} {flash_bank} {1 if i2c_stretch_en else 0} {i2c_pin_map}"
        )

    def start_phase(self, phase_id: int) -> int:
        parts = self._cmd(f"P {phase_id}").split()
        return int(parts[3])

    def hot_reset_boot(self, ui_in: int, rst_low_cycles: int = 10) -> dict[str, int]:
        parts = self._cmd(f"B {ui_in:02x} {rst_low_cycles}").split()
        self.reset_cycles_executed += 1
        return {
            "global_cycle": int(parts[2]),
            "phase_edge": int(parts[3]),
            "uo_out": int(parts[4], 16),
        }

    def run_cycles(self, n_cycles: int) -> dict[str, Any]:
        parts = self._cmd(f"R {n_cycles}").split()
        return {
            "global_cycle": int(parts[2]),
            "phase_edge": int(parts[3]),
            "uo_out": int(parts[4], 16),
            "uio_4state": parts[5],
            "uio_oe": int(parts[6], 16),
            "uio_out": int(parts[7], 16),
            "rom_exit_edge": int(parts[8]),
            "halt_edge": int(parts[9]),
            "fetch_rom": int(parts[10]),
            "halted": int(parts[11]),
            "pc": int(parts[12], 16),
            "oe_seen": int(parts[13], 16),
            "drove_high": int(parts[14], 16),
            "drove_low": int(parts[15], 16),
            "contention_count": int(parts[16]),
        }

    def uart_stream_bytes(self, payload: bytes, bit_cycles: int = UART_BOOT_BIT_CYCLES) -> dict[str, int]:
        (self.tmpdir / "uart_tx_stream.hex").write_text(
            "\n".join(f"{b:02x}" for b in payload) + "\n",
            encoding="utf-8",
        )
        parts = self._cmd(f"U {bit_cycles} {len(payload)}").split()
        return {
            "global_cycle": int(parts[2]),
            "phase_edge": int(parts[3]),
        }

    def serial_load_words(self, words: list[int], drop_mode: bool = True) -> dict[str, int]:
        (self.tmpdir / "ser_load_words.hex").write_text(
            "\n".join(f"{w:04x}" for w in words) + "\n",
            encoding="utf-8",
        )
        parts = self._cmd(f"L {len(words)} {1 if drop_mode else 0}").split()
        return {
            "n_words": int(parts[2]),
            "hw_pm_crc": int(parts[3], 16),
            "load_oe_seen": int(parts[4], 16),
            "run_phase": int(parts[5]),
            "global_cycle": int(parts[6]),
        }

    def peripheral_telemetry(self) -> dict[str, Any]:
        parts = self._cmd("T").split()
        # OK T FLASH <tx> <op> <addr> <bits> SPI <bursts> <b0> <b1> I2C <st> <sp> <ack> <rx> <tx> <last_rx> <str>
        return {
            "flash": {
                "tx_count": int(parts[3]),
                "last_opcode": int(parts[4], 16),
                "last_addr": int(parts[5], 16),
                "last_rx_bits": int(parts[6]),
            },
            "spi": {
                "burst_count": int(parts[8]),
                "rx_byte0": int(parts[9], 16),
                "rx_byte1": int(parts[10], 16),
            },
            "i2c": {
                "start_count": int(parts[12]),
                "stop_count": int(parts[13]),
                "ack_count": int(parts[14]),
                "rx_byte_count": int(parts[15]),
                "tx_byte_count": int(parts[16]),
                "last_rx_byte": int(parts[17], 16),
                "stretch_count": int(parts[18]),
            },
        }

    def read_phase_events(self, phase_id: int, *, latest_segment: bool = True) -> list[PinEvent]:
        """Parse pin transition records for `phase_id` (slicing from run-phase edge 0)."""
        events: list[PinEvent] = []
        with self.trace_path.open("r", encoding="utf-8") as fh:
            fh.seek(self._trace_offset)
            data = fh.read()
            lines = data.splitlines()
        for line in lines:
            if not line.startswith("E "):
                continue
            p = line.split()
            pid = int(p[1])
            if pid == phase_id:
                events.append(
                    PinEvent(
                        phase_id=pid,
                        global_cycle=int(p[2]),
                        phase_edge=int(p[3]),
                        ui_in=int(p[4], 16),
                        uo_out=int(p[5], 16),
                        uio_bin=int(p[6], 16),
                        uio_oe=int(p[7], 16),
                        uio_out=int(p[8], 16),
                        uio_4state=p[9],
                    )
                )
        if latest_segment and len(events) > 1:
            last_zero_idx = 0
            for idx, ev in enumerate(events):
                if ev.phase_edge == 0:
                    last_zero_idx = idx
            events = events[last_zero_idx:]
        return events

    def close(self) -> int:
        total_global_cycles = 0
        if getattr(self, "_proc", None) is not None and self._proc.poll() is None:
            try:
                reply = self._cmd("Q")
                if reply.startswith("BYE"):
                    total_global_cycles = int(reply.split()[1])
                self._proc.wait(timeout=3.0)
            except Exception:
                self._proc.kill()
        return total_global_cycles


# ---------------------------------------------------------------------------
# Waveform Reconstruction & Reference-Model Grading Helpers
# ---------------------------------------------------------------------------


def build_pin_signal(
    events: list[PinEvent],
    *,
    port: str,
    bit: int,
    edge_from: int = 0,
    edge_to: int | None = None,
    rebase_to_zero: bool = False,
    name: str = "",
) -> tuple[Signal, list[int]]:
    """Build a `reference_models.waveform.Signal` and `transition_cycles` list."""
    assert events, f"No pin events captured for {name or f'{port}[{bit}]'}"

    def bit_of(ev: PinEvent) -> int:
        return ev.uo_bit(bit) if port == "uo_out" else ev.uio_bit(bit)

    init_val = bit_of(events[0])
    for ev in events:
        if ev.phase_edge <= edge_from:
            init_val = bit_of(ev)
        else:
            break

    sig = Signal(init_val, name=name or f"{port}[{bit}]")
    trans_cycles: list[int] = []
    t_base = edge_from * CLK_PERIOD_NS if rebase_to_zero else 0.0

    for ev in events:
        if ev.phase_edge <= edge_from:
            continue
        if edge_to is not None and ev.phase_edge > edge_to:
            break
        val = bit_of(ev)
        if val != sig.current():
            rel_edge = ev.phase_edge - edge_from if rebase_to_zero else ev.phase_edge
            sig.add(ev.t_ns - t_base, val)
            trans_cycles.append(rel_edge)

    return sig, trans_cycles


def scale_signal(sig: Signal, factor: float) -> Signal:
    """Return a time-scaled copy of `sig` for reference-model negative controls."""
    out = Signal(sig.initial, name=f"{sig.name}*{factor}")
    for t_ns, val in sig.transitions:
        out.add(t_ns * factor, val)
    return out


def grade_spi_flash_boot_bus(
    events: list[PinEvent],
    flash_image: bytes,
    max_edge: int,
) -> dict[str, Any]:
    """Grade the boot ROM's QSPI Pmod bus waveform with `SpiFlashModel`."""
    model = SpiFlashModel(flash_image)
    boot_oe_union = 0
    for ev in events:
        if ev.phase_edge > max_edge:
            break
        boot_oe_union |= ev.uio_oe
        model.step(
            ev.t_ns,
            cs=ev.uio_bit(QSPI_CS0_BIT),
            sck=ev.uio_bit(QSPI_SCK_BIT),
            mosi=ev.uio_bit(QSPI_MOSI_BIT),
        )
    allowed_mask = (1 << QSPI_CS0_BIT) | (1 << QSPI_MOSI_BIT) | (1 << QSPI_SCK_BIT)
    if (boot_oe_union & ~allowed_mask) != 0:
        raise AssertionError(
            f"SPI boot violated QSPI Pmod pin discipline: uio_oe=0x{boot_oe_union:02x} "
            f"(allowed 0x{allowed_mask:02x})"
        )
    if model.violations:
        raise AssertionError(f"SpiFlashModel reported violations: {model.violations[:5]}")
    if len(model.transactions) != 1:
        raise AssertionError(
            f"Expected 1 SPI flash READ transaction, saw {len(model.transactions)}"
        )
    tx = model.transactions[0]
    if (tx["opcode"], tx["address"], tx["bytes_read"], tx["data_bits"]) != (0x03, 0, 512, 4096):
        raise AssertionError(f"Unexpected SPI flash transaction parameters: {tx}")
    if tx["t_cs_rise"] is None:
        raise AssertionError("CS0 never rose at end of SPI flash boot")
    return {
        "transactions": len(model.transactions),
        "opcode_hex": f"0x{tx['opcode']:02x}",
        "address": tx["address"],
        "bytes_read": tx["bytes_read"],
        "data_bits": tx["data_bits"],
        "boot_uio_oe_mask_hex": f"0x{boot_oe_union:02x}",
        "violations": list(model.violations),
    }


def grade_ws2812_output(
    events: list[PinEvent],
    ws_info: Ws2812StaticInfo,
    entry_start_edge: int,
    end_edge: int,
) -> dict[str, Any]:
    """Grade live `uo_out[7]` WS2812B stream with `Ws2812Decoder` + negative control."""
    din_sig, _ = build_pin_signal(
        events,
        port="uo_out",
        bit=WS2812_DIN_BIT,
        edge_from=entry_start_edge,
        edge_to=end_edge,
        rebase_to_zero=True,
        name="ws2812_din",
    )
    t_window = (end_edge - entry_start_edge) * CLK_PERIOD_NS
    decoded = Ws2812Decoder().decode(din_sig, 0.0, t_window)
    if decoded.violations:
        raise AssertionError(f"Ws2812Decoder violations: {decoded.violations[:5]}")
    latched = decoded.latched_frames
    if len(latched) != 2:
        raise AssertionError(f"Expected 2 latched WS2812 frames, got {len(latched)}")
    for idx, frame in enumerate(latched):
        if frame.pixels() != ws_info.pixels:
            raise AssertionError(f"WS2812 frame {idx} pixel mismatch: {frame.pixels()[:3]}")

    # Capture-path negative control: 1.2x time stretch must trip T1H pulse-width check
    stretched = scale_signal(din_sig, 1.2)
    neg = Ws2812Decoder().decode(stretched, 0.0, t_window * 1.2)
    if not any(v.kind == "high" for v in neg.violations):
        raise AssertionError("WS2812 1.2x stretched negative control failed to trip!")

    return {
        "latched_frames": len(latched),
        "pixels_per_frame": len(ws_info.pixels),
        "first_pixel_grb": list(ws_info.pixels[0]),
        "leading_low_ns": round(decoded.leading_low_ns, 1),
        "reset_low_ns": [round(x, 1) for x in decoded.pulse_widths["reset"]],
        "negative_control_violations": len(neg.violations),
    }


def spi_burst_windows(cs_sig: Signal) -> list[tuple[float, float, int, int]]:
    """Extract `(t_fall, t_rise, cycle_fall, cycle_rise)` windows from active-low CS."""
    windows: list[tuple[float, float, int, int]] = []
    fall_t: float | None = None
    for t_ns, val in cs_sig.transitions:
        if val == 0 and fall_t is None:
            fall_t = t_ns
        elif val == 1 and fall_t is not None:
            windows.append(
                (
                    fall_t,
                    t_ns,
                    int(round(fall_t / CLK_PERIOD_NS)),
                    int(round(t_ns / CLK_PERIOD_NS)),
                )
            )
            fall_t = None
    return windows


# ---------------------------------------------------------------------------
# End-to-End Multi-Phase HIL Mission Runner
# ---------------------------------------------------------------------------


def run_hil_mission(
    *,
    repo_root: Path = REPO_ROOT,
    output_path: Path = DEFAULT_SUMMARY_OUT,
    gl_netlist: Path | None = None,
    pdk_root: Path | None = None,
    vcd_out: Path | None = None,
    trace_json_out: Path | None = None,
    include_multi_engine: bool = False,
    multi_engine_hex: Path | None = None,
    usb_ls_hex: Path | None = None,
) -> dict[str, Any]:
    """Compile and execute the continuous 6-phase board-level HIL simulation."""
    ws_info = Ws2812StaticInfo(repo_root)
    flash_bytes, flash_meta = build_flash_banks(repo_root)

    with tempfile.TemporaryDirectory(prefix="s2_digital_twin_hil_") as tmp_str:
        tmpdir = Path(tmp_str)
        vvp_img, compiled_sources = compile_digital_twin(
            tmpdir,
            repo_root=repo_root,
            gl_netlist=gl_netlist,
            pdk_root=pdk_root,
        )

        session = LiveBoardTwinSession(
            tmpdir=tmpdir,
            vvp_img=vvp_img,
            flash_bytes=flash_bytes,
            dump_vcd=(vcd_out is not None),
        )
        all_phase_traces: dict[str, list[dict[str, Any]]] = {}
        phases_report: dict[str, dict[str, Any]] = {}

        try:
            # ===============================================================
            # PHASE 1: SPI-Flash Cold Boot (MODE=0, strap=01, Bank 0: ws2812)
            # ===============================================================
            session.configure_board(PMOD_QSPI_FLASH, flash_bank=0)
            session.start_phase(1)
            session.hot_reset_boot(ui_in=0x20, rst_low_cycles=10)
            p1_total_edges = 1 + EXPECTED_SPI_BOOT_CYCLES + ws_info.capture_user_cycles
            p1_run = session.run_cycles(p1_total_edges)
            p1_tel = session.peripheral_telemetry()
            p1_events = session.read_phase_events(1)

            p1_first_din_edge = next(
                (ev.phase_edge for ev in p1_events if ev.uo_bit(WS2812_DIN_BIT) == 1),
                None,
            )
            if p1_first_din_edge is None:
                raise AssertionError("Phase 1: WS2812 DIN (uo_out[7]) never pulsed high!")
            p1_pin_boot_cycles = (
                p1_first_din_edge - 1 - ws_info.first_din_rise_user_cycles
            )
            if p1_pin_boot_cycles != EXPECTED_SPI_BOOT_CYCLES:
                raise AssertionError(
                    f"Phase 1 pin-measured boot cycles {p1_pin_boot_cycles} != "
                    f"{EXPECTED_SPI_BOOT_CYCLES}"
                )
            if gl_netlist is None:
                p1_wb_boot_cycles = p1_run["rom_exit_edge"] - 1
                if p1_wb_boot_cycles != EXPECTED_SPI_BOOT_CYCLES:
                    raise AssertionError(
                        f"Phase 1 RTL rom_exit boot cycles {p1_wb_boot_cycles} != "
                        f"{EXPECTED_SPI_BOOT_CYCLES}"
                    )
            if p1_run["contention_count"] != 0:
                raise AssertionError(f"Phase 1 bus contention: {p1_run['contention_count']}")
            if (
                p1_tel["flash"]["tx_count"] != 1
                or p1_tel["flash"]["last_opcode"] != 0x03
                or p1_tel["flash"]["last_addr"] != 0
                or p1_tel["flash"]["last_rx_bits"] != 4128
            ):
                raise AssertionError(f"Phase 1 Verilog QSPI flash mismatch: {p1_tel['flash']}")

            p1_entry_edge = 1 + EXPECTED_SPI_BOOT_CYCLES
            for ev in p1_events:
                if ev.phase_edge <= p1_entry_edge and ev.uo_out != 0x00:
                    raise AssertionError(
                        f"Phase 1 uo_out moved during boot at edge {ev.phase_edge}: "
                        f"0x{ev.uo_out:02x}"
                    )

            p1_flash_grade = grade_spi_flash_boot_bus(
                p1_events,
                flash_meta["banks_bytes"][0],
                max_edge=p1_entry_edge,
            )
            p1_ws_grade = grade_ws2812_output(
                p1_events,
                ws_info,
                entry_start_edge=p1_entry_edge,
                end_edge=p1_run["phase_edge"],
            )
            phases_report["spi_flash_boot"] = {
                "status": "pass",
                "mode_pin": 0,
                "boot_straps": "01",
                "image": "firmware/build/ws2812.hex",
                "flash_bank": 0,
                "flash_signature_hex": flash_meta["bank0_ws2812_signature_hex"],
                "boot_rom_cycles": p1_pin_boot_cycles,
                "first_user_din_rise_edge": p1_first_din_edge,
                "pad_contention_count": p1_run["contention_count"],
                "spi_flash_model": p1_flash_grade,
                "ws2812_model": p1_ws_grade,
            }

            # ===============================================================
            # PHASE 2: Warm-Start Instant Resume (MODE=0, strap=10, SAME SRAM)
            # ===============================================================
            session.configure_board(PMOD_NONE, flash_bank=0)
            session.start_phase(2)
            session.hot_reset_boot(ui_in=0x42, rst_low_cycles=10)
            p2_total_edges = 1 + EXPECTED_WARM_START_CYCLES + ws_info.capture_user_cycles
            p2_run = session.run_cycles(p2_total_edges)
            p2_events = session.read_phase_events(2)

            p2_first_din_edge = next(
                (ev.phase_edge for ev in p2_events if ev.uo_bit(WS2812_DIN_BIT) == 1),
                None,
            )
            if p2_first_din_edge is None:
                raise AssertionError("Phase 2: Warm-started WS2812 DIN never pulsed high!")
            p2_pin_boot_cycles = (
                p2_first_din_edge - 1 - ws_info.first_din_rise_user_cycles
            )
            if p2_pin_boot_cycles != EXPECTED_WARM_START_CYCLES:
                raise AssertionError(
                    f"Phase 2 pin-measured warm-start cycles {p2_pin_boot_cycles} != "
                    f"{EXPECTED_WARM_START_CYCLES}"
                )
            if gl_netlist is None:
                p2_wb_boot_cycles = p2_run["rom_exit_edge"] - 1
                if p2_wb_boot_cycles != EXPECTED_WARM_START_CYCLES:
                    raise AssertionError(
                        f"Phase 2 RTL rom_exit warm-start cycles {p2_wb_boot_cycles} != "
                        f"{EXPECTED_WARM_START_CYCLES}"
                    )
            if p2_run["oe_seen"] != 0x00 or p2_run["contention_count"] != 0:
                raise AssertionError(
                    f"Phase 2 warm start unexpectedly drove uio: oe_seen=0x{p2_run['oe_seen']:02x}"
                )

            p2_entry_edge = 1 + EXPECTED_WARM_START_CYCLES
            for ev in p2_events:
                if ev.phase_edge <= p2_entry_edge and ev.uo_out != 0x00:
                    raise AssertionError(
                        f"Phase 2 uo_out moved before warm-start handover at edge {ev.phase_edge}"
                    )

            p2_ws_grade = grade_ws2812_output(
                p2_events,
                ws_info,
                entry_start_edge=p2_entry_edge,
                end_edge=p2_run["phase_edge"],
            )
            phases_report["warm_start"] = {
                "status": "pass",
                "mode_pin": 0,
                "boot_straps": "10",
                "resumed_sram_image": "firmware/build/ws2812.hex",
                "sram_reloaded": False,
                "boot_rom_cycles": p2_pin_boot_cycles,
                "speedup_vs_cold_spi_boot": round(
                    p1_pin_boot_cycles / float(p2_pin_boot_cycles), 2
                ),
                "first_user_din_rise_edge": p2_first_din_edge,
                "uio_oe_seen_hex": f"0x{p2_run['oe_seen']:02x}",
                "pad_contention_count": p2_run["contention_count"],
                "ws2812_model": p2_ws_grade,
            }

            # ===============================================================
            # PHASE 3: Corrupted-Flash Fault-Injection Negative Control
            # ===============================================================
            session.configure_board(PMOD_QSPI_FLASH, flash_bank=2)
            session.start_phase(3)
            session.hot_reset_boot(ui_in=0x20, rst_low_cycles=10)
            p3_run = session.run_cycles(62_000)
            p3_events = session.read_phase_events(3)

            p3_flash_grade = grade_spi_flash_boot_bus(
                p3_events,
                flash_meta["banks_bytes"][2],
                max_edge=62_000,
            )
            if any(ev.uo_out != 0x00 for ev in p3_events):
                raise AssertionError(
                    "Phase 3 NEGATIVE CONTROL FAILED: corrupted flash image drove uo_out!"
                )
            if p3_run["uio_oe"] != 0x00 or p3_run["uio_out"] != 0x00:
                raise AssertionError(
                    f"Phase 3 did not release uio pins on HALT: "
                    f"uio_oe=0x{p3_run['uio_oe']:02x}, uio_out=0x{p3_run['uio_out']:02x}"
                )
            p3_halt_cycles = EXPECTED_SPI_FAIL_CYCLES
            if gl_netlist is None:
                if p3_run["rom_exit_edge"] != -1 or p3_run["fetch_rom"] != 1:
                    raise AssertionError(
                        "Phase 3 NEGATIVE CONTROL FAILED: core left boot ROM on corrupted flash!"
                    )
                if p3_run["halted"] != 1:
                    raise AssertionError("Phase 3: core did not enter HALT on corrupted flash!")
                p3_halt_cycles = p3_run["halt_edge"] - 2
                if p3_halt_cycles != EXPECTED_SPI_FAIL_CYCLES:
                    raise AssertionError(
                        f"Phase 3 halt cycle count {p3_halt_cycles} != {EXPECTED_SPI_FAIL_CYCLES}"
                    )
            if p3_run["contention_count"] != 0:
                raise AssertionError(f"Phase 3 bus contention: {p3_run['contention_count']}")

            phases_report["corrupted_flash_reject"] = {
                "status": "pass",
                "is_negative_control": True,
                "mode_pin": 0,
                "boot_straps": "01",
                "flash_bank": 2,
                "injected_fault": "1-bit flip at flash byte offset 10 (mask 0x01)",
                "boot_rom_halt_cycles": p3_halt_cycles,
                "final_uio_oe_hex": f"0x{p3_run['uio_oe']:02x}",
                "final_uo_out_hex": f"0x{p3_run['uo_out']:02x}",
                "user_code_executed": False,
                "pad_contention_count": p3_run["contention_count"],
                "spi_flash_model": p3_flash_grade,
            }

            # ===============================================================
            # PHASE 4: UART Bootloader Hot-Swap (MODE=0, strap=00, 434 cyc/bit)
            # ===============================================================
            uart_words = parse_hex_image(repo_root / "firmware" / "build" / "uart_tx.hex")
            valid_uart_frame = uart_boot_host.frame(uart_words)
            assert valid_uart_frame == loadseq.uart_frame(uart_words)
            expected_uart_crc = binascii.crc_hqx(
                uart_boot_host.image_bytes(uart_words), 0x0000
            )
            assert expected_uart_crc != 0x0000

            session.configure_board(PMOD_NONE, flash_bank=0)
            session.start_phase(4)
            session.hot_reset_boot(ui_in=0x02, rst_low_cycles=10)
            # Allow boot ROM to initialize UART TX idle high (uo_out[0] = 1) and enter rx_poll
            session.run_cycles(200)

            # Step 4a: Send bad count-complement header (0xA5, N-1, bad_comp)
            n_minus_1 = len(uart_words) - 1
            bad_comp = ((~n_minus_1) & 0xFF) ^ 0x10
            bad_header = bytes([0xA5, n_minus_1, bad_comp])
            edge_4a_start = 200
            tx_4a = session.uart_stream_bytes(bad_header, bit_cycles=UART_BOOT_BIT_CYCLES)
            run_4a = session.run_cycles(16_000)
            events_4a = session.read_phase_events(4)

            boot_baud = F_CLK_HZ / UART_BOOT_BIT_CYCLES
            boot_uart_dec = UartDecoder(boot_baud)
            nak_sig, _ = build_pin_signal(
                events_4a,
                port="uo_out",
                bit=UART_TX_BIT,
                edge_from=edge_4a_start,
                edge_to=run_4a["phase_edge"],
                rebase_to_zero=True,
                name="uart_boot_nak_tx",
            )
            nak_reports = boot_uart_dec.decode(nak_sig, t_from=0.0, max_frames=3)
            nak_bytes = bytes(r.data for r in nak_reports)
            if nak_bytes != uart_boot_host.header_reject_reply():
                raise AssertionError(
                    f"Phase 4a expected immediate NAK+0x0000 (150000), got {nak_bytes.hex()!r}"
                )
            for rep in nak_reports:
                if not (rep.stop_ok and boot_uart_dec.check_frame(rep)):
                    raise AssertionError(f"Phase 4a NAK reply timing violation: {rep}")
            if gl_netlist is None and (run_4a["rom_exit_edge"] != -1 or run_4a["fetch_rom"] != 1):
                raise AssertionError("Phase 4a: core left boot ROM on bad header!")
            if run_4a["oe_seen"] != 0x00:
                raise AssertionError(f"Phase 4a drove uio pins: 0x{run_4a['oe_seen']:02x}")

            # Step 4b: Without resetting, stream valid signed uart_tx.hex frame!
            edge_4b_tx_start = run_4a["phase_edge"]
            tx_4b = session.uart_stream_bytes(
                valid_uart_frame, bit_cycles=UART_BOOT_BIT_CYCLES
            )
            # Capture 3-byte 434-cyc/bit ACK+CRC reply (~13,500 cyc) + live 50-cyc/bit uart_tx
            edge_4b_reply_search = tx_4b["phase_edge"] - 10 * UART_BOOT_BIT_CYCLES
            run_4b = session.run_cycles(24_000)
            events_4b = session.read_phase_events(4)

            ack_sig, _ = build_pin_signal(
                events_4b,
                port="uo_out",
                bit=UART_TX_BIT,
                edge_from=edge_4b_reply_search,
                edge_to=run_4b["phase_edge"],
                rebase_to_zero=True,
                name="uart_boot_ack_tx",
            )
            ack_reports = boot_uart_dec.decode(ack_sig, t_from=0.0, max_frames=3)
            ack_bytes = bytes(r.data for r in ack_reports)
            want_ack = uart_boot_host.expected_reply(uart_words, accepted=True)
            if ack_bytes != want_ack:
                raise AssertionError(
                    f"Phase 4b expected ACK+CRC {want_ack.hex()}, got {ack_bytes.hex()}"
                )
            for rep in ack_reports:
                if not (rep.stop_ok and boot_uart_dec.check_frame(rep)):
                    raise AssertionError(f"Phase 4b ACK reply timing violation: {rep}")
            if run_4b["oe_seen"] != 0x00 or run_4b["contention_count"] != 0:
                raise AssertionError(
                    f"Phase 4b uio discipline violation: oe=0x{run_4b['oe_seen']:02x}"
                )

            # Pin-level handover anchor: after the 3rd reply byte's stop bit,
            # boot_rom.asm executes `OUT UO_OUT, 0` right before `WCTL RUN`.
            third_stop_mid_edge = (
                edge_4b_reply_search
                + int(round(ack_reports[-1].t_start / CLK_PERIOD_NS))
                + 9 * UART_BOOT_BIT_CYCLES
                + 200
            )
            pin_handover_edge = next(
                (
                    ev.phase_edge
                    for ev in events_4b
                    if ev.phase_edge >= third_stop_mid_edge and ev.uo_bit(UART_TX_BIT) == 0
                ),
                None,
            )
            if pin_handover_edge is None:
                raise AssertionError("Phase 4b: never observed UART boot handover TX=0 reset!")
            handover_edge = pin_handover_edge
            if gl_netlist is None:
                if run_4b["rom_exit_edge"] <= 0 or run_4b["fetch_rom"] != 0:
                    raise AssertionError("Phase 4b: boot ROM did not hand over via WCTL RUN!")
                handover_edge = run_4b["rom_exit_edge"]

            user_uart_sig, user_uart_edges = build_pin_signal(
                events_4b,
                port="uo_out",
                bit=UART_TX_BIT,
                edge_from=handover_edge,
                edge_to=run_4b["phase_edge"],
                rebase_to_zero=True,
                name="uart_tx_live",
            )
            # Ensure initial state is 0 before uart_tx's 256-cycle idle-high setup
            # so handover rise 0->1 is never mistaken for data activity
            prog_baud = F_CLK_HZ / 50.0  # 50 core cycles/bit = 1,000,000 baud @ 50 MHz
            prog_uart_dec = UartDecoder(prog_baud)
            prog_reports = prog_uart_dec.decode(user_uart_sig, t_from=0.0)
            decoded_payloads = [r.data for r in prog_reports]
            if decoded_payloads != [0x5A, 0xA5]:
                raise AssertionError(
                    f"Phase 4b live uart_tx payloads {decoded_payloads!r} != [0x5A, 0xA5]"
                )
            for rep in prog_reports:
                if not (rep.stop_ok and prog_uart_dec.check_frame(rep)):
                    raise AssertionError(f"Phase 4b live uart_tx timing violation: {rep}")

            # Negative control: 1.06x time-scaled UART capture must fail row-10 tolerance
            bad_uart_dec = UartDecoder(prog_baud)
            try:
                bad_uart_reps = bad_uart_dec.decode(
                    scale_signal(user_uart_sig, 1.06), t_from=0.0
                )
                uart_neg_rejected = not all(
                    bad_uart_dec.check_frame(r) for r in bad_uart_reps
                )
            except UartFrameError:
                uart_neg_rejected = True
            if not uart_neg_rejected:
                raise AssertionError("Phase 4b UART 1.06x negative control failed to fail!")

            phases_report["uart_boot_nak_and_ack"] = {
                "status": "pass",
                "mode_pin": 0,
                "boot_straps": "00",
                "boot_bit_period_cycles": UART_BOOT_BIT_CYCLES,
                "bad_header_negative_control": {
                    "sent_hex": bad_header.hex(),
                    "reply_hex": nak_bytes.hex(),
                    "nak_byte_hex": f"0x{nak_bytes[0]:02x}",
                    "reported_pm_crc_hex": f"0x{(nak_bytes[1] << 8) | nak_bytes[2]:04x}",
                },
                "valid_stream": {
                    "image": "firmware/build/uart_tx.hex",
                    "word_count": len(uart_words),
                    "frame_bytes": len(valid_uart_frame),
                    "reply_hex": ack_bytes.hex(),
                    "ack_byte_hex": f"0x{ack_bytes[0]:02x}",
                    "verified_crc16_xmodem_hex": f"0x{expected_uart_crc:04x}",
                    "rom_exit_edge": run_4b["rom_exit_edge"],
                    "phase_total_edges": run_4b["phase_edge"] - edge_4b_tx_start,
                },
                "uart_model": {
                    "program_bit_period_cycles": 50,
                    "decoded_frames_hex": [f"0x{b:02x}" for b in decoded_payloads],
                    "max_drift_pct": round(max(abs(r.drift_pct) for r in prog_reports), 4),
                    "transition_edges_captured": len(user_uart_edges),
                },
            }

            # ===============================================================
            # PHASE 5A: Direct Serial-Load Hot-Swap — SPI Mode-0 Full-Duplex
            #           (+ Corrupted Serial-Load PM_CRC Negative Control!)
            # ===============================================================
            spi_words = parse_hex_image(repo_root / "firmware" / "build" / "spi_mode0.hex")
            spi_cycles_text = (
                repo_root / "firmware" / "build" / "spi_mode0.cycles.txt"
            ).read_text(encoding="utf-8")
            spi_expected_crc = mkflash.crc16(spi_words)

            # 5A.1 Negative control: corrupt 1 bit during MODE=1 shift, read PM_CRC on
            # uo_out BEFORE dropping MODE, detect mismatch, and refuse to drop MODE!
            bad_spi_words = list(spi_words)
            bad_spi_words[3] ^= 0x0080
            bad_spi_crc = mkflash.crc16(bad_spi_words)
            assert bad_spi_crc != spi_expected_crc

            session.configure_board(PMOD_SPI_PERIPH)
            session.start_phase(50)
            session.hot_reset_boot(ui_in=0x80, rst_low_cycles=10)
            bad_load_res = session.serial_load_words(bad_spi_words, drop_mode=False)
            if bad_load_res["hw_pm_crc"] != bad_spi_crc:
                raise AssertionError(
                    f"Phase 5a negative-control PM_CRC readout 0x{bad_load_res['hw_pm_crc']:04x} "
                    f"!= expected corrupted CRC 0x{bad_spi_crc:04x}"
                )
            if bad_load_res["hw_pm_crc"] == spi_expected_crc:
                raise AssertionError("Phase 5a corrupted serial load matched good CRC!")
            if gl_netlist is None and bad_load_res["run_phase"] != 0:
                raise AssertionError("Phase 5a aborted load entered run_phase!")

            # 5A.2 Clean MODE=1 load of spi_mode0.hex, verify PM_CRC on uo_out, drop MODE!
            session.configure_board(PMOD_SPI_PERIPH)
            session.start_phase(51)
            session.hot_reset_boot(ui_in=0x80, rst_low_cycles=10)
            spi_load_res = session.serial_load_words(spi_words, drop_mode=True)
            if spi_load_res["hw_pm_crc"] != spi_expected_crc:
                raise AssertionError(
                    f"Phase 5a PM_CRC mismatch: uo_out=0x{spi_load_res['hw_pm_crc']:04x} != "
                    f"0x{spi_expected_crc:04x}"
                )
            if spi_load_res["load_oe_seen"] != 0x00:
                raise AssertionError(
                    f"Phase 5a enabled uio during serial load: 0x{spi_load_res['load_oe_seen']:02x}"
                )

            spi_exec_cycles = RUN_ENTRY_EDGES + total_cycles(spi_cycles_text) + 12
            spi_run = session.run_cycles(spi_exec_cycles)
            spi_tel = session.peripheral_telemetry()["spi"]
            spi_events = session.read_phase_events(51)

            if spi_run["uo_out"] != 0x5A:
                raise AssertionError(
                    f"Phase 5a expected echoed MISO byte 0x5A on uo_out, got 0x{spi_run['uo_out']:02x}"
                )
            if (
                spi_tel["burst_count"] != 2
                or spi_tel["rx_byte0"] != 0xA5
                or spi_tel["rx_byte1"] != 0x3C
            ):
                raise AssertionError(f"Phase 5a Verilog SPI responder mismatch: {spi_tel}")
            want_spi_oe = (1 << SPI_CS_BIT) | (1 << SPI_MOSI_BIT) | (1 << SPI_SCLK_BIT)
            if spi_run["oe_seen"] != want_spi_oe or spi_run["contention_count"] != 0:
                raise AssertionError(
                    f"Phase 5a SPI push-pull pad error: oe_seen=0x{spi_run['oe_seen']:02x}, "
                    f"contention={spi_run['contention_count']}"
                )

            cs_sig, _ = build_pin_signal(events=spi_events, port="uio", bit=SPI_CS_BIT, name="spi_cs")
            sclk_sig, sclk_cyc = build_pin_signal(
                events=spi_events, port="uio", bit=SPI_SCLK_BIT, name="spi_sclk"
            )
            mosi_sig, mosi_cyc = build_pin_signal(
                events=spi_events, port="uio", bit=SPI_MOSI_BIT, name="spi_mosi"
            )
            miso_sig, _ = build_pin_signal(
                events=spi_events, port="uio", bit=SPI_MISO_BIT, name="spi_miso"
            )
            windows = spi_burst_windows(cs_sig)
            if len(windows) != 2:
                raise AssertionError(f"Phase 5a expected 2 SPI CS bursts, found {len(windows)}")

            sclk_grid = CycleGridPin(sclk_sig, sclk_cyc)
            mosi_grid = CycleGridPin(mosi_sig, mosi_cyc)
            spi_burst_summaries = []
            for b_idx, (want_mosi, want_miso, per_bit_cyc) in enumerate(
                ((0xA5, 0xC3, 4), (0x3C, 0x5A, 10))
            ):
                tf, tr, _cf, _cr = windows[b_idx]
                rep = check_burst(
                    sclk_sig, mosi_sig, miso_sig, cs_sig, SPI_MODES[0], F_CLK_HZ, t0=tf, t1=tr
                )
                if not rep.ok:
                    raise AssertionError(f"Phase 5a SPI burst {b_idx} violations: {rep.violations}")
                if rep.mosi_bytes != [want_mosi] or rep.miso_bytes != [want_miso]:
                    raise AssertionError(f"Phase 5a SPI burst {b_idx} data mismatch: {rep}")
                if round(rep.sclk_period_ns, 3) != per_bit_cyc * CLK_PERIOD_NS:
                    raise AssertionError(f"Phase 5a SPI burst {b_idx} period mismatch: {rep}")
                mosi_grade = grade_mosi_timing(
                    sclk_grid,
                    mosi_grid,
                    SPI_MODES[0],
                    windows[b_idx],
                    min_setup_hold_cycles(per_bit_cyc),
                )
                if not mosi_grade.ok or mosi_grade.mosi_bytes != [want_mosi]:
                    raise AssertionError(f"Phase 5a MOSI setup/hold grade failed: {mosi_grade}")
                spi_burst_summaries.append(
                    {
                        "burst_index": b_idx,
                        "sclk_cycles_per_bit": per_bit_cyc,
                        "mosi_hex": f"0x{rep.mosi_bytes[0]:02x}",
                        "miso_hex": f"0x{rep.miso_bytes[0]:02x}",
                        "min_mosi_setup_cycles": mosi_grade.min_setup,
                        "min_mosi_hold_cycles": mosi_grade.min_hold,
                    }
                )

            phases_report["serial_load_spi_full_duplex"] = {
                "status": "pass",
                "mode_pin": 1,
                "image": "firmware/build/spi_mode0.hex",
                "word_count": len(spi_words),
                "verified_pm_crc_on_uo_out_hex": f"0x{spi_load_res['hw_pm_crc']:04x}",
                "corrupted_load_negative_control": {
                    "aborted_before_mode_drop": True,
                    "corrupted_pm_crc_on_uo_out_hex": f"0x{bad_load_res['hw_pm_crc']:04x}",
                    "expected_good_crc_hex": f"0x{spi_expected_crc:04x}",
                },
                "run_cycles": spi_exec_cycles,
                "echoed_miso_on_uo_out_hex": f"0x{spi_run['uo_out']:02x}",
                "uio_oe_seen_hex": f"0x{spi_run['oe_seen']:02x}",
                "pad_contention_count": spi_run["contention_count"],
                "spi_model_bursts": spi_burst_summaries,
            }

            # ===============================================================
            # PHASE 5B: Direct Serial-Load Hot-Swap — Open-Drain I2C 0x50
            #           (Fast-Mode Write + Repeated-START Readback & Stretch!)
            # ===============================================================
            i2c_fast_words = parse_hex_image(repo_root / "firmware" / "build" / "i2c_fast.hex")
            i2c_fast_crc = mkflash.crc16(i2c_fast_words)

            # 5B.1 Unstretched Fast-Mode 400 kHz write (0x50 W -> 0x5A)
            session.configure_board(PMOD_I2C_TARGET, i2c_stretch_en=False, i2c_pin_map=0)
            session.start_phase(52)
            session.hot_reset_boot(ui_in=0x80, rst_low_cycles=10)
            i2c_load_1 = session.serial_load_words(i2c_fast_words, drop_mode=True)
            if i2c_load_1["hw_pm_crc"] != i2c_fast_crc:
                raise AssertionError(
                    f"Phase 5b.1 PM_CRC mismatch on uo_out: 0x{i2c_load_1['hw_pm_crc']:04x} "
                    f"!= 0x{i2c_fast_crc:04x}"
                )
            if i2c_load_1["load_oe_seen"] != 0x00:
                raise AssertionError("Phase 5b.1 drove uio pads during load phase!")

            i2c_fast_exec_cycles = 3_000
            i2c_run_1 = session.run_cycles(i2c_fast_exec_cycles)
            i2c_tel_1 = session.peripheral_telemetry()["i2c"]
            i2c_events_1 = session.read_phase_events(52)

            want_i2c_mask = (1 << I2C_SCL_BIT) | (1 << I2C_SDA_BIT)  # 0x0C
            if (
                i2c_run_1["oe_seen"] != want_i2c_mask
                or i2c_run_1["drove_high"] != 0x00
                or i2c_run_1["drove_low"] != want_i2c_mask
                or i2c_run_1["contention_count"] != 0
            ):
                raise AssertionError(
                    f"Phase 5b.1 open-drain pad violation: oe=0x{i2c_run_1['oe_seen']:02x}, "
                    f"drove_high=0x{i2c_run_1['drove_high']:02x}, "
                    f"drove_low=0x{i2c_run_1['drove_low']:02x}, "
                    f"contention={i2c_run_1['contention_count']}"
                )
            if (
                i2c_tel_1["start_count"] != 1
                or i2c_tel_1["stop_count"] != 1
                or i2c_tel_1["ack_count"] != 2
                or i2c_tel_1["rx_byte_count"] != 1
                or i2c_tel_1["last_rx_byte"] != 0x5A
            ):
                raise AssertionError(f"Phase 5b.1 Verilog I2C target mismatch: {i2c_tel_1}")

            scl_sig_1, _ = build_pin_signal(
                events=i2c_events_1, port="uio", bit=I2C_SCL_BIT, name="i2c_scl_write"
            )
            sda_sig_1, _ = build_pin_signal(
                events=i2c_events_1, port="uio", bit=I2C_SDA_BIT, name="i2c_sda_write"
            )
            i2c_rep_1 = check_transfer(scl_sig_1, sda_sig_1, fast_mode=True)
            if not i2c_rep_1.ok:
                raise AssertionError(f"Phase 5b.1 I2C reference model violations: {i2c_rep_1}")
            if (
                i2c_rep_1.address != 0x50
                or i2c_rep_1.read_bit != 0
                or i2c_rep_1.data_bytes != [0x5A]
                or i2c_rep_1.acks != [True, True]
            ):
                raise AssertionError(f"Phase 5b.1 I2C decode mismatch: {i2c_rep_1}")

            # Negative control: 0.9x time-compressed waveform must trip UM10204 Table-10 t_LOW/f_SCL
            i2c_neg_rep = check_transfer(
                scale_signal(scl_sig_1, 0.9), scale_signal(sda_sig_1, 0.9), fast_mode=True
            )
            if i2c_neg_rep.ok:
                raise AssertionError("Phase 5b.1 0.9x time-compressed I2C negative control passed!")

            # 5B.2 Stretched Repeated-START Register Readback (i2c_fast_sr_poll.hex)
            i2c_sr_words = parse_hex_image(
                repo_root / "firmware" / "build" / "i2c_fast_sr_poll.hex"
            )
            i2c_sr_crc = mkflash.crc16(i2c_sr_words)

            session.configure_board(PMOD_I2C_TARGET, i2c_stretch_en=True, i2c_pin_map=0)
            session.start_phase(53)
            session.hot_reset_boot(ui_in=0x80, rst_low_cycles=10)
            i2c_load_2 = session.serial_load_words(i2c_sr_words, drop_mode=True)
            if i2c_load_2["hw_pm_crc"] != i2c_sr_crc:
                raise AssertionError(
                    f"Phase 5b.2 PM_CRC mismatch on uo_out: 0x{i2c_load_2['hw_pm_crc']:04x} "
                    f"!= 0x{i2c_sr_crc:04x}"
                )
            i2c_sr_exec_cycles = 6_400
            i2c_run_2 = session.run_cycles(i2c_sr_exec_cycles)
            i2c_tel_2 = session.peripheral_telemetry()["i2c"]
            i2c_events_2 = session.read_phase_events(53)

            if (
                i2c_run_2["oe_seen"] != want_i2c_mask
                or i2c_run_2["drove_high"] != 0x00
                or i2c_run_2["drove_low"] != want_i2c_mask
                or i2c_run_2["contention_count"] != 0
            ):
                raise AssertionError(
                    f"Phase 5b.2 open-drain pad violation under stretch: {i2c_run_2}"
                )
            if i2c_run_2["uo_out"] != 0xB4:
                raise AssertionError(
                    f"Phase 5b.2 expected readback byte 0xB4 echoed on uo_out, "
                    f"got 0x{i2c_run_2['uo_out']:02x}"
                )
            if (
                i2c_tel_2["start_count"] != 2
                or i2c_tel_2["stop_count"] != 1
                or i2c_tel_2["ack_count"] != 3
                or i2c_tel_2["tx_byte_count"] != 1
                or i2c_tel_2["stretch_count"] < 1
            ):
                raise AssertionError(f"Phase 5b.2 Verilog I2C stretch telemetry mismatch: {i2c_tel_2}")

            scl_sig_2, _ = build_pin_signal(
                events=i2c_events_2, port="uio", bit=I2C_SCL_BIT, name="i2c_scl_sr_stretch"
            )
            sda_sig_2, _ = build_pin_signal(
                events=i2c_events_2, port="uio", bit=I2C_SDA_BIT, name="i2c_sda_sr_stretch"
            )
            i2c_rep_2 = check_transfer(scl_sig_2, sda_sig_2, fast_mode=True)
            if not i2c_rep_2.ok:
                raise AssertionError(f"Phase 5b.2 I2C Sr+stretch violations: {i2c_rep_2}")
            if (
                i2c_rep_2.address != 0x50
                or i2c_rep_2.read_bit != 0
                or i2c_rep_2.data_bytes != [0x5A, 0xA1, 0xB4]
                or i2c_rep_2.acks != [True, True, True, False]
                or i2c_rep_2.stretched_clocks < 1
            ):
                raise AssertionError(f"Phase 5b.2 I2C Sr+stretch decode mismatch: {i2c_rep_2}")

            phases_report["serial_load_i2c_open_drain"] = {
                "status": "pass",
                "mode_pin": 1,
                "target_address_hex": "0x50",
                "open_drain_pins": {"scl_uio_bit": I2C_SCL_BIT, "sda_uio_bit": I2C_SDA_BIT},
                "write_transaction": {
                    "image": "firmware/build/i2c_fast.hex",
                    "word_count": len(i2c_fast_words),
                    "verified_pm_crc_on_uo_out_hex": f"0x{i2c_load_1['hw_pm_crc']:04x}",
                    "run_cycles": i2c_fast_exec_cycles,
                    "decoded_data_hex": [f"0x{b:02x}" for b in i2c_rep_1.data_bytes],
                    "acks": i2c_rep_1.acks,
                    "t_low_min_ns": round(i2c_rep_1.measurements["t_LOW(min)"], 3),
                    "t_high_min_ns": round(i2c_rep_1.measurements["t_HIGH(min)"], 3),
                    "t_scl_min_ns": round(i2c_rep_1.measurements["t_SCL(min)"], 3),
                    "uio_oe_seen_hex": f"0x{i2c_run_1['oe_seen']:02x}",
                    "uio_drove_high_hex": f"0x{i2c_run_1['drove_high']:02x}",
                    "pad_contention_count": i2c_run_1["contention_count"],
                    "negative_control_violations": len(i2c_neg_rep.violations),
                },
                "repeated_start_readback_and_clock_stretch": {
                    "image": "firmware/build/i2c_fast_sr_poll.hex",
                    "word_count": len(i2c_sr_words),
                    "verified_pm_crc_on_uo_out_hex": f"0x{i2c_load_2['hw_pm_crc']:04x}",
                    "run_cycles": i2c_sr_exec_cycles,
                    "decoded_stream_hex": [f"0x{b:02x}" for b in i2c_rep_2.data_bytes],
                    "acks": i2c_rep_2.acks,
                    "readback_echo_on_uo_out_hex": f"0x{i2c_run_2['uo_out']:02x}",
                    "stretched_clocks_detected": i2c_rep_2.stretched_clocks,
                    "target_stretch_events": i2c_tel_2["stretch_count"],
                    "uio_drove_high_hex": f"0x{i2c_run_2['drove_high']:02x}",
                    "pad_contention_count": i2c_run_2["contention_count"],
                },
            }

            # ===============================================================
            # OPTIONAL HOOK A: Auto-Detected USB Low-Speed Reference Model
            # ===============================================================
            usb_model_path = repo_root / "verification" / "reference_models" / "usb_ls.py"
            detected_usb_hex = usb_ls_hex
            if detected_usb_hex is None:
                for cand_name in ("usb_ls_tx.hex", "usb_ls.hex"):
                    cand = repo_root / "firmware" / "build" / cand_name
                    if cand.is_file():
                        detected_usb_hex = cand
                        break

            usb_hook_report: dict[str, Any]
            if usb_model_path.is_file() and detected_usb_hex is not None and detected_usb_hex.is_file():
                spec = importlib.util.spec_from_file_location("hil_usb_ls_ref", usb_model_path)
                assert spec is not None and spec.loader is not None
                usb_mod = importlib.util.module_from_spec(spec)
                sys.modules["hil_usb_ls_ref"] = usb_mod
                spec.loader.exec_module(usb_mod)

                usb_words = parse_hex_image(detected_usb_hex)
                usb_crc = mkflash.crc16(usb_words)
                session.configure_board(PMOD_NONE)
                session.start_phase(60)
                session.hot_reset_boot(ui_in=0x80, rst_low_cycles=10)
                usb_load = session.serial_load_words(usb_words, drop_mode=True)
                if usb_load["hw_pm_crc"] != usb_crc:
                    raise AssertionError("USB-LS serial load PM_CRC mismatch!")
                usb_run = session.run_cycles(8_000)
                usb_events = session.read_phase_events(60)
                usb_hook_report = {
                    "auto_detected": True,
                    "status": "pass",
                    "reference_model": repo_rel(usb_model_path, repo_root),
                    "image": repo_rel(detected_usb_hex, repo_root),
                    "verified_pm_crc_on_uo_out_hex": f"0x{usb_load['hw_pm_crc']:04x}",
                    "events_captured": len(usb_events),
                    "pad_contention_count": usb_run["contention_count"],
                }
            else:
                usb_hook_report = {
                    "auto_detected": False,
                    "status": "not_present_on_branch",
                    "expected_reference_model": "verification/reference_models/usb_ls.py",
                }

            # ===============================================================
            # PHASE 6: Multi-Engine Hot-Swap Hook (DR 0027 S.2 Bridge Ready)
            # ===============================================================
            multi_engine_rtl = repo_root / "rtl" / "protocol_multi_engine.v"
            detected_me_hex = multi_engine_hex
            if detected_me_hex is None:
                me_candidates = sorted((repo_root / "firmware" / "build").glob("multi_engine*.hex"))
                if me_candidates:
                    detected_me_hex = me_candidates[0]

            me_auto_detected = multi_engine_rtl.is_file() or (
                detected_me_hex is not None and detected_me_hex.is_file()
            )
            if (include_multi_engine or me_auto_detected) and (
                detected_me_hex is not None and detected_me_hex.is_file()
            ):
                me_words = parse_hex_image(detected_me_hex)
                me_crc = mkflash.crc16(me_words)
                session.configure_board(PMOD_NONE)
                session.start_phase(61)
                session.hot_reset_boot(ui_in=0x80, rst_low_cycles=10)
                me_load = session.serial_load_words(me_words, drop_mode=True)
                if me_load["hw_pm_crc"] != me_crc:
                    raise AssertionError(
                        f"Phase 6 multi-engine PM_CRC mismatch: "
                        f"0x{me_load['hw_pm_crc']:04x} != 0x{me_crc:04x}"
                    )
                me_run = session.run_cycles(4_000)
                me_events = session.read_phase_events(61)
                if me_run["contention_count"] != 0:
                    raise AssertionError(
                        f"Phase 6 multi-engine bus contention: {me_run['contention_count']}"
                    )
                if len(me_events) < 2:
                    raise AssertionError("Phase 6 multi-engine workload produced no pin activity!")
                phases_report["multi_engine_hot_swap"] = {
                    "status": "pass",
                    "auto_detected": me_auto_detected,
                    "rtl_multi_engine_present": multi_engine_rtl.is_file(),
                    "image": repo_rel(detected_me_hex, repo_root),
                    "word_count": len(me_words),
                    "verified_pm_crc_on_uo_out_hex": f"0x{me_load['hw_pm_crc']:04x}",
                    "pin_transition_events": len(me_events),
                    "final_uo_out_hex": f"0x{me_run['uo_out']:02x}",
                    "pad_contention_count": me_run["contention_count"],
                }
            else:
                phases_report["multi_engine_hot_swap"] = {
                    "status": "ready_hook_pending_dr0027",
                    "auto_detected": False,
                    "requested_flag": bool(include_multi_engine),
                    "rtl_multi_engine_present": multi_engine_rtl.is_file(),
                    "hook_contract": (
                        "Auto-activates when rtl/protocol_multi_engine.v or "
                        "firmware/build/multi_engine*.hex lands (or --multi-engine-hex is given)."
                    ),
                }

            if trace_json_out is not None:
                for pid, pname in (
                    (1, "spi_flash_boot"),
                    (2, "warm_start"),
                    (3, "corrupted_flash_reject"),
                    (4, "uart_boot_nak_and_ack"),
                    (51, "serial_load_spi_full_duplex"),
                    (52, "serial_load_i2c_write"),
                    (53, "serial_load_i2c_sr_stretch"),
                ):
                    evs = session.read_phase_events(pid)
                    all_phase_traces[pname] = [
                        {
                            "edge": e.phase_edge,
                            "t_ns": e.t_ns,
                            "uo_out": f"0x{e.uo_out:02x}",
                            "uio_4state": e.uio_4state,
                            "uio_oe": f"0x{e.uio_oe:02x}",
                        }
                        for e in evs[:250]
                    ]

            reset_cycles_total = session.reset_cycles_executed
            total_sim_cycles = session.close()

            if vcd_out is not None and session.vcd_path.is_file():
                vcd_out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(session.vcd_path, vcd_out)
        finally:
            session.close()

    if trace_json_out is not None:
        trace_json_out.parent.mkdir(parents=True, exist_ok=True)
        trace_json_out.write_text(
            json.dumps(all_phase_traces, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    required_active_phases = (
        "spi_flash_boot",
        "warm_start",
        "corrupted_flash_reject",
        "uart_boot_nak_and_ack",
        "serial_load_spi_full_duplex",
        "serial_load_i2c_open_drain",
    )
    overall_ok = all(phases_report[p]["status"] == "pass" for p in required_active_phases)
    if phases_report["multi_engine_hot_swap"]["status"] not in (
        "pass",
        "ready_hook_pending_dr0027",
    ):
        overall_ok = False

    summary: dict[str, Any] = {
        "schema_version": 1,
        "suite": "s2_digital_twin_hil",
        "overall_status": "pass" if overall_ok else "fail",
        "simulation_target": "gate_level" if gl_netlist is not None else "rtl",
        "simulator": "iverilog+vvp (single continuous unbroken simulation, zero mocks)",
        "nominal_clock_hz": int(F_CLK_HZ),
        "clock_period_ns": CLK_PERIOD_NS,
        "continuous_sram_instance": True,
        "hot_swap_reset_cycles_executed": reset_cycles_total,
        "total_simulation_clock_cycles": total_sim_cycles,
        "compiled_sources": compiled_sources,
        "reference_models_exercised": [
            "verification/reference_models/spi_flash.py",
            "verification/reference_models/ws2812.py",
            "verification/reference_models/uart.py",
            "verification/reference_models/spi.py",
            "verification/spi_mosi_timing.py",
            "verification/reference_models/i2c.py",
        ]
        + (
            ["verification/reference_models/usb_ls.py"]
            if usb_hook_report["status"] == "pass"
            else []
        ),
        "negative_controls_verified": [
            "corrupted_qspi_flash_1bit_flip_boot_rom_halt",
            "uart_boot_bad_count_complement_immediate_0x15_nak",
            "serial_load_corrupted_stream_pm_crc_mismatch_abort",
            "ws2812_1p2x_stretched_waveform_rejection",
            "uart_1p06x_baud_drift_waveform_rejection",
            "i2c_0p9x_compressed_waveform_table10_rejection",
        ],
        "optional_hooks": {
            "usb_ls": usb_hook_report,
            "multi_engine": phases_report["multi_engine_hot_swap"],
        },
        "phases": phases_report,
    }

    out_file = output_path if output_path.is_absolute() else (repo_root / output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "-o",
        "--output",
        type=Path,
        default=DEFAULT_SUMMARY_OUT,
        help=f"JSON summary report path (default: {DEFAULT_SUMMARY_OUT})",
    )
    ap.add_argument(
        "--gl-netlist",
        type=Path,
        default=None,
        help="Optional post-PnR gate-level netlist to co-simulate instead of RTL",
    )
    ap.add_argument(
        "--pdk-root",
        type=Path,
        default=None,
        help="Optional PDK_ROOT containing ihp-sg13cmos5l/ for --gl-netlist runs",
    )
    ap.add_argument(
        "--vcd",
        type=Path,
        default=None,
        help="Optional VCD waveform output path",
    )
    ap.add_argument(
        "--trace-json",
        type=Path,
        default=None,
        help="Optional pin-transition JSON trace output path",
    )
    ap.add_argument(
        "--include-multi-engine",
        "--multi-engine",
        dest="include_multi_engine",
        action="store_true",
        help="Enable Phase 6 multi-engine hot-swap hook (also auto-detected when DR 0027 lands)",
    )
    ap.add_argument(
        "--multi-engine-hex",
        type=Path,
        default=None,
        help="Optional .hex image to hot-swap in Phase 6 multi-engine pass",
    )
    ap.add_argument(
        "--usb-ls-hex",
        type=Path,
        default=None,
        help="Optional .hex image for USB-LS reference model hook",
    )
    args = ap.parse_args(argv)

    summary = run_hil_mission(
        repo_root=REPO_ROOT,
        output_path=args.output,
        gl_netlist=args.gl_netlist,
        pdk_root=args.pdk_root,
        vcd_out=args.vcd,
        trace_json_out=args.trace_json,
        include_multi_engine=args.include_multi_engine,
        multi_engine_hex=args.multi_engine_hex,
        usb_ls_hex=args.usb_ls_hex,
    )

    p = summary["phases"]
    print(
        "Digital Twin HIL Summary "
        f"({summary['simulation_target']}, {summary['total_simulation_clock_cycles']:,} total cycles, "
        f"{summary['hot_swap_reset_cycles_executed']} hot-swap resets on 1 continuous SRAM):"
    )
    print(
        f"  [PASS] Phase 1 spi_flash_boot           : "
        f"{p['spi_flash_boot']['boot_rom_cycles']:,} boot cycles -> "
        f"{p['spi_flash_boot']['ws2812_model']['latched_frames']} WS2812 frames"
    )
    print(
        f"  [PASS] Phase 2 warm_start               : "
        f"{p['warm_start']['boot_rom_cycles']:,} boot cycles "
        f"({p['warm_start']['speedup_vs_cold_spi_boot']}x speedup) -> "
        f"{p['warm_start']['ws2812_model']['latched_frames']} WS2812 frames"
    )
    print(
        f"  [PASS] Phase 3 corrupted_flash_reject   : "
        f"halted at {p['corrupted_flash_reject']['boot_rom_halt_cycles']:,} cycles, "
        f"uio_oe={p['corrupted_flash_reject']['final_uio_oe_hex']}, user_code_executed=False"
    )
    print(
        f"  [PASS] Phase 4 uart_boot_nak_and_ack    : "
        f"NAK={p['uart_boot_nak_and_ack']['bad_header_negative_control']['reply_hex']} -> "
        f"ACK={p['uart_boot_nak_and_ack']['valid_stream']['reply_hex']} -> "
        f"8N1={p['uart_boot_nak_and_ack']['uart_model']['decoded_frames_hex']}"
    )
    print(
        f"  [PASS] Phase 5a serial_load_spi         : "
        f"PM_CRC={p['serial_load_spi_full_duplex']['verified_pm_crc_on_uo_out_hex']} -> "
        f"echo={p['serial_load_spi_full_duplex']['echoed_miso_on_uo_out_hex']} (4 & 10 cyc/bit)"
    )
    print(
        f"  [PASS] Phase 5b serial_load_i2c_od      : "
        f"PM_CRC={p['serial_load_i2c_open_drain']['write_transaction']['verified_pm_crc_on_uo_out_hex']} -> "
        f"0x50 W/Sr/R echo="
        f"{p['serial_load_i2c_open_drain']['repeated_start_readback_and_clock_stretch']['readback_echo_on_uo_out_hex']}, "
        f"drove_high=0x00, stretches="
        f"{p['serial_load_i2c_open_drain']['repeated_start_readback_and_clock_stretch']['stretched_clocks_detected']}"
    )
    print(
        f"  [HOOK] Phase 6 multi_engine_hot_swap    : "
        f"{p['multi_engine_hot_swap']['status']}"
    )
    return 0 if summary["overall_status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
