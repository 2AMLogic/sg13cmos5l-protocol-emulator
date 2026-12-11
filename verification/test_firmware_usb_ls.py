"""DUT-facing Low-Speed USB 1.1 transmitter firmware bench (DR 0015 P1 + P2).

The claim: the committed program `firmware/asm/usb_ls_tx.asm` (image
`firmware/build/usb_ls_tx.hex`), loaded over the real serial load-phase pins
onto the real top (`tt_um_2amlogic_protocol_emulator`) and executed by the
frozen ISA core, transmits a Low-Speed USB 1.1 two-packet control `SETUP`
transaction on `USB_DP = uo_out[0]` and `USB_DM = uo_out[1]` at a
deterministic, zero-jitter **33 core cycles per bit** (`1.51515 Mbit/s` =
`+1.0101%` at the nominal 50 MHz target clock, inside USB 1.1 section 7.1.11's
`+-1.50%` Low-Speed data-rate tolerance), exercising both DR 0015 primitives
end-to-end:

- **P1 (`CRC_*`, indices `0x10..0x15`)**: computes live **CRC-5/USB** (`0x0E`)
  over the 11 unstuffed `ADDR`/`ENDP` bits of the `SETUP` token packet and live
  **CRC-16/USB** (`0xFBF4`, wire bytes `F4 FB`) over the 64 unstuffed bits of
  the 8-byte `DATA0` Setup payload (`80 06 FF 01 00 00 12 00`).
- **P2 (`LINE_*`, indices `0x16..0x19`)**: applies NRZI zero-toggles coding
  with Low-Speed idle `J` (`D- = 1, D+ = 0`, `uo_out = 0x02`) and live 6-ones
  bit-stuffing (`LINE_STUF` inserts 1 stuffed `0` inside the `SETUP` token and
  2 stuffed `0`s inside the `DATA0` packet -- one mid-payload on `0xFF` and one
  across the CRC-16 bytes `F4 FB`, plus the USB 1.1 section 7.1.9 trailing
  stuffed `0` right before `SE0` when a CRC ends with six consecutive `1`s).

What is measured, and in what units
-----------------------------------
**Cycles.** The bit period is asserted in core clock cycles (`33` cycles/bit on
every unstuffed, byte-reload, and stuffed-zero path; `66` cycles for each 2-bit
`SE0` EOP; `165` cycles = `5` bit times for initial and inter-packet idle `J`).
Any Mbit/s or ns figure is arithmetic at target-spec row 4's **target** 50 MHz
clock (`20 ns`), which is unconfirmed on the klt STA leg
(`verification/records/sta-corner-sweep/`).

Every waveform captured at `uo_out` is graded by the **independent** reference
model `verification/reference_models/usb_ls.py` (written from USB 1.1 Chapters
7 and 8 alone), and seven mutated firmware programs are executed on the real
RTL to verify that the independent model rejects wrong CRC-5, wrong CRC-16,
suppressed bit-stuffing, corrupted PID complement, out-of-spec bit rate,
truncated `SE0` EOP, and illegal `SE1` glitches.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Tuple

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer

try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))

try:
    from firmware_artifacts import parse_cycle_sections as _parse_sections, parse_hex_image
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from firmware_artifacts import parse_cycle_sections as _parse_sections, parse_hex_image

sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import asm  # noqa: E402

from reference_models.usb_ls import UsbLsReceiver  # noqa: E402
from test_protocol_emulator import load_program  # noqa: E402

CLK_PERIOD_NS = 20
BIT_CYCLES = 33
TABLE_ADDR = 229  # 0xE5: start of host-replaceable `packet_table` in usb_ls_tx.asm

#: USB_DP (D+) and USB_DM (D-) on uo_out[0] and uo_out[1] (DR 0010 `usb_ls_tx` phase).
DP_PIN, DP_BIT = "uo_out", 0
DM_PIN, DM_BIT = "uo_out", 1

SRC = REPO_ROOT / "firmware" / "asm" / "usb_ls_tx.asm"
HEX = REPO_ROOT / "firmware" / "build" / "usb_ls_tx.hex"
CYCLES = REPO_ROOT / "firmware" / "build" / "usb_ls_tx.cycles.txt"

EXPECTED_WORDS = 247
#: Documented lint warnings: `asm.py` resets control-space taint to unknown at
#: every loop/branch label, so `RCTL LINE_STUF` and `RCTL PM_DATA_HI` branches
#: emit 14 conservative warnings even though `usb_ls_tx.asm` executes zero `IN`
#: instructions and every branch path is padded to exactly 33 cycles.
EXPECTED_WARNING_COUNT = 14

EXPECTED_SETUP_ADDR = 0x3F
EXPECTED_SETUP_ENDP = 0x0
EXPECTED_SETUP_CRC5 = 0x0E
EXPECTED_SETUP_PAYLOAD = bytes([0x80, 0x06, 0xFF, 0x01, 0x00, 0x00, 0x12, 0x00])
EXPECTED_DATA0_CRC16 = 0xFBF4


async def capture_usb_run(
    dut,
    words: List[int],
    max_cycles: int = 5600,
) -> Tuple[List[Tuple[int, int, int]], List[int]]:
    """Load `words` over the real serial load pins and sample `uo_out` every cycle."""
    assert len(words) <= 256, f"program ({len(words)} words) exceeds 256-word memory"
    await load_program(dut, words)

    samples: List[Tuple[int, int, int]] = []
    uo_trace: List[int] = []
    for cyc in range(max_cycles):
        await RisingEdge(dut.clk)
        await ReadOnly()
        uo = int(dut.uo_out.value)
        uio_oe = int(dut.uio_oe.value)
        assert uio_oe == 0x00, f"cycle {cyc}: usb_ls_tx enabled uio_oe=0x{uio_oe:02X}"
        assert (uo >> 2) == 0, f"cycle {cyc}: upper uo_out[7:2] nonzero in 0x{uo:02X}"
        dp = (uo >> DP_BIT) & 1
        dm = (uo >> DM_BIT) & 1
        samples.append((cyc, dp, dm))
        uo_trace.append(uo)
        await Timer(1, unit="ns")
    return samples, uo_trace


def transition_edges(uo_trace: List[int]) -> List[Tuple[int, int]]:
    """Return `[(cycle, uo_out), ...]` whenever `uo_out` changes value."""
    edges: List[Tuple[int, int]] = []
    prev = None
    for cyc, uo in enumerate(uo_trace):
        if uo != prev:
            edges.append((cyc, uo))
            prev = uo
    return edges


@cocotb.test()
async def test_committed_image_is_fresh(dut):
    """Committed `.hex` and `.cycles.txt` match `usb_ls_tx.asm`, fit <= 256 words,
    and carry the documented static 33-cycle section budgets."""
    program = asm.assemble_file(SRC)
    drift = asm.check_against(program, HEX.parent)
    assert not drift, f"committed firmware/build/usb_ls_tx.* drifted: {drift}"
    assert len(program.instructions) == EXPECTED_WORDS
    assert len(program.instructions) <= 256
    assert len(program.warnings) == EXPECTED_WARNING_COUNT, (
        f"expected {EXPECTED_WARNING_COUNT} documented warnings, got "
        f"{len(program.warnings)}: {program.warnings}"
    )
    # Zero pin reads (`IN`) anywhere in the transmitter image.
    assert not any(ins.mnemonic == "IN" for ins in program.instructions), (
        "usb_ls_tx.asm must not read any input port"
    )

    sections = _parse_sections(CYCLES.read_text(encoding="utf-8"))
    for name, want in (
        ("usb_tok_hdr_stuf", BIT_CYCLES),
        ("usb_tok_data_stuf", BIT_CYCLES),
        ("usb_data_pay_stuf", BIT_CYCLES),
        ("usb_tok_hdr_bit", BIT_CYCLES - 6),
        ("usb_tok_data_bit", BIT_CYCLES - 6),
        ("usb_data_pay_bit", BIT_CYCLES - 6),
        ("usb_data_pay_reload", BIT_CYCLES - 11),
    ):
        assert name in sections, f"cycle report missing section {name!r}"
        _s, _e, got, branches = sections[name]
        assert got == want, f"section {name}: got {got} cycles, want {want}"
        assert branches == "true"
    dut._log.info(
        f"usb_ls_tx.asm verified fresh: {len(program.instructions)} words, "
        f"{len(program.warnings)} documented warnings"
    )


@cocotb.test()
async def test_usb_ls_setup_and_data0_transaction(dut):
    """Committed image on the real RTL: SETUP(ADDR=0x3F, ENDP=0) + DATA0(8-byte
    GET_DESCRIPTOR with 0xFF) decode cleanly with live P1 CRC-5/CRC-16, live P2
    NRZI + bit-stuffing, 66-cycle SE0 EOPs, and zero jitter on the 33-cycle grid."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    words = parse_hex_image(HEX)
    samples, uo_trace = await capture_usb_run(dut, words, max_cycles=5100)

    rx = UsbLsReceiver()
    res = rx.decode(samples)
    assert res.violations == [], f"independent USB LS model flagged violations: {res.violations}"
    assert len(res.packets) == 2, f"expected 2 packets (SETUP + DATA0), got {len(res.packets)}"

    tok, dat = res.packets
    assert (tok.pid, tok.pid_name) == (0x2D, "SETUP"), tok
    assert (tok.addr, tok.endp) == (EXPECTED_SETUP_ADDR, EXPECTED_SETUP_ENDP), tok
    assert tok.crc == EXPECTED_SETUP_CRC5 and tok.crc_ok is True, tok
    assert tok.stuffed_bit_indices == [22], f"expected 1 stuff bit in SETUP token, got {tok.stuffed_bit_indices}"
    assert tok.wire_bit_count == 33
    assert tok.se0_duration == 2 * BIT_CYCLES
    assert tok.post_eop_j_duration == 5 * BIT_CYCLES

    assert (dat.pid, dat.pid_name) == (0xC3, "DATA0"), dat
    assert dat.data == EXPECTED_SETUP_PAYLOAD, dat
    assert dat.crc == EXPECTED_DATA0_CRC16 and dat.crc_ok is True, dat
    assert dat.stuffed_bit_indices == [38, 91], (
        f"expected 2 stuff bits in DATA0 (payload 0xFF + CRC-16), got {dat.stuffed_bit_indices}"
    )
    assert dat.wire_bit_count == 98
    assert dat.se0_duration == 2 * BIT_CYCLES
    assert dat.post_eop_j_duration >= 3 * BIT_CYCLES

    # Exact 33-cycle zero-jitter grid check across EVERY post-boot pin transition!
    edges = transition_edges(uo_trace)
    assert len(edges) > 80
    # Edge 0 is reset SE0 (0x00); edge 1 is initial idle J (0x02) at run-entry + 2.
    assert edges[1][1] == 0x02, f"expected Low-Speed idle J (0x02) first, got {edges[1]}"
    for idx in range(1, len(edges) - 1):
        c0, v0 = edges[idx]
        c1, _v1 = edges[idx + 1]
        dt = c1 - c0
        assert dt % BIT_CYCLES == 0, (
            f"pin transition {idx} (val=0x{v0:02X}, cycles {c0}..{c1}, dt={dt}) "
            f"is off the {BIT_CYCLES}-cycle bit grid"
        )
    assert uo_trace[-1] == 0x02, "bus must hold Low-Speed idle J (0x02) at HALT"
    dut._log.info(
        f"SETUP(addr=0x{tok.addr:02X}, endp={tok.endp}, crc5=0x{tok.crc:02X}, "
        f"stuffed={tok.stuffed_bit_indices}) + DATA0(len={len(dat.data)}, "
        f"crc16=0x{dat.crc:04X}, stuffed={dat.stuffed_bit_indices}) verified at "
        f"exact {BIT_CYCLES} cycles/bit ({dat.rate_error_pct:+.4f}% vs 1.50 Mb/s)"
    )


@cocotb.test()
async def test_usb_ls_table_override_trailing_stuff_and_zlp(dut):
    """Host-replaceable table check on the real RTL: OUT(ADDR=0x01, ENDP=0x9)
    whose CRC-5=0x1F completes six consecutive 1s on the final CRC bit (requiring
    USB 1.1 section 7.1.9's trailing stuffed 0 right before SE0) followed by a
    0-byte DATA1 Zero-Length Packet (CRC-16=0x0000)."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    base_words = parse_hex_image(HEX)
    assert len(base_words) == EXPECTED_WORDS
    # OUT PID = 0xE1; ADDR = 0x01, ENDP = 0x9 -> lo = ((9 & 1) << 7) | 0x01 = 0x81, hi = 9 >> 1 = 0x04
    override_table = [
        0x1080, 0x10E1, 0x0000,  # Token SYNC + OUT PID + sentinel
        0x1081, 0x1004, 0x0000,  # ADDR=1, ENDP=9 + sentinel -> CRC-5 = 0x1F (trailing stuff!)
        0x1080, 0x104B, 0x0000,  # DATA1 SYNC + DATA1 PID (0x4B) + sentinel
        0x0000,                  # 0-byte ZLP payload sentinel -> CRC-16 = 0x0000
    ]
    words = base_words[:TABLE_ADDR] + override_table
    samples, uo_trace = await capture_usb_run(dut, words, max_cycles=2900)

    res = UsbLsReceiver().decode(samples)
    assert res.violations == [], f"trailing-stuff / ZLP run had violations: {res.violations}"
    assert len(res.packets) == 2

    tok, zlp = res.packets
    assert (tok.pid, tok.pid_name, tok.addr, tok.endp, tok.crc, tok.crc_ok) == (
        0xE1, "OUT", 0x01, 0x9, 0x1F, True
    ), tok
    assert tok.stuffed_bit_indices == [32], (
        f"expected trailing stuff bit at wire index 32 before EOP, got {tok.stuffed_bit_indices}"
    )
    assert (zlp.pid, zlp.pid_name, zlp.data, zlp.crc, zlp.crc_ok) == (
        0x4B, "DATA1", b"", 0x0000, True
    ), zlp

    edges = transition_edges(uo_trace)
    for idx in range(1, len(edges) - 1):
        dt = edges[idx + 1][0] - edges[idx][0]
        assert dt % BIT_CYCLES == 0, f"edge span {idx} dt={dt} off 33-cycle grid"
    dut._log.info("trailing stuffed-0 before SE0 and 0-byte DATA1 ZLP verified on RTL")


@cocotb.test()
async def test_usb_ls_firmware_negative_controls_on_rtl(dut):
    """Seven mutated firmware images executed on the real RTL; the independent
    `UsbLsReceiver` must reject every single mutant for its exact violation."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    src_text = SRC.read_text(encoding="utf-8")
    rx = UsbLsReceiver()

    mutants = [
        (
            "wrong_crc5_poly",
            "        LDI   R0, 0x14          ; reflected 5-bit poly 0x05 -> 0b10100 = 0x14",
            "        LDI   R0, 0x15          ; MUTANT: wrong CRC-5 polynomial",
            {"crc5"},
        ),
        (
            "wrong_crc16_poly",
            "        LDI   R0, 0xA0          ; high byte",
            "        LDI   R0, 0xA1          ; MUTANT: wrong CRC-16 polynomial",
            {"crc16"},
        ),
        (
            "suppressed_bit_stuffing",
            "        LDI   R0, 0x65          ; P2: reset run count, NRZI toggle-on-0, stuff-6, lvl=0 (J)",
            "        LDI   R0, 0x61          ; MUTANT: bit-stuffing disabled ([3:2]=00) on 0xFF payload",
            {"stuff"},
        ),
        (
            "corrupted_pid_complement",
            "        LDI   R0, 0x2D          ; Token PID: SETUP (0xD, ~0xD = 0x2 -> 0x2D)",
            "        LDI   R0, 0x3D          ; MUTANT: corrupted PID high-nibble complement",
            {"pid"},
        ),
        (
            "fast_32_cycle_bit_rate_plus_4pct",
            "        WAIT  20                ; s11..s31 (21 cycles)\n        JMP   data_pay_loop",
            "        WAIT  19                ; MUTANT: 32 cycles/bit (+4.17%, outside +-1.5%)\n        JMP   data_pay_loop",
            {"bit-timing", "bit-rate"},
        ),
        (
            "truncated_se0_eop",
            "tok_eop_se0:\n        OUT   UO_OUT, R1        ; s35 (= s2 + 33) EOP SE0 begins (66 cycles = 2 bit times)\n        WAIT  63",
            "tok_eop_se0:\n        OUT   UO_OUT, R1\n        WAIT  30",
            {"eop"},
        ),
        (
            "illegal_se1_glitch",
            "        LDI   R1, 0x02          ; 1 cycle: Low-Speed J (D- = 1, D+ = 0)\n        OUT   UO_OUT, R1        ; cycle 66: EOP J begins, followed by inter-packet idle J",
            "        LDI   R1, 0x03          ; MUTANT: illegal SE1 (D-=1, D+=1)\n        OUT   UO_OUT, R1",
            {"se1"},
        ),
    ]

    for name, target, replacement, expected_kinds in mutants:
        assert target in src_text, f"mutant {name}: anchor missing from usb_ls_tx.asm"
        mut_src = src_text.replace(target, replacement, 1)
        mut_prog = asm.assemble_text(mut_src, source_name=f"<mutant:{name}>")
        samples, _uo = await capture_usb_run(dut, mut_prog.words, max_cycles=5100)
        res = rx.decode(samples)
        got_kinds = {v.kind for v in res.violations}
        assert got_kinds & expected_kinds, (
            f"mutant {name} was NOT rejected with {expected_kinds}; got violations={res.violations}"
        )
        dut._log.info(f"negative control {name!r} rejected on RTL as expected: {sorted(got_kinds)}")
