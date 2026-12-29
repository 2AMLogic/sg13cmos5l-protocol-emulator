"""Reactive I2C controller model (issue #876): a controller that answers
the SCL line.

`reference_models/i2c.py` judges a waveform and paces its own scripted
encoder, but that encoder cannot react to a target that holds SCL low: it
writes each clock as fixed points in time. A target's whole point is that
it may do exactly that (UM10204 section 3.1.9), so this module adds the
other half: a controller that **releases SCL and then waits for the
line**, samples SDA only once the line is high, and measures how long the
target kept it low.

Independence
------------
Every time the controller waits comes from NXP UM10204 Rev. 6 Table 10,
transcribed in `reference_models/i2c.py` (`UM10204_TABLE_10_NS`), times
that module's `ENCODER_MARGIN` -- never from a firmware cycle budget. A
data clock is ``ENCODER_MARGIN x t_LOW`` low and at least ``ENCODER_MARGIN
x t_HIGH`` high, widened so the whole clock also meets Table 10's ``f_SCL``
ceiling; START, repeated START and STOP hold ``t_HD;STA``, ``t_SU;STA``
and ``t_SU;STO`` the same way. Nothing here knows how many cycles a
target's poll loop takes, which is what lets a bench grade a target's
timing against the standard rather than against itself. ``i2c.py`` itself
is not modified: it is a hashed input of live records in four experiments.

Shape
-----
The controller is a plain Python generator, so it runs anywhere Python
does (the stdlib self-test drives it against the ISA model with no
simulator) and under cocotb against the RTL. It yields a :class:`Hold` --
the open-drain drive it puts on SCL and SDA, how long to keep it, and an
optional line condition to wait for -- and is resumed with a :class:`Sample`
saying what the lines were when the hold ended. Whoever drives the loop
(:class:`ControllerDriver` here, ticked once per clock) applies the drive
to the bus and decides when the hold is over. The controller never drives
a line high: like every I2C device it pulls low or lets go.

    drv = ControllerDriver(controller.run(transfers, fast_mode=False))
    pull_scl, pull_sda = drv.tick(t_ns, scl_line, sda_line)   # once per clock

A transfer is a :class:`Transfer`: an address, bytes to write, a number of
bytes to read, and whether the two are joined by a repeated START. The
controller ACKs every byte it reads except the last, which it NACKs, and
STOPs after each transfer.

What the controller reports
---------------------------
:class:`ControllerReport` is the controller's own view, for a bench to
compare with what it decoded off the wires: for every byte written,
whether the ninth clock read ACK; the bytes assembled from the bits it
sampled on reads; and for every SCL rise it waited for, ``stretch_ns`` --
how long the line stayed low after the controller released it (one tick
or none when the target does not stretch). A wait that passes
``stretch_timeout_ns`` is given up and counted in ``timeouts``: a target
that never lets go is a failure the bench must see, not a hang.

``poll_scl=False`` is the negative control: a controller that raises SCL
and samples on its own count, the way the non-polling images
(``i2c_{std,fast}_sr.asm``) do. Against a target that stretches it must
misread -- the SR bench's finding for those images, reproduced here
without re-assembling a controller.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from reference_models.i2c import (
    DATA_SHIFT_NS,
    ENCODER_MARGIN,
    minimum_ns,
    minimum_period_ns,
)

#: How long the controller waits for a released SCL before giving up on a
#: clock (ns). Generous against any Table-10 clock: 50 us is five Standard
#: periods; a target holding longer is stuck, not slow.
STRETCH_TIMEOUT_NS = 50_000.0


def _scl_high(scl: int, _sda: int) -> bool:
    return scl == 1


@dataclass(frozen=True)
class Hold:
    """The controller's open-drain drive, held until the controller is
    resumed.

    ``scl`` / ``sda``: 1 releases the line, 0 pulls it low. The hold lasts
    at least ``min_ns``. With ``until`` it then lasts until that predicate
    is true of the sampled ``(scl, sda)`` lines, or until ``timeout_ns``
    passes, whichever comes first.
    """

    scl: int
    sda: int
    min_ns: float
    until: Optional[Callable[[int, int], bool]] = None
    timeout_ns: Optional[float] = None
    tag: str = ""


@dataclass(frozen=True)
class Sample:
    """The lines as sampled when a hold ended."""

    t_ns: float
    scl: int
    sda: int
    timed_out: bool = False


@dataclass(frozen=True)
class Transfer:
    """One START ... STOP. ``write`` bytes go first, then ``read`` bytes;
    with both, ``sr`` joins them by a repeated START instead of a STOP and
    a new START."""

    address: int
    write: tuple = ()
    read: int = 0
    sr: bool = False


@dataclass
class ControllerReport:
    """The controller's own record of what it saw."""

    #: per byte written (address bytes included, as the byte on the wire):
    #: SDA at the ninth clock's rise -- True is ACK
    write_bytes: list = field(default_factory=list)
    write_acks: list = field(default_factory=list)
    #: the bytes assembled from the bits sampled on reads
    read_bytes: list = field(default_factory=list)
    #: the ACK the controller drove on each byte it read (False = NACK)
    read_acks: list = field(default_factory=list)
    #: per SCL rise the controller waited for: ns between the sample at
    #: its release and the sample at which the line was high
    stretches_ns: list = field(default_factory=list)
    #: (t_release_ns, t_rise_ns) per wait, for a bench that wants the clock
    rises: list = field(default_factory=list)
    #: times at which a wait was given up
    timeouts: list = field(default_factory=list)
    #: (t_start_ns, t_end_ns) per transfer: the sample before its START
    #: and that sample plus the bus-free time after its STOP -- a window
    #: that holds exactly one START ... STOP for `check_transfer` to grade
    windows: list = field(default_factory=list)
    t_start_ns: Optional[float] = None
    t_stop_ns: Optional[float] = None

    def stretched(self, at_least_ns: float) -> int:
        """Waits that lasted at least ``at_least_ns``: a stretched clock."""
        return sum(1 for s in self.stretches_ns if s >= at_least_ns)


class _Pacer:
    """Table 10 for one mode, with the encoder's margin."""

    def __init__(self, fast_mode):
        self.low = ENCODER_MARGIN * minimum_ns("t_LOW", fast_mode)
        self.high = max(
            ENCODER_MARGIN * minimum_ns("t_HIGH", fast_mode),
            minimum_period_ns(fast_mode) - self.low,
        )
        self.hd_sta = ENCODER_MARGIN * minimum_ns("t_HD;STA", fast_mode)
        self.su_sta = ENCODER_MARGIN * minimum_ns("t_SU;STA", fast_mode)
        self.su_sto = ENCODER_MARGIN * minimum_ns("t_SU;STO", fast_mode)
        self.buf = ENCODER_MARGIN * minimum_ns("t_BUF", fast_mode)


def _bits(byte: int) -> list:
    return [(byte >> (7 - i)) & 1 for i in range(8)]


def run(transfers, *, fast_mode, poll_scl=True,
        stretch_timeout_ns=STRETCH_TIMEOUT_NS):
    """Yield the holds of ``transfers`` in order; return a ControllerReport.

    ``fast_mode`` picks the Table 10 column, exactly as ``check_transfer``
    takes it: the caller states which mode's contract it claims to meet.
    """
    p = _Pacer(fast_mode)
    rep = ControllerReport()
    sda = 1                     # the controller's current SDA drive

    def low_phase(new_sda):
        """SCL low for t_LOW. SDA moves DATA_SHIFT_NS into the low phase,
        never on the SCL edge itself."""
        nonlocal sda
        if new_sda != sda:
            yield Hold(0, sda, DATA_SHIFT_NS)
            yield Hold(0, new_sda, p.low - DATA_SHIFT_NS)
        else:
            yield Hold(0, sda, p.low)
        sda = new_sda

    def high_phase():
        """Release SCL and hold it for t_HIGH. A polling controller is
        resumed at the rise and samples SDA there; the negative control is
        resumed at the end of its own count. Returns that sample."""
        nonlocal sda
        if not poll_scl:
            return (yield Hold(1, sda, p.high, tag="high"))
        s0 = yield Hold(1, sda, 0.0, tag="release")
        s1 = yield Hold(1, sda, 0.0, until=_scl_high,
                        timeout_ns=stretch_timeout_ns, tag="rise")
        rep.stretches_ns.append(s1.t_ns - s0.t_ns)
        rep.rises.append((s0.t_ns, s1.t_ns))
        if s1.timed_out:
            rep.timeouts.append(s1.t_ns)
        yield Hold(1, sda, p.high, tag="high")
        return s1

    def wait_line():
        """Release SCL and wait for the line before a repeated START or a
        STOP (the line, not the controller's intent, times those)."""
        if poll_scl:
            yield from high_phase()

    def write_byte(byte):
        for bit in _bits(byte):
            yield from low_phase(bit)
            s = yield from high_phase()
        yield from low_phase(1)                          # the ACK slot: SDA released
        s = yield from high_phase()
        rep.write_bytes.append(byte)
        rep.write_acks.append(s.sda == 0)

    def read_byte(last):
        bits = []
        for _ in range(8):
            yield from low_phase(1)                      # the target's bit
            s = yield from high_phase()
            bits.append(s.sda)
        yield from low_phase(0 if not last else 1)      # ACK, or NACK on the last byte
        yield from high_phase()
        value = 0
        for b in bits:
            value = (value << 1) | b
        rep.read_bytes.append(value)
        rep.read_acks.append(not last)

    def stop():
        """STOP: SDA low in a low phase, SCL high for t_SU;STO, SDA rises."""
        nonlocal sda, t_start
        yield from low_phase(0)
        yield from wait_line()
        yield Hold(1, 0, p.su_sto, tag="t_SU;STO")
        s = yield Hold(1, 1, 0.0, tag="STOP")  # SDA rises while SCL is high
        sda = 1
        rep.t_stop_ns = s.t_ns
        # the window runs through the bus-free time that follows the STOP:
        # the STOP's own edge lands a tick after the hold that drives it,
        # and the next START is a whole t_BUF later
        rep.windows.append((t_start, s.t_ns + p.buf))

    for tr in transfers:
        if not 0x08 <= tr.address <= 0x77:
            raise ValueError(
                f"address 0x{tr.address:02x} outside UM10204's valid static-address "
                "range 0x08-0x77"
            )
        if sda != 1:
            raise ValueError("a transfer must begin with SDA released (after a STOP)")
        yield Hold(1, 1, p.buf, tag="t_BUF")  # bus free time before a START
        s = yield Hold(1, 1, 0.0)
        t_start = s.t_ns
        if rep.t_start_ns is None:
            rep.t_start_ns = s.t_ns
        yield Hold(1, 0, p.hd_sta, tag="t_HD;STA")         # START
        sda = 0
        if tr.write:
            yield from write_byte(tr.address << 1)       # R/W = 0
            for b in tr.write:
                yield from write_byte(b)
        if tr.read:
            if tr.write:
                if tr.sr:
                    yield from low_phase(1)              # SDA high in the low phase
                    yield from wait_line()
                    yield Hold(1, 1, p.su_sta, tag="t_SU;STA")
                    yield Hold(1, 0, p.hd_sta, tag="t_HD;STA")   # Sr
                    sda = 0
                else:
                    yield from stop()
                    yield Hold(1, 1, p.buf, tag="t_BUF")
                    yield Hold(1, 0, p.hd_sta, tag="t_HD;STA")   # START
                    sda = 0
            yield from write_byte(tr.address << 1 | 1)   # R/W = 1
            for i in range(tr.read):
                yield from read_byte(last=(i == tr.read - 1))
        yield from stop()
    yield Hold(1, 1, p.buf, tag="t_BUF")      # bus free after the last STOP
    return rep


class ControllerDriver:
    """Ticks a controller generator once per clock and holds its drive.

    ``tick(t_ns, scl, sda)`` takes the resolved lines as sampled at that
    edge. It resumes the generator when the current hold is over (its
    ``min_ns`` has elapsed and its ``until`` is true, or it timed out) --
    as many times as the same sample satisfies -- and returns the drive now
    in effect as ``(scl, sda)``, 1 = released and 0 = pulled low. Once the
    generator has returned, ``done`` is true and ``report`` holds its
    ControllerReport. Time is the caller's: the first tick is the origin
    every ``min_ns`` is measured from, and a tick is one clock.
    """

    def __init__(self, controller):
        self.controller = controller
        self.report = None
        self.hold = None
        #: when the current hold began; the first ``tick`` sets the origin,
        #: so a session that starts late in a simulation is not raced
        self.t0 = None
        self.scl, self.sda = 1, 1
        self._begin(next(controller), None)

    @property
    def done(self):
        return self.hold is None

    def _begin(self, hold, t_ns):
        self.hold = hold
        self.t0 = t_ns
        self.scl, self.sda = hold.scl, hold.sda

    def tick(self, t_ns, scl, sda):
        if self.t0 is None:
            self.t0 = t_ns
        while self.hold is not None:
            h = self.hold
            elapsed = t_ns - self.t0
            if elapsed + 1e-9 < h.min_ns:
                break
            ready = h.until is None or bool(h.until(scl, sda))
            timed_out = (
                not ready and h.until is not None
                and h.timeout_ns is not None and elapsed >= h.timeout_ns
            )
            if not (ready or timed_out):
                break
            try:
                nxt = self.controller.send(Sample(t_ns, scl, sda, timed_out))
            except StopIteration as stop:
                self.report = stop.value
                self.hold = None
                break
            self._begin(nxt, t_ns)
        return self.scl, self.sda
