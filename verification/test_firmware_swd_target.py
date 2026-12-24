"""RTL cocotb verification bench for the SWD target (`firmware/asm/swd_target.asm`, issue #895).

Verifies:
  1. Model-first grading (`reference_models/swd.py` `SwdHost`):
     - Committed `firmware/build/swd_target.hex` matches `swd_target.asm`, fits in
       <= 256 words, contains 0 `HALT` instructions (runs forever), never writes
       `UIO_OD`, never drives `SWCLK`, and preloads `OUT UIO_OUT` before any
       `WCTL UIO_DIR`.
     - Stays dormant (`uio_oe == 0x00`) on a short line reset or wrong switch code,
       stays silent on a request with bad parity, and discards a write whose
       33rd parity bit is wrong.
     - Answers three consecutive 5-transaction ADIv5 MEM-AP read sessions
       (`DPIDR`, `SELECT`, `TAR`, posted `DRW`, `RDBUFF`) with valid `ACK = 1,0,0`,
       clean turnarounds (0 contention), valid even read parity, posted `DRW`
       semantics, and three distinct `DP RDBUFF` words.
  2. Mid-frame safe start & DR 0027 mid-frame stop pin release:
     - Started on Engine 1 (`PIN_UIO_MASK = 0x0C`) right in the middle of an
       active SWD transaction causes zero contention, recovers across the next
       line reset, and answers the following MEM-AP session cleanly.
     - Stopped by Engine 0 via `ENG_CTRL` while actively driving `SWDIO` during
       a read response releases `uio_oe` to `0x00` immediately.
  3. Two-chip conversation against unmodified `firmware/build/swd_probe.hex`:
     - Two consecutive `swd_probe.hex` runs while `swd_target.hex` keeps running
       return distinct 32-bit words via `DP RDBUFF`, each with valid `ACK = 1,0,0`,
       valid even read parity, and posted `DRW` semantics, at `0 ppm` and under
       `+200 ppm` and `-200 ppm` two-clock drift across the probe's 2,615-cycle run.
  4. Negative controls (deliberately broken mutants rejected):
     - Flipped read parity mutant rejected by `SwdHost` (`read-parity`).
     - Broken `ACK` mutant rejected by `SwdHost` (`bad-ack`).
     - Static `RDBUFF` mutant (no increment on `DRW`) rejected across two probe runs.
     - Missing return-turnaround release mutant rejected by `SwdHost` and `UioPads`
       contention check.
"""

from __future__ import annotations

import re
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer

from firmware_artifacts import parse_hex_image
from reference_models import isa
from reference_models.swd import (
    SwdHost,
    encode_request_byte,
    read_value_parity,
)
from repo_root import find_repo_root
from test_protocol_emulator import load_program
from uio_pads import UioPads

ROOT = find_repo_root(__file__)
sys.path.insert(0, str(ROOT / "firmware" / "tools"))
import asm  # noqa: E402
import loadseq  # noqa: E402

SOURCE = ROOT / "firmware" / "asm" / "swd_target.asm"
IMAGE = ROOT / "firmware" / "build" / "swd_target.hex"
PROBE_IMAGE = ROOT / "firmware" / "build" / "swd_probe.hex"

CLK_PERIOD_NS = 20
SWCLK_BIT, SWDIO_BIT = 2, 3
SWD_MASK = (1 << SWCLK_BIT) | (1 << SWDIO_BIT)
SWDIO_MASK = 1 << SWDIO_BIT


def swd_target_board(dut) -> UioPads:
    """SWD board with pull-up on SWDIO and pull-down on SWCLK."""
    return UioPads(
        dut,
        pulls={SWCLK_BIT: "down", SWDIO_BIT: "up"},
        tie={p: 0 for p in range(8) if p not in (SWCLK_BIT, SWDIO_BIT)},
        name="swd-target-board",
    )


async def _drive_host_on_dut(dut, pads: UioPads, host: SwdHost) -> None:
    """Step `host` cycle-by-cycle against the running RTL `dut`."""
    while not host.done():
        clk, h_dio, h_oe = host.drive_state()
        pads.drive(SWCLK_BIT, clk)
        if h_oe:
            pads.drive(SWDIO_BIT, h_dio)
        else:
            pads.release(SWDIO_BIT)
        await RisingEdge(dut.clk)
        await ReadOnly()
        oe = int(dut.uio_oe.value)
        out = int(dut.uio_out.value)
        t_clk_oe = bool((oe >> SWCLK_BIT) & 1)
        t_dio_oe = bool((oe >> SWDIO_BIT) & 1)
        t_dio_out = (out >> SWDIO_BIT) & 1
        host.observe_cycle(t_dio_out, t_dio_oe, t_clk_oe)
        await Timer(1, unit="ns")
    pads.drive(SWCLK_BIT, 0)
    pads.release(SWDIO_BIT)


async def _boot_target(dut, words: list[int]) -> UioPads:
    Clock(dut.clk, CLK_PERIOD_NS, unit="ns", impl="gpi").start()
    pads = swd_target_board(dut).start()
    pads.drive(SWCLK_BIT, 0)
    pads.release(SWDIO_BIT)
    await load_program(dut, words)
    assert pads.resets == 1 and pads.oe_seen == 0
    # Allow boot setup to reach wait_clk
    for _ in range(20):
        await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    return pads


def _build_compact_eng0_loader() -> list[int]:
    """Compact Engine 0 supervisor for Engine 1 (`PIN_UIO_MASK = 0x0C`):
    starts Engine 1 when `ui_in[1] == 1` and stops Engine 1 when `ui_in[0] == 1`."""
    src = """
        LDI   R0, 0x11
        WCTL  ENG_CTRL, R0
        LDI   R0, 0x0C
        WCTL  PIN_UIO_MASK, R0
wait_go:
        LDI   R1, 0x02
        IN    R0, UI_IN
        AND   R0, R1
        BZ    wait_go
        LDI   R0, 0x13         ; start Engine 1 (run_mask = 0x3)
        WCTL  ENG_CTRL, R0
        LDI   R1, 0x01
wait_stop:
        IN    R0, UI_IN
        AND   R0, R1
        BZ    wait_stop
        LDI   R0, 0x11         ; stop Engine 1 (run_mask = 0x1)
        WCTL  ENG_CTRL, R0
done:
        JMP   done
"""
    return asm.assemble_text(src, "<eng0_swd_supervisor>").words


async def _run_two_probe_runs(
    dut,
    target_words: list[int],
    *,
    ppm: float = 0.0,
    start_phase: float = 0.0,
) -> list[tuple[int, int, int]]:
    """Run `target_words` on RTL `dut` against two consecutive runs of committed
    `swd_probe.hex` on `isa.Machine`, optionally with `ppm` relative clock drift
    (`+200` / `-200` ppm) modeled by fractional relative stepping."""
    Clock(dut.clk, CLK_PERIOD_NS, unit="ns", impl="gpi").start()
    pads = swd_target_board(dut).start()
    pads.drive(SWCLK_BIT, 0)
    pads.release(SWDIO_BIT)

    probe_words = parse_hex_image(PROBE_IMAGE)
    try:
        steps = loadseq.generate_steps(target_words)
        for ui_in, _uio_in, rst_n, ena in steps:
            dut.ui_in.value = ui_in
            dut.rst_n.value = rst_n
            dut.ena.value = ena
            await RisingEdge(dut.clk)

        # Advance DUT target through boot into wait_clk
        for _ in range(18):
            await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        # Continuous-time clock ratio: each DUT target cycle advances probe time by t_ratio
        t_ratio = 1.0 + (ppm * 1e-6)
        t_probe_accum = start_phase
        p_out, p_oe = 0, 0
        results: list[tuple[int, int, int]] = []

        for run_idx in range(2):
            probe = isa.Machine(probe_words)
            p_out, p_oe = 0, 0
            pads.drive(SWCLK_BIT, 0)
            pads.release(SWDIO_BIT)
            samples: list[int] = []
            prev_clk = 0
            probe_steps = 0

            while probe_steps < 2800:
                # Step DUT by 1 rising edge
                await RisingEdge(dut.clk)
                await ReadOnly()
                g_oe = int(dut.uio_oe.value)
                g_out = int(dut.uio_out.value)
                assert ((g_oe >> SWCLK_BIT) & 1) == 0, "SWD target must never drive SWCLK"
                g_dio_oe = (g_oe >> SWDIO_BIT) & 1
                p_dio_oe = (p_oe >> SWDIO_BIT) & 1
                assert not (g_dio_oe and p_dio_oe), (
                    f"SWDIO contention on run {run_idx}, probe_step={probe_steps}"
                )

                await Timer(1, unit="ns")
                t_probe_accum += t_ratio
                while t_probe_accum >= 1.0 and probe_steps < 2800:
                    t_probe_accum -= 1.0
                    p_clk = ((p_out >> SWCLK_BIT) & 1) if ((p_oe >> SWCLK_BIT) & 1) else 0
                    if (p_oe >> SWDIO_BIT) & 1:
                        dio = (p_out >> SWDIO_BIT) & 1
                    elif g_dio_oe:
                        dio = (g_out >> SWDIO_BIT) & 1
                    else:
                        dio = 1
                    pr = probe.step(0, (p_clk << SWCLK_BIT) | (dio << SWDIO_BIT))
                    probe.events.clear()
                    p_out, p_oe = pr.uio_out, pr.uio_oe
                    probe_steps += 1

                    new_clk = ((p_out >> SWCLK_BIT) & 1) if ((p_oe >> SWCLK_BIT) & 1) else 0
                    if new_clk == 1 and prev_clk == 0:
                        samples.append((pr.uo_out >> SWDIO_BIT) & 1)
                    prev_clk = new_clk

                # Apply probe pad state onto UioPads
                p_clk_now = ((p_out >> SWCLK_BIT) & 1) if ((p_oe >> SWCLK_BIT) & 1) else 0
                pads.drive(SWCLK_BIT, p_clk_now)
                if (p_oe >> SWDIO_BIT) & 1:
                    pads.drive(SWDIO_BIT, (p_out >> SWDIO_BIT) & 1)
                else:
                    pads.release(SWDIO_BIT)

            # Between-run gap (probe halted / reloading while target keeps running)
            pads.drive(SWCLK_BIT, 0)
            pads.release(SWDIO_BIT)
            for _ in range(40):
                await RisingEdge(dut.clk)
            await Timer(1, unit="ns")

            assert len(samples) == 356, f"run {run_idx} ({ppm} ppm): expected 356 rises, got {len(samples)}"

            def _decode36(s36: list[int], label: str) -> int:
                ack = s36[:3]
                val = sum(b << i for i, b in enumerate(s36[3:35]))
                par = s36[35]
                assert ack == [1, 0, 0], f"run {run_idx} {label}: ACK {ack} != [1, 0, 0]"
                assert par == read_value_parity(val), (
                    f"run {run_idx} {label}: parity {par} != {read_value_parity(val)} for {val:#010x}"
                )
                return val

            dpidr = _decode36(samples[127:163], "DPIDR")
            assert samples[173:176] == [1, 0, 0], f"run {run_idx} SELECT ACK {samples[173:176]}"
            assert samples[219:222] == [1, 0, 0], f"run {run_idx} TAR ACK {samples[219:222]}"
            drw = _decode36(samples[265:301], "DRW")
            rdbuff = _decode36(samples[311:347], "RDBUFF")
            results.append((dpidr, drw, rdbuff))

        pads.assert_no_contention()
        assert (pads.oe_seen & ~SWDIO_MASK) == 0, f"target drove non-SWDIO uio pins 0x{pads.oe_seen:02x}"
        return results
    finally:
        pads.stop()


@cocotb.test()
async def test_committed_image_and_host_model_grading(dut):
    """Committed `swd_target.hex` is fresh, <= 256 words, 0 HALT, role-clean, and
    passes independent `SwdHost` grading across negative protocol stimuli and
    three consecutive changing MEM-AP word reads."""
    program = asm.assemble_file(SOURCE)
    drift = asm.check_against(program, IMAGE.parent)
    assert not drift, f"committed swd_target build artifacts drifted: {drift}"
    words = parse_hex_image(IMAGE)
    assert words == program.words and len(words) <= 256
    assert all(((w >> 12) & 0xF) != 0xF for w in words), "swd_target must contain 0 HALT words"

    code = re.sub(r";.*", "", SOURCE.read_text(encoding="utf-8"))
    assert "WCTL  UIO_OD" not in code, "SWD target must never write UIO_OD"
    first_dir = code.find("WCTL  UIO_DIR")
    assert first_dir != -1 and code.find("OUT   UIO_OUT") < first_dir

    pads = await _boot_target(dut, words)
    try:
        host = SwdHost()
        # 1. Short first line reset (40 < 50) -> target stays dormant
        host.queue_connect(reset1_clocks=40).queue_read(0xA5).queue_trailing_idle().queue_gap(30)
        # 2. Wrong switch sequence -> target stays dormant
        host.queue_connect(switch_code=0xE79C).queue_read(0xA5).queue_trailing_idle().queue_gap(30)
        # 3. Valid connect + bad request parity -> silent non-response
        bad_dpidr = encode_request_byte(0, 1, 0, 0, parity=0)
        host.queue_connect().queue_read(bad_dpidr).queue_trailing_idle().queue_gap(30)
        # 4. Bad write parity on SELECT (parity=1 instead of 0) -> write discarded, DRW/RDBUFF stay at POSTED
        host.queue_connect()
        host.queue_read(0xA5)
        host.queue_write(0xB1, 0x00000000, data_parity=1)
        host.queue_write(0x8B, 0x20000004)
        host.queue_read(0x9F)
        host.queue_read(0xBD)
        host.queue_trailing_idle().queue_gap(30)
        # 5. Three consecutive valid MEM-AP sessions -> RDBUFF returns 3 distinct words
        for _ in range(3):
            host.queue_mem_ap_read_session(select=0x00000000, tar=0x20000004).queue_gap(30)

        await _drive_host_on_dut(dut, pads, host)
        pads.assert_no_contention()
        assert pads.oe_seen == SWDIO_MASK, f"expected target oe_seen == 0x08, got 0x{pads.oe_seen:02x}"
        assert host.violations == [], f"SwdHost violations: {[str(v) for v in host.violations]}"

        # Verify silent non-response on transactions 0, 1, 2
        for idx in (0, 1, 2):
            assert host.transactions[idx].ack_bits == [1, 1, 1]
            assert host.transactions[idx].ack_driven == [False, False, False]

        # Session 4 (txns 3..7): bad SELECT parity discarded -> DRW and RDBUFF both read initial POSTED
        posted_val = host.transactions[6].read_value
        assert posted_val is not None
        assert host.transactions[7].read_value == posted_val, (
            "SELECT write with bad parity was not discarded"
        )

        # Sessions 5, 6, 7 (txns 8..12, 13..17, 18..22):
        s1 = host.transactions[8:13]
        s2 = host.transactions[13:18]
        s3 = host.transactions[18:23]
        dpidr = s1[0].read_value
        w1, w2, w3 = s1[4].read_value, s2[4].read_value, s3[4].read_value
        assert s1[3].read_value == posted_val and w1 != posted_val and w1 != dpidr
        assert s2[3].read_value == w1 and w2 != w1
        assert s3[3].read_value == w2 and len({w1, w2, w3}) == 3
        dut._log.info(
            "SwdHost graded 3 changing RDBUFF words: %#010x -> %#010x -> %#010x (posted=%#010x)",
            w1, w2, w3, posted_val,
        )
    finally:
        pads.stop()


@cocotb.test()
async def test_mid_frame_start_and_mid_frame_stop_pin_release(dut):
    """Engine 1 running `swd_target.hex` starts safely mid-transaction, recovers
    on the next connection, and releases `uio_oe` to `0x00` immediately when
    stopped mid-response by Engine 0."""
    Clock(dut.clk, CLK_PERIOD_NS, unit="ns", impl="gpi").start()
    pads = swd_target_board(dut).start()
    pads.drive(SWCLK_BIT, 0)
    pads.release(SWDIO_BIT)

    target_words = parse_hex_image(IMAGE)
    sup_words = _build_compact_eng0_loader()
    assert len(target_words) == 256

    try:
        steps = loadseq.generate_multibank_steps({0: sup_words, 1: target_words})
        for ui_in, _uio_in, rst_n, ena in steps:
            dut.ui_in.value = ui_in
            dut.rst_n.value = rst_n
            dut.ena.value = ena
            await RisingEdge(dut.clk)

        dut.ui_in.value = 0x00
        for _ in range(15):
            await RisingEdge(dut.clk)
        await ReadOnly()
        assert int(dut.uio_oe.value) == 0x00, "stopped Engine 1 must not drive uio"
        await Timer(1, unit="ns")

        # Start host traffic FIRST, then start Engine 1 right in the middle of the first session!
        pre_host = SwdHost().queue_mem_ap_read_session()
        mid_cycle = 620  # right inside request/turnaround of transaction 1!
        c = 0
        while not pre_host.done():
            if c == mid_cycle:
                dut.ui_in.value = 0x02  # start Engine 1 mid-frame!
            elif c == mid_cycle + 6:
                dut.ui_in.value = 0x00
            clk, h_dio, h_oe = pre_host.drive_state()
            pads.drive(SWCLK_BIT, clk)
            if h_oe:
                pads.drive(SWDIO_BIT, h_dio)
            else:
                pads.release(SWDIO_BIT)
            await RisingEdge(dut.clk)
            await ReadOnly()
            oe = int(dut.uio_oe.value)
            assert not (h_oe and bool((oe >> SWDIO_BIT) & 1)), "mid-frame start caused SWDIO contention"
            pre_host._cursor += 1
            pre_host.cycle += 1
            if pre_host._cursor < len(pre_host._micro) and pre_host._micro[pre_host._cursor - 1][3] == "ack_decide":
                # Keep moving without expecting OK ACK on the truncated mid-frame session
                txn = pre_host._micro[pre_host._cursor - 1][4]
                txn.ack_bits = [1, 1, 1]
                pre_host._append_post_ack(txn)
            await Timer(1, unit="ns")
            c += 1

        pads.drive(SWCLK_BIT, 0)
        pads.release(SWDIO_BIT)
        for _ in range(30):
            await RisingEdge(dut.clk)
        await Timer(1, unit="ns")

        # Full recovery check: next session succeeds cleanly with 0 violations!
        rec_host = SwdHost().queue_mem_ap_read_session()
        await _drive_host_on_dut(dut, pads, rec_host)
        assert rec_host.violations == [], [str(v) for v in rec_host.violations]
        assert rec_host.transactions[4].read_value is not None

        # Now start a DPIDR read and stop Engine 1 mid-response while `uio_oe == 0x08`!
        stop_host = SwdHost().queue_connect().queue_read(0xA5).queue_trailing_idle()
        saw_active_drive = False
        while not stop_host.done():
            clk, h_dio, h_oe = stop_host.drive_state()
            pads.drive(SWCLK_BIT, clk)
            if h_oe:
                pads.drive(SWDIO_BIT, h_dio)
            else:
                pads.release(SWDIO_BIT)
            await RisingEdge(dut.clk)
            await ReadOnly()
            oe = int(dut.uio_oe.value)
            if not h_oe and oe == SWDIO_MASK:
                saw_active_drive = True
                await Timer(1, unit="ns")
                pads.release(SWDIO_BIT)
                dut.ui_in.value = 0x01  # command Engine 0 to stop Engine 1 mid-frame!
                break
            stop_host._cursor += 1
            stop_host.cycle += 1
            if stop_host._cursor <= len(stop_host._micro) and stop_host._micro[stop_host._cursor - 1][3] == "ack_decide":
                txn = stop_host._micro[stop_host._cursor - 1][4]
                txn.ack_bits = [1, 0, 0]
                stop_host._append_post_ack(txn)
            await Timer(1, unit="ns")

        assert saw_active_drive, "target never drove SWDIO before mid-frame stop"
        for _ in range(10):
            await RisingEdge(dut.clk)
            await ReadOnly()
            if int(dut.uio_oe.value) == 0x00:
                break
        assert int(dut.uio_oe.value) == 0x00, "stopping Engine 1 mid-response failed to release uio_oe"
        await Timer(1, unit="ns")
        assert pads.level(SWDIO_BIT) == 1, "SWDIO pull-up must restore released line to 1"
        pads.assert_no_contention()
    finally:
        pads.stop()


@cocotb.test()
async def test_two_consecutive_swd_probe_runs_and_clock_drift(dut):
    """Unmodified `swd_probe.hex` run twice against running `swd_target.hex`
    receives two different `DP RDBUFF` words across `0 ppm`, `+200 ppm`, and
    `-200 ppm` two-clock drift."""
    words = parse_hex_image(IMAGE)
    for ppm, phase in ((0.0, 0.0), (200.0, 0.35), (-200.0, 0.65)):
        runs = await _run_two_probe_runs(dut, words, ppm=ppm, start_phase=phase)
        (dpidr1, drw1, rdb1), (dpidr2, drw2, rdb2) = runs
        assert dpidr1 == dpidr2
        assert drw1 != rdb1, f"{ppm} ppm: first DRW must return stale posted buffer"
        assert drw2 == rdb1, f"{ppm} ppm: second DRW must return first RDBUFF word"
        assert rdb1 != rdb2, f"{ppm} ppm: RDBUFF did not change between runs ({rdb1:#010x})"
        dut._log.info(
            "swd_probe x2 (%+.0f ppm): run1 RDBUFF=%#010x, run2 RDBUFF=%#010x",
            ppm, rdb1, rdb2,
        )


@cocotb.test()
async def test_rejected_broken_mutants(dut):
    """Deliberately broken versions of `swd_target.asm` must be rejected."""
    src = SOURCE.read_text(encoding="utf-8")

    # Mutant 1: Flipped read parity bit (0x00 -> 0x08)
    site_par = "        LDI   R0, 0x00         ; even read parity = 0"
    assert src.count(site_par) == 1
    bad_par_words = asm.assemble_text(
        src.replace(site_par, "        LDI   R0, 0x08         ; (mutant) inverted read parity"),
        "<mutant_bad_read_parity>",
    ).words
    pads = await _boot_target(dut, bad_par_words)
    try:
        host = SwdHost().queue_connect().queue_read(0xA5).queue_trailing_idle()
        await _drive_host_on_dut(dut, pads, host)
        assert "read-parity" in {v.kind for v in host.violations}, host.violations
    finally:
        pads.stop()

    # Mutant 2: Broken ACK (ACK[1..2] stay 1,1 instead of 0,0)
    site_ack = "        OUT   UIO_OUT, R0      ; drive ACK[1..2] = 0"
    assert src.count(site_ack) == 1
    bad_ack_words = asm.assemble_text(
        src.replace(site_ack, "        NOP                    ; (mutant) ACK stays 1,1,1"),
        "<mutant_bad_ack>",
    ).words
    pads2 = await _boot_target(dut, bad_ack_words)
    try:
        host2 = SwdHost().queue_connect().queue_read(0xA5).queue_trailing_idle()
        await _drive_host_on_dut(dut, pads2, host2)
        assert "bad-ack" in {v.kind for v in host2.violations}, host2.violations
    finally:
        pads2.stop()

    # Mutant 3: Static RDBUFF (counter increment removed)
    site_inc = "        ADD   R2, R0           ; advance RDBUFF word counter"
    assert src.count(site_inc) == 1
    static_words = asm.assemble_text(
        src.replace(site_inc, "        NOP                    ; (mutant) static RDBUFF"),
        "<mutant_static_rdbuff>",
    ).words
    runs = await _run_two_probe_runs(dut, static_words, ppm=0.0)
    assert runs[0][2] == runs[1][2], "mutant unexpectedly changed RDBUFF"
    dut._log.info("Static-RDBUFF mutant returned %#010x on both probe runs (rejected)", runs[0][2])

    # Mutant 4: Missing return-turnaround SWDIO release after read
    site_rel = "        WCTL  UIO_DIR, R3      ; release SWDIO for return turnaround"
    assert src.count(site_rel) == 1
    no_rel_words = asm.assemble_text(
        src.replace(site_rel, "        NOP                    ; (mutant) SWDIO kept driven"),
        "<mutant_no_turnaround_release>",
    ).words
    pads4 = await _boot_target(dut, no_rel_words)
    try:
        host4 = SwdHost().queue_connect().queue_read(0xA5).queue_trailing_idle()
        await _drive_host_on_dut(dut, pads4, host4)
        got = {v.kind for v in host4.violations}
        assert "return-turnaround-not-released" in got and "bus-contention" in got, got
        assert pads4.contention, "NEGATIVE CONTROL FAILED: pad model saw no contention"
    finally:
        pads4.stop()
