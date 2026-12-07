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
from reference_models.can_2a import encode_frame  # noqa: E402
from reference_models.isa import Machine  # noqa: E402

BIT = gen.BIT
SP = gen.SP
LIMIT = 400_000
TX_STATUSES = (gen.STAT_TX_ACK, gen.STAT_TX_NOACK)
TX_WIRE, TX_TAIL = encode_frame(gen.TX_ID, bytes(gen.TX_DATA))

FAILURES: list[str] = []


@cache
def generated_program():
    text = gen.generate()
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


def run_scenario(other_on_sof=None, ack=True, rx_after_tx=None):
    """Run to TX status, or through HALT when an RX frame is scheduled.

    other_on_sof: winner's bits scheduled on the DUT's SOF.
    rx_after_tx: (start_delay_after_status, bits) a bench->DUT frame.
    """
    _, words = generated_program()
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


def main() -> int:
    check("generator output assembles", test_assembles)
    check("tx waveform and bit windows", test_tx_waveform_and_windows)
    check("tx noack status", test_tx_noack)
    check("arbitration loss and retransmit", test_arbitration_loss_and_retransmit)
    check("rx ok and ack", test_rx_ok_and_ack)
    check("rx crc error", test_rx_crc_error)
    check("rx stuff error", test_rx_stuff_error)
    if FAILURES:
        print(f"{len(FAILURES)} failure(s)")
        return 1
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
