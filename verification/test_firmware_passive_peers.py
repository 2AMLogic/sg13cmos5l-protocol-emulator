"""DR 0036 decision 3. Cold boots of the passive layout, through actual
classifier verdicts. Only the board's flash and external pins are driven.
PASSIVE_PEER_DIR optionally receives one measurement file per boot.
"""

import json
import os
import sys
from functools import lru_cache
from itertools import groupby
from pathlib import Path

import cocotb
from cocotb.triggers import ReadOnly, Timer
from cocotb.utils import get_sim_time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from repo_root import find_repo_root

ROOT = find_repo_root(__file__)
sys.path.insert(0, str(ROOT / "firmware" / "tools"))

import mkflash
from classifier import answers, generate, roster, rules, traces, two_step
from reference_models import uart
from reference_models.can_node import CanNode
from test_firmware_can_peer import build_wire_bits
from test_firmware_end_to_end import (
    Board, Running, start_clock, build_chain_flash, decode_chip_frames,
    BUS_ROW_MASK, CAN_BIT_NS, CLASSIFIER_LAUNCH_EDGE, CLK_PERIOD_NS,
    NOISE_TRACE_ID, NOISE_VERDICT_EDGE, NOISE_PEER_START_EDGE, W0, W1, W2, W3,
)

CAN_START_NS = 8_000_010  # halfway between rising edges, after malformed requests
LAYOUT = ROOT / "firmware" / "flash_layout_passive.json"
# Trace wires in source order. The peer's actual inputs must see the traffic.
CASES = {
    answers.UART_BYTE: ("roster-v4-uart-gen-00039", (W2,), W1),
    answers.CAN_BYTE: (NOISE_TRACE_ID, (W2,), W1),
    answers.I2C_BYTE: ("roster-v4-usb_ls-gen-00000", (W2, W3), W3),
    answers.SPI_BYTE: ("roster-v4-spi-gen-00025", (W3, W1, W2, W0), W2),
}


@lru_cache(maxsize=1)
def captures():
    result = {}
    for data, manifest, split in ((roster.generate_roster(), roster.MANIFEST, roster.ROSTER),
                                  (generate.set_for("test"), generate.MANIFEST, "test")):
        pin = json.loads(manifest.read_text())["sets"][split]
        assert traces.set_digest(data) == pin["sha256"]
        result.update({t.trace_id: t for t in data})
    return result


def now():
    return float(get_sim_time("ns"))


async def until(ns):
    ps = round(ns * 1000) - int(get_sim_time("ps"))
    assert ps > 0, (ns, now())
    await Timer(ps, unit="ps")


async def replay(board, trace, pins, base):
    """Apply the entire capture, including its tail, at the specified phase."""
    assert len(trace.wires) == len(pins)
    for wire, pin in zip(trace.wires, pins):
        board.pads.drive(pin, wire.initial)
    changes = sorted((t, pin, level) for pin, w in zip(pins, trace.wires) for t, level in w.edges)
    levels = {pin: wire.initial for pin, wire in zip(pins, trace.wires)}
    for t, group in groupby(changes, key=lambda event: event[0]):
        await until(base + t)
        for _, pin, level in group:
            board.pads.drive(pin, level)
            levels[pin] = level
        await ReadOnly()
        for pin, value in levels.items():
            assert int(board.dut.uio_in.value[pin]) == value, (trace.trace_id, t, pin)
    await until(base + trace.duration_ns)
    for wire, pin in zip(trace.wires, pins):
        board.pads.drive(pin, wire.initial)


async def uart_exchange(board):
    bit = 50 * CLK_PERIOD_NS
    await Timer(14 * bit, unit="ns")
    board.pads.drive(W2, 0)                 # runt start, then high through the stop sample
    await Timer(bit // 4, unit="ns")
    board.pads.drive(W2, 1)
    await Timer(24 * bit, unit="ns")
    for stop in (0, 1):
        start = now()
        for level in [0] + [(0x93 >> i) & 1 for i in range(8)] + [stop]:
            board.pads.drive(W2, level)
            await Timer(bit, unit="ns")
        board.pads.drive(W2, 1)
        await Timer(14 * bit, unit="ns")
    # Invalid frames, subsequent idle and the valid request must all float.
    gate = start + 10 * bit
    signal, _ = board.chip_wire(board.marks["verdict"])
    reply, = uart.UartDecoder(1e9 / bit).decode(signal, t_from=gate)
    assert reply.data == (0x93 ^ 0x5A) and reply.stop_ok and reply.drift_pct == 0, reply
    assert gate <= reply.t_start < gate + bit
    return gate


async def can_exchange(board):
    # Replay the frozen #870 counterexample, then put deliberately broken
    # requests on RXD. The valid request comes from the independent node
    # scheduled at power-up so the Board also forms the bus for its reply.
    board._mark("noise_replay", now())
    await replay(board, captures()[NOISE_TRACE_ID], (W2,), now())
    board.assert_bus_undriven()
    for ident, error in [(0x321, {"bad_crc": True}), (0x321, {"stuff_err": True}),
                         (0x321, {"dom_crc_delim": True}), (0x320, {})]:
        await Timer(16 * CAN_BIT_NS, unit="ns")
        bits, _ = build_wire_bits(ident, 0xFE, **error)
        for level in bits:
            board.pads.drive(W2, level)
            await Timer(CAN_BIT_NS, unit="ns")
    start = board.t_edge0_ns + CAN_START_NS
    assert now() < start - 16 * CAN_BIT_NS
    await board.run_until(lambda: board.node.received, 300_000)
    await Timer(16 * CAN_BIT_NS, unit="ns")
    assert board.node.attempts == board.node.acknowledged == 1
    assert board.node.received == [(0x322, [0xFF])]
    _, ack = build_wire_bits(0x321, 0xFE)
    # CRC delimiter (last bit before the ACK slot) sampled at 75%.
    gate = start + (ack - 0.25) * CAN_BIT_NS
    assert abs(board.t_of_edge(board.marks["first_dominant"]) - (start + ack * CAN_BIT_NS)) < 20 * CLK_PERIOD_NS
    return gate


async def i2c_exchange(board):
    # The first copy ended during the load. Repeat *after* startup with the
    # same mapping, including the initial D+ low throughout the full gap.
    name, pins, _ = CASES[answers.I2C_BYTE]
    trace = captures()[name]
    assert trace.label == "usb_ls"
    base = board.t_of_edge(CLASSIFIER_LAUNCH_EDGE) - 0.5 + two_step.period_ns(trace.waveform())
    await until(base)
    assert now() > board.t_of_edge(board.marks["peer_start"])
    board._mark("usb_replay", now())
    await replay(board, trace, pins, base)
    board._mark("usb_end", now())
    board.pads.release(W2)
    board.pads.release(W3)
    await Timer(10_000, unit="ns")
    board.assert_bus_undriven()

    async def phase(scl, sda):
        board.pads.set_open_drain(W2, scl)
        board.pads.set_open_drain(W3, sda)
        await Timer(5_000, unit="ns")

    for address in (0x51, 0x50):
        await phase(1, 0)                          # START
        for shift in reversed(range(8)):
            b = ((address << 1) >> shift) & 1
            await phase(0, b)
            await phase(1, b)
        gate = now()                               # eighth SCL fall
        await phase(0, 1)
        await phase(1, 1)
        assert board.pads.level(W3) == int(address != 0x50)
        assert board.pads.level(W2) == 1
        await phase(0, 0)
        await phase(1, 0)
        await phase(1, 1)                          # STOP
    return gate


async def spi_exchange(board):
    pads = board.pads
    pads.release(W2)                               # the other MISO is gone
    half = 50 * CLK_PERIOD_NS
    pads.drive(W0, 1)
    pads.drive(W3, 0)
    await Timer(half, unit="ns")
    for count in (7, 8):
        pads.drive(W0, 0)
        for i in range(count):
            pads.drive(W1, (0xD2 >> (7 - i)) & 1)
            await Timer(half, unit="ns")
            pads.drive(W3, 1)
            await Timer(half, unit="ns")
            pads.drive(W3, 0)
        gate = now()
        if count == 8:
            reply = 0
            for _ in range(8):
                await Timer(half, unit="ns")
                assert int(board.dut.uio_oe.value) & BUS_ROW_MASK == 1 << W2
                reply = 2 * reply + pads.level(W2)
                pads.drive(W3, 1)
                await Timer(half, unit="ns")
                pads.drive(W3, 0)
            assert reply == (0xD2 ^ 0x5A), hex(reply)
        await Timer(half, unit="ns")
        pads.drive(W0, 1)
        await Timer(half, unit="ns")
    return gate


async def boot(dut, slot, exchange=None):
    start_clock(dut)
    name, pins, output = CASES[slot]
    trace = captures()[name]
    model, commit = rules.classify(trace.waveform())
    assert answers.encode_answer(model) == slot
    # Negative control uses #870's original idle-high CAN image in slot 4.
    flash = mkflash.build_layout(LAYOUT)[0] if exchange else build_chain_flash()
    board = Board(dut, flash)
    async with Running(board):
        if exchange == can_exchange:
            board.node = CanNode(CAN_BIT_NS)
            board.node.queue.append((0x321, bytes([0xFE])))
            board.node.start(board.t_edge0_ns + CAN_START_NS)
        await replay(board, trace, pins, board.t_of_edge(CLASSIFIER_LAUNCH_EDGE) - 0.5)
        await board.run_until(lambda: "peer_start" in board.marks, 65_000)
        assert board.marks["classifier_start"] == CLASSIFIER_LAUNCH_EDGE
        assert board.verdict == slot, (name, board.verdict)
        assert board.marks["verdict"] == CLASSIFIER_LAUNCH_EDGE + commit // CLK_PERIOD_NS
        if slot == answers.CAN_BYTE:
            assert board.marks["verdict"] == NOISE_VERDICT_EDGE
            assert board.marks["peer_start"] == NOISE_PEER_START_EDGE
        assert board.flash_transactions() == [(3, 0, 512), (3, 1024, 514), (3, 1024 * slot, 514)]
        assert int(dut.eng_run_mask.value) == 7
        assert int(dut.uio_mask_1.value) == 0 and int(dut.uio_mask_2.value) == BUS_ROW_MASK
        board.assert_zero_serial_loads()
        board.assert_bus_undriven(until_ns=board.t_of_edge(board.marks["peer_start"]))
        await Timer(10_000, unit="ns")
        if exchange:
            gate = await exchange(board)
            board._mark("framing", gate)
            board.assert_bus_undriven(until_ns=gate)
            drives = board.bus_drives()
            assert drives and all(int(v, 2) & BUS_ROW_MASK == 1 << output for _, v in drives), drives[:5]
            assert int(dut.uio_oe.value) & BUS_ROW_MASK == 0, "did not release after reply"
        else:
            assert board.chip_txd() == 1 and int(dut.uio_oe.value) == 1 << W1
            try:
                board.assert_bus_undriven()
            except AssertionError as exc:
                dut._log.info(f"caught early idle-high drive: {exc}")
            else:
                raise AssertionError("missed the idle-high negative control")
        board.assert_zero_serial_loads()
        board._mark("first_oe", board.bus_drives()[0][0])
    board.stop()
    if exchange == can_exchange:
        frames, errors = decode_chip_frames(board, board.marks["peer_start"])
        assert not errors and len(frames) == 2 and frames[0] == "ack", (frames, errors)
        assert frames[1].crc_ok and (frames[1].can_id, frames[1].data) == (0x322, [0xFF])
    # The board's "first_edge" stamp belongs to its CAN node only. Trace
    # times here are relative to edge zero of this boot, like its fetches.
    marks = ("classifier_start", "verdict", "peer_start", "noise_replay", "usb_replay",
             "usb_end", "framing", "first_oe", "first_dominant")
    row = dict(trace=name, pins=pins, verdict=board.verdict, reads=board.flash_transactions(),
               peer_mask=int(dut.uio_mask_2.value), first_oe=board.bus_drives()[0][1],
               cycles={k: board.mark_ns[k] / CLK_PERIOD_NS for k in marks if k in board.mark_ns})
    dut._log.info(f"peer measurement {row}")
    out = os.environ.get("PASSIVE_PEER_DIR")
    if out:
        filename = (model if exchange else "negative") + ".json"
        (Path(out) / filename).write_text(json.dumps(row, indent=2, sort_keys=True) + "\n")


@cocotb.test()
async def test_uart(dut):
    await boot(dut, answers.UART_BYTE, uart_exchange)


@cocotb.test()
async def test_can_after_noise(dut):
    await boot(dut, answers.CAN_BYTE, can_exchange)


@cocotb.test()
async def test_i2c_after_usb(dut):
    await boot(dut, answers.I2C_BYTE, i2c_exchange)


@cocotb.test()
async def test_spi(dut):
    await boot(dut, answers.SPI_BYTE, spi_exchange)


@cocotb.test()
async def test_negative_idle_high(dut):
    await boot(dut, answers.CAN_BYTE)
