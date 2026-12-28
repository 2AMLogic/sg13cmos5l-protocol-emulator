"""DUT-facing bench for host-supplied I2C and SWD transactions (issue #1045).

The claim: the generic programs `firmware/templates/i2c_txn.asm` and
`firmware/templates/swd_txn.asm`, with the request table the host tool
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
   The bench's target adds the connection rules of ARM IHI 0031G that the
   shared model leaves out (issue #1060): the first request after a line reset
   must read DPIDR, an access port needs debug power, any sticky flag faults
   everything but DPIDR, CTRL/STAT and ABORT, and CSW does not start as "word".
3. **The host tool**: every run's reply bytes (captured at the strobe's rising
   edges) go through `host_txn.decode_result`; a success must agree with the
   models, every error case must be a distinct error and never data, a cut
   reply is a truncated error, and each run's image is identified by the
   SHA-256 the tool prints for it.

Driven by `klt functional-verification` (`verification/request-firmware-host-
txn.json`) at RTL. No gate-level run is claimed by this bench.
"""

import sys
from dataclasses import dataclass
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
    AP_DRW,
    TRAILING_IDLE_MIN,
    WRITE_BITS,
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


async def run_i2c(dut, req, *, nack_at=None, read_bytes=b"", stretches=None, tag=""):
    image = req.build_image()
    stretches = stretches or {}
    trace = await run_words(
        dut, image.words, i2c_run_cycles(req) + sum(stretches.values()), pads=board(dut, f"i2c{tag}"),
        driver_factory=lambda pads: drive_peripheral_sr(dut, pads, *i2c_script(req, nack_at, read_bytes), stretches),
    )
    return trace, image


def grade_i2c(trace, req, read_bytes, tag, nack_at=None, stretched_clocks=0):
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
    assert report.stretched_clocks == stretched_clocks, f"{tag}: {report.stretched_clocks} stretched clocks"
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


@dataclass
class PoweredAp(MemAp):
    """The debug port state that outlives a line reset, and so outlives one
    image: the power request and its acknowledge. CSW starts as a byte access
    (its reset value is UNKNOWN, IHI 0031G C2.6)."""

    csw: int = 0
    power_request: int = 0
    power_ack: int = 0
    wdataerr: bool = False
    sticky_compare: bool = False
    sticky_overrun: bool = False
    transfer_controls: int = 0
    #: CTRL/STAT reads that still report the old ACKs during a transition
    power_delay: int = 0
    reset_request: int = 0
    reset_ack: int = 0
    #: the reset controller has not acknowledged the request yet
    reset_hold: bool = False

    @property
    def powered(self) -> bool:
        return self.power_request == ht.SWD_POWER_REQUEST and self.power_ack == ht.SWD_POWER_ACK

    def ctrl_stat(self) -> int:
        if self.power_delay:
            self.power_delay -= 1
        else:
            self.power_ack = self.power_request << 1  # each ACK is one bit above its REQ
        self.reset_ack = 0 if self.reset_hold else self.reset_request << 1
        return (self.power_request | self.power_ack | self.reset_request | self.reset_ack
                | self.transfer_controls | (self.sticky_error << 5) | (self.wdataerr << 7)
                | (self.sticky_compare << 4) | (self.sticky_overrun << 1))


def powered_ap(mem=None):
    """A target that an earlier connect request has powered up."""
    return PoweredAp(mem=swd_mem() if mem is None else mem, posted_initial=0x80000000,
                     power_request=ht.SWD_POWER_REQUEST, power_ack=ht.SWD_POWER_ACK)


class ScriptedTarget(SwdTarget):
    """The independent target's protocol state, with the connection rules it
    leaves out and the wire faults a test asks for."""

    def __init__(self, *, flip_at=None, bad_bits=None, flip_wdata=False, flip_ctrl_bits=(),
                 bus_error=False, **kw):
        super().__init__(**kw)
        self.flip_wdata = flip_wdata
        self.flip_ctrl_bits = flip_ctrl_bits
        self.bus_error = bus_error
        self.flip_at = flip_at
        self.bad_bits = bad_bits

    def _launch_ap_response(self, t, f, n):
        kind = (f.apn_dp, f.rn_w, (f.a3 << 1) | f.a2)
        if n == 1 and self.ap.transfer_controls & 1:  # line reset with ORUNDETECT set
            self.ap.sticky_overrun = True
        if n == 1 and kind != (0, 1, 0b00):
            self._v(t, "first-request-not-dpidr",
                    "the first request after a line reset must read DPIDR (IHI 0031G B4.3.3)")
            self.ack_overrides[n] = ACK_NONE
        elif n not in self.ack_overrides:
            if f.apn_dp == 1 and not self.ap.powered:
                self.ap.sticky_error = True
            # DPIDR read, CTRL/STAT read and ABORT write are the only requests a sticky flag lets through.
            if (self.ap.sticky_error or self.ap.wdataerr or self.ap.sticky_overrun) and kind not in (
                    (0, 1, 0b00), (0, 1, 0b01), (0, 0, 0b00)):
                self.ack_overrides[n] = ACK_FAULT
        super()._launch_ap_response(t, f, n)
        if self.bad_bits is not None and self.ack_log[-1] == ACK_BAD:
            self._resp_bits = list(self.bad_bits)
        if n == self.flip_at:
            assert len(self._resp_bits) == 36
            self._resp_bits[35] ^= 1

    def _wdata_rise(self, t, swdio, host_oe):
        slot = len(self._wbits)
        request = self._wreq
        if (request.apn_dp, request.a3, request.a2) == (0, 0, 1):
            if slot in self.flip_ctrl_bits:
                swdio ^= 1
            if slot == WRITE_BITS - 1 and swdio != sum(self._wbits) % 2:
                self.ap.wdataerr = True
        elif self.flip_wdata and request.apn_dp == 1 and request.a3 == 1 and slot == WRITE_BITS - 1:
            swdio ^= 1
        super()._wdata_rise(t, swdio, host_oe)

    def _dp_bank_zero(self, t):
        if self.ap.select is None or self.ap.select & 0xF:
            self._v(t, "dp-bank", "a CTRL/STAT access needs SELECT.DPBANKSEL = 0")

    def _ap_read(self, t, f, reg):
        if f.apn_dp == 0 and reg == 0b01:
            self._dp_bank_zero(t)
            value = self.ap.ctrl_stat()
            self.ap.log.append(("read", "CTRL/STAT", value))
            return value
        if f.apn_dp == 1 and reg == AP_DRW:
            self._word_size(t)
        return super()._ap_read(t, f, reg)

    def _word_size(self, t):
        if self.ap.csw & 0x37 != 0x02:
            self._v(t, "csw-not-word", f"a DRW access with CSW {self.ap.csw:#010x}")

    def _ap_write(self, t, f, value):
        reg = (f.a3 << 1) | f.a2
        if f.apn_dp == 0 and reg == 0b00:
            if value & 0x02:
                if self.ap.idcode & (1 << 16):
                    self._v(t, "minimal-abort", "STKCMPCLR must be zero when DPIDR.MIN is set (IHI 0031G B1.1)")
                else:
                    self.ap.sticky_compare = False
            if value & 0x04:
                self.ap.sticky_error = False
            if value & 0x08:
                self.ap.wdataerr = False
            if value & 0x10:
                self.ap.sticky_overrun = False
            self.ap.log.append(("write", "ABORT", value))
            return
        if f.apn_dp == 0 and reg == 0b01:
            self._dp_bank_zero(t)
            if self.ap.reset_request and not self.ap.reset_ack and not value & ht.SWD_RESET_REQUEST:
                self._v(t, "reset-request-withdrawn",
                        "CDBGRSTREQ cleared before CDBGRSTACK (IHI 0031G B2.4)")
            self.ap.power_request = value & ht.SWD_POWER_REQUEST
            self.ap.reset_request = value & ht.SWD_RESET_REQUEST
            self.ap.transfer_controls = value & 0x00FFF00D  # TRNCNT, TRNMODE and ORUNDETECT
            self.ap.log.append(("write", "CTRL/STAT", value))
            return
        if f.apn_dp == 1 and reg == 0b00:
            self.ap.csw = value
            self.ap.log.append(("write", "CSW", value))
            return
        if f.apn_dp == 1 and reg == AP_DRW:
            self._word_size(t)
        if self.bus_error and f.apn_dp == 1 and ((f.a3 << 1) | f.a2) == AP_DRW:
            self.ap.sticky_error = True  # accepted, then the memory access faulted
            return
        super()._ap_write(t, f, value)


SWD_RUN_CYCLES = 7000
#: requests in one read or write: DPIDR, SELECT, CSW, TAR, DRW, RDBUFF; in one connect: DPIDR, ABORT, SELECT, CTRL/STAT x2
SWD_ACCESS_REQUESTS, SWD_CONNECT_REQUESTS = 6, 5
SWD_DRW, SWD_RDBUFF = 5, 6


async def run_swd(dut, req, *, acks=None, flip_at=None, bad_bits=None, mem=None, ap=None, words=None,
                  tag="", **faults):
    image = req.build_image()
    model = ScriptedTarget(
        ap=powered_ap(mem) if ap is None else ap,
        acks=acks, flip_at=flip_at, bad_bits=bad_bits, **faults)
    pads = board(dut, f"swd{tag}")

    async def agent_factory(pads):
        agent = TargetAgent(dut, pads, model)
        await agent._run()

    trace = await run_words(dut, image.words if words is None else words, SWD_RUN_CYCLES, driver_factory=agent_factory, pads=pads)
    model.finish(float(get_sim_time("ns")))
    return trace, image, model


def grade_swd(trace, model, tag, *, expected_violations=()):
    assert tuple(v.kind for v in model.violations) == expected_violations, (
        f"{tag}: {[str(v) for v in model.violations]}")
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
        if phase in ("response", "await-turnaround", "ack-backoff"):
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
async def test_default_images_match_templates(dut):
    """The host builds both default requests byte for byte from source."""
    for src, request in (
        (ht.I2C_SRC, ht.I2C_DEFAULT_REQUEST),
        (ht.SWD_SRC, ht.SWD_DEFAULT_REQUEST),
    ):
        program = asm.assemble_file(src)
        image = request.build_image()
        assert image.words == program.words
        dut._log.info(f"{src.name}: {len(image.words)} words, image {image.sha256}")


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
        (ht.I2cRequest(0x51, tuple(range(16)), 16), bytes(range(0xF0, 0x100))),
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
        dut._log.info(f"{tag}: image {image.sha256} reply {bytes(reply).hex(' ')} "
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
        dut._log.info(f"{tag}: image {image.sha256} reply {bytes(reply).hex(' ')}")
    # a missing or cut result
    for cut in ([], reply[:1]):
        try:
            ht.decode_result(cut, "i2c", 0)
            raise AssertionError(f"a {len(cut)}-byte reply decoded as a success")
        except ht.ResultError as exc:
            assert exc.kind == "truncated"


@cocotb.test()
async def test_i2c_stretch_waits_for_resolved_clock(dut):
    """A stretch across the old ACK sample cannot turn a NACK into success."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    probe = ht.I2cRequest(0x50)
    trace, image = await run_i2c(dut, probe, nack_at="addr_w", stretches={9: 110})
    tag = f"{ht.describe(probe)} stretched address NACK"
    grade_i2c(trace, probe, b"", tag, nack_at="addr_w")
    reply = strobed_bytes(trace)
    assert reply == [ht.TAG_STATUS, ht.I2C_ADDR_NACK]
    dut._log.info(f"{tag}: image {image.sha256} reply {bytes(reply).hex(' ')}")

    # Hold SCL through each kind of high phase, including Sr and STOP.
    req = ht.I2cRequest(0x50, (0x5A,), 1)
    stretches = dict.fromkeys((1, 9, 18, 19, 28, 29, 37, 38), 180)
    trace, image = await run_i2c(dut, req, read_bytes=b"\xb4", stretches=stretches)
    tag = f"{ht.describe(req)} stretched write/read"
    grade_i2c(trace, req, b"\xb4", tag, stretched_clocks=6)
    reply = strobed_bytes(trace)
    assert ht.decode_result(reply, "i2c", 1).data == b"\xb4"
    dut._log.info(f"{tag}: image {image.sha256} reply {bytes(reply).hex(' ')}")


async def hold_sda(dut, pads, *, from_start, ack_fall=9):
    """A stuck line: SDA low from the start with nothing answering, or an
    ACK on the address that is then never released."""
    if from_start:
        pads.set_open_drain(SDA_BIT, 0)
        return
    falls, last = 0, "1"
    while True:
        await RisingEdge(dut.clk)
        await ReadOnly()
        level = pads.levels[SCL_BIT]
        if last == "1" and level == "0":
            falls += 1
        last = level
        # the START's fall is the first; the ACK slot follows the eighth bit
        if falls == ack_fall:
            await Timer(1, unit="ns")
            pads.set_open_drain(SDA_BIT, 0)
            return


@cocotb.test()
async def test_i2c_held_sda_is_never_success(dut):
    """SDA held low: no START can be issued, or no STOP appears. Neither is
    reported as success or as data."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    for req, from_start in ((ht.I2cRequest(0x50, (0x5A,), 1), True),
                            (ht.I2cRequest(0x50), False)):
        tag = f"{ht.describe(req)} SDA held {'from start' if from_start else 'at STOP'}"
        image = req.build_image()
        trace = await run_words(
            dut, image.words, i2c_run_cycles(req), pads=board(dut, f"held{int(from_start)}"),
            driver_factory=lambda pads: hold_sda(dut, pads, from_start=from_start))
        # the independent checker finds no such condition on the wire
        missing = "no START" if from_start else "no STOP"
        try:
            check_transfer(line_signal(trace, "scl"), line_signal(trace, "sda"), fast_mode=I2C_FAST)
            raise AssertionError(f"{tag}: the checker accepted the transfer")
        except ValueError as exc:
            assert missing in str(exc), (tag, str(exc))
        reply = strobed_bytes(trace)
        assert reply == [ht.TAG_STATUS, ht.I2C_BUS_HELD], (tag, reply)
        dut._log.info(f"{tag}: image {image.sha256} reply {bytes(reply).hex(' ')}")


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
        assert model.acks == [ACK_OK] * SWD_ACCESS_REQUESTS, (tag, model.acks)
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
             for req in (read, write)
             for n in range(1, SWD_ACCESS_REQUESTS + 1)
             for ack, status in statuses]
    for req, n, ack, status in cases:
        tag = f"{ht.describe(req)} {ack} at request {n}"
        trace, image, model = await run_swd(dut, req, acks={n: ack})
        grade_swd(trace, model, tag)
        if ack in (ACK_BAD, ACK_NONE):
            assert sum(phase == "ack-backoff" for phase, _ in model.wire) == WRITE_BITS
        assert model.acks[-1] == ack and len(model.acks) == n, (tag, model.acks)
        # the RDBUFF read after a write runs once memory has changed
        want_mem = {**swd_mem(), req.address: req.value} if req.op == "write" and n == SWD_RDBUFF else swd_mem()
        assert model.ap.mem == want_mem, f"{tag}: memory {model.ap.mem}"
        reply = strobed_bytes(trace)
        assert reply == [ht.TAG_STATUS, status], (tag, reply)
        try:
            ht.decode_result(reply, "swd", ht.SWD_READ_SLOTS if req.op == "read" else 0)
            raise AssertionError(f"{tag}: decoded as a success")
        except ht.TransactionError as exc:
            assert exc.status == status, (tag, exc.status)
        dut._log.info(f"{tag}: image {image.sha256} reply {bytes(reply).hex(' ')}")

    # ACK_NONE (111 via pull-up) and ACK_BAD (101) above, plus the
    # other three invalid encodings on the write whose data could collide.
    for bits in ((0, 0, 0), (0, 1, 1), (1, 1, 0)):
        tag = f"{ht.describe(write)} invalid ACK {bits} at request {SWD_DRW}"
        trace, image, model = await run_swd(dut, write, acks={SWD_DRW: ACK_BAD}, bad_bits=bits)
        grade_swd(trace, model, tag)
        received = [bit for phase, bit in model.wire if phase == "response"]
        assert received[-3:] == list(bits)
        assert sum(phase == "ack-backoff" for phase, _ in model.wire) == WRITE_BITS
        assert model.ap.mem == swd_mem()
        reply = strobed_bytes(trace)
        assert reply == [ht.TAG_STATUS, ht.SWD_NO_ACK]
        dut._log.info(f"{tag}: image {image.sha256} reply {bytes(reply).hex(' ')}")

    for n in (1, SWD_DRW, SWD_RDBUFF):
        tag = f"{ht.describe(read)} bad parity at request {n}"
        trace, image, model = await run_swd(dut, read, flip_at=n)
        grade_swd(trace, model, tag)
        assert model.acks == [ACK_OK] * n
        reply = strobed_bytes(trace)
        assert reply[-2:] == [ht.TAG_STATUS, ht.SWD_PARITY]
        if n != SWD_RDBUFF:
            assert len(reply) == 2
        try:
            ht.decode_result(reply, "swd", ht.SWD_READ_SLOTS)
            raise AssertionError(f"{tag}: decoded as a success")
        except ht.TransactionError as exc:
            assert exc.status == ht.SWD_PARITY, (tag, exc.status)
        dut._log.info(f"{tag}: image {image.sha256} reply {bytes(reply).hex(' ')}")
    reply_read = reply
    # a write the target ACKed and then discarded, or could not complete
    for fault in ("flip_wdata", "bus_error"):
        tag = f"{ht.describe(write)} {fault}"
        trace, image, model = await run_swd(dut, write, **{fault: True})
        kinds = [v.kind for v in model.violations]
        assert kinds == (["write-parity"] if fault == "flip_wdata" else []), (tag, kinds)
        assert model.acks == [ACK_OK] * SWD_DRW + [ACK_FAULT], (tag, model.acks)
        assert model.ap.mem == swd_mem(), f"{tag}: memory changed"
        reply = strobed_bytes(trace)
        assert reply == [ht.TAG_STATUS, ht.SWD_FAULT], (tag, reply)
        dut._log.info(f"{tag}: image {image.sha256} reply {bytes(reply).hex(' ')}")
    reply = reply_read
    # a cut reply
    for cut in ([], reply[:20], reply[:-2], reply[:-1]):
        try:
            ht.decode_result(cut, "swd", ht.SWD_READ_SLOTS)
            raise AssertionError(f"a {len(cut)}-byte reply decoded")
        except ht.ResultError as exc:
            assert exc.kind == "truncated", (len(cut), exc.kind)


@cocotb.test()
async def test_swd_connect_powers_the_target(dut):
    """From a target that has just powered up: an access before a connect is an
    error and never data; a connect turns the power on and says so; accesses
    then work with no further connect; a slow power-up is reported as such; and
    a connect clears the error a failed access left behind. Reconnects exercise
    a write parity error, a power-down with acknowledgments still high, which
    status polls without raising either request, and an unacknowledged debug
    reset request, which status polls without clearing it."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    connect = ht.SwdRequest("connect")
    read = ht.SwdRequest("read", 0x20000004)
    write = ht.SwdRequest("write", 0x20000008, 0xA5A50001)

    async def run(req, ap, tag, *, expected_violations=(), **kw):
        trace, image, model = await run_swd(dut, req, ap=ap, **kw)
        grade_swd(trace, model, tag, expected_violations=expected_violations)
        reply = strobed_bytes(trace)
        dut._log.info(f"{tag}: image {image.sha256} reply {bytes(reply).hex(' ')}")
        return reply, model

    def fresh(**kw):
        return PoweredAp(mem=swd_mem(), posted_initial=0x80000000, **kw)

    async def refused(req, ap, tag):
        reply, _ = await run(req, ap, tag)
        assert reply == [ht.TAG_STATUS, ht.SWD_FAULT], (tag, reply)
        assert ap.mem == swd_mem(), tag

    async def reads(ap, tag):
        reply, _ = await run(read, ap, tag)
        assert ht.decode_result(reply, "swd", ht.SWD_READ_SLOTS).word == ap.mem[read.address], tag

    def check_failed_connect(reply, ctrl_stat, kind):
        assert ht.decode_result(reply, "swd", ht.SWD_READ_SLOTS).word == ctrl_stat
        try:
            ht.decode_swd_connect(reply)
        except ht.ResultError as exc:
            assert exc.kind == kind, exc
        else:
            raise AssertionError(f"connect succeeded with CTRL/STAT {ctrl_stat:#010x}")

    ap = fresh()
    await refused(read, ap, f"{ht.describe(read)} before connect")
    await refused(write, ap, f"{ht.describe(write)} before connect")
    # the refused accesses left the sticky flag set: the connect has to clear it
    assert ap.sticky_error
    reply, model = await run(connect, ap, "swd connect")
    assert ht.decode_swd_connect(reply).word == 0xF0000000
    assert not ap.sticky_error
    assert model.acks == [ACK_OK] * SWD_CONNECT_REQUESTS
    await reads(ap, f"{ht.describe(read)} after connect")
    reply, _ = await run(write, ap, f"{ht.describe(write)} after connect")
    assert reply == [ht.TAG_STATUS, ht.SWD_OK]
    assert ap.mem == {**swd_mem(), write.address: write.value}

    ap = fresh(power_delay=1)
    reply, _ = await run(connect, ap, "swd connect slow power-up")
    check_failed_connect(reply, 0x50000000, "power-pending")
    reply, _ = await run(connect, ap, "swd connect slow power-up again")
    ht.decode_swd_connect(reply)
    await reads(ap, f"{ht.describe(read)} after a slow power-up")

    ap = powered_ap()
    reply, _ = await run(write, ap, f"{ht.describe(write)} bus error", bus_error=True)
    assert reply == [ht.TAG_STATUS, ht.SWD_FAULT]
    await refused(read, ap, f"{ht.describe(read)} with a sticky error")
    reply, _ = await run(connect, ap, "swd connect after a sticky error")
    ht.decode_swd_connect(reply)
    await reads(ap, f"{ht.describe(read)} after the error is cleared")

    ap = powered_ap()
    reply, model = await run(connect, ap, "swd connect corrupt CTRL/STAT write parity",
                             flip_ctrl_bits=(32,), expected_violations=("write-parity",))
    assert model.acks == [ACK_OK] * SWD_CONNECT_REQUESTS
    check_failed_connect(reply, 0xF0000080, "sticky-error")
    await refused(read, ap, f"{ht.describe(read)} after corrupt connect")
    reply, _ = await run(connect, ap, "swd connect clears WDATAERR")
    ht.decode_swd_connect(reply)
    await reads(ap, f"{ht.describe(read)} after WDATAERR is cleared")

    # The documented retry: status never writes CTRL/STAT, so both requests
    # stay low for as long as the old acknowledgments stay high.
    status = ht.SwdRequest("status")
    ap = powered_ap()
    ap.power_delay = 3
    reply, _ = await run(connect, ap, "swd connect before a held power-down", flip_ctrl_bits=(28, 30))
    check_failed_connect(reply, 0xA0000000, "power-pending")
    ap.log.clear()

    def check_status(reply, ctrl_stat, pending):
        assert ht.decode_result(reply, "swd", ht.SWD_READ_SLOTS).word == ctrl_stat
        try:
            ht.decode_swd_status(reply)
        except ht.ResultError as exc:
            assert pending and exc.kind == "power-down-pending", exc
        else:
            assert not pending, f"status accepted CTRL/STAT {ctrl_stat:#010x}"

    for attempt in (1, 2):
        reply, _ = await run(status, ap, f"swd status power-down pending {attempt}")
        check_status(reply, 0xA0000000, True)
    assert ap.power_request == 0
    reply, _ = await run(status, ap, "swd status power-down finished")
    check_status(reply, 0x00000000, False)
    assert [e[:2] for e in ap.log if e[1] == "CTRL/STAT"] == [("read", "CTRL/STAT")] * 3
    # the new request's ACKs are fresh: low on the first read, then high
    ap.power_delay = 1
    reply, _ = await run(connect, ap, "swd connect after power-down")
    check_failed_connect(reply, 0x50000000, "power-pending")
    reply, _ = await run(status, ap, "swd status power-up acknowledged")
    check_status(reply, 0xF0000000, False)
    await reads(ap, f"{ht.describe(read)} after a fresh power-up")

    # Losing both request bits preserves write parity. The target accepts
    # power-down, but its power controller still reports the previous ACKs.
    ap = powered_ap()
    ap.power_delay = 1
    reply, model = await run(connect, ap, "swd connect with stale power ACKs", flip_ctrl_bits=(28, 30))
    assert ("write", "CTRL/STAT", 0) in ap.log
    assert model.acks == [ACK_OK] * SWD_CONNECT_REQUESTS
    check_failed_connect(reply, 0xA0000000, "power-pending")
    await refused(read, ap, f"{ht.describe(read)} while power requests are low")
    reply, _ = await run(connect, ap, "swd connect restores power requests")
    assert ht.decode_swd_connect(reply).word == 0xF0000000
    await reads(ap, f"{ht.describe(read)} after power requests are restored")

    # Flipping CDBGRSTREQ and a read-only ACK bit preserves write parity. The
    # reset controller is slow: status must leave the request set until the ACK.
    ap = powered_ap()
    ap.reset_hold = True
    reply, _ = await run(connect, ap, "swd connect raises a reset request", flip_ctrl_bits=(26, 29))
    check_failed_connect(reply, 0xF4000000, "reset-request")
    ap.log.clear()
    for attempt in (1, 2):
        reply, _ = await run(status, ap, f"swd status reset pending {attempt}")
        assert ht.decode_result(reply, "swd", ht.SWD_READ_SLOTS).word == 0xF4000000
        try:
            ht.decode_swd_status(reply)
        except ht.ResultError as exc:
            assert exc.kind == "reset-pending", exc
        else:
            raise AssertionError("status accepted an unacknowledged reset request")
    assert ap.reset_request == ht.SWD_RESET_REQUEST
    ap.reset_hold = False
    reply, _ = await run(status, ap, "swd status reset acknowledged")
    check_status(reply, 0xFC000000, False)
    assert [e[:2] for e in ap.log if e[1] == "CTRL/STAT"] == [("read", "CTRL/STAT")] * 3
    reply, _ = await run(connect, ap, "swd connect after a reset request")
    assert ht.decode_swd_connect(reply).word == 0xF0000000
    assert ap.reset_request == 0
    await reads(ap, f"{ht.describe(read)} after a reset request")

    for n in range(1, SWD_CONNECT_REQUESTS + 1):
        for ack, status in ((ACK_WAIT, ht.SWD_WAIT), (ACK_FAULT, ht.SWD_FAULT),
                            (ACK_NONE, ht.SWD_NO_ACK), (ACK_BAD, ht.SWD_NO_ACK)):
            reply, model = await run(connect, fresh(), f"swd connect {ack} at request {n}", acks={n: ack})
            assert reply == [ht.TAG_STATUS, status] and len(model.acks) == n, (n, ack, reply)
    reply, _ = await run(connect, fresh(), "swd connect bad parity", flip_at=SWD_CONNECT_REQUESTS)
    assert reply[-2:] == [ht.TAG_STATUS, ht.SWD_PARITY]


@cocotb.test()
async def test_swd_startup_adapts_abort_to_dpidr(dut):
    """The first write uses the right ABORT mask for both kinds of debug port."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    for op, decode in (("status", ht.decode_swd_status), ("connect", ht.decode_swd_connect)):
        req = ht.SwdRequest(op)
        for idcode, abort in ((0x0BC11477, 0x1C), (0x4BA00477, 0x1E)):
            tag = f"{ht.describe(req)} on DPIDR {idcode:#010x}"
            ap = PoweredAp(idcode=idcode, sticky_error=True, wdataerr=True, sticky_overrun=True,
                           sticky_compare=(abort == 0x1E))
            trace, image, model = await run_swd(dut, req, ap=ap)
            grade_swd(trace, model, tag)
            assert ap.log[:2] == [("read", "DPIDR", idcode), ("write", "ABORT", abort)]
            assert sum(entry[1] == "ABORT" for entry in ap.log) == 1, ap.log
            reply = bytes(strobed_bytes(trace))
            assert decode(reply).word == (0xF0000000 if op == "connect" else 0)
            dut._log.info(f"{tag}: image {image.sha256} reply {reply.hex(' ')}")

    req = ht.SwdRequest("connect")
    tag = f"{ht.describe(req)} with bad DPIDR parity"
    ap = PoweredAp(idcode=0x0BC11477)
    trace, image, model = await run_swd(dut, req, ap=ap, flip_at=1)
    grade_swd(trace, model, tag)
    assert ap.log == [("read", "DPIDR", ap.idcode)]
    reply = bytes(strobed_bytes(trace))
    assert reply == bytes((ht.TAG_STATUS, ht.SWD_PARITY))
    dut._log.info(f"{tag}: image {image.sha256} reply {reply.hex(' ')}")


@cocotb.test()
async def test_swd_connect_rejects_wrong_transfer_controls(dut):
    """Valid wire parity does not guarantee a normal-mode CTRL/STAT write."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    connect = ht.SwdRequest("connect")

    async def run(req, ap, case, **faults):
        tag = f"{ht.describe(req)} {case}"
        trace, image, model = await run_swd(dut, req, ap=ap, **faults)
        grade_swd(trace, model, tag)
        reply = bytes(strobed_bytes(trace))
        dut._log.info(f"{tag}: image {image.sha256} reply {reply.hex(' ')}")
        return reply, model

    async def reject_connect(ap, bit):
        # Flip a read-only ACK bit as well, preserving write parity.
        reply, model = await run(connect, ap, f"with transfer control bit {bit} set", flip_ctrl_bits=(bit, 29))
        assert model.acks == [ACK_OK] * SWD_CONNECT_REQUESTS
        assert ht.decode_result(reply, "swd", ht.SWD_READ_SLOTS).word == (0xF0000000 | (1 << bit))
        try:
            ht.decode_swd_connect(reply)
        except ht.ResultError as exc:
            assert exc.kind == "transfer-controls", exc
        else:
            raise AssertionError(f"connect accepted transfer control bit {bit}")

    for bit in (2, 3, 12):
        await reject_connect(powered_ap(), bit)

    ap = powered_ap()
    await reject_connect(ap, 0)
    reply, _ = await run(ht.SwdRequest("status"), ap, "after an overrun")
    assert ht.decode_swd_status(reply).word == 0xF0000001
    reply, _ = await run(connect, ap, "restoring normal transfer controls")
    assert ht.decode_swd_connect(reply).word == 0xF0000000
    read = ht.SwdRequest("read", 0x20000004)
    reply, _ = await run(read, ap, "after normal transfer controls were restored")
    assert ht.decode_result(reply, "swd", ht.SWD_READ_SLOTS).word == ap.mem[read.address]


@cocotb.test()
async def test_swd_target_rejects_the_old_sequence(dut):
    """The bench's own check: a table without the DPIDR read, or without the
    CSW write, is caught by the target."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    req = ht.SwdRequest("read", 0x20000004)
    words = req.build_image().words
    table = len(words) - len(req.table_words())
    # table: switch 3, DPIDR 2, SELECT 7, CSW 7, ...
    for first, count, kind in ((3, 2, "first-request-not-dpidr"), (12, 7, "csw-not-word")):
        cut = words[:table + first] + words[table + first + count:]
        _trace, _image, model = await run_swd(dut, req, words=cut)
        assert {v.kind for v in model.violations} == {kind}, [str(v) for v in model.violations]
