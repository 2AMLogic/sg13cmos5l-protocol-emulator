#!/usr/bin/env python3
"""ISA-model two-chip I2C co-simulation harness (issue #986, #876 follow-up).

Runs our committed I2C controller images (`firmware/build/i2c_{fast,std}_sr_poll.hex`,
`i2c_{fast,std}_sr.hex`, `i2c_{fast,std}.hex`, plus single-literal payload/address
variants emitted through `firmware/tools/gen_i2c_sr.py` in memory) on one
`reference_models/isa.py::Machine` (`uio[2]` = SCL, `uio[3]` = SDA) against the
committed target image (`firmware/build/i2c_target.hex`) on a second
`isa.Machine` (`uio[6]` = SCL, `uio[7]` = SDA) wired onto a shared pulled-up
open-drain I2C bus, and grades the resulting bus waveform with the independent
UM10204 Table 10 checker `reference_models/i2c.py::check_transfer`.

Also commits the jittered/clock-order `i2c_controller.py` <-> `i2c_target.hex`
co-simulation harness from #876 and exercises three candidate causes of the
first-attempt data-phase failure (`diagnose_first_attempt()`).

Cold-start CLI invocation from the repository root (stdlib Python 3 only):

    python3 verification/i2c_target_cosim.py
    python3 verification/i2c_target_cosim.py --json
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import json
import random
import sys
from pathlib import Path
from typing import Optional

VERIFICATION_DIR = Path(__file__).resolve().parent
REPO_ROOT = VERIFICATION_DIR.parent
TOOLS_DIR = REPO_ROOT / "firmware" / "tools"

for _p in (str(VERIFICATION_DIR), str(TOOLS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import asm  # noqa: E402
from firmware_artifacts import parse_hex_image  # noqa: E402
import gen_i2c_sr  # noqa: E402
from reference_models import i2c, isa  # noqa: E402
from reference_models.i2c_controller import ControllerDriver, Hold, Transfer, run as run_reactive  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402

CLK_PERIOD_NS = 20.0

CTL_SCL_BIT, CTL_SDA_BIT = 2, 3
CTL_I2C_MASK = (1 << CTL_SCL_BIT) | (1 << CTL_SDA_BIT)

TGT_SCL_BIT, TGT_SDA_BIT = 6, 7
TGT_I2C_MASK = (1 << TGT_SCL_BIT) | (1 << TGT_SDA_BIT)

TARGET_ADDRESS = 0x50
DEFAULT_PAYLOAD = 0x5A
CONVERT_PAYLOAD = 0xDA  # bit 7 set -> triggers 513-cycle target_stretch on next read
FOREIGN_ADDRESS = 0x23

TARGET_ASM = REPO_ROOT / "firmware" / "asm" / "i2c_target.asm"
TARGET_HEX = REPO_ROOT / "firmware" / "build" / "i2c_target.hex"


@dataclass
class TwoChipResult:
    mode: str
    poll: bool
    payload: int
    address: int
    update_order: str
    halted: bool
    steps: int
    uo_out: int
    target_register: int
    target_scl_low_edges: int
    stretch_wait_ns: float
    report: Optional[i2c.I2cReport]
    decode_error: Optional[str]


def target_words() -> list[int]:
    """Load the committed `firmware/build/i2c_target.hex` word image."""
    return parse_hex_image(TARGET_HEX)


@contextmanager
def _patched_gen_i2c_sr(address: int, payload: int):
    orig_w, orig_r, orig_ptr = gen_i2c_sr.ADDR_W, gen_i2c_sr.ADDR_R, gen_i2c_sr.PTR
    try:
        gen_i2c_sr.ADDR_W = ((address & 0x7F) << 1) | 0
        gen_i2c_sr.ADDR_R = ((address & 0x7F) << 1) | 1
        gen_i2c_sr.PTR = payload & 0xFF
        yield
    finally:
        gen_i2c_sr.ADDR_W = orig_w
        gen_i2c_sr.ADDR_R = orig_r
        gen_i2c_sr.PTR = orig_ptr


def controller_words(
    mode: str,
    *,
    poll: bool = True,
    payload: int = DEFAULT_PAYLOAD,
    address: int = TARGET_ADDRESS,
) -> list[int]:
    """Return 16-bit program words for `i2c_{mode}_sr{,_poll}`.

    For the default `(address=0x50, payload=0x5A)` this returns the committed
    `firmware/build/i2c_{mode}_sr{,_poll}.hex` bytes verbatim. For a different
    payload (e.g. `0xDA` with bit 7 set to trigger target clock stretching) or
    a foreign address negative control (`0x23`), it emits the source via
    `gen_i2c_sr.build` in memory and verifies that only the expected `LDI R0`
    inverted-byte immediate word(s) moved relative to the committed `.hex`.
    """
    if mode not in ("fast", "std"):
        raise ValueError(f"mode must be 'fast' or 'std', got {mode!r}")
    stem = f"i2c_{mode}_sr" + ("_poll" if poll else "")
    committed = parse_hex_image(REPO_ROOT / "firmware" / "build" / f"{stem}.hex")
    if payload == DEFAULT_PAYLOAD and address == TARGET_ADDRESS:
        return committed

    with _patched_gen_i2c_sr(address=address, payload=payload):
        _name, text, _sites = gen_i2c_sr.build(mode, poll)
    words = asm.assemble_text(text, source_name=f"<{stem}:addr=0x{address:02x}:ptr=0x{payload:02x}>").words
    if len(words) != len(committed):
        raise AssertionError(f"{stem} variant changed length ({len(words)} vs {len(committed)})")
    moved = [i for i, (a, b) in enumerate(zip(committed, words)) if a != b]
    expected_moves = (1 if payload != DEFAULT_PAYLOAD else 0) + (
        2 if address != TARGET_ADDRESS else 0
    )
    if len(moved) != expected_moves:
        raise AssertionError(
            f"{stem} variant moved {len(moved)} words ({moved}), expected {expected_moves}"
        )
    return words


def _check_open_drain_machine(m: isa.Machine, mask: int, label: str) -> None:
    row = m.row
    if row.uio_oe & ~mask:
        raise AssertionError(
            f"{label} enabled non-I2C uio pins 0x{row.uio_oe:02x} (allowed mask 0x{mask:02x})"
        )
    # Push-pull high drive occurs only if uio_dir is set without uio_od while uio_out is 1.
    high_drive = row.uio_oe & row.uio_out & ~m.uio_od
    if high_drive:
        raise AssertionError(f"{label} drove push-pull HIGH on 0x{high_drive:02x}")


def _pulls(m: isa.Machine, scl_bit: int, sda_bit: int, mask: int, label: str) -> tuple[bool, bool]:
    _check_open_drain_machine(m, mask, label)
    oe = m.row.uio_oe
    return bool((oe >> scl_bit) & 1), bool((oe >> sda_bit) & 1)


def cosim_two_chip(
    mode: str,
    *,
    poll: bool = True,
    payload: int = DEFAULT_PAYLOAD,
    address: int = TARGET_ADDRESS,
    update_order: str = "simultaneous",
    target_headstart_cycles: int = 4,
    tgt_image: Optional[list[int]] = None,
    max_steps: int = 60_000,
) -> TwoChipResult:
    """Co-simulate controller and target `isa.Machine` instances on one shared
    open-drain I2C bus under `"simultaneous"`, `"ctl_first"`, or `"tgt_first"`
    clock-update ordering."""
    if update_order not in ("simultaneous", "ctl_first", "tgt_first"):
        raise ValueError(f"invalid update_order {update_order!r}")
    if target_headstart_cycles < 0:
        raise ValueError("target_headstart_cycles must be >= 0")

    ctl = isa.Machine(controller_words(mode, poll=poll, payload=payload, address=address))
    tgt = isa.Machine(target_words() if tgt_image is None else tgt_image)

    for _ in range(target_headstart_cycles):
        cp_scl, cp_sda = False, False
        tp_scl, tp_sda = _pulls(tgt, TGT_SCL_BIT, TGT_SDA_BIT, TGT_I2C_MASK, "target")
        scl = 0 if (cp_scl or tp_scl) else 1
        sda = 0 if (cp_sda or tp_sda) else 1
        tgt.step(0, (scl << TGT_SCL_BIT) | (sda << TGT_SDA_BIT))

    scl_sig, sda_sig = Signal(1, "scl"), Signal(1, "sda")
    target_scl_low_edges = 0
    stretch_wait_ns = 0.0
    wait_start_ns: Optional[float] = None
    prev_cp_scl = False

    steps = 0
    for step in range(1, max_steps + 1):
        steps = step
        t_ns = step * CLK_PERIOD_NS
        cp_scl, cp_sda = _pulls(ctl, CTL_SCL_BIT, CTL_SDA_BIT, CTL_I2C_MASK, "controller")
        tp_scl, tp_sda = _pulls(tgt, TGT_SCL_BIT, TGT_SDA_BIT, TGT_I2C_MASK, "target")
        if tp_scl:
            target_scl_low_edges += 1

        if update_order == "simultaneous":
            scl = 0 if (cp_scl or tp_scl) else 1
            sda = 0 if (cp_sda or tp_sda) else 1
            ctl.step(0, (scl << CTL_SCL_BIT) | (sda << CTL_SDA_BIT))
            tgt.step(0, (scl << TGT_SCL_BIT) | (sda << TGT_SDA_BIT))
        elif update_order == "ctl_first":
            scl0 = 0 if (cp_scl or tp_scl) else 1
            sda0 = 0 if (cp_sda or tp_sda) else 1
            ctl.step(0, (scl0 << CTL_SCL_BIT) | (sda0 << CTL_SDA_BIT))
            cp_scl2, cp_sda2 = _pulls(ctl, CTL_SCL_BIT, CTL_SDA_BIT, CTL_I2C_MASK, "controller")
            scl1 = 0 if (cp_scl2 or tp_scl) else 1
            sda1 = 0 if (cp_sda2 or tp_sda) else 1
            tgt.step(0, (scl1 << TGT_SCL_BIT) | (sda1 << TGT_SDA_BIT))
        else:  # tgt_first
            scl0 = 0 if (cp_scl or tp_scl) else 1
            sda0 = 0 if (cp_sda or tp_sda) else 1
            tgt.step(0, (scl0 << TGT_SCL_BIT) | (sda0 << TGT_SDA_BIT))
            tp_scl2, tp_sda2 = _pulls(tgt, TGT_SCL_BIT, TGT_SDA_BIT, TGT_I2C_MASK, "target")
            scl1 = 0 if (cp_scl or tp_scl2) else 1
            sda1 = 0 if (cp_sda or tp_sda2) else 1
            ctl.step(0, (scl1 << CTL_SCL_BIT) | (sda1 << CTL_SDA_BIT))

        cp_after, cp_sda_after = _pulls(ctl, CTL_SCL_BIT, CTL_SDA_BIT, CTL_I2C_MASK, "controller")
        tp_after, tp_sda_after = _pulls(tgt, TGT_SCL_BIT, TGT_SDA_BIT, TGT_I2C_MASK, "target")
        scl_after = 0 if (cp_after or tp_after) else 1
        sda_after = 0 if (cp_sda_after or tp_sda_after) else 1
        scl_sig.add(t_ns, scl_after)
        sda_sig.add(t_ns, sda_after)

        if prev_cp_scl and not cp_after and scl_after == 0:
            wait_start_ns = t_ns
        elif wait_start_ns is not None and scl_after == 1:
            stretch_wait_ns = max(stretch_wait_ns, t_ns - wait_start_ns)
            wait_start_ns = None
        elif wait_start_ns is not None and cp_after:
            # Non-polling controller re-pulled SCL before target released it.
            stretch_wait_ns = max(stretch_wait_ns, t_ns - wait_start_ns)
            wait_start_ns = None
        prev_cp_scl = cp_after

        if ctl.halted:
            break

    report: Optional[i2c.I2cReport] = None
    decode_error: Optional[str] = None
    try:
        report = i2c.check_transfer(scl_sig, sda_sig, fast_mode=(mode == "fast"))
    except ValueError as exc:
        decode_error = str(exc)

    return TwoChipResult(
        mode=mode,
        poll=poll,
        payload=payload,
        address=address,
        update_order=update_order,
        halted=ctl.halted,
        steps=steps,
        uo_out=ctl.row.uo_out,
        target_register=tgt.pm_addr,
        target_scl_low_edges=target_scl_low_edges,
        stretch_wait_ns=round(stretch_wait_ns, 3),
        report=report,
        decode_error=decode_error,
    )


def cosim_two_chip_async(
    mode: str,
    *,
    poll: bool = True,
    payload: int = DEFAULT_PAYLOAD,
    address: int = TARGET_ADDRESS,
    phase_ns: float = 5.0,
    target_ppm: float = 0.0,
    max_time_ns: float = 900_000.0,
) -> TwoChipResult:
    """Continuous-time two-chip ISA co-simulation with independent clock phase
    (`phase_ns`) and target clock period offset (`target_ppm`)."""
    ctl = isa.Machine(controller_words(mode, poll=poll, payload=payload, address=address))
    tgt = isa.Machine(target_words())
    ctl_period = CLK_PERIOD_NS
    tgt_period = CLK_PERIOD_NS * (1.0 + target_ppm * 1e-6)

    next_ctl = 4 * ctl_period + ctl_period  # target gets 4 edges of startup idle first
    next_tgt = phase_ns + tgt_period

    scl_sig, sda_sig = Signal(1, "scl"), Signal(1, "sda")
    cp_scl = cp_sda = tp_scl = tp_sda = False
    target_scl_low_edges = 0
    stretch_wait_ns = 0.0
    wait_start_ns: Optional[float] = None
    steps = 0

    while not ctl.halted and min(next_ctl, next_tgt) <= max_time_ns:
        t = min(next_ctl, next_tgt)
        do_ctl = abs(next_ctl - t) < 1e-9
        do_tgt = abs(next_tgt - t) < 1e-9
        scl_pre = 0 if (cp_scl or tp_scl) else 1
        sda_pre = 0 if (cp_sda or tp_sda) else 1

        prev_cp_scl = cp_scl
        if do_ctl:
            steps += 1
            ctl.step(0, (scl_pre << CTL_SCL_BIT) | (sda_pre << CTL_SDA_BIT))
            next_ctl += ctl_period
        if do_tgt:
            if tp_scl:
                target_scl_low_edges += 1
            tgt.step(0, (scl_pre << TGT_SCL_BIT) | (sda_pre << TGT_SDA_BIT))
            next_tgt += tgt_period

        cp_scl, cp_sda = _pulls(ctl, CTL_SCL_BIT, CTL_SDA_BIT, CTL_I2C_MASK, "controller")
        tp_scl, tp_sda = _pulls(tgt, TGT_SCL_BIT, TGT_SDA_BIT, TGT_I2C_MASK, "target")
        scl_now = 0 if (cp_scl or tp_scl) else 1
        sda_now = 0 if (cp_sda or tp_sda) else 1
        t_round = round(t, 6)
        scl_sig.add(t_round, scl_now)
        sda_sig.add(t_round, sda_now)

        if prev_cp_scl and not cp_scl and scl_now == 0:
            wait_start_ns = t_round
        elif wait_start_ns is not None and (scl_now == 1 or cp_scl):
            stretch_wait_ns = max(stretch_wait_ns, t_round - wait_start_ns)
            wait_start_ns = None

    report: Optional[i2c.I2cReport] = None
    decode_error: Optional[str] = None
    try:
        report = i2c.check_transfer(scl_sig, sda_sig, fast_mode=(mode == "fast"))
    except ValueError as exc:
        decode_error = str(exc)

    return TwoChipResult(
        mode=mode,
        poll=poll,
        payload=payload,
        address=address,
        update_order=f"async(phase={phase_ns}ns,ppm={target_ppm})",
        halted=ctl.halted,
        steps=steps,
        uo_out=ctl.row.uo_out,
        target_register=tgt.pm_addr,
        target_scl_low_edges=target_scl_low_edges,
        stretch_wait_ns=round(stretch_wait_ns, 3),
        report=report,
        decode_error=decode_error,
    )


def cosim_write_only_controller(mode: str, *, max_steps: int = 25_000) -> TwoChipResult:
    """Co-simulate the write-only controller image (`i2c_fast.hex` / `i2c_std.hex`,
    which branches on the address ACK at `BNZ stop_from_addr`) against `i2c_target.hex`."""
    if mode not in ("fast", "std"):
        raise ValueError(f"mode must be 'fast' or 'std', got {mode!r}")
    ctl_words = parse_hex_image(REPO_ROOT / "firmware" / "build" / f"i2c_{mode}.hex")
    ctl = isa.Machine(ctl_words)
    tgt = isa.Machine(target_words())
    for _ in range(4):
        tgt.step(0, (1 << TGT_SCL_BIT) | (1 << TGT_SDA_BIT))

    scl_sig, sda_sig = Signal(1, "scl"), Signal(1, "sda")
    steps = 0
    for step in range(1, max_steps + 1):
        steps = step
        t_ns = step * CLK_PERIOD_NS
        cp_scl, cp_sda = _pulls(ctl, CTL_SCL_BIT, CTL_SDA_BIT, CTL_I2C_MASK, "controller")
        tp_scl, tp_sda = _pulls(tgt, TGT_SCL_BIT, TGT_SDA_BIT, TGT_I2C_MASK, "target")
        scl = 0 if (cp_scl or tp_scl) else 1
        sda = 0 if (cp_sda or tp_sda) else 1
        ctl.step(0, (scl << CTL_SCL_BIT) | (sda << CTL_SDA_BIT))
        tgt.step(0, (scl << TGT_SCL_BIT) | (sda << TGT_SDA_BIT))
        cp_after, cp_sda_after = _pulls(ctl, CTL_SCL_BIT, CTL_SDA_BIT, CTL_I2C_MASK, "controller")
        tp_after, tp_sda_after = _pulls(tgt, TGT_SCL_BIT, TGT_SDA_BIT, TGT_I2C_MASK, "target")
        scl_sig.add(t_ns, 0 if (cp_after or tp_after) else 1)
        sda_sig.add(t_ns, 0 if (cp_sda_after or tp_sda_after) else 1)
        if ctl.halted:
            break

    report = i2c.check_transfer(scl_sig, sda_sig, fast_mode=(mode == "fast"))
    return TwoChipResult(
        mode=mode,
        poll=False,
        payload=DEFAULT_PAYLOAD,
        address=TARGET_ADDRESS,
        update_order="simultaneous",
        halted=ctl.halted,
        steps=steps,
        uo_out=ctl.row.uo_out,
        target_register=tgt.pm_addr,
        target_scl_low_edges=0,
        stretch_wait_ns=0.0,
        report=report,
        decode_error=None,
    )


def _jittered_holds(gen, rng: random.Random):
    """Wrap `i2c_controller.run(...)` with seeded `[1.0, 1.35]x` phase jitter so
    every UM10204 Table 10 hold remains legal while edge phases vary across the
    target's 4- and 5-cycle poll loops."""
    sample = None
    try:
        hold = next(gen)
        while True:
            if hold.min_ns > 0.0:
                hold = Hold(
                    scl=hold.scl,
                    sda=hold.sda,
                    min_ns=round(hold.min_ns * rng.uniform(1.0, 1.35), 3),
                    until=hold.until,
                    timeout_ns=hold.timeout_ns,
                    tag=hold.tag,
                )
            sample = yield hold
            hold = gen.send(sample)
    except StopIteration as stop:
        return stop.value


def cosim_reactive_jittered(
    *,
    fast_mode: bool,
    update_order: str = "controller_first",
    seed: int = 986,
    max_cycles: int = 400_000,
) -> dict:
    """Co-simulate `i2c_target.hex` on `isa.Machine` against `i2c_controller.py`
    with seeded legal timing jitter and selectable clock-update order (the
    committed version of #876's scratch debug harness)."""
    if update_order not in ("controller_first", "target_first"):
        raise ValueError(f"invalid update_order {update_order!r}")
    transfers = [
        Transfer(TARGET_ADDRESS, write=(0x5A,), read=1, sr=True),
        Transfer(FOREIGN_ADDRESS, write=(0x11,)),
        Transfer(TARGET_ADDRESS, write=(0xB4,)),
        Transfer(TARGET_ADDRESS, read=1),
    ]
    expected = [
        (0x50, 0, [0x5A, 0xA1, 0xA5], [True, True, True, False], 0),
        (0x23, 0, [0x11], [False, False], 0),
        (0x50, 0, [0xB4], [True, True], 0),
        (0x50, 1, [0x4B], [True, False], 1),
    ]
    rng = random.Random(seed)
    drv = ControllerDriver(_jittered_holds(run_reactive(transfers, fast_mode=fast_mode), rng))
    tgt = isa.Machine(target_words())
    scl_sig, sda_sig = Signal(1, "scl"), Signal(1, "sda")
    ctl_scl, ctl_sda = 1, 1
    idle = 0

    for step in range(1, max_cycles + 1):
        t_ns = step * CLK_PERIOD_NS
        tp_scl, tp_sda = _pulls(tgt, TGT_SCL_BIT, TGT_SDA_BIT, TGT_I2C_MASK, "target")
        scl = 0 if (ctl_scl == 0 or tp_scl) else 1
        sda = 0 if (ctl_sda == 0 or tp_sda) else 1

        if update_order == "controller_first":
            ctl_scl, ctl_sda = drv.tick(t_ns, scl, sda)
            scl2 = 0 if (ctl_scl == 0 or tp_scl) else 1
            sda2 = 0 if (ctl_sda == 0 or tp_sda) else 1
            tgt.step(0, (scl2 << TGT_SCL_BIT) | (sda2 << TGT_SDA_BIT))
        else:
            tgt.step(0, (scl << TGT_SCL_BIT) | (sda << TGT_SDA_BIT))
            tp_scl2, tp_sda2 = _pulls(tgt, TGT_SCL_BIT, TGT_SDA_BIT, TGT_I2C_MASK, "target")
            scl2 = 0 if (ctl_scl == 0 or tp_scl2) else 1
            sda2 = 0 if (ctl_sda == 0 or tp_sda2) else 1
            ctl_scl, ctl_sda = drv.tick(t_ns, scl2, sda2)

        tp_after, tp_sda_after = _pulls(tgt, TGT_SCL_BIT, TGT_SDA_BIT, TGT_I2C_MASK, "target")
        scl_after = 0 if (ctl_scl == 0 or tp_after) else 1
        sda_after = 0 if (ctl_sda == 0 or tp_sda_after) else 1
        scl_sig.add(t_ns, scl_after)
        sda_sig.add(t_ns, sda_after)
        if drv.done and (scl_after, sda_after) == (1, 1):
            idle += 1
            if idle > 50:
                break

    if not drv.done or drv.report is None:
        return {"ok": False, "reason": "controller timed out"}

    reports = [
        i2c.check_transfer(scl_sig, sda_sig, t0=t0, t1=t1, fast_mode=fast_mode)
        for t0, t1 in drv.report.windows
    ]
    ok = len(reports) == len(expected) and not drv.report.timeouts
    stretched_transfers = 0
    for r, want in zip(reports, expected):
        got = (r.address, r.read_bit, r.data_bytes, r.acks, r.stretched_clocks)
        if not r.ok or got != want:
            ok = False
        if r.stretched_clocks > 0:
            stretched_transfers += 1

    return {
        "ok": ok,
        "fast_mode": fast_mode,
        "update_order": update_order,
        "transfers_checked": len(reports),
        "stretched_transfers": stretched_transfers,
        "read_bytes": drv.report.read_bytes,
    }


def _target_without_post_scl_recheck() -> list[int]:
    """Assemble `i2c_target.asm` without its 3rd `IN` post-fall SCL re-check,
    reproducing the pre-debug simultaneous `(SCL fall, SDA change)` race."""
    text = TARGET_ASM.read_text(encoding="utf-8")
    for lbl in ("addr_fell", "addr_fell1", "rx_fell", "rx_fell1"):
        block = (
            "        IN    R2, UIO_IN      ; ... and SCL still high just after\n"
            "        SHF   R2, LEFT\n"
            "        AND   R2, R3          ; Z when SCL is low\n"
            f"        BZ    {lbl}          ; a data change after the fall\n"
        )
        if block not in text:
            raise AssertionError(f"missing post-fall re-check block for {lbl}")
        text = text.replace(block, "")
    return asm.assemble_text(text, source_name="<i2c_target_no_post_recheck>").words


def diagnose_first_attempt() -> dict:
    """Exercise three candidate causes of #876's first-attempt symptom
    ('target address ACK reaches the controller copy, data phase fails to decode')."""
    # 1. Pre-fix target without the post-fall SCL re-check on simultaneous
    #    controller OUT (SCL 1->0 + SDA bit transition on the same edge).
    pre = cosim_two_chip(
        "fast",
        poll=True,
        payload=DEFAULT_PAYLOAD,
        target_headstart_cycles=2,
        tgt_image=_target_without_post_scl_recheck(),
    )

    # 2. Sticky / latched UioPads external SDA driver on a Python two-pad bridge:
    #    address 0xA0 succeeds (target silent during clocks 1..8), target's 9th-clock
    #    ACK reaches controller (i2c_fast takes the 2,965-cycle data path instead of
    #    the ~1,550-cycle NACK exit), then sticky SDA=0 blocks the data phase & STOP.
    ctl_fast = isa.Machine(parse_hex_image(REPO_ROOT / "firmware" / "build" / "i2c_fast.hex"))
    tgt = isa.Machine(target_words())
    scl_sig, sda_sig = Signal(1, "scl"), Signal(1, "sda")
    sticky_sda = False
    sticky_steps = 0
    for step in range(1, 10_000):
        sticky_steps = step
        t_ns = step * CLK_PERIOD_NS
        cp_scl, cp_sda = _pulls(ctl_fast, CTL_SCL_BIT, CTL_SDA_BIT, CTL_I2C_MASK, "controller")
        tp_scl, tp_sda = _pulls(tgt, TGT_SCL_BIT, TGT_SDA_BIT, TGT_I2C_MASK, "target")
        if tp_sda:
            sticky_sda = True
        scl = 0 if (cp_scl or tp_scl) else 1
        sda = 0 if (cp_sda or sticky_sda) else 1
        scl_sig.add(t_ns, scl)
        sda_sig.add(t_ns, sda)
        ctl_fast.step(0, (scl << CTL_SCL_BIT) | (sda << CTL_SDA_BIT))
        tgt.step(0, (scl << TGT_SCL_BIT) | (sda << TGT_SDA_BIT))
        if ctl_fast.halted:
            break
    sticky_err: Optional[str] = None
    try:
        i2c.check_transfer(scl_sig, sda_sig, fast_mode=True)
    except ValueError as exc:
        sticky_err = str(exc)

    # 3. Sequential load_program(controller) before load_program(target):
    #    target's 2,940-cycle serial load overlaps Standard-mode's write phase,
    #    so target misses 0xA0 + 0x5A, catches Sr, ACKs 0xA1, and returns ~0x00 = 0xFF.
    ctl_std = isa.Machine(controller_words("std", poll=True, payload=DEFAULT_PAYLOAD))
    tgt_late = isa.Machine(target_words())
    scl_late, sda_late = Signal(1, "scl"), Signal(1, "sda")
    tgt_load_cycles = 10 + 1 + len(target_words()) * 16 + 1  # 2,940 cycles
    for step in range(1, 25_000):
        t_ns = step * CLK_PERIOD_NS
        cp_scl, cp_sda = _pulls(ctl_std, CTL_SCL_BIT, CTL_SDA_BIT, CTL_I2C_MASK, "controller")
        if step > tgt_load_cycles:
            tp_scl, tp_sda = _pulls(tgt_late, TGT_SCL_BIT, TGT_SDA_BIT, TGT_I2C_MASK, "target")
        else:
            tp_scl = tp_sda = False
        scl = 0 if (cp_scl or tp_scl) else 1
        sda = 0 if (cp_sda or tp_sda) else 1
        scl_late.add(t_ns, scl)
        sda_late.add(t_ns, sda)
        ctl_std.step(0, (scl << CTL_SCL_BIT) | (sda << CTL_SDA_BIT))
        if step > tgt_load_cycles:
            tgt_late.step(0, (scl << TGT_SCL_BIT) | (sda << TGT_SDA_BIT))
        if ctl_std.halted:
            break
    rep_late = i2c.check_transfer(scl_late, sda_late, fast_mode=False)

    return {
        "prefix_no_post_scl_recheck": {
            "acks": pre.report.acks if pre.report else None,
            "data_bytes": pre.report.data_bytes if pre.report else None,
            "uo_out": pre.uo_out,
            "target_register": pre.target_register,
        },
        "sticky_pad_bridge_sda": {
            "ack_reached_controller": sticky_steps > 2_500,  # NACK exit is ~1,550 cycles
            "steps": sticky_steps,
            "decode_error": sticky_err,
            "target_register": tgt.pm_addr,
        },
        "sequential_load_ctl_before_tgt_std": {
            "acks": rep_late.acks,
            "data_bytes": rep_late.data_bytes,
            "uo_out": ctl_std.row.uo_out,
            "target_register": tgt_late.pm_addr,
        },
    }


def _completed_exchange(res: TwoChipResult) -> bool:
    """Grade a write followed by a repeated-START complement read on the wire."""
    report = res.report
    expected_read = res.payload ^ 0xFF
    stretched = bool(res.payload & 0x80)
    return (
        res.halted and report is not None and report.ok
        and report.address == res.address and report.read_bit == 0
        and report.data_bytes == [res.payload, (res.address << 1) | 1, expected_read]
        and report.acks == [True, True, True, False]
        and report.stretched_clocks == int(stretched)
        and res.target_register == res.payload and res.uo_out == expected_read
    )


def run_suite() -> dict:
    """Execute the full ISA co-simulation matrix and return a JSON-serializable summary."""
    two_chip_rows = []
    all_passed = True

    for mode in ("fast", "std"):
        for order in ("simultaneous", "ctl_first", "tgt_first"):
            for payload in (DEFAULT_PAYLOAD, CONVERT_PAYLOAD):
                res = cosim_two_chip(mode, poll=True, payload=payload, update_order=order)
                ok = _completed_exchange(res)
                all_passed = all_passed and ok
                two_chip_rows.append({
                    "mode": mode,
                    "order": order,
                    "payload": f"0x{payload:02X}",
                    "uo_out": f"0x{res.uo_out:02X}",
                    "stretched_clocks": res.report.stretched_clocks if res.report else None,
                    "stretch_wait_ns": res.stretch_wait_ns,
                    "ok": ok,
                })

        control = cosim_two_chip(mode, poll=False, payload=DEFAULT_PAYLOAD)
        control_ok = _completed_exchange(control) and control.target_scl_low_edges == 0
        neg = cosim_two_chip(mode, poll=False, payload=CONVERT_PAYLOAD)
        wire_failed = (
            neg.report is None or not neg.report.ok or neg.report.data_bytes != [0xDA, 0xA1, 0x25]
        )
        neg_failed_as_expected = (
            control_ok and neg.halted and neg.target_register == CONVERT_PAYLOAD
            and neg.target_scl_low_edges >= 513 and neg.uo_out != 0x25 and wire_failed
        )
        all_passed = all_passed and neg_failed_as_expected
        two_chip_rows.append({
            "mode": mode,
            "order": "negative_non_polling_sr",
            "payload": f"0x{CONVERT_PAYLOAD:02X}",
            "uo_out": f"0x{neg.uo_out:02X}",
            "unstretched_control_ok": control_ok,
            "target_scl_low_cycles": neg.target_scl_low_edges,
            "decode_error": neg.decode_error,
            "failed_as_expected": neg_failed_as_expected,
        })

    jitter_rows = []
    for fast_mode in (True, False):
        for order in ("controller_first", "target_first"):
            jr = cosim_reactive_jittered(fast_mode=fast_mode, update_order=order)
            all_passed = all_passed and jr["ok"]
            jitter_rows.append(jr)

    diagnostics = diagnose_first_attempt()
    return {
        "all_passed": all_passed,
        "two_chip": two_chip_rows,
        "reactive_jittered": jitter_rows,
        "first_attempt_diagnostics": diagnostics,
    }


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true", help="emit machine-readable JSON summary")
    args = ap.parse_args(argv)

    summary = run_suite()
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        for row in summary["two_chip"]:
            print("TWO_CHIP", json.dumps(row))
        for row in summary["reactive_jittered"]:
            print("JITTERED", json.dumps(row))
        print("DIAGNOSTICS", json.dumps(summary["first_attempt_diagnostics"]))
        print("OVERALL:", "PASS" if summary["all_passed"] else "FAIL")
    return 0 if summary["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
