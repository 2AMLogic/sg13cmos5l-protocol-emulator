"""Frozen rules-based protocol classifier host model (issue #867, epic #862).

Implements the exact decision tree and 50 MHz (`20 ns` period) cycle-accurate
sampling/execution timing of `firmware/asm/classify_rules.asm` (`236` words,
`<= 255`-word single-image `mkflash.py` budget, passive `uio[7:4]` inputs only).

Input isolation & contest-integrity contract
--------------------------------------------
* `classify(waveform) -> (answer, commit_ns)` and `RulesClassifier.classify`
  inspect ONLY `waveform.wires` and `waveform.duration_ns`.
* Thresholds were chosen solely on `--split train` (`3,600` traces) and frozen
  prior to any evaluation on `--split test`.
* Unrecognized, ambiguous, noisy, idle, or timed-out traffic outputs
  `"unknown"` (`0xC0`) rather than guessing a protocol; `(None, None)` is
  returned only when `waveform.duration_ns` ends before the firmware reaches
  `WCTL MBOX_DATA, R0`.

Standard library + `classifier.{answers,traces}` only (no `isa`, `asm`, or RTL
imports).
"""

from __future__ import annotations

from typing import Optional

from classifier import answers, traces

#: Nominal core clock period (20 ns = 50 MHz, target-spec row 4).
CLK_PERIOD_NS = 20

#: Frozen program-memory layout constants matching `classify_rules.asm`.
PROGRAM_WORDS = 236           # 0x00..0xEB (leaves 0xEC..0xFE scratch, 0xFF free for CRC-16)
BUF_FIRST = 0xEC              # First edge timestamp slot (lead-in before Edge 0)
BUF_PULSE1 = 0xED             # First inter-edge pulse slot (Edge 0 -> Edge 1)
BUF_TIGHTEN = 0xF4            # Tighten watch timeout after 8th edge (0xEC + 8 = 0xF4)
BUF_LIMIT = 0xFE              # Sentinel slot (MAX_EDGES = 0xFE - 0xEC = 18 edges, 17 pulses)
MIN_EDGES = 8                 # Minimum confirmed edges required ((n_edges & 0xF8) != 0)

#: Stage-1 polling & timeout constants.
IDLE_TIMEOUT_WRAPS = 0x7F     # Initial watch budget (~3.58 ms across 127 wraps of 128 polls)
BURST_TIMEOUT_WRAPS = 0x03    # Post-8th-edge burst-end timeout (~84.5 us)
POLL_STEP = 0x02              # R1 increment per 11-cycle (220 ns) poll iteration
POST_EDGE_R1_INIT = 0x02      # Initial R1 after edge storage (compensates fixed deadtime)
POLL_PERIOD_CYCLES = 11       # Exact cycle period of `poll_loop` when R1 != 0
CONFIRM_OFFSET_CYCLES = 4     # 4 cycles = 80 ns two-sample glitch-rejection delay

#: Stage-2 frozen `fp7` logarithmic pulse-width & protocol thresholds.
MULTIWIRE_MAX_OR_FP7_MASK = 0x40   # Reject multi-wire bursts with any pulse fp7 >= 64
WS2812_OR_FP7_MASK = 0x70          # WS2812 requires all pulses fp7 < 16 and idle-low start
FAST_CAN_MAX_MIN_FP7 = 17          # min_fp7 < 17 (> ~500 kbit/s): above UART ceiling -> CAN check
SLOW_UART_MIN_FP7 = 45             # min_fp7 >= 45 (< ~45 kbaud): below 50 kbit/s CAN floor -> UART
CAN_MIN_STUFF_PULSES = 4           # Require >= 4 pulses in 3T..5T (`(s35 & 0xFC) != 0`) for fast CAN


def _encode_fp7(poll_hi: int, poll_lo: int) -> tuple[int, int]:
    """Convert raw `(poll_hi, poll_lo)` into 7-bit `fp7` and return `(fp7, cycles)`.

    Mirrors `s2_nloop`..`s2_ndone` cycle-for-cycle (`LDI R2, 0` included by caller).
    """
    r0 = poll_hi & 0xFF
    r1 = poll_lo & 0xFF
    r2 = 0
    cyc = 0
    while True:
        if r0 != 0:
            # OR R0, R0 (1) + BNZ s2_nshift (1, taken)
            cyc += 2
        else:
            # OR R0, R0 (1) + BNZ (1, not taken) + LDI R3, 0xF0 (1) + AND R3, R1 (1) + BZ s2_ndone (1)
            cyc += 5
            if (r1 & 0xF0) == 0:
                break
        # s2_nshift: SHF R1,R (1) + LDI 8 (1) + ADD (1) + LDI 1 (1) + AND (1) + BZ (1)
        r1 = r1 >> 1
        r2 = (r2 + 8) & 0xFF
        cyc += 6
        if (r0 & 1) != 0:
            # LDI R3, 0x80 (1) + OR R1, R3 (1)
            r1 |= 0x80
            cyc += 2
        # SHF R0, RIGHT (1) + JMP s2_nloop (1)
        r0 = r0 >> 1
        cyc += 2
    return ((r1 + r2) & 0xFF, cyc)


def _stage2_decide(
    raw_edges: list[tuple[int, int]],
    active: int,
    init_bus: int,
    to_flag: int,
    s1_done_edge: int,
) -> tuple[str, int]:
    """Execute Stage 2 (`stage1_done` -> `WCTL MBOX_DATA, R0`) with exact cycle count."""
    # `s1_done_edge` is the clock edge on which the first instruction of `stage1_done`
    # (`RCTL R1, PM_ADDR`) executes.
    e = s1_done_edge
    n_edges = len(raw_edges)

    # stage1_done header up to `BZ commit_unknown`:
    # RCTL(1) + LDI(1) + WCTL_HI(1) + WCTL_LO(2) + LDI(1) + SUB(1) + LDI(1) + AND(1) + BZ(1) = 10
    e += 10
    if (n_edges & 0xF8) == 0:
        # commit_unknown: LDI R0, 0xC0 (1) + JMP commit_ans (1) + WCTL MBOX_DATA (1)
        # Note: `e` is the next instruction's execution edge; +2 lands on WCTL MBOX_DATA's edge.
        return ("unknown", (e + 2) * CLK_PERIOD_NS)

    # LDI 0x7F(1) + WCTL LINE_CFG(1) + LDI 0(1) + WCTL CRC_CFG(1) + WCTL PM_HI(1) + LDI 0xed(1) + WCTL PM_ADDR(1) = 7
    e += 7

    min_fp7 = 0x7F
    or_fp7 = 0x00
    pulses_fp7: list[int] = []

    for poll_hi, poll_lo in raw_edges[1:]:
        # norm_min_loop header: RCTL PM_HI(2) + RCTL PM_LO(1) + LDI 0x80(1) + AND(1) + BNZ(1) + LDI R2,0(1) = 7
        e += 7
        fp7, nloop_cyc = _encode_fp7(poll_hi, poll_lo)
        e += nloop_cyc
        # s2_ndone writeback & or_fp7:
        # ADD(1) + RCTL PM_ADDR(1) + LDI 0xFF(1) + ADD(1) + WCTL PM_ADDR(1) + WCTL PM_LO(2)
        # + RCTL CRC_CFG(1) + OR(1) + WCTL CRC_CFG(1) = 10
        e += 10
        or_fp7 |= fp7
        # min_fp7 check: RCTL LINE_CFG(1) + SUB(1) + LDI 0x80(1) + AND(1) + BNZ min_keep(1) = 5
        e += 5
        diff = (min_fp7 - fp7) & 0xFF
        if (diff & 0x80) == 0:
            # LDI R0, 0x00 (1)
            e += 1
            min_fp7 = fp7
        # min_keep: ADD(1) + WCTL LINE_CFG(1) + JMP norm_min_loop(1) = 3
        e += 3
        pulses_fp7.append(fp7)

    # Sentinel iteration of norm_min_loop: RCTL PM_HI(2) + RCTL PM_LO(1) + LDI(1) + AND(1) + BNZ min_done(1) = 6
    e += 6

    # min_done header:
    # RCTL R1, CRC_CFG(1) + WCTL CRC_CFG(1) + RCTL R2, CRC_POLY(1) + MOV R3, R2(1)
    # + LDI R0, 0xF0(1) + ADD R3, R0(1) + AND R3, R2(1) + BZ single_wire(1) = 8
    e += 8
    r3_clear_low = ((active + 0xF0) & 0xFF) & active

    if r3_clear_low != 0:
        # Multi-wire branch (>= 2 active wires on uio[7:4]):
        # LDI R2, 0x40(1) + AND R2, R1(1) + BNZ commit_unknown(1) = 3
        e += 3
        if (or_fp7 & MULTIWIRE_MAX_OR_FP7_MASK) != 0:
            return ("unknown", (e + 2) * CLK_PERIOD_NS)
        # RCTL CRC_POLY(1) + RCTL CRC_POLY(1) + OR R2, R2(1) + BNZ commit_unknown(1) = 4
        e += 4
        if to_flag != 0:
            return ("unknown", (e + 2) * CLK_PERIOD_NS)
        # ADD R0, R3(1) + AND R0, R3(1) + BNZ commit_spi(1) = 3
        e += 3
        r3_clear_two = ((0xF0 + r3_clear_low) & 0xFF) & r3_clear_low
        if r3_clear_two != 0:
            # commit_spi: LDI R0, 0x06(1) + JMP commit_ans(1) -> WCTL MBOX_DATA at e + 2
            return ("spi", (e + 2) * CLK_PERIOD_NS)
        # I2C (exactly 2 active wires): LDI R0, 0x05(1) + JMP commit_ans(1) -> WCTL MBOX_DATA at e + 2
        return ("i2c", (e + 2) * CLK_PERIOD_NS)

    # single_wire branch (popcount(active) == 1):
    # RCTL R3, CRC_POLY(1) + AND R3, R2(1) + LDI R2, 0x70(1) + AND R2, R1(1) + BNZ sw_nrz(1) = 5
    e += 5
    init_hi = init_bus & active
    if (or_fp7 & WS2812_OR_FP7_MASK) == 0:
        # OR R3, R3(1) + LDI R0, 0x80(1) + BZ commit_ans(1) = 3
        e += 3
        if init_hi == 0:
            # commit_ans: WCTL MBOX_DATA executes on edge `e`!
            return ("ws2812", e * CLK_PERIOD_NS)
        # JMP commit_unknown(1) + LDI R0, 0xC0(1) + JMP commit_ans(1) -> WCTL MBOX_DATA at e + 3
        return ("unknown", (e + 3) * CLK_PERIOD_NS)

    # sw_nrz:
    # OR R3, R3(1) + LDI R2, 0x80(1) + BZ nrz_go(1) = 3 (+ LDI R2, 0x00(1) when init_hi != 0)
    e += 3
    if init_hi == 0:
        r2_flags = 0x80  # Pulse 1 (`0xED`) is HIGH
    else:
        e += 1
        r2_flags = 0x00  # Pulse 1 (`0xED`) is LOW
    # nrz_go: LDI R1, 0(1) + LDI R3, 0xed(1) + WCTL PM_ADDR, R3(1) = 3
    e += 3
    s35 = 0

    for fp7 in pulses_fp7:
        # nrz_loop header: RCTL PM_HI(2) + RCTL PM_LO(1) + LDI 0x80(1) + AND(1) + BNZ(1) = 6
        e += 6
        # RCTL R0, LINE_CFG(1) + SUB R3, R0(1) + SHF RIGHT(1) + SHF RIGHT(1)
        # + LDI 3(1) + SUB(1) + LDI 0x80(1) + AND(1) + BNZ nrz_flip(1) = 9
        e += 9
        m = ((fp7 - min_fp7) & 0xFF) >> 2
        t1 = (m - 3) & 0xFF
        if (t1 & 0x80) == 0:
            # LDI 3(1) + SUB(1) + LDI 0x80(1) + AND(1) + BZ nrz_ge24(1) = 5
            e += 5
            t2 = (t1 - 3) & 0xFF
            if (t2 & 0x80) != 0:
                # 3 <= m <= 5 (`d` in 12..23 -> 3T..5T): LDI 1(1) + ADD R1, R0(1) + JMP nrz_flip(1) = 3
                e += 3
                s35 = (s35 + 1) & 0xFF
            else:
                # nrz_ge24: LDI 0x80(1) + AND R0, R2(1) + BZ nrz_lo24(1) = 3
                e += 3
                if (r2_flags & 0x80) != 0:
                    # HIGH pulse >= 6T: OR R3, R3(1) + LDI R0, 1(1) + BZ nrz_set(1) = 3
                    e += 3
                    if t2 == 0:
                        # m == 6: nrz_set: OR R2, R0(1)
                        e += 1
                        r2_flags |= 0x01
                    else:
                        # SUB R3, R0(1) + BZ nrz_flip(1) = 2
                        e += 2
                        t3 = (t2 - 1) & 0xFF
                        if t3 != 0:
                            # LDI 0xFC(1) + AND R0, R3(1) + BNZ commit_unknown(1) = 3
                            e += 3
                            if (t3 & 0xFC) != 0:
                                return ("unknown", (e + 2) * CLK_PERIOD_NS)
                            # LDI R0, 0x20(1) + JMP nrz_set(1) + OR R2, R0(1) = 3
                            e += 3
                            r2_flags |= 0x20
                else:
                    # nrz_lo24 (LOW pulse >= 6T): LDI 0xFC(1) + AND R0, R3(1) + BNZ commit_unknown(1) = 3
                    e += 3
                    if (t2 & 0xFC) != 0:
                        return ("unknown", (e + 2) * CLK_PERIOD_NS)
                    # LDI R0, 0x01(1) + OR R2, R0(1) = 2
                    e += 2
                    r2_flags |= 0x01
        # nrz_flip: LDI 0x80(1) + XOR R2, R0(1) + JMP nrz_loop(1) = 3
        e += 3
        r2_flags ^= 0x80

    # Sentinel iteration of nrz_loop: RCTL PM_HI(2) + RCTL PM_LO(1) + LDI 0x80(1) + AND(1) + BNZ nrz_verdict(1) = 6
    e += 6

    # nrz_verdict:
    # RCTL R0, LINE_CFG(1) + LDI R3, 17(1) + SUB R0, R3(1) + LDI R3, 0x80(1) + AND R3, R0(1) + BNZ v_can_chk(1) = 6
    e += 6
    r0_sub17 = (min_fp7 - FAST_CAN_MAX_MIN_FP7) & 0xFF
    if (r0_sub17 & 0x80) != 0:
        # v_can_chk (min_fp7 < 17): LDI 0xFC(1) + AND R0, R1(1) + BZ commit_unknown(1) = 3
        e += 3
        if (s35 & 0xFC) == 0:
            return ("unknown", (e + 2) * CLK_PERIOD_NS)
        # v_can_no_to: RCTL R0, CRC_POLY(1) + OR R0, R0(1) + LDI R0, 0x04(1) + BZ commit_ans(1) = 4
        e += 4
        if to_flag == 0:
            return ("can", e * CLK_PERIOD_NS)
        # commit_unknown fallthrough: LDI R0, 0xC0(1) + JMP commit_ans(1) -> WCTL MBOX_DATA at e + 2
        return ("unknown", (e + 2) * CLK_PERIOD_NS)

    # min_fp7 >= 17:
    # LDI R3, 0x01(1) + AND R3, R2(1) + BNZ commit_uart(1) = 3
    e += 3
    if (r2_flags & 0x01) != 0:
        # commit_uart: LDI R0, 0x02(1) -> WCTL MBOX_DATA at e + 1!
        return ("uart", (e + 1) * CLK_PERIOD_NS)

    # LDI R3, 28(1) + SUB R0, R3(1) + LDI R3, 0x80(1) + AND R0, R3(1) + BZ commit_uart(1) = 5
    e += 5
    r0_sub45 = (r0_sub17 - (SLOW_UART_MIN_FP7 - FAST_CAN_MAX_MIN_FP7)) & 0xFF
    if (r0_sub45 & 0x80) == 0:
        # min_fp7 >= 45 -> commit_uart: LDI R0, 0x02(1) -> WCTL MBOX_DATA at e + 1!
        return ("uart", (e + 1) * CLK_PERIOD_NS)

    # LDI R0, 0x20(1) + AND R0, R2(1) + BNZ v_can_no_to(1) = 3
    e += 3
    if (r2_flags & 0x20) != 0:
        # v_can_no_to: RCTL R0, CRC_POLY(1) + OR R0, R0(1) + LDI R0, 0x04(1) + BZ commit_ans(1) = 4
        e += 4
        if to_flag == 0:
            return ("can", e * CLK_PERIOD_NS)
        return ("unknown", (e + 2) * CLK_PERIOD_NS)

    # JMP commit_unknown(1) + LDI R0, 0xC0(1) + JMP commit_ans(1) -> WCTL MBOX_DATA at e + 3
    return ("unknown", (e + 3) * CLK_PERIOD_NS)


def classify(waveform: traces.Waveform) -> tuple[Optional[str], Optional[int]]:
    """Classify `waveform` using only `waveform.wires` and `waveform.duration_ns`.

    Returns `(answer, commit_ns)` matching `firmware/asm/classify_rules.asm` on
    RTL / `isa.Machine` down to the exact `20 ns` clock edge, or `(None, None)`
    if `waveform.duration_ns` expires before `WCTL MBOX_DATA` executes.
    """
    wires = waveform.wires
    duration_ns = waveform.duration_ns
    max_edge = duration_ns // CLK_PERIOD_NS
    if max_edge < 7:
        return (None, None)

    n_wires = len(wires)
    idxs = [0] * n_wires
    levels = [w.initial for w in wires]
    edge_lists = [w.edges for w in wires]
    edge_lens = [len(el) for el in edge_lists]

    def bus_at_edge(edge_num: int) -> tuple[int, int]:
        """Advance wire cursors to `edge_num * 20` ns and return `(uio_hi, next_change_ns)`."""
        t_ns = edge_num * CLK_PERIOD_NS
        next_ns = duration_ns + CLK_PERIOD_NS
        for wi in range(n_wires):
            el = edge_lists[wi]
            k = idxs[wi]
            n_el = edge_lens[wi]
            while k < n_el and el[k][0] <= t_ns:
                levels[wi] = el[k][1]
                k += 1
            idxs[wi] = k
            if k < n_el and el[k][0] < next_ns:
                next_ns = el[k][0]
        return (answers.pack_uio_in(levels) & answers.BUS_WIRE_MASK, next_ns)

    # Edge 1 primes SRAM fetch; PC 0..4 run on edges 2..6; PC 5 (`IN R0, UIO_IN`) runs on edge 7.
    init_bus, _ = bus_at_edge(7)
    cur_bus = init_bus
    active = 0
    poll_hi = 0
    timeout_wraps = IDLE_TIMEOUT_WRAPS
    r1 = 0
    pm_addr = BUF_FIRST
    raw_edges: list[tuple[int, int]] = []

    # PC 6..14 run on edges 8..16; `poll_loop` (`PC 15`) starts on edge 17.
    poll_edge = 17

    while poll_edge <= max_edge:
        # Fast-forward across quiet `poll_loop` iterations when no wire changes
        # and `r1` will not wrap to 0x00 during the skipped iterations.
        cur_sample_bus, next_change_ns = bus_at_edge(poll_edge)
        if cur_sample_bus == cur_bus and r1 != 0xFE:
            rem_before_wrap = ((256 - r1) // 2) - 1
            if rem_before_wrap > 0:
                # An edge at `next_change_ns` cannot affect any `IN` at `20 * e < next_change_ns`.
                safe_last_edge = min(max_edge, (next_change_ns - 1) // CLK_PERIOD_NS)
                # Ensure `poll_sample` (`poll_edge + 6`) stays <= `safe_last_edge`.
                avail = safe_last_edge - (poll_edge + 6)
                if avail >= POLL_PERIOD_CYCLES:
                    skip = min(rem_before_wrap, avail // POLL_PERIOD_CYCLES)
                    if skip > 0:
                        r1 = (r1 + 2 * skip) & 0xFF
                        poll_edge += POLL_PERIOD_CYCLES * skip
                        continue

        r1 = (r1 + POLL_STEP) & 0xFF
        if r1 != 0:
            # LDI(1) + ADD(1) + BZ(1) + WAIT 2(3) -> `poll_sample` IN on `poll_edge + 6`
            sample_edge = poll_edge + 6
        else:
            # LDI(1) + ADD(1) + BZ(1, taken) + poll_wrap(8)
            poll_hi = (poll_hi + 1) & 0x7F
            if poll_hi == timeout_wraps:
                # s1_timeout starts at `poll_edge + 11`:
                if cur_bus != answers.BUS_WIRE_MASK:
                    # SUB(1) + BNZ commit_unknown(1, taken) + LDI 0xC0(1) + JMP(1) + WCTL MBOX_DATA(1)
                    commit_edge = poll_edge + 15
                    if commit_edge > max_edge:
                        return (None, None)
                    return ("unknown", commit_edge * CLK_PERIOD_NS)
                # SUB(1) + BNZ(1) + LDI 1(1) + WCTL CRC_CFG(1) + RCTL(1) + RCTL(1) + WCTL(1) + JMP(1) = 8
                ans, commit_ns = _stage2_decide(
                    raw_edges=raw_edges,
                    active=active,
                    init_bus=init_bus,
                    to_flag=1,
                    s1_done_edge=poll_edge + 19,
                )
                if commit_ns > max_edge * CLK_PERIOD_NS:
                    return (None, None)
                return (ans, commit_ns)
            sample_edge = poll_edge + 11

        if sample_edge > max_edge:
            return (None, None)

        bus1, _ = bus_at_edge(sample_edge)
        if bus1 == cur_bus:
            # IN(1) + AND(1) + XOR(1) + BNZ(1) + JMP(1) = 5 -> next `poll_loop` at `sample_edge + 5`
            poll_edge = sample_edge + 5
            continue

        # Candidate edge detected! Confirm 4 cycles (80 ns) later (`edge_cand` IN):
        confirm_edge = sample_edge + CONFIRM_OFFSET_CYCLES
        if confirm_edge > max_edge:
            return (None, None)
        bus2, _ = bus_at_edge(confirm_edge)
        delta = bus2 ^ cur_bus
        if delta == 0:
            # Glitch < 80 ns rejected:
            # IN(1) + AND(1) + MOV(1) + XOR(1) + BZ(1, taken) + LDI 0xF0(1) + JMP(1) = 7
            poll_edge = confirm_edge + 7
            continue

        # Confirmed edge! Store `{poll_hi, r1}` at `PM[pm_addr]++`:
        raw_edges.append((poll_hi, r1))
        active |= delta
        cur_bus = bus2
        pm_addr += 1
        if pm_addr == BUF_LIMIT:
            # IN..BZ(5) + RCTL(1) + WCTL_HI(1) + WCTL_LO(2) + 6xCRC(6) + MOV(1)
            # + RCTL PM_ADDR(1) + LDI 0xFE(1) + SUB(1) + BZ stage1_done(1, taken) = 20
            ans, commit_ns = _stage2_decide(
                raw_edges=raw_edges,
                active=active,
                init_bus=init_bus,
                to_flag=0,
                s1_done_edge=confirm_edge + 20,
            )
            if commit_ns > max_edge * CLK_PERIOD_NS:
                return (None, None)
            return (ans, commit_ns)

        # LDI 0xF4(1) + SUB(1) + BNZ s1_keep_to(1) = 3 (+2 if pm_addr == BUF_TIGHTEN)
        extra = 0
        if pm_addr == BUF_TIGHTEN:
            timeout_wraps = BURST_TIMEOUT_WRAPS
            extra = 2
        # s1_keep_to(3) + glitch_rej(2) = 5 -> total from confirm_edge = 20 + 3 + extra + 5 = 28 + extra
        poll_hi = 0
        r1 = POST_EDGE_R1_INIT
        poll_edge = confirm_edge + 28 + extra

    return (None, None)


class RulesClassifier:
    """`classifier.score`-compatible adapter wrapping `classify(waveform)`."""

    name = "rules"

    def classify(self, waveform: traces.Waveform) -> tuple[Optional[str], Optional[int]]:
        return classify(waveform)
