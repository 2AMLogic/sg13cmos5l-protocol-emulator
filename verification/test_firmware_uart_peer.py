"""UART programs that hold a conversation (issue #885, epic #862 phase 1):
`firmware/asm/uart_peer.asm` answers every byte with that byte XOR 0x5A
and `firmware/asm/uart_sender.asm` sends a fresh value and checks the
reply, on the DR 0030 bus row (RXD = `uio[6]` = W2, TXD = `uio[5]` = W1,
50 core cycles per bit). **Part of #885**: the CAN pair is not in this bench.

The claim, and what grades it
-----------------------------
* Every frame on either wire is decoded by the independent model
  `verification/reference_models/uart.py` (`UartDecoder`, `check_frame`:
  stop bit read 1, cumulative drift inside row 10's 2 % bound), never by
  the firmware's own arithmetic.
* The peer's reply to a byte b is b ^ 0x5A -- an echo (a wiring loop) is
  a wrong reply. A clean stop bit is required; a stop bit that reads 0 is
  a framing error, the byte is dropped, and the peer waits out a whole
  frame time of idle before it arms again.
* The peer starts safely in the middle of traffic: at start it needs 500
  cycles (one 10-bit frame time) with no low level, so a frame already on
  the line when it starts is not answered and the next one is.
* The sender's timeout: a reply that does not start within 1000 cycles
  (20 bit times) is a failed exchange, the same value is sent again, and
  the conversation goes on. No value is ever skipped.
  A reply whose stop bit reads 0 is a failed exchange too, with its own
  `uo_out[0]` pulse.
* Stopping (DR 0027): with the peer on Engine 1, Engine 0 -- running
  `cocotb/uart_peer/eng0_uart_peer_supervisor.asm`, a program -- stops it
  three bit times into a reply. From the next cycle every `uio` pin of
  that chip reads released (`uio_oe == 0`), the reply wire returns to
  idle HIGH through its pull-up, and the other chip's frames still decode
  cleanly on their own wire.

The board the bench assumes
---------------------------
Two copies of `tt_um_2amlogic_protocol_emulator` in
`verification/duts/can_pair_top.v` (the two-chip wrapper, nothing shared),
each behind the silicon-true pad model `UioPads`. Copy A's TXD wire is
copy B's RXD and copy B's TXD is copy A's RXD, with a pull-up on every RXD
(the level DR 0030 section 4 names for an undriven wire). A copy that
releases TXD therefore reads as idle on the far side. Flash pins
(`uio[3:0]`) and the other bus wires are tied low on the board and never
driven; the bench asserts it.

**This is RTL simulation** (Icarus, zero-delay RTL, `FUNCTIONAL`): it proves
the programs, the pad release and the recovery logic; it says nothing about
the board, the USB bridge or a cable.

Negative controls (a suite that cannot fail cannot cite its passes)
-------------------------------------------------------------------
Three broken peers, each generated in memory from the committed source by
one substituted line and never committed: an echo (XOR 0x00), a stretched
transmit bit (52 cycles) and a reply without its stop bit. Each must be
rejected where the committed image passes.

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
import asm  # noqa: E402  (path-shimmed import of the committed assembler)
import loadseq  # noqa: E402

from reference_models.uart import UartDecoder, UartFrameError, encode_frame  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402

from uio_pads import UioPads  # noqa: E402

# --- the board and the programs, stated once ------------------------------
CLK_PERIOD_NS = 20.0        # the nominal of target-spec row 4 (unconfirmed)
BIT_CYCLES = 50             # the programs' bit time, in core cycles
BIT_NS = BIT_CYCLES * CLK_PERIOD_NS
BAUD = 1e9 / BIT_NS         # 1,000,000 at that nominal: arithmetic, not a claim
RX_BIT, TX_BIT = 6, 5       # W2 (RXD) and W1 (TXD) of DR 0030 section 3
BUS_MASK = 0xF0             # uio[7:4]: every bus wire
XOR_MASK = 0x5A             # the peer's fixed change
FIRST_VALUE = 0x5A          # the sender's first value (its reply is 0x00)
WORD_CAP = 256              # DR 0001 program memory

PEER = REPO_ROOT / "firmware" / "build" / "uart_peer.hex"
SENDER = REPO_ROOT / "firmware" / "build" / "uart_sender.hex"
SUPERVISOR = (REPO_ROOT / "verification" / "cocotb" / "uart_peer"
              / "eng0_uart_peer_supervisor.hex")
PEER_WORDS, SENDER_WORDS = 92, 120


def _int(handle):
    """A DUT handle as an int, or None while it is unknown (before reset)."""
    try:
        return int(handle.value)
    except (ValueError, TypeError):
        return None


class Node:
    """One copy of the chip: its pads, what it put on its pins every cycle,
    and (optionally) the level the board drives on its RXD."""

    def __init__(self, inst, name, pads, stim=None, peer=None):
        self.inst, self.name, self.pads = inst, name, pads
        self.clk = inst.clk
        self.stim = stim              # a `Signal`: the scripted RXD level
        self.peer = peer              # the other Node whose TXD is our RXD
        self.t = []                   # rising-edge times (ns)
        self.uio_out = []             # uio_out at that edge
        self.uio_oe = []
        self.uo = []
        self.running = True
        self.task = None

    def start(self):
        self.task = cocotb.start_soon(self.run())

    def stop(self):
        self.running = False

    async def run(self):
        """Once per cycle, at the falling edge: record what the preceding
        rising edge produced, then set the RXD level the next rising edge
        will sample -- from the script, or from the other copy's TXD
        (released when that copy does not drive it)."""
        half = CLK_PERIOD_NS / 2.0
        while self.running:
            await FallingEdge(self.clk)
            now = get_sim_time("ns")
            self.t.append(round(now - half, 3))
            self.uio_out.append(_int(self.inst.uio_out))
            self.uio_oe.append(_int(self.inst.uio_oe))
            self.uo.append(_int(self.inst.uo_out))
            nxt = now + half
            if self.stim is not None:
                self.pads.drive(RX_BIT, self.stim.value_at(nxt))
            elif self.peer is not None and self.peer.uio_oe:
                oe, out = self.peer.uio_oe[-1], self.peer.uio_out[-1]
                if oe is not None and (oe >> TX_BIT) & 1:
                    self.pads.drive(RX_BIT, (out >> TX_BIT) & 1)
                else:
                    self.pads.release(RX_BIT)

    # -- views for the model --------------------------------------------
    def txd(self):
        """The level on this copy's TXD wire per cycle: what it drives, or
        the pull-up's HIGH while it is released."""
        return [1 if oe is None or not (oe >> TX_BIT) & 1 else (o >> TX_BIT) & 1
                for oe, o in zip(self.uio_oe, self.uio_out)]

    def signal(self, levels, i0=0, i1=None):
        """`levels[i0:i1]` (one per cycle) as a `Signal` in ns."""
        i1 = len(self.t) if i1 is None else i1
        sig = Signal(levels[i0], name=f"{self.name}-wire")
        for i in range(i0 + 1, i1):
            if levels[i] != levels[i - 1]:
                sig.add(self.t[i], levels[i])
        return sig

    def pulses(self, bit, i0=0, i1=None):
        """Indices of the cycles in `[i0, i1)` where `uo_out` rises with `bit`
        and stays set the cycle after it (the sender's two-cycle status
        pulses). While
        a chip loads, `uo_out` carries the load CRC, so a count starts at
        the run phase."""
        i1 = len(self.uo) if i1 is None else i1
        return [i for i in range(i0, i1)
                if self.uo[i] is not None and (self.uo[i] >> bit) & 1
                and (i == i0 or self.uo[i - 1] is None or not (self.uo[i - 1] >> bit) & 1)]


def grade(sig, t_from=0.0):
    """Every frame the model finds on `sig` after `t_from` (ns), each with
    the model's `check_frame` verdict. A stop bit that reads 0 ends the
    decode there and is returned as the framing error it is."""
    dec = UartDecoder(BAUD)
    frames, err = [], None
    try:
        frames = dec.decode(sig, t_from)
    except UartFrameError as exc:
        err = str(exc)
    return [(f, dec.check_frame(f)) for f in frames], err


async def start_board(dut):
    """Clocks, resets and the pad model for both copies; returns the Nodes."""
    dut.clk_a.value = 0
    dut.clk_b.value = 0
    await Timer(1, unit="ns")
    cocotb.start_soon(Clock(dut.clk_a, CLK_PERIOD_NS, unit="ns").start())
    cocotb.start_soon(Clock(dut.clk_b, CLK_PERIOD_NS, unit="ns").start())
    for inst in (dut.u_a, dut.u_b):
        inst.rst_n.value = 0
        inst.ena.value = 1
    board = {"pulls": {TX_BIT: "up", RX_BIT: "up"}, "tie": {p: 0 for p in (0, 1, 2, 3, 4, 7)}}
    a = Node(dut.u_a, "A", UioPads(dut.u_a, name="A-pads", **board).start())
    b = Node(dut.u_b, "B", UioPads(dut.u_b, name="B-pads", **board).start())
    return a, b


async def load(inst, steps):
    """Drive `loadseq.generate_multibank_steps` onto one copy, keeping the
    pad model the owner of `uio_in`."""
    for ui_in, _uio_in, rst_n, ena in steps:
        inst.ui_in.value = ui_in
        inst.rst_n.value = rst_n
        inst.ena.value = ena
        await RisingEdge(inst.clk)


async def finish(nodes, extra_cycles):
    """Let the clocks run `extra_cycles` more, then stop everything."""
    await ClockCycles(nodes[0].clk, extra_cycles)
    await Timer(2, unit="ns")
    for n in nodes:
        n.running = False
        n.pads.stop()
    await Timer(2, unit="ns")
    for n in nodes:
        n.pads.assert_no_contention()


def check_pins(node, what, i0=0):
    """What a copy may drive: TXD alone, push-pull, from its first write on
    -- never an RXD, a flash pin or another bus wire."""
    for i in range(i0, len(node.uio_oe)):
        oe = node.uio_oe[i]
        assert oe is not None and oe in (0x00, 1 << TX_BIT), (
            f"{node.name} drove uio_oe 0x{oe:02X} at cycle {i} ({what}): only TXD "
            f"(uio[{TX_BIT}]) may ever be enabled")


async def run_scripted(dut, words, requests, total_cycles):
    """One copy (B) running `words` with its RXD driven by the bench:
    `requests` is a list of (start cycle, byte, stop level) on a cycle grid
    that begins at the copy's run phase. Returns (Node, run-start ns)."""
    cocotb.start_soon(Clock(dut.clk_b, CLK_PERIOD_NS, unit="ns").start())
    dut.u_b.rst_n.value = 0
    dut.u_b.ena.value = 1
    board = {"pulls": {TX_BIT: "up", RX_BIT: "up"}, "tie": {p: 0 for p in (0, 1, 2, 3, 4, 7)}}
    pads = UioPads(dut.u_b, name="B-pads", **board).start()
    await Timer(CLK_PERIOD_NS, unit="ns")
    await load(dut.u_b, loadseq.generate_multibank_steps({0: words}))
    t_run = float(get_sim_time("ns"))         # the MODE-drop edge: cycle 0 of the grid
    b = Node(dut.u_b, "B", pads, stim=script_frames(requests, t_run))
    b.start()
    await ClockCycles(dut.clk_b, total_cycles)
    b.running = False
    await Timer(2, unit="ns")
    pads.stop()
    await Timer(2, unit="ns")
    pads.assert_no_contention()
    return b, t_run


def script_frames(requests, t0=0.0):
    """A `Signal` for `run_scripted`: (start cycle, byte, stop level)
    triples on a cycle grid that begins at `t0` ns, the line idle HIGH
    elsewhere."""
    sig = Signal(1, name="rxd-script")
    for start, byte, stop in requests:
        t = t0 + start * CLK_PERIOD_NS
        sig.add(t, 0)
        t += BIT_NS
        for i in range(8):
            sig.add(t, (byte >> i) & 1)
            t += BIT_NS
        sig.add(t, stop)
        t += BIT_NS
        sig.add(t, 1)                    # idle again after the stop bit
    return sig


# ---------------------------------------------------------------- the tests
@cocotb.test()
async def test_images(dut):
    """The committed images are the assembler's, inside the 256 words of an
    engine's program memory; the supervisor is 15 words."""
    peer, sender, sup = parse_hex_image(PEER), parse_hex_image(SENDER), parse_hex_image(SUPERVISOR)
    assert len(peer) == PEER_WORDS and len(sender) == SENDER_WORDS, (len(peer), len(sender))
    assert len(sup) == 15, len(sup)
    assert max(len(peer), len(sender), len(sup)) <= WORD_CAP
    for src, image in (("uart_peer", peer), ("uart_sender", sender)):
        text = (REPO_ROOT / "firmware" / "asm" / f"{src}.asm").read_text(encoding="utf-8")
        assert asm.assemble_text(text, src).words == image, f"{src}: committed image is stale"
    dut._log.info(f"uart_peer {len(peer)} words, uart_sender {len(sender)} words, "
                  f"supervisor {len(sup)} words")


@cocotb.test()
async def test_peer_answers_scripted_frames(dut):
    """One copy running the peer, fed by the bench: a frame already on the
    wire when the program starts (not answered), three clean frames
    (answered with the byte XOR 0x5A), then a frame whose stop bit reads 0
    (dropped) followed by a clean one (answered). Every reply decodes
    cleanly under the model's 2 % bound and begins after the request's
    stop bit has ended."""
    mid, f1, f2, bad, f3 = (100, 0x00), (1300, 0x5A), (2500, 0xA5), (3800, 0x33), (5300, 0x81)
    reqs = [(mid[0], mid[1], 1), (f1[0], f1[1], 1), (f2[0], f2[1], 1),
            (bad[0], bad[1], 0), (f3[0], f3[1], 1)]
    b, t_run = await run_scripted(dut, parse_hex_image(PEER), reqs, 7600)
    check_pins(b, "scripted peer")
    decoded, err = grade(b.signal(b.txd()))
    assert err is None, f"a reply failed the model's framing: {err}"
    frames = [f for f, _ in decoded]
    assert all(ok for _, ok in decoded), [f for f, ok in decoded if not ok]
    got = [f.data for f in frames]
    want = [v ^ XOR_MASK for v in (f1[1], f2[1], f3[1])]
    assert got == want, f"replies {['0x%02x' % g for g in got]}, want {['0x%02x' % g for g in want]}"

    def cyc(t_ns):
        return (t_ns - t_run) / CLK_PERIOD_NS

    # turn-taking: each reply begins after its request's stop bit has ended
    # (and not a whole bit time later)
    for (start, _byte), rep in zip((f1, f2, f3), frames):
        lag = cyc(rep.t_start) - (start + 10 * BIT_CYCLES)
        assert 0 <= lag <= 60, f"reply began {lag:.0f} cycles after its request ended"
    # the frame the program started in was not answered; the reply before
    # the bad frame came before it; and the peer armed again only after a
    # whole frame time of idle past the bad frame
    assert cyc(frames[0].t_start) > mid[0] + 10 * BIT_CYCLES, "the mid-start frame was answered"
    assert cyc(frames[1].t_start) < bad[0], "a reply went out during the bad frame"
    assert cyc(frames[2].t_start) > bad[0] + 11 * BIT_CYCLES + 500, \
        "the peer armed again without a full frame time of idle after the framing error"
    # TXD never left idle HIGH before the first reply
    txd = b.txd()
    first_low = next(i for i, lv in enumerate(txd) if lv == 0)
    assert b.t[first_low] >= frames[0].t_start - BIT_NS / 2, "TXD was low before the first reply"
    dut._log.info("PEER_SCRIPTED " + " ".join(
        f"{f.data:02x}({f.drift_pct:.2f}%)@+{cyc(f.t_start):.0f}" for f in frames))


@cocotb.test()
async def test_sender_and_peer_hold_a_conversation(dut):
    """Two copies: A runs the sender, B the peer, released while A's second
    frame is already on the wire. A's first two frames go unanswered (the
    peer is waiting out the traffic); from then on every value 0x5A, 0x5B,
    ... is sent once and answered with the value XOR 0x5A. The model
    decodes both wires cleanly; A's status pulses count the outcome."""
    a, b = await start_board(dut)
    a.peer, b.peer = b, a
    a.start()
    b.start()
    await Timer(CLK_PERIOD_NS, unit="ns")
    sender, peer = parse_hex_image(SENDER), parse_hex_image(PEER)
    await load(dut.u_a, loadseq.generate_multibank_steps({0: sender}))
    a_i_run = len(a.t)
    await ClockCycles(dut.clk_a, 600)        # A is 87 cycles into its first frame
    await load(dut.u_b, loadseq.generate_multibank_steps({0: peer}))
    b_i_run = len(b.t)
    t_b_run = b.t[b_i_run - 1]            # the cycle before B's run phase began
    await finish((a, b), 7 * 1200)
    check_pins(a, "sender")
    check_pins(b, "peer")

    # every frame that had time to be whole and judged before the run ended
    n_a = sum(1 for t in a.t if t < a.t[-1] - 24 * BIT_NS)
    n_b = sum(1 for t in b.t if t < b.t[-1] - 12 * BIT_NS)
    fa, err_a = grade(a.signal(a.txd(), a_i_run, n_a), a.t[a_i_run])
    fb, err_b = grade(b.signal(b.txd(), b_i_run, n_b), b.t[b_i_run])
    assert err_a is None and err_b is None, (err_a, err_b)
    assert all(ok for _, ok in fa) and all(ok for _, ok in fb), (fa, fb)
    sent = [f.data for f, _ in fa]
    replies = [f.data for f, _ in fb]
    n = len(replies)
    assert n >= 5, f"only {n} exchanges in the window"
    # values: the unanswered frames, then one frame per value in order
    unanswered = len(sent) - n
    assert unanswered >= 2 and sent[:unanswered] == [FIRST_VALUE] * unanswered, sent
    assert sent[unanswered:] == [(FIRST_VALUE + k) & 0xFF for k in range(n)], sent
    assert replies == [((FIRST_VALUE + k) & 0xFF) ^ XOR_MASK for k in range(n)], replies
    # B's run began while one of A's frames was on the wire (the middle of
    # traffic), and that frame was not the one the first reply answered
    mid = [f for f, _ in fa if f.t_start <= t_b_run < f.t_start + 10 * BIT_NS]
    assert len(mid) == 1, f"B's run began at {t_b_run} ns, outside every frame A sent"
    assert mid[0].t_start < fb[0][0].t_start - 11 * BIT_NS
    # the first reply answers A's first frame that began after B armed
    assert fb[0][0].t_start > t_b_run
    # each reply follows its request and each request follows the reply before
    for k in range(n - 1):
        assert fa[unanswered + k][0].t_start < fb[k][0].t_start < fa[unanswered + k + 1][0].t_start
    # the sender's own verdict: one good pulse per exchange, one fail pulse
    # per unanswered frame, and nothing else (pulses up to the last frame
    # the window judged)
    n_p = sum(1 for t in a.t if t < fa[-1][0].t_start + 24 * BIT_NS)
    good, fail = len(a.pulses(1, a_i_run, n_p)), len(a.pulses(0, a_i_run, n_p))
    assert (good, fail) == (n, unanswered), (good, fail, n, unanswered)
    # each pulse is two cycles wide (OUT, LDI, OUT): the pin is 0 otherwise
    busy = {i + d for bit in (0, 1) for i in a.pulses(bit, a_i_run, n_p) for d in (0, 1)}
    assert all(v == 0 for i, v in enumerate(a.uo[a_i_run:n_p], a_i_run) if i not in busy), \
        "the sender's uo_out is not 0 between pulses"
    dut._log.info(f"UART_TALK exchanges={n} unanswered={unanswered} first=0x{sent[unanswered]:02x} "
                  f"last=0x{sent[-1]:02x} max_drift="
                  f"{max(f.drift_pct for f, _ in fa + fb):.2f}%")


@cocotb.test()
async def test_sender_pulses_fail_on_a_framing_error(dut):
    """One copy running the sender, fed by the bench: a reply with the right
    byte (v ^ 0x5A) but a stop bit that reads 0. That is one failed
    exchange: exactly one `uo_out[0]` pulse, no good pulse, and the same
    value is sent again after the idle window."""
    # the first frame starts after the 500-cycle idle window and lasts 500
    # cycles; the reply lands well inside the 1000-cycle timeout
    reply = (1300, FIRST_VALUE ^ XOR_MASK, 0)
    a, t_run = await run_scripted(dut, parse_hex_image(SENDER), [reply], 3200)
    check_pins(a, "sender")
    frames, err = grade(a.signal(a.txd()))
    assert err is None and all(ok for _, ok in frames), (err, frames)
    assert [f.data for f, _ in frames] == [FIRST_VALUE] * 2, frames
    i_run = next(i for i, t in enumerate(a.t) if t >= t_run)
    good, fail = a.pulses(1, i_run), a.pulses(0, i_run)
    assert good == [] and len(fail) == 1, (good, fail)
    # the pulse answers this reply's stop bit, and comes before the resend
    t_stop = t_run + (reply[0] + 9 * BIT_CYCLES) * CLK_PERIOD_NS
    assert t_stop < a.t[fail[0]] < t_stop + BIT_NS, (a.t[fail[0]], t_stop)
    assert a.t[fail[0]] < frames[1][0].t_start
    dut._log.info("UART_SENDER_FRAMING fail_pulses=1 good_pulses=0 resent=0x5a")


@cocotb.test()
async def test_engine0_stops_the_peer_mid_frame(dut):
    """The peer on Engine 1 of copy B, started by Engine 0's supervisor
    program, which stops it three bit times into its first reply (a reply
    of 0x00: TXD is driven LOW there). From the next cycle on, no uio pin
    of copy B is enabled, its reply wire reads idle HIGH, and copy A's
    frames -- the same value, sent again after each timeout -- still decode
    cleanly. The model rejects the cut-off reply as a timing violation."""
    a, b = await start_board(dut)
    a.peer, b.peer = b, a
    a.start()
    b.start()
    await Timer(CLK_PERIOD_NS, unit="ns")
    sender = parse_hex_image(SENDER)
    banks = {0: parse_hex_image(SUPERVISOR), 1: parse_hex_image(PEER)}
    await load(dut.u_a, loadseq.generate_multibank_steps({0: sender}))
    a_i_run = len(a.t)
    await load(dut.u_b, loadseq.generate_multibank_steps(banks))
    b_i_run = len(b.t)
    await finish((a, b), 5 * 1540)
    check_pins(a, "sender")

    txd = b.txd()
    oe = [0 if x is None else x for x in b.uio_oe]
    driven = [i for i in range(b_i_run, len(oe)) if oe[i]]
    assert driven, "Engine 1 never drove TXD: the supervisor did not start it"
    i_stop = driven[-1] + 1                      # the first cycle after the stop
    # before the stop: TXD alone; the supervisor (Engine 0) drove nothing
    # until it gave the wire away and started the peer
    assert all(oe[i] == 1 << TX_BIT for i in driven), "Engine 1 drove more than TXD"
    assert all(oe[i] == 0 for i in range(b_i_run, driven[0])), \
        "a uio pin was driven before Engine 0 started the peer"
    # the stop landed mid-frame: the wire was driven LOW, and the reply had
    # begun less than its eight data bits earlier
    assert txd[i_stop - 1] == 0, "the peer was not driving TXD low when it was stopped"
    i_sof = max(i for i in range(b_i_run, i_stop) if txd[i] == 1) + 1
    assert 0 < i_stop - i_sof < 9 * BIT_CYCLES, f"stop {i_stop - i_sof} cycles into the reply"
    # after the stop: every pin released, the wire idle HIGH, for good
    assert all(oe[i] == 0 for i in range(i_stop, len(oe))), "a uio pin stayed driven after the stop"
    assert all(lv == 1 for lv in txd[i_stop:]), "the reply wire did not return to idle HIGH"
    # what each wire carried
    # every frame that had time to be judged whole, and nothing cut by the
    # end of the run
    n_before = sum(1 for t in a.t if t < a.t[-1] - 12 * BIT_NS)
    fa, err_a = grade(a.signal(a.txd(), a_i_run, n_before), a.t[a_i_run])
    fb, err_b = grade(b.signal(txd, i_sof - 1))
    assert err_a is None and err_b is None, (err_a, err_b)
    assert len(fa) >= 3 and all(f.data == FIRST_VALUE and ok for f, ok in fa), fa
    assert len(fb) == 1 and not fb[0][1], fb       # the cut-off reply: a timing violation
    # the sender: no exchange succeeded, and every frame but the last (still
    # waiting for its reply) was followed by a fail pulse
    good, fail = a.pulses(1, a_i_run, n_before), a.pulses(0, a_i_run, n_before)
    assert good == [] and len(fail) == len(fa) - 1, (len(fail), len(fa), n_before)
    dut._log.info(f"UART_STOP stop_at_cycle={i_stop - i_sof} into the reply "
                  f"(of {10 * BIT_CYCLES}); uio_oe after: 0x00; "
                  f"model on the cut reply: {'rejected' if not fb[0][1] else 'accepted'}")


@cocotb.test()
async def test_model_rejects_broken_peers(dut):
    """Negative controls, each the committed source with one line changed
    and assembled in memory: an echo (XOR 0x00), a 52-cycle transmit bit,
    and a reply whose stop bit is written 0. Each must fail where the
    committed image passes: the first by its data, the others by the
    model's timing or framing check."""
    src = (REPO_ROOT / "firmware" / "asm" / "uart_peer.asm").read_text(encoding="utf-8")
    reqs = [(1300, 0x5A, 1)]

    async def replies(words):
        node, _ = await run_scripted(dut, words, reqs, 3000)
        return [f for f, _ in grade(node.signal(node.txd()))[0]]

    frames_ok = await replies(parse_hex_image(PEER))
    assert [f.data for f in frames_ok] == [0x5A ^ XOR_MASK] and all(
        UartDecoder(BAUD).check_frame(f) for f in frames_ok), frames_ok

    def variant(old, new):
        assert src.count(old) == 1, (old, src.count(old))
        return asm.assemble_text(src.replace(old, new), "variant").words

    echo = variant("LDI   R1, 0x5A\n        XOR   R0, R1", "LDI   R1, 0x00\n        XOR   R0, R1")
    frames = await replies(echo)
    assert [f.data for f in frames] == [0x5A], frames
    assert [f.data for f in frames] != [0x5A ^ XOR_MASK], "the echo was accepted"

    slow = variant("        WAIT  38            ; 39 cycles: pads the body to 50 cycles",
                   "        WAIT  40            ; 41 cycles: a 52-cycle bit")
    frames = await replies(slow)
    assert len(frames) == 1 and frames[0].data == 0x00, frames
    assert not UartDecoder(BAUD).check_frame(frames[0]), frames

    nostop = variant("        WAIT  5             ; 6 cycles -> STOP lands 50 cycles after D7\n"
                     "        LDI   R2, 0x20",
                     "        WAIT  5             ; 6 cycles -> STOP lands 50 cycles after D7\n"
                     "        LDI   R2, 0x00")
    node, _ = await run_scripted(dut, nostop, reqs, 3000)
    frames, err = grade(node.signal(node.txd()))
    assert err is not None and "framing error" in err, (err, frames)
    dut._log.info("UART_NEGATIVES echo: data wrong; 52-cycle bit: model timing; "
                  "no stop bit: model framing")
