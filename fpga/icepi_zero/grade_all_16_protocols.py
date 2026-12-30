#!/usr/bin/env python3
"""Turnkey 16-protocol FPGA & Saleae Logic Pro 16 verification suite (`fpga/icepi_zero/`).

Loads and executes unmodified committed firmware images (`firmware/build/*.hex`)
for all 16 protocol families on `icepi_zero_top` (`tt_um_2amlogic_protocol_emulator`
at 50.000 MHz / 20.0 ns):
  - `--sim`: rehearses any or all 16 families end-to-end in 4-state Icarus Verilog
    over the exact 1,000,000-baud 8N1 `host_bridge` UART wire protocol.
  - `--port <SERIAL_PORT>`: runs on a physical Icepi Zero v1.3 board over USB-UART,
    capturing 50.000 MHz (20 ns) 24-channel `{uio_oe, uio_out, uo_out}` RLE traces
    and grading every protocol against `verification/reference_models/`.
  - `--saleae-root <DIR>`: additionally grades external 50-100 MS/s Saleae Logic Pro 16
    binary exports (`digital_0..15.bin`) for the protocols on the wired `uo_out`
    channels (`uart`, `can_2a`, `dmx512`, `midi`, `usb_ls`, `ws2812`, `nec_ir`, `i2s`).

Every report explicitly sets `is_silicon = False` (`platform = "fpga"` or
`"fpga_rtl_sim"`): FPGA digital-twin evidence is never claimed as ASIC silicon.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
for _p in (SCRIPT_DIR, REPO_ROOT / "verification", REPO_ROOT / "firmware" / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import run_icepi_zero as runner  # noqa: E402
from reference_models import dali, dmx512, midi, modbus_rtu, ps2, swd as swd_mod  # noqa: E402
from reference_models.i2s import I2sReceiver  # noqa: E402
from reference_models.jtag import JtagTap, assert_bypass_load  # noqa: E402
from reference_models.nec_ir import NecIrDecoder  # noqa: E402
from reference_models.swd import MemAp, SwdTarget  # noqa: E402
from reference_models.uart import UartDecoder  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402

CLK_NS = runner.CLK_PERIOD_NS  # 20.0 ns (50.000 MHz)

# Default bench Saleae channel map (verified against fpga-protocol-tracking score_track.py):
#   uo_out[0] -> digital_3, uo_out[1] -> digital_2, uo_out[2] -> digital_1,
#   uo_out[3] -> digital_0, uo_out[6] -> digital_7, uo_out[7] -> digital_6.
DEFAULT_SALEAE_UO_MAP: Dict[int, int] = {
    0: 3,
    1: 2,
    2: 1,
    3: 0,
    6: 7,
    7: 6,
}


@dataclass(frozen=True)
class ProtocolSpec:
    family: str
    hex_rel: str
    capture_cycles: int
    pins_summary: str
    saleae_channels: Tuple[int, ...]
    allows_internal_rle_overflow: bool = False


PROTOCOL_SPECS: Tuple[ProtocolSpec, ...] = (
    ProtocolSpec("uart", "firmware/build/uart_tx.hex", 2200, "TX=uo_out[0]", (3,)),
    ProtocolSpec("spi", "firmware/build/spi_mode0.hex", 320, "CS/MOSI/MISO/SCLK=uio[0..3], RESULT=uo_out", (0, 1, 2, 3, 6, 7)),
    ProtocolSpec("i2c", "firmware/build/i2c_fast.hex", 3200, "SCL=uio[2], SDA=uio[3] (open-drain)", ()),
    ProtocolSpec("ws2812", "firmware/build/ws2812.hex", 62000, "DIN=uo_out[7]", (6,)),
    ProtocolSpec("dmx512", "firmware/build/dmx512_tx.hex", 121000, "TX=uo_out[0]", (3,)),
    ProtocolSpec("usb_ls", "firmware/build/usb_ls_tx.hex", 5200, "D+=uo_out[0], D-=uo_out[1]", (3, 2)),
    ProtocolSpec("can_2a", "firmware/build/can_2a.hex", 36000, "TXD=uo_out[0]", (3,)),
    ProtocolSpec("midi", "firmware/build/midi_tx.hex", 175000, "TX=uo_out[0] (31,250 baud)", (3,)),
    ProtocolSpec("i2s", "firmware/build/i2s_tx.hex", 4500, "WS=uo_out[5], BCLK=uo_out[6], SD=uo_out[7]", (7, 6)),
    ProtocolSpec("modbus_rtu", "firmware/build/modbus_client.hex", 95000, "DE=uio[4], TX=uio[5] (115,207 baud 8N2)", ()),
    ProtocolSpec("ps2", "firmware/build/ps2_device.hex", 85000, "CLK=uio[2], DATA=uio[3] (open-drain)", ()),
    ProtocolSpec("dali", "firmware/build/dali_master.hex", 760000, "TX=uio[0] (1,200 bps Manchester)", ()),
    ProtocolSpec("onewire", "firmware/build/onewire_master.hex", 36000, "DQ=uio[3] (open-drain), STATUS=uo_out", (2,)),
    ProtocolSpec("swd", "firmware/build/swd_probe.hex", 16000, "SWCLK=uio[2], SWDIO=uio[3], SAMPLE=uo_out[3]", (0,)),
    ProtocolSpec("jtag", "firmware/build/jtag_probe.hex", 4500, "TMS/TDI/TDO/TCK=uio[0..3], SAMPLE=uo_out[2]", (1,)),
    ProtocolSpec(
        "nec_ir",
        "firmware/build/nec_ir.hex",
        3400000,
        "IR_TX=uo_out[7] (38 kHz carrier; 2,136 edges > 2,048 internal RLE, full on Saleae ch 6)",
        (6,),
        allows_internal_rle_overflow=True,
    ),
)

SPEC_BY_FAMILY: Dict[str, ProtocolSpec] = {s.family: s for s in PROTOCOL_SPECS}


def _coalesce_rle(records: Sequence[runner.RleRecord]) -> List[Tuple[int, int, int, int]]:
    """Merge adjacent split RLE records (65,535-cycle counter splits) into (start_cyc, run_cyc, uo, uio_oe, uio_out)."""
    merged: List[List[int]] = []
    cyc = 0
    for rec in records:
        key = (rec.uo_out, rec.uio_oe, rec.uio_out)
        if merged and (merged[-1][2], merged[-1][3], merged[-1][4]) == key:
            merged[-1][1] += rec.run_cycles
        else:
            merged.append([cyc, rec.run_cycles, rec.uo_out, rec.uio_oe, rec.uio_out])
        cyc += rec.run_cycles
    return [(m[0], m[1], m[2], m[3], m[4]) for m in merged]


def _pad_level(uio_out: int, uio_oe: int, bit: int, pull_up: bool = True) -> int:
    if (uio_oe >> bit) & 1:
        return (uio_out >> bit) & 1
    return 1 if pull_up else 0


def _expected_ws2812_pixels() -> List[Tuple[int, int, int]]:
    """Extract the committed RGB pixel table directly from `firmware/build/ws2812.hex`."""
    words = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "ws2812.hex")
    if not words or words[-1] != 0xF000:
        raise AssertionError("[ws2812] expected trailing 0xF000 end marker in ws2812.hex")
    idx = len(words) - 1
    while idx > 0 and (words[idx - 1] >> 8) == 0x10:
        idx -= 1
    raw_bytes = [w & 0xFF for w in words[idx:-1]]
    if not raw_bytes or len(raw_bytes) % 3 != 0:
        raise AssertionError(f"[ws2812] invalid RGB byte count {len(raw_bytes)}")
    return [(raw_bytes[i], raw_bytes[i + 1], raw_bytes[i + 2]) for i in range(0, len(raw_bytes), 3)]


def _expected_i2s_frames() -> List[Tuple[int, int]]:
    """Extract the 16 `(left, right)` 16-bit unsigned stereo frames from `firmware/build/i2s_tx.hex` (`0xC0..0xFF`)."""
    words = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "i2s_tx.hex")
    tbl = words[0xC0:0x100]
    if len(tbl) != 64 or any((w >> 8) != 0x10 for w in tbl):
        raise AssertionError("[i2s] unexpected table layout in i2s_tx.hex")
    b = [w & 0xFF for w in tbl]
    return [((b[4 * n] << 8) | b[4 * n + 1], (b[4 * n + 2] << 8) | b[4 * n + 3]) for n in range(16)]


def _expected_nec_ir_bits() -> List[int]:
    """Extract the 32 committed pulse-distance bits from `firmware/build/nec_ir.hex`."""
    words = runner.parse_hex_words(REPO_ROOT / "firmware" / "build" / "nec_ir.hex")
    end_idx = len(words) - 1
    while end_idx >= 0 and words[end_idx] != 0xF000:
        end_idx -= 1
    if end_idx < 32:
        raise AssertionError("[nec_ir] could not locate 32-bit table before HALT in nec_ir.hex")
    tbl = words[end_idx - 32 : end_idx]
    if any(w not in (0x1000, 0x1080) for w in tbl):
        raise AssertionError(f"[nec_ir] unexpected table word in nec_ir.hex: {[hex(w) for w in tbl]}")
    return [1 if w == 0x1080 else 0 for w in tbl]


def _expected_dmx512_slots(count: int) -> List[int]:
    """Slot 0 is dimmer start code `0x00`; 1-based channel `n` carries `(5 * (n - 1)) & 0xFF`."""
    return [0x00] + [((5 * (n - 1)) & 0xFF) for n in range(1, count)]


EXPECTED_MIDI_MESSAGES: List[Tuple[str, int, int, int]] = [
    ("note_on", 2, 60, 85),
    ("control_change", 2, 1, 64),
    ("note_off", 2, 60, 0),
]

EXPECTED_USB_LS_SETUP = (0x2D, "SETUP", 0x3F, 0, True)
EXPECTED_USB_LS_DATA0 = (0xC3, "DATA0", b"\x80\x06\xff\x01\x00\x00\x12\x00", True)

EXPECTED_SWD_HIGH_CYCLES: Dict[str, Tuple[float, float]] = {
    "reset1": (1.0, 1.0),
    "switch": (7.0, 7.0),
    "reset2": (1.0, 1.0),
    "idle": (2.0, 2.0),
    "request": (7.0, 7.0),
    "response": (1.0, 1.0),
}
EXPECTED_SWD_LOW_CYCLES: Dict[str, Tuple[float, float]] = {
    "reset1": (3.0, 11.0),
    "switch": (2.0, 2.0),
    "reset2": (2.0, 6.0),
    "idle": (2.0, 11.0),
    "request": (2.0, 2.0),
    "response": (4.0, 7.0),
}


def grade_family_rle(family: str, exec_res: runner.ExecResult) -> Dict[str, Any]:
    """Grade a captured 50.000 MHz `host_bridge` RLE trace against the independent reference model."""
    if not exec_res.crc_match or exec_res.hw_crc != exec_res.expected_crc:
        raise AssertionError(
            f"[{family}] hardware PM_CRC mismatch: status=0x{exec_res.status:02x}, "
            f"hw=0x{exec_res.hw_crc:04x}, expected=0x{exec_res.expected_crc:04x}"
        )

    delegated = {
        "uart": "uart_tx",
        "spi": "spi_mode0",
        "i2c": "i2c_fast",
        "can_2a": "can_2a",
    }
    if family in delegated:
        res = runner.grade_trace(delegated[family], exec_res, require_pm_crc=False)
        if family == "i2c":
            for rec in exec_res.rle_records:
                if (rec.uio_oe & rec.uio_out & 0x0C) != 0:
                    raise AssertionError("[i2c] open-drain violation on SCL/SDA (uio[3:2])")
            if res.get("address") != "0x50W" or res.get("data_bytes") != [] or res.get("acks") != [False]:
                raise AssertionError(f"[i2c] unexpected standalone NACK outcome: {res}")
        elif family == "can_2a":
            if res.get("uo_status") != "0x61":
                raise AssertionError(f"[can_2a] standalone lone-node status {res.get('uo_status')} != 0x61")
        return {**res, "family": family, "rle_records": len(exec_res.rle_records)}

    if not exec_res.ran:
        raise AssertionError(f"[{family}] DUT did not enter run_phase (status=0x{exec_res.status:02x})")
    spec = SPEC_BY_FAMILY[family]
    if exec_res.trace_overflow and not spec.allows_internal_rle_overflow:
        raise AssertionError(f"[{family}] RLE trace buffer overflowed ({len(exec_res.rle_records)} records)")

    pins = runner.reconstruct_captured_pins(exec_res.rle_records)
    merged = _coalesce_rle(exec_res.rle_records)

    if family == "ws2812":
        din = pins["uo7"].signal
        t_end = (exec_res.total_captured_cycles - 1) * CLK_NS
        dec = runner.Ws2812Decoder().decode(din, 0.0, t_end)
        if dec.violations:
            raise AssertionError(f"[ws2812] timing violations: {dec.violations[:5]}")
        want_px = _expected_ws2812_pixels()
        if len(dec.latched_frames) != 2:
            raise AssertionError(f"[ws2812] expected 2 latched frames, got {len(dec.latched_frames)}")
        for k, frm in enumerate(dec.latched_frames):
            got_px = frm.pixels()
            if got_px != want_px:
                raise AssertionError(f"[ws2812] frame {k} pixels {got_px} != expected {want_px}")
        return {
            "family": "ws2812",
            "pass": True,
            "latched_frames": len(dec.latched_frames),
            "pixels_per_frame": len(want_px),
            "pixels": [list(p) for p in want_px],
            "rle_records": len(exec_res.rle_records),
        }

    if family == "usb_ls":
        samples_usb: List[Tuple[int, int, int]] = []
        cyc = 0
        for rec in exec_res.rle_records:
            if rec.uio_oe != 0:
                raise AssertionError(f"[usb_ls] unexpected uio_oe=0x{rec.uio_oe:02x}")
            dp = rec.uo_out & 1
            dm = (rec.uo_out >> 1) & 1
            for _ in range(rec.run_cycles):
                samples_usb.append((cyc, dp, dm))
                cyc += 1
        res_u = runner.UsbLsReceiver().decode(samples_usb)
        if res_u.violations or len(res_u.packets) != 2:
            raise AssertionError(f"[usb_ls] decode failed: violations={res_u.violations} pkts={res_u.packets}")
        tok, dat = res_u.packets
        if (tok.pid, tok.pid_name, tok.addr, tok.endp, tok.crc_ok) != EXPECTED_USB_LS_SETUP:
            raise AssertionError(f"[usb_ls] SETUP mismatch: {tok}")
        if (dat.pid, dat.pid_name, bytes(dat.data or b""), dat.crc_ok) != EXPECTED_USB_LS_DATA0:
            raise AssertionError(f"[usb_ls] DATA0 payload mismatch: {dat}")
        return {
            "family": "usb_ls",
            "pass": True,
            "setup_addr": f"0x{tok.addr:02x}",
            "setup_endp": tok.endp,
            "data0_hex": bytes(dat.data or b"").hex(),
            "rle_records": len(exec_res.rle_records),
        }

    if family == "dmx512":
        dec = dmx512.Dmx512Receiver().decode(pins["uo0"].signal)
        if dec.violations or len(dec.packets) != 1:
            raise AssertionError(f"[dmx512] USITT DMX512-A violations: {dec.violations}, pkts={len(dec.packets)}")
        pkt0 = dec.packets[0]
        got_slots = [s.data for s in pkt0.slots]
        want_slots = _expected_dmx512_slots(53)
        if got_slots != want_slots:
            raise AssertionError(f"[dmx512] slots {got_slots} != expected 53-slot walk {want_slots}")
        if round(pkt0.break_ns) != 4609 * 20 or round(pkt0.mab_ns or 0.0) != 605 * 20:
            raise AssertionError(
                f"[dmx512] break/MAB ns {(pkt0.break_ns, pkt0.mab_ns)} != {(4609 * 20, 605 * 20)}"
            )
        return {
            "family": "dmx512",
            "pass": True,
            "break_us": round(pkt0.break_ns / 1000.0, 2),
            "mab_us": round((pkt0.mab_ns or 0.0) / 1000.0, 2),
            "slots": [f"0x{x:02x}" for x in got_slots],
            "rle_records": len(exec_res.rle_records),
        }

    if family == "midi":
        tx = pins["uo0"].signal
        frames = UartDecoder(midi.BAUD).decode(tx)
        wire = bytes(f.data for f in frames)
        decoded = list(midi.decode(wire))
        if decoded != EXPECTED_MIDI_MESSAGES:
            raise AssertionError(f"[midi] decoded {decoded!r}, expected {EXPECTED_MIDI_MESSAGES!r} (wire={wire.hex()})")
        max_drift = max(abs(f.drift_pct) for f in frames)
        if max_drift > 1.0:
            raise AssertionError(f"[midi] frame drift {max_drift:.3f}% > 1.0%")
        return {
            "family": "midi",
            "pass": True,
            "baud": midi.BAUD,
            "messages": [f"{k}(ch={ch},d1={a},d2={b})" for k, ch, a, b in decoded],
            "max_drift_pct": round(max_drift, 4),
            "rle_records": len(exec_res.rle_records),
        }

    if family == "i2s":
        res = I2sReceiver().decode(
            pins["uo6"].signal, pins["uo5"].signal, pins["uo7"].signal, -1.0, 1e18
        )
        if res.violations:
            raise AssertionError(f"[i2s] Philips I2S violations: {res.violations[:5]}")
        if round(res.period_ns, 2) != 320.0:
            raise AssertionError(f"[i2s] BCLK period {res.period_ns} ns != 320.0 ns (16 cycles)")
        samples = res.samples()
        tbl = _expected_i2s_frames()
        # WS starts at 0 (L) then transitions to 1 (R) at slot 0's end, so complete slots decode R0, L1, R1, L2, R2, L3, R3:
        expected_stream: List[Tuple[str, int]] = [("R", tbl[0][1])]
        for f_idx in range(1, 16):
            expected_stream.append(("L", tbl[f_idx][0]))
            expected_stream.append(("R", tbl[f_idx][1]))
        if len(samples) != 7 or list(samples) != expected_stream[: len(samples)]:
            raise AssertionError(f"[i2s] decoded words {samples} != expected {expected_stream[:7]}")
        return {
            "family": "i2s",
            "pass": True,
            "bclk_period_ns": round(res.period_ns, 2),
            "words_decoded": len(samples),
            "words": [[ch, val] for ch, val in samples],
            "setup_min_ns": round(res.setup_min_ns, 2),
            "hold_min_ns": round(res.hold_min_ns, 2),
            "rle_records": len(exec_res.rle_records),
        }

    if family == "modbus_rtu":
        bit_ns = 434 * CLK_NS
        times: List[float] = []
        imgs: List[int] = []
        for start_cyc, _run_cyc, _uo, uio_oe, uio_out in merged:
            img = modbus_rtu.client_line_image(uio_out, uio_oe, de_bit=4, tx_bit=5)
            if not imgs or img != imgs[-1]:
                times.append(start_cyc * CLK_NS)
                imgs.append(img)
        # Slice first DE-high transmit window (including preceding idle sample)
        de_mask = 1 << 4
        first_hi = next((i for i, v in enumerate(imgs) if v & de_mask), None)
        if first_hi is None:
            raise AssertionError("[modbus_rtu] DE (uio[4]) never asserted")
        end_hi = next((i for i in range(first_hi + 1, len(imgs)) if not (imgs[i] & de_mask)), None)
        if end_hi is None:
            raise AssertionError("[modbus_rtu] DE (uio[4]) window did not close within capture")
        lo = max(0, first_hi - 1)
        reps = modbus_rtu.decode_frame(times[lo : end_hi + 1], imgs[lo : end_hi + 1], bit_ns, de_bit=4, tx_bit=5)
        if len(reps) != 1 or reps[0].decoded() is None:
            raise AssertionError(f"[modbus_rtu] failed to decode RTU frame: {reps}")
        de_errs = modbus_rtu.check_de_window(reps[0], bit_ns)
        if de_errs:
            raise AssertionError(f"[modbus_rtu] DE window violations: {de_errs}")
        want = modbus_rtu.frame_bytes(modbus_rtu.ClientConversation().request())
        got = reps[0].decoded()
        if got != want:
            raise AssertionError(f"[modbus_rtu] frame {got.hex()} != expected {want.hex()}")
        return {
            "family": "modbus_rtu",
            "pass": True,
            "baud": round(1e9 / bit_ns, 1),
            "frame_hex": got.hex(),
            "crc16_residual": modbus_rtu.crc16_modbus(got),
            "rle_records": len(exec_res.rle_records),
        }

    if family == "ps2":
        snaps: List[ps2.Snap] = []
        for start_cyc, _run_cyc, _uo, uio_oe, uio_out in merged:
            if (uio_oe & uio_out) != 0:
                raise AssertionError(
                    f"[ps2] open-drain violation: drove high bits 0x{uio_oe & uio_out:02x}"
                )
            if (uio_oe & ~0x0C) != 0:
                raise AssertionError(f"[ps2] drove non-PS/2 uio pins 0x{uio_oe:02x}")
            clk_lv = _pad_level(uio_out, uio_oe, 2, pull_up=True)
            dat_lv = _pad_level(uio_out, uio_oe, 3, pull_up=True)
            snaps.append(
                ps2.Snap(
                    t=start_cyc * CLK_NS,
                    clk=clk_lv,
                    data=dat_lv,
                    hclk=False,
                    hdata=False,
                )
            )
        t_end = exec_res.total_captured_cycles * CLK_NS
        res = ps2.check(snaps, t_end=t_end)
        if res.violations:
            raise AssertionError(f"[ps2] protocol violations: {res.violations[:5]}")
        got_ps2 = [(f.direction, f.byte) for f in res.frames]
        if got_ps2 != [("dev->host", 0xAA)]:
            raise AssertionError(f"[ps2] expected [('dev->host', 0xaa)] BAT frame, got {got_ps2}")
        return {
            "family": "ps2",
            "pass": True,
            "frames": [f"0x{f.byte:02x}" for f in res.frames if f.byte is not None],
            "directions": [f.direction for f in res.frames],
            "rle_records": len(exec_res.rle_records),
        }

    if family == "dali":
        # Reconstruct coalesced constant-level runs on TX = uio[0]
        tx_runs: List[Tuple[int, int]] = []  # (level, duration_cycles)
        for _start_cyc, run_cyc, _uo, uio_oe, uio_out in merged:
            lv = _pad_level(uio_out, uio_oe, 0, pull_up=True)
            if tx_runs and tx_runs[-1][0] == lv:
                tx_runs[-1] = (lv, tx_runs[-1][1] + run_cyc)
            else:
                tx_runs.append((lv, run_cyc))
        # First run is idle high (1); forward frame begins at first falling edge (level 0)
        first_low = next((i for i, (lv, _) in enumerate(tx_runs) if lv == 0), None)
        if first_low is None:
            raise AssertionError("[dali] TX (uio[0]) never pulled low for start bit")
        symbols: List[int] = []
        idx = first_low
        while len(symbols) < 34 and idx < len(tx_runs):
            lv, dur_cyc = tx_runs[idx]
            cnt = dali.forward_run(dur_cyc)
            symbols.extend([lv] * cnt)
            idx += 1
        word = dali.decode_forward(symbols)
        if word != 0x0054:
            raise AssertionError(f"[dali] forward Manchester word 0x{word:04x} != expected 0x0054")
        if idx >= len(tx_runs) or tx_runs[idx][0] != 1:
            raise AssertionError("[dali] stop condition did not release bus high")
        return {
            "family": "dali",
            "pass": True,
            "forward_word": f"0x{word:04x}",
            "manchester_half_bits": len(symbols),
            "rle_records": len(exec_res.rle_records),
        }

    if family == "onewire":
        # Verify open-drain discipline on DQ = uio[3], exact 24,003-cycle (480.06 us) reset low pulse,
        # exact 3,507-cycle (70.14 us, inside [60, 75] us DS18B20 presence window) release-to-status delay,
        # and standalone no-presence status 0x02 on uo_out.
        dq_runs: List[Tuple[int, int, int]] = []  # (start_cyc, dur_cyc, dq_level)
        status_edges: List[Tuple[int, int]] = []
        for start_cyc, run_cyc, uo, uio_oe, uio_out in merged:
            if (uio_oe & uio_out) != 0:
                raise AssertionError(
                    f"[onewire] open-drain violation: drove high 0x{uio_oe & uio_out:02x}"
                )
            if (uio_oe & ~0x08) != 0:
                raise AssertionError(f"[onewire] drove non-DQ uio pins 0x{uio_oe:02x}")
            if uo not in (0x00, 0x02):
                raise AssertionError(f"[onewire] unexpected uo_out byte 0x{uo:02x}")
            if not status_edges or status_edges[-1][1] != uo:
                status_edges.append((start_cyc, uo))
            lv = _pad_level(uio_out, uio_oe, 3, pull_up=True)
            if dq_runs and dq_runs[-1][2] == lv:
                dq_runs[-1] = (dq_runs[-1][0], dq_runs[-1][1] + run_cyc, lv)
            else:
                dq_runs.append((start_cyc, run_cyc, lv))
        if len(dq_runs) != 3 or [lv for _s, _d, lv in dq_runs] != [1, 0, 1]:
            raise AssertionError(f"[onewire] expected [idle=1, reset=0, release=1] DQ runs, got {dq_runs}")
        reset_cyc = dq_runs[1][1]
        if reset_cyc != 24_003:
            raise AssertionError(f"[onewire] reset low pulse {reset_cyc} cycles != expected 24,003 (480.06 us)")
        release_cyc = dq_runs[2][0]
        if len(status_edges) != 2 or status_edges[0][1] != 0x00 or status_edges[1][1] != 0x02:
            raise AssertionError(f"[onewire] unexpected uo_out status transitions: {status_edges}")
        sample_to_status_cyc = status_edges[1][0] - release_cyc
        if sample_to_status_cyc != 3_507:
            raise AssertionError(
                f"[onewire] release-to-status delay {sample_to_status_cyc} cycles != expected 3,507 (70.14 us)"
            )
        return {
            "family": "onewire",
            "pass": True,
            "reset_low_cycles": reset_cyc,
            "reset_low_us": round(reset_cyc * CLK_NS / 1000.0, 2),
            "release_to_status_cycles": sample_to_status_cyc,
            "standalone_status": "0x02",
            "rle_records": len(exec_res.rle_records),
        }

    if family == "swd":
        # Standalone passive pull-up bus (`SWDIO` reads 1 when released -> ACK=0b111 `ACK_NONE`,
        # so the probe executes both >=50-clock line resets, 0xE79E JTAG-to-SWD switch, idle clocks,
        # and the first ADIv5 DPIDR request 0xA5 + turnaround release, then cleanly aborts on ACK_NONE).
        target = SwdTarget(ap=MemAp(), acks={1: swd_mod.ACK_NONE})
        for start_cyc, _run_cyc, uo, uio_oe, uio_out in merged:
            if (uio_oe & ~0x0C) != 0:
                raise AssertionError(f"[swd] drove unexpected uio bits 0x{uio_oe:02x}")
            if uo not in (0x00, 0x08):
                raise AssertionError(f"[swd] unexpected uo_out sample byte 0x{uo:02x}")
            swclk = _pad_level(uio_out, uio_oe, 2, pull_up=False)
            host_oe = bool((uio_oe >> 3) & 1)
            swdio = ((uio_out >> 3) & 1) if host_oe else 1
            target.on_pad(start_cyc * CLK_NS, swclk, swdio, host_oe)
        target.finish(exec_res.total_captured_cycles * CLK_NS)
        if target.violations:
            raise AssertionError(f"[swd] ADIv5 protocol violations: {target.violations[:5]}")
        info_swd = target.report()
        if not target.connected or info_swd["rises"] != 173:
            raise AssertionError(f"[swd] expected connected=True and 173 SWCLK rises, got {info_swd}")
        want_reqs = [(True, 0xA5, "start=1 APnDP=0 RnW=1 A2=0 A3=0 parity=1 stop=0 park=1")]
        if info_swd["requests"] != want_reqs:
            raise AssertionError(f"[swd] request mismatch: {info_swd['requests']} != {want_reqs}")
        for phase_k, want_hi in EXPECTED_SWD_HIGH_CYCLES.items():
            if info_swd["swclk_high_cycles"].get(phase_k) != want_hi:
                raise AssertionError(f"[swd] {phase_k} SWCLK high cycles {info_swd['swclk_high_cycles']} != {want_hi}")
        for phase_k, want_lo in EXPECTED_SWD_LOW_CYCLES.items():
            if info_swd["swclk_low_cycles"].get(phase_k) != want_lo:
                raise AssertionError(f"[swd] {phase_k} SWCLK low cycles {info_swd['swclk_low_cycles']} != {want_lo}")
        req0 = target.requests[0]
        return {
            "family": "swd",
            "pass": True,
            "connected_swd": target.connected,
            "swclk_rises": info_swd["rises"],
            "first_request_byte": f"0x{(req0.byte or 0):02x}",
            "first_request_fields": req0.field_decode(),
            "requests_observed": len(target.requests),
            "rle_records": len(exec_res.rle_records),
        }

    if family == "jtag":
        # Standalone pull-up on TDO (`uio[2]` = 1 -> equivalent to IDCODE=0xFFFFFFFF / all-ones TDO):
        # Verify exact 77 TCK rises, >=5 TMS=1 reset clocks, exact 32 / 16 / 9 scan lengths,
        # all-ones 16-bit BYPASS IR load, non-palindromic 0x4B TDI pattern + 0 flush bit in BYPASS DR,
        # exact TCK high/low cycle widths per TAP state (`verification/test_firmware_jtag.py`),
        # and uo_out TDO mask discipline ({0x00, 0x04}).
        tap = JtagTap(idcode=0xFFFFFFFF, ir_length=4, require_tms_reset=True)
        uo_seen = set()
        oe_seen = 0
        for start_cyc, _run_cyc, uo, uio_oe, uio_out in merged:
            if (uio_oe & 0x04) != 0:
                raise AssertionError("[jtag] controller illegally drove TDO (uio[2])")
            if (uio_oe & ~0x0B) != 0:
                raise AssertionError(f"[jtag] controller drove non-JTAG uio bits 0x{uio_oe:02x}")
            if uo not in (0x00, 0x04):
                raise AssertionError(f"[jtag] uo_out=0x{uo:02x} carries bits outside TDO mask 0x04")
            uo_seen.add(uo)
            oe_seen |= uio_oe
            tms = _pad_level(uio_out, uio_oe, 0, pull_up=True)
            tdi = _pad_level(uio_out, uio_oe, 1, pull_up=True)
            tck = _pad_level(uio_out, uio_oe, 3, pull_up=False)
            tap.on_pad(
                start_cyc * CLK_NS,
                tck,
                tms,
                tdi,
                tck_host_oe=bool(uio_oe & 8),
                tms_host_oe=bool(uio_oe & 1),
                tdi_host_oe=bool(uio_oe & 2),
                tdo_host_oe=bool(uio_oe & 4),
            )
        tap.finish(exec_res.total_captured_cycles * CLK_NS)
        if tap.violations:
            raise AssertionError(f"[jtag] IEEE 1149.1 violations: {tap.violations[:5]}")
        if oe_seen != 0x0B or uo_seen != {0x00, 0x04}:
            raise AssertionError(f"[jtag] unexpected oe_seen=0x{oe_seen:02x} or uo_seen={sorted(uo_seen)}")
        if not tap.reset_completed or tap.max_tms_high_run < 5 or tap.state != "Run-Test/Idle":
            raise AssertionError(
                f"[jtag] bad reset/final state: reset={tap.reset_completed} tms_hi={tap.max_tms_high_run} state={tap.state}"
            )
        if tap.rise_count != 77:
            raise AssertionError(f"[jtag] expected 77 TCK rises, got {tap.rise_count}")
        if len(tap.scans) != 3:
            raise AssertionError(f"[jtag] expected 3 scans (IDCODE DR, BYPASS IR, BYPASS DR), got {len(tap.scans)}")
        s_id, s_ir, s_byp = tap.scans
        if (s_id.kind, len(s_id.tdi_bits), s_id.tdi_bits, s_id.updated) != ("DR", 32, [0] * 32, True):
            raise AssertionError(f"[jtag] IDCODE Shift-DR mismatch: kind={s_id.kind} len={len(s_id.tdi_bits)} bits={s_id.tdi_bits}")
        if (s_ir.kind, len(s_ir.tdi_bits), s_ir.tdi_bits, s_ir.updated) != ("IR", 16, [1] * 16, True):
            raise AssertionError(f"[jtag] BYPASS Shift-IR must be 16 ones: kind={s_ir.kind} len={len(s_ir.tdi_bits)} bits={s_ir.tdi_bits}")
        assert_bypass_load(tap, 16)
        if (s_byp.kind, len(s_byp.tdi_bits), s_byp.updated) != ("DR", 9, True):
            raise AssertionError(f"[jtag] BYPASS Shift-DR must be 9 bits: kind={s_byp.kind} len={len(s_byp.tdi_bits)}")
        byp_tdi_byte = sum((b & 1) << idx for idx, b in enumerate(s_byp.tdi_bits[:8]))
        if byp_tdi_byte != 0x4B or s_byp.tdi_bits[8] != 0:
            raise AssertionError(
                f"[jtag] BYPASS TDI pattern 0x{byp_tdi_byte:02x} (flush={s_byp.tdi_bits[8]}) != expected 0x4b (flush=0)"
            )
        info_jtag = tap.report()
        if info_jtag["tck_high_cycles_overall"] != (1.0, 1.0):
            raise AssertionError(f"[jtag] TCK high cycles {info_jtag['tck_high_cycles_overall']} != (1.0, 1.0)")
        if info_jtag["tck_low_cycles"].get("Test-Logic-Reset") != (3.0, 6.0):
            raise AssertionError(f"[jtag] Test-Logic-Reset TCK low {info_jtag['tck_low_cycles']} != (3.0, 6.0)")
        if info_jtag["tck_low_cycles"].get("Shift-IR") != (8.0, 10.0):
            raise AssertionError(f"[jtag] Shift-IR TCK low {info_jtag['tck_low_cycles']} != (8.0, 10.0)")
        if info_jtag["tck_low_cycles"].get("Shift-DR") != (8.0, 16.0):
            raise AssertionError(f"[jtag] Shift-DR TCK low {info_jtag['tck_low_cycles']} != (8.0, 16.0)")
        return {
            "family": "jtag",
            "pass": True,
            "final_state": tap.state,
            "tck_rises": tap.rise_count,
            "bypass_tdi_pattern": f"0x{byp_tdi_byte:02x}",
            "scans": [{"kind": s.kind, "bits": len(s.tdi_bits)} for s in tap.scans],
            "rle_records": len(exec_res.rle_records),
        }

    if family == "nec_ir":
        want_nec_bits = _expected_nec_ir_bits()
        ir_sig = pins["uo7"].signal
        t_end = exec_res.total_captured_cycles * CLK_NS
        dec = NecIrDecoder().decode(ir_sig, 0.0, t_end)
        if not exec_res.trace_overflow:
            if dec.violations or len(dec.frames) < 1:
                raise AssertionError(f"[nec_ir] full-capture decode failed: {dec.violations}")
            f0 = dec.frames[0]
            if list(f0.bits) != want_nec_bits:
                raise AssertionError(f"[nec_ir] decoded bits {f0.bits} != expected {want_nec_bits}")
            return {
                "family": "nec_ir",
                "pass": True,
                "mode": "full_frame",
                "address": f"0x{(f0.addr or 0):02x}",
                "command": f"0x{(f0.cmd or 0):02x}",
                "rle_records": len(exec_res.rle_records),
            }
        # Partial internal RLE check: every complete carrier period must be exactly 1316 cycles (26,320 ns),
        # leader mark = 449,195 cycles (8,983,900 ns, 342 pulses), leader space = 225,000 cycles (4,500,000 ns),
        # and exact 29 data bits matching `nec_ir.hex` bit-for-bit before record #2,048.
        ir_runs: List[Tuple[int, int]] = []
        for _sc, rc, uo, _oe, _uo_io in merged:
            if uo not in (0x00, 0x80):
                raise AssertionError(f"[nec_ir] unexpected uo_out byte 0x{uo:02x}")
            lv = (uo >> 7) & 1
            if ir_runs and ir_runs[-1][0] == lv:
                ir_runs[-1] = (lv, ir_runs[-1][1] + rc)
            else:
                ir_runs.append((lv, rc))
        marks_spaces: List[Tuple[str, int, int]] = []
        i = 0
        if ir_runs and ir_runs[0][0] == 0:
            i = 1
        while i < len(ir_runs):
            if ir_runs[i][0] != 1:
                break
            m_cyc = 0
            pulses = 0
            while i < len(ir_runs) and ir_runs[i][0] == 1:
                hi_c = ir_runs[i][1]
                if hi_c != 439:
                    raise AssertionError(f"[nec_ir] carrier high pulse {hi_c} cycles != 439")
                m_cyc += hi_c
                pulses += 1
                if i + 1 < len(ir_runs) and ir_runs[i + 1][0] == 0 and ir_runs[i + 1][1] == 877:
                    m_cyc += 877
                    i += 2
                else:
                    i += 1
                    break
            marks_spaces.append(("mark", m_cyc, pulses))
            if i < len(ir_runs) and ir_runs[i][0] == 0:
                marks_spaces.append(("space", ir_runs[i][1], 0))
                i += 1
        if len(marks_spaces) < 60:
            raise AssertionError(f"[nec_ir] too few marks/spaces before RLE saturation: {len(marks_spaces)}")
        if marks_spaces[0] != ("mark", 449_195, 342):
            raise AssertionError(f"[nec_ir] bad leader mark: {marks_spaces[0]}")
        if marks_spaces[1] != ("space", 225_000, 0):
            raise AssertionError(f"[nec_ir] bad leader space: {marks_spaces[1]}")
        bits_seen: List[int] = []
        for mk, sp in zip(marks_spaces[2::2], marks_spaces[3::2]):
            if mk != ("mark", 28_075, 22):
                raise AssertionError(f"[nec_ir] bad data mark: {mk}")
            if sp[1] == 28_125:
                bits_seen.append(0)
            elif sp[1] == 84_375:
                bits_seen.append(1)
            else:
                raise AssertionError(f"[nec_ir] bad data space: {sp}")
        if len(exec_res.rle_records) != 2048:
            raise AssertionError(
                f"[nec_ir] overflowed RLE trace expected 2,048 records, got {len(exec_res.rle_records)}"
            )
        if len(bits_seen) != 30 or bits_seen != want_nec_bits[:30]:
            raise AssertionError(
                f"[nec_ir] RLE prefix bits ({len(bits_seen)}: {bits_seen}) != expected 30-bit prefix {want_nec_bits[:30]}"
            )
        # Also verify the trailing truncated mark #30 before record #2,048 has only valid 439-cycle carrier highs
        if len(marks_spaces) % 2 == 1:
            tail_mk = marks_spaces[-1]
            if tail_mk[0] != "mark" or not (1 <= tail_mk[2] <= 22):
                raise AssertionError(f"[nec_ir] bad trailing partial mark at RLE boundary: {tail_mk}")
        addr = sum(bits_seen[b] << b for b in range(8))
        cmd = sum(bits_seen[16 + b] << b for b in range(8))
        return {
            "family": "nec_ir",
            "pass": True,
            "mode": "internal_rle_2048_prefix (full 32-bit frame on Saleae ch 6)",
            "carrier_period_cycles": 1316,
            "leader_mark_cycles": 449_195,
            "leader_space_cycles": 225_000,
            "verified_bits_in_rle": len(bits_seen),
            "address": f"0x{addr:02x}",
            "command": f"0x{cmd:02x}",
            "rle_records": len(exec_res.rle_records),
        }

    raise ValueError(f"unknown protocol family {family!r}")


def _saleae_chunk_to_signal(chunk: Any, t0_s: Optional[float] = None, t1_s: Optional[float] = None) -> Tuple[Signal, float]:
    """Convert a `saleae_tools.binexport` DigitalChunk into a `waveform.Signal` in nanoseconds."""
    transitions = list(chunk.transitions)
    if not transitions:
        return Signal(initial=int(chunk.initial_state)), 1e6
    base_s = t0_s if t0_s is not None else max(0.0, transitions[0] - 10e-6)
    end_s = t1_s if t1_s is not None else (transitions[-1] + 500e-6)
    init_lv = int(chunk.level_at(base_s))
    sig = Signal(initial=init_lv)
    cur = init_lv
    for t_s in transitions:
        if t_s <= base_s:
            continue
        if t_s > end_s:
            break
        cur = 1 - cur
        sig.transitions.append(((t_s - base_s) * 1e9, cur))
    return sig, (end_s - base_s) * 1e9


class _StdlibDigitalChunk:
    """Zero-dependency stdlib reader for Saleae Logic 2 `<SALEAE>` digital v0/v1 `.bin` files."""

    def __init__(self, initial_state: int, begin_time: float, end_time: float, transitions: Any) -> None:
        self.initial_state = initial_state
        self.begin_time = begin_time
        self.end_time = end_time
        self.transitions = transitions

    def level_at(self, t: float) -> int:
        from bisect import bisect_right

        return self.initial_state ^ (bisect_right(self.transitions, t) & 1)


def _read_saleae_digital_chunk(path: Path, saleae_tools_src: Optional[Path] = None) -> Any:
    """Read chunk 0 of a Saleae Logic 2 digital binary export (`saleae_tools` if present, else pure stdlib)."""
    if saleae_tools_src is None:
        cand = Path.home() / "2am" / "saleae-tools" / "src"
        if cand.is_dir():
            saleae_tools_src = cand
    if saleae_tools_src is not None and str(saleae_tools_src) not in sys.path:
        sys.path.insert(0, str(saleae_tools_src))
    try:
        from saleae_tools.binexport import read_digital  # type: ignore

        return read_digital(str(path)).chunks[0]
    except ImportError:
        import array
        import struct

        data = path.read_bytes()
        magic, version, kind = struct.unpack_from("<8sii", data, 0)
        if magic != b"<SALEAE>" or version not in (0, 1) or kind != 0:
            raise ValueError(f"{path}: unsupported Saleae binary header {(magic, version, kind)}")
        off = 16
        if version == 0:
            init_st, t_beg, t_end, n_tr = struct.unpack_from("<IddQ", data, off)
            off += 28
        else:
            (cnt,) = struct.unpack_from("<Q", data, off)
            if cnt < 1:
                raise ValueError(f"{path}: empty v1 digital export")
            off += 8
            init_st, _rate, t_beg, t_end, n_tr = struct.unpack_from("<IdddQ", data, off)
            off += 36
        arr = array.array("d")
        arr.frombytes(data[off : off + 8 * n_tr])
        if sys.byteorder != "little":
            arr.byteswap()
        return _StdlibDigitalChunk(init_st, t_beg, t_end, arr)


def _saleae_run_window(export_dir: Path, max_span_s: Optional[float] = None) -> Tuple[Optional[float], Optional[float]]:
    """Use `digital_12.bin` (`probe_run_phase` rising edge) when captured to window `[t_run, t_end]`."""
    p12 = export_dir / "digital_12.bin"
    if not p12.is_file():
        return None, None
    c12 = _read_saleae_digital_chunk(p12)
    cur = int(c12.initial_state)
    rises: List[float] = []
    falls_after: List[float] = []
    for t_s in c12.transitions:
        cur = 1 - cur
        if cur == 1 and not rises:
            rises.append(t_s)
        elif cur == 0 and rises and not falls_after:
            falls_after.append(t_s)
    if not rises:
        return None, None
    # Offset by +20 ns (1 core clock cycle) past `probe_run_phase` rising edge so 1-sample
    # (10 ns at 100 MS/s) LVCMOS33 pad skew between D12 and idle-high `uo_out` pads settles.
    t0 = rises[0] + 20e-9
    t1 = falls_after[0] if falls_after else None
    if max_span_s is not None:
        t_cap = rises[0] + max_span_s
        t1 = min(t1, t_cap) if t1 is not None else t_cap
    return t0, t1


def _saleae_clock_mhz(export_dir: Path) -> Optional[float]:
    """Measure physical FPGA crystal frequency (50 MHz = 2 * `probe_clk_div2` on `digital_9.bin`)."""
    p9 = export_dir / "digital_9.bin"
    if not p9.is_file():
        return None
    c9 = _read_saleae_digital_chunk(p9)
    tr = list(c9.transitions)
    if len(tr) < 200:
        return None
    # Every 2 transitions is 1 full 25 MHz period (2 core 50 MHz cycles)
    n_periods = (len(tr) - 1) // 2
    span_s = tr[2 * n_periods] - tr[0]
    if span_s <= 0:
        return None
    div2_hz = n_periods / span_s
    return round((2.0 * div2_hz) / 1e6, 6)


def grade_saleae_export(family: str, export_dir: Path, saleae_tools_src: Optional[Path] = None) -> Dict[str, Any]:
    """Grade an external 50-100 MS/s Saleae Logic Pro 16 binary capture (`digital_*.bin`) for a wired `uo_out` family."""

    def load_uo(bit: int) -> Any:
        ch = DEFAULT_SALEAE_UO_MAP[bit]
        return _read_saleae_digital_chunk(export_dir / f"digital_{ch}.bin", saleae_tools_src)

    clk_mhz = _saleae_clock_mhz(export_dir)
    spec = SPEC_BY_FAMILY[family]
    missing_channels = [ch for ch in spec.saleae_channels if not (export_dir / f"digital_{ch}.bin").is_file()]
    if missing_channels:
        return {
            "saleae_pass": None,
            "channels": [ch for ch in spec.saleae_channels if ch not in missing_channels],
            "missing_channels": missing_channels,
            "reason": "missing required channels",
            "measured_fpga_clk_mhz": clk_mhz,
        }

    if family == "uart":
        t0, t1 = _saleae_run_window(export_dir, spec.capture_cycles * 20e-9)
        sig, _ = _saleae_chunk_to_signal(load_uo(0), t0, t1)
        reps = UartDecoder(1_000_000).decode(sig)
        got = [r.data for r in reps]
        if got != [0x5A, 0xA5]:
            raise AssertionError(f"[saleae:uart] decoded {got!r}, expected [0x5a, 0xa5]")
        if max(abs(r.drift_pct) for r in reps) > 2.0:
            raise AssertionError(f"[saleae:uart] excessive drift in {reps}")
        return {"saleae_pass": True, "channels": [3], "frames": [hex(x) for x in got], "measured_fpga_clk_mhz": clk_mhz}

    if family == "can_2a":
        t0, t1 = _saleae_run_window(export_dir, spec.capture_cycles * 20e-9)
        sig, span_ns = _saleae_chunk_to_signal(load_uo(0), t0, t1)
        dec = runner.CanReceiver(runner.CAN_BIT_PERIOD_NS).decode(sig, 0.0, span_ns)
        if dec.violations or len(dec.frames) != 1:
            raise AssertionError(f"[saleae:can_2a] failed: {dec.violations}, frames={dec.frames}")
        f0 = dec.frames[0]
        if (f0.can_id, f0.rtr, f0.dlc, list(f0.data), bool(f0.crc_ok)) != (0x5A5, 0, 3, [0x11, 0x1F, 0x22], True):
            raise AssertionError(f"[saleae:can_2a] unexpected CAN frame: {f0}")
        return {
            "saleae_pass": True,
            "channels": [3],
            "can_id": hex(f0.can_id),
            "data": [hex(b) for b in f0.data],
            "measured_fpga_clk_mhz": clk_mhz,
        }

    if family == "dmx512":
        t0, t1 = _saleae_run_window(export_dir, spec.capture_cycles * 20e-9)
        sig, _ = _saleae_chunk_to_signal(load_uo(0), t0, t1)
        rep = dmx512.Dmx512Receiver().decode(sig)
        if rep.violations or len(rep.packets) != 1:
            raise AssertionError(f"[saleae:dmx512] violations: {rep.violations}, pkts={len(rep.packets)}")
        got_slots = [s.data for s in rep.packets[0].slots]
        want_slots = _expected_dmx512_slots(53)
        if got_slots != want_slots:
            raise AssertionError(f"[saleae:dmx512] slots {got_slots} != expected 53-slot walk {want_slots}")
        return {
            "saleae_pass": True,
            "channels": [3],
            "slots_decoded": len(got_slots),
            "first_slots": [f"0x{x:02x}" for x in got_slots[:8]],
            "measured_fpga_clk_mhz": clk_mhz,
        }

    if family == "midi":
        t0, t1 = _saleae_run_window(export_dir, spec.capture_cycles * 20e-9)
        sig, _ = _saleae_chunk_to_signal(load_uo(0), t0, t1)
        frames = UartDecoder(midi.BAUD).decode(sig)
        msgs = list(midi.decode(bytes(f.data for f in frames)))
        if msgs != EXPECTED_MIDI_MESSAGES:
            raise AssertionError(f"[saleae:midi] decoded {msgs} != expected {EXPECTED_MIDI_MESSAGES}")
        return {"saleae_pass": True, "channels": [3], "messages": len(msgs), "measured_fpga_clk_mhz": clk_mhz}

    if family == "ws2812":
        t0, t1 = _saleae_run_window(export_dir, spec.capture_cycles * 20e-9)
        sig, span_ns = _saleae_chunk_to_signal(load_uo(7), t0, t1)
        dec = runner.Ws2812Decoder().decode(sig, 0.0, span_ns)
        if dec.violations or not dec.latched_frames:
            raise AssertionError(f"[saleae:ws2812] failed: {dec.violations}")
        want_px = _expected_ws2812_pixels()
        for k, frm in enumerate(dec.latched_frames):
            if frm.pixels() != want_px:
                raise AssertionError(f"[saleae:ws2812] frame {k} pixels {frm.pixels()} != expected {want_px}")
        return {
            "saleae_pass": True,
            "channels": [6],
            "latched_frames": len(dec.latched_frames),
            "pixels": len(want_px),
            "measured_fpga_clk_mhz": clk_mhz,
        }

    if family == "nec_ir":
        # Do NOT truncate NEC IR at internal RLE's 2,048-record point: Saleae captures all 32 bits + latch!
        t0, _ = _saleae_run_window(export_dir, None)
        t1 = (t0 + 0.080) if t0 is not None else None
        sig, span_ns = _saleae_chunk_to_signal(load_uo(7), t0, t1)
        dec = NecIrDecoder().decode(sig, 0.0, span_ns)
        if dec.violations or len(dec.frames) != 1:
            raise AssertionError(f"[saleae:nec_ir] failed: {dec.violations}, frames={dec.frames}")
        f0 = dec.frames[0]
        want_bits = _expected_nec_ir_bits()
        if not f0.complete or list(f0.bits) != want_bits or len(dec.carrier_periods) != 1034:
            raise AssertionError(
                f"[saleae:nec_ir] frame mismatch: complete={f0.complete} bits={f0.bits} pulses={len(dec.carrier_periods)}"
            )
        return {
            "saleae_pass": True,
            "channels": [6],
            "complete_32bit_frame": bool(f0.complete),
            "bits_decoded": len(f0.bits),
            "address": f"0x{(f0.addr or 0):02x}",
            "inv_address": f"0x{(f0.inv_addr or 0):02x}",
            "command": f"0x{(f0.cmd or 0):02x}",
            "inv_command": f"0x{(f0.inv_cmd or 0):02x}",
            "carrier_pulses_measured": len(dec.carrier_periods),
            "measured_fpga_clk_mhz": clk_mhz,
        }

    if family == "usb_ls":
        import math

        c_dp, c_dm = load_uo(0), load_uo(1)
        t_clk = 1.0 / ((clk_mhz or 50.0) * 1e6)
        t_run, t_lim = _saleae_run_window(export_dir, spec.capture_cycles * t_clk)
        rises: List[float] = []
        for ch_obj in (c_dp, c_dm):
            lv = int(ch_obj.initial_state)
            for t in ch_obj.transitions:
                lv = 1 - lv
                if lv == 1 and (t_run is None or t >= t_run) and (t_lim is None or t <= t_lim):
                    rises.append(t)
        all_t = sorted(
            t for t in (set(c_dp.transitions) | set(c_dm.transitions))
            if (t_run is None or t >= t_run) and (t_lim is None or t <= t_lim)
        )
        if not all_t or not rises:
            raise AssertionError("[saleae:usb_ls] no transitions on digital_3/digital_2")
        rises.sort()
        if clk_mhz is None and len(rises) >= 4:
            # Estimate `t_clk` directly from first-to-last rising-edge span when D9 is absent
            span_r = rises[-1] - rises[0]
            est_cyc = round(span_r / 20e-9)
            if est_cyc > 100:
                t_clk = span_r / est_cyc
        # Phase-lock the synchronous `t_clk` sample grid to rising edges + 0.25*t_clk (+5 ns):
        # NMOS falling edges cross 1.65 V 0-10 ns before PMOS rising edges (LVCMOS33 V_CRS),
        # so rising edges mark transition completion with unimodal phase modulo `t_clk`.
        ref_base = t_run if t_run is not None else max(0.0, all_t[0] - 2e-6)
        ang = [2.0 * math.pi * (((t - ref_base) % t_clk) / t_clk) for t in rises]
        phase = (
            math.atan2(sum(math.sin(a) for a in ang), sum(math.cos(a) for a in ang)) % (2.0 * math.pi)
        ) / (2.0 * math.pi) * t_clk
        t0 = ref_base + phase + 0.25 * t_clk
        t1 = t_lim if t_lim is not None else (all_t[-1] + 5e-6)
        n_cyc = int(round((t1 - t0) / t_clk)) + 1
        samples = [
            (k, int(c_dp.level_at(t0 + k * t_clk)), int(c_dm.level_at(t0 + k * t_clk)))
            for k in range(n_cyc)
        ]
        res = runner.UsbLsReceiver().decode(samples)
        if res.violations or len(res.packets) != 2:
            raise AssertionError(f"[saleae:usb_ls] failed: {res.violations}, pkts={res.packets}")
        tok, dat = res.packets
        if (tok.pid, tok.pid_name, tok.addr, tok.endp, tok.crc_ok) != EXPECTED_USB_LS_SETUP:
            raise AssertionError(f"[saleae:usb_ls] SETUP mismatch: {tok}")
        if (dat.pid, dat.pid_name, bytes(dat.data or b""), dat.crc_ok) != EXPECTED_USB_LS_DATA0:
            raise AssertionError(f"[saleae:usb_ls] DATA0 payload mismatch: {dat}")
        return {
            "saleae_pass": True,
            "channels": [3, 2],
            "packets": [p.pid_name for p in res.packets],
            "data0_hex": bytes(dat.data or b"").hex(),
            "measured_fpga_clk_mhz": clk_mhz,
        }

    if family == "i2s":
        # BCLK = uo_out[6] (digital_7), SD = uo_out[7] (digital_6); WS (uo_out[5]) is not wired on D0..D15.
        # Sample SD on every BCLK rising edge and verify the 32-BCLK slots (1-BCLK Philips I2S delay + 16 MSB-first
        # audio bits + 16 zero pad bits) match the committed `i2s_tx.hex` table byte-for-byte!
        t0, t1 = _saleae_run_window(export_dir, spec.capture_cycles * 20e-9)
        bclk_c, sd_c = load_uo(6), load_uo(7)
        b_tr = [t for t in bclk_c.transitions if (t0 is None or t >= t0) and (t1 is None or t <= t1)]
        s_tr = [t for t in sd_c.transitions if (t0 is None or t >= t0) and (t1 is None or t <= t1)]
        if len(b_tr) < 100 or len(s_tr) < 10:
            raise AssertionError(f"[saleae:i2s] insufficient BCLK/SD edges: bclk={len(b_tr)} sd={len(s_tr)}")
        periods_ns = [(b_tr[i + 2] - b_tr[i]) * 1e9 for i in range(0, len(b_tr) - 2, 2)]
        mean_period_ns = sum(periods_ns) / len(periods_ns)
        if not (300.0 <= mean_period_ns <= 340.0):
            raise AssertionError(f"[saleae:i2s] BCLK mean period {mean_period_ns:.2f} ns outside [300, 340] ns")
        lv_b = int(bclk_c.initial_state)
        sd_bits: List[int] = []
        for t_s in bclk_c.transitions:
            lv_b = 1 - lv_b
            if lv_b == 1 and (t0 is None or t_s >= t0) and (t1 is None or t_s <= t1):
                sd_bits.append(int(sd_c.level_at(t_s)))
        tbl_i2s = _expected_i2s_frames()
        want_slot_words = [w for pair in tbl_i2s[:4] for w in pair]  # [L0, R0, L1, R1, L2, R2, L3, R3]
        got_slot_words: List[int] = []
        for slot_idx in range(len(want_slot_words)):
            base_bit = 1 + 32 * slot_idx  # 1-BCLK Philips I2S delay after initial WS=0
            if base_bit + 16 > len(sd_bits):
                break
            val = 0
            for b in sd_bits[base_bit : base_bit + 16]:
                val = (val << 1) | b
            got_slot_words.append(val)
            pad_slice = sd_bits[base_bit + 16 : min(len(sd_bits), base_bit + 32)]
            if any(pad_slice):
                raise AssertionError(f"[saleae:i2s] slot {slot_idx} non-zero pad bits: {pad_slice}")
        if len(got_slot_words) < 8 or got_slot_words != want_slot_words[: len(got_slot_words)]:
            raise AssertionError(f"[saleae:i2s] SD slot words {got_slot_words} != expected {want_slot_words}")
        return {
            "saleae_pass": True,
            "channels": [7, 6],
            "bclk_edges": len(b_tr),
            "sd_edges": len(s_tr),
            "bclk_mean_period_ns": round(mean_period_ns, 2),
            "decoded_slot_words": got_slot_words,
            "note": "BCLK (uo6/ch7) & SD (uo7/ch6) audio words verified at 100 MS/s; WS (uo5) unwired on probe harness",
            "measured_fpga_clk_mhz": clk_mhz,
        }

    # For SPI, 1-Wire, SWD and JTAG, these probes only observe status or sampled pins.
    t0, t1 = _saleae_run_window(export_dir, spec.capture_cycles * 20e-9)
    obs_edges = 0
    for ch in spec.saleae_channels:
        c = _read_saleae_digital_chunk(export_dir / f"digital_{ch}.bin", saleae_tools_src)
        obs_edges += sum(1 for t in c.transitions if (t0 is None or t >= t0) and (t1 is None or t <= t1))
    p8 = export_dir / "digital_8.bin"
    uio1_edges = 0
    if p8.is_file():
        c8 = _read_saleae_digital_chunk(p8, saleae_tools_src)
        uio1_edges = sum(1 for t in c8.transitions if (t0 is None or t >= t0) and (t1 is None or t <= t1))
    return {
        "saleae_pass": None,
        "channels": list(spec.saleae_channels),
        "missing_channels": [],
        "reason": "no external protocol check",
        "uo_status_edges": obs_edges,
        "uio1_ch8_edges": uio1_edges,
        "measured_fpga_clk_mhz": clk_mhz,
    }


def run_suite_sim(families: Sequence[str], *, exact_uart: bool = False) -> List[Dict[str, Any]]:
    """Run all requested protocol families in ONE compiled 4-state Icarus simulation."""
    import subprocess
    import tempfile

    iverilog = runner.find_sim_tool("iverilog")
    vvp = runner.find_sim_tool("vvp")
    verilog_sources = runner._common_verilog_sources() + [SCRIPT_DIR / "tb_icepi_zero_loopback.v"]
    C = runner.HostBridgeCodec
    clks_per_bit = 50 if exact_uart else 6

    t_all = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="icepi_16proto_") as tmp:
        tmp_dir = Path(tmp)
        vvp_bin = tmp_dir / "icepi_16proto.vvp"
        script_file = tmp_dir / "uart_script.txt"
        resp_file = tmp_dir / "uart_resp.txt"
        subprocess.run(
            [
                iverilog,
                "-g2012",
                "-Wall",
                f"-Ptb_icepi_zero_loopback.CLKS_PER_BIT={clks_per_bit}",
                "-s",
                "tb_icepi_zero_loopback",
                "-o",
                str(vvp_bin),
            ]
            + [str(s) for s in verilog_sources],
            check=True,
        )

        script_lines: List[str] = []

        def emit_tx(pkt: bytes) -> None:
            for b in pkt:
                script_lines.append(f"T {b:02x}")

        emit_tx(C.encode_ping())
        script_lines.append("R 8")
        emit_tx(C.encode_set_cfg(0x00, 0x03, 0xFF))  # idle-high CAN_RX (ui_in[0]) + UART_RX (ui_in[1])
        script_lines.append("R 5")

        job_meta = []
        for fam in families:
            spec = SPEC_BY_FAMILY[fam]
            hex_path = REPO_ROOT / spec.hex_rel
            words = runner.parse_hex_words(hex_path)
            crc = runner.compute_pm_crc(words)
            emit_tx(C.encode_stage_prog(words))
            script_lines.append("R 6")
            emit_tx(
                C.encode_exec(
                    crc,
                    spec.capture_cycles,
                    serial_load=True,
                    check_crc=True,
                    run_capture=True,
                )
            )
            script_lines.append("R 7")
            emit_tx(C.encode_read_trace(0, 2048))
            script_lines.append("X")
            job_meta.append((fam, spec, hex_path, words, crc))

        script_file.write_text("\n".join(script_lines) + "\n", encoding="utf-8")
        subprocess.run(
            [vvp, str(vvp_bin), f"+SCRIPT={script_file}", f"+RESP={resp_file}"],
            check=True,
        )
        rx_bytes, _pad_comment = runner._read_single_board_response(resp_file)

    total_dt = time.monotonic() - t_all
    cursor = runner._ByteCursor(rx_bytes, "Loopback16")
    C.decode_ping(cursor.take(8))
    if C.decode_set_cfg(cursor.take(5)) != (0x00, 0x03, 0xFF):
        raise AssertionError("SET_CFG echo mismatch")

    results: List[Dict[str, Any]] = []
    for fam, spec, hex_path, words, crc in job_meta:
        cnt, staged_crc = C.decode_stage_prog(cursor.take(6))
        if cnt != len(words) or staged_crc != crc:
            raise AssertionError(f"[{fam}] STAGE_PROG mismatch: {cnt}/{len(words)} 0x{staged_crc:04x}/0x{crc:04x}")
        status, hw_crc, rle_cnt = C.decode_exec(cursor.take(7))
        hdr = cursor.take(4)
        eff_cnt = (hdr[2] << 8) | hdr[3]
        if eff_cnt != rle_cnt:
            raise AssertionError(f"[{fam}] RLE count mismatch: {eff_cnt} vs {rle_cnt}")
        records = C.decode_read_trace(hdr + cursor.take(5 * eff_cnt + 1))
        exec_res = runner.ExecResult(
            program_name=hex_path.name,
            word_count=len(words),
            expected_crc=crc,
            staged_crc=crc,
            hw_crc=hw_crc,
            status=status,
            rle_records=records,
            loaded_banks=(0,),
        )
        try:
            graded = grade_family_rle(fam, exec_res)
        except Exception as exc:
            graded = {
                "family": fam,
                "pass": False,
                "error": f"{type(exc).__name__}: {exc}",
                "rle_records": len(exec_res.rle_records),
            }
        graded["hex_path"] = spec.hex_rel
        graded["hex_sha256"] = hashlib.sha256(hex_path.read_bytes()).hexdigest()[:16]
        graded["word_count"] = len(words)
        graded["pm_crc"] = f"0x{hw_crc:04x}"
        graded["elapsed_s"] = round(total_dt / max(1, len(job_meta)), 3)
        results.append(graded)

    cursor.assert_done()
    return results


def _exec_one_paged_on_open_serial(
    ser: Any,
    hex_path: Path,
    capture_cycles: int,
    *,
    features: int,
    page_records: int = 256,
) -> runner.ExecResult:
    C = runner.HostBridgeCodec
    words = runner.parse_hex_words(hex_path)
    exp_crc = runner.compute_pm_crc(words)
    runner.check_program_capacity(len(words), features)
    ser.write(C.encode_stage_prog(words))
    cnt, scrc = C.decode_stage_prog(ser.read(6))
    if (cnt, scrc) != (len(words), exp_crc):
        raise RuntimeError(f"STAGE_PROG mismatch on {hex_path.name}: {(cnt, scrc)} != {(len(words), exp_crc)}")
    ser.write(C.encode_exec(exp_crc, capture_cycles, serial_load=True, check_crc=True, run_capture=True))
    status, hw_crc, rle_cnt = C.decode_exec(ser.read(7))

    records: List[runner.RleRecord] = []
    offset = 0
    while offset < rle_cnt:
        chunk = min(page_records, rle_cnt - offset)
        ser.write(C.encode_read_trace(offset, chunk))
        pkt = ser.read(4 + 5 * chunk + 1)
        page = C.decode_read_trace(pkt)
        if len(page) != chunk:
            raise RuntimeError(f"READ_TRACE page at {offset} returned {len(page)}/{chunk} records")
        records.extend(page)
        offset += chunk

    return runner.ExecResult(
        program_name=hex_path.name,
        word_count=len(words),
        expected_crc=exp_crc,
        staged_crc=exp_crc,
        hw_crc=hw_crc,
        status=status,
        rle_records=records,
        loaded_banks=(0,),
    )


def run_paged_on_serial_hardware(
    port: str,
    baud: int,
    hex_path: Path,
    capture_cycles: int,
    *,
    run_ui: int = 0x03,
    host_mask: int = 0xFF,
    page_records: int = 256,
    hold_reset_before: bool = False,
) -> runner.ExecResult:
    """Execute one program on hardware and read RLE records in `<= 256`-record pages.

    Paging `CMD_READ_TRACE` (`<= 1,285` bytes per request) prevents Linux `N_TTY`
    4,096-byte kernel RX buffer overflows when reading 2,048-record traces (10,245 B)
    at 1,000,000 baud over multi-hop `SshSerial` tunnels.
    """
    C = runner.HostBridgeCodec
    with runner.open_serial_port(port=port, baud=baud, timeout=5.0) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        ser.write(C.encode_ping())
        _, _, features = C.decode_ping(ser.read(8))
        if hold_reset_before:
            ser.write(C.encode_soft_reset(True))
            C.decode_soft_reset(ser.read(3))
        ser.write(C.encode_set_bench(0x00))
        C.decode_set_bench(ser.read(3))
        ser.write(C.encode_set_cfg(0x00, run_ui, host_mask))
        C.decode_set_cfg(ser.read(5))
        return _exec_one_paged_on_open_serial(ser, hex_path, capture_cycles, features=features, page_records=page_records)


def _write_family_trace_json(
    trace_dir: Path,
    family: str,
    spec: ProtocolSpec,
    hex_sha256: str,
    exec_res: runner.ExecResult,
) -> None:
    trace_dir.mkdir(parents=True, exist_ok=True)
    doc = {
        "schema": "icepi-zero-rle-trace/1",
        "family": family,
        "hex_path": spec.hex_rel,
        "hex_sha256": hex_sha256,
        "word_count": exec_res.word_count,
        "expected_crc": f"0x{exec_res.expected_crc:04x}",
        "hw_crc": f"0x{exec_res.hw_crc:04x}",
        "status": f"0x{exec_res.status:02x}",
        "capture_cycles": spec.capture_cycles,
        "rle": [[r.run_cycles, r.uio_oe, r.uio_out, r.uo_out] for r in exec_res.rle_records],
    }
    (trace_dir / f"{family}.json").write_text(json.dumps(doc, separators=(",", ":")) + "\n", encoding="utf-8")


def regrade_suite_traces(
    trace_dir: Path,
    families: Sequence[str],
    *,
    saleae_root: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Offline recount of saved hardware RLE traces (plus optional Saleae binary exports)."""
    results: List[Dict[str, Any]] = []
    for fam in families:
        spec = SPEC_BY_FAMILY[fam]
        t0 = time.monotonic()
        doc = json.loads((trace_dir / f"{fam}.json").read_text(encoding="utf-8"))
        recs = [runner.RleRecord(int(a), int(b), int(c), int(d)) for a, b, c, d in doc["rle"]]
        exp_crc = int(doc["expected_crc"], 16)
        hw_crc = int(doc["hw_crc"], 16)
        status = int(doc["status"], 16)
        exec_res = runner.ExecResult(
            program_name=Path(doc["hex_path"]).name,
            word_count=int(doc["word_count"]),
            expected_crc=exp_crc,
            staged_crc=exp_crc,
            hw_crc=hw_crc,
            status=status,
            rle_records=recs,
            loaded_banks=(0,),
        )
        graded = grade_family_rle(fam, exec_res)
        if saleae_root is not None and (saleae_root / fam).is_dir() and spec.saleae_channels:
            graded["saleae"] = grade_saleae_export(fam, saleae_root / fam)
        graded["hex_path"] = doc["hex_path"]
        graded["hex_sha256"] = doc["hex_sha256"]
        graded["word_count"] = exec_res.word_count
        graded["pm_crc"] = f"0x{hw_crc:04x}"
        graded["elapsed_s"] = round(time.monotonic() - t0, 3)
        results.append(graded)
    return results


def run_suite_hardware(
    port: str,
    families: Sequence[str],
    *,
    baud: int = runner.DEFAULT_BAUD,
    saleae_root: Optional[Path] = None,
    save_traces: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Execute and grade all requested protocol families over USB-UART on a physical Icepi Zero."""
    C = runner.HostBridgeCodec
    results: List[Dict[str, Any]] = []
    with runner.open_serial_port(port=port, baud=baud, timeout=5.0) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        ser.write(C.encode_ping())
        _, _, features = C.decode_ping(ser.read(8))
        ser.write(C.encode_set_bench(0x00))
        C.decode_set_bench(ser.read(3))
        ser.write(C.encode_set_cfg(0x00, 0x03, 0xFF))
        C.decode_set_cfg(ser.read(5))

        for fam in families:
            spec = SPEC_BY_FAMILY[fam]
            hex_path = REPO_ROOT / spec.hex_rel
            hex_sha_full = hashlib.sha256(hex_path.read_bytes()).hexdigest()
            t0 = time.monotonic()
            exec_res = _exec_one_paged_on_open_serial(ser, hex_path, spec.capture_cycles, features=features)
            if save_traces is not None:
                _write_family_trace_json(save_traces, fam, spec, hex_sha_full, exec_res)
            graded = grade_family_rle(fam, exec_res)
            if saleae_root is not None and (saleae_root / fam).is_dir() and spec.saleae_channels:
                graded["saleae"] = grade_saleae_export(fam, saleae_root / fam)
            graded["hex_path"] = spec.hex_rel
            graded["hex_sha256"] = hex_sha_full[:16]
            graded["word_count"] = exec_res.word_count
            graded["pm_crc"] = f"0x{exec_res.hw_crc:04x}"
            graded["elapsed_s"] = round(time.monotonic() - t0, 3)
            results.append(graded)

        ser.write(C.encode_soft_reset(True))
        C.decode_soft_reset(ser.read(3))
    return results


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--sim", action="store_true", help="rehearse in 4-state Icarus Verilog over host_bridge UART")
    mode.add_argument("--port", metavar="SERIAL_PORT", help="run on physical Icepi Zero board over 1 Mbaud USB-UART")
    mode.add_argument("--regrade-traces", type=Path, metavar="DIR", help="recount offline from saved RLE trace JSON directory")
    ap.add_argument(
        "--families",
        default=",".join(SPEC_BY_FAMILY),
        help="comma-separated subset of protocol families (default: all 16)",
    )
    ap.add_argument("--baud", type=int, default=runner.DEFAULT_BAUD)
    ap.add_argument("--ssh-config", metavar="PATH", help="optional OpenSSH -F config file when using ssh:// ports")
    ap.add_argument(
        "--saleae-root",
        type=Path,
        help="optional directory containing per-family `<family>/digital_*.bin` Saleae exports to co-grade",
    )
    ap.add_argument(
        "--save-traces",
        type=Path,
        metavar="DIR",
        help="save raw hardware RLE trace JSON files (`<family>.json`) to DIR before grading",
    )
    ap.add_argument(
        "--sim-exact-uart",
        action="store_true",
        help="use 50 clks/bit (1,000,000 baud) instead of fast 6 clks/bit UART in --sim",
    )
    ap.add_argument("--out", type=Path, help="optional JSON output report path")
    args = ap.parse_args(argv)

    if args.ssh_config:
        import icepi_ssh  # noqa: E402

        icepi_ssh.SSH_OPTIONS = ["-F", args.ssh_config, *icepi_ssh.SSH_OPTIONS]

    families = [f.strip() for f in args.families.split(",") if f.strip()]
    unknown = [f for f in families if f not in SPEC_BY_FAMILY]
    if unknown:
        ap.error(f"unknown protocol family/families {unknown}; choices: {list(SPEC_BY_FAMILY)}")

    if args.sim:
        rows = run_suite_sim(families, exact_uart=args.sim_exact_uart)
        platform = "fpga_rtl_sim"
    elif args.regrade_traces is not None:
        rows = regrade_suite_traces(args.regrade_traces, families, saleae_root=args.saleae_root)
        platform = "fpga_trace_regrade"
    else:
        rows = run_suite_hardware(
            args.port,
            families,
            baud=args.baud,
            saleae_root=args.saleae_root,
            save_traces=args.save_traces,
        )
        platform = "fpga"
    report = {
        "schema": "icepi-zero-16-protocol-suite/1",
        "platform": platform,
        "is_silicon": False,
        "clock_hz": 50_000_000,
        "families_tested": len(rows),
        "families_passed": sum(1 for r in rows if r.get("pass")),
        "saleae_wired_uo_families": [
            s.family for s in PROTOCOL_SPECS if s.family in families and s.saleae_channels
        ],
        "results": rows,
    }
    for r in rows:
        tag = "PASS" if r.get("pass") else "FAIL"
        extra = f" ERROR={r['error']}" if not r.get("pass") and "error" in r else ""
        print(
            f"[{tag}] {r['family']:11s} words={r['word_count']:3d} crc={r['pm_crc']} "
            f"rle={r['rle_records']:4d} ({r['elapsed_s']:.2f}s){extra}"
        )
    print(
        f"Summary: {report['families_passed']}/{report['families_tested']} protocol families PASSED "
        f"(platform={report['platform']}, is_silicon=False)"
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if report["families_passed"] == report["families_tested"] else 1


if __name__ == "__main__":
    sys.exit(main())
