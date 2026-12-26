"""Cold power-up end to end: hear a protocol, name it, load its program, join
the bus (issue #870, epic #862 phase 3) on `tt_um_2amlogic_protocol_emulator`
under `klt functional-verification` (`request-firmware-end-to-end.json`,
Icarus Verilog, 20 ns clock).

What is on the board
--------------------
Only a flash: every run starts from cold power-up with `rst_n` low, `MODE`
low, boot strap `ui_in[6:5] = 01`, an external SPI NOR flash
(`reference_models/spi_flash.py`, `SpiFlashModel`) on `uio[0..3]`, and
pull-ups on the bus row `uio[7:4]` (`W0..W3`). Nothing is ever written into a
program memory by the bench (`serial_loaded == 0` on all four banks).

The flash holds the chain that DR 0030 section 5 places and DR 0033 names as
its default, assembled here from the committed images because
`firmware/flash_layout.json` does not name it yet:

  slot 0  `build/supervisor.hex`      Engine 0, the SPI-flash runtime loader
  slot 1  `build/classify_rules.hex`  Engine 1, the rules classifier (#867)
  slot 2  `build/uart_peer.hex`       the UART peer for the bus row (#885)
  slot 4  `build/can_peer.hex`        the CAN peer for the bus row (#885)

DR 0033 is **Proposed**: placing `classify_rules.asm` in slot 1 here uses it,
it does not ratify it.

The other end of the bus: `reference_models/can_node.py`
-------------------------------------------------------
An independent classic CAN controller with automatic retransmission on its
own clock (`+0.2 %` here, so a bit is `8,016 ns` against the chip's `8,000`).
It transmits a frame, releases the ACK slot, **samples the bus there itself**
and only calls the frame acknowledged if it read dominant. It follows the
standard's fault confinement: nobody answering is an ACK error, which costs
eight error-count points and an error flag; a node that is alone on the bus
is error passive after sixteen such frames, and from then on waits the passive
error flag, the error delimiter, the intermission and suspend transmission
(twenty-six recessive bits) before it tries again. The bench never tells the
node what the chip did: it only tells it the level of the wire.

What the chip has to do, and what is measured
---------------------------------------------
 1. Boot ROM (58,793 cycles) loads the supervisor; the supervisor loads slot 1
    into Engine 1 (`PIN_UIO_MASK = 0x00`, `uio_oe[7:4] == 0`).
 2. The classifier watches `uio[7:4]` and posts one byte to Engine 0's mailbox.
    **The name reaches the bench only through that mailbox** (there is no pin
    for it, DR 0030 section 5): `mbox_valid[0]` and `mbox_data_0`.
 3. The supervisor loads the slot the byte names into Engine 2 and starts it
    with `PIN_UIO_MASK = 0xF0`: the CAN program, `can_peer`.
 4. `can_peer` joins a retry the node is in the middle of, receives the frame,
    checks stuffing and CRC-15, and drives the ACK slot dominant. The node
    sees it. The reply the peer then sends is decoded by `can_2a.CanReceiver`
    on the chip's own wire and is acknowledged by the node.

The time from the first bus edge the classifier sees to the first dominant
level the chip drives is split where the chip itself splits: identifying
(first edge -> classifier's mailbox byte), loading (mailbox byte -> Engine 2's
first instruction) and joining (Engine 2's first instruction -> ACK). Every
frame the node sent without an acknowledge before that is counted and stated.

Cross-checks
------------
* `classifier.rules.classify` (the cycle-exact host model of
  `classify_rules.asm`, #867) is fed the wire the chip saw, from the edge
  Engine 1 was started on, and must give the same name on the same edge.
* The load time must equal the 52,495 cycles the supervisor bench measured
  (#866).

What this bench does not claim
------------------------------
The frozen classifier names the retry traffic CAN only when its eighteen-edge
window spans the end of one attempt and the start of the next (launch phases
28..40 of the node's 71-bit attempt, `CanNode` alone + `rules.classify`), and
never names the error-active retry traffic (eleven-bit gaps) at all: that is
recorded here as the unknown-traffic case, not hidden. The node's frame shape
is the one `can_peer` accepts (identifier `0x321`, one data byte).

Deterministic: fixed images, fixed node clock, fixed phase, no randomisation.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import (
    ClockCycles,
    Event,
    First,
    ReadOnly,
    RisingEdge,
    Timer,
    ValueChange,
)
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
from classifier import answers, rules, traces
from firmware_artifacts import parse_hex_image
from reference_models.can_2a import CanReceiver
from reference_models.can_node import CanNode
from reference_models.spi_flash import SpiFlashModel
from reference_models.waveform import Signal
from uio_pads import UioPads

CLK_PERIOD_NS = 20
STRAP_SPI_UI_IN = 0x01 << 5  # MODE=0 (ui_in[7]=0), strap=01 (ui_in[6:5]=01)

# DR 0030 pin map on uio[7:0].
CS0, MOSI, MISO, SCK = 0, 1, 2, 3
W0, W1, W2, W3 = 4, 5, 6, 7
TX_BIT, RX_BIT = W1, W2           # CAN_TXD / CAN_RXD of the bus-row peers
FLASH_DRIVE_MASK = (1 << CS0) | (1 << MOSI) | (1 << SCK)  # 0x0B
BUS_ROW_MASK = 0xF0
PEER_DRIVE_MASK = 1 << TX_BIT     # 0x20: the only bus pin a peer may drive

# The chain, at DR 0030's slot addresses.
BOOT_SLOT, CLASSIFIER_SLOT, UART_SLOT, CAN_SLOT = 0, 1, 2, 4
BUILD = REPO_ROOT / "firmware" / "build"
HEX = {name: BUILD / f"{name}.hex" for name in ("supervisor", "classify_rules", "uart_peer", "can_peer")}
SLOT_OF = {CLASSIFIER_SLOT: "classify_rules", UART_SLOT: "uart_peer", CAN_SLOT: "can_peer"}
# Measured on this chain by `test_firmware_supervisor.py` (#866).
SUPERVISOR_LOAD_CYCLES = 52_495

# CAN: the chip's peers run at 400 core cycles per bit; the node's own clock
# sits +0.2 % from that (the node is slower, as a warm crystal might be).
CAN_BIT_NS = 400 * CLK_PERIOD_NS
NODE_CLOCK_OFFSET = 0.002
NODE_BIT_NS = CAN_BIT_NS * (1.0 + NODE_CLOCK_OFFSET)
NODE_CAN_ID, NODE_DATA = 0x321, 0xFE   # the frame can_peer accepts (#885)
REPLY_CAN_ID = 0x322
# Where the classifier's start falls in the node's attempt (bits after the
# node's SOF). `rules.classify` names the traffic CAN for 28..40.
NODE_PHASE_BITS = 34
# Edge (from the rig's edge 0) on which Engine 1 is started on this chain;
# `test_...` logs the edge it sees and asserts this value.
CLASSIFIER_LAUNCH_EDGE = 111_283
NODE_START_NS = (CLASSIFIER_LAUNCH_EDGE * CLK_PERIOD_NS - NODE_PHASE_BITS * NODE_BIT_NS)
# Rounded onto a mid-clock-phase node grid, relative to the rig's edge 0:
# every node event lands 10 ns after a clock edge, never on one.
NODE_START_NS = NODE_START_NS - (NODE_START_NS % CLK_PERIOD_NS) + CLK_PERIOD_NS / 2

# UART: 19,200 baud 8N1 (52,083.33 ns per bit) is inside the band the frozen
# classifier names UART without a stuffing signature (`min_fp7 >= 45`).
UART_BAUD = 19200
UART_BIT_NS = 1e9 / UART_BAUD
UART_BIT_PS = 1_000_000_000_000 // UART_BAUD     # 52,083,333 ps: whole picoseconds
UART_BYTES = [0x55] * 12
UART_START_NS = 2_600_000          # relative to the rig's edge 0: after the classifier started


class Running:
    """`async with Running(board):` -- powers the board up on entry and, come
    what may, releases the DUT on exit, so a failed test never leaves its pad
    model and flash driving the next one."""

    def __init__(self, board: Board):
        self.board = board

    async def __aenter__(self) -> Board:
        await self.board.power_up()
        return self.board

    async def __aexit__(self, *_exc) -> bool:
        self.board.abort()
        return False


def start_clock(dut) -> None:
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())


def build_chain_flash(can_image: str = "can_peer") -> bytes:
    """Slot 0 (boot format) and image slots 1, 2 and 4; everything else erased."""
    flash = bytearray([mkflash.ERASED]) * (5 * mkflash.SLOT_BYTES)
    boot = mkflash.build(parse_hex_image(HEX["supervisor"]))
    flash[0:len(boot)] = boot
    for slot, name in SLOT_OF.items():
        image = mkflash.build_image(parse_hex_image(HEX[can_image if slot == CAN_SLOT else name]))
        at = slot * mkflash.SLOT_BYTES
        flash[at:at + mkflash.SLOT_BYTES] = image
    return bytes(flash)


def line_level(uio_out: int, uio_oe: int, pin: int, pulled_up: bool = True) -> int:
    """Level of a `uio` line: what the design drives, else the pull-up -- or
    0 for a flash pin nobody pulls (`SCK`, `MOSI`), as the supervisor bench reads them."""
    if (uio_oe >> pin) & 1:
        return (uio_out >> pin) & 1
    return 1 if pulled_up else 0


class Board:
    """Cold power-up rig: drives the flash on `uio[0..3]`, forms the CAN bus
    (`node TXD AND chip W1`) on `W2`, and stamps what the chip does."""

    def __init__(self, dut, flash_bytes: bytes, node: CanNode | None = None):
        self.dut = dut
        self.chip = getattr(dut, "u_dut", dut)
        self.pads = UioPads(dut, pulls={CS0: "up", W0: "up", W1: "up", W2: "up", W3: "up"},
                            name="dr0030-end-to-end-board")
        self.flash = SpiFlashModel(flash_bytes)
        self.node = node
        self.events: list[dict] = []        # every change of uio_out / uio_oe
        self.marks: dict[str, int] = {}     # named edges (from the rig's edge 0)
        self.verdict: int | None = None
        self.wire: list[tuple[float, int]] = []   # (t_ns, level) of W2, as driven
        self.t_edge0_ns = 0.0
        self._bus = 1
        self._task = None
        self._stop = Event()
        self.t_end_ns = 0.0

    def edge_of(self, t_ns: float) -> int:
        return round((t_ns - self.t_edge0_ns) / CLK_PERIOD_NS)

    def t_of_edge(self, edge: int) -> float:
        return self.t_edge0_ns + edge * CLK_PERIOD_NS

    async def power_up(self) -> None:
        dut = self.dut
        await Timer(1, unit="ns")
        dut.ena.value = 1
        dut.ui_in.value = STRAP_SPI_UI_IN
        dut.rst_n.value = 0
        await ClockCycles(dut.clk, 10)
        self.pads.start()
        self.pads.drive(RX_BIT, 1)
        await RisingEdge(dut.clk)
        dut.rst_n.value = 1
        await RisingEdge(dut.clk)  # edge 0: mode-sampling edge
        await ReadOnly()
        self.t_edge0_ns = float(get_sim_time("ns"))
        await Timer(1, unit="ns")
        self._task = cocotb.start_soon(self._run())

    def _mark(self, name: str, t_ns: float) -> None:
        if name not in self.marks:
            self.marks[name] = self.edge_of(t_ns)
            self.dut._log.info(f"E2E {name} edge={self.marks[name]} t={t_ns:.1f} ns")

    def chip_txd(self) -> int:
        dut = self.dut
        return line_level(int(dut.uio_out.value), int(dut.uio_oe.value), TX_BIT)

    def _drive_bus(self, t_ns: float) -> None:
        """The wired-AND CAN bus as the bench forms it: the node's TXD and the
        chip's W1. Only ever applied to the chip's RXD (W2)."""
        if self.node is None:
            return
        bus = self.node.txd & self.chip_txd()
        if bus != self._bus:
            self._bus = bus
            self.note_wire(t_ns, bus)
            self.node.on_edge(t_ns, bus)
            self.pads.drive(RX_BIT, bus)

    def note_wire(self, t_ns: float, level: int) -> None:
        """Record a transition of W2 as the bench drove it; the first one the
        running classifier could see is the start of the measured time."""
        self.wire.append((t_ns, level))
        if "classifier_start" in self.marks and "first_edge" not in self.marks \
                and t_ns >= self.t_of_edge(self.marks["classifier_start"]):
            self._mark("first_edge", t_ns)

    def _on_change(self) -> None:
        dut, chip = self.dut, self.chip
        t_ns = float(get_sim_time("ns"))
        out_v, oe_v = int(dut.uio_out.value), int(dut.uio_oe.value)
        self.events.append({"t_ns": t_ns, "edge": self.edge_of(t_ns), "uio_out": out_v, "uio_oe": oe_v,
                            "uo_out": int(dut.uo_out.value)})
        if int(chip.eng_run_mask.value) == 0b011:
            self._mark("classifier_start", t_ns)
        if (int(chip.mbox_valid.value) & 0x1) and self.verdict is None:
            self.verdict = int(chip.mbox_data_0.value)
            self._mark("verdict", t_ns)
        if (int(chip.eng_run_mask.value) & 0x4) and int(chip.eng2_active.value) == 1 \
                and int(chip.u_eng2_core.fetch_valid.value) == 1:
            self._mark("peer_start", t_ns)
        if (oe_v & PEER_DRIVE_MASK) and not (out_v & PEER_DRIVE_MASK):
            self._mark("first_dominant", t_ns)
        # the flash
        self.flash.step(t_ns, line_level(out_v, oe_v, CS0), line_level(out_v, oe_v, SCK, False),
                        line_level(out_v, oe_v, MOSI, False))
        pending = self.flash.miso(t_ns + CLK_PERIOD_NS)
        return pending

    async def _run(self) -> None:
        dut = self.dut
        while True:
            waiters = [ValueChange(dut.uio_out), ValueChange(dut.uio_oe), ValueChange(dut.uo_out),
                       ValueChange(self.chip.eng_run_mask), ValueChange(self.chip.mbox_valid),
                       ValueChange(self.chip.eng2_active), self._stop.wait()]
            ev = self.node.pop_event() if self.node is not None else None
            if ev is not None:
                now_ps = round(float(get_sim_time("ps")))
                waiters.append(Timer(max(round(ev[1] * 1000) - now_ps, 1), unit="ps"))
            trig = await First(*waiters)
            if self._stop.is_set():
                return
            if isinstance(trig, Timer):
                if ev is None or round(float(get_sim_time("ps"))) < round(ev[1] * 1000):
                    continue  # a nearer event came first; recompute
                kind, t_ns, _value = ev
                if kind == "start":
                    self.node.fire("start", None)
                else:
                    self.node.fire("sample", self._bus)
                self._drive_bus(t_ns)
                continue
            await ReadOnly()
            pending = self._on_change()
            await Timer(1, unit="ns")
            if pending is None:
                self.pads.release(MISO)
            else:
                self.pads.drive(MISO, pending)
            # the bus: the chip's W1 may have changed (1 ns later, with MISO)
            self._drive_bus(float(get_sim_time("ns")))

    async def run_until(self, cond, max_cycles: int, *, every: int = 200) -> None:
        """Step the clock until `cond()` holds, at most `max_cycles`."""
        for _ in range(0, max_cycles, every):
            if cond():
                return
            await ClockCycles(self.dut.clk, every)
        assert cond(), f"condition not reached within {max_cycles} cycles"

    def assert_zero_serial_loads(self) -> None:
        for bank_name, pm in (("eng0", self.dut.u_prog_mem), ("eng1", self.chip.u_eng1_pm),
                              ("eng2", self.chip.u_eng2_pm), ("eng3", self.chip.u_eng3_pm)):
            assert int(pm.serial_loaded.value) == 0, f"{bank_name}: serial_loaded != 0"

    def abort(self) -> None:
        """Release the DUT without judging anything (a test that failed)."""
        self._stop.set()
        self.t_end_ns = float(get_sim_time("ns"))
        if self._task is not None:
            self._task.kill()
            self._task = None
        self.pads.stop()

    def stop(self) -> None:
        self.abort()
        self.pads.assert_no_contention()
        assert self.flash.violations == [], f"SpiFlashModel violations: {self.flash.violations[:5]}"

    def flash_transactions(self) -> list[tuple[int, int, int]]:
        return [(tx["opcode"], tx["address"], tx["bytes_read"]) for tx in self.flash.transactions]

    def chip_wire(self, from_edge: int | None = None) -> tuple[Signal, float]:
        """The level the chip drove on W1 over time, as a `Signal` from the
        first recorded event (or from `from_edge`)."""
        sig = None
        for ev in self.events:
            if from_edge is not None and ev["edge"] < from_edge:
                continue
            lvl = line_level(ev["uio_out"], ev["uio_oe"], TX_BIT)
            if sig is None:
                sig = Signal(lvl, name="chip-W1")
            else:
                sig.add(ev["t_ns"], lvl)
        assert sig is not None, "no events recorded on the chip's W1"
        return sig, self.t_end_ns

    def classifier_waveform(self) -> traces.Waveform:
        """The wire the classifier saw: W2 from the edge Engine 1 was started
        on (trace `t = 0` sits 500 ps before that edge, as in
        `test_firmware_classify_rules.py`)."""
        base_ns = self.t_of_edge(self.marks["classifier_start"]) - 0.5
        level = 1                     # the bus idles recessive
        for t_ns, lvl in self.wire:
            if t_ns <= base_ns:
                level = lvl
        edges = [(int(round(t_ns - base_ns)), lvl) for t_ns, lvl in self.wire if t_ns > base_ns]
        if "verdict" in self.marks:
            dur = (self.marks["verdict"] - self.marks["classifier_start"]) * CLK_PERIOD_NS + 400
        else:
            dur = int(get_sim_time("ns") - base_ns)
        return traces.Waveform((traces.Wire(level, tuple(edges)),), int(dur))


def decode_chip_frames(board: Board, from_edge: int) -> tuple[list, list]:
    """Frames the chip sent on W1 after `from_edge`, by `CanReceiver`, with a
    lone one-bit dominant ACK pulse skipped."""
    sig, t_end = board.chip_wire(from_edge)
    rec = CanReceiver(CAN_BIT_NS)
    frames, violations = [], []
    t = board.t_of_edge(from_edge)
    while True:
        nxt = None
        for et, ev in sig.transitions:
            if et >= t and ev == 0:
                nxt = et
                break
        if nxt is None:
            break
        # an ACK pulse is dominant for one bit and recessive for the next three
        # dominant for the whole first bit, recessive through the next one
        is_ack = sig.value_at(nxt + 0.8 * CAN_BIT_NS) == 0 and sig.value_at(nxt + 1.2 * CAN_BIT_NS) == 1 \
            and sig.value_at(nxt + 1.8 * CAN_BIT_NS) == 1
        if is_ack:
            frames.append("ack")
            t = nxt + CAN_BIT_NS
            continue
        res = rec.decode(sig, nxt, t_end)
        if not res.frames:
            break
        frames.extend(res.frames)
        violations.extend(res.violations)
        t = res.frames[-1].t_end + CAN_BIT_NS
    return frames, violations


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@cocotb.test()
async def test_images_and_chain_flash(dut):
    """The four committed images exist, fit their slots, and the chain flash
    is sound: the boot image passes `mkflash.check`, every image slot passes
    `check_image`, and the peers keep to the bus row (`UIO_DIR = 0x20`)."""
    start_clock(dut)
    for name, path in HEX.items():
        assert path.is_file(), f"missing {path}"
        words = parse_hex_image(path)
        cap = mkflash.BODY_WORDS if name == "supervisor" else mkflash.WORDS
        assert len(words) <= cap, f"{name}: {len(words)} words > {cap}"
    flash = build_chain_flash()
    assert mkflash.check(flash[:512]) == []
    for slot in SLOT_OF:
        at = slot * mkflash.SLOT_BYTES
        assert mkflash.check_image(flash[at:at + mkflash.SLOT_BYTES]) == []
    assert flash[3 * mkflash.SLOT_BYTES:4 * mkflash.SLOT_BYTES] == bytes([mkflash.ERASED]) * mkflash.SLOT_BYTES
    await ClockCycles(dut.clk, 2)


@cocotb.test()
async def test_hear_can_load_can_and_acknowledge_a_retried_frame(dut):
    """The checklist of #870 for CAN: from cold power-up with only the flash,
    the chip names an unannounced CAN node, loads the CAN program, and a frame
    the node has to retry is acknowledged; the time from the first edge to the
    acknowledge is split into identifying, loading and joining; the frames
    missed before that are counted."""
    start_clock(dut)
    board = Board(dut, build_chain_flash())
    node = CanNode(NODE_BIT_NS, tec=128)      # alone on the bus for sixteen frames already
    node.queue.append((NODE_CAN_ID, bytes([NODE_DATA])))
    board.node = node
    async with Running(board):
        node.start(board.t_edge0_ns + NODE_START_NS)

        # Boot + classifier load (~111.3k cycles) + identification (<= 71 bits).
        await board.run_until(lambda: board.verdict is not None, 111_300 + 40_000)
        assert board.verdict == answers.CAN_BYTE, (
            f"the classifier named the bus {board.verdict!r} ({board.verdict:#04x}); "
            f"expected CAN {answers.CAN_BYTE:#04x}")

        # Cross-check the name and its edge against the host model of the classifier.
        wf = board.classifier_waveform()
        model_ans, model_commit_ns = rules.classify(wf)
        assert model_ans == "can", f"rules.classify says {model_ans!r} for the wire the chip saw"
        model_edge = board.marks["classifier_start"] + model_commit_ns // CLK_PERIOD_NS
        assert model_edge == board.marks["verdict"], (
            f"classifier commit: RTL edge {board.marks['verdict']}, rules.classify edge {model_edge}")
        phase_bits = (board.t_of_edge(board.marks["classifier_start"]) - node_start_ns(node, board)) / NODE_BIT_NS
        dut._log.info(f"E2E node phase at classifier start: {phase_bits:.2f} bits after the node's SOF")

        # Loading: exactly one flash transaction, for slot 4, then Engine 2 runs.
        await board.run_until(lambda: "peer_start" in board.marks, 60_000)
        load_cycles = board.marks["peer_start"] - board.marks["verdict"]
        assert SUPERVISOR_LOAD_CYCLES <= load_cycles <= SUPERVISOR_LOAD_CYCLES + 8, (
            f"load took {load_cycles} cycles; the supervisor bench measured {SUPERVISOR_LOAD_CYCLES}")

        # Joining: the node's next unacknowledged attempt gets its ACK.
        await board.run_until(lambda: node.acknowledged > 0, 71 * 400 + 50_000)
        await board.run_until(lambda: len(node.received) > 0, 120 * 400)   # the reply, acknowledged by the node
        await ClockCycles(dut.clk, 200)

        # The split, in core cycles, from the first edge the classifier saw.
        m = board.marks
        assert m["first_edge"] <= m["verdict"] < m["peer_start"] < m["first_dominant"], m
        identifying = m["verdict"] - m["first_edge"]
        joining = m["first_dominant"] - m["peer_start"]
        total = m["first_dominant"] - m["first_edge"]
        missed = sum(1 for d in node.log if d.kind == "ack_error")
        acked = [d for d in node.log if d.kind == "ack_ok"]
        assert len(acked) == 1 and missed >= 1, f"ack_ok={len(acked)}, ack_error={missed}"
        assert not [d for d in node.log if d.kind in ("bit_error", "form_error", "stuff_error", "crc_error")], (
            f"the node saw errors on the bus: {[d for d in node.log if 'error' in d.kind]}")
        assert node.tec == 127, f"TEC after one acknowledged frame: {node.tec}"
        # Every attempt that failed ended before the peer was running; the one
        # that succeeded started after it.
        sof_of = {d.detail["number"]: d.t_ns for d in node.log if d.kind == "attempt"}
        first_dom_ns = board.t_of_edge(m["first_dominant"])
        ok = acked[0]
        assert ok.detail["number"] == missed + 1, vars(ok)
        assert sof_of[ok.detail["number"]] > board.t_of_edge(m["peer_start"]), "an attempt began before the peer ran"
        assert first_dom_ns <= ok.t_ns - 0.5 * NODE_BIT_NS, (
            "the chip's dominant level came too late for the node's ACK sample")

        # The chip drove nothing on the bus row before Engine 2 ran, and only W1 after.
        for ev in board.events:
            if ev["edge"] < m["peer_start"]:
                assert (ev["uio_oe"] & BUS_ROW_MASK) == 0, f"bus driven before the peer ran: {ev}"
                assert (ev["uio_oe"] & ~FLASH_DRIVE_MASK) == 0, f"non-flash pin driven: {ev}"
            else:
                assert ev["uio_oe"] in (0x00, PEER_DRIVE_MASK), f"peer drove {ev['uio_oe']:#04x}: {ev}"
        chip = board.chip
        assert int(chip.uio_mask_1.value) == 0x00 and int(chip.uio_mask_2.value) == BUS_ROW_MASK
        assert int(chip.uio_mask_0.value) == 0x0F
        assert int(chip.eng_run_mask.value) == 0b0111, f"eng_run_mask={int(chip.eng_run_mask.value):#03x}"
        board.assert_zero_serial_loads()

        assert node.received == [(REPLY_CAN_ID, [(NODE_DATA + 1) & 0xFF])], node.received

    board.stop()
    assert board.flash_transactions() == [
        (0x03, 0x000000, 512), (0x03, 0x000400, 514), (0x03, 0x001000, 514)], board.flash_transactions()
    # The chip's own wire: one dominant ACK pulse, then the reply frame, well formed.
    frames, violations = decode_chip_frames(board, m["peer_start"])
    assert frames and frames[0] == "ack", f"first thing the chip drove was not an ACK pulse: {frames}"
    reply = frames[1]
    assert reply.can_id == REPLY_CAN_ID and reply.data == [(NODE_DATA + 1) & 0xFF], vars(reply)
    # On the chip's own wire the ACK slot of its reply is recessive: the
    # node's acknowledge is on the bus (W2), where `CanReceiver` must see it.
    assert reply.crc_ok and reply.ack_slot_level == 1 and len(frames) == 2, vars(reply)
    assert violations == [], f"CanReceiver violations on the chip's reply: {violations}"
    bus = Signal(1, name="bus-W2")
    for t_ns, lvl in board.wire:
        bus.add(t_ns, lvl)
    bus_frames = CanReceiver(CAN_BIT_NS).decode(bus, sof_of[ok.detail["number"]] - 0.5 * NODE_BIT_NS,
                                                board.t_end_ns)
    got = [(f.can_id, f.data, f.crc_ok, f.ack_slot_level) for f in bus_frames.frames]
    assert got == [(NODE_CAN_ID, [NODE_DATA], True, 0), (REPLY_CAN_ID, [(NODE_DATA + 1) & 0xFF], True, 0)], got
    assert bus_frames.violations == [], f"CanReceiver violations on the bus: {bus_frames.violations}"
    dut._log.info(
        f"E2E CAN (klt-flow Icarus RTL, 20 ns clock): first edge {m['first_edge']}, verdict {m['verdict']}, "
        f"peer start {m['peer_start']}, first dominant {m['first_dominant']}; identifying {identifying} cycles "
        f"({identifying / 400:.2f} bit times), loading {load_cycles} cycles ({load_cycles / 400:.2f} bit times), "
        f"joining {joining} cycles ({joining / 400:.2f} bit times); edge to acknowledge {total} cycles = "
        f"{total * CLK_PERIOD_NS / 1e6:.6f} ms at 50 MHz; node clock {NODE_CLOCK_OFFSET:+.1%}; "
        f"frames the node sent unacknowledged: {missed} (attempt {missed} was the last missed, "
        f"attempt {missed + 1} was acknowledged); node phase {phase_bits:.2f} bits")


def node_start_ns(node: CanNode, board: Board) -> float:
    """When the node's first SOF was scheduled (its own log starts there)."""
    return node.log[0].t_ns


@cocotb.test()
async def test_error_active_retry_traffic_is_unknown_and_loads_nothing(dut):
    """Unknown traffic (and, recorded, a finding): a node that is still
    error-active retries with eleven recessive bits between its active error
    flag and the next SOF, and the frozen classifier names that `unknown`
    (`0xC0`) at every phase. Nothing is loaded, no bus pin is ever driven, and
    the node is never acknowledged."""
    start_clock(dut)
    board = Board(dut, build_chain_flash())
    node = CanNode(NODE_BIT_NS, tec=0)
    node.queue.append((NODE_CAN_ID, bytes([NODE_DATA])))
    board.node = node
    async with Running(board):
        node.start(board.t_edge0_ns + NODE_START_NS)
        await board.run_until(lambda: board.verdict is not None, 111_300 + 40_000)
        assert board.verdict == answers.UNKNOWN_BYTE, f"verdict {board.verdict:#04x}"
        model_ans, model_commit_ns = rules.classify(board.classifier_waveform())
        assert model_ans == "unknown", model_ans
        model_edge = board.marks["classifier_start"] + model_commit_ns // CLK_PERIOD_NS
        assert model_edge == board.marks["verdict"], (model_edge, board.marks["verdict"])

        n_attempts = node.attempts
        await board.run_until(lambda: node.attempts >= n_attempts + 6, 6 * 63 * 400 + 10_000)
        await ClockCycles(dut.clk, 100)
        assert node.acknowledged == 0 and node.unacknowledged >= node.attempts - 1 and node.attempts >= 7, (
            f"attempts={node.attempts} acked={node.acknowledged} unacked={node.unacknowledged}")
        for ev in board.events:
            assert (ev["uio_oe"] & BUS_ROW_MASK) == 0, f"bus pin driven on unknown traffic: {ev}"
            assert ev["uo_out"] == 0, ev
        chip = board.chip
        assert int(chip.eng_run_mask.value) == 0b011 and int(chip.uio_mask_2.value) == 0x00
        board.assert_zero_serial_loads()
    board.stop()
    assert board.flash_transactions() == [(0x03, 0x000000, 512), (0x03, 0x000400, 514)], board.flash_transactions()
    dut._log.info(f"E2E UNKNOWN: verdict {board.verdict:#04x} at edge {board.marks['verdict']}; "
                  f"{node.attempts} attempts, {node.unacknowledged} unacknowledged, TEC {node.tec}; "
                  f"uio_oe[7:4] == 0 on all {len(board.events)} recorded changes of uio_out/uio_oe")


@cocotb.test()
async def test_uart_traffic_loads_the_uart_program_instead(dut):
    """The same chain, UART traffic on W2 (19,200 baud 8N1): the classifier
    names UART (`0x02`), the supervisor loads slot 2 -- the bus-row UART peer,
    not the CAN peer -- into Engine 2, and the peer holds W1 at its idle
    mark. (The peer runs at 50 cycles per bit and the classifier's UART floor
    is 108.5, so no conversation at one rate is possible with these two
    images: that is recorded, not claimed.)"""
    start_clock(dut)
    board = Board(dut, build_chain_flash())
    async with Running(board):
        dut._log.info(f"E2E UART source: {UART_BAUD} baud 8N1, bytes {UART_BYTES}, first edge at {UART_START_NS} ns")

        async def source():
            t_ps = round((board.t_edge0_ns + UART_START_NS) * 1000)
            await Timer(t_ps - round(float(get_sim_time("ps"))), unit="ps")   # wait for the start time
            level = 1
            for byte in UART_BYTES:
                for bit in [0] + [(byte >> i) & 1 for i in range(8)] + [1]:
                    if bit != level:
                        level = bit
                        board.note_wire(t_ps / 1000, level)
                        board.pads.drive(RX_BIT, level)
                    now_ps = round(float(get_sim_time("ps")))
                    await Timer(t_ps - now_ps + UART_BIT_PS, unit="ps")
                    t_ps += UART_BIT_PS

        src = cocotb.start_soon(source())
        await board.run_until(lambda: board.verdict is not None, 111_300 + 400_000)
        assert board.verdict == answers.UART_BYTE, f"verdict {board.verdict:#04x}"
        model_ans, model_commit_ns = rules.classify(board.classifier_waveform())
        assert model_ans == "uart", model_ans
        model_edge = board.marks["classifier_start"] + model_commit_ns // CLK_PERIOD_NS
        assert model_edge == board.marks["verdict"], (model_edge, board.marks["verdict"])
        await board.run_until(lambda: "peer_start" in board.marks, 60_000)
        await ClockCycles(dut.clk, 2_000)
        await Timer(UART_BIT_NS * 12, unit="ns")     # let the burst finish
        src.kill()
        chip = board.chip
        load_cycles = board.marks["peer_start"] - board.marks["verdict"]
        # the supervisor's mailbox poll is 5 cycles long: where the verdict
        # lands in it adds 0..5 cycles (the CAN run measures 52,498)
        assert SUPERVISOR_LOAD_CYCLES <= load_cycles <= SUPERVISOR_LOAD_CYCLES + 8, load_cycles
        assert int(chip.uio_mask_2.value) == BUS_ROW_MASK and int(chip.uio_mask_1.value) == 0x00
        assert int(chip.eng_run_mask.value) == 0b0111
        for ev in board.events:
            if ev["edge"] < board.marks["peer_start"]:
                assert (ev["uio_oe"] & BUS_ROW_MASK) == 0, ev
            else:
                # uart_peer: drives only W1 (uio[5]), and only at the idle HIGH mark
                assert ev["uio_oe"] & ~PEER_DRIVE_MASK == 0, ev
                if ev["uio_oe"] & PEER_DRIVE_MASK:
                    assert ev["uio_out"] & PEER_DRIVE_MASK, ev
        assert int(dut.uio_oe.value) == PEER_DRIVE_MASK and (int(dut.uio_out.value) & PEER_DRIVE_MASK)
        board.assert_zero_serial_loads()
    board.stop()
    assert board.flash_transactions() == [
        (0x03, 0x000000, 512), (0x03, 0x000400, 514), (0x03, 0x000800, 514)], board.flash_transactions()
    dut._log.info(f"E2E UART: verdict {board.verdict:#04x} at edge {board.marks['verdict']}; "
                  f"slot 2 loaded in {load_cycles} cycles; uart_peer on Engine 2 holds W1 HIGH (uio_oe = 0x20)")


@cocotb.test()
async def test_negative_control_a_uart_image_in_the_can_slot_is_never_acknowledged(dut):
    """The bench can fail: with the UART peer in slot 4 instead of the CAN
    peer, the chip still names CAN and still loads slot 4, and the node must
    never see an acknowledge (its ACK check is what the main test trusts)."""
    start_clock(dut)
    board = Board(dut, build_chain_flash(can_image="uart_peer"))
    node = CanNode(NODE_BIT_NS, tec=128)
    node.queue.append((NODE_CAN_ID, bytes([NODE_DATA])))
    board.node = node
    async with Running(board):
        node.start(board.t_edge0_ns + NODE_START_NS)
        await board.run_until(lambda: board.verdict is not None, 111_300 + 40_000)
        assert board.verdict == answers.CAN_BYTE, f"verdict {board.verdict:#04x}"
        await board.run_until(lambda: "peer_start" in board.marks, 60_000)
        n_attempts = node.attempts
        await board.run_until(lambda: node.attempts >= n_attempts + 3, 3 * 71 * 400 + 10_000)
        await ClockCycles(dut.clk, 100)
    board.stop()
    assert node.acknowledged == 0, (
        f"negative control: the node was acknowledged with the UART image in the CAN slot: {node.log}")
    dut._log.info(f"E2E negative control: UART image in slot 4 -> verdict {board.verdict:#04x}, "
                  f"{node.attempts} attempts, none acknowledged; "
                  f"{[d.kind for d in node.log if 'error' in d.kind and d.kind != 'error_flag']}")
