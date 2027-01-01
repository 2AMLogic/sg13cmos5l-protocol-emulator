"""DUT-facing SWD target firmware bench (`firmware/build/swd_target.hex`).

Loads the committed 4-page DR 0037 SWD target image (`firmware/asm/swd_target/`
-> `firmware/build/swd_target.hex`, 1,009 of 1,024 words) over the real serial
load-phase pins onto `tt_um_2amlogic_protocol_emulator` and drives it from the
independent reactive ADIv5 SWD host model (`reference_models/swd_host.py`)
through the silicon-true `UioPads` pad model on DR 0030's bus-row SWD pins:
`SWDIO = W2 = uio[6]` (pull-up, push-pull during target response phases) and
`SWCLK = W3 = uio[7]` (pull-down, driven push-pull by the external host).

What is verified on the RTL
---------------------------
1. **Image & pin-role hygiene**: `pages.link(...)` matches committed
   `firmware/build/swd_target.hex` byte for byte (`<= 1,024` words, 4 pages
   each `<= 256` words), `UIO_OD` and `UO_OUT` are never written, and
   `UIO_DIR` only ever enables `SWDIO` (`0x40`) or releases all pins (`0x00`).
2. **DPIDR, posted AP reads, and multi-address 32-bit SRAM write/read-back**:
   `DPIDR` (`0x4BA00477`), `CTRL/STAT` (`0xF0000000`), `SELECT` (`0x00000000`),
   posted `AP CSW` (`0x00000002`), multi-address `TAR` + `DRW` 32-bit writes
   (`0x20000004 = 0xCAFEBABE`, `0x20000008 = 0x12345678`), clean zero read of
   unwritten `0x2000000C` (no 4-state `X`), posted `DRW` reads returning the
   previous `RDBUFF` value rather than the newly addressed word, `DP RDBUFF`
   reads returning the addressed words, and in-place overwrite (`0x0DDB00DA`).
3. **`WAIT` response and host retry**: `TAR` in the 1-wait-state SRAM aperture
   (`0x20000404`) answers `ACK_WAIT` (`0,1,0`) on the first `DRW` write and on
   the first `DRW` read (no data phase), then `ACK_OK` (`1,0,0`) on retry,
   storing and reading back `0xDEADBEEF`.
4. **`FAULT` response, bad request parity refusal, bad write-data parity
   refusal, and `DP ABORT` recovery**:
   - Flipped request parity (`0x85`) gets zero target drive (`ACK_NONE = 1,1,1`)
     and locks out subsequent requests until a `>= 50`-clock line reset.
   - Flipped write-data parity on `DRW` discards the bad payload without
     corrupting memory (`0x55AA33CC` preserved), sets `CTRL/STAT.WDATAERR`
     (`0xF0000080`), causes subsequent `RDBUFF` and `AP` accesses to answer
     `ACK_FAULT` (`0,0,1`) while `DPIDR` still answers `ACK_OK`, and recovers
     cleanly after `DP ABORT` (`WDERRCLR`).
   - Unaligned `TAR` (`0x20000006`) and out-of-range `TAR` (`0x30000000`)
     answer `ACK_FAULT` and set `CTRL/STAT.STICKYERR` (`0xF0000020`), cleared
     by `DP ABORT` (`STKERRCLR`).
5. **Six negative controls (each must fail for its own defect)**:
   - Host `< 50` first line reset (`49` clocks) -> target stays dormant.
   - Host wrong switch code (`0xE79F`), `< 50` second line reset (`49`), or
     `1` idle low clock -> target stays dormant.
   - Target mutant 1 (request-parity branch removed) -> fails to refuse `0x85`.
   - Target mutant 2 (write-parity branch removed) -> corrupts RAM with bad data.
   - Target mutant 3 (unposted `DRW` read) -> returns RAM word directly on `DRW`.
   - Target mutant 4 (`TAR` fault check removed) -> answers `ACK_OK` on bad `TAR`.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time

from reference_models.swd import ACK_FAULT, ACK_NONE, ACK_OK, ACK_WAIT
from reference_models.swd_host import (
    REQ_AP_CSW_R,
    REQ_AP_DRW_R,
    REQ_AP_DRW_W,
    REQ_AP_TAR_W,
    REQ_DP_ABORT_W,
    REQ_DP_CTRL_R,
    REQ_DP_DPIDR_R,
    REQ_DP_RDBUFF_R,
    REQ_DP_SELECT_W,
    HostOp,
    HostReport,
    LineResetOp,
    SwdHostDriver,
    SwdTransferOp,
    SwjConnectOp,
)
from uio_pads import UioPads

try:
    from firmware_artifacts import parse_hex_image
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from firmware_artifacts import parse_hex_image
try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(globals().get("__file__"))
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import pages  # noqa: E402

from test_protocol_emulator import load_program  # noqa: E402

CLK_PERIOD_NS = 20
#: DR 0030's bus row for SWD: SWDIO on W2 (uio[6]), SWCLK on W3 (uio[7]).
SWDIO_BIT, SWCLK_BIT = 6, 7
SWDIO_MASK = 1 << SWDIO_BIT
HALF_PERIOD_NS = 1600.0  # 80 core clocks low + 80 high = 312.5 kHz SWCLK

PAGE_NAMES = ("conn", "dp_ap", "wire_io", "commit")
SRC_DIR = REPO_ROOT / "firmware" / "asm" / "swd_target"
PAGE_PATHS = [SRC_DIR / f"{name}.asm" for name in PAGE_NAMES]
HEX_PATH = REPO_ROOT / "firmware" / "build" / "swd_target.hex"

DPIDR_EXPECTED = 0x4BA00477
POSTED_INITIAL = 0xA5A5C3C3
CSW_EXPECTED = 0x00000002


def committed_words() -> List[int]:
    return parse_hex_image(HEX_PATH)


def mutated_words(mutations: Dict[str, List[Tuple[str, str]]]) -> List[int]:
    """Re-link `swd_target` in memory with exact single-site source replacements."""
    page_inputs: List[Tuple[str, str]] = []
    for name, path in zip(PAGE_NAMES, PAGE_PATHS):
        text = path.read_text(encoding="utf-8")
        for old, new in mutations.get(name, []):
            cnt = text.count(old)
            assert cnt == 1, f"{name}.asm: expected 1 occurrence of {old!r}, found {cnt}"
            text = text.replace(old, new)
        page_inputs.append((name, text))
    words, _ = pages.link(page_inputs)
    return words


def swd_target_board(dut) -> UioPads:
    return UioPads(
        dut,
        pulls={SWCLK_BIT: "down", SWDIO_BIT: "up"},
        tie={pin: 0 for pin in range(8) if pin not in (SWCLK_BIT, SWDIO_BIT)},
        name="swd-target-board",
    )


def assert_target_pads(pads: UioPads, tag: str, *, allow_silent: bool = False) -> None:
    pads.assert_no_contention()
    assert pads.oe_unknown == 0, f"{tag}: unknown uio_oe on 0x{pads.oe_unknown:02x}"
    assert (pads.oe_seen & ~SWDIO_MASK) == 0, (
        f"{tag}: target drove non-SWDIO pins 0x{pads.oe_seen:02x} (allowed: 0x{SWDIO_MASK:02x})"
    )
    if allow_silent:
        assert pads.oe_seen == 0, f"{tag}: dormant/silent target drove 0x{pads.oe_seen:02x}"
    else:
        assert pads.oe_seen == SWDIO_MASK, f"{tag}: target never drove SWDIO"
        assert (pads.drove_high & SWDIO_MASK) and (pads.drove_low & SWDIO_MASK), (
            f"{tag}: SWDIO must drive push-pull high and low (hi=0x{pads.drove_high:02x}, lo=0x{pads.drove_low:02x})"
        )


async def run_session(
    dut,
    ops: Sequence[HostOp],
    *,
    words: Optional[Sequence[int]] = None,
    half_period_ns: float = HALF_PERIOD_NS,
    max_cycles: int = 450_000,
) -> Tuple[HostReport, UioPads]:
    img = committed_words() if words is None else list(words)
    assert 1 <= len(img) <= 1024
    pads = swd_target_board(dut).start()
    pads.drive(SWCLK_BIT, 0)
    pads.drive(SWDIO_BIT, 1)
    await load_program(dut, img)
    assert pads.resets == 1 and pads.oe_seen == 0, (
        f"uio pads 0x{pads.oe_seen:02x} enabled during reset/load"
    )
    host = SwdHostDriver(ops, half_period_ns=half_period_ns)
    settle = 0
    for _ in range(max_cycles):
        await RisingEdge(dut.clk)
        await ReadOnly()
        t_ns = float(get_sim_time("ns"))
        dio_lvl = pads.level(SWDIO_BIT)
        target_oe = bool((int(dut.uio_oe.value) >> SWDIO_BIT) & 1)
        await Timer(1, unit="ns")
        clk_drv, dio_drv = host.tick(t_ns, dio_lvl, target_oe=target_oe)
        pads.drive(SWCLK_BIT, clk_drv)
        if dio_drv is None:
            pads.release(SWDIO_BIT)
        else:
            pads.drive(SWDIO_BIT, dio_drv)
        if host.done:
            settle += 1
            if settle > 32:
                break
    pads.stop()
    assert host.done, "SwdHostDriver timed out before completing session"
    return host.report, pads


@cocotb.test()
async def test_target_image_fresh_and_pin_clean(dut):
    """Linked 4-page image matches firmware/build/swd_target.hex and obeys DR 0030's
    bus-row SWD pin rules (SWDIO=uio[6] push-pull, SWCLK=uio[7] input, no UIO_OD/UO_OUT)."""
    page_inputs = [(name, p.read_text(encoding="utf-8")) for name, p in zip(PAGE_NAMES, PAGE_PATHS)]
    linked, progs = pages.link(page_inputs)
    assert committed_words() == linked, "firmware/build/swd_target.hex drifted from firmware/asm/swd_target/*.asm"
    assert len(linked) <= 1024, len(linked)
    for name, prog in progs.items():
        assert len(prog.words) <= 256, (name, len(prog.words))
        for ins in prog.instructions:
            assert "UIO_OD" not in ins.text, f"{name}: unexpected UIO_OD access: {ins.text}"
            assert not ins.text.startswith("OUT UO_OUT"), f"{name}: unexpected UO_OUT write: {ins.text}"
    # Every WCTL UIO_DIR immediate must be 0x00 or 0x40 (SWDIO = uio[6])
    for name, raw in page_inputs:
        clean = "\n".join(line.split(";", 1)[0] for line in raw.splitlines())
        for m in re.finditer(r"LDI\s+R(\d),\s*(0x[0-9A-Fa-f]+|\d+)\s*\n(?:\s*OUT\s+UIO_OUT,\s*R\d\s*\n)?\s*WCTL\s+UIO_DIR,\s*R\1", clean):
            val = int(m.group(2), 0)
            assert val in (0x00, SWDIO_MASK), f"{name}: illegal UIO_DIR mask {val:#04x}"
    dut._log.info(
        "swd_target fresh: "
        + ", ".join(f"{n}={len(progs[n].words)}" for n in PAGE_NAMES)
        + f" (linked {len(linked)} words)"
    )


@cocotb.test()
async def test_target_dpidr_write_posted_readback_and_multi_address(dut):
    """Golden RTL run against independent SwdHostDriver: DPIDR, CTRL/STAT, SELECT,
    posted CSW, two distinct 32-bit SRAM writes, unwritten zero read, posted DRW
    vs RDBUFF read-back, and in-place overwrite."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    ops: List[HostOp] = [
        SwjConnectOp(),
        SwdTransferOp(raw_request_byte=REQ_DP_DPIDR_R, trailing_idle=2, label="dpidr"),
        SwdTransferOp(raw_request_byte=REQ_DP_CTRL_R, trailing_idle=2, label="ctrl_clean"),
        SwdTransferOp(raw_request_byte=REQ_DP_SELECT_W, write_data=0x00000000, trailing_idle=2, label="select"),
        SwdTransferOp(raw_request_byte=REQ_AP_CSW_R, trailing_idle=2, label="csw_posted"),
        SwdTransferOp(raw_request_byte=REQ_DP_RDBUFF_R, trailing_idle=2, label="csw_rdbuff"),
        # Write 0xCAFEBABE @ 0x20000004 and 0x12345678 @ 0x20000008
        SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x20000004, trailing_idle=2, label="tar_04_w"),
        SwdTransferOp(raw_request_byte=REQ_AP_DRW_W, write_data=0xCAFEBABE, trailing_idle=2, label="drw_04_w"),
        SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x20000008, trailing_idle=2, label="tar_08_w"),
        SwdTransferOp(raw_request_byte=REQ_AP_DRW_W, write_data=0x12345678, trailing_idle=2, label="drw_08_w"),
        # Read unwritten 0x2000000C -> posted returns old RDBUFF (0x00000002), RDBUFF returns 0x00000000
        SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x2000000C, trailing_idle=2, label="tar_0c_r"),
        SwdTransferOp(raw_request_byte=REQ_AP_DRW_R, trailing_idle=2, label="drw_0c_posted"),
        SwdTransferOp(raw_request_byte=REQ_DP_RDBUFF_R, trailing_idle=2, label="rdbuff_0c"),
        # Read back 0x20000004 -> posted returns 0x00000000, RDBUFF returns 0xCAFEBABE
        SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x20000004, trailing_idle=2, label="tar_04_r"),
        SwdTransferOp(raw_request_byte=REQ_AP_DRW_R, trailing_idle=2, label="drw_04_posted"),
        SwdTransferOp(raw_request_byte=REQ_DP_RDBUFF_R, trailing_idle=2, label="rdbuff_04"),
        # Read back 0x20000008 -> posted returns 0xCAFEBABE, RDBUFF returns 0x12345678
        SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x20000008, trailing_idle=2, label="tar_08_r"),
        SwdTransferOp(raw_request_byte=REQ_AP_DRW_R, trailing_idle=2, label="drw_08_posted"),
        SwdTransferOp(raw_request_byte=REQ_DP_RDBUFF_R, trailing_idle=2, label="rdbuff_08"),
        # Overwrite 0x20000004 -> 0x0DDB00DA and verify both 0x04 and 0x08
        SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x20000004, trailing_idle=2, label="tar_04_ow"),
        SwdTransferOp(raw_request_byte=REQ_AP_DRW_W, write_data=0x0DDB00DA, trailing_idle=2, label="drw_04_ow"),
        SwdTransferOp(raw_request_byte=REQ_AP_DRW_R, trailing_idle=2, label="drw_04_ow_posted"),
        SwdTransferOp(raw_request_byte=REQ_DP_RDBUFF_R, trailing_idle=8, label="rdbuff_04_ow"),
    ]
    rep, pads = await run_session(dut, ops)
    assert rep.ok, f"host violations: {[str(v) for v in rep.violations]}"
    assert_target_pads(pads, "golden")
    by_lbl = {t.label: t for t in rep.transfers}
    assert all(t.ack == ACK_OK for t in rep.transfers), [(t.label, t.ack) for t in rep.transfers]
    assert by_lbl["dpidr"].read_data == DPIDR_EXPECTED
    assert by_lbl["ctrl_clean"].read_data == 0xF0000000
    assert by_lbl["csw_posted"].read_data == POSTED_INITIAL
    assert by_lbl["csw_rdbuff"].read_data == CSW_EXPECTED
    assert by_lbl["drw_0c_posted"].read_data == CSW_EXPECTED
    assert by_lbl["rdbuff_0c"].read_data == 0x00000000
    assert by_lbl["drw_04_posted"].read_data == 0x00000000
    assert by_lbl["rdbuff_04"].read_data == 0xCAFEBABE
    assert by_lbl["drw_08_posted"].read_data == 0xCAFEBABE
    assert by_lbl["rdbuff_08"].read_data == 0x12345678
    assert by_lbl["drw_04_ow_posted"].read_data == 0x12345678
    assert by_lbl["rdbuff_04_ow"].read_data == 0x0DDB00DA


@cocotb.test()
async def test_target_wait_and_retry_write_and_readback(dut):
    """1-wait-state aperture (0x20000404): first DRW write and first DRW read
    each answer ACK_WAIT (0,1,0) and succeed with ACK_OK (1,0,0) on host retry."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    ops: List[HostOp] = [
        SwjConnectOp(),
        SwdTransferOp(raw_request_byte=REQ_DP_SELECT_W, write_data=0, trailing_idle=2, label="select"),
        SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x20000404, trailing_idle=2, label="tar_w"),
        SwdTransferOp(
            raw_request_byte=REQ_AP_DRW_W,
            write_data=0xDEADBEEF,
            max_wait_retries=2,
            trailing_idle=2,
            label="drw_w_wait_retry",
        ),
        SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x20000404, trailing_idle=2, label="tar_r"),
        SwdTransferOp(
            raw_request_byte=REQ_AP_DRW_R,
            max_wait_retries=2,
            trailing_idle=2,
            label="drw_r_wait_retry",
        ),
        SwdTransferOp(raw_request_byte=REQ_DP_RDBUFF_R, trailing_idle=8, label="rdbuff"),
    ]
    rep, pads = await run_session(dut, ops)
    assert rep.ok, f"host violations: {[str(v) for v in rep.violations]}"
    assert_target_pads(pads, "wait-retry")
    by_lbl = {t.label: t for t in rep.transfers}
    assert by_lbl["drw_w_wait_retry"].ack_history == [ACK_WAIT, ACK_OK]
    assert by_lbl["drw_r_wait_retry"].ack_history == [ACK_WAIT, ACK_OK]
    assert by_lbl["drw_r_wait_retry"].read_data == POSTED_INITIAL
    assert by_lbl["rdbuff"].read_data == 0xDEADBEEF


@cocotb.test()
async def test_target_fault_sticky_error_bad_parity_and_abort_recovery(dut):
    """Exercises bad request parity (silent ACK_NONE + lockout until line reset),
    bad write-data parity (discarded without corrupting RAM + WDATAERR + FAULT +
    DP ABORT clear), and unaligned/unmapped TAR (FAULT + STICKYERR + ABORT clear)."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())
    bad_dpidr_req = REQ_DP_DPIDR_R ^ 0x20  # flip parity bit 5: 0xA5 -> 0x85
    ops: List[HostOp] = [
        SwjConnectOp(),
        SwdTransferOp(raw_request_byte=REQ_DP_SELECT_W, write_data=0, trailing_idle=2, label="select"),
        SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x20000004, trailing_idle=2, label="tar_seed"),
        SwdTransferOp(raw_request_byte=REQ_AP_DRW_W, write_data=0x55AA33CC, trailing_idle=2, label="drw_seed"),
        # 1. Bad request parity -> silent ACK_NONE; follow-up DPIDR without line reset
        #    and after an under-length 44-clock (< 50) line reset BOTH stay silent!
        SwdTransferOp(raw_request_byte=bad_dpidr_req, trailing_idle=4, label="bad_req_parity"),
        SwdTransferOp(raw_request_byte=REQ_DP_DPIDR_R, trailing_idle=4, label="locked_out_before_reset"),
        LineResetOp(reset_clocks=44, idle_clocks=2),
        SwdTransferOp(raw_request_byte=REQ_DP_DPIDR_R, trailing_idle=4, label="locked_out_after_short_44_reset"),
        LineResetOp(reset_clocks=50, idle_clocks=2),
        SwdTransferOp(raw_request_byte=REQ_DP_DPIDR_R, trailing_idle=2, label="dpidr_after_resync"),
        # 2. Bad write-data parity on DRW -> discarded, sets WDATAERR (0x80), RDBUFF & AP answer FAULT
        SwdTransferOp(
            raw_request_byte=REQ_AP_DRW_W,
            write_data=0xBAD0BEEF,
            corrupt_write_parity=True,
            trailing_idle=2,
            label="drw_bad_wparity",
        ),
        SwdTransferOp(raw_request_byte=REQ_DP_RDBUFF_R, trailing_idle=2, label="rdbuff_fault_wdataerr"),
        SwdTransferOp(raw_request_byte=REQ_AP_DRW_R, trailing_idle=2, label="ap_fault_wdataerr"),
        SwdTransferOp(raw_request_byte=REQ_DP_DPIDR_R, trailing_idle=2, label="dpidr_ok_under_err"),
        SwdTransferOp(raw_request_byte=REQ_DP_CTRL_R, trailing_idle=2, label="ctrl_shows_wdataerr"),
        SwdTransferOp(raw_request_byte=REQ_DP_ABORT_W, write_data=0x00000008, trailing_idle=2, label="abort_clear_wdataerr"),
        SwdTransferOp(raw_request_byte=REQ_DP_CTRL_R, trailing_idle=2, label="ctrl_after_wdataerr_clear"),
        # Verify 0x20000004 STILL holds 0x55AA33CC (bad-parity write discarded!)
        SwdTransferOp(raw_request_byte=REQ_AP_DRW_R, trailing_idle=2, label="drw_verify_intact"),
        SwdTransferOp(raw_request_byte=REQ_DP_RDBUFF_R, trailing_idle=2, label="rdbuff_verify_intact"),
        # 3. Unaligned TAR (0x20000006) and out-of-range TAR (0x30000000) -> FAULT + STICKYERR (0x20)
        SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x20000006, trailing_idle=2, label="tar_unaligned"),
        SwdTransferOp(raw_request_byte=REQ_AP_DRW_R, trailing_idle=2, label="drw_fault_unaligned"),
        SwdTransferOp(raw_request_byte=REQ_DP_CTRL_R, trailing_idle=2, label="ctrl_shows_stickyerr"),
        SwdTransferOp(raw_request_byte=REQ_DP_ABORT_W, write_data=0x00000004, trailing_idle=2, label="abort_clear_sticky1"),
        SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x30000000, trailing_idle=2, label="tar_unmapped"),
        SwdTransferOp(raw_request_byte=REQ_AP_DRW_W, write_data=0x11112222, trailing_idle=2, label="drw_fault_unmapped"),
        SwdTransferOp(raw_request_byte=REQ_DP_ABORT_W, write_data=0x00000004, trailing_idle=8, label="abort_clear_sticky2"),
    ]
    rep, pads = await run_session(dut, ops, max_cycles=550_000)
    assert rep.ok, f"host violations: {[str(v) for v in rep.violations]}"
    assert_target_pads(pads, "fault-and-parity")
    by_lbl = {t.label: t for t in rep.transfers}

    assert by_lbl["bad_req_parity"].ack == ACK_NONE and not by_lbl["bad_req_parity"].target_drove_ack
    assert by_lbl["locked_out_before_reset"].ack == ACK_NONE and not by_lbl["locked_out_before_reset"].target_drove_ack
    assert (
        by_lbl["locked_out_after_short_44_reset"].ack == ACK_NONE
        and not by_lbl["locked_out_after_short_44_reset"].target_drove_ack
    )
    assert by_lbl["dpidr_after_resync"].ack == ACK_OK and by_lbl["dpidr_after_resync"].read_data == DPIDR_EXPECTED

    assert by_lbl["drw_bad_wparity"].ack == ACK_OK  # ACK precedes payload in SWD
    assert by_lbl["rdbuff_fault_wdataerr"].ack == ACK_FAULT
    assert by_lbl["ap_fault_wdataerr"].ack == ACK_FAULT
    assert by_lbl["dpidr_ok_under_err"].ack == ACK_OK and by_lbl["dpidr_ok_under_err"].read_data == DPIDR_EXPECTED
    assert by_lbl["ctrl_shows_wdataerr"].read_data == 0xF0000080
    assert by_lbl["ctrl_after_wdataerr_clear"].read_data == 0xF0000000
    assert by_lbl["rdbuff_verify_intact"].read_data == 0x55AA33CC

    assert by_lbl["drw_fault_unaligned"].ack == ACK_FAULT
    assert by_lbl["ctrl_shows_stickyerr"].read_data == 0xF0000020
    assert by_lbl["drw_fault_unmapped"].ack == ACK_FAULT


@cocotb.test()
async def test_target_negative_controls_must_fail(dut):
    """Six negative controls (malformed host handshakes + four mutated target
    images re-linked in memory), each proving the suite rejects the defect."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    # 1 & 2. Host handshake defects against the unmodified target: each must stay dormant
    for tag, bad_connect in (
        ("reset1_49", SwjConnectOp(reset1_clocks=49)),
        ("bad_switch", SwjConnectOp(switch_code=0xE79F)),
        ("reset2_49", SwjConnectOp(reset2_clocks=49)),
        ("idle_1", SwjConnectOp(idle_clocks=1)),
    ):
        rep, pads = await run_session(
            dut,
            [bad_connect, SwdTransferOp(raw_request_byte=REQ_DP_DPIDR_R, trailing_idle=4, label=tag)],
            max_cycles=120_000,
        )
        assert rep.ok, rep.violations
        assert rep.transfers[0].ack == ACK_NONE, f"{tag}: dormant target answered {rep.transfers[0].ack}"
        assert_target_pads(pads, tag, allow_silent=True)

    # 3. Mutant target 1: request-parity rejection branch removed -> answers OK on bad parity 0x85!
    mut_no_req_par = mutated_words(
        {"conn": [("BNZ   r2_w0            ; bad request parity -> silent ACK_NONE + wait reset", "NOP")]}
    )
    rep, _ = await run_session(
        dut,
        [SwjConnectOp(), SwdTransferOp(raw_request_byte=REQ_DP_DPIDR_R ^ 0x20, trailing_idle=4)],
        words=mut_no_req_par,
        max_cycles=120_000,
    )
    assert rep.transfers[0].ack == ACK_OK, "NEGCTL-1 failed to fail: mutant still refused bad request parity"

    # 4. Mutant target 2: write-data parity branch removed -> corrupts memory with bad-parity write!
    mut_no_wpar = mutated_words({"commit": [("BNZ   wr_bad_parity", "NOP")]})
    rep, _ = await run_session(
        dut,
        [
            SwjConnectOp(),
            SwdTransferOp(raw_request_byte=REQ_DP_SELECT_W, write_data=0, trailing_idle=2),
            SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x20000004, trailing_idle=2),
            SwdTransferOp(raw_request_byte=REQ_AP_DRW_W, write_data=0x55AA33CC, trailing_idle=2),
            SwdTransferOp(
                raw_request_byte=REQ_AP_DRW_W,
                write_data=0xBAD0BEEF,
                corrupt_write_parity=True,
                trailing_idle=2,
            ),
            SwdTransferOp(raw_request_byte=REQ_AP_DRW_R, trailing_idle=2),
            SwdTransferOp(raw_request_byte=REQ_DP_RDBUFF_R, trailing_idle=4),
        ],
        words=mut_no_wpar,
        max_cycles=260_000,
    )
    assert rep.transfers[-1].ack == ACK_OK and rep.transfers[-1].read_data == 0xBAD0BEEF, (
        f"NEGCTL-2 failed to fail: expected corrupted 0xBAD0BEEF, got {rep.transfers[-1]}"
    )

    # 5. Mutant target 3: broken posted DRW read (reads TAR instead of posted RDBUFF!)
    mut_unposted = mutated_words(
        {
            "dp_ap": [
                ("LDI   R3, at(commit.v_rdbuff_w0) ; POSTED_RDBUFF_SRC",
                 "LDI   R3, at(commit.v_tar_w0)    ; NEGCTL-UNPOSTED"),
            ]
        }
    )
    rep, _ = await run_session(
        dut,
        [
            SwjConnectOp(),
            SwdTransferOp(raw_request_byte=REQ_DP_SELECT_W, write_data=0, trailing_idle=2),
            SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x20000004, trailing_idle=2),
            SwdTransferOp(raw_request_byte=REQ_AP_DRW_W, write_data=0xCAFEBABE, trailing_idle=2),
            SwdTransferOp(raw_request_byte=REQ_AP_DRW_R, trailing_idle=4),
        ],
        words=mut_unposted,
        max_cycles=240_000,
    )
    assert rep.transfers[-1].read_data != POSTED_INITIAL, (
        "NEGCTL-3 failed to fail: unposted mutant still returned POSTED_INITIAL"
    )

    # 6. Mutant target 4: TAR validity fault gate removed -> answers ACK_OK on unaligned TAR!
    mut_no_tar_fault = mutated_words(
        {"dp_ap": [("LDI   R2, at(commit.v_tar_ok)\n        WCTL  PM_ADDR, R2\n        RCTL  R0, PM_DATA_HI\n        OR    R0, R0\n        BZ    fault_set_stk",
                    "NOP\n        NOP\n        NOP\n        NOP\n        NOP")]}
    )
    rep, _ = await run_session(
        dut,
        [
            SwjConnectOp(),
            SwdTransferOp(raw_request_byte=REQ_DP_SELECT_W, write_data=0, trailing_idle=2),
            SwdTransferOp(raw_request_byte=REQ_AP_TAR_W, write_data=0x20000006, trailing_idle=2),
            SwdTransferOp(raw_request_byte=REQ_AP_DRW_R, trailing_idle=4),
        ],
        words=mut_no_tar_fault,
        max_cycles=220_000,
    )
    assert rep.transfers[-1].ack == ACK_OK, (
        f"NEGCTL-4 failed to fail: expected ACK_OK on bad TAR, got {rep.transfers[-1].ack}"
    )
