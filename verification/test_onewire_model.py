#!/usr/bin/env python3
"""Self-test for `verification/reference_models/onewire.py` (issue #447).

Pure stdlib: a synthetic master drives the model over a resolved single
line (DQ = 0 when the master's pad or the slave pulls, else the pull-up),
and every graded quantity is pushed to both sides of its datasheet limit
so the grader is seen to fail. The CRC is held to two published values:
Maxim AN27's worked ROM example (family 0x02, serial 1C B8 01 00 00 00 ->
CRC 0xA2) and the CRC-8/1-Wire check string "123456789" -> 0xA1, plus the
append-CRC property the master's final check relies on.

The bench's fixed bus constants live here too, once: the ROM (a DS18B20
family code, 0x28) and the scratchpad (the datasheet's own +25.0625 C
example, 0x0191, 12-bit config 0x7F), each closed with its own CRC byte.

Usage:
    python3 verification/test_onewire_model.py
Exit codes: 0 pass, 1 at least one case failed.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from reference_models.onewire import (  # noqa: E402
    Ds18b20, Snap, crc8,
    DeviceSnap, Ds18b20DeviceChecker, OneWireController, temperature_c,
    RESET_LOW_MIN_NS, SLOT_MIN_NS, RECOVERY_MIN_NS, WRITE1_LOW_MAX_NS,
    WRITE0_LOW_MIN_NS, READ_LOW_MAX_NS, READ_LOW_MIN_NS, WRITE1_LOW_MIN_NS,
    PRESENCE_DELAY_MIN_NS, PRESENCE_DELAY_MAX_NS,
    PRESENCE_LOW_MIN_NS, PRESENCE_LOW_MAX_NS,
    DATA_VALID_MAX_NS, READ_RELEASE_MAX_NS, DS18B20_FAMILY_CODE,
)

US = 1000.0

#: The bench bus, fixed: DS18B20 family 0x28, serial, CRC (crc8 closes it).
ROM = (0x28, 0x8E, 0x2F, 0x43, 0x01, 0x0C, 0x00, 0xFE)
#: The datasheet's +25.0625 C example (0x0191), TH 75, TL 70, 12-bit
#: resolution 0x7F, the three reserved 0xFF bytes, CRC.
SCRATCHPAD = (0x91, 0x01, 0x4B, 0x46, 0x7F, 0xFF, 0xFF, 0xFF, 0x14)
BUSY_SLOTS = 3

CASES: list = []


def case(name):
    def deco(fn):
        CASES.append((name, fn))
        return fn
    return deco


class Bus:
    """One resolved DQ line: low when the master or the slave pulls it."""

    def __init__(self, slave: Ds18b20):
        self.t = 0.0
        self.m_oe = 0
        self.slave = slave
        self.slave.observe(self._snap())   # baseline: idle line, released

    def level(self) -> int:
        return 0 if (self.m_oe or self.slave.pull) else 1

    def _snap(self):
        return Snap(self.t, self.level(), self.m_oe)

    def advance(self, dt: float) -> None:
        end = self.t + dt
        while self.t < end:
            d = self.slave.deadline
            nxt = min(end, d) if d is not None else end
            self.t = nxt
            self.slave.observe(self._snap())

    def low(self, width: float) -> None:
        self.m_oe = 1
        self.slave.observe(self._snap())
        self.advance(width)
        self.m_oe = 0
        self.slave.observe(self._snap())


def write_slot(bus: Bus, bit: int, low_ns: float = None,
               slot_ns: float = 62_000.0) -> None:
    low = low_ns if low_ns is not None else (2_000.0 if bit else 61_000.0)
    bus.low(low)
    bus.advance(slot_ns - low)


def read_slot(bus: Bus, low_ns: float = 2_000.0,
              slot_ns: float = 62_000.0) -> int:
    """One read slot; returns the served bit (the resolved level once the
    master has released)."""
    bus.low(low_ns)
    bit = bus.level()
    bus.advance(slot_ns - low_ns)
    return bit


def send_byte(bus: Bus, byte: int, *, w1_low: float | None = None) -> None:
    for i in range(8):                      # 1-Wire sends LSB first
        bit = (byte >> i) & 1
        write_slot(bus, bit, low_ns=w1_low if bit else None)


def reset(bus: Bus, low_ns: float = RESET_LOW_MIN_NS) -> None:
    bus.low(low_ns)
    bus.advance(RESET_LOW_MIN_NS)           # the presence window


# ---------------------------------------------------------------- CRC


@case("crc8: AN27 worked example, check string, append-CRC property")
def _():
    assert crc8((0x02, 0x1C, 0xB8, 0x01, 0x00, 0x00, 0x00)) == 0xA2
    assert crc8(b"123456789") == 0xA1
    rom7 = ROM[:7]
    assert crc8(list(rom7) + [crc8(rom7)]) == 0
    scr8 = SCRATCHPAD[:8]
    assert crc8(list(scr8) + [crc8(scr8)]) == 0
    # bit-by-bit (the firmware's incremental form) == byte-wise
    crc = 0
    for byte in rom7:
        for i in range(8):
            fb = (crc & 1) ^ ((byte >> i) & 1)
            crc >>= 1
            crc ^= 0x8C if fb else 0
    assert crc == crc8(rom7)


@case("bench constants are closed: ROM and scratchpad CRC bytes")
def _():
    assert crc8(ROM[:7]) == ROM[7]
    assert crc8(SCRATCHPAD[:8]) == SCRATCHPAD[8]


# ------------------------------------------------------- the happy path


def run_transaction(slave: Ds18b20, *, w1_low: float | None = None,
                    reset_low: float = RESET_LOW_MIN_NS) -> None:
    """The bench's whole transaction with datasheet-legal timing."""
    bus = Bus(slave)
    reset(bus, reset_low)
    send_byte(bus, 0x33, w1_low=w1_low)
    for _ in range(len(ROM) * 8):
        read_slot(bus)
    reset(bus, reset_low)
    send_byte(bus, 0xCC, w1_low=w1_low)
    send_byte(bus, 0x44, w1_low=w1_low)
    polls = 0
    while read_slot(bus) == 0:
        polls += 1
        assert polls < 20, "the slave never finished converting"
    reset(bus, reset_low)
    send_byte(bus, 0xCC, w1_low=w1_low)
    send_byte(bus, 0xBE, w1_low=w1_low)
    for _ in range(len(SCRATCHPAD) * 8):
        read_slot(bus)


@case("happy path: decode, no violations, margins, measured widths")
def _():
    slave = Ds18b20(ROM, SCRATCHPAD, busy_slots=BUSY_SLOTS)
    run_transaction(slave)
    r = slave.check()
    assert r.violations == [], [str(v) for v in r.violations]
    assert r.commands() == [0x33, 0xCC, 0x44, 0xCC, 0xBE]
    assert [e[1] for e in r.events if e[0] == "rom-byte"] == list(ROM)
    assert [e[1] for e in r.events if e[0] == "scratchpad-byte"] == list(SCRATCHPAD)
    assert sum(1 for e in r.events if e[0] == "poll-busy") == BUSY_SLOTS
    assert sum(1 for e in r.events if e[0] == "conversion-done") == 1
    assert sum(1 for e in r.events if e[0] == "presence") == 3
    assert min(r.margins.values()) >= 0    # reset-low sits exactly on 480 us
    lo, hi = r.measured["reset-low"]
    assert lo == hi == RESET_LOW_MIN_NS
    lo, hi = r.measured["write1-low"]
    assert WRITE1_LOW_MIN_NS <= lo and hi <= WRITE1_LOW_MAX_NS
    lo, hi = r.measured["write0-low"]
    assert WRITE0_LOW_MIN_NS <= lo and hi <= 120_000.0
    lo, hi = r.measured["read-low"]
    assert READ_LOW_MIN_NS <= lo and hi <= READ_LOW_MAX_NS
    lo, hi = r.measured["slot"]
    assert lo >= SLOT_MIN_NS
    lo, hi = r.measured["recovery"]
    assert lo >= RECOVERY_MIN_NS


@case("read slot: the slave's 0 bit is on the line within 15 us of the fall")
def _():
    slave = Ds18b20(ROM, SCRATCHPAD, busy_slots=1)
    bus = Bus(slave)
    reset(bus)
    send_byte(bus, 0xCC)
    send_byte(bus, 0x44)
    assert read_slot(bus) == 0 and read_slot(bus) == 1   # busy, then done
    # ROM bit 0 of byte 0 (0x28): LSB-first first bit is 0 -> line goes low
    slave2 = Ds18b20(ROM, SCRATCHPAD)
    bus2 = Bus(slave2)
    reset(bus2)
    send_byte(bus2, 0x33)
    t_fall = bus2.t
    bus2.low(2_000.0)                    # the master's read low
    t_rel = bus2.t
    assert slave2.pull, "a served 0 bit must pull DQ low"
    assert t_rel - t_fall <= 15_000.0    # data valid from the falling edge


@case("presence: pulled 30 us after the release, held 120 us")
def _():
    slave = Ds18b20(ROM, SCRATCHPAD)
    bus = Bus(slave)
    bus.low(RESET_LOW_MIN_NS)
    assert not slave.pull                # not yet: inside the delay window
    bus.advance(30 * US)
    assert slave.pull
    bus.advance(120 * US)
    assert not slave.pull


@case("worst-case presence (15 us start, 60 us hold) is low only 60..75 us after the release")
def _():
    slave = Ds18b20(ROM, SCRATCHPAD, presence_delay_ns=15 * US, presence_hold_ns=60 * US)
    bus = Bus(slave)
    bus.low(RESET_LOW_MIN_NS)
    bus.advance(14 * US)
    assert not slave.pull
    bus.advance(2 * US)                  # 16 us after the release
    assert slave.pull
    bus.advance(58 * US)                 # 74 us: still low
    assert slave.pull
    bus.advance(2 * US)                  # 76 us: gone, a late sample reads 1
    assert not slave.pull and bus.level() == 1


@case("tight read validity: a served 0 is held 15 us from the fall, then released")
def _():
    slave = Ds18b20(ROM, SCRATCHPAD, read_valid_ns=15 * US)
    bus = Bus(slave)
    reset(bus)
    send_byte(bus, 0x33)
    assert ROM[0] & 1 == 0               # first served bit (0x28, LSB first) is 0
    bus.low(2_000.0)                     # the master's read low
    assert slave.pull, "a served 0 bit must pull DQ low"
    bus.advance(12 * US)                 # 14 us after the fall
    assert slave.pull
    bus.advance(2 * US)                  # 16 us after the fall: a late sample sees a 1
    assert not slave.pull and bus.level() == 1


# --------------------------------------------------------- the dark path


@case("reset low 479.9 us: flagged, no presence answered")
def _():
    slave = Ds18b20(ROM, SCRATCHPAD)
    run_transaction(slave, reset_low=RESET_LOW_MIN_NS - 100.0)
    r = slave.check()
    assert "reset-low-short" in r.kinds(), r.kinds()
    assert not [e for e in r.events if e[0] == "presence"]


@case("empty bus: no presence, and the master's reset is still graded")
def _():
    slave = Ds18b20(ROM, SCRATCHPAD, present=False)
    bus = Bus(slave)
    reset(bus)
    r = slave.check()
    assert [e[0] for e in r.events] == ["reset"]
    assert r.violations == []
    assert not slave.pull


@case("write-1 low at the 15 us bound passes, 15.5 us fails")
def _():
    slave = Ds18b20(ROM, SCRATCHPAD)
    run_transaction(slave, w1_low=15_000.0)
    assert slave.check().violations == []
    slave = Ds18b20(ROM, SCRATCHPAD)
    run_transaction(slave, w1_low=15_500.0)
    assert "slot-low-width" in slave.check().kinds()


@case("write-0 low 59.5 us: neither a 1 nor a 0")
def _():
    slave = Ds18b20(ROM, SCRATCHPAD)
    bus = Bus(slave)
    reset(bus)
    write_slot(bus, 0, low_ns=59_500.0)
    assert "slot-low-width" in slave.check().kinds()


@case("read-slot low 16 us: too long for a read")
def _():
    slave = Ds18b20(ROM, SCRATCHPAD)
    bus = Bus(slave)
    reset(bus)
    send_byte(bus, 0x33)
    read_slot(bus, low_ns=16_000.0)
    assert "read-low-width" in slave.check().kinds()


@case("slot 59 us fall-to-fall and 0.5 us recovery: both flagged")
def _():
    slave = Ds18b20(ROM, SCRATCHPAD)
    bus = Bus(slave)
    reset(bus)
    send_byte(bus, 0xCC)
    write_slot(bus, 1, slot_ns=59_000.0)
    write_slot(bus, 0, low_ns=60_500.0, slot_ns=61_000.0)
    write_slot(bus, 1)                    # falling edge measures the 0.5 us recovery
    r = slave.check()
    assert r.kinds() == ["recovery-short", "slot-too-short"], r.kinds()
    assert r.measured["recovery"][0] == 500.0, r.measured["recovery"]


@case("reset high 479 us: the presence window was not waited out")
def _():
    slave = Ds18b20(ROM, SCRATCHPAD)
    bus = Bus(slave)
    bus.low(RESET_LOW_MIN_NS)             # a legal reset ...
    bus.advance(RESET_LOW_MIN_NS - 1_000.0)
    bus.low(2_000.0)                      # ... but the next slot falls 1 us early
    assert "reset-high-short" in slave.check().kinds()


@case("corruption hooks flip one served byte, not the CRC byte")
def _():
    slave = Ds18b20(ROM, SCRATCHPAD, corrupt_scr_byte=0)
    run_transaction(slave)
    served = [e[1] for e in slave.check().events if e[0] == "scratchpad-byte"]
    assert served[0] == SCRATCHPAD[0] ^ 0x01
    assert served[8] == SCRATCHPAD[8]
    assert crc8(served) != 0             # what the master's check must catch
    slave = Ds18b20(ROM, SCRATCHPAD, corrupt_rom_byte=7)
    run_transaction(slave)
    served = [e[1] for e in slave.check().events if e[0] == "rom-byte"]
    assert served[7] == ROM[7] ^ 0x01 and crc8(served) != 0


# ------------------------------------ controller driver & device grader


class SyntheticDeviceBus:
    """One resolved DQ wire driven by `OneWireController` and a synthetic
    DS18B20 device under test, observed at every edge by
    `Ds18b20DeviceChecker`."""

    def __init__(
        self,
        ctrl: OneWireController,
        checker: Ds18b20DeviceChecker,
        *,
        rom: tuple[int, ...] = ROM,
        scratchpads: tuple[tuple[int, ...], ...] = (
            SCRATCHPAD,
            (0x96, 0x01, 0x4B, 0x46, 0x7F, 0xFF, 0xFF, 0xFF,
             crc8((0x96, 0x01, 0x4B, 0x46, 0x7F, 0xFF, 0xFF, 0xFF))),
        ),
        busy_slots: int = 2,
        present: bool = True,
        presence_delay_ns: float = 30 * US,
        presence_low_ns: float = 120 * US,
        read_zero_onset_ns: float = 0.2 * US,
        read_zero_hold_ns: float = 25 * US,
        pull_in_write: bool = False,
        stray_pull_before_reset: bool = False,
    ):
        self.t = 0.0
        self.ctrl = ctrl
        self.checker = checker
        self.rom = rom
        self.scratchpads = scratchpads
        self.scr_idx = 0
        self.busy_slots = busy_slots
        self.present = present
        self.presence_delay_ns = presence_delay_ns
        self.presence_low_ns = presence_low_ns
        self.read_zero_onset_ns = read_zero_onset_ns
        self.read_zero_hold_ns = read_zero_hold_ns
        self.pull_in_write = pull_in_write
        self.stray_pull_before_reset = stray_pull_before_reset

        self.m_oe = 0
        self.d_oe = 0
        self._d_pull_at: float | None = None
        self._d_rel_at: float | None = None
        self._saw_valid_reset = False
        self._m_low_since: float | None = None
        self._mode = "idle"
        self._rx_bits: list[int] = []
        self._tx_bits: list[int] = []
        self._busy_left = 0
        self._sample_write_at: float | None = None

        self.checker.observe(self._snap())

    def level(self) -> int:
        return 0 if (self.m_oe or self.d_oe) else 1

    def _snap(self) -> DeviceSnap:
        return DeviceSnap(t=self.t, dq=self.level(), m_oe=self.m_oe, d_oe=self.d_oe)

    def _schedule_device_pull(self, start_t: float, end_t: float) -> None:
        if start_t <= self.t:
            self.d_oe = 1
            self._d_pull_at = None
        else:
            self._d_pull_at = start_t
        self._d_rel_at = end_t

    def _on_master_fall(self) -> None:
        self._m_low_since = self.t
        if not self._saw_valid_reset:
            if self.stray_pull_before_reset:
                self._schedule_device_pull(self.t + 1 * US, self.t + 10 * US)
            return
        if self._mode in ("cmd", "fn"):
            self._sample_write_at = self.t + 30 * US
            if self.pull_in_write:
                self._schedule_device_pull(self.t + 5 * US, self.t + 12 * US)
        elif self._mode == "poll":
            bit = 0 if self._busy_left > 0 else 1
            if self._busy_left > 0:
                self._busy_left -= 1
            if bit == 0:
                self._schedule_device_pull(
                    self.t + self.read_zero_onset_ns,
                    self.t + self.read_zero_hold_ns,
                )
        elif self._mode == "tx":
            if self._tx_bits:
                bit = self._tx_bits.pop(0)
                if bit == 0:
                    self._schedule_device_pull(
                        self.t + self.read_zero_onset_ns,
                        self.t + self.read_zero_hold_ns,
                    )
                if not self._tx_bits:
                    self._mode = "idle"

    def _on_master_release(self) -> None:
        low = self.t - (self._m_low_since if self._m_low_since is not None else self.t)
        self._m_low_since = None
        if low >= RESET_LOW_MIN_NS:
            self._saw_valid_reset = True
            self._sample_write_at = None
            self._rx_bits = []
            self._tx_bits = []
            self._mode = "cmd"
            if self.present:
                self._schedule_device_pull(
                    self.t + self.presence_delay_ns,
                    self.t + self.presence_delay_ns + self.presence_low_ns,
                )

    def _on_write_sample(self) -> None:
        if self._m_low_since is not None and (self.t - self._m_low_since) >= 25 * US:
            bit = 0
        else:
            bit = 1
        self._rx_bits.append(bit)
        if len(self._rx_bits) < 8:
            return
        val = sum(b << i for i, b in enumerate(self._rx_bits))
        self._rx_bits = []
        if self._mode == "cmd":
            if val == 0x33:
                self._tx_bits = [(b >> i) & 1 for b in self.rom for i in range(8)]
                self._mode = "tx"
            elif val == 0xCC:
                self._mode = "fn"
            else:
                self._mode = "idle"
        elif self._mode == "fn":
            if val == 0x44:
                self._busy_left = self.busy_slots
                self._mode = "poll"
            elif val == 0xBE:
                scr = self.scratchpads[self.scr_idx % len(self.scratchpads)]
                self.scr_idx += 1
                self._tx_bits = [(b >> i) & 1 for b in scr for i in range(8)]
                self._mode = "tx"
            else:
                self._mode = "idle"

    def set_master_oe(self, oe: int) -> None:
        if oe == self.m_oe:
            return
        self.m_oe = oe
        if oe:
            self._on_master_fall()
        else:
            self._on_master_release()
        self.checker.observe(self._snap())

    def advance(self, dt: float) -> None:
        end = self.t + dt
        while self.t < end:
            candidates = [end]
            for ev_t in (self._d_pull_at, self._d_rel_at, self._sample_write_at):
                if ev_t is not None and self.t < ev_t <= end:
                    candidates.append(ev_t)
            nxt = min(candidates)
            self.t = nxt
            changed = False
            if self._sample_write_at is not None and self.t >= self._sample_write_at:
                self._sample_write_at = None
                self._on_write_sample()
            if self._d_pull_at is not None and self.t >= self._d_pull_at:
                self._d_pull_at = None
                if self.d_oe != 1:
                    self.d_oe = 1
                    changed = True
            if self._d_rel_at is not None and self.t >= self._d_rel_at:
                self._d_rel_at = None
                if self.d_oe != 0:
                    self.d_oe = 0
                    changed = True
            if changed or self.t == end:
                self.checker.observe(self._snap())


def run_controller_op(bus: SyntheticDeviceBus, steps) -> list[int]:
    """Execute a `OneWireController` generator/step schedule against `bus`."""
    samples: list[int] = []
    for action, value in steps:
        if action == "drive":
            bus.set_master_oe(int(value))
        elif action == "wait":
            bus.advance(float(value))
        elif action == "sample":
            samples.append(bus.level())
        else:
            raise AssertionError(f"unknown controller action {action!r}")
    return samples


@case("temperature_c: datasheet Table 1 signed two's-complement points")
def _():
    for lsb, msb, want in (
        (0xD0, 0x07, 125.0),
        (0x50, 0x05, 85.0),
        (0x91, 0x01, 25.0625),
        (0x08, 0x00, 0.5),
        (0x00, 0x00, 0.0),
        (0xF8, 0xFF, -0.5),
        (0x5E, 0xFF, -10.125),
        (0x6F, 0xFE, -25.0625),
        (0x90, 0xFC, -55.0),
    ):
        assert temperature_c(lsb, msb) == want


@case("device grader happy path: ROM, Convert T, two changing scratchpad reads")
def _():
    ctrl = OneWireController()
    checker = Ds18b20DeviceChecker()
    scr2 = (0x96, 0x01, 0x4B, 0x46, 0x7F, 0xFF, 0xFF, 0xFF,
            crc8((0x96, 0x01, 0x4B, 0x46, 0x7F, 0xFF, 0xFF, 0xFF)))
    bus = SyntheticDeviceBus(ctrl, checker, scratchpads=(SCRATCHPAD, scr2), busy_slots=2)

    assert ctrl.exec_reset(lambda steps: run_controller_op(bus, steps)) is True
    rom = ctrl.exec_read_rom(lambda steps: run_controller_op(bus, steps))
    assert rom == ROM and rom[0] == DS18B20_FAMILY_CODE and crc8(rom) == 0

    assert ctrl.exec_reset(lambda steps: run_controller_op(bus, steps)) is True
    polls = ctrl.exec_convert_t(lambda steps: run_controller_op(bus, steps))
    assert polls == 3  # 2 busy zeros, then 1 ready one

    assert ctrl.exec_reset(lambda steps: run_controller_op(bus, steps)) is True
    s1 = ctrl.exec_read_scratchpad(lambda steps: run_controller_op(bus, steps))
    assert ctrl.exec_reset(lambda steps: run_controller_op(bus, steps)) is True
    s2 = ctrl.exec_read_scratchpad(lambda steps: run_controller_op(bus, steps))

    assert s1 == SCRATCHPAD and s2 == scr2
    assert crc8(s1) == 0 and crc8(s2) == 0
    assert temperature_c(s1[0], s1[1]) != temperature_c(s2[0], s2[1])

    res = checker.check()
    assert res.violations == [], [str(v) for v in res.violations]
    assert res.roms == [ROM]
    assert res.scratchpads == [SCRATCHPAD, scr2]
    assert res.temperatures_c == [25.0625, 25.375]
    assert min(res.margins.values()) >= 0.0


@case("device grader mid-traffic start: ignores pre-reset traffic, flags stray pull")
def _():
    ctrl = OneWireController()
    checker = Ds18b20DeviceChecker()
    bus = SyntheticDeviceBus(ctrl, checker)
    # Mid-traffic write slots + a 470 us short low pulse before any valid >= 480 us reset
    run_controller_op(bus, ctrl.write_byte_steps(0x33))
    run_controller_op(bus, [("drive", 1), ("wait", 470 * US), ("drive", 0), ("wait", 200 * US)])
    assert checker.check().violations == []
    # Then a real >= 480 us reset succeeds cleanly
    assert ctrl.exec_reset(lambda steps: run_controller_op(bus, steps)) is True
    assert checker.check().violations == []

    # Broken device that pulls DQ before observing a >= 480 us reset is rejected
    checker_bad = Ds18b20DeviceChecker()
    bus_bad = SyntheticDeviceBus(ctrl, checker_bad, stray_pull_before_reset=True)
    run_controller_op(bus_bad, ctrl.write_byte_steps(0xCC))
    assert "stray-device-pull" in checker_bad.check().kinds()


@case("device grader presence boundaries: missing, delay 15..60 us, width 60..240 us")
def _():
    ctrl = OneWireController()

    # Missing presence
    chk = Ds18b20DeviceChecker()
    bus = SyntheticDeviceBus(ctrl, chk, present=False)
    assert ctrl.exec_reset(lambda steps: run_controller_op(bus, steps)) is False
    assert "missing-presence" in chk.check().kinds()

    # Presence delay bounds: 15 us and 60 us pass; 14.5 us and 60.5 us fail
    for d_ns, ok in (
        (PRESENCE_DELAY_MIN_NS, True),
        (PRESENCE_DELAY_MAX_NS, True),
        (PRESENCE_DELAY_MIN_NS - 500.0, False),
        (PRESENCE_DELAY_MAX_NS + 500.0, False),
    ):
        chk = Ds18b20DeviceChecker()
        bus = SyntheticDeviceBus(ctrl, chk, presence_delay_ns=d_ns, presence_low_ns=60 * US)
        ctrl.exec_reset(lambda steps: run_controller_op(bus, steps))
        assert ("presence-delay" not in chk.check().kinds()) == ok, (d_ns, chk.check().kinds())

    # Presence width bounds: 60 us and 240 us pass; 59.5 us and 240.5 us fail
    for w_ns, ok in (
        (PRESENCE_LOW_MIN_NS, True),
        (PRESENCE_LOW_MAX_NS, True),
        (PRESENCE_LOW_MIN_NS - 500.0, False),
        (PRESENCE_LOW_MAX_NS + 500.0, False),
    ):
        chk = Ds18b20DeviceChecker()
        bus = SyntheticDeviceBus(ctrl, chk, presence_delay_ns=30 * US, presence_low_ns=w_ns)
        ctrl.exec_reset(lambda steps: run_controller_op(bus, steps))
        assert ("presence-low-width" not in chk.check().kinds()) == ok, (w_ns, chk.check().kinds())


@case("device grader slot & CRC boundaries: write pull, read-0 timing, bad family/CRCs")
def _():
    ctrl = OneWireController()

    # Device pulls low during a controller write slot
    chk = Ds18b20DeviceChecker()
    bus = SyntheticDeviceBus(ctrl, chk, pull_in_write=True)
    ctrl.exec_reset(lambda steps: run_controller_op(bus, steps))
    run_controller_op(bus, ctrl.write_byte_steps(0x33))
    assert "device-pull-in-write-slot" in chk.check().kinds()

    # Read-0 late onset (> 15 us)
    chk = Ds18b20DeviceChecker()
    bus = SyntheticDeviceBus(
        ctrl, chk,
        read_zero_onset_ns=DATA_VALID_MAX_NS + 500.0,
        read_zero_hold_ns=30 * US,
    )
    ctrl.exec_reset(lambda steps: run_controller_op(bus, steps))
    ctrl.exec_read_rom(lambda steps: run_controller_op(bus, steps))
    assert "read-zero-late-onset" in chk.check().kinds()

    # Read-0 early release (< 15 us from fall)
    chk = Ds18b20DeviceChecker()
    bus = SyntheticDeviceBus(
        ctrl, chk,
        read_zero_onset_ns=1 * US,
        read_zero_hold_ns=DATA_VALID_MAX_NS - 500.0,
    )
    ctrl.exec_reset(lambda steps: run_controller_op(bus, steps))
    ctrl.exec_read_rom(lambda steps: run_controller_op(bus, steps))
    assert "read-zero-early-release" in chk.check().kinds()

    # Read-0 late release (> 60 us from fall)
    chk = Ds18b20DeviceChecker()
    ctrl_wide = OneWireController(slot_ns=70 * US)
    bus = SyntheticDeviceBus(
        ctrl_wide, chk,
        read_zero_onset_ns=1 * US,
        read_zero_hold_ns=READ_RELEASE_MAX_NS + 500.0,
    )
    ctrl_wide.exec_reset(lambda steps: run_controller_op(bus, steps))
    ctrl_wide.exec_read_rom(lambda steps: run_controller_op(bus, steps))
    assert "read-zero-late-release" in chk.check().kinds()

    # Wrong ROM family code (valid CRC, family != 0x28)
    bad_fam = (0x10, 0x8E, 0x2F, 0x43, 0x01, 0x0C, 0x00)
    bad_fam = bad_fam + (crc8(bad_fam),)
    chk = Ds18b20DeviceChecker()
    bus = SyntheticDeviceBus(ctrl, chk, rom=bad_fam)
    ctrl.exec_reset(lambda steps: run_controller_op(bus, steps))
    ctrl.exec_read_rom(lambda steps: run_controller_op(bus, steps))
    assert "rom-family" in chk.check().kinds()

    # Bad ROM CRC
    bad_rom = ROM[:7] + (ROM[7] ^ 0x01,)
    chk = Ds18b20DeviceChecker()
    bus = SyntheticDeviceBus(ctrl, chk, rom=bad_rom)
    ctrl.exec_reset(lambda steps: run_controller_op(bus, steps))
    ctrl.exec_read_rom(lambda steps: run_controller_op(bus, steps))
    assert "rom-crc" in chk.check().kinds()

    # Bad Scratchpad CRC
    bad_scr = SCRATCHPAD[:8] + (SCRATCHPAD[8] ^ 0x01,)
    chk = Ds18b20DeviceChecker()
    bus = SyntheticDeviceBus(ctrl, chk, scratchpads=(bad_scr,))
    ctrl.exec_reset(lambda steps: run_controller_op(bus, steps))
    ctrl.exec_read_scratchpad(lambda steps: run_controller_op(bus, steps))
    assert "scratchpad-crc" in chk.check().kinds()


def main() -> int:
    results = []
    for name, fn in CASES:
        try:
            fn()
            results.append((name, True, ""))
        except AssertionError as exc:
            results.append((name, False, str(exc)))
    for name, ok, msg in results:
        print(f"{'ok  ' if ok else 'FAIL'} {name}")
        if not ok:
            print("     " + msg.replace("\n", "\n     "))
    failed = [r for r in results if not r[1]]
    print(f"{len(results) - len(failed)}/{len(results)} cases pass")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
