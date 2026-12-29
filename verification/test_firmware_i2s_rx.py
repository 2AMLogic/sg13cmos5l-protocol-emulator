"""DUT-facing Philips I2S stereo receiver firmware bench (issue #907, split
from #892 under epic #888; post-DR 0028 addition on the frozen DR 0017 ISA).

The claim: the committed program `firmware/asm/i2s_rx.asm` (image
`firmware/build/i2s_rx.hex`, <= 256 words, zero `HALT` instructions), loaded
over the serial load-phase pins onto `tt_um_2amlogic_protocol_emulator` and run
by the frozen ISA core, receives Philips I2S stereo frames (16-bit signed MSB-
first samples in 32-BCLK slots, 16 core cycles per BCLK = 8 low + 8 high, one-
BCLK WS-to-MSB delay, WS low = left, WS high = right) on dedicated inputs:

  - `WS`   = `ui_in[2]` (`0x04`)
  - `BCLK` = `ui_in[3]` (`0x08`)
  - `SD`   = `ui_in[4]` (`0x10`)

and reports every complete stereo frame's four bytes `(L_HI, L_LO, R_HI, R_LO)`
in big-endian order on `uo_out[7:0]` (`i2s_rx_result`), qualified by 1-cycle
pre-settled setup and 2-cycle active-high one-hot push-pull byte strobes on
`uio[4..7]` (`UIO_DIR = 0xF0`, `UIO_OD = 0x00`, keeping `uio[0..3]` free for
4-wire SPI flash and avoiding `ui_in[7]` `PROG_MODE`, `ui_in[6:5]` boot straps,
and `ui_in[0]` `PROG_SER`):

  - `L_HI_STB` = `uio[4]` (`0x10`)
  - `L_LO_STB` = `uio[5]` (`0x20`)
  - `R_HI_STB` = `uio[6]` (`0x40`)
  - `R_LO_STB` = `uio[7]` (`0x80`)

What is graded, and by whom
---------------------------
1. **Independent reference model first (`verification/reference_models/i2s.py`)**:
   Stimulus waveforms built with `i2s.encode_ideal` (and duty-skewed variants
   inside the I2S bus specification's `0.35 T .. 0.65 T` envelope) are pre-
   graded by `I2sReceiver` to assert 0 bus-spec violations and extract the
   oracle `(left, right)` stereo frame stream before driving the DUT across
   extremes (`0x7FFF`, `0x8000`, `0x0000`, `0xFFFF`), seeded random frames,
   swept stimulus-to-core-clock phases, and mid-frame startups (both mid-left
   and mid-right slot).
2. **Loopback from committed `firmware/asm/i2s_tx.asm`**:
   The real DUT runs `firmware/build/i2s_tx.hex` for 18 stereo frames (wrapping
   its 16-frame sine table once); its captured `uo_out[5..7]` waveforms are
   verified by `I2sReceiver` and replayed onto `ui_in[2..4]` of `i2s_rx.hex`,
   which must recover every stereo frame identically.
3. **Stop-anytime safety (DR 0027 & reset) and unplugged lanes**:
   Unplugged all-low (`0`) and all-high (`1`) inputs publish zero strobes.
   Stopping a running `i2s_rx` engine mid-strobe via DR 0027 `ENG_CTRL` /
   `PIN_UIO_MASK` / `PIN_UO_MASK` (or chip `rst_n = 0`) immediately drops
   `uio_oe` to `0x00` and `uo_out` to `0x00` (zero pins left driven).
4. **Deliberately broken variants rejected**:
   - A no-one-BCLK-delay mutant (sampling bit 15 on the WS-transition rising
     edge, left-justified framing) is rejected because its recovered samples do
     not match the sent I2S stream.
   - A no-BCLK-low-wait mutant (dropping the `BCLK == 0` handshake between
     adjacent bits) is rejected because it double-samples within one BCLK high.

Driven by `klt functional-verification`
(`verification/request-firmware-i2s-rx.json`) at RTL.
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time

from reference_models import isa
from reference_models.i2s import I2sReceiver, encode_ideal
from reference_models.waveform import Signal

try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))

from firmware_artifacts import parse_cycle_sections, parse_hex_image  # noqa: E402

sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import asm  # noqa: E402

from test_protocol_emulator import load_program  # noqa: E402
from test_firmware_uart import capture_pin_bits  # noqa: E402

SRC = REPO_ROOT / "firmware" / "asm" / "i2s_rx.asm"
HEX = REPO_ROOT / "firmware" / "build" / "i2s_rx.hex"
CYCLES = REPO_ROOT / "firmware" / "build" / "i2s_rx.cycles.txt"

TX_HEX = REPO_ROOT / "firmware" / "build" / "i2s_tx.hex"
TX_WS_PIN, TX_WS_BIT = "uo_out", 5
TX_BCLK_PIN, TX_BCLK_BIT = "uo_out", 6
TX_SD_PIN, TX_SD_BIT = "uo_out", 7

#: Simulation clock: target-spec row 4's nominal 50 MHz (20 ns/cycle; unconfirmed).
CLK_PERIOD_NS = 20
#: Dedicated input pins (DR 0010 `i2s_rx`).
WS_PIN, WS_BIT = "ui_in", 2
BCLK_PIN, BCLK_BIT = "ui_in", 3
SD_PIN, SD_BIT = "ui_in", 4
#: Push-pull one-hot byte strobes on `uio[4..7]` (`UIO_DIR = 0xF0`, `UIO_OD = 0x00`).
L_HI_STB_BIT, L_LO_STB_BIT, R_HI_STB_BIT, R_LO_STB_BIT = 4, 5, 6, 7

WS_MASK = 1 << WS_BIT
BCLK_MASK = 1 << BCLK_BIT
SD_MASK = 1 << SD_BIT

L_HI_STB_MASK = 1 << L_HI_STB_BIT
L_LO_STB_MASK = 1 << L_LO_STB_BIT
R_HI_STB_MASK = 1 << R_HI_STB_BIT
R_LO_STB_MASK = 1 << R_LO_STB_BIT
ALL_STB_MASK = L_HI_STB_MASK | L_LO_STB_MASK | R_HI_STB_MASK | R_LO_STB_MASK
ONE_HOT_STROBES = (L_HI_STB_MASK, L_LO_STB_MASK, R_HI_STB_MASK, R_LO_STB_MASK)

BCLK_PERIOD_CYCLES = 16
BCLK_PERIOD_NS = BCLK_PERIOD_CYCLES * CLK_PERIOD_NS  # 320 ns
SLOT_BITS, DATA_BITS = 32, 16
SLOT_CYCLES = SLOT_BITS * BCLK_PERIOD_CYCLES          # 512
FRAME_CYCLES = 2 * SLOT_CYCLES                        # 1,024
MAX_WORDS = 256
OP_HALT = 0xF
RANDOM_SEED = 0x1252


def signed16(v: int) -> int:
    v &= 0xFFFF
    return v - 0x10000 if (v & 0x8000) else v


def frame_bytes(left: int, right: int) -> tuple[int, int, int, int]:
    l16 = left & 0xFFFF
    r16 = right & 0xFFFF
    return ((l16 >> 8) & 0xFF, l16 & 0xFF, (r16 >> 8) & 0xFF, r16 & 0xFF)


def start_clock(dut) -> None:
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())


def build_ideal_waveforms(
    frames: list[tuple[int, int]],
    *,
    t_start_ns: float = 0.0,
    period_ns: float = float(BCLK_PERIOD_NS),
    high_frac: float = 0.50,
) -> tuple[Signal, Signal, Signal, float]:
    """Encode `frames` via `i2s.encode_ideal` (or duty-adjusted equivalent when
    `high_frac != 0.50`) and verify the waveform with `I2sReceiver` first."""
    bclk = Signal(0, name="bclk")
    ws = Signal(0, name="ws")
    sd = Signal(0, name="sd")
    if abs(high_frac - 0.50) < 1e-9:
        t_end = encode_ideal(bclk, ws, sd, t_start_ns, period_ns, frames)
    else:
        # Build 50%-duty reference via encode_ideal, then shift BCLK rising edges
        # so low_frac = 1 - high_frac while WS/SD stay on falling edges.
        low_ns = period_ns * (1.0 - high_frac)
        ref_b = Signal(0, name="ref_b")
        t_end = encode_ideal(ref_b, ws, sd, t_start_ns, period_ns, frames)
        for t_ev, v_ev in ref_b.transitions:
            if v_ev == 0:
                bclk.add(t_ev, 0)
            else:
                # Rising edge was at t_fall + 0.5 * period_ns; move to t_fall + low_ns
                t_fall = t_ev - 0.5 * period_ns
                bclk.add(t_fall + low_ns, 1)
    dec = I2sReceiver(data_bits=DATA_BITS, slot_bits=SLOT_BITS).decode(
        bclk, ws, sd, -1.0, t_end + period_ns
    )
    assert dec.violations == [], f"Stimulus failed independent I2sReceiver: {dec.violations[:5]}"
    return bclk, ws, sd, t_end


async def load_program_banks(dut, bank_programs: dict[int, list[int]]) -> None:
    """Serial-load multiple engine banks (`0..3`) in a single `MODE = 1` load
    phase using DR 0027's `ui_in[3:2]` bank selector, then drop `MODE = 0`."""
    dut.ena.value = 1
    dut.uio_in.value = 0
    dut.ui_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 4)
    dut.ui_in.value = 0x80
    await ClockCycles(dut.clk, 2)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)  # latches MODE=1 -> load_active=1 across all 4 banks

    for bank, words in sorted(bank_programs.items()):
        assert 0 <= bank <= 3
        assert 1 <= len(words) <= MAX_WORDS
        bank_bits = (bank & 0x3) << 2
        for word in words:
            for bit_idx in range(15, -1, -1):
                serial = (word >> bit_idx) & 1
                dut.ui_in.value = 0x80 | bank_bits | serial
                await RisingEdge(dut.clk)

    dut.ui_in.value = 0x00  # drop MODE -> enter run_phase simultaneously
    await RisingEdge(dut.clk)


async def drive_signals_and_collect_strobes(
    dut,
    bclk: Signal,
    ws: Signal,
    sd: Signal,
    t_end_ns: float,
    *,
    t_offset_ns: float = 0.0,
    tail_cycles: int = 80,
) -> tuple[list[tuple[int, int]], list[tuple[int, int, int, int]]]:
    """Drive `(bclk, ws, sd)` onto `ui_in[2..4]` starting at waveform time
    `t_offset_ns` (so `t_offset_ns > 0` starts the DUT mid-stream!) while
    monitoring `uo_out`, `uio_out`, and `uio_oe` on every clock edge.

    Asserts:
      - `uio_oe` never drives any pin outside `0xF0` (`uio[0..3]` stay inputs),
      - active strobe mask `uio_out & uio_oe` is always `0` or one-hot in
        `{0x10, 0x20, 0x40, 0x80}`,
      - `uo_out` is already settled at least 1 full clock cycle before each
        strobe rises and holds steady across the entire 2-cycle strobe pulse.

    Returns `(raw_strobes, recovered_frames)` where `raw_strobes` is a list of
    `(strobe_mask, byte_val)` and `recovered_frames` is `[(left_s16, right_s16), ...]`.
    """
    # Collect all waveform transition timestamps >= t_offset_ns
    ev_times = sorted(
        {
            round(t - t_offset_ns, 6)
            for sig in (bclk, ws, sd)
            for t, _ in sig.transitions
            if t >= t_offset_ns
        }
    )

    def _ui_word_at(wave_t: float) -> int:
        # Small positive epsilon so value_at reads post-transition level at exact edge
        tq = wave_t + 1e-6
        val = 0
        if ws.value_at(tq):
            val |= WS_MASK
        if bclk.value_at(tq):
            val |= BCLK_MASK
        if sd.value_at(tq):
            val |= SD_MASK
        return val

    done_driving = False

    async def _driver() -> None:
        nonlocal done_driving
        dut.ui_in.value = _ui_word_at(t_offset_ns)
        elapsed = 0.0
        for rel_t in ev_times:
            # Avoid exact 0-delta race on posedge clk when an ideal transition lands on k*20.000 ns
            target_ps = round(rel_t * 1000)
            if target_ps % (CLK_PERIOD_NS * 1000) == 0:
                target_ps += 100
            dt_ps = target_ps - round(elapsed * 1000)
            if dt_ps > 0:
                await Timer(dt_ps, unit="ps")
                elapsed = target_ps / 1000.0
            dut.ui_in.value = _ui_word_at(t_offset_ns + rel_t)
        rem_ps = max(0, round((t_end_ns - t_offset_ns) * 1000) - round(elapsed * 1000))
        if rem_ps > 0:
            await Timer(rem_ps, unit="ps")
        done_driving = True

    driver_task = cocotb.start_soon(_driver())

    raw_strobes: list[tuple[int, int]] = []
    prev_stb = 0
    prev_uo = 0
    stb_hold_len = 0
    latched_uo = 0
    tail_left = tail_cycles

    while True:
        await RisingEdge(dut.clk)
        await Timer(1, unit="ps")  # post-NBA settle without locking ReadOnly against async driver
        uo = int(dut.uo_out.value)
        uio_o = int(dut.uio_out.value)
        uio_oe = int(dut.uio_oe.value)

        assert (uio_oe & ~ALL_STB_MASK) == 0, (
            f"i2s_rx drove forbidden uio bits outside uio[7:4]: uio_oe=0x{uio_oe:02X}"
        )
        stb = uio_o & uio_oe
        assert stb in (0, *ONE_HOT_STROBES), (
            f"Non-one-hot strobe mask on uio[7:4]: stb=0x{stb:02X} (uio_out=0x{uio_o:02X}, uio_oe=0x{uio_oe:02X})"
        )
        if stb != 0:
            if prev_stb == 0:
                assert uo == prev_uo, (
                    f"Strobe 0x{stb:02X} rose without 1-cycle pre-settled uo_out "
                    f"(prev_uo=0x{prev_uo:02X}, cur_uo=0x{uo:02X})"
                )
                raw_strobes.append((stb, uo))
                stb_hold_len = 1
                latched_uo = uo
            else:
                assert stb == prev_stb, (
                    f"Strobe changed directly from 0x{prev_stb:02X} to 0x{stb:02X} without returning to 0"
                )
                assert uo == latched_uo, (
                    f"uo_out changed while strobe 0x{stb:02X} was high "
                    f"(0x{latched_uo:02X} -> 0x{uo:02X})"
                )
                stb_hold_len += 1
        else:
            if prev_stb != 0:
                assert stb_hold_len == 2, (
                    f"Expected 2-cycle active-high strobe pulse for 0x{prev_stb:02X}, got {stb_hold_len}"
                )
                stb_hold_len = 0

        prev_stb = stb
        prev_uo = uo

        if done_driving:
            if tail_left <= 0:
                break
            tail_left -= 1

    await driver_task

    # Assemble complete 4-byte stereo frames in strict strobe order
    assert len(raw_strobes) % 4 == 0 or raw_strobes[-1][0] in ONE_HOT_STROBES
    full_quads = (len(raw_strobes) // 4) * 4
    frames_out: list[tuple[int, int]] = []
    for i in range(0, full_quads, 4):
        (m0, b0), (m1, b1), (m2, b2), (m3, b3) = raw_strobes[i : i + 4]
        assert (m0, m1, m2, m3) == ONE_HOT_STROBES, (
            f"Out-of-order byte strobes at quad {i // 4}: "
            f"{[f'0x{m:02X}' for m in (m0, m1, m2, m3)]}"
        )
        left_s = signed16((b0 << 8) | b1)
        right_s = signed16((b2 << 8) | b3)
        frames_out.append((left_s, right_s))

    return raw_strobes, frames_out


def mutate(text: str, old: str, new: str, count: int = 1) -> str:
    found = text.count(old)
    assert found == count, f"mutation site {old!r} found {found} times (expected {count})"
    return text.replace(old, new, count)


# =======================================================================
# Cocotb Tests
# =======================================================================


@cocotb.test()
async def test_committed_image_is_fresh_and_bounded(dut):
    """Committed `i2s_rx.hex` and `i2s_rx.cycles.txt` match `i2s_rx.asm`,
    fit within 256 words, contain zero `HALT` instructions, and decode a
    reference stereo frame stream cleanly on `isa.Machine`."""
    program = asm.assemble_file(SRC)
    drift = asm.check_against(program, HEX.parent)
    assert not drift, f"committed firmware/build/ artifacts drifted: {drift}"
    words = parse_hex_image(HEX)
    assert 1 <= len(words) <= MAX_WORDS, f"word count {len(words)} exceeds {MAX_WORDS}"
    halts = [idx for idx, w in enumerate(words) if (w >> 12) == OP_HALT]
    assert halts == [], f"i2s_rx must run forever (0 HALT opcodes), found HALT at {halts}"

    sections = parse_cycle_sections(CYCLES.read_text(encoding="utf-8"))
    assert sections["i2s_rx_bclk_low_poll"][2] == 3
    assert sections["i2s_rx_bclk_high_sample"][2] == 4

    # Pure-Python ISS sanity check on isa.Machine before touching RTL
    test_frames = [(0x0000, 0x0000), (0x7FFF, -32768), (-23170, 0x1234), (0x0000, 0x0000)]
    bclk, ws, sd, t_end = build_ideal_waveforms(test_frames)
    dec = I2sReceiver().decode(bclk, ws, sd, -1.0, t_end + BCLK_PERIOD_NS)
    want_frames = dec.frames()
    assert want_frames == [(0x7FFF, -32768), (-23170, 0x1234)]

    m = isa.Machine(words)
    total_cyc = int(t_end // CLK_PERIOD_NS) + 80
    iss_strobes: list[tuple[int, int]] = []
    prev_stb = 0
    for cyc in range(total_cyc):
        t_ns = cyc * CLK_PERIOD_NS + 1e-6
        ui = (
            (WS_MASK if ws.value_at(t_ns) else 0)
            | (BCLK_MASK if bclk.value_at(t_ns) else 0)
            | (SD_MASK if sd.value_at(t_ns) else 0)
        )
        row = m.step(ui, 0)
        assert not m.halted
        stb = row.uio_out & row.uio_oe
        if stb != 0 and prev_stb == 0:
            iss_strobes.append((stb, row.uo_out))
        prev_stb = stb

    assert len(iss_strobes) == 12, f"ISS expected 12 strobed bytes (3 post-lead-in frames), got {iss_strobes}"
    iss_frames = [
        (
            signed16((iss_strobes[k][1] << 8) | iss_strobes[k + 1][1]),
            signed16((iss_strobes[k + 2][1] << 8) | iss_strobes[k + 3][1]),
        )
        for k in range(0, 12, 4)
    ]
    assert iss_frames[: len(want_frames)] == want_frames
    assert iss_frames == [(0x7FFF, -32768), (-23170, 0x1234), (0, 0)]
    dut._log.info(f"i2s_rx: {len(words)}/256 words, 0 HALT opcodes, ISS lockstep OK")


@cocotb.test()
async def test_reference_model_frames_extremes_phases_and_midstream(dut):
    """Independent-model (`i2s.py`) pre-validated frames: extremes (`0x7FFF`,
    `0x8000`, `0x0000`, `0xFFFF`), seeded random frames, swept sub-cycle and
    multi-cycle stimulus-to-core-clock phases, BCLK duty limits, and mid-frame
    startups (mid-left and mid-right slot)."""
    start_clock(dut)
    words = parse_hex_image(HEX)

    # 1. Extremes + identical consecutive bytes (0x0000/0x0000 and 0xFFFF/0xFFFF)
    extremes = [
        (0x0000, 0x0000),  # lead-in frame (provides first WS: 0 -> 1 -> 0 edge)
        (0x7FFF, 0x8000),
        (0x8000, 0x7FFF),
        (0x0000, 0x0000),
        (0xFFFF, 0xFFFF),
        (0x5555, 0xAAAA),
        (0xAAAA, 0x5555),
        (0x00FF, 0xFF00),
        (0x1234, 0xEDCC),
        (0x0000, 0x0000),  # trailing frame so the 8th payload frame finishes its right slot
    ]
    bclk, ws, sd, t_end = build_ideal_waveforms(extremes, t_start_ns=40.0)
    oracle = I2sReceiver().decode(bclk, ws, sd, -1.0, t_end + BCLK_PERIOD_NS).frames()
    assert len(oracle) == len(extremes) - 2
    await load_program(dut, words)
    _, got = await drive_signals_and_collect_strobes(dut, bclk, ws, sd, t_end)
    assert got[: len(oracle)] == oracle, f"extremes mismatch: got {got}, want {oracle}"

    # 2. Seeded random frames + swept stimulus-to-core-clock phase offsets & duty cycle
    rng = random.Random(RANDOM_SEED)
    phase_cases = [
        (0.0, 0.50),
        (3.7, 0.50),
        (9.4, 0.50),
        (15.3, 0.50),
        (67.1, 0.50),
        (143.8, 0.50),
        (5.2, 0.375),   # 6/16 high (37.5% >= 35% I2S min)
        (11.6, 0.625),  # 10/16 high (62.5% <= 65% I2S max)
    ]
    for idx, (phase_ns, high_frac) in enumerate(phase_cases):
        rand_frames = [(0, 0)] + [
            (rng.randrange(-32768, 32768), rng.randrange(-32768, 32768))
            for _ in range(4)
        ] + [(0, 0)]
        bclk_p, ws_p, sd_p, t_end_p = build_ideal_waveforms(
            rand_frames, t_start_ns=phase_ns, high_frac=high_frac
        )
        oracle_p = I2sReceiver().decode(
            bclk_p, ws_p, sd_p, -1.0, t_end_p + BCLK_PERIOD_NS
        ).frames()
        await load_program(dut, words)
        _, got_p = await drive_signals_and_collect_strobes(
            dut, bclk_p, ws_p, sd_p, t_end_p
        )
        assert got_p[: len(oracle_p)] == oracle_p, (
            f"phase={phase_ns} ns duty={high_frac} mismatch: got {got_p}, want {oracle_p}"
        )

    # 3. Mid-stream startup: enter run phase mid-Left-slot AND mid-Right-slot
    mid_stream_frames = [
        (0x1357, 0x2468),
        (0x7FFF, -32768),
        (-12345, 23456),
        (0x5A82, -16384),
        (-1, 0),
        (0, 0),
    ]
    bclk_m, ws_m, sd_m, t_end_m = build_ideal_waveforms(mid_stream_frames, t_start_ns=0.0)
    # Offset A: mid-Left-slot of frame 1 (frame 1 starts at 64 BCLK = 20,480 ns; +9.3 BCLK into Left)
    mid_left_ns = (64 + 9.3) * BCLK_PERIOD_NS
    await load_program(dut, words)
    raw_ml, got_ml = await drive_signals_and_collect_strobes(
        dut, bclk_m, ws_m, sd_m, t_end_m, t_offset_ns=mid_left_ns
    )
    assert len(raw_ml) % 4 == 0, f"orphan mid-left byte strobes: {raw_ml}"
    want_ml = [(-12345, 23456), (0x5A82, -16384), (-1, 0)]
    assert got_ml[: len(want_ml)] == want_ml, f"mid-left mismatch: got {got_ml}, want {want_ml}"

    # Offset B: mid-Right-slot of frame 1 (+43.7 BCLK into frame 1 = bit 11 of Right slot)
    mid_right_ns = (64 + 43.7) * BCLK_PERIOD_NS
    await load_program(dut, words)
    raw_mr, got_mr = await drive_signals_and_collect_strobes(
        dut, bclk_m, ws_m, sd_m, t_end_m, t_offset_ns=mid_right_ns
    )
    assert len(raw_mr) % 4 == 0, f"orphan mid-right byte strobes: {raw_mr}"
    assert got_mr[: len(want_ml)] == want_ml, f"mid-right mismatch: got {got_mr}, want {want_ml}"
    dut._log.info(
        f"reference-model suite PASS: extremes, {len(phase_cases)} phase/duty sweeps, "
        "and mid-left + mid-right startups"
    )


@cocotb.test()
async def test_loopback_from_committed_i2s_tx(dut):
    """Real DUT-to-DUT loopback: run committed `firmware/build/i2s_tx.hex` on
    the RTL top for 18 frames (wrapping its 16-frame table), decode its
    `uo_out[5..7]` waveform with `I2sReceiver`, then replay those exact DUT
    signals onto `ui_in[2..4]` of committed `i2s_rx.hex` and assert exact
    4-byte stereo sample recovery across all complete frames."""
    start_clock(dut)
    tx_words = parse_hex_image(TX_HEX)
    rx_words = parse_hex_image(HEX)

    n_tx_frames = 18
    await load_program(dut, tx_words)
    t0_tx = float(get_sim_time("ns"))
    caps = await capture_pin_bits(
        dut,
        {
            "ws": (TX_WS_PIN, TX_WS_BIT),
            "bclk": (TX_BCLK_PIN, TX_BCLK_BIT),
            "sd": (TX_SD_PIN, TX_SD_BIT),
        },
        n_tx_frames * FRAME_CYCLES,
    )
    t1_tx = float(get_sim_time("ns"))
    tx_bclk = caps["bclk"].signal
    tx_ws = caps["ws"].signal
    tx_sd = caps["sd"].signal

    tx_dec = I2sReceiver().decode(tx_bclk, tx_ws, tx_sd, -1.0, 1e18)
    assert tx_dec.violations == [], f"i2s_tx waveform had violations: {tx_dec.violations}"
    oracle_frames = tx_dec.frames()
    assert len(oracle_frames) >= 16, f"expected >= 16 complete TX frames, got {len(oracle_frames)}"
    flat_vals = [v for pair in oracle_frames for v in pair]
    assert 0x7FFF in flat_vals and -32768 in flat_vals

    await load_program(dut, rx_words)
    _, rx_frames = await drive_signals_and_collect_strobes(
        dut, tx_bclk, tx_ws, tx_sd, t1_tx, t_offset_ns=t0_tx
    )
    assert rx_frames[: len(oracle_frames)] == oracle_frames, (
        f"TX->RX loopback mismatch:\n  got:  {rx_frames[:len(oracle_frames)]}\n  want: {oracle_frames}"
    )
    dut._log.info(f"i2s_tx -> i2s_rx loopback PASS across {len(oracle_frames)} stereo frames (table wrap verified)")


@cocotb.test()
async def test_stop_safety_and_unplugged_lanes(dut):
    """Unplugged all-low (`0`) and all-high (`1`) inputs publish zero strobes;
    stopping a running secondary engine (`Engine 1`) right in the middle of an
    active byte strobe via DR 0027 `ENG_CTRL` / pin masks (and via `rst_n = 0`)
    immediately leaves zero pins driven (`uio_oe == 0x00`, `uo_out == 0x00`)."""
    start_clock(dut)
    rx_words = parse_hex_image(HEX)

    # 1. Unplugged lanes: stuck low (0x00) and stuck high (WS|BCLK|SD = 0x1C)
    for idle_ui, label in ((0x00, "unplugged-low"), (WS_MASK | BCLK_MASK | SD_MASK, "unplugged-high")):
        await load_program(dut, rx_words)
        dut.ui_in.value = idle_ui
        for _ in range(2 * FRAME_CYCLES + 100):
            await RisingEdge(dut.clk)
            await Timer(1, unit="ps")
            uo = int(dut.uo_out.value)
            uio_o = int(dut.uio_out.value)
            uio_oe = int(dut.uio_oe.value)
            assert uo == 0, f"{label}: expected uo_out == 0, got 0x{uo:02X}"
            assert (uio_o & uio_oe) == 0, f"{label}: unexpected strobe 0x{uio_o & uio_oe:02X}"
            assert (uio_oe & ~ALL_STB_MASK) == 0

    # 2. DR 0027 secondary-engine mid-strobe stop:
    # Engine 0 grants Engine 1 uo_out[7:0] + uio[7:4], enables Engine 1, waits
    # until `IN R2, UIO_IN` (wired externally from uio_out & uio_oe) sees an
    # active strobe on uio[7:4], then stops Engine 1 (`ENG_CTRL = 0x11`) and
    # reclaims/clears Engine 1's pin masks so zero pins stay driven!
    sup_src = """
        LDI   R0, 0x11          ; target=Engine 1 (bits 5:4 = 01), eng_run_mask=0001
        WCTL  0x1A, R0          ; CTL_ENG_CTRL
        LDI   R0, 0xFF
        WCTL  0x1B, R0          ; CTL_PIN_UO_MASK -> Engine 1 owns uo_out[7:0]
        LDI   R0, 0xF0
        WCTL  0x1C, R0          ; CTL_PIN_UIO_MASK -> Engine 1 owns uio[7:4]
        LDI   R0, 0x13          ; target=Engine 1, eng_run_mask=0011 (Engine 1 RUN!)
        WCTL  0x1A, R0
        LDI   R1, 0xF0
    wait_strobe:
        IN    R2, UIO_IN
        AND   R2, R1
        BZ    wait_strobe       ; wait until Engine 1 drives an active strobe high!
        LDI   R0, 0x11          ; STOP Engine 1 immediately mid-strobe! (eng_run_mask=0001)
        WCTL  0x1A, R0
        LDI   R0, 0x00
        WCTL  0x1C, R0          ; release Engine 1 uio_mask
        WCTL  0x1B, R0          ; release Engine 1 uo_mask
    park:
        JMP   park
    """
    sup_prog = asm.assemble_text(sup_src, source_name="<dr0027_stop_supervisor>")
    await load_program_banks(dut, {0: sup_prog.words, 1: rx_words})

    bclk, ws, sd, t_end = build_ideal_waveforms(
        [(0, 0), (0x7FFF, -32768), (0x5A5A, -0x5A5A)], t_start_ns=40.0
    )

    # Mirror driven uio pads back onto uio_in so Engine 0 sees Engine 1's strobe
    saw_active_strobe = False
    stopped_after_strobe = False

    ev_times = sorted(
        {round(t, 6) for sig in (bclk, ws, sd) for t, _ in sig.transitions}
    )

    async def _stim() -> None:
        elapsed_ps = 0
        for rel_t in ev_times:
            target_ps = round(rel_t * 1000)
            if target_ps % (CLK_PERIOD_NS * 1000) == 0:
                target_ps += 100
            dt_ps = target_ps - elapsed_ps
            if dt_ps > 0:
                await Timer(dt_ps, unit="ps")
                elapsed_ps = target_ps
            tq = rel_t + 1e-6
            dut.ui_in.value = (
                (WS_MASK if ws.value_at(tq) else 0)
                | (BCLK_MASK if bclk.value_at(tq) else 0)
                | (SD_MASK if sd.value_at(tq) else 0)
            )

    stim_task = cocotb.start_soon(_stim())

    for _ in range(int(t_end // CLK_PERIOD_NS) + 50):
        await RisingEdge(dut.clk)
        await Timer(1, unit="ps")
        uio_o = int(dut.uio_out.value)
        uio_oe = int(dut.uio_oe.value)
        uo = int(dut.uo_out.value)
        driven_uio = uio_o & uio_oe
        await Timer(1, unit="ns")
        dut.uio_in.value = driven_uio
        if driven_uio != 0:
            saw_active_strobe = True
        elif saw_active_strobe and uio_oe == 0 and uo == 0:
            stopped_after_strobe = True
            break

    stim_task.cancel()
    assert saw_active_strobe, "Engine 1 never asserted a byte strobe before stop"
    assert stopped_after_strobe, "Engine 1 did not release uio_oe and uo_out to 0x00 upon DR 0027 stop"

    # Keep running 64 more cycles while pins toggle: uio_oe and uo_out must stay 0x00!
    for c in range(64):
        dut.ui_in.value = (WS_MASK | BCLK_MASK | SD_MASK) if (c & 1) else 0x00
        await RisingEdge(dut.clk)
        await Timer(1, unit="ps")
        assert int(dut.uio_oe.value) == 0, f"uio_oe re-asserted after stop: 0x{int(dut.uio_oe.value):02X}"
        assert int(dut.uo_out.value) == 0, f"uo_out non-zero after stop: 0x{int(dut.uo_out.value):02X}"

    # 3. Async chip reset (`rst_n = 0`) right in the middle of single-engine operation
    await load_program(dut, rx_words)
    await ClockCycles(dut.clk, 12)
    assert int(dut.uio_oe.value) == ALL_STB_MASK
    dut.rst_n.value = 0
    await Timer(1, unit="ns")
    assert int(dut.uio_oe.value) == 0, "async rst_n=0 must immediately release uio_oe to 0x00"
    assert int(dut.uo_out.value) == 0, "async rst_n=0 must immediately clear uo_out to 0x00"
    await Timer(1, unit="ns")
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)
    dut._log.info("stop-anytime (DR 0027 + rst_n) and unplugged-lane checks PASS")


@cocotb.test()
async def test_negative_broken_variants(dut):
    """Negative controls: at least one deliberately broken receiver variant run
    on the same DUT against valid I2S traffic must be rejected by the sample
    comparison."""
    start_clock(dut)
    src_text = SRC.read_text(encoding="utf-8")

    frames = [
        (0x0000, 0x0000),
        (0x7FFF, -32768),
        (0x5555, -0x5556),  # 0x5555, 0xAAAA
        (0x1234, -0x1234),
        (0x0000, 0x0000),
    ]
    bclk, ws, sd, t_end = build_ideal_waveforms(frames, t_start_ns=40.0)
    oracle = I2sReceiver().decode(bclk, ws, sd, -1.0, t_end + BCLK_PERIOD_NS).frames()

    # Broken variant 1: no one-BCLK WS-to-MSB delay (left-justified bug).
    # Preserves `R3` (the UI_IN reading from the WS-transition rising edge) in
    # `ws0_wh`/`ws1_wh` (`AND R2, R3`) and replaces bit-15's BCLK-wait block
    # (`n3_b3_wl..BZ n3_b3_wh`) with `MOV R0, R3` so the WS-transition rising
    # edge's own SD bit is taken as MSB bit 15, shifting every sample by 1 bit.
    no_delay_text = mutate(
        src_text,
        "        LDI   R2, 0x04          ; WS mask on ui_in[2]\n        AND   R3, R2",
        "        LDI   R2, 0x04          ; WS mask on ui_in[2]\n        AND   R2, R3",
        count=3,
    )
    no_delay_text = mutate(
        no_delay_text,
        ".cyclesec i2s_rx_bclk_low_poll\n"
        "n3_b3_wl:\n"
        "        IN    R2, UI_IN\n"
        "        AND   R2, R1\n"
        "        BNZ   n3_b3_wl\n"
        ".endcyclesec\n"
        ".cyclesec i2s_rx_bclk_high_sample\n"
        "n3_b3_wh:\n"
        "        IN    R0, UI_IN\n"
        "        MOV   R2, R0\n"
        "        AND   R2, R1\n"
        "        BZ    n3_b3_wh\n"
        ".endcyclesec",
        "        MOV   R0, R3            ; MUTANT: no 1-BCLK delay (use WS-edge sample as MSB!)",
        count=1,
    )
    no_delay_prog = asm.assemble_text(no_delay_text, source_name="<mutant no-one-bclk-delay>")
    await load_program(dut, no_delay_prog.words)
    _, got_no_delay = await drive_signals_and_collect_strobes(dut, bclk, ws, sd, t_end)
    assert got_no_delay[: len(oracle)] != oracle, (
        "NEGATIVE CONTROL FAILED TO FAIL: no-one-BCLK-delay mutant matched the sent I2S samples!"
    )

    # Broken variant 2: skipped BCLK edge handshake on bit 14 (`n3_b2_wl..BZ n3_b2_wh`
    # replaced by a single `IN R3, UI_IN`), causing bit 14 to double-sample bit 15's
    # BCLK period and shifting all remaining bits by one BCLK.
    no_bclk_handshake_text = mutate(
        src_text,
        "n3_b2_wl:\n"
        "        IN    R2, UI_IN\n"
        "        AND   R2, R1\n"
        "        BNZ   n3_b2_wl\n"
        "n3_b2_wh:\n"
        "        IN    R3, UI_IN\n"
        "        MOV   R2, R3\n"
        "        AND   R2, R1\n"
        "        BZ    n3_b2_wh",
        "        IN    R3, UI_IN         ; MUTANT: skipped BCLK handshake before bit 14",
        count=1,
    )
    no_bclk_low_prog = asm.assemble_text(no_bclk_handshake_text, source_name="<mutant skipped-bclk-handshake>")
    await load_program(dut, no_bclk_low_prog.words)
    _, got_no_low = await drive_signals_and_collect_strobes(dut, bclk, ws, sd, t_end)
    assert got_no_low[: len(oracle)] != oracle, (
        "NEGATIVE CONTROL FAILED TO FAIL: missing-BCLK-low-wait mutant matched the sent I2S samples!"
    )
    dut._log.info(
        f"negative controls rejected as required: no-delay={got_no_delay[:2]}, no-low-wait={got_no_low[:2]}"
    )
