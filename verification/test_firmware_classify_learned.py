"""Cocotb RTL bench for `firmware/asm/classify_learned.asm` (issue #868, epic
#862 phase 2: learned classifier small enough for one engine).

Verifies on `tt_um_2amlogic_protocol_emulator` (4-engine frozen DR 0017 /
DR 0027 Verilog RTL + behavioural IHP SG13CMOS5L `256 x 16` SRAM macros):

1. **Static one-engine budget, deterministic generator & passive pin hygiene**:
   `classify_learned.asm` uses `243` of `256` words (`27` words = `54 B`
   ternary score table + `216` words capture/scoring code, leaving `13`
   in-SRAM burst-capture words `PM[243..255]`), reproduces byte-for-byte from
   `verification/classifier/learned.json` (`gen_classify_learned.py --check`),
   never writes `UIO_DIR`, `UIO_OD`, or `UIO_OUT`, and uses the canonical
   DR 0030 / `supervisor.asm` mailbox verdict byte mapping
   (`VERDICT_MBOX_BYTES`: `uart=0x02`, `can=0x04`, `i2c=0x05`, `spi=0x06`,
   `ws2812=0x80`, `unknown=0xC0`).
2. **Cold power-up multi-engine SPI-flash integration with `supervisor.asm`**:
   with zero testbench SRAM writes (`MODE = 0`, strap `ui_in[6:5] = 01`,
   `SpiFlashModel` wired through `UioPads` on `uio[0..3]`), Engine 0 boots
   `supervisor.hex` (Slot 0) and loads `classify_learned.hex` (Slot 1) into
   Engine 1 (`PIN_UIO_MASK = 0x00`, `PIN_UO_MASK = 0x00`). Driving unknown-bus
   traffic on `W0..W3` (`uio[7:4]`) verifies continuous `uio_oe[7:4] == 0`,
   Engine 1 -> Engine 0 mailbox delivery (`WCTL MBOX_STATUS, 0` +
   `WCTL MBOX_DATA`), automatic Slot-5 load into Engine 2 on `i2c -> 0x05`,
   and safe target-stop handling on `ws2812 -> 0x80` and `unknown -> 0xC0`.
3. **RTL measurement of words used, fastest bit rate followed (cycles/bit),
   and post-`HALT` quiet-tail invariance**:
   sweeps synthetic NRZ alternating bit streams on `W2` (`uio[6]`) across bit
   periods on the RTL to confirm `classify_learned.asm` follows every edge at
   **`14` core clock cycles per bit** (`3.571 Mbit/s` NRZ at the `50 MHz` /
   `20.0 ns` nominal clock target of the Tiny Tapeout LibreLane `3.1.0rc1`
   post-route OpenSTA / final-SDC sign-off flow, `flow/run-sta-post-route-sweep.sh`
   record `sta-corner-sweep/20261212-021630-420f513`, unconfirmed on silicon per
   target-spec row 4) and aliases at `13` cycles/bit, and verifies a `HALT`ed
   classifier never alters `uo_out`, `mbox_data_0`, or `uio_oe` across trailing
   bus transitions and quiet tails.
4. **Full 1,400-trace frozen test-set parity (`generate.generate("test")`)**:
   verifies the frozen `test_set.json` SHA-256 digest before running all
   `1,400` test waveforms (`uart`, `can`, `i2c`, `spi`, `ws2812`, and
   `unknown` kinds `noise`, `idle`, `stuck`, `dali`, `onewire` across both
   `generator` and `independent` sources) on RTL Engine 1 (`u_eng1_core` +
   `u_eng1_pm`), asserting continuous `uio_oe == 0x00`, **`1,400 / 1,400`
   exact answer and cycle-exact `commit_ns` parity** against the committed
   quantised host `ScoreTable`, and clean JSONL round-trip through
   `verification/classifier/score.py` (parity check only — weights were
   trained on `train` seed `864001` and committed prior to any test-set run).
5. **Failing negative control on RTL**:
   loads an in-memory corrupted-weight firmware onto RTL Engine 1 and asserts
   that RTL-vs-committed-host-model parity fails (`mismatches > 0`).
"""

from __future__ import annotations

import copy
import json
import sys
import tempfile
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import (
    ClockCycles,
    First,
    ReadOnly,
    RisingEdge,
    Timer,
    ValueChange,
)
from cocotb.utils import get_sim_time

try:
    from repo_root import find_repo_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from repo_root import find_repo_root

REPO_ROOT = find_repo_root(__file__)
sys.path.insert(0, str(REPO_ROOT / "verification"))
sys.path.insert(0, str(REPO_ROOT / "firmware" / "tools"))

import asm  # noqa: E402
import gen_classify_learned  # noqa: E402
import mkflash  # noqa: E402
from classifier import features, generate, models, score, split, traces  # noqa: E402
from firmware_artifacts import parse_hex_image, total_cycles  # noqa: E402
from reference_models.spi_flash import SpiFlashModel  # noqa: E402
from uio_pads import UioPads, resolve_pin  # noqa: E402

CLK_PERIOD_NS = 20
CLK_PERIOD_PS = 20_000
STRAP_SPI_UI_IN = 0x01 << 5  # MODE=0 (ui_in[7]=0), strap=01 (ui_in[6:5]=01)
STEP_TRIGGER_BIT = 4         # ui_in[4]: DR 0030 spare input used by Engine 0 runner

# DR 0030 pin map on uio[7:0]:
CS0, MOSI, MISO, SCK = 0, 1, 2, 3
W0, W1, W2, W3 = 4, 5, 6, 7
BUS_ROW_MASK = 0xF0

CLASSIFY_ASM = REPO_ROOT / "firmware" / "asm" / "classify_learned.asm"
CLASSIFY_HEX = REPO_ROOT / "firmware" / "build" / "classify_learned.hex"
CLASSIFY_CYCLES = REPO_ROOT / "firmware" / "build" / "classify_learned.cycles.txt"
SUPERVISOR_HEX = REPO_ROOT / "firmware" / "build" / "supervisor.hex"
TEST_SET_JSON = REPO_ROOT / "verification" / "classifier" / "test_set.json"

EXPECTED_WORDS = 243
EXPECTED_TOTAL_CYCLES = 250
EXPECTED_FASTEST_CYCLES_PER_BIT = 14


def start_clock(dut) -> None:
    Clock(dut.clk, CLK_PERIOD_NS, unit="ns").start()


def assemble_words(source: str, name: str = "<inline>") -> list[int]:
    return list(asm.assemble_text(source, source_name=name).words)


def make_eng0_runner_words(slot1_words_256: list[int], cap_base: int = EXPECTED_WORDS) -> list[int]:
    """Assemble a compact Engine 0 architectural runner that keeps `uio_oe == 0`
    on all 8 bidirectional pins (`PIN_UIO_MASK = 0x00` on Engines 0 and 1),
    relays Engine 1's mailbox verdict byte to `uo_out`, and on each toggle of
    `ui_in[4]` resets Engine 1 (`ENG_CTRL = 0x10`), restores Engine 1's mutable
    SRAM words (`PM[1..5]` and `PM[cap_base..255]`) via `SEC_PM_LO` (`0x1F`),
    and starts Engine 1 from `PC = 0` (`ENG_CTRL = 0x12`)."""
    lines = [
        "        LDI   R0, 0x00",
        "        WCTL  ENG_CTRL, R0",
        "        WCTL  PIN_UIO_MASK, R0",
        "        LDI   R0, 0xFF",
        "        WCTL  PIN_UO_MASK, R0",
        "        LDI   R0, 0x10",
        "        WCTL  ENG_CTRL, R0",
        "        LDI   R0, 0x00",
        "        WCTL  PIN_UIO_MASK, R0",
        "        WCTL  PIN_UO_MASK, R0",
        "        OUT   UO_OUT, R0",
        "        MOV   R3, R0",
        "wait_cmd:",
        "        WAIT  63",
        "        RCTL  R0, MBOX_STATUS",
        "        LDI   R1, 0x80",
        "        AND   R0, R1",
        "        BZ    check_step",
        "        RCTL  R0, MBOX_DATA",
        "        OUT   UO_OUT, R0",
        "check_step:",
        "        IN    R0, UI_IN",
        f"        LDI   R1, 0x{1 << STEP_TRIGGER_BIT:02X}",
        "        AND   R0, R1",
        "        MOV   R2, R0",
        "        XOR   R0, R3",
        "        BZ    wait_cmd",
        "        MOV   R3, R2",
        "        LDI   R0, 0x10",
        "        WCTL  ENG_CTRL, R0",
        "        RCTL  R0, MBOX_DATA",
        "        LDI   R0, 0x00",
        "        OUT   UO_OUT, R0",
    ]
    for addr in range(1, 6):
        word = slot1_words_256[addr]
        hi = (word >> 8) & 0xFF
        lo = word & 0xFF
        lines.extend(
            [
                f"        LDI   R0, 0x{hi:02X}",
                "        WCTL  PM_DATA_HI, R0",
                f"        LDI   R0, {addr}",
                "        WCTL  PM_ADDR, R0",
                f"        LDI   R0, 0x{lo:02X}",
                "        WCTL  SEC_PM_LO, R0",
            ]
        )
    lines.extend(
        [
            "        LDI   R0, 0x00",
            "        WCTL  PM_DATA_HI, R0",
            f"        LDI   R2, {cap_base}",
            "        LDI   R1, 1",
            "clr_cap:",
            "        WCTL  PM_ADDR, R2",
            "        WCTL  SEC_PM_LO, R0",
            "        ADD   R2, R1",
            "        BNZ   clr_cap",
            "        LDI   R0, 0x12",
            "        WCTL  ENG_CTRL, R0",
            "        JMP   wait_cmd",
        ]
    )
    words = assemble_words("\n".join(lines) + "\n", name="eng0_classify_runner.asm")
    assert len(words) <= 256, f"Engine 0 runner exceeded 256 words: {len(words)}"
    return words + [0x0000] * (256 - len(words))


async def serial_load_banks(dut, bank_words: dict[int, list[int]]) -> None:
    """Load one or more 256-word SRAM banks over the top-level `MODE = 1`
    serial protocol (`ui_in[7] = 1`, `ui_in[3:2] = bank`, `ui_in[0] = bit`)
    with zero hierarchical backdoor writes, then drop `MODE` to enter run phase."""
    await Timer(1, unit="ns")
    dut.ena.value = 1
    dut.uio_in.value = BUS_ROW_MASK
    dut.ui_in.value = 0x80
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 8)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)

    for bank, words in sorted(bank_words.items()):
        assert len(words) == 256, f"bank {bank} expects 256 words, got {len(words)}"
        prefix = 0x80 | ((bank & 0x3) << 2)
        for word in words:
            for bit in range(15, -1, -1):
                dut.ui_in.value = prefix | ((word >> bit) & 1)
                await RisingEdge(dut.clk)

    dut.ui_in.value = 0x00
    await RisingEdge(dut.clk)  # run_phase rises


def start_bus_oe_guard(dut, *, mask: int = 0xFF):
    """Background continuous-time guard asserting `(uio_oe & mask) == 0` on
    every output-enable transition."""
    violations: list[tuple[int, int]] = []

    async def _guard() -> None:
        while True:
            await ReadOnly()
            raw = dut.uio_oe.value
            if raw.is_resolvable:
                oe = int(raw)
                if (oe & mask) != 0:
                    violations.append((int(get_sim_time("ps")), oe))
            await ValueChange(dut.uio_oe)

    task = cocotb.start_soon(_guard())
    return task, violations


async def run_waveform_on_eng1(
    dut,
    step_state: list[int],
    waveform: traces.Waveform,
) -> tuple[str, int, bool, int]:
    """Trigger one fresh Engine 1 run via `ui_in[4]` and drive `waveform` onto
    DR 0030's unknown-bus pins `uio[7:4]` (`W0..W3`), returning
    `(answer, commit_ns, posted_mbox, raw_mbox_byte)`."""
    tl_times, tl_vals = features.build_bus_timeline(waveform)
    max_edge = waveform.duration_ns // CLK_PERIOD_NS

    await Timer(200, unit="ps")  # ensure outside ReadOnly and off clock edge
    dut.uio_in.value = tl_vals[0]
    step_state[0] ^= 1
    dut.ui_in.value = step_state[0] << STEP_TRIGGER_BIT

    # Wait for Engine 0 to finish restoring PM[1..5] + PM[243..255] and set
    # `eng_run_mask[1] = 1` (`eng1_active` rises 0 -> 1 on edge E0 of Engine 1).
    if int(dut.eng1_active.value) == 1:
        await ValueChange(dut.eng1_active)
    while int(dut.eng1_active.value) == 0:
        await ValueChange(dut.eng1_active)
    t0_ps = int(get_sim_time("ps"))
    t_end_ps = t0_ps + max_edge * CLK_PERIOD_PS + 1_000

    schedule: list[tuple[int, int | None]] = []
    for idx in range(1, len(tl_times)):
        target_ps = t0_ps + tl_times[idx] * 1_000 - 500
        if target_ps >= t_end_ps:
            break
        schedule.append((target_ps, tl_vals[idx]))
    schedule.append((t_end_ps, None))

    for target_ps, next_val in schedule:
        while True:
            if int(dut.mbox_valid.value) & 0x1:
                break
            now_ps = int(get_sim_time("ps"))
            if now_ps >= target_ps:
                if next_val is not None:
                    dut.uio_in.value = next_val
                break
            await First(
                Timer(target_ps - now_ps, unit="ps"),
                ValueChange(dut.mbox_valid),
            )
        if int(dut.mbox_valid.value) & 0x1:
            break

    if int(dut.mbox_valid.value) & 0x1:
        t_mbox_ps = int(get_sim_time("ps"))
        await ReadOnly()
        verdict_byte = int(dut.mbox_data_0.value)
        dest_eng = int(dut.mbox_dest_1.value)
        assert dest_eng == 0, f"Engine 1 mailbox destination must be Engine 0, got {dest_eng}"
        commit_edge = round((t_mbox_ps - t0_ps) / CLK_PERIOD_PS)
        commit_ns = commit_edge * CLK_PERIOD_NS
        if commit_ns <= waveform.duration_ns:
            return features.MBOX_BYTE_VERDICTS[verdict_byte], commit_ns, True, verdict_byte

    return traces.UNKNOWN, waveform.duration_ns, False, 0x00


def line_level(uio_out: int, uio_oe: int, pin: int, pulls: dict[int, str]) -> int:
    level, _ = resolve_pin(
        str((uio_oe >> pin) & 1),
        str((uio_out >> pin) & 1),
        None,
        pulls.get(pin),
    )
    assert level in "01z", level
    return 1 if level == "1" else 0


def build_multi_slot_flash(boot_words: list[int], slots: dict[int, bytes]) -> bytes:
    boot_img = mkflash.build(boot_words)
    max_slot = max([0] + list(slots.keys()))
    total_len = max(1024, (max_slot + 1) * mkflash.SLOT_BYTES)
    image = bytearray([mkflash.ERASED]) * total_len
    image[0 : len(boot_img)] = boot_img
    for slot_idx, raw_slot in sorted(slots.items()):
        assert slot_idx >= 1 and len(raw_slot) == mkflash.SLOT_BYTES
        at = slot_idx * mkflash.SLOT_BYTES
        image[at : at + mkflash.SLOT_BYTES] = raw_slot
    return bytes(image)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@cocotb.test()
async def test_static_budget_generator_and_shared_mailbox_encoding(dut):
    """`classify_learned.asm` fits in one engine (`243 <= 256` words), matches
    `gen_classify_learned.py --check`, `classify_learned.hex`, and
    `classify_learned.cycles.txt`, drives zero pins, and shares DR 0030 /
    `supervisor.asm`'s exact mailbox verdict byte encoding."""
    start_clock(dut)
    assert CLASSIFY_ASM.is_file(), f"missing {CLASSIFY_ASM}"
    assert CLASSIFY_HEX.is_file(), f"missing {CLASSIFY_HEX}"
    assert CLASSIFY_CYCLES.is_file(), f"missing {CLASSIFY_CYCLES}"

    assert gen_classify_learned.main(["--check"]) == 0
    prog = asm.assemble_file(CLASSIFY_ASM)
    committed_words = parse_hex_image(CLASSIFY_HEX)
    assert list(prog.words) == committed_words
    assert len(committed_words) == EXPECTED_WORDS <= mkflash.WORDS, (
        f"expected {EXPECTED_WORDS} <= {mkflash.WORDS} words, got {len(committed_words)}"
    )
    cyc_text = CLASSIFY_CYCLES.read_text(encoding="utf-8")
    assert total_cycles(cyc_text) == prog.total_cycles == EXPECTED_TOTAL_CYCLES

    # Passive bus-listener contract: zero writes to UIO_DIR, UIO_OD, or UIO_OUT.
    for ins in prog.instructions:
        assert ins.mnemonic not in ("WCTL",) or (prog.words[ins.addr] & 0xFF) not in (0x00, 0x01), (
            f"classifier must never write UIO_DIR or UIO_OD: pc={ins.addr}"
        )
        if ins.mnemonic == "OUT":
            port = (prog.words[ins.addr] >> 8) & 0x3
            assert port != 0x3, f"classifier must never write UIO_OUT: pc={ins.addr}"

    assert features.VERDICT_MBOX_BYTES == {
        "uart": 0x02,
        "can": 0x04,
        "i2c": 0x05,
        "spi": 0x06,
        "ws2812": 0x80,
        "unknown": 0xC0,
    }
    dut._log.info(
        f"classify_learned.asm: {len(committed_words)} / {mkflash.WORDS} words "
        f"({mkflash.WORDS - len(committed_words)} in-SRAM capture slots PM[{len(committed_words)}..255]), "
        f"total_cycles={prog.total_cycles}"
    )
    await ClockCycles(dut.clk, 2)


@cocotb.test()
async def test_cold_powerup_spi_flash_integration_with_supervisor(dut):
    """End-to-end cold power-up (`MODE = 0`, strap `ui_in[6:5] = 01`, zero
    testbench SRAM writes):
      1. Boot ROM loads `supervisor.hex` (Slot 0) into Engine 0.
      2. `supervisor.asm` loads `classify_learned.hex` (Slot 1) into Engine 1
         with `PIN_UIO_MASK = 0x00` and `PIN_UO_MASK = 0x00`.
      3. Driving I2C traffic on `W0..W3` (`uio[7:4]`) causes Engine 1 to post
         `0x05` (`i2c`) to Engine 0's mailbox -> `supervisor.asm` loads Slot 5
         into Engine 2 with `PIN_UIO_MASK = 0xF0`, and Engine 2 drives its
         canary signature `0x50` on `uio[7:4]`.
      4. Driving WS2812 traffic (`0x80`) and quiet unknown traffic (`0xC0`)
         deliver their exact non-zero mailbox bytes to Engine 0, which treats
         `slot = 0` as a safe target stop keeping `uio_oe[7:4] == 0`."""
    start_clock(dut)
    sup_words = parse_hex_image(SUPERVISOR_HEX)
    cls_words = parse_hex_image(CLASSIFY_HEX)
    slot1_bytes = mkflash.build_image(cls_words)

    # Canary responder in Slot 5 (I2C slot): drives 0x50 push-pull on uio[7:4]
    # once supervisor grants Engine 2 PIN_UIO_MASK = 0xF0.
    slot5_canary = assemble_words(
        """
        LDI   R0, 0x50
        OUT   UIO_OUT, R0
        LDI   R1, 0xF0
        WCTL  UIO_DIR, R1
hold_canary:
        NOP
        JMP   hold_canary
        """,
        name="slot5_i2c_canary.asm",
    )
    flash_bytes = build_multi_slot_flash(
        sup_words,
        {1: slot1_bytes, 5: mkflash.build_image(slot5_canary)},
    )

    # Pick deterministic validation traces for i2c and ws2812 (plus quiet idle for unknown).
    _, val_traces = split.carve(generate.generate(generate.TRAIN))
    host_model = models.score_table(models.load()["score_table_firmware"])
    i2c_wf = next(
        t.waveform() for t in val_traces
        if t.label == "i2c" and host_model.classify(t.waveform())[0] == "i2c"
    )
    ws_wf = next(
        t.waveform() for t in val_traces
        if t.label == "ws2812" and host_model.classify(t.waveform())[0] == "ws2812"
    )
    idle_wf = traces.make_trace("cold-idle", "unknown", [(1, [])], 5_200_000).waveform()

    for case_name, wf, expected_byte, expect_eng2_canary in (
        ("i2c->slot5", i2c_wf, features.VERDICT_MBOX_BYTES["i2c"], True),
        ("ws2812->0x80", ws_wf, features.VERDICT_MBOX_BYTES["ws2812"], False),
        ("unknown->0xC0", idle_wf, features.VERDICT_MBOX_BYTES["unknown"], False),
    ):
        pulls = {CS0: "up", W0: "up", W1: "up", W2: "up", W3: "up"}
        pads = UioPads(dut, pulls=pulls, name=f"board-{case_name}")
        flash = SpiFlashModel(flash_bytes)
        bus_oe_violations: list[tuple[int, int]] = []

        await Timer(1, unit="ns")
        dut.ena.value = 1
        dut.ui_in.value = STRAP_SPI_UI_IN
        dut.rst_n.value = 0
        await ClockCycles(dut.clk, 10)
        pads.start()
        tl_times, tl_vals = features.build_bus_timeline(wf)
        for pin in (W0, W1, W2, W3):
            pads.drive(pin, (tl_vals[0] >> pin) & 1)

        await RisingEdge(dut.clk)
        dut.rst_n.value = 1
        await RisingEdge(dut.clk)

        async def _flash_driver() -> None:
            while True:
                await First(
                    ValueChange(dut.uio_out),
                    ValueChange(dut.uio_oe),
                    ValueChange(dut.uo_out),
                )
                await ReadOnly()
                t_ns = float(get_sim_time("ns"))
                out_v = int(dut.uio_out.value)
                oe_v = int(dut.uio_oe.value)
                if not expect_eng2_canary and (oe_v & BUS_ROW_MASK) != 0:
                    bus_oe_violations.append((int(get_sim_time("ps")), oe_v))
                flash.step(
                    t_ns,
                    line_level(out_v, oe_v, CS0, pulls),
                    line_level(out_v, oe_v, SCK, pulls),
                    line_level(out_v, oe_v, MOSI, pulls),
                )
                pending = flash.miso(t_ns + CLK_PERIOD_NS)
                await Timer(1, unit="ns")
                if pending is None:
                    pads.release(MISO)
                else:
                    pads.drive(MISO, pending)

        ftask = cocotb.start_soon(_flash_driver())
        try:
            # Wait for boot ROM (58,793 cyc) + supervisor Slot-1 load (~52,500 cyc)
            # to start Engine 1 (`eng1_active == 1`).
            while int(dut.eng1_active.value) == 0:
                await ValueChange(dut.eng1_active)
            t0_ps = int(get_sim_time("ps"))
            for bank_name, pm in (
                ("eng0", dut.u_prog_mem),
                ("eng1", dut.u_eng1_pm),
                ("eng2", dut.u_eng2_pm),
                ("eng3", dut.u_eng3_pm),
            ):
                assert int(pm.serial_loaded.value) == 0, f"{bank_name} used serial load"
            assert int(dut.uio_mask_1.value) == 0x00 and int(dut.uo_mask_1.value) == 0x00
            assert (int(dut.uio_oe.value) & BUS_ROW_MASK) == 0

            # Drive unknown-bus waveform on W0..W3 via UioPads until Engine 1 posts MBOX_DATA.
            for idx in range(1, len(tl_times)):
                target_ps = t0_ps + tl_times[idx] * 1_000 - 500
                while True:
                    if int(dut.mbox_valid.value) & 0x1:
                        break
                    now_ps = int(get_sim_time("ps"))
                    if now_ps >= target_ps:
                        v = tl_vals[idx]
                        for pin in (W0, W1, W2, W3):
                            pads.drive(pin, (v >> pin) & 1)
                        break
                    await First(
                        Timer(target_ps - now_ps, unit="ps"),
                        ValueChange(dut.mbox_valid),
                    )
                if int(dut.mbox_valid.value) & 0x1:
                    break

            while (int(dut.mbox_valid.value) & 0x1) == 0:
                await ValueChange(dut.mbox_valid)
            await ReadOnly()
            got_byte = int(dut.mbox_data_0.value)
            assert got_byte == expected_byte, (
                f"{case_name}: expected mailbox byte 0x{expected_byte:02X}, got 0x{got_byte:02X}"
            )
            assert (int(dut.uio_oe.value) & BUS_ROW_MASK) == 0
            await Timer(1, unit="ns")

            # Release testbench bus drivers before Engine 2 takes ownership on Slot 5.
            for pin in (W0, W1, W2, W3):
                pads.release(pin)

            if expect_eng2_canary:
                await ClockCycles(dut.clk, 56_000)
                await ReadOnly()
                assert (int(dut.eng_run_mask.value) & 0b0100) != 0, "Engine 2 did not start Slot 5"
                assert int(dut.uio_mask_2.value) == BUS_ROW_MASK
                assert (int(dut.uio_oe.value) & BUS_ROW_MASK) == BUS_ROW_MASK
                assert (int(dut.uio_out.value) & BUS_ROW_MASK) == 0x50
            else:
                await ClockCycles(dut.clk, 200)
                await ReadOnly()
                assert (int(dut.eng_run_mask.value) & 0b1100) == 0
                assert (int(dut.uio_oe.value) & BUS_ROW_MASK) == 0
                assert bus_oe_violations == [], f"bus row driven in {case_name}: {bus_oe_violations}"
        finally:
            ftask.kill()
            pads.stop()
            pads.assert_no_contention()
            assert flash.violations == [], f"flash violations in {case_name}: {flash.violations}"

        dut._log.info(f"cold power-up {case_name}: mailbox byte 0x{expected_byte:02X} verified")


@cocotb.test()
async def test_rtl_fastest_bit_rate_measurement_and_post_halt_invariance(dut):
    """Directly measure on `tt_um_2amlogic_protocol_emulator`:
      * Words used: `243` of `256` words (`94.9%`, leaving `13` capture words).
      * Fastest bit rate followed without dropping an NRZ alternating edge on
        `W2` (`uio[6]`): **`14` core clock cycles per bit** (`3.571 Mbit/s` NRZ
        at the `50 MHz` / `20.0 ns` nominal clock target of the Tiny Tapeout
        LibreLane `3.1.0rc1` post-route OpenSTA / final-SDC sign-off flow,
        `flow/run-sta-post-route-sweep.sh` record
        `sta-corner-sweep/20261212-021630-420f513`, unconfirmed on silicon per
        target-spec row 4), whereas `13` cycles/bit aliases across the
        14-cycle change-capture stride.
      * Post-`HALT` invariance: once Engine 1 emits its verdict byte and
        executes `HALT`, arbitrary subsequent wire toggles and multi-thousand-
        cycle quiet tails never modify `uo_out`, `mbox_data_0`, or `uio_oe`."""
    start_clock(dut)
    cls_words = parse_hex_image(CLASSIFY_HEX)
    cls_256 = cls_words + [0x0000] * (256 - len(cls_words))
    eng0_256 = make_eng0_runner_words(cls_256)

    guard_task, oe_violations = start_bus_oe_guard(dut, mask=0xFF)
    try:
        await serial_load_banks(dut, {0: eng0_256, 1: cls_256})
        step_state = [0]

        def make_nrz_alternating_waveform(cycles_per_bit: int, n_edges: int = 13) -> traces.Waveform:
            # Start first edge at cycle 35 (700 ns), aligned cleanly between
            # Engine 1's quiet polls (edges 20, 27, 34 -> edge 41 catches edge 0!).
            t0_ns = 35 * CLK_PERIOD_NS
            edges = []
            lvl = 1
            for k in range(n_edges):
                lvl ^= 1
                edges.append((t0_ns + k * cycles_per_bit * CLK_PERIOD_NS, lvl))
            dur_ns = t0_ns + (n_edges + 40) * cycles_per_bit * CLK_PERIOD_NS + 700_000
            return traces.make_trace(
                f"nrz-{cycles_per_bit}cyc",
                "unknown",
                [(1, []), (1, []), (1, edges), (1, [])],
                dur_ns,
            ).waveform()

        observed_counts: dict[int, int] = {}
        for cyc_per_bit in (16, 15, 14, 13, 12):
            wf = make_nrz_alternating_waveform(cyc_per_bit, n_edges=13)
            await run_waveform_on_eng1(dut, step_state, wf)
            await ClockCycles(dut.clk, 10)
            await ReadOnly()

            # Read back the 13 in-SRAM capture words PM[243..255] of Engine 1's
            # behavioural SRAM macro to count how many distinct alternating edges
            # were captured before burst scoring.
            captured_words = [
                int(dut.u_eng1_pm.u_sram.i_SRAM_1P_behavioral_bm_bist.memory[EXPECTED_WORDS + k].value)
                for k in range(256 - EXPECTED_WORDS)
            ]
            non_zero = [w for w in captured_words if w != 0]
            buses = [(w >> 8) & 0xF0 for w in non_zero]
            alternating_ok = (
                len(non_zero) == 13
                and all(
                    buses[k] == (0xB0 if k % 2 == 0 else 0xF0)
                    for k in range(13)
                )
            )
            observed_counts[cyc_per_bit] = len(non_zero) if alternating_ok else len(non_zero) - 100
            await Timer(1, unit="ns")

        assert observed_counts[16] == 13, observed_counts
        assert observed_counts[15] == 13, observed_counts
        assert observed_counts[14] == 13, observed_counts
        assert observed_counts[13] < 13, f"13 cyc/bit must alias below 14-cycle stride: {observed_counts}"
        assert observed_counts[12] < 13, f"12 cyc/bit must alias below 14-cycle stride: {observed_counts}"

        # Post-HALT quiet-tail & noisy-tail invariance proof on RTL (justifies
        # stopping multi-hundred-ms traces such as 500 ms idle lines as soon as
        # Engine 1 posts MBOX_DATA and executes HALT: once `u_eng1_core.halted`
        # is 1, the core fetches and executes nothing until reset, so trailing
        # quiet or noisy stretches cannot alter the committed answer):
        await ClockCycles(dut.clk, 90)
        await ReadOnly()
        latched_uo = int(dut.uo_out.value)
        latched_mbox = int(dut.mbox_data_0.value)
        assert latched_uo == latched_mbox != 0
        assert int(dut.u_eng1_core.halted.value) == 1
        await Timer(1, unit="ns")

        for toggle_val in (0x00, 0xF0, 0x50, 0xA0, 0xF0):
            dut.uio_in.value = toggle_val
            await ClockCycles(dut.clk, 500)
            await ReadOnly()
            assert int(dut.uo_out.value) == latched_uo
            assert int(dut.mbox_data_0.value) == latched_mbox
            assert int(dut.u_eng1_core.halted.value) == 1
            assert int(dut.uio_oe.value) == 0x00
            await Timer(1, unit="ns")

        assert oe_violations == [], f"unexpected uio_oe drives: {oe_violations}"
        dut._log.info(
            f"RTL measurements: words_used={len(cls_words)}/{mkflash.WORDS}, "
            f"fastest_bit_rate={EXPECTED_FASTEST_CYCLES_PER_BIT} cycles/bit NRZ "
            "(3.571 Mbit/s at 50 MHz / 20.0 ns Tiny Tapeout LibreLane 3.1.0rc1 "
            "OpenSTA / final-SDC sign-off clock, unconfirmed on silicon)"
        )
    finally:
        guard_task.kill()


@cocotb.test()
async def test_frozen_test_set_1400_trace_rtl_parity_and_negative_control(dut):
    """Run all `1,400` frozen `test` traces (`generate.generate("test")`,
    verified against `test_set.json`) on RTL Engine 1 (`u_eng1_core` +
    `u_eng1_pm`), asserting continuous `uio_oe == 0x00`, `1,400 / 1,400` exact
    answer and cycle-exact `commit_ns` parity against the committed quantised
    host `ScoreTable`, JSONL scorer round-trip compatibility, and a failing
    corrupted-weight negative control on RTL."""
    start_clock(dut)

    test_traces = generate.generate(generate.TEST)
    pinned_sha = json.loads(TEST_SET_JSON.read_text(encoding="utf-8"))["sets"]["test"]["sha256"]
    assert traces.set_digest(test_traces) == pinned_sha, (
        "regenerated test split does not match frozen test_set.json SHA-256"
    )
    assert len(test_traces) == 1400

    doc = models.load()
    spec = doc["score_table_firmware"]
    host_model = models.score_table(spec)

    cls_words = parse_hex_image(CLASSIFY_HEX)
    cls_256 = cls_words + [0x0000] * (256 - len(cls_words))
    eng0_256 = make_eng0_runner_words(cls_256)

    guard_task, oe_violations = start_bus_oe_guard(dut, mask=0xFF)
    try:
        await serial_load_banks(dut, {0: eng0_256, 1: cls_256})
        step_state = [0]

        rtl_results: list[score.Result] = []
        host_results: list[score.Result] = []
        answer_mismatches: list[tuple[str, str, str]] = []
        commit_mismatches: list[tuple[str, int, int]] = []
        posted_count = 0

        for idx, tr in enumerate(test_traces):
            wf = tr.waveform()
            host_ans, host_commit = host_model.classify(wf)
            rtl_ans, rtl_commit, posted, raw_byte = await run_waveform_on_eng1(
                dut, step_state, wf
            )
            if posted:
                posted_count += 1
                assert raw_byte == features.VERDICT_MBOX_BYTES[rtl_ans]
            if rtl_ans != host_ans:
                answer_mismatches.append((tr.trace_id, rtl_ans, host_ans))
            if rtl_commit != host_commit:
                commit_mismatches.append((tr.trace_id, rtl_commit, host_commit))

            rtl_results.append(score.Result(tr.trace_id, rtl_ans, rtl_commit))
            host_results.append(score.Result(tr.trace_id, host_ans, host_commit))

            if (idx + 1) % 350 == 0:
                # Spot-check that Engine 0 also mirrored the last posted byte to uo_out.
                if posted:
                    await ClockCycles(dut.clk, 90)
                    await ReadOnly()
                    assert int(dut.uo_out.value) == raw_byte
                    await Timer(1, unit="ns")
                dut._log.info(
                    f"RTL frozen test parity progress: {idx + 1}/{len(test_traces)} traces "
                    f"(answer_mismatches={len(answer_mismatches)}, commit_mismatches={len(commit_mismatches)})"
                )

        assert oe_violations == [], f"uio_oe non-zero during 1,400-trace RTL run: {oe_violations[:5]}"
        assert answer_mismatches == [], (
            f"RTL vs host answer mismatches ({len(answer_mismatches)}): {answer_mismatches[:10]}"
        )
        assert commit_mismatches == [], (
            f"RTL vs host commit_ns mismatches ({len(commit_mismatches)}): {commit_mismatches[:10]}"
        )

        # Round-trip RTL results through score.py's JSONL interface in $TMPDIR.
        with tempfile.TemporaryDirectory() as tmpdir:
            jsonl_path = Path(tmpdir) / "rtl_classify_learned_test.jsonl"
            score.write_results(rtl_results, jsonl_path)
            parsed_rtl = score.read_results_from(jsonl_path)
        assert parsed_rtl == rtl_results == host_results
        rtl_report = score.score(test_traces, parsed_rtl)
        host_report = score.score(test_traces, host_results)
        assert rtl_report.matrix == host_report.matrix
        assert rtl_report.wrong == host_report.wrong

        dut._log.info(
            f"RTL frozen test parity PASS: {len(test_traces)}/{len(test_traces)} exact answer "
            f"& commit_ns matches (explicit mailbox writes={posted_count}, "
            f"watch-window timeouts={len(test_traces) - posted_count}, uio_oe violations=0)"
        )

        # Negative control on RTL: corrupting class-0 weights & margin in an
        # in-memory firmware image MUST fail parity against the committed host model.
        bad_spec = copy.deepcopy(spec)
        bad_spec["margin"] = 3
        bad_spec["bias"][0] = 1
        for col in range(spec["columns"]):
            bad_spec["weights"][0][col] = 1
        bad_words = list(
            asm.assemble_text(
                gen_classify_learned.generate(bad_spec),
                source_name="bad_classify_learned.asm",
            ).words
        )
        bad_256 = bad_words + [0x0000] * (256 - len(bad_words))
        bad_eng0_256 = make_eng0_runner_words(bad_256)

        await serial_load_banks(dut, {0: bad_eng0_256, 1: bad_256})
        bad_step = [0]
        control_slice = test_traces[::35]  # 40 traces spanning every class & unknown kind
        bad_mismatches = 0
        for tr in control_slice:
            wf = tr.waveform()
            host_ans, _ = host_model.classify(wf)
            bad_ans, _, _, _ = await run_waveform_on_eng1(dut, bad_step, wf)
            if bad_ans != host_ans:
                bad_mismatches += 1
        assert oe_violations == [], f"uio_oe non-zero during negative control: {oe_violations[:5]}"
        assert bad_mismatches > 0, (
            "RTL negative control failed to detect corrupted firmware weights"
        )
        dut._log.info(
            f"RTL corrupted-weight negative control PASS: caught {bad_mismatches}/{len(control_slice)} mismatches"
        )
    finally:
        guard_task.kill()
