"""Independent 1-Wire DS18B20 slave model and bus-master grader (issue #447).

Written from two Maxim documents, and from nothing else:

* the DS18B20 datasheet's 1-Wire standard-speed timing table (Maxim
  Integrated, "DS18B20 Programmable Resolution 1-Wire Digital Thermometer",
  document 19-7487): reset low >= 480 us, presence delay 15..60 us after
  the reset release, presence low 60..240 us, write-1 low 1..15 us,
  write-0 low 60..120 us, slot >= 60 us with >= 1 us recovery, read-slot
  low >= 1 us with the slave's data valid within 15 us of the slot's
  falling edge;
* Maxim application note AN27 ("Understanding and Using Cyclic Redundancy
  Checks with Dallas Semiconductor iButton and 1-Wire Products") for the
  ROM CRC-8: x^8 + x^5 + x^4 + 1, reflected polynomial 0x8C, init 0, bits
  consumed LSB first. `crc8` reproduces AN27's worked example (family
  0x02, serial 1C B8 01 00 00 00 -> CRC 0xA2) and the published
  CRC-8/1-Wire check value for the string "123456789" (0xA1);
  `test_onewire_model.py` asserts both, byte-wise and bit-by-bit.

Nothing here imports from `rtl/`, `firmware/` or any bench, and nothing
knows what the firmware does: the model sees one line (DQ) and whether the
**master's** pad is pulling it low. Every other low level is the slave's
own doing, which the model knows because it is the slave.

What it is
----------
An event-driven DS18B20 plus a passive grader over the same log. The bench
feeds every `Snap` (the resolved DQ level and the master's open-drain
enable at one instant) to `Ds18b20.observe`, applies the slave's `drive`
intent to the pad model, and wakes again at `deadline`. `check()` returns
everything the bench asserts on:

* `violations` -- the master's timing, every pulse measured in ns against
  the datasheet numbers above: reset low width, reset high (release to the
  next falling edge, which is the window the master must let the presence
  pulse finish in), each slot's low width classified by protocol state
  (write-1 / write-0 / read), fall-to-fall slot length, release-to-fall
  recovery;
* `events` -- the decoded protocol: resets, presence answered, the command
  bytes (Read ROM 0x33, Skip ROM 0xCC, Convert T 0x44, Read Scratchpad
  0xBE), each ROM / scratchpad byte served and when, and how many read
  slots the conversion poll took;
* `margins` / `measured` -- the smallest distance to each limit, and the
  smallest / largest measured value of each graded quantity.

Single-drop only, like the program it grades: one device on the bus, so
Skip ROM addresses it and Read ROM returns its 8 bytes. Search ROM,
multi-drop, overdrive speed, parasitic power and the alarm search are out
of scope. The real part's 750 ms conversion is not simulated:
`busy_slots` configures how many read slots answer 0 before the 1 that
says done; the datasheet's t_CONVMAX is a property of silicon this model
does not model.

Corruption hooks (the bench's error paths): `corrupt_rom_byte` /
`corrupt_scr_byte` flip bit 0 of one served data byte while leaving the
CRC byte alone -- the signature of a bit corrupted in transit, which the
master's CRC check must catch. `present=False` is the empty bus: no
presence pulse is ever answered.

Time is nanoseconds throughout, so a bench can pass simulation time as is.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

US = 1000.0

#: Datasheet numbers, 1-Wire standard speed (ns; cycles at 20 ns in parens).
RESET_LOW_MIN_NS = 480 * US          # >= 24,000 cycles
RESET_HIGH_MIN_NS = 480 * US         # includes the presence window
RESET_LOW_GUESS_NS = 300 * US        # >= this but short: meant as a reset
PRESENCE_DELAY_MIN_NS = 15 * US      # slave: release -> pulling low
PRESENCE_DELAY_MAX_NS = 60 * US
PRESENCE_LOW_MIN_NS = 60 * US        # slave: how long it holds the pulse
PRESENCE_LOW_MAX_NS = 240 * US
WRITE1_LOW_MIN_NS = 1 * US           # master's write-1 low
WRITE1_LOW_MAX_NS = 15 * US
WRITE0_LOW_MIN_NS = 60 * US          # master's write-0 low
WRITE0_LOW_MAX_NS = 120 * US
READ_LOW_MIN_NS = 1 * US             # master's read-slot low
READ_LOW_MAX_NS = 15 * US
SLOT_MIN_NS = 60 * US                # fall -> fall
RECOVERY_MIN_NS = 1 * US             # release -> next fall
DATA_VALID_MAX_NS = 15 * US          # slave: falling edge -> data valid (t_RDV)
READ_RELEASE_MAX_NS = 60 * US        # slave: t_RDV (15 us) + t_RELEASE max (45 us)

DS18B20_FAMILY_CODE = 0x28           # DS18B20 64-bit lasered ROM byte 0
READ_ROM, SKIP_ROM, CONVERT_T, READ_SCRATCHPAD = 0x33, 0xCC, 0x44, 0xBE


def temperature_c(scratch_lsb: int, scratch_msb: int) -> float:
    """Decode DS18B20 scratchpad bytes 0..1 (12-bit two's complement, 1/16 C)."""
    raw = ((scratch_msb & 0xFF) << 8) | (scratch_lsb & 0xFF)
    if raw & 0x8000:
        raw -= 0x10000
    return raw / 16.0


def crc8(data, crc: int = 0) -> int:
    """Dallas/Maxim CRC-8 (AN27): reflected poly 0x8C, init 0, LSB first.

    Byte-wise bitwise form; accepts any iterable of ints. The CRC of a
    byte stream with its own CRC byte appended is 0 -- the property the
    master's final check relies on.
    """
    for byte in data:
        for i in range(8):
            fb = (crc & 1) ^ ((byte >> i) & 1)
            crc >>= 1
            if fb:
                crc ^= 0x8C
    return crc


@dataclass(frozen=True)
class Snap:
    """DQ at time `t` (ns): the resolved level, and whether the master's
    open-drain pad is enabled (pulling low -- a master never drives high)."""

    t: float
    dq: int
    m_oe: int  # 1 = the master's pad is on (pulling low), 0 = released


@dataclass
class Violation:
    t: float
    kind: str
    detail: str

    def __str__(self) -> str:
        return f"{self.t:.0f} ns: {self.kind}: {self.detail}"


@dataclass
class Result:
    events: List[Tuple] = field(default_factory=list)
    violations: List[Violation] = field(default_factory=list)
    #: smallest distance (ns) from a measured quantity to the limit it is
    #: held to, by name
    margins: dict = field(default_factory=dict)
    #: smallest and largest measured value (ns) of each graded quantity
    measured: dict = field(default_factory=dict)

    def kinds(self) -> List[str]:
        return sorted({v.kind for v in self.violations})

    def commands(self) -> List[int]:
        return [e[1] for e in self.events if e[0] == "cmd"]


def _bits_of(byte_list) -> List[int]:
    """A byte stream as 1-Wire sends it: LSB first, per byte."""
    out: List[int] = []
    for byte in byte_list:
        out += [(byte >> i) & 1 for i in range(8)]
    return out


class Ds18b20:
    """One DS18B20 on the bus, plus the master grader over the same log.

    Construct with the 8-byte `rom` (last byte = CRC of the first seven)
    and the 9-byte `scratchpad` (last byte = CRC of the first eight); the
    self-test holds both to that with `crc8`.
    """

    def __init__(self, rom: Tuple[int, ...], scratchpad: Tuple[int, ...],
                 busy_slots: int = 5, present: bool = True,
                 corrupt_rom_byte: Optional[int] = None,
                 corrupt_scr_byte: Optional[int] = None,
                 presence_delay_ns: float = 30 * US,
                 presence_hold_ns: float = 120 * US,
                 read_valid_ns: float = 45 * US):
        # Slave-side timing the bench may tighten to the datasheet's worst
        # case: presence starts `presence_delay_ns` after the master's
        # release (datasheet 15..60 us) and lasts `presence_hold_ns` (60..240
        # us), so the earliest-start/shortest device (15 us, 60 us) is low
        # only 60..75 us after the release; a 0 data bit is held for
        # `read_valid_ns` after the read slot's falling edge (the datasheet
        # guarantees 15 us), after which the line may read as a 1.
        self.presence_delay_ns = presence_delay_ns
        self.presence_hold_ns = presence_hold_ns
        self.read_valid_ns = read_valid_ns
        assert len(rom) == 8 and crc8(rom[:7]) == rom[7]
        assert len(scratchpad) == 9 and crc8(scratchpad[:8]) == scratchpad[8]
        self.rom = tuple(rom)
        self.scratchpad = tuple(scratchpad)
        self.busy_slots = busy_slots
        self.present = present
        # what the bus actually carries (corruption hooks flip one bit)
        self._rom_out = list(rom)
        self._scr_out = list(scratchpad)
        if corrupt_rom_byte is not None:
            self._rom_out[corrupt_rom_byte] ^= 0x01
        if corrupt_scr_byte is not None:
            self._scr_out[corrupt_scr_byte] ^= 0x01
        # --- grader state
        self.events: List[Tuple] = []
        self.violations: List[Violation] = []
        self._margins: dict = {}
        self._values: dict = {}
        # --- slave drive state
        self._pull = False
        self._pull_at: Optional[float] = None    # start pulling DQ at t
        self._release_at: Optional[float] = None  # stop pulling DQ at t
        # --- protocol state
        self._last_t: Optional[float] = None
        self._was_oe: Optional[int] = None
        self._master_low_since: Optional[float] = None
        self._reset_release: Optional[float] = None
        self._slot_fall: Optional[float] = None
        self._slot_release: Optional[float] = None
        self._saw_presence = False
        # FSM: "idle" (nothing answered) -> "command" (8 write bits) ->
        # "second" (8 more after Skip ROM) -> "read_rom" (64 bits) /
        # "poll" (read slots until a 1) / "read_scr" (72 bits) -> "idle".
        self._mode = "idle"
        self._byte: List[int] = []
        self._read_plan: List[int] = []
        self._read_name = ""            # "rom" | "scratchpad"
        self._poll_busy_left = busy_slots

    # -------------------------------------------------------------- drive
    @property
    def pull(self) -> bool:
        """Whether the slave wants DQ low right now."""
        return self._pull

    @property
    def deadline(self) -> Optional[float]:
        """The next time the slave changes its drive, or None."""
        t = self._last_t or 0.0
        nexts = [x for x in (self._pull_at, self._release_at)
                 if x is not None and x > t]
        return min(nexts) if nexts else None

    def _set_pull(self, on: bool) -> None:
        self._pull = on
        self._pull_at = None
        self._release_at = None

    def _schedule_pull(self, at: float, until: float) -> None:
        """Pull DQ low from `at` to `until` (both absolute times)."""
        self._pull = False
        self._pull_at = at
        self._release_at = until

    # ------------------------------------------------------------ observe
    def observe(self, s: Snap) -> None:
        """Feed one snapshot. The bench calls this at every change of DQ or
        of the master's enable, in time order."""
        if self._last_t is not None and s.t < self._last_t:
            return  # ignore an out-of-order replay
        t0, t1 = self._last_t, s.t
        self._last_t = s.t
        # fire scheduled slave transitions inside (t0, t1]
        if t0 is not None:
            for fire_at in sorted(x for x in (self._pull_at, self._release_at)
                                  if x is not None and t0 < x <= t1):
                if fire_at == self._pull_at:
                    self._pull = True
                else:
                    self._pull, self._release_at = False, None
        if self._was_oe is None:
            self._was_oe = s.m_oe
            return
        if s.m_oe and not self._was_oe:            # falling edge
            self._on_master_fall(t1)
        elif not s.m_oe and self._was_oe:          # release
            self._on_master_release(t1)
        self._was_oe = s.m_oe

    # ------------------------------------------------------------- grader
    def _v(self, t, kind, detail):
        self.violations.append(Violation(t, kind, detail))

    def _m(self, key, value, lo=None, hi=None):
        pair = self._values.setdefault(key, [value, value])
        pair[0], pair[1] = min(pair[0], value), max(pair[1], value)
        if lo is None and hi is None:
            return
        edges = [d for d in ((value - lo) if lo is not None else None,
                             (hi - value) if hi is not None else None)
                 if d is not None]
        m = min(edges)
        if key not in self._margins or m < self._margins[key]:
            self._margins[key] = m

    def _on_master_fall(self, t: float) -> None:
        if self._master_low_since is not None:
            return  # already low: not a new edge
        if self._slot_release is not None:
            self._m("recovery", t - self._slot_release, lo=RECOVERY_MIN_NS)
            if t - self._slot_release < RECOVERY_MIN_NS:
                self._v(t, "recovery-short",
                        f"only {t - self._slot_release:.0f} ns of recovery "
                        f"(< {RECOVERY_MIN_NS:.0f})")
        if self._slot_fall is not None:
            self._m("slot", t - self._slot_fall, lo=SLOT_MIN_NS)
            if t - self._slot_fall < SLOT_MIN_NS:
                self._v(t, "slot-too-short",
                        f"fall-to-fall {t - self._slot_fall:.0f} ns "
                        f"< {SLOT_MIN_NS:.0f}")
        if self._reset_release is not None:
            self._m("reset-high", t - self._reset_release, lo=RESET_HIGH_MIN_NS)
            if t - self._reset_release < RESET_HIGH_MIN_NS:
                self._v(t, "reset-high-short",
                        f"reset high {t - self._reset_release:.0f} ns < "
                        f"{RESET_HIGH_MIN_NS:.0f} (the presence window was "
                        "not waited out)")
            self._reset_release = None
        self._slot_fall = t
        self._master_low_since = t
        # the master owns the line from here: end any 0-bit drive
        if self._pull:
            self._set_pull(False)

    def _on_master_release(self, t: float) -> None:
        start = self._master_low_since
        self._master_low_since = None
        low = t - start if start is not None else 0.0
        self._slot_release = t
        if low >= RESET_LOW_MIN_NS:
            self._m("reset-low", low, lo=RESET_LOW_MIN_NS)
            self.events.append(("reset", t))
            self._saw_presence = False
            self._byte = []
            self._read_plan = []
            self._mode = "idle"
            self._reset_release = t
            # close the just-finished slot bookkeeping: a reset is not a slot
            self._slot_fall = None
            self._slot_release = None
            if self.present:
                delay = self.presence_delay_ns   # datasheet 15..60 us
                hold = self.presence_hold_ns     # datasheet 60..240 us
                self._schedule_pull(t + delay, t + delay + hold)
                self._saw_presence = True
                self.events.append(("presence", t))
                self._mode = "command"
            return
        if low >= RESET_LOW_GUESS_NS:
            # long enough that it was meant as a reset, too short to be one
            self._m("reset-low", low, lo=RESET_LOW_MIN_NS)
            self._v(t, "reset-low-short",
                    f"reset low {low:.0f} ns < {RESET_LOW_MIN_NS:.0f}; no "
                    "presence is answered and none was expected")
            self._slot_fall = None
            self._slot_release = None
            return
        if self._slot_fall is None:
            return
        if self._mode in ("read_rom", "poll", "read_scr"):
            self._m("read-low", low, lo=READ_LOW_MIN_NS, hi=READ_LOW_MAX_NS)
            if not READ_LOW_MIN_NS <= low <= READ_LOW_MAX_NS:
                self._v(t, "read-low-width",
                        f"read-slot low {low:.0f} ns outside "
                        f"{READ_LOW_MIN_NS:.0f}..{READ_LOW_MAX_NS:.0f}")
            self._serve_read_bit(t)
        elif self._mode in ("command", "second"):
            if low <= WRITE1_LOW_MAX_NS:
                self._m("write1-low", low, lo=WRITE1_LOW_MIN_NS, hi=WRITE1_LOW_MAX_NS)
                if low < WRITE1_LOW_MIN_NS:
                    self._v(t, "write1-low-width",
                            f"write-1 low {low:.0f} ns < {WRITE1_LOW_MIN_NS:.0f}")
                self._take_bit(1, t)
            elif low >= WRITE0_LOW_MIN_NS:
                self._m("write0-low", low, lo=WRITE0_LOW_MIN_NS, hi=WRITE0_LOW_MAX_NS)
                if low > WRITE0_LOW_MAX_NS:
                    self._v(t, "write0-low-width",
                            f"write-0 low {low:.0f} ns > {WRITE0_LOW_MAX_NS:.0f}")
                self._take_bit(0, t)
            else:
                self._m("slot-low", low)
                self._v(t, "slot-low-width",
                        f"write-slot low {low:.0f} ns is neither a write-1 "
                        f"(<= {WRITE1_LOW_MAX_NS:.0f}) nor a write-0 "
                        f"(>= {WRITE0_LOW_MIN_NS:.0f})")
        else:
            self._v(t, "stray-slot", f"a slot while idle (no presence "
                                     f"exchange): low {low:.0f} ns")

    def _take_bit(self, bit: int, t: float) -> None:
        self._byte.append(bit)
        if len(self._byte) < 8:
            return
        value = sum(b << i for i, b in enumerate(self._byte))  # LSB first
        self._byte = []
        if self._mode == "command":
            self.events.append(("cmd", value, t))
            if value == READ_ROM:
                self._read_plan = _bits_of(self._rom_out)
                self._read_name = "rom"
                self._mode = "read_rom"
            elif value == SKIP_ROM:
                self._mode = "second"
            else:
                self._v(t, "unknown-command", f"command 0x{value:02X}")
                self._mode = "idle"
            return
        # the second command byte after Skip ROM
        self.events.append(("cmd", value, t))
        if value == CONVERT_T:
            self._poll_busy_left = self.busy_slots
            self._mode = "poll"
        elif value == READ_SCRATCHPAD:
            self._read_plan = _bits_of(self._scr_out)
            self._read_name = "scratchpad"
            self._mode = "read_scr"
        else:
            self._v(t, "unknown-command", f"command 0x{value:02X}")
            self._mode = "idle"

    def _serve_read_bit(self, t: float) -> None:
        bit: int
        if self._mode == "poll":
            bit = 0 if self._poll_busy_left > 0 else 1
            if bit:
                self.events.append(("conversion-done", t))
                self._mode = "idle"   # the master resets before the next byte
            else:
                self._poll_busy_left -= 1
                self.events.append(("poll-busy", t))
        elif self._mode in ("read_rom", "read_scr"):
            if not self._read_plan:
                self._v(t, "stray-read-slot", "more read slots than bytes")
                return
            bit = self._read_plan.pop(0)
            if len(self._read_plan) % 8 == 0:    # a whole byte just finished
                served = getattr(self, "_rom_out" if self._read_name == "rom"
                                 else "_scr_out")
                done = len(served) - len(self._read_plan) // 8
                self.events.append((f"{self._read_name}-byte", served[done - 1], t))
                if not self._read_plan:
                    self._mode = "idle"
        else:
            self._v(t, "stray-read-slot", f"a read slot during {self._mode!r}")
            return
        if bit == 0:
            # pull DQ low from now until `read_valid_ns` past the slot's
            # falling edge (default 45 us, past the master's 15 us sample
            # window; the bench tightens it to the datasheet's 15 us so a
            # late sample reads a 1). Gone before the next slot either way
            # (a real part releases inside the time slot, so a transaction
            # that simply stops cannot leave the bus held)
            fall = self._slot_fall if self._slot_fall is not None else t
            self._pull = True
            self._pull_at = None                       # already pulling
            self._release_at = max(fall + self.read_valid_ns, t)
        else:
            self._set_pull(False)

    # ------------------------------------------------------------- report
    def check(self) -> Result:
        return Result(events=list(self.events), violations=list(self.violations),
                      margins=dict(self._margins), measured=dict(self._values))


# ===========================================================================
# Controller driver & DS18B20 device timing checker (issue #904)
# ===========================================================================


@dataclass(frozen=True)
class DeviceSnap:
    """Bus snapshot at time `t` (ns) for grading a DS18B20 device under test:
    resolved `dq` level, controller open-drain pull `m_oe` (1 = pulling low),
    and device open-drain pull `d_oe` (1 = pulling low)."""

    t: float
    dq: int
    m_oe: int
    d_oe: int


@dataclass
class DeviceResult:
    events: List[Tuple] = field(default_factory=list)
    violations: List[Violation] = field(default_factory=list)
    margins: dict = field(default_factory=dict)
    measured: dict = field(default_factory=dict)
    roms: List[Tuple[int, ...]] = field(default_factory=list)
    scratchpads: List[Tuple[int, ...]] = field(default_factory=list)
    temperatures_c: List[float] = field(default_factory=list)

    def kinds(self) -> List[str]:
        return sorted({v.kind for v in self.violations})

    def commands(self) -> List[int]:
        return [e[1] for e in self.events if e[0] == "cmd"]


class OneWireController:
    """Datasheet-parameterized 1-Wire single-drop controller schedule builder.

    Emits `(action, value)` step tuples (`("drive", 0|1)`, `("wait", ns)`,
    `("sample", 0)`) so both pure-Python self-tests and cocotb pad drivers
    execute the exact same datasheet timing without sharing any firmware code.
    """

    def __init__(
        self,
        *,
        reset_low_ns: float = 485 * US,
        presence_sample_ns: float = 70 * US,
        reset_high_ns: float = 485 * US,
        write1_low_ns: float = 4 * US,
        write0_low_ns: float = 62 * US,
        read_low_ns: float = 2 * US,
        read_sample_ns: float = 12 * US,
        slot_ns: float = 65 * US,
    ):
        assert reset_low_ns >= RESET_LOW_MIN_NS
        assert reset_high_ns >= RESET_HIGH_MIN_NS
        assert 0.0 < presence_sample_ns < reset_high_ns
        assert WRITE1_LOW_MIN_NS <= write1_low_ns <= WRITE1_LOW_MAX_NS
        assert WRITE0_LOW_MIN_NS <= write0_low_ns <= WRITE0_LOW_MAX_NS
        assert READ_LOW_MIN_NS <= read_low_ns <= READ_LOW_MAX_NS
        assert read_low_ns < read_sample_ns <= DATA_VALID_MAX_NS
        assert slot_ns >= SLOT_MIN_NS
        assert slot_ns - write0_low_ns >= RECOVERY_MIN_NS
        self.reset_low_ns = reset_low_ns
        self.presence_sample_ns = presence_sample_ns
        self.reset_high_ns = reset_high_ns
        self.write1_low_ns = write1_low_ns
        self.write0_low_ns = write0_low_ns
        self.read_low_ns = read_low_ns
        self.read_sample_ns = read_sample_ns
        self.slot_ns = slot_ns

    def reset_steps(self) -> List[Tuple[str, float]]:
        return [
            ("drive", 1),
            ("wait", self.reset_low_ns),
            ("drive", 0),
            ("wait", self.presence_sample_ns),
            ("sample", 0),
            ("wait", self.reset_high_ns - self.presence_sample_ns),
        ]

    def write_bit_steps(self, bit: int) -> List[Tuple[str, float]]:
        low = self.write1_low_ns if (bit & 1) else self.write0_low_ns
        return [
            ("drive", 1),
            ("wait", low),
            ("drive", 0),
            ("wait", self.slot_ns - low),
        ]

    def write_byte_steps(self, byte: int) -> List[Tuple[str, float]]:
        steps: List[Tuple[str, float]] = []
        for i in range(8):  # LSB first
            steps.extend(self.write_bit_steps((byte >> i) & 1))
        return steps

    def read_bit_steps(self) -> List[Tuple[str, float]]:
        return [
            ("drive", 1),
            ("wait", self.read_low_ns),
            ("drive", 0),
            ("wait", self.read_sample_ns - self.read_low_ns),
            ("sample", 0),
            ("wait", self.slot_ns - self.read_sample_ns),
        ]

    def read_bytes_steps(self, count: int) -> List[Tuple[str, float]]:
        steps: List[Tuple[str, float]] = []
        for _ in range(count * 8):
            steps.extend(self.read_bit_steps())
        return steps

    @staticmethod
    def pack_bytes(bits: List[int]) -> Tuple[int, ...]:
        assert len(bits) % 8 == 0
        out: List[int] = []
        for b in range(0, len(bits), 8):
            out.append(sum((bits[b + i] & 1) << i for i in range(8)))
        return tuple(out)

    def exec_reset(self, runner) -> bool:
        """Run reset + presence sample; returns True when presence (low) is seen."""
        samples = runner(self.reset_steps())
        return len(samples) == 1 and samples[0] == 0

    def exec_read_rom(self, runner) -> Tuple[int, ...]:
        runner(self.write_byte_steps(READ_ROM))
        bits = runner(self.read_bytes_steps(8))
        return self.pack_bytes(bits)

    def exec_convert_t(self, runner, *, max_polls: int = 32) -> int:
        """Send Skip ROM (0xCC) + Convert T (0x44) and poll read slots until 1."""
        runner(self.write_byte_steps(SKIP_ROM) + self.write_byte_steps(CONVERT_T))
        for n in range(1, max_polls + 1):
            bit = runner(self.read_bit_steps())[0]
            if bit == 1:
                return n
        raise AssertionError(f"DS18B20 conversion did not complete in {max_polls} read slots")

    def exec_read_scratchpad(self, runner) -> Tuple[int, ...]:
        runner(self.write_byte_steps(SKIP_ROM) + self.write_byte_steps(READ_SCRATCHPAD))
        bits = runner(self.read_bytes_steps(9))
        return self.pack_bytes(bits)


class Ds18b20DeviceChecker:
    """Passive timing and protocol grader for a DS18B20 device under test.

    Grades every device open-drain pulse against the Maxim DS18B20 datasheet
    (19-7487) standard-speed limits and Maxim AN27 CRC-8:
      - No device pull before observing a >= 480 us reset low;
      - Presence delay 15..60 us after reset release, presence low 60..240 us;
      - Zero device pulls during controller write slots;
      - Read-0 onset <= 15 us after slot fall, hold >= 15 us from slot fall,
        and release <= 60 us (15 us t_RDV + 45 us t_RELEASE) from slot fall;
      - Read ROM (0x33): 8 bytes, family 0x28, CRC-8 residual 0;
      - Skip ROM (0xCC) + Convert T (0x44): busy 0 / ready 1 read slots;
      - Skip ROM (0xCC) + Read Scratchpad (0xBE): 9 bytes, CRC-8 residual 0.
    """

    def __init__(self):
        self.events: List[Tuple] = []
        self.violations: List[Violation] = []
        self._margins: dict = {}
        self._values: dict = {}
        self.roms: List[Tuple[int, ...]] = []
        self.scratchpads: List[Tuple[int, ...]] = []
        self.temperatures_c: List[float] = []

        self._last_t: Optional[float] = None
        self._was_moe: Optional[int] = None
        self._was_doe: Optional[int] = None
        self._master_low_since: Optional[float] = None
        self._device_low_since: Optional[float] = None

        self._saw_valid_reset = False
        self._in_presence_window = False
        self._expect_presence = False
        self._saw_presence = False
        self._presence_measured = False
        self._presence_ref_t: float = 0.0

        self._mode = "idle"  # "idle" | "cmd" | "fn" | "read_rom" | "poll" | "read_scr"
        self._active_write_fall: Optional[float] = None
        self._pending_read: Optional[dict] = None
        self._rx_bits: List[int] = []
        self._tx_bits: List[int] = []

    def _v(self, t: float, kind: str, detail: str) -> None:
        self.violations.append(Violation(t, kind, detail))

    def _m(self, key: str, value: float, lo: Optional[float] = None,
           hi: Optional[float] = None) -> None:
        pair = self._values.setdefault(key, [value, value])
        pair[0], pair[1] = min(pair[0], value), max(pair[1], value)
        if lo is None and hi is None:
            return
        edges = [d for d in ((value - lo) if lo is not None else None,
                             (hi - value) if hi is not None else None)
                 if d is not None]
        m = min(edges)
        if key not in self._margins or m < self._margins[key]:
            self._margins[key] = m

    def observe(self, s: DeviceSnap) -> None:
        if self._last_t is not None and s.t < self._last_t:
            return
        self._last_t = s.t
        if self._was_moe is None:
            self._was_moe = s.m_oe
            self._was_doe = s.d_oe
            if s.m_oe:
                self._master_low_since = s.t
            if s.d_oe:
                self._device_low_since = s.t
                self._v(s.t, "stray-device-pull", "device pulling DQ low at startup")
            return

        if s.m_oe != self._was_moe:
            if s.m_oe:
                self._on_master_fall(s.t)
            else:
                self._on_master_release(s.t)
            self._was_moe = s.m_oe

        if s.d_oe != self._was_doe:
            if s.d_oe:
                self._on_device_fall(s.t)
            else:
                self._on_device_release(s.t)
            self._was_doe = s.d_oe

        if (
            self._pending_read is not None
            and self._pending_read["confirmed_slot"]
            and s.m_oe == 0
            and s.d_oe == 0
            and (s.t - self._pending_read["fall"]) >= SLOT_MIN_NS
        ):
            self._finalize_pending_read(s.t)

    def _close_presence_window(self, t: float) -> None:
        if not self._in_presence_window:
            return
        if self._expect_presence and not self._saw_presence:
            self._v(t, "missing-presence", "device did not answer presence after reset")
        elif self._saw_presence and not self._presence_measured and self._device_low_since is not None:
            width = t - self._device_low_since
            self._presence_measured = True
            self._m("presence-low", width, lo=PRESENCE_LOW_MIN_NS, hi=PRESENCE_LOW_MAX_NS)
            if not PRESENCE_LOW_MIN_NS <= width <= PRESENCE_LOW_MAX_NS:
                self._v(t, "presence-low-width",
                        f"presence held {width:.0f} ns outside "
                        f"{PRESENCE_LOW_MIN_NS:.0f}..{PRESENCE_LOW_MAX_NS:.0f}")
        self._in_presence_window = False
        self._expect_presence = False

    def _finalize_pending_read(self, now_t: float) -> None:
        pr = self._pending_read
        if pr is None:
            return
        self._pending_read = None
        if not pr["confirmed_slot"]:
            return
        fall = pr["fall"]
        if pr["pull_t"] is not None:
            rel_t = pr["rel_t"]
            end_t = rel_t if rel_t is not None else now_t
            hold = end_t - fall
            self._m("read-zero-hold", hold, lo=DATA_VALID_MAX_NS, hi=READ_RELEASE_MAX_NS)
            if hold < DATA_VALID_MAX_NS:
                self._v(end_t, "read-zero-early-release",
                        f"read-0 released {hold:.0f} ns after fall "
                        f"(< {DATA_VALID_MAX_NS:.0f} ns t_RDV)")
            if rel_t is None or hold > READ_RELEASE_MAX_NS:
                self._v(end_t, "read-zero-late-release",
                        f"read-0 held {hold:.0f} ns after fall "
                        f"(> {READ_RELEASE_MAX_NS:.0f} ns slot release ceiling)")
            bit = 0 if (pr["pull_t"] - fall) <= DATA_VALID_MAX_NS else 1
        else:
            bit = 1
        self._record_read_bit(bit, pr["rel_t"] or now_t)

    def _record_read_bit(self, bit: int, t: float) -> None:
        if self._mode == "poll":
            if bit == 0:
                self.events.append(("poll-busy", t))
            else:
                self.events.append(("conversion-done", t))
            return
        if self._mode not in ("read_rom", "read_scr"):
            return
        self._tx_bits.append(bit)
        need_bytes = 8 if self._mode == "read_rom" else 9
        if len(self._tx_bits) % 8 == 0:
            b_idx = len(self._tx_bits) - 8
            byte_val = sum(self._tx_bits[b_idx + i] << i for i in range(8))
            tag = "rom-byte" if self._mode == "read_rom" else "scratchpad-byte"
            self.events.append((tag, byte_val, t))
        if len(self._tx_bits) < need_bytes * 8:
            return
        packed = OneWireController.pack_bytes(self._tx_bits)
        self._tx_bits = []
        if self._mode == "read_rom":
            self.roms.append(packed)
            self.events.append(("rom", packed, t))
            if packed[0] != DS18B20_FAMILY_CODE:
                self._v(t, "rom-family",
                        f"ROM family 0x{packed[0]:02X} != 0x{DS18B20_FAMILY_CODE:02X}")
            if crc8(packed) != 0:
                self._v(t, "rom-crc",
                        f"ROM CRC-8 residual 0x{crc8(packed):02X} != 0x00 ({packed})")
        else:
            self.scratchpads.append(packed)
            temp_c = temperature_c(packed[0], packed[1])
            self.temperatures_c.append(temp_c)
            self.events.append(("scratchpad", packed, temp_c, t))
            if crc8(packed) != 0:
                self._v(t, "scratchpad-crc",
                        f"scratchpad CRC-8 residual 0x{crc8(packed):02X} != 0x00 ({packed})")
        self._mode = "idle"

    def _on_master_fall(self, t: float) -> None:
        if self._master_low_since is not None:
            return
        self._close_presence_window(t)
        self._finalize_pending_read(t)
        self._master_low_since = t
        self._active_write_fall = None
        if not self._saw_valid_reset:
            return
        if self._mode in ("read_rom", "poll", "read_scr"):
            self._pending_read = {
                "fall": t,
                "confirmed_slot": False,
                "pulls": 0,
                "pull_t": None,
                "rel_t": None,
            }
        elif self._mode in ("cmd", "fn"):
            self._active_write_fall = t

    def _on_master_release(self, t: float) -> None:
        start = self._master_low_since
        self._master_low_since = None
        low = t - start if start is not None else 0.0
        if low >= RESET_LOW_MIN_NS:
            # A >= 480 us reset cancels any in-progress command or read reply.
            self._pending_read = None
            self._active_write_fall = None
            self._saw_valid_reset = True
            self._in_presence_window = True
            self._expect_presence = True
            self._saw_presence = False
            self._presence_measured = False
            self._presence_ref_t = t
            self._rx_bits = []
            self._tx_bits = []
            self._mode = "cmd"
            self.events.append(("reset", t))
            return
        if low >= RESET_LOW_GUESS_NS:
            self._pending_read = None
            self._active_write_fall = None
            self._in_presence_window = False
            self._expect_presence = False
            self._mode = "idle"
            return
        if not self._saw_valid_reset:
            return
        if self._pending_read is not None:
            self._pending_read["confirmed_slot"] = True
        elif self._mode in ("cmd", "fn") and self._active_write_fall is not None:
            if low <= WRITE1_LOW_MAX_NS:
                self._take_cmd_bit(1, t)
            elif low >= WRITE0_LOW_MIN_NS:
                self._take_cmd_bit(0, t)

    def _take_cmd_bit(self, bit: int, t: float) -> None:
        self._rx_bits.append(bit)
        if len(self._rx_bits) < 8:
            return
        val = sum(b << i for i, b in enumerate(self._rx_bits))
        self._rx_bits = []
        self.events.append(("cmd", val, t))
        if self._mode == "cmd":
            if val == READ_ROM:
                self._tx_bits = []
                self._mode = "read_rom"
            elif val == SKIP_ROM:
                self._mode = "fn"
            else:
                self._mode = "idle"
        elif self._mode == "fn":
            if val == CONVERT_T:
                self._mode = "poll"
            elif val == READ_SCRATCHPAD:
                self._tx_bits = []
                self._mode = "read_scr"
            else:
                self._mode = "idle"

    def _on_device_fall(self, t: float) -> None:
        self._device_low_since = t
        if not self._saw_valid_reset:
            self._v(t, "stray-device-pull",
                    "device pulled DQ low before observing a >= 480 us reset")
            return
        if self._in_presence_window:
            if self._saw_presence:
                self._v(t, "extra-presence-pulse",
                        "device emitted more than one presence pulse in one reset window")
                return
            self._saw_presence = True
            delay = t - self._presence_ref_t
            self.events.append(("presence-start", delay, t))
            self._m("presence-delay", delay,
                    lo=PRESENCE_DELAY_MIN_NS, hi=PRESENCE_DELAY_MAX_NS)
            if not PRESENCE_DELAY_MIN_NS <= delay <= PRESENCE_DELAY_MAX_NS:
                self._v(t, "presence-delay",
                        f"presence started {delay:.0f} ns after release, outside "
                        f"{PRESENCE_DELAY_MIN_NS:.0f}..{PRESENCE_DELAY_MAX_NS:.0f}")
            return
        if self._pending_read is not None:
            self._pending_read["pulls"] += 1
            if self._pending_read["pulls"] > 1:
                self._v(t, "read-multiple-pulls",
                        "device pulled DQ low multiple times in one read slot")
                return
            self._pending_read["pull_t"] = t
            onset = t - self._pending_read["fall"]
            self._m("read-zero-onset", onset, hi=DATA_VALID_MAX_NS)
            if onset > DATA_VALID_MAX_NS:
                self._v(t, "read-zero-late-onset",
                        f"read-0 pulled {onset:.0f} ns after fall "
                        f"(> {DATA_VALID_MAX_NS:.0f} ns t_RDV)")
            return
        if self._active_write_fall is not None:
            self._v(t, "device-pull-in-write-slot",
                    "device pulled DQ low during a controller write slot")
            return
        self._v(t, "stray-device-pull",
                f"unprompted device pull on DQ in mode {self._mode!r}")

    def _on_device_release(self, t: float) -> None:
        d_start = self._device_low_since
        self._device_low_since = None
        if self._in_presence_window and self._saw_presence and not self._presence_measured:
            self._presence_measured = True
            width = t - (d_start if d_start is not None else t)
            self.events.append(("presence", width, t))
            self._m("presence-low", width,
                    lo=PRESENCE_LOW_MIN_NS, hi=PRESENCE_LOW_MAX_NS)
            if not PRESENCE_LOW_MIN_NS <= width <= PRESENCE_LOW_MAX_NS:
                self._v(t, "presence-low-width",
                        f"presence held {width:.0f} ns, outside "
                        f"{PRESENCE_LOW_MIN_NS:.0f}..{PRESENCE_LOW_MAX_NS:.0f}")
            return
        if (self._pending_read is not None
                and self._pending_read["pull_t"] is not None
                and self._pending_read["rel_t"] is None):
            self._pending_read["rel_t"] = t

    def check(self) -> DeviceResult:
        now_t = self._last_t if self._last_t is not None else 0.0
        self._close_presence_window(now_t)
        self._finalize_pending_read(now_t)
        return DeviceResult(
            events=list(self.events),
            violations=list(self.violations),
            margins=dict(self._margins),
            measured=dict(self._values),
            roms=list(self.roms),
            scratchpads=list(self.scratchpads),
            temperatures_c=list(self.temperatures_c),
        )
