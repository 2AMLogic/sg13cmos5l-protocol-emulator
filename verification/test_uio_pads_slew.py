#!/usr/bin/env python3
"""Simulator-free unit tests for SPICE-calibrated finite pull-up rise/fall slew
in `verification/uio_pads.py` and closed-loop I2C waveform grading (#304).

Verifies:
  1. 100% zero-delay backward compatibility when `rise_time_ns=0.0` and
     `fall_time_ns=0.0` (default), plus strict parameter validation.
  2. Exact open-drain release (`0 -> 1` via pull-up) `rise_time_ns` delay and
     active pull-low (`1 -> 0`) `fall_time_ns` delay on `UioPads` / `i2c_board`.
  3. Cross-pin independence (toggling another `uio` pin does not reset or shift
     an in-flight slew transition) and inertial rejection of glitches shorter
     than `rise_time_ns` / `fall_time_ns`.
  4. Immediate settled-value contention detection (`PadContention`) unaffected
     by output line slew delay.
  5. Closed-loop execution of the committed I2C firmware (`i2c_fast_sr_poll.asm`,
     `i2c_fast_sr.asm`, `i2c_std.asm`) on the independent ISS
     (`verification/reference_models/isa.py`) + `UioPads` parameterized with the
     actual `ngspice` `slow`-corner (`1.08 V / 3.00 V, 125 C`) `t_r` / `t_f`
     values from `docs/data/spice_pad_audit.json`, graded directly by
     `verification/reference_models/i2c.check_transfer(...)` -- including
     must-fail negative controls for out-of-envelope RC loads and unpolled
     30-cycle `t_SU;STA` sensitivity!

Standard library only (does not import cocotb); wired into `scripts/lint-manifest.txt`.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys

VERIF_DIR = Path(__file__).resolve().parent
REPO_ROOT = VERIF_DIR.parent
sys.path.insert(0, str(VERIF_DIR))
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))

import asm  # noqa: E402
from reference_models import i2c, isa  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402
import uio_pads  # noqa: E402
from uio_pads import PadContention, UioPads, assert_i2c_open_drain, i2c_board  # noqa: E402

AUDIT_JSON = REPO_ROOT / "docs" / "data" / "spice_pad_audit.json"
CLK_NS = 20.0
SCL_BIT = 2
SDA_BIT = 3


def _load_slow_corner_grid() -> dict[tuple[int, int], dict]:
    doc = json.loads(AUDIT_JSON.read_text(encoding="utf-8"))
    rows = doc["suites"]["open_drain_i2c_1wire"]["measurements"]
    return {
        (r["r_pu_ohm"], r["c_bus_pf"]): r
        for r in rows
        if r["corner"] == "slow"
    }


def _transitions_to_signal(pads: UioPads, pin: int, name: str) -> Signal:
    hist = pads.transitions[pin]
    assert hist, f"no recorded history on pin {pin}"
    t0, init_lvl = hist[0]
    assert init_lvl in ("0", "1"), f"non-logic initial level {init_lvl!r}"
    sig = Signal(int(init_lvl), name=name)
    for t_ns, lvl in hist[1:]:
        if lvl in ("0", "1"):
            sig.add(t_ns, int(lvl))
    return sig


def test_zero_delay_default_and_validation() -> None:
    pads = i2c_board(None, scl=SCL_BIT, sda=SDA_BIT)
    assert pads.rise_time_ns == [0.0] * 8
    assert pads.fall_time_ns == [0.0] * 8
    assert pads._has_slew is False

    pads.start_headless(0.0, uio_oe=0x00, uio_out=0x00)
    assert pads.level(SCL_BIT) == 1 and pads.level(SDA_BIT) == 1
    # Instant pull-low and instant release at zero delay
    pads.update_design(100.0, uio_oe=(1 << SCL_BIT), uio_out=0x00)
    assert pads.level(SCL_BIT) == 0
    pads.update_design(200.0, uio_oe=0x00, uio_out=0x00)
    assert pads.level(SCL_BIT) == 1

    for bad_kwargs in (
        {"rise_time_ns": -1.0},
        {"fall_time_ns": -0.01},
        {"rise_time_ns": math.nan},
        {"fall_time_ns": math.inf},
        {"rise_time_ns": True},
        {"rise_time_ns": {8: 10.0}},
        {"fall_time_ns": {0: -5.0}},
    ):
        try:
            UioPads(None, pulls={0: "up"}, **bad_kwargs)
        except ValueError:
            continue
        raise AssertionError(f"UioPads(**{bad_kwargs}) did not raise ValueError")


def test_finite_rise_fall_delays_cross_pin_and_inertial_glitch_rejection() -> None:
    pads = i2c_board(
        None,
        scl=SCL_BIT,
        sda=SDA_BIT,
        rise_time_ns=180.5,
        fall_time_ns=6.25,
    )
    assert pads._has_slew is True
    assert pads.rise_time_ns[SCL_BIT] == 180.5 and pads.rise_time_ns[0] == 0.0
    assert pads.fall_time_ns[SDA_BIT] == 6.25 and pads.fall_time_ns[0] == 0.0

    pads.start_headless(0.0, uio_oe=0x00, uio_out=0x00)
    assert pads.level(SCL_BIT) == 1 and pads.level(SDA_BIT) == 1

    # 1. Active pull-low on SCL at t = 100 ns -> crosses V_IL at 106.25 ns
    pads.update_design(100.0, uio_oe=(1 << SCL_BIT), uio_out=0x00)
    assert pads.level(SCL_BIT) == 1
    pads.advance_to(106.24)
    assert pads.level(SCL_BIT) == 1
    pads.advance_to(106.25)
    assert pads.level(SCL_BIT) == 0

    # 2. Open-drain release on SCL at t = 500 ns -> due at 680.5 ns;
    #    toggling SDA at t = 550 ns must NOT shift SCL's 680.5 ns deadline!
    pads.update_design(500.0, uio_oe=0x00, uio_out=0x00)
    assert pads.level(SCL_BIT) == 0
    pads.update_design(550.0, uio_oe=(1 << SDA_BIT), uio_out=0x00)
    pads.advance_to(556.25)
    assert pads.level(SDA_BIT) == 0 and pads.level(SCL_BIT) == 0
    pads.advance_to(680.49)
    assert pads.level(SCL_BIT) == 0
    pads.advance_to(680.50)
    assert pads.level(SCL_BIT) == 1

    # 3. Inertial glitch rejection: SDA is 0; release at t = 700 ns (would rise
    #    at 880.5 ns), but pull low again at t = 820 ns (< 880.5 ns): SDA must
    #    never visit '1'!
    pads.update_design(700.0, uio_oe=0x00, uio_out=0x00)
    pads.advance_to(819.0)
    assert pads.level(SDA_BIT) == 0
    pads.update_design(820.0, uio_oe=(1 << SDA_BIT), uio_out=0x00)
    pads.advance_to(1000.0)
    assert pads.level(SDA_BIT) == 0
    sda_levels_after_560 = [lvl for t, lvl in pads.transitions[SDA_BIT] if t > 560.0]
    assert "1" not in sda_levels_after_560, pads.transitions[SDA_BIT]


def test_settled_value_contention_is_immediate_under_slew() -> None:
    pads = UioPads(
        None,
        pulls={0: "up"},
        tie={1: 0},
        rise_time_ns=200.0,
        fall_time_ns=15.0,
    )
    pads.start_headless(0.0, uio_oe=0x00, uio_out=0x00)
    # Design drives pin 1 HIGH against external tie-low: immediate contention!
    pads.update_design(40.0, uio_oe=0x02, uio_out=0x02)
    assert pads.line(1) == "x"
    assert len(pads.contention) == 1
    assert pads.contention[0].t_ns == 40.0
    try:
        pads.assert_no_contention()
    except PadContention:
        pass
    else:
        raise AssertionError("expected PadContention on push-pull fight")


def _encode_70_55_controller_transfer(
    rise_ns: float,
    fall_ns: float,
    *,
    address: int = 0x50,
    payload: int = 0x5A,
) -> tuple[UioPads, i2c.I2cReport]:
    """Drive a 70/55 cycle (1400/1100 ns at 50 MHz) open-drain I2C Fast-Mode
    write transfer through `UioPads` with finite `rise_ns` / `fall_ns` and
    grade the resolved bus lines through `i2c.check_transfer`."""
    pads = i2c_board(
        None,
        scl=SCL_BIT,
        sda=SDA_BIT,
        rise_time_ns=rise_ns,
        fall_time_ns=fall_ns,
    )
    scl_m = 1 << SCL_BIT
    sda_m = 1 << SDA_BIT
    pads.start_headless(0.0, uio_oe=0x00, uio_out=0x00)

    t = 1000.0
    # START: pull SDA low while SCL high, hold 65 cycles = 1300 ns
    pads.update_design(t, uio_oe=sda_m, uio_out=0x00)
    t += 65 * CLK_NS

    periph_ack_active = False

    def send_byte(byte_val: int, periph_ack: bool) -> None:
        nonlocal t, periph_ack_active
        for bit_idx in range(8):
            bit = (byte_val >> (7 - bit_idx)) & 1
            oe = scl_m | (0 if bit else sda_m)
            prev_sda_low = (
                sda_m if pads._headless_oe[7 - SDA_BIT] == "1" else 0
            )
            pads.update_design(t, uio_oe=scl_m | prev_sda_low, uio_out=0x00)
            pads.advance_to(t + 100.0)
            if periph_ack_active:
                pads.release(SDA_BIT)
                periph_ack_active = False
            pads.update_design(t + 100.0, uio_oe=oe, uio_out=0x00)
            t += 70 * CLK_NS
            # Release SCL for 55 cycles = 1100 ns
            pads.update_design(t, uio_oe=(0 if bit else sda_m), uio_out=0x00)
            t += 55 * CLK_NS

        # 9th clock (ACK slot): controller releases SDA; peripheral pulls SDA low if ACK
        prev_sda_low = sda_m if pads._headless_oe[7 - SDA_BIT] == "1" else 0
        pads.update_design(t, uio_oe=scl_m | prev_sda_low, uio_out=0x00)
        pads.update_design(t + 100.0, uio_oe=scl_m, uio_out=0x00)
        if periph_ack:
            pads.pull_low(SDA_BIT)
            periph_ack_active = True
        else:
            pads.release(SDA_BIT)
            periph_ack_active = False
        t += 70 * CLK_NS
        pads.update_design(t, uio_oe=0x00, uio_out=0x00)
        t += 55 * CLK_NS

    send_byte((address << 1) | 0, periph_ack=True)
    send_byte(payload, periph_ack=True)

    # STOP: pull SCL low after 2nd ACK, peripheral releases SDA 100 ns later,
    # controller pulls SDA low at +120 ns, raises SCL after 70 cycles, holds
    # 60 cycles = 1200 ns, then releases SDA.
    pads.update_design(t, uio_oe=scl_m, uio_out=0x00)
    pads.advance_to(t + 100.0)
    if periph_ack_active:
        pads.release(SDA_BIT)
        periph_ack_active = False
    pads.update_design(t + 120.0, uio_oe=scl_m | sda_m, uio_out=0x00)
    t += 70 * CLK_NS
    pads.update_design(t, uio_oe=sda_m, uio_out=0x00)
    t += 60 * CLK_NS
    pads.update_design(t, uio_oe=0x00, uio_out=0x00)
    pads.advance_to(t + 3000.0)

    scl_sig = _transitions_to_signal(pads, SCL_BIT, "scl")
    sda_sig = _transitions_to_signal(pads, SDA_BIT, "sda")
    rep = i2c.check_transfer(scl_sig, sda_sig, fast_mode=True)
    return pads, rep


def _run_firmware_on_iss_with_slew(
    asm_relpath: str,
    rise_ns: float,
    fall_ns: float,
    *,
    read_byte: int | None = None,
    max_cycles: int = 80_000,
) -> tuple[UioPads, isa.Row]:
    """Assemble `asm_relpath` and execute it cycle-by-cycle on `isa.Machine`
    coupled to `i2c_board(..., rise_time_ns=rise_ns, fall_time_ns=fall_ns)`
    and a reactive open-drain I2C target at 0x50."""
    src_path = REPO_ROOT / asm_relpath
    program = asm.assemble_text(src_path.read_text(encoding="utf-8"), src_path.name)
    mach = isa.Machine(program.words)
    pads = i2c_board(
        None,
        scl=SCL_BIT,
        sda=SDA_BIT,
        rise_time_ns=rise_ns,
        fall_time_ns=fall_ns,
    )
    pads.start_headless(0.0, uio_oe=0x00, uio_out=0x00)

    # Simple reactive open-drain target tracking resolved SCL/SDA edges:
    # ACKs every 9th clock of controller TX bytes, and drives `read_byte`
    # MSB-first after Repeated-START + 0xA1 (0x50 R).
    prev_scl = 1
    prev_sda = 1
    in_frame = False
    clock_in_byte = 0
    byte_idx = 0
    rx_shift = 0
    sending_read = False
    periph_holding_sda = False

    row = mach.row
    for cyc in range(1, max_cycles + 1):
        t_ns = cyc * CLK_NS
        pads.advance_to(t_ns)
        cur_scl = pads.level(SCL_BIT)
        cur_sda = pads.level(SDA_BIT)

        # Detect START / Sr (SDA fall while SCL high) and STOP (SDA rise while SCL high)
        if prev_scl == 1 and cur_scl == 1:
            if prev_sda == 1 and cur_sda == 0:
                in_frame = True
                clock_in_byte = 0
                byte_idx = 0
                rx_shift = 0
                sending_read = False
            elif prev_sda == 0 and cur_sda == 1:
                in_frame = False
                sending_read = False
                if periph_holding_sda:
                    pads.release(SDA_BIT)
                    periph_holding_sda = False

        if in_frame and prev_scl == 0 and cur_scl == 1:
            clock_in_byte += 1
            if clock_in_byte <= 8 and not sending_read:
                rx_shift = ((rx_shift << 1) | cur_sda) & 0xFF

        if in_frame and prev_scl == 1 and cur_scl == 0:
            if clock_in_byte == 8:
                if not sending_read:
                    # End of 8th bit -> drive ACK low during 9th clock
                    pads.pull_low(SDA_BIT)
                    periph_holding_sda = True
                else:
                    # Release SDA so controller can ACK/NACK read byte
                    if periph_holding_sda:
                        pads.release(SDA_BIT)
                        periph_holding_sda = False
            elif clock_in_byte == 9:
                clock_in_byte = 0
                if not sending_read and byte_idx == 0 and rx_shift == 0xA1 and read_byte is not None:
                    sending_read = True
                byte_idx += 1
                rx_shift = 0
                if not sending_read and periph_holding_sda:
                    pads.release(SDA_BIT)
                    periph_holding_sda = False

            if sending_read and clock_in_byte < 8 and read_byte is not None:
                bit = (read_byte >> (7 - clock_in_byte)) & 1
                if bit == 0:
                    pads.pull_low(SDA_BIT)
                    periph_holding_sda = True
                else:
                    pads.release(SDA_BIT)
                    periph_holding_sda = False

        prev_scl, prev_sda = pads.level(SCL_BIT), pads.level(SDA_BIT)

        row = mach.step(ui_in=0, uio_in=pads.uio_in_int())
        # Apply DR 0020 top-level pin-mode equations (`src/tt_um_2amlogic_protocol_emulator.v`):
        #   uio_out = core_uio_out & ~uio_od
        #   uio_oe  = (uio_od & ~core_uio_out) | (~uio_od & uio_dir)
        top_uio_out = row.uio_out & (~mach.uio_od & 0xFF)
        top_uio_oe = row.uio_oe
        pads.update_design(t_ns, uio_oe=top_uio_oe, uio_out=top_uio_out)
        if row.halted:
            pads.advance_to(t_ns + 4000.0)
            break

    assert row.halted, f"{asm_relpath} did not HALT within {max_cycles} cycles"
    return pads, row


def test_ngspice_slow_corner_70_55_and_polled_firmware_pass_i2c_model() -> None:
    slow_grid = _load_slow_corner_grid()

    # 1. Every ngspice Fast-Mode-compliant (R_pu, C_bus) point passes independent
    #    UM10204 Table 10 grading on both 70/55 controller waveforms AND the actual
    #    committed `i2c_fast_sr_poll.asm` firmware running on `isa.Machine`!
    tested = 0
    for (r_pu, c_bus), pt in sorted(slow_grid.items()):
        if not pt["i2c_fast_70_55"]["um10204_fast_mode_pass"]:
            continue
        tr = pt["t_r_ns"]
        tf = pt["t_f_ns"]
        tested += 1

        pads_70, rep_70 = _encode_70_55_controller_transfer(tr, tf)
        assert rep_70.ok, f"70/55 failed at R={r_pu}, C={c_bus} (tr={tr}, tf={tf}): {rep_70}"
        assert (rep_70.address, rep_70.read_bit, rep_70.data_bytes) == (0x50, 0, [0x5A])
        assert_i2c_open_drain(pads_70, f"70/55 R={r_pu} C={c_bus}")
        expected_high = 1100.0 - (tr - tf)
        assert abs(rep_70.measurements["t_HIGH(min)"] - expected_high) < 1e-6

        pads_sr, row_sr = _run_firmware_on_iss_with_slew(
            "firmware/asm/i2c_fast_sr_poll.asm",
            tr,
            tf,
            read_byte=0xA5,
        )
        assert row_sr.uo_out == 0xA5, f"expected readback 0xA5 on uo_out, got 0x{row_sr.uo_out:02x}"
        assert_i2c_open_drain(pads_sr, f"i2c_fast_sr_poll R={r_pu} C={c_bus}")
        rep_sr = i2c.check_transfer(
            _transitions_to_signal(pads_sr, SCL_BIT, "scl"),
            _transitions_to_signal(pads_sr, SDA_BIT, "sda"),
            fast_mode=True,
        )
        assert rep_sr.ok, f"i2c_fast_sr_poll failed at R={r_pu}, C={c_bus}: {rep_sr}"

    assert tested >= 6, f"expected >= 6 passing Fast-Mode points, tested {tested}"

    # 2. Standard-Mode committed `i2c_std.asm` passes at slow-corner 4.7 kOhm, 200 pF (t_r ~ 798 ns)
    pt_std = slow_grid[(4700, 200)]
    pads_std, _ = _run_firmware_on_iss_with_slew(
        "firmware/asm/i2c_std.asm",
        pt_std["t_r_ns"],
        pt_std["t_f_ns"],
        max_cycles=120_000,
    )
    assert_i2c_open_drain(pads_std, "i2c_std 4.7k 200pF")
    rep_std = i2c.check_transfer(
        _transitions_to_signal(pads_std, SCL_BIT, "scl"),
        _transitions_to_signal(pads_std, SDA_BIT, "sda"),
        fast_mode=False,
    )
    assert rep_std.ok, f"i2c_std failed at 4.7k/200pF: {rep_std}"


def test_negative_controls_heavy_rc_and_unpolled_sr_susta() -> None:
    slow_grid = _load_slow_corner_grid()

    # Negative Control 1: Out-of-envelope 4.7 kOhm, 200 pF (t_r ~ 798 ns >> 300 ns)
    # collapses 70/55 Fast-Mode t_HIGH = 1100 - (t_r - t_f) < 600 ns -> MUST FAIL!
    heavy = slow_grid[(4700, 200)]
    _, rep_heavy = _encode_70_55_controller_transfer(heavy["t_r_ns"], heavy["t_f_ns"])
    assert not rep_heavy.ok, "NEGATIVE CONTROL FAILED: 4.7k/200pF passed Fast-Mode!"
    assert any("t_HIGH" in v for v in rep_heavy.violations), rep_heavy.violations

    # Negative Control 2: Unpolled `i2c_fast_sr.asm` paces `t_SU;STA` at 30 cycles =
    # 600 ns (exact Table 10 floor) without polling `uio_in[SCL]`, so under real
    # slow-corner 2.2 kOhm / 100 pF slew (`t_r ~ 187 ns`), `t_SU;STA` shrinks to
    # `600 - (t_r - t_f) < 600 ns` -> `check_transfer` catches `t_SU;STA` violation!
    typ_bus = slow_grid[(2200, 100)]
    pads_unpolled, _ = _run_firmware_on_iss_with_slew(
        "firmware/asm/i2c_fast_sr.asm",
        typ_bus["t_r_ns"],
        typ_bus["t_f_ns"],
        read_byte=0xA5,
    )
    rep_unpolled = i2c.check_transfer(
        _transitions_to_signal(pads_unpolled, SCL_BIT, "scl"),
        _transitions_to_signal(pads_unpolled, SDA_BIT, "sda"),
        fast_mode=True,
    )
    assert not rep_unpolled.ok, "NEGATIVE CONTROL FAILED: unpolled 30-cycle t_SU;STA passed under slew!"
    assert any("t_SU;STA" in v for v in rep_unpolled.violations), rep_unpolled.violations


def main() -> int:
    tests = [
        (name, fn)
        for name, fn in sorted(globals().items())
        if name.startswith("test_") and callable(fn)
    ]
    for name, fn in tests:
        fn()
        print(f"PASS {name}")
    print(f"PASS: {len(tests)} uio_pads finite-slew & I2C grading tests")
    return 0


if __name__ == "__main__":
    sys.exit(main())
