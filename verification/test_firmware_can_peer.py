"""Classic CAN 2.0A programs that hold a conversation (issue #885, epic #862
phase 1): `firmware/asm/can_peer.asm` waits for an idle bus, receives each
valid `REQ_ID = 0x321` (`DLC = 1`) request frame, drives the dominant ACK, and
replies with `REP_ID = 0x322` (`DLC = 1`) carrying `(rx_byte + 1) & 0xFF`
forever without ever transmitting first; `firmware/asm/can_sender.asm`
transmits a fresh byte (`0xFE, 0xFF, 0x00, 0x01, ...`) after every verified
reply and retries the same byte after any lost or bad reply, on the DR 0030
bus row (`CAN_RXD = uio[6]` = W2, `CAN_TXD = uio[5]` = W1, `UIO_DIR = 0x20`,
400 core cycles per bit).

The claim, and what grades it
-----------------------------
* Every request and reply frame on the shared wired-AND CAN bus is decoded and
  timing-checked by the independent reference model
  `verification/reference_models/can_2a.py` (`CanReceiver`: 75 % sample point,
  15 % per-bit period bound, N=5 destuffing, independent CRC-15 0x4599 check,
  dominant ACK slot and recessive delimiters/EOF), never by the firmware's own
  arithmetic.
* `can_peer` never transmits first (passive silence when the bus is quiet).
  At startup and after any stuff, CRC-15, CRC-delimiter, arbitration, or
  missing-ACK fault, it requires 4,800 consecutive recessive cycles (12 bit
  times >= ISO 11898-1's 11-bit idle recovery window, sampled 20 times per bit)
  before arming SOF detection. Starting in the middle of an ongoing frame
  causes no false ACK, no bus corruption, and clean reception of the next frame.
* Bad frames (bad CRC-15, six-equal-bits stuff error, dominant CRC delimiter)
  are neither ACKed nor answered, and the peer immediately ACKs and answers the
  following valid frame with `(rx_byte + 1) & 0xFF` (including `0xFF -> 0x00`
  wraparound).
* `can_sender` bounds its reply-SOF wait to 5,000 cycles (12.5 bit times),
  drives dominant ACK on valid replies, pulses `uo_out[1]` (2 cycles) and
  advances `v <- (v + 1) & 0xFF` on a verified reply, and pulses `uo_out[0]`
  (2 cycles) and resends the same `v` after a missing reply, a bad-CRC reply,
  or a reply carrying the wrong byte.
* Stopping (DR 0027): with `can_peer` on Engine 1, Engine 0 -- running
  `cocotb/can_peer/eng0_can_peer_supervisor.asm` -- stops it ~4.5 bit times
  into a reply while `CAN_TXD` (`uio[5]`) is actively driven dominant LOW.
  From the very next cycle every `uio` pin of that chip is released
  (`uio_oe == 0`, `uio_oe[7:4] == 0`), the shared CAN bus returns to recessive
  HIGH through the W1 pull-up instead of jamming dominant, the model rejects
  the truncated reply, and the other chip recovers and keeps transmitting
  clean model-verified requests.

The board the bench assumes
---------------------------
Two copies of `tt_um_2amlogic_protocol_emulator` in
`verification/duts/can_pair_top.v` (nothing shared), each behind `UioPads` with
pull-ups on W1 (`CAN_TXD = uio[5]`) and W2 (`CAN_RXD = uio[6]`) and unused
`uio` pins tied low. The two nodes' transceivers share one wired-AND CAN bus
(`bus = a_txd & b_txd`, dominant = 0 wins, 8-cycle / 160 ns loop delay).
Unlike `can_2a.asm` on `uo_out[0]` (`test_firmware_can_pair.py`), no
bench-controlled transceiver enable is needed during reset, serial load, or
after an Engine 0 stop: W1 is a `uio` pad (`uio_oe[5] == 0` until the program
writes `0x20` to `UIO_OUT` and then `WCTL UIO_DIR, 0x20`), so the transceiver's
TXD input stays recessive HIGH across reset, load, and stop.

**This is RTL simulation** (Icarus, zero-delay RTL, `FUNCTIONAL`): it proves
the programs, the pad release, and the recovery logic; it says nothing about
analogue transceiver slew or cable reflections.

Negative controls (a suite that cannot fail cannot cite its passes)
-------------------------------------------------------------------
Three broken peers generated in memory by `firmware/tools/gen_can_peer.py`
(`crc_poly=0x4598`, `reply_delta=0`, `bit_cycles=480`) and never committed:
each must fail where the committed image passes.

Stuff bit after the CRC (issue #1074)
-------------------------------------
A CRC sequence ending in five equal bits owes one more stuff bit before the
CRC delimiter. Both programs are tested receiving and sending such frames, in
both polarities, and `can_peer` drains a 12-frame queue from the independent
`reference_models/can_node.CanNode`.

Deterministic: fixed images, fixed scripts, no randomisation.
"""

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time

try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))

try:
    from firmware_artifacts import parse_hex_image
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from firmware_artifacts import parse_hex_image
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import asm  # noqa: E402
import gen_can_peer as gen  # noqa: E402
import loadseq  # noqa: E402

from reference_models.can_2a import (  # noqa: E402
    CanReceiver,
    crc15_shift,
    encode_frame,
    frame_bits,
    stuff_bits,
)
from reference_models.can_node import CanNode as NodeModel  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402

from uio_pads import UioPads  # noqa: E402

# --- the board and the programs, stated once ------------------------------
CLK_PERIOD_NS = 20.0
BIT_CYCLES = gen.BIT        # 400 core cycles per bit
SP_CYCLES = gen.SP          # 300 core cycles (75 % sample point)
BIT_NS = BIT_CYCLES * CLK_PERIOD_NS
LOOP_CYCLES = 8             # 160 ns transceiver TXD -> bus -> RXD round-trip
RX_BIT, TX_BIT = 6, 5       # W2 (CAN_RXD) and W1 (CAN_TXD) of DR 0030 section 3
REQ_ID = gen.REQ_ID         # 0x321
REP_ID = gen.REP_ID         # 0x322
FIRST_VALUE = gen.FIRST_VALUE  # 0xFE
WORD_CAP = 256

PEER = REPO_ROOT / "firmware" / "build" / "can_peer.hex"
SENDER = REPO_ROOT / "firmware" / "build" / "can_sender.hex"
SUPERVISOR = (
    REPO_ROOT / "verification" / "cocotb" / "can_peer" / "eng0_can_peer_supervisor.hex"
)
PEER_WORDS, SENDER_WORDS, SUPERVISOR_WORDS = 220, 248, 27


def _int(handle):
    """A DUT handle as an int, or None while it is unknown (before reset)."""
    try:
        return int(handle.value)
    except (ValueError, TypeError):
        return None


def _node_txd(oe, out) -> int:
    """Level contributed to the CAN transceiver TXD input by one copy's W1:
    recessive HIGH (1) while `uio_oe[5] == 0`, else `uio_out[5]`."""
    if oe is None or not ((oe >> TX_BIT) & 1):
        return 1
    return 1 if out is None else ((out >> TX_BIT) & 1)


class CanNode:
    """One copy of the chip behind `UioPads`, recording per-cycle pin state."""

    def __init__(self, inst, name: str, pads: UioPads):
        self.inst = inst
        self.name = name
        self.pads = pads
        self.clk = inst.clk
        self.t: list[float] = []
        self.uio_out: list[int | None] = []
        self.uio_oe: list[int | None] = []
        self.uo: list[int | None] = []
        self.txd_hist: list[int] = []

    def record_edge(self, t_ns: float) -> int:
        oe = _int(self.inst.uio_oe)
        out = _int(self.inst.uio_out)
        uo = _int(self.inst.uo_out)
        lvl = _node_txd(oe, out)
        self.t.append(t_ns)
        self.uio_out.append(out)
        self.uio_oe.append(oe)
        self.uo.append(uo)
        self.txd_hist.append(lvl)
        return lvl

    def delayed_txd(self, delay_cycles: int = LOOP_CYCLES) -> int:
        idx = len(self.txd_hist) - delay_cycles
        return self.txd_hist[idx] if idx >= 0 else 1

    def signal(self, levels: list[int], i0: int = 0, i1: int | None = None) -> Signal:
        i1 = len(self.t) if i1 is None else i1
        sig = Signal(levels[i0], name=f"{self.name}-wire")
        for i in range(i0 + 1, i1):
            if levels[i] != levels[i - 1]:
                sig.add(self.t[i], levels[i])
        return sig

    def pulses(self, bit: int, i0: int = 0, i1: int | None = None) -> list[int]:
        """Rising-edge cycle indices of 2-cycle status pulses on `uo_out[bit]`."""
        i1 = len(self.uo) if i1 is None else i1
        return [
            i
            for i in range(i0, i1)
            if self.uo[i] is not None
            and ((self.uo[i] >> bit) & 1)
            and (i == i0 or self.uo[i - 1] is None or not ((self.uo[i - 1] >> bit) & 1))
        ]


def make_board_pads(inst, name: str) -> UioPads:
    board = {
        "pulls": {TX_BIT: "up", RX_BIT: "up"},
        "tie": {p: 0 for p in (0, 1, 2, 3, 4, 7)},
    }
    return UioPads(inst, name=name, **board).start()


def check_pins(node: CanNode, what: str, i0: int = 0) -> None:
    """Only `CAN_TXD` (`uio[5]` = W1) may ever be enabled on `uio_oe`, and
    before the first enable `CAN_TXD` must never glitch dominant."""
    seen_enable = False
    for i in range(i0, len(node.uio_oe)):
        oe = node.uio_oe[i]
        assert oe is not None and oe in (0x00, 1 << TX_BIT), (
            f"{node.name} drove uio_oe 0x{oe:02X} at cycle {i} ({what}): only "
            f"CAN_TXD (uio[{TX_BIT}]) may ever be enabled"
        )
        if oe == (1 << TX_BIT) and not seen_enable:
            seen_enable = True
            assert node.txd_hist[i] == 1, (
                f"{node.name} enabled CAN_TXD low at cycle {i} ({what}); "
                "UIO_OUT must be preloaded with 0x20 before WCTL UIO_DIR, 0x20"
            )


async def load(inst, steps) -> None:
    """Drive `loadseq.generate_multibank_steps` onto one copy while `UioPads`
    retains ownership of `uio_in`."""
    for ui_in, _uio_in, rst_n, ena in steps:
        inst.ui_in.value = ui_in
        inst.rst_n.value = rst_n
        inst.ena.value = ena
        await RisingEdge(inst.clk)


def decode_tx_frames(
    node: CanNode,
    i0: int = 0,
    i1: int | None = None,
    bit_cycles: int = BIT_CYCLES,
):
    """Decode every transmitted CAN frame on `node.txd_hist[i0:i1]` using
    `CanReceiver(BIT_NS)`, skipping standalone 1-bit (`BIT_CYCLES`-cycle)
    dominant ACK pulses that the node drives on incoming frames."""
    limit = len(node.txd_hist) if i1 is None else min(len(node.txd_hist), i1)
    txd = node.txd_hist
    rec = CanReceiver(BIT_NS)
    frames = []
    violations = []
    i = max(i0 + 1, 1)
    while i < limit:
        if txd[i - 1] == 1 and txd[i] == 0:
            probe_end = min(limit, i + 8 * bit_cycles)
            if probe_end >= i + 7 * bit_cycles and all(
                x == 1 for x in txd[i + bit_cycles + 4 : probe_end]
            ):
                i += 2 * bit_cycles
                continue
            w0 = max(i0, i - 2)
            w1 = min(limit, i + 58 * bit_cycles)
            if w1 - i < 42 * bit_cycles:
                break  # trailing partial frame cut by window end
            sig = node.signal(txd, w0, w1)
            res = rec.decode(sig, node.t[w0], node.t[w1 - 1] + CLK_PERIOD_NS)
            frames.extend(res.frames)
            violations.extend(res.violations)
            if res.frames:
                t_after = res.frames[-1].t_end
                nxt = i + 1
                while nxt < limit and node.t[nxt] < t_after:
                    nxt += 1
                i = max(nxt, i + 1)
            else:
                i = w1
        else:
            i += 1
    return frames, violations


def build_wire_bits(
    can_id: int,
    payload_byte: int,
    *,
    bad_crc: bool = False,
    stuff_err: bool = False,
    dom_crc_delim: bool = False,
) -> tuple[list[int], int]:
    """Construct stuffed wire bits + 10-bit tail for a DLC=1 standard data
    frame, returning `(bits, ack_slot_bit_index)`."""
    if bad_crc:
        raw = frame_bits(can_id, bytes([payload_byte]))
        crc = crc15_shift(raw) ^ 0x0001
        crc_bits = [(crc >> k) & 1 for k in range(14, -1, -1)]
        wire = stuff_bits(raw + crc_bits)
        tail = [1] * 10
    else:
        wire, tail = encode_frame(can_id, bytes([payload_byte]))
        tail = list(tail)
    if stuff_err:
        run, last, mutated = 0, None, list(wire)
        corrupted = False
        for idx, b in enumerate(mutated):
            if run == 5:
                mutated[idx] = last
                corrupted = True
                break
            run = run + 1 if b == last else 1
            last = b
        assert corrupted, "frame had no stuff bit to corrupt"
        wire = mutated
    if dom_crc_delim:
        tail[0] = 0
    return list(wire) + tail + [1, 1, 1], len(wire) + 1


async def run_single_node(
    inst,
    name: str,
    words: list[int],
    total_cycles: int,
    ext_bus_fn=None,
    until=None,
):
    """Load `words` into one copy (`u_a` or `u_b`), then step `total_cycles`
    run-phase cycles on a wired-AND CAN bus (`own_delayed_txd & ext_bus_fn`)."""
    inst.clk.value = 0
    await Timer(1, unit="ns")
    clk_task = cocotb.start_soon(Clock(inst.clk, CLK_PERIOD_NS, unit="ns").start())
    inst.rst_n.value = 0
    inst.ena.value = 1
    pads = make_board_pads(inst, f"{name}-pads")
    node = CanNode(inst, name, pads)
    bus_hist: list[int] = []
    running = True

    async def bus_loop():
        half = CLK_PERIOD_NS / 2.0
        while running:
            await FallingEdge(inst.clk)
            now = float(get_sim_time("ns"))
            node.record_edge(round(now - half, 3))
            cyc = len(node.t) - 1
            ext = 1 if ext_bus_fn is None else ext_bus_fn(cyc, node)
            bus_lvl = node.delayed_txd() & ext
            bus_hist.append(bus_lvl)
            pads.drive(RX_BIT, bus_lvl)

    bus_task = cocotb.start_soon(bus_loop())
    await Timer(CLK_PERIOD_NS, unit="ns")
    await load(inst, loadseq.generate_multibank_steps({0: words}))
    i_run = len(node.t)
    if until is None:
        await ClockCycles(inst.clk, total_cycles)
    else:
        for _ in range(total_cycles // BIT_CYCLES):
            await ClockCycles(inst.clk, BIT_CYCLES)
            if until():
                break
    running = False
    await Timer(2, unit="ns")
    bus_task.kill()
    clk_task.kill()
    pads.stop()
    await Timer(2, unit="ns")
    pads.assert_no_contention()
    return node, i_run, bus_hist


# ---------------------------------------------------------------- the tests
@cocotb.test()
async def test_images(dut):
    """The committed images match `gen_can_peer.py` and `asm.py`, and every
    image fits inside the 256-word single-engine program memory."""
    peer = parse_hex_image(PEER)
    sender = parse_hex_image(SENDER)
    sup = parse_hex_image(SUPERVISOR)
    assert len(peer) == PEER_WORDS, len(peer)
    assert len(sender) == SENDER_WORDS, len(sender)
    assert len(sup) == SUPERVISOR_WORDS, len(sup)
    assert max(len(peer), len(sender), len(sup)) <= WORD_CAP

    peer_src = (REPO_ROOT / "firmware" / "asm" / "can_peer.asm").read_text(encoding="utf-8")
    sender_src = (REPO_ROOT / "firmware" / "asm" / "can_sender.asm").read_text(encoding="utf-8")
    assert peer_src == gen.generate_peer(), "can_peer.asm drifted from gen_can_peer.py"
    assert sender_src == gen.generate_sender(), "can_sender.asm drifted from gen_can_peer.py"
    assert asm.assemble_text(peer_src, "can_peer").words == peer, "can_peer.hex is stale"
    assert asm.assemble_text(sender_src, "can_sender").words == sender, "can_sender.hex is stale"
    dut._log.info(
        f"can_peer {len(peer)} words, can_sender {len(sender)} words, "
        f"supervisor {len(sup)} words"
    )


@cocotb.test()
async def test_peer_passive_silence_and_scripted_recovery(dut):
    """One copy (`u_b`) running `can_peer`:
    1. Mid-traffic startup: a valid request already on the bus during the
       initial 4,800-cycle idle window is neither ACKed nor answered, and
       `can_peer` remains passively silent across a subsequent quiet gap.
    2. Bad-frame recovery: a bad-CRC request, a stuff-error request, and a
       dominant-CRC-delimiter form-error request each get NO ACK and NO reply.
    3. Valid requests (`0x5A -> 0x5B`, `0xFF -> 0x00` wraparound, `0x00 -> 0x01`)
       are each ACKed in their ACK slot and answered with a model-clean
       `REP_ID = 0x322`, `DLC = 1`, `[(v + 1) & 0xFF]` frame."""
    dut.clk_a.value = 0
    dut.u_a.rst_n.value = 0
    dut.u_a.ena.value = 0

    # Schedule of scripted bus requests relative to `i_run` (run-phase cycle 0).
    schedule_spec = [
        ("mid_start", 200, 0x10, {}),
        ("bad_crc", 30_000, 0x22, {"bad_crc": True}),
        ("bad_stuff", 58_000, 0xFE, {"stuff_err": True}),
        ("bad_delim", 86_000, 0x33, {"dom_crc_delim": True}),
        ("ok_5a", 114_000, 0x5A, {}),
        ("ok_ff", 162_000, 0xFF, {}),
        ("ok_00", 210_000, 0x00, {}),
    ]
    built = []
    for tag, rel_start, val, kw in schedule_spec:
        bits, ack_idx = build_wire_bits(REQ_ID, val, **kw)
        built.append((tag, rel_start, val, bits, ack_idx))

    run_start_holder = [None]
    # Auto-ACK any reply frame `can_peer` transmits so its TX ACK check passes.
    rep_sof = [None]
    rep_ack_idx = [None]
    expected_replies = iter([0x5B, 0x00, 0x01])

    def ext_bus(cyc: int, node: CanNode) -> int:
        # `i_run` is fixed once `load()` finishes; before then `run_start_holder[0]`
        # is None and the bus stays idle recessive (1).
        i_run = run_start_holder[0]
        if i_run is None:
            return 1
        rc = cyc - i_run
        for _tag, s0, _val, bits, _ack_idx in built:
            s1 = s0 + len(bits) * BIT_CYCLES
            if s0 <= rc < s1:
                return bits[(rc - s0) // BIT_CYCLES]

        # Watch for a reply SOF from `can_peer` outside scripted request windows
        # (and ignore its 1-bit ACK pulse on incoming requests, which falls inside
        # `[s0, s1)` above).
        if (
            rep_sof[0] is None
            and len(node.txd_hist) >= 2
            and node.txd_hist[-2] == 1
            and node.txd_hist[-1] == 0
        ):
            nxt_val = next(expected_replies, 0x00)
            rep_wire, _ = encode_frame(REP_ID, bytes([nxt_val]))
            rep_sof[0] = rc
            rep_ack_idx[0] = len(rep_wire) + 1
        if rep_sof[0] is not None:
            ack_c0 = rep_sof[0] + rep_ack_idx[0] * BIT_CYCLES
            ack_c1 = ack_c0 + BIT_CYCLES
            if ack_c0 <= rc < ack_c1:
                return 0
            if rc >= ack_c1 + 8 * BIT_CYCLES:
                rep_sof[0] = None
                rep_ack_idx[0] = None
        return 1

    # Wrap `run_single_node` so `run_start_holder[0]` latches at `i_run`.
    dut.clk_b.value = 0
    await Timer(1, unit="ns")
    clk_task = cocotb.start_soon(Clock(dut.clk_b, CLK_PERIOD_NS, unit="ns").start())
    dut.u_b.rst_n.value = 0
    dut.u_b.ena.value = 1
    pads = make_board_pads(dut.u_b, "B-pads")
    b = CanNode(dut.u_b, "B", pads)
    bus_hist: list[int] = []
    running = True

    async def bus_loop():
        half = CLK_PERIOD_NS / 2.0
        while running:
            await FallingEdge(dut.clk_b)
            now = float(get_sim_time("ns"))
            b.record_edge(round(now - half, 3))
            cyc = len(b.t) - 1
            bus_lvl = b.delayed_txd() & ext_bus(cyc, b)
            bus_hist.append(bus_lvl)
            pads.drive(RX_BIT, bus_lvl)

    bus_task = cocotb.start_soon(bus_loop())
    await Timer(CLK_PERIOD_NS, unit="ns")
    await load(dut.u_b, loadseq.generate_multibank_steps({0: parse_hex_image(PEER)}))
    i_run = len(b.t)
    run_start_holder[0] = i_run
    await ClockCycles(dut.clk_b, 260_000)
    running = False
    await Timer(2, unit="ns")
    bus_task.kill()
    clk_task.kill()
    pads.stop()
    await Timer(2, unit="ns")
    pads.assert_no_contention()

    check_pins(b, "scripted can_peer")

    # 1. Passive silence across reset, load, mid-start frame, quiet idle, and all
    #    three malformed frames (every cycle before `ok_5a`'s ACK slot!).
    ok_5a_start = built[4][1]
    ok_5a_ack_c0 = i_run + ok_5a_start + built[4][4] * BIT_CYCLES
    first_dom = next((i for i, lv in enumerate(b.txd_hist) if lv == 0), None)
    assert first_dom is not None, "can_peer never drove dominant ACK or reply"
    assert first_dom >= ok_5a_ack_c0 - 20, (
        f"can_peer drove dominant at cycle {first_dom - i_run} (before ok_5a ACK "
        f"slot at {ok_5a_ack_c0 - i_run}): passive-silence / bad-frame gate failed"
    )

    # 2. Verify ACK-slot behavior on every scripted request.
    for tag, s0, _val, _bits, ack_idx in built:
        ack_sample = i_run + s0 + ack_idx * BIT_CYCLES + SP_CYCLES
        peer_ack = b.txd_hist[ack_sample]
        if tag.startswith("ok_"):
            assert peer_ack == 0, f"{tag}: expected dominant ACK (0), got {peer_ack}"
        else:
            assert peer_ack == 1, f"{tag}: unexpected ACK on rejected frame"

    # 3. Grade all transmitted reply frames with the independent `CanReceiver`.
    replies, violations = decode_tx_frames(b, i_run)
    assert violations == [], f"CanReceiver violations on peer replies: {violations}"
    assert len(replies) == 3, f"expected 3 replies, got {len(replies)}: {replies}"
    got = [(f.can_id, f.rtr, f.dlc, f.data, f.crc_ok) for f in replies]
    want = [
        (REP_ID, 0, 1, [0x5B], True),
        (REP_ID, 0, 1, [0x00], True),
        (REP_ID, 0, 1, [0x01], True),
    ]
    assert got == want, f"got {got}, want {want}"

    # Verify each reply frame on the shared bus also carries dominant ACK.
    bus_res = CanReceiver(BIT_NS).decode(
        b.signal(bus_hist, i_run + ok_5a_start - 10),
        b.t[i_run + ok_5a_start - 10],
        b.t[-1],
    )
    assert bus_res.violations == [], bus_res.violations
    bus_pairs = [(f.can_id, f.data, f.ack_slot_level) for f in bus_res.frames]
    assert bus_pairs == [
        (REQ_ID, [0x5A], 0),
        (REP_ID, [0x5B], 0),
        (REQ_ID, [0xFF], 0),
        (REP_ID, [0x00], 0),
        (REQ_ID, [0x00], 0),
        (REP_ID, [0x01], 0),
    ], bus_pairs
    dut._log.info(
        "CAN_PEER_SCRIPTED mid_start=ignored bad_crc=noack bad_stuff=noack "
        "bad_delim=noack replies=0x5b,0x00,0x01 violations=0"
    )


@cocotb.test()
async def test_sender_and_peer_hold_a_conversation(dut):
    """Two chips on one wired-AND CAN bus with no transceiver gating at any
    point: copy A runs `can_sender`, copy B runs `can_peer` started while A's
    first request (`0xFE`) is already mid-frame on the bus. B ignores that
    in-progress frame, A records one `uo_out[0]` failure pulse and retries
    `0xFE` after the idle window, and the two chips then complete >= 4
    back-to-back verified exchanges (`0xFE -> 0xFF`, `0xFF -> 0x00`,
    `0x00 -> 0x01`, `0x01 -> 0x02`)."""
    dut.clk_a.value = 0
    dut.clk_b.value = 0
    await Timer(1, unit="ns")
    clk_a_task = cocotb.start_soon(Clock(dut.clk_a, CLK_PERIOD_NS, unit="ns").start())
    clk_b_task = cocotb.start_soon(Clock(dut.clk_b, CLK_PERIOD_NS, unit="ns").start())
    for inst in (dut.u_a, dut.u_b):
        inst.rst_n.value = 0
        inst.ena.value = 1
    a = CanNode(dut.u_a, "A", make_board_pads(dut.u_a, "A-pads"))
    b = CanNode(dut.u_b, "B", make_board_pads(dut.u_b, "B-pads"))
    bus_hist: list[int] = []
    running = True

    async def shared_bus():
        half = CLK_PERIOD_NS / 2.0
        while running:
            await FallingEdge(dut.clk_a)
            now = float(get_sim_time("ns"))
            t_edge = round(now - half, 3)
            a.record_edge(t_edge)
            b.record_edge(t_edge)
            bus_lvl = a.delayed_txd() & b.delayed_txd()
            bus_hist.append(bus_lvl)
            a.pads.drive(RX_BIT, bus_lvl)
            b.pads.drive(RX_BIT, bus_lvl)

    bus_task = cocotb.start_soon(shared_bus())
    await Timer(CLK_PERIOD_NS, unit="ns")
    sender_words = parse_hex_image(SENDER)
    peer_words = parse_hex_image(PEER)

    await load(dut.u_a, loadseq.generate_multibank_steps({0: sender_words}))
    a_i_run = len(a.t)
    # Wait 8,000 cycles (4,800 idle + ~3,200 cycles into A's first ~22,000-cycle
    # request frame), then load B (~4,000 cycles) so B enters run mode right in
    # the middle of A's first transmitted CAN frame.
    await ClockCycles(dut.clk_a, 8_000)
    await load(dut.u_b, loadseq.generate_multibank_steps({0: peer_words}))
    b_i_run = len(b.t)
    await ClockCycles(dut.clk_a, 230_000)
    t_b_run = b.t[b_i_run]

    running = False
    await Timer(2, unit="ns")
    bus_task.kill()
    clk_a_task.kill()
    clk_b_task.kill()
    for n in (a, b):
        n.pads.stop()
    await Timer(2, unit="ns")
    for n in (a, b):
        n.pads.assert_no_contention()

    check_pins(a, "can_sender")
    check_pins(b, "can_peer")
    # Neither chip ever drove CAN_TXD dominant during reset or serial load.
    assert all(lv == 1 for lv in a.txd_hist[:a_i_run]), "sender glitched TXD during load"
    assert all(lv == 1 for lv in b.txd_hist[:b_i_run]), "peer glitched TXD during load"

    fa, viol_a = decode_tx_frames(a, a_i_run)
    fb, viol_b = decode_tx_frames(b, b_i_run)
    assert viol_a == [] and viol_b == [], (viol_a, viol_b)

    n_rep = len(fb)
    assert n_rep >= 4, f"expected >= 4 completed CAN exchanges, got {n_rep}"
    # Trim any trailing request sent right before the window closed that did not
    # yet have time for its reply to finish.
    if len(fa) > 1 + n_rep and fa[-1].t_start > fb[-1].t_end:
        fa_judged = fa[:-1]
    else:
        fa_judged = fa

    unanswered = len(fa_judged) - n_rep
    assert unanswered == 1, f"expected 1 mid-start unanswered request, got {unanswered}"
    assert fa_judged[0].can_id == REQ_ID and fa_judged[0].data == [FIRST_VALUE]
    # B's run phase started strictly inside A's first request frame, and B did
    # not answer that frame.
    assert fa_judged[0].t_start < t_b_run < fa_judged[0].t_end, (
        fa_judged[0].t_start,
        t_b_run,
        fa_judged[0].t_end,
    )
    assert fb[0].t_start > fa_judged[1].t_end - BIT_NS

    want_sent = [(FIRST_VALUE + k) & 0xFF for k in range(n_rep)]
    want_rep = [(FIRST_VALUE + k + 1) & 0xFF for k in range(n_rep)]
    assert [f.data[0] for f in fa_judged[unanswered:]] == want_sent, fa_judged
    assert all(f.can_id == REQ_ID and f.dlc == 1 and f.crc_ok for f in fa_judged)
    assert [f.data[0] for f in fb] == want_rep, fb
    assert all(f.can_id == REP_ID and f.dlc == 1 and f.crc_ok for f in fb)

    # Strict turn-taking and shared-bus ACKs on every completed exchange.
    for k in range(n_rep):
        req_f = fa_judged[unanswered + k]
        rep_f = fb[k]
        assert req_f.t_end <= rep_f.t_start, (k, req_f, rep_f)
        if k + 1 < n_rep:
            assert rep_f.t_end <= fa_judged[unanswered + k + 1].t_start

    # Decode the shared wired-AND bus across the completed exchanges: the first
    # mid-start request has `ack_slot_level == 1`, and every subsequent request
    # AND reply has `ack_slot_level == 0` (both nodes drive dominant ACK!).
    cutoff_idx = next(
        i for i, t in enumerate(a.t) if t >= fb[-1].t_end + 4 * BIT_NS
    )
    bus_res = CanReceiver(BIT_NS).decode(
        a.signal(bus_hist, a_i_run, cutoff_idx),
        a.t[a_i_run],
        a.t[cutoff_idx - 1],
    )
    assert bus_res.violations == [], bus_res.violations
    assert len(bus_res.frames) == 1 + 2 * n_rep, len(bus_res.frames)
    assert bus_res.frames[0].ack_slot_level == 1
    assert all(f.ack_slot_level == 0 for f in bus_res.frames[1:]), [
        (f.can_id, f.data, f.ack_slot_level) for f in bus_res.frames
    ]

    # Sender status pulses up to `cutoff_idx`: 1 fail pulse (the mid-start
    # request) and `n_rep` good pulses, each 2 cycles wide, 0 elsewhere.
    good = a.pulses(1, a_i_run, cutoff_idx)
    fail = a.pulses(0, a_i_run, cutoff_idx)
    assert (len(good), len(fail)) == (n_rep, 1), (len(good), len(fail), n_rep)
    busy = {p + d for p in good + fail for d in (0, 1)}
    assert all(
        v == 0 for i, v in enumerate(a.uo[a_i_run:cutoff_idx], a_i_run) if i not in busy
    ), "can_sender uo_out was non-zero outside its 2-cycle status pulses"
    dut._log.info(
        f"CAN_TALK exchanges={n_rep} unanswered={unanswered} "
        f"sent={[hex(v) for v in want_sent]} replies={[hex(v) for v in want_rep]}"
    )


@cocotb.test()
async def test_sender_recovers_after_suppressed_and_bad_replies(dut):
    """One copy (`u_a`) running `can_sender` against a scripted bus:
    1. Attempt 1 (`0xFE`): request ACKed, reply suppressed (timeout > 5,000 cyc)
       -> `uo_out[0]` fail pulse, retries `0xFE`.
    2. Attempt 2 (`0xFE`): request ACKed, reply has bad CRC-15 -> sender does
       not ACK the bad reply, pulses `uo_out[0]`, retries `0xFE`.
    3. Attempt 3 (`0xFE`): request ACKed, reply has valid CRC-15 but wrong byte
       (`0xFE` instead of `0xFF`) -> pulses `uo_out[0]`, retries `0xFE`.
    4. Attempt 4 (`0xFE`): request ACKed, valid reply `[0xFF]` -> sender drives
       dominant ACK, pulses `uo_out[1]` good, and sends `0xFF` on Attempt 5."""
    dut.clk_b.value = 0
    dut.u_b.rst_n.value = 0
    dut.u_b.ena.value = 0

    req_w0, _ = encode_frame(REQ_ID, bytes([FIRST_VALUE]))
    req_w1, _ = encode_frame(REQ_ID, bytes([(FIRST_VALUE + 1) & 0xFF]))
    scenarios = ["timeout", "bad_crc", "wrong_val", "good", "good"]
    tx_idx = [0]
    bus_idle_cycs = [20 * BIT_CYCLES]
    scheduled_bits: dict[int, int] = {}

    def ext_bus(cyc: int, node: CanNode) -> int:
        ext_now = scheduled_bits.get(cyc, 1)
        if (
            tx_idx[0] < len(scenarios)
            and bus_idle_cycs[0] >= 10 * BIT_CYCLES
            and len(node.txd_hist) >= 2
            and node.txd_hist[-2] == 1
            and node.txd_hist[-1] == 0
        ):
            kind = scenarios[tx_idx[0]]
            cur_val = (FIRST_VALUE + 1) & 0xFF if tx_idx[0] >= 4 else FIRST_VALUE
            rw = req_w1 if tx_idx[0] >= 4 else req_w0
            ack0 = cyc + (len(rw) + 1) * BIT_CYCLES
            for c in range(ack0 + 4, ack0 + BIT_CYCLES - 4):
                scheduled_bits[c] = 0
            rep_start = ack0 + 12 * BIT_CYCLES
            if kind in ("bad_crc", "wrong_val", "good"):
                rbyte = cur_val if kind == "wrong_val" else ((cur_val + 1) & 0xFF)
                rbits, _ = build_wire_bits(
                    REP_ID, rbyte, bad_crc=(kind == "bad_crc")
                )
                for k, bit_v in enumerate(rbits):
                    if bit_v == 0:
                        for c in range(
                            rep_start + k * BIT_CYCLES,
                            rep_start + (k + 1) * BIT_CYCLES,
                        ):
                            scheduled_bits[c] = 0
            tx_idx[0] += 1
            ext_now = scheduled_bits.get(cyc, 1)
        cur_bus = node.txd_hist[-1] & ext_now
        bus_idle_cycs[0] = bus_idle_cycs[0] + 1 if cur_bus == 1 else 0
        return ext_now

    a, i_run, _ = await run_single_node(
        dut.u_a, "A", parse_hex_image(SENDER), 215_000, ext_bus
    )
    check_pins(a, "can_sender recovery")

    tx_frames, violations = decode_tx_frames(a, i_run)
    assert violations == [], violations
    sent_vals = [f.data[0] for f in tx_frames]
    assert len(sent_vals) >= 5, sent_vals
    assert sent_vals[:5] == [0xFE, 0xFE, 0xFE, 0xFE, 0xFF], sent_vals

    # Cut pulse counting right after Attempt 5's request starts so Attempt 5's
    # unanswered end-of-window tail is excluded.
    cut = next(i for i, t in enumerate(a.t) if t >= tx_frames[4].t_start + 2 * BIT_NS)
    good = a.pulses(1, i_run, cut)
    fail = a.pulses(0, i_run, cut)
    assert len(fail) == 3 and len(good) == 1, (len(fail), len(good))
    assert fail[0] < fail[1] < fail[2] < good[0]
    dut._log.info(
        "CAN_SENDER_RECOVERY attempts=[0xfe,0xfe,0xfe,0xfe,0xff] "
        "fail_pulses=3 good_pulses=1"
    )


@cocotb.test()
async def test_engine0_stops_the_peer_mid_frame(dut):
    """`can_peer` on Engine 1 of copy B, started and then stopped ~4.5 bit times
    into its first reply by Engine 0's `eng0_can_peer_supervisor.asm` while
    `CAN_TXD` (`uio[5]`) is actively driven dominant LOW. From the very next
    cycle `u_b.uio_oe == 0x00` (`uio_oe[7:4] == 0`), the shared CAN bus returns
    to recessive HIGH, `CanReceiver` rejects the cut-off reply, and copy A
    (`can_sender`) pulses `uo_out[0]` and keeps transmitting clean requests."""
    dut.clk_a.value = 0
    dut.clk_b.value = 0
    await Timer(1, unit="ns")
    clk_a_task = cocotb.start_soon(Clock(dut.clk_a, CLK_PERIOD_NS, unit="ns").start())
    clk_b_task = cocotb.start_soon(Clock(dut.clk_b, CLK_PERIOD_NS, unit="ns").start())
    for inst in (dut.u_a, dut.u_b):
        inst.rst_n.value = 0
        inst.ena.value = 1
    a = CanNode(dut.u_a, "A", make_board_pads(dut.u_a, "A-pads"))
    b = CanNode(dut.u_b, "B", make_board_pads(dut.u_b, "B-pads"))
    bus_hist: list[int] = []
    running = True

    async def shared_bus():
        half = CLK_PERIOD_NS / 2.0
        while running:
            await FallingEdge(dut.clk_a)
            now = float(get_sim_time("ns"))
            t_edge = round(now - half, 3)
            a.record_edge(t_edge)
            b.record_edge(t_edge)
            bus_lvl = a.delayed_txd() & b.delayed_txd()
            bus_hist.append(bus_lvl)
            a.pads.drive(RX_BIT, bus_lvl)
            b.pads.drive(RX_BIT, bus_lvl)

    bus_task = cocotb.start_soon(shared_bus())
    await Timer(CLK_PERIOD_NS, unit="ns")
    sender = parse_hex_image(SENDER)
    banks = {0: parse_hex_image(SUPERVISOR), 1: parse_hex_image(PEER)}
    await load(dut.u_a, loadseq.generate_multibank_steps({0: sender}))
    a_i_run = len(a.t)
    await load(dut.u_b, loadseq.generate_multibank_steps(banks))
    b_i_run = len(b.t)
    await ClockCycles(dut.clk_a, 105_000)

    running = False
    await Timer(2, unit="ns")
    bus_task.kill()
    clk_a_task.kill()
    clk_b_task.kill()
    for n in (a, b):
        n.pads.stop()
    await Timer(2, unit="ns")
    for n in (a, b):
        n.pads.assert_no_contention()

    check_pins(a, "can_sender")
    check_pins(b, "supervised can_peer")

    oe = [0 if x is None else x for x in b.uio_oe]
    driven = [i for i in range(b_i_run, len(oe)) if oe[i] != 0]
    assert driven, "Engine 1 never enabled CAN_TXD: supervisor did not start it"
    i_stop = driven[-1] + 1
    assert all(oe[i] == (1 << TX_BIT) for i in driven)
    assert all(oe[i] == 0 for i in range(b_i_run, driven[0]))

    # Stop landed while Engine 1 was actively driving CAN_TXD dominant LOW
    # inside its reply frame (~1,800 cycles = ~4.5 bits after reply SOF).
    assert b.txd_hist[i_stop - 1] == 0, "peer was not driving CAN_TXD dominant at stop"
    # Locate reply SOF: the falling edge before `i_stop` preceded by >= 3 bits of HIGH
    # (separating the reply SOF from the earlier 1-bit ACK pulse and ID[9:8]=11).
    i_sof = next(
        i
        for i in range(i_stop - 1, b_i_run + 3 * BIT_CYCLES, -1)
        if b.txd_hist[i] == 0
        and all(x == 1 for x in b.txd_hist[i - 3 * BIT_CYCLES : i])
    )
    stop_offset = i_stop - i_sof
    assert 4 * BIT_CYCLES <= stop_offset <= 6 * BIT_CYCLES, (
        f"expected stop ~4.5 bits into reply, got {stop_offset} cycles"
    )

    # Immediately after stop: uio_oe == 0x00 (including uio_oe[7:4] == 0) and
    # copy B's TXD wire stays recessive HIGH forever.
    assert all((oe[i] & 0xF0) == 0 and oe[i] == 0 for i in range(i_stop, len(oe))), (
        "a uio pin remained enabled after Engine 0 stopped Engine 1"
    )
    assert all(lv == 1 for lv in b.txd_hist[i_stop:]), (
        "copy B's CAN_TXD did not release to recessive HIGH after stop"
    )

    # `CanReceiver` rejects the truncated reply frame on copy B's TXD wire.
    cut_res = CanReceiver(BIT_NS).decode(
        b.signal(b.txd_hist, i_sof - 2, min(len(b.t), i_sof + 20 * BIT_CYCLES)),
        b.t[i_sof - 2],
        b.t[min(len(b.t), i_sof + 20 * BIT_CYCLES) - 1],
    )
    assert cut_res.violations and cut_res.frames[0].stuff_error_at is not None, cut_res

    # Copy A (`can_sender`) transmitted >= 3 clean `0xFE` requests on the
    # unjammed bus and pulsed `uo_out[0]` (`fail`) after the aborted reply.
    fa, viol_a = decode_tx_frames(a, a_i_run)
    assert viol_a == [], viol_a
    assert len(fa) >= 3 and all(
        f.can_id == REQ_ID and f.data == [FIRST_VALUE] and f.crc_ok for f in fa
    ), fa
    n_before_last = next(i for i, t in enumerate(a.t) if t >= fa[-1].t_start)
    good = a.pulses(1, a_i_run, n_before_last)
    fail = a.pulses(0, a_i_run, n_before_last)
    assert good == [] and len(fail) == len(fa) - 1, (good, fail, len(fa))
    dut._log.info(
        f"CAN_STOP stop_at_cycle={stop_offset} into reply; uio_oe_after=0x00; "
        f"cut_reply_violation={cut_res.violations[0].kind}; sender_requests={len(fa)}"
    )


@cocotb.test()
async def test_model_rejects_broken_peers(dut):
    """Three in-memory negative controls from `gen_can_peer.generate_peer`:
    1. `crc_poly=0x4598` (wrong CRC-15 polynomial) -> refuses valid frame (no ACK,
       no reply).
    2. `reply_delta=0` (echoes `v` instead of `(v + 1) & 0xFF`) -> rejected on
       reply payload value.
    3. `bit_cycles=480` (+20 % stretched bit period, outside `CanReceiver`'s
       15 % per-bit bound) -> `CanReceiver(BIT_NS)` flags `bit-timing` violations."""
    dut.clk_a.value = 0
    dut.u_a.rst_n.value = 0
    dut.u_a.ena.value = 0

    async def probe_peer(words: list[int], req_bit_cycles: int = BIT_CYCLES):
        req_bits, req_ack_idx = build_wire_bits(REQ_ID, 0x5A)
        rep_wire, _ = encode_frame(REP_ID, bytes([0x5B]))
        rep_ack_idx = len(rep_wire) + 1
        s0 = 16 * req_bit_cycles  # > 12-bit idle window at `req_bit_cycles`
        i_run_box = [None]
        rep_sof = [None]

        def ext_bus(cyc: int, node: CanNode) -> int:
            ir = i_run_box[0]
            if ir is None:
                return 1
            rc = cyc - ir
            s1 = s0 + len(req_bits) * req_bit_cycles
            if s0 <= rc < s1:
                return req_bits[(rc - s0) // req_bit_cycles]
            if (
                rc >= s1
                and rep_sof[0] is None
                and len(node.txd_hist) >= 2
                and node.txd_hist[-2] == 1
                and node.txd_hist[-1] == 0
            ):
                rep_sof[0] = rc
            if rep_sof[0] is not None:
                ac0 = rep_sof[0] + rep_ack_idx * req_bit_cycles
                if ac0 <= rc < ac0 + req_bit_cycles:
                    return 0
            return 1

        dut.clk_b.value = 0
        await Timer(1, unit="ns")
        clk_task = cocotb.start_soon(Clock(dut.clk_b, CLK_PERIOD_NS, unit="ns").start())
        dut.u_b.rst_n.value = 0
        dut.u_b.ena.value = 1
        pads = make_board_pads(dut.u_b, "B-neg-pads")
        node = CanNode(dut.u_b, "B-neg", pads)
        running = True

        async def bus_loop():
            half = CLK_PERIOD_NS / 2.0
            while running:
                await FallingEdge(dut.clk_b)
                now = float(get_sim_time("ns"))
                node.record_edge(round(now - half, 3))
                cyc = len(node.t) - 1
                pads.drive(RX_BIT, node.delayed_txd() & ext_bus(cyc, node))

        bus_task = cocotb.start_soon(bus_loop())
        await Timer(CLK_PERIOD_NS, unit="ns")
        await load(dut.u_b, loadseq.generate_multibank_steps({0: words}))
        i_run = len(node.t)
        i_run_box[0] = i_run
        await ClockCycles(dut.clk_b, 140 * req_bit_cycles)
        running = False
        await Timer(2, unit="ns")
        bus_task.kill()
        clk_task.kill()
        pads.stop()
        await Timer(2, unit="ns")
        pads.assert_no_contention()
        ack_sample = i_run + s0 + req_ack_idx * req_bit_cycles + (req_bit_cycles * 3) // 4
        acked = node.txd_hist[ack_sample] == 0
        frames, violations = decode_tx_frames(node, i_run, bit_cycles=req_bit_cycles)
        return acked, frames, violations

    # Committed baseline passes cleanly.
    ok_ack, ok_frames, ok_viol = await probe_peer(parse_hex_image(PEER))
    assert ok_ack and ok_viol == [] and len(ok_frames) == 1
    assert ok_frames[0].can_id == REP_ID and ok_frames[0].data == [0x5B]

    # 1. Bad CRC-15 polynomial (`0x4598`).
    bad_crc_words = asm.assemble_text(gen.generate_peer(crc_poly=0x4598), "bad_crc").words
    ack1, frames1, _ = await probe_peer(bad_crc_words)
    assert not ack1 and frames1 == [], (ack1, frames1)

    # 2. Wrong reply transform (`reply_delta=0`: echo `0x5A` instead of `0x5B`).
    echo_words = asm.assemble_text(gen.generate_peer(reply_delta=0), "echo").words
    ack2, frames2, viol2 = await probe_peer(echo_words)
    assert ack2 and viol2 == [] and len(frames2) == 1
    assert frames2[0].data == [0x5A] and frames2[0].data != [0x5B]

    # 3. Stretched 480-cycle bit period (+20 %): rejected by `CanReceiver(BIT_NS)`.
    slow_words = asm.assemble_text(gen.generate_peer(bit_cycles=480), "slow").words
    ack3, frames3, viol3 = await probe_peer(slow_words, req_bit_cycles=480)
    assert ack3 and len(frames3) >= 1
    assert any(v.kind == "bit-timing" for v in viol3), viol3
    dut._log.info(
        "CAN_NEGATIVES bad_crc_poly=no_ack_no_reply; echo_delta0=wrong_payload; "
        "bit_480=CanReceiver_bit_timing_violation"
    )


# ------------------------------------- the stuff bit after the CRC (#1074)
# A CRC sequence that ends in five equal bits is followed by one more stuff
# bit, before the CRC delimiter. Request payloads for ID 0x321 and reply
# payloads for ID 0x322 that have one, recessive or dominant:
TRAIL_REQ = {"recessive": 0x02, "dominant": 0x2F}   # replies 0x03 / 0x30
TRAIL_REP = {"recessive": 0x0B, "dominant": 0x26}   # replies to 0x0A / 0x25


def has_trailing_stuff(can_id: int, byte: int) -> bool:
    full, _ = encode_frame(can_id, bytes([byte]))
    short, _ = encode_frame(can_id, bytes([byte]), terminal_stuff=False)
    return len(full) == len(short) + 1


def wire_at_sample_points(node: CanNode, sof: int, n: int) -> list[int]:
    return [node.txd_hist[sof + k * BIT_CYCLES + SP_CYCLES] for k in range(n)]


def check_single_ack(node: CanNode, start: int, end: int, ack0: int, what: str):
    """`node` drives dominant in `[start, end)` for one bit time, in the ACK
    slot that begins at cycle `ack0`, and nowhere else."""
    dom = [i for i in range(start, end) if node.txd_hist[i] == 0]
    assert dom, f"{what}: no ACK"
    assert dom == list(range(dom[0], dom[0] + BIT_CYCLES)), (
        f"{what}: dominant cycles are not one bit time: {dom[0]}..{dom[-1]} ({len(dom)})"
    )
    assert abs(dom[0] - ack0) <= 20, f"{what}: ACK starts {dom[0] - ack0} cycles off the slot"


@cocotb.test()
async def test_peer_trailing_stuff_bit(dut):
    """`can_peer` against a scripted transmitter. A request whose CRC ends in
    a stuff bit (either polarity) is acknowledged in the ACK slot only and
    answered with `byte + 1`; the reply carries its own trailing stuff bit
    where its CRC calls for one. A request whose trailing stuff bit is
    inverted (either polarity) or omitted sees recessive in the transmitter's
    ACK slot. With a missing recessive bit the receiver takes the delimiter
    for that bit and drives dominant one bit late, in the ACK delimiter."""
    for pol in ("recessive", "dominant"):
        assert has_trailing_stuff(REQ_ID, TRAIL_REQ[pol])
        assert has_trailing_stuff(REP_ID, TRAIL_REP[pol])
    dut.clk_b.value = 0
    dut.u_b.rst_n.value = 0
    dut.u_b.ena.value = 0

    # Bus samples at the transmitter's CRC delimiter, ACK slot and ACK delimiter.
    ack, silent, late = (1, 0, 1), (1, 1, 1), (1, 1, 0)
    script: list[tuple[str, int, list[int], tuple[int, int, int]]] = []
    for pol, byte in TRAIL_REQ.items():
        wire = list(encode_frame(REQ_ID, bytes([byte]))[0])
        assert wire[-1] == (1 if pol == "recessive" else 0)
        script.append((f"inverted {pol} stuff bit", byte, wire[:-1] + [1 - wire[-1]], silent))
        if pol == "dominant":
            script.append(("omitted dominant stuff bit", byte, wire[:-1], silent))
        script.append((f"{pol} trailing stuff", byte, wire, ack))
    for pol, byte in TRAIL_REP.items():
        wire = list(encode_frame(REQ_ID, bytes([byte - 1]))[0])
        script.append((f"{pol} trailing stuff in the reply", byte - 1, wire, ack))

    # End with the misaligned receiver. It can start a reply after its late
    # dominant pulse while the malformed transmitter already considers the frame lost.
    byte = TRAIL_REQ["recessive"]
    wire, _ = encode_frame(REQ_ID, bytes([byte]), terminal_stuff=False)
    script.append(("omitted recessive stuff bit", byte, list(wire), late))

    scheduled: dict[int, int] = {}
    starts: list[int] = []
    replies: list[int] = []
    quiet = [0]
    awaiting_reply = [False]

    def ext_bus(cyc: int, node: CanNode) -> int:
        if node.uio_oe[-1] != (1 << TX_BIT):
            return 1
        ext = scheduled.get(cyc, 1)
        if awaiting_reply[0] and node.txd_hist[-2:] == [1, 0]:
            # the reply's SOF (the request's ACK is over): acknowledge it
            if cyc > starts[-1] + (len(script[len(starts) - 1][2]) + 4) * BIT_CYCLES:
                awaiting_reply[0] = False
                replies.append(cyc)
                rep = (script[len(starts) - 1][1] + 1) & 0xFF
                ack0 = cyc + (len(encode_frame(REP_ID, bytes([rep]))[0]) + 1) * BIT_CYCLES
                for c in range(ack0 + 4, ack0 + BIT_CYCLES - 4):
                    scheduled[c] = 0
        quiet[0] = quiet[0] + 1 if ext and node.delayed_txd() else 0
        if len(starts) < len(script) and quiet[0] >= 16 * BIT_CYCLES:
            wire = script[len(starts)][2]
            starts.append(cyc + 1)
            for k, level in enumerate(wire + [1] * 10):
                for c in range(cyc + 1 + k * BIT_CYCLES, cyc + 1 + (k + 1) * BIT_CYCLES):
                    scheduled[c] = level
            awaiting_reply[0] = script[len(starts) - 1][3] == ack
            quiet[0] = 0
        return ext

    a, i_run, bus = await run_single_node(
        dut.u_a, "a", parse_hex_image(PEER), 170 * BIT_CYCLES * len(script), ext_bus
    )
    check_pins(a, "peer trailing stuff", i_run)
    assert len(starts) == len(script), (len(starts), len(script))

    want_replies = 0
    for k, (what, byte, wire, expected_tail) in enumerate(script):
        end = starts[k + 1] if k + 1 < len(starts) else len(a.txd_hist)
        delimiter_sample = starts[k] + len(wire) * BIT_CYCLES + SP_CYCLES
        tail = tuple(bus[delimiter_sample + bit * BIT_CYCLES] for bit in range(3))
        assert tail == expected_tail, f"{what}: transmitter sampled {tail}"
        if expected_tail == late:
            continue
        if expected_tail == silent:
            dom = [i for i in range(starts[k], end) if a.txd_hist[i] == 0]
            assert not dom, f"{what}: peer drove dominant at {dom[0] - starts[k]}"
            continue
        sof = replies[want_replies]
        want_replies += 1
        assert starts[k] < sof < end, f"{what}: no reply"
        check_single_ack(a, starts[k], sof, starts[k] + (len(wire) + 1) * BIT_CYCLES, what)
        rep, _ = encode_frame(REP_ID, bytes([(byte + 1) & 0xFF]))
        got = wire_at_sample_points(a, sof, len(rep) + 10)
        assert got == list(rep) + [1] * 10, f"{what}: reply wire bits differ: {got}"
    assert len(replies) == want_replies


@cocotb.test()
async def test_sender_trailing_stuff_bit(dut):
    """`can_sender`, with its first byte chosen in memory so that the request
    or the expected reply ends its CRC in a stuff bit: the request is on the
    wire with that stuff bit, the reply is acknowledged in the ACK slot only,
    and the exchange is reported good. A reply with that stuff bit inverted
    is not acknowledged and is reported failed."""
    dut.clk_b.value = 0
    dut.u_b.rst_n.value = 0
    dut.u_b.ena.value = 0

    cases = [(v, False) for v in TRAIL_REQ.values()]
    cases += [(v - 1, bad) for v in TRAIL_REP.values() for bad in (False, True)]
    for first, bad in cases:
        rep_byte = (first + 1) & 0xFF
        req, _ = encode_frame(REQ_ID, bytes([first]))
        rep, _ = encode_frame(REP_ID, bytes([rep_byte]))
        sent_rep = rep[:-1] + [1 - rep[-1]] if bad else rep
        words = asm.assemble_text(
            gen.generate_sender(first_value=first), "can_sender"
        ).words
        scheduled: dict[int, int] = {}
        marks: list[int] = []      # request SOF, reply SOF

        def ext_bus(cyc: int, node: CanNode) -> int:
            if not marks and node.txd_hist[-2:] == [1, 0]:
                sof = cyc
                ack0 = sof + (len(req) + 1) * BIT_CYCLES
                for c in range(ack0 + 4, ack0 + BIT_CYCLES - 4):
                    scheduled[c] = 0
                rep_start = ack0 + 12 * BIT_CYCLES
                marks.extend([sof, rep_start])
                for k, level in enumerate(sent_rep + [1] * 10):
                    for c in range(rep_start + k * BIT_CYCLES,
                                   rep_start + (k + 1) * BIT_CYCLES):
                        scheduled[c] = level
            return scheduled.get(cyc, 1)

        a, i_run, _bus = await run_single_node(
            dut.u_a, "a", words, 190 * BIT_CYCLES, ext_bus
        )
        what = f"sender v=0x{first:02X}" + (" bad reply stuff bit" if bad else "")
        check_pins(a, what, i_run)
        assert marks, f"{what}: nothing sent"
        sof, rep_start = marks
        got = wire_at_sample_points(a, sof, len(req) + 10)
        assert got == list(req) + [1] * 10, f"{what}: request wire bits differ: {got}"
        # The window runs on into the sender's next (unanswered) request, so
        # only the first status pulse belongs to this exchange.
        good, fail = a.pulses(1, i_run), a.pulses(0, i_run)
        first_pulse = min((c, k) for k, cs in (("good", good), ("fail", fail)) for c in cs)
        if bad:
            end = rep_start + (len(rep) + 10) * BIT_CYCLES
            assert all(a.txd_hist[i] == 1 for i in range(rep_start, end)), f"{what}: ACKed"
            assert first_pulse[1] == "fail", f"{what}: good {good}, fail {fail}"
            continue
        check_single_ack(
            a, rep_start, rep_start + (len(rep) + 10) * BIT_CYCLES,
            rep_start + (len(rep) + 1) * BIT_CYCLES, what,
        )
        assert first_pulse[1] == "good", f"{what}: good {good}, fail {fail}"


@cocotb.test()
async def test_peer_drains_error_passive_node_queue(dut):
    """The independent `reference_models/can_node.CanNode`, error passive
    (`tec=128`) with 12 queued frames (payloads `FE FF 00 01 02 ...`; the
    fifth ends its CRC in a stuff bit). Its bit period is 0.2 % longer than
    the peer's, as in the protocol-switch regression."""
    dut.clk_b.value = 0
    dut.u_b.rst_n.value = 0
    dut.u_b.ena.value = 0
    node_model = NodeModel(BIT_NS * 1.002, tec=128)
    node_model.queue.extend(
        (REQ_ID, bytes([(FIRST_VALUE + k) & 0xFF])) for k in range(12)
    )
    last = [1]
    started = [False]

    def ext_bus(cyc: int, node: CanNode) -> int:
        if node.uio_oe[-1] != (1 << TX_BIT):
            return 1
        now = node.t[cyc]
        if not started[0]:
            node_model.start(now + 20 * BIT_NS)    # after the peer's idle window
            started[0] = True
        while (ev := node_model.pop_event()) is not None and ev[1] <= now:
            seen = node.delayed_txd() & node_model.txd if ev[0] == "sample" else None
            node_model.fire(ev[0], seen)
        bus = node.delayed_txd() & node_model.txd
        if bus != last[0]:
            node_model.on_edge(now, bus)
            last[0] = bus
        return node_model.txd

    cap = 2_000_000
    a, i_run, _bus = await run_single_node(
        dut.u_a, "a", parse_hex_image(PEER), cap, ext_bus,
        until=lambda: not node_model.queue,
    )
    kinds = [d.kind for d in node_model.log]
    errors = [d for d in node_model.log if d.kind.endswith("_error")]
    dut._log.info(
        f"CAN_DRAIN cycles={len(a.t) - i_run} left={len(node_model.queue)} "
        f"acked={kinds.count('ack_ok')} errors={errors[:8]}"
    )
    assert not node_model.queue, (len(node_model.queue), errors[:8])
    assert kinds.count("ack_ok") == 12
