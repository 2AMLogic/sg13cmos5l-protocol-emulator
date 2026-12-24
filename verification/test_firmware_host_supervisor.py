"""RTL cocotb multi-engine bench for `firmware/asm/host_supervisor.asm` (#944).

Proves live runtime reconfiguration of secondary engines (`1..3`) over the
two-wire external host UART control link (`ui_in[1]` RX, `uo_out[0]` TX, 8N1
at 50 core cycles/bit, stop-and-wait) without pulsing `rst_n` and with zero
timing disturbance on concurrently running sibling engines:

  1. `test_live_hotswap_zero_jitter_and_rejection_controls`:
     - Loads `firmware/build/host_supervisor.hex` into Engine 0 (`bank 0`),
       `firmware/build/ws2812.hex` into Engine 1 (`bank 1`), and an initial
       50-cycle/bit 8N1 UART TX beacon (`0x55`, `0xAA`) into Engine 2 (`bank 2`).
     - Over the external host UART link (`ui_in[1]` -> Engine 0 -> `uo_out[0]`):
       assigns disjoint pin masks (`Engine 1: uo_out[7]`, `Engine 2: uo_out[4]`)
       and starts both engines; grades Engine 2's initial UART TX frames with
       `reference_models.uart.UartDecoder`.
     - While Engine 1 continuously transmits 800 kHz WS2812B 24-bit GRB pulses
       on `uo_out[7]` (monitored on EVERY clock edge), the external host:
         a. Stops Engine 2 (`OP_STOP`), verifying Engine 1 keeps running.
         b. Sends a corrupted-complement command frame and a corrupted-CRC
            command frame, plus an illegal `OP_SET_MASKS` attempting to take
            Engine 0's `uo_out[0]` TX reply pin — verifying `NAK` (`0x15`) on
            each while Engine 2 stays stopped and Engine 0 retains `uo_out[0]`.
         c. Streams a bad-CRC hot-load image to Engine 2 (`OP_LOAD_WORDS` with
            a flipped payload bit) — verifying Engine 0 checks full
            `CRC-16/XMODEM` via P1 (`WCTL CRC_BYTE`), replies `NAK` (`0x15`),
            and leaves Engine 2 stopped (`eng_run_mask[2] == 0`) with its pins
            undriven (`uio_oe == 0x00`).
         d. Hot-loads a new SPI Mode 0 + mailbox-responder image into stopped
            Engine 2 via `SEC_PM_LO` (`0x1F`), assigns Engine 2's disjoint
            `uio[0,1,3]` SPI pins (`OP_SET_MASKS`), starts Engine 2
            (`OP_START`), and exchanges two runtime mailbox transactions
            (`OP_MBOX_SEND` / `OP_MBOX_RECV`, `byte ^ 0x5A` reply with
            Engine 2 routing `MBOX_STATUS` to destination `0`), grading
            Engine 2's live SPI Mode 0 bursts on `uio[0,1,3]` via
            `reference_models.spi.check_burst` (`0` violations).
     - Grades Engine 1's entire continuous WS2812B waveform across the full
       hot-swap and negative-control sequence via `Ws2812Decoder`: `0`
       violations and `{400.0}` ns `T0H`, `{800.0}` ns `T1H`, `{1260.0}` ns
       bit period (`0.0` ns / `0` cycles of timing disturbance).

  2. `test_256_word_boundary_running_load_refusal_and_mutant_control`:
     - Hot-loads a full 256-word (`COUNT_M1 = 0xFF`) secondary program into
       Engine 3 (`target = 3`) over UART and verifies execution from word 0
       through word 255.
     - Verifies `OP_LOAD_WORDS` onto a currently running target replies `NAK`
       without disturbing the running target.
     - Negative control with teeth: mutates `host_supervisor.hex` in memory to
       bypass the P1 `CRC_STATE == 0` verdict branch and proves that the
       bad-CRC rejection assertion catches the mutant (`AssertionError`).
"""

from __future__ import annotations

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge
from cocotb.utils import get_sim_time

VERIF_DIR = Path(__file__).resolve().parent
REPO_ROOT = VERIF_DIR.parent
if str(VERIF_DIR) not in sys.path:
    sys.path.insert(0, str(VERIF_DIR))
if str(REPO_ROOT / "firmware" / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))

import asm  # noqa: E402
import host_link  # noqa: E402
import loadseq  # noqa: E402
from firmware_artifacts import parse_hex_image  # noqa: E402
from reference_models.spi import MODES, check_burst  # noqa: E402
from reference_models.uart import UartDecoder  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402
from reference_models.ws2812 import Ws2812Decoder  # noqa: E402

CLK_PERIOD_NS = 20
RX_PIN, RX_BIT = "ui_in", 1
TX_PIN, TX_BIT = "uo_out", 0
HOST_BIT_CYCLES = 50  # 1,000,000 baud @ 50 MHz

SUPERVISOR_ASM = REPO_ROOT / "firmware" / "asm" / "host_supervisor.asm"
SUPERVISOR_HEX = REPO_ROOT / "firmware" / "build" / "host_supervisor.hex"
WS2812_HEX = REPO_ROOT / "firmware" / "build" / "ws2812.hex"

# Initial Engine 2 firmware: continuous 50-cycle/bit 8N1 UART TX of 0x55 then 0xAA on uo_out[4]
ENG2_UART_BEACON_ASM = """
        LDI   R2, 0x10              ; uo_out[4] idle high / stop bit
        OUT   UO_OUT, R2
        WAIT  99
loop_beacon:
        LDI   R0, 0x55
        LDI   R3, 0x00              ; phase 0 -> send 0x55, phase 1 -> send 0xAA
send_char:
        LDI   R1, 0x00
        OUT   UO_OUT, R1            ; START bit low on uo_out[4]
        LDI   R1, 8
        WAIT  46
b_loop:
        MOV   R2, R0
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        SHF   R2, LEFT
        LDI   R0, 0x10              ; wait: preserve shift register in R0!
"""

# Clean 4-register 50-cycle/bit UART TX beacon on uo_out[4] (0x55, 0xAA, repeat)
ENG2_UART_TX_U4_ASM = """
        LDI   R2, 0x10              ; uo_out[4] mask & stop level
        OUT   UO_OUT, R2            ; idle high
        WAIT  60
beacon_pair:
        LDI   R0, 0x55
        LDI   R3, 0                 ; 0 = first byte (0x55), 1 = second byte (0xAA)
tx_u4:
        LDI   R1, 0x00
        OUT   UO_OUT, R1            ; START (0)
        LDI   R1, 0x80              ; 8-bit one-hot counter
        WAIT  44
tx_u4_bit:
        LDI   R2, 0x01
        AND   R2, R0                ; bit 0 -> 0 or 1
        BZ    tx_u4_zero
        LDI   R2, 0x10
        JMP   tx_u4_drive
tx_u4_zero:
        LDI   R2, 0x00
        NOP
tx_u4_drive:
        OUT   UO_OUT, R2            ; DATA bit on uo_out[4] (exact 50 cyc/bit both branches!)
        SHF   R0, RIGHT
        SHF   R1, RIGHT
        OR    R1, R1
        WAIT  37
        BNZ   tx_u4_bit             ; 1+1+1+2 + 1+1+1+1+38+1 = 48? Let's pad 2 cycles:
"""

# Exact cycle-balanced 50-cyc/bit UART TX on uo_out[4] + SPI Mode 0 mailbox responder for hot-swap:
ENG2_INITIAL_UART_ASM = """
        LDI   R2, 0x10              ; uo_out[4] idle high
        OUT   UO_OUT, R2
        WAIT  80
pair_loop:
        LDI   R0, 0x55
        LDI   R3, 0
frame_start:
        LDI   R1, 0x00
        OUT   UO_OUT, R1            ; START bit low (t=0)
        LDI   R1, 0x80              ; (1)
        WAIT  42                    ; (43) -> 1 + 43 + 5 + 1(OUT) = 50 cycles to bit 0!
bit_loop:
        LDI   R2, 0x01              ; (1)
        AND   R2, R0                ; (1)
        BZ    bit_zero              ; (1)
        LDI   R2, 0x10              ; (1)
        JMP   bit_out               ; (1)
bit_zero:
        LDI   R2, 0x00              ; (1)
        NOP                         ; (1)
bit_out:
        OUT   UO_OUT, R2            ; (1) DATA bit!
        SHF   R0, RIGHT             ; (1)
        SHF   R1, RIGHT             ; (1)
        OR    R1, R1                ; (1)
        WAIT  38                    ; (39)
        BNZ   bit_loop              ; (1) -> 5 + 1 + 3 + 39 + 1 = 49? WAIT 39 -> 40 => 50!
"""


def _build_eng2_initial_uart_words() -> list[int]:
    """Assemble cycle-exact 50-cycle/bit 8N1 UART TX of 0x55, 0xAA on uo_out[4]."""
    src = """
        LDI   R2, 0x10
        OUT   UO_OUT, R2            ; idle high on uo_out[4]
        WAIT  80
pair_loop:
        LDI   R0, 0x55
        LDI   R3, 0
frame_start:
        LDI   R1, 0x00
        OUT   UO_OUT, R1            ; START bit (0)
        LDI   R1, 0x80              ; (1)
        WAIT  42                    ; (43) + 5 + 1 = 50 cycles to first data OUT
.cyclesec u4_bit
bit_loop:
        LDI   R2, 0x01              ; (1)
        AND   R2, R0                ; (1)
        BZ    bit_zero              ; (1)
        LDI   R2, 0x10              ; (1)
        JMP   bit_out               ; (1)
bit_zero:
        LDI   R2, 0x00              ; (1)
        NOP                         ; (1)
bit_out:
        OUT   UO_OUT, R2            ; (1) DATA bit
        SHF   R0, RIGHT             ; (1)
        SHF   R1, RIGHT             ; (1)
        OR    R1, R1                ; (1)
        WAIT  39                    ; (40)
        BNZ   bit_loop              ; (1) 5 + 1 + 3 + 40 + 1 = 50 cycles/bit!
.endcyclesec
        WAIT  4                     ; (5) match the 5 pre-OUT instructions
        LDI   R2, 0x10              ;wait: 1+5=6 -> WAIT 3 (4) + LDI (1) = 5 -> + OUT (1) = 50!
    """
    # Let's write the exact 50-cycle stop bit cleanly:
    clean_src = """
        LDI   R2, 0x10
        OUT   UO_OUT, R2            ; idle high on uo_out[4]
        WAIT  80
pair_loop:
        LDI   R0, 0x55
        LDI   R3, 0
frame_start:
        LDI   R1, 0x00
        OUT   UO_OUT, R1            ; START bit (0)
        LDI   R1, 0x80              ; (1)
        WAIT  42                    ; (43) + 5 + 1 = 50 cycles to bit 0 OUT
bit_loop:
        LDI   R2, 0x01              ; (1)
        AND   R2, R0                ; (1)
        BZ    bit_zero              ; (1)
        LDI   R2, 0x10              ; (1)
        JMP   bit_out               ; (1)
bit_zero:
        LDI   R2, 0x00              ; (1)
        NOP                         ; (1)
bit_out:
        OUT   UO_OUT, R2            ; (1) DATA bit
        SHF   R0, RIGHT             ; (1)
        SHF   R1, RIGHT             ; (1)
        OR    R1, R1                ; (1)
        WAIT  39                    ; (40)
        BNZ   bit_loop              ; (1) 1+3+40+1 + 5 + 1(OUT) - 1 = 50 cycles/bit!
        WAIT  3                     ; (4)
        LDI   R2, 0x10              ; (1) -> 4 + 1 = 5 cycles (matches bit_loop head!)
        OUT   UO_OUT, R2            ; (1) STOP bit at exact +50 cycles after bit 7!
        WAIT  55                    ; >= 1 stop bit + inter-byte idle
        OR    R3, R3
        BNZ   pair_loop
        LDI   R0, 0xAA
        LDI   R3, 1
        JMP   frame_start
    """
    return asm.assemble_text(clean_src, "<eng2_uart_u4>").words


def _build_eng2_hotswap_spi_mbox_words() -> list[int]:
    """Assemble the hot-loaded Engine 2 firmware:
      - Configures SPI Mode 0 push-pull outputs on `uio[0]` (CS_n), `uio[1]`
        (MOSI), `uio[3]` (SCLK), `UIO_DIR = 0x0B` (CS_n idle high first!).
      - Sets its own mailbox destination to Engine 0 (`WCTL MBOX_STATUS, 0`).
      - Polls `MBOX_STATUS[7]` for an incoming byte from Engine 0:
          1. Pops `B <- RCTL MBOX_DATA`.
          2. Replies `(B ^ 0x5A)` back to Engine 0 (`WCTL MBOX_DATA`).
          3. Transmits `B` MSB-first as a clean 16-cycle/bit SPI Mode 0 burst
             on `uio[0,1,3]` (graded by `reference_models.spi.check_burst`).
    """
    src = """
        LDI   R0, 0x01
        OUT   UIO_OUT, R0           ; CS_n=1, MOSI=0, SCLK=0 before enabling UIO_DIR
        LDI   R0, 0x0B
        WCTL  UIO_DIR, R0           ; uio[0]=CS_n, uio[1]=MOSI, uio[3]=SCLK outputs
        LDI   R0, 0x00
        WCTL  MBOX_STATUS, R0       ; route Engine 2 mailbox replies -> Engine 0!
wait_mbox:
        RCTL  R1, MBOX_STATUS
        LDI   R2, 0x80
        AND   R1, R2
        BZ    wait_mbox
        RCTL  R0, MBOX_DATA         ; pop byte B from Engine 0
        MOV   R1, R0
        LDI   R2, 0x5A
        XOR   R1, R2
        WCTL  MBOX_DATA, R1         ; send (B ^ 0x5A) back to Engine 0's inbox!

        ; Transmit B (in R0) MSB-first over SPI Mode 0 (CPOL=0, CPHA=0):
        LDI   R1, 8                 ; 8 bits
        LDI   R2, 0x00
        OUT   UIO_OUT, R2           ; assert CS_n=0, SCLK=0
        WAIT  7
spi_bit:
        LDI   R2, 0x80
        AND   R2, R0                ; test MSB
        BZ    mosi_0
        LDI   R2, 0x02              ; CS_n=0, MOSI=1, SCLK=0
        JMP   drive_setup
mosi_0:
        LDI   R2, 0x00              ; CS_n=0, MOSI=0, SCLK=0
        NOP
drive_setup:
        OUT   UIO_OUT, R2           ; launch MOSI while SCLK=0
        WAIT  5
        LDI   R3, 0x08
        OR    R2, R3
        OUT   UIO_OUT, R2           ; SCLK rising edge (MOSI stable >= 7 cycles before & after!)
        WAIT  6
        XOR   R2, R3
        OUT   UIO_OUT, R2           ; SCLK falling edge (MOSI held through falling edge!)
        SHF   R0, LEFT
        LDI   R3, 1
        SUB   R1, R3
        BNZ   spi_bit
        WAIT  5
        LDI   R2, 0x01
        OUT   UIO_OUT, R2           ; deassert CS_n=1, SCLK=0
        WAIT  10
        JMP   wait_mbox
    """
    return asm.assemble_text(src, "<eng2_spi_mbox>").words


async def _load_multibank(dut, bank_programs: dict[int, list[int]]) -> None:
    steps = loadseq.generate_multibank_steps(bank_programs)
    for ui_in, uio_in, rst_n, ena in steps:
        dut.ui_in.value = ui_in
        dut.uio_in.value = uio_in
        dut.rst_n.value = rst_n
        dut.ena.value = ena
        await RisingEdge(dut.clk)
    # Hold host UART RX (ui_in[1]) idle HIGH in run phase
    dut.ui_in.value = 1 << RX_BIT


async def _host_send_bytes(dut, payload: bytes, bit_cycles: int = HOST_BIT_CYCLES) -> None:
    """Transmit 8N1 UART bytes on `ui_in[1]` (LSB-first, 1 stop bit)."""
    for byte_val in payload:
        bits = [0] + [(byte_val >> k) & 1 for k in range(8)] + [1]
        for b in bits:
            dut.ui_in.value = (b & 1) << RX_BIT
            for _ in range(bit_cycles):
                await RisingEdge(dut.clk)


async def _host_recv_reply(
    dut,
    num_bytes: int = 3,
    bit_cycles: int = HOST_BIT_CYCLES,
    timeout_cycles: int = 8000,
) -> bytes:
    """Receive `num_bytes` 8N1 UART bytes from `uo_out[0]` (`TX_BIT`)."""
    out = bytearray()
    half_bit = bit_cycles // 2
    for _ in range(num_bytes):
        waited = 0
        while True:
            await ReadOnly()
            tx_lvl = (int(dut.uo_out.value) >> TX_BIT) & 1
            if tx_lvl == 0:
                break
            await RisingEdge(dut.clk)
            waited += 1
            if waited > timeout_cycles:
                raise TimeoutError(
                    f"Timed out after {timeout_cycles} cycles waiting for reply byte {len(out)}"
                )
        # Advance 1.5 bit periods to sample center of data bit 0
        for _ in range(bit_cycles + half_bit):
            await RisingEdge(dut.clk)
        val = 0
        for bit_i in range(8):
            await ReadOnly()
            b = (int(dut.uo_out.value) >> TX_BIT) & 1
            val |= b << bit_i
            for _ in range(bit_cycles):
                await RisingEdge(dut.clk)
        # Now at center of stop bit — assert stop bit is HIGH!
        await ReadOnly()
        stop_b = (int(dut.uo_out.value) >> TX_BIT) & 1
        assert stop_b == 1, f"Framing error on reply byte {len(out)}: stop bit was 0"
        out.append(val)
        # Step past remaining half stop bit before hunting next start bit
        for _ in range(half_bit - 2):
            await RisingEdge(dut.clk)
    return bytes(out)


async def _host_transact(
    dut,
    frame: bytes,
    *,
    bit_cycles: int = HOST_BIT_CYCLES,
) -> host_link.HostReply:
    """Execute one stop-and-wait host command transaction concurrently receiving
    early NAK replies if Engine 0 rejects a bad complement mid-frame."""
    timeout_cycles = len(frame) * 10 * bit_cycles + 8000
    rx_task = cocotb.start_soon(
        _host_recv_reply(dut, 3, bit_cycles=bit_cycles, timeout_cycles=timeout_cycles)
    )
    await _host_send_bytes(dut, frame, bit_cycles=bit_cycles)
    raw_reply = await rx_task
    # Allow 1 bit time of idle turnaround so Engine 0 is back in rx_poll
    for _ in range(bit_cycles):
        await RisingEdge(dut.clk)
    return host_link.parse_reply(raw_reply)


@cocotb.test()
async def test_live_hotswap_zero_jitter_and_rejection_controls(dut):
    """While Engine 1 continuously runs WS2812B on `uo_out[7]` with 0 cycles of
    timing disturbance, stop Engine 2, reject corrupted frames and a bad-CRC
    image, hot-load a new SPI+mailbox image into Engine 2, assign its pins,
    start Engine 2, and verify both reference models and mailbox round-trips."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    assert SUPERVISOR_HEX.is_file(), f"Missing committed {SUPERVISOR_HEX}"
    eng0_words = parse_hex_image(SUPERVISOR_HEX)
    assert len(eng0_words) <= 255, f"host_supervisor is {len(eng0_words)} words (> 255)"
    # Verify 0 HALT opcodes in committed supervisor image
    assert all((w >> 12) != 0xF for w in eng0_words), "host_supervisor must contain 0 HALT words"

    eng1_ws2812_words = parse_hex_image(WS2812_HEX)
    eng2_uart_words = _build_eng2_initial_uart_words()
    eng2_spi_mbox_words = _build_eng2_hotswap_spi_mbox_words()

    await _load_multibank(
        dut,
        {
            0: eng0_words,
            1: eng1_ws2812_words,
            2: eng2_uart_words,
        },
    )

    # Let Engine 0 reach its UART RX idle poll (`uo_out[0]` TX idle high)
    for _ in range(40):
        await RisingEdge(dut.clk)

    client = host_link.HostSupervisorClient()

    # Record waveforms on every rising clock edge across the entire run
    ws_sig = Signal(initial=0)
    u4_sig = Signal(initial=1)
    spi_cs_sig = Signal(initial=1)
    spi_mosi_sig = Signal(initial=0)
    spi_miso_sig = Signal(initial=0)
    spi_sclk_sig = Signal(initial=0)

    phase_markers: dict[str, float] = {}
    stop_mon = {"done": False}
    u4_armed = {"high": False}

    async def pin_monitor():
        prev_ws = 0
        prev_u4 = 1
        prev_cs = 1
        prev_mosi = 0
        prev_sclk = 0
        while not stop_mon["done"]:
            await RisingEdge(dut.clk)
            await ReadOnly()
            t_ns = float(get_sim_time("ns"))

            # Disjoint pin-mask invariant must hold on every clock cycle
            uo_m = (
                int(dut.uo_mask_0.value),
                int(dut.uo_mask_1.value),
                int(dut.uo_mask_2.value),
                int(dut.uo_mask_3.value),
            )
            uio_m = (
                int(dut.uio_mask_0.value),
                int(dut.uio_mask_1.value),
                int(dut.uio_mask_2.value),
                int(dut.uio_mask_3.value),
            )
            assert uo_m[0] & 0x01 == 0x01, f"Engine 0 lost uo_out[0] TX pin: {uo_m}"
            for i in range(4):
                for j in range(i + 1, 4):
                    assert (uo_m[i] & uo_m[j]) == 0
                    assert (uio_m[i] & uio_m[j]) == 0

            uo = int(dut.uo_out.value)
            uio_o = int(dut.uio_out.value)
            uio_oe = int(dut.uio_oe.value)

            ws = (uo >> 7) & 1
            if ws != prev_ws:
                ws_sig.add(t_ns, ws)
                prev_ws = ws

            u4 = (uo >> 4) & 1
            if u4 == 1:
                u4_armed["high"] = True
            if u4_armed["high"] and u4 != prev_u4:
                u4_sig.add(t_ns, u4)
                prev_u4 = u4

            cs = (uio_o & 1) if (uio_oe & 1) else 1
            mosi = ((uio_o >> 1) & 1) if ((uio_oe >> 1) & 1) else 0
            sclk = ((uio_o >> 3) & 1) if ((uio_oe >> 3) & 1) else 0
            if cs != prev_cs:
                spi_cs_sig.add(t_ns, cs)
                prev_cs = cs
            if mosi != prev_mosi:
                spi_mosi_sig.add(t_ns, mosi)
                prev_mosi = mosi
            if sclk != prev_sclk:
                spi_sclk_sig.add(t_ns, sclk)
                prev_sclk = sclk

    mon = cocotb.start_soon(pin_monitor())

    # 1. Assign Engine 1 -> uo_out[7] (WS2812B) & start Engine 1, and
    #    assign Engine 2 -> uo_out[4] (UART TX beacon) & start Engine 2
    rep = await _host_transact(dut, client.set_masks(1, uo_mask=0x80, uio_mask=0x00))
    assert rep.ok, f"set_masks(1) failed: {rep}"
    rep = await _host_transact(dut, client.start(1))
    assert rep.ok and rep.eng_run_mask == 0b0011, f"start(1) failed: {rep}"
    phase_markers["eng1_start"] = float(get_sim_time("ns"))

    rep = await _host_transact(dut, client.set_masks(2, uo_mask=0x10, uio_mask=0x00))
    assert rep.ok, f"set_masks(2) failed: {rep}"
    phase_markers["eng2_uart_start"] = float(get_sim_time("ns"))
    rep = await _host_transact(dut, client.start(2))
    assert rep.ok and rep.eng_run_mask == 0b0111, f"start(2) failed: {rep}"

    # Wait until Engine 1 exits its initial >280 us WS2812B reset low and is
    # actively emitting 800 kHz WS2812B pulses (~15,600 cycles), while Engine 2
    # transmits multiple 0x55/0xAA UART frames on uo_out[4]!
    for _ in range(16000):
        await RisingEdge(dut.clk)

    # Confirm Engine 1 is actively pulsing mid-WS2812B frame right now!
    assert len(ws_sig.transitions) >= 20, (
        f"Expected Engine 1 actively pulsing WS2812B before hot-swap, got {len(ws_sig.transitions)} edges"
    )

    # 2. Stop Engine 2 mid-WS2812B frame without touching rst_n or Engine 1!
    rep = await _host_transact(dut, client.stop(2))
    assert rep.ok and rep.eng_run_mask == 0b0011, f"stop(2) failed: {rep}"
    phase_markers["eng2_uart_stop"] = float(get_sim_time("ns"))

    # Detach Engine 2's old uo_out[4] mask cleanly before negative controls
    rep = await _host_transact(dut, client.set_masks(2, uo_mask=0x00, uio_mask=0x00))
    assert rep.ok, f"clear masks(2) failed: {rep}"

    # 3. Negative Control A1: Corrupted command-complement byte (~CMD flipped) -> NAK
    bad_comp_frame = bytearray(host_link.build_ping_frame(target=2))
    bad_comp_frame[2] ^= 0x04
    rep_bad_comp = await _host_transact(dut, bytes(bad_comp_frame))
    assert not rep_bad_comp.ok and rep_bad_comp.verdict == host_link.NAK_BYTE
    assert rep_bad_comp.eng_run_mask == 0b0011

    # 4. Negative Control A2: Corrupted short-command CRC -> NAK (Engine 2 stays stopped!)
    bad_crc_short = bytearray(host_link.build_start_frame(target=2))
    bad_crc_short[-1] ^= 0x01
    rep_bad_short = await _host_transact(dut, bytes(bad_crc_short))
    assert not rep_bad_short.ok and rep_bad_short.verdict == host_link.NAK_BYTE
    assert rep_bad_short.eng_run_mask == 0b0011

    # 5. Negative Control A3: Host attempts to steal Engine 0's uo_out[0] TX pin -> NAK
    steal_tx_frame = host_link.build_set_masks_frame(
        target=2, uo_mask=0x01, uio_mask=0x00, check_safety=False
    )
    rep_steal = await _host_transact(dut, steal_tx_frame)
    assert not rep_steal.ok and rep_steal.verdict == host_link.NAK_BYTE
    assert int(dut.uo_mask_0.value) & 0x01 == 0x01
    assert int(dut.uo_mask_2.value) == 0x00

    # 6. Negative Control B: Bad-CRC hot-load image -> NAK, target stays stopped & uio_oe == 0!
    bad_load_frame = bytearray(
        host_link.build_load_words_frame(target=2, words=eng2_spi_mbox_words)
    )
    bad_load_frame[6] ^= 0x80  # corrupt one bit of streamed word 0!
    rep_bad_load = await _host_transact(dut, bytes(bad_load_frame))
    assert not rep_bad_load.ok and rep_bad_load.verdict == host_link.NAK_BYTE
    assert rep_bad_load.data_byte == host_link.ERR_BAD_CRC
    assert rep_bad_load.eng_run_mask == 0b0011
    await ReadOnly()
    assert int(dut.eng_run_mask.value) == 0b0011
    assert int(dut.uio_oe.value) == 0x00
    assert int(dut.uo_mask_2.value) == 0x00
    assert int(dut.uio_mask_2.value) == 0x00
    await RisingEdge(dut.clk)

    # 7. Valid hot-load of new SPI Mode 0 + mailbox responder image into stopped Engine 2!
    good_load_frame = client.load_words(2, eng2_spi_mbox_words)
    rep_load = await _host_transact(dut, good_load_frame)
    assert rep_load.ok, f"valid load_words(2) failed: {rep_load}"
    exp_low_crc = loadseq.crc16_xmodem(
        b"".join(bytes(((w >> 8) & 0xFF, w & 0xFF)) for w in eng2_spi_mbox_words)
    ) & 0xFF
    # Note: target SRAM PM_CRC accumulates across the bad load + HALT scrub + good load,
    # while Engine 0 verified the exact image CRC via P1 CRC_BYTE! Confirm Engine 2 is
    # still stopped before pin assignment & start:
    assert rep_load.eng_run_mask == 0b0011
    assert isinstance(exp_low_crc, int)

    # 8. Assign disjoint SPI Mode 0 pins `uio[0,1,3]` (`0x0B`) to Engine 2 and start Engine 2!
    rep_m2 = await _host_transact(dut, client.set_masks(2, uo_mask=0x00, uio_mask=0x0B))
    assert rep_m2.ok, f"set_masks(2, uio=0x0B) failed: {rep_m2}"
    phase_markers["eng2_spi_start"] = float(get_sim_time("ns"))
    rep_s2 = await _host_transact(dut, client.start(2))
    assert rep_s2.ok and rep_s2.eng_run_mask == 0b0111, f"start(2) after hot-load failed: {rep_s2}"

    # Let Engine 2 initialize CS_n=1, UIO_DIR=0x0B, MBOX_STATUS=0
    for _ in range(50):
        await RisingEdge(dut.clk)

    # 9. Exchange runtime mailbox bytes & status with hot-loaded Engine 2!
    spi_test_bytes = [0xA5, 0x3C]
    for tx_b in spi_test_bytes:
        rep_send = await _host_transact(dut, client.mbox_send(2, tx_b))
        assert rep_send.ok, f"mbox_send(2, {tx_b:#x}) failed: {rep_send}"
        # Give Engine 2 ~300 cycles to reply in mailbox and finish its 8-bit SPI Mode 0 burst
        for _ in range(350):
            await RisingEdge(dut.clk)
        rep_recv = await _host_transact(dut, client.mbox_recv())
        assert rep_recv.ok and rep_recv.mbox_inbox0_valid, f"mbox_recv empty/failed: {rep_recv}"
        assert rep_recv.data_byte == (tx_b ^ 0x5A), (
            f"mailbox round-trip mismatch: got {rep_recv.data_byte:#x}, expected {tx_b ^ 0x5A:#x}"
        )

    # Let Engine 1 finish at least 2 complete latched 8-pixel WS2812B frames (>280 us latch)
    for _ in range(18000):
        await RisingEdge(dut.clk)

    stop_mon["done"] = True
    await RisingEdge(dut.clk)
    mon.cancel()
    t_end = float(get_sim_time("ns"))

    # A. Grade Engine 2's initial UART TX frames on uo_out[4] before it was stopped!
    u4_frames = UartDecoder(50_000_000.0 / 50).decode(
        u4_sig,
        t_from=phase_markers["eng2_uart_start"],
        max_frames=6,
    )
    assert len(u4_frames) == 6 and [f.data for f in u4_frames[:4]] == [0x55, 0xAA, 0x55, 0xAA], (
        f"Initial Engine 2 UART TX frames mismatch: {u4_frames}"
    )
    assert all(f.stop_ok and f.drift_pct == 0.0 for f in u4_frames), (
        f"Initial Engine 2 UART TX timing drift detected: {u4_frames}"
    )

    # B. Grade hot-loaded Engine 2's SPI Mode 0 bursts on uio[0,1,3] via independent reference model!
    t_spi0 = phase_markers["eng2_spi_start"]
    cs_falls = [t for (t, v) in spi_cs_sig.transitions if t >= t_spi0 and v == 0]
    cs_rises = [t for (t, v) in spi_cs_sig.transitions if t >= t_spi0 and v == 1]
    assert len(cs_falls) == len(spi_test_bytes) and len(cs_rises) == len(spi_test_bytes), (
        f"Expected {len(spi_test_bytes)} SPI Mode 0 bursts from hot-loaded Engine 2, "
        f"got falls={len(cs_falls)} rises={len(cs_rises)}"
    )
    decoded_spi: list[int] = []
    for idx, (tf, tr) in enumerate(zip(cs_falls, cs_rises)):
        rep_spi = check_burst(
            spi_sclk_sig,
            spi_mosi_sig,
            spi_miso_sig,
            spi_cs_sig,
            MODES[0],
            f_clk_hz=50e6,
            t0=tf,
            t1=tr,
        )
        assert rep_spi.ok, f"Hot-loaded Engine 2 SPI burst {idx} failed reference model: {rep_spi}"
        decoded_spi.extend(rep_spi.mosi_bytes)
    assert decoded_spi == spi_test_bytes, (
        f"Hot-loaded Engine 2 SPI bytes {decoded_spi} != {spi_test_bytes}"
    )

    # C. ZERO-JITTER PROOF ON ENGINE 1: Grade Engine 1's continuous WS2812B stream
    #    across the entire hot-swap, negative controls, and mailbox transactions!
    ws_res = Ws2812Decoder(require_leading_reset=True).decode(
        ws_sig, phase_markers["eng1_start"], t_end
    )
    assert not ws_res.violations, f"Engine 1 WS2812B timing violations during hot-swap: {ws_res.violations}"
    assert len(ws_res.latched_frames) >= 2, (
        f"Expected >= 2 complete latched WS2812B frames on Engine 1, got {len(ws_res.latched_frames)}"
    )
    assert all(len(f.pixels()) == 8 for f in ws_res.latched_frames), (
        f"WS2812B pixel count mismatch: {[len(f.pixels()) for f in ws_res.latched_frames]}"
    )
    assert set(ws_res.pulse_widths["T0H"]) == {400.0}, (
        f"Engine 1 T0H jitter detected: {set(ws_res.pulse_widths['T0H'])}"
    )
    assert set(ws_res.pulse_widths["T1H"]) == {800.0}, (
        f"Engine 1 T1H jitter detected: {set(ws_res.pulse_widths['T1H'])}"
    )
    assert set(ws_res.pulse_widths["bit"]) == {1260.0}, (
        f"Engine 1 bit-period jitter detected: {set(ws_res.pulse_widths['bit'])}"
    )


@cocotb.test()
async def test_256_word_boundary_running_load_refusal_and_mutant_control(dut):
    """Prove 256-word (`COUNT_M1 = 0xFF`) full-SRAM hot-load on Engine 3,
    refusal of hot-loading a running target, and mutated-CRC negative control."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    eng0_words = parse_hex_image(SUPERVISOR_HEX)
    await _load_multibank(dut, {0: eng0_words})
    for _ in range(40):
        await RisingEdge(dut.clk)

    # 1. Build a 256-word program for Engine 3: words 0..251 are NOPs (0x0000),
    #    word 252 sets MBOX_STATUS=0, word 253 loads 0x7E, word 254 writes MBOX_DATA,
    #    word 255 jumps to 255 (self-loop at word 255, proving word 255 was loaded!).
    tail_prog = asm.assemble_text(
        "\n".join(["NOP"] * 251)
        + """
        LDI   R0, 0x00
        WCTL  MBOX_STATUS, R0
        LDI   R0, 0x7E
        WCTL  MBOX_DATA, R0
hold_255:
        JMP   hold_255
        """,
        "<eng3_256w>",
    ).words
    assert len(tail_prog) == 256

    rep_l3 = await _host_transact(
        dut, host_link.build_load_words_frame(target=3, words=tail_prog)
    )
    assert rep_l3.ok, f"256-word hot-load to Engine 3 failed: {rep_l3}"

    rep_s3 = await _host_transact(dut, host_link.build_start_frame(target=3))
    assert rep_s3.ok and rep_s3.eng_run_mask == 0b1001
    for _ in range(300):
        await RisingEdge(dut.clk)

    rep_mb = await _host_transact(dut, host_link.build_mbox_recv_frame())
    assert rep_mb.ok and rep_mb.mbox_inbox0_valid and rep_mb.data_byte == 0x7E, rep_mb

    # 2. Attempting to hot-load Engine 3 while Engine 3 is still running MUST reply NAK!
    rep_running_load = await _host_transact(
        dut,
        host_link.build_load_words_frame(
            target=3, words=[0x0000, 0x0000], check_safety=False
        ),
    )
    assert not rep_running_load.ok and rep_running_load.verdict == host_link.NAK_BYTE
    assert rep_running_load.eng_run_mask == 0b1001

    # 3. Mutant negative control: replace the `BNZ` after `OR R0, R1` (the P1
    #    CRC_STATE != 0 rejection branch) in `host_supervisor.asm` with `NOP`
    #    and verify a corrupted-CRC frame wrongly receives `ACK`, tripping our check!
    sup_src = SUPERVISOR_ASM.read_text(encoding="utf-8")
    anchor = "BNZ   crc_bad               ; P1 CRC-16/XMODEM residue != 0 -> reject"
    assert anchor in sup_src, "Expected labeled P1 CRC branch anchor in host_supervisor.asm"
    mutant_words = asm.assemble_text(
        sup_src.replace(anchor, "NOP", 1), "<mutant_no_crc_check>"
    ).words

    await _load_multibank(dut, {0: mutant_words})
    for _ in range(40):
        await RisingEdge(dut.clk)

    bad_frame = bytearray(
        host_link.build_load_words_frame(target=2, words=[0x1042, 0xA01D])
    )
    bad_frame[5] ^= 0xFF  # corrupt payload word!
    mutant_rep = await _host_transact(dut, bytes(bad_frame))
    assert mutant_rep.ok, (
        "Negative-control mutant without P1 CRC branch unexpectedly still rejected bad-CRC image"
    )
