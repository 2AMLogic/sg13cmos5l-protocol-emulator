#!/usr/bin/env python3
"""Host-side cycle-accurate self-test for `gen_can_peer.py` (issue #885).

Stdlib only (no pytest, no simulator): `python3 firmware/tools/test_gen_can_peer.py`,
listed in `scripts/lint-manifest.txt`.

Executes the generated `can_peer.asm` and `can_sender.asm` images on the
independent ISA golden model (`verification/reference_models/isa.py`,
`Machine`) connected to a scripted or two-node wired-AND CAN bus on DR 0030's
bus-row pins (`CAN_TXD = uio[5]` = W1, `CAN_RXD = uio[6]` = W2) and grades
every transmitted request and reply waveform with the independent CAN 2.0A
reference model (`verification/reference_models/can_2a.py`, `CanReceiver`).
"""

from __future__ import annotations

import sys
from functools import cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "verification"))

import asm  # noqa: E402
import gen_can_peer as gen  # noqa: E402
from reference_models.can_2a import CanReceiver, crc15_shift, encode_frame, frame_bits  # noqa: E402
from reference_models.isa import Machine  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402

BIT = gen.BIT
SP = gen.SP
CLK_NS = 20
TX_BIT = 5   # W1 = uio[5]
RX_BIT = 6   # W2 = uio[6]
TX_MASK = 1 << TX_BIT
RX_MASK = 1 << RX_BIT

FAILURES: list[str] = []


@cache
def peer_program(
    crc_poly: int = gen.CRC_POLY,
    reply_delta: int = 1,
    bit_cycles: int = BIT,
):
    text = gen.generate_peer(
        crc_poly=crc_poly,
        reply_delta=reply_delta,
        bit_cycles=bit_cycles,
    )
    return text, asm.assemble_text(text, "can_peer.asm").words


@cache
def sender_program(crc_poly: int = gen.CRC_POLY):
    text = gen.generate_sender(crc_poly=crc_poly)
    return text, asm.assemble_text(text, "can_sender.asm").words


def check(name: str, fn) -> None:
    try:
        fn()
    except AssertionError as err:
        FAILURES.append(name)
        print(f"FAIL {name}: {err}")
    else:
        print(f"ok   {name}")


def node_txd(row) -> int:
    """Level contributed to the CAN bus by one node's W1 (`uio[5]`): recessive
    HIGH when released (`uio_oe[5] == 0`), else `uio_out[5]`."""
    if (row.uio_oe >> TX_BIT) & 1:
        return (row.uio_out >> TX_BIT) & 1
    return 1


def txd_to_signal(levels: list[int], i0: int = 0, i1: int | None = None) -> Signal:
    end = len(levels) if i1 is None else i1
    sig = Signal(levels[i0], name="can-wire")
    for idx in range(i0 + 1, end):
        if levels[idx] != levels[idx - 1]:
            sig.add((idx - i0) * CLK_NS, levels[idx])
    return sig


def corrupt_first_stuff_bit(wire: list[int]) -> list[int]:
    run, last, out = 0, None, list(wire)
    for idx, bit in enumerate(wire):
        if run == 5:
            out[idx] = last
            return out
        run = run + 1 if bit == last else 1
        last = bit
    raise AssertionError("frame had no stuff bit to corrupt")


class SingleNodeRunner:
    """Step one `Machine` on the DR 0030 CAN wires against a scripted bus."""

    DEFER = 4  # 80 ns transceiver loop delay

    def __init__(self, words: list[int]):
        self.m = Machine(words)
        self.txd: list[int] = []
        self.uio_oe: list[int] = []
        self.uo_out: list[int] = []
        self.bus_lvl: list[int] = []

    def run(self, total_cycles: int, ext_bus_fn=None) -> None:
        self.m.step(ui_in=0, uio_in=TX_MASK | RX_MASK)  # fetch prime edge
        uio_in = TX_MASK | RX_MASK
        for cyc in range(total_cycles):
            row = self.m.step(ui_in=0, uio_in=uio_in)
            t_lvl = node_txd(row)
            self.txd.append(t_lvl)
            self.uio_oe.append(row.uio_oe)
            self.uo_out.append(row.uo_out)
            own_delayed = self.txd[cyc - self.DEFER] if cyc >= self.DEFER else 1
            ext = 1 if ext_bus_fn is None else ext_bus_fn(cyc, t_lvl)
            b_lvl = own_delayed & ext
            self.bus_lvl.append(b_lvl)
            uio_in = (t_lvl << TX_BIT) | (b_lvl << RX_BIT)


def decode_node_tx_frames(txd: list[int], upto: int | None = None):
    """Decode every transmitted frame on one node's own `txd` trace with
    `CanReceiver`, skipping standalone 1-bit (`BIT`-cycle) dominant ACK pulses
    the node drives on incoming frames."""
    limit = len(txd) if upto is None else min(len(txd), upto)
    frames = []
    violations = []
    rec = CanReceiver(BIT * CLK_NS)
    i = 1
    while i < limit:
        if txd[i - 1] == 1 and txd[i] == 0:
            probe_end = min(limit, i + 8 * BIT)
            if probe_end >= i + 7 * BIT and all(x == 1 for x in txd[i + BIT + 4 : probe_end]):
                i += 2 * BIT
                continue
            w0 = max(0, i - 2)
            w1 = min(limit, i + 56 * BIT)
            if w1 - i < 42 * BIT:
                break  # trailing partial frame cut by test window end
            res = rec.decode(txd_to_signal(txd, w0, w1), 0.0, (w1 - w0) * CLK_NS)
            frames.extend(res.frames)
            violations.extend(res.violations)
            if res.frames:
                i = w0 + int(res.frames[-1].t_end // CLK_NS)
            else:
                i = w1
        else:
            i += 1
    return frames, violations
def pulses(uo_trace: list[int], bit: int) -> list[int]:
    return [
        i
        for i, v in enumerate(uo_trace)
        if ((v >> bit) & 1) and (i == 0 or not ((uo_trace[i - 1] >> bit) & 1))
    ]


# ======================================================================
# Tests
# ======================================================================
def test_assembles_within_budget():
    peer_txt, peer_words = peer_program()
    sender_txt, sender_words = sender_program()
    assert len(peer_words) <= gen.SCRATCH_BASE, (
        f"can_peer {len(peer_words)} words overlaps SRAM scratch >= 0x{gen.SCRATCH_BASE:02X}"
    )
    assert len(sender_words) <= gen.SCRATCH_BASE, (
        f"can_sender {len(sender_words)} words overlaps SRAM scratch >= 0x{gen.SCRATCH_BASE:02X}"
    )
    assert len(peer_words) <= 256 and len(sender_words) <= 256
    for name, txt in (("can_peer", peer_txt), ("can_sender", sender_txt)):
        assert f"; BIT-PERIOD-CYCLES {BIT}" in txt, f"{name}: missing BIT-PERIOD-CYCLES"
        assert f".cyclesec {name}_tx_bit" in txt, f"{name}: missing tx .cyclesec"
        assert f".cyclesec {name}_rx_bit" in txt, f"{name}: missing rx .cyclesec"


def test_peer_passive_silence():
    _, peer_words = peer_program()
    runner = SingleNodeRunner(peer_words)
    runner.run(12_000)
    assert all(oe in (0x00, TX_MASK) for oe in runner.uio_oe), set(runner.uio_oe)
    assert all(lvl == 1 for lvl in runner.txd), "can_peer drove dominant with no traffic"


def test_peer_exact_bit_grid_and_crc_leading_zeros():
    """Verify exact 400-cycle bit windows even when the reply CRC-15 has
    leading zeros in state[14] or state[7] (which broke can_2a's rev8 if
    payload changed)."""
    # Pick payload bytes whose reply CRCs have state[14]==0 and state[7]==0
    chosen = None
    for v in range(256):
        rep_val = (v + 1) & 0xFF
        crc = crc15_shift(frame_bits(gen.REP_ID, bytes([rep_val])))
        if ((crc >> 14) & 1) == 0 and ((crc >> 7) & 1) == 0:
            chosen = v
            break
    assert chosen is not None

    _, peer_words = peer_program()
    req_wire, req_tail = encode_frame(gen.REQ_ID, bytes([chosen]))
    req_bits = req_wire + req_tail
    req_start = 14 * BIT  # after 12-bit startup idle wait

    rep_wire, rep_tail = encode_frame(gen.REP_ID, bytes([(chosen + 1) & 0xFF]))
    rep_sof_seen: int | None = None

    def ext_bus(cyc: int, peer_txd: int) -> int:
        nonlocal rep_sof_seen
        lvl = 1
        if req_start <= cyc < req_start + len(req_bits) * BIT:
            lvl &= req_bits[(cyc - req_start) // BIT]
        # Detect peer reply SOF after request finishes
        if (
            rep_sof_seen is None
            and cyc > req_start + (len(req_bits) + 2) * BIT
            and peer_txd == 0
        ):
            rep_sof_seen = cyc
        if rep_sof_seen is not None:
            ack_start = rep_sof_seen + (len(rep_wire) + 1) * BIT
            if ack_start + 4 <= cyc < ack_start + BIT - 4:
                lvl = 0
        return lvl

    runner = SingleNodeRunner(peer_words)
    runner.run(req_start + 130 * BIT, ext_bus)

    # Check peer's dominant ACK in request's ACK slot
    req_ack_slot = runner.txd[
        req_start + (len(req_wire) + 1) * BIT : req_start + (len(req_wire) + 2) * BIT
    ]
    assert req_ack_slot.count(0) >= BIT - 20, (
        f"expected full-bit dominant ACK pulse, got {req_ack_slot.count(0)} cycles"
    )
    assert rep_sof_seen is not None, "peer never started reply frame"

    # Check EVERY single bit window of peer's TXD is exact 400 cycles!
    for k, want in enumerate(rep_wire + rep_tail):
        win = runner.txd[rep_sof_seen + k * BIT : rep_sof_seen + (k + 1) * BIT]
        assert win == [want] * BIT, (
            f"reply bit {k}: expected {[want]}*{BIT}, got {win[:8]}..{win[-8:]}"
        )

    # Independent CanReceiver decode
    sig = txd_to_signal(runner.txd, rep_sof_seen - 2 * BIT)
    dec = CanReceiver(BIT * CLK_NS).decode(sig, 0.0, 1e12)
    assert not dec.violations, dec.violations
    assert len(dec.frames) == 1
    fr = dec.frames[0]
    assert (fr.can_id, fr.dlc, fr.data, fr.crc_ok) == (
        gen.REP_ID,
        1,
        [(chosen + 1) & 0xFF],
        True,
    ), fr


def test_peer_mid_frame_start_and_bad_frame_recovery():
    """Start peer mid-frame, then send bad-CRC, stuff-error, dominant-delimiter,
    and valid frames (including 0xFF -> 0x00 wraparound)."""
    _, peer_words = peer_program()

    mid_w, mid_t = encode_frame(gen.REQ_ID, bytes([0x11]))
    mid_bits = (mid_w + mid_t)[15:]  # peer starts 15 bits into an ongoing frame!

    bad_crc_w, bad_crc_t = encode_frame(gen.REQ_ID, bytes([0x22]))
    bad_crc_w = list(bad_crc_w)
    bad_crc_w[-1] ^= 1

    bad_stf_w, bad_stf_t = encode_frame(gen.REQ_ID, bytes([0x00]))
    bad_stf_w = corrupt_first_stuff_bit(bad_stf_w)

    bad_dlm_w, bad_dlm_t = encode_frame(gen.REQ_ID, bytes([0x33]))
    bad_dlm_t = [0] + list(bad_dlm_t[1:])  # dominant CRC delimiter = form error!

    ok1_w, ok1_t = encode_frame(gen.REQ_ID, bytes([0x5A]))
    ok2_w, ok2_t = encode_frame(gen.REQ_ID, bytes([0xFF]))

    # Schedule frames on the bus with idle gaps and reply slots for ok1/ok2
    schedule: list[tuple[str, int, list[int], int]] = []
    cur = 10  # mid-frame is ALREADY active at cycle 10!
    for label, bits, expect_reply in (
        ("mid", mid_bits, False),
        ("bad_crc", bad_crc_w + bad_crc_t, False),
        ("bad_stuff", bad_stf_w + bad_stf_t, False),
        ("bad_delim", bad_dlm_w + bad_dlm_t, False),
        ("ok_5a", ok1_w + ok1_t, True),
        ("ok_ff", ok2_w + ok2_t, True),
    ):
        schedule.append((label, cur, bits, len(bits)))
        cur += len(bits) * BIT + (75 * BIT if expect_reply else 16 * BIT)

    reply_sofs: list[int] = []
    active_rep_ack: tuple[int, int] | None = None

    def ext_bus(cyc: int, peer_txd: int) -> int:
        nonlocal active_rep_ack
        lvl = 1
        in_req = False
        for _lbl, start, bits, nbits in schedule:
            if start <= cyc < start + nbits * BIT:
                lvl &= bits[(cyc - start) // BIT]
                in_req = True
        if not in_req and peer_txd == 0:
            if not reply_sofs or cyc > reply_sofs[-1] + 65 * BIT:
                reply_sofs.append(cyc)
                # Look up which valid reply this is to schedule bench ACK
                rep_val = 0x5B if len(reply_sofs) == 1 else 0x00
                rw, _ = encode_frame(gen.REP_ID, bytes([rep_val]))
                a0 = cyc + (len(rw) + 1) * BIT
                active_rep_ack = (a0 + 4, a0 + BIT - 4)
        if active_rep_ack and active_rep_ack[0] <= cyc < active_rep_ack[1]:
            lvl = 0
        return lvl

    runner = SingleNodeRunner(peer_words)
    runner.run(cur + 10 * BIT, ext_bus)

    # None of the 4 rejected frames may have ANY dominant TXD from the peer!
    ok1_start = next(s for lbl, s, _, _ in schedule if lbl == "ok_5a")
    assert all(x == 1 for x in runner.txd[:ok1_start]), (
        "peer drove dominant during mid-start, bad-CRC, stuff-error, or bad-delimiter frame!"
    )

    # Verify peer drove dominant ACK in ok_5a and ok_ff ACK slots, and decode peer replies!
    for req_lbl, req_val in (("ok_5a", 0x5A), ("ok_ff", 0xFF)):
        r_start = next(s for lbl, s, _, _ in schedule if lbl == req_lbl)
        rw, _ = encode_frame(gen.REQ_ID, bytes([req_val]))
        ack_win = runner.txd[r_start + (len(rw) + 1) * BIT : r_start + (len(rw) + 2) * BIT]
        assert ack_win.count(0) >= BIT - 25, (req_lbl, ack_win.count(0))

    rep_frames, rep_vios = decode_node_tx_frames(runner.txd)
    assert not rep_vios, rep_vios
    got = [(f.can_id, f.dlc, f.data, f.crc_ok) for f in rep_frames]
    assert got == [
        (gen.REP_ID, 1, [0x5B], True),
        (gen.REP_ID, 1, [0x00], True),
    ], got


def test_two_machines_conversation_and_mid_traffic_start():
    """Run `can_sender` and `can_peer` together on two `Machine` instances
    sharing a wired-AND CAN bus, with `can_peer` booting mid-frame during
    `can_sender`'s first request!"""
    _, sender_words = sender_program()
    _, peer_words = peer_program()

    m_s = Machine(sender_words)
    m_p = Machine(peer_words)
    m_s.step(ui_in=0, uio_in=TX_MASK | RX_MASK)
    peer_boot_cyc = 18 * BIT  # right in the middle of sender's first frame!
    peer_started = False

    s_txd_hist: list[int] = []
    p_txd_hist: list[int] = []
    s_uo_hist: list[int] = []
    bus_hist: list[int] = []

    s_uio_in = TX_MASK | RX_MASK
    p_uio_in = TX_MASK | RX_MASK

    total = 560 * BIT
    for cyc in range(total):
        rs = m_s.step(ui_in=0, uio_in=s_uio_in)
        assert rs.uio_oe in (0x00, TX_MASK), f"sender bad uio_oe=0x{rs.uio_oe:02X}"
        st = node_txd(rs)
        s_txd_hist.append(st)
        s_uo_hist.append(rs.uo_out)

        if cyc == peer_boot_cyc:
            m_p.step(ui_in=0, uio_in=TX_MASK | RX_MASK)
            peer_started = True
            pt = 1
        elif peer_started:
            rp = m_p.step(ui_in=0, uio_in=p_uio_in)
            assert rp.uio_oe in (0x00, TX_MASK), f"peer bad uio_oe=0x{rp.uio_oe:02X}"
            assert rp.uo_out == 0x00, f"peer must not drive uo_out: 0x{rp.uo_out:02X}"
            pt = node_txd(rp)
        else:
            pt = 1
        p_txd_hist.append(pt)

        s_del = s_txd_hist[cyc - 4] if cyc >= 4 else 1
        p_del = p_txd_hist[cyc - 4] if cyc >= 4 else 1
        bus = s_del & p_del
        bus_hist.append(bus)
        s_uio_in = (st << TX_BIT) | (bus << RX_BIT)
        p_uio_in = (pt << TX_BIT) | (bus << RX_BIT)

    # Confirm peer booted while sender's first frame was actively on the bus
    assert 0 in s_txd_hist[peer_boot_cyc - 3 * BIT : peer_boot_cyc + 3 * BIT], (
        "peer did not boot mid-frame"
    )

    good = pulses(s_uo_hist, 1)
    fail = pulses(s_uo_hist, 0)
    assert len(fail) == 1, f"expected 1 unACKed mid-boot fail pulse, got {len(fail)}"
    assert len(good) >= 4, f"expected >= 4 completed exchanges, got {len(good)}"

    # Decode each node's own TXD frames up to the last completed exchange
    cutoff = good[-1] + 2 * BIT
    s_frames, s_vios = decode_node_tx_frames(s_txd_hist, cutoff)
    p_frames, p_vios = decode_node_tx_frames(p_txd_hist, cutoff)
    assert not s_vios, s_vios
    assert not p_vios, p_vios

    v0 = gen.FIRST_VALUE
    n_ex = len(p_frames)
    assert n_ex == len(good), (n_ex, len(good))
    # First frame sent by sender went unACKed (peer booted mid-frame), so v0 was retried!
    want_sent = [v0] + [(v0 + k) & 0xFF for k in range(n_ex)]
    got_sent = [f.data[0] for f in s_frames]
    got_rep = [f.data[0] for f in p_frames]
    want_rep = [(v0 + k + 1) & 0xFF for k in range(n_ex)]
    assert all(f.can_id == gen.REQ_ID and f.dlc == 1 and f.crc_ok for f in s_frames)
    assert all(f.can_id == gen.REP_ID and f.dlc == 1 and f.crc_ok for f in p_frames)
    assert got_sent == want_sent, (got_sent, want_sent)
    assert got_rep == want_rep, (got_rep, want_rep)


def test_sender_timeout_and_bad_reply_recovery():
    """Verify `can_sender` recovers cleanly (pulsing `uo_out[0]` and retrying
    the same byte `v`) after: (1) ACKed request with NO reply (timeout),
    (2) reply with bad CRC, (3) reply with wrong value (`v` instead of `v + 1`),
    then advances to `v + 1` after a valid reply!"""
    _, sender_words = sender_program()
    scenarios = ["timeout", "bad_crc", "wrong_val", "good", "good"]
    tx_idx = 0
    bus_idle_cycs = 20 * BIT
    prev_txd = 1
    scheduled_bits: dict[int, int] = {}

    v0 = gen.FIRST_VALUE
    req_w0, _ = encode_frame(gen.REQ_ID, bytes([v0]))
    req_w1, _ = encode_frame(gen.REQ_ID, bytes([(v0 + 1) & 0xFF]))

    def ext_bus(cyc: int, sender_txd: int) -> int:
        nonlocal tx_idx, bus_idle_cycs, prev_txd
        ext_now = scheduled_bits.get(cyc, 1)
        # A new request SOF always follows >= 10 recessive bit times on the shared bus
        if (
            tx_idx < len(scenarios)
            and bus_idle_cycs >= 10 * BIT
            and prev_txd == 1
            and sender_txd == 0
            and cyc > 10 * BIT
        ):
            kind = scenarios[tx_idx]
            cur_val = (v0 + 1) & 0xFF if tx_idx >= 4 else v0
            rw = req_w1 if tx_idx >= 4 else req_w0
            ack0 = cyc + (len(rw) + 1) * BIT
            for c in range(ack0 + 4, ack0 + BIT - 4):
                scheduled_bits[c] = 0
            rep_start = ack0 + 12 * BIT
            if kind in ("bad_crc", "wrong_val", "good"):
                rbyte = cur_val if kind == "wrong_val" else ((cur_val + 1) & 0xFF)
                rep_w, rep_t = encode_frame(gen.REP_ID, bytes([rbyte]))
                rep_w = list(rep_w)
                if kind == "bad_crc":
                    rep_w[-1] ^= 1
                full = rep_w + rep_t
                for k, b in enumerate(full):
                    if b == 0:
                        for c in range(rep_start + k * BIT, rep_start + (k + 1) * BIT):
                            scheduled_bits[c] = 0
            tx_idx += 1
            ext_now = scheduled_bits.get(cyc, 1)
        bus_now = sender_txd & ext_now
        bus_idle_cycs = bus_idle_cycs + 1 if bus_now == 1 else 0
        prev_txd = sender_txd
        return ext_now

    runner = SingleNodeRunner(sender_words)
    runner.run(620 * BIT, ext_bus)

    good = pulses(runner.uo_out, 1)
    assert len(good) == 2, f"expected 2 good pulses, got {len(good)}"
    cutoff = good[-1] + 5
    fail = [p for p in pulses(runner.uo_out, 0) if p < cutoff]
    assert len(fail) == 3, f"expected 3 fail pulses (timeout, bad_crc, wrong_val), got {len(fail)}"

    s_frames, s_vios = decode_node_tx_frames(runner.txd, cutoff)
    assert not s_vios, s_vios
    sent_vals = [f.data[0] for f in s_frames]
    assert sent_vals == [v0, v0, v0, v0, (v0 + 1) & 0xFF], sent_vals


def test_negative_control_variants():
    """Verify the three broken peer variants generated by `gen_can_peer.py`:
    wrong CRC polynomial (`0x4598`), wrong reply delta (`0` echo), and
    stretched bit period (`480` cycles = +20%)."""
    _, good = peer_program()
    _, bad_crc = peer_program(crc_poly=0x4598)
    _, bad_echo = peer_program(reply_delta=0)
    _, bad_slow = peer_program(bit_cycles=480)

    assert len(bad_crc) == len(good) and bad_crc != good
    assert len(bad_echo) == len(good) and bad_echo != good
    assert bad_slow != good

    req_w, req_t = encode_frame(gen.REQ_ID, bytes([0x5A]))
    req_bits = req_w + req_t
    req_start = 16 * BIT

    def run_peer_once(words: list[int], total_bits: int = 150) -> SingleNodeRunner:
        r = SingleNodeRunner(words)
        r.run(
            total_bits * BIT,
            lambda cyc, _txd: (
                req_bits[(cyc - req_start) // BIT]
                if req_start <= cyc < req_start + len(req_bits) * BIT
                else 1
            ),
        )
        return r

    # 1. Bad-CRC peer never ACKs and sends no reply to a valid request
    r_crc = run_peer_once(bad_crc)
    assert all(x == 1 for x in r_crc.txd), "bad-CRC peer ACKed or replied to valid request"

    # 2. Echo peer replies with 0x5A instead of 0x5B
    r_echo = run_peer_once(bad_echo)
    dec_echo = CanReceiver(BIT * CLK_NS).decode(
        txd_to_signal(r_echo.txd, req_start + len(req_bits) * BIT), 0.0, 1e12
    )
    assert not dec_echo.violations and len(dec_echo.frames) == 1
    assert dec_echo.frames[0].data == [0x5A]  # rejected by v + 1 check!

    # 3. Stretched-timing peer (480 cycles/bit) fails CanReceiver timing check!
    req_start_slow = 16 * 480
    r_slow = SingleNodeRunner(bad_slow)
    r_slow.run(
        180 * BIT,
        lambda cyc, _txd: (
            req_bits[(cyc - req_start_slow) // BIT]
            if req_start_slow <= cyc < req_start_slow + len(req_bits) * BIT
            else 1
        ),
    )
    # Wait: a 480-cycle peer also fails to receive a 400-cycle request OR if fed at 480,
    # its reply fails the 400-cycle CanReceiver timing check! Feed it a 480-cycle request
    # so it emits its 480-cycle reply, then grade its reply with the 400-cycle CanReceiver!
    r_slow2 = SingleNodeRunner(bad_slow)
    r_slow2.run(
        180 * 480,
        lambda cyc, _txd: (
            req_bits[(cyc - req_start_slow) // 480]
            if req_start_slow <= cyc < req_start_slow + len(req_bits) * 480
            else 1
        ),
    )
    dec_slow = CanReceiver(BIT * CLK_NS).decode(
        txd_to_signal(r_slow2.txd, req_start_slow + len(req_bits) * 480), 0.0, 1e12
    )
    assert any(v.kind == "bit-timing" for v in dec_slow.violations), dec_slow.violations


def main() -> int:
    check("programs assemble within SRAM & 256-word budget", test_assembles_within_budget)
    check("peer passive silence on idle bus", test_peer_passive_silence)
    check("peer exact 400-cycle bit grid & leading-zero CRC", test_peer_exact_bit_grid_and_crc_leading_zeros)
    check("peer mid-frame start & bad-frame recovery", test_peer_mid_frame_start_and_bad_frame_recovery)
    check("two-Machine sender <-> peer conversation", test_two_machines_conversation_and_mid_traffic_start)
    check("sender timeout & bad-reply recovery", test_sender_timeout_and_bad_reply_recovery)
    check("broken peer negative controls", test_negative_control_variants)
    if FAILURES:
        print(f"{len(FAILURES)} failure(s)")
        return 1
    print("all passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
