"""DUT-facing cocotb RTL bench for Phase 1 I2C, SPI, and WS2812 reactive bus devices (issue #884).

Runs `I2cTarget`, `SpiDevice`, and `Ws2812Strip` (`verification/bus_devices/`) with
their own independent seeded picosecond time-bases (`clock_offset_ppm` + `jitter_ns`)
directly against `tt_um_2amlogic_protocol_emulator` (`src/` + `rtl/` + vendored SRAM):

1. **`I2cTarget` vs chip I2C controller (`i2c_fast_sr_poll.hex`, `i2c_std_sr_poll.hex`,
   `i2c_fast.hex`) across both UM10204 speed grades** on silicon-true `uio_pads.i2c_board`
   (zero-delay open-drain pads, `rise_time_ns=0.0`; note per `#821` that fixed-count
   non-polling images have finite pull-up rise-time margin shortfalls tracked in `#821`,
   while these RTL runs cover zero-delay pad resolution on both speed grades'
   clock-stretch-polling images):
   - **UM10204 Fast-mode (400 kHz class: 70/55 core cycles = 1,400/1,100 ns, 125-cycle =
     2,500 ns period at the 20 ns nominal clock)** with seeded target offset `+3,500 ppm`,
     `+-15 ns` jitter, and 3 live SCL clock stretches (`{19: 3400 ns, 29: 3100 ns, 38: 2600 ns}`);
   - **UM10204 Standard-mode (100 kHz class: 258/242 core cycles = 5,160/4,840 ns,
     500-cycle = 10,000 ns period at the 20 ns nominal clock)** with seeded target offset
     `-3,500 ppm`, `+-30 ns` jitter, and 3 live SCL clock stretches
     (`{19: 14000 ns, 29: 11500 ns, 38: 9000 ns}`);
   - wrong-address refusal (`address=0x51` vs `i2c_fast.hex`'s `0x50 W`: target never ACKs,
     chip takes its NACK branch and stops immediately);
   - chip-side error reporting without helping: shortened `t_SU;STA` mutant (`timing`
     error) and non-polling `i2c_fast_sr.hex` losing clocks under target SCL stretch
     (`partial-byte` error).
2. **`SpiDevice` vs chip SPI controller (`spi_mode{0..3}.hex` and `spi_mode0_burst3.hex`)**
   on `uio_pads.spi_board`:
   - all four Motorola modes (`0..3`) across both the 4-cycle (`f_clk/4` = 80 ns) ceiling
     burst and the 10-cycle (200 ns) functional burst (chip echoes received `0x5A` on
     `uo_out[7:0]`), plus the 3-byte single-CS ceiling burst (`spi_mode0_burst3.hex`),
     with seeded peripheral clock-to-MISO offsets (`+-3,200..5,000 ppm`) and `+-2.5 ns`
     jitter, graded per CS window by `reference_models.spi.check_burst`;
   - chip-side error reporting without helping: zero-setup MOSI fixture
     (`spi_mode0_zero_setup.asm` -> `mosi-setup`) and CPOL-mismatch / 5-clock partial
     burst (`cpol-idle` and `partial-byte`, device refuses to shift MISO).
3. **`Ws2812Strip` vs chip WS2812 driver (`ws2812.hex`)** on `uo_out[7]`:
   - committed 8-pixel GRB table (2 latched frames) with seeded strip oscillator
     (`+12,000 ppm`, `+-10 ns` jitter), attached *before* `load_program` so `MODE=1`
     load-CRC transitions on `uo_out[7]` are proven ignored;
   - `Ws2812Strip` and `reference_models.ws2812.Ws2812Decoder` agree pixel-for-pixel on
     the `#864` exported trace, and both reject chip-side `short-T1H` (`640 ns`) and
     `dropped-bit` (`47-bit`) mutants while the strip refuses to latch corrupted frames.

Note on controller devices: `I2cController` and `SpiController` are exercised in
`verification/test_bus_devices_i2c_spi_ws2812.py` because `i2c_target.asm` (`#876`)
and an SPI device firmware image (`#893`) are not yet committed on `origin/main`.
"""

from __future__ import annotations

from pathlib import Path
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer

VERIFICATION_DIR = Path(__file__).resolve().parent
if str(VERIFICATION_DIR) not in sys.path:
    sys.path.insert(0, str(VERIFICATION_DIR))

from repo_root import find_repo_root  # noqa: E402

REPO_ROOT = find_repo_root(globals().get("__file__"))
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))
import asm  # noqa: E402

from classifier import traces as clf_traces  # noqa: E402
from firmware_artifacts import parse_hex_image, total_cycles  # noqa: E402
from reference_models.i2c import check_transfer  # noqa: E402
from reference_models.spi import MODES as REF_SPI_MODES, check_burst  # noqa: E402
from reference_models.ws2812 import Ws2812Decoder  # noqa: E402
from test_firmware_i2c_sr import Variant as I2cSrVariant, mutate_sr_wait  # noqa: E402
from test_firmware_ws2812 import Layout as Ws2812Layout, mutate as mutate_ws2812  # noqa: E402
from test_protocol_emulator import load_program  # noqa: E402
from uio_pads import assert_i2c_open_drain, assert_spi_push_pull  # noqa: E402

from bus_devices import (  # noqa: E402
    CocotbBusHarness,
    DeviceTimebase,
    I2cTarget,
    SessionRecorder,
    SpiDevice,
    Ws2812Strip,
)

CLK_PERIOD_NS = 20
F_CLK_HZ = 1e9 / CLK_PERIOD_NS


async def _wait_cycles(dut, n_cycles: int) -> None:
    for _ in range(n_cycles):
        await RisingEdge(dut.clk)
    await ReadOnly()
    await Timer(1, unit="ps")


def _cs_windows(cs_signal) -> list[tuple[float, float]]:
    windows: list[tuple[float, float]] = []
    fall_t: float | None = None
    for t_ns, lvl in cs_signal.transitions:
        if lvl == 0 and fall_t is None:
            fall_t = t_ns
        elif lvl == 1 and fall_t is not None:
            windows.append((fall_t, t_ns))
            fall_t = None
    return windows


@cocotb.test()
async def test_i2c_target_with_chip_controller_both_speed_grades(dut):
    """Live `I2cTarget` conversation against `i2c_fast_sr_poll.hex` (Fast-mode,
    400 kHz class, 125 cycles/clock) and `i2c_std_sr_poll.hex` (Standard-mode,
    100 kHz class, 500 cycles/clock) with seeded target oscillator offset,
    jitter, and 3 live SCL clock stretches, plus `i2c_fast.hex` NACK refusal."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    cases = [
        # (mode_name, fast_mode, period_ns, seed, ppm, jitter_ns, stretch_falls_ns)
        ("fast", True, 2500.0, 8841, 3500.0, 15.0, {19: 3400.0, 29: 3100.0, 38: 2600.0}),
        ("std", False, 10000.0, 8842, -3500.0, 30.0, {19: 14000.0, 29: 11500.0, 38: 9000.0}),
    ]

    for mode_name, fast_mode, period_ns, seed, ppm, jit_ns, stretches_ns in cases:
        variant = I2cSrVariant(mode_name, poll=True)
        words = parse_hex_image(REPO_ROOT / variant.hex)
        extra_stretch_cycles = round(sum(stretches_ns.values()) / CLK_PERIOD_NS) + 400
        run_cycles = variant.run_cycles() + extra_stretch_cycles

        rec = SessionRecorder(
            num_wires=2,
            initial_levels=(1, 1),
            trace_id=f"rtl-i2c-{mode_name}-poll-seed-{seed}",
            source="test_firmware_bus_devices_i2c_spi_ws2812",
            protocol_label="i2c",
            metadata={
                "nominal_bit_period_ns": period_ns,
                "fast_mode": fast_mode,
                "clock_offset_ppm": ppm,
                "jitter_ns": jit_ns,
                "seed": seed,
            },
        )
        harness = CocotbBusHarness(dut, recorder=rec)
        target = I2cTarget(
            DeviceTimebase(1000.0, seed=seed, clock_offset_ppm=ppm, jitter_ns=jit_ns),
            address=0x50,
            fast_mode=fast_mode,
            register_map={0x5A: 0xB4},
            stretch_falls_ns=stretches_ns,
            name=f"i2c_tgt_{mode_name}",
        )
        # Attach BEFORE load_program: uio pads must stay disabled across serial load.
        pads = harness.attach_i2c(target)
        await load_program(dut, words)
        assert pads.resets == 1 and pads.oe_seen == 0, (
            f"i2c_{mode_name}_sr_poll: uio pads enabled during serial load"
        )

        await _wait_cycles(dut, run_cycles)
        uo_val = int(dut.uo_out.value)
        assert_i2c_open_drain(pads, f"i2c_{mode_name}_sr_poll")
        end_ns = round(harness.now_ns) + 5000
        harness.stop()
        await Timer(10, unit="ps")

        assert target.protocol_errors == [], f"{mode_name}: {target.protocol_errors}"
        assert target.received_writes == [(0x50, bytes([0x5A]))], target.received_writes
        assert target.transmitted_reads == [0xB4], target.transmitted_reads
        assert uo_val == 0xB4, f"{mode_name}: chip uo_out=0x{uo_val:02x}, expected 0xB4"

        report = check_transfer(rec.signal(0), rec.signal(1), fast_mode=fast_mode)
        assert report.ok, f"{mode_name} failed check_transfer: {report}"
        assert (report.address, report.read_bit) == (0x50, 0)
        assert report.data_bytes == [0x5A, 0xA1, 0xB4], report.data_bytes
        assert report.acks == [True, True, True, False], report.acks
        assert report.stretched_clocks >= 1, report

        # Export to #864 Trace format and verify waveform view + round-trip
        clf_tr = rec.export_classifier_trace(duration_ns=end_ns, bit_time_ns=period_ns)
        restored = clf_traces.read_traces(clf_traces.set_bytes([clf_tr]))[0]
        sigs = restored.waveform().signals()
        assert check_transfer(sigs[0], sigs[1], fast_mode=fast_mode).ok
        dut._log.info(
            f"I2C RTL pass ({'Fast-mode 400kHz' if fast_mode else 'Standard-mode 100kHz'}, "
            f"i2c_{mode_name}_sr_poll.hex, seed={seed}, offset={ppm:+.0f} ppm, "
            f"jitter=+-%g ns, zero-delay pads): chip read 0x{uo_val:02x}, "
            f"stretched={report.stretched_clocks}" % jit_ns
        )

    # Wrong-address check on `i2c_fast.hex`: target at 0x51 never helps 0x50 W -> NACK branch
    fast_write_words = parse_hex_image(REPO_ROOT / "firmware" / "build" / "i2c_fast.hex")
    fast_write_cycles = total_cycles(
        (REPO_ROOT / "firmware" / "build" / "i2c_fast.cycles.txt").read_text(encoding="utf-8")
    ) + 300
    rec_nack = SessionRecorder(num_wires=2, initial_levels=(1, 1), protocol_label="i2c")
    harness_nack = CocotbBusHarness(dut, recorder=rec_nack)
    other_tgt = I2cTarget(
        DeviceTimebase(1000.0, seed=8843, clock_offset_ppm=2000.0, jitter_ns=10.0),
        address=0x51,
        fast_mode=True,
    )
    pads_nack = harness_nack.attach_i2c(other_tgt)
    await load_program(dut, fast_write_words)
    await _wait_cycles(dut, fast_write_cycles)
    assert_i2c_open_drain(pads_nack, "i2c_fast_addr_nack")
    harness_nack.stop()
    await Timer(10, unit="ps")

    rep_nack = check_transfer(rec_nack.signal(0), rec_nack.signal(1), fast_mode=True)
    assert rep_nack.ok and rep_nack.data_bytes == [] and rep_nack.acks == [False], rep_nack
    assert other_tgt.received_writes == []


@cocotb.test()
async def test_i2c_target_reports_chip_protocol_errors_without_helping(dut):
    """`I2cTarget` detects and reports chip-side I2C protocol violations:
    1. Shortened `t_SU;STA` firmware mutant (`timing` error).
    2. Non-polling `i2c_fast_sr.hex` ignoring target SCL stretch (`partial-byte` error)."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    # 1. Shortened t_SU;STA mutant of i2c_fast_sr_poll.asm
    fast_poll = I2cSrVariant("fast", poll=True)
    src_text = (REPO_ROOT / fast_poll.src).read_text(encoding="utf-8")
    mutant_prog = asm.assemble_text(mutate_sr_wait(src_text, fast_poll.SUSTA // 2), "susta_short")
    harness1 = CocotbBusHarness(dut)
    tgt1 = I2cTarget(
        DeviceTimebase(1000.0, seed=8844),
        address=0x50,
        fast_mode=True,
        register_map={0x5A: 0xB4},
    )
    harness1.attach_i2c(tgt1)
    await load_program(dut, mutant_prog.words)
    await _wait_cycles(dut, fast_poll.run_cycles())
    harness1.stop()
    await Timer(10, unit="ps")

    assert any(
        e.kind == "timing" and "t_SU;STA" in e.detail for e in tgt1.protocol_errors
    ), f"expected t_SU;STA timing error, got {tgt1.protocol_errors}"

    # 2. Non-polling i2c_fast_sr.hex run against clock-stretching I2cTarget
    fast_exact = I2cSrVariant("fast", poll=False)
    harness2 = CocotbBusHarness(dut)
    tgt2 = I2cTarget(
        DeviceTimebase(1000.0, seed=8845),
        address=0x50,
        fast_mode=True,
        register_map={0x5A: 0xB4},
        stretch_falls_ns={19: 5000.0, 29: 6000.0},
    )
    harness2.attach_i2c(tgt2)
    await load_program(dut, parse_hex_image(REPO_ROOT / fast_exact.hex))
    await _wait_cycles(dut, fast_exact.run_cycles() + 800)
    uo_bad = int(dut.uo_out.value)
    harness2.stop()
    await Timer(10, unit="ps")

    assert tgt2.protocol_errors, "expected protocol error when non-polling chip ignores SCL stretch"
    assert uo_bad != 0xB4, "target must not help non-polling chip recover 0xB4 across ignored stretch"


@cocotb.test()
async def test_spi_device_all_four_modes_and_burst3_on_rtl(dut):
    """`SpiDevice` with seeded clock-to-MISO offset & jitter against all four
    committed `spi_mode{0..3}.hex` images and `spi_mode0_burst3.hex`, graded by
    `reference_models.spi.check_burst` and exported in `#864` Trace format."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    offsets_ppm = (4500.0, -4500.0, 3200.0, -3200.0)
    for mode_num in range(4):
        hex_path = REPO_ROOT / "firmware" / "build" / f"spi_mode{mode_num}.hex"
        cyc_path = REPO_ROOT / "firmware" / "build" / f"spi_mode{mode_num}.cycles.txt"
        words = parse_hex_image(hex_path)
        run_cycles = total_cycles(cyc_path.read_text(encoding="utf-8")) + 12
        ppm = offsets_ppm[mode_num]
        seed = 8850 + mode_num

        rec = SessionRecorder(
            num_wires=4,
            initial_levels=(0, 0, 0, 1),
            trace_id=f"rtl-spi-mode{mode_num}-seed-{seed}",
            source="test_firmware_bus_devices_i2c_spi_ws2812",
            protocol_label="spi",
            metadata={"nominal_bit_period_ns": 80.0, "mode": mode_num, "seed": seed},
        )
        harness = CocotbBusHarness(dut, recorder=rec)
        dev = SpiDevice(
            DeviceTimebase(80.0, seed=seed, clock_offset_ppm=ppm, jitter_ns=2.5),
            mode=mode_num,
            tx_bytes=bytes([0xC3, 0x5A]),
            miso_delay_ns=12.0,
            min_mosi_setup_ns=15.0,
            min_sclk_period_ns=80.0,
            name=f"spi_dev_m{mode_num}",
        )
        pads = harness.attach_spi(dev)
        await load_program(dut, words)
        assert pads.resets == 1 and pads.oe_seen == 0

        await _wait_cycles(dut, run_cycles)
        echoed_rx = int(dut.uo_out.value)
        assert_spi_push_pull(pads, f"spi_mode{mode_num}")
        end_ns = round(harness.now_ns) + 1000
        harness.stop()
        await Timer(10, unit="ps")

        assert dev.protocol_errors == [], f"mode {mode_num}: {dev.protocol_errors}"
        assert dev.received_bursts == [bytes([0xA5]), bytes([0x3C])], dev.received_bursts
        assert echoed_rx == 0x5A, f"mode {mode_num}: chip echoed 0x{echoed_rx:02x}, expected 0x5A"

        windows = _cs_windows(rec.signal(3))
        assert len(windows) == 2, f"mode {mode_num}: expected 2 CS windows, got {windows}"
        for idx, (exp_mosi, exp_miso) in enumerate(((0xA5, 0xC3), (0x3C, 0x5A))):
            tf, tr = windows[idx]
            rep = check_burst(
                rec.signal(0),
                rec.signal(1),
                rec.signal(2),
                rec.signal(3),
                REF_SPI_MODES[mode_num],
                F_CLK_HZ,
                t0=tf,
                t1=tr,
            )
            assert rep.ok, f"mode {mode_num} burst {idx}: {rep}"
            assert rep.mosi_bytes == [exp_mosi], rep
            assert rep.miso_bytes == [exp_miso], rep

        clf_tr = rec.export_classifier_trace(duration_ns=end_ns, bit_time_ns=80.0)
        assert clf_tr.label == "spi" and len(clf_tr.waveform().wires) == 4
        dut._log.info(
            f"SPI RTL pass (mode {mode_num}, seed={seed}, offset={ppm:+.0f} ppm, jitter=+-2.5 ns): "
            f"RX bursts {[b.hex() for b in dev.received_bursts]}, chip echoed 0x{echoed_rx:02x}"
        )

    # Multi-byte ceiling burst (`spi_mode0_burst3.hex`: 3 bytes under one CS at f_clk/4)
    b3_words = parse_hex_image(REPO_ROOT / "firmware" / "build" / "spi_mode0_burst3.hex")
    b3_cycles = total_cycles(
        (REPO_ROOT / "firmware" / "build" / "spi_mode0_burst3.cycles.txt").read_text(encoding="utf-8")
    ) + 12
    rec_b3 = SessionRecorder(
        num_wires=4,
        initial_levels=(0, 0, 0, 1),
        trace_id="rtl-spi-burst3",
        protocol_label="spi",
        metadata={"nominal_bit_period_ns": 80.0, "mode": 0, "seed": 8854},
    )
    harness_b3 = CocotbBusHarness(dut, recorder=rec_b3)
    dev_b3 = SpiDevice(
        DeviceTimebase(80.0, seed=8854, clock_offset_ppm=5000.0, jitter_ns=2.5),
        mode=0,
        tx_bytes=bytes([0xC3, 0x5A, 0x96]),
        miso_delay_ns=12.0,
        min_mosi_setup_ns=15.0,
        min_sclk_period_ns=80.0,
    )
    pads_b3 = harness_b3.attach_spi(dev_b3)
    await load_program(dut, b3_words)
    await _wait_cycles(dut, b3_cycles)
    assert_spi_push_pull(pads_b3, "spi_mode0_burst3")
    harness_b3.stop()
    await Timer(10, unit="ps")

    assert dev_b3.protocol_errors == [], dev_b3.protocol_errors
    assert dev_b3.received_bursts == [bytes([0xA5, 0x3C, 0xD2])]
    tf_b3, tr_b3 = _cs_windows(rec_b3.signal(3))[0]
    rep_b3 = check_burst(
        rec_b3.signal(0),
        rec_b3.signal(1),
        rec_b3.signal(2),
        rec_b3.signal(3),
        REF_SPI_MODES[0],
        F_CLK_HZ,
        t0=tf_b3,
        t1=tr_b3,
    )
    assert rep_b3.ok and rep_b3.mosi_bytes == [0xA5, 0x3C, 0xD2] and rep_b3.miso_bytes == [0xC3, 0x5A, 0x96]


@cocotb.test()
async def test_spi_device_reports_chip_protocol_errors_without_helping(dut):
    """`SpiDevice` catches chip-side zero-setup MOSI (`spi_mode0_zero_setup.asm`)
    and CPOL-idle / partial-byte framing errors without shifting MISO."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    # 1. Historical zero-setup SPI mode 0 program -> flagged for `mosi-setup`
    zs_prog = asm.assemble_file(REPO_ROOT / "verification" / "fixtures" / "spi_mode0_zero_setup.asm")
    harness1 = CocotbBusHarness(dut)
    dev1 = SpiDevice(
        DeviceTimebase(80.0, seed=8855),
        mode=0,
        tx_bytes=bytes([0xC3, 0x5A]),
        min_mosi_setup_ns=15.0,
    )
    harness1.attach_spi(dev1)
    await load_program(dut, zs_prog.words)
    await _wait_cycles(dut, zs_prog.total_cycles + 12)
    harness1.stop()
    await Timer(10, unit="ps")

    assert any(e.kind == "mosi-setup" for e in dev1.protocol_errors), dev1.protocol_errors

    # 2. Chip asserts CS while SCLK=1 in mode 0 (CPOL=0) and clocks only 5 edges
    bad_spi_prog = asm.assemble_text(
        "LDI R2, 0x09\n"       # CS=1, SCLK=1 (wrong CPOL idle for mode 0!)
        "OUT UIO_OUT, R2\n"
        "LDI R3, 0x0B\n"
        "WCTL UIO_DIR, R3\n"
        "WAIT 10\n"
        "LDI R2, 0x08\n"       # CS falls while SCLK=1 -> cpol-idle violation!
        "OUT UIO_OUT, R2\n"
        "WAIT 4\n"
        "LDI R0, 0x00\n"
        "LDI R1, 0x08\n"
        "OUT UIO_OUT, R0\n"
        "WAIT 4\n"
        "OUT UIO_OUT, R1\n"    # sample edge 1
        "WAIT 4\n"
        "OUT UIO_OUT, R0\n"
        "WAIT 4\n"
        "OUT UIO_OUT, R1\n"    # sample edge 2
        "WAIT 4\n"
        "OUT UIO_OUT, R0\n"
        "WAIT 4\n"
        "LDI R2, 0x01\n"       # CS rises after 2 sample edges -> partial-byte!
        "OUT UIO_OUT, R2\n"
        "WAIT 8\n"
        "HALT\n"
    )
    rec2 = SessionRecorder(num_wires=4, initial_levels=(0, 0, 0, 1), protocol_label="spi")
    harness2 = CocotbBusHarness(dut, recorder=rec2)
    dev2 = SpiDevice(
        DeviceTimebase(80.0, seed=8856),
        mode=0,
        tx_bytes=bytes([0xAA]),
    )
    harness2.attach_spi(dev2)
    await load_program(dut, bad_spi_prog.words)
    await _wait_cycles(dut, bad_spi_prog.total_cycles + 12)
    harness2.stop()
    await Timer(10, unit="ps")

    err_kinds = {e.kind for e in dev2.protocol_errors}
    assert "cpol-idle" in err_kinds and "partial-byte" in err_kinds, dev2.protocol_errors
    assert dev2.received_bursts == [], "device must not accept/help a CPOL-tainted partial burst"
    assert rec2.signal(2).transitions == [], "device must never shift MISO on a CPOL-tainted burst"


@cocotb.test()
async def test_ws2812_strip_on_rtl_good_and_broken_chip_frames(dut):
    """`Ws2812Strip` with seeded local oscillator (`+12,000 ppm`, `+-10 ns`
    jitter) vs committed `ws2812.hex` (8 pixels x 2 latched frames) plus
    `short-T1H` and `dropped-bit` chip mutants, cross-checked against
    `reference_models.ws2812.Ws2812Decoder` and `#864` Trace export."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    ws_src_path = REPO_ROOT / "firmware" / "asm" / "ws2812.asm"
    ws_hex_path = REPO_ROOT / "firmware" / "build" / "ws2812.hex"
    ws_cyc_path = REPO_ROOT / "firmware" / "build" / "ws2812.cycles.txt"
    words = parse_hex_image(ws_hex_path)
    layout = Ws2812Layout(ws_cyc_path.read_text(encoding="utf-8"), words)
    expected_pixels = layout.frame_from_words(words)
    assert len(expected_pixels) == 8

    rec = SessionRecorder(
        num_wires=1,
        initial_levels=(0,),
        trace_id="rtl-ws2812-committed",
        source="test_firmware_bus_devices_i2c_spi_ws2812",
        protocol_label="ws2812",
        metadata={"nominal_bit_period_ns": 1240.0, "seed": 8860},
    )
    harness = CocotbBusHarness(dut, recorder=rec)
    strip = Ws2812Strip(
        DeviceTimebase(1240.0, seed=8860, clock_offset_ppm=12_000.0, jitter_ns=10.0),
        num_pixels=8,
        name="rtl_ws_strip",
    )
    # Attach BEFORE load_program: load-phase PM_CRC transitions on uo_out[7] must be ignored!
    harness.attach_ws2812(strip)
    await load_program(dut, words)

    run_start_ns = harness.run_start_ps / 1000.0
    capture_cycles = layout.capture_cycles(len(expected_pixels))
    await _wait_cycles(dut, capture_cycles)
    end_ns = harness.now_ns
    harness.stop()
    await Timer(10, unit="ps")

    assert strip.protocol_errors == [], strip.protocol_errors
    assert len(strip.latched_frames) == 2, f"expected 2 latched frames, got {len(strip.latched_frames)}"
    assert strip.latched_frames == [expected_pixels, expected_pixels]
    assert strip.current_pixels == expected_pixels

    dec = Ws2812Decoder().decode(rec.signal(0), run_start_ns, end_ns)
    assert dec.violations == [], dec.violations
    assert [f.pixels() for f in dec.latched_frames] == strip.latched_frames

    # Verify #864 Trace export and decoding from Waveform.signals()
    clf_tr = rec.export_classifier_trace(duration_ns=round(end_ns) + 1000, bit_time_ns=1240.0)
    assert clf_tr.label == "ws2812" and len(clf_tr.waveform().wires) == 1
    wf_dec = Ws2812Decoder().decode(
        clf_tr.waveform().signals()[0], round(run_start_ns), float(clf_tr.duration_ns)
    )
    assert wf_dec.violations == []
    assert [f.pixels() for f in wf_dec.latched_frames] == [expected_pixels, expected_pixels]

    # Broken chip mutants (2-pixel table for fast RTL execution): both strip and decoder reject!
    base_src = ws_src_path.read_text(encoding="utf-8")
    short_t1h_src = mutate_ws2812(base_src, "WAIT  17               ; s22", "WAIT  9                ; s22")
    short_t1h_src = mutate_ws2812(short_t1h_src, "WAIT  17               ; s44", "WAIT  18               ; s44")
    short_t1h_src = mutate_ws2812(short_t1h_src, "WAIT  11               ; s50", "WAIT  12               ; s50")

    dropped_bit_src = mutate_ws2812(
        base_src, "LDI   R3, 1            ; bit counter", "LDI   R3, 2            ; bit counter"
    )
    dropped_bit_src = mutate_ws2812(dropped_bit_src, "LDI   R1, 60 ", "LDI   R1, 120")

    two_px = [(0xA5, 0x5A, 0x3C), (0x12, 0x34, 0x56)]
    for mut_name, mut_src, strip_err, dec_err in (
        ("short-T1H", short_t1h_src, "high-width", "high"),
        ("dropped-bit", dropped_bit_src, "partial-pixel", "partial-pixel"),
    ):
        prog_m = asm.assemble_text(mut_src, source_name=f"<{mut_name}>")
        lay_m = Ws2812Layout(asm.render_cycles_report(prog_m), prog_m.words)
        words_2px = lay_m.image_for(two_px)
        cyc_2px = min(lay_m.capture_cycles(2), layout.capture_cycles(2))

        rec_m = SessionRecorder(num_wires=1, initial_levels=(0,), protocol_label="ws2812")
        harness_m = CocotbBusHarness(dut, recorder=rec_m)
        strip_m = Ws2812Strip(DeviceTimebase(1240.0, seed=8861), num_pixels=2)
        harness_m.attach_ws2812(strip_m)
        await load_program(dut, words_2px)
        t0_m = harness_m.run_start_ps / 1000.0
        await _wait_cycles(dut, cyc_2px)
        t1_m = harness_m.now_ns
        harness_m.stop()
        await Timer(10, unit="ps")

        dec_m = Ws2812Decoder().decode(rec_m.signal(0), t0_m, t1_m)
        assert any(e.kind == strip_err for e in strip_m.protocol_errors), (
            f"{mut_name}: strip missed {strip_err!r}: {strip_m.protocol_errors}"
        )
        assert any(v.kind == dec_err for v in dec_m.violations), (
            f"{mut_name}: decoder missed {dec_err!r}: {dec_m.violations}"
        )
        assert strip_m.latched_frames == [], f"{mut_name}: strip must never latch broken frames"
        dut._log.info(
            f"WS2812 mutant {mut_name}: rejected by both Ws2812Strip ({strip_err}) "
            f"and Ws2812Decoder ({dec_err}), 0 frames latched"
        )
