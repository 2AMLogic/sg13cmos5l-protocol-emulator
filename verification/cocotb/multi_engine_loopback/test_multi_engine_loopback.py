"""Multi-Engine Demo B (DR 0027): On-Die Concurrent Controller + Target Loopback,
Runtime `SEC_PM_LO` Software Engine Boot/Reload, Simultaneous Mailbox Read/Write,
and Exhaustive `shim_executing === u_core.executing` Cycle-for-Cycle Proof.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time

LOOP_DIR = Path(__file__).resolve().parent
REPO_ROOT = LOOP_DIR.parents[2]
if str(REPO_ROOT / "verification") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "verification"))
if str(REPO_ROOT / "firmware" / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))

import asm  # noqa: E402
import loadseq  # noqa: E402
from firmware_artifacts import parse_hex_image  # noqa: E402
from reference_models.uart import UartDecoder  # noqa: E402
from reference_models.waveform import Signal  # noqa: E402
from test_protocol_emulator import load_program  # noqa: E402
from uio_pads import UioPads  # noqa: E402

CLK_PERIOD_NS = 20

ENG0_HEX = LOOP_DIR / "eng0_bidir_controller.hex"
ENG1_HEX = LOOP_DIR / "eng1_bidir_target.hex"


async def load_multibank_steps(dut, bank_programs: dict[int, list[int]]) -> None:
    """Drive `loadseq.generate_multibank_steps` onto the DUT."""
    steps = loadseq.generate_multibank_steps(bank_programs)
    for ui_in, uio_in, rst_n, ena in steps:
        dut.ui_in.value = ui_in
        dut.uio_in.value = uio_in
        dut.rst_n.value = rst_n
        dut.ena.value = ena
        await RisingEdge(dut.clk)


async def load_multibank_keeping_pads(
    dut, bank_programs: dict[int, list[int]]
) -> None:
    """Drive `loadseq.generate_multibank_steps` while `UioPads` owns `uio_in`."""
    steps = loadseq.generate_multibank_steps(bank_programs)
    for ui_in, _uio_in, rst_n, ena in steps:
        dut.ui_in.value = ui_in
        dut.rst_n.value = rst_n
        dut.ena.value = ena
        await RisingEdge(dut.clk)


@cocotb.test()
async def test_ondie_pushpull_and_opendrain_controller_target_loopback(dut):
    """Engine 0 (`PIN_UIO_MASK = 0x03`: push-pull `uio[0]` + DR 0020 open-drain
    `uio[1]`) transmits 4 framed bytes while Engine 1 (`PIN_UO_MASK = 0x80`,
    `PIN_UIO_MASK = 0x00`) concurrently samples `uio_in[1:0]` on the same die,
    toggles `uo_out[7]`, and returns `(byte ^ 0x5A)` via `MBOX_DATA` (`1 -> 0`)."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    # Wire uio[1] with external pull-up (open-drain line), uio[0] floating
    # (push-pull driven by Engine 0), and uio[7:2] tied low on the board.
    pads = UioPads(
        dut,
        pulls={0: "up", 1: "up"},
        tie={pin: 0 for pin in range(2, 8)},
        name="loopback-board",
    ).start()

    try:
        eng0_words = parse_hex_image(ENG0_HEX)
        eng1_words = parse_hex_image(ENG1_HEX)
        await load_multibank_keeping_pads(dut, {0: eng0_words, 1: eng1_words})

        await RisingEdge(dut.clk)
        t_start = float(get_sim_time("ns"))

        uio0_sig = Signal(initial=1)
        uio1_sig = Signal(initial=1)
        eng0_progress: list[int] = []
        eng1_status_toggles = 0
        prev_eng1_status = 0
        prev_u0 = 1
        prev_u1 = 1

        finished = False
        for _ in range(3500):
            await RisingEdge(dut.clk)
            await ReadOnly()
            t_ns = float(get_sim_time("ns"))

            # DR 0020 open-drain invariant: uio[1] NEVER drives high at the pad,
            # and once uio_od[1]=1 is active, uio_out[1] is unconditionally 0!
            assert (int(dut.uio_oe.value) & int(dut.uio_out.value) & 0x02) == 0, (
                f"open-drain uio[1] drove high onto pad at {t_ns} ns!"
            )
            if int(dut.u_core.uio_od.value) & 0x02:
                assert (int(dut.uio_out.value) & 0x02) == 0, (
                    f"open-drain uio[1] had uio_out[1]=1 while uio_od[1]=1 at {t_ns} ns!"
                )

            # Disjoint uio_mask & uo_mask invariant on every cycle
            uio_masks = [
                int(dut.uio_mask_0.value),
                int(dut.uio_mask_1.value),
                int(dut.uio_mask_2.value),
                int(dut.uio_mask_3.value),
            ]
            for i in range(4):
                for j in range(i + 1, 4):
                    assert (uio_masks[i] & uio_masks[j]) == 0

            u0 = pads.level(0)
            u1 = pads.level(1)
            if u0 != prev_u0:
                uio0_sig.add(t_ns, u0)
                prev_u0 = u0
            if u1 != prev_u1:
                uio1_sig.add(t_ns, u1)
                prev_u1 = u1

            uo = int(dut.uo_out.value)
            eng1_bit = (uo >> 7) & 1
            if eng1_bit != prev_eng1_status:
                eng1_status_toggles += 1
                prev_eng1_status = eng1_bit

            low7 = uo & 0x7F
            if not eng0_progress or eng0_progress[-1] != low7:
                eng0_progress.append(low7)
            if low7 in (0x44, 0x7F):
                finished = True
                break

        assert finished, f"Engine 0 did not finish loopback run; progress={eng0_progress}"
        assert eng0_progress == [0x00, 0x01, 0x02, 0x03, 0x04, 0x44], (
            f"unexpected Engine 0 verified progress sequence: {[hex(x) for x in eng0_progress]}"
        )
        assert eng1_status_toggles == 4, (
            f"expected 4 Engine 1 status toggles on uo_out[7], got {eng1_status_toggles}"
        )

        # Pad-level electrical assertions: zero contention, uio[0] push-pull, uio[1] open-drain
        pads.assert_no_contention()
        assert pads.oe_unknown == 0
        assert pads.oe_seen == 0x03, f"expected oe_seen == 0x03, got 0x{pads.oe_seen:02X}"
        assert pads.drove_high == 0x01, (
            f"expected only push-pull uio[0] to drive high (0x01), got 0x{pads.drove_high:02X}"
        )
        assert pads.drove_low == 0x03, (
            f"expected both uio[0] and open-drain uio[1] to drive low (0x03), got 0x{pads.drove_low:02X}"
        )

        # Open-drain uio[1] pulled low once per frame (4 low pulses, 4 high releases)
        od_falls = [t for (t, v) in uio1_sig.transitions if v == 0]
        od_rises = [t for (t, v) in uio1_sig.transitions if v == 1]
        assert len(od_falls) == 4 and len(od_rises) == 4

        # Independent UART reference model grading of Engine 0's uio[0] waveform (1.25 Mbaud)
        frames = UartDecoder(baud=1_250_000).decode(uio0_sig, t_from=t_start)
        assert [f.data for f in frames] == [0xA5, 0x3C, 0x96, 0x0F], (
            f"independent UART decode mismatch: {frames}"
        )
        assert all(f.stop_ok for f in frames)
    finally:
        pads.stop()


@cocotb.test()
async def test_runtime_sec_pm_lo_software_boot_and_reload_engine3(dut):
    """Load ONLY Engine 0 via single-bank legacy `load_program` (`ui_in[3:2]=0`,
    leaving Engine 3 SRAM unloaded at reset), then have Engine 0 software-load
    Engine 3 via `SEC_PM_LO` (`0x1F`), exchange `0 <-> 3` mailbox bytes, stop
    Engine 3, overwrite its SRAM with a second program, and restart it cleanly."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    # Program A for Engine 3 (loaded purely at runtime by Engine 0 via SEC_PM_LO):
    # Drives uo_out[6] (0x40), waits for byte on MBOX_DATA, replies with (byte ^ 0xFF)
    # to Engine 0 (Engine 3's default mbox_dest is (3 + 1) & 3 == 0!), then HALTs.
    eng3_prog_a = asm.assemble_text(
        """
        LDI   R1, 0x40
        OUT   UO_OUT, R1
    wait_a:
        RCTL  R0, MBOX_STATUS
        LDI   R2, 0x80
        AND   R0, R2
        BZ    wait_a
        RCTL  R0, MBOX_DATA
        LDI   R2, 0xFF
        XOR   R0, R2
        WCTL  MBOX_DATA, R0     ; default dest 3 -> 0!
        HALT
        """,
        "<eng3_prog_a>",
    ).words

    # Program B for Engine 3 (reloaded after stopping Engine 3):
    # Clears uo_out[6] (0x00), waits for byte on MBOX_DATA, replies with (byte + 0x11).
    eng3_prog_b = asm.assemble_text(
        """
        LDI   R1, 0x00
        OUT   UO_OUT, R1
    wait_b:
        RCTL  R0, MBOX_STATUS
        LDI   R2, 0x80
        AND   R0, R2
        BZ    wait_b
        RCTL  R0, MBOX_DATA
        LDI   R2, 0x11
        ADD   R0, R2
        WCTL  MBOX_DATA, R0     ; default dest 3 -> 0!
        HALT
        """,
        "<eng3_prog_b>",
    ).words

    def emit_sec_loader(words: list[int]) -> str:
        lines = []
        for addr, word in enumerate(words):
            hi = (word >> 8) & 0xFF
            lo = word & 0xFF
            lines.append(f"        LDI   R0, 0x{addr:02X}")
            lines.append("        WCTL  PM_ADDR, R0")
            lines.append(f"        LDI   R0, 0x{hi:02X}")
            lines.append("        WCTL  PM_DATA_HI, R0")
            lines.append(f"        LDI   R0, 0x{lo:02X}")
            lines.append("        WCTL  SEC_PM_LO, R0")
        return "\n".join(lines)

    eng0_sup_src = f"""
        ; Target Engine 3 while keeping Engines 1..3 halted (eng_run_mask = 0001)
        LDI   R0, 0xB0          ; CFG_TARGET_ONLY | target=3
        WCTL  ENG_CTRL, R0

        ; Read SEC_PM_LO (Engine 3 MODE=1 CRC low byte == 0x00 since never loaded in MODE=1)
        RCTL  R1, SEC_PM_LO
        OR    R1, R1
        BNZ   fail_sup

        ; Software-load Program A into Engine 3's private SRAM via SEC_PM_LO (0x1F)
{emit_sec_loader(eng3_prog_a)}

        ; Grant uo_out[6] (0x40) to Engine 3; Engine 0 keeps 0xBF
        LDI   R0, 0x40
        WCTL  PIN_UO_MASK, R0

        ; Point Engine 0's outgoing mailbox directly at Engine 3 (0 -> 3)
        LDI   R0, 0x03
        WCTL  MBOX_STATUS, R0

        ; Start Engine 3 alongside Engine 0 (eng_run_mask = 0b1001, target=3 -> 0x39)
        LDI   R0, 0x39
        WCTL  ENG_CTRL, R0

        ; Send 0xC3 to Engine 3 and await (0xC3 ^ 0xFF) == 0x3C back
        LDI   R0, 0xC3
        WCTL  MBOX_DATA, R0
    poll_a:
        RCTL  R1, MBOX_STATUS
        LDI   R2, 0x80
        AND   R1, R2
        BZ    poll_a
        RCTL  R1, MBOX_DATA
        LDI   R2, 0x3C
        XOR   R1, R2
        BNZ   fail_sup

        ; Publish Phase-A milestone 0x15 on Engine 0's uo_out[5:0] (Engine 3 drives 0x40 -> total 0x55)
        LDI   R0, 0x15
        OUT   UO_OUT, R0
        WAIT  9

        ; Stop Engine 3 (eng_run_mask -> 0b0001, target=3 -> 0x31), reload Program B, and restart!
        LDI   R0, 0x31
        WCTL  ENG_CTRL, R0
{emit_sec_loader(eng3_prog_b)}
        LDI   R0, 0x39
        WCTL  ENG_CTRL, R0

        ; Send 0x22 to Engine 3 and await (0x22 + 0x11) == 0x33 back
        LDI   R0, 0x22
        WCTL  MBOX_DATA, R0
    poll_b:
        RCTL  R1, MBOX_STATUS
        LDI   R2, 0x80
        AND   R1, R2
        BZ    poll_b
        RCTL  R1, MBOX_DATA
        OUT   UO_OUT, R1        ; R1 == 0x33, Engine 3 drives 0x00 on bit 6 -> uo_out == 0x33!
        HALT

    fail_sup:
        LDI   R0, 0x3F
        OUT   UO_OUT, R0
        HALT
    """
    eng0_words = asm.assemble_text(eng0_sup_src, "<eng0_sec_loader>").words
    assert len(eng0_words) <= 256, f"eng0 program too long: {len(eng0_words)} words"

    # Use UNMODIFIED single-core load_program (ui_in[3:2] == 00 throughout MODE=1)
    await load_program(dut, eng0_words)

    await ReadOnly()
    assert int(dut.eng3_serial_loaded.value) == 0
    assert int(dut.sec_sw_loaded_3.value) == 0

    seen_uo: list[int] = []
    for _ in range(450):
        await RisingEdge(dut.clk)
        await ReadOnly()
        v = int(dut.uo_out.value)
        if not seen_uo or seen_uo[-1] != v:
            seen_uo.append(v)
        if v in (0x33, 0x3F):
            break

    assert 0x55 in seen_uo, f"Phase A (Engine 3 0x40 | Engine 0 0x15 = 0x55) not seen in {seen_uo}"
    assert seen_uo[-1] == 0x33, f"Phase B reload expected final uo_out == 0x33, got {[hex(x) for x in seen_uo]}"
    assert int(dut.sec_sw_loaded_3.value) == 1


@cocotb.test()
async def test_simultaneous_mailbox_read_write_and_four_engine_ring(dut):
    """Verify 4-engine default mailbox ring (`0->1->2->3->0`) AND exact same-cycle
    simultaneous `RCTL MBOX_DATA` + incoming `WCTL MBOX_DATA` collision on Engine 1
    (reader pops previous byte while incoming write wins and keeps `mbox_valid=1`)."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    # Part 1: Same-cycle simultaneous RCTL on Engine 1 + WCTL from Engine 0 -> Engine 1.
    # Count exact cycles from ENG_CTRL release (`WCTL ENG_CTRL` retires at cycle T0):
    #   On cycle T0: eng_run_mask becomes 4'b0011 at end of T0.
    #   On cycle T0+1: Engine 0 executes next instruction; Engine 1 sets fetch_valid <= 1.
    #   On cycle T0+2: Engine 1 executes instruction at PC=0!
    # So if Engine 0 places `LDI R0, 0x42; WCTL MBOX_DATA, R0` BEFORE starting Engine 1,
    # Engine 1's inbox ALREADY holds 0x42 (`mbox_valid[1] == 1`).
    # Then Engine 0 executes:
    #   WCTL ENG_CTRL, R3   (T0: releases Engine 1)
    #   LDI  R0, 0x99       (T0+1: while Engine 1 fills fetch_valid)
    #   WCTL MBOX_DATA, R0  (T0+2: SAME EXACT CLOCK EDGE as Engine 1's PC=0 `RCTL R0, MBOX_DATA`!)
    eng0_src = """
        LDI   R0, 0x42
        WCTL  MBOX_DATA, R0     ; preload Engine 1 inbox with 0x42
        LDI   R3, 0x0F          ; start all 4 engines (0, 1, 2, 3)
        WCTL  ENG_CTRL, R3      ; T0
        LDI   R0, 0x99          ; T0+1
        WCTL  MBOX_DATA, R0     ; T0+2: simultaneous write 0x99 -> Engine 1 while Engine 1 pops 0x42!

        ; Wait for Engine 3 to forward the token pair around the 4-engine ring (1 -> 2 -> 3 -> 0)
    wait_tok1:
        RCTL  R1, MBOX_STATUS
        LDI   R2, 0x80
        AND   R1, R2
        BZ    wait_tok1
        RCTL  R1, MBOX_DATA     ; first ring token: 0x42 + 1 + 1 = 0x44
        OUT   UO_OUT, R1

    wait_tok2:
        RCTL  R1, MBOX_STATUS
        LDI   R2, 0x80
        AND   R1, R2
        BZ    wait_tok2
        RCTL  R1, MBOX_DATA     ; second ring token: 0x99 + 1 + 1 = 0x9B (proves 0x99 was NOT lost!)
        OUT   UO_OUT, R1
        HALT
    """
    eng1_src = """
        RCTL  R0, MBOX_DATA     ; T0+2: pops 0x42 on exact same cycle Engine 0 writes 0x99!
        WCTL  MBOX_DATA, R0     ; forward 0x42 to Engine 2
        ; Immediately check MBOX_STATUS: bit 7 MUST still be 1 with 0x99 waiting!
        RCTL  R1, MBOX_STATUS
        LDI   R2, 0x80
        AND   R1, R2
        BZ    lost_write
        RCTL  R0, MBOX_DATA     ; pop 0x99
    wait_e2_clear:
        RCTL  R1, MBOX_STATUS   ; wait until Engine 2 popped 0x42 (bit 2 == 0)
        LDI   R2, 0x04
        AND   R1, R2
        BNZ   wait_e2_clear
        WCTL  MBOX_DATA, R0     ; forward 0x99 to Engine 2
    lost_write:
        HALT
    """
    eng2_src = """
    loop2:
        RCTL  R1, MBOX_STATUS
        LDI   R2, 0x80
        AND   R1, R2
        BZ    loop2
        RCTL  R0, MBOX_DATA
        LDI   R2, 0x01
        ADD   R0, R2
    wait_e3_clear:
        RCTL  R1, MBOX_STATUS   ; wait until Engine 3 inbox (bit 3) is clear
        LDI   R2, 0x08
        AND   R1, R2
        BNZ   wait_e3_clear
        WCTL  MBOX_DATA, R0     ; 2 -> 3
        JMP   loop2
    """
    eng3_src = """
    loop3:
        RCTL  R1, MBOX_STATUS
        LDI   R2, 0x80
        AND   R1, R2
        BZ    loop3
        RCTL  R0, MBOX_DATA
        LDI   R2, 0x01
        ADD   R0, R2
    wait_e0_clear:
        RCTL  R1, MBOX_STATUS   ; wait until Engine 0 inbox (bit 0) is clear
        LDI   R2, 0x01
        AND   R1, R2
        BNZ   wait_e0_clear
        WCTL  MBOX_DATA, R0     ; 3 -> 0
        JMP   loop3
    """

    await load_multibank_steps(
        dut,
        {
            0: asm.assemble_text(eng0_src, "<ring0>").words,
            1: asm.assemble_text(eng1_src, "<ring1>").words,
            2: asm.assemble_text(eng2_src, "<ring2>").words,
            3: asm.assemble_text(eng3_src, "<ring3>").words,
        },
    )

    saw_simultaneous_collision = False
    seen_uo: list[int] = []
    for _ in range(150):
        await ReadOnly()
        # Detect the exact clock cycle where Engine 0 writes MBOX_DATA -> Engine 1
        # AND Engine 1 simultaneously reads MBOX_DATA!
        e0_w_mbox = (
            int(dut.u_shim0.ext_wctl_valid.value) == 1
            and int(dut.u_shim0.ext_ctl_addr.value) == 0x1D
        )
        e1_r_mbox = (
            int(dut.u_shim1.ext_rctl_valid.value) == 1
            and int(dut.u_shim1.ext_ctl_addr.value) == 0x1D
        )
        if e0_w_mbox and e1_r_mbox:
            saw_simultaneous_collision = True

        v = int(dut.uo_out.value)
        if not seen_uo or seen_uo[-1] != v:
            seen_uo.append(v)
        if v == 0x9B:
            break
        await RisingEdge(dut.clk)

    assert saw_simultaneous_collision, (
        "did not hit exact same-cycle RCTL+WCTL collision on Engine 1 mailbox!"
    )
    assert seen_uo == [0x00, 0x44, 0x9B], (
        f"expected ring outputs [0x00, 0x44, 0x9B], got {[hex(x) for x in seen_uo]}"
    )


@cocotb.test()
async def test_shim_executing_matches_core_executing_across_all_opcodes_and_stalls(dut):
    """Exhaustive white-box proof that `u_shim{0..3}.shim_executing` equals
    `u_{core,eng1..3_core}.executing` on EVERY single clock cycle across:
      - reset, banked `MODE=1` load, and `MODE` drop,
      - every base DR 0001 opcode (`NOP`, `LDI`, `MOV`, `ADD`, `SUB`, `AND`,
        `OR`, `XOR`, `SHF`, `IN`, `OUT`, `WAIT 0`, `WAIT 1`, `WAIT 5`, `JMP`,
        `BZ` taken/untaken, `BNZ` taken/untaken, `HALT`),
      - every DR 0012/0015 1-cycle, 2-cycle (`WCTL PM_DATA_LO`, `RCTL PM_DATA_HI`,
        `WCTL RUN`), and 9-cycle (`WCTL CRC_BYTE`) control instruction,
      - `RCTL PM_DATA_HI` reading SRAM word `16'h921D` (identical bits to
        `RCTL R0, MBOX_DATA`!) proving `!ctl_stall` prevents false `OP_LDI`
        substitution during `PM_DATA_HI` data-return stall cycles,
      - all 6 DR 0027 `0x1A..0x1F` `WCTL`/`RCTL` instructions, and
      - `MODE=0` Boot ROM fetch (`fetch_rom == 1`)."""
    cocotb.start_soon(Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start())

    checked_cycles = {"count": 0}
    stop_watcher = {"done": False}

    async def assert_shim_lockstep():
        while not stop_watcher["done"]:
            await RisingEdge(dut.clk)
            await ReadOnly()
            pairs = (
                ("eng0", int(dut.u_shim0.shim_executing.value), int(dut.u_core.executing.value)),
                ("eng1", int(dut.u_shim1.shim_executing.value), int(dut.u_eng1_core.executing.value)),
                ("eng2", int(dut.u_shim2.shim_executing.value), int(dut.u_eng2_core.executing.value)),
                ("eng3", int(dut.u_shim3.shim_executing.value), int(dut.u_eng3_core.executing.value)),
            )
            for name, shim_ex, core_ex in pairs:
                assert shim_ex == core_ex, (
                    f"{name}: shim_executing={shim_ex} != core.executing={core_ex} "
                    f"at {get_sim_time('ns')} ns"
                )
            checked_cycles["count"] += 1

    watcher = cocotb.start_soon(assert_shim_lockstep())

    try:
        all_opcodes_src = """
            NOP
            LDI   R0, 0x12
            LDI   R1, 0x34
            MOV   R2, R0
            ADD   R2, R1
            SUB   R2, R0
            AND   R2, R1
            OR    R2, R0
            XOR   R2, R2            ; Z = 1
            BZ    bz_taken
            HALT
        bz_taken:
            LDI   R3, 0x01
            OR    R3, R3            ; Z = 0
            BZ    bz_not_taken_bad
            BNZ   bnz_taken
        bz_not_taken_bad:
            HALT
        bnz_taken:
            XOR   R3, R3            ; Z = 1
            BNZ   bz_not_taken_bad
            SHF   R0, LEFT
            SHF   R0, RIGHT
            IN    R2, UI_IN
            IN    R2, UIO_IN
            OUT   UO_OUT, R0
            OUT   UIO_OUT, R0
            WAIT  0                 ; 1 cycle (no waiting flag latch)
            WAIT  1                 ; 2 cycles
            WAIT  5                 ; 6 cycles
            JMP   after_jmp
            HALT
        after_jmp:
            ; 1-cycle & multi-cycle DR 0012 / DR 0015 control ops
            LDI   R0, 0x00
            WCTL  UIO_DIR, R0
            WCTL  UIO_OD, R0
            RCTL  R1, PM_CRC_LO
            RCTL  R1, PM_CRC_HI
            RCTL  R1, BOOT_STATUS
            RCTL  R1, HW_ID
            LDI   R0, 0x0F
            WCTL  CRC_CFG, R0
            LDI   R0, 0xA5
            WCTL  CRC_BIT, R0
            WCTL  CRC_BYTE, R0      ; 9-cycle stall (wait_cnt = 8)!
            RCTL  R1, CRC_STATE
            RCTL  R1, CRC_NEXT
            LDI   R0, 0x80
            WCTL  LINE_CFG, R0
            WCTL  LINE_PUT, R0
            RCTL  R1, LINE_OUT
            RCTL  R1, LINE_STUF

            ; Write 16'h921D (exact encoding of `RCTL R0, MBOX_DATA`!) into PM[0xC0]
            ; and read it back via 2-cycle `RCTL PM_DATA_HI` + 1-cycle `RCTL PM_DATA_LO`!
            ; Also preload MBOX_DATA with 0xEE so if shim_executing falsely fired
            ; during PM_DATA_HI's ctl_stall cycle, R0/R1/pm_lo would be corrupted!
            LDI   R0, 0x00
            WCTL  MBOX_STATUS, R0   ; self-route mailbox to verify non-corruption
            LDI   R0, 0xEE
            WCTL  MBOX_DATA, R0

            LDI   R0, 0xC0
            WCTL  PM_ADDR, R0
            LDI   R0, 0x92
            WCTL  PM_DATA_HI, R0
            LDI   R0, 0x1D
            WCTL  PM_DATA_LO, R0    ; 2-cycle stall!

            LDI   R0, 0xC0
            WCTL  PM_ADDR, R0
            RCTL  R1, PM_DATA_HI    ; 2-cycle stall returning 16'h921D on raw_instr_word!
            RCTL  R2, PM_DATA_LO    ; must return 0x1D (and R1 must be 0x92)!

            LDI   R3, 0x92
            XOR   R1, R3
            BNZ   fail_op
            LDI   R3, 0x1D
            XOR   R2, R3
            BNZ   fail_op

            ; Exercise all 6 DR 0027 0x1A..0x1F WCTL & RCTL ops
            LDI   R0, 0x8F          ; CFG_TARGET_ONLY=1 (keeps eng_run_mask untouched)
            WCTL  ENG_CTRL, R0
            RCTL  R1, ENG_CTRL
            RCTL  R1, PIN_UO_MASK
            WCTL  PIN_UO_MASK, R1
            RCTL  R1, PIN_UIO_MASK
            WCTL  PIN_UIO_MASK, R1
            RCTL  R1, MBOX_STATUS
            RCTL  R1, MBOX_DATA     ; must still pop 0xEE cleanly!
            LDI   R3, 0xEE
            XOR   R1, R3
            BNZ   fail_op
            RCTL  R1, SEC_PM_LO

            ; 2-cycle computed jump `WCTL RUN, R0` -> land_run!
            LDI   R0, land_run_addr_placeholder
            WCTL  RUN, R0
            HALT

        land_run:
            LDI   R0, 0xA7
            OUT   UO_OUT, R0
            HALT

        fail_op:
            LDI   R0, 0xFE
            OUT   UO_OUT, R0
            HALT
        """
        # Resolve land_run address in two passes
        probe = asm.assemble_text(
            all_opcodes_src.replace("land_run_addr_placeholder", "0"),
            "<probe>",
        )
        # land_run is 6 instructions before EOF (`LDI 0xA7; OUT; HALT; LDI 0xFE; OUT; HALT`)
        land_run_addr = len(probe.words) - 6
        prog_words = asm.assemble_text(
            all_opcodes_src.replace("land_run_addr_placeholder", str(land_run_addr)),
            "<all_opcodes>",
        ).words

        # Supervisor tiny wrapper on Engine 0 starts Engines 1..3 first so ALL 4
        # shims/cores execute the full opcode & stall torture program concurrently!
        sup_prefix = asm.assemble_text(
            """
            LDI   R0, 0x0F
            WCTL  ENG_CTRL, R0
            """,
            "<prefix>",
        ).words
        # Re-assemble Engine 0 version with the 2-word prefix so branch labels match
        eng0_probe = asm.assemble_text(
            "LDI R0, 0x0F\nWCTL ENG_CTRL, R0\n"
            + all_opcodes_src.replace("land_run_addr_placeholder", "0"),
            "<eng0_probe>",
        )
        eng0_land_addr = len(eng0_probe.words) - 6
        eng0_words = asm.assemble_text(
            "LDI R0, 0x0F\nWCTL ENG_CTRL, R0\n"
            + all_opcodes_src.replace("land_run_addr_placeholder", str(eng0_land_addr)),
            "<eng0_all>",
        ).words
        assert len( sup_prefix ) == 2

        await load_multibank_steps(
            dut,
            {0: eng0_words, 1: prog_words, 2: prog_words, 3: prog_words},
        )

        for _ in range(220):
            await RisingEdge(dut.clk)

        await ReadOnly()
        assert int(dut.uo_out.value) == 0xA7, (
            f"expected 0xA7 after full opcode + PM_DATA_HI(0x921D) + WCTL RUN torture, "
            f"got 0x{int(dut.uo_out.value):02X}"
        )

        # Phase B: Reset with MODE=0 (`ui_in[7]=0`, SPI boot strap `ui_in[1:0]=2'b01`)
        # so Engine 0 fetches directly from Boot ROM (`fetch_rom == 1`)!
        await Timer(1, unit="ns")
        dut.ui_in.value = 0x01
        dut.uio_in.value = 0x00
        dut.rst_n.value = 0
        for _ in range(6):
            await RisingEdge(dut.clk)
        dut.rst_n.value = 1
        for _ in range(120):
            await RisingEdge(dut.clk)

        assert checked_cycles["count"] > 4500
    finally:
        stop_watcher["done"] = True
        watcher.cancel()
