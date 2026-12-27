"""The watch chain: classifier that keeps posting, and the supervisor's judge
(issue #886, epic #862 phase 3; DR 0034).

`firmware/asm/watch/classify_watch.asm` is `classify_rules.asm` with two
instructions changed (DR 0034 section 1), and `firmware/asm/watch/supervisor_watch.asm`
is `supervisor.asm` with a judge in front of its loader (section 2). This
module is their cycle-exact host model, built on the frozen classifier's
model (`rules.py`, unchanged):

* `posts` runs the classifier from cold start to the end of a waveform and
  returns every byte it posts, with the edge `WCTL MBOX_DATA` executes on.
  A burst of at least eight edges is decided by `rules._stage2_decide` on
  the same edge as the frozen image; the re-entry `JMP start` puts PC 0 three
  edges after a post, and the silence `BZ start` one edge after its branch.
* `Judge` is the supervisor: held name, contrary flag, own-traffic latch and
  the status byte on `uo_out`; `uart`, `can` and `spi` are judged, a held
  `i2c` or `ws2812` is replaced by the next name (DR 0034 section 2.3). The latch vetoes only `i2c` and `spi` names:
  a burst that contains the chip's own `W1` has two wires and can be called
  nothing else, while a single-wire name or `unknown` is evidence as usual.
* `chain` runs both over a waveform and returns the judge, whose status
  timeline is the chain's answer timeline; `result` turns it into a
  `score.Result` with later changes as `events`.

Times are whole nanoseconds on the 20 ns clock. Nothing here reads a label,
a bit time or a switch time: the chain sees `waveform.wires` and whether the
chip's own transmit wire `W1` was low, and nothing else.
"""

from __future__ import annotations

from typing import Callable, Optional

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

#: Name codes: the verdict byte itself for the four with a slot, 7 for ws2812.
NAME_CODES = {"uart": answers.UART_BYTE, "can": answers.CAN_BYTE,
              "i2c": answers.I2C_BYTE, "spi": answers.SPI_BYTE, "ws2812": 0x07}
CODE_TO_NAME = {v: k for k, v in NAME_CODES.items()}
JUDGED = ("uart", "can", "spi")   # held names a different name can reject (DR 0034 2.3)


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
def posts(waveform: traces.Waveform, own_low: Optional[Callable[[int, int], bool]] = None):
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
                        # a wire stuck low: the frozen unknown, posted
                        return ("post", poll_edge + 15, answers.UNKNOWN_BYTE)
                    # all high: to_flag = 1 (8 cycles), then stage1_done.
                    verdict, commit_ns = rules._stage2_decide(
                        raw_edges=raw_edges, active=active, init_bus=init_bus,
                        to_flag=1, s1_done_edge=poll_edge + 19)
                    commit_edge = commit_ns // CLK_PERIOD_NS
                    if commit_edge > max_edge:
                        return None
                    if len(raw_edges) < rules.MIN_EDGES:
                        # BZ start is the branch rules.py counts as the
                        # commit_unknown branch: two edges before its WCTL.
                        return ("silence", commit_edge - 2)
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
        self.own = False
        self.status = STATUS_NONE
        self.events: list[tuple[int, int]] = []
        self.log: list[tuple[int, int, str]] = []
        self.busy_until_ns = -1   # while a load runs the supervisor is not polling

    def read(self, t_ns: int, byte: int, own: bool) -> str:
        code = code_of(byte)
        own_seen = self.own or own
        self.own = False
        action = "none"
        if self.held == 0 or CODE_TO_NAME[self.held] not in JUDGED:
            if code is not None:
                self._accept(t_ns, code)
                action = "accept"
        elif code == self.held:
            self.contrary = False
            action = "consistent"
        elif code is None:
            action = "no-evidence"        # unknown is neither consistent nor contrary
        elif own_seen and CODE_TO_NAME[code] in ("i2c", "spi"):
            action = "own"                # our W1 made the burst two-wire (DR 0034 2.4)
        elif self.contrary:
            self.held, self.contrary = 0, False
            self.status = STATUS_REJECTED
            self.events.append((t_ns, self.status))
            action = "reject"
        else:
            self.contrary = True
            action = "contrary"
        self.log.append((t_ns, byte, action))
        return action

    def _accept(self, t_ns: int, code: int) -> None:
        self.held, self.contrary = code, False
        status = STATUS_ACCEPTED | code
        if status != self.status:     # the pins do not change on a repeat
            self.status = status
            self.events.append((t_ns, self.status))

    @property
    def timeline(self) -> list[tuple[int, str]]:
        """`[(t_ns, answer)]`: the chain's answer over time."""
        return [(t, status_name(s)) for t, s in self.events]


def chain(waveform: traces.Waveform, own_low: Optional[Callable[[int, int], bool]] = None,
          load_ns: int = 0) -> Judge:
    """Run the watch chain over `waveform`. `own_low(t0_ns, t1_ns)` says
    whether the chip's own `W1` was low between two verdicts (DR 0034
    section 2.4); `load_ns` is how long a load keeps the supervisor from its
    mailbox (section 2.5), so that verdicts during a load collapse to the
    last one."""
    judge = Judge()
    sent, _windows = posts(waveform)
    previous_t = -1
    pending = None
    for edge, byte in sent:
        t_ns = edge * CLK_PERIOD_NS
        own = bool(own_low(previous_t, t_ns)) if own_low is not None else False
        if judge.busy_until_ns > t_ns:
            pending = (t_ns, byte, own or (pending[2] if pending else False))
            continue
        if pending is not None:
            # the last verdict written during the load, read when polling resumes
            judge.read(judge.busy_until_ns, pending[1], pending[2])
            pending = None
        action = judge.read(t_ns, byte, own)
        if action == "accept":
            judge.busy_until_ns = t_ns + load_ns
        previous_t = t_ns
    if pending is not None:
        judge.read(judge.busy_until_ns, pending[1], pending[2])
    return judge


def result(trace: traces.Trace, judge: Judge) -> score.Result:
    """The judge's answer timeline as a `score.Result` for `trace`."""
    timeline = judge.timeline
    if not timeline:
        return score.Result(trace.trace_id, None, None)
    first_t, first = timeline[0]
    return score.Result(trace.trace_id, first, first_t,
                        tuple((t, a) for t, a in timeline[1:]))
