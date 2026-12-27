"""DUT-facing bench for host-supplied I2C and SWD transactions (issue #1045).

The claim: the committed generic programs `firmware/asm/i2c_txn.asm` and
`firmware/asm/swd_txn.asm`, with the request table the host tool
`firmware/tools/host_txn.py` writes for a request, loaded over the real
serial load-phase pins onto the real top and run by the ISA core, perform the
host's transaction on the pads and report the result as a strobed, tagged byte
frame on `uo_out` / `uio[7]` that the same host tool decodes. No RTL or ISA
change; the request is data in the image.

What is graded, and by whom
---------------------------
1. **I2C** (`reference_models/i2c.py`, the passive checker and encoder, with a
   scripted reactive peripheral): the decoded address, write bytes, repeated
   START, read bytes and every ACK/NACK slot are the model's; every Table 10
   Fast-mode minimum is checked by the model (`check_transfer`); the data the
   peripheral drove is compared with what the host tool decoded.
2. **SWD** (`reference_models/swd.py`, the interactive target model with its
   MEM-AP): line resets, the switch, every request, turnaround, ACK, write
   data and ownership are the model's; a read's result is compared with the
   model's addressed word; a write is shown to have changed the model's
   memory. A target that answers WAIT / FAULT / no valid ACK, or sends a wrong
   read parity (a bench-side flip of the model's parity bit), is an error.
3. **The host tool**: every run's reply bytes (captured at the strobe's rising
   edges) go through `host_txn.decode_result`; a success must agree with the
   models, every error case must be a distinct error and never data, a cut
   reply is a truncated error, and each run's image is identified by the
   SHA-256 the tool prints for it.

Driven by `klt functional-verification` (`verification/request-firmware-host-
txn.json`) at RTL. No gate-level run is claimed by this bench.
"""

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time

from reference_models.i2c import check_transfer, minimum_ns
from reference_models.swd import (
    ACK_BAD,
    ACK_FAULT,
    ACK_NONE,
    ACK_OK,
    ACK_WAIT,
    TRAILING_IDLE_MIN,
    MemAp,
    SwdTarget,
)
from reference_models.waveform import Signal
from uio_pads import UioPads

try:
    from repo_root import find_repo_root
except ImportError:  # module run without verification/ on sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import asm  # noqa: E402
import host_txn as ht  # noqa: E402

from test_protocol_emulator import load_program  # noqa: E402
from test_firmware_swd import TargetAgent  # noqa: E402  (the target agent; no test objects)
from test_firmware_i2c_sr import drive_peripheral_sr  # noqa: E402

CLK_PERIOD_NS = 20
SCL_BIT, SDA_BIT = 2, 3          # SCL / SWCLK on uio[2], SDA / SWDIO on uio[3]
STROBE_BIT = 7                   # the result strobe on uio[7]
#: the uio pins each program may drive: its two lines and the strobe
I2C_OE_MASK = (1 << SCL_BIT) | (1 << SDA_BIT) | (1 << STROBE_BIT)
SWD_OE_MASK = I2C_OE_MASK
SWD_RELEASED_OE = SWD_OE_MASK & ~(1 << SDA_BIT)
I2C_T_LOW, I2C_T_HIGH = 70, 55   # the committed budgets, in cycles
I2C_FAST = True


# =======================================================================
# Running a program and capturing the chip's reply
# =======================================================================


def board(dut, name):
    """Pull-ups on the two lines (I2C open-drain; ADIv5's SWDIO pull-up and a
    defined SWCLK), nothing on the other `uio` lines: uio[7] is the design's
    strobe output."""
    return UioPads(dut, pulls={SCL_BIT: "up", SDA_BIT: "up"}, name=name)


async def run_words(dut, words, cycles, *, driver_factory, pads):
    """Load `words`, start `driver_factory(pads)` (the peripheral or the target
    agent), and capture `uo_out`, `uio_out`, `uio_oe` and the two lines at
    every edge for `cycles`. Returns the trace (one dict per edge, edge 0 the
    MODE-drop edge)."""
    assert len(words) <= 256
    pads.start()
    await load_program(dut, words)
    assert pads.resets == 1 and pads.oe_seen == 0, (
        f"uio pads 0x{pads.oe_seen:02x} enabled between reset release and the end of the load"
    )
    driver = cocotb.start_soon(driver_factory(pads))
    await ReadOnly()
    trace = [snapshot(dut, pads)]
    await Timer(1, unit="ns")
    for _ in range(cycles):
        await RisingEdge(dut.clk)
        await ReadOnly()
        trace.append(snapshot(dut, pads))
        await Timer(1, unit="ns")
    driver.kill()
    pads.stop()
    return trace


def _level(pads, bit):
    """A resolved line as 0 / 1, or 'x' under contention (the pad model's
    own log is the grade; the trace only needs to carry it)."""
    level = pads.levels[bit]
    return int(level) if level in ("0", "1") else "x"


def snapshot(dut, pads):
    return {
        "uo": int(dut.uo_out.value) if dut.uo_out.value.is_resolvable else None,
        "uio": int(dut.uio_out.value) if dut.uio_out.value.is_resolvable else None,
        "oe": int(dut.uio_oe.value) if dut.uio_oe.value.is_resolvable else None,
        "scl": _level(pads, SCL_BIT),
        "sda": _level(pads, SDA_BIT),
    }


def strobed_bytes(trace):
    """The chip's reply: `uo_out` at every rising edge of the strobe bit."""
    out = []
    for prev, row in zip(trace, trace[1:]):
        if (row["uio"] >> STROBE_BIT) & 1 and not (prev["uio"] >> STROBE_BIT) & 1:
            assert row["uo"] is not None, "uo_out unknown under a strobe"
            out.append(row["uo"])
    return out


def line_signal(trace, key):
    """A reference-model `Signal` of one captured line, in ns from edge 0."""
    sig = Signal(trace[0][key])
    last = trace[0][key]
    for i, row in enumerate(trace[1:], start=1):
        if row[key] != last:
            sig.add(i * CLK_PERIOD_NS, row[key])
            last = row[key]
    return sig


def oe_masks(trace):
    return {row["oe"] for row in trace}


# =======================================================================
# I2C
# =======================================================================


def i2c_script(req, nack_at=None, read_bytes=b""):
    """The peripheral's script for `req`: the SCL falls it answers with an ACK
    (low) and the falls on which it drives a read bit; `nack_at` names the
    slot left released: ``addr_w``, ``addr_r`` or ``("data", k)``."""
    ack_falls, read_bits = set(), {}
    falls = 0

    def byte_falls(bits=None):
        nonlocal falls
        for i in range(8):
            falls += 1
            if bits is not None:
                read_bits[falls] = (bits >> (7 - i)) & 1

    def ack(slot):
        nonlocal falls
        falls += 1
        if nack_at != slot:
            ack_falls.add(falls)

    byte_falls()
    ack("addr_w")
    for k, _b in enumerate(req.write):
        byte_falls()
        ack(("data", k))
    if req.read:
        falls += 1                      # the low before the repeated START
        byte_falls()                    # the repeated START's SCL fall is bit 1's fall
        ack("addr_r")
        for j in range(req.read):
            byte_falls(read_bytes[j] if j < len(read_bytes) else 0)
            falls += 1                  # the controller's own ACK / NACK slot
    return ack_falls, read_bits


def i2c_run_cycles(req):
    clocks = sum(9 for _ in range(1 + len(req.write) + (1 + req.read if req.read else 0))) + 2
    return 256 + clocks * (I2C_T_LOW + I2C_T_HIGH + 40) + 200 + 600


async def run_i2c(dut, req, *, nack_at=None, read_bytes=b"", tag=""):
    image = req.build_image()
    trace = await run_words(
        dut, image.words, i2c_run_cycles(req), pads=board(dut, f"i2c{tag}"),
        driver_factory=lambda pads: drive_peripheral_sr(dut, pads, *i2c_script(req, nack_at, read_bytes), {}),
    )
    return trace, image


def grade_i2c(trace, req, read_bytes, tag, nack_at=None):
    scl, sda = line_signal(trace, "scl"), line_signal(trace, "sda")
    report = check_transfer(scl, sda, fast_mode=I2C_FAST)
    assert report.violations == [], f"{tag}: {[v for v in report.violations]}"
    assert report.address == req.address, f"{tag}: decoded address 0x{report.address:02x}"
    assert report.read_bit == 0, f"{tag}: the first byte must be the W address"
    n = len(req.write)
    want = [] if nack_at == "addr_w" else list(req.write)
    if isinstance(nack_at, tuple):
        want = list(req.write[: nack_at[1] + 1])
    n_acks = 1 if nack_at == "addr_w" else (nack_at[1] + 2 if isinstance(nack_at, tuple) else n + 1)
    if req.read and not (nack_at == "addr_w" or isinstance(nack_at, tuple)):
        want += [(req.address << 1) | 1]
        if nack_at != "addr_r":
            want += list(read_bytes[: req.read])
    assert report.data_bytes == want, f"{tag}: decoded {report.data_bytes!r}, wanted {want!r}"
    want_acks = ([nack_at != "addr_w"] + [nack_at != ("data", k) for k in range(n)])[:n_acks]
    read_phase = req.read and nack_at != "addr_w" and not isinstance(nack_at, tuple)
    if read_phase:
        want_acks += [nack_at != "addr_r"] + ([] if nack_at == "addr_r" else [True] * (req.read - 1) + [False])
    assert report.acks == want_acks, f"{tag}: ACKs {report.acks!r}, wanted {want_acks!r}"
    assert report.stretched_clocks == 0, f"{tag}: {report.stretched_clocks} stretched clocks"
    m = report.measurements
    assert m["t_LOW(min)"] >= I2C_T_LOW * CLK_PERIOD_NS - 1e-6, (tag, m["t_LOW(min)"])
    assert m["t_HIGH(min)"] >= I2C_T_HIGH * CLK_PERIOD_NS - 1e-6, (tag, m["t_HIGH(min)"])
    assert m["t_SCL(min)"] >= (I2C_T_LOW + I2C_T_HIGH) * CLK_PERIOD_NS - 1e-6, (tag, m["t_SCL(min)"])
    for key, value in m.items():
        if key.startswith("t_HD;STA@") or key.startswith("t_SU;STA@") or key == "t_SU;STO":
            floor = minimum_ns(key.split("@")[0].replace(";", ";"), I2C_FAST)
            assert value >= floor, (tag, key, value, floor)
    # open-drain: a line's oe is low while it is released; the strobe stays push-pull
    oes = oe_masks(trace)
    assert oes <= {0x00, 0x80, 0x84, 0x88, 0x8C}, f"{tag}: uio_oe masks {oes}"
    return report, m


# =======================================================================
# SWD
# =======================================================================


def swd_mem():
    return {0x20000000: 0x11111111, 0x20000004: 0xCAFEF00D, 0x20000008: 0x55555555,
            0x2000000C: 0x00000001, 0x20000010: 0xFFFFFFFE, 0x20000014: 0x80000000}


class ParityFlipTarget(SwdTarget):
    """The model with one read's parity bit inverted on the wire (the bench's
    bad-parity target); everything else is the model's own."""

    def __init__(self, flip_at=None, **kw):
        super().__init__(**kw)
        self.flip_at = flip_at

    def _launch_ap_response(self, t, f, n):
        super()._launch_ap_response(t, f, n)
        if n == self.flip_at and len(self._resp_bits) == 36:
            self._resp_bits[35] ^= 1


def swd_target(req, *, acks=None, flip_at=None, mem=None):
    memory = swd_mem() if mem is None else mem
    return ParityFlipTarget(
        flip_at=flip_at, ap=MemAp(mem=memory), acks=acks)


SWD_RUN_CYCLES = 4200


async def run_swd(dut, req, *, acks=None, flip_at=None, mem=None, tag=""):
    image = req.build_image()
    model = swd_target(req, acks=acks, flip_at=flip_at, mem=mem)
    pads = board(dut, f"swd{tag}")

    async def agent_factory(pads):
        agent = TargetAgent(dut, pads, model)
        await agent._run()

    trace = await run_words(dut, image.words, SWD_RUN_CYCLES, driver_factory=agent_factory, pads=pads)
    model.finish(float(get_sim_time("ns")))
    return trace, image, model


def grade_swd(trace, model, tag):
    assert model.violations == [], f"{tag}: {[str(v) for v in model.violations]}"
    assert model.connected, f"{tag}: the target never connected"
    info = model.report()
    assert info["trailing_idle_low"] >= TRAILING_IDLE_MIN, (tag, info["trailing_idle_low"])
    # nothing enabled until the program's UIO_DIR write; from then on the
    # pins are only ever "all three driven" or "SWDIO released"
    first = next(i for i, row in enumerate(trace) if row["oe"])
    oes = oe_masks(trace[first:])
    assert oes <= {SWD_OE_MASK, SWD_RELEASED_OE}, f"{tag}: uio_oe masks {oes}"
    # SWDIO ownership from the trace: released on every response-phase rise
    rises = []
    prev = trace[0]["scl"]
    for i, row in enumerate(trace[1:], start=1):
        if row["scl"] == 1 and prev == 0:
            rises.append(i)
        prev = row["scl"]
    assert len(rises) == len(model.wire), (tag, len(rises), len(model.wire))
    for e, (phase, _bit) in zip(rises, model.wire):
        oe_bit = (trace[e]["oe"] >> SDA_BIT) & 1
        if phase in ("response", "await-turnaround"):
            assert oe_bit == 0, f"{tag}: SWDIO driven at {phase} rise {e}"
        elif phase in ("request", "write-data"):
            assert oe_bit == 1, f"{tag}: SWDIO not driven at {phase} rise {e}"
    return info


def swd_data_phases(model):
    return [ph for ph, _ in model.wire].count("write-data")


# =======================================================================
# Tests
# =======================================================================


@cocotb.test()
async def test_committed_images_fresh(dut):
    """Both committed images match their sources, their tables sit at the
    documented word and hold the default request, and the host tool's own
    freshness check passes."""
    for src, hex_path, table, request in (
        (ht.I2C_SRC, ht.I2C_HEX, ht.I2C_TABLE, ht.I2C_DEFAULT_REQUEST),
        (ht.SWD_SRC, ht.SWD_HEX, ht.SWD_TABLE, ht.SWD_DEFAULT_REQUEST),
    ):
        program = asm.assemble_file(src)
        drift = asm.check_against(program, hex_path.parent)
        assert not drift, f"committed firmware/build/ artifacts drifted: {drift}"
        assert len(program.words) <= 256
        assert program.words[table:] == request.table_words(), src
        assert program.words[table - 1] == 0xF000, f"{src.name}: the table must follow HALT"
        dut._log.info(f"{src.name}: {len(program.words)} words, table at 0x{table:02X}, "
                      f"{len(program.warnings)} lint warnings")
    assert ht.main(["--check"]) == 0


@cocotb.test()
async def test_i2c_host_requests_pass_on_rtl(dut):
    """Write-then-read over several addresses, data values and lengths, from
    the minimum (an address probe: nothing written, nothing read) to the
    documented maximum (16 written, 16 read): the model passes every clock,
    the tool decodes exactly the bytes the peripheral drove."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    cases = [
        (ht.I2cRequest(0x50, (0x5A,), 1), b"\xB4"),
        (ht.I2cRequest(0x23, (0x01, 0x02, 0x03), 2), b"\x00\xFF"),
        (ht.I2cRequest(0x08, (), 16), bytes(range(0x10, 0x20))),
        (ht.I2cRequest(0x77, tuple(range(16)), 0), b""),
        (ht.I2cRequest(0x3A, (), 0), b""),
        (ht.I2cRequest(0x12, (0xFF, 0x00), 3), b"\x5A\xA5\x7F"),
        (ht.I2cRequest(0x6B, (0x10, 0x20, 0x30, 0x40, 0x50, 0x60, 0x70, 0x80), 5), b"\x01\x02\x03\x04\x05"),
    ]
    for req, read_bytes in cases:
        tag = ht.describe(req)
        trace, image = await run_i2c(dut, req, read_bytes=read_bytes)
        report, m = grade_i2c(trace, req, read_bytes, tag)
        reply = strobed_bytes(trace)
        result = ht.decode_result(reply, "i2c", req.read)
        assert result.status == ht.I2C_OK
        assert result.data == read_bytes[: req.read], (tag, result.data)
        dut._log.info(f"{tag}: image {image.sha256[:16]}.. reply {bytes(reply).hex(' ')} "
                      f"t_LOW {m['t_LOW(min)'] / CLK_PERIOD_NS:.0f} t_HIGH {m['t_HIGH(min)'] / CLK_PERIOD_NS:.0f} "
                      f"t_SCL {m['t_SCL(min)'] / CLK_PERIOD_NS:.0f} cycles")


@cocotb.test()
async def test_i2c_errors_are_errors_never_data(dut):
    """A missing acknowledge on the W address, on a write data byte and on
    the R address: each ends the transfer with STOP, the model decodes the
    NACK slot, and the tool reports the status as an error without data. A
    cut reply is a truncated error."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    for req, nack_at, status in [
        (ht.I2cRequest(0x50, (0x5A,), 1), "addr_w", ht.I2C_ADDR_NACK),
        (ht.I2cRequest(0x50, (0x5A, 0x3C), 2), ("data", 1), ht.I2C_DATA_NACK),
        (ht.I2cRequest(0x50, (0x5A,), 1), "addr_r", ht.I2C_ADDR_NACK),
        (ht.I2cRequest(0x31, (), 0), "addr_w", ht.I2C_ADDR_NACK),
    ]:
        tag = f"{ht.describe(req)} nack {nack_at}"
        trace, image = await run_i2c(dut, req, nack_at=nack_at, read_bytes=b"\xB4")
        grade_i2c(trace, req, b"\xB4", tag, nack_at)
        reply = strobed_bytes(trace)
        try:
            ht.decode_result(reply, "i2c", req.read)
            raise AssertionError(f"{tag}: a NACK decoded as a success: {reply!r}")
        except ht.TransactionError as exc:
            assert exc.status == status, (tag, exc.status)
            assert reply == [ht.TAG_STATUS, status], (tag, reply)
        dut._log.info(f"{tag}: image {image.sha256[:16]}.. reply {bytes(reply).hex(' ')}")
    # a missing or cut result
    for cut in ([], reply[:1]):
        try:
            ht.decode_result(cut, "i2c", 0)
            raise AssertionError(f"a {len(cut)}-byte reply decoded as a success")
        except ht.ResultError as exc:
            assert exc.kind == "truncated"




def swclk_cycles(info):
    """(shortest SWCLK high, shortest SWCLK low) over every phase, in cycles."""
    return (min(lo for lo, _ in info["swclk_high_cycles"].values()),
            min(lo for lo, _ in info["swclk_low_cycles"].values()))


@cocotb.test()
async def test_swd_host_requests_pass_on_rtl(dut):
    """A word read and a word write at several host-chosen addresses and
    values: the model decodes every request with no violation, a read returns
    the model's addressed word, a write changes that word and no other."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    cases = [
        (ht.SwdRequest("read", 0x20000004), None),
        (ht.SwdRequest("read", 0x20000014), None),
        (ht.SwdRequest("read", 0xE000ED00), {0xE000ED00: 0x410CC601}),
        (ht.SwdRequest("read", 0x00000000), {0x00000000: 0x00000000}),
        (ht.SwdRequest("write", 0x20000004, 0x12345678), None),
        (ht.SwdRequest("write", 0x20000010, 0x00000001), None),
        (ht.SwdRequest("write", 0xFFFFFFFC, 0xFFFFFFFF), None),
        (ht.SwdRequest("write", 0x20000000, 0x00000000), None),
    ]
    for req, mem in cases:
        tag = ht.describe(req)
        before = dict(swd_mem() if mem is None else mem)
        trace, image, model = await run_swd(dut, req, mem=dict(before))
        info = grade_swd(trace, model, tag)
        reply = strobed_bytes(trace)
        expect = ht.SWD_READ_SLOTS if req.op == "read" else 0
        result = ht.decode_result(reply, "swd", expect)
        assert result.status == ht.SWD_OK
        assert model.acks == [ACK_OK] * (4 if req.op == "read" else 3), (tag, model.acks)
        if req.op == "read":
            assert result.word == before[req.address], (tag, result.word)
            assert model.ap.mem == before, f"{tag}: a read changed memory"
        else:
            assert result.data == b""
            assert model.ap.mem == {**before, req.address: req.value}, (tag, model.ap.mem)
            assert swd_data_phases(model) > 0, tag
        high, low = swclk_cycles(info)
        dut._log.info(f"{tag}: image {image.sha256} reply {bytes(reply).hex(' ')} "
                      f"SWCLK high >= {high} low >= {low} cycles")


@cocotb.test()
async def test_swd_errors_are_errors_never_data(dut):
    """WAIT, FAULT, no ACK and an invalid ACK on each transaction of a read
    and of a write, and a bad read parity: each is its own error, no data is
    reported, and a rejected write leaves memory unchanged."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    read = ht.SwdRequest("read", 0x20000008)
    write = ht.SwdRequest("write", 0x20000008, 0xA5A50001)
    statuses = [(ACK_WAIT, ht.SWD_WAIT), (ACK_FAULT, ht.SWD_FAULT),
                (ACK_NONE, ht.SWD_NO_ACK), (ACK_BAD, ht.SWD_NO_ACK)]
    cases = [(req, n, ack, status)
             for req, count in ((read, 4), (write, 3))
             for n in range(1, count + 1)
             for ack, status in statuses]
    for req, n, ack, status in cases:
        tag = f"{ht.describe(req)} {ack} at request {n}"
        trace, image, model = await run_swd(dut, req, acks={n: ack})
        grade_swd(trace, model, tag)
        assert model.acks[-1] == ack and len(model.acks) == n, (tag, model.acks)
        assert model.ap.mem == swd_mem(), f"{tag}: memory changed"
        reply = strobed_bytes(trace)
        assert reply == [ht.TAG_STATUS, status], (tag, reply)
        try:
            ht.decode_result(reply, "swd", ht.SWD_READ_SLOTS if req.op == "read" else 0)
            raise AssertionError(f"{tag}: decoded as a success")
        except ht.TransactionError as exc:
            assert exc.status == status, (tag, exc.status)
        dut._log.info(f"{tag}: image {image.sha256} reply {bytes(reply).hex(' ')}")

    tag = f"{ht.describe(read)} bad parity"
    trace, image, model = await run_swd(dut, read, flip_at=4)
    grade_swd(trace, model, tag)
    reply = strobed_bytes(trace)
    try:
        ht.decode_result(reply, "swd", ht.SWD_READ_SLOTS)
        raise AssertionError(f"{tag}: decoded as a success")
    except ht.TransactionError as exc:
        assert exc.status == ht.SWD_PARITY, (tag, exc.status)
    dut._log.info(f"{tag}: image {image.sha256} reply {bytes(reply).hex(' ')}")
    # a cut reply
    for cut in ([], reply[:20], reply[:-2], reply[:-1]):
        try:
            ht.decode_result(cut, "swd", ht.SWD_READ_SLOTS)
            raise AssertionError(f"a {len(cut)}-byte reply decoded")
        except ht.ResultError as exc:
            assert exc.kind == "truncated", (len(cut), exc.kind)
