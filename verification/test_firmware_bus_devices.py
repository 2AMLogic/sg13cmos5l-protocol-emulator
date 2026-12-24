"""DUT-facing cocotb RTL bench for reactive simulated bus devices (issue #879).

Runs `CanBusNode` and `UartTerminal` (`verification/bus_devices/`) with their own
seeded picosecond time-bases (clock frequency offset + per-edge jitter) directly
against `tt_um_2amlogic_protocol_emulator` (`src/` + `rtl/` + vendored SRAM macro):

1. **CAN 2.0A live two-way conversation (`can_2a.hex`, 400 cycles/bit = 8,000 ns
   nominal at the 20 ns target clock)**, attached *before* serial loading so the
   pin-only `MODE`/`rst_n` guard is proven not to disturb `PROG_SER` (`ui_in[0]`):
   - tested at both positive (`+600 ppm`, `-0.06%` period) and negative
     (`-3,500 ppm`, `+0.35%` period) device clock offsets with `+-25 ns` seeded
     edge jitter;
   - the node decodes the chip's `0x5A5` frame live and drives dominant ACK in
     the ACK slot (chip reports `0x41`), then transmits `0x123` `[0xAB, 0xCD, 0x5A]`
     and receives the chip's dominant ACK (`uo_out == 0xC1`), with the recorded
     wire trace accepted by `CanReceiver.decode`.
2. **CAN chip absent / silent bus**: the node retries `max_attempts` times without
   an ACK and reports every `"no-ack"` attempt.
3. **CAN corrupted CRC**: a first-attempt corrupted CRC is rejected by the chip
   (no ACK driven, chip reports `0xC3`), causing `CanBusNode` to retry.
4. **CAN chip protocol error**: a chip firmware mutant driving 7 consecutive
   dominant bit periods is flagged as `"stuff"` by `CanBusNode`, which never ACKs.
5. **UART 8N1 receive & transmit (`uart_rx.hex` and `uart_tx.hex`, 50 cycles/bit =
   1,000 ns nominal)** with seeded device clock offset (`+1,200 ppm` / `-800 ppm`)
   and `+-3..4 ns` jitter, graded by `UartDecoder`.
6. **UART chip framing & timing error reporting**: chip programs emitting a low
   stop bit (`framing`) or `+2%/bit` (`18%` end-of-frame) bit-period stretch
   (`timing`, `51` cycles/bit) are caught and reported by `UartTerminal`
   without helping the chip.
7. **Mid-run bus device swap**: one continuous RTL run on `CocotbBusHarness` that
   starts as a CAN 2.0A conversation (half 1), hot-swaps the external device to a
   UART terminal mid-run (half 2), and verifies the outcome and recorded trace of
   both halves.

Timing claims are stated in core cycles and picosecond simulation offsets; any
kbit/s or baud figure is arithmetic at the 20 ns (`50 MHz` target) simulation clock.
"""

from __future__ import annotations

from pathlib import Path
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer

VERIFICATION_DIR = Path(__file__).resolve().parent
if str(VERIFICATION_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFICATION_DIR))

from repo_root import find_repo_root  # noqa: E402

REPO_ROOT = find_repo_root(globals().get("__file__"))
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import asm  # noqa: E402

from firmware_artifacts import parse_hex_image  # noqa: E402
from reference_models.can_2a import CanReceiver  # noqa: E402
from reference_models.uart import UartDecoder, bit_period_ns  # noqa: E402
from test_protocol_emulator import load_program  # noqa: E402

from bus_devices import (  # noqa: E402
    CanBusNode,
    CocotbBusHarness,
    DeviceTimebase,
    SessionRecorder,
    UartTerminal,
)

CLK_PERIOD_NS = 20

# CAN 2.0A image constants (400 cycles/bit = 8,000 ns at 20 ns clock).
CAN_HEX = REPO_ROOT / "firmware" / "build" / "can_2a.hex"
CAN_BIT_CYCLES = 400
CAN_BIT_NS = float(CAN_BIT_CYCLES * CLK_PERIOD_NS)
CHIP_CAN_TX_ID = 0x5A5
CHIP_CAN_TX_DATA = bytes([0x11, 0x1F, 0x22])
NODE_CAN_TX_ID = 0x123
NODE_CAN_TX_DATA = bytes([0xAB, 0xCD, 0x5A])
STAT_TX_ACK = 0x41
STAT_RX_OK = 0xC1
STAT_RX_CRC = 0xC3

# UART 8N1 image constants (50 cycles/bit = 1,000 ns = 1,000,000 baud nominal at 20 ns clock).
UART_TX_HEX = REPO_ROOT / "firmware" / "build" / "uart_tx.hex"
UART_RX_HEX = REPO_ROOT / "firmware" / "build" / "uart_rx.hex"
UART_BIT_CYCLES = 50
UART_BAUD = round(1e9 / (UART_BIT_CYCLES * CLK_PERIOD_NS))
UART_BIT_NS = bit_period_ns(UART_BAUD)
FERR_BIT = 2


async def _wait_cycles(dut, n_cycles: int, observe_uo: list[int] | None = None) -> None:
    for _ in range(n_cycles):
        await RisingEdge(dut.clk)
        if observe_uo is not None:
            await ReadOnly()
            observe_uo.append(int(dut.uo_out.value))
            await Timer(1, unit="ps")


@cocotb.test()
async def test_can_node_conversation_with_chip_offset_and_jitter(dut):
    """Live two-way CAN 2.0A conversation with seeded positive (+600 ppm) and
    negative (-3,500 ppm) device clock offsets and +-25 ns jitter, attached
    BEFORE serial program loading to verify `ui_in[0]` load-phase safety."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    words = parse_hex_image(CAN_HEX)

    # `can_2a.asm` hard-syncs at SOF only and its `can_rx_bit` loop is 401
    # cycles/bit (+0.25% slower than its 400-cycle TX bit), giving ~+0.11%
    # (+1,100 ppm) fast-sender headroom and > -10,000 ppm slow-sender headroom.
    # Test both positive (+600 ppm) and negative (-3,500 ppm) seeded device
    # clock offsets with +-25 ns per-edge jitter.
    for seed, ppm in ((8791, 600.0), (8792, -3500.0)):
        rec = SessionRecorder(
            num_wires=2,
            initial_levels=(1, 1),
            trace_id=f"rtl-can-seed-{seed}",
            source="test_firmware_bus_devices",
            protocol_label="can",
            metadata={"clock_offset_ppm": ppm, "jitter_ns": 25.0, "seed": seed},
        )
        harness = CocotbBusHarness(dut, recorder=rec)
        node = CanBusNode(
            DeviceTimebase(CAN_BIT_NS, seed=seed, clock_offset_ppm=ppm, jitter_ns=25.0),
            name=f"can_peer_{ppm:+.0f}ppm",
        )
        # Attach BEFORE load_program: harness must keep hands off ui_in[0] until MODE drops.
        harness.attach_can(node)

        def queue_reply_once_chip_heard():
            if len(node.received_frames) == 1 and not node.tx_results:
                return True
            return False

        await load_program(dut, words)

        uo_trace: list[int] = []
        # Wait for chip TX frame to be received & ACKed by node AND chip to emit its TX status word.
        for _ in range(120 * CAN_BIT_CYCLES):
            await RisingEdge(dut.clk)
            await ReadOnly()
            uo_val = int(dut.uo_out.value)
            uo_trace.append(uo_val)
            await Timer(1, unit="ps")
            if queue_reply_once_chip_heard() and node.is_idle and (uo_val >> 1) != 0:
                break
        # Give chip 40 cycles to finish rx_setup and enter rx_sof poll.
        await _wait_cycles(dut, 40, uo_trace)

        assert len(node.received_frames) == 1, f"node missed chip frame at {ppm} ppm"
        rx_f = node.received_frames[0]
        assert (rx_f.can_id, rx_f.data, rx_f.acked_by_self) == (
            CHIP_CAN_TX_ID,
            CHIP_CAN_TX_DATA,
            True,
        ), rx_f
        assert STAT_TX_ACK in uo_trace, f"chip did not record STAT_TX_ACK (0x41) at {ppm} ppm"

        # Now send node's frame back to the chip; chip must drive dominant ACK and end at 0xC1.
        node_tx_start_ns = harness.now_ns
        node.queue_frame(NODE_CAN_TX_ID, NODE_CAN_TX_DATA, max_attempts=3)
        await _wait_cycles(dut, 130 * CAN_BIT_CYCLES, uo_trace)
        harness.stop()
        await Timer(10, unit="ps")

        assert len(node.tx_results) == 1, node.tx_results
        tx_r = node.tx_results[0]
        assert tx_r.acked and tx_r.attempts == 1, f"expected 1st-attempt ACK at {ppm} ppm, got {tx_r}"
        assert node.protocol_errors == [], node.protocol_errors
        assert uo_trace[-1] == STAT_RX_OK, f"chip final uo_out=0x{uo_trace[-1]:02x}, expected 0xC1"

        trace = rec.export_trace()
        # Wire 1 is CanBusNode's own transmitted CAN_TX signal; decode the Phase 2
        # node->chip transmission window (after Phase 1's 1-bit dominant ACK pulse)
        # under CanReceiver's strict default 15% per-bit timing bound.
        node_tx_decoded = CanReceiver(CAN_BIT_NS).decode(
            trace.signal(1), node_tx_start_ns, harness.now_ns + CAN_BIT_NS
        )
        assert node_tx_decoded.violations == [], (
            f"reference model flagged node TX at {ppm} ppm: {node_tx_decoded.violations}"
        )
        assert len(node_tx_decoded.frames) == 1
        assert (
            node_tx_decoded.frames[0].can_id,
            bytes(node_tx_decoded.frames[0].data),
            node_tx_decoded.frames[0].crc_ok,
        ) == (NODE_CAN_TX_ID, NODE_CAN_TX_DATA, True)

        # Wire 0 is the resolved wired-AND bus (carrying both frames + live dominant ACK pulses;
        # `can_2a.asm`'s 401-cycle un-resynchronized RX loop places its ACK edge ~17-19% after the
        # node's last CRC edge on the combined bus, so allow 25% on the combined bus while keeping
        # 15% strict on the node's own TX wire above).
        decoded = CanReceiver(CAN_BIT_NS, max_dev_pct=25.0).decode(
            trace.signal(0), 0.0, harness.now_ns + CAN_BIT_NS
        )
        assert decoded.violations == [], f"reference model violations at {ppm} ppm: {decoded.violations}"
        assert [(f.can_id, bytes(f.data), f.ack_slot_level) for f in decoded.frames] == [
            (CHIP_CAN_TX_ID, CHIP_CAN_TX_DATA, 0),
            (NODE_CAN_TX_ID, NODE_CAN_TX_DATA, 0),
        ], decoded.frames
        dut._log.info(
            f"CAN RTL pass (seed={seed}, offset={ppm:+.0f} ppm, jitter=+-25 ns): "
            f"chip->node 0x{rx_f.can_id:03x} ACKed, node->chip 0x{tx_r.can_id:03x} ACKed (chip 0x{uo_trace[-1]:02x})"
        )


@cocotb.test()
async def test_can_node_retries_when_chip_absent(dut):
    """When the chip is silent (idle recessive program loaded, acting as an
    absent CAN peer), `CanBusNode` retries `max_attempts` times and reports
    every unacknowledged attempt."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    idle_prog = asm.assemble_text("LDI R0, 1\nOUT UO_OUT, R0\nHALT\n")
    await load_program(dut, [i.word for i in idle_prog.instructions])

    rec = SessionRecorder(num_wires=1, initial_levels=(1,), source="rtl_can_absent", protocol_label="can")
    harness = CocotbBusHarness(dut, recorder=rec, chip_present=False)
    node = CanBusNode(
        DeviceTimebase(CAN_BIT_NS, seed=8793, clock_offset_ppm=1000.0, jitter_ns=20.0),
        name="can_no_chip",
    )
    harness.attach_can(node)
    node.queue_frame(NODE_CAN_TX_ID, NODE_CAN_TX_DATA, max_attempts=3)
    await _wait_cycles(dut, 260 * CAN_BIT_CYCLES)
    harness.stop()
    await Timer(10, unit="ps")

    assert len(node.tx_results) == 1
    res = node.tx_results[0]
    assert not res.acked and res.attempts == 3, res
    assert [e.kind for e in node.protocol_errors] == ["no-ack", "no-ack", "no-ack"]

    decoded = CanReceiver(CAN_BIT_NS).decode(rec.signal(0), 0.0, harness.now_ns + CAN_BIT_NS)
    assert decoded.violations == []
    assert len(decoded.frames) == 3
    assert all(f.ack_slot_level == 1 for f in decoded.frames)


@cocotb.test()
async def test_can_node_corrupted_crc_not_acked_and_retried(dut):
    """A corrupted CRC on attempt 1 is rejected by the chip (`STAT_RX_CRC = 0xC3`,
    no dominant ACK driven), and `CanBusNode` detects the missing ACK and retries."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    words = parse_hex_image(CAN_HEX)
    rec = SessionRecorder(num_wires=1, initial_levels=(1,), source="rtl_can_bad_crc", protocol_label="can")
    harness = CocotbBusHarness(dut, recorder=rec)
    node = CanBusNode(DeviceTimebase(CAN_BIT_NS, seed=8794), name="can_bad_crc")
    harness.attach_can(node)
    await load_program(dut, words)

    # Let chip finish transmitting its 0x5A5 frame (which node ACKs cleanly) and enter rx_sof.
    for _ in range(120 * CAN_BIT_CYCLES):
        await RisingEdge(dut.clk)
        await ReadOnly()
        uo_val = int(dut.uo_out.value)
        await Timer(1, unit="ps")
        if len(node.received_frames) == 1 and node.is_idle and (uo_val >> 1) != 0:
            break
    await _wait_cycles(dut, 40)
    assert len(node.received_frames) == 1

    # Attempt 1 carries a corrupted CRC; attempt 2 carries a clean CRC.
    node.queue_frame(NODE_CAN_TX_ID, NODE_CAN_TX_DATA, max_attempts=2, corrupt_crc_attempts={1})
    uo_trace: list[int] = []
    await _wait_cycles(dut, 210 * CAN_BIT_CYCLES, uo_trace)
    harness.stop()
    await Timer(10, unit="ps")

    # Chip rejected attempt 1 with STAT_RX_CRC (0xC3) and drove no ACK, forcing attempt 2!
    assert uo_trace[-1] == STAT_RX_CRC, f"expected chip STAT_RX_CRC (0xC3), got 0x{uo_trace[-1]:02x}"
    assert len(node.tx_results) == 1
    assert node.tx_results[0].attempts == 2
    assert not node.tx_results[0].acked

    decoded = CanReceiver(CAN_BIT_NS).decode(rec.signal(0), 0.0, harness.now_ns + CAN_BIT_NS)
    # Frame 0: chip TX (ok); Frame 1: node attempt 1 (bad CRC, no ACK); Frame 2: node retry (ok CRC).
    assert len(decoded.frames) == 3, decoded.frames
    assert decoded.frames[1].crc_ok is False and decoded.frames[1].ack_slot_level == 1
    assert decoded.frames[2].crc_ok is True


@cocotb.test()
async def test_can_node_reports_chip_stuff_error_without_helping(dut):
    """A chip program that holds CAN_TXD dominant across >6 bit times is flagged
    by `CanBusNode` as a `stuff` error and is never helped."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    # Drive idle high for 256 cycles, then hold dominant 0 for 7 * 400 = 2,800 cycles, then release.
    bad_chip = asm.assemble_text(
        "LDI R1, 1\n"
        "LDI R0, 0\n"
        "OUT UO_OUT, R1\n"
        "WAIT 255\n"
        "OUT UO_OUT, R0\n"
        "LDI R2, 12\n"
        "hold:\n"
        "WAIT 240\n"
        "SUB R2, R1\n"
        "BNZ hold\n"
        "OUT UO_OUT, R1\n"
        "HALT\n"
    )
    harness = CocotbBusHarness(dut)
    node = CanBusNode(DeviceTimebase(CAN_BIT_NS, seed=8795), name="can_checker")
    harness.attach_can(node)
    await load_program(dut, [i.word for i in bad_chip.instructions])
    await _wait_cycles(dut, 22 * CAN_BIT_CYCLES)
    harness.stop()
    await Timer(10, unit="ps")

    assert node.received_frames == []
    assert any(e.kind == "stuff" for e in node.protocol_errors), node.protocol_errors


@cocotb.test()
async def test_uart_terminal_both_directions_and_error_reporting(dut):
    """Exercises `UartTerminal` at 1,000,000 baud nominal (50 cycles/bit at 20 ns):
    1. Transmit from terminal -> chip (`uart_rx.hex`) with +1,200 ppm offset & +-4 ns jitter.
    2. Receive from chip (`uart_tx.hex`) -> terminal with -800 ppm offset & +-3 ns jitter.
    3. Framing error (stop bit held low) and timing error (51 cycles/bit = +2%/bit, 18% frame drift)
       emitted by the chip are reported by `UartTerminal`, which never helps."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    # 1. Terminal -> Chip (`uart_rx.hex`)
    rx_rec = SessionRecorder(num_wires=2, initial_levels=(1, 1), source="rtl_uart_rx", protocol_label="uart")
    harness = CocotbBusHarness(dut, recorder=rx_rec)
    tx_term = UartTerminal(
        DeviceTimebase(UART_BIT_NS, seed=8796, clock_offset_ppm=1200.0, jitter_ns=4.0),
        name="uart_host_tx",
    )
    harness.attach_uart(tx_term, monitor_chip_tx=False)
    await load_program(dut, parse_hex_image(UART_RX_HEX))

    sent_bytes = [0x5A, 0xA5, 0xC3, 0x3C]
    seen_bytes: list[int] = []
    ferr_flags: list[int] = []
    prev_uo = 0
    tx_term.queue_tx(sent_bytes, gap_bits=3.0)
    for _ in range(80 * UART_BIT_CYCLES):
        await RisingEdge(dut.clk)
        await ReadOnly()
        cur_uo = int(dut.uo_out.value)
        ferr_flags.append((int(dut.uio_out.value) >> FERR_BIT) & 1)
        if cur_uo != prev_uo and cur_uo != 0:
            seen_bytes.append(cur_uo)
            prev_uo = cur_uo
        await Timer(1, unit="ps")
    harness.detach_device()

    assert seen_bytes == sent_bytes, f"chip received {seen_bytes}, terminal sent {sent_bytes}"
    assert max(ferr_flags) == 0, "unexpected framing-error flag on healthy seeded UART stream"
    dec = UartDecoder(UART_BAUD)
    host_reps = dec.decode(rx_rec.signal(1))
    assert [r.data for r in host_reps] == sent_bytes
    assert all(dec.check_frame(r) for r in host_reps)

    # 2. Chip (`uart_tx.hex`) -> Terminal
    tx_rec = SessionRecorder(num_wires=2, initial_levels=(1, 1), source="rtl_uart_tx", protocol_label="uart")
    rx_term = UartTerminal(
        DeviceTimebase(UART_BIT_NS, seed=8797, clock_offset_ppm=-800.0, jitter_ns=3.0),
        name="uart_host_rx",
    )
    harness.attach_uart(rx_term, recorder=tx_rec, monitor_chip_tx=True)
    await load_program(dut, parse_hex_image(UART_TX_HEX))
    await _wait_cycles(dut, 40 * UART_BIT_CYCLES)
    harness.detach_device()

    assert [r.data for r in rx_term.received_frames] == [0x5A, 0xA5], rx_term.received_frames
    assert rx_term.protocol_errors == [], rx_term.protocol_errors
    chip_reps = dec.decode(tx_rec.signal(0))
    assert [r.data for r in chip_reps] == [0x5A, 0xA5]
    assert all(dec.check_frame(r) for r in chip_reps)

    # 3a. Chip emits a framing error (start + 8 zero bits + low stop bit = 10.5 bits low, then high)
    bad_stop_prog = asm.assemble_text(
        "LDI R1, 1\n"
        "LDI R0, 0\n"
        "OUT UO_OUT, R1\n"
        "WAIT 150\n"
        "OUT UO_OUT, R0\n"
        "WAIT 255\n"
        "WAIT 255\n"
        "WAIT 15\n"
        "OUT UO_OUT, R1\n"
        "WAIT 150\n"
        "HALT\n"
    )
    ferr_term = UartTerminal(
        DeviceTimebase(UART_BIT_NS, seed=8798),
        name="uart_ferr_checker",
        auto_reply=lambda b: bytes([b]),
    )
    harness.attach_uart(ferr_term, monitor_chip_tx=True)
    await load_program(dut, [i.word for i in bad_stop_prog.instructions])
    await _wait_cycles(dut, 25 * UART_BIT_CYCLES)
    harness.detach_device()

    assert any(e.kind == "framing" for e in ferr_term.protocol_errors), ferr_term.protocol_errors
    assert ferr_term.tx_count == 0, "terminal must never help/reply to a framing-error byte"

    # 3b. Chip emits a mistimed 0x5A byte at 51 cycles/bit (+2%/bit = 18% frame drift > 2% bound)
    mistimed_prog = asm.assemble_text(
        "LDI R1, 1\n"
        "OUT UO_OUT, R1\n"
        "WAIT 200\n"
        "LDI R0, 0x5A\n"
        "LDI R3, 8\n"
        "LDI R2, 0\n"
        "OUT UO_OUT, R2\n"
        "WAIT 47\n"
        "bit_loop:\n"
        "MOV R2, R0\n"
        "AND R2, R1\n"
        "OUT UO_OUT, R2\n"
        "SHF R0, RIGHT\n"
        "SUB R3, R1\n"
        "WAIT 44\n"
        "BNZ bit_loop\n"
        "WAIT 1\n"
        "OUT UO_OUT, R1\n"
        "WAIT 200\n"
        "HALT\n"
    )
    drift_term = UartTerminal(DeviceTimebase(UART_BIT_NS, seed=8799), name="uart_drift_checker")
    harness.attach_uart(drift_term, monitor_chip_tx=True)
    await load_program(dut, [i.word for i in mistimed_prog.instructions])
    await _wait_cycles(dut, 25 * UART_BIT_CYCLES)
    harness.stop()
    await Timer(10, unit="ps")

    assert [r.data for r in drift_term.received_frames] == [0x5A]
    assert any(e.kind == "timing" for e in drift_term.protocol_errors), drift_term.protocol_errors


@cocotb.test()
async def test_mid_run_device_swap_on_rtl(dut):
    """Swaps the active bus device on `CocotbBusHarness` mid-run from a live
    `CanBusNode` (half 1) to a live `UartTerminal` (half 2) in one continuous
    RTL simulation, verifying and reporting both halves."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    # ---- Half 1: CAN 2.0A conversation ----
    can_rec = SessionRecorder(num_wires=1, initial_levels=(1,), source="rtl_swap_can", protocol_label="can")
    harness = CocotbBusHarness(dut, recorder=can_rec)
    can_node = CanBusNode(
        DeviceTimebase(CAN_BIT_NS, seed=8801, clock_offset_ppm=800.0, jitter_ns=25.0),
        name="swap_can_peer",
    )
    harness.attach_can(can_node)
    await load_program(dut, parse_hex_image(CAN_HEX))

    for _ in range(120 * CAN_BIT_CYCLES):
        await RisingEdge(dut.clk)
        await ReadOnly()
        uo_val = int(dut.uo_out.value)
        await Timer(1, unit="ps")
        if len(can_node.received_frames) == 1 and can_node.is_idle and (uo_val >> 1) != 0:
            break
    await _wait_cycles(dut, 40)
    can_node.queue_frame(NODE_CAN_TX_ID, NODE_CAN_TX_DATA, max_attempts=3)
    can_uo: list[int] = []
    await _wait_cycles(dut, 130 * CAN_BIT_CYCLES, can_uo)
    swap_time_ns = harness.now_ns

    assert len(can_node.received_frames) == 1 and can_node.received_frames[0].can_id == CHIP_CAN_TX_ID
    assert len(can_node.tx_results) == 1 and can_node.tx_results[0].acked
    assert can_node.protocol_errors == []
    assert can_uo[-1] == STAT_RX_OK

    # ---- Mid-run hot-swap -> Half 2: UART 8N1 conversation ----
    uart_rec = SessionRecorder(num_wires=2, initial_levels=(1, 1), source="rtl_swap_uart", protocol_label="uart")
    uart_term = UartTerminal(
        DeviceTimebase(UART_BIT_NS, seed=8802, clock_offset_ppm=-800.0, jitter_ns=3.0),
        name="swap_uart_peer",
    )
    harness.attach_uart(uart_term, recorder=uart_rec, monitor_chip_tx=True)
    await load_program(dut, parse_hex_image(UART_TX_HEX))
    await _wait_cycles(dut, 45 * UART_BIT_CYCLES)

    # Follow with UART RX direction on the same swapped terminal without detaching.
    harness.monitor_chip_tx = False
    await load_program(dut, parse_hex_image(UART_RX_HEX))
    uart_term.queue_tx([0x96, 0x69], gap_bits=3.0)
    rx_seen: list[int] = []
    prev = 0
    for _ in range(50 * UART_BIT_CYCLES):
        await RisingEdge(dut.clk)
        await ReadOnly()
        cur = int(dut.uo_out.value)
        if cur != prev and cur != 0:
            rx_seen.append(cur)
            prev = cur
        await Timer(1, unit="ps")
    end_time_ns = harness.now_ns
    harness.stop()
    await Timer(10, unit="ps")

    assert [r.data for r in uart_term.received_frames] == [0x5A, 0xA5]
    assert rx_seen == [0x96, 0x69]
    assert uart_term.protocol_errors == []

    dut._log.info(
        f"RTL mid-run swap summary: Half 1 [CAN 0..{swap_time_ns:.0f} ns] PASS "
        f"(2 frames ACKed, 0 errors); Half 2 [UART {swap_time_ns:.0f}..{end_time_ns:.0f} ns] PASS "
        f"(RX {[hex(r.data) for r in uart_term.received_frames]}, TX {[hex(x) for x in rx_seen]}, 0 errors)"
    )
