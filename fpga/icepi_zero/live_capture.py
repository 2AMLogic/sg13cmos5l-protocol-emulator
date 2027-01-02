"""Decode the optional Icepi live reports into the same v1 events as the recorded demo."""
from __future__ import annotations

import sys
import termios
import time
from collections import deque
from contextlib import ExitStack, suppress
from functools import reduce
from operator import xor

import follow_demo as demo

sys.path.insert(0, str(demo.ROOT / "scripts"))
import run_log
from export_follow_demo_run_log import I2c, Spi, Uart
from reference_models.can_2a import CanReceiver
from reference_models.waveform import Signal

LIVE_A = (b"\xa5\x09", 8)
LIVE_B = b"\xa5\x08"
NOTES = ("Sampled wires through the first correct reply or 1,024 records. Later edges and individual "
         "attempts omitted. Status readings that revert within 20 us are damaged link frames, "
         "discarded and listed under discarded_status on the next event. "
         "Display estimates only. Published times use the logic analyser.")
#: A samples lanes until the first good reply or for this many records per slot.
LANE_RECORDS = 1024
#: The same 20 us rule as follow_demo.split_damaged, in 50 MHz ticks.
REVERT_TICKS = 1000
SERIAL_ERRORS = (RuntimeError, ValueError, OSError, termios.error)


def make_log(simulated, seed, git_commit, date_utc):
    log = run_log.RunLogBuilder(source_kind="simulation" if simulated else "fpga_hardware",
                                seed=seed, git_commit=git_commit, date_utc=date_utc, notes=NOTES)
    for direction in ("a_to_b", "b_to_a"):
        for lane in range(4):
            log.add_lane(f"{direction}_{lane}", direction, 1)
    log.add_lane("sw_marker", "marker", 0)
    return log


class ReportError(RuntimeError):
    """The follower reports can no longer be matched to the sender's log."""


class Reports:
    """B has no request path. Keep partial UART frames across read timeouts."""
    def __init__(self):
        self.buf = bytearray()
        self.sequence = 0
        self.events = deque()

    def receive(self, data):
        self.buf.extend(data)
        while len(self.buf) >= 8:
            frame = self.buf[:8]
            del self.buf[:8]
            if frame[0] != 0xB5 or reduce(xor, frame) or frame[1] != self.sequence:
                raise RuntimeError("B report lost or damaged")
            self.sequence = (self.sequence + 1) & 255
            flags = frame[6]
            if flags & 0xC0:
                raise RuntimeError("B stopped or report queue overflowed")
            if not flags & 0x20:  # heartbeats advance the sequence, never the scene
                self.events.append((int.from_bytes(frame[2:6], "big"), flags))

    def complete(self, port):
        """Finish a frame split between reads. Each read waits at most the port timeout."""
        while self.buf:
            data = port.read(8 - len(self.buf))
            if not data:
                raise ReportError("B report cut short")
            self.receive(data)

    def match(self, status, flash=False):
        if not self.events:
            raise ReportError("missing B status report")
        tick, flags = self.events.popleft()
        if flags != (status | (0x10 if flash else 0)):
            raise ReportError("B report disagrees with A's link log")
        return tick


def first_exchange(kind, samples):
    """Only report a verified pair if both actual bytes can be recovered from A's lanes."""
    if kind == "spi":
        decoder = Spi()
        frames = [frame for t, ab, ba in samples for frame in decoder.step(t, ab, ba)]
        if len(frames) >= 2:
            return frames[-2][1], frames[-1][2]
    elif kind == "i2c":
        decoder = I2c()
        frames = [octets for t, ab, ba in samples for _, octets in decoder.step(t, ab, ba)]
        if frames and len(frames[-1]) == 4 and all(ack for _, ack, _ in frames[-1][:3]):
            return frames[-1][1][0], frames[-1][3][0]
    elif kind == "uart":
        tx, rx = Uart(2), Uart(1)
        sent = [frame for t, ab, _ in samples for frame in tx.step(t, ab)]
        replies = [frame for t, _, ba in samples for frame in rx.step(t, ba)]
        if sent and replies and replies[-1][0] > sent[-1][0]:
            return sent[-1][2], replies[-1][2]
    elif kind == "can":
        bus = Signal(1)
        for t, ab, _ in samples:
            bus.add(t, ab & 4)
        frames = CanReceiver(8000).decode(bus, samples[0][0], samples[-1][0]).frames
        if (len(frames) >= 2 and [f.can_id for f in frames[-2:]] == [0x321, 0x322]
                and all(f.crc_ok and len(f.data) == 1 for f in frames[-2:])):
            return frames[-2].data[0], frames[-1].data[0]


class Capture:
    """A timestamps markers, edges, peer status and results on one 50 MHz clock."""
    def __init__(self, log):
        self.log = log
        self.b = Reports()
        self.status = 0
        self.now = self.origin = None
        self.cursor = 0
        self.held = None  # tick of a status change too recent to trust
        self.discarded = []  # damaged readings not yet noted in the log
        self.discarded_total = 0
        self.lanes_end = None  # sampling stopped without a decoded reply, not yet noted in the log

    def sync(self, link):
        before = time.time_ns()
        frame = link.once(*LIVE_A)
        after = time.time_ns()
        if reduce(xor, frame) or frame[6]:
            raise RuntimeError("A clock damaged, log disabled or trace overflowed")
        tick = int.from_bytes(frame[2:6], "big")
        self.now = tick if self.now is None else self.now + ((tick - self.now) & 0xffffffff)
        self.midpoint = (before + after) // 2
        self.bracket = after - before

    def start(self, slot, kind):
        self.slot, self.kind, self.cursor = slot, kind, 0
        self.held = None
        self.samples = []
        self.first = self.good = False

    def status_change(self, t, status):
        # Use the arrival of this same nibble in A's log as the anchor for B.
        # Only the short delay from ACCEPT to flash select uses B's own clock.
        tick = self.b.match(status)
        name = demo.NAMES.get(status & 7)
        if status == 0:
            self.log.add_status_rejected(t, rejected_protocol=demo.NAMES[self.status & 7])
        elif name is None:
            raise RuntimeError("unknown B status")
        elif status & 8:
            if self.status != (status & 7):
                raise RuntimeError("B started without an observed acceptance")
            self.log.add_engine_load(t, board="b", engine=2, protocol=name, phase="end", observed_by="board_b_pins")
        else:
            accepted = self.log.add_status_accepted(t, protocol=name)
            if name == "ws2812":
                accepted["no_image"] = True
            else:
                delay = (self.b.match(status, flash=True) - tick) & 0xffffffff
                if delay > 1000:
                    raise RuntimeError("unexpected B flash select time")
                self.log.add_engine_load(t + delay * 20, board="b", engine=2, protocol=name, phase="start",
                                         observed_by="board_b_pins")
        self.status = status

    def settle(self, records):
        """Drop status readings that revert within 20 us, as split_damaged does.

        A change that could still revert is left unread, with all rows after it.
        The cursor stays there, so the next snapshot returns those rows again.
        """
        self.held = None
        if not records:
            return []
        times = [int.from_bytes(row[:3], "big") for row in records]
        if records[0][3] & 0x80:
            ticks = [self.now - ((self.now - times[0]) & 0xffffff)]
        else:
            ticks = [self.tick + ((times[0] - self.tick) & 0xffffff)]
        for time24 in times[1:]:
            ticks.append(ticks[-1] + ((time24 - ticks[-1]) & 0xffffff))
        out, status, i = [], self.status, 0
        while i < len(records):
            reading = records[i][3] & 15
            end = i + 1
            if reading != status:
                while end < len(records) and records[end][3] & 15 == reading:
                    end += 1
                if end == len(records):
                    if max(self.now, ticks[-1]) - ticks[i] <= REVERT_TICKS:
                        self.held = ticks[i]
                        break
                    status = reading
                elif records[end][3] & 15 == status and ticks[end] - ticks[i] <= REVERT_TICKS:
                    origin = ticks[0] if self.origin is None else self.origin
                    self.discarded.append({"t_ns": (ticks[i] - origin) * 20, "status": reading})
                    self.discarded_total += 1
                    reading = status
                else:
                    status = reading
            out += [row[:3] + bytes([row[3] & 0xf0 | reading]) + row[4:] for row in records[i:end]]
            i = end
        return out

    def read(self, records):
        if not records and not self.cursor:
            raise RuntimeError("missing A marker")
        if records and not self.cursor and not records[0][3] & 0x80:
            raise RuntimeError("missing A marker")
        for row in self.settle(records):
            time24 = int.from_bytes(row[:3], "big")
            flags, status = row[3] >> 4, row[3] & 15
            ab, ba = row[4] >> 4, row[4] & 15
            if flags & 8:
                if self.cursor:
                    raise RuntimeError("unexpected A marker")
                if status != self.status:
                    raise ReportError("B changed between A's last read and the next marker")
                # First poll immediately follows EXEC. Later half-wrap samples
                # in the trace let even a minute-long slot use 24-bit times.
                self.tick = self.now - ((self.now - time24) & 0xffffff)
                if self.origin is None:
                    self.origin = self.tick
                t = (self.tick - self.origin) * 20
                interaction = demo.SENDERS[self.kind][2]
                if interaction is None:
                    self.log.add_protocol_switch(t, slot=self.slot, slot_kind=self.kind)
                else:
                    self.log.add_protocol_switch(t, slot=self.slot, protocol=self.kind,
                                                 interaction="round_trip" if interaction else "one_way")
                marker = self.log.add_marker_pulse(t, slot=self.slot, lane="sw_marker", observed_by="board_a_log")
                # Lanes can move while A is not sampling them. Give the levels the next edges start from.
                marker["levels"] = {f"{direction}_{lane}": levels >> lane & 1
                                    for direction, levels in (("a_to_b", ab), ("b_to_a", ba)) for lane in range(4)}
                self.ab, self.ba = ab, ba
            elif not self.cursor:
                raise RuntimeError("missing A marker")
            else:
                self.tick += (time24 - self.tick) & 0xffffff
                t = (self.tick - self.origin) * 20
            if status != self.status:
                self.status_change(t, status)
            if self.cursor < LANE_RECORDS and not self.good:
                decoded = self.observe_lanes(t, flags, ab, ba)
                if (not decoded and (self.good or self.cursor == LANE_RECORDS - 1)
                        and demo.SENDERS[self.kind][2]):
                    self.lanes_end = {"slot": self.slot, "t_ns": t}
            self.cursor += 1

    def note(self, event):
        """Put what the log could not show on an event that will not be trimmed."""
        if self.discarded:
            event["discarded_status"] = self.discarded
            self.discarded = []
        if self.lanes_end:
            event["lanes_end"] = self.lanes_end
            self.lanes_end = None

    def drain(self):
        # A snapshot can end in the few clocks between acceptance and flash
        # select. Keep that later B event until A has caught up, so intervening
        # wire edges from the next snapshot still arrive in timestamp order.
        events = self.log.drain_events()
        if not events:
            return events
        through = (max(self.now, self.tick) if self.held is None else self.held) - self.origin
        through *= 20
        if events and events[-1]["t_ns"] > through:
            self.log.add_event(events.pop())
        return events

    def observe_lanes(self, t, flags, ab, ba):
        """Log the lane changes. True if this sample completes a decoded exchange."""
        self.samples.append((t, ab, ba))
        for direction, prev, curr in (("a_to_b", self.ab, ab), ("b_to_a", self.ba, ba)):
            for lane in range(4):
                if not (prev ^ curr) & (1 << lane):
                    continue
                edge = self.log.add_wire_edge(t, lane=f"{direction}_{lane}", level=curr >> lane & 1,
                                              observed_by="board_a_log")
                if direction == "a_to_b" and not self.first:
                    if not flags & 4:
                        raise RuntimeError("unmarked first A edge")
                    self.first = True
                    edge["edge_unix_ms"] = (self.midpoint + (self.tick - self.now) * 20) / 1e6
                    edge["sync_rtt_ms"] = self.bracket / 1e6
        self.ab, self.ba = ab, ba
        if flags & 2:
            self.good = True
            pair = first_exchange(self.kind, self.samples)
            if pair:
                sent, reply = pair
                expected = {"uart": sent ^ 0x5A, "spi": sent ^ 0x5A, "i2c": sent ^ 0xFF, "can": (sent + 1) & 255}
                if reply != expected[self.kind]:
                    raise RuntimeError("A verdict disagrees with captured bytes")
                self.log.add_round_trip(t, protocol=self.kind, sent_bytes=[sent], reply_bytes=[reply], verdict="ok")
                return True
        return False


def run(ports, log, slots, seconds, publish, *, simulated):
    """One reader for the bench and the simulated pair. Only setup can write to B."""
    capture = Capture(log)
    header = log.build_header() | {"trimmed": True, "bench": True}
    publish([header])
    last_t = 0
    logged = None  # latest slot whose switch is in the log
    devices = ExitStack()
    active = False
    try:
        if not simulated:
            ports = dict(ports)
            for board in ("a", "b"):
                serial = demo.runner.open_serial_port(ports[board], demo.runner.DEFAULT_BAUD, 1)
                ports[board] = devices.enter_context(serial)
        board = "a"
        a = demo.Link(None, serial=ports["a"])
        a.all(demo.a_setup())
        capture.sync(a)
        board = "b"
        b = ports["b"]
        demo.load_b(demo.Link(None, serial=b))
        b.timeout = 0.075
        b.write(LIVE_B)
        active = True

        for slot, (kind, value) in enumerate(zip(slots, demo.values(log.seed, len(slots)), strict=True)):
            board = "a"
            stage, switch = demo.slot_start(kind, value)
            a.all(stage)
            capture.start(slot, kind)
            start = time.monotonic()
            draining = False
            responses = a.all(switch)
            if kind != "silence":
                crc = int.from_bytes(switch[-1][0][3:5], "big")
                demo.C.check_exec_started(responses[-1], board="A", expected_crc=crc)
            while True:
                board = "a"
                capture.sync(a)
                if not simulated and capture.cursor == 0 and time.monotonic() - start >= 0.33:
                    raise RuntimeError("first poll missed the A timestamp window")
                records = demo.log_records(a.read_log(capture.cursor))
                counts = demo.decode_status(a.once(*demo.SLOT_END[0]))
                if capture.cursor + len(records) >= 2048:
                    raise RuntimeError("A live trace full")
                board = "b"
                reports = b.read(512)
                if not reports:
                    raise RuntimeError("no B heartbeat")
                capture.b.receive(reports)
                capture.b.complete(b)
                board = "a"
                capture.read(records)
                events = capture.drain()
                if events:
                    if events[0]["t_ns"] < last_t:
                        raise RuntimeError("late event outside the previous batch")
                    last_t = events[-1]["t_ns"]
                    events = run_log.trim_run_log([header, *events], max_edges_per_window=96)[1:]
                    capture.note(events[-1])
                publish(events, counts | {"discarded_status": capture.discarded_total})
                logged = slot
                if simulated:
                    if capture.b.events or capture.held is not None:
                        raise ReportError("unmatched B report after simulated A snapshot")
                    time.sleep(seconds)
                    break
                if time.monotonic() - start >= seconds:
                    # B keeps reporting while READ_TRACE is in flight. Drain
                    # any trailing transition before a marker resets A's RAM.
                    if capture.b.events or capture.held is not None:
                        if draining:
                            raise ReportError("unmatched B report at the end of a slot")
                        draining = True
                        continue
                    break
        return True
    except SERIAL_ERRORS as exc:
        log.drain_events()  # never publish a partially decoded or damaged batch
        if capture.origin is not None:
            last_t = max(last_t, (capture.now - capture.origin) * 20)
        if isinstance(exc, ReportError):
            board = "b"
        lost = log.add_board_disconnect(last_t, board=board, reason=str(exc),
                                        observed_by="board_b_pins" if board == "b" else "board_a_log")
        if capture.lanes_end and capture.lanes_end["slot"] != logged:
            capture.lanes_end = None  # the switch it refers to was in the dropped batch
        capture.note(lost)
        publish(log.drain_events())
        return False
    finally:
        if not simulated and active:
            with suppress(*SERIAL_ERRORS):
                ports["a"].write(demo.C.encode_soft_reset(True))
        devices.close()
