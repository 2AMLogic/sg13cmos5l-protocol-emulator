#!/usr/bin/env python3
"""Two-board jumper-linked Icepi Zero `I2C` + `SWD` transaction runner (`is_silicon = False`).

Runs host-supplied read and write transactions across TWO physical (or 4-state
RTL-simulated) Icepi Zero v1.3 boards connected by the 3-wire `lane_link.v`
jumper harness (`Header Pin 24 <-> Header Pin 3`, `LANES_DIRECT = 0x08`,
`LINK_ENABLE = 0x01`), executing **I2C first, then SWD**:

  1. **Two-board I2C** (delegated to `run_fpga_host_txn`):
     - Board B runs unmodified committed `firmware/build/i2c_target.hex`
       (`SCL = W2 = uio[6]`, `SDA = W3 = uio[7]`, address `0x50`).
     - Board A runs the 100 kHz `lane_link` I2C controller consuming
       `host_txn.I2cRequest.table_words()`.

  2. **Two-board SWD** (`swd_lanelink_probe` <-> `firmware/build/swd_target.hex`):
     - Board B runs unmodified committed `firmware/build/swd_target.hex`
       (1,009 words, 4 pages, DR 0030 bus-row SWD pins: `SWDIO = W2 = uio[6]`,
       `SWCLK = W3 = uio[7]`, 512 x 32-bit word SRAM aperture backed by DR 0037
       `protocol_extension.v`).
     - Board A runs **`swd_lanelink_probe`**, a **distinct, separately named
       slowed SWD probe image** consuming `host_txn.SwdRequest.table_words()`
       on DR 0030's bus-row SWD pins (`SWDIO = uio[6]`, `SWCLK = uio[7]`,
       nibble strobe on `uio[4]` + `uo_out[3:0]`), paced at **`160` core clocks
       low + `160` core clocks high = `320` core clocks/bit (`6.40 us`/bit =
       `156.25 kHz` `SWCLK` at `50.000 MHz`)**.

IMPORTANT HONESTY DISCLOSURE:
  - `lane_link.v` serializes the 4 upper `uio[7:4]` lanes over one jumper wire
    in each direction using `24`-clock (`480 ns`) frames (`~960 ns` minimum
    two-way frame serialization delay, not a direct `SWDIO` wire).
  - `swd_lanelink_probe` (`156.25 kHz` `SWCLK`) exists solely to accommodate
    `lane_link.v`'s `480 ns` frame transport + bit-banged `swd_target.hex`
    polling latency across two jumper-linked FPGA boards.
  - Its result **never** stands for stock `firmware/build/swd_probe.hex` or
    stock `firmware/tools/host_txn.py` single-board speed, and `is_silicon` is
    always `False` (Lattice ECP5 FPGA digital twin, not ASIC silicon).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
for _p in (SCRIPT_DIR, REPO_ROOT / "firmware" / "tools", REPO_ROOT / "verification"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import asm  # noqa: E402
import host_txn  # noqa: E402
import run_fpga_host_txn as fpga_txn  # noqa: E402
import run_icepi_zero as runner  # noqa: E402
from reference_models import swd as swd_ref  # noqa: E402

CLK_NS = runner.CLK_PERIOD_NS  # 20.0 ns
LANES_DIRECT = fpga_txn.LANES_DIRECT
CMD_SET_LINK = fpga_txn.CMD_SET_LINK

SWD_LANELINK_IMAGE_NAME = "swd_lanelink_probe"
SWD_LANELINK_HALF_CLKS = 160
SWD_LANELINK_BIT_CLKS = 320
SWD_LANELINK_SWCLK_HZ = 50_000_000 // SWD_LANELINK_BIT_CLKS  # 156,250 Hz exact (156.25 kHz)
SWD_LANELINK_DISCLOSURE = (
    "Distinct slowed probe image swd_lanelink_probe (156.25 kHz SWCLK = 320 core clocks/bit, "
    "160 low + 160 high at 50.000 MHz) over lane_link.v (24-clock / 480 ns serialized frames, "
    "not a direct SWDIO wire). Does NOT stand for stock swd_probe.hex or stock host_txn.py speed."
)


# ---------------------------------------------------------------------------
# Distinct slowed `swd_lanelink_probe` assembly template (`<= 256` words).
# Mapped onto DR 0030's bus-row SWD pins:
#   SWDIO  = W2 = uio[6] (0x40), push-pull when host drives, released for target
#   SWCLK  = W3 = uio[7] (0x80), push-pull host clock (160 low + 160 high = 320 clks)
#   STROBE = W0 = uio[4] (0x10), 1-cycle nibble strobe with uo_out[3:0]
# Consumes `host_txn.SwdRequest.table_words()` verbatim at `__TABLE_ADDR__`.
# ---------------------------------------------------------------------------
SWD_LANELINK_PROBE_ASM_TEMPLATE = """
; swd_lanelink_probe.asm -- Distinct slowed 156.25 kHz SWD host probe for
; two-board jumper-linked lane_link.v (24-clock / 480 ns frames; NOT stock
; swd_probe.hex and NOT a direct SWDIO wire).
;
; Pins (DR 0030 SWD bus row + lane_link nibble strobe):
;   SWDIO  = uio[6] (0x40)
;   SWCLK  = uio[7] (0x80)
;   STROBE = uio[4] (0x10), nibbles on uo_out[3:0]
;   Host-driving UIO_DIR = 0xD0; host-released UIO_DIR = 0x90.

        LDI   R0, 0x40         ; SWCLK=0, SWDIO=1, STROBE=0
        LDI   R1, 0xC0         ; SWCLK=1, SWDIO=1
        OUT   UIO_OUT, R0
        LDI   R3, 0xD0
        WCTL  UIO_DIR, R3
        WAIT  255              ; allow initial idle state to cross lane_link
        LDI   R2, 50
lr1:
        OUT   UIO_OUT, R0
        WAIT  158
        OUT   UIO_OUT, R1
        WAIT  156
        LDI   R3, 1
        SUB   R2, R3
        BNZ   lr1
        LDI   R3, __TABLE_ADDR__
        WCTL  PM_ADDR, R3

; ================= table engine (`host_txn.SwdRequest.table_words()`)
step:
        LDI   R0, 0x08
        RCTL  R3, PM_DATA_HI
        MOV   R1, R3
        AND   R3, R0
        BNZ   step_hi
        LDI   R3, 0x04
        AND   R1, R3
        BNZ   do_response      ; 0x14nn
        JMP   tx_byte          ; 0x10rr
step_hi:
        LDI   R3, 0x04
        AND   R1, R3
        BNZ   do_bit           ; 0x1Cxx
tx_byte:
        RCTL  R2, PM_DATA_LO
        LDI   R1, 8
txq:
        LDI   R0, 0x01
        AND   R0, R2
        BZ    txq_0
        LDI   R0, 0x40
txq_0:
        OUT   UIO_OUT, R0      ; SWCLK=0, SWDIO=bit
        WAIT  152
        LDI   R3, 0x80
        OR    R0, R3
        OUT   UIO_OUT, R0      ; SWCLK=1, SWDIO=bit
        WAIT  154
        SHF   R2, RIGHT
        LDI   R3, 1
        SUB   R1, R3
        BNZ   txq
        JMP   step

; ---------------- parity bit (0x04 -> 0, 0x0C -> 1), reset2 (0x80), end (0x00)
do_bit:
        RCTL  R2, PM_DATA_LO
        MOV   R1, R2
        LDI   R3, 0x80
        AND   R1, R3
        BNZ   reset2
        OR    R2, R2
        BZ    done
        LDI   R0, 0x08
        AND   R0, R2           ; 0x08 if parity=1 else 0x00
        BZ    par_0
        LDI   R0, 0x40
par_0:
        OUT   UIO_OUT, R0      ; SWCLK=0, SWDIO=parity
        WAIT  155
        LDI   R3, 0x80
        OR    R3, R0
        OUT   UIO_OUT, R3      ; SWCLK=1, SWDIO=parity
        WAIT  155
        OUT   UIO_OUT, R0      ; SWCLK=0
        JMP   step

; ---------------- second line reset (50 highs) + 2 idle lows
reset2:
        LDI   R0, 0x40
        LDI   R1, 0xC0
        LDI   R2, 50
lr2:
        OUT   UIO_OUT, R0
        WAIT  158
        OUT   UIO_OUT, R1
        WAIT  156
        LDI   R3, 1
        SUB   R2, R3
        BNZ   lr2
        LDI   R2, 0            ; two zero bits through the byte transmitter
        LDI   R1, 2
        JMP   txq

; ---------------- turnaround + 3 ACK slots
do_response:
        LDI   R0, 0x40
        OUT   UIO_OUT, R0      ; park falls while SWDIO still driven high
        WAIT  20
        LDI   R3, 0x90
        WCTL  UIO_DIR, R3      ; release SWDIO (keep SWCLK=0x80 | STROBE=0x10)
        WAIT  136
        LDI   R3, 0x80
        OUT   UIO_OUT, R3      ; turnaround rise (Rise 9)
        WAIT  158
        LDI   R0, 0x00
        OUT   UIO_OUT, R0      ; turnaround fall
        LDI   R1, 0
        LDI   R2, 3
ack_slot:
        WAIT  151
        SHF   R1, RIGHT
        IN    R3, UIO_IN
        LDI   R0, 0x40
        AND   R3, R0           ; 0x40 if SWDIO==1
        SHF   R3, RIGHT
        SHF   R3, RIGHT
        SHF   R3, RIGHT        ; -> 0x08
        OR    R1, R3
        LDI   R3, 0x80
        OUT   UIO_OUT, R3      ; ACK clock rise
        WAIT  158
        LDI   R0, 0x00
        OUT   UIO_OUT, R0      ; ACK clock fall
        LDI   R3, 1
        SUB   R2, R3
        BNZ   ack_slot
        SHF   R1, RIGHT        ; bits 2..0 hold ACK
        SUB   R1, R3           ; 1 = OK
        BZ    ack_ok
        SUB   R1, R3           ; 2 = WAIT
        BZ    ack_wait
        LDI   R3, 2
        SUB   R1, R3           ; 4 = FAULT
        BZ    ack_fault

        ; Invalid / silent ACK: 34 released clocks (1 return turnaround + 33 backoff)
        LDI   R2, 34
backoff:
        WAIT  157
        LDI   R3, 0x80
        OUT   UIO_OUT, R3
        WAIT  158
        LDI   R0, 0x00
        OUT   UIO_OUT, R0
        LDI   R3, 1
        SUB   R2, R3
        BNZ   backoff
        LDI   R2, 0x12         ; STATUS_NO_ACK
        JMP   error_reclaim

ack_ok:
        RCTL  R2, PM_DATA_LO   ; 0 = write, 0x21 = reported read, 0xA1 = posted read
        OR    R2, R2
        BZ    return_turn
        LDI   R1, 0            ; running parity (0x00 or 0x40)
rx_slot:
        WAIT  145
        IN    R3, UIO_IN
        LDI   R0, 0x40
        AND   R3, R0           ; 0x40 or 0x00
        XOR   R1, R3
        LDI   R0, 0x80
        OUT   UIO_OUT, R0      ; clock this read slot
        WAIT  158
        LDI   R0, 0x00
        OUT   UIO_OUT, R0      ; SWCLK falls
        LDI   R0, 0x80
        AND   R0, R2           ; bit 7 == 1 suppresses posted DRW slots
        BNZ   rx_next
        ; Emit [0x01, bit] via shared `emit_pair` (stash R2 slot counter in BUF_RLO)
        WCTL  BUF_RLO, R2
        LDI   R0, 0x00
        OR    R3, R3
        BZ    rx_v0
        LDI   R0, 0x01
rx_v0:
        LDI   R2, 0x01         ; TAG_DATA (0x01)
        JMP   emit_pair
rx_after_emit:
        RCTL  R2, BUF_RLO
rx_next:
        LDI   R0, 1
        SUB   R2, R0
        LDI   R0, 0x7F
        AND   R0, R2
        BNZ   rx_slot
        OR    R1, R1
        BNZ   parity_error

return_turn:
        LDI   R2, 0xFF         ; marker: continue to `step` after turnaround
        JMP   shared_turn

ack_wait:
        LDI   R2, 0x10
        JMP   shared_turn
ack_fault:
        LDI   R2, 0x11
        JMP   shared_turn
parity_error:
        LDI   R2, 0x13
shared_turn:
        WAIT  157
        LDI   R3, 0x80
        OUT   UIO_OUT, R3
        WAIT  158
        LDI   R0, 0x00
        OUT   UIO_OUT, R0
        WAIT  40
error_reclaim:
        LDI   R3, 0xD0
        WCTL  UIO_DIR, R3
        LDI   R3, 0xFF
        SUB   R3, R2
        BZ    step
        MOV   R0, R2
        JMP   tail

done:
        LDI   R0, 0x00         ; STATUS_OK
tail:
        LDI   R3, 0x00
        OUT   UIO_OUT, R3
        LDI   R2, 8
        LDI   R1, 0x80
idle8:
        WAIT  158
        OUT   UIO_OUT, R1
        WAIT  159
        OUT   UIO_OUT, R3
        LDI   R3, 1
        SUB   R2, R3
        LDI   R3, 0x00
        BNZ   idle8

        ; Emit [0x02, R0] status pair via shared `emit_pair`, then HALT
        LDI   R2, 0x02         ; TAG_STATUS (0x02)
emit_pair:
        MOV   R3, R2           ; save tag (0x01 or 0x02)
        OUT   UO_OUT, R2       ; tag low nibble
        LDI   R2, 0x10
        OUT   UIO_OUT, R2
        WCTL  BUF_WLO, R3
        LDI   R3, 0x00
        OUT   UIO_OUT, R3
        OUT   UO_OUT, R3       ; tag high nibble = 0
        OUT   UIO_OUT, R2
        OUT   UIO_OUT, R3
        OUT   UO_OUT, R0       ; value low nibble
        OUT   UIO_OUT, R2
        OUT   UIO_OUT, R3
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        SHF   R0, RIGHT
        OUT   UO_OUT, R0       ; value high nibble
        OUT   UIO_OUT, R2
        OUT   UIO_OUT, R3
        RCTL  R3, BUF_WLO
        LDI   R2, 0x01
        SUB   R3, R2
        BZ    rx_after_emit
        HALT
"""


@dataclass(frozen=True)
class SlowedSwdProbeImage:
    """Distinct slowed `lane_link` SWD probe image metadata (never `swd_probe`)."""

    image_name: str
    protocol: str
    words: List[int]
    request: str
    swclk_hz: int
    clocks_per_bit: int
    half_period_clocks: int
    transport: str
    disclosure: str

    @property
    def sha256(self) -> str:
        return host_txn.image_digest(self.words)


def build_swd_lanelink_probe_image(req: host_txn.SwdRequest) -> SlowedSwdProbeImage:
    """Assemble `swd_lanelink_probe` + `host_txn.SwdRequest.table_words()`."""
    table = req.table_words()
    probe0 = asm.assemble_text(
        SWD_LANELINK_PROBE_ASM_TEMPLATE.replace("__TABLE_ADDR__", "0x00"),
        source_name="swd_lanelink_probe.asm",
    )
    code_len = len(probe0.words)
    if code_len + len(table) > asm.WORD_COUNT:
        raise host_txn.RequestError(
            f"swd_lanelink_probe requires {code_len + len(table)} words (> {asm.WORD_COUNT})"
        )
    final_prog = asm.assemble_text(
        SWD_LANELINK_PROBE_ASM_TEMPLATE.replace("__TABLE_ADDR__", f"0x{code_len:02X}"),
        source_name="swd_lanelink_probe.asm",
    )
    return SlowedSwdProbeImage(
        image_name=SWD_LANELINK_IMAGE_NAME,
        protocol="swd",
        words=list(final_prog.words) + table,
        request=host_txn.describe(req),
        swclk_hz=SWD_LANELINK_SWCLK_HZ,
        clocks_per_bit=SWD_LANELINK_BIT_CLKS,
        half_period_clocks=SWD_LANELINK_HALF_CLKS,
        transport="lane_link_24clk_480ns_frames",
        disclosure=SWD_LANELINK_DISCLOSURE,
    )


# The connect sequence of `host_txn` since issue #1060: DPIDR read, SELECT, CSW and TAR writes,
# then the DRW access and a RDBUFF read (which also confirms a write).
SWD_LANELINK_SETUP_REQUESTS = ("0xa5", "0xb1", "0xa3", "0x8b")
SWD_LANELINK_OK_RISES = 402         # 118 SWJ connect + 6 * 46 transfers + 8 trailing idle
SWD_LANELINK_EARLY_ACK_RISES = 323  # 118 SWJ connect + 4 * 46 setup transfers + 13 WAIT/FAULT + 8 trailing idle

_WIRE_TUPLE_TO_ACK = {
    bits: name
    for name, bits in swd_ref.ACK_WIRE.items()
    if all(b is not None for b in bits) and name in (swd_ref.ACK_OK, swd_ref.ACK_WAIT, swd_ref.ACK_FAULT)
}


def verify_lanelink_i2c_wire_vs_strobes(
    label: str,
    req: host_txn.I2cRequest,
    decoded: Dict[str, Any],
    wf: Dict[str, Any],
) -> None:
    """Cross-check pin-decoded I2C wire bytes/ACKs (`reference_models.i2c`) against `req` and probe strobes."""
    wire_addr = int(wf["address"], 16)
    if wire_addr != req.address:
        raise AssertionError(f"[{label}] wire I2C address 0x{wire_addr:02x} != request 0x{req.address:02x}")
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


class _CswTarget(swd_ref.SwdTarget):
    """The reference target plus the CSW write, which it leaves out. CSW is unknown after
    power-up (IHI 0031G C2.6), so a DRW access needs a word-size CSW written first."""

    csw: Optional[int] = None

    def _word_size(self, t: float) -> None:
        if self.csw is None or self.csw & 0x37 != 0x02:
            self._v(t, "csw-not-word", f"a DRW access with CSW {self.csw}")

    def _ap_read(self, t, f, reg):
        if f.apn_dp == 1 and reg == swd_ref.AP_DRW:
            self._word_size(t)
        return super()._ap_read(t, f, reg)

    def _ap_write(self, t, f, value):
        reg = (f.a3 << 1) | f.a2
        if f.apn_dp == 1 and reg == swd_ref.AP_CSW:
            self.csw = value
            self.ap.log.append(("write", "CSW", value))
            return
        if f.apn_dp == 1 and reg == swd_ref.AP_DRW:
            self._word_size(t)
        super()._ap_write(t, f, value)


def _decode_swd_wire_with_model(
    records: Sequence[runner.RleRecord],
    ack_overrides: Dict[int, str],
) -> Tuple[swd_ref.SwdTarget, List[List[Tuple[int, bool]]]]:
    """Feed resolved `SWCLK` + `SWDIO` (`host_dio` when `host_dio_oe` else `peer_dio`) into `SwdTarget(ap=MemAp())`."""
    target = _CswTarget(ap=swd_ref.MemAp(), acks=ack_overrides)
    resp_samples: List[List[Tuple[int, bool]]] = []
    cur_resp: List[Tuple[int, bool]] = []
    prev_clk: Optional[int] = None
    cyc = 0

    for rec in records:
        b2a = rec.uio_oe & 0x0F
        oe_hi = (rec.uio_out >> 4) & 0x0F
        out_hi = rec.uio_out & 0x0F
        host_clk_oe = bool((oe_hi >> 3) & 1)
        host_dio_oe = bool((oe_hi >> 2) & 1)
        if not host_clk_oe:
            cyc += rec.run_cycles
            continue
        swclk = (out_hi >> 3) & 1
        swdio = ((out_hi >> 2) & 1) if host_dio_oe else ((b2a >> 2) & 1)
        was_taken = target._taken
        if prev_clk == 0 and swclk == 1 and was_taken:
            cur_resp.append((swdio, host_dio_oe))
        target.on_pad(cyc * CLK_NS, swclk, swdio, host_dio_oe)
        if was_taken and not target._taken:
            resp_samples.append(cur_resp)
            cur_resp = []
        prev_clk = swclk
        cyc += rec.run_cycles

    if cur_resp:
        resp_samples.append(cur_resp)
    target.finish(cyc * CLK_NS)
    return target, resp_samples


def grade_lanelink_swd_waveform(
    records: Sequence[runner.RleRecord],
    req: Optional[host_txn.SwdRequest] = None,
    decoded: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Grade Board A's captured `LANES` RLE trace for `swd_lanelink_probe` <-> `swd_target.hex`.

    In `bench_cfg = LANES_DIRECT (0x08)`, `host_bridge.v` packs:
      - `rec.uio_oe`  = `{lane_a2b_mon[3:0], lane_b2a_mon[3:0]}`
      - `rec.uio_out` = `{dut_uio_oe[7:4],   dut_uio_out[7:4]}`
    On DR 0030's SWD bus row:
      - `W2` (bit 2 of `a2b`/`b2a`, bit 6 of `uio`) = `SWDIO`
      - `W3` (bit 3 of `a2b`/`b2a`, bit 7 of `uio`) = `SWCLK`

    Checks:
      1. Electrical & timing discipline across `lane_link.v`: `b2a` never pulls
         `SWCLK` low, `b2a` actively drives `SWDIO` low on target responses,
         zero host/target `SWDIO` contention, host never moves `SWDIO` while
         `SWCLK` is high, and all `SWCLK` half-periods meet the `156.25 kHz`
         (`>= 140`-clock) `lane_link` budget.
      2. Full pin-level ADIv5 protocol decode via `verification/reference_models/swd.py`
         (`SwdTarget(ap=MemAp())`): verifies `>= 50` line-reset1, `0xE79E` switch,
         `>= 50` line-reset2, `>= 2` idle lows, every 8-bit request frame &
         parity, turnarounds, 3-bit target `ACK` on `b2a`, 32-bit read/write
         data & even parity on `SWDIO`, and `>= 8` trailing idle lows.
      3. Exact `SWCLK` rising-edge count per transaction (`402` for 6-transfer
         `OK` read/write, `323` for 5-transfer `WAIT`/`FAULT`) and exact match
         between the pin-decoded `SWDIO` read word / write payload / ACK status
         and the probe's strobed outcome (`decoded`).
    """
    if not records:
        raise AssertionError("empty SWD RLE trace")

    rises = 0
    prev_clk: Optional[int] = None
    low_runs: List[int] = []
    high_runs: List[int] = []
    cur_phase_clks = 0
    b2a_w2_zeros = 0
    b2a_w3_zeros = 0
    contention_cycles = 0
    host_dio_changes_while_high = 0
    prev_host_oe = False
    prev_host_dio = 1

    for rec in records:
        a2b = (rec.uio_oe >> 4) & 0x0F
        b2a = rec.uio_oe & 0x0F
        oe_hi = (rec.uio_out >> 4) & 0x0F  # dut_uio_oe[7:4]
        out_hi = rec.uio_out & 0x0F        # dut_uio_out[7:4]

        host_clk_oe = bool((oe_hi >> 3) & 1)
        host_dio_oe = bool((oe_hi >> 2) & 1)
        swclk = ((out_hi >> 3) & 1) if host_clk_oe else ((a2b >> 3) & 1)
        host_dio = (out_hi >> 2) & 1
        peer_dio = (b2a >> 2) & 1
        peer_clk = (b2a >> 3) & 1

        if peer_clk == 0:
            b2a_w3_zeros += rec.run_cycles
        if peer_dio == 0:
            b2a_w2_zeros += rec.run_cycles
            if host_dio_oe and host_dio == 1:
                contention_cycles += rec.run_cycles

        if not host_clk_oe:
            continue

        if prev_clk is not None:
            if swclk == prev_clk:
                if swclk == 1 and host_dio_oe and prev_host_oe and host_dio != prev_host_dio:
                    host_dio_changes_while_high += 1
                cur_phase_clks += rec.run_cycles
            else:
                if prev_clk == 0 and swclk == 1:
                    rises += 1
                    if rises > 1:
                        low_runs.append(cur_phase_clks)
                else:
                    if rises >= 1:
                        high_runs.append(cur_phase_clks)
                cur_phase_clks = rec.run_cycles
        else:
            cur_phase_clks = rec.run_cycles

        prev_clk = swclk
        prev_host_oe = host_dio_oe
        prev_host_dio = host_dio

    if b2a_w3_zeros != 0:
        raise AssertionError(f"[swd_lanelink_probe] target pulled SWCLK low for {b2a_w3_zeros} cycles")
    if b2a_w2_zeros == 0:
        raise AssertionError("[swd_lanelink_probe] target never drove SWDIO low across lane_link")
    if host_dio_changes_while_high != 0:
        raise AssertionError(
            f"[swd_lanelink_probe] host changed SWDIO while SWCLK high ({host_dio_changes_while_high} times)"
        )
    if contention_cycles != 0:
        raise AssertionError(
            f"[swd_lanelink_probe] host/target SWDIO contention across lane_link ({contention_cycles} cycles)"
        )

    min_hi = min(high_runs) if high_runs else 0
    max_hi = max(high_runs) if high_runs else 0
    min_lo = min(low_runs) if low_runs else 0
    max_lo = max(low_runs) if low_runs else 0
    if min_hi < 140 or min_lo < 140:
        raise AssertionError(
            f"[swd_lanelink_probe] SWCLK half-period shorter than slowed lane_link budget: "
            f"hi=[{min_hi},{max_hi}] lo=[{min_lo},{max_lo}]"
        )

    # Decode every request, ACK, 32-bit data word, and parity bit directly from
    # SWDIO at the pins via `verification/reference_models/swd.py`.
    ack_overrides: Dict[int, str] = {}
    for _ in range(5):
        target, resp_samples = _decode_swd_wire_with_model(records, ack_overrides)
        updated = False
        for idx, samp in enumerate(resp_samples):
            if len(samp) < 3:
                raise AssertionError(f"[swd_lanelink_probe] truncated ACK on transfer #{idx + 1}: {samp}")
            ack_bits = tuple(b for b, _ in samp[:3])
            wire_ack = _WIRE_TUPLE_TO_ACK.get(ack_bits)
            if wire_ack is None:
                raise AssertionError(f"[swd_lanelink_probe] invalid wire ACK bits {ack_bits} on transfer #{idx + 1}")
            if wire_ack != swd_ref.ACK_OK and ack_overrides.get(idx + 1) != wire_ack:
                ack_overrides[idx + 1] = wire_ack
                updated = True
                break
        if not updated:
            break

    if not target.connected:
        raise AssertionError("[swd_lanelink_probe] SwdTarget did not observe valid SWJ connection sequence on wire")
    if target.violations:
        raise AssertionError(f"[swd_lanelink_probe] ADIv5 wire violations: {[str(v) for v in target.violations[:5]]}")
    if target.rise_count != rises:
        raise AssertionError(f"[swd_lanelink_probe] rise count mismatch: {target.rise_count} != {rises}")
    if not target.requests or len(resp_samples) != len(target.requests):
        raise AssertionError(
            f"[swd_lanelink_probe] request/response count mismatch: {len(target.requests)} vs {len(resp_samples)}"
        )

    wire_transfers: List[Dict[str, Any]] = []
    for idx, (req_frame, samp) in enumerate(zip(target.requests, resp_samples)):
        if not req_frame.ok or req_frame.byte is None:
            raise AssertionError(f"[swd_lanelink_probe] malformed request #{idx + 1}: {req_frame}")
        if any(h_oe for _, h_oe in samp):
            raise AssertionError(f"[swd_lanelink_probe] host drove SWDIO during target response #{idx + 1}")
        ack_bits = tuple(b for b, _ in samp[:3])
        wire_ack = _WIRE_TUPLE_TO_ACK.get(ack_bits)
        if wire_ack is None:
            raise AssertionError(f"[swd_lanelink_probe] invalid wire ACK bits {ack_bits} on transfer #{idx + 1}")
        entry: Dict[str, Any] = {
            "request": f"0x{req_frame.byte:02x}",
            "ack": wire_ack,
        }
        if req_frame.rn_w == 1 and wire_ack == swd_ref.ACK_OK:
            if len(samp) != 36:
                raise AssertionError(
                    f"[swd_lanelink_probe] read transfer #{idx + 1} has {len(samp)} response bits, expected 36"
                )
            wire_word = sum(samp[3 + i][0] << i for i in range(32))
            wire_par = samp[35][0]
            exp_par = swd_ref.read_value_parity(wire_word)
            if wire_par != exp_par:
                raise AssertionError(
                    f"[swd_lanelink_probe] wire read-parity mismatch on transfer #{idx + 1}: "
                    f"word=0x{wire_word:08x} parity={wire_par} expected={exp_par}"
                )
            entry["read_word"] = f"0x{wire_word:08x}"
            entry["read_parity"] = wire_par
        else:
            if len(samp) != 3:
                raise AssertionError(
                    f"[swd_lanelink_probe] non-read-OK transfer #{idx + 1} has {len(samp)} response bits, expected 3"
                )
        wire_transfers.append(entry)

    wire_read_word: Optional[str] = None
    if req is not None:
        exp_drw_req = "0x9f" if req.op == "read" else "0xbb"
        n_setup = len(SWD_LANELINK_SETUP_REQUESTS)
        if len(wire_transfers) < n_setup + 1:
            raise AssertionError(f"[swd_lanelink_probe] fewer than {n_setup + 1} transfers on wire: {wire_transfers}")
        if (
            tuple(x["request"] for x in wire_transfers[:n_setup]) != SWD_LANELINK_SETUP_REQUESTS
            or any(x["ack"] != swd_ref.ACK_OK for x in wire_transfers[:n_setup])
            or wire_transfers[n_setup]["request"] != exp_drw_req
        ):
            raise AssertionError(f"[swd_lanelink_probe] unexpected wire transfer header sequence: {wire_transfers}")
        assert target.ap is not None
        exp_setup = [("write", "SELECT", 0), ("write", "CSW", req.csw), ("write", "TAR", req.address)]
        if any(w not in target.ap.log for w in exp_setup):
            raise AssertionError(
                f"[swd_lanelink_probe] wire SELECT/CSW/TAR writes {target.ap.log} do not match {exp_setup}"
            )

        drw_ack = wire_transfers[n_setup]["ack"]
        if drw_ack == swd_ref.ACK_OK:
            if rises != SWD_LANELINK_OK_RISES:
                raise AssertionError(
                    f"[swd_lanelink_probe] SWCLK rise count {rises} != exact {SWD_LANELINK_OK_RISES} for OK transfer"
                )
            if (
                len(wire_transfers) != n_setup + 2
                or wire_transfers[-1]["request"] != "0xbd"
                or wire_transfers[-1]["ack"] != swd_ref.ACK_OK
            ):
                raise AssertionError(f"[swd_lanelink_probe] missing trailing RDBUFF OK read on wire: {wire_transfers}")
            if req.op == "write":
                assert req.value is not None
                if ("write", "DRW", req.value & 0xFFFFFFFF) not in target.ap.log:
                    raise AssertionError(
                        f"[swd_lanelink_probe] wire DRW write log {target.ap.log} missing 0x{req.value & 0xFFFFFFFF:08x}"
                    )
            else:
                wire_read_word = wire_transfers[-1]["read_word"]
            exp_wire_status = 0x00
        elif drw_ack in (swd_ref.ACK_WAIT, swd_ref.ACK_FAULT):
            if rises != SWD_LANELINK_EARLY_ACK_RISES:
                raise AssertionError(
                    f"[swd_lanelink_probe] SWCLK rise count {rises} != exact {SWD_LANELINK_EARLY_ACK_RISES} for {drw_ack}"
                )
            if len(wire_transfers) != n_setup + 1:
                raise AssertionError(f"[swd_lanelink_probe] unexpected extra transfer after {drw_ack}: {wire_transfers}")
            exp_wire_status = 0x10 if drw_ack == swd_ref.ACK_WAIT else 0x11
        else:
            raise AssertionError(f"[swd_lanelink_probe] unexpected DRW ACK {drw_ack}")

        if decoded is not None:
            got_status = int(decoded["status"], 16)
            if got_status != exp_wire_status:
                raise AssertionError(
                    f"[swd_lanelink_probe] strobed status 0x{got_status:02x} != wire ACK status 0x{exp_wire_status:02x}"
                )
            if req.op == "read" and exp_wire_status == 0x00:
                assert wire_read_word is not None
                strobed_word = int(decoded.get("word", "-1"), 16)
                if int(wire_read_word, 16) != strobed_word:
                    raise AssertionError(
                        f"[swd_lanelink_probe] wire SWDIO RDBUFF word {wire_read_word} != strobed word 0x{strobed_word:08x}"
                    )

    out_grade: Dict[str, Any] = {
        "grader": "grade_lanelink_swd_waveform + reference_models.swd.SwdTarget (pin-level W2/W3)",
        "reference_model": "reference_models.swd.SwdTarget(ap=MemAp())",
        "swclk_rises": rises,
        "swclk_high_clocks_minmax": [min_hi, max_hi],
        "swclk_low_clocks_minmax": [min_lo, max_lo],
        "measured_nominal_swclk_hz": SWD_LANELINK_SWCLK_HZ,
        "target_b2a_swdio_low_cycles": b2a_w2_zeros,
        "contention_cycles": contention_cycles,
        "wire_transfers": wire_transfers,
        "violations": 0,
    }
    if wire_read_word is not None:
        out_grade["wire_rdbuff_word"] = wire_read_word
    return out_grade


DEFAULT_TWOBOARD_SWD_SUITE: Tuple[Tuple[str, host_txn.SwdRequest, Optional[int], int], ...] = (
    ("swd_write_addr04_cafebabe", host_txn.SwdRequest("write", 0x20000004, 0xCAFEBABE), None, 0x00),
    ("swd_read_addr04_cafebabe", host_txn.SwdRequest("read", 0x20000004), 0xCAFEBABE, 0x00),
    ("swd_write_addr08_12345678", host_txn.SwdRequest("write", 0x20000008, 0x12345678), None, 0x00),
    ("swd_overwrite_addr04_0ddb00da", host_txn.SwdRequest("write", 0x20000004, 0x0DDB00DA), None, 0x00),
    ("swd_read_addr04_0ddb00da", host_txn.SwdRequest("read", 0x20000004), 0x0DDB00DA, 0x00),
    ("swd_verify_addr08_intact", host_txn.SwdRequest("read", 0x20000008), 0x12345678, 0x00),
    ("swd_wait_aperture_addr0400", host_txn.SwdRequest("read", 0x20000400), None, 0x10),
    ("swd_fault_unmapped_30000000", host_txn.SwdRequest("read", 0x30000000), None, 0x11),
)

SWD_LANELINK_CAPTURE_CYCLES = 165_000


def run_twoboard_swd_lanelink_sim(
    suite: Sequence[Tuple[str, host_txn.SwdRequest, Optional[int], int]] = DEFAULT_TWOBOARD_SWD_SUITE,
) -> List[Dict[str, Any]]:
    """Rehearse two-board `lane_link` (`Pin 24 <-> Pin 3`) `swd_lanelink_probe` <-> `swd_target.hex` in Icarus Verilog."""
    C = runner.HostBridgeCodec
    target_hex = REPO_ROOT / "firmware" / "build" / "swd_target.hex"
    target_words = runner.parse_hex_words(target_hex)
    target_crc = runner.compute_pm_crc(target_words)

    lines = ["W 01"]  # Physical 3-wire CAN jumper (Pin 24 <-> Pin 3)
    expect_a: List[Any] = []
    expect_b: List[int] = []

    def send(board: str, cmd: bytes, rsp_len: Any) -> None:
        lines.extend(f"{board.upper()} {x:02x}" for x in cmd)
        if rsp_len == "trace":
            lines.append("X")
        else:
            lines.append(f"{board.lower()} {rsp_len}")
        (expect_a if board.lower() == "a" else expect_b).append(rsp_len)

    # Load Board B once with committed 1,009-word `firmware/build/swd_target.hex`
    send("b", C.encode_ping(), 8)
    send("b", C.encode_soft_reset(True), 3)
    send("b", bytes([0xA5, CMD_SET_LINK, 0x01]), 3)
    send("b", C.encode_set_bench(LANES_DIRECT), 3)
    send("b", C.encode_stage_prog(target_words), 6)
    send("b", C.encode_exec(target_crc, 0, serial_load=True, check_crc=True, run_capture=True, hold_reset_after=False), 7)

    # Setup Board A
    send("a", C.encode_ping(), 8)
    send("a", C.encode_soft_reset(True), 3)
    send("a", bytes([0xA5, CMD_SET_LINK, 0x01]), 3)
    send("a", C.encode_set_bench(LANES_DIRECT), 3)
    lines.append("D 2000")

    built = []
    for label, req, exp_word, exp_status in suite:
        img = build_swd_lanelink_probe_image(req)
        crc = runner.compute_pm_crc(img.words)
        send("a", C.encode_stage_prog(img.words), 6)
        send(
            "a",
            C.encode_exec(
                crc,
                SWD_LANELINK_CAPTURE_CYCLES,
                serial_load=True,
                check_crc=True,
                run_capture=True,
                hold_reset_after=False,
            ),
            7,
        )
        send("a", C.encode_read_trace(0, 2048), "trace")
        built.append((label, req, img, crc, exp_word, exp_status))

    t0 = time.monotonic()
    cur_a, cur_b = runner._run_twoboard_iverilog_script(lines)
    dt = time.monotonic() - t0

    for n in expect_b:
        cur_b.take(n)
    cur_b.assert_done()

    C.decode_ping(cur_a.take(8))
    C.decode_soft_reset(cur_a.take(3))
    cur_a.take(3)
    C.decode_set_bench(cur_a.take(3))

    results: List[Dict[str, Any]] = []
    for label, req, img, crc, exp_word, exp_status in built:
        cnt, scrc = C.decode_stage_prog(cur_a.take(6))
        if (cnt, scrc) != (len(img.words), crc):
            raise AssertionError(f"[{label}] Board A stage mismatch")
        status, hw_crc, rle_cnt = C.decode_exec(cur_a.take(7))
        if hw_crc != crc or not (status & 0x03):
            raise AssertionError(f"[{label}] Board A exec failed: status=0x{status:02x}")
        if status & 0x04:
            raise AssertionError(f"[{label}] RLE trace overflowed 2,048 records (status=0x{status:02x})")
        hdr = cur_a.take(4)
        eff = (hdr[2] << 8) | hdr[3]
        if eff != rle_cnt:
            raise AssertionError(f"[{label}] RLE count mismatch: {eff} != {rle_cnt}")
        records = C.decode_read_trace(hdr + cur_a.take(5 * eff + 1))
        reply = fpga_txn.extract_lanelink_strobed_reply(records)
        expect_slots = host_txn.SWD_READ_SLOTS if req.op == "read" else 0
        decoded = fpga_txn.decode_host_txn_outcome("swd", expect_slots, reply)
        wf = grade_lanelink_swd_waveform(records, req=req, decoded=decoded)

        got_status = int(decoded["status"], 16)
        if got_status != exp_status:
            raise AssertionError(f"[{label}] status 0x{got_status:02x} != expected 0x{exp_status:02x}: {decoded}")
        if exp_word is not None:
            got_word = int(decoded.get("word", "-1"), 16)
            if got_word != exp_word:
                raise AssertionError(f"[{label}] word 0x{got_word:08x} != expected 0x{exp_word:08x}")

        results.append(
            {
                "label": label,
                "protocol": "swd",
                "mode": "twoboard_lanelink_jumpers",
                "probe_image_name": img.image_name,
                "probe_swclk_hz": img.swclk_hz,
                "probe_clocks_per_bit": img.clocks_per_bit,
                "stands_for_stock_swd_probe_speed": False,
                "transport_disclosure": img.disclosure,
                "pin_mapping": (
                    "lane_link_w2_w3 (SWDIO=uio[6], SWCLK=uio[7] over Pin 24<->Pin 3 "
                    "24-clock/480ns lane_link frames; nibble-strobe uio[4]+uo_out[3:0])"
                ),
                "board_b_target_hex": "firmware/build/swd_target.hex",
                "board_b_target_words": len(target_words),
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


def _xfer(ser: Any, cmd: bytes, n: int) -> bytes:
    ser.write(cmd)
    rsp = ser.read(n)
    if len(rsp) != n or rsp[0] != 0x5A or rsp[1] != (cmd[1] | 0x80):
        raise RuntimeError(f"host_bridge cmd {cmd[:4].hex()} failed: {rsp.hex()}")
    return rsp


def _release_lane_link(ports: Sequence[str], baud: int) -> None:
    """Hold each board in reset with the lane link off; the next bench may drive the header wires directly."""
    C = runner.HostBridgeCodec
    for port in ports:
        with runner.open_serial_port(port=port, baud=baud, timeout=5.0) as ser:
            C.decode_soft_reset(_xfer(ser, C.encode_soft_reset(True), 3))
            _xfer(ser, bytes([0xA5, CMD_SET_LINK, 0x00]), 3)
            C.decode_set_bench(_xfer(ser, C.encode_set_bench(0x00), 3))


def run_twoboard_swd_lanelink_hardware(
    port_a: str,
    port_b: str,
    suite: Sequence[Tuple[str, host_txn.SwdRequest, Optional[int], int]] = DEFAULT_TWOBOARD_SWD_SUITE,
    *,
    baud: int = runner.DEFAULT_BAUD,
    save_traces: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Execute live two-board `swd_lanelink_probe` <-> `swd_target.hex` transactions on two physical Icepi Zero boards."""
    C = runner.HostBridgeCodec
    target_hex = REPO_ROOT / "firmware" / "build" / "swd_target.hex"
    target_words = runner.parse_hex_words(target_hex)
    target_crc = runner.compute_pm_crc(target_words)

    with runner.open_serial_port(port=port_b, baud=baud, timeout=5.0) as ser_b:
        ser_b.reset_input_buffer()
        _, _, features = C.decode_ping(_xfer(ser_b, C.encode_ping(), 8))
        runner.check_program_capacity(len(target_words), features)
        C.decode_soft_reset(_xfer(ser_b, C.encode_soft_reset(True), 3))
        _xfer(ser_b, bytes([0xA5, CMD_SET_LINK, 0x01]), 3)
        C.decode_set_bench(_xfer(ser_b, C.encode_set_bench(LANES_DIRECT), 3))
        cnt_b, scrc_b = C.decode_stage_prog(_xfer(ser_b, C.encode_stage_prog(target_words), 6))
        if (cnt_b, scrc_b) != (len(target_words), target_crc):
            raise RuntimeError(f"Board B stage CRC mismatch: {(cnt_b, scrc_b)} != {(len(target_words), target_crc)}")
        st_b, hcrc_b, _ = C.decode_exec(
            _xfer(
                ser_b,
                C.encode_exec(target_crc, 0, serial_load=True, check_crc=True, run_capture=True, hold_reset_after=False),
                7,
            )
        )
        if hcrc_b != target_crc or not (st_b & 0x03):
            raise RuntimeError(f"Board B exec failed: status=0x{st_b:02x} hw_crc=0x{hcrc_b:04x}")

    results: List[Dict[str, Any]] = []
    with runner.open_serial_port(port=port_a, baud=baud, timeout=5.0) as ser_a:
        ser_a.reset_input_buffer()
        _, _, features = C.decode_ping(_xfer(ser_a, C.encode_ping(), 8))
        C.decode_soft_reset(_xfer(ser_a, C.encode_soft_reset(True), 3))
        _xfer(ser_a, bytes([0xA5, CMD_SET_LINK, 0x01]), 3)
        C.decode_set_bench(_xfer(ser_a, C.encode_set_bench(LANES_DIRECT), 3))
        time.sleep(0.02)

        for label, req, exp_word, exp_status in suite:
            t0 = time.monotonic()
            img = build_swd_lanelink_probe_image(req)
            crc = runner.compute_pm_crc(img.words)
            runner.check_program_capacity(len(img.words), features)
            cnt_a, scrc_a = C.decode_stage_prog(_xfer(ser_a, C.encode_stage_prog(img.words), 6))
            if (cnt_a, scrc_a) != (len(img.words), crc):
                raise RuntimeError(f"[{label}] Board A stage CRC mismatch")
            st_a, hcrc_a, rle_cnt = C.decode_exec(
                _xfer(
                    ser_a,
                    C.encode_exec(
                        crc,
                        SWD_LANELINK_CAPTURE_CYCLES,
                        serial_load=True,
                        check_crc=True,
                        run_capture=True,
                        hold_reset_after=False,
                    ),
                    7,
                )
            )
            if hcrc_a != crc or not (st_a & 0x03):
                raise RuntimeError(f"[{label}] Board A exec failed: status=0x{st_a:02x}")
            if st_a & 0x04:
                raise RuntimeError(f"[{label}] Board A RLE trace overflowed 2,048 records")
            records = fpga_txn._read_trace_paged(ser_a, rle_cnt)
            if save_traces is not None:
                save_traces.mkdir(parents=True, exist_ok=True)
                trace_doc = {
                    "schema": "icepi-zero-twoboard-swd-lanelink-trace/1",
                    "is_silicon": False,
                    "label": label,
                    "probe_image_name": img.image_name,
                    "probe_swclk_hz": img.swclk_hz,
                    "stands_for_stock_swd_probe_speed": False,
                    "transport_disclosure": img.disclosure,
                    "request": img.request,
                    "op": req.op,
                    "image_words": len(img.words),
                    "image_sha256": img.sha256,
                    "hw_crc": f"0x{hcrc_a:04x}",
                    "status": f"0x{st_a:02x}",
                    "rle": [[r.run_cycles, r.uio_oe, r.uio_out, r.uo_out] for r in records],
                }
                (save_traces / f"{label}.json").write_text(
                    json.dumps(trace_doc, separators=(",", ":")) + "\n", encoding="utf-8"
                )
            reply = fpga_txn.extract_lanelink_strobed_reply(records)
            expect_slots = host_txn.SWD_READ_SLOTS if req.op == "read" else 0
            decoded = fpga_txn.decode_host_txn_outcome("swd", expect_slots, reply)
            wf = grade_lanelink_swd_waveform(records, req=req, decoded=decoded)

            got_status = int(decoded["status"], 16)
            if got_status != exp_status:
                raise AssertionError(f"[{label}] status 0x{got_status:02x} != expected 0x{exp_status:02x}: {decoded}")
            if exp_word is not None:
                got_word = int(decoded.get("word", "-1"), 16)
                if got_word != exp_word:
                    raise AssertionError(f"[{label}] word 0x{got_word:08x} != expected 0x{exp_word:08x}")

            results.append(
                {
                    "label": label,
                    "protocol": "swd",
                    "mode": "twoboard_lanelink_jumpers",
                    "probe_image_name": img.image_name,
                    "probe_swclk_hz": img.swclk_hz,
                    "probe_clocks_per_bit": img.clocks_per_bit,
                    "stands_for_stock_swd_probe_speed": False,
                    "transport_disclosure": img.disclosure,
                    "pin_mapping": (
                        "lane_link_w2_w3 (SWDIO=uio[6], SWCLK=uio[7] over Pin 24<->Pin 3 "
                        "24-clock/480ns lane_link frames; nibble-strobe uio[4]+uo_out[3:0])"
                    ),
                    "board_b_target_hex": "firmware/build/swd_target.hex",
                    "board_b_target_words": len(target_words),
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
        C.decode_soft_reset(_xfer(ser_a, C.encode_soft_reset(True), 3))

    _release_lane_link((port_b, port_a), baud)
    return results


def run_twoboard_i2c_lanelink_hardware(
    port_a: str,
    port_b: str,
    suite: Sequence[Tuple[str, host_txn.I2cRequest, Optional[List[int]], int]] = fpga_txn.DEFAULT_TWOBOARD_SUITE,
    *,
    baud: int = runner.DEFAULT_BAUD,
    save_traces: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Execute live two-board `i2c_probe` <-> `i2c_target.hex` transactions and save raw RLE traces."""
    C = runner.HostBridgeCodec
    target_hex = REPO_ROOT / "firmware" / "build" / "i2c_target.hex"
    target_words = runner.parse_hex_words(target_hex)
    target_crc = runner.compute_pm_crc(target_words)

    with runner.open_serial_port(port=port_b, baud=baud, timeout=5.0) as ser_b:
        ser_b.reset_input_buffer()
        _, _, features = C.decode_ping(_xfer(ser_b, C.encode_ping(), 8))
        runner.check_program_capacity(len(target_words), features)
        C.decode_soft_reset(_xfer(ser_b, C.encode_soft_reset(True), 3))
        _xfer(ser_b, bytes([0xA5, CMD_SET_LINK, 0x01]), 3)
        C.decode_set_bench(_xfer(ser_b, C.encode_set_bench(LANES_DIRECT), 3))
        cnt_b, scrc_b = C.decode_stage_prog(_xfer(ser_b, C.encode_stage_prog(target_words), 6))
        if (cnt_b, scrc_b) != (len(target_words), target_crc):
            raise RuntimeError("Board B stage CRC mismatch")
        st_b, hcrc_b, _ = C.decode_exec(
            _xfer(
                ser_b,
                C.encode_exec(target_crc, 0, serial_load=True, check_crc=True, run_capture=True, hold_reset_after=False),
                7,
            )
        )
        if hcrc_b != target_crc or not (st_b & 0x03):
            raise RuntimeError(f"Board B exec failed: status=0x{st_b:02x}")

    results: List[Dict[str, Any]] = []
    with runner.open_serial_port(port=port_a, baud=baud, timeout=5.0) as ser_a:
        ser_a.reset_input_buffer()
        _, _, features = C.decode_ping(_xfer(ser_a, C.encode_ping(), 8))
        C.decode_soft_reset(_xfer(ser_a, C.encode_soft_reset(True), 3))
        _xfer(ser_a, bytes([0xA5, CMD_SET_LINK, 0x01]), 3)
        C.decode_set_bench(_xfer(ser_a, C.encode_set_bench(LANES_DIRECT), 3))
        time.sleep(0.02)

        for label, req, exp_data, exp_status in suite:
            t0 = time.monotonic()
            img = fpga_txn.build_lanelink_i2c_image(req)
            crc = runner.compute_pm_crc(img.words)
            cap = fpga_txn._lanelink_capture_cycles(req)
            runner.check_program_capacity(len(img.words), features)
            cnt_a, scrc_a = C.decode_stage_prog(_xfer(ser_a, C.encode_stage_prog(img.words), 6))
            if (cnt_a, scrc_a) != (len(img.words), crc):
                raise RuntimeError(f"[{label}] Board A stage CRC mismatch")
            st_a, hcrc_a, rle_cnt = C.decode_exec(
                _xfer(
                    ser_a,
                    C.encode_exec(crc, cap, serial_load=True, check_crc=True, run_capture=True, hold_reset_after=False),
                    7,
                )
            )
            if hcrc_a != crc or not (st_a & 0x03):
                raise RuntimeError(f"[{label}] Board A exec failed: status=0x{st_a:02x}")
            if st_a & 0x04:
                raise RuntimeError(f"[{label}] Board A RLE trace overflowed 2,048 records")
            records = fpga_txn._read_trace_paged(ser_a, rle_cnt)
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
            reply = fpga_txn.extract_lanelink_strobed_reply(records)
            decoded = fpga_txn.decode_host_txn_outcome("i2c", req.read, reply)
            wf = fpga_txn.grade_lanelink_i2c_waveform(records)
            verify_lanelink_i2c_wire_vs_strobes(label, req, decoded, wf)

            got_status = int(decoded["status"], 16)
            if got_status != exp_status:
                raise AssertionError(f"[{label}] status 0x{got_status:02x} != expected 0x{exp_status:02x}: {decoded}")
            if exp_data is not None:
                got_bytes = [int(x, 16) for x in decoded["data_hex"]]
                if got_bytes != exp_data:
                    raise AssertionError(f"[{label}] data {got_bytes} != expected {exp_data}")

            results.append(
                {
                    "label": label,
                    "protocol": "i2c",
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
        C.decode_soft_reset(_xfer(ser_a, C.encode_soft_reset(True), 3))

    _release_lane_link((port_b, port_a), baud)
    return results


def regrade_twoboard_traces(trace_dir: Path, protocol: str = "all") -> List[Dict[str, Any]]:
    """Offline regrade of saved two-board `I2C` and `SWD` `lane_link` RLE traces."""
    rows: List[Dict[str, Any]] = []
    if protocol in ("all", "i2c"):
        for label, req, exp_data, exp_status in fpga_txn.DEFAULT_TWOBOARD_SUITE:
            doc = json.loads((trace_dir / f"{label}.json").read_text(encoding="utf-8"))
            records = [runner.RleRecord(*row) for row in doc["rle"]]
            reply = fpga_txn.extract_lanelink_strobed_reply(records)
            decoded = fpga_txn.decode_host_txn_outcome("i2c", req.read, reply)
            wf = fpga_txn.grade_lanelink_i2c_waveform(records)
            verify_lanelink_i2c_wire_vs_strobes(label, req, decoded, wf)
            got_status = int(decoded["status"], 16)
            if got_status != exp_status:
                raise AssertionError(f"[{label}] status 0x{got_status:02x} != expected 0x{exp_status:02x}")
            if exp_data is not None and [int(x, 16) for x in decoded["data_hex"]] != exp_data:
                raise AssertionError(f"[{label}] data mismatch: {decoded['data_hex']} != {exp_data}")
            rows.append(
                {
                    "label": label,
                    "protocol": "i2c",
                    "mode": "twoboard_lanelink_trace_regrade",
                    "board_b_target_hex": "firmware/build/i2c_target.hex",
                    "request": doc["request"],
                    "image_words": doc["image_words"],
                    "image_sha256": doc["image_sha256"],
                    "pm_crc": doc["hw_crc"],
                    "rle_records": len(records),
                    "decoded": decoded,
                    "waveform_grade": wf,
                }
            )
    if protocol in ("all", "swd"):
        for label, req, exp_word, exp_status in DEFAULT_TWOBOARD_SWD_SUITE:
            doc = json.loads((trace_dir / f"{label}.json").read_text(encoding="utf-8"))
            records = [runner.RleRecord(*row) for row in doc["rle"]]
            reply = fpga_txn.extract_lanelink_strobed_reply(records)
            expect_slots = host_txn.SWD_READ_SLOTS if req.op == "read" else 0
            decoded = fpga_txn.decode_host_txn_outcome("swd", expect_slots, reply)
            wf = grade_lanelink_swd_waveform(records, req=req, decoded=decoded)
            got_status = int(decoded["status"], 16)
            if got_status != exp_status:
                raise AssertionError(f"[{label}] status 0x{got_status:02x} != expected 0x{exp_status:02x}")
            if exp_word is not None and int(decoded.get("word", "-1"), 16) != exp_word:
                raise AssertionError(f"[{label}] word {decoded.get('word')} != 0x{exp_word:08x}")
            rows.append(
                {
                    "label": label,
                    "protocol": "swd",
                    "mode": "twoboard_lanelink_trace_regrade",
                    "probe_image_name": doc["probe_image_name"],
                    "probe_swclk_hz": doc["probe_swclk_hz"],
                    "stands_for_stock_swd_probe_speed": False,
                    "transport_disclosure": doc["transport_disclosure"],
                    "board_b_target_hex": "firmware/build/swd_target.hex",
                    "request": doc["request"],
                    "image_words": doc["image_words"],
                    "image_sha256": doc["image_sha256"],
                    "pm_crc": doc["hw_crc"],
                    "rle_records": len(records),
                    "decoded": decoded,
                    "waveform_grade": wf,
                }
            )
    return rows


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--sim-twoboard", action="store_true", help="rehearse two-board lane_link suite in 4-state Icarus Verilog")
    mode.add_argument("--port-a", metavar="PORT_A", help="Board A serial port (requires --port-b)")
    mode.add_argument("--regrade-traces", type=Path, metavar="DIR", help="offline regrade saved two-board RLE trace JSONs")
    ap.add_argument("--port-b", metavar="PORT_B", help="Board B serial port")
    ap.add_argument(
        "--protocol",
        choices=("all", "i2c", "swd"),
        default="all",
        help="run two-board I2C first then SWD ('all', default), or 'i2c' / 'swd' alone",
    )
    ap.add_argument("--baud", type=int, default=runner.DEFAULT_BAUD)
    ap.add_argument("--ssh-config", metavar="PATH", help="optional OpenSSH -F config file for ssh:// ports")
    ap.add_argument("--save-traces", type=Path, metavar="DIR", help="save raw two-board I2C & SWD RLE trace JSONs to DIR")
    ap.add_argument("--out", type=Path, help="optional JSON report output path")
    args = ap.parse_args(argv)

    if args.ssh_config:
        import icepi_ssh  # noqa: E402

        icepi_ssh.SSH_OPTIONS = ["-F", args.ssh_config, *icepi_ssh.SSH_OPTIONS]

    if args.port_a and not args.port_b:
        ap.error("--port-a requires --port-b")

    rows: List[Dict[str, Any]] = []
    if args.regrade_traces is not None:
        rows = regrade_twoboard_traces(args.regrade_traces, protocol=args.protocol)
        platform = "fpga_twoboard_trace_regrade"
    else:
        if args.protocol in ("all", "i2c"):
            i2c_rows = (
                fpga_txn.run_twoboard_lanelink_sim()
                if args.sim_twoboard
                else run_twoboard_i2c_lanelink_hardware(
                    args.port_a, args.port_b, baud=args.baud, save_traces=args.save_traces
                )
            )
            for r in i2c_rows:
                r.setdefault("protocol", "i2c")
            rows.extend(i2c_rows)

        if args.protocol in ("all", "swd"):
            swd_rows = (
                run_twoboard_swd_lanelink_sim()
                if args.sim_twoboard
                else run_twoboard_swd_lanelink_hardware(
                    args.port_a, args.port_b, baud=args.baud, save_traces=args.save_traces
                )
            )
            rows.extend(swd_rows)
        platform = "fpga_twoboard_rtl_sim" if args.sim_twoboard else "fpga_twoboard"

    report = {
        "schema": "icepi-zero-twoboard-host-txn-report/1",
        "platform": platform,
        "is_silicon": False,
        "clock_hz": 50_000_000,
        "execution_order": ["i2c", "swd"] if args.protocol == "all" else [args.protocol],
        "swd_lanelink_probe": {
            "image_name": SWD_LANELINK_IMAGE_NAME,
            "swclk_hz": SWD_LANELINK_SWCLK_HZ,
            "clocks_per_bit": SWD_LANELINK_BIT_CLKS,
            "half_period_clocks": SWD_LANELINK_HALF_CLKS,
            "stands_for_stock_swd_probe_speed": False,
            "disclosure": SWD_LANELINK_DISCLOSURE,
        },
        "transactions_run": len(rows),
        "results": rows,
    }
    for r in rows:
        dec = r["decoded"]
        extra = f" word={dec['word']}" if "word" in dec else (f" data={dec['data_hex']}" if dec["data_hex"] else "")
        probe_tag = f" [{r['probe_image_name']} @ {r['probe_swclk_hz']} Hz]" if "probe_image_name" in r else ""
        print(
            f"[OK] {r['label']:32s}{probe_tag} req={r['request']!r} -> "
            f"status={dec['status']} ({dec['status_name']}){extra}"
        )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
