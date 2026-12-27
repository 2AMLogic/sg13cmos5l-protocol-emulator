"""An independent CAN node for the end-to-end bench (issue #870, epic #862
phase 3).

`can_2a.py` in this package is a receiver: it samples a wire and says what a
CAN receiver would have accepted. The end-to-end bench needs the other end of
the bus -- a node that *transmits*, waits to be acknowledged, and reacts to
what it sees on the wire -- so this module is that node. Like every model
here it imports nothing from `rtl/`, `src/`, `firmware/` or any bench, knows
nothing about this design's ISA, clock or cycle counts, and is driven by a
clock of its own.

What the node does (ISO 11898-1 / CiA framing, Bosch CAN 2.0B fault
confinement)
--------------------------------------------------------------------------------
* It holds a queue of standard data frames (11-bit identifier) to transmit
  and transmits the first one when it is started: SOF, identifier, control,
  data, CRC-15, CRC delimiter, all bit-stuffed after five equal bits
  (`can_2a.encode_frame`, shared with the receiver model).
* **It checks the acknowledge bit itself.** In the ACK slot it sends
  recessive and samples the bus at its own sample point. Dominant means
  acknowledged. Recessive is an ACK error.
* An error-active node (TEC < 128) that hits an error sends an *active error
  flag*: six dominant bits starting at the bit after the offending one. Its
  transmit error counter rises by 8. It then waits the error delimiter (eight
  recessive bits) and the intermission (three recessive bits), and
  retransmits as soon as the bus is idle. So a lone error-active node that
  nobody acknowledges retries every frame with exactly eleven recessive bits
  between its error flag and the next SOF.
* An error-passive node (TEC >= 128) sends a *passive error flag* (six
  recessive bits) instead and, when it was the transmitter, adds *suspend
  transmission*: eight more recessive bits after the intermission before it
  may start again (judged at the end of the intermission, after a successful
  transmission too). The passive flag is complete only once six consecutive
  equal levels have been sampled. A node that is alone on the bus therefore reaches this
  state after sixteen unacknowledged frames and stays there: the standard
  leaves the counter unchanged for an error-passive transmitter whose passive
  error flag nobody overrules, and a frame that is acknowledged lowers it by
  one, which returns the node to error-active.
* While it has nothing to send it listens: a falling edge out of idle is a
  SOF, it receives the frame with the same destuffing and CRC-15 check as
  `can_2a.CanReceiver`, and it acknowledges a good frame by driving the ACK
  slot dominant -- that is what every CAN controller does for every valid
  frame, whoever sent it. Only standard frames: a remote frame has no data
  field and delivers none, an extended frame is not acknowledged. A bad CRC
  is not acknowledged and is flagged after the ACK delimiter.
* A dominant level in the first or second intermission bit is an overload
  condition, not a SOF: it answers with an overload flag.

Its clock
---------
Every bit lasts `bit_ns` on the node's own clock, which need not match the
chip's: the node puts its edges where its clock says, resynchronises its bit
window on every recessive-to-dominant edge it sees before its sample point
(hard sync at SOF, resynchronisation inside a frame), and samples at
`sample_pct` of its own bit time. How far its clock can sit from the chip's
is a result of the bench, not an assumption of this model.

How a bench drives it
---------------------
The node is a bit-level coroutine. It exposes one event at a time:

    node = CanNode(bit_ns, tec=128)
    node.queue.append((0x321, b"\\xfe"))
    node.start(t0_ns)                      # the node considers the bus idle
    while ...:
        kind, t_ns, value = node.pop_event()    # "start" (drive `value`) or
        ...                                     # "sample" (read the bus)
        node.fire(bus_level)                # after a "sample": the level seen

`bus_level` is the wired-AND of every transmitter, which the bench forms.
`on_edge(t_ns, level)` tells the node the bus changed, so a listener can
sync. Every decision the node makes is appended to `node.log` with the time
it was made.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .can_2a import (
    CRC15_POLY,
    CRC_BITS,
    DLC_BITS,
    EOF_BITS,
    ID_BITS,
    IFS_BITS,
    encode_frame,
)

#: Frame-shape constants of the fault-confinement machinery (bits).
FLAG_BITS = 6
DELIM_BITS = 8
SUSPEND_BITS = 8

#: The counter level at which a node becomes error passive.
ERROR_PASSIVE_AT = 128


@dataclass
class NodeDecision:
    """One line of the node's own record: what it decided, and when."""
    t_ns: float
    kind: str          # attempt | ack_ok | ack_error | bit_error | form_error | stuff_error | crc_error
                       # | error_flag | overload_flag | remote_received | unsupported_format
                       # | frame_sent | frame_received | started
    detail: dict = field(default_factory=dict)

    def __repr__(self) -> str:
        d = ", ".join(f"{k}={v!r}" for k, v in self.detail.items())
        return f"NodeDecision({self.t_ns:.1f} ns, {self.kind}{', ' + d if d else ''})"


class CanNode:
    """A classic CAN 2.0A controller with automatic retransmission on its
    own clock. See the module docstring for the contract."""

    def __init__(self, bit_ns: float, *, tec: int = 0, rec: int = 0,
                 sample_pct: float = 75.0):
        if bit_ns <= 0:
            raise ValueError("bit_ns must be positive")
        self.period = float(bit_ns)
        self.sample_pct = float(sample_pct)
        self.tec = int(tec)
        self.rec = int(rec)
        self.queue: list[tuple[int, bytes]] = []
        self.log: list[NodeDecision] = []
        self.txd = 1                 # 1 = recessive, 0 = dominant; always driven
        self.idle = False            # listening for a SOF
        self.now_ns = 0.0
        self.t_start: float | None = None
        self.t_sample: float | None = None
        self.value = 1               # the level the current bit drives
        self._started = False
        self._sampled = False
        self._co = self._main()
        self._first = True
        self.attempts = 0
        self.sent: list[tuple[int, list[int]]] = []
        self.received: list[tuple[int, list[int]]] = []
        self.tx_now: tuple[int, bytes] | None = None

    # ------------------------------------------------------------ properties
    @property
    def error_passive(self) -> bool:
        return self.tec >= ERROR_PASSIVE_AT or self.rec >= ERROR_PASSIVE_AT

    @property
    def unacknowledged(self) -> int:
        return sum(1 for d in self.log if d.kind == "ack_error")

    @property
    def acknowledged(self) -> int:
        return sum(1 for d in self.log if d.kind == "ack_ok")

    # ------------------------------------------------------------- the log
    def _log(self, kind: str, **detail) -> None:
        self.log.append(NodeDecision(self.now_ns, kind, detail))

    # -------------------------------------------------------- the scheduler
    def start(self, t_ns: float) -> None:
        """The node regards the bus as idle at `t_ns` and acts on its queue."""
        if not self._first:
            raise RuntimeError("CanNode.start() called twice")
        self._first = False
        self.now_ns = float(t_ns)
        self._open_bit(self._co.send(None), float(t_ns))

    def _open_bit(self, value: int, t_start: float) -> None:
        self.value = value
        self.t_start = float(t_start)
        self.t_sample = self.t_start + self.period * self.sample_pct / 100.0
        self._started = False
        self._sampled = False

    def pop_event(self) -> tuple[str, float, int | None] | None:
        """The next thing the bench must do: `("start", t, level)` -- drive
        `level` on the node's TXD from `t` -- or `("sample", t, None)` -- read
        the bus at `t` and pass it to `fire()`. None once the node has
        stopped (it never does; a node with an empty queue listens)."""
        if self.t_start is None:
            return None
        if not self._started:
            return ("start", self.t_start, self.value)
        if not self._sampled:
            return ("sample", self.t_sample, None)
        return None

    def fire(self, kind: str, bus_level: int | None) -> None:
        """Tell the node the bench did the event `pop_event()` last returned."""
        if kind == "start":
            self._started = True
            self.now_ns = self.t_start
            self.txd = self.value
            return
        assert kind == "sample" and bus_level in (0, 1), (kind, bus_level)
        self._sampled = True
        self.now_ns = self.t_sample
        nxt = self._co.send(bus_level)
        self._open_bit(nxt, self.t_sample + self.period * (1.0 - self.sample_pct / 100.0))

    def on_edge(self, t_ns: float, level: int) -> None:
        """Hard-sync to SOF anywhere in idle. Within a frame, resync only
        on a falling edge before the sample of a recessive bit."""
        if level != 0 or self.t_start is None or self._sampled or self.t_sample is None:
            return
        # After an idle sample, t_start already points to the next bit.
        # A SOF in the intervening gap must replace that pending start.
        if not self.idle and (self.value == 0 or not self.t_start < t_ns < self.t_sample):
            return
        self.idle = False
        self.t_start = float(t_ns)
        self.t_sample = self.t_start + self.period * self.sample_pct / 100.0
        self._started = True            # the node already drives recessive

    # ------------------------------------------------- the protocol (bits)
    def _main(self):
        self._log("started", tec=self.tec, rec=self.rec, bit_ns=self.period,
                  error_passive=self.error_passive)
        while True:
            if self.queue:
                can_id, data = self.queue[0]
                self.tx_now = (can_id, bytes(data))
                why = yield from self._transmit(can_id, bytes(data))
                self.tx_now = None
                if why == "ok":
                    self.queue.pop(0)
                else:
                    yield from self._recover(why)
            else:
                yield from self._listen()

    def _transmit(self, can_id: int, data: bytes):
        self.attempts += 1
        self._log("attempt", number=self.attempts, can_id=can_id, data=list(data),
                  tec=self.tec, error_passive=self.error_passive)
        wire, _tail = encode_frame(can_id, data)
        for b in wire:
            if (yield b) != b:
                self._log("bit_error", number=self.attempts)
                return "bit"
        if (yield 1) != 1:
            self._log("bit_error", number=self.attempts, where="crc_delimiter")
            return "bit"
        ack = yield 1                  # the ACK slot: recessive from this node
        if ack == 1:
            self._log("ack_error", number=self.attempts)
            return "ack"
        for _ in range(1 + EOF_BITS):
            if (yield 1) == 0:         # ACK delimiter, EOF
                self._log("form_error", number=self.attempts, where="ack_delimiter_eof")
                return "form"
        self.tec = max(self.tec - 1, 0)
        self._log("ack_ok", number=self.attempts, can_id=can_id, data=list(data), tec=self.tec)
        self.sent.append((can_id, list(data)))
        yield from self._after_transmit()
        return "ok"

    def _recover(self, why: str):
        """Error flag, error delimiter, intermission, suspend transmission."""
        passive = self.error_passive
        passive_ack_error = passive and why == "ack"
        if not passive_ack_error:
            self.tec += 8
        self._log("error_flag", passive=passive, why=why, tec=self.tec)
        overridden = yield from self._error_flag(passive)
        # The ACK-error exception applies only if the passive flag was unopposed.
        if passive_ack_error and overridden:
            self.tec += 8
        yield from self._delimiter()
        yield from self._after_transmit()

    def _error_flag(self, passive: bool):
        """Send an error flag and return whether a dominant level was seen.
        An active flag is six dominant bits. A passive flag is recessive and
        is complete only once six consecutive equal levels have been sampled
        on the bus."""
        if not passive:
            for _ in range(FLAG_BITS):
                yield 0
            return True
        run, last, dominant = 0, None, False
        while run < FLAG_BITS:
            seen = yield 1
            dominant |= seen == 0
            run = run + 1 if seen == last else 1
            last = seen
        return dominant

    def _delimiter(self):
        run = 0
        while run < DELIM_BITS:       # eight recessive bits
            run = run + 1 if (yield 1) == 1 else 0

    def _intermission(self):
        """Three recessive bits. A dominant level at the third is a SOF (the
        frame is received; returns True). At the first or second it is an
        overload condition: overload flag, delimiter, intermission again."""
        bit = 0
        while bit < IFS_BITS:
            self.idle = bit == IFS_BITS - 1      # hard sync on an early SOF
            seen = yield 1
            self.idle = False
            if seen == 1:
                bit += 1
            elif bit == IFS_BITS - 1:
                yield from self._receive()
                return True
            else:
                self._log("overload_flag", intermission_bit=bit + 1)
                for _ in range(FLAG_BITS):
                    yield 0
                yield from self._delimiter()
                bit = 0
        return False

    def _after_transmit(self):
        """Intermission, then suspend transmission if this node is error
        passive now, at the end of it."""
        if (yield from self._intermission()):
            return
        if self.error_passive:
            for _ in range(SUSPEND_BITS):
                self.idle = True
                seen = yield 1
                self.idle = False
                if seen == 0:
                    yield from self._receive()
                    return

    def _listen(self):
        while True:
            self.idle = True
            seen = yield 1
            self.idle = False
            if seen == 0:
                yield from self._receive()
                return
            if self.queue:
                return                   # something to send, and the bus is idle

    def _receive(self):
        """A frame whose SOF has just sampled dominant."""
        body = [0]
        run, last = 1, 0
        need = 1 + ID_BITS + 3 + DLC_BITS + CRC_BITS
        rtr = 0
        while len(body) < need or run == 5:  # include any stuff bit after the CRC
            b = yield 1
            if run == 5:
                if b == last:
                    self._log("stuff_error")
                    yield from self._flag_after_rx()
                    return
                run, last = 1, b
                continue
            body.append(b)
            run = run + 1 if b == last else 1
            last = b
            if len(body) == 1 + ID_BITS + 3 + DLC_BITS:
                rtr = body[12]
                # a remote frame carries no data field, whatever its DLC says
                dlc = 0 if rtr else _data_length(body)
                need = 1 + ID_BITS + 3 + DLC_BITS + 8 * dlc + CRC_BITS
        can_id = 0
        for k in range(ID_BITS):
            can_id = (can_id << 1) | body[1 + k]
        if body[13]:
            # IDE recessive: an extended frame, which this model does not
            # decode. It takes no part and waits for the bus to go idle.
            self._log("unsupported_format", can_id=can_id)
            run = 0
            while run < 1 + EOF_BITS + IFS_BITS:
                run = run + 1 if (yield 1) == 1 else 0
            return
        dlc = 0 if rtr else _data_length(body)
        data = [sum(body[19 + 8 * m + k] << (7 - k) for k in range(8)) for m in range(dlc)]
        crc_ok = _crc15_is_zero(body)
        if (yield 1) != 1:                   # CRC delimiter
            self._log("form_error", where="crc_delimiter", can_id=can_id)
            yield from self._flag_after_rx()
            return
        if not crc_ok:
            # no acknowledge; the error flag starts after the ACK delimiter
            self._log("crc_error", can_id=can_id)
            yield 1
            yield 1
            yield from self._flag_after_rx()
            return
        yield 0                              # the ACK slot: acknowledge
        for i in range(1 + EOF_BITS):
            if (yield 1) != 1:
                self._log("form_error", where="ack_delimiter_eof", can_id=can_id)
                yield from self._flag_after_rx()
                return
        self.rec = max(self.rec - 1, 0)
        if rtr:
            self._log("remote_received", can_id=can_id)
        else:
            self._log("frame_received", can_id=can_id, data=data)
            self.received.append((can_id, list(data)))
        yield from self._intermission()

    def _flag_after_rx(self):
        passive = self.error_passive
        self.rec += 1
        self._log("error_flag", passive=passive, why="receive")
        yield from self._error_flag(passive)
        # a dominant first bit after the flag costs the receiver eight more
        seen = yield 1
        if seen == 0:
            self.rec += 8
        run = int(seen == 1)
        while run < DELIM_BITS:
            run = run + 1 if (yield 1) == 1 else 0
        yield from self._intermission()


def _data_length(body: list[int]) -> int:
    """Data bytes a data frame's DLC announces (9..15 mean eight)."""
    return min((body[15] << 3) | (body[16] << 2) | (body[17] << 1) | body[18], 8)


def _crc15_is_zero(body: list[int]) -> bool:
    """The receiver's CRC verdict: the register over SOF..CRC sequence is 0."""
    state = 0
    for b in body:
        fb = ((state >> 14) & 1) ^ b
        state = ((state << 1) & 0x7FFF) ^ (CRC15_POLY if fb else 0)
    return state == 0


def run_alone(node: CanNode, t_end_ns: float) -> list[tuple[float, int]]:
    """Step a node nobody else is on the bus with until `t_end_ns` and return
    its TXD as `(t_ns, level)` transitions from `t0_ns`. A planning and
    self-test helper: the bus is the node's own TXD, so nothing ever
    acknowledges it."""
    edges: list[tuple[float, int]] = []
    while True:
        ev = node.pop_event()
        if ev is None:
            break
        kind, t_ns, value = ev
        if t_ns > t_end_ns:
            break
        if kind == "start":
            if value != node.txd or not edges:
                edges.append((t_ns, value))
            node.fire("start", None)
        else:
            node.fire("sample", node.txd)
    return edges
