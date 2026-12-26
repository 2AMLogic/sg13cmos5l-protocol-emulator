"""DUT-facing DMX512 receiver firmware bench (issue #906, epic #888 Phase 2).

The claim: the committed program `firmware/asm/dmx512_rx.asm` (image
`firmware/build/dmx512_rx.hex`, <= 256 words, zero `HALT` instructions so it
runs forever), loaded over the real serial load-phase pins onto the real top
(`tt_um_2amlogic_protocol_emulator`) and executed by the frozen DR 0017 ISA
core, receives 250 kbaud 8N2 (`200` core cycles/bit) DMX512 packets on
`RX = ui_in[1]` (DR 0010's `dmx512_rx` phase, sharing the UART/Modbus RS-485
receive pad and leaving `uio[0..3]` free for SPI flash):

  1. Synchronises on a DMX512 BREAK strictly longer than the `1,800`-cycle
     longest legal `0x00` data low (`250 x 12 = 3,000` cycles nominal,
     rejecting any low `<= 2,988` cycles and accepting every low `>= 3,004`
     cycles, well within the `4,400`-cycle / `88 us` receiver recognition
     limit), then arms start-code detection within `6` cycles of the BREAK
     rising edge (well inside the `400`-cycle / `8 us` minimum MAB).
  2. Samples each 8N2 slot at `+99` cycles (start bit), `+299..+1,699` cycles
     (`D0..D7` at exact `200`-cycle spacing), `+1,899` cycles (stop bit 1),
     and `+2,096` cycles (stop bit 2) from the start-edge-detecting `IN`.
  3. Checks the `0x00` dimmer start code (any non-zero start code publishes
     nothing and hunts the next BREAK), verifies both stop bits read high
     before publishing each channel (so truncated `< 3`-channel packets that
     run into the next BREAK never report the BREAK as channel data and still
     recognise that new BREAK), and publishes channels `1..3` in slot order on
     `uo_out[7:0]` (`dmx512_rx_result`), qualified by 2-cycle pre-settled data
     setup and 2-cycle active-high one-hot push-pull strobes on `uio[5..7]`
     (`CH1_STB = uio[5]`, `CH2_STB = uio[6]`, `CH3_STB = uio[7]`; `UIO_DIR =
     0xE0`, `UIO_OD = 0x00`).
  4. Starts safely in the middle of traffic, ignores channels `4..512`,
     decodes the committed `dmx512_tx.hex` universe stream (`0x00, 0x05, 0x0A`
     across successive 512-slot universes), leaves zero pins driven (`uio_oe ==
     0x00`, `uo_out == 0x00`) when stopped mid-packet or mid-strobe under
     DR 0027 or chip `rst_n`, and fails under deliberately broken firmware
     mutants (a BREAK threshold lowered below a `1,800`-cycle `0x00` data low,
     and a bypassed `0x00` start-code check).

All microsecond and baud figures are arithmetic at target-spec row 4's
unconfirmed 50 MHz nominal clock (`CLK_PERIOD_NS = 20` ns); the graded claims
are cycle counts.
"""

from __future__ import annotations

import math
import re
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, First, ReadOnly, RisingEdge, Timer, ValueChange
from cocotb.utils import get_sim_time

from reference_models.dmx512 import (
    BIT_PERIOD_NS,
    BREAK_MIN_NS,
    MAB_MIN_NS,
    MAX_SLOT_DRIFT_PCT,
    Dmx512Receiver,
    encode_one_stop_slot,
    encode_packet,
)
from reference_models.isa import Machine, PORT_UI_IN, PORT_UIO_OUT, PORT_UO_OUT
from reference_models.waveform import Signal

try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))

try:
    from firmware_artifacts import parse_cycle_sections, parse_hex_image
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from firmware_artifacts import parse_cycle_sections, parse_hex_image

sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import asm  # noqa: E402

from test_firmware_uart import capture_pin_bits  # noqa: E402
from test_protocol_emulator import load_program  # noqa: E402

#: Nominal 50 MHz simulation clock (20 ns/cycle).
CLK_PERIOD_NS = 20
BIT_PERIOD_CYCLES = 200
MODEL_PERIOD_NS = float(BIT_PERIOD_CYCLES * CLK_PERIOD_NS)

#: DR 0010 `dmx512_rx` pin assignments (checked by `check_protocol_pin_roles.py`).
RX_PIN, RX_BIT = "ui_in", 1
CH1_STB_BIT, CH2_STB_BIT, CH3_STB_BIT = 5, 6, 7

CH1_STB_MASK = 1 << CH1_STB_BIT
CH2_STB_MASK = 1 << CH2_STB_BIT
CH3_STB_MASK = 1 << CH3_STB_BIT
ALL_STB_MASK = CH1_STB_MASK | CH2_STB_MASK | CH3_STB_MASK
STB_TO_CH = {CH1_STB_MASK: 1, CH2_STB_MASK: 2, CH3_STB_MASK: 3}

#: Chosen BREAK qualification window: 250 passes x 12 cycles = 3,000 cycles
#: nominal (60.0 us at 50 MHz): strictly above the 1,800-cycle 0x00 data low
#: (+1,890 cycles at +5% slow sender) and <= 4,400-cycle (88.0 us) BREAK limit.
BREAK_POLL_CYCLES = 12
BREAK_POLL_PASSES = 250
BREAK_THRESHOLD_NOMINAL_CYCLES = BREAK_POLL_CYCLES * BREAK_POLL_PASSES
BREAK_REJECT_MAX_CYCLES = (BREAK_POLL_PASSES - 1) * BREAK_POLL_CYCLES
BREAK_ACCEPT_MIN_CYCLES = BREAK_THRESHOLD_NOMINAL_CYCLES + 4

#: Exact stepped offsets from a slot's start-edge-detecting `IN` to its bit
#: samples and publication writes.
START_SAMPLE_OFFSET = 99
DATA_SAMPLE_OFFSETS = tuple(299 + 200 * k for k in range(8))
STOP1_SAMPLE_OFFSET = 1899
STOP2_SAMPLE_OFFSET = 2096
UO_PUBLISH_OFFSET = 2099
STB_RISE_OFFSET = 2101
STB_FALL_OFFSET = 2103

SRC = REPO_ROOT / "firmware" / "asm" / "dmx512_rx.asm"
HEX = REPO_ROOT / "firmware" / "build" / "dmx512_rx.hex"
CYCLES = REPO_ROOT / "firmware" / "build" / "dmx512_rx.cycles.txt"
TX_HEX = REPO_ROOT / "firmware" / "build" / "dmx512_tx.hex"


def start_clock(dut) -> None:
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())


def set_rx(dut, level: int) -> None:
    cur = int(dut.ui_in.value)
    dut.ui_in.value = (cur & ~(1 << RX_BIT)) | ((level & 1) << RX_BIT)


async def drive_line(dut, line: Signal, base_ns: float) -> None:
    """Drive `line` onto `ui_in[RX_BIT]` at picosecond-accurate offsets."""
    set_rx(dut, line.initial)
    for t, v in line.transitions:
        target_ps = round((base_ns + t) * 1000)
        now_ps = round(float(get_sim_time("ps")))
        if target_ps > now_ps:
            await Timer(target_ps - now_ps, unit="ps")
        set_rx(dut, v)


async def capture_strobed_channels(
    dut, base_ns: float, end_ns: float
) -> list[tuple[int, int, int, int]]:
    """Monitor `uo_out`, `uio_out`, and `uio_oe` across `[base_ns, end_ns)`.

    Asserts on every transition in run phase:
      - `uio_oe` never enables any pin outside `uio[7:5]` (`0xE0`),
      - the active driven strobe mask `uio_out & uio_oe` is always `0` or
        one-hot (`0x20`, `0x40`, `0x80`),
      - `uo_out` is pre-settled before each strobe rises and held steady for
        the entire active-high strobe pulse,
      - each strobe pulse lasts at least 2 clock cycles.

    Returns `[(rise_cycle, channel_1based, byte_value, pulse_cycles), ...]`.
    """
    events: list[tuple[int, int, int, int]] = []
    active_stb = 0
    active_uo = 0
    rise_cyc = 0
    last_uo_change_cyc = -10
    last_uo = int(dut.uo_out.value)

    while True:
        now_ns = float(get_sim_time("ns"))
        remaining_ns = end_ns - now_ns
        if remaining_ns <= 0:
            break
        await First(
            ValueChange(dut.uo_out),
            ValueChange(dut.uio_out),
            ValueChange(dut.uio_oe),
            Timer(round(remaining_ns * 1000), unit="ps"),
        )
        await ReadOnly()
        t_ns = float(get_sim_time("ns"))
        uo = int(dut.uo_out.value)
        uio_out = int(dut.uio_out.value)
        uio_oe = int(dut.uio_oe.value)
        await Timer(1, unit="ps")
        if t_ns >= end_ns:
            break

        cyc = int(round((t_ns - base_ns) / CLK_PERIOD_NS))
        assert (uio_oe & ~ALL_STB_MASK) == 0, (
            f"dmx512_rx enabled non-strobe uio pin(s): uio_oe=0x{uio_oe:02X} at cycle {cyc}"
        )
        stb = uio_out & uio_oe
        assert stb in (0, CH1_STB_MASK, CH2_STB_MASK, CH3_STB_MASK), (
            f"non-one-hot strobe mask 0x{stb:02X} at cycle {cyc}"
        )

        if uo != last_uo:
            assert active_stb == 0, (
                f"uo_out changed 0x{last_uo:02X}->0x{uo:02X} while strobe "
                f"0x{active_stb:02X} was high at cycle {cyc}"
            )
            last_uo = uo
            last_uo_change_cyc = cyc

        if stb != active_stb:
            if active_stb != 0:
                assert stb == 0, (
                    f"back-to-back strobe transition 0x{active_stb:02X}->0x{stb:02X} "
                    f"without return-to-zero at cycle {cyc}"
                )
                width = cyc - rise_cyc
                assert width == 2, (
                    f"channel {STB_TO_CH[active_stb]} strobe width was {width} cycles, expected 2"
                )
                events.append((rise_cyc, STB_TO_CH[active_stb], active_uo, width))
                active_stb = 0
            else:
                # Must have pre-settled uo_out before raising strobe (except when
                # the new byte happens to equal the previous value already on uo_out).
                assert cyc > last_uo_change_cyc, (
                    f"strobe 0x{stb:02X} rose on same cycle ({cyc}) as uo_out change"
                )
                active_stb = stb
                active_uo = uo
                rise_cyc = cyc

    assert active_stb == 0, f"capture ended mid-strobe 0x{active_stb:02X}"
    return events


async def run_rx_stream(
    dut, line: Signal, tail_cycles: int = 800, words: list[int] | None = None
) -> list[tuple[int, int]]:
    """Load `words` (default committed `dmx512_rx.hex`), drive `line`, and
    return `[(channel_1based, byte_value), ...]` published across the stream."""
    if words is None:
        words = parse_hex_image(HEX)
    assert len(words) <= 256, f"image exceeds 256 words ({len(words)})"
    await load_program(dut, words)
    set_rx(dut, line.initial)
    base_ns = float(get_sim_time("ns"))
    last_t_ns = line.transitions[-1][0] if line.transitions else 0.0
    end_ns = base_ns + last_t_ns + tail_cycles * CLK_PERIOD_NS
    cocotb.start_soon(drive_line(dut, line, base_ns))
    raw = await capture_strobed_channels(dut, base_ns, end_ns)
    return [(ch, val) for (_cyc, ch, val, _w) in raw]


def append_raw_slots(line: Signal, bytes_list: list[int], t0: float, period_ns: float = MODEL_PERIOD_NS) -> float:
    """Append raw 8N2 slots with NO preceding BREAK (simulating mid-packet startup)."""
    t = float(t0)
    for data in bytes_list:
        line.add(t, 0)
        t += period_ns
        for k in range(8):
            line.add(t, (data >> k) & 1)
            t += period_ns
        line.add(t, 1)
        t += 2.0 * period_ns
    return t


def grade_packet_with_reference_model(
    start_code: int,
    channels: list[int],
    *,
    period_ns: float = MODEL_PERIOD_NS,
    break_ns: float = BREAK_MIN_NS,
    mab_ns: float = MAB_MIN_NS,
) -> None:
    """Verify a legal stimulus packet directly with the independent
    `Dmx512Receiver` reference model before asking the DUT to decode it."""
    probe = Signal(1, name="model_probe")
    t_end = encode_packet(
        start_code,
        channels,
        period_ns=period_ns,
        break_ns=break_ns,
        mab_ns=mab_ns,
        line=probe,
        t0=4_000.0,
    )
    # Add a trailing rising/idle mark boundary so ends_clean is True.
    probe.add(t_end + 4_000.0, 1)
    dec = Dmx512Receiver(period_ns=BIT_PERIOD_NS).decode(probe)
    assert dec.ends_clean and not dec.violations, (
        f"stimulus packet failed independent Dmx512Receiver check: {dec.violations}"
    )
    assert len(dec.packets) == 1
    pkt = dec.packets[0]
    assert [s.data for s in pkt.slots] == [start_code] + list(channels)
    for s in pkt.slots:
        assert Dmx512Receiver.check_slot(s, MAX_SLOT_DRIFT_PCT), f"slot out of drift bounds: {s}"


#: Clocks from raising `ui_in[4]` to the DR 0027 stop clearing Engine 1's pins,
#: chosen so that the pins clear one clock after CH1_STB rises.
STOP_REQUEST_LEAD_CYCLES = 3


#: Packet start for the mid-strobe stop, which fixes the slot's phase against
#: the supervisor's 3-instruction poll loop.
STOP_PACKET_T0_NS = 2080.0


def _append_break(line: Signal, t0: float) -> float:
    """Append a minimum BREAK + MAB with no slots; return the next slot's start."""
    line.add(t0, 0)
    line.add(t0 + BREAK_MIN_NS, 1)
    return t0 + BREAK_MIN_NS + MAB_MIN_NS


def _step_isa_slot_offsets(words: list[int], program: asm.Program) -> None:
    """Step `reference_models.isa.Machine` over one 3-channel DMX512 packet and
    verify exact cycle offsets of start/data/stop samples and strobed writes."""
    line = Signal(1, name="isa_probe")
    t_end = encode_packet(0x00, [0xA5, 0x3C, 0x00], period_ns=MODEL_PERIOD_NS, line=line, t0=8_000.0)
    total_edges = int(t_end / CLK_PERIOD_NS) + 400

    # Identify the 4 slot `wait_start` entry IN PCs (each followed by AND; BNZ self).
    ins = program.instructions
    wait_start_pcs = {
        ins[i].addr
        for i in range(len(ins) - 2)
        if ins[i].mnemonic == "IN"
        and ins[i + 1].mnemonic == "AND"
        and ins[i + 2].mnemonic == "BNZ"
        and (ins[i + 2].word & 0xFF) == ins[i].addr
    }
    assert len(wait_start_pcs) == 4, f"expected 4 slot wait_start IN PCs, got {wait_start_pcs}"

    m = Machine(words)
    trans = line.transitions
    ti, cur_lvl = 0, line.initial
    slot_anchor: int | None = None
    slot_samples: list[list[int]] = []
    slot_outputs: list[list[tuple[int, int, int]]] = []

    for edge in range(1, total_edges + 1):
        t_ns = edge * CLK_PERIOD_NS
        while ti < len(trans) and trans[ti][0] <= t_ns:
            cur_lvl = trans[ti][1]
            ti += 1
        prev_len = len(m.events)
        m._step((1 << RX_BIT) if cur_lvl else 0, 0)
        if len(m.events) > prev_len:
            ev = m.events[-1]
            if ev.mnemonic == "IN" and ev.info.get("port") == PORT_UI_IN:
                if ev.pc in wait_start_pcs and cur_lvl == 0:
                    slot_anchor = ev.edge
                    slot_samples.append([])
                    slot_outputs.append([])
                elif slot_anchor is not None and len(slot_samples[-1]) < 11:
                    slot_samples[-1].append(ev.edge - slot_anchor)
            elif ev.mnemonic == "OUT" and slot_anchor is not None:
                port = ev.info.get("port")
                if port in (PORT_UO_OUT, PORT_UIO_OUT):
                    val = m.uo if port == PORT_UO_OUT else m.uio
                    slot_outputs[-1].append((ev.edge - slot_anchor, port, val))
            if len(m.events) > 256:
                del m.events[:-16]

    assert len(slot_samples) == 4, f"expected 4 decoded slots, got {len(slot_samples)}"
    want_samples = [
        START_SAMPLE_OFFSET,
        *DATA_SAMPLE_OFFSETS,
        STOP1_SAMPLE_OFFSET,
        STOP2_SAMPLE_OFFSET,
    ]
    for idx, got in enumerate(slot_samples):
        assert got == want_samples, f"slot {idx} sample offsets {got} != {want_samples}"

    assert slot_outputs[0] == [], f"start code slot must not write outputs: {slot_outputs[0]}"
    expected_ch = [
        (0xA5, CH1_STB_MASK),
        (0x3C, CH2_STB_MASK),
        (0x00, CH3_STB_MASK),
    ]
    for ch_idx, (want_byte, want_stb) in enumerate(expected_ch, start=1):
        assert slot_outputs[ch_idx] == [
            (UO_PUBLISH_OFFSET, PORT_UO_OUT, want_byte),
            (STB_RISE_OFFSET, PORT_UIO_OUT, want_stb),
            (STB_FALL_OFFSET, PORT_UIO_OUT, 0x00),
        ], f"channel {ch_idx} output schedule mismatch: {slot_outputs[ch_idx]}"


# =======================================================================
# Cocotb tests
# =======================================================================


@cocotb.test()
async def test_committed_image_is_fresh(dut):
    """Committed `dmx512_rx` build artifacts match `dmx512_rx.asm`, fit in 256
    words with zero `HALT` opcodes, declare exact 12-cycle BREAK-poll and
    200-cycle bit-sampling `.cyclesec` sections, and step cleanly on `isa.py`."""
    assert SRC.is_file(), f"missing firmware source {SRC}"
    program = asm.assemble_file(SRC)
    drift = asm.check_against(program, HEX.parent)
    assert not drift, f"committed firmware/build/ artifacts drifted: {drift}"

    words = parse_hex_image(HEX)
    assert len(words) <= 256, f"program exceeds 256-word store: {len(words)}"
    assert all(((w >> 12) & 0xF) != 0xF for w in words), (
        "dmx512_rx must run forever with zero HALT instructions"
    )

    sections = parse_cycle_sections(CYCLES.read_text(encoding="utf-8"))
    expected_sections = {
        "dmx512_rx_break_poll": BREAK_POLL_CYCLES,
        "dmx512_rx_sc_bit": BIT_PERIOD_CYCLES,
        "dmx512_rx_ch1_bit": BIT_PERIOD_CYCLES,
        "dmx512_rx_ch2_bit": BIT_PERIOD_CYCLES,
        "dmx512_rx_ch3_bit": BIT_PERIOD_CYCLES,
    }
    assert set(sections) == set(expected_sections), (
        f"unexpected .cyclesec set: {sorted(sections)}"
    )
    for sec_name, want_cyc in expected_sections.items():
        _s, _e, cyc, branches = sections[sec_name]
        assert cyc == want_cyc, f"{sec_name}: {cyc} cycles != {want_cyc}"
        assert branches == "true", f"{sec_name} must carry its loop branch"

    assert len(program.warnings) == 20, (
        f"expected 20 documented pin-handshake/framing warnings, got "
        f"{len(program.warnings)}: {program.warnings}"
    )
    assert all("IN-sampled" in w for w in program.warnings), program.warnings

    _step_isa_slot_offsets(words, program)
    dut._log.info(
        f"dmx512_rx fresh: {len(words)} words, 0 HALTs, BREAK threshold "
        f"~{BREAK_THRESHOLD_NOMINAL_CYCLES} cycles (reject <= {BREAK_REJECT_MAX_CYCLES}, "
        f"accept >= {BREAK_ACCEPT_MIN_CYCLES}), bit period {BIT_PERIOD_CYCLES} cycles"
    )


@cocotb.test()
async def test_model_encoded_packets_and_edge_cases(dut):
    """Independent `dmx512.py` (`encode_packet` / `Dmx512Receiver`) grading across:
    mid-packet startup (with `0x00` 1,800-cycle data lows), varied channel levels
    with trailing channels ignored, byte extremes (`0x00`, `0xFF`, `0x00`),
    non-zero start codes (`0xCC`, `0x01`, `0x17`, `0xFF`), short BREAK below
    the ~3,000-cycle threshold (`2,400` cycles = 48 us), the BREAK boundary
    (`2,980` and `2,988` cycles rejected, `3,004` accepted, each at 5
    successive one-cycle start phases), minimum-spec 88 us BREAK + 8 us MAB,
    +-0.5% bit-period drift (4.5% cumulative slot drift), +-4.0% baud skew, malformed 1-stop-bit framing, and truncated 0-, 1-,
    and 2-channel packets running directly into the next 88 us BREAK."""
    start_clock(dut)
    line = Signal(1, name="dmx512_rx_cases")
    t = 4_000.0  # 200 cycles idle high
    expected: list[tuple[int, int]] = []

    # 1. Mid-packet startup: raw 8N2 slots with NO BREAK, including 0x00 (1,800-cycle lows).
    t = append_raw_slots(line, [0x00, 0x55, 0xAA, 0x00, 0xFF], t0=t)
    t += 12_000.0

    # 2. Valid 5-channel packet: channels 1..3 published, channels 4..5 ignored.
    ch_a = [0xA5, 0x3C, 0xF0, 0x99, 0x11]
    grade_packet_with_reference_model(0x00, ch_a)
    t = encode_packet(0x00, ch_a, line=line, t0=t)
    expected.extend([(1, 0xA5), (2, 0x3C), (3, 0xF0)])
    t += 8_000.0

    # 3. Byte extremes (0x00, 0xFF, 0x00): 1,800-cycle data lows must not trigger
    #    BREAK, and 0x00 channels must trigger explicit strobes.
    ch_ext = [0x00, 0xFF, 0x00, 0x42]
    grade_packet_with_reference_model(0x00, ch_ext)
    t = encode_packet(0x00, ch_ext, line=line, t0=t)
    expected.extend([(1, 0x00), (2, 0xFF), (3, 0x00)])
    t += 8_000.0

    # 4. Non-zero start codes (0xCC RDM, 0x01 with 0x00 payload, 0x17, 0xFF): publish nothing.
    grade_packet_with_reference_model(0xCC, [0x11, 0x22, 0x33])
    t = encode_packet(0xCC, [0x11, 0x22, 0x33], line=line, t0=t)
    grade_packet_with_reference_model(0x01, [0x00, 0x44, 0x55])
    t = encode_packet(0x01, [0x00, 0x44, 0x55], line=line, t0=t)
    for start_code in (0x17, 0xFF):
        grade_packet_with_reference_model(start_code, [0x66, 0x77, 0x88])
        t = encode_packet(start_code, [0x66, 0x77, 0x88], line=line, t0=t)
    t += 8_000.0

    # 5. Short BREAK below our ~3,000-cycle threshold (2,400 cycles = 48,000 ns):
    #    strictly above 1,800-cycle data low, strictly below 2,988-cycle reject ceiling.
    t = encode_packet(0x00, [0xDE, 0xAD, 0xBE], break_ns=48_000.0, mab_ns=12_000.0, line=line, t0=t)
    t += 8_000.0

    # 5b. BREAK boundary. Edges sit mid-cycle (+10 ns) so each low spans an exact
    #     cycle count with no edge/clock race; the 0..4-cycle phase sweep covers
    #     every alignment of the BREAK fall against the 5-cycle idle poll.
    for phase in range(5):
        for low_cycles, accept in (
            (2_980, False),
            (BREAK_REJECT_MAX_CYCLES, False),
            (BREAK_ACCEPT_MIN_CYCLES, True),
        ):
            t = math.ceil(t / CLK_PERIOD_NS) * CLK_PERIOD_NS + phase * CLK_PERIOD_NS + 10.0
            ch = [0x21 + phase, 0x43 + phase, 0x65 + phase]
            t = encode_packet(
                0x00,
                ch,
                break_ns=float(low_cycles * CLK_PERIOD_NS),
                mab_ns=12_000.0,
                line=line,
                t0=t,
            )
            if accept:
                expected.extend(enumerate(ch, start=1))
            t += 8_000.0

    # 6. Exact 88.0 us (4,400-cycle) BREAK + exact 8.0 us (400-cycle) minimum MAB.
    ch_min = [0x12, 0x34, 0x56]
    grade_packet_with_reference_model(0x00, ch_min, break_ns=88_000.0, mab_ns=8_000.0)
    t = encode_packet(0x00, ch_min, break_ns=88_000.0, mab_ns=8_000.0, line=line, t0=t)
    expected.extend([(1, 0x12), (2, 0x34), (3, 0x56)])

    # 7. Fast (-0.5%, 3,980 ns/bit -> 4.5% cumulative slot drift <= 5.0% model
    #    limit) and slow (+0.5%, 4,020 ns/bit) model-graded senders, plus wide
    #    +-4.0% baud-skew frames showing per-slot start-edge resync headroom.
    ch_fast = [0x69, 0x96, 0x5A]
    grade_packet_with_reference_model(0x00, ch_fast, period_ns=BIT_PERIOD_NS * 0.995)
    t = encode_packet(0x00, ch_fast, period_ns=BIT_PERIOD_NS * 0.995, line=line, t0=t)
    expected.extend([(1, 0x69), (2, 0x96), (3, 0x5A)])

    ch_slow = [0xC3, 0x3C, 0xA5]
    grade_packet_with_reference_model(0x00, ch_slow, period_ns=BIT_PERIOD_NS * 1.005)
    t = encode_packet(0x00, ch_slow, period_ns=BIT_PERIOD_NS * 1.005, line=line, t0=t)
    expected.extend([(1, 0xC3), (2, 0x3C), (3, 0xA5)])

    t = encode_packet(0x00, [0x24, 0x48, 0x91], period_ns=BIT_PERIOD_NS * 0.96, line=line, t0=t)
    expected.extend([(1, 0x24), (2, 0x48), (3, 0x91)])
    t = encode_packet(0x00, [0x18, 0x36, 0x72], period_ns=BIT_PERIOD_NS * 1.04, line=line, t0=t)
    expected.extend([(1, 0x18), (2, 0x36), (3, 0x72)])

    # 8. Truncated < 3-channel packets running IMMEDIATELY (0 extra gap) into the
    #    next packet's minimum 88.0 us BREAK:
    #    8a. 0-channel packet (start code 0x00 only) -> 0 channels published.
    grade_packet_with_reference_model(0x00, [])
    t = encode_packet(0x00, [], break_ns=88_000.0, mab_ns=8_000.0, line=line, t0=t)
    #    8b. 1-channel packet ([0x77]) -> only (1, 0x77) published; next BREAK is NOT channel 2!
    grade_packet_with_reference_model(0x00, [0x77])
    t = encode_packet(0x00, [0x77], break_ns=88_000.0, mab_ns=8_000.0, line=line, t0=t)
    expected.append((1, 0x77))
    #    8c. 2-channel packet ([0x41, 0x42]) -> only (1, 0x41), (2, 0x42) published!
    grade_packet_with_reference_model(0x00, [0x41, 0x42])
    t = encode_packet(0x00, [0x41, 0x42], break_ns=88_000.0, mab_ns=8_000.0, line=line, t0=t)
    expected.extend([(1, 0x41), (2, 0x42)])
    #    8d. Full recovery packet right after the truncated 2-channel packet's stop 2!
    ch_rec = [0x88, 0x99, 0xAA, 0xBB]
    grade_packet_with_reference_model(0x00, ch_rec)
    t = encode_packet(0x00, ch_rec, break_ns=88_000.0, mab_ns=8_000.0, line=line, t0=t)
    expected.extend([(1, 0x88), (2, 0x99), (3, 0xAA)])

    # 9. Malformed 1-stop-bit frame (`encode_one_stop_slot` cutting channel 1's second
    #    stop bit) followed by a clean recovery packet: channel 1 is rejected!
    t = encode_packet(0x00, [0xE1], break_ns=88_000.0, mab_ns=8_000.0, line=line, t0=t)
    t = encode_one_stop_slot([0xE2, 0xE3], period_ns=MODEL_PERIOD_NS, line=line, t0=t)
    ch_post_err = [0x31, 0x32, 0x33]
    grade_packet_with_reference_model(0x00, ch_post_err)
    t = encode_packet(0x00, ch_post_err, break_ns=88_000.0, mab_ns=8_000.0, line=line, t0=t)
    expected.extend([(1, 0x31), (2, 0x32), (3, 0x33)])

    # 10. Second stop bit missing in each of the four slots, at nominal and at
    #     the +-4.0% baud extremes, each paired with a valid back-to-back packet
    #     at the same period: the next start bit lands on the missing stop bit,
    #     so only the channels before the malformed slot are published.
    for scale in (1.0, 0.96, 1.04):
        period = MODEL_PERIOD_NS * scale
        for bad_slot in range(4):
            slots = [0x00, 0xE1, 0xE2, 0xE3]
            if bad_slot:
                t = encode_packet(0x00, slots[1:bad_slot], period_ns=period, line=line, t0=t + 8_000.0)
            else:
                t = _append_break(line, t + 8_000.0)
            # `encode_one_stop_slot` starts one bit early, so offset `t0` by a
            # period to leave the preceding slot intact. The trailing 0x99 start
            # bit is what overwrites the tested slot's second stop bit.
            t = encode_one_stop_slot(slots[bad_slot:] + [0x99], period_ns=period, line=line, t0=t + period)
            expected.extend((ch, slots[ch]) for ch in range(1, bad_slot))
            good = [0x41, 0x52, 0x63]
            t = encode_packet(0x00, good, period_ns=period, line=line, t0=t + 8_000.0)
            expected.extend(enumerate(good, start=1))

    got = await run_rx_stream(dut, line)
    assert got == expected, f"published sequence mismatch:\n  got:  {got}\n  want: {expected}"
    dut._log.info(f"model-encoded stream passed: {len(got)} strobed channel writes verified")


@cocotb.test()
async def test_loopback_from_committed_dmx512_tx(dut):
    """End-to-end loopback against our own committed `dmx512_tx.hex`: capture
    two consecutive universe headers + a full 512-slot universe from the DUT
    running `dmx512_tx.hex` (including slot 1 = `0x00` and slot 257 = `0x00`),
    verify the TX waveform with `Dmx512Receiver`, then drive that captured
    waveform into the DUT running `dmx512_rx.hex` and assert both universes
    publish `[(1, 0x00), (2, 0x05), (3, 0x0A)]` with explicit strobes."""
    start_clock(dut)
    tx_words = parse_hex_image(TX_HEX)
    await load_program(dut, tx_words)
    # 1 full universe (4,609 + 605 + 513 * 2,200 = 1,133,814) + universe 2's
    # BREAK + MAB + start code + 4 channels (4,609 + 605 + 5 * 2,200 = 16,214)
    # + boot lead-in (263) - 200 (end inside stop bit mark).
    tx_capture_cycles = 263 + 1_133_814 + 16_214 - 200
    caps = await capture_pin_bits(dut, {"tx": ("uo_out", 0)}, tx_capture_cycles)
    tx_sig = caps["tx"].signal

    dec = Dmx512Receiver(period_ns=MODEL_PERIOD_NS).decode(tx_sig)
    assert dec.ends_clean and not dec.violations, f"TX decode violations: {dec.violations}"
    assert len(dec.packets) == 2, f"expected 2 TX packets, got {len(dec.packets)}"
    assert len(dec.packets[0].slots) == 513
    assert [s.data for s in dec.packets[0].slots[:4]] == [0x00, 0x00, 0x05, 0x0A]
    assert [s.data for s in dec.packets[1].slots[:4]] == [0x00, 0x00, 0x05, 0x0A]

    got = await run_rx_stream(dut, tx_sig)
    want = [
        (1, 0x00), (2, 0x05), (3, 0x0A),
        (1, 0x00), (2, 0x05), (3, 0x0A),
    ]
    assert got == want, f"TX->RX loopback mismatch: got {got}, want {want}"
    dut._log.info(
        "dmx512_tx.hex -> dmx512_rx.hex loopback passed across full 512-slot "
        "universe boundary: published 0x00, 0x05, 0x0A twice via explicit strobes"
    )


async def _load_two_banks_mode1(dut, bank0_words: list[int], bank1_words: list[int]) -> None:
    """Load Engine 0 (`ui_in[3:2] = 00`) and Engine 1 (`ui_in[3:2] = 01`) over
    the real DR 0027 banked `MODE=1` serial load pins, then drop `MODE`."""
    dut.ena.value = 1
    dut.uio_in.value = 0
    dut.ui_in.value = 0x80
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)

    for bank_id, words in ((0, bank0_words), (1, bank1_words)):
        bank_bits = (bank_id & 0x3) << 2
        for word in words:
            for bit in range(15, -1, -1):
                serial = (word >> bit) & 1
                dut.ui_in.value = 0x80 | bank_bits | serial
                await RisingEdge(dut.clk)

    # Drop MODE with RX (ui_in[1]) idle high and stop-trigger (ui_in[4]) low.
    dut.ui_in.value = 1 << RX_BIT
    await RisingEdge(dut.clk)


@cocotb.test()
async def test_stop_mid_packet_leaves_no_pin_driven(dut):
    """DR 0027 stop-anytime & `rst_n` safety:
    1. Engine 0 delegates `PIN_UO_MASK = 0xFF` and `PIN_UIO_MASK = 0xE0` to
       Engine 1 running `dmx512_rx.hex`. While Engine 1 is actively driving a
       non-zero byte (`0xA5`) on `uo_out` AND `CH1_STB` (`uio_oe == 0x20`,
       `uio_out == 0x20`) mid-packet, Engine 0 stops Engine 1 via `WCTL
       ENG_CTRL` (keeping Engine 1's pin masks assigned!). Both `uio_oe` and
       `uo_out` must drop to `0x00` immediately.
    2. Engine 0 restarts Engine 1 and stops it again mid-slot during bit
       reception (`uo_out` still holding `0xF0` from a prior packet): both
       `uio_oe` and `uo_out` must drop to `0x00`.
    3. On Engine 0 itself, asserting `rst_n = 0` mid-strobe immediately clears
       `uio_oe == 0x00` and `uo_out == 0x00`."""
    start_clock(dut)
    rx_words = parse_hex_image(HEX)

    # Supervisor program on Engine 0:
    #   Select Engine 1 (0x91 = CFG_TARGET_ONLY | target=1), hand over
    #   PIN_UO_MASK=0xFF and PIN_UIO_MASK=0xE0, start Engine 1 (0x13), then
    #   mirror ui_in[4] -> stop/restart Engine 1 (ui_in[4]=1 -> stop 0x11;
    #   ui_in[4]=0 -> run 0x13) forever without reclaiming Engine 1's pin masks.
    sup_src = """
        LDI   R1, 0x10          ; ui_in[4] stop-request pin
        LDI   R0, 0x91          ; CFG_TARGET_ONLY=1, target=1
        WCTL  ENG_CTRL, R0
        LDI   R0, 0xFF
        WCTL  PIN_UO_MASK, R0   ; Engine 1 owns all uo_out[7:0]
        LDI   R0, 0xE0
        WCTL  PIN_UIO_MASK, R0  ; Engine 1 owns strobe pads uio[7:5]
run_e1:
        LDI   R0, 0x13          ; target=1, eng_run_mask = 0b0011 (Engines 0 & 1 running)
        WCTL  ENG_CTRL, R0
wait_hi:
        IN    R2, UI_IN
        AND   R2, R1
        BZ    wait_hi
        LDI   R0, 0x11          ; target=1, eng_run_mask = 0b0001 (Engine 1 STOPPED!)
        WCTL  ENG_CTRL, R0
wait_lo:
        IN    R2, UI_IN
        AND   R2, R1
        BNZ   wait_lo
        JMP   run_e1
    """
    sup_words = asm.assemble_text(sup_src, source_name="<supervisor>").words
    await _load_two_banks_mode1(dut, sup_words, rx_words)

    # Give Engine 0 12 cycles to assign masks and start Engine 1.
    await ClockCycles(dut.clk, 12)

    # Drive packet 1 ([0xA5, 0x3C, 0xF0]) and trigger DR 0027 stop right when
    # CH1_STB (0x20) rises with uo_out == 0xA5!
    pkt1 = Signal(1, name="stop_mid_strobe")
    encode_packet(0x00, [0xA5, 0x3C, 0xF0], line=pkt1, t0=STOP_PACKET_T0_NS)
    base_ns = float(get_sim_time("ns"))
    driver1 = cocotb.start_soon(drive_line(dut, pkt1, base_ns))

    # The supervisor takes several clocks to act on ui_in[4], longer than the
    # 2-cycle strobe, so the request is timed from the start of slot 1 (the
    # second slot) to take effect while CH1_STB is high.
    slot1_edge_ns = [t for t, v in pkt1.transitions if v == 0]
    ch1_start_ns = STOP_PACKET_T0_NS + BREAK_MIN_NS + MAB_MIN_NS + 11 * MODEL_PERIOD_NS
    assert any(abs(t - ch1_start_ns) < 1.0 for t in slot1_edge_ns), "slot 1 start edge not found"
    await Timer(round((base_ns + ch1_start_ns) * 1000) - round(float(get_sim_time("ps"))), unit="ps")
    await ClockCycles(dut.clk, STB_RISE_OFFSET - STOP_REQUEST_LEAD_CYCLES)
    dut.ui_in.value = (1 << 4) | (int(dut.ui_in.value) & (1 << RX_BIT))

    saw_active_strobe = False
    for _ in range(40):
        await RisingEdge(dut.clk)
        await ReadOnly()
        uo = int(dut.uo_out.value)
        stb = int(dut.uio_out.value) & int(dut.uio_oe.value)
        await Timer(1, unit="ps")
        if stb == CH1_STB_MASK and uo == 0xA5:
            saw_active_strobe = True
            break
    assert saw_active_strobe, "stop took effect before CH1_STB rose"
    # The very next clock must still be inside the 2-cycle pulse unless the
    # stop cuts it: count how long it lasts.
    width = 1
    while width < 4:
        await RisingEdge(dut.clk)
        await ReadOnly()
        stb = int(dut.uio_out.value) & int(dut.uio_oe.value)
        await Timer(1, unit="ps")
        if stb != CH1_STB_MASK:
            break
        width += 1
    assert width == 1, f"stop did not interrupt the high CH1_STB pulse (lasted {width} cycles)"
    driver1.cancel()
    dut.ui_in.value = (1 << 4) | (1 << RX_BIT)
    await ClockCycles(dut.clk, 8)
    await ReadOnly()
    assert int(dut.uio_oe.value) == 0x00, (
        f"stopped Engine 1 left uio_oe=0x{int(dut.uio_oe.value):02X} driven"
    )
    assert int(dut.uo_out.value) == 0x00, (
        f"stopped Engine 1 left uo_out=0x{int(dut.uo_out.value):02X} non-zero"
    )
    assert int(dut.uio_out.value) == 0x00, (
        f"stopped Engine 1 left uio_out=0x{int(dut.uio_out.value):02X} non-zero"
    )
    await Timer(1, unit="ps")

    # Release ui_in[4] = 0 to restart Engine 1, let a full packet publish 0xF0
    # onto uo_out, then start a second packet and stop mid-slot during channel 2!
    dut.ui_in.value = 1 << RX_BIT
    await ClockCycles(dut.clk, 12)
    pkt2 = Signal(1, name="stop_mid_slot")
    t_next = encode_packet(0x00, [0xA5, 0x3C, 0xF0], line=pkt2, t0=2_000.0)
    encode_packet(0x00, [0x55, 0xAA, 0xCC], line=pkt2, t0=t_next + 4_000.0)
    base2_ns = float(get_sim_time("ns"))
    driver2 = cocotb.start_soon(drive_line(dut, pkt2, base2_ns))

    # Wait until packet 2A finishes (uo_out == 0xF0) and packet 2B's channel 1
    # (0x55) has published, then wait 900 cycles (right in the middle of channel
    # 2's data bits!) and stop Engine 1.
    saw_ch1_55 = False
    for _ in range(30_000):
        await RisingEdge(dut.clk)
        await ReadOnly()
        uo = int(dut.uo_out.value)
        stb = int(dut.uio_out.value) & int(dut.uio_oe.value)
        await Timer(1, unit="ps")
        if uo == 0x55 and stb == CH1_STB_MASK:
            saw_ch1_55 = True
            break
    assert saw_ch1_55, "restarted Engine 1 did not publish packet 2B channel 1 (0x55)"
    await ClockCycles(dut.clk, 900)  # mid-slot inside channel 2 while uo_out == 0x55
    driver2.cancel()
    dut.ui_in.value = (1 << 4) | (1 << RX_BIT)
    await ClockCycles(dut.clk, 8)
    await ReadOnly()
    assert int(dut.uio_oe.value) == 0x00, "mid-slot stop left uio_oe != 0x00"
    assert int(dut.uo_out.value) == 0x00, "mid-slot stop left uo_out != 0x00"
    await Timer(1, unit="ps")

    # Finally verify chip-level rst_n = 0 mid-strobe on Engine 0 single-engine load.
    await load_program(dut, rx_words)
    set_rx(dut, 1)
    pkt3 = Signal(1, name="rst_mid_strobe")
    encode_packet(0x00, [0x7E, 0x81, 0x42], line=pkt3, t0=2_000.0)
    base3_ns = float(get_sim_time("ns"))
    driver3 = cocotb.start_soon(drive_line(dut, pkt3, base3_ns))
    saw_7e = False
    for _ in range(15_000):
        await RisingEdge(dut.clk)
        await ReadOnly()
        stb = int(dut.uio_out.value) & int(dut.uio_oe.value)
        if int(dut.uo_out.value) == 0x7E and stb == CH1_STB_MASK:
            saw_7e = True
            break
        await Timer(1, unit="ps")
    else:
        await Timer(1, unit="ps")
    assert saw_7e, "Engine 0 never drove CH1_STB with uo_out=0x7E"
    await Timer(1, unit="ps")
    driver3.cancel()
    assert int(dut.uio_out.value) & int(dut.uio_oe.value) == CH1_STB_MASK, "CH1_STB not high at reset"
    dut.ui_in.value = 0x00
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 2)
    await ReadOnly()
    assert int(dut.uio_oe.value) == 0x00 and int(dut.uo_out.value) == 0x00
    await Timer(1, unit="ps")
    dut._log.info("DR 0027 mid-strobe stop, mid-slot stop, restart, and rst_n stop all cleared uo_out=0, uio_oe=0")


@cocotb.test()
async def test_negative_mutants_rejected(dut):
    """Negative controls (deliberately broken firmware variants that MUST fail):
    1. BREAK threshold lowered below a 1,800-cycle `0x00` data low (`LDI R0, 250`
       -> `LDI R0, 120` = 1,440 cycles): mid-packet traffic containing a `0x00`
       data byte falsely triggers BREAK and publishes bogus channel data.
    2. Non-zero start-code guard bypassed (`OR R0, R0; BNZ break_hunt` -> `NOP`):
       an RDM (`0xCC`) packet falsely publishes its payload as dimmer channels."""
    start_clock(dut)
    src_text = SRC.read_text(encoding="utf-8")

    # --- Mutant 1: BREAK threshold 1,440 cycles (< 1,800-cycle 0x00 data low) ---
    anchor1 = "        LDI   R0, 250          ; 250 x 12 = 3,000 cycles (60.0 us at 50 MHz)"
    assert src_text.count(anchor1) == 1, "missing unique BREAK threshold LDI anchor"
    mutant1_src = src_text.replace(
        anchor1,
        "        LDI   R0, 120          ; MUTANT: 120 x 12 = 1,440 cycles (< 1,800 data low)",
        1,
    )
    mutant1_words = asm.assemble_text(mutant1_src, source_name="<mutant_short_break>").words

    # Mid-packet stream with NO BREAK at all: a 0x00 data byte (1,800 cycles low)
    # followed by 0x00, 0xDE, 0xAD, 0xBE. Committed firmware must publish [];
    # Mutant 1 misreads the first 0x00 byte as BREAK + MAB, the second 0x00 as
    # start code, and publishes [(1, 0xDE), (2, 0xAD), (3, 0xBE)]!
    mid_stream = Signal(1, name="mid_packet_0x00_trap")
    append_raw_slots(mid_stream, [0x00, 0x00, 0xDE, 0xAD, 0xBE], t0=4_000.0)
    good_mid = await run_rx_stream(dut, mid_stream)
    assert good_mid == [], f"committed firmware published on BREAK-less stream: {good_mid}"
    bad_mid = await run_rx_stream(dut, mid_stream, words=mutant1_words)
    assert bad_mid != [], (
        "NEGATIVE CONTROL 1 FAILED TO FAIL: BREAK threshold below 1,800-cycle "
        "data low still published nothing on mid-packet 0x00 stream"
    )

    # --- Mutant 2: Start-code 0x00 check bypassed ---
    anchor2 = "        BNZ   break_hunt       ; non-zero start code -> publish nothing"
    assert src_text.count(anchor2) == 1, "missing unique start-code BNZ anchor"
    mutant2_src = src_text.replace(anchor2, "        NOP                    ; MUTANT: accept any start code", 1)
    mutant2_words = asm.assemble_text(mutant2_src, source_name="<mutant_no_sc_check>").words

    rdm_stream = Signal(1, name="rdm_0xCC_packet")
    encode_packet(0xCC, [0x11, 0x22, 0x33], line=rdm_stream, t0=4_000.0)
    good_rdm = await run_rx_stream(dut, rdm_stream)
    assert good_rdm == [], f"committed firmware published on 0xCC start code: {good_rdm}"
    bad_rdm = await run_rx_stream(dut, rdm_stream, words=mutant2_words)
    assert bad_rdm == [(1, 0x11), (2, 0x22), (3, 0x33)], (
        f"NEGATIVE CONTROL 2 FAILED TO FAIL: start-code mutant produced {bad_rdm}"
    )
    dut._log.info(
        f"both firmware mutants rejected: short-BREAK mutant published {bad_mid} "
        f"on BREAK-less traffic; start-code mutant published {bad_rdm} on 0xCC RDM"
    )
