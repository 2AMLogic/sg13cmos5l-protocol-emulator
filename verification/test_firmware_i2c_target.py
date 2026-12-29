"""DUT-facing I2C target bench (issue #876, epic #863 phase 2).

The committed target image `firmware/asm/i2c_target.asm` (183 of 256
words) is loaded over the real serial load-phase pins onto the real top
and run forever, while an **independent controller** drives it through the
silicon-true pad model (`verification/uio_pads.py`): pull-ups on SCL
(`uio[6]`) and SDA (`uio[7]`), the controller as an external open-drain
driver on the pad model's board side, and the lines read back on `uio_in`.

The controller is `reference_models/i2c_controller.py`: it releases SCL and
then waits for the *line*, so a target that holds SCL low makes it wait,
and it measures how long it waited. Its timing is UM10204 Table 10 (via
`reference_models/i2c.py`, untouched) times that module's encoder margin --
never a firmware cycle count. The waveform it sees is graded by the
independent checker `check_transfer`, transfer by transfer, and compared
with what the controller itself decoded.

What is claimed, and checked here on the RTL
---------------------------------------------
* **Address match, ACK and NACK.** Address 0x50 is ACKed at both speed
  grades; another address (0x23) is NACKed and the byte it sends is not
  stored (the next read still returns the previous value).
* **One-byte write and read, a real round trip.** A written byte is read
  back as its **complement** (0x37 -> 0xC8, 0x5A -> 0xA5): the reply depends
  on the value written and is never that value, so a wiring loopback cannot
  pass. A write followed by a repeated START and a read (the shape of the
  committed controller images) decodes as one transfer.
* **Clock stretching.** A byte with bit 7 set is a "convert" command: the
  next read holds SCL low for 513 cycles before its first data bit. The
  polling controller waits (measured below), the target's SCL pad is seen
  pulling low, and the checker counts that clock as stretched while every
  other clock is unstretched.
* **More than one byte.** With the controller's ACK the target sends the
  byte again; with its NACK it stops.

Negative controls (a suite that cannot fail cannot cite its passes)
-------------------------------------------------------------------
1. *A controller that does not poll* (`poll_scl=False`, the way
   `i2c_{std,fast}_sr.asm` behave) reads the stretched byte **wrong**, and
   an unstretched target right: it is the stretch that defeats it.
2. *A target that cannot ACK*: the committed source with the address ACK
   image (0x40) replaced by the idle image, re-assembled in memory.
3. *A target that cannot stretch*: both stretch WAITs removed in memory.
4. *The DUT's own waveform compressed 0.9x* fails `check_transfer` on
   Table 10's f_SCL ceiling (the controller paces 1.2x every floor, so the
   compressed t_LOW and t_HIGH are still legal).

Driven by `klt functional-verification` (see
`verification/request-firmware-i2c-target.json`) against
`src/tt_um_2amlogic_protocol_emulator.v`. Like its siblings this file is
input to that flow, not a pytest module. Deterministic: committed image,
fixed transfer lists, no randomization.

Not shown here: the committed controller images against this target on a
two-chip bus. Their transfer shapes are reproduced by the controller model
(write, write + repeated START + read, the non-polling negative control),
but no run puts `i2c_*_sr_poll.hex` on the other end of the wires; that
bench is the follow-up this PR leaves open.
"""

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, Timer
from cocotb.utils import get_sim_time

from reference_models.i2c import check_transfer
from reference_models.i2c_controller import ControllerDriver, Transfer, run
from reference_models.waveform import Signal

try:
    from firmware_artifacts import parse_hex_image
except ImportError:  # module run without verification/ on sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from firmware_artifacts import parse_hex_image
try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import asm  # noqa: E402  (path-shimmed import of the committed assembler)

from test_firmware_i2c import CLK_PERIOD_NS, i2c_board, scale_signal  # noqa: E402
from test_protocol_emulator import load_program  # noqa: E402

#: DR 0030's bus row: SCL on W2, SDA on W3. (The controller images sit on
#: uio[2] and uio[3]; this image is a bus-row variant, `on: i2c`.)
SCL_BIT, SDA_BIT = 6, 7
ADDRESS = 0x50
SRC = REPO_ROOT / "firmware" / "asm" / "i2c_target.asm"
HEX = REPO_ROOT / "firmware" / "build" / "i2c_target.hex"

#: The committed image's own numbers, stated here and checked against it.
WORDS = 183
LINT_WARNINGS = 30          # one per handshake branch, all sanctioned
STRETCH_CYCLES = 513        # the .cyclesec target_stretch section

#: ns a wait must last to count as the target's stretch: 513 cycles of hold
#: less the controller's own low phase, with margin. Per grade.
STRETCH_MIN_NS = {True: 8_000.0, False: 4_000.0}
#: An unstretched clock: the line is high at the controller's next tick.
UNSTRETCHED_MAX_NS = 2 * CLK_PERIOD_NS
#: reads in the sequence that follow a convert byte
STRETCHED_READS = 2


def T(address, write=(), read=0, sr=False):
    return Transfer(address, write=tuple(write), read=read, sr=sr)


#: The evidence sequence: plain write, plain read, write + Sr + read (the
#: committed controllers' shape), a foreign address, two bytes with the
#: controller's ACK, a convert byte and its stretched read, a three-byte
#: write (last wins) and its readback.
SEQUENCE = [
    T(ADDRESS, write=(0x37,)),
    T(ADDRESS, read=1),
    T(ADDRESS, write=(0x5A,), read=1, sr=True),
    T(0x23, write=(0x11,)),
    T(ADDRESS, read=2),
    T(ADDRESS, write=(0xB4,)),
    T(ADDRESS, read=1),
    T(ADDRESS, write=(0x00, 0xFF, 0xA5)),
    T(ADDRESS, read=1),
]
#: What `check_transfer` must decode for each: (address, R/W, data, ACKs,
#: stretched clocks). A byte with bit 7 set (0xB4, and 0xA5 as the last of
#: three) is a convert command, so the read that follows it is stretched.
EXPECTED = [
    (0x50, 0, [0x37], [True, True], 0),
    (0x50, 1, [0xC8], [True, False], 0),
    (0x50, 0, [0x5A, 0xA1, 0xA5], [True, True, True, False], 0),
    (0x23, 0, [0x11], [False, False], 0),
    (0x50, 1, [0xA5, 0xA5], [True, True, False], 0),
    (0x50, 0, [0xB4], [True, True], 0),
    (0x50, 1, [0x4B], [True, False], 1),
    (0x50, 0, [0x00, 0xFF, 0xA5], [True] * 4, 0),
    (0x50, 1, [0x5A], [True, False], 1),          # 0xA5 has bit 7 set too
]
#: The controller's own record of the same sequence.
CTL_WRITTEN = [0xA0, 0x37, 0xA1, 0xA0, 0x5A, 0xA1, 0x46, 0x11, 0xA1,
               0xA0, 0xB4, 0xA1, 0xA0, 0x00, 0xFF, 0xA5, 0xA1]
CTL_WRITE_ACKS = [True, True, True, True, True, True, False, False, True,
                  True, True, True, True, True, True, True, True]
CTL_READ = [0xC8, 0xA5, 0xA5, 0xA5, 0x4B, 0x5A]
CTL_READ_ACKS = [False, False, True, False, False, False]

CONVERT = [T(ADDRESS, write=(0xB4,)), T(ADDRESS, read=1)]


def committed_words():
    return parse_hex_image(HEX)


def mutated(replacements):
    """The committed source with `replacements` (old, new) applied, each
    exactly once, re-assembled in memory (never written to the tree)."""
    text = SRC.read_text(encoding="utf-8")
    for old, new in replacements:
        assert text.count(old) == 1, f"expected exactly one {old!r}"
        text = text.replace(old, new)
    return asm.assemble_text(text).words


def no_ack_target():
    """Address ACK image 0x40 replaced by the idle image: SDA never pulls
    low for an ACK, so every byte the controller writes reads NACK."""
    return mutated([("LDI   R2, 0x40         ; ACK: SDA low while SCL is low",
                     "LDI   R2, 0xC0         ; NEGCTL-NOACK")])


def no_stretch_target():
    """The SCL pull and both stretch WAITs dropped: the convert command is
    not honoured and the target never touches SCL."""
    return mutated([("        OUT   UIO_OUT, R3     ; clock stretching: 0x80 = SCL low, SDA released\n"
                     "        WAIT  255\n"
                     "        WAIT  255             ; 513 cycles\n",
                     "        NOP                   ; NEGCTL-NOSTRETCH\n"
                     "        NOP\n        NOP\n"),
                    ("        OUT   UIO_OUT, R2     ; (R1 without bit 6: SCL stays low)",
                     "        NOP                   ; NEGCTL-NOSTRETCH")])


def assert_target_pads(pads, tag, stretched):
    """A target drives only SCL and SDA, only ever low, without
    contention: SDA always (its ACKs and read data), SCL only if it
    stretched."""
    mask = (1 << SCL_BIT) | (1 << SDA_BIT)
    pads.assert_no_contention()
    assert pads.oe_unknown == 0, f"{tag}: uio_oe unknown on 0x{pads.oe_unknown:02x}"
    assert pads.oe_seen & ~mask == 0 and pads.oe_seen, (
        f"{tag}: the target drove uio pins 0x{pads.oe_seen:02x}; only SCL|SDA = 0x{mask:02x}"
    )
    assert pads.drove_high == 0, f"{tag}: drove uio pins 0x{pads.drove_high:02x} HIGH"
    want = mask if stretched else 1 << SDA_BIT
    assert pads.drove_low == want, (
        f"{tag}: the target pulled 0x{pads.drove_low:02x} low, expected 0x{want:02x}"
    )


async def session(dut, transfers, fast_mode, *, words=None, poll_scl=True,
                  max_cycles=600_000, settle=200):
    """Load `words` on the DUT and run `transfers` against it. Returns
    `(report, scl, sda, pads)`: the controller's record and the two lines
    as the pads resolved them."""
    words = committed_words() if words is None else words
    assert len(words) <= 256
    pads = i2c_board(dut, scl=SCL_BIT, sda=SDA_BIT).start()
    await load_program(dut, words)
    assert pads.resets == 1 and pads.oe_seen == 0, (
        f"uio pads 0x{pads.oe_seen:02x} enabled between reset release and the end of the load"
    )
    drv = ControllerDriver(run(transfers, fast_mode=fast_mode, poll_scl=poll_scl))
    scl, sda = Signal(1, "scl"), Signal(1, "sda")
    lines, idle = (1, 1), 0
    for _ in range(max_cycles):
        await RisingEdge(dut.clk)
        await ReadOnly()
        now = (pads.level(SCL_BIT), pads.level(SDA_BIT))
        t = float(get_sim_time("ns"))
        if now != lines:
            if now[0] != lines[0]:
                scl.add(t, now[0])
            if now[1] != lines[1]:
                sda.add(t, now[1])
            lines = now
        await Timer(1, unit="ns")
        # the controller answers the lines it just sampled
        pull_scl, pull_sda = drv.tick(t, now[0], now[1])
        pads.set_open_drain(SCL_BIT, pull_scl)
        pads.set_open_drain(SDA_BIT, pull_sda)
        if drv.done and now == (1, 1):
            idle += 1
            if idle > settle:
                break
    pads.stop()
    assert drv.done, "the controller never finished: a wait timed out or the bus is stuck"
    return drv.report, scl, sda, pads


def grade(scl, sda, report, fast_mode):
    """Every transfer window of the controller's run, decoded by the
    independent checker."""
    return [check_transfer(scl, sda, t0=t0, t1=t1, fast_mode=fast_mode)
            for t0, t1 in report.windows]


def one_transfer(scl, sda, report, index, fast_mode):
    t0, t1 = report.windows[index]
    return check_transfer(scl, sda, t0=t0, t1=t1, fast_mode=fast_mode)


def assert_stretch(report, fast_mode, tag):
    """Exactly the convert reads' first data clocks wait, and no other
    clock waits longer than a tick or two."""
    big = [i for i, s in enumerate(report.stretches_ns) if s >= STRETCH_MIN_NS[fast_mode]]
    assert len(big) == STRETCHED_READS, f"{tag}: waits {report.stretches_ns}"
    assert all(s <= UNSTRETCHED_MAX_NS for i, s in enumerate(report.stretches_ns) if i not in big), (
        f"{tag}: another clock waited: {report.stretches_ns}"
    )
    return [report.stretches_ns[i] for i in big]


# =======================================================================
# Tests
# =======================================================================


@cocotb.test()
async def test_target_image_fresh(dut):
    """The committed image and report match the committed source, the
    source fits the 256-word program store, its lint warnings are exactly
    the handshake branches, and the one fixed interval is stated."""
    program = asm.assemble_file(SRC)
    drift = asm.check_against(program, HEX.parent)
    assert not drift, drift
    assert committed_words() == program.words
    assert len(program.instructions) == WORDS <= 256
    assert len(program.warnings) == LINT_WARNINGS, program.warnings
    assert all("IN-sampled" in w for w in program.warnings), program.warnings
    assert [(s.name, s.cycles) for s in program.sections] == [("target_stretch", STRETCH_CYCLES)]
    assert not any(i.mnemonic == "HALT" for i in program.instructions), "the target must run forever"
    dut._log.info(f"i2c_target: {WORDS}/256 words, {LINT_WARNINGS} handshake warnings, "
                  f"stretch {STRETCH_CYCLES} cycles")


@cocotb.test()
async def test_target_against_independent_controller(dut):
    """Both grades: the whole sequence passes -- ACK/NACK, the complement
    round trip, write + repeated START + read, two bytes, the stretched
    read -- graded by the checker and by the controller's own decode."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    for fast_mode in (True, False):
        tag = "i2c_target " + ("Fast" if fast_mode else "Standard")
        report, scl, sda, pads = await session(dut, SEQUENCE, fast_mode)
        reports = grade(scl, sda, report, fast_mode)
        assert len(reports) == len(EXPECTED), f"{tag}: {len(reports)} transfers decoded"
        for i, (r, want) in enumerate(zip(reports, EXPECTED)):
            dut._log.info(f"{tag} transfer {i}: {r} "
                          f"{ {k: round(v, 1) for k, v in r.measurements.items()} }")
            assert r.ok, f"{tag} transfer {i}: {r}"
            got = (r.address, r.read_bit, r.data_bytes, r.acks, r.stretched_clocks)
            assert got == want, f"{tag} transfer {i}: decoded {got} vs expected {want}"
        assert not report.timeouts, f"{tag}: waits given up at {report.timeouts}"
        assert report.write_bytes == CTL_WRITTEN, [hex(b) for b in report.write_bytes]
        assert report.write_acks == CTL_WRITE_ACKS, f"{tag}: write ACKs {report.write_acks}"
        assert report.read_bytes == CTL_READ, [hex(b) for b in report.read_bytes]
        assert report.read_acks == CTL_READ_ACKS, f"{tag}: read ACKs {report.read_acks}"
        held = assert_stretch(report, fast_mode, tag)
        dut._log.info(f"{tag}: the controller waited {[round(h) for h in held]} ns on the stretched clocks")
        assert_target_pads(pads, tag, stretched=True)
        # the bus is released again: the target is back at its idle wait
        assert pads.level(SCL_BIT) == 1 and pads.level(SDA_BIT) == 1


@cocotb.test()
async def test_target_negative_controls(dut):
    """Four controls: three that must not pass, and the control for the first."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    # 1a. a controller that does not poll reads an unstretched target right
    report, scl, sda, _ = await session(
        dut, [T(ADDRESS, write=(0x37,)), T(ADDRESS, read=1)], False, poll_scl=False)
    assert report.read_bytes == [0xC8], report.read_bytes

    # 1b. ... and the stretched byte wrong: either the controller decodes
    # something else, or the waveform it clocked is not even a transfer
    report, scl, sda, pads = await session(dut, CONVERT, False, poll_scl=False)
    try:
        r = one_transfer(scl, sda, report, 1, False)
        verdict = (f"decoded {r.data_bytes} acks={r.acks} ok={r.ok}", r.data_bytes != [0x4B] or not r.ok)
    except ValueError as exc:
        verdict = (f"not a transfer: {exc}", True)
    dut._log.info(f"non-polling controller against the stretched read: {verdict[0]}")
    assert verdict[1], f"the non-polling controller should misread the stretch: {report.read_bytes}"
    assert report.read_bytes != [0x4B], report.read_bytes
    assert_target_pads(pads, "non-polling vs stretch", stretched=True)

    # 2. a target that cannot ACK
    report, scl, sda, _ = await session(dut, SEQUENCE[:1], False, words=no_ack_target())
    r = one_transfer(scl, sda, report, 0, False)
    assert r.acks[0] is False and report.write_acks[0] is False, (
        f"the NEGCTL-NOACK mutant must NACK the address where the committed image ACKs: {r}"
    )

    # 3. a target that cannot stretch
    report, scl, sda, pads = await session(dut, CONVERT, False, words=no_stretch_target())
    r = one_transfer(scl, sda, report, 1, False)
    assert r.ok and r.data_bytes == [0x4B], r
    assert r.stretched_clocks == 0, r
    assert report.stretched(STRETCH_MIN_NS[False]) == 0, report.stretches_ns
    assert_target_pads(pads, "NEGCTL-NOSTRETCH", stretched=False)

    # 4. the DUT's own waveform, compressed 0.9x, fails the checker
    report, scl, sda, _ = await session(dut, SEQUENCE[:1], False)
    t0, t1 = report.windows[0]
    sq = check_transfer(scale_signal(scl, 0.9), scale_signal(sda, 0.9),
                        t0=0.9 * t0, t1=0.9 * t1, fast_mode=False)
    # the controller paces 1.2x every floor, so 0.9x leaves t_LOW and
    # t_HIGH legal and breaks only Table 10's f_SCL ceiling
    assert not sq.ok and any(x.startswith("t_SCL period") for x in sq.violations), sq.violations
    assert not any(x.startswith("t_LOW") for x in sq.violations), sq.violations
