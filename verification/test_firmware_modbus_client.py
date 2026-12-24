"""Modbus RTU client bench (issue #893, epic #888 phase 2; roster #890).

The claim this bench substantiates is the one `CLAUDE.md` demands for a
protocol ("firmware is evidence"): a **committed** program
(`firmware/asm/modbus_client.asm`, image `firmware/build/modbus_client.hex`)
loaded over the real serial load-phase pins onto the real top, executing
on the ISA core, talking on DR 0030's bus-row Modbus pins (`uio[4]` DE,
`uio[5]` TX, `uio[6]` RX), and judged by the **independent** Modbus model
`verification/reference_models/modbus_rtu.py`:

* **Model first.** The bench is the server: it decodes every request the
  client sends with the model's own 8N2 decoder (`decode_frame`), grades
  its bytes against the model's `ClientConversation` (which request is
  due), its bit timing against the model's stated tolerance, the
  driver-enable window and the 3.5-character silence before it; it answers
  from the model's `ServerState.reply`, and damages the answer on cue
  (a corrupted CRC, a truncated frame, silence). What the client sends
  next must be what the model says a client that checks the CRC, the stop
  bits, the value and the clock would send next.
* **Then our own program for the other end.** Chip A of
  `verification/duts/modbus_pair_top.v` runs the committed server image
  `firmware/build/modbus_rtu.hex` unchanged on DR 0010's Modbus pins; the
  cable between the two chips is modelled here; every frame either way is
  decoded by the model and checked against `ServerState` and
  `ClientConversation`.

What is measured, and in what units
-----------------------------------
**Cycles.** The bit period is exactly **434 core cycles** (the committed
server's), pinned by the cycle report's `.cyclesec` sections. Any baud
figure is arithmetic at target-spec row 4's **unconfirmed** 50 MHz clock;
the bench runs at `CLK_PERIOD_NS = 20` only to name it.

**The reply timeout** is observed, not assumed: with the server silent the
client re-sends the same request after two silent rounds (33,660 cycles by
the program's static count), which is longer than the committed server's
~19,636-cycle reply latency and shorter than one round would be too early.

Negative controls (a suite that cannot fail cannot cite its passes)
-------------------------------------------------------------------
Three firmware mutants assembled at test time from the committed source and
run on the RTL must be **rejected** by the model-first grading: one that
skips the residual check (accepts a reply with a corrupted CRC), and one per
value byte that skips its comparison (accepts a read with a wrong value).

Driven by `klt functional-verification` (see
`verification/request-firmware-modbus-client.json`) against
`verification/duts/modbus_pair_top.v`, `src/tt_um_2amlogic_protocol_emulator.v`
and `rtl/`. Like its siblings, this file is *input* to `klt
functional-verification`, not a pytest module. Everything is deterministic.
"""

import bisect
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import Event, First, ReadWrite, ReadOnly, RisingEdge, Timer, ValueChange
from cocotb.utils import get_sim_time

from reference_models.modbus_rtu import (
    crc16_modbus,
    FRAME_BITS,
    ClientConversation,
    ServerState,
    check_de_window,
    check_silence,
    client_line_image,
    decode_frame,
    encode_wire,
    frame_bytes,
)

try:
    from repo_root import find_repo_root
except ImportError:  # module run without verification/ on sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))

try:
    from firmware_artifacts import bit_period_header, parse_cycle_sections, parse_hex_image
    from uio_pads import UioPads
except ImportError:  # module run without verification/ on sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from firmware_artifacts import bit_period_header, parse_cycle_sections, parse_hex_image
    from uio_pads import UioPads
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import asm  # noqa: E402  (path-shimmed import of the committed assembler)
import loadseq  # noqa: E402
from test_protocol_emulator import load_program  # noqa: E402

SRC = REPO_ROOT / "firmware" / "asm" / "modbus_client.asm"
HEX = REPO_ROOT / "firmware" / "build" / "modbus_client.hex"
CYCLES = REPO_ROOT / "firmware" / "build" / "modbus_client.cycles.txt"
SERVER_HEX = REPO_ROOT / "firmware" / "build" / "modbus_rtu.hex"

# --- the unconfirmed-clock mapping, stated once --------------------------
CLK_PERIOD_NS = 20
BIT_PERIOD_CYCLES = 434
BIT_NS = BIT_PERIOD_CYCLES * CLK_PERIOD_NS
CHAR_NS = FRAME_BITS * BIT_NS

#: The program's data area begins at PM word 0xE7 (the reply buffer).
CODE_WORD_CEILING = 0xE7

#: The documented lint warnings: the silence poll, the frame-end test, the
#: residual test, the value checks -- every one between frames, never
#: between a character's samples.
EXPECTED_WARNING_COUNT = 11

#: The committed cycle report's sections this bench pins (the partial spans
#: the .asm header completes to 434; the receive pair loop is two periods).
EXPECTED_SECTIONS = {
    "modbus_client_tx_start": 424,  # + MOV..OUT(10) = 434
    "modbus_client_tx_bit": 420,    # + the 14 instructions before it = 434
    "modbus_client_tx_stop1": 433,  # + OUT(1) = 434
    "modbus_client_tx_stop2": 423,  # + loop tail, reload and OUT(11) = 434
    "modbus_client_rx_pair": 868,   # two bit periods, the INs inside
}

#: Pins (DR 0030 section 3, the bus row's Modbus row).
DE_BIT, TX_BIT, RX_BIT = 4, 5, 6
DE_MASK, TX_MASK = 1 << DE_BIT, 1 << TX_BIT
UIO_DIR_IMAGE = DE_MASK | TX_MASK  # DR 0030's `modbus` pin mode 0x30

#: The committed server's reply latency (firmware/README.md), in cycles.
SERVER_LATENCY_CYCLES = 19_636

#: Every RX transition lands a quarter cycle off the clock edge, so the
#: client's synchronizer never samples a transition in the same timestep.
DRIVE_SKEW_NS = CLK_PERIOD_NS / 4


def now_ns() -> float:
    return float(get_sim_time("ns"))


class Chip:
    """One chip of `modbus_pair_top` under the names the shared helpers
    (`load_program`, `UioPads`) use for a single top."""

    def __init__(self, dut, suffix: str):
        for name in ("clk", "rst_n", "ena", "ui_in", "uio_in", "uo_out", "uio_out", "uio_oe"):
            setattr(self, name, getattr(dut, f"{name}{suffix}"))


class WireWatcher:
    """Event-driven trace of one chip's output pins: a `(time, value)`
    sample whenever the watched signals change, the same nearest-sample
    trace `decode_frame` reads, without a Python await per clock."""

    def __init__(self, chip: Chip, signals: tuple, image):
        self.chip, self.signals, self.image = chip, signals, image
        self.times: list = []
        self.values: list = []
        self.task = None

    def _sample(self) -> int:
        return self.image(*(int(getattr(self.chip, s).value) for s in self.signals))

    def start(self):
        self.task = cocotb.start_soon(self._run())
        return self

    def stop(self) -> None:
        if self.task is not None:
            self.task.kill()
            self.task = None

    async def _run(self):
        await ReadWrite()
        last = self._sample()
        self.times.append(now_ns())
        self.values.append(last)
        while True:
            await First(*(ValueChange(getattr(self.chip, s)) for s in self.signals))
            await ReadWrite()
            value = self._sample()
            if value != last:
                last = value
                self.times.append(now_ns())
                self.values.append(value)


def client_image(uio_out: int, uio_oe: int) -> int:
    """The client's DE and TX as one byte the model's decoder reads."""
    return client_line_image(uio_out, uio_oe, DE_BIT, TX_BIT)


def server_image(uo_out: int) -> int:
    """The server's DE (uo_out[1]) and TX (uo_out[0]) at bits 4 and 5, so
    one decoder call serves both chips."""
    return ((uo_out & 2) and DE_MASK) | ((uo_out & 1) << TX_BIT)


def client_board(chip: Chip) -> UioPads:
    """Chip B's board: the bench's RS-485 transceiver drives RX (`uio[6]`,
    biased idle high); the other bus-row wire and the flash row are tied
    off; the client's own DE and TX pins are its to drive."""
    return UioPads(chip, pulls={RX_BIT: "up"},
                   tie={pin: 0 for pin in range(8) if pin not in (DE_BIT, TX_BIT, RX_BIT)},
                   name="modbus-client-board")


def mutate(source: str, old: str, new: str, what: str) -> str:
    assert source.count(old) == 1, f"mutant anchor {what!r} not found exactly once"
    return source.replace(old, new)


MUTANTS = {
    # accepts any reply whose frame ended, whatever its residual
    "skip_crc_check": (
        "        OR    R0, R2            ; 0 iff the whole frame's residual is 0\n        BNZ   main              ; bad CRC, truncated, or no reply: retry\n",
        "        OR    R0, R2            ; MUTANT: the residual is never tested\n        NOP\n"),
    # accept a read whose register 0 is not the value it wrote (one per byte)
    "skip_value_high_check": (
        "        SUB   R0, R3            ; high byte\n        BNZ   main              ; not our value: read again\n",
        "        SUB   R0, R3            ; MUTANT: the high byte is never tested\n        NOP\n"),
    "skip_value_low_check": (
        "        SUB   R2, R3            ; low byte\n        BNZ   main\n",
        "        SUB   R2, R3            ; MUTANT: the low byte is never tested\n        NOP\n"),
}


class Cable:
    """The bench's server end on the client's RX line, and the record of
    the conversation as the model sees it."""

    def __init__(self, chip: Chip, pads: UioPads, *, server: ServerState | None,
                 faults=(), max_requests: int | None = None, watchdog_cycles: int,
                 drive_replies: bool = True):
        self.chip, self.pads, self.server = chip, pads, server
        self.drive_replies = drive_replies  # False: another chip drives RX
        self.oracle = ClientConversation()
        self.faults = list(faults)          # per request: callable(wire) -> (wire | None, chars | None)
        self.max_requests = max_requests
        self.requests: list = []            # FrameReport per request, in order
        self.delivered: list = []           # what went on RX per request (bytes | None)
        self.fails: list = []
        self.mismatch: str | None = None
        self.done = Event()
        self.quiet_since_ns = 0.0           # RX last returned to idle high
        self.times: list = []               # the client's line, as sampled on change
        self.values: list = []
        self.tasks = []
        self.watchdog_cycles = watchdog_cycles

    # -- the run -----------------------------------------------------------
    async def run(self):
        try:
            await self._loop()
        finally:
            self.done.set()

    def _image(self) -> int:
        return client_image(int(self.chip.uio_out.value), int(self.chip.uio_oe.value))

    async def _next(self) -> int:
        await First(ValueChange(self.chip.uio_out), ValueChange(self.chip.uio_oe))
        await ReadWrite()
        return self._record()

    def _record(self) -> int:
        img = self._image()
        if not self.times or img != self.values[-1]:
            self.times.append(now_ns())
            self.values.append(img)
        return img

    async def _loop(self):
        await ReadWrite()
        img = self._record()
        deadline = now_ns() + self.watchdog_cycles * CLK_PERIOD_NS
        while self.max_requests is None or len(self.requests) < self.max_requests:
            while not img & DE_MASK:                 # wait for the window to open
                if now_ns() > deadline:
                    self.fails.append(f"watchdog: only {len(self.requests)} request(s) within "
                                      f"{self.watchdog_cycles} cycles")
                    return
                img = await self._next()
            opened = len(self.times) - 1             # the DE-rise sample
            while img & DE_MASK:                     # ... and close
                img = await self._next()
            self._frame(opened)
            if self.mismatch is not None or self.fails:
                return

    def _frame(self, opened: int):
        k = len(self.requests)
        lo = max(opened - 1, 0)                      # the sample before the rise (DE low)
        reports = decode_frame(self.times[lo:], self.values[lo:], BIT_NS,
                               de_bit=DE_BIT, tx_bit=TX_BIT)
        rep = reports[0] if len(reports) == 1 else None
        self.requests.append(rep)
        self.fails.extend(self._grade(rep, frame_bytes(self.oracle.request()), k))
        if self.fails:
            return
        wire = rep.decoded()
        reply = self.server.reply(wire) if self.server is not None else None
        fault = self.faults.pop(0) if self.faults else None
        chars = None
        if fault is not None:
            reply, chars = fault(reply)
        self.delivered.append(bytes(reply[:chars] if chars is not None else reply)
                              if reply is not None else None)
        self.oracle.accept(self.delivered[-1])
        if reply is not None and self.drive_replies:
            request_end = rep.first_start_ns + len(rep.chars) * CHAR_NS
            t0 = max(now_ns(), request_end + SERVER_LATENCY_CYCLES * CLK_PERIOD_NS) + DRIVE_SKEW_NS
            _, end = encode_wire(reply, BIT_NS, t0, chars)
            self.quiet_since_ns = end
            self.tasks.append(cocotb.start_soon(self._drive(reply, t0, chars)))

    # -- grading ---------------------------------------------------------
    def _grade(self, rep, expected: bytes, k: int) -> list:
        label = f"request {k}"
        if rep is None or not rep.chars:
            return [f"{label}: DE window with no decodable request"]
        fails = []
        decoded = rep.decoded()
        if decoded is None:
            fails.append(f"{label}: framing/timing errors: " + "; ".join(
                f"char {c.index}: {c.slot_errors or c.spacing_errors}"
                for c in rep.chars if not c.ok))
            return fails
        if decoded != expected:
            self.mismatch = (f"{label}: client sent {decoded.hex()}, where the model's client "
                             f"owed {expected.hex()} after what it received")
        fails.extend(check_de_window(rep, BIT_NS))
        fails.extend(check_silence(self.quiet_since_ns, rep.first_start_ns, BIT_NS))
        return fails

    async def _drive(self, reply: bytes, t0: float, chars):
        transitions, _ = encode_wire(reply, BIT_NS, t0, chars)
        for t, level in transitions:
            await Timer(round(t - now_ns(), 3), unit="ns")
            self.pads.drive(RX_BIT, level)


def stop_cable(cable: Cable) -> None:
    for task in cable.tasks:
        task.kill()
    cable.tasks = []


async def wait_done(cable: Cable, budget_cycles: int):
    """Wait for the cable to finish its script (or stop on a mismatch)."""
    await First(cable.done.wait(), Timer(budget_cycles * CLK_PERIOD_NS, unit="ns"))


# =======================================================================
# Harness
# =======================================================================


DISTRACTOR = frame_bytes(bytes([0x22, 0x03, 0x00, 0x00, 0x00, 0x02]))  # another slave's read


async def boot_client(dut, words, *, mid_frame: bool = False, watch: list | None = None):
    """Hold chip A in reset, load `words` into chip B over the serial pins
    and release it; start chip B's board (the pad model). With `mid_frame`,
    the bench drives another node's frame on RX from 3.5 characters before
    the load begins (the frame outlasts the load), so the client's first
    instruction executes with traffic in progress; a `watch` list receives
    the client's output trace from the end of the load, the frame's tail
    included; returns `(chip, pads, frame_end_ns | None)`."""
    a, b = Chip(dut, "_a"), Chip(dut, "_b")
    cocotb.start_soon(Clock(b.clk, CLK_PERIOD_NS, unit="ns").start())
    a.rst_n.value = 0
    a.ena.value = 1
    a.ui_in.value = 0
    a.uio_in.value = 0
    driver = None
    if mid_frame:
        driver = cocotb.start_soon(_drive_uio_rx(b, DISTRACTOR, now_ns() + 20 * CLK_PERIOD_NS))
    await load_program(b, words)
    if watch is not None:
        watch.append(WireWatcher(b, ("uio_out", "uio_oe"), client_image).start())
    frame_end_ns = await driver if driver is not None else None
    pads = client_board(b)
    pads.drive(RX_BIT, 1)
    pads.start()
    return b, pads, frame_end_ns


async def _drive_uio_rx(chip: Chip, wire: bytes, t0: float) -> float:
    """Drive `wire` on `uio[6]` directly (the pad model is not running yet);
    returns the time the line returned to idle."""
    await Timer(t0 - now_ns(), unit="ns")
    transitions, end = encode_wire(wire, BIT_NS, now_ns() + DRIVE_SKEW_NS)
    for t, level in transitions:
        await Timer(round(t - now_ns(), 3), unit="ns")
        chip.uio_in.value = level << RX_BIT
    return end


# =======================================================================
# Tests
# =======================================================================


def _faults(*items):
    """The bench's fault script, one entry per request: the reply the model
    built, then what the line does to it."""
    out = []
    for item in items:
        if item == "good":
            out.append(None)
        elif item == "corrupt_crc":          # last CRC byte flipped on the line
            out.append(lambda w: (w[:-1] + bytes([w[-1] ^ 0x01]), None))
        elif item == "truncate":             # the last four characters never arrive
            out.append(lambda w: (w, max(len(w) - 4, 1)))
        elif item == "silence":              # no reply at all
            out.append(lambda w: (None, None))
        elif item == "stale_high":           # a valid frame, register 0's high byte wrong
            out.append(lambda w: (frame_bytes(bytes(w[:3]) + bytes([w[3] ^ 0xFF]) + bytes(w[4:-2])), None))
        elif item == "stale_low":            # the same for its low byte
            out.append(lambda w: (frame_bytes(bytes(w[:4]) + bytes([w[4] ^ 0xFF]) + bytes(w[5:-2])), None))
        else:
            raise ValueError(item)
    return out


def _hold_a(dut):
    """Chip A in reset (the independent tests use chip B alone)."""
    a = Chip(dut, "_a")
    a.rst_n.value = 0
    a.ena.value = 1
    a.ui_in.value = 0
    a.uio_in.value = 0


async def run_model_first(dut, words, faults, max_requests):
    _hold_a(dut)
    b, pads, _ = await boot_client(dut, words)
    try:
        cable = Cable(b, pads, server=ServerState(), faults=faults,
                      max_requests=max_requests, watchdog_cycles=2_500_000)
        runner = cocotb.start_soon(cable.run())
        await wait_done(cable, 3_000_000)
        await Timer(CHAR_NS * 2, unit="ns")
        runner.kill()
        stop_cable(cable)
        return cable
    finally:
        pads.stop()


@cocotb.test()
async def test_committed_image_is_fresh(dut):
    """The committed build artifacts match the committed `.asm` source, the
    program fits above its data area (PM 0xE7), the pinned cycle sections
    are the 434-cycle grid, the program has no HALT, and the lint warnings
    are exactly the documented between-frame branches."""
    program = asm.assemble_file(SRC)
    drift = asm.check_against(program, HEX.parent)
    assert not drift, f"committed firmware/build/ artifacts drifted: {drift}"
    assert len(program.instructions) <= CODE_WORD_CEILING, (
        f"{len(program.instructions)} words: the code must stay below "
        f"0xE7 ({CODE_WORD_CEILING} words), where the data area starts")
    assert len(program.warnings) == EXPECTED_WARNING_COUNT, (
        f"expected {EXPECTED_WARNING_COUNT} documented lint warnings, got "
        f"{len(program.warnings)}: {program.warnings}")
    assert not any(i.mnemonic == "HALT" for i in program.instructions), "the client must loop forever"
    assert bit_period_header(SRC.read_text(encoding="utf-8")) == BIT_PERIOD_CYCLES
    sections = parse_cycle_sections(CYCLES.read_text(encoding="utf-8"))
    for name, want in EXPECTED_SECTIONS.items():
        assert name in sections, f"committed report missing {name!r}"
        got = sections[name][2]
        assert got == want, f"section {name}: {got} cycles != {want}"
    a = Chip(dut, "_a")
    cocotb.start_soon(Clock(a.clk, CLK_PERIOD_NS, unit="ns").start())
    _hold_a(dut)
    for _ in range(3):
        await RisingEdge(a.clk)
    await ReadOnly()
    assert int(a.uio_oe.value) == 0x00, "a chip in reset drives no uio pin"
    assert int(a.uo_out.value) == 0x00, "a chip in reset drives uo_out low (DR 0027)"
    await Timer(1, unit="ns")


@cocotb.test()
async def test_model_first_conversation_with_damaged_replies(dut):
    """The core claim, graded by the independent model: the client writes a
    fresh value, reads it back, checks the CRC of both replies, and recovers
    from a corrupted CRC, silence and a truncated reply by sending the same
    request again until a good one arrives."""
    words = parse_hex_image(HEX)
    script = _faults("good", "good", "corrupt_crc", "silence", "truncate",
                     "good", "good", "good", "good", "good")
    cable = await run_model_first(dut, words, script, max_requests=len(script))
    assert cable.mismatch is None, cable.mismatch
    assert not cable.fails, "; ".join(cable.fails)
    assert len(cable.requests) == len(script)
    sent = [r.decoded() for r in cable.requests]
    # W(0x1234) ok, R ok; W(0x2345) met by a corrupt CRC, then silence, then
    # a truncated frame: the same request three more times; then on.
    kinds = ["W" if w[1] == 0x06 else "R" for w in sent]
    assert kinds == list("WRWWWWRWRW"), f"request sequence {kinds}"
    writes = [w[4:6].hex() for w in sent if w[1] == 0x06]
    assert writes == ["1234", "2345", "2345", "2345", "2345", "3456", "4567"], writes
    # what the bench put on RX, request by request, is what the model vouches for
    oracle = ClientConversation()
    for wire, reply in zip(sent, cable.delivered):
        assert wire == frame_bytes(oracle.request())
        oracle.accept(reply)
    assert oracle.value == (0x45, 0x67)
    # timing: every request's character pitch is the model's 11 x 434 grid
    for rep in cable.requests:
        assert len(rep.chars) == 8 and all(c.ok for c in rep.chars)


@cocotb.test()
async def test_start_mid_frame_waits_for_silence(dut):
    """A client released while another node's frame is in progress drives
    nothing onto the bus until 3.5 character times of silence have passed,
    then opens with the model's first request."""
    _hold_a(dut)
    watch: list = []
    b, pads, frame_end_ns = await boot_client(dut, parse_hex_image(HEX), mid_frame=True,
                                              watch=watch)
    try:
        cable = Cable(b, pads, server=ServerState(), faults=_faults("good"),
                      max_requests=1, watchdog_cycles=400_000)
        runner = cocotb.start_soon(cable.run())
        await wait_done(cable, 1_500_000)
        await Timer(CHAR_NS * 2, unit="ns")
        runner.kill()
        stop_cable(cable)
        assert cable.mismatch is None, cable.mismatch
        assert not cable.fails, "; ".join(cable.fails)
        assert len(cable.requests) == 1, "the client never sent its first request"
        rep = cable.requests[0]
        assert rep.decoded() == frame_bytes(bytes([0x11, 0x06, 0x00, 0x00, 0x12, 0x34]))
        # nothing driven while the other node was still sending, and the
        # driver-enable came at least 3.5 characters after its last stop bit
        assert frame_end_ns is not None
        trace = watch[0]
        trace.stop()
        assert trace.times[0] < frame_end_ns, "the load must finish inside the other node's frame"
        assert all(t >= frame_end_ns for t, v in zip(trace.times, trace.values) if v & DE_MASK)
        assert not check_silence(frame_end_ns, rep.first_start_ns, BIT_NS)
        assert not check_de_window(rep, BIT_NS)
    finally:
        pads.stop()


@cocotb.test()
async def test_two_chip_conversation_with_committed_server(dut):
    """Our own program for the other end: chip A runs `modbus_rtu.hex`
    unchanged on DR 0010's pins; the client on chip B writes, reads back and
    moves on through three write/read pairs, and every frame both ways is
    what the independent model says that end sends."""
    # client first: `boot_client` holds chip A in reset. The server then
    # loads well inside the client's opening silent interval.
    b, pads, _ = await boot_client(dut, parse_hex_image(HEX))
    a = Chip(dut, "_a")
    cocotb.start_soon(Clock(a.clk, CLK_PERIOD_NS, unit="ns").start())
    await load_program(a, parse_hex_image(SERVER_HEX))
    a.ui_in.value = 0x02  # RX idle high before the server's first instruction
    server_trace = WireWatcher(a, ("uo_out",), server_image).start()
    try:
        wiring = cocotb.start_soon(_wire_cable(a, b, pads))
        # the cable's ServerState only tells the client-side oracle what a
        # correct server answers; chip A alone drives RX, and its frames
        # are decoded and compared below
        cable = Cable(b, pads, server=ServerState(), drive_replies=False,
                      max_requests=6, watchdog_cycles=2_500_000)
        runner = cocotb.start_soon(cable.run())
        await wait_done(cable, 3_000_000)
        # the last reply is still to come
        await Timer(SERVER_LATENCY_CYCLES * CLK_PERIOD_NS + CHAR_NS * 10, unit="ns")
        runner.kill()
        wiring.kill()
        stop_cable(cable)
        server_trace.stop()
        assert cable.mismatch is None, cable.mismatch
        assert not cable.fails, "; ".join(cable.fails)
        assert len(cable.requests) == 6
        state, conv = ServerState(), ClientConversation()
        for k, rep in enumerate(cable.requests):
            request = rep.decoded()
            lo = rep.first_start_ns + len(rep.chars) * CHAR_NS - CHAR_NS
            hi = (cable.requests[k + 1].first_start_ns - CHAR_NS) if k + 1 < len(cable.requests) \
                else server_trace.times[-1] + 1
            i = max(bisect.bisect_right(server_trace.times, lo) - 1, 0)
            j = bisect.bisect_left(server_trace.times, hi)
            replies = decode_frame(server_trace.times[i:j], server_trace.values[i:j],
                                   BIT_NS, de_bit=DE_BIT, tx_bit=TX_BIT)
            assert len(replies) == 1, f"exchange {k}: {len(replies)} server frames"
            got = replies[0].decoded()
            assert got == state.reply(request), f"exchange {k}: server sent {got.hex()}"
            assert not check_silence(rep.first_start_ns + len(rep.chars) * CHAR_NS,
                                     replies[0].first_start_ns, BIT_NS)
            if k + 1 < len(cable.requests):  # t3.5 after the server's reply
                assert not check_silence(replies[0].first_start_ns + len(replies[0].chars) * CHAR_NS,
                                         cable.requests[k + 1].first_start_ns, BIT_NS)
            assert conv.accept(got), f"exchange {k}: the model's client rejects {got.hex()}"
            assert request == frame_bytes(ClientConversation(
                value=tuple(request[4:6]) if request[1] == 0x06 else conv.value,
                writing=request[1] == 0x06).request())
        assert conv.value == (0x45, 0x67) and conv.writing, "three write/read pairs done"
    finally:
        pads.stop()


async def _wire_cable(a: Chip, b: Chip, pads: UioPads):
    """The cable: A's DE-gated TX onto B's RX (the roster's lane rule: a
    released driver reads as idle high); B's released-or-driven TX onto
    A's `ui_in[1]`."""
    await ReadWrite()
    while True:
        a_out = int(a.uo_out.value)
        pads.drive(RX_BIT, a_out & 1 if a_out & 2 else 1)
        tx = (int(b.uio_out.value) >> TX_BIT) & 1 if (int(b.uio_oe.value) >> TX_BIT) & 1 else 1
        a.ui_in.value = (int(a.ui_in.value) & ~0x02) | (tx << 1)
        # applied once before the first change: the server must see an idle
        # line from the start, not the load phase's leftover low
        await First(ValueChange(a.uo_out), ValueChange(b.uio_out), ValueChange(b.uio_oe))
        await ReadWrite()


@cocotb.test()
async def test_negative_mutants_rejected(dut):
    """Three deliberately broken clients -- one that does not check the CRC,
    two that each skip one byte of the value check -- send what the model says a checking
    client would not, and the model-first grading rejects both."""
    source = SRC.read_text(encoding="utf-8")
    image = parse_hex_image(HEX)
    plans = {
        "skip_crc_check": _faults("corrupt_crc", "good", "good", "good"),
        "skip_value_high_check": _faults("good", "stale_high", "good", "good"),
        "skip_value_low_check": _faults("good", "stale_low", "good", "good"),
    }
    for name, faults in plans.items():
        old, new = MUTANTS[name]
        words = asm.assemble_text(mutate(source, old, new, name), f"<mutant {name}>").words
        assert words != image, f"mutant {name} is not a change"
        cable = await run_model_first(dut, words, faults, max_requests=4)
        assert cable.mismatch is not None, f"mutant {name} was not rejected"
        dut._log.info("mutant %s rejected: %s", name, cable.mismatch)


@cocotb.test()
async def test_reset_mid_byte_releases_pins(dut):
    """`rst_n` asserted while the client drives a data bit: `uio_oe` is 0x00
    on the next cycle and stays there, so a stopped client leaves DE and TX
    released (the transceiver's driver off)."""
    _hold_a(dut)
    b, pads, _ = await boot_client(dut, parse_hex_image(HEX))
    try:
        await RisingEdge(b.clk)
        await ReadOnly()
        while not client_image(int(b.uio_out.value), int(b.uio_oe.value)) & DE_MASK:
            await RisingEdge(b.clk)
            await ReadOnly()
        # DE rose ~262 cycles before the start bit: wait into the data bits
        await Timer(1, unit="ns")
        await Timer((262 + 434 + 2 * 434 + 100) * CLK_PERIOD_NS, unit="ns")
        await ReadOnly()
        assert int(b.uio_oe.value) == UIO_DIR_IMAGE, "the client must be driving DE and TX"
        await Timer(1, unit="ns")
        b.rst_n.value = 0
        for _ in range(4):
            await RisingEdge(b.clk)
            await ReadOnly()
            assert int(b.uio_oe.value) == 0x00, "reset must release DE and TX at once"
        await Timer(1, unit="ns")
    finally:
        pads.stop()
