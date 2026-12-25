#!/usr/bin/env python3
"""DR 0031 feasibility recount (issue #858, Step 1). Not a bench, not evidence.

Three checks on the four `.asm` sketches beside this file. Neither is a
substitute for Step 2's cocotb bench against the RTL: the model here is
`verification/reference_models/isa.py`, not a netlist, and nothing is recorded
under `verification/records/`.

1. Re-add. Each total the record states (§4 sketch sizes, §5.1/§5.2 receive
   paths, and §6 turnaround chain) is re-added from the assembler's own
   per-instruction cycle counts and section sums (`firmware/tools/asm.py`,
   DR 0003), and the word counts are read off the same listing. Any
   disagreement fails.

2. Line-engine timing. The Engine 1 sketch runs in the ISA reference model's
   `MultiEngineEmulator` while a low-speed USB waveform with a host/device
   clock offset and edge jitter arrives on `uio_in`. The waveform is built with
   the committed independent model (`verification/reference_models/usb_ls.py`:
   `usb_stuff_bits`, `nrzi_encode_ls`, `encode_token_bits`,
   `encode_data_bits`). What Engine 1 writes into the mailbox is compared with
   the packet's wire bits (NRZI-decoded, still stuffed) followed by its two
   event bytes.

   Jitter model: every NRZI transition is displaced from its nominal time by
   `offset(i)`, either alternating +/- the amplitude or uniform random in
   [-amplitude, +amplitude] (seeded). Two consecutive transitions then differ
   by up to twice the amplitude, so an amplitude of 1.775 cycles (35.5 ns) is
   the whole 71 ns "Jitter Specification" row of USB 2.0 Table 7-5 for a host
   directly connected to a low-speed device; 3.55 cycles is twice that. The
   clock offset scales the host's bit time by 1 + offset: +-1.5 % is the whole
   low-speed device rate tolerance of s.7.1.11 spent on our own clock.

   The in-budget runs are repeated with the first packet delayed by each of
   0..5 cycles, so the start-of-packet edge meets E1's 6-cycle idle poll at
   every cycle of it. The past-budget, control and +-5 % runs use delay 0.

   Three controls sit outside that budget and are expected to fail; if none
   fails, this check cannot tell a working schedule from a broken one.

Usage: python3 spec/decision-records/sketches/0031_recount.py
3. Engine 1 feeding Engine 2. The two sketches run together on the same
   in-budget waveforms, single packets and packets back to back. Engine 2's
   bytes and CRC register for each packet are compared with its bits before
   stuffing (and, with 0..1 dribble bit times, the bytes must be unchanged and
   E2 must take its `event` exit; a real stuff error must take `reject`), and
   no Engine 1 write may land between Engine 2's pop of a byte and its last
   re-read of it. Removing E2's per-packet reset must break the second packet.

Standard library only. Exit 0 when every stated total matches, every in-budget
run decodes exactly and at least one control fails; 1 otherwise.
"""

from __future__ import annotations

import bisect
import itertools
import math
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "firmware" / "tools"))
sys.path.insert(0, str(ROOT / "verification" / "reference_models"))

import asm  # noqa: E402
import isa  # noqa: E402
import usb_ls  # noqa: E402

E0 = HERE / "0031-e0-usb-ls-supervisor.asm"
E1 = HERE / "0031-e1-usb-ls-line-engine.asm"
E2 = HERE / "0031-e2-usb-ls-protocol-engine.asm"
E3 = HERE / "0031-e3-usb-ls-response-start.asm"

NOMINAL_BIT = 100.0 / 3.0  # 1.5 Mbit/s at 50 MHz, in core cycles
PIN = {"J": 0x02, "K": 0x01, "SE0": 0x00}  # uio[1] = D-, uio[0] = D+
SETUP = 0.25  # cycles: a sample is taken this long before the clock edge
IDLE_BITS = 3  # idle J between packets: 1 bit more than USB 2.0's minimum
# Start of the first packet against E1's 6-cycle idle poll: one offset per cycle.
SOP_PHASES = tuple(float(p) for p in range(6))


def at(program, text, nth=0):
    """Address of the nth instruction whose canonical listing text is `text`."""
    hits = [i for i in program.instructions if i.text == text]
    return hits[nth].addr


def stuffed_path(e2):
    """Cycles from the popping RCTL through the taken `BNZ stuffed`, plus the
    stuffed section."""
    pop = at(e2, "RCTL R0, MBOX_DATA")
    crc = at(e2, "WCTL CRC_BIT, R1")  # the instruction after `BNZ stuffed`
    s2 = {s.name: s.cycles for s in e2.sections}
    return sum(i.cycles for i in e2.instructions[pop:crc]) + s2["e2_stuffed"]


def se0_exit_counts(e1):
    """(se0wait loop period, cycles after the detecting IN through WCTL 0xFE)."""
    se0wait_bz = at(e1, "BZ se0wait")
    se0wait_in = e1.instructions[se0wait_bz].word & 0xFF
    if e1.instructions[se0wait_in].text != "IN R0, UIO_IN":
        raise AssertionError("se0wait does not open with IN R0, UIO_IN")
    fe_wctl = at(e1, "LDI R0, 0xfe") + 1
    if e1.instructions[fe_wctl].text != "WCTL MBOX_DATA, R0":
        raise AssertionError("LDI R0, 0xfe is not followed by WCTL MBOX_DATA, R0")
    period = sum(i.cycles for i in e1.instructions[se0wait_in : se0wait_bz + 1])
    after_in = sum(i.cycles for i in e1.instructions[se0wait_in + 1 : fe_wctl + 1])
    return period, after_in


def recount(progs):
    """Part 1's table: (what, stated in DR 0031, re-added from the listing)."""
    e0, e1, e2, e3 = (progs[p] for p in (E0, E1, E2, E3))
    s1 = {s.name: s.cycles for s in e1.sections}
    s2 = {s.name: s.cycles for s in e2.sections}
    s3 = {s.name: s.cycles for s in e3.sections}
    sec3 = {s.name: s for s in e3.sections}
    polls = [i for i in e1.instructions if i.text == "BNZ found"]
    poll_cost = sum(e1.instructions[polls[0].addr - k].cycles for k in (0, 1, 2, 3))
    idle_end = at(e1, "BZ idle")
    idle = sum(i.cycles for i in e1.instructions[idle_end - 5 : idle_end + 1])
    se0wait_period, se0_after_in = se0_exit_counts(e1)
    s6_e1_fe = se0wait_period + se0_after_in
    e2_pop = e2.instructions[at(e2, "RCTL R0, MBOX_DATA")].cycles
    e2_turnaround_est = 7  # s.6 row 2: explicitly [estimated] branch + request write
    s6_e2_req = s6_e1_fe + s2["e2_poll"] + e2_pop + e2_turnaround_est
    e3_pop_addr = sec3["e3_setup"].start_addr
    if e3.instructions[e3_pop_addr].text != "RCTL R0, MBOX_DATA":
        raise AssertionError("e3_setup does not open with RCTL R0, MBOX_DATA")
    if e3.instructions[sec3["e3_setup"].end_addr].text != "WCTL UIO_DIR, R1":
        raise AssertionError("e3_setup does not end with WCTL UIO_DIR, R1")
    e3_pop = e3.instructions[e3_pop_addr].cycles
    e3_setup_after_pop = sum(
        i.cycles for i in e3.instructions[e3_pop_addr + 1 : sec3["e3_setup"].end_addr + 1]
    )
    pad_start = at(e3, "LDI R1, 0x02")
    pad_end = at(e3, "WAIT 44")
    preload = e3.instructions[pad_start + 1]
    if preload.text != "OUT UIO_OUT, R1" or preload.addr >= sec3["e3_setup"].end_addr:
        raise AssertionError("J is not preloaded onto UIO_OUT ahead of the UIO_DIR write")
    e3_pad = sum(i.cycles for i in e3.instructions[pad_start : pad_end + 1])
    e3_out_addr = next(
        i.addr for i in e3.instructions[sec3["e3_first_bit"].start_addr :]
        if i.text == "OUT UIO_OUT, R1"
    )
    e3_to_out = sum(
        i.cycles for i in e3.instructions[sec3["e3_first_bit"].start_addr : e3_out_addr + 1]
    )
    drive_on_edge = 1  # DR 0001 "Drive on edge": pad updates one cycle after OUT
    s6_counted_only = (
        s6_e1_fe + s2["e2_poll"] + e2_pop + s3["e3_poll"] + e3_pop
        + e3_setup_after_pop + e3_to_out + drive_on_edge
    )
    s2_event = 6 + s2["e2_event"] + s2["e2_init"]
    s6_e3_t = s6_e2_req + s3["e3_poll"] + e3_pop
    s6_e3_setup = s6_e3_t + e3_setup_after_pop
    s6_e3_out = s6_e3_setup + e3_to_out
    s6_first_k = s6_e3_out + drive_on_edge
    # s.6 latest case: the shortest SE0 a receiver must accept (670 ns, s.2.1),
    # where E2 is still busy with its 0xFF work when 0xFE is written.
    se0_min = 33.5
    ff_write = 15  # 0xFF written after SE0 begins (s.5.3 model: <= 14.23)
    ff_pop = 6 + 26 + 3 - 14  # s.5.4 L(next), gate estimated at 26
    e2_work = 29  # s.5.2 between-packet work, [estimated]
    s6_e2_free = -se0_min + ff_write + ff_pop + s2_event + e2_work
    s6_late_req = math.ceil(s6_e2_free + s2["e2_poll"] + e2_pop + e2_turnaround_est)
    s6_late_k = (
        s6_late_req + s3["e3_poll"] + e3_pop + e3_setup_after_pop + e3_to_out + drive_on_edge
    )
    rows = [
        ("E0 words", 7, len(e0.instructions)),
        ("E1 words", 97, len(e1.instructions)),
        ("E1 idle poll, one iteration", 6, idle),
        ("E1 start of packet -> first cell IN (e1_sop)", 17, s1["e1_sop"]),
        ("E1 cell A window (e1_cell_a_window)", 28, s1["e1_cell_a_window"]),
        ("E1 cell A, bit 1: window + e1_cell_a_one", 33, s1["e1_cell_a_window"] + s1["e1_cell_a_one"]),
        ("E1 cell B window (e1_cell_b_window)", 28, s1["e1_cell_b_window"]),
        ("E1 cell B, bit 1: window + e1_cell_b_one", 34, s1["e1_cell_b_window"] + s1["e1_cell_b_one"]),
        ("E1 change seen: found entry -> next cell IN (e1_found)", 20, s1["e1_found"]),
        ("E1 one poll (IN, AND, XOR, BNZ)", 4, poll_cost),
        ("E1 work in a bit-1 cell after the window (e1_cell_a_one)", 5, s1["e1_cell_a_one"]),
        ("E2 words", 37, len(e2.instructions)),
        ("E2 inbox poll, one iteration (e2_poll)", 3, s2["e2_poll"]),
        ("E2 ordinary bit (e2_bit)", 14, s2["e2_bit"]),
        ("E2 byte boundary (e2_bit - JMP + e2_byte_end)", 16, s2["e2_bit"] - 1 + s2["e2_byte_end"]),
        ("E2 stuffed bit (pop .. BNZ stuffed + e2_stuffed)", 14, stuffed_path(e2)),
        ("E2 reject poll, one iteration (e2_reject_poll)", 3, s2["e2_reject_poll"]),
        ("E2 reject, a discarded bit (e2_reject_bit)", 3, s2["e2_reject_bit"]),
        ("E2 event byte: pop .. BNZ event, JMP init, e2_init", 12, s2_event),
        ("E3 words", 32, len(e3.instructions)),
        ("E3 inbox poll, one iteration (e3_poll)", 3, s3["e3_poll"]),
        ("E3 request read -> first slot (e3_setup)", 69, s3["e3_setup"]),
        ("E3 first slot up to the OUT (e3_first_bit)", 4, s3["e3_first_bit"]),
        ("s.6 E1 se0wait poll, one iteration (IN, AND, BZ)", 3, se0wait_period),
        ("s.6 E1 SE0->J: detecting IN -> 0xFE write (AND..WCTL)", 4, se0_after_in),
        ("s.6 E1 SE0->J -> 0xFE written (se0wait + AND..WCTL)", 7, s6_e1_fe),
        ("s.6 E3 T -> UIO_DIR write (e3_setup - RCTL)", 68, e3_setup_after_pop),
        ("s.6 E3 pad inside e3_setup (LDI, OUT, WAIT 44)", 47, e3_pad),
        ("s.6 E3 e3_first_bit up to OUT UIO_OUT", 3, e3_to_out),
        ("s.6 counted terms only (excl. E2 <=7 est.) -> first K", 87, s6_counted_only),
        ("s.6 chain to E2 request written (incl. E2 <=7 est.)", 18, s6_e2_req),
        ("s.6 chain to E3 request read T (incl. E2 <=7 est.)", 22, s6_e3_t),
        ("s.6 chain to E3 e3_setup / UIO_DIR (incl. E2 <=7 est.)", 90, s6_e3_setup),
        ("s.6 chain to E3 OUT UIO_OUT (incl. E2 <=7 est.)", 93, s6_e3_out),
        ("s.6 first K, E2 idle at 0xFE (incl. E2 <=7 est., 47-cycle pad)", 94, s6_first_k),
        ("s.6 latest: E2 request written, 670 ns SE0 (est.)", 55, s6_late_req),
        ("s.6 latest: first K on the pads, 670 ns SE0 (est.)", 131, s6_late_k),
    ]
    for j in range(1, 8):
        rows.append((f"E1 change seen by poll {j}: cell IN -> next cell IN", 4 * j + 20, 4 * j + s1["e1_found"]))
    return rows


# ---------------------------------------------------------------------------
# Waveform
# ---------------------------------------------------------------------------
def waveform(packets, bit, offset, phase=0.0, dribble=0, stuff=None):
    """`line(t)` -> pin byte, the transitions a cell window has to catch (every
    J/K change after the start of packet, plus each SE0 onset), the mailbox
    bytes a correct line engine must produce for these packets, and the true
    start-of-packet times. `phase` delays the whole waveform, in cycles."""
    segs = [(0.0, PIN["J"])]
    edges = []
    se0_true = []
    expected = []
    sop_true = []
    t = 240.0 + phase
    for bits in packets:
        wire, _ = (stuff or usb_ls.usb_stuff_bits)(bits)
        states = usb_ls.nrzi_encode_ls(wire, "J")
        prev = "J"
        for i, st in enumerate(states):
            ts = t + i * bit + offset(i, len(states))
            if not i:
                sop_true.append(ts)
            if st != prev:
                if i:  # i == 0 is the start of packet, caught by the idle poll
                    edges.append(ts)
                segs.append((ts, PIN[st]))
                expected.append(0x00)
            else:
                expected.append(0x01)
            prev = st
        expected += [0x01] * dribble  # dribble: the last level held on into EOP
        t_se0 = t + (len(states) + dribble) * bit + offset(len(states), len(states))
        segs.append((t_se0, PIN["SE0"]))
        edges.append(t_se0)
        se0_true.append(t_se0)
        t_j = t_se0 + 2.0 * bit
        segs.append((t_j, PIN["J"]))
        expected += [0xFF, 0xFE]
        t = t_j + IDLE_BITS * bit
    starts = [s[0] for s in segs]

    def line(at_t):
        return segs[bisect.bisect_right(starts, at_t) - 1][1]

    return line, edges, se0_true, expected, sop_true


def offsets(pattern, amp):
    """Edge i is displaced by `offset(i, n)` cycles from its nominal time."""
    if pattern == "none":
        return lambda i, n: 0.0
    if pattern == "alt":
        return lambda i, n: 0.0 if i == 0 else (amp if i % 2 else -amp)
    cache = {}

    def off(i, n):
        if i not in cache:
            cache[i] = random.Random(f"{pattern}:{i}:{n}").uniform(-amp, amp)
        return cache[i]

    return off


# ---------------------------------------------------------------------------
# Part 2
# ---------------------------------------------------------------------------
POPPER = [isa.rctl(0, 0x1D), isa.encode("JMP", imm=0)]


def run_line_engine(e0_words, e1, line, expected, max_edges):
    """Returns (mailbox bytes seen, [(edge of the detecting IN, poll index)],
    [edges at which the SE0 byte was written], [edges at which the 0xFE
    SE0->J byte was written], [edges of each first cell IN after a start of
    packet])."""
    emu = isa.MultiEngineEmulator({0: e0_words, 1: e1.words, 2: POPPER})
    bnz = [i.addr for i in e1.instructions if i.text == "BNZ found"]
    found = e1.instructions[bnz[0]].word & 0xFF
    se0_wctl = at(e1, "LDI R0, 0xff") + 1  # the WCTL MBOX_DATA after it
    fe_wctl = at(e1, "LDI R0, 0xfe") + 1   # the WCTL MBOX_DATA after se0wait
    sop_jmp = at(e1, "WAIT 12") + 1  # e1_sop's JMP to the first cell IN
    got, hits, se0_at, fe_at, writes, first_in = [], [], [], [], [], []
    nxt, valid = None, 0  # after an edge `row.pcs` holds the address that executes NEXT
    while emu.edge < max_edges and len(got) < len(expected):
        e = emu.edge + 1
        emu.step(0, line(e - SETUP))
        cur, nxt = nxt, emu.row.pcs[1]
        v = emu.mbox_valid >> 2 & 1
        if v and not valid:
            got.append(emu.mbox_data[2])
            writes.append(e)
            if cur == se0_wctl:
                se0_at.append(e)
            elif cur == fe_wctl:
                fe_at.append(e)
        valid = v
        if cur == sop_jmp:
            first_in.append(e + 1)
        if cur in bnz and nxt == found:
            hits.append((e + 1 - 4, bnz.index(cur) % 7 + 1))
    return got, hits, se0_at, fe_at, writes, first_in


# ---------------------------------------------------------------------------
# Part 3: Engine 1 feeding Engine 2 (de-stuffing, CRC feed, mailbox drain)
# ---------------------------------------------------------------------------
def run_two_engines(e0_words, e1, e2, line, packets=1, max_edges=60000, e2_words=None):
    """Run E1 and E2 together until E2 has seen both event bytes of `packets`
    packets. Returns (one (exit, bytes E2 handed on, E2's CRC register) per
    packet, exit being "event" or "reject"; smallest number of cycles between
    E2's last read of a mailbox byte and E1's next write; negative means E1
    overwrote a byte Engine 2 was still using). `e2_words` replaces E2's
    program words, for a control."""
    emu = isa.MultiEngineEmulator({0: e0_words, 1: e1.words, 2: e2_words or e2.words, 3: POPPER})
    reads = {i.addr for i in e2.instructions if i.text == "RCTL R0, MBOX_DATA"}
    core = emu.engines[2]
    event_at = at(e2, "JMP init")
    reject_at = at(e2, "RCTL R0, MBOX_STATUS", 1)  # poll, reject
    results, got, rejected, events = [], [], False, 0
    last_read, slack, valid, nxt, seeded = None, None, 0, None, False
    for _ in range(max_edges):
        e = emu.edge + 1
        pre = emu.mbox_data[2]
        emu.step(0, line(e - SETUP))
        cur, nxt = nxt, emu.row.pcs[2]
        if not seeded and emu.eng_run_mask >> 2 & 1 and core.primed:
            # The sketch leaves P1 unconfigured: seed CRC-16/USB from outside.
            core.crc_poly, core.crc_wm1, core.crc_refl, core.crc_state = 0xA001, 15, 1, 0xFFFF
            seeded = True
        # A write into inbox 2 on this edge (the data register changes, or
        # the valid flag rises; an equal byte over an unread one is caught by
        # the byte comparison in the caller).
        v = emu.mbox_valid >> 2 & 1
        wrote = (v and not valid) or emu.mbox_data[2] != pre
        valid = v
        if wrote and last_read is not None:
            gap = e - last_read
            slack = gap if slack is None else min(slack, gap)
            last_read = None
        if cur in reads:
            last_read = e
        if emu.mbox_valid >> 3 & 1:
            got.append(emu.mbox_data[3])
            emu.mbox_valid &= ~(1 << 3)
        if cur == reject_at:
            rejected = True
        if cur == event_at:
            events += 1
            if events % 2:  # the 0xFF: the packet has ended
                results.append(("reject" if rejected else "event", got, core.crc_state))
                got, rejected = [], False
                core.crc_state = 0xFFFF  # per-packet seed, also from outside
            elif events == 2 * packets:
                break
    return results, slack


def expected_e2(bits):
    """Bytes (first received bit in bit 7, as the sketch's SHF LEFT leaves
    them) and the CRC-16 register after every de-stuffed bit, SYNC included."""
    out = [int("".join(str(b) for b in bits[k:k + 8]), 2) for k in range(0, len(bits) - 7, 8)]
    crc = 0xFFFF
    for b in bits:
        crc = (crc >> 1) ^ (0xA001 if (crc ^ b) & 1 else 0)
    return out, crc


def main():
    print("part 1: totals re-added from the assembler listing")
    progs = {p: asm.assemble_file(p) for p in (E0, E1, E2, E3)}
    bad = 0
    for name, stated, again in recount(progs):
        flag = "" if stated == again else "   MISMATCH"
        bad += stated != again
        print(f"  {name:<62} {stated:>4} {again:>4}{flag}")

    print("\npart 2: Engine 1 sketch in the ISA reference model (not the RTL)")
    e0_words, e1 = progs[E0].words, progs[E1]
    token = usb_ls.encode_token_bits(0x2D, 0x00, 0x0)
    setup_data = usb_ls.encode_data_bits(0xC3, bytes([0x80, 0x06, 0xFF, 0x01, 0x00, 0x00, 0x12, 0x00]))
    ones = usb_ls.encode_data_bits(0xC3, bytes([0xFF] * 8))
    zeros = usb_ls.encode_data_bits(0xC3, bytes(8))
    rng = random.Random(20261224)
    long_pkt = usb_ls.encode_data_bits(0x4B, bytes(rng.getrandbits(8) for _ in range(64)))
    cases = [
        ("SETUP token", [token]),
        ("DATA0, the 8-byte SETUP payload", [setup_data]),
        ("DATA0, 8 x 0xFF (a stuff bit every seventh bit)", [ones]),
        ("DATA0, 8 x 0x00 (a change every bit)", [zeros]),
        ("DATA1, 64 random bytes (about 560 wire bits)", [long_pkt]),
        ("SETUP token, then its DATA0 back to back", [token, setup_data]),
    ]

    se0wait_period, se0_after_in = se0_exit_counts(e1)

    def sweep(eps_list, patterns, amps, on_exact=None, report=False, phases=(0.0,)):
        good = total = 0
        for eps in eps_list:
            bit = NOMINAL_BIT * (1.0 + eps)
            for pattern in patterns:
                for amp in amps:
                    for (name, pkts), phase in itertools.product(cases, phases):
                        line, edges, se0_true, expected, sop_true = waveform(
                            pkts, bit, offsets(pattern, amp), phase)
                        got, hits, se0_at, fe_at, writes, first_in = run_line_engine(
                            e0_words, e1, line, expected, 20000)
                        total += 1
                        if got != expected:
                            if report:
                                print(f"  MISMATCH: {name}, clock offset {eps:+.3%}, "
                                      f"jitter pattern {pattern}, amplitude {amp} cycles, SOP phase {phase}")
                            continue
                        good += 1
                        if on_exact:
                            t_j_true = [t + 2.0 * bit for t in se0_true]
                            on_exact(hits, edges, se0_at, se0_true, fe_at, t_j_true, writes, first_in, sop_true)
        return good, total

    worst = {}

    def keep(key, value, low=False):
        cur = worst.get(key)
        worst[key] = value if cur is None else (min(cur, value) if low else max(cur, value))

    def observe(hits, edges, se0_at, se0_true, fe_at, t_j_true, writes, first_in, sop_true):
        for e, t in zip(first_in, sop_true):
            # E1's next IN is at (edge estimate) + 26: q = estimate - true edge.
            q = e - SETUP - 26 - t
            keep("start-of-packet q, low end (cycles)", q, low=True)
            keep("start-of-packet q, high end (cycles)", q)
        gaps = [b - a for a, b in zip(writes, writes[1:])]
        keep("gap between two mailbox writes (cycles)", min(gaps), low=True)
        keep("sum of two consecutive gaps (cycles)", min(a + b for a, b in zip(gaps, gaps[1:])), low=True)
        for k, (e, j) in enumerate(hits):
            after = e - SETUP - edges[k]
            keep("detecting IN after the true edge (cycles)", after)
            keep("edge-time estimate error (cycles)", abs(after - 2.0))
            keep("latest poll index used", j)
            keep("earliest poll index used", j, low=True)
        for e, t in zip(se0_at, se0_true):
            keep("SE0 report latency (cycles)", e - t)
        for e, t_j in zip(fe_at, t_j_true):
            keep("se0wait detecting IN after SE0->J (cycles)", (e - se0_after_in) - SETUP - t_j)
            keep("0xFE write after SE0->J, sample frame (cycles)", e - SETUP - t_j)

    ok_n, n = sweep((-0.015, 0.0, 0.015), ("none", "alt", 1, 2, 3), (0.0, 0.9, 1.775),
                    on_exact=observe, report=True, phases=SOP_PHASES)
    print(f"  in budget (clock offset -1.5 % .. +1.5 %, edge jitter 0 / 18 / 35 ns): "
          f"{ok_n}/{n} packets exact")
    for k, v in worst.items():
        print(f"  worst {k}: {v:.2f}")

    print("  past the budget: edge-jitter amplitude -> packets decoded exactly")
    for amp in (2.5, 3.55, 5.0, 6.0, 7.0, 8.0):
        good, total = sweep((-0.015, 0.0, 0.015), ("alt", 1, 2), (amp,))
        print(f"    {amp:>4.2f} cycles ({amp * 20.0:>3.0f} ns per edge): {good}/{total}")

    ctl_ok = ctl = 0
    for label, eps_list, pattern, amps in (
        ("clock offset +-8 % (beyond +-1.5 %)", (0.08, -0.08), "none", (0.0,)),
        ("edge jitter 160 ns per edge, alternating", (0.0,), "alt", (8.0,)),
    ):
        good, total = sweep(eps_list, (pattern,), amps)
        ctl += total
        ctl_ok += good
        print(f"  control: {label:<56} {good}/{total}")
    good, total = sweep((-0.05, 0.05), ("none",), (0.0,))
    print(f"  for information: clock offset +-5 % (beyond +-1.5 %, still decodes): {good}/{total}")
    print("\npart 3: Engines 1 and 2 together in the ISA reference model (not the RTL)")
    def exact(results, pkts):
        return (len(results) == len(pkts)
                and all(how == "event" and (got, crc) == expected_e2(bits)
                        for (how, got, crc), bits in zip(results, pkts)))

    good = total = 0
    slack = None
    for eps in (-0.015, 0.0, 0.015):
        for pattern in ("none", "alt", 1, 2, 3):
            for amp in (0.0, 0.9, 1.775):
                for (name, pkts), phase in itertools.product(cases, SOP_PHASES):
                    line = waveform(pkts, NOMINAL_BIT * (1.0 + eps), offsets(pattern, amp), phase)[0]
                    results, s = run_two_engines(e0_words, e1, progs[E2], line, len(pkts))
                    total += 1
                    good += exact(results, pkts)
                    if s is not None:
                        slack = s if slack is None else min(slack, s)
    print(f"  de-stuffed bytes and CRC register exact: {good}/{total}")
    print(f"  smallest E2 last read -> E1 next write (cycles): {slack}")
    drain_bad = good != total or slack is None or slack <= 0

    # Dribble (s.7.1.9.1): the last level is held one bit time past the last
    # data bit of every packet. E2 must leave each by the `event` exit with the
    # same bytes. The sketch has no CRC gate, so its CRC register must have
    # moved. Added: two payloads whose stuffed wire ends in five 1s, the longest
    # a stuffer allows, so that one dribble bit makes six; and each of them
    # followed by a second packet, which P2's count and the bit count must not
    # reach.
    def trailing_ones(bits):
        wire = usb_ls.usb_stuff_bits(bits)[0]
        return len(wire) - len("".join(map(str, wire)).rstrip("1"))

    drib_rng = random.Random(858)
    long_tail = []
    while len(long_tail) < 2:
        bits = usb_ls.encode_data_bits(0xC3, bytes(drib_rng.getrandbits(8) for _ in range(8)))
        if trailing_ones(bits) == 5:
            long_tail.append((f"DATA0 ending in five 1s, #{len(long_tail) + 1}", [bits]))
    pairs = [(f"{name}, then a second DATA0", pkts + [setup_data]) for name, pkts in long_tail]
    same = moved = total_d = with_d = 0
    for eps in (-0.015, 0.0, 0.015):
        for pattern in ("none", "alt", 1, 2, 3):
            for amp in (0.0, 0.9, 1.775):
                for (name, pkts), d in itertools.product(cases + long_tail + pairs, range(2)):
                    line = waveform(pkts, NOMINAL_BIT * (1.0 + eps), offsets(pattern, amp),
                                    dribble=d)[0]
                    results, s = run_two_engines(e0_words, e1, progs[E2], line, len(pkts))
                    total_d += 1
                    complete = len(results) == len(pkts)
                    same += complete and all(how == "event" and got == expected_e2(bits)[0]
                                             for (how, got, _), bits in zip(results, pkts))
                    if d:
                        with_d += 1
                        moved += complete and all(crc != expected_e2(bits)[1]
                                                  for (_, _, crc), bits in zip(results, pkts))
                    if s is not None:
                        slack = min(slack, s) if slack is not None else s
    print(f"  dribble 0..1 bit times: event exit and bytes exact {same}/{total_d}, "
          f"ungated CRC register moved {moved}/{with_d}")
    print(f"  smallest drain margin including the dribble runs (cycles): {slack}")
    drain_bad = drain_bad or same != total_d or moved != with_d or slack is None or slack <= 0

    # Control: a real stuff error (the first stuffed 0 sent as a 1, mid-packet)
    # must be rejected, and the good packet behind it accepted.
    def broken_stuffer(bits):
        wire, positions = usb_ls.usb_stuff_bits(bits)
        wire = list(wire)
        k = next((k for k in range(6, len(wire)) if wire[k - 6:k] == [1] * 6), None)
        if k is not None:  # the token has no stuffed bit and stays good
            wire[k] = 1
        return wire, positions

    line = waveform([ones, token], NOMINAL_BIT, offsets("none", 0.0), stuff=broken_stuffer)[0]
    results = run_two_engines(e0_words, e1, progs[E2], line, 2)[0]
    print(f"  control: stuffed 0 sent as 1 mid-packet, then a token -> E2 exits: "
          f"{[r[0] for r in results]}")
    drain_bad = drain_bad or not (
        [r[0] for r in results] == ["reject", "event"] and exact(results[1:], [token]))

    # Control: a second held bit after five 1s is a seventh 1, past what
    # dribble can add, and must be rejected.
    rejected_7 = 0
    for name, pkts in long_tail:
        line = waveform(pkts, NOMINAL_BIT, offsets("none", 0.0), dribble=2)[0]
        results = run_two_engines(e0_words, e1, progs[E2], line, 1)[0]
        rejected_7 += [r[0] for r in results] == ["reject"]
    print(f"  control: five 1s + 2 held bits (a seventh 1) -> rejected {rejected_7}/{len(long_tail)}")
    drain_bad = drain_bad or rejected_7 != len(long_tail)

    # Control: without the per-packet reset (`event` jumps to `poll`, not
    # `init`) a second packet behind a dribbled one must come out wrong.
    e2 = progs[E2]
    no_reset = list(e2.words)
    no_reset[at(e2, "JMP init")] = isa.encode("JMP", imm=at(e2, "RCTL R0, MBOX_STATUS"))
    broken = 0
    for name, pkts in pairs:
        line = waveform(pkts, NOMINAL_BIT, offsets("none", 0.0), dribble=1)[0]
        results = run_two_engines(e0_words, e1, e2, line, 2, e2_words=no_reset)[0]
        broken += not (len(results) == 2 and results[1][1] == expected_e2(pkts[1])[0])
    print(f"  control: no per-packet reset, 1 dribble bit -> second packet wrong {broken}/{len(pairs)}")
    drain_bad = drain_bad or broken != len(pairs)
    se0_exit_bad = (
        worst.get("se0wait detecting IN after SE0->J (cycles)", 99.0) > se0wait_period
        or worst.get("0xFE write after SE0->J, sample frame (cycles)", 99.0)
        > se0wait_period + se0_after_in
    )
    if se0_exit_bad:
        print("part 2: se0wait -> 0xFE write exceeded the s.6 <= 7 bound")
    if drain_bad:
        print("part 3: Engine 2 lost, altered or mis-stuffed a bit")
    if bad:
        print("part 1: a stated total disagrees with the listing")
    if ok_n != n:
        print("part 2: an in-budget packet did not decode exactly")
    if ctl_ok == ctl:
        print("part 2: no control failed; this check cannot tell a working schedule from a broken one")
    return 1 if (bad or se0_exit_bad or drain_bad or ok_n != n or ctl_ok == ctl) else 0


if __name__ == "__main__":
    sys.exit(main())
