"""DUT-facing IEEE 1149.1 JTAG controller firmware bench (issue #859).

Claim verified on `tt_um_2amlogic_protocol_emulator` (RTL unchanged):
`firmware/asm/jtag_probe.asm` (`firmware/build/jtag_probe.hex`, 128 words, 0
data-dependent branch warnings), loaded over the real serial load-phase pins
and executed by Engine 0 on the frozen 16-opcode ISA, acts as an IEEE 1149.1
JTAG controller on the Digilent 6-pin upper `uio` row (`TMS = uio[0]`,
`TDI = uio[1]`, `TDO = uio[2]`, `TCK = uio[3]`; `UIO_DIR = 0x0B`,
`UIO_OD = 0x00`):

  1. Clocks 5 rising `TCK` edges with `TMS = 1` (`Test-Logic-Reset`).
  2. Navigates to `Shift-DR` and shifts out 32 bits of `IDCODE` LSB first,
     sampling `TDO` in the `TCK`-low window before each rising `TCK` edge and
     publishing masked `TDO` (`0x04` or `0x00`) on `uo_out`.
  3. Navigates to `Shift-IR` and shifts 16 ones (`BYPASS`, supporting TAP
     instruction registers up to `MAX_IR_LEN = 16` bits), publishing masked
     `TDO` (`...01` IR capture followed by shifted-in ones) on `uo_out`.
  4. Navigates through `Update-IR` to `Shift-DR` and shifts the non-palindromic
     8-bit pattern `0x4B` (`0b0100_1011`, LSB first) plus 1 flush bit through
     the 1-bit `BYPASS` register, observing the mandatory captured `0` followed
     by `0x4B` delayed by 1 `TCK` bit on `uo_out`.
  5. Navigates through `Update-DR` to `Run-Test/Idle`, rests with `TCK = 0`,
     `TMS = 0`, `TDI = 0`, and executes `HALT`.

The target is the independent IEEE 1149.1 TAP reference model
(`verification/reference_models/jtag.py`), tested across four distinct
`(ir_length, idcode, ir_capture)` configurations (`ir_length` in `{4, 5, 8, 16}`
and four distinct 32-bit `IDCODE` values).

Negative controls (each must make grading fail for its intended reason):
  1. Wrong `TMS` sequence (corrupted `Select-DR-Scan -> Select-IR-Scan`
     transition fails to load `BYPASS`; 4-clock `TMS=1` reset fails
     `tms-reset-short`; halting before `Run-Test/Idle` fails
     `not-in-run-test-idle`).
  2. Late `TDO` sample (sampling `IN R3, UIO_IN` after the `TCK` falling edge
     instead of in the `TCK`-low window before the rising `TCK` edge shifts
     sampled `IDCODE` and misses `BYPASS`'s captured `0`).
  3. Wrong bit order (shifting `BYPASS` pattern `0x4B` MSB-first produces
     `0xD2 != 0x4B`; decoding `IDCODE` MSB-first produces bit-reversed words).
  4. Clearing TDI on the final Shift-IR bit loads 0x7fff on a 16-bit TAP.
"""

from bisect import bisect_left
import re
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import First, ReadOnly, RisingEdge, Timer, ValueChange
from cocotb.utils import get_sim_time

from reference_models import isa
from reference_models.jtag import (
    RUN_TEST_IDLE,
    SHIFT_DR,
    SHIFT_IR,
    TEST_LOGIC_RESET,
    JtagTap,
    assert_bypass_load,
)
from uio_pads import UioPads

try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))

sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import asm  # noqa: E402
from firmware_artifacts import parse_hex_image  # noqa: E402
from test_protocol_emulator import load_program  # noqa: E402

SRC = REPO_ROOT / "firmware" / "asm" / "jtag_probe.asm"
HEX = REPO_ROOT / "firmware" / "build" / "jtag_probe.hex"

#: Simulation clock period naming target-spec row 4's unconfirmed 50 MHz.
CLK_PERIOD_NS = 20

#: Digilent 6-pin JTAG Pmod upper row (`uio[3:0]`, DR 0010 `jtag` phase).
TMS_BIT, TDI_BIT, TDO_BIT, TCK_BIT = 0, 1, 2, 3
JTAG_OUT_MASK = (1 << TMS_BIT) | (1 << TDI_BIT) | (1 << TCK_BIT)  # 0x0B

EXPECTED_WORDS = 128
MAX_IR_LEN = 16
BYPASS_PATTERN = 0x4B  # 0b0100_1011 (non-palindromic: bit-reverse is 0xD2)
EXPECTED_RISES = 77
CYCLES = 900


def bits_lsb(value: int, width: int):
    return [(value >> i) & 1 for i in range(width)]


def int_from_lsb(bits) -> int:
    return sum((b & 1) << i for i, b in enumerate(bits))


def int_from_msb(bits) -> int:
    val = 0
    for b in bits:
        val = (val << 1) | (b & 1)
    return val


def jtag_board(dut):
    """Pads wired as a 4-wire JTAG header: IEEE 1149.1 pull-ups on TMS, TDI,
    and TDO (holding TDO=1 while tri-stated outside Shift-IR/Shift-DR), TCK
    pulled low while controller pad drivers are disabled during load, and
    unused uio[7:4] tied low."""
    return UioPads(
        dut,
        pulls={TMS_BIT: "up", TDI_BIT: "up", TDO_BIT: "up", TCK_BIT: "down"},
        tie={p: 0 for p in range(4, 8)},
        name="jtag-board",
    )


def start_clock(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())


class TargetAgent:
    """Connects `JtagTap` to `UioPads`.

    On every settled pad/OE change, feeds `(tck, tms, tdi)` and host OE flags
    into `JtagTap.on_pad`, then 1 ns later applies `JtagTap.drive` (`None` ->
    high-Z pull-up, `0`/`1` -> driven `TDO`). Because `JtagTap` updates `TDO`
    strictly on `TCK` falling edges, `TDO` transitions 1 ns after `TCK` falls.
    """

    def __init__(self, dut, pads: UioPads, model: JtagTap):
        self.dut = dut
        self.pads = pads
        self.model = model
        self._tms = 1
        self._tdi = 1
        self._task = None
        self.unknown = 0

    def start(self):
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self):
        if self._task is not None:
            self._task.kill()
            self._task = None

    async def _run(self):
        while True:
            await First(ValueChange(self.dut.uio_in), ValueChange(self.dut.uio_oe))
            await ReadOnly()
            tck_s = self.pads.levels[TCK_BIT]
            tms_s = self.pads.levels[TMS_BIT]
            tdi_s = self.pads.levels[TDI_BIT]
            for s in (tck_s, tms_s, tdi_s):
                if s not in ("0", "1"):
                    self.unknown += 1
            if tms_s in ("0", "1"):
                self._tms = int(tms_s)
            if tdi_s in ("0", "1"):
                self._tdi = int(tdi_s)
            if tck_s in ("0", "1"):
                oe = int(self.dut.uio_oe.value)
                self.model.on_pad(
                    float(get_sim_time("ns")),
                    int(tck_s),
                    self._tms,
                    self._tdi,
                    tck_host_oe=bool((oe >> TCK_BIT) & 1),
                    tms_host_oe=bool((oe >> TMS_BIT) & 1),
                    tdi_host_oe=bool((oe >> TDI_BIT) & 1),
                    tdo_host_oe=bool((oe >> TDO_BIT) & 1),
                )
            await Timer(1, unit="ns")
            if self.model.drive is None:
                self.pads.release(TDO_BIT)
            else:
                self.pads.drive(TDO_BIT, self.model.drive)


def committed_words():
    return parse_hex_image(HEX)


async def run_probe(dut, words, model: JtagTap, *, cycles: int = CYCLES):
    pads = jtag_board(dut).start()
    await load_program(dut, words)
    assert pads.resets == 1 and pads.oe_seen == 0, (
        f"uio pads 0x{pads.oe_seen:02x} enabled during reset/load"
    )
    agent = TargetAgent(dut, pads, model).start()
    await ReadOnly()
    trace = [
        {
            "uo": str(dut.uo_out.value),
            "tck": pads.levels[TCK_BIT],
            "tms": pads.levels[TMS_BIT],
            "tdi": pads.levels[TDI_BIT],
            "tdo": pads.levels[TDO_BIT],
            "oe": int(dut.uio_oe.value),
        }
    ]
    await Timer(1, unit="ns")
    for _ in range(cycles):
        await RisingEdge(dut.clk)
        await ReadOnly()
        trace.append(
            {
                "uo": str(dut.uo_out.value),
                "tck": pads.levels[TCK_BIT],
                "tms": pads.levels[TMS_BIT],
                "tdi": pads.levels[TDI_BIT],
                "tdo": pads.levels[TDO_BIT],
                "oe": int(dut.uio_oe.value),
            }
        )
        await Timer(1, unit="ns")
    agent.stop()
    pads.stop()
    model.finish(float(get_sim_time("ns")))
    return trace, model, pads, agent


def tck_rises_of(trace):
    out = []
    prev = trace[0]["tck"]
    for idx, row in enumerate(trace[1:], start=1):
        if row["tck"] == "1" and prev == "0":
            out.append(idx)
        prev = row["tck"]
    return out


def uo_tdo_bit(uo_binstr: str) -> int:
    assert len(uo_binstr) == 8 and "x" not in uo_binstr.lower() and "z" not in uo_binstr.lower(), (
        f"invalid uo_out report byte {uo_binstr!r}"
    )
    val = int(uo_binstr, 2)
    assert val in (0x00, 1 << TDO_BIT), (
        f"uo_out=0x{val:02x} carries bits outside TDO mask 0x{1 << TDO_BIT:02x}"
    )
    return 1 if val == (1 << TDO_BIT) else 0


def extract_reported_shift_streams(trace, model: JtagTap, *, sample_offset: int = 0):
    """Extract `uo_out` TDO bits published for each Shift-DR / Shift-IR scan.

    In a legal controller, `uo_out` already holds the TDO bit sampled during
    the preceding TCK-low phase at the rising edge of TCK (`sample_offset=0`).
    For a mutant that publishes `uo_out` after the falling edge (`sample_offset`
    > 0), we also inspect the retired `uo_out` stream directly via `uo_writes`.
    """
    rises = tck_rises_of(trace)
    assert len(rises) == len(model.wire), (len(rises), len(model.wire))
    scans = []
    cur_kind = None
    cur_bits = []
    for rise_edge, (pre_st, post_st, _tms, _tdi, _tdo) in zip(rises, model.wire):
        if pre_st in (SHIFT_DR, SHIFT_IR):
            idx = min(len(trace) - 1, rise_edge + sample_offset)
            bit = uo_tdo_bit(trace[idx]["uo"])
            if cur_kind is None:
                cur_kind = pre_st
                cur_bits = [bit]
            else:
                cur_bits.append(bit)
            if post_st != pre_st:
                scans.append((cur_kind, cur_bits))
                cur_kind = None
                cur_bits = []
    if cur_kind is not None:
        scans.append((cur_kind, cur_bits))
    return scans


def grade_jtag_run(
    trace,
    model: JtagTap,
    pads: UioPads,
    agent: TargetAgent,
    *,
    expected_idcode: int,
    expected_ir_len: int,
    expected_ir_capture: int,
    msb_first_decode: bool = False,
    sample_offset: int = 0,
):
    """Full golden grading contract; raises AssertionError on any defect."""
    pads.assert_no_contention()
    assert pads.oe_unknown == 0, f"uio_oe unknown mask 0x{pads.oe_unknown:02x}"
    assert pads.oe_seen == JTAG_OUT_MASK, (
        f"uio_oe mask seen 0x{pads.oe_seen:02x} != 0x{JTAG_OUT_MASK:02x}"
    )
    assert agent.unknown == 0, f"pad lines went unknown {agent.unknown} time(s)"
    assert model.violations == [], f"TAP violations: {[str(v) for v in model.violations]}"
    assert model.reset_completed and model.max_tms_high_run >= 5
    assert model.state == RUN_TEST_IDLE, f"ended in {model.state}"
    assert model.rise_count == EXPECTED_RISES, f"rises={model.rise_count}"

    reported = extract_reported_shift_streams(trace, model, sample_offset=sample_offset)
    assert len(reported) == 3, f"expected 3 shift scans (IDCODE, IR, BYPASS), got {len(reported)}"

    (k0, id_bits), (k1, ir_bits), (k2, byp_bits) = reported
    assert (k0, len(id_bits)) == (SHIFT_DR, 32), (k0, len(id_bits))
    assert (k1, len(ir_bits)) == (SHIFT_IR, MAX_IR_LEN), (k1, len(ir_bits))
    assert (k2, len(byp_bits)) == (SHIFT_DR, 9), (k2, len(byp_bits))

    pack = int_from_msb if msb_first_decode else int_from_lsb
    got_idcode = pack(id_bits)
    assert got_idcode == expected_idcode, (
        f"decoded IDCODE {got_idcode:#010x} != expected {expected_idcode:#010x}"
    )

    want_ir_bits = bits_lsb(expected_ir_capture, expected_ir_len) + [1] * (
        MAX_IR_LEN - expected_ir_len
    )
    assert ir_bits == want_ir_bits, f"Shift-IR bits {ir_bits} != {want_ir_bits}"
    assert_bypass_load(model, MAX_IR_LEN)

    assert byp_bits[0] == 0, f"BYPASS captured bit {byp_bits[0]} != 0"
    got_byp_pattern = pack(byp_bits[1:])
    assert got_byp_pattern == BYPASS_PATTERN, (
        f"BYPASS delayed pattern {got_byp_pattern:#04x} != {BYPASS_PATTERN:#04x}"
    )

    info = model.report()
    assert info["tck_high_cycles_overall"] == (1.0, 1.0), info["tck_high_cycles_overall"]
    assert info["tck_low_cycles"][TEST_LOGIC_RESET] == (3.0, 6.0), info["tck_low_cycles"]
    assert info["tck_low_cycles"][SHIFT_IR] == (8.0, 10.0), info["tck_low_cycles"]
    assert info["tck_low_cycles"][SHIFT_DR] == (8.0, 16.0), info["tck_low_cycles"]
    return info


def assert_sample_margins(words):
    """Compare every executed UIO_IN sample to the surrounding driven TCK edges."""
    rows, machine = isa.run(words, lambda edge: (0, 0), max_edges=CYCLES)
    tck_mask = 1 << TCK_BIT
    falls, rises = [], []
    for edge, (before, after) in enumerate(zip(rows, rows[1:]), 1):
        old = before.uio_out & before.uio_oe & tck_mask
        new = after.uio_out & after.uio_oe & tck_mask
        if old != new:
            (rises if new else falls).append(edge)

    actual = []
    for event in machine.events:
        if event.mnemonic == "IN" and event.info.get("port") == isa.PORT_UIO_IN:
            edge = event.edge
            fall = falls[bisect_left(falls, edge) - 1]
            rise = rises[bisect_left(rises, edge)]
            actual.append((edge - fall, rise - edge))
    # Each pair is (fall to IN, IN to rise), indexed LSB first within a scan.
    idcode = [(4, 4)] * 31 + [(4, 6)]
    instruction = [(5, 4)] + [(4, 4)] * 14 + [(4, 6)]
    bypass = [(4, 10)] + [(6, 10)] * 7 + [(6, 6)]
    assert actual == idcode + instruction + bypass, f"TDO sample margins: {actual}"


def mutate(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"mutation site {old!r} found {text.count(old)} times"
    return text.replace(old, new)


def mutant_words(name: str, text: str):
    return asm.assemble_text(text, source_name=f"<mutant {name}>").words


# =======================================================================
# Cocotb tests
# =======================================================================


@cocotb.test()
async def test_committed_image_is_fresh(dut):
    """Committed `jtag_probe.{hex,cycles.txt}` match `jtag_probe.asm`, fit in
    128 <= 256 words with 0 data-dependent branch warnings, preload `UIO_OUT`
    before enabling `UIO_DIR = 0x0B`, and never touch `UIO_OD`."""
    program = asm.assemble_file(SRC)
    drift = asm.check_against(program, HEX.parent)
    assert not drift, f"committed firmware/build/ artifacts drifted: {drift}"
    assert len(program.warnings) == 0, f"unexpected lint warnings: {program.warnings}"
    assert len(program.words) == EXPECTED_WORDS <= 256, len(program.words)
    assert_sample_margins(program.words)

    text = SRC.read_text(encoding="utf-8")
    code = re.sub(r";.*", "", text)
    assert "WCTL  UIO_OD" not in code, "JTAG drives push-pull; UIO_OD must not be written"
    first_dir = code.find("WCTL  UIO_DIR")
    assert first_dir != -1
    ldi = [
        m
        for m in re.finditer(r"LDI\s+R1,\s+(0x[0-9A-Fa-f]+)", code)
        if m.start() < first_dir
    ]
    assert ldi and int(ldi[-1].group(1), 16) == JTAG_OUT_MASK
    assert code.find("OUT   UIO_OUT") < first_dir, (
        "idle UIO_OUT image must precede WCTL UIO_DIR"
    )
    dut._log.info(f"jtag_probe: {len(program.words)} words, 0 warnings")


@cocotb.test()
async def test_controller_across_ir_lengths_and_idcodes(dut):
    """Golden RTL verification across 4 distinct `ir_length` values (4, 5, 8,
    16) and 4 distinct 32-bit `IDCODE` values."""
    configs = [
        (4, 0x4BA00477, 0b0101),
        (5, 0x109511C3, 0b10101),
        (8, 0x87654321, 0b11000101),
        (16, 0x1B2C3D4F, 0xA501),
    ]
    words = committed_words()
    for ir_len, idcode, ir_cap in configs:
        start_clock(dut)
        model = JtagTap(ir_length=ir_len, idcode=idcode, ir_capture=ir_cap)
        trace, model, pads, agent = await run_probe(dut, words, model)
        info = grade_jtag_run(
            trace,
            model,
            pads,
            agent,
            expected_idcode=idcode,
            expected_ir_len=ir_len,
            expected_ir_capture=ir_cap,
        )
        dut._log.info(
            f"[ir={ir_len}, idcode={idcode:#010x}] PASS: rises={info['rises']} "
            f"high_cyc={info['tck_high_cycles_overall']} low_cyc={info['tck_low_cycles']}"
        )


@cocotb.test()
async def test_negative_wrong_tms_sequence(dut):
    """Negative control 1: corrupting TMS state navigation must fail grading.

    (a) Dropping TMS=1 on `Select-DR-Scan -> Select-IR-Scan` enters `Capture-DR`
        instead of `Select-IR-Scan`, so `BYPASS` is never loaded into `IR`.
    (b) Shortening `Test-Logic-Reset` from 5 clocks to 4 triggers
        `tms-reset-short`.
    (c) Keeping TMS high at the first navigation preload drops it on the rise.
    """
    base = SRC.read_text(encoding="utf-8")

    # (a) Wrong navigation into Shift-IR: replace third TMS=1 rise (Select-DR -> Select-IR)
    # with TMS=0 so the TAP enters Capture-DR instead of Select-IR-Scan.
    bad_nav = mutate(
        base,
        "        OUT   UIO_OUT, R3      ; rise 3 (TMS=1): Select-DR-Scan -> Select-IR-Scan\n"
        "        OUT   UIO_OUT, R2      ; fall\n",
        "        LDI   R2, 0x00         ; (mutant) TMS=0 on Select-DR-Scan!\n"
        "        LDI   R3, 0x08\n"
        "        OUT   UIO_OUT, R2\n"
        "        OUT   UIO_OUT, R3      ; (mutant) enters Capture-DR instead of Select-IR-Scan\n"
        "        OUT   UIO_OUT, R2\n",
    )
    start_clock(dut)
    model_a = JtagTap(ir_length=5, idcode=0x4BA00477, ir_capture=0b10101)
    trace_a, model_a, pads_a, agent_a = await run_probe(
        dut, mutant_words("wrong-tms-nav", bad_nav), model_a
    )
    assert model_a.active_instruction != "BYPASS", (
        "mutant unexpectedly selected BYPASS despite broken TMS navigation"
    )
    failed_a = False
    try:
        grade_jtag_run(
            trace_a,
            model_a,
            pads_a,
            agent_a,
            expected_idcode=0x4BA00477,
            expected_ir_len=5,
            expected_ir_capture=0b10101,
        )
    except AssertionError:
        failed_a = True
    assert failed_a, "NEGATIVE CONTROL FAILED TO FAIL: wrong TMS navigation passed grading"

    # (b) Short Test-Logic-Reset (4 clocks instead of >= 5)
    short_rst = mutate(
        base,
        "        LDI   R2, 5            ; 5 rising TCK edges -> Test-Logic-Reset\n",
        "        LDI   R2, 4            ; (mutant) 4 rising TCK edges (< 5 required)\n",
    )
    start_clock(dut)
    model_b = JtagTap(ir_length=5, idcode=0x4BA00477, ir_capture=0b10101)
    trace_b, model_b, pads_b, agent_b = await run_probe(
        dut, mutant_words("short-tms-reset", short_rst), model_b
    )
    assert "tms-reset-short" in {v.kind for v in model_b.violations}
    failed_b = False
    try:
        grade_jtag_run(
            trace_b,
            model_b,
            pads_b,
            agent_b,
            expected_idcode=0x4BA00477,
            expected_ir_len=5,
            expected_ir_capture=0b10101,
        )
    except AssertionError:
        failed_b = True
    assert failed_b, "NEGATIVE CONTROL FAILED TO FAIL: 4-clock TMS reset passed grading"

    # (c) Hold the reset image until the sixth rise. The TAP can decode the
    # intended transition and all scan bits even though TMS has zero setup.
    preload = "OUT   UIO_OUT, R2      ; set TMS=0 while TCK=0\n"
    nav_rise = "        OUT   UIO_OUT, R3      ; rise 1 (TMS=0)"
    late_tms = mutate(base, preload + nav_rise, preload.replace("R2", "R0") + nav_rise)
    start_clock(dut)
    model = JtagTap(ir_length=5, idcode=0x4BA00477, ir_capture=0b10101)
    trace, model, pads, agent = await run_probe(dut, mutant_words("late-tms-preload", late_tms), model)
    try:
        grade_jtag_run(trace, model, pads, agent, expected_idcode=model.idcode,
                       expected_ir_len=model.ir_length, expected_ir_capture=model.ir_capture)
    except AssertionError as exc:
        assert "tms-zero-setup" in str(exc), exc
    else:
        raise AssertionError("grader accepted TMS changing on the first navigation rise")


@cocotb.test()
async def test_negative_late_tdo_sample(dut):
    """Negative control 2: sampling TDO after the TCK falling edge (instead of
    in the TCK-low phase before the TCK rising edge) must mis-sample both
    IDCODE and BYPASS because IEEE 1149.1 TAPs advance TDO on falling TCK."""
    base = SRC.read_text(encoding="utf-8")
    late_src = mutate(
        base,
        "idcode_loop:\n"
        ".cyclesec idcode_bit\n"
        "        IN    R3, UIO_IN       ; sample TDO in TCK-low (4 cycles after TCK fall)\n"
        "        AND   R3, R0           ; isolate TDO (0x04 or 0x00)\n"
        "        OUT   UO_OUT, R3       ; report sampled IDCODE bit\n"
        "        LDI   R3, 0x00         ; TCK=0, TDI=0, TMS=0\n"
        "        OUT   UIO_OUT, R1      ; TCK rises (shifts IDCODE right by 1)\n"
        "        OUT   UIO_OUT, R3      ; TCK falls (TAP updates TDO on falling edge)\n",
        "idcode_loop:\n"
        ".cyclesec idcode_bit\n"
        "        LDI   R3, 0x00         ; (mutant) pulse TCK BEFORE sampling TDO!\n"
        "        OUT   UIO_OUT, R1      ; TCK rises (shifts out bit 0 before IN!)\n"
        "        OUT   UIO_OUT, R3      ; TCK falls (TAP already advances TDO to next bit!)\n"
        "        IN    R3, UIO_IN       ; (mutant) LATE sample after TCK falling edge!\n"
        "        AND   R3, R0\n"
        "        OUT   UO_OUT, R3\n",
    )
    late_src = mutate(
        late_src,
        "        ; Bit 31 (32nd IDCODE bit): sample in TCK-low, then exit Shift-DR -> Exit1-DR\n"
        "        IN    R3, UIO_IN       ; sample IDCODE[31] in TCK-low (4 cycles after fall)\n"
        "        AND   R3, R0           ; isolate TDO\n"
        "        OUT   UO_OUT, R3       ; report IDCODE[31]\n"
        "        LDI   R2, 0x01         ; TCK=0, TDI=0, TMS=1\n"
        "        OUT   UIO_OUT, R2      ; set TMS=1 while TCK=0\n"
        "        LDI   R3, 0x09         ; TCK=1, TDI=0, TMS=1\n"
        "        OUT   UIO_OUT, R3      ; 32nd rise (TMS=1): Shift-DR -> Exit1-DR\n"
        "        OUT   UIO_OUT, R2      ; fall (Exit1-DR: TAP tri-states TDO)\n",
        "        LDI   R2, 0x01         ; (mutant) exit Shift-DR BEFORE sampling bit 31!\n"
        "        OUT   UIO_OUT, R2\n"
        "        LDI   R3, 0x09\n"
        "        OUT   UIO_OUT, R3\n"
        "        OUT   UIO_OUT, R2      ; fall in Exit1-DR (TDO already tri-stated -> pull-up 1!)\n"
        "        IN    R3, UIO_IN       ; (mutant) LATE sample after Exit1-DR falling edge!\n"
        "        AND   R3, R0\n"
        "        OUT   UO_OUT, R3\n",
    )

    start_clock(dut)
    idcode = 0x4BA00477
    model = JtagTap(ir_length=5, idcode=idcode, ir_capture=0b10101)
    trace, model, pads, agent = await run_probe(
        dut, mutant_words("late-tdo-sample", late_src), model
    )
    # Inspect retired uo_out values 4 cycles after each Shift-DR rise (when the
    # late mutant's OUT UO_OUT retires): it reads (idcode >> 1) | 0x80000000!
    late_scans = extract_reported_shift_streams(trace, model, sample_offset=4)
    got_late_idcode = int_from_lsb(late_scans[0][1])
    assert got_late_idcode == ((idcode >> 1) | 0x80000000) and got_late_idcode != idcode, (
        f"unexpected late-sample IDCODE {got_late_idcode:#010x}"
    )

    for offset in (0, 4):
        failed = False
        try:
            grade_jtag_run(
                trace,
                model,
                pads,
                agent,
                expected_idcode=idcode,
                expected_ir_len=5,
                expected_ir_capture=0b10101,
                sample_offset=offset,
            )
        except AssertionError:
            failed = True
        assert failed, (
            f"NEGATIVE CONTROL FAILED TO FAIL: late TDO sample passed grading (offset={offset})"
        )


@cocotb.test()
async def test_negative_wrong_bit_order(dut):
    """Negative control 3: MSB-first vs IEEE 1149.1 LSB-first bit order must
    fail grading on both BYPASS pattern transmission and IDCODE decoding."""
    base = SRC.read_text(encoding="utf-8")
    # (a) Mutant firmware shifting non-palindromic 0x4B MSB-first (0xD2 on wire)
    msb_tx_src = mutate(
        base,
        "        MOV   R3, R1           ; extract LSB of remaining pattern\n"
        "        LDI   R0, 0x01\n"
        "        AND   R3, R0           ; R3 = 0x00 or 0x01\n"
        "        SHF   R3, LEFT         ; R3 = TDI image (0x00 or 0x02), TCK=0, TMS=0\n",
        "        MOV   R3, R1           ; (mutant) extract MSB (bit 7) first!\n"
        "        SHF   R3, RIGHT\n"
        "        SHF   R3, RIGHT\n"
        "        SHF   R3, RIGHT\n"
        "        SHF   R3, RIGHT\n"
        "        SHF   R3, RIGHT\n"
        "        SHF   R3, RIGHT        ; bit 7 moved to bit 1 (0x02 mask)\n"
        "        LDI   R0, 0x02\n"
        "        AND   R3, R0\n",
    )
    msb_tx_src = mutate(
        msb_tx_src,
        "        SHF   R1, RIGHT        ; advance pattern to next bit\n",
        "        SHF   R1, LEFT         ; (mutant) shift MSB-first\n",
    )

    start_clock(dut)
    model = JtagTap(ir_length=5, idcode=0x4BA00477, ir_capture=0b10101)
    trace, model, pads, agent = await run_probe(
        dut, mutant_words("msb-first-bypass", msb_tx_src), model, cycles=1000
    )
    failed_tx = False
    try:
        grade_jtag_run(
            trace,
            model,
            pads,
            agent,
            expected_idcode=0x4BA00477,
            expected_ir_len=5,
            expected_ir_capture=0b10101,
        )
    except AssertionError:
        failed_tx = True
    assert failed_tx, "NEGATIVE CONTROL FAILED TO FAIL: MSB-first BYPASS shift passed grading"

    # (b) Golden run graded with MSB-first bit packing instead of IEEE 1149.1 LSB-first
    start_clock(dut)
    model_g = JtagTap(ir_length=5, idcode=0x4BA00477, ir_capture=0b10101)
    trace_g, model_g, pads_g, agent_g = await run_probe(dut, committed_words(), model_g)
    failed_rx = False
    try:
        grade_jtag_run(
            trace_g,
            model_g,
            pads_g,
            agent_g,
            expected_idcode=0x4BA00477,
            expected_ir_len=5,
            expected_ir_capture=0b10101,
            msb_first_decode=True,
        )
    except AssertionError:
        failed_rx = True
    assert failed_rx, "NEGATIVE CONTROL FAILED TO FAIL: MSB-first IDCODE decode passed grading"


@cocotb.test()
async def test_negative_final_ir_bit_low(dut):
    """An unimplemented opcode can decode as BYPASS without being the all-ones opcode."""
    source = SRC.read_text(encoding="utf-8")
    # Lower TDI during setup and keep it low through the final Shift-IR rise and fall.
    source = mutate(source, "LDI   R2, 0x03", "LDI   R2, 0x01")
    source = mutate(source, "LDI   R3, 0x0B", "LDI   R3, 0x09")
    start_clock(dut)
    model = JtagTap(ir_length=16, idcode=0x4BA00477, ir_capture=0xA501)
    trace, model, pads, agent = await run_probe(dut, mutant_words("final-ir-bit-low", source), model)
    assert model.ir_latched == 0x7fff and model.active_instruction == "BYPASS"
    try:
        grade_jtag_run(trace, model, pads, agent, expected_idcode=model.idcode,
                       expected_ir_len=model.ir_length, expected_ir_capture=model.ir_capture)
    except AssertionError as exc:
        assert "BYPASS Shift-IR TDI bits" in str(exc), exc
    else:
        raise AssertionError("grader accepted a low final BYPASS instruction bit")
