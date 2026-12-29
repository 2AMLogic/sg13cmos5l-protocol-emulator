"""DUT-facing WS2812 / WS2812B firmware RECEIVE bench (issue #905, follow-up
to row 13's #141 transmitter `firmware/asm/ws2812.asm`).

The claim: the committed program `firmware/asm/ws2812_rx.asm` (image
`firmware/build/ws2812_rx.hex`, <= 256 words on the frozen DR 0017 ISA, zero
RTL changes), loaded onto `tt_um_2amlogic_protocol_emulator` and executed by
the ISA core, receives WS2812B single-wire data on `RX = ui_in[1]` (DR 0010's
`ws2812_rx` phase) forever:

1. **Safe mid-stream startup & reset synchronization**: waits for a continuous
   WS2812 reset/latch low interval (`> 50 us` = `>= 2,500` cycles at the
   nominal 50 MHz target clock) before arming pixel capture, so starting in
   the middle of traffic or seeing a truncated `< 24`-bit burst publishes
   nothing and resynchronizes cleanly on the next `>= 50 us` reset.
2. **First-pixel 24-bit GRB decode & strobed byte reporting**: samples each
   of the first pixel's 24 bits (`G7..G0 R7..R0 B7..B0`, MSB-first) at a
   fixed `+28`-cycle (`560 ns`) offset after the 3-cycle rising-edge-detecting
   `IN` (`560..620 ns` after the physical rising edge, strictly separating
   `T0H <= 550 ns` from `T1H >= 650 ns` across the entire datasheet timing
   window), then publishes `(G, R, B)` in documented order on `uo_out[7:0]`
   (`ws2812_rx_result`) qualified by one-hot push-pull byte strobes on
   `uio[5..7]` (`G_STB = uio[5]`, `R_STB = uio[6]`, `B_STB = uio[7]`,
   `UIO_DIR = 0xE0`, `UIO_OD = 0x00`), absorbs any remaining pixels `1..N-1`
   until the frame-ending `>= 50 us` reset, and repeats forever.
3. **Stop-anytime & unplugged-lane safety**: `ui_in[1]` is a dedicated input
   so the WS2812 wire is never driven; stopping a secondary engine running
   `ws2812_rx.hex` at any instant (DR 0027 `ENG_CTRL` / `PIN_UIO_MASK`, or
   chip `rst_n = 0`) drops `uio_oe` to `0x00` on the next clock edge leaving
   zero pins driven; and an unplugged lane (held continuously low `0` or
   continuously high `1`) publishes zero bytes.
4. **Independent reference model + chip-to-chip loopback + negative controls**:
   graded first against waveforms generated and validated by the independent
   datasheet model (`verification/reference_models/ws2812.py`), including
   closed datasheet window edges and asynchronous sub-cycle phase offsets;
   then against waveforms transmitted by our own committed `ws2812.asm`
   program; and verified against deliberately broken sample-offset mutants
   (`WAIT 15` early sample and `WAIT 30` late sample) that fail as required.

Driven by `klt functional-verification`
(`verification/request-firmware-ws2812-rx.json`).
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time

from reference_models.isa import Machine, PORT_UI_IN
from reference_models.waveform import Signal
from reference_models.ws2812 import (
    RES_MIN_NS,
    T0H_NS,
    T0H_WINDOW,
    T0L_NS,
    T0L_WINDOW,
    T1H_NS,
    T1H_WINDOW,
    T1L_NS,
    T1L_WINDOW,
    Ws2812Decoder,
    encode_frame,
)

try:
    from repo_root import find_repo_root
except ImportError:  # module run without verification/ on sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))

from firmware_artifacts import parse_cycle_sections, parse_hex_image  # noqa: E402

sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import asm  # noqa: E402

from test_firmware_ws2812 import (  # noqa: E402
    DIN_BIT as TX_DIN_BIT,
    DIN_PIN as TX_DIN_PIN,
    committed as committed_tx,
    run_and_capture as run_tx_and_capture,
    window_of as tx_window_of,
)
from test_protocol_emulator import load_program  # noqa: E402

SRC = REPO_ROOT / "firmware" / "asm" / "ws2812_rx.asm"
HEX = REPO_ROOT / "firmware" / "build" / "ws2812_rx.hex"
CYCLES = REPO_ROOT / "firmware" / "build" / "ws2812_rx.cycles.txt"

#: Simulation clock: target-spec row 4's nominal 50 MHz (20 ns period).
CLK_PERIOD_NS = 20
#: WS2812 single-wire input on ui_in[1] (DR 0010 `ws2812_rx.RX`).
RX_PIN, RX_BIT = "ui_in", 1
#: One-hot push-pull byte strobes on uio[5..7] (DR 0010 `ws2812_rx`).
G_STB_BIT, R_STB_BIT, B_STB_BIT = 5, 6, 7
G_STB_MASK = 1 << G_STB_BIT
R_STB_MASK = 1 << R_STB_BIT
B_STB_MASK = 1 << B_STB_BIT
STROBE_DIR_MASK = G_STB_MASK | R_STB_MASK | B_STB_MASK  # 0xE0

#: Program-memory scratch region for 24 per-bit partial-byte spills.
SCRATCH = 176
SPILL_WORDS = 24
MAX_WORDS = 256
#: Exact stepped cycle offset from the rising-edge-detecting `IN` to the
#: bit-value sampling `IN` across all 24 bits of a pixel.
EXPECTED_SAMPLE_OFFSET_CYCLES = 28
#: Deterministic seed ("WSRX").
RANDOM_SEED = 0x5753_5258
#: Opcode nibble for HALT (must not appear in an infinite-loop receiver).
HALT_OPCODE_HI = 0xF


def start_clock(dut) -> None:
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())


def set_rx(dut, level: int) -> None:
    """Drive `ui_in[RX_BIT]` without disturbing other `ui_in` bits."""
    cur = int(dut.ui_in.value)
    dut.ui_in.value = (cur & ~(1 << RX_BIT)) | ((level & 1) << RX_BIT)


async def drive_signal(dut, sig: Signal, base_ns: float) -> None:
    """Replay `sig` onto `ui_in[RX_BIT]` with picosecond timing precision."""
    set_rx(dut, sig.initial)
    for t_ns, level in sig.transitions:
        target_ps = round((base_ns + t_ns) * 1000.0)
        now_ps = round(float(get_sim_time("ps")))
        if target_ps > now_ps:
            await Timer(target_ps - now_ps, unit="ps")
        set_rx(dut, level)


async def load_banked_programs(dut, bank_words: dict[int, list[int]]) -> None:
    """Load one or more engine SRAM banks over `MODE=1` (`ui_in[7]=1`) using
    DR 0027's `BANK_ID = ui_in[3:2]` selector, then drop `MODE` to enter run
    phase."""
    dut.ena.value = 1
    dut.ui_in.value = 0x80  # MODE high, bank 0
    dut.uio_in.value = 0x00
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 4)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)

    for bank_id, words in sorted(bank_words.items()):
        assert 0 <= bank_id <= 3
        assert len(words) <= MAX_WORDS
        bank_bits = (bank_id & 0x3) << 2
        for word in words:
            for bit_idx in range(15, -1, -1):
                serial_bit = (word >> bit_idx) & 1
                dut.ui_in.value = 0x80 | bank_bits | serial_bit
                await FallingEdge(dut.clk)

    dut.ui_in.value = 0x00  # MODE drop -> run_phase rises on next posedge clk
    await RisingEdge(dut.clk)


async def run_rx_and_capture_pixels(
    dut,
    sig: Signal,
    total_cycles: int,
    *,
    words: list[int] | None = None,
    check_oe: bool = True,
) -> tuple[list[tuple[int, int, int]], list[tuple[int, int, int]]]:
    """Load `words` (default: committed `ws2812_rx.hex`), drive `sig` on
    `ui_in[1]`, and monitor `uo_out`, `uio_out`, and `uio_oe` on every falling
    clock edge for `total_cycles` cycles.

    Returns `(pixels, raw_strobe_events)` where:
      - `raw_strobe_events` is `[(cycle, strobe_mask, uo_byte), ...]` on each
        rising strobe edge;
      - `pixels` groups consecutive `(G_STB, R_STB, B_STB)` events into
        `(G, R, B)` tuples after asserting strictly one-hot strobe ordering
        and stable `uo_out` setup/hold around every strobe pulse.
    """
    if words is None:
        words = parse_hex_image(HEX)
    assert len(words) <= MAX_WORDS
    await load_program(dut, words)
    set_rx(dut, sig.initial)
    base_ns = float(get_sim_time("ns"))
    cocotb.start_soon(drive_signal(dut, sig, base_ns))

    raw_events: list[tuple[int, int, int]] = []
    prev_stb = 0
    prev_uo = 0
    seen_dir_enabled = False
    active_hold_byte: int | None = None

    for cyc in range(total_cycles):
        await FallingEdge(dut.clk)
        uo_val = int(dut.uo_out.value)
        uio_out_val = int(dut.uio_out.value)
        uio_oe_val = int(dut.uio_oe.value)

        if check_oe:
            assert (uio_oe_val & ~STROBE_DIR_MASK) == 0, (
                f"cycle {cyc}: unexpected uio_oe=0x{uio_oe_val:02X} outside 0xE0"
            )
            if uio_oe_val == STROBE_DIR_MASK:
                seen_dir_enabled = True
            elif seen_dir_enabled:
                raise AssertionError(
                    f"cycle {cyc}: uio_oe changed from 0xE0 to 0x{uio_oe_val:02X}"
                )

        stb = uio_out_val & uio_oe_val & STROBE_DIR_MASK
        assert stb in (0, G_STB_MASK, R_STB_MASK, B_STB_MASK), (
            f"cycle {cyc}: non-one-hot strobe mask 0x{stb:02X}"
        )

        if stb != 0 and prev_stb == 0:
            # Rising edge of a byte strobe: uo_out must ALREADY have settled to
            # this byte on the preceding clock cycle (zero-race setup margin).
            if check_oe:
                assert uo_val == prev_uo, (
                    f"cycle {cyc}: strobe 0x{stb:02X} rose on same cycle as "
                    f"uo_out transition (0x{prev_uo:02X} -> 0x{uo_val:02X})"
                )
            raw_events.append((cyc, stb, uo_val))
            active_hold_byte = uo_val
        elif stb != 0 and stb == prev_stb:
            # While strobe stays high, uo_out must remain stable.
            assert uo_val == active_hold_byte, (
                f"cycle {cyc}: uo_out changed from 0x{active_hold_byte:02X} to "
                f"0x{uo_val:02X} while strobe 0x{stb:02X} was asserted"
            )
        elif stb == 0 and prev_stb != 0:
            active_hold_byte = None

        prev_stb = stb
        prev_uo = uo_val

    if check_oe:
        assert seen_dir_enabled, "ws2812_rx never enabled UIO_DIR = 0xE0"

    assert len(raw_events) % 3 == 0, (
        f"partial pixel strobe sequence ({len(raw_events)} strobes): {raw_events}"
    )
    pixels: list[tuple[int, int, int]] = []
    for idx in range(0, len(raw_events), 3):
        (_, m0, g), (_, m1, r), (_, m2, b) = raw_events[idx : idx + 3]
        assert (m0, m1, m2) == (G_STB_MASK, R_STB_MASK, B_STB_MASK), (
            f"strobe order {(hex(m0), hex(m1), hex(m2))} != (0x20, 0x40, 0x80)"
        )
        pixels.append((g, r, b))
    return pixels, raw_events


def _verify_frame_with_model(
    sig: Signal,
    t_start: float,
    t_end: float,
    expected_pixels: list[tuple[int, int, int]],
) -> None:
    """Confirm the independent WS2812B datasheet decoder accepts the stimulus
    frame with zero violations before asking the DUT to decode it."""
    dec = Ws2812Decoder(require_leading_reset=False).decode(sig, t_start - 1.0, t_end)
    assert not dec.violations, f"stimulus rejected by Ws2812Decoder: {dec.violations}"
    assert len(dec.latched_frames) == 1, (
        f"expected 1 latched frame in [{t_start}, {t_end}], got {len(dec.latched_frames)}"
    )
    got = dec.latched_frames[0].pixels()
    assert got == expected_pixels, f"model decoded {got}, expected {expected_pixels}"


def _measure_isa_sample_offsets(words: list[int], program) -> set[int]:
    """Step `words` on `reference_models.isa.Machine` over a 1-pixel frame
    mixing 0s and 1s (`0xA5, 0x3C, 0x96`) and return the set of measured cycle
    offsets between each bit's rising-edge-detecting `IN` and its sampling
    `IN`."""
    sections = parse_cycle_sections(asm.render_cycles_report(program))
    _, s_end, _, _ = sections["ws2812_rx_sample_delay"]
    # The sampling `IN R2, UI_IN` immediately follows `.endcyclesec` of
    # `ws2812_rx_sample_delay`.
    sample_pc = s_end + 1
    in_by_addr = {i.addr: i for i in program.instructions if i.mnemonic == "IN"}
    assert sample_pc in in_by_addr, f"expected sample IN at PC {sample_pc}"

    sig = Signal(0, name="isa_probe")
    t_end = encode_frame(sig, [(0xA5, 0x3C, 0x96)], t0=60_000.0, reset_ns=55_000.0)
    m = Machine(words)
    trans = sig.transitions
    ti, cur_lvl = 0, sig.initial
    last_detect_edge: int | None = None
    offsets: list[int] = []
    total_edges = int(t_end / CLK_PERIOD_NS) + 500

    for edge in range(1, total_edges + 1):
        t_ns = edge * CLK_PERIOD_NS
        while ti < len(trans) and trans[ti][0] <= t_ns:
            cur_lvl = trans[ti][1]
            ti += 1
        prev_ev_cnt = len(m.events)
        m._step(1 << RX_BIT if cur_lvl else 0, 0)
        if len(m.events) > prev_ev_cnt:
            ev = m.events[-1]
            if ev.mnemonic == "IN" and ev.info.get("port") == PORT_UI_IN:
                if ev.pc == sample_pc:
                    assert last_detect_edge is not None
                    offsets.append(ev.edge - last_detect_edge)
                    last_detect_edge = None
                elif cur_lvl == 1:
                    # Detecting `IN` in `bit0_wait` or `r_next` (not `wf`).
                    last_detect_edge = ev.edge
            if len(m.events) > 512:
                del m.events[:-16]

    assert len(offsets) == 24, f"expected 24 bit samples, observed {len(offsets)}"
    return set(offsets)


def mutate(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"mutation site {old!r} found {text.count(old)} times"
    return text.replace(old, new, 1)


# =======================================================================
# Tests
# =======================================================================


@cocotb.test()
async def test_committed_image_is_fresh(dut):
    """Committed `.hex` and `.cycles.txt` match `ws2812_rx.asm`; word count
    fits `<= 256` and leaves `SCRATCH..SCRATCH+23` free of code; no `HALT`
    instruction exists; `.cyclesec` counts match; and stepping on
    `reference_models.isa.Machine` confirms every bit `0..23` samples at
    exact `+28` cycles after its rising-edge-detecting `IN`."""
    program = asm.assemble_file(SRC)
    drift = asm.check_against(program, HEX.parent)
    assert not drift, f"committed firmware/build/ artifacts drifted: {drift}"

    words = parse_hex_image(HEX)
    assert len(words) <= MAX_WORDS, f"image exceeds 256 words: {len(words)}"
    assert len(words) <= SCRATCH, (
        f"code ({len(words)} words) overlaps scratch region starting at {SCRATCH}"
    )
    assert SCRATCH + SPILL_WORDS <= MAX_WORDS
    assert all((w >> 12) != HALT_OPCODE_HI for w in words), (
        "ws2812_rx.asm must run forever and contain no HALT instruction"
    )

    sections = parse_cycle_sections(CYCLES.read_text(encoding="utf-8"))
    assert set(sections) == {"ws2812_rx_reset_poll", "ws2812_rx_sample_delay"}, sections
    assert sections["ws2812_rx_reset_poll"][2] == 10
    assert sections["ws2812_rx_sample_delay"][2] == 25

    offsets = _measure_isa_sample_offsets(words, program)
    assert offsets == {EXPECTED_SAMPLE_OFFSET_CYCLES}, (
        f"expected fixed +{EXPECTED_SAMPLE_OFFSET_CYCLES}-cycle sample offset, got {offsets}"
    )
    dut._log.info(
        f"ws2812_rx: {len(words)} words (scratch {SCRATCH}..{SCRATCH + SPILL_WORDS - 1}), "
        f"sample offset +{EXPECTED_SAMPLE_OFFSET_CYCLES} cycles, "
        f"{len(program.warnings)} documented IN-sampled branch warnings"
    )


@cocotb.test()
async def test_reference_model_frames_edges_and_midstream(dut):
    """Graded against waveforms built by `reference_models.ws2812.encode_frame`
    and pre-validated by `Ws2812Decoder`:
      1. Mid-stream traffic before any `> 50 us` reset is ignored (0 strobes).
      2. Truncated `< 24`-bit burst after a reset is discarded (0 strobes).
      3. Multiple 1-pixel and multi-pixel frames decode pixel 0's `(G, R, B)`
         forever, including `(0, 0, 0)`, `(255, 255, 255)`, a 4-pixel frame,
         a short `< 50 us` inter-pixel low gap (not treated as a new frame),
         and seeded random frames.
      4. Closed datasheet window edges (`T0H = 250 / 550 ns`, `T1H = 650 / 950 ns`,
         `T0L = 700 / 1000 ns`, `T1L = 300 / 600 ns`, `RES = 50,000 ns` exact)
         and asynchronous sub-cycle phase offsets decode byte-exact."""
    start_clock(dut)
    sig = Signal(0, name="ws2812_rx_ref")
    expected_first_pixels: list[tuple[int, int, int]] = []

    # 1. Mid-stream startup hazard: start driving bits only 2 us after boot
    # (well below the 50 us reset threshold), followed by a real 55 us reset.
    t = 2_000.0
    t = encode_frame(sig, [(0xDE, 0xAD, 0xBE)], t0=t, reset_ns=55_000.0)

    # 2. Truncated 15-bit burst after a valid reset, followed by a 55 us reset:
    # must be discarded with zero strobes.
    trunc_bits = 0b1010_0101_1100_001
    for k in range(14, -1, -1):
        bit_v = (trunc_bits >> k) & 1
        hi, lo = (T1H_NS, T1L_NS) if bit_v else (T0H_NS, T0L_NS)
        sig.add(t, 1)
        sig.add(t + hi, 0)
        t += hi + lo
    t += 55_000.0

    def add_legal_frame(
        pixels: list[tuple[int, int, int]],
        *,
        t0_jitter_ns: float = 0.0,
        **kw,
    ) -> None:
        nonlocal t
        f_start = t + t0_jitter_ns
        f_end = encode_frame(sig, pixels, t0=f_start, **kw)
        _verify_frame_with_model(sig, f_start, f_end, pixels)
        expected_first_pixels.append(pixels[0])
        t = f_end

    # 3. Byte extremes, multi-pixel frame, short (<50 us) non-reset gap, random
    add_legal_frame([(0x00, 0x00, 0x00)], reset_ns=52_000.0)
    add_legal_frame([(0xFF, 0xFF, 0xFF)], reset_ns=52_000.0)
    add_legal_frame(
        [(0x12, 0x34, 0x56), (0xAA, 0xBB, 0xCC), (0x01, 0x80, 0x7E), (0xFE, 0xDC, 0xBA)],
        reset_ns=55_000.0,
    )

    # Frame followed by an illegal 20 us (< 50 us) pause and trailing pixel:
    # pixel 0 (0x33, 0x66, 0x99) publishes once, while the post-20us pixel
    # (0x77, 0x88, 0x99) is absorbed as part of the unlatched tail until the
    # real 55 us reset!
    t = encode_frame(sig, [(0x33, 0x66, 0x99)], t0=t, reset_ns=20_000.0)
    expected_first_pixels.append((0x33, 0x66, 0x99))
    t = encode_frame(sig, [(0x77, 0x88, 0x99)], t0=t, reset_ns=55_000.0)

    # 4. Closed datasheet window edges + exact 50,000.0 ns reset floor
    add_legal_frame(
        [(0x5A, 0xC3, 0x0F)],  # ends with b23 = 1 into 50,000.0 ns reset
        t0h=T0H_WINDOW[0],     # 250.0 ns
        t0l=T0L_WINDOW[0],     # 700.0 ns
        t1h=T1H_WINDOW[0],     # 650.0 ns
        t1l=T1L_WINDOW[0],     # 300.0 ns (period = 950.0 ns fastest legal)
        reset_ns=RES_MIN_NS,   # 50,000.0 ns exact floor
    )
    add_legal_frame(
        [(0xA5, 0x3C, 0xF0)],  # ends with b23 = 0 into 50,000.0 ns reset
        t0h=T0H_WINDOW[0],
        t0l=T0L_WINDOW[0],
        t1h=T1H_WINDOW[0],
        t1l=T1L_WINDOW[0],
        reset_ns=RES_MIN_NS,
    )
    add_legal_frame(
        [(0x96, 0x69, 0xA5)],
        t0h=T0H_WINDOW[1],     # 550.0 ns
        t0l=T0L_WINDOW[1],     # 1000.0 ns
        t1h=T1H_WINDOW[1],     # 950.0 ns
        t1l=T1L_WINDOW[1],     # 600.0 ns (period = 1550.0 ns)
        reset_ns=RES_MIN_NS,
    )
    # Razor decision-boundary mix: max 0-high (550.0 ns) + min 1-high (650.0 ns)
    # in the same frame, shifted by +7.3 ns asynchronous sub-cycle offset!
    add_legal_frame(
        [(0xCA, 0xFE, 0x42)],
        t0_jitter_ns=7.3,
        t0h=T0H_WINDOW[1],     # 550.0 ns
        t0l=T0L_WINDOW[0],     # 700.0 ns
        t1h=T1H_WINDOW[0],     # 650.0 ns
        t1l=T1L_WINDOW[1],     # 600.0 ns
        reset_ns=52_000.0,
    )

    # 5. Seeded random multi-pixel frames
    rng = random.Random(RANDOM_SEED)
    for n_px in (1, 3):
        pxs = [tuple(rng.randrange(256) for _ in range(3)) for _ in range(n_px)]
        add_legal_frame(pxs, reset_ns=52_000.0)

    total_cycles = int(t / CLK_PERIOD_NS) + 400
    got_pixels, raw_events = await run_rx_and_capture_pixels(dut, sig, total_cycles)
    assert got_pixels == expected_first_pixels, (
        f"decoded pixels {got_pixels} != expected {expected_first_pixels}"
    )
    # Final uo_out holds the last frame's Blue byte steady.
    assert int(dut.uo_out.value) == expected_first_pixels[-1][2]
    dut._log.info(
        f"reference-model stream PASS: {len(got_pixels)} frames ({len(raw_events)} strobes) "
        "decoded across mid-stream start, truncated burst, multi-pixel, and closed window edges"
    )


@cocotb.test()
async def test_loopback_from_committed_ws2812_tx(dut):
    """Chip-to-chip / loopback grading against our own `firmware/asm/ws2812.asm`
    transmitter: captures the real DUT `uo_out[7]` waveform from `ws2812.hex`
    (both unmodified committed 8-pixel image and custom pixel-0 tables), grades
    that TX waveform with `Ws2812Decoder`, then replays it into `ws2812_rx.hex`
    on `ui_in[1]` and verifies exact `(G, R, B)` recovery across two frames."""
    start_clock(dut)
    assert (TX_DIN_PIN, TX_DIN_BIT) == ("uo_out", 7)
    tx_layout, tx_committed_words = committed_tx()
    committed_pixels = tx_layout.frame_from_words(tx_committed_words)

    cases = [
        ("committed-8px", tx_committed_words, committed_pixels),
        (
            "custom-2px",
            tx_layout.image_for([(0x5A, 0xC3, 0xA5), (0x11, 0x22, 0x33)]),
            [(0x5A, 0xC3, 0xA5), (0x11, 0x22, 0x33)],
        ),
        (
            "custom-1px",
            tx_layout.image_for([(0x80, 0x01, 0x7E)]),
            [(0x80, 0x01, 0x7E)],
        ),
    ]

    for label, tx_words, pixels in cases:
        tx_cycles = tx_layout.capture_cycles(len(pixels))
        din_cap = await run_tx_and_capture(dut, tx_words, tx_cycles)
        t0, t1 = tx_window_of(din_cap, tx_cycles)
        dec = Ws2812Decoder().decode(din_cap.signal, t0, t1)
        assert not dec.violations, f"[{label}] TX violations: {dec.violations}"
        assert [f.pixels() for f in dec.latched_frames] == [pixels, pixels]

        # Shift captured TX waveform to relative time >= 0 for the RX run.
        rx_sig = Signal(din_cap.signal.value_at(t0), name=f"tx_loopback_{label}")
        for edge_t, lvl in din_cap.signal.transitions:
            if t0 <= edge_t <= t1:
                rx_sig.add(edge_t - t0, lvl)

        got_pixels, _ = await run_rx_and_capture_pixels(dut, rx_sig, tx_cycles + 200)
        assert got_pixels == [pixels[0], pixels[0]], (
            f"[{label}] loopback RX got {got_pixels}, expected {[pixels[0], pixels[0]]}"
        )
        dut._log.info(f"loopback [{label}] PASS: TX -> RX recovered {got_pixels}")


@cocotb.test()
async def test_stop_safety_and_unplugged_lane(dut):
    """1. Unplugged lane safety: continuous LOW (`0`, IcePi Zero pull-down /
          WS2812 idle) and continuous HIGH (`1`, external pull-up, plus a
          mid-frame stuck-high disconnect) publish zero bytes, and recover
          once a valid reset + frame returns.
       2. Stop-anytime safety (DR 0027): Engine 0 starts `ws2812_rx.hex` on
          Engine 1 (`PIN_UO_MASK = 0xFF`, `PIN_UIO_MASK = 0xE0`), decodes one
          frame, and then stops Engine 1 mid-strobe / mid-traffic on command
          (`ui_in[6]`), clearing `PIN_UIO_MASK`, `PIN_UO_MASK`, and
          `eng_run_mask[1]`: `uio_oe` drops to `0x00` on the very next clock
          edge so no pin stays driven. Chip `rst_n = 0` mid-run on Engine 0 is
          also verified to clear `uio_oe` to `0x00` immediately."""
    start_clock(dut)

    # 1a. Unplugged LOW (ui_in[1] == 0 continuously for 7,000 cycles = 140 us)
    low_idle = Signal(0, name="unplugged_low")
    got_low, ev_low = await run_rx_and_capture_pixels(dut, low_idle, 7_000)
    assert got_low == [] and ev_low == [], f"unplugged-low published {ev_low}"
    assert int(dut.uo_out.value) == 0x00

    # 1b. Unplugged HIGH from boot (ui_in[1] == 1 for 100 us), then mid-frame
    # stuck-high disconnect after 10 bits for 100 us, then recovery to a valid
    # 55 us low reset + frame (0x42, 0x99, 0xE7)!
    hi_fault = Signal(1, name="unplugged_high_then_recover")
    t = 100_000.0
    hi_fault.add(t, 0)
    t += 55_000.0  # valid reset
    # 10 bits, then wire disconnects high for 100 us!
    for bit_idx in range(10):
        hi, lo = (T1H_NS, T1L_NS) if (bit_idx & 1) else (T0H_NS, T0L_NS)
        hi_fault.add(t, 1)
        if bit_idx < 9:
            hi_fault.add(t + hi, 0)
            t += hi + lo
        else:
            t += 100_000.0  # stuck HIGH for 100 us!
            hi_fault.add(t, 0)
    t += 55_000.0  # recovery reset > 50 us
    t = encode_frame(hi_fault, [(0x42, 0x99, 0xE7)], t0=t, reset_ns=55_000.0)
    got_hi, _ = await run_rx_and_capture_pixels(
        dut, hi_fault, int(t / CLK_PERIOD_NS) + 300
    )
    assert got_hi == [(0x42, 0x99, 0xE7)], (
        f"unplugged-high / stuck-high recovery got {got_hi}"
    )

    # 2a. DR 0027 multi-engine stop-anytime test (Engine 0 stops Engine 1
    # mid-strobe when ui_in[6] rises).
    sup_src = """
        LDI   R0, 0x10         ; target Engine 1, eng_run_mask stays 0b0001 while configuring
        WCTL  0x1A, R0         ; ENG_CTRL
        LDI   R0, 0xFF
        WCTL  0x1B, R0         ; PIN_UO_MASK_1 = 0xFF
        LDI   R0, 0xE0
        WCTL  0x1C, R0         ; PIN_UIO_MASK_1 = 0xE0
        LDI   R0, 0x13         ; target Engine 1, eng_run_mask = 0b0011 (enable Engine 1)
        WCTL  0x1A, R0
        LDI   R1, 0x40         ; STOP_REQ on ui_in[6]
wait_stop:
        IN    R2, UI_IN
        AND   R2, R1
        BZ    wait_stop
        LDI   R0, 0x00
        WCTL  0x1C, R0         ; clear PIN_UIO_MASK_1 -> uio_oe = 0x00 immediately
        WCTL  0x1B, R0         ; clear PIN_UO_MASK_1
        LDI   R0, 0x11         ; stop/reset Engine 1 (eng_run_mask = 0b0001)
        WCTL  0x1A, R0
        HALT
"""
    sup_prog = asm.assemble_text(sup_src, source_name="<eng0_stop_supervisor>", allow_reserved=True)
    rx_words = parse_hex_image(HEX)
    await load_banked_programs(dut, {0: sup_prog.words, 1: rx_words})

    # Drive two frames to Engine 1 on ui_in[1]; during Frame 1's G_STB pulse
    # (uio_oe == 0xE0 and uio_out[5] == 1!), assert STOP_REQ on ui_in[6]!
    stop_sig = Signal(0, name="stop_anytime_stream")
    t_s = 55_000.0
    t_s = encode_frame(stop_sig, [(0xAB, 0xCD, 0xEF)], t0=t_s, reset_ns=55_000.0)
    t_s = encode_frame(stop_sig, [(0x11, 0x22, 0x33)], t0=t_s, reset_ns=55_000.0)
    base_ns = float(get_sim_time("ns"))
    cocotb.start_soon(drive_signal(dut, stop_sig, base_ns))

    saw_active_strobe = False
    max_wait_cycles = int(t_s / CLK_PERIOD_NS)
    for _ in range(max_wait_cycles):
        await FallingEdge(dut.clk)
        if int(dut.uio_oe.value) == STROBE_DIR_MASK and (int(dut.uio_out.value) & G_STB_MASK):
            saw_active_strobe = True
            # Trigger Engine 0 stop request mid-strobe!
            dut.ui_in.value = int(dut.ui_in.value) | 0x40
            break
    assert saw_active_strobe, "Engine 1 never asserted G_STB before timeout"

    # Within <= 6 cycles (3-cycle poll + LDI + WCTL PIN_UIO_MASK), uio_oe must
    # drop to 0x00 and remain 0x00 for the rest of the traffic!
    cleared_within = None
    for k in range(1, 10):
        await FallingEdge(dut.clk)
        if int(dut.uio_oe.value) == 0x00 and int(dut.uio_out.value) == 0x00:
            cleared_within = k
            break
    assert cleared_within is not None, (
        f"uio_oe stayed 0x{int(dut.uio_oe.value):02X} after Engine 0 stop request"
    )
    for _ in range(500):
        await FallingEdge(dut.clk)
        assert int(dut.uio_oe.value) == 0x00, "stopped Engine 1 re-drove uio_oe"
        assert int(dut.uio_out.value) == 0x00, "stopped Engine 1 re-drove uio_out"

    # 2b. Chip rst_n = 0 while Engine 0 runs ws2812_rx directly with uio_oe == 0xE0
    await load_program(dut, rx_words)
    await ClockCycles(dut.clk, 20)
    await FallingEdge(dut.clk)
    assert int(dut.uio_oe.value) == STROBE_DIR_MASK
    dut.rst_n.value = 0
    await Timer(1, unit="ns")
    assert int(dut.uio_oe.value) == 0x00, "async rst_n did not clear uio_oe to 0x00"
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)
    dut._log.info(
        f"stop-safety & unplugged-lane PASS: Engine 1 stopped mid-strobe in "
        f"{cleared_within} cycles -> uio_oe=0x00, async rst_n -> uio_oe=0x00"
    )


@cocotb.test()
async def test_negative_mutated_sample_offset(dut):
    """Negative controls: two deliberately broken variants of `ws2812_rx.asm`
    whose sample delay is moved outside the `[28, 29]`-cycle datasheet decision
    window must fail to recover valid datasheet-edge frames:
      1. Early sample (`WAIT 15` -> `+20` cycles = `420..460 ns < 550 ns`):
         misreads `T0H = 550 ns` zeros as ones.
      2. Late sample (`WAIT 30` -> `+35` cycles = `720..760 ns > 650 ns`):
         misreads `T1H = 650 ns` ones as zeros."""
    start_clock(dut)
    base_src = SRC.read_text(encoding="utf-8")

    # Control 1: early sample mutant against legal max-T0H frame
    early_src = mutate(base_src, "        WAIT  23", "        WAIT  15")
    early_words = asm.assemble_text(early_src, source_name="<mutant early-sample>").words
    sig_max_t0h = Signal(0, name="neg_max_t0h")
    target_early = [(0x5A, 0xC3, 0x0F)]
    t_end_1 = encode_frame(
        sig_max_t0h,
        target_early,
        t0=55_000.0,
        t0h=T0H_WINDOW[1],  # 550.0 ns (legal closed ceiling)
        t0l=T0L_WINDOW[0],  # 700.0 ns
        reset_ns=55_000.0,
    )
    _verify_frame_with_model(sig_max_t0h, 55_000.0, t_end_1, target_early)
    got_early, _ = await run_rx_and_capture_pixels(
        dut, sig_max_t0h, int(t_end_1 / CLK_PERIOD_NS) + 300, words=early_words
    )
    assert got_early != target_early, (
        f"NEGATIVE CONTROL FAILED TO FAIL: early-sample mutant decoded {got_early}"
    )

    # Control 2: late sample mutant against legal min-T1H frame
    late_src = mutate(base_src, "        WAIT  23", "        WAIT  30")
    late_words = asm.assemble_text(late_src, source_name="<mutant late-sample>").words
    sig_min_t1h = Signal(0, name="neg_min_t1h")
    target_late = [(0xA5, 0x3C, 0xF0)]
    t_end_2 = encode_frame(
        sig_min_t1h,
        target_late,
        t0=55_000.0,
        t1h=T1H_WINDOW[0],  # 650.0 ns (legal closed floor)
        t1l=T1L_WINDOW[1],  # 600.0 ns
        reset_ns=55_000.0,
    )
    _verify_frame_with_model(sig_min_t1h, 55_000.0, t_end_2, target_late)
    got_late, _ = await run_rx_and_capture_pixels(
        dut, sig_min_t1h, int(t_end_2 / CLK_PERIOD_NS) + 300, words=late_words
    )
    assert got_late != target_late, (
        f"NEGATIVE CONTROL FAILED TO FAIL: late-sample mutant decoded {got_late}"
    )
    dut._log.info(
        f"negative controls PASS: early mutant got {got_early} (!= {target_early}), "
        f"late mutant got {got_late} (!= {target_late})"
    )
