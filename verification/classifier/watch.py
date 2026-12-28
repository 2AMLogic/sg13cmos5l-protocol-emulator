"""The watch chain: classifier that keeps posting, and the supervisor's judge
(issue #886, epic #862 phase 3; DR 0034).

`firmware/asm/watch/classify_watch.asm` is `classify_rules.asm` with two
instructions changed (DR 0034 section 1), and `firmware/asm/watch/supervisor_watch.asm`
loads the two peers installed in the watch layout. The classifier shares
the frozen model in `rules.py`.

* `posts` returns every mailbox write as (clock edge, byte).
* `supervise` advances the reader separately, sampling W1 while polling
  and W2 during the peer-rate UART framing check. Writes during a flash
  load occupy the same one-byte mailbox as writes during ordinary judging.
* `Judge` tracks the status, the held name and the contrary flag. `chain`
  joins both models, and `result` exposes the pin timeline to the scorer.

Times are whole nanoseconds on the 20 ns clock. Nothing here reads a label,
a bit time or a switch time: the chain sees `waveform.wires` and whether the
chip's own transmit wire `W1` was low, and nothing else.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from typing import Optional

from classifier import answers, rules, score, traces

CLK_PERIOD_NS = rules.CLK_PERIOD_NS

# Where PC 0 of classify_watch.asm runs relative to the engine's start edge
# (the frozen model's edge 2), and the re-entry offsets of DR 0034 section 1.
PC0_ON_START = 2
PC0_AFTER_POST = 3          # JMP start executes two edges after WCTL MBOX_DATA
PC0_AFTER_SILENCE = 1       # BZ start: PC 0 on the next edge

#: The supervisor's status byte on `uo_out` (DR 0034 section 2.2).
STATUS_NONE = 0x00
STATUS_REJECTED = 0x80
STATUS_ACCEPTED = 0x40

#: Name codes: the verdict byte itself for UART, CAN, I2C and SPI, 7 for ws2812.
NAME_CODES = {"uart": answers.UART_BYTE, "can": answers.CAN_BYTE,
              "i2c": answers.I2C_BYTE, "spi": answers.SPI_BYTE, "ws2812": 0x07}
CODE_TO_NAME = {v: k for k, v in NAME_CODES.items()}
PEER_CODES = (answers.UART_BYTE, answers.CAN_BYTE)
# Accepted status OUT to the first poll_new instruction after a verified peer load.
LOAD_NS = 52_387 * CLK_PERIOD_NS


def code_of(byte: int) -> Optional[int]:
    """The name code a verdict byte carries, or None for `unknown`."""
    if byte == answers.WS2812_BYTE:
        return NAME_CODES["ws2812"]
    if byte in (answers.UART_BYTE, answers.CAN_BYTE, answers.I2C_BYTE, answers.SPI_BYTE):
        return byte
    if byte == answers.UNKNOWN_BYTE:
        return None
    raise ValueError(f"{byte:#04x} is not a classifier verdict byte")


def status_name(status: int) -> Optional[str]:
    """The protocol a status byte names, `"unknown"` for a rejection, None
    for "nothing yet"."""
    if status == STATUS_NONE:
        return None
    if status == STATUS_REJECTED:
        return traces.UNKNOWN
    if status & STATUS_ACCEPTED:
        return CODE_TO_NAME[status & 0x0F]
    raise ValueError(f"{status:#04x} is not a status byte")


# ------------------------------------------------------------ classifier
def posts(waveform: traces.Waveform):
    """Every byte `classify_watch.asm` posts over `waveform`, as
    `[(edge, byte)]`, from a cold start; plus the burst windows as
    `[(first_edge, last_edge)]` for a caller that needs to know when the
    chip was transmitting during a burst."""
    wires = waveform.wires
    duration_ns = waveform.duration_ns
    max_edge = duration_ns // CLK_PERIOD_NS
    out, windows = [], []
    if max_edge < 7:
        return out, windows
    n_wires = len(wires)
    idxs = [0] * n_wires
    levels = [w.initial for w in wires]
    edge_lists = [w.edges for w in wires]
    edge_lens = [len(el) for el in edge_lists]

    def bus_at_edge(edge_num: int) -> tuple[int, int]:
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

    def burst(pc0: int):
        """One burst with PC 0 on edge `pc0`. Returns `("post", edge, byte)`,
        `("silence", edge)` (the edge of `BZ start`) or None."""
        init_bus, _ = bus_at_edge(pc0 + 5)          # IN R0, UIO_IN (PC 5)
        cur_bus = init_bus
        active = 0
        poll_hi = 0
        timeout_wraps = rules.IDLE_TIMEOUT_WRAPS
        r1 = 0
        pm_addr = rules.BUF_FIRST
        raw_edges: list[tuple[int, int]] = []
        poll_edge = pc0 + 15                       # poll_loop (PC 15)
        while poll_edge <= max_edge:
            cur_sample_bus, next_change_ns = bus_at_edge(poll_edge)
            if cur_sample_bus == cur_bus and r1 != 0xFE:
                rem_before_wrap = ((256 - r1) // 2) - 1
                if rem_before_wrap > 0:
                    safe_last_edge = min(max_edge, (next_change_ns - 1) // CLK_PERIOD_NS)
                    avail = safe_last_edge - (poll_edge + 6)
                    if avail >= rules.POLL_PERIOD_CYCLES:
                        skip = min(rem_before_wrap, avail // rules.POLL_PERIOD_CYCLES)
                        if skip > 0:
                            r1 = (r1 + 2 * skip) & 0xFF
                            poll_edge += rules.POLL_PERIOD_CYCLES * skip
                            continue
            r1 = (r1 + rules.POLL_STEP) & 0xFF
            if r1 != 0:
                sample_edge = poll_edge + 6
            else:
                poll_hi = (poll_hi + 1) & 0x7F
                if poll_hi == timeout_wraps:
                    # s1_timeout starts at poll_edge + 11.
                    if cur_bus != answers.BUS_WIRE_MASK:
                        if poll_edge + 15 > max_edge:
                            return None
                        # a wire stuck low: the frozen unknown, posted
                        return ("post", poll_edge + 15, answers.UNKNOWN_BYTE)
                    # all high: to_flag = 1 (8 cycles), then stage1_done.
                    stage2 = poll_edge + 19
                    if len(raw_edges) < rules.MIN_EDGES:
                        # Nine clocks from RCTL PM_ADDR through AND to BZ start.
                        branch = stage2 + 9
                        return ("silence", branch) if branch <= max_edge else None
                    verdict, commit_ns = rules._stage2_decide(
                        raw_edges=raw_edges, active=active, init_bus=init_bus,
                        to_flag=1, s1_done_edge=stage2)
                    commit_edge = commit_ns // CLK_PERIOD_NS
                    if commit_edge > max_edge:
                        return None
                    return ("post", commit_edge, answers.encode_answer(verdict))
                sample_edge = poll_edge + 11
            if sample_edge > max_edge:
                return None
            bus1, _ = bus_at_edge(sample_edge)
            if bus1 == cur_bus:
                poll_edge = sample_edge + 5
                continue
            confirm_edge = sample_edge + rules.CONFIRM_OFFSET_CYCLES
            if confirm_edge > max_edge:
                return None
            bus2, _ = bus_at_edge(confirm_edge)
            delta = bus2 ^ cur_bus
            if delta == 0:
                poll_edge = confirm_edge + 7          # glitch
                continue
            raw_edges.append((poll_hi, r1))
            active |= delta
            cur_bus = bus2
            pm_addr += 1
            if pm_addr == rules.BUF_LIMIT:
                verdict, commit_ns = rules._stage2_decide(
                    raw_edges=raw_edges, active=active, init_bus=init_bus,
                    to_flag=0, s1_done_edge=confirm_edge + 20)
                commit_edge = commit_ns // CLK_PERIOD_NS
                if commit_edge > max_edge:
                    return None
                return ("post", commit_edge, answers.encode_answer(verdict))
            extra = 0
            if pm_addr == rules.BUF_TIGHTEN:
                timeout_wraps = rules.BURST_TIMEOUT_WRAPS
                extra = 2
            poll_hi = 0
            r1 = rules.POST_EDGE_R1_INIT
            poll_edge = confirm_edge + 28 + extra
        return None

    pc0 = PC0_ON_START
    while True:
        start_edge = pc0
        got = burst(pc0)
        if got is None:
            break
        windows.append((start_edge, got[1]))
        if got[0] == "post":
            out.append((got[1], got[2]))
            pc0 = got[1] + PC0_AFTER_POST
        else:
            pc0 = got[1] + PC0_AFTER_SILENCE
    return out, windows


# ------------------------------------------------------------ supervisor
class Judge:
    """`supervisor_watch.asm`'s judge (DR 0034 section 2.3), one `read` per
    verdict. `held` is a name code (0: nothing), `contrary` the one-burst
    memory, `status` the byte on `uo_out`, `events` every status change as
    `(t_ns, status)`, and `log` every verdict with what was done."""

    def __init__(self) -> None:
        self.held = 0
        self.contrary = False
        self.status = STATUS_NONE
        self.events: list[tuple[int, int]] = []
        self.log: list[tuple[int, int, str]] = []
        self.reads: list[tuple[int, int]] = []   # raw mailbox pops, before any pin probe

    def action(self, byte: int, own: bool) -> str:
        code = code_of(byte)
        if self.held not in PEER_CODES:
            return "none" if code is None else "accept"
        if code == self.held:
            return "consistent"
        if code is None:
            return "no-evidence"
        if own and code in (answers.I2C_BYTE, answers.SPI_BYTE):
            return "own"
        return "reject" if self.contrary else "contrary"

    def apply(self, t_ns: int, byte: int, action: str) -> None:
        previous = self.status
        if action == "accept":
            self.held, self.contrary = code_of(byte), False
            self.status = STATUS_ACCEPTED | self.held
        elif action == "reject":
            self.held, self.contrary = 0, False
            self.status = STATUS_REJECTED
        elif action in ("consistent", "contrary"):
            self.contrary = action == "contrary"
        if self.status != previous:
            self.events.append((t_ns, self.status))
        self.log.append((t_ns, byte, action))

    def read(self, t_ns: int, byte: int, own: bool) -> str:
        action = self.action(byte, own)
        self.apply(t_ns, byte, action)
        return action

    @property
    def timeline(self) -> list[tuple[int, str]]:
        """`[(t_ns, answer)]`: the chain's answer over time."""
        return [(t, status_name(s)) for t, s in self.events]


def _sync_probe(read_edge: int, bus) -> tuple[bool, int]:
    """Sample four 8N1 frames at the installed peer's 50 clocks per bit.
    Return the edge of judge on success, or poll_new on a mismatch/timeout.
    Offsets count instructions from the pin samples in supervisor_watch.asm."""
    if bus(read_edge + 5) != 0xF0:
        return False, read_edge + 9
    edge = read_edge + 10
    for _ in range(24):                         # 7 clocks per edge-search poll
        if bus(edge) != 0xF0:
            break
        edge += 7
    else:
        return False, edge + 1
    edge += 10                                  # early in the start bit
    for frame in range(4):
        if bus(edge) != 0xB0:
            return False, edge + 5
        for _ in range(8):
            edge += 50
            if bus(edge) & 0xB0 != 0xB0:
                return False, edge + 6
            if bus(edge + 6) != bus(edge + 29):  # stable inside this data bit
                return False, edge + 34
        edge += 50
        if bus(edge) != 0xF0:                   # stop bit
            return False, edge + 4
        edge += 50
        if bus(edge) != 0xF0:                   # inter-frame idle
            return False, edge + 4
        if frame < 3:
            edge += 50
    return True, edge + 8


def supervise(waveform: traces.Waveform, sent: list[tuple[int, int]],
              load_ns: int = LOAD_NS) -> Judge:
    """Run the mailbox reader on its own clock. Each pop takes the latest
    byte visible before that edge. A simultaneous write survives the pop.
    Flash streaming, short stop/release paths and probes all advance this
    same reader before it can consume another byte."""
    judge = Judge()
    end = waveform.duration_ns // CLK_PERIOD_NS
    wires = waveform.wires
    w1 = wires[1] if len(wires) > 1 else traces.Wire(1, ())
    send_edges = [edge for edge, _ in sent]

    def level(wire, edge):
        i = bisect_right(wire.edges, (edge * CLK_PERIOD_NS, 1))
        return wire.edges[i - 1][1] if i else wire.initial

    def bus(edge):
        if edge > end:                          # discard incomplete probes below
            return 0
        return answers.pack_uio_in([level(w, edge) for w in wires])

    i = 0
    poll = 3                                    # first IN after classifier start
    own = False
    while i < len(sent) and poll <= end:
        w1_index = bisect_right(w1.edges, (poll * CLK_PERIOD_NS, 1))
        low = (w1.edges[w1_index - 1][1] if w1_index else w1.initial) == 0
        own |= low
        status = poll + 4 + low                 # RCTL MBOX_STATUS
        if send_edges[i] >= status:
            # Skip whole empty polls until a write or a change of W1 can
            # affect an instruction. High polls take 8 clocks, low ones 9.
            period = 8 + low
            skip = (send_edges[i] - status) // period + 1
            if w1_index < len(w1.edges):
                until_change = (w1.edges[w1_index][0] - 1) // CLK_PERIOD_NS - poll
                skip = min(skip, until_change // period + 1)
            poll += skip * period
            continue
        pop = status + 4
        if pop > end:
            break
        i = bisect_left(send_edges, pop, lo=i)
        byte = sent[i - 1][1]
        judge.reads.append((pop * CLK_PERIOD_NS, byte))
        decision = pop + 4                      # judge: RCTL LINE_CFG
        if byte == answers.UNKNOWN_BYTE:
            matched, decision = _sync_probe(pop, bus)
            if decision > end:
                break
            if not matched:
                judge.log.append((pop * CLK_PERIOD_NS, byte, "no-evidence"))
                own, poll = False, decision + 1
                continue
            byte, own = answers.UART_BYTE, False
        if decision > end:
            break
        action = judge.action(byte, own)
        effect = decision
        if action == "accept":
            effect += 9 + (byte == answers.WS2812_BYTE)  # OUT UO_OUT
            delay = load_ns // CLK_PERIOD_NS if byte in PEER_CODES else 6
            next_poll_new = effect + delay
        elif action == "consistent":
            next_poll_new = decision + 8
        elif action == "own":
            next_poll_new = decision + (11 if byte == answers.SPI_BYTE else 14)
        else:
            foreign = decision + 8 + (6 if own else 0)
            if action == "reject":
                effect = foreign + 15           # OUT after the slot-zero release
                next_poll_new = effect + 2
            else:
                effect = foreign + 5            # WCTL LINE_CFG, first contrary name
                next_poll_new = foreign + 7
        if effect > end:
            break
        judge.apply(effect * CLK_PERIOD_NS, byte, action)
        own, poll = False, next_poll_new + 1
    return judge


def chain(waveform: traces.Waveform, load_ns: int = LOAD_NS) -> Judge:
    sent, _ = posts(waveform)
    return supervise(waveform, sent, load_ns)


def result(trace: traces.Trace, judge: Judge) -> score.Result:
    """The judge's answer timeline as a `score.Result` for `trace`."""
    timeline = judge.timeline
    if not timeline:
        return score.Result(trace.trace_id, None, None)
    first_t, first = timeline[0]
    return score.Result(trace.trace_id, first, first_t,
                        tuple((t, a) for t, a in timeline[1:]))
