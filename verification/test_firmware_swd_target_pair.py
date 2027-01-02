"""SWD target against our own probes: late start, stop, and the clock limit (issue #895).

`test_firmware_swd_target.py` grades `firmware/build/swd_target.hex` against the
independent host model. This bench covers what that one leaves open. The RTL runs
the unmodified 1,009-word image on Engine 1, with a small Engine 0 supervisor that
starts and stops it, as in the hopping demo. The probe is a second chip: the
cycle-accurate ISA model (`reference_models/isa.py`) running one of our images,
stepped clock for clock and joined through `UioPads`, which reports any cycle in
which both ends drive SWDIO to different levels.

1. Conversation: `swd_lanelink_probe` (`host_txn.py` request tables, 320 clocks per
   SWCLK) writes a new word and reads it back. Each leg first starts the target in
   the middle of somebody else's traffic, where it must stay silent, and ends by
   stopping it in the middle of a frame, where it must release SWDIO.
2. Broken targets: wrong parity, wrong ACK and a late release must each be caught.
3. Limit: the stock `swd_probe.hex` (4 to 9 clocks per SWCLK) gets no answer, and
   the independent host finds the shortest SWCLK half-period that works.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer

try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

ROOT = find_repo_root(globals().get("__file__"))
for _p in (ROOT / "firmware" / "tools", ROOT / "fpga" / "icepi_zero"):
    sys.path.insert(0, str(_p))

import asm  # noqa: E402
import host_txn  # noqa: E402
import loadseq  # noqa: E402
import run_fpga_twoboard_txn as twoboard  # noqa: E402
from firmware_artifacts import parse_hex_image  # noqa: E402
from reference_models import isa  # noqa: E402
from reference_models.swd import ACK_OK  # noqa: E402
from reference_models.swd_host import (  # noqa: E402
    REQ_AP_DRW_R,
    REQ_AP_DRW_W,
    REQ_AP_TAR_W,
    REQ_DP_DPIDR_R,
    REQ_DP_RDBUFF_R,
    REQ_DP_SELECT_W,
    SwdHostDriver,
    SwdTransferOp,
    SwjConnectOp,
)
from test_firmware_swd_target import (  # noqa: E402
    CLK_PERIOD_NS,
    SWCLK_BIT,
    SWDIO_BIT,
    SWDIO_MASK,
    committed_words,
    mutated_words,
    swd_target_board,
)

STOCK_PROBE = ROOT / "firmware" / "build" / "swd_probe.hex"
STOCK_SWCLK_BIT, STOCK_SWDIO_BIT = 2, 3
ADDRESS = 0x20000004
RUN_GATE = 0x04  # ui_in[2]: high runs Engine 1, low stops it
PROBE_RUN_LIMIT = 175_000
#: Clocks from the gate falling to the pads being released: the supervisor's
#: three-instruction poll loop, the ENG_CTRL write, and the engine reset.
RELEASE_CLOCKS = 10
#: SWCLK half-periods, in core clocks. 75 works. 74 works only for some words and
#: clock alignments, so the failing control uses 72. What runs out is the time to
#: decode an AP DRW read before its ACK.
MIN_HALF_CLOCKS = 75
TOO_SHORT_HALF_CLOCKS = 72

SUPERVISOR = """
        LDI   R0, 0x90          ; target = Engine 1, run mask unchanged
        WCTL  ENG_CTRL, R0
        LDI   R0, 0xC0          ; SWDIO and SWCLK belong to Engine 1
        WCTL  PIN_UIO_MASK, R0
        LDI   R0, 0x11          ; Engine 1 writes and reads the shared buffer
        WCTL  BUF_CFG, R0
        LDI   R2, 0x04
stopped:
        IN    R3, UI_IN
        AND   R3, R2
        BZ    stopped
        LDI   R0, 0x13
        WCTL  ENG_CTRL, R0      ; run
running:
        IN    R3, UI_IN
        AND   R3, R2
        BNZ   running
        LDI   R0, 0x11
        WCTL  ENG_CTRL, R0      ; stop
        JMP   stopped
"""


def start_clock(dut) -> None:
    Clock(dut.clk, CLK_PERIOD_NS, unit="ns", impl="gpi").start()


def lane_probe(request: host_txn.SwdRequest) -> list[int]:
    return twoboard.build_swd_lanelink_probe_image(request).words


def read_reply(nibbles: list[int], request: host_txn.SwdRequest):
    """Decode the probe's strobed nibbles; raises on any non-OK status or bad parity."""
    assert len(nibbles) % 2 == 0, f"odd nibble count {len(nibbles)}"
    reply = [lo | hi << 4 for lo, hi in zip(nibbles[::2], nibbles[1::2])]
    slots = host_txn.SWD_READ_SLOTS if request.op == "read" else 0
    return host_txn.decode_result(reply, "swd", slots)


def probe_level(row, bit: int):
    return (row.uio_out >> bit) & 1 if (row.uio_oe >> bit) & 1 else None


class Target:
    """The RTL target on Engine 1 and the two-wire board around it."""

    def __init__(self, dut):
        self.dut = dut
        self.pads = swd_target_board(dut)
        self.wire = (None, None)

    async def load(self, words: list[int]) -> None:
        self.dut.uio_in.value = 0
        sup = asm.assemble_text(SUPERVISOR, "<eng0_swd_sup>").words
        for ui_in, uio_in, rst_n, ena in loadseq.generate_multibank_steps({0: sup, 1: words}):
            self.dut.ui_in.value = ui_in
            self.dut.uio_in.value = uio_in
            self.dut.rst_n.value = rst_n
            self.dut.ena.value = ena
            await RisingEdge(self.dut.clk)
        self.pads.start()
        self.drive(None, None)
        await self.clocks(40)
        assert self.pads.oe_seen == 0, "pads driven before Engine 1 was started"

    def drive(self, swclk, swdio) -> None:
        for bit, new, old in zip((SWCLK_BIT, SWDIO_BIT), (swclk, swdio), self.wire):
            if new is None:
                self.pads.release(bit)
            elif new != old:
                self.pads.drive(bit, new)
        self.wire = (swclk, swdio)

    def run(self, on: bool) -> None:
        self.dut.ui_in.value = RUN_GATE if on else 0

    def driving(self) -> bool:
        oe = int(self.dut.uio_oe.value)
        assert oe & ~SWDIO_MASK == 0, f"target drove uio_oe=0x{oe:02x}"
        return bool(oe)

    async def clock(self) -> None:
        """One clock; returns in the writable phase after it."""
        await RisingEdge(self.dut.clk)
        await ReadOnly()
        self.drove = self.driving()
        self.level = self.pads.level(SWDIO_BIT)
        await Timer(1, unit="ns")

    async def clocks(self, n: int) -> None:
        for _ in range(n):
            await self.clock()

    async def stop_and_check(self, tag: str) -> None:
        self.run(False)
        for waited in range(1, RELEASE_CLOCKS + 1):
            await self.clock()
            if not self.drove:
                break
        assert not self.drove, f"{tag}: SWDIO still driven {RELEASE_CLOCKS} clocks after the stop"
        self.drive(None, None)
        for _ in range(500):
            await self.clock()
            assert not self.drove, f"{tag}: a stopped target drove SWDIO"
        assert self.level == 1, f"{tag}: the pull-up did not restore SWDIO"
        self.dut._log.info("%s: pads released within %d clocks", tag, waited)


async def run_probe(target: Target, words: list[int], *, pins=(SWCLK_BIT, SWDIO_BIT),
                    limit: int = PROBE_RUN_LIMIT, stop_when=None):
    """Step a probe image on the ISA model against the RTL until it halts.

    Returns the strobed nibbles and the number of clocks in which the target drove.
    `stop_when(cycle, drove, level)` ends the run early."""
    probe = isa.Machine(words)
    nibbles: list[int] = []
    strobe = drove = 0
    target.level = 1
    for cycle in range(limit):
        row = probe.row
        target.drive(*(probe_level(row, bit) for bit in pins))
        swclk = probe_level(row, pins[0]) or 0
        # Both chips sample this clock edge: the probe sees the resolved SWDIO.
        own = probe_level(row, pins[1])
        seen = target.pads.level(SWDIO_BIT) if own is None else own
        probe.step(0, swclk << pins[0] | seen << pins[1])
        probe.events.clear()
        await target.clock()
        drove += target.drove
        now = (probe.row.uio_out >> 4) & 1
        if now and not strobe:
            nibbles.append(probe.row.uo_out & 0x0F)
        strobe = now
        if stop_when is not None and stop_when(cycle, target.drove, target.level):
            return nibbles, drove
        if probe.halted:
            return nibbles, drove
    raise AssertionError(f"probe did not finish in {limit} clocks")


def other_targets_traffic() -> list[tuple[int, int]]:
    """Resolved (SWCLK, SWDIO) per clock of a complete write to some other target."""
    probe = isa.Machine(lane_probe(host_txn.SwdRequest("write", 0x20000008, 0xFFFF0F0F)))
    peer = isa.Machine(committed_words())
    wire = []
    while not probe.halted:
        own, theirs = probe_level(probe.row, SWDIO_BIT), probe_level(peer.row, SWDIO_BIT)
        swclk = probe_level(probe.row, SWCLK_BIT) or 0
        swdio = next((v for v in (theirs, own) if v is not None), 1)
        wire.append((swclk, swdio))
        pins = swclk << SWCLK_BIT | swdio << SWDIO_BIT
        probe.step(0, pins)
        peer.step(0, pins)
        probe.events.clear()
        peer.events.clear()
    return wire


#: (word, clock of the other conversation at which the target starts, where it is
#: stopped). One SWCLK is 320 clocks; connect takes 118 of them, then each transfer 46.
BIT = 320
LEGS = (
    (0xCAFEBABE, 20 * BIT, "ack"),                        # in the first line reset
    (0x12345678, (118 + 46 + 30) * BIT + 77, "read-0"),   # in SELECT write data
    (0x80000001, (118 + 5 * 46 + 25) * BIT + 200, "read-1"),  # in RDBUFF read data
    (0x0F1E2D3C, (118 + 4 * 46 + 4) * BIT + 130, "write"),    # in a request
)


@cocotb.test()
async def test_conversation_with_late_start_and_stop_in_frame(dut):
    """Four legs on one load: silent late start, write, read back, stop in frame."""
    start_clock(dut)
    target = Target(dut)
    await target.load(committed_words())
    traffic = other_targets_traffic()
    seen = []
    for word, start_at, stop_in in LEGS:
        # Start in the middle of the other conversation and hear it out.
        for cycle in range(start_at - 200, len(traffic)):
            target.drive(*traffic[cycle])
            if cycle == start_at:
                target.run(True)
            await target.clock()
            assert not target.drove, f"target answered traffic it joined at clock {start_at}"

        write = host_txn.SwdRequest("write", ADDRESS, word)
        nibbles, _ = await run_probe(target, lane_probe(write))
        read_reply(nibbles, write)
        read = host_txn.SwdRequest("read", ADDRESS)
        nibbles, drove = await run_probe(target, lane_probe(read))
        got = read_reply(nibbles, read).word
        assert got == word, f"read 0x{got:08x} after writing 0x{word:08x}"
        assert drove > 30 * BIT
        seen.append(got)

        # Stop inside the DPIDR read, or inside the SELECT write that follows it.
        first_ack = (118 + 9) * BIT
        ok_ack = (first_ack, first_ack + 2 * BIT)
        data = (first_ack + 4 * BIT, first_ack + 34 * BIT)
        select_data = (118 + 46 + 20) * BIT

        def here(cycle, drove, level, where=stop_in):
            if where == "ack":
                return ok_ack[0] < cycle < ok_ack[1] and drove and level == 1
            if where == "write":
                return cycle > select_data
            return data[0] < cycle < data[1] and drove and level == int(where[-1])

        await run_probe(target, lane_probe(read), stop_when=here)
        assert target.drove == (stop_in != "write"), stop_in
        await target.stop_and_check(f"stop in {stop_in}")
    assert len(set(seen)) == len(LEGS)
    target.pads.assert_no_contention()
    target.pads.stop()


BROKEN = {
    "parity": ("wire_io", "        XOR   R3, R2\n        WCTL  PM_DATA_HI, R3\n        WCTL  PM_DATA_LO, R3\n"
               "        LDI   R3, 0x80\n        LDI   R2, 1\n        SUB   R1, R2\n        LDI   R2, 0x0F\n"
               "        AND   R2, R1\n        BNZ   rd_bit_w0",
               ("XOR   R3, R2", "MOV   R3, R2")),
    "ack": ("wire_io", "send_ok_read_r1:\n        LDI   R0, 0x01", ("LDI   R0, 0x01", "LDI   R0, 0x03")),
    "release": ("wire_io", "        BZ    rd_rel_w1\n        LDI   R0, 0x00\n        WCTL  UIO_DIR, R0",
                ("WCTL  UIO_DIR, R0", "NOP")),
}


@cocotb.test()
async def test_broken_targets_are_rejected(dut):
    """Each defect is caught for its own reason by our probe or by the pads."""
    start_clock(dut)
    read = host_txn.SwdRequest("read", ADDRESS)
    for name, (page, site, (old, new)) in BROKEN.items():
        assert site.count(old) == 1
        target = Target(dut)
        await target.load(mutated_words({page: [(site, site.replace(old, new))]}))
        target.run(True)
        await target.clocks(20)
        if name == "release":
            # The next host-driven low meets the target still holding its parity bit.
            try:
                await run_probe(target, lane_probe(read),
                                stop_when=lambda cycle, *_: cycle > (118 + 46 + 12) * BIT)
            except ValueError as exc:  # UioPads.level: both ends drive, the line is unknown
                assert "contention" in str(exc), exc
                await Timer(1, unit="ns")  # leave the read-only phase it was raised in
            assert [c.pin for c in target.pads.contention] == [SWDIO_BIT], (
                "NEGATIVE CONTROL FAILED: late release went unnoticed")
        else:
            nibbles, _ = await run_probe(target, lane_probe(read))
            want = {"parity": host_txn.SWD_PARITY, "ack": 0x12}[name]
            try:
                read_reply(nibbles, read)
            except host_txn.TransactionError as exc:
                assert exc.status == want, f"{name}: status 0x{exc.status:02x}, expected 0x{want:02x}"
            else:
                raise AssertionError(f"NEGATIVE CONTROL FAILED: {name} was accepted")
        target.pads.stop()
        target.run(False)
        dut._log.info("broken target %r rejected", name)


def host_script(word: int) -> list:
    steps = ((REQ_DP_DPIDR_R, 0), (REQ_DP_SELECT_W, 0), (REQ_AP_TAR_W, ADDRESS), (REQ_AP_DRW_W, word),
             (REQ_AP_DRW_R, 0), (REQ_DP_RDBUFF_R, 0))
    return [SwjConnectOp()] + [
        SwdTransferOp(raw_request_byte=req, write_data=data, trailing_idle=2) for req, data in steps]


async def host_run(target: Target, half_clocks: int, word: int) -> tuple[bool, int]:
    """Independent host at `half_clocks` per SWCLK phase. Returns success and the
    shortest SWCLK phase, in clocks, that the run really produced."""
    host = SwdHostDriver(host_script(word), half_period_ns=float(half_clocks))
    target.drive(0, 1)
    widths, last, width = [], 0, 0
    for tick in range(4 * half_clocks * 420):
        await target.clock()
        swclk, swdio = host.tick(float(tick), target.level, target_oe=target.drove)
        target.drive(swclk, swdio)
        if swclk != last:
            widths.append(width)
            last, width = swclk, 0
        width += 1
        if host.done:
            break
    assert host.done, "host did not finish"
    report = host.report
    good = (report.ok and all(t.ack == ACK_OK for t in report.transfers)
            and report.transfers[-1].read_data == word)
    return good, min(widths[1:])


@cocotb.test()
async def test_stock_probe_and_shortest_clock(dut):
    """The stock probe is too fast for this target; the limit is MIN_HALF_CLOCKS."""
    start_clock(dut)
    target = Target(dut)
    await target.load(committed_words())
    target.run(True)
    await target.clocks(20)
    _, drove = await run_probe(target, parse_hex_image(STOCK_PROBE),
                               pins=(STOCK_SWCLK_BIT, STOCK_SWDIO_BIT), limit=10_000)
    assert drove == 0, "the target answered the stock probe: update the recorded limit"

    target.drive(None, None)
    good, shortest = await host_run(target, MIN_HALF_CLOCKS, 0xA5C33C5A)
    dut._log.info("half-period %d: shortest SWCLK phase %d clocks", MIN_HALF_CLOCKS, shortest)
    assert good and shortest == MIN_HALF_CLOCKS, (good, shortest)
    target.pads.assert_no_contention()
    good, shortest = await host_run(target, TOO_SHORT_HALF_CLOCKS, 0x5A3CC3A5)
    assert not good and shortest == TOO_SHORT_HALF_CLOCKS, (good, shortest)
    target.pads.stop()
