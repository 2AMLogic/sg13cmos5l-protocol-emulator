"""Multi-Engine Demo A (DR 0027): Live Concurrent 3-Engine Protocol Bridge.

Exercises three protocol engines concurrently on the 4-engine `8x4` top
(`tt_um_2amlogic_protocol_emulator`) with zero modifications to
`rtl/protocol_core.v`:

  * Engine 0 (`uo_mask = 0x01`, `ui_in[1]` UART RX): configures disjoint
    `PIN_UO_MASK` ownership (`0x01` / `0x0E` / `0x10`), starts Engines 1 and 2
    via `ENG_CTRL`, receives live external 8N1 UART frames at 100 cycles/bit
    with asynchronous prime-cycle inter-frame gaps, forwards each byte in 1
    clock cycle via `WCTL MBOX_DATA`, and toggles `uo_out[0]`.
  * Engine 1 (`uo_mask = 0x0E`: `CS_n = uo_out[3]`, `MOSI = uo_out[2]`,
    `SCLK = uo_out[1]`): pops bytes from Engine 0 (`RCTL MBOX_DATA`), forwards
    a copy to Engine 2 (`WCTL MBOX_DATA`), and drives zero-jitter 32-cycle/bit
    SPI Mode 0 frames graded by `verification/reference_models/spi.py`.
  * Engine 2 (`uo_mask = 0x10`: `DOUT = uo_out[4]`): buffers 3 GRB bytes per
    pixel into its private `256x16` SRAM while holding `DOUT` low for >= 50 us,
    then drives zero-jitter 63-cycle/bit WS2812B 800 kHz frames graded by
    `verification/reference_models/ws2812.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge
from cocotb.utils import get_sim_time

BRIDGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = BRIDGE_DIR.parents[2]
if str(REPO_ROOT / "verification") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "verification"))
if str(REPO_ROOT / "firmware" / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))

import asm  # noqa: E402
import loadseq  # noqa: E402
from firmware_artifacts import parse_hex_image  # noqa: E402
from reference_models.spi import MODES, check_burst  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402
from reference_models.ws2812 import Ws2812Decoder  # noqa: E402

CLK_PERIOD_NS = 20
UART_BIT_CYCLES = 100

ENG0_HEX = BRIDGE_DIR / "eng0_uart_rx_supervisor.hex"
ENG1_HEX = BRIDGE_DIR / "eng1_spi_mode0_tx.hex"
ENG2_HEX = BRIDGE_DIR / "eng2_ws2812_tx.hex"


def words_crc16(words: list[int]) -> int:
    body = b"".join(bytes(((w >> 8) & 0xFF, w & 0xFF)) for w in words)
    return loadseq.crc16_xmodem(body)


async def load_multibank_via_loadseq(dut, bank_programs: dict[int, list[int]]) -> None:
    """Drive exact `loadseq.generate_multibank_steps` vectors onto the DUT and
    verify every bank's 16-bit `PM_CRC` on `uo_out` without shifting stray bits."""
    from cocotb.triggers import Timer

    steps = loadseq.generate_multibank_steps(bank_programs)

    # Identify the step index right after each bank's final word commit so we can
    # combinationally probe both ui_in[1]=0 and ui_in[1]=1 before the next clock edge.
    commit_step_for_bank: dict[int, tuple[int, int]] = {}
    cursor = loadseq.RESET_CLOCKS + 1
    for bank in sorted(bank_programs):
        words = bank_programs[bank]
        if not words:
            continue
        cursor += 16 * len(words)
        commit_step_for_bank[cursor - 1] = (bank, words_crc16(words))

    for idx, (ui_in, uio_in, rst_n, ena) in enumerate(steps):
        dut.ui_in.value = ui_in
        dut.uio_in.value = uio_in
        dut.rst_n.value = rst_n
        dut.ena.value = ena
        await RisingEdge(dut.clk)
        if idx in commit_step_for_bank:
            bank, exp_crc = commit_step_for_bank[idx]
            bank_bits = (bank & 0x3) << 2
            await Timer(1, unit="ns")
            dut.ui_in.value = 0x80 | bank_bits | 0x00
            await Timer(1, unit="ns")
            got_lo = int(dut.uo_out.value)
            dut.ui_in.value = 0x80 | bank_bits | 0x02
            await Timer(1, unit="ns")
            got_hi = int(dut.uo_out.value)
            got_crc = (got_hi << 8) | got_lo
            assert got_crc == exp_crc, (
                f"bank {bank} PM_CRC mismatch during MODE=1: "
                f"got 0x{got_crc:04X}, expected 0x{exp_crc:04X}"
            )

    # Hold UART RX idle high on ui_in[1] once run_phase begins
    dut.ui_in.value = 0x02


async def send_uart_8n1_byte(dut, byte_val: int, bit_cycles: int) -> None:
    """Transmit one 8N1 UART frame (LSB-first) on `ui_in[1]`."""
    bits = [0] + [(byte_val >> i) & 1 for i in range(8)] + [1]
    for b in bits:
        dut.ui_in.value = (b & 1) << 1
        for _ in range(bit_cycles):
            await RisingEdge(dut.clk)


@cocotb.test()
async def test_concurrent_uart_spi_ws2812_bridge(dut):
    """Live 3-engine UART RX -> SPI Mode 0 TX -> WS2812B 800 kHz TX bridge
    with 0.000% cross-engine bit-period jitter and disjoint pin masks."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    eng0_words = parse_hex_image(ENG0_HEX)
    eng1_words = parse_hex_image(ENG1_HEX)
    eng2_words = parse_hex_image(ENG2_HEX)

    await load_multibank_via_loadseq(
        dut,
        {0: eng0_words, 1: eng1_words, 2: eng2_words},
    )

    # Confirm post-MODE-drop supervisor reset defaults before Engine 0 reconfigures
    await ReadOnly()
    assert int(dut.eng_run_mask.value) == 0b0001
    assert int(dut.uo_mask_0.value) == 0xFF
    assert int(dut.uo_mask_1.value) == 0x00
    assert int(dut.uo_mask_2.value) == 0x00
    assert int(dut.uo_mask_3.value) == 0x00

    await RisingEdge(dut.clk)
    t_run_start = float(get_sim_time("ns"))

    ack_sig = Signal(initial=0)
    sclk_sig = Signal(initial=0)
    mosi_sig = Signal(initial=0)
    miso_sig = Signal(initial=0)
    cs_sig = Signal(initial=1)
    ws_sig = Signal(initial=0)

    seen_mask_tuples: list[tuple[int, int, int, int]] = []
    uart_active = {"on": False}
    overlap_stats = {
        "uart_and_spi": 0,
        "spi_and_ws2812": 0,
        "all_three": 0,
    }
    stop_capture = {"done": False}
    cs_seen_high = {"armed": False}

    async def monitor_and_check():
        prev_ack = 0
        prev_sclk = 0
        prev_mosi = 0
        prev_cs = 1
        prev_ws = 0
        ws_burst_countdown = 0

        while not stop_capture["done"]:
            await RisingEdge(dut.clk)
            await ReadOnly()
            t_ns = float(get_sim_time("ns"))

            # Check hardware disjoint pin-ownership invariant on EVERY cycle
            uo_masks = (
                int(dut.uo_mask_0.value),
                int(dut.uo_mask_1.value),
                int(dut.uo_mask_2.value),
                int(dut.uo_mask_3.value),
            )
            uio_masks = (
                int(dut.uio_mask_0.value),
                int(dut.uio_mask_1.value),
                int(dut.uio_mask_2.value),
                int(dut.uio_mask_3.value),
            )
            for i in range(4):
                for j in range(i + 1, 4):
                    assert (uo_masks[i] & uo_masks[j]) == 0, (
                        f"uo_mask overlap between engines {i} and {j}: {uo_masks}"
                    )
                    assert (uio_masks[i] & uio_masks[j]) == 0, (
                        f"uio_mask overlap between engines {i} and {j}: {uio_masks}"
                    )
            if not seen_mask_tuples or seen_mask_tuples[-1] != uo_masks:
                seen_mask_tuples.append(uo_masks)

            uo = int(dut.uo_out.value)
            ack = uo & 1
            sclk = (uo >> 1) & 1
            mosi = (uo >> 2) & 1
            cs = (uo >> 3) & 1
            ws = (uo >> 4) & 1

            # Wait until Engine 1 drives CS_n idle-high (0x08) before recording CS
            if cs == 1:
                cs_seen_high["armed"] = True

            if ack != prev_ack:
                ack_sig.add(t_ns, ack)
                prev_ack = ack
            if sclk != prev_sclk:
                sclk_sig.add(t_ns, sclk)
                prev_sclk = sclk
            if mosi != prev_mosi:
                mosi_sig.add(t_ns, mosi)
                prev_mosi = mosi
            if cs_seen_high["armed"] and cs != prev_cs:
                cs_sig.add(t_ns, cs)
                prev_cs = cs
            if ws != prev_ws:
                ws_sig.add(t_ns, ws)
                prev_ws = ws

            if ws == 1:
                ws_burst_countdown = 63  # active within a 63-cycle WS2812 bit cell
            elif ws_burst_countdown > 0:
                ws_burst_countdown -= 1

            spi_on = cs_seen_high["armed"] and (cs == 0)
            ws_on = ws_burst_countdown > 0
            if uart_active["on"] and spi_on:
                overlap_stats["uart_and_spi"] += 1
            if spi_on and ws_on:
                overlap_stats["spi_and_ws2812"] += 1
            if uart_active["on"] and spi_on and ws_on:
                overlap_stats["all_three"] += 1

    mon_task = cocotb.start_soon(monitor_and_check())

    # Allow Engine 0 to partition masks & start Engines 1..2, and Engine 1 to set CS_n=1
    for _ in range(40):
        await RisingEdge(dut.clk)

    # Verify atomic steal-and-clear trajectory occurred cleanly at startup
    assert (0xFF, 0x00, 0x00, 0x00) in seen_mask_tuples
    assert (0xF1, 0x0E, 0x00, 0x00) in seen_mask_tuples
    assert (0xE1, 0x0E, 0x10, 0x00) in seen_mask_tuples
    assert seen_mask_tuples[-1] == (0x01, 0x0E, 0x10, 0x00)

    # Wait 2,000 cycles so Engine 2's initial 57.6 us reset is nearly ready by Byte 2,
    # guaranteeing Pixel 0 bursts on WS2812 while Bytes 3 & 4 arrive on UART and SPI!
    for _ in range(2000):
        await RisingEdge(dut.clk)

    payload = [0xA5, 0x3C, 0x81, 0x5A, 0xF0, 0x0F]
    # Prime-cycle asynchronous inter-frame gaps so UART edges hit mid-SPI and mid-WS2812 bits
    inter_frame_gaps = [37, 53, 19, 83, 29, 41]

    for byte_val, gap in zip(payload, inter_frame_gaps):
        uart_active["on"] = True
        await send_uart_8n1_byte(dut, byte_val, UART_BIT_CYCLES)
        uart_active["on"] = False
        dut.ui_in.value = 0x02
        for _ in range(gap):
            await RisingEdge(dut.clk)

    # Allow Pixel 1's 24-bit WS2812 burst (1,512 cyc) + trailing >= 50 us reset (3,000 cyc)
    for _ in range(6000):
        await RisingEdge(dut.clk)

    stop_capture["done"] = True
    await RisingEdge(dut.clk)
    mon_task.cancel()
    t_run_end = float(get_sim_time("ns"))

    # 1. Engine 0 UART frame-ack bit (uo_out[0]) toggled once per valid UART frame
    assert len(ack_sig.transitions) == len(payload), (
        f"expected {len(payload)} UART ack toggles on uo_out[0], got {len(ack_sig.transitions)}"
    )

    # 2. Engine 1 SPI Mode 0 independent reference-model grading + 0.000% jitter proof
    cs_falls = [t for (t, v) in cs_sig.transitions if v == 0]
    cs_rises = [t for (t, v) in cs_sig.transitions if v == 1]
    assert len(cs_falls) == len(payload) and len(cs_rises) == len(payload), (
        f"expected {len(payload)} SPI CS_n bursts, got falls={len(cs_falls)} rises={len(cs_rises)}"
    )

    decoded_spi_bytes: list[int] = []
    all_sclk_high_ns: list[float] = []
    all_sclk_low_ns: list[float] = []
    all_sclk_period_ns: list[float] = []

    for idx, (t_fall, t_rise) in enumerate(zip(cs_falls, cs_rises)):
        report = check_burst(
            sclk_sig,
            mosi_sig,
            miso_sig,
            cs_sig,
            MODES[0],
            f_clk_hz=50e6,
            t0=t_fall,
            t1=t_rise,
        )
        assert report.ok, f"SPI burst {idx} failed reference model: {report}"
        assert len(report.mosi_bytes) == 1
        decoded_spi_bytes.append(report.mosi_bytes[0])

        edges = [(t, v) for (t, v) in sclk_sig.transitions if t_fall <= t <= t_rise]
        rises = [t for (t, v) in edges if v == 1]
        falls = [t for (t, v) in edges if v == 0]
        assert len(rises) == 8 and len(falls) == 8
        for r_t, f_t in zip(rises, falls):
            all_sclk_high_ns.append(f_t - r_t)
            # Verify positive MOSI setup and hold (>= 16 cycles = 320 ns) at every sampling edge
            mosi_before = mosi_sig.value_at(r_t - 300.0)
            mosi_at = mosi_sig.value_at(r_t)
            mosi_after = mosi_sig.value_at(r_t + 300.0)
            assert mosi_before == mosi_at == mosi_after, (
                f"MOSI setup/hold violated around SCLK rise at {r_t} ns"
            )
        for f_t, next_r_t in zip(falls[:-1], rises[1:]):
            all_sclk_low_ns.append(next_r_t - f_t)
        for r0, r1 in zip(rises[:-1], rises[1:]):
            all_sclk_period_ns.append(r1 - r0)

    assert decoded_spi_bytes == payload, (
        f"SPI Mode 0 decoded bytes {decoded_spi_bytes} != expected {payload}"
    )
    assert set(all_sclk_high_ns) == {320.0}, f"SCLK high jitter detected: {set(all_sclk_high_ns)}"
    assert set(all_sclk_low_ns) == {320.0}, f"SCLK low jitter detected: {set(all_sclk_low_ns)}"
    assert set(all_sclk_period_ns) == {640.0}, (
        f"SCLK period jitter detected: {set(all_sclk_period_ns)}"
    )

    # 3. Engine 2 WS2812B 800 kHz independent reference-model grading + 0.000% jitter proof
    ws_decode = Ws2812Decoder(require_leading_reset=True).decode(
        ws_sig, t_run_start, t_run_end
    )
    assert not ws_decode.violations, f"WS2812 violations: {ws_decode.violations}"
    assert len(ws_decode.latched_frames) == 2, (
        f"expected 2 latched WS2812 frames, got {len(ws_decode.latched_frames)}"
    )
    decoded_pixels = [f.pixels()[0] for f in ws_decode.latched_frames]
    expected_pixels = [(0xA5, 0x3C, 0x81), (0x5A, 0xF0, 0x0F)]
    assert decoded_pixels == expected_pixels, (
        f"WS2812 pixels {decoded_pixels} != expected {expected_pixels}"
    )
    assert set(ws_decode.pulse_widths["T0H"]) == {400.0}, (
        f"WS2812 T0H jitter detected: {set(ws_decode.pulse_widths['T0H'])}"
    )
    assert set(ws_decode.pulse_widths["T1H"]) == {800.0}, (
        f"WS2812 T1H jitter detected: {set(ws_decode.pulse_widths['T1H'])}"
    )
    assert set(ws_decode.pulse_widths["bit"]) == {1260.0}, (
        f"WS2812 bit-period jitter detected: {set(ws_decode.pulse_widths['bit'])}"
    )

    # 4. Confirm genuine simultaneous 3-engine execution occurred on the wires
    assert overlap_stats["uart_and_spi"] >= 500, f"insufficient UART+SPI overlap: {overlap_stats}"
    assert overlap_stats["spi_and_ws2812"] >= 200, (
        f"insufficient SPI+WS2812 overlap: {overlap_stats}"
    )
    assert overlap_stats["all_three"] >= 200, (
        f"expected all 3 protocol engines active simultaneously: {overlap_stats}"
    )


@cocotb.test()
async def test_disjoint_pin_mask_steal_and_cross_engine_isolation(dut):
    """Prove hardware steal-and-clear disjoint pin-ownership crossbar across
    all 4 engines (`0..3`) when non-owning engines actively drive `0xFF`."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    # Secondary engines each drive a distinct pattern on UO_OUT and attempt an
    # illegal non-supervisor write to PIN_UO_MASK (which hardware must ignore!),
    # then write their own PIN_UO_MASK readback into Engine 0's mailbox when asked.
    eng1_src = """
        LDI   R0, 0xAA
        OUT   UO_OUT, R0
        LDI   R1, 0xFF
        WCTL  PIN_UO_MASK, R1   ; non-supervisor write: MUST be ignored!
    hold1:
        JMP   hold1
    """
    eng2_src = """
        LDI   R0, 0x55
        OUT   UO_OUT, R0
        LDI   R1, 0xFF
        WCTL  ENG_CTRL, R1      ; non-supervisor write: MUST be ignored!
    hold2:
        JMP   hold2
    """
    eng3_src = """
        LDI   R0, 0xF0
        OUT   UO_OUT, R0
    hold3:
        JMP   hold3
    """
    eng0_src = """
        LDI   R0, 0x0F
        OUT   UO_OUT, R0

        ; Start all 4 engines with Engine 0 initially owning all 8 bits (0xFF -> uo_out = 0x0F)
        LDI   R1, 0x0F
        WCTL  ENG_CTRL, R1
        WAIT  9

        ; Steal 0x3C for Engine 1 (Engine 1 drives 0xAA -> 0xAA & 0x3C = 0x28;
        ; Engine 0 keeps 0xC3 -> 0x0F & 0xC3 = 0x03 -> uo_out = 0x2B!)
        LDI   R1, 0x90          ; CFG_TARGET_ONLY | target=1
        WCTL  ENG_CTRL, R1
        LDI   R1, 0x3C
        WCTL  PIN_UO_MASK, R1
        WAIT  5

        ; Overlapping steal: grant 0x78 to Engine 2 (Engine 2 drives 0x55 -> 0x55 & 0x78 = 0x50;
        ; steals 0x38 from Engine 1 leaving 0x04 -> 0xAA & 0x04 = 0x00;
        ; steals 0x40 from Engine 0 leaving 0x83 -> 0x0F & 0x83 = 0x03 -> uo_out = 0x53!)
        LDI   R1, 0xA0          ; CFG_TARGET_ONLY | target=2
        WCTL  ENG_CTRL, R1
        LDI   R1, 0x78
        WCTL  PIN_UO_MASK, R1
        WAIT  5

        ; Overlapping steal: grant 0xE0 to Engine 3 (Engine 3 drives 0xF0 -> 0xF0 & 0xE0 = 0xE0;
        ; steals 0x60 from Engine 2 leaving 0x18 -> 0x55 & 0x18 = 0x10;
        ; Engine 1 still has 0x04 -> 0x00;
        ; steals 0x80 from Engine 0 leaving 0x03 -> 0x0F & 0x03 = 0x03 -> uo_out = 0xF3!)
        LDI   R1, 0xB0          ; CFG_TARGET_ONLY | target=3
        WCTL  ENG_CTRL, R1
        LDI   R1, 0xE0
        WCTL  PIN_UO_MASK, R1
        HALT
    """

    banks = {
        0: asm.assemble_text(eng0_src, "<eng0>").words,
        1: asm.assemble_text(eng1_src, "<eng1>").words,
        2: asm.assemble_text(eng2_src, "<eng2>").words,
        3: asm.assemble_text(eng3_src, "<eng3>").words,
    }
    await load_multibank_via_loadseq(dut, banks)

    seen_uo: list[int] = []
    for _ in range(45):
        await RisingEdge(dut.clk)
        await ReadOnly()
        masks = [
            int(dut.uo_mask_0.value),
            int(dut.uo_mask_1.value),
            int(dut.uo_mask_2.value),
            int(dut.uo_mask_3.value),
        ]
        for i in range(4):
            for j in range(i + 1, 4):
                assert (masks[i] & masks[j]) == 0
        v = int(dut.uo_out.value)
        if not seen_uo or seen_uo[-1] != v:
            seen_uo.append(v)

    assert seen_uo == [0x00, 0x0F, 0x2B, 0x53, 0xF3], (
        f"unexpected crossbar output progression: {[hex(x) for x in seen_uo]}"
    )
    assert int(dut.eng_run_mask.value) == 0x0F
    assert (
        int(dut.uo_mask_0.value),
        int(dut.uo_mask_1.value),
        int(dut.uo_mask_2.value),
        int(dut.uo_mask_3.value),
    ) == (0x03, 0x04, 0x18, 0xE0)
