#!/usr/bin/env python3
"""Host-side self-test for the generated CAN 2.0A program (issue #450).

Stdlib only (no pytest, no simulator): `python3 firmware/tools/test_gen_can_2a.py`,
listed in `scripts/lint-manifest.txt`. Two layers:

1. **The frozen ISA** (DR 0001 opcodes and timing; DR 0012 control space
   including the fixed 2-cycle `RCTL PM_DATA_HI` stall; DR 0015's P1 CRC
   engine and P2 LINE unit) executed by the independent model
   `verification/reference_models/isa.py` -- the `Machine` that
   `verification/test_isa_lockstep.py` compares cycle by cycle against
   the RTL. A thin runner steps it one clock edge per cycle against a
   scripted CAN bus on CAN_TXD = uo_out[0] / CAN_RXD = ui_in[0] and
   records the TXD waveform.
2. **An independent CAN 2.0A model** (two CRC-15 implementations, a
   stuffer/destuffer, frame encode/decode), imported read-only from
   `verification/reference_models/can_2a.py`, that grades the recorded
   waveform, exactly as the cocotb bench does.

The two layers meet only at the waveform and the status words, so a timing
or logic error anywhere in the program shows up as a failing bit window, a
decoding mismatch or a wrong status. This is the generator's own gate; the
committed cocotb bench (`verification/test_firmware_can.py`) remains the
RTL-level evidence.
"""

from __future__ import annotations

import sys
from functools import cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "verification"))

import asm  # noqa: E402  (the committed assembler)
import gen_can_2a as gen  # noqa: E402
from reference_models.can_2a import CanReceiver, encode_frame  # noqa: E402
from reference_models.isa import Machine  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402

BIT = gen.BIT
SP = gen.SP
LIMIT = 400_000
TX_STATUSES = (gen.STAT_TX_ACK, gen.STAT_TX_NOACK)
TX_WIRE, TX_TAIL = encode_frame(gen.TX_ID, bytes(gen.TX_DATA))

FAILURES: list[str] = []


@cache
def generated_program(crc_poly: int = gen.CRC_POLY):
    text = gen.generate(crc_poly)
    return text, asm.assemble_text(text).words


def check(name, fn):
    try:
        fn()
    except AssertionError as err:
        FAILURES.append(name)
        print(f"FAIL {name}: {err}")
    else:
        print(f"ok   {name}")


# ======================================================================
# The cycle-accurate runner: the lockstep-verified Machine on the bus
# ======================================================================
class MachineRunner:
    """`Machine` (one clock edge per `step()`) driving the scripted bus.

    `Machine` primes its fetch on the first edge after run-phase entry
    (the DR 0005 amendment quoted in DR 0001's note) and commits each
    instruction's architectural effects at the end of its last edge, so
    with the priming edge skipped, machine edge k+1 is waveform cycle k:
    each cycle appends one TXD sample of the post-edge `uo_out`, then
    consults the bus once as `bus(cycle, uo_out)` -- the level it returns
    is the `ui_in` the next retiring `IN` samples, the same edge-sampling
    contract the RTL implements.
    """

    def __init__(self, words, bus):
        self.m = Machine(words)
        self.bus = bus
        self.txd = []           # uo_out bit 0 per cycle
        self.uo_out = 0x00      # DR 0012: uo_out resets 0 (dominant!)
        self.halted_at = None

    def run(self, *, stop_on_tx_status=False):
        """Run until HALT or LIMIT, optionally stopping on the first TX status."""
        self.m.step(ui_in=1)                # run-phase entry: prime the fetch
        lvl = 1
        while not self.m.halted and len(self.txd) < LIMIT:
            row = self.m.step(ui_in=lvl)
            self.uo_out = row.uo_out
            if self.m.halted:               # HALT retires: no cycle follows it
                self.halted_at = len(self.txd)
                break
            self.txd.append(row.uo_out & 1)
            lvl = self.bus(len(self.txd), row.uo_out) & 1
            if stop_on_tx_status and row.uo_out in TX_STATUSES:
                break


# ======================================================================
# Bus scenarios
# ======================================================================
class Bench:
    """The bench side of the bus: an 8-cycle transceiver round trip (RXD
    follows TXD delayed), plus scripted other-node transmissions, plus an
    ACK driver for the DUT's own frames."""

    DEFER = 8

    def __init__(self):
        self.hist = [1] * 64
        self.other = None        # (start_cycle, bits list) the other node
        self.ack_frames = []     # list of (ack_slot_start, ack_slot_end)
        self.rx_frame = None     # (start_cycle, bits) a bench->DUT frame
        self.dut_sof = None

    def bus(self, cycle, uo_out):
        txd = uo_out & 1
        if len(self.hist) <= cycle:
            self.hist.append(txd)
        else:
            self.hist[cycle] = txd
        if self.dut_sof is None and txd == 0 and cycle > 8:
            self.dut_sof = cycle
        lvl = self.hist[max(0, cycle - self.DEFER)]
        if self.other is not None:
            start, bits = self.other
            k = cycle - start
            if 0 <= k < len(bits) * BIT:
                lvl &= bits[k // BIT]
        if self.rx_frame is not None:
            start, bits = self.rx_frame
            k = cycle - start
            if 0 <= k < len(bits) * BIT:
                lvl &= bits[k // BIT]
        for a, b in self.ack_frames:
            if a <= cycle < b:
                lvl &= 0
        return lvl


def run_scenario(other_on_sof=None, ack=True, rx_after_tx=None,
                 crc_poly: int = gen.CRC_POLY):
    """Run to TX status, or through HALT when an RX frame is scheduled.

    other_on_sof: winner's bits scheduled on the DUT's SOF.
    rx_after_tx: (start_delay_after_status, bits) a bench->DUT frame.
    crc_poly: the image's CRC polynomial (the bad-CRC control, issue #871).
    """
    _, words = generated_program(crc_poly)
    bench = Bench()
    idle = 20 * BIT

    def wrapped(cycle, uo_out):
        nonlocal idle
        lvl = bench.bus(cycle, uo_out)
        if other_on_sof is not None and bench.other is None and bench.dut_sof:
            bench.other = (bench.dut_sof + 1, other_on_sof)
        # a new DUT frame = a falling TXD edge after >= 14 recessive bit
        # times (in-frame runs are stuffing-capped at 6; the frame tail is
        # 13: delimiter+ACK+delimiter+EOF+IFS -- only true idle is longer).
        # uo_out resets dominant and only goes recessive at the setup's
        # first OUT, so idle counting starts after that.
        txd = uo_out & 1 if cycle > 3 else 1
        if ack and txd == 0 and idle >= 14 * BIT:
            # during the arbitration scenario the first (lost) attempt gets
            # no ACK: gate arming on the winner's frame being over
            gate = 0
            if bench.other is not None:
                start, wbits = bench.other
                gate = start + len(wbits) * BIT
            if cycle > gate and (not bench.ack_frames or bench.ack_frames[0][0] < cycle):
                ack_at = cycle + 1 + (len(TX_WIRE) + 1) * BIT
                bench.ack_frames = [(ack_at + 2, ack_at + BIT - 2)]
        idle = idle + 1 if txd else 0
        if rx_after_tx is not None and bench.rx_frame is None and uo_out in TX_STATUSES:
            bench.rx_frame = (cycle + rx_after_tx[0], rx_after_tx[1])
        return lvl

    core = MachineRunner(words, wrapped)
    core.run(stop_on_tx_status=rx_after_tx is None)
    return core, bench


# ======================================================================
# Tests
# ======================================================================
def test_assembles():
    text, words = generated_program()
    assert len(words) <= 256, f"{len(words)} words exceeds DR 0001's 256-word store"
    for sec in ("can_tx_bit", "can_tx_crc1", "can_tx_crc0", "can_rx_bit"):
        assert f".cyclesec {sec}" in text, f"missing .cyclesec {sec}"


def assert_tx_frame(txd, sof):
    """Grade every sample in each bit window, starting at the first dominant index."""
    for k, want in enumerate(TX_WIRE + TX_TAIL):
        start = sof + k * BIT
        assert txd[start:start + BIT] == [want] * BIT, \
            f"TX bit {k}: expected {want} throughout TXD[{start}:{start + BIT}]"


def test_tx_waveform_and_windows():
    core, bench = run_scenario()
    assert bench.dut_sof is not None, "no SOF found on TXD"
    assert_tx_frame(core.txd, bench.dut_sof - 1)  # bus cycles are one-based
    assert core.uo_out == gen.STAT_TX_ACK, \
        f"status 0x{core.uo_out:02X}, expected 0x{gen.STAT_TX_ACK:02X} after an ACKed TX"


def test_tx_noack():
    core, _ = run_scenario(ack=False)
    assert core.uo_out == gen.STAT_TX_NOACK, \
        f"status 0x{core.uo_out:02X}, expected 0x{gen.STAT_TX_NOACK:02X}"


def test_arbitration_loss_and_retransmit():
    win_wire, win_tail = encode_frame(0x5A1, bytes([0xC3]))   # lower ID: wins
    winner = win_wire + win_tail
    core, bench = run_scenario(other_on_sof=winner)
    txd = core.txd
    assert bench.dut_sof is not None, "no SOF found on TXD"
    dut_sof = bench.dut_sof - 1  # bus cycles are one-based, TXD indices are zero-based
    loss_sp = dut_sof + 9 * BIT + SP  # wire bit 9: the DUT sends 1, the winner sends 0
    assert bench.other is not None, "arbitration winner was never scheduled"
    winner_start, _ = bench.other
    winner_end = winner_start + len(winner) * BIT
    retry_sof = next((i for i in range(winner_end, len(txd))
                      if txd[i - 1] == 1 and txd[i] == 0), None)
    assert retry_sof is not None, "no retransmission after the arbitration loss"
    for i in range(loss_sp, retry_sof):
        assert txd[i] == 1, f"DUT drove dominant at TXD[{i}] after losing arbitration"
    assert_tx_frame(txd, retry_sof)
    assert core.uo_out == gen.STAT_TX_ACK, \
        f"final status 0x{core.uo_out:02X} after retransmit + ACK"


def rx_ack_slot(core, bench, rx_wire):
    start = bench.rx_frame[0] + (len(rx_wire) + 1) * BIT
    return core.txd[start:start + BIT]


def test_rx_ok_and_ack():
    rx_wire, rx_tail = encode_frame(0x123, bytes([0xAB, 0xCD, 0x5A]))
    rx_bits = rx_wire + rx_tail
    core, bench = run_scenario(rx_after_tx=(2 * BIT, rx_bits))
    assert core.halted_at is not None, "the DUT never HALTed after the RX frame"
    assert core.uo_out == gen.STAT_RX_OK, \
        f"final status 0x{core.uo_out:02X}, expected 0x{gen.STAT_RX_OK:02X}"
    assert 0 in rx_ack_slot(core, bench, rx_wire), \
        "no dominant ACK pulse in the bench frame's ACK slot"


def test_rx_crc_error():
    rx_wire, rx_tail = encode_frame(0x123, bytes([0xAB, 0xCD, 0x5A]))
    rx_wire[-1] ^= 1                      # corrupt the last CRC bit
    rx_bits = rx_wire + rx_tail
    core, bench = run_scenario(rx_after_tx=(2 * BIT, rx_bits))
    assert core.halted_at is not None
    assert core.uo_out == gen.STAT_RX_CRC, \
        f"final status 0x{core.uo_out:02X}, expected 0x{gen.STAT_RX_CRC:02X}"
    assert 0 not in rx_ack_slot(core, bench, rx_wire), "the DUT ACKed a frame with a bad CRC"


def test_rx_stuff_error():
    # six equal bits inside the data field: take a valid frame and flip a
    # stuff bit to extend a run -- find the first stuff bit and make it
    # equal to the run it breaks
    rx_wire, rx_tail = encode_frame(0x123, bytes([0xAB, 0xCD, 0x5A]))
    run, last, out = 0, None, list(rx_wire)
    done = False
    for i, b in enumerate(rx_wire):
        if run == 5 and not done:
            out[i] = last          # the stuff bit now extends the run: error
            done = True
            break
        run = run + 1 if b == last else 1
        last = b
    assert done, "the demo RX frame has no stuff bit to corrupt"
    rx_bits = out + rx_tail
    core, _ = run_scenario(rx_after_tx=(2 * BIT, rx_bits))
    assert core.halted_at is not None
    assert core.uo_out == gen.STAT_RX_STUFF, \
        f"final status 0x{core.uo_out:02X}, expected 0x{gen.STAT_RX_STUFF:02X}"


BAD_CRC_POLY = 0x4598      # the two-chip bench's bad-CRC listener (issue #871)
CLK_NS = 20                # ns per core cycle, the bench's nominal clock


def test_bad_crc_variant():
    """The negative control the two-chip bench builds from this generator:
    the same program with a wrong CRC polynomial. It must differ from the
    real image only in the words that load the polynomial, and it must
    reject a good frame for the right reason -- CRC error, no ACK -- so the
    bench's 0x61 / 0xC3 expectation is a control that can fail."""
    good_text, good = generated_program()
    bad_text, bad = generated_program(BAD_CRC_POLY)
    assert len(bad) == len(good) == 253
    moved = [i for i, (g, b) in enumerate(zip(good, bad)) if g != b]
    assert moved, "the bad-CRC variant is identical to the real image"
    for i in moved:
        assert (good[i] >> 8) == (bad[i] >> 8) == 0x14, \
            f"word {i} is not a polynomial LDI: 0x{good[i]:04X} -> 0x{bad[i]:04X}"
    assert [good[i] & 0xFF for i in moved] == [0x99]
    assert [bad[i] & 0xFF for i in moved] == [0x98]
    header = [ln for ln in bad_text.splitlines() if "CRC-15 poly" in ln]
    assert header == ["; SOF..data, 2 stuff bits on the wire, "
                      f"CRC-15 poly 0x{BAD_CRC_POLY:04X} seed 0"], header

    # a good frame is rejected: CRC error, and no ACK is driven
    rx_wire, rx_tail = encode_frame(0x123, bytes([0xAB, 0xCD, 0x5A]))
    rx_bits = rx_wire + rx_tail
    core, bench = run_scenario(ack=False, rx_after_tx=(2 * BIT, rx_bits),
                               crc_poly=BAD_CRC_POLY)
    assert core.halted_at is not None, "the bad-CRC node never HALTed"
    assert core.uo_out == gen.STAT_RX_CRC, (
        f"a good frame under the wrong polynomial: 0x{core.uo_out:02X}, "
        f"expected 0x{gen.STAT_RX_CRC:02X}")
    assert 0 not in rx_ack_slot(core, bench, rx_wire), "the bad-CRC node ACKed"

    # ...and its own frame fails the model's CRC check. (That frame is
    # also off the 400-cycle grid from one CRC-readout window on: the byte
    # reversal loops run once per significant bit of the CRC byte, and the
    # committed frame's CRC, 0x62D2, has both state[14] and state[7] set,
    # so only a different polynomial ever shortens a window. The committed
    # image is unaffected; assert_tx_frame above keeps it on the grid.)
    core, _ = run_scenario(ack=False, crc_poly=BAD_CRC_POLY)
    sof = next(i for i, t in enumerate(core.txd) if t == 0 and i > 8)
    sig = Signal(1, name="txd")
    for k, t in enumerate(core.txd[sof:sof + (len(TX_WIRE) + 12) * BIT]):
        sig.add(k * CLK_NS, t)
    res = CanReceiver(BIT * CLK_NS).decode(sig, 0.0, 1e12)
    assert "crc" in [v.kind for v in res.violations], res.violations
    # exactly one window is short, by two loop iterations (7 cycles each)
    edges = [i for i in range(sof + 1, len(core.txd)) if core.txd[i] != core.txd[i - 1]]
    spans = {b - a for a, b in zip(edges, edges[1:])}
    assert spans <= {386, 400, 800, 1200, 2000}, sorted(spans)
    assert 386 in spans, "the bad-CRC control's own frame stayed on the grid"


def main() -> int:
    check("generator output assembles", test_assembles)
    check("tx waveform and bit windows", test_tx_waveform_and_windows)
    check("tx noack status", test_tx_noack)
    check("arbitration loss and retransmit", test_arbitration_loss_and_retransmit)
    check("rx ok and ack", test_rx_ok_and_ack)
    check("rx crc error", test_rx_crc_error)
    check("rx stuff error", test_rx_stuff_error)
    check("bad-CRC variant rejects a good frame", test_bad_crc_variant)
    if FAILURES:
        print(f"{len(FAILURES)} failure(s)")
        return 1
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
