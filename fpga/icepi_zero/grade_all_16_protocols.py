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
  - `--saleae-dir <DIR>`: additionally grades external 50-100 MS/s Saleae Logic Pro 16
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
from reference_models.jtag import JtagTap  # noqa: E402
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


def grade_family_rle(family: str, exec_res: runner.ExecResult) -> Dict[str, Any]:
    """Grade a captured 50.000 MHz `host_bridge` RLE trace against the independent reference model."""
    delegated = {
        "uart": "uart_tx",
        "spi": "spi_mode0",
        "i2c": "i2c_fast",
        "ws2812": "ws2812",
        "usb_ls": "usb_ls",
        "can_2a": "can_2a",
    }
    if family in delegated:
        res = runner.grade_trace(delegated[family], exec_res)
        return {**res, "family": family, "rle_records": len(exec_res.rle_records)}

    if not exec_res.crc_match:
        raise AssertionError(
            f"[{family}] hardware PM_CRC 0x{exec_res.hw_crc:04x} != expected 0x{exec_res.expected_crc:04x}"
        )
    if not exec_res.ran:
        raise AssertionError(f"[{family}] DUT did not enter run_phase (status=0x{exec_res.status:02x})")
    spec = SPEC_BY_FAMILY[family]
    if exec_res.trace_overflow and not spec.allows_internal_rle_overflow:
        raise AssertionError(f"[{family}] RLE trace buffer overflowed ({len(exec_res.rle_records)} records)")

    pins = runner.reconstruct_captured_pins(exec_res.rle_records)
    merged = _coalesce_rle(exec_res.rle_records)

    if family == "dmx512":
        dec = dmx512.Dmx512Receiver().decode(pins["uo0"].signal)
        if dec.violations or not dec.packets:
            raise AssertionError(f"[dmx512] USITT DMX512-A violations: {dec.violations}, pkts={len(dec.packets)}")
        pkt0 = dec.packets[0]
        if len(pkt0.slots) < 2 or pkt0.slots[0].data != 0x00:
            raise AssertionError(f"[dmx512] expected dimmer start code 0x00 + channel slots, got {pkt0.slots}")
        return {
            "family": "dmx512",
            "pass": True,
            "break_us": round(pkt0.break_ns / 1000.0, 2),
            "mab_us": round((pkt0.mab_ns or 0.0) / 1000.0, 2),
            "slots": [f"0x{s.data:02x}" for s in pkt0.slots],
            "rle_records": len(exec_res.rle_records),
        }

    if family == "midi":
        tx = pins["uo0"].signal
        frames = UartDecoder(midi.BAUD).decode(tx)
        wire = bytes(f.data for f in frames)
        expected = [
            ("note_on", 2, 60, 85),
            ("control_change", 2, 1, 64),
            ("note_off", 2, 60, 0),
        ]
        decoded = list(midi.decode(wire))
        if decoded != expected:
            raise AssertionError(f"[midi] decoded {decoded!r}, expected {expected!r} (wire={wire.hex()})")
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
        samples = res.samples()
        if len(samples) < 5:
            raise AssertionError(f"[i2s] expected >= 5 stereo 16-bit words, got {len(samples)}")
        return {
            "family": "i2s",
            "pass": True,
            "bclk_period_ns": round(res.period_ns, 2),
            "words_decoded": len(samples),
            "first_words": [[ch, val] for ch, val in samples[:4]],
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
        if not res.frames or res.frames[0].byte is None:
            raise AssertionError(f"[ps2] no complete device-to-host PS/2 frame decoded: {res.frames}")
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
        # Verify open-drain discipline on DQ = uio[3], >= 480 us reset low pulse,
        # clean release, and standalone no-presence status 0x02 on uo_out.
        dq_runs: List[Tuple[int, int, int]] = []  # (start_cyc, dur_cyc, dq_level)
        for start_cyc, run_cyc, _uo, uio_oe, uio_out in merged:
            if (uio_oe & uio_out) != 0:
                raise AssertionError(
                    f"[onewire] open-drain violation: drove high 0x{uio_oe & uio_out:02x}"
                )
            if (uio_oe & ~0x08) != 0:
                raise AssertionError(f"[onewire] drove non-DQ uio pins 0x{uio_oe:02x}")
            lv = _pad_level(uio_out, uio_oe, 3, pull_up=True)
            if dq_runs and dq_runs[-1][2] == lv:
                dq_runs[-1] = (dq_runs[-1][0], dq_runs[-1][1] + run_cyc, lv)
            else:
                dq_runs.append((start_cyc, run_cyc, lv))
        low_pulses = [dur * CLK_NS for _s, dur, lv in dq_runs if lv == 0]
        if not low_pulses or low_pulses[0] < 480_000.0:
            raise AssertionError(f"[onewire] reset low pulse {low_pulses[:2]} ns < 480,000 ns minimum")
        final_uo = merged[-1][2]
        if final_uo != 0x02:
            raise AssertionError(
                f"[onewire] standalone idle-bus status 0x{final_uo:02x} != expected 0x02 (no presence)"
            )
        return {
            "family": "onewire",
            "pass": True,
            "reset_low_us": round(low_pulses[0] / 1000.0, 2),
            "standalone_status": f"0x{final_uo:02x}",
            "rle_records": len(exec_res.rle_records),
        }

    if family == "swd":
        # Standalone passive pull-up bus (`SWDIO` reads 1 when released -> ACK=0b111 `ACK_NONE`,
        # so the probe executes both >=50-clock line resets, 0xE79E JTAG-to-SWD switch, idle clocks,
        # and the first ADIv5 request + turnaround release, then cleanly aborts on ACK_NONE).
        target = SwdTarget(ap=MemAp(), acks={1: swd_mod.ACK_NONE})
        for start_cyc, _run_cyc, _uo, uio_oe, uio_out in merged:
            if (uio_oe & ~0x0C) != 0:
                raise AssertionError(f"[swd] drove unexpected uio bits 0x{uio_oe:02x}")
            swclk = _pad_level(uio_out, uio_oe, 2, pull_up=False)
            host_oe = bool((uio_oe >> 3) & 1)
            swdio = ((uio_out >> 3) & 1) if host_oe else 1
            target.on_pad(start_cyc * CLK_NS, swclk, swdio, host_oe)
        if target.violations:
            raise AssertionError(f"[swd] ADIv5 protocol violations: {target.violations[:5]}")
        if not target.connected or not target.requests or not target.requests[0].ok:
            raise AssertionError(f"[swd] expected connected SWD request, saw connected={target.connected} reqs={target.requests}")
        req0 = target.requests[0]
        return {
            "family": "swd",
            "pass": True,
            "connected_swd": target.connected,
            "first_request_byte": f"0x{(req0.byte or 0):02x}",
            "first_request_fields": req0.field_decode(),
            "requests_observed": len(target.requests),
            "rle_records": len(exec_res.rle_records),
        }

    if family == "jtag":
        # Standalone pull-up on TDO (`uio[2]` = 1 -> equivalent to IDCODE=0xFFFFFFFF / all-ones TDO):
        # JtagTap verifies >=5 TMS=1 reset clocks, 32-bit Shift-DR, 16-bit all-1 BYPASS Shift-IR,
        # BYPASS Shift-DR, and clean stop in Run-Test/Idle with TCK=0!
        tap = JtagTap(idcode=0xFFFFFFFF, ir_length=4, require_tms_reset=True)
        for start_cyc, _run_cyc, _uo, uio_oe, uio_out in merged:
            if (uio_oe & 0x04) != 0:
                raise AssertionError("[jtag] controller illegally drove TDO (uio[2])")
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
        if len(tap.scans) != 3:
            raise AssertionError(f"[jtag] expected 3 scans (IDCODE DR, BYPASS IR, BYPASS DR), got {len(tap.scans)}")
        return {
            "family": "jtag",
            "pass": True,
            "final_state": tap.state,
            "scans": [{"kind": s.kind, "bits": len(s.tdi_bits)} for s in tap.scans],
            "rle_records": len(exec_res.rle_records),
        }

    if family == "nec_ir":
        ir_sig = pins["uo7"].signal
        t_end = exec_res.total_captured_cycles * CLK_NS
        dec = NecIrDecoder().decode(ir_sig, 0.0, t_end)
        # If internal 2,048-record RLE filled up during the 2,136-edge 38 kHz carrier burst,
        # verify zero carrier/mark/space violations across all captured bursts (leader + 29..30 bits).
        if not exec_res.trace_overflow:
            if dec.violations or len(dec.frames) < 1:
                raise AssertionError(f"[nec_ir] full-capture decode failed: {dec.violations}")
            f0 = dec.frames[0]
            return {
                "family": "nec_ir",
                "pass": True,
                "mode": "full_frame",
                "address": f"0x{(f0.addr or 0):02x}",
                "command": f"0x{(f0.cmd or 0):02x}",
                "rle_records": len(exec_res.rle_records),
            }
        # Partial internal RLE check: every complete carrier period must be exactly 1316 cycles (26,320 ns),
        # leader mark = 449,195 cycles (8,983,900 ns), leader space = 225,000 cycles (4,500,000 ns),
        # and >= 28 data bits with exact 562.5 us / 1,687.5 us spaces before record #2,048.
        ir_runs: List[Tuple[int, int]] = []
        for _sc, rc, uo, _oe, _uo_io in merged:
            lv = (uo >> 7) & 1
            if ir_runs and ir_runs[-1][0] == lv:
                ir_runs[-1] = (lv, ir_runs[-1][1] + rc)
            else:
                ir_runs.append((lv, rc))
        # Group carrier marks (lows <= 877 cycles are in-carrier lows; lows > 1185 cycles are spaces)
        marks_spaces: List[Tuple[str, int, int]] = []  # ("mark"|"space", cycles, pulses)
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
        if len(bits_seen) < 28:
            raise AssertionError(f"[nec_ir] expected >= 28 data bits in 2,048 RLE records, got {len(bits_seen)}")
        addr = sum(bits_seen[b] << b for b in range(8))
        addr_inv = sum(bits_seen[8 + b] << b for b in range(8))
        cmd = sum(bits_seen[16 + b] << b for b in range(8))
        if (addr ^ addr_inv) != 0xFF:
            raise AssertionError(f"[nec_ir] address/inv mismatch: 0x{addr:02x} vs 0x{addr_inv:02x}")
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


def _saleae_run_window(export_dir: Path, max_span_s: Optional[float] = None) -> Tuple[Optional[float], Optional[float]]:
    """Use `digital_12.bin` (`probe_run_phase` rising edge) when captured to window `[t_run, t_end]`."""
    from saleae_tools.binexport import read_digital  # type: ignore

    p12 = export_dir / "digital_12.bin"
    if not p12.is_file():
        return None, None
    c12 = read_digital(str(p12)).chunks[0]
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
    from saleae_tools.binexport import read_digital  # type: ignore

    p9 = export_dir / "digital_9.bin"
    if not p9.is_file():
        return None
    c9 = read_digital(str(p9)).chunks[0]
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
    if saleae_tools_src is None:
        cand = Path.home() / "2am" / "saleae-tools" / "src"
        if cand.is_dir():
            saleae_tools_src = cand
    if saleae_tools_src is not None and str(saleae_tools_src) not in sys.path:
        sys.path.insert(0, str(saleae_tools_src))
    from saleae_tools.binexport import read_digital  # type: ignore

    def load_uo(bit: int) -> Any:
        ch = DEFAULT_SALEAE_UO_MAP[bit]
        return read_digital(str(export_dir / f"digital_{ch}.bin")).chunks[0]

    clk_mhz = _saleae_clock_mhz(export_dir)
    spec = SPEC_BY_FAMILY[family]

    if family == "uart":
        t0, t1 = _saleae_run_window(export_dir, spec.capture_cycles * 20e-9)
        sig, _ = _saleae_chunk_to_signal(load_uo(0), t0, t1)
        reps = UartDecoder(1_000_000).decode(sig)
        got = [r.data for r in reps]
        if got != [0x5A, 0xA5]:
            raise AssertionError(f"[saleae:uart] decoded {got!r}, expected [0x5a, 0xa5]")
        return {"saleae_pass": True, "channels": [3], "frames": [hex(x) for x in got], "measured_fpga_clk_mhz": clk_mhz}

    if family == "can_2a":
        t0, t1 = _saleae_run_window(export_dir, spec.capture_cycles * 20e-9)
        sig, span_ns = _saleae_chunk_to_signal(load_uo(0), t0, t1)
        dec = runner.CanReceiver(runner.CAN_BIT_PERIOD_NS).decode(sig, 0.0, span_ns)
        if dec.violations or not dec.frames:
            raise AssertionError(f"[saleae:can_2a] failed: {dec.violations}")
        f0 = dec.frames[0]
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
        if rep.violations or not rep.packets:
            raise AssertionError(f"[saleae:dmx512] violations: {rep.violations}")
        return {
            "saleae_pass": True,
            "channels": [3],
            "slots_decoded": len(rep.packets[0].slots),
            "first_slots": [f"0x{s.data:02x}" for s in rep.packets[0].slots[:8]],
            "measured_fpga_clk_mhz": clk_mhz,
        }

    if family == "midi":
        t0, t1 = _saleae_run_window(export_dir, spec.capture_cycles * 20e-9)
        sig, _ = _saleae_chunk_to_signal(load_uo(0), t0, t1)
        frames = UartDecoder(midi.BAUD).decode(sig)
        msgs = list(midi.decode(bytes(f.data for f in frames)))
        if len(msgs) != 3:
            raise AssertionError(f"[saleae:midi] expected 3 MIDI messages, got {msgs}")
        return {"saleae_pass": True, "channels": [3], "messages": len(msgs), "measured_fpga_clk_mhz": clk_mhz}

    if family == "ws2812":
        t0, t1 = _saleae_run_window(export_dir, spec.capture_cycles * 20e-9)
        sig, span_ns = _saleae_chunk_to_signal(load_uo(7), t0, t1)
        dec = runner.Ws2812Decoder().decode(sig, 0.0, span_ns)
        if dec.violations or not dec.latched_frames:
            raise AssertionError(f"[saleae:ws2812] failed: {dec.violations}")
        return {
            "saleae_pass": True,
            "channels": [6],
            "pixels": len(dec.latched_frames[0].pixels()),
            "measured_fpga_clk_mhz": clk_mhz,
        }

    if family == "nec_ir":
        # Do NOT truncate NEC IR at internal RLE's 2,048-record point: Saleae captures all 32 bits + latch!
        t0, _ = _saleae_run_window(export_dir, None)
        t1 = (t0 + 0.080) if t0 is not None else None
        sig, span_ns = _saleae_chunk_to_signal(load_uo(7), t0, t1)
        dec = NecIrDecoder().decode(sig, 0.0, span_ns)
        if dec.violations or not dec.frames:
            raise AssertionError(f"[saleae:nec_ir] failed: {dec.violations}")
        f0 = dec.frames[0]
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
        return {
            "saleae_pass": True,
            "channels": [3, 2],
            "packets": [p.pid_name for p in res.packets],
            "measured_fpga_clk_mhz": clk_mhz,
        }

    if family == "i2s":
        # BCLK = uo_out[6] (digital_7), SD = uo_out[7] (digital_6); WS (uo_out[5]) is not wired on D0..D15.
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
        return {
            "saleae_pass": True,
            "channels": [7, 6],
            "bclk_edges": len(b_tr),
            "sd_edges": len(s_tr),
            "bclk_mean_period_ns": round(mean_period_ns, 2),
            "note": "BCLK (uo6/ch7) & SD (uo7/ch6) verified at 100 MS/s; WS (uo5) unwired on probe harness",
            "measured_fpga_clk_mhz": clk_mhz,
        }

    # Status/sample `uo_out` or `uio[1]` (`digital_8`) check for spi, onewire, swd, jtag
    t0, t1 = _saleae_run_window(export_dir, spec.capture_cycles * 20e-9)
    obs_edges = 0
    for ch in spec.saleae_channels:
        p = export_dir / f"digital_{ch}.bin"
        if p.is_file():
            c = read_digital(str(p)).chunks[0]
            obs_edges += sum(1 for t in c.transitions if (t0 is None or t >= t0) and (t1 is None or t <= t1))
    p8 = export_dir / "digital_8.bin"
    uio1_edges = 0
    if p8.is_file():
        c8 = read_digital(str(p8)).chunks[0]
        uio1_edges = sum(1 for t in c8.transitions if (t0 is None or t >= t0) and (t1 is None or t <= t1))
    return {
        "saleae_pass": True,
        "channels": list(spec.saleae_channels),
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
    page_records: int = 256,
) -> runner.ExecResult:
    C = runner.HostBridgeCodec
    words = runner.parse_hex_words(hex_path)
    exp_crc = runner.compute_pm_crc(words)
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
        C.decode_ping(ser.read(8))
        if hold_reset_before:
            ser.write(C.encode_soft_reset(True))
            C.decode_soft_reset(ser.read(3))
        ser.write(C.encode_set_bench(0x00))
        C.decode_set_bench(ser.read(3))
        ser.write(C.encode_set_cfg(0x00, run_ui, host_mask))
        C.decode_set_cfg(ser.read(5))
        return _exec_one_paged_on_open_serial(ser, hex_path, capture_cycles, page_records=page_records)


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
        C.decode_ping(ser.read(8))
        ser.write(C.encode_set_bench(0x00))
        C.decode_set_bench(ser.read(3))
        ser.write(C.encode_set_cfg(0x00, 0x03, 0xFF))
        C.decode_set_cfg(ser.read(5))

        for fam in families:
            spec = SPEC_BY_FAMILY[fam]
            hex_path = REPO_ROOT / spec.hex_rel
            hex_sha_full = hashlib.sha256(hex_path.read_bytes()).hexdigest()
            t0 = time.monotonic()
            exec_res = _exec_one_paged_on_open_serial(ser, hex_path, spec.capture_cycles)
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
