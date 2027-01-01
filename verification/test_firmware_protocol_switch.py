"""Protocol switching from cold power-up: hear CAN, talk, switch to UART,
reject, release, load; then switch back to CAN the same way (issue #886,
epic #862 phase 3; DR 0034) on `tt_um_2amlogic_protocol_emulator` under `klt
functional-verification` (`request-firmware-protocol-switch.json`).

The board is `test_firmware_end_to_end.py`'s (a flash on `uio[0..3]`, pull-ups
on the bus row `uio[7:4]`), with the flash of `firmware/flash_layout_watch.json`:
Slot 0 `supervisor_watch`, Slot 1 `classify_watch`, Slot 2 `uart_peer_watch`,
Slot 4 `can_peer`. The CAN bus (the node's TXD AND the chip's W1 on W2) is
formed by `Traffic.can_bus`, since the board's own loop only looks at a node
when a DUT event wakes it.

One cold power-up runs the whole story, in this order:

  1. An error-passive CAN node: accepted `0x44`, Slot 4 loaded, the node is
     acknowledged and answered while the chip's own ACK and reply frames are
     on the bus; no rejection (the chip's own traffic is not evidence).
  2. 4.5 ms of silence: no rejection.
  3. One corrupted frame (a CAN frame with one bit inverted): no rejection.
  4. UART traffic: rejected `0x80`, Engine 2 stopped, `uio_oe[7:4] == 0` and
     W1 never dominant while stopping and reloading; accepted `0x42`, Slot 2
     loaded. Several requests and replies follow without a rejection.
  5. CAN again with the UART peer loaded and nothing else changed: rejected
     `0x80`, Engine 2 stopped, `uio_oe[7:4] == 0` and W1 recessive until the
     next peer; accepted `0x44`, Slot 4 loaded, the node acknowledged.

The firmware's status events (`uo_out`) are compared with the host model of
the chain (`classifier/watch.py`) fed the wire the chip saw, within
`TOLERANCE_NS`. A negative control feeds the same comparison the firmware's
events with the first rejection removed and requires it to fail.

Deterministic: seeded traffic, fixed node clock, fixed phase.
"""

from __future__ import annotations

import random
import sys
from bisect import bisect_right
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, Event, First, ReadOnly, RisingEdge, Timer, ValueChange
from cocotb.utils import get_sim_time

try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(__file__)
VERIFICATION_DIR = REPO_ROOT / "verification"
for p in (VERIFICATION_DIR, REPO_ROOT / "firmware" / "tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import mkflash
from classifier import answers, traces, watch
from firmware_artifacts import parse_hex_image
from reference_models import can_2a, uart
from reference_models.waveform import Signal
from reference_models.can_node import CanNode
from test_firmware_end_to_end import (  # noqa: E402  (the board of #870, unchanged)
    BUS_ROW_MASK, CLK_PERIOD_NS, NODE_BIT_NS, NODE_CAN_ID, NODE_DATA, PEER_DRIVE_MASK,
    RX_BIT, TX_BIT, Board, Running, line_level, node_start_ns, start_clock,
)

LAYOUT = REPO_ROOT / "firmware" / "flash_layout_watch.json"
BUILD = REPO_ROOT / "firmware" / "watch"
TOLERANCE_NS = CLK_PERIOD_NS

UART_BIT_PS = 50 * CLK_PERIOD_NS * 1000    # uart_peer.asm: 50 clocks per bit
UART_BAUD = 1_000_000_000_000 // UART_BIT_PS
SEED = 886_011
# The UART-only sequences on which earlier peers went silent long enough for
# the chip to accept CAN. 0x00 holds W2 low for 9 us, longer than a CAN bit;
# its retries come in groups of ten with a 200 us pause, too short for the
# peer's long-idle recovery. Then 0xFC, a disturbed 0x80 and a mix of bytes.
UART_ECHOES = (0x00,) * 160
UART_GROUPED = UART_ECHOES + (0x00,) * 180
UART_RETRIES = (0xFC,) * 180
UART_REQUESTS = UART_GROUPED + UART_RETRIES + (0x80,) + (0xFC,) * 48 + (0xA6, 0x00, 0x55, 0xE7)
UART_SPACING_NS = 50_000
UART_GROUP_PAUSE_NS = 150_000
# {request: the (from, to) ns after its start over which W2 is held low}.
# SKIPPED is before the peer's own START: no reply. ABORTED is during it: the
# peer drops the reply, which reads as 0xFF. ECHOED covers the samples of both
# probe pulses, so the peer takes it for a transceiver: it reads as 0xFE. One
# such reply costs nothing more; after a second in a row the peer also stays
# silent for one low episode, here the next request.
SKIPPED, ABORTED = ((9_750, 10_950),), ((10_400, 11_600),)
ECHOED = ((10_400, 10_900), (11_500, 12_000))
UART_NOISE = {0: ECHOED, 80: ECHOED, 81: ECHOED,
              160: SKIPPED, 161: ABORTED, 340: SKIPPED, 341: ABORTED, 520: SKIPPED}
UART_UNANSWERED = {82} | {i for i, spans in UART_NOISE.items() if spans == SKIPPED}


def uart_start_ns(index: int) -> int:
    """Start of request `index`, from the first one."""
    return index * UART_SPACING_NS + min(index, len(UART_GROUPED)) // 10 * UART_GROUP_PAUSE_NS


def build_switch_flash() -> bytes:
    flash, _report = mkflash.build_layout(LAYOUT)
    assert mkflash.check_layout(LAYOUT, flash) == []
    return flash


def compare(firmware, model, what: str) -> None:
    """`[(t_ns, status)]` from the pins against the model's. Same events in
    the same order, each within `TOLERANCE_NS`."""
    fw = [(t, s) for t, s in firmware]
    md = [(t, s) for t, s in model]
    assert [s for _, s in fw] == [s for _, s in md], (
        f"{what}: firmware {[hex(s) for _, s in fw]} vs model {[hex(s) for _, s in md]}")
    for (tf, s), (tm, _) in zip(fw, md):
        assert abs(tf - tm) <= TOLERANCE_NS, f"{what}: status {s:#04x} at {tf} ns, model {tm} ns"


def now_ps() -> int:
    return round(float(get_sim_time("ps")))


def snap_ps(t_ps: int) -> int:
    """The first grid point `>= t_ps`, in whole picoseconds: 10 ns after a
    clock edge. Every edge the bench drives lands there, so the host model,
    which reads the wire at whole nanoseconds, and the chip, which samples at
    the edges, see each edge on the same clock (an edge a fraction of a
    nanosecond after an edge would be one clock late on the chip and on time
    in the model)."""
    step = CLK_PERIOD_NS * 1000
    g = -(-((max(t_ps, 0) - 10_000) // step)) * step + 10_000
    while g < t_ps:
        g += step
    return g


async def wait_until_ps(t_ps: int) -> None:
    now = now_ps()
    if t_ps > now:
        await Timer(t_ps - now, unit="ps")


class Traffic:
    """Drives W2 with UART bytes and owns the CAN node, on the board's clock."""

    def __init__(self, board: Board, node: CanNode):
        self.board = board
        self.dut = board.dut
        self.node = node
        self.rng = random.Random(SEED)
        self.inject: list[tuple[float, int]] = []     # a second transmitter's edges
        self.injected = Event()
        self.stop = Event()
        self.can_connected = True

    def t(self, ns_after_start: float) -> float:
        return self.board.t_of_edge(self.board.marks["classifier_start"]) + ns_after_start

    async def wait_until(self, t_ns: float) -> None:
        await wait_until_ps(round(t_ns * 1000))

    async def uart(self, t0: float, seconds: float, byte: int | None = None) -> None:
        """Send 8N1 frames at the installed peer's bit rate, with one idle cell."""
        level = 1
        t_ps = round(t0 * 1000)
        await self.wait_until(t0)
        bits: list[int] = []
        while t_ps < round((t0 + seconds * 1e9) * 1000):
            data = self.rng.randrange(256) if byte is None else byte
            bits = [0] + [(data >> i) & 1 for i in range(8)] + [1]
            for bit in bits + [1]:                    # the byte, then one idle bit
                if bit != level:
                    level = bit
                    await self.drive(t_ps / 1000, level)
                else:
                    await self.wait_until(t_ps / 1000)
                t_ps += UART_BIT_PS
        if level != 1:
            await self.drive(t_ps / 1000, 1)

    async def drive(self, t_ns: float, level: int) -> None:
        """UART goes straight to W2: the CAN node is idle (TXD recessive)
        and a stopped peer leaves W1 to its pull-up, so the bus is W2."""
        g = snap_ps(max(round(t_ns * 1000), now_ps()))
        await wait_until_ps(g)
        self.board.note_wire(g / 1000, level)
        self.board.pads.drive(RX_BIT, level)

    def damaged_frame(self, t0: float) -> None:
        """One corrupted frame: a whole 125 kbit/s CAN 2.0A frame from a second
        transmitter with one bit inverted, so its CRC and stuffing are wrong.
        `can_bus` wires it onto the bus with the node and `W1`."""
        bits, tail = can_2a.encode_frame(NODE_CAN_ID, bytes([0x5A, 0xC3]), terminal_stuff=False)
        bits = list(bits)
        bits[24] ^= 1
        level = 1
        for i, b in enumerate(bits + tail + [1]):
            if b != level:
                level = b
                self.inject.append((t0 + i * NODE_BIT_NS, b))
        self.injected.set()

    async def can_bus(self, t0: float, frames: int) -> None:
        """Start the CAN node at `t0` and form the bus from then on: W2 is the
        node's TXD AND the chip's W1 (the transceiver), serviced here rather
        than by `Board._run`, which only looks at the node when a DUT event
        wakes it -- and a node started mid-run, on an idle chip, would wait
        for ever."""
        node, board = self.node, self.board
        await self.wait_until(t0)
        node.queue.extend((NODE_CAN_ID, bytes([(NODE_DATA + i) & 0xFF])) for i in range(frames))
        node.start(t0)
        bus, other = 1, 1                             # `other`: the injected transmitter
        while not self.stop.is_set():
            ev = node.pop_event()
            waiters = [ValueChange(self.dut.uio_out), ValueChange(self.dut.uio_oe)]
            if ev is not None:
                waiters.append(Timer(max(round(ev[1] * 1000) - now_ps(), 1), unit="ps"))
            if self.inject:
                waiters.append(Timer(max(round(self.inject[0][0] * 1000) - now_ps(), 1), unit="ps"))
            waiters.append(self.injected.wait())
            waiters.append(self.stop.wait())
            trig = await First(*waiters)
            if self.stop.is_set():
                return
            self.injected.clear()
            while self.inject and round(self.inject[0][0] * 1000) <= now_ps():
                other = self.inject.pop(0)[1]
            if isinstance(trig, Timer):
                if ev is not None and now_ps() >= round(ev[1] * 1000):
                    kind, _t_ns, _value = ev
                    if kind == "start":
                        node.fire("start", None)
                    else:
                        node.fire("sample", bus)
            await Timer(1, unit="ns")      # let the pins settle, then form the bus
            level = node.txd & board.chip_txd() & other
            if self.can_connected and level != bus:
                bus = level
                g = snap_ps(now_ps())
                await wait_until_ps(g)
                board.note_wire(g / 1000, bus)
                node.on_edge(g / 1000, bus)
                board.pads.drive(RX_BIT, bus)


async def status_events(board: Board) -> list[tuple[float, int]]:
    """`[(t_ns, status)]`: every change of `uo_out` to a non-zero status."""
    out, last = [], 0
    for ev in board.events:
        if ev["uo_out"] != last:
            last = ev["uo_out"]
            if last:
                out.append((ev["t_ns"], last))
    return out


def w1_low_intervals(board: Board, base_ns: float) -> list[tuple[float, float]]:
    segs, start = [], None
    for ev in board.events:
        low = (ev["uio_oe"] & PEER_DRIVE_MASK) and not (ev["uio_out"] & PEER_DRIVE_MASK)
        if low and start is None:
            start = ev["t_ns"] - base_ns
        if not low and start is not None:
            segs.append((start, ev["t_ns"] - base_ns))
            start = None
    return segs


def _wire_edges(changes, base_ns: float, *, registered=False) -> traces.Wire:
    """One wire from `[(t_ns, level)]`: the level at `base_ns`, then every change."""
    initial = level = 1
    edges = []
    base_ps = round(base_ns * 1000)
    for t_ns, lvl in changes:
        # A registered TX change follows the active clock edge in the RTL
        # delta cycle. The inputs being sampled on that edge still see the
        # old TX. Round up to the next whole ns representable by Waveform.
        delta_ps = round(t_ns * 1000) - base_ps + int(registered)
        if delta_ps <= 0:
            initial = level = lvl
        elif lvl != level:
            edges.append(((delta_ps + 999) // 1000, lvl))
            level = lvl
    return traces.Wire(initial, tuple(edges))


def wire_waveform(board: Board, base_ns: float) -> traces.Waveform:
    """The row as the chip saw it, from the edge Engine 1 was started on:
    W0 and W3 pulled high, W1 the chip's own transmit wire (the bench's repeated
    levels, two drivers logging the same edge, collapsed), W2 the bus."""
    w1 = [(ev["t_ns"], line_level(ev["uio_out"], ev["uio_oe"], TX_BIT)) for ev in board.events]
    end = (board.t_end_ns if board.t_end_ns else float(get_sim_time("ns"))) - base_ns
    return traces.Waveform((traces.Wire(1, ()), _wire_edges(w1, base_ns, registered=True), _wire_edges(board.wire, base_ns),
                            traces.Wire(1, ())), max(int(end), 1))


def model_events(board: Board, base_ns: float) -> list[tuple[float, int]]:
    wf = wire_waveform(board, base_ns)
    judge = watch.chain(wf)
    return [(base_ns + t, s) for t, s in judge.events], judge


def window_levels(board: Board, t0: float, t1: float) -> list[int]:
    """W1's level over [t0, t1]: the design's drive, else the pull-up."""
    out, prev = [], None
    for ev in board.events:
        if t0 <= ev["t_ns"] <= t1:
            lvl = line_level(ev["uio_out"], ev["uio_oe"], TX_BIT)
            if lvl != prev:
                out.append(lvl)
                prev = lvl
    return out


@cocotb.test()
async def test_images_and_switch_flash(dut):
    start_clock(dut)
    slots = mkflash.read_layout(LAYOUT)
    assert [(s["name"], s["address"]) for s in slots] == [
        ("boot", 0x000), ("classifier", 0x400), ("uart_peer", 0x800), ("can_peer", 0x1000)]
    assert slots[2]["image"] == "watch/uart_peer_watch.hex"
    flash = build_switch_flash()
    assert mkflash.check(flash[:512]) == []
    assert len(parse_hex_image(BUILD / "supervisor_watch.hex")) <= mkflash.BODY_WORDS
    assert len(parse_hex_image(BUILD / "classify_watch.hex")) == 236
    await ClockCycles(dut.clk, 2)


@cocotb.test()
async def test_hear_can_talk_switch_to_uart_and_back(dut):
    """The checklist of #886, in the order the committed images allow:
      1. CAN traffic from cold power-up: accepted `0x44`, Slot 4 loaded, the
         node acknowledged and answered -- the chip's own ACK and reply frames
         on the bus are not a rejection (DR 0034 section 2.4).
      2. 4.5 ms of silence: no rejection, Engine 2 keeps running.
      3. One corrupted frame (a CAN frame with one bit inverted): no rejection.
      4. UART traffic: rejected `0x80`, Engine 2 stopped, `uio_oe[7:4] == 0`,
         W1 never dominant while stopping and reloading, accepted `0x42`;
         the peer's replies are not evidence.
      5. CAN again with the UART peer loaded: rejected `0x80` with Engine 2
         stopped and the bus row released, accepted `0x44`, Slot 4 loaded.
    The firmware's status events are compared with the host model throughout."""
    start_clock(dut)
    board = Board(dut, build_switch_flash())        # node None: the CAN bus is formed below
    node = CanNode(NODE_BIT_NS, tec=128)
    traffic = Traffic(board, node)
    posts: list[tuple[float, int]] = []
    async with Running(board):
        chip = board.chip

        async def watch_mailbox():
            while True:
                # Observe each Engine 1 write, even if the previous byte is
                # still valid. Sample after the mailbox register updates.
                await RisingEdge(chip.mbox_w1)
                await RisingEdge(dut.clk)
                await ReadOnly()
                posts.append((float(get_sim_time("ns")), int(chip.mbox_data_0.value)))

        mbox = cocotb.start_soon(watch_mailbox())
        await board.run_until(lambda: "classifier_start" in board.marks, 130_000)
        cs = board.marks["classifier_start"]
        base_ns = board.t_of_edge(cs)

        def so_far() -> str:
            return (f"posts (us, byte) {[(round((tt - base_ns) / 1000), f'{b:#04x}') for tt, b in posts][-36:]}; "
                    f"node attempts {node.attempts} acked {node.acknowledged}; "
                    f"W1 low intervals {len(w1_low_intervals(board, base_ns))}")

        async def await_status(status: int, cycles: int, what: str) -> None:
            try:
                await board.run_until(lambda: int(dut.uo_out.value) == status, cycles)
            except AssertionError as exc:
                msg = f"{what}: {exc}; {so_far()}; RTL posts (us, byte) " \
                      f"{[(round((tt - base_ns) / 1000), f'{b:#04x}') for tt, b in posts][-60:]}; " \
                      f"status now {int(dut.uo_out.value):#04x}; W2 edges {len(board.wire)}"
                try:
                    md, judge = model_events(board, base_ns)
                    from classifier import watch as _w
                    mposts, _ = _w.posts(wire_waveform(board, base_ns))
                    msg += (f"; model {[(round(tt / 1000), f'{s:#04x}') for tt, s in md]}; "
                            f"model posts {[(round(e * 20 / 1000), f'{b:#04x}') for e, b in mposts][-60:]}")
                except Exception as inner:  # the diagnostic must not hide the failure
                    msg += f"; model could not be run: {inner!r}; W2 near {[(round(t - base_ns), l) for t, l in board.wire if abs(t - base_ns - 302310) < 60]}"
                raise AssertionError(msg) from None

        # 1. CAN: accepted, loaded, and the chip's own traffic on the bus.
        can = cocotb.start_soon(traffic.can_bus(float(get_sim_time("ns")) + 300_000, 3))
        await await_status(0x44, 8_000_000 // CLK_PERIOD_NS, "CAN was not accepted")
        await board.run_until(lambda: "peer_start" in board.marks, 60_000)
        try:
            await board.run_until(lambda: not node.queue and node.acknowledged >= 3 and len(node.received) >= 2, 1_200_000)
        except AssertionError as exc:
            raise AssertionError(f"{exc}; {so_far()}; node queue {len(node.queue)} attempts {node.attempts} acked "
                                 f"{node.acknowledged} received {len(node.received)} txd {node.txd} "
                                 f"{[d.kind for d in node.log][-24:]}; last wire {[(round(t), l) for t, l in board.wire[-8:]]}; "
                                 f"last events {[(round(ev['t_ns']), ev['uio_out'], ev['uio_oe']) for ev in board.events[-6:]]}") from None
        await ClockCycles(dut.clk, 400)                # the last reply's tail, then an idle bus
        assert not node.queue, node.queue
        assert int(dut.uo_out.value) == 0x44, "the chip's own CAN traffic rejected CAN"
        assert w1_low_intervals(board, base_ns), "the chip never transmitted: the own-traffic rule was not exercised"
        # 2. silence: the node's queue is empty, the bus idle for 4.5 ms.
        await ClockCycles(dut.clk, 4_500_000 // CLK_PERIOD_NS)
        assert int(dut.uo_out.value) == 0x44 and int(chip.eng_run_mask.value) == 0b0111, "silence rejected CAN"
        # 3. one corrupted frame.
        traffic.damaged_frame(float(get_sim_time("ns")) + 100_000)
        await ClockCycles(dut.clk, 3_000_000 // CLK_PERIOD_NS)
        assert int(dut.uo_out.value) == 0x44 and int(chip.eng_run_mask.value) == 0b0111, "a corrupted frame rejected CAN"
        # 4. UART: rejected, released, accepted.
        traffic.can_connected = False
        u3 = float(get_sim_time("ns")) + 200_000
        t = cocotb.start_soon(traffic.uart(u3, 12.0e-3, byte=0x55))
        await await_status(0x80, 12_000_000 // CLK_PERIOD_NS, "CAN was not rejected on UART traffic")
        # the pins at the edge the status changed, not at the next poll
        at = next(ev for ev in board.events if ev["uo_out"] == 0x80)
        rej_can = at["t_ns"]
        assert (at["uio_oe"] & BUS_ROW_MASK) == 0, f"status published with the bus row driven: {at['uio_oe']:#04x}"
        assert int(chip.eng_run_mask.value) == 0b011, "the rejected CAN peer must be stopped"
        assert (int(dut.uio_oe.value) & BUS_ROW_MASK) == 0, f"bus row driven after the rejection: {int(dut.uio_oe.value):#04x}"
        assert int(chip.uio_mask_2.value) == 0x00
        await await_status(0x42, 8_000_000 // CLK_PERIOD_NS, "UART was not accepted after the rejection")
        await board.run_until(lambda: int(chip.eng_run_mask.value) == 0b0111, 60_000)
        peer_start_again = float(get_sim_time("ns")) + 1
        assert 0 not in window_levels(board, rej_can - 1, peer_start_again + 1), "W1 went dominant while stopping and reloading"
        t.cancel()
        await traffic.drive(float(get_sim_time("ns")), 1)
        await ClockCycles(dut.clk, 1_200)     # peer's idle qualification after loading
        request_start = float(get_sim_time("ns")) + 100

        async def noise(t0: float, spans) -> None:
            for low, high in spans:
                await traffic.drive(t0 + low, 0)
                await traffic.drive(t0 + high, 1)

        for index, request in enumerate(UART_REQUESTS):
            # one exchange at a time: a 10 us request, a 10 us reply, idle
            start = request_start + uart_start_ns(index)
            if index in UART_NOISE:
                cocotb.start_soon(noise(start, UART_NOISE[index]))
            await traffic.uart(start, 10e-6, byte=request)
        await ClockCycles(dut.clk, 2_000)
        reply = Signal(1)
        for ev in board.events:
            if ev["t_ns"] >= request_start:
                reply.add(ev["t_ns"], line_level(ev["uio_out"], ev["uio_oe"], TX_BIT))
        starts = [uart_start_ns(i) for i in range(len(UART_REQUESTS))]
        replies = [(bisect_right(starts, frame.t_start - request_start) - 1, frame.data)
                   for frame in uart.UartDecoder(UART_BAUD).decode(reply)]
        changes = [(ev["t_ns"], hex(ev["uo_out"])) for ev in board.events
                   if ev["t_ns"] >= request_start and ev["uo_out"] != 0x42]
        assert not changes, f"UART-only retries changed status: {changes[:3]}, {len(replies)} replies"
        aborted = {ABORTED: 0xFF, ECHOED: 0xFE}
        expected = [(i, aborted.get(UART_NOISE.get(i), b ^ 0x5A)) for i, b in enumerate(UART_REQUESTS)
                    if i not in UART_UNANSWERED]
        assert replies == expected, replies
        # 5. CAN again while the UART peer is loaded.
        acked_before, received_before = node.acknowledged, len(node.received)
        traffic.can_connected = True
        can_again_ns = float(get_sim_time("ns"))
        node.queue.extend((NODE_CAN_ID, bytes([(NODE_DATA + i) & 0xFF])) for i in range(3))
        seen = len(board.events)
        await await_status(0x80, 12_000_000 // CLK_PERIOD_NS, "UART was not rejected on CAN traffic")
        at = next(ev for ev in board.events[seen:] if ev["uo_out"] == 0x80)
        rej_uart = at["t_ns"]
        assert (at["uio_oe"] & BUS_ROW_MASK) == 0, f"status published with the bus row driven: {at['uio_oe']:#04x}"
        assert int(chip.eng_run_mask.value) == 0b011, "the rejected UART peer must be stopped"
        assert (int(dut.uio_oe.value) & BUS_ROW_MASK) == 0, f"bus row driven after the rejection: {int(dut.uio_oe.value):#04x}"
        assert int(chip.uio_mask_2.value) == 0x00
        await await_status(0x44, 8_000_000 // CLK_PERIOD_NS, "CAN was not accepted after the rejection")
        await board.run_until(lambda: int(chip.eng_run_mask.value) == 0b0111, 60_000)
        assert int(chip.uio_mask_2.value) == 0xF0
        assert 0 not in window_levels(board, rej_uart - 1, float(get_sim_time("ns")) + 1), (
            "W1 went dominant while stopping and reloading")
        try:
            await board.run_until(
                lambda: not node.queue and node.acknowledged >= acked_before + 3
                and len(node.received) >= received_before + 2, 1_500_000)
        except AssertionError as exc:
            raise AssertionError(
                f"{exc}; queue {len(node.queue)} attempts {node.attempts} acked {node.acknowledged} "
                f"(before {acked_before}) received {len(node.received)} (before {received_before}) "
                f"txd {node.txd} status {int(dut.uo_out.value):#04x} run {int(chip.eng_run_mask.value):#06b} "
                f"log {[d.kind for d in node.log][-24:]}; {so_far()}") from None
        await ClockCycles(dut.clk, 400)
        assert int(dut.uo_out.value) == 0x44, "the chip's own CAN traffic rejected CAN"
        mbox.cancel()
        traffic.stop.set()
        await can
        board.t_end_ns = float(get_sim_time("ns"))
        fw = await status_events(board)
        md, _judge = model_events(board, base_ns)
        compare(fw, md, "switch chain")
        assert [s for _, s in fw] == [0x44, 0x80, 0x42, 0x80, 0x44], fw
        board.assert_zero_serial_loads()
    board.stop()
    tx = board.flash_transactions()
    assert tx == [(0x03, 0x000000, 512), (0x03, 0x000400, 514), (0x03, 0x001000, 514),
                  (0x03, 0x000800, 514), (0x03, 0x001000, 514)], tx
    for new, start_ns, rejected_ns, accepted_ns in (
            ("uart", u3, fw[1][0], fw[2][0]), ("can", can_again_ns, fw[3][0], fw[4][0])):
        first_edge = next(t_ns for t_ns, _level in board.wire if t_ns >= start_ns)
        dut._log.info(
            f"SWITCH latency to {new}: first edge {first_edge} ns; rejection {(rejected_ns - first_edge) / 1000:.1f} us; "
            f"acceptance {(accepted_ns - first_edge) / 1000:.1f} us (1 observation each)")
    dut._log.info(
        f"SWITCH (klt-flow Icarus RTL, 20 ns clock): classifier start edge {cs}; status "
        f"{[(t, f'{s:#04x}') for t, s in fw]} (absolute simulation ns); "
        f"UART {len(replies)} decoded replies for {len(UART_REQUESTS)} requests, "
        f"first four (slot, byte) {replies[:4]}, noise on requests {sorted(UART_NOISE)}; "
        f"node acknowledged {node.acknowledged}, received {len(node.received)}; "
        f"CAN traffic restarted at {can_again_ns} ns; flash {tx}")


@cocotb.test()
async def test_names_without_peer_images(dut):
    """Cold boot; real two- and three-wire bursts name I2C and SPI."""
    start_clock(dut)
    board = Board(dut, build_switch_flash())
    async with Running(board):
        await board.run_until(lambda: "classifier_start" in board.marks, 130_000)
        for pins, name in (((4, 6), 0x45), ((4, 6, 7), 0x46)):
            for i in range(80):  # include a complete burst after any partial earlier capture
                for pin in pins:
                    board.pads.drive(pin, i % 2)
                await Timer(2, unit="us")
            await board.run_until(lambda: int(dut.uo_out.value) == name, 100_000)
            await ClockCycles(dut.clk, 60_000)  # long enough for an accidental full load
            assert int(board.chip.eng_run_mask.value) == 0b0011
            assert int(board.chip.uio_mask_2.value) == 0
            assert board.flash_transactions() == [(3, 0, 512), (3, 1024, 514)]
        board.assert_bus_undriven()
    board.stop()


@cocotb.test()
async def test_negative_control_the_comparison_can_fail(dut):
    """The bench's own check: the firmware's events with the first rejection
    removed, or with a rejection moved by a burst, must not pass."""
    start_clock(dut)
    registered = _wire_edges([(100.001, 0)], 0.001, registered=True)
    assert registered.level_at(100) == 1 and registered.level_at(120) == 0
    events = [(1_000.0, 0x42), (2_000.0, 0x80), (2_500.0, 0x44), (3_000.0, 0x80), (3_500.0, 0x42)]
    model = [(1_010.0, 0x42), (2_005.0, 0x80), (2_515.0, 0x44), (3_000.0, 0x80), (3_510.0, 0x42)]
    compare(events, model, "control: equal")
    for broken, what in (
        ([e for e in events if e[1] != 0x80][:1] + [e for e in events if e[1] != 0x80][1:], "rejections removed"),
        ([(t + 200_000 if s == 0x80 else t, s) for t, s in events], "a rejection moved by 200 us"),
        ([(t, 0x44 if s == 0x80 else s) for t, s in events], "a rejection reported as an acceptance"),
    ):
        try:
            compare(broken, model, f"control: {what}")
        except AssertionError as exc:
            dut._log.info(f"SWITCH negative control ({what}): caught: {str(exc)[:160]}")
        else:
            raise AssertionError(f"{what}: the comparison passed")
    await ClockCycles(dut.clk, 2)
