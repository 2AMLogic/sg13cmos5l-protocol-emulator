# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""Deterministic Icarus cocotb RTL bench for Engine 0 UART replay.

Engines 1..3 run unmodified (`edge_capture.hex`, `classifier_measure.hex`,
`classifier_decide.hex`). Engine 0 runs `classifier_replay.hex` (4 pages,
1,021 words). Every test checks `uio_oe == 0` and `uio_out == 0` on every clock
cycle, and verifies byte #0..last-byte recovery or explicit `LOST` reporting on
`UO_OUT`.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(HERE / "classifier"), str(ROOT / "firmware/tools")]

import pages  # noqa: E402
from classifier import generate, replay_uart_exam  # noqa: E402

NS = 20
BUILD = ROOT / "firmware/build"
ASM_REPLAY = ROOT / "firmware/asm/replay"
TAIL = [0x3E, 0xAE, 0x4C, 0x89, 0x70, 0xEF, 0xE9, 0x4B, 0x3E, 0xAE]
TAIL_GAPS = [38.0, 2.0, 5.0, 35.0, 1.0, 4.0, 30.0, 2.0, 35.0, 2.0]


def load_default_images() -> dict[int, list[int]]:
    names = (
        (0, "classifier_replay"),
        (1, "edge_capture"),
        (2, "classifier_measure"),
        (3, "classifier_decide"),
    )
    return {
        idx: [int(tok, 16) for tok in (BUILD / f"{name}.hex").read_text().split()]
        for idx, name in names
    }


IMAGES = load_default_images()


async def run_trace_on_dut(
    dut,
    first_level: int,
    events: list[tuple[int, int]],
    *,
    warmup: int = 200,
    settle: int = 45_000,
    expected_bytes: int | None = None,
    images: dict[int, list[int]] | None = None,
    inject_handoff_glitch: tuple[int, int] | None = None,
) -> dict:
    """Load 4 engine images serially, drive 4-wire `UIO_IN[7:4]` events, and decode `UO_OUT`."""
    imgs = images if images is not None else IMAGES
    dut.ena.value = 1
    dut.uio_in.value = 0
    dut.ui_in.value = 0x80
    dut.rst_n.value = 0
    for _ in range(3):
        await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)

    for eng in range(4):
        for word in imgs[eng]:
            for bit in range(15, -1, -1):
                dut.ui_in.value = 0x80 | (eng << 2) | ((word >> bit) & 1)
                await FallingEdge(dut.clk)

    dut.ui_in.value = 0
    cur_lv = first_level & 0x0F
    dut.uio_in.value = cur_lv << 4

    for _ in range(warmup):
        await RisingEdge(dut.clk)
        assert int(dut.uio_oe.value) == 0 and int(dut.uio_out.value) == 0
        await FallingEdge(dut.clk)
    assert int(dut.uo_out.value) == 0

    last_ev = events[-1][0] if events else 0
    end_cyc = last_ev + settle
    ev_idx = 0
    n_ev = len(events)
    prev_uo = 0
    prev_code = 0
    nib_idx = 0
    low_nib = 0
    final_code = 0
    t_name = -1
    out_bytes: list[int] = []
    lost_bytes: list[int] = []
    idle_after = 0
    glitch_rem = 0
    glitch_triggered = False

    for cyc in range(end_cyc):
        while ev_idx < n_ev and events[ev_idx][0] <= cyc:
            cur_lv = events[ev_idx][1] & 0x0F
            dut.uio_in.value = cur_lv << 4
            ev_idx += 1

        if inject_handoff_glitch is not None and not glitch_triggered:
            target_pc, pulse_len = inject_handoff_glitch
            pg0 = int(dut.u_ext.pg_fetch.value) & 0x03
            pc0 = int(dut.u_core.pc.value)
            if pg0 == 0 and pc0 == target_pc:
                glitch_triggered = True
                glitch_rem = pulse_len
                dut.uio_in.value = (cur_lv ^ 0x01) << 4
        elif glitch_rem > 0:
            glitch_rem -= 1
            if glitch_rem == 0:
                dut.uio_in.value = cur_lv << 4

        await RisingEdge(dut.clk)
        assert int(dut.uio_oe.value) == 0, f"uio_oe nonzero at cyc={cyc}"
        assert int(dut.uio_out.value) == 0, f"uio_out nonzero at cyc={cyc}"

        uo = int(dut.uo_out.value) & 0xFF
        code = (uo >> 5) & 0x07
        if code != prev_code:
            idle_after = 0
            prev_code = code
        if code != 0:
            if t_name < 0:
                t_name = cyc
            final_code = code

        if (uo & 0x10) and not (prev_uo & 0x10):
            nib = uo & 0x0F
            if nib_idx == 0:
                low_nib = nib
                nib_idx = 1
            else:
                bval = (nib << 4) | low_nib
                out_bytes.append(bval)
                if code == 1:
                    lost_bytes.append(bval)
                nib_idx = 0
            idle_after = 0
        elif cyc > last_ev and final_code != 0:
            idle_after += 1
            if final_code >= 3 and idle_after > 64:
                break
            if final_code == 1 and lost_bytes and idle_after > 64:
                break
            if final_code == 2 and expected_bytes is not None and len(out_bytes) >= expected_bytes and idle_after > 128:
                break

        prev_uo = uo
        await FallingEdge(dut.clk)

    return {
        "code": final_code,
        "t_name": t_name,
        "bytes": out_bytes,
        "glitch_triggered": glitch_triggered,
    }


@cocotb.test()
async def test_pages_uio_and_swapped_wire_glitch_recovery(dut):
    """Verify pages.py linkage, uio_oe==0, swapped-wire lock, and <11-cycle glitch rejection."""
    cocotb.start_soon(Clock(dut.clk, NS, unit="ns").start())

    part_names = ("handoff", "uart_scan", "uart_solve", "uart_stream")
    words, progs = pages.link([(n, (ASM_REPLAY / f"{n}.asm").read_text()) for n in part_names])
    assert words == IMAGES[0]
    assert len(progs["uart_solve"].words) <= 214

    payload = [0x53, 0xA6] + TAIL[:8]
    gaps = [2.0, 38.0] + TAIL_GAPS[:8]
    tr = replay_uart_exam.make_uart_trace(payload, 115200, gap_bits=gaps, wire_idx=2)
    flv, ev = replay_uart_exam.trace_to_sim_events(tr, start_offset=12)
    # Inject a narrow 3-cycle (60 ns) spurious glitch pulse during the 38-bit idle gap on wire 2.
    gap_mid = (ev[7][0] + ev[8][0]) // 2
    ev_with_glitch = sorted(ev + [(gap_mid, flv ^ 0x04), (gap_mid + 3, flv)])

    res = await run_trace_on_dut(
        dut,
        flv,
        ev_with_glitch,
        settle=replay_uart_exam.settle_cycles_for_baud(tr.bit_time_ns),
        expected_bytes=len(payload),
    )
    assert res["code"] == 2, res
    assert res["bytes"] == payload, (res["bytes"], payload)


@cocotb.test()
async def test_cyc_wrap_low_baud_and_high_baud_clock_offset(dut):
    """Verify 16-bit CYC wrap unwrapping at 9,600 baud (>3 wraps) and 460,800 baud (+1.5% offset)."""
    cocotb.start_soon(Clock(dut.clk, NS, unit="ns").start())

    # 1. 9,600 baud (T = 5,208 cycles) across > 350,000 cycles (>5 wraps of 16-bit CYC, non-2x-aliasing prefix).
    low_payload = [0x41, 0x42] + TAIL
    low_gaps = [1.0, 38.0] + TAIL_GAPS
    tr_low = replay_uart_exam.make_uart_trace(low_payload, 9600, gap_bits=low_gaps, wire_idx=1)
    flv_low, ev_low = replay_uart_exam.trace_to_sim_events(tr_low, start_offset=15)
    assert ev_low[-1][0] > 4 * 65536
    res_low = await run_trace_on_dut(
        dut,
        flv_low,
        ev_low,
        settle=replay_uart_exam.settle_cycles_for_baud(tr_low.bit_time_ns),
        expected_bytes=len(low_payload),
    )
    assert res_low["code"] == 2, res_low
    assert res_low["bytes"] == low_payload

    # 2. 460,800 baud with +1.5% transmitter baud offset on wire 3 + gapless 46-byte (>256-edge) burst.
    hi_payload = list(b"The quick brown fox jumps over 42 lazy dogs!!?")
    tr_hi = replay_uart_exam.make_uart_trace(hi_payload, int(round(460800 * 1.015)), gap_bits=0.0, wire_idx=3)
    flv_hi, ev_hi = replay_uart_exam.trace_to_sim_events(tr_hi, start_offset=9)
    res_hi = await run_trace_on_dut(
        dut,
        flv_hi,
        ev_hi,
        settle=replay_uart_exam.settle_cycles_for_baud(tr_hi.bit_time_ns),
        expected_bytes=len(hi_payload),
    )
    assert res_hi["code"] == 2, res_hi
    assert res_hi["bytes"] == hi_payload


@cocotb.test()
async def test_condition3_no_1t_pulse_and_self_aliasing_unsure(dut):
    """Condition 3: recover no-1T-pulse payload from byte #0, and flag 2x-baud self-alias as LOST 0x04."""
    cocotb.start_soon(Clock(dut.clk, NS, unit="ns").start())

    # 1. [0x3C]*6 has 24 edges of (3T, 4T, 2T, 2T) -- zero 1T pulses in the entire MAX_CLEAN=22 solver window!
    c3_payload = [0x3C] * 6 + TAIL[:4]
    c3_gaps = [1.0] * 5 + [38.0] + TAIL_GAPS[:4]
    tr_c3 = replay_uart_exam.make_uart_trace(c3_payload, 230400, gap_bits=c3_gaps, wire_idx=0)
    flv_c3, ev_c3 = replay_uart_exam.trace_to_sim_events(tr_c3, start_offset=8)
    res_c3 = await run_trace_on_dut(
        dut,
        flv_c3,
        ev_c3,
        settle=replay_uart_exam.settle_cycles_for_baud(tr_c3.bit_time_ns),
        expected_bytes=len(c3_payload),
    )
    assert res_c3["code"] == 2, res_c3
    assert res_c3["bytes"] == c3_payload

    # 2. Self-aliasing prefix: [0x9C]*6 with gap=1.0 is valid 8N1 at both 1x and 2x baud across all 22 edges -> LOST 0x04 ('unsure').
    alias_payload = [0x9C] * 6 + TAIL[:4]
    alias_gaps = [1.0] * 5 + [38.0] + TAIL_GAPS[:4]
    tr_al = replay_uart_exam.make_uart_trace(alias_payload, 230400, gap_bits=alias_gaps, wire_idx=1)
    flv_al, ev_al = replay_uart_exam.trace_to_sim_events(tr_al, start_offset=8)
    res_al = await run_trace_on_dut(dut, flv_al, ev_al, settle=120_000)
    assert res_al["code"] == 1 and res_al["bytes"] == [0x04], res_al

    # 3. Mutant negative control: patch k_init `LDI R1, 6` -> `LDI R1, 1` so solver only checks k=1.
    # On the exact same no-1T-pulse [0x3C]*4 trace, a k=1-only solver MUST fail to recover c3_payload!
    part_names = ("handoff", "uart_scan", "uart_solve", "uart_stream")
    _, progs = pages.link([(n, (ASM_REPLAY / f"{n}.asm").read_text()) for n in part_names])
    k_init_pc = progs["uart_solve"].labels["k_init"]
    ldi_r1_6 = pages.link([("t", "LDI R1, 6\n")])[0][0]
    ldi_r1_1 = pages.link([("t", "LDI R1, 1\n")])[0][0]
    mutant_eng0 = list(IMAGES[0])
    patched = False
    for off in range(k_init_pc, k_init_pc + 10):
        if mutant_eng0[512 + off] == ldi_r1_6:
            mutant_eng0[512 + off] = ldi_r1_1
            patched = True
            break
    assert patched, "failed to locate LDI R1, 6 in k_init"
    mutant_imgs = {**IMAGES, 0: mutant_eng0}
    res_mut = await run_trace_on_dut(
        dut,
        flv_c3,
        ev_c3,
        settle=replay_uart_exam.settle_cycles_for_baud(tr_c3.bit_time_ns),
        expected_bytes=len(c3_payload),
        images=mutant_imgs,
    )
    assert not (res_mut["code"] == 2 and res_mut["bytes"] == c3_payload), "k=1 mutant unexpectedly decoded no-1T trace!"


@cocotb.test()
async def test_reader_keeps_up_across_two_ring_wraps(dut):
    """A writer crossing page three with a nearby reader must keep streaming."""
    cocotb.start_soon(Clock(dut.clk, NS, unit="ns").start())
    rng = random.Random(92011)
    payload = [rng.randrange(32, 127) for _ in range(180)]
    tr = replay_uart_exam.make_uart_trace(payload, 115200, gap_bits=1.0)
    first, events = replay_uart_exam.trace_to_sim_events(tr, start_offset=5)
    assert len(events) > 2 * 512
    # Keep listening after byte 180 to catch spurious trailing data.
    result = await run_trace_on_dut(
        dut, first, events, settle=replay_uart_exam.settle_cycles_for_baud(tr.bit_time_ns)
    )
    assert result["code"] == 2, result
    assert result["bytes"] == payload, result


@cocotb.test()
async def test_non_uart_forwarding_and_fault_codes(dut):
    """Verify non-UART forwarding (SPI -> code 6) and LOST reason codes 0x01 (lap), 0x02 (race), 0x03 (stop bit)."""
    cocotb.start_soon(Clock(dut.clk, NS, unit="ns").start())

    # 1. Non-UART forwarding: SPI -> UO_OUT[7:5] == 6 (0xC0), zero byte strobes.
    tr_spi = generate.one(generate.TEST, "spi", random.Random("dev-nu/spi/0"), generate.GENERATOR, 0)
    flv_spi, ev_spi = replay_uart_exam.trace_to_sim_events(tr_spi, start_offset=5)
    res_spi = await run_trace_on_dut(dut, flv_spi, ev_spi, settle=120_000)
    assert res_spi["code"] == 6 and res_spi["bytes"] == [], res_spi

    # 2. A fast producer outruns replay. The prefix must still be correct.
    lap_payload = [0x3C] * 4 + TAIL + [0x55] * 60
    tr_lap = replay_uart_exam.make_uart_trace(
        lap_payload,
        460800,
        gap_bits=[1.0, 1.0, 1.0, 38.0] + TAIL_GAPS + [1.0] * 60,
    )
    flv_lap, ev_lap = replay_uart_exam.trace_to_sim_events(tr_lap, start_offset=5)
    res_lap = await run_trace_on_dut(dut, flv_lap, ev_lap, settle=180_000)
    assert res_lap["code"] == 1 and res_lap["bytes"][-1] == 0x01, res_lap
    assert res_lap["bytes"][:-1] == lap_payload[:len(res_lap["bytes"]) - 1], res_lap

    # 3. Framing violation (bad stop bit 0 on byte #12 -> prefix bytes 0..11 match, then LOST 0x03).
    stop_payload = [0x3C] * 10 + TAIL[:4]
    tr_stop = replay_uart_exam.make_uart_trace(
        stop_payload,
        230400,
        gap_bits=[1.0] * 9 + [38.0] + TAIL_GAPS[:4],
        stop_bit_override={12: 0},
    )
    flv_stop, ev_stop = replay_uart_exam.trace_to_sim_events(tr_stop, start_offset=5)
    res_stop = await run_trace_on_dut(dut, flv_stop, ev_stop, settle=180_000)
    assert res_stop["code"] == 1 and res_stop["bytes"][-1] == 0x03, res_stop
    assert res_stop["bytes"][:-1] == stop_payload[: len(res_stop["bytes"]) - 1], res_stop

    # 4. Condition-2 handoff race: inject a 3-cycle input edge right after ht_quiet's second UIO_IN read,
    # overlapping WCTL BUF_CFG, 0x01 while edge_capture writes a record -> caught as LOST 0x02!
    part_names = ("handoff", "uart_scan", "uart_solve", "uart_stream")
    _, progs = pages.link([(n, (ASM_REPLAY / f"{n}.asm").read_text()) for n in part_names])
    # ht_quiet: IN(0), RCTL(1), RCTL(2), WAIT 6(3), IN(4), SUB(5) -> trigger at ht_quiet + 5!
    race_trigger_pc = progs["handoff"].labels["ht_quiet"] + 5
    tr_race = replay_uart_exam.make_uart_trace([0x3C] * 4 + TAIL, 230400, gap_bits=[1.0, 1.0, 1.0, 38.0] + TAIL_GAPS)
    flv_race, ev_race = replay_uart_exam.trace_to_sim_events(tr_race, start_offset=5)
    res_race = await run_trace_on_dut(
        dut,
        flv_race,
        ev_race,
        settle=35_000,
        inject_handoff_glitch=(race_trigger_pc, 3),
    )
    assert res_race["glitch_triggered"], "handoff trigger PC was not reached"
    assert res_race["code"] == 1 and res_race["bytes"] == [0x02], res_race
