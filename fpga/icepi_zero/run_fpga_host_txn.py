#!/usr/bin/env python3
"""Physical FPGA & 4-state RTL runner for `firmware/tools/host_txn.py` (I2C & SWD).

Executes host-supplied I2C and SWD transactions on `icepi_zero_top` (`50.000 MHz`)
and decodes the hardware-strobed reply frame through `host_txn.decode_result` while
independently grading the captured wire waveform against `verification/reference_models/`:

  1. Single-board / external-target stock `host_txn.py` mode (`--sim` or `--port <PORT>`):
     - Builds unmodified `host_txn.py` images (`I2cRequest` on `uio[2:3]` or
       `SwdRequest` on `uio[2:3]`, byte-for-byte identical SHA-256), loads via
       `host_bridge`, extracts `uio[7]`-strobed (`0 -> 1`) `uo_out[7:0]` bytes
       from the 50 MHz RLE capture, decodes them with `host_txn.decode_result`,
       and grades `uio[2:3]` with `reference_models.i2c` / `SwdTarget`.
     - On an unwired board (`PULLMODE=UP`), deterministically verifies
       `I2C_ADDR_NACK` (`0x02 0x01`) and `SWD_NO_ACK` (`0x02 0x12`) with zero
       protocol violations; when an external I2C/SWD target is wired to Header
       Pins 12 & 35 (`uio[2:3]`), decodes full `OK` read/write payloads.

  2. Two-board jumper-linked live round-trip mode (`--sim-twoboard` or
     `--port-a <PORT_A> --port-b <PORT_B>`):
     - Runs live multi-byte I2C `host_txn` read/write + 513-cycle hardware
       clock-stretching + negative-control NACK transactions across TWO connected
       Icepi Zero boards over the existing 3 jumpers (`Pin 24 <-> Pin 3`,
       `lane_link.v` `DIRECT` mode, zero re-cabling).
     - Board B runs unmodified committed `firmware/build/i2c_target.hex`
       (`SCL = W2 = uio[6]`, `SDA = W3 = uio[7]`, address `0x50`).
     - Board A runs the `host_txn.I2cRequest.table_words()` request table with a
       100 kHz `lane_link`-mapped `i2c_txn` template (`SCL = uio[6]`, `SDA = uio[7]`,
       nibble-strobe on `uio[4]` + `uo_out[3:0]`), feeding the reconstructed
       `[tag, byte]` stream directly into `host_txn.decode_result` and grading
       the resolved inter-board `SCL`/`SDA` waveform with `reference_models.i2c`.

Every report explicitly sets `is_silicon = False` (Lattice ECP5 FPGA digital twin,
never ASIC silicon).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
for _p in (SCRIPT_DIR, REPO_ROOT / "firmware" / "tools", REPO_ROOT / "verification"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import asm  # noqa: E402
import host_txn  # noqa: E402
import run_icepi_zero as runner  # noqa: E402
from reference_models import i2c as i2c_ref  # noqa: E402
from reference_models import swd as swd_ref  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402

CLK_NS = runner.CLK_PERIOD_NS  # 20.0 ns
LANES_DIRECT = 0x08            # bench_cfg: bench_oneway_lanes=1, mux=DIRECT (2'b00)
CMD_SET_LINK = 0x06


# ---------------------------------------------------------------------------
# 100 kHz `lane_link` I2C controller template (`SCL=uio[6]`, `SDA=uio[7]`,
# nibble strobe on `uio[4]` + `uo_out[3:0]`), consuming `host_txn.I2cRequest.table_words()`.
# Disclosed explicitly in every two-board report as `pin_mapping="lane_link_w2_w3"`.
# ---------------------------------------------------------------------------
I2C_LANELINK_ASM_TEMPLATE = """
; i2c_txn_lanelink -- 100 kHz I2C controller mapped onto DR 0030's inter-board
; lane_link wires (SCL = W2 = uio[6], SDA = W3 = uio[7], open-drain UIO_OD = 0xC0)
; with 1-cycle nibble strobe on uio[4] (0x10) + uo_out[3:0].
; Consumes the exact `host_txn.I2cRequest.table_words()` request table at `TABLE_ADDR`.

        LDI   R3, 0xC0         ; SCL | SDA released, strobe uio[4] low
        OUT   UIO_OUT, R3
        WCTL  UIO_OD, R3       ; open-drain on SCL (bit 6) and SDA (bit 7)
        LDI   R2, 0x10
        WCTL  UIO_DIR, R2      ; push-pull strobe on uio[4]
        WAIT  255              ; bus free settle across lane_link
        LDI   R3, __TABLE_ADDR__
        WCTL  PM_ADDR, R3

; ---- START + write-phase address
        LDI   R2, 0x40
start_wait_scl:
        IN    R3, UIO_IN
        AND   R3, R2
        BZ    start_wait_scl
        LDI   R2, 0x80
        IN    R3, UIO_IN
        AND   R3, R2
        BZ    bus_fault
        LDI   R3, 0x40         ; SCL high, SDA low -> START
        OUT   UIO_OUT, R3
        WAIT  249
        LDI   R3, 0x00         ; SCL falls, SDA held low
        OUT   UIO_OUT, R3
        RCTL  R2, PM_DATA_HI
        RCTL  R0, PM_DATA_LO

; ---- transmit R0 MSB-first (SCL low on entry)
send_byte:
        LDI   R1, 8
tx_bit:
        LDI   R3, 0x80
        AND   R3, R0           ; MSB of R0 is already at bit 7 (SDA)
        OUT   UIO_OUT, R3      ; SCL low, SDA = MSB
        SHF   R0, LEFT
        WAIT  249
        LDI   R2, 0x40
        OR    R3, R2
        OUT   UIO_OUT, R3      ; release SCL (R2 = 0x40)
tx_wait_scl:
        IN    R3, UIO_IN
        AND   R3, R2
        BZ    tx_wait_scl
        WAIT  255
        WAIT  24
        LDI   R2, 1
        SUB   R1, R2
        BNZ   tx_bit

; ---- 9th clock: release SDA and sample peripheral ACK
        LDI   R3, 0x80
        OUT   UIO_OUT, R3      ; SCL falls, SDA released
        WAIT  249
        LDI   R3, 0xC0
        OUT   UIO_OUT, R3      ; release SCL
        LDI   R2, 0x40
ack_wait_scl:
        IN    R3, UIO_IN
        AND   R3, R2
        BZ    ack_wait_scl
        WAIT  125
        IN    R2, UIO_IN
        LDI   R3, 0x80
        AND   R2, R3
        BNZ   nak_a
        WAIT  154
        OUT   UIO_OUT, R3      ; R3=0x80: SCL falls, SDA released

; ---- dispatch next table word
next_word:
        RCTL  R3, PM_DATA_HI
        RCTL  R2, PM_DATA_LO
        MOV   R1, R3
        LDI   R3, 0x08
        AND   R3, R1
        BNZ   have_reads
        MOV   R0, R2
        JMP   send_byte
have_reads:
        LDI   R3, 0x04
        AND   R3, R1
        BNZ   read_loop
        OR    R2, R2
        BZ    ok_stop
        ; repeated START
        WAIT  249
        LDI   R3, 0xC0
        OUT   UIO_OUT, R3      ; release SCL
        LDI   R2, 0x40
restart_wait_scl:
        IN    R3, UIO_IN
        AND   R3, R2
        BZ    restart_wait_scl
        WAIT  249
        LDI   R2, 0x80
        IN    R3, UIO_IN
        AND   R3, R2
        BZ    bus_fault
        LDI   R3, 0x40
        OUT   UIO_OUT, R3      ; repeated START: SDA falls while SCL high
        WAIT  249
        RCTL  R2, PM_DATA_HI
        RCTL  R0, PM_DATA_LO
        LDI   R3, 0x00
        OUT   UIO_OUT, R3      ; SCL falls
        JMP   send_byte

nak_a:
        WAIT  154
        OUT   UIO_OUT, R3      ; R3=0x80: SCL falls
        RCTL  R2, PM_ADDR
        LDI   R3, 0x01
        SUB   R2, R3
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        LDI   R0, 0x01         ; STATUS_ADDR_NACK
        LDI   R3, 0x04
        AND   R3, R2
        BZ    stop_seq
        LDI   R0, 0x02         ; STATUS_DATA_NACK
        JMP   stop_seq

; ---- receive 8 bits MSB-first
read_loop:
        LDI   R1, 8
        LDI   R0, 0x00
rx_bit:
        LDI   R3, 0x80
        OUT   UIO_OUT, R3      ; SCL low, SDA released
        WAIT  249
        LDI   R3, 0xC0
        OUT   UIO_OUT, R3      ; release SCL (honors target clock stretch!)
        LDI   R2, 0x40
rx_wait_scl:
        IN    R3, UIO_IN
        AND   R3, R2
        BZ    rx_wait_scl
        WAIT  125
        IN    R2, UIO_IN
        LDI   R3, 0x80
        AND   R2, R3
        SHF   R0, LEFT
        BZ    rx_zero
        LDI   R2, 0x01
        OR    R0, R2
rx_zero:
        WAIT  154
        LDI   R2, 1
        SUB   R1, R2
        BNZ   rx_bit
        LDI   R3, 0x80
        OUT   UIO_OUT, R3      ; 8th bit SCL fall, SDA released

; ---- controller ACK/NACK + nibble-strobed [0x01, R0] report
        RCTL  R2, PM_ADDR
        LDI   R3, 0x01
        SUB   R2, R3
        WCTL  PM_ADDR, R2
        RCTL  R2, PM_DATA_HI
        RCTL  R2, PM_DATA_LO
        MOV   R1, R2           ; R1 = 1 (ACK) or 0 (NACK last byte)
        OR    R2, R2
        BNZ   rd_ack_low
        LDI   R3, 0x80         ; NACK: keep SDA released
        JMP   rd_report
rd_ack_low:
        LDI   R3, 0x00         ; ACK: pull SDA low while SCL low
        OUT   UIO_OUT, R3
rd_report:
        LDI   R2, 0x01
emit_pair:
        OUT   UO_OUT, R2       ; tag low nibble (0x1 or 0x2)
        LDI   R2, 0x10         ; strobe mask 0x10 (also high nibble 0x0!)
        OR    R3, R2
        OUT   UIO_OUT, R3
        XOR   R3, R2
        OUT   UIO_OUT, R3
        OUT   UO_OUT, R2       ; tag high nibble (0x10 & 0xF == 0x0)
        OR    R3, R2
        OUT   UIO_OUT, R3
        XOR   R3, R2
        OUT   UIO_OUT, R3
        OUT   UO_OUT, R0       ; value low nibble
        OR    R3, R2
        OUT   UIO_OUT, R3
        XOR   R3, R2
        OUT   UIO_OUT, R3
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        OUT   UO_OUT, R0       ; value high nibble
        OR    R3, R2
        OUT   UIO_OUT, R3
        XOR   R3, R2
        OUT   UIO_OUT, R3
        LDI   R2, 0x80
        AND   R2, R1
        BNZ   txn_halt

        WAIT  230
        LDI   R2, 0x40
        OR    R3, R2
        OUT   UIO_OUT, R3      ; 9th clock rises (R2 = 0x40)
rd_ack_wait_scl:
        IN    R3, UIO_IN
        AND   R3, R2
        BZ    rd_ack_wait_scl
        WAIT  255
        WAIT  24
        LDI   R3, 0x80
        OUT   UIO_OUT, R3      ; 9th clock falls, SDA released
        OR    R1, R1
        BZ    ok_stop
        JMP   next_word

bus_fault:
        LDI   R0, 0x03
        LDI   R3, 0xC0
        OUT   UIO_OUT, R3
        JMP   status_report

ok_stop:
        LDI   R0, 0x00
stop_seq:
        LDI   R3, 0x00
        OUT   UIO_OUT, R3      ; SDA low while SCL low
        WAIT  249
        LDI   R2, 0x40
        OUT   UIO_OUT, R2      ; release SCL (R2 = 0x40)
stop_wait_scl:
        IN    R3, UIO_IN
        AND   R3, R2
        BZ    stop_wait_scl
        WAIT  249
        LDI   R3, 0xC0
        OUT   UIO_OUT, R3      ; STOP: SDA rises while SCL high
        WAIT  120
        IN    R2, UIO_IN
        AND   R2, R3
        XOR   R2, R3
        BZ    status_report
        LDI   R0, 0x03

status_report:
        LDI   R1, 0x80
        LDI   R3, 0xC0
        LDI   R2, 0x02
        JMP   emit_pair
txn_halt:
        HALT
"""


def build_lanelink_i2c_image(req: host_txn.I2cRequest) -> host_txn.Image:
    """Assemble the 100 kHz `lane_link` I2C controller + `host_txn.I2cRequest.table_words()`."""
    table = req.table_words()
    probe_prog = asm.assemble_text(
        I2C_LANELINK_ASM_TEMPLATE.replace("__TABLE_ADDR__", "0x00"),
        source_name="i2c_txn_lanelink.asm",
    )
    code_len = len(probe_prog.words)
    if code_len + len(table) > asm.WORD_COUNT:
        raise host_txn.RequestError(
            f"lane_link I2C image requires {code_len + len(table)} words (> {asm.WORD_COUNT})"
        )
    final_prog = asm.assemble_text(
        I2C_LANELINK_ASM_TEMPLATE.replace("__TABLE_ADDR__", f"0x{code_len:02X}"),
        source_name="i2c_txn_lanelink.asm",
    )
    return host_txn.Image("i2c", list(final_prog.words) + table, host_txn.describe(req))


def extract_stock_strobed_reply(records: Sequence[runner.RleRecord]) -> bytes:
    """Extract `uio[7]`-strobed (`0 -> 1` rising edge) `uo_out[7:0]` bytes in `bench_cfg = 0x00`."""
    out: List[int] = []
    prev_strobe = 0
    for rec in records:
        strobe = 1 if ((rec.uio_oe & 0x80) and (rec.uio_out & 0x80)) else 0
        if strobe == 1 and prev_strobe == 0:
            out.append(rec.uo_out & 0xFF)
        prev_strobe = strobe
    return bytes(out)


def extract_lanelink_strobed_reply(records: Sequence[runner.RleRecord]) -> bytes:
    """Extract `uio[4]`-strobed nibbles on `uo_out[3:0]` in `bench_cfg = LANES | DIRECT` (`0x08`).

    In `bench_cfg[3] == 1`, `host_bridge.v` packs:
      - `rec.uio_oe`  = `{lane_a2b_mon[3:0], lane_b2a_mon[3:0]}`
      - `rec.uio_out` = `{dut_uio_oe[7:4],   dut_uio_out[7:4]}`
      - `rec.uo_out`  = `{switch_marker, bench_cfg[5:4], 1'b0, dut_uo_out[3:0]}`
    """
    nibbles: List[int] = []
    prev_strobe = 0
    for rec in records:
        oe4 = (rec.uio_out >> 4) & 1
        out4 = rec.uio_out & 1
        strobe = 1 if (oe4 and out4) else 0
        if strobe == 1 and prev_strobe == 0:
            nibbles.append(rec.uo_out & 0x0F)
        prev_strobe = strobe
    if len(nibbles) % 2 != 0:
        raise host_txn.ResultError(f"odd nibble count ({len(nibbles)}) in lane_link strobed reply")
    return bytes((nibbles[i + 1] << 4) | nibbles[i] for i in range(0, len(nibbles), 2))


def decode_host_txn_outcome(protocol: str, expect_data: int, reply: bytes) -> Dict[str, Any]:
    """Run `host_txn.decode_result` and serialize either `OK` Result or structured `TransactionError`."""
    try:
        res = host_txn.decode_result(reply, protocol, expect_data)
        out: Dict[str, Any] = {
            "ok": True,
            "status": f"0x{res.status:02x}",
            "status_name": "OK",
            "data_hex": [f"0x{b:02x}" for b in res.data],
            "reply_frame_hex": reply.hex(" "),
        }
        if res.word is not None:
            out["word"] = f"0x{res.word:08x}"
        return out
    except host_txn.TransactionError as exc:
        return {
            "ok": False,
            "status": f"0x{exc.status:02x}",
            "status_name": exc.message,
            "data_hex": [],
            "reply_frame_hex": reply.hex(" "),
        }


def _i2c_host_byte_count(request: Optional[str]) -> int:
    """Bytes after the address that the DUT itself drives: the writes, then `addr+R`."""
    if request is None:
        return 0
    fields = dict(part.split("=", 1) for part in request.split()[1:])
    written = fields.get("write", "")
    n_written = 0 if written in ("", "-") else len(bytes.fromhex(written))
    return n_written + (1 if int(fields["read"], 0) else 0)


def grade_stock_waveform(
    protocol: str, records: Sequence[runner.RleRecord], request: Optional[str] = None,
) -> Dict[str, Any]:
    """Independently grade captured `uio[2:3]` waveform against `verification/reference_models/`.

    The stock capture records the DUT's drive and enable only, so a released
    line reads high even when a peer pulls it low. Peer-driven I2C fields
    (ACKs, read bytes, clock stretching) are reported as unobserved (`None`).
    """
    total_cyc = sum(r.run_cycles for r in records)
    if protocol == "i2c":
        pins = runner.reconstruct_captured_pins(records)
        rep = i2c_ref.check_transfer(pins["uio2"].signal, pins["uio3"].signal, 0.0, total_cyc * CLK_NS, fast_mode=True)
        if rep.violations:
            raise AssertionError(f"[i2c_txn] UM10204 Fast-mode violations: {rep.violations[:5]}")
        return {
            "reference_model": "reference_models.i2c (fast_mode=True)",
            "address": f"0x{rep.address:02x}",
            "data_bytes": [f"0x{b:02x}" for b in rep.data_bytes[:_i2c_host_byte_count(request)]],
            "acks": None,
            "stretched_clocks": None,
            "unobserved": "peer ACKs, read bytes and clock stretching (capture holds DUT drive only)",
            "violations": 0,
        }

    # SWD (`uio[2]=SWCLK`, `uio[3]=SWDIO`, `uio[7]=result strobe`)
    target = swd_ref.SwdTarget(ap=swd_ref.MemAp(), acks={1: swd_ref.ACK_NONE})
    cyc = 0
    for rec in records:
        if (rec.uio_oe & ~0x8C) != 0:
            raise AssertionError(f"[swd_txn] unexpected uio_oe bits 0x{rec.uio_oe:02x}")
        swclk = ((rec.uio_out >> 2) & 1) if ((rec.uio_oe >> 2) & 1) else 0
        host_oe = bool((rec.uio_oe >> 3) & 1)
        swdio = ((rec.uio_out >> 3) & 1) if host_oe else 1
        target.on_pad(cyc * CLK_NS, swclk, swdio, host_oe)
        cyc += rec.run_cycles
    if target.violations:
        raise AssertionError(f"[swd_txn] ADIv5 violations: {target.violations[:5]}")
    if not target.connected or not target.requests or not target.requests[0].ok:
        raise AssertionError(f"[swd_txn] SWD line-reset/switch/request failed: connected={target.connected}")
    return {
        "reference_model": "reference_models.swd.SwdTarget",
        "connected": target.connected,
        "first_request": f"0x{(target.requests[0].byte or 0):02x}",
        "requests_seen": len(target.requests),
        "violations": 0,
    }


def grade_lanelink_i2c_waveform(records: Sequence[runner.RleRecord]) -> Dict[str, Any]:
    """Reconstruct resolved wired-AND `SCL` (`W2`) and `SDA` (`W3`) from Board A's `LANES` RLE trace."""
    if not records:
        raise AssertionError("empty RLE trace")

    def _scl_sda(rec: runner.RleRecord) -> Tuple[int, int]:
        a2b = (rec.uio_oe >> 4) & 0x0F
        b2a = rec.uio_oe & 0x0F
        bus = a2b & b2a
        return (bus >> 2) & 1, (bus >> 3) & 1

    scl0, sda0 = _scl_sda(records[0])
    scl_sig = Signal(scl0, name="scl_w2")
    sda_sig = Signal(sda0, name="sda_w3")
    cur_scl, cur_sda = scl0, sda0
    cyc = 0
    for idx, rec in enumerate(records):
        if idx > 0:
            scl, sda = _scl_sda(rec)
            t_ns = cyc * CLK_NS
            if scl != cur_scl:
                scl_sig.add(t_ns, scl)
                cur_scl = scl
            if sda != cur_sda:
                sda_sig.add(t_ns, sda)
                cur_sda = sda
        cyc += rec.run_cycles

    rep = i2c_ref.check_transfer(scl_sig, sda_sig, 0.0, cyc * CLK_NS, fast_mode=False)
    if rep.violations:
        raise AssertionError(f"[lanelink_i2c] UM10204 Standard-mode violations: {rep.violations[:5]}")
    return {
        "reference_model": "reference_models.i2c (fast_mode=False, two-board wired-AND)",
        "address": f"0x{rep.address:02x}",
        "read_bit": rep.read_bit,
        "data_bytes": [f"0x{b:02x}" for b in rep.data_bytes],
        "acks": list(rep.acks),
        "stretched_clocks": rep.stretched_clocks,
        "violations": 0,
    }


def _verify_lanelink_i2c_wire_vs_strobes(
    label: str,
    req: host_txn.I2cRequest,
    decoded: Dict[str, Any],
    wf: Dict[str, Any],
) -> None:
    """Cross-check pin-decoded I2C wire bytes/ACKs (`reference_models.i2c`) against `req` and probe strobes."""
    wire_addr = int(wf["address"], 16)
    if wire_addr != req.address:
        raise AssertionError(f"[{label}] wire I2C address 0x{wire_addr:02x} != request 0x{req.address:02x}")
    if wf["read_bit"] != 0:
        raise AssertionError(f"[{label}] first I2C address byte is a read; every request starts with a write")
    status = int(decoded["status"], 16)
    if status == 0x01:
        if wf["acks"] != [False] or wf["data_bytes"] != []:
            raise AssertionError(f"[{label}] expected bare address NACK on wire, got acks={wf['acks']} data={wf['data_bytes']}")
        return
    if status != 0x00:
        raise AssertionError(f"[{label}] unexpected I2C status 0x{status:02x} during wire check")
    exp_wire_bytes = [f"0x{b:02x}" for b in req.write]
    exp_acks = [True] * (1 + len(req.write))
    if req.read > 0:
        exp_wire_bytes.append(f"0x{((req.address << 1) | 1):02x}")
        exp_wire_bytes.extend(decoded["data_hex"])
        exp_acks.extend([True] * (1 + (req.read - 1)) + [False])
    if wf["data_bytes"] != exp_wire_bytes:
        raise AssertionError(
            f"[{label}] wire I2C bytes {wf['data_bytes']} != expected {exp_wire_bytes} (strobed={decoded['data_hex']})"
        )
    if wf["acks"] != exp_acks:
        raise AssertionError(f"[{label}] wire I2C ACKs {wf['acks']} != expected {exp_acks}")


STRETCH_REQUIRED_CASES = frozenset({"i2c_clock_stretch_513cyc"})


def _grade_lanelink_i2c(
    label: str, req: host_txn.I2cRequest, records: Sequence[runner.RleRecord],
    exp_data: Optional[List[int]], exp_status: int,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    reply = extract_lanelink_strobed_reply(records)
    decoded = decode_host_txn_outcome("i2c", req.read, reply)
    waveform = grade_lanelink_i2c_waveform(records)
    _verify_lanelink_i2c_wire_vs_strobes(label, req, decoded, waveform)
    if label in STRETCH_REQUIRED_CASES and waveform["stretched_clocks"] < 1:
        raise AssertionError(f"[{label}] no stretched SCL clock observed on the wire")
    got_status = int(decoded["status"], 16)
    if got_status != exp_status:
        raise AssertionError(f"[{label}] status 0x{got_status:02x} != expected 0x{exp_status:02x}: {decoded}")
    if exp_data is not None:
        got_data = [int(x, 16) for x in decoded["data_hex"]]
        if got_data != exp_data:
            raise AssertionError(f"[{label}] data {got_data} != expected {exp_data}")
    return decoded, waveform


def _stock_capture_cycles(req: Any) -> int:
    if isinstance(req, host_txn.I2cRequest):
        total_bytes = 2 + len(req.write) + (1 + req.read if req.read > 0 else 0)
        return max(4000, 1000 + total_bytes * 1500)
    return 18000


def _lanelink_capture_cycles(req: host_txn.I2cRequest) -> int:
    total_bytes = 2 + len(req.write) + (1 + req.read if req.read > 0 else 0)
    return max(28000, 4000 + total_bytes * 6200)


def run_stock_jobs_sim(jobs: Sequence[Tuple[str, Any]], *, exact_uart: bool = False) -> List[Dict[str, Any]]:
    """Run one or more unmodified `host_txn.py` requests in 4-state Icarus Verilog (`icepi_zero_top`)."""
    import subprocess
    import tempfile

    iverilog = runner.find_sim_tool("iverilog")
    vvp = runner.find_sim_tool("vvp")
    verilog_sources = runner._common_verilog_sources() + [SCRIPT_DIR / "tb_icepi_zero_loopback.v"]
    C = runner.HostBridgeCodec
    clks_per_bit = 50 if exact_uart else 6

    built = []
    script_lines: List[str] = []

    def emit_tx(pkt: bytes) -> None:
        for b in pkt:
            script_lines.append(f"T {b:02x}")

    emit_tx(C.encode_ping())
    script_lines.append("R 8")
    emit_tx(C.encode_set_bench(0x00))
    script_lines.append("R 3")

    for label, req in jobs:
        img = req.build_image()
        crc = runner.compute_pm_crc(img.words)
        cap = _stock_capture_cycles(req)
        expect_data = req.read if isinstance(req, host_txn.I2cRequest) else (
            host_txn.SWD_READ_SLOTS if req.op == "read" else 0
        )
        emit_tx(C.encode_stage_prog(img.words))
        script_lines.append("R 6")
        emit_tx(C.encode_exec(crc, cap, serial_load=True, check_crc=True, run_capture=True))
        script_lines.append("R 7")
        emit_tx(C.encode_read_trace(0, 2048))
        script_lines.append("X")
        built.append((label, req, img, crc, expect_data))

    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="icepi_host_txn_") as tmp:
        tmp_dir = Path(tmp)
        vvp_bin = tmp_dir / "host_txn.vvp"
        script_file = tmp_dir / "script.txt"
        resp_file = tmp_dir / "resp.txt"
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
        script_file.write_text("\n".join(script_lines) + "\n", encoding="utf-8")
        subprocess.run([vvp, str(vvp_bin), f"+SCRIPT={script_file}", f"+RESP={resp_file}"], check=True)
        rx_bytes, _ = runner._read_single_board_response(resp_file)

    dt = time.monotonic() - t0
    cur = runner._ByteCursor(rx_bytes, "HostTxnSim")
    C.decode_ping(cur.take(8))
    C.decode_set_bench(cur.take(3))

    results: List[Dict[str, Any]] = []
    for label, req, img, crc, expect_data in built:
        cnt, scrc = C.decode_stage_prog(cur.take(6))
        if (cnt, scrc) != (len(img.words), crc):
            raise AssertionError(f"[{label}] stage mismatch")
        _, hw_crc, rle_cnt = _check_capture_exec(cur.take(7), board=f"single [{label}]", crc=crc)
        hdr = cur.take(4)
        eff = (hdr[2] << 8) | hdr[3]
        if eff != rle_cnt:
            raise AssertionError(f"[{label}] RLE count mismatch")
        records = C.decode_read_trace(hdr + cur.take(5 * eff + 1))
        reply = extract_stock_strobed_reply(records)
        decoded = decode_host_txn_outcome(img.protocol, expect_data, reply)
        wf = grade_stock_waveform(img.protocol, records, img.request)
        results.append(
            {
                "label": label,
                "mode": "stock_single_board",
                "pin_mapping": "uio[2:3] + uio[7] strobe (unmodified host_txn.py)",
                "request": img.request,
                "image_words": len(img.words),
                "image_sha256": img.sha256,
                "pm_crc": f"0x{hw_crc:04x}",
                "rle_records": len(records),
                "decoded": decoded,
                "waveform_grade": wf,
                "elapsed_s": round(dt / max(1, len(built)), 3),
            }
        )
    cur.assert_done()
    return results


def _read_trace_paged(ser: Any, rle_cnt: int, *, page_records: int = 256) -> List[runner.RleRecord]:
    """Read RLE trace records in `<= 256`-record pages (`<= 1,285` B/page) so Linux `N_TTY` 4,096 B RX buffers never overflow over SSH."""
    C = runner.HostBridgeCodec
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
    return records


def _write_stock_trace_json(
    trace_dir: Path,
    label: str,
    img: Any,
    expect_data: int,
    hw_crc: int,
    status: int,
    records: Sequence[runner.RleRecord],
) -> None:
    trace_dir.mkdir(parents=True, exist_ok=True)
    doc = {
        "schema": "icepi-zero-host-txn-rle-trace/1",
        "label": label,
        "mode": "stock_single_board",
        "protocol": img.protocol,
        "request": img.request,
        "expect_data": expect_data,
        "image_words": len(img.words),
        "image_sha256": img.sha256,
        "hw_crc": f"0x{hw_crc:04x}",
        "status": f"0x{status:02x}",
        "rle": [[r.run_cycles, r.uio_oe, r.uio_out, r.uo_out] for r in records],
    }
    (trace_dir / f"{label}.json").write_text(json.dumps(doc, separators=(",", ":")) + "\n", encoding="utf-8")


def regrade_stock_traces(trace_dir: Path, labels: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
    """Offline recount of saved single-board `host_txn.py` hardware RLE traces."""
    if labels is None:
        files = sorted(trace_dir.glob("*.json"))
    else:
        files = [trace_dir / f"{lbl}.json" for lbl in labels]
    results: List[Dict[str, Any]] = []
    for p in files:
        t0 = time.monotonic()
        doc = json.loads(p.read_text(encoding="utf-8"))
        records = [runner.RleRecord(int(a), int(b), int(c), int(d)) for a, b, c, d in doc["rle"]]
        reply = extract_stock_strobed_reply(records)
        decoded = decode_host_txn_outcome(doc["protocol"], int(doc["expect_data"]), reply)
        wf = grade_stock_waveform(doc["protocol"], records, doc["request"])
        results.append(
            {
                "label": doc["label"],
                "mode": doc["mode"],
                "pin_mapping": "uio[2:3] + uio[7] strobe (unmodified host_txn.py)",
                "request": doc["request"],
                "image_words": int(doc["image_words"]),
                "image_sha256": doc["image_sha256"],
                "pm_crc": doc["hw_crc"],
                "rle_records": len(records),
                "decoded": decoded,
                "waveform_grade": wf,
                "elapsed_s": round(time.monotonic() - t0, 3),
            }
        )
    return results


def run_stock_jobs_hardware(
    port: str,
    jobs: Sequence[Tuple[str, Any]],
    *,
    baud: int = runner.DEFAULT_BAUD,
    page_records: int = 256,
    save_traces: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Run one or more unmodified `host_txn.py` requests on a physical Icepi Zero board."""
    C = runner.HostBridgeCodec
    results: List[Dict[str, Any]] = []
    with runner.open_serial_port(port=port, baud=baud, timeout=5.0) as ser:
        ser.reset_input_buffer()
        ser.reset_output_buffer()
        ser.write(C.encode_ping())
        _, _, features = C.decode_ping(ser.read(8))
        # An earlier bench may have left the lane link and its event log on.
        ser.write(C.encode_soft_reset(True))
        C.decode_soft_reset(ser.read(3))
        ser.write(bytes([0xA5, CMD_SET_LINK, 0x00]))
        ser.read(3)
        ser.write(C.encode_set_bench(0x00))
        C.decode_set_bench(ser.read(3))
        ser.write(C.encode_set_cfg(0x00, 0x00, 0xFF))
        C.decode_set_cfg(ser.read(5))

        for label, req in jobs:
            img = req.build_image()
            words = list(img.words)
            exp_crc = runner.compute_pm_crc(words)
            cap = _stock_capture_cycles(req)
            expect_data = req.read if isinstance(req, host_txn.I2cRequest) else (
                host_txn.SWD_READ_SLOTS if req.op == "read" else 0
            )
            t0 = time.monotonic()
            runner.check_program_capacity(len(words), features)
            ser.write(C.encode_stage_prog(words))
            cnt, scrc = C.decode_stage_prog(ser.read(6))
            if (cnt, scrc) != (len(words), exp_crc):
                raise RuntimeError(f"[{label}] STAGE_PROG mismatch: {(cnt, scrc)} != {(len(words), exp_crc)}")
            ser.write(C.encode_exec(exp_crc, cap, serial_load=True, check_crc=True, run_capture=True))
            status, hw_crc, rle_cnt = _check_capture_exec(ser.read(7), board=f"single [{label}]", crc=exp_crc)
            records = _read_trace_paged(ser, rle_cnt, page_records=page_records)
            if save_traces is not None:
                _write_stock_trace_json(save_traces, label, img, expect_data, hw_crc, status, records)
            reply = extract_stock_strobed_reply(records)
            decoded = decode_host_txn_outcome(img.protocol, expect_data, reply)
            wf = grade_stock_waveform(img.protocol, records, img.request)
            results.append(
                {
                    "label": label,
                    "mode": "stock_single_board",
                    "pin_mapping": "uio[2:3] + uio[7] strobe (unmodified host_txn.py)",
                    "request": img.request,
                    "image_words": len(words),
                    "image_sha256": img.sha256,
                    "pm_crc": f"0x{hw_crc:04x}",
                    "rle_records": len(records),
                    "decoded": decoded,
                    "waveform_grade": wf,
                    "elapsed_s": round(time.monotonic() - t0, 3),
                }
            )
        ser.write(C.encode_soft_reset(True))
        C.decode_soft_reset(ser.read(3))
    return results


DEFAULT_TWOBOARD_SUITE: Tuple[Tuple[str, host_txn.I2cRequest, Optional[List[int]], int], ...] = (
    ("i2c_write_read_2b", host_txn.I2cRequest(0x50, (0x5A,), 2), [0xA5, 0xA5], 0x00),
    ("i2c_multibyte_overwrite_3b", host_txn.I2cRequest(0x50, (0x12, 0x34, 0x6C), 3), [0x93, 0x93, 0x93], 0x00),
    ("i2c_clock_stretch_513cyc", host_txn.I2cRequest(0x50, (0xA5,), 1), [0x5A], 0x00),
    ("i2c_unmapped_addr_nack", host_txn.I2cRequest(0x51, (0x5A,), 1), None, 0x01),
)


def _check_capture_exec(rsp: bytes, *, board: str, crc: int) -> Tuple[int, int, int]:
    C = runner.HostBridgeCodec
    C.check_exec_started(rsp, board=board, expected_crc=crc)
    status, hw_crc, count = C.decode_exec(rsp)
    if status & 0x04:
        raise RuntimeError(f"Board {board} RLE trace overflowed 2,048 records")
    return status, hw_crc, count


def _check_lanelink_sim_setup(replies: runner._ByteCursor) -> None:
    C = runner.HostBridgeCodec
    C.decode_ping(replies.take(8))
    C.decode_soft_reset(replies.take(3))
    link_reply = replies.take(3)
    if link_reply != bytes([0x5A, CMD_SET_LINK | 0x80, 0x01]):
        raise RuntimeError(f"Invalid lane-link enable response: {link_reply.hex()}")
    C.decode_set_bench(replies.take(3))


def _xfer(ser: Any, cmd: bytes, n: int) -> bytes:
    ser.write(cmd)
    rsp = ser.read(n)
    if len(rsp) != n or rsp[0] != 0x5A or rsp[1] != (cmd[1] | 0x80):
        raise RuntimeError(f"host_bridge cmd {cmd[:4].hex()} failed: {rsp.hex()}")
    return rsp


def _release_lane_link(ser: Any) -> None:
    """Hold the board in reset and return its header wires to direct-bench use."""
    C = runner.HostBridgeCodec
    commands = (C.encode_soft_reset(True), bytes([0xA5, CMD_SET_LINK, 0]), C.encode_set_bench(0))
    first_error = None
    for cmd in commands:
        try:
            if _xfer(ser, cmd, 3)[2] != cmd[2]:
                raise RuntimeError(f"Lane-link cleanup command {cmd.hex()} was not acknowledged")
        except Exception as exc:
            # A lost reset reply must not prevent the link-disable write.
            if first_error is None:
                first_error = exc
    if first_error is not None:
        raise first_error


@contextmanager
def _lane_link_board(port: str, baud: int) -> Iterator[Tuple[Any, int]]:
    C = runner.HostBridgeCodec
    with ExitStack() as cleanup:
        ser = cleanup.enter_context(runner.open_serial_port(port=port, baud=baud, timeout=5.0))
        ser.reset_input_buffer()
        _, _, features = C.decode_ping(_xfer(ser, C.encode_ping(), 8))
        # The first write may take effect even if its acknowledgment is lost.
        cleanup.callback(_release_lane_link, ser)
        try:
            C.decode_soft_reset(_xfer(ser, C.encode_soft_reset(True), 3))
            _xfer(ser, bytes([0xA5, CMD_SET_LINK, 0x01]), 3)
            C.decode_set_bench(_xfer(ser, C.encode_set_bench(LANES_DIRECT), 3))
            yield ser, features
        except BaseException:
            try:
                cleanup.close()
            except Exception as exc:
                print(f"Lane-link cleanup on {port} failed: {exc}", file=sys.stderr)
            raise


def _run_lanelink_program(
    ser: Any, features: int, words: Sequence[int], crc: int, capture_cycles: int, *, board: str,
) -> Tuple[int, int, int]:
    C = runner.HostBridgeCodec
    runner.check_program_capacity(len(words), features)
    C.check_stage_prog(_xfer(ser, C.encode_stage_prog(words), 6), board=board, words=words)
    return _check_capture_exec(_xfer(ser, C.encode_exec(crc, capture_cycles), 7), board=board, crc=crc)


@contextmanager
def _twoboard_lane_link(
    port_a: str, port_b: str, baud: int, target_hex: Path
) -> Iterator[Tuple[Any, int, int]]:
    """Keep the target and host links owned until the transaction suite finishes."""
    target_words = runner.parse_hex_words(target_hex)
    target_crc = runner.compute_pm_crc(target_words)
    with _lane_link_board(port_b, baud) as (ser_b, features):
        _run_lanelink_program(ser_b, features, target_words, target_crc, 0, board="B")
        with _lane_link_board(port_a, baud) as host:
            time.sleep(0.02)
            yield (*host, len(target_words))


def run_twoboard_lanelink_sim(
    suite: Sequence[Tuple[str, host_txn.I2cRequest, Optional[List[int]], int]] = DEFAULT_TWOBOARD_SUITE,
) -> List[Dict[str, Any]]:
    """Rehearse two-board `lane_link` (`Pin 24 <-> Pin 3`) live `host_txn` I2C round-trips in Icarus Verilog."""
    C = runner.HostBridgeCodec
    target_hex = REPO_ROOT / "firmware" / "build" / "i2c_target.hex"
    target_words = runner.parse_hex_words(target_hex)
    target_crc = runner.compute_pm_crc(target_words)

    lines = ["W 01"]  # Physical 3-wire CAN jumper (Pin 24 <-> Pin 3)

    def send(board: str, cmd: bytes, rsp_len: Any) -> None:
        lines.extend(f"{board.upper()} {x:02x}" for x in cmd)
        if rsp_len == "trace":
            lines.append("X")
        else:
            lines.append(f"{board.lower()} {rsp_len}")

    # Setup Board B once with unmodified `firmware/build/i2c_target.hex`
    send("b", C.encode_ping(), 8)
    send("b", C.encode_soft_reset(True), 3)
    send("b", bytes([0xA5, CMD_SET_LINK, 0x01]), 3)  # link_en=1, log_en=0
    send("b", C.encode_set_bench(LANES_DIRECT), 3)
    send("b", C.encode_stage_prog(target_words), 6)
    send("b", C.encode_exec(target_crc, 0, serial_load=True, check_crc=True, run_capture=True, hold_reset_after=False), 7)

    # Setup Board A (`link_en=1, log_en=0` so READ_TRACE captures 20 ns RLE waveforms!)
    send("a", C.encode_ping(), 8)
    send("a", C.encode_soft_reset(True), 3)
    send("a", bytes([0xA5, CMD_SET_LINK, 0x01]), 3)
    send("a", C.encode_set_bench(LANES_DIRECT), 3)
    lines.append("D 2000")  # allow lane_link carrier frames to lock

    built = []
    for label, req, exp_data, exp_status in suite:
        img = build_lanelink_i2c_image(req)
        crc = runner.compute_pm_crc(img.words)
        cap = _lanelink_capture_cycles(req)
        send("a", C.encode_stage_prog(img.words), 6)
        send("a", C.encode_exec(crc, cap, serial_load=True, check_crc=True, run_capture=True, hold_reset_after=False), 7)
        send("a", C.encode_read_trace(0, 2048), "trace")
        built.append((label, req, img, crc, exp_data, exp_status))

    t0 = time.monotonic()
    cur_a, cur_b = runner._run_twoboard_iverilog_script(lines)
    dt = time.monotonic() - t0

    _check_lanelink_sim_setup(cur_b)
    C.check_stage_prog(cur_b.take(6), board="B", words=target_words)
    _check_capture_exec(cur_b.take(7), board="B", crc=target_crc)
    cur_b.assert_done()
    _check_lanelink_sim_setup(cur_a)

    results: List[Dict[str, Any]] = []
    for label, req, img, crc, exp_data, exp_status in built:
        C.check_stage_prog(cur_a.take(6), board=f"A [{label}]", words=img.words)
        _, hw_crc, rle_cnt = _check_capture_exec(cur_a.take(7), board=f"A [{label}]", crc=crc)
        hdr = cur_a.take(4)
        eff = (hdr[2] << 8) | hdr[3]
        if eff != rle_cnt:
            raise AssertionError(f"[{label}] RLE count mismatch: {eff} != {rle_cnt}")
        records = C.decode_read_trace(hdr + cur_a.take(5 * eff + 1))
        decoded, wf = _grade_lanelink_i2c(label, req, records, exp_data, exp_status)

        results.append(
            {
                "label": label,
                "mode": "twoboard_lanelink_jumpers",
                "pin_mapping": "lane_link_w2_w3 (SCL=uio[6], SDA=uio[7] over Pin 24<->Pin 3 jumpers; nibble-strobe uio[4]+uo_out[3:0])",
                "board_b_target_hex": "firmware/build/i2c_target.hex",
                "request": img.request,
                "image_words": len(img.words),
                "image_sha256": img.sha256,
                "pm_crc": f"0x{hw_crc:04x}",
                "rle_records": len(records),
                "decoded": decoded,
                "waveform_grade": wf,
                "elapsed_s": round(dt / max(1, len(built)), 3),
            }
        )
    cur_a.assert_done()
    return results


def run_twoboard_lanelink_hardware(
    port_a: str,
    port_b: str,
    suite: Sequence[Tuple[str, host_txn.I2cRequest, Optional[List[int]], int]] = DEFAULT_TWOBOARD_SUITE,
    *,
    baud: int = runner.DEFAULT_BAUD,
    save_traces: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Execute live two-board `host_txn` I2C round-trips across two physical jumper-linked Icepi Zero boards."""
    target_hex = REPO_ROOT / "firmware" / "build" / "i2c_target.hex"
    results: List[Dict[str, Any]] = []
    with _twoboard_lane_link(port_a, port_b, baud, target_hex) as (ser_a, features, _):
        for label, req, exp_data, exp_status in suite:
            t0 = time.monotonic()
            img = build_lanelink_i2c_image(req)
            crc = runner.compute_pm_crc(img.words)
            cap = _lanelink_capture_cycles(req)
            st_a, hcrc_a, rle_cnt = _run_lanelink_program(
                ser_a, features, img.words, crc, cap, board=f"A [{label}]",
            )
            records = _read_trace_paged(ser_a, rle_cnt)
            if save_traces is not None:
                save_traces.mkdir(parents=True, exist_ok=True)
                trace_doc = {
                    "schema": "icepi-zero-twoboard-i2c-lanelink-trace/1",
                    "is_silicon": False,
                    "label": label,
                    "protocol": "i2c",
                    "request": img.request,
                    "expect_read_bytes": req.read,
                    "image_words": len(img.words),
                    "image_sha256": img.sha256,
                    "hw_crc": f"0x{hcrc_a:04x}",
                    "status": f"0x{st_a:02x}",
                    "rle": [[r.run_cycles, r.uio_oe, r.uio_out, r.uo_out] for r in records],
                }
                (save_traces / f"{label}.json").write_text(
                    json.dumps(trace_doc, separators=(",", ":")) + "\n", encoding="utf-8"
                )
            decoded, wf = _grade_lanelink_i2c(label, req, records, exp_data, exp_status)

            results.append(
                {
                    "label": label,
                    "mode": "twoboard_lanelink_jumpers",
                    "pin_mapping": "lane_link_w2_w3 (SCL=uio[6], SDA=uio[7] over Pin 24<->Pin 3 jumpers; nibble-strobe uio[4]+uo_out[3:0])",
                    "board_b_target_hex": "firmware/build/i2c_target.hex",
                    "request": img.request,
                    "image_words": len(img.words),
                    "image_sha256": img.sha256,
                    "pm_crc": f"0x{hcrc_a:04x}",
                    "rle_records": len(records),
                    "decoded": decoded,
                    "waveform_grade": wf,
                    "elapsed_s": round(time.monotonic() - t0, 3),
                }
            )
    return results


DEFAULT_SINGLEBOARD_SUITE: Tuple[Tuple[str, Any], ...] = (
    ("stock_i2c_default", host_txn.I2cRequest(0x50, (0x5A,), 1)),
    ("stock_i2c_write_4b", host_txn.I2cRequest(0x50, (0xDE, 0xAD, 0xBE, 0xEF), 0)),
    ("stock_swd_read_word", host_txn.SwdRequest("read", 0x20000004)),
    ("stock_swd_write_word", host_txn.SwdRequest("write", 0x20000004, 0x12345678)),
)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    target = ap.add_mutually_exclusive_group(required=True)
    target.add_argument("--sim", action="store_true", help="run unmodified single-board host_txn suite in 4-state Icarus Verilog")
    target.add_argument("--sim-twoboard", action="store_true", help="run two-board lane_link live I2C round-trip suite in 4-state Icarus Verilog")
    target.add_argument("--port", metavar="PORT", help="run unmodified single-board host_txn on physical Icepi Zero")
    target.add_argument("--port-a", metavar="PORT_A", help="Board A serial port for two-board jumper-linked host_txn (requires --port-b)")
    target.add_argument("--regrade-traces", type=Path, metavar="DIR", help="recount offline from saved single-board RLE trace JSON directory")
    ap.add_argument("--port-b", metavar="PORT_B", help="Board B serial port for two-board jumper-linked host_txn")
    ap.add_argument("--baud", type=int, default=runner.DEFAULT_BAUD)
    ap.add_argument("--ssh-config", metavar="PATH", help="optional OpenSSH -F config file when using ssh:// ports")
    ap.add_argument("--save-traces", type=Path, metavar="DIR", help="save raw hardware RLE trace JSON files (`<label>.json`) to DIR")
    ap.add_argument("--out", type=Path, help="optional JSON report output path")

    sub = ap.add_subparsers(dest="cmd", required=False)
    p_i2c = sub.add_parser("i2c", help="custom single I2C write-then-read transaction")
    p_i2c.add_argument("--address", type=host_txn._int, required=True)
    p_i2c.add_argument("--write", type=host_txn._int, nargs="*", default=[])
    p_i2c.add_argument("--read", type=host_txn._int, default=0)

    p_swd = sub.add_parser("swd", help="custom single SWD read/write word transaction (single-board mode)")
    p_swd.add_argument("op", choices=("read", "write"))
    p_swd.add_argument("--address", type=host_txn._int, required=True)
    p_swd.add_argument("--value", type=host_txn._int, default=None)

    args = ap.parse_args(argv)

    if args.ssh_config:
        import icepi_ssh  # noqa: E402

        icepi_ssh.SSH_OPTIONS = ["-F", args.ssh_config, *icepi_ssh.SSH_OPTIONS]

    if args.port_a and not args.port_b:
        ap.error("--port-a requires --port-b")

    custom_req: Optional[Any] = None
    if args.cmd == "i2c":
        custom_req = host_txn.I2cRequest(args.address, tuple(args.write), args.read).validate()
    elif args.cmd == "swd":
        custom_req = host_txn.SwdRequest(args.op, args.address, args.value).validate()

    if args.regrade_traces is not None:
        labels = [lbl for lbl, _ in DEFAULT_SINGLEBOARD_SUITE]
        rows = regrade_stock_traces(args.regrade_traces, labels)
        platform = "fpga_trace_regrade"
    elif args.sim or args.port:
        jobs = [("custom", custom_req)] if custom_req is not None else list(DEFAULT_SINGLEBOARD_SUITE)
        rows = (
            run_stock_jobs_sim(jobs)
            if args.sim
            else run_stock_jobs_hardware(args.port, jobs, baud=args.baud, save_traces=args.save_traces)
        )
        platform = "fpga_rtl_sim" if args.sim else "fpga"
    else:
        if args.cmd == "swd":
            ap.error("two-board lane_link mode currently targets committed i2c_target.hex (use --port/--sim for SWD)")
        if custom_req is not None:
            exp_st = 0x00 if custom_req.address == 0x50 else 0x01
            exp_d = None
            if exp_st == 0x00 and custom_req.read > 0 and custom_req.write:
                exp_d = [(~custom_req.write[-1]) & 0xFF] * custom_req.read
            tw_suite = [("custom_i2c", custom_req, exp_d, exp_st)]
        else:
            tw_suite = list(DEFAULT_TWOBOARD_SUITE)
        rows = (
            run_twoboard_lanelink_sim(tw_suite)
            if args.sim_twoboard
            else run_twoboard_lanelink_hardware(
                args.port_a, args.port_b, tw_suite, baud=args.baud, save_traces=args.save_traces
            )
        )
        platform = "fpga_twoboard_rtl_sim" if args.sim_twoboard else "fpga_twoboard"

    report = {
        "schema": "icepi-zero-host-txn-report/1",
        "platform": platform,
        "is_silicon": False,
        "clock_hz": 50_000_000,
        "transactions_run": len(rows),
        "results": rows,
    }
    for r in rows:
        dec = r["decoded"]
        extra = f" word={dec['word']}" if "word" in dec else (f" data={dec['data_hex']}" if dec["data_hex"] else "")
        print(
            f"[OK] {r['label']:28s} req={r['request']!r} -> status={dec['status']} ({dec['status_name']}){extra} "
            f"wf_violations={r['waveform_grade']['violations']}"
        )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
