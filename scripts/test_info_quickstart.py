#!/usr/bin/env python3
"""Parse and execute docs/info.md's "How to test" quick-start steps on the RTL (#981).

Verifies:
  1. `docs/info.md` "## How to test" states an unambiguous, complete pin and
     clock-edge recipe for Engine 0 serial loading:
       - explicitly specifies `ui_in[3:2] = 00` (Engine 0 bank select, DR 0027);
       - includes a terminating `HALT` (`0xF000`) after `LDI R0, 0xA5` (`0x10A5`)
         and `OUT UO_OUT, R0` (`0xA200`) so execution never runs into unloaded
         SRAM;
       - explicitly includes the 1st post-reset rising clock edge that latches
         `MODE` (`ui_in[7] = 1`, `!started` branch in `rtl/protocol_program_memory.v`)
         before shifting the `16 * len(words)` program bits MSB-first on `ui_in[0]`;
       - drops `ui_in[7]` on its own clock edge (`run_phase` entry, edge 0) and
         states the exact run-phase edge (`3`) at which `uo_out` reaches `0xA5`
         and holds `0xA5` across subsequent clocks until reset;
       - does not claim `test/test.py` and `verification/test_protocol_emulator.py`
         run only that exact short demo "byte-for-byte" while describing longer
         programs below.
  2. Cycle-exact pure-Python load-phase + `verification/reference_models/isa.py`
     execution of the exact pin steps parsed from `docs/info.md`.
  3. 4-state Icarus Verilog (`iverilog -g2012 -DFUNCTIONAL=1`) simulation of the
     actual RTL (`tt_um_2amlogic_protocol_emulator` + `protocol_core` +
     `protocol_program_memory` + `protocol_boot_rom` + `protocol_engine_shim` +
     vendored `RM_IHPSG13_1P_1024x16_c2_bm_bist`) playing the exact parsed pin
     values and edge counts, confirming `uo_out == 0x00` on run edges `0, 1, 2`,
     `uo_out == 0xA5` on run edge `3`, and `uo_out == 0xA5` (`uio_oe == 0x00`,
     zero `x`/`z` bits) across all `hold_edges` subsequent clocks (even when
     unloaded SRAM words `3..255` contain non-zero / prior instructions).
  4. Negative controls (both Python model and 4-state RTL):
       - omitting the post-reset `MODE`-latch edge drops a bit and never commits
         the last word;
       - driving `ui_in[3:2] != 00` disables Engine 0 `load_en`;
       - omitting `HALT` (`0xF000`) runs off into unloaded SRAM and fails to
         hold `0xA5`.

Standard library only; wired into `scripts/lint-manifest.txt`.

    python3 scripts/test_info_quickstart.py [--allow-no-iverilog]
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "verification" / "reference_models"))
import isa as isa_model  # noqa: E402

ALLOW_NO_IVERILOG = False

RTL_SOURCES = (
    "src/tt_um_2amlogic_protocol_emulator.v",
    "rtl/protocol_core.v",
    "rtl/protocol_boot_rom.v",
    "rtl/protocol_program_memory.v",
    "rtl/protocol_engine_shim.v",
    "rtl/protocol_extension.v",
    "rtl/vendor/RM_IHPSG13_1P_1024x16_c2_bm_bist.v",
    "rtl/vendor/RM_IHPSG13_1P_core_behavioral_bm_bist.v",
)

WORD_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
}


@dataclass(frozen=True)
class QuickstartSpec:
    words: tuple[int, ...]
    bank_bits: int
    reset_clocks: int
    mode_latch_edges: int
    shift_bits: int
    mode_drop_edges: int
    target_uo_out: int
    edges_after_mode_drop_to_target: int
    hold_clocks: int
    mentions_bank_00: bool
    has_false_byte_for_byte_claim: bool


def extract_how_to_test_section(info_text: str) -> str:
    m = re.search(r"^## How to test\s*$([\s\S]*?)(?=^## |\Z)", info_text, re.M)
    if not m:
        raise ValueError("docs/info.md missing `## How to test` section")
    return m.group(1)


def _int_from_token(tok: str) -> int:
    low = tok.lower().replace(",", "")
    if low in WORD_WORDS:
        return WORD_WORDS[low]
    return int(low)


def parse_quickstart_from_info(info_text: str) -> QuickstartSpec:
    """Extract the exact quick-start program, pin values, and edge counts from prose."""
    section = extract_how_to_test_section(info_text)
    lead = section.split("\n- `", 1)[0]

    enc_m = re.search(r"encoded\s+([^.]+)", lead)
    if not enc_m:
        raise ValueError("`## How to test` does not state encoded instruction words")
    words = tuple(int(h, 16) for h in re.findall(r"0x[0-9A-Fa-f]{4}", enc_m.group(1)))
    if not words:
        raise ValueError("no 16-bit hex words parsed after `encoded` in `## How to test`")

    mentions_bank_00 = bool(
        re.search(r"ui_in\[3:2\]`\s*=\s*`?00|ui_in\[3:2\]\s*=\s*00", lead)
    )
    bank_m = re.search(r"ui_in\[3:2\]`?\s*=\s*`?([01]{2})", lead)
    bank_bits = int(bank_m.group(1), 2) if bank_m else 0

    rst_m = re.search(r"(\d+|one|two|three|four)\s+clocks?\s+with\s+`?rst_n`?\s+low", lead, re.I)
    if not rst_m:
        rst_m = re.search(r"`?rst_n`?\s+low\s+for\s+(\d+|one|two|three|four)\s+clocks?", lead, re.I)
    reset_clocks = _int_from_token(rst_m.group(1)) if rst_m else 10

    latch_m = re.search(
        r"clock\s+`?(\d+|one)`?\s+(?:rising\s+)?(?:clock\s+)?edges?[^.\n]*latch(?:es|ing)?\s+`?MODE`?",
        lead,
        re.I,
    )
    mode_latch_edges = _int_from_token(latch_m.group(1)) if latch_m else 0

    shift_m = re.search(r"shift(?:\s+the)?\s+`?(\d+)`?\s+bits", lead, re.I)
    if not shift_m:
        raise ValueError("`## How to test` does not state shifted bit count")
    shift_bits = int(shift_m.group(1))

    target_m = re.search(
        r"`uo_out`\s+reads\s+`(0x[0-9A-Fa-f]{2})`\s+`?(\d+|one|two|three|four)`?\s+clocks?\s+later",
        lead,
        re.I,
    )
    if not target_m:
        raise ValueError("`## How to test` does not state `uo_out reads 0x.. N clocks later`")
    target_uo_out = int(target_m.group(1), 16)
    edges_to_target = _int_from_token(target_m.group(2))

    hold_m = re.search(r"holds(?:\s+`0x[0-9A-Fa-f]{2}`)?[^.\n]*?(\d+)\s+(?:further\s+|additional\s+|more\s+)?clocks", lead, re.I)
    hold_clocks = int(hold_m.group(1)) if hold_m else 64

    has_false_b4b = "Two committed cocotb benches do exactly this, byte-for-byte" in section

    return QuickstartSpec(
        words=words,
        bank_bits=bank_bits,
        reset_clocks=reset_clocks,
        mode_latch_edges=mode_latch_edges,
        shift_bits=shift_bits,
        mode_drop_edges=1,
        target_uo_out=target_uo_out,
        edges_after_mode_drop_to_target=edges_to_target,
        hold_clocks=hold_clocks,
        mentions_bank_00=mentions_bank_00,
        has_false_byte_for_byte_claim=has_false_b4b,
    )


def build_pin_steps(spec: QuickstartSpec) -> list[tuple[int, int]]:
    """Build `(rst_n, ui_in)` pairs — one entry per rising clock edge."""
    steps: list[tuple[int, int]] = []
    mode_base = 0x80 | ((spec.bank_bits & 0x3) << 2)
    for _ in range(spec.reset_clocks):
        steps.append((0, mode_base))
    for _ in range(spec.mode_latch_edges):
        steps.append((1, mode_base))

    bitstream = [(w >> b) & 1 for w in spec.words for b in range(15, -1, -1)]
    for i in range(spec.shift_bits):
        bit = bitstream[i] if i < len(bitstream) else 0
        steps.append((1, mode_base | bit))

    for _ in range(spec.mode_drop_edges):
        steps.append((1, 0x00))

    total_run_edges = spec.edges_after_mode_drop_to_target + spec.hold_clocks
    for _ in range(total_run_edges):
        steps.append((1, 0x00))
    return steps


def simulate_python_model(steps: list[tuple[int, int]]) -> list[int | None]:
    """Cycle-exact Python model of Engine 0's `protocol_program_memory` + `isa.Machine`.

    Returns `uo_out` (0..255) after each clock edge, or `None` once execution
    attempts to fetch/execute an unloaded SRAM word (`isa.ModelError`).
    """
    committed: list[int] = []
    started = False
    load_active = False
    run_phase = False
    shift_reg = 0
    bit_cnt = 0
    wr_addr = 0
    full = False
    pm_crc = 0

    machine: isa_model.Machine | None = None
    hit_uninitialized = False
    uo_trace: list[int | None] = []

    def crc16_word(crc_in: int, word: int) -> int:
        c = crc_in
        for i in range(15, -1, -1):
            c = ((c << 1) & 0xFFFF) ^ (0x1021 if (((c >> 15) ^ ((word >> i) & 1)) & 1) else 0)
        return c

    for rst_n, ui_in in steps:
        if rst_n == 0:
            committed = []
            started = False
            load_active = False
            run_phase = False
            shift_reg = 0
            bit_cnt = 0
            wr_addr = 0
            full = False
            pm_crc = 0
            machine = None
            hit_uninitialized = False
            uo_trace.append(0)
            continue

        mode_pin = (ui_in >> 7) & 1
        load_en = ((ui_in >> 2) & 0x3) == 0
        serial_in = ui_in & 1

        if not started:
            started = True
            if mode_pin:
                load_active = True
            else:
                run_phase = True
        elif load_active:
            if not mode_pin:
                load_active = False
                run_phase = True
                if committed:
                    machine = isa_model.Machine(committed)
                else:
                    machine = None
            elif load_en:
                load_word = ((shift_reg << 1) | serial_in) & 0xFFFF
                shift_reg = load_word
                if bit_cnt == 15:
                    if not full:
                        committed.append(load_word)
                        pm_crc = crc16_word(pm_crc, load_word)
                        if wr_addr == 255:
                            full = True
                        else:
                            wr_addr += 1
                    bit_cnt = 0
                else:
                    bit_cnt += 1
        elif run_phase:
            if machine is None:
                hit_uninitialized = True
            elif not hit_uninitialized:
                try:
                    machine.step(ui_in=ui_in, uio_in=0)
                except isa_model.ModelError:
                    hit_uninitialized = True

        if hit_uninitialized:
            uo_trace.append(None)
        elif run_phase:
            uo_trace.append(0 if machine is None else machine.row.uo_out)
        else:
            sel = (ui_in >> 1) & 1
            uo_trace.append(((pm_crc >> 8) & 0xFF) if sel else (pm_crc & 0xFF))

    return uo_trace


def find_iverilog() -> tuple[str, str] | None:
    iv = shutil.which("iverilog") or (
        "/opt/homebrew/bin/iverilog" if Path("/opt/homebrew/bin/iverilog").is_file() else None
    )
    vvp = shutil.which("vvp") or (
        "/opt/homebrew/bin/vvp" if Path("/opt/homebrew/bin/vvp").is_file() else None
    )
    if iv and vvp:
        return iv, vvp
    return None


def simulate_rtl_iverilog(
    steps: list[tuple[int, int]],
    *,
    pre_dirty_program: tuple[int, ...] = (0x0000, 0x0000, 0x1055, 0xA200, 0xF000),
) -> list[tuple[str, str]]:
    """Run `steps` on the actual 4-state RTL in Icarus Verilog after pre-loading `pre_dirty_program`.

    Pre-loading `pre_dirty_program` models realistic non-empty SRAM contents (SRAM has no reset
    pin) while words beyond `len(pre_dirty_program)` stay 4-state `16'hxxxx`.
    Returns `(uo_out_bin8, uio_oe_bin8)` after each rising edge of `steps`.
    """
    tools = find_iverilog()
    if tools is None:
        raise RuntimeError("iverilog/vvp not available")
    iverilog_bin, vvp_bin = tools

    pre_steps: list[tuple[int, int]] = [(0, 0x80)] * 4 + [(1, 0x80)]
    for w in pre_dirty_program:
        for b in range(15, -1, -1):
            pre_steps.append((1, 0x80 | ((w >> b) & 1)))

    with tempfile.TemporaryDirectory(prefix="info_quickstart_rtl_") as tmp_s:
        tmp = Path(tmp_s)
        vec_lines = [f"{r:1b}_{u:08b}" for r, u in (pre_steps + steps)]
        vec_path = tmp / "steps.vec"
        vec_path.write_text("\n".join(vec_lines) + "\n", encoding="utf-8")

        tb_v = tmp / "tb_quickstart.v"
        total_n = len(pre_steps) + len(steps)
        pre_n = len(pre_steps)
        tb_v.write_text(
            f"""`timescale 1ns/1ps
module tb_quickstart;
  reg  [7:0] ui_in;
  wire [7:0] uo_out;
  reg  [7:0] uio_in;
  wire [7:0] uio_out;
  wire [7:0] uio_oe;
  reg        ena;
  reg        clk;
  reg        rst_n;

  tt_um_2amlogic_protocol_emulator dut (
      .ui_in  (ui_in),
      .uo_out (uo_out),
      .uio_in (uio_in),
      .uio_out(uio_out),
      .uio_oe (uio_oe),
      .ena    (ena),
      .clk    (clk),
      .rst_n  (rst_n)
  );

  reg [8:0] vec [0:{total_n - 1}];
  integer i;

  initial begin
    $readmemb("{vec_path.as_posix()}", vec);
    clk    = 1'b0;
    ena    = 1'b1;
    uio_in = 8'h00;
    rst_n  = 1'b0;
    ui_in  = 8'h80;
    #5;
    for (i = 0; i < {total_n}; i = i + 1) begin
      rst_n = vec[i][8];
      ui_in = vec[i][7:0];
      #5;
      clk = 1'b1;
      #5;
      if (i >= {pre_n}) begin
        $display("EDGE %0d UO=%b OE=%b", i - {pre_n}, uo_out, uio_oe);
      end
      clk = 1'b0;
    end
    $finish;
  end
endmodule
""",
            encoding="utf-8",
        )

        vvp_out = tmp / "sim.vvp"
        cmd_compile = [
            iverilog_bin,
            "-g2012",
            "-DFUNCTIONAL=1",
            "-s",
            "tb_quickstart",
            "-o",
            str(vvp_out),
            str(tb_v),
            *(str(REPO_ROOT / rel) for rel in RTL_SOURCES),
        ]
        c_res = subprocess.run(cmd_compile, capture_output=True, text=True)
        if c_res.returncode != 0:
            raise AssertionError(f"iverilog compile failed:\n{c_res.stderr}")

        r_res = subprocess.run([vvp_bin, str(vvp_out)], capture_output=True, text=True, cwd=tmp)
        if r_res.returncode != 0:
            raise AssertionError(f"vvp execution failed:\n{r_res.stderr}\n{r_res.stdout}")

    out: list[tuple[str, str]] = []
    for ln in r_res.stdout.splitlines():
        m = re.fullmatch(r"EDGE\s+(\d+)\s+UO=([01xzXZ]{8})\s+OE=([01xzXZ]{8})", ln.strip())
        if m:
            out.append((m.group(2).lower(), m.group(3).lower()))
    if len(out) != len(steps):
        raise AssertionError(f"expected {len(steps)} sampled edges from RTL, got {len(out)}")
    return out


class InfoQuickstartTests(unittest.TestCase):
    def _load_spec(self) -> QuickstartSpec:
        info_text = (REPO_ROOT / "docs" / "info.md").read_text(encoding="utf-8")
        return parse_quickstart_from_info(info_text)

    def test_how_to_test_prose_contract(self) -> None:
        spec = self._load_spec()
        self.assertTrue(
            spec.mentions_bank_00,
            "docs/info.md `## How to test` must state `ui_in[3:2] = 00` for Engine 0 load enable",
        )
        self.assertEqual(spec.bank_bits, 0b00)
        self.assertEqual(
            spec.mode_latch_edges,
            1,
            "docs/info.md `## How to test` must include the 1st post-reset clock edge that latches MODE",
        )
        self.assertEqual(
            spec.words,
            (0x10A5, 0xA200, 0xF000),
            "quick-start program must end with HALT (`0xF000`) so uo_out holds `0xA5`",
        )
        self.assertEqual(
            spec.shift_bits,
            16 * len(spec.words),
            f"shifted bit count {spec.shift_bits} != 16 * {len(spec.words)} words",
        )
        self.assertEqual(spec.target_uo_out, 0xA5)
        self.assertEqual(spec.edges_after_mode_drop_to_target, 3)
        self.assertFalse(
            spec.has_false_byte_for_byte_claim,
            "docs/info.md must not say both cocotb suites run the short demo 'byte-for-byte'",
        )

    def test_quickstart_steps_hold_0xa5_in_python_model(self) -> None:
        spec = self._load_spec()
        steps = build_pin_steps(spec)
        trace = simulate_python_model(steps)
        mode_drop_idx = spec.reset_clocks + spec.mode_latch_edges + spec.shift_bits
        # Run edges 0 (MODE drop), 1 (fetch-ahead prime), 2 (LDI R0, 0xA5) must read 0x00
        self.assertEqual(trace[mode_drop_idx], 0x00, "run edge 0 (MODE drop) must read 0x00")
        self.assertEqual(trace[mode_drop_idx + 1], 0x00, "run edge 1 (prime) must read 0x00")
        self.assertEqual(trace[mode_drop_idx + 2], 0x00, "run edge 2 (LDI) must read 0x00")
        target_idx = mode_drop_idx + spec.edges_after_mode_drop_to_target
        for idx in range(target_idx, len(trace)):
            self.assertEqual(
                trace[idx],
                spec.target_uo_out,
                f"uo_out did not reach/hold 0xA5 at step {idx} (run edge {idx - mode_drop_idx}): "
                f"got {trace[idx]!r}",
            )

    def test_quickstart_steps_hold_0xa5_in_4state_rtl(self) -> None:
        if find_iverilog() is None:
            if ALLOW_NO_IVERILOG:
                self.skipTest("iverilog not installed in tool-light environment")
            self.fail("iverilog is required unless --allow-no-iverilog is passed")

        spec = self._load_spec()
        steps = build_pin_steps(spec)
        rtl_trace = simulate_rtl_iverilog(steps)
        mode_drop_idx = spec.reset_clocks + spec.mode_latch_edges + spec.shift_bits

        for edge_offset in (0, 1, 2):
            uo_bin, oe_bin = rtl_trace[mode_drop_idx + edge_offset]
            self.assertEqual(uo_bin, "00000000", f"RTL run edge {edge_offset}: uo_out={uo_bin}")
            self.assertEqual(oe_bin, "00000000", f"RTL run edge {edge_offset}: uio_oe={oe_bin}")

        target_bin = f"{spec.target_uo_out:08b}"
        target_idx = mode_drop_idx + spec.edges_after_mode_drop_to_target
        for idx in range(target_idx, len(rtl_trace)):
            uo_bin, oe_bin = rtl_trace[idx]
            self.assertEqual(
                uo_bin,
                target_bin,
                f"RTL uo_out failed to reach/hold {spec.target_uo_out:#04x} at run edge "
                f"{idx - mode_drop_idx}: got 0b{uo_bin}",
            )
            self.assertEqual(oe_bin, "00000000")

    def test_negative_controls_catch_dropped_bit_bad_bank_and_missing_halt(self) -> None:
        # 1. Missing MODE-latch edge (0 latch edges + 32 bit edges on 2 words -> 31 bits shifted)
        buggy_dropped_bit = QuickstartSpec(
            words=(0x10A5, 0xA200),
            bank_bits=0b00,
            reset_clocks=4,
            mode_latch_edges=0,
            shift_bits=32,
            mode_drop_edges=1,
            target_uo_out=0xA5,
            edges_after_mode_drop_to_target=3,
            hold_clocks=16,
            mentions_bank_00=False,
            has_false_byte_for_byte_claim=True,
        )
        t_drop = simulate_python_model(build_pin_steps(buggy_dropped_bit))
        m_drop = 4 + 0 + 32
        self.assertNotEqual(t_drop[m_drop + 3], 0xA5)

        # 2. Wrong bank ui_in[3:2] = 01 -> Engine 0 never loads
        buggy_bank = QuickstartSpec(
            words=(0x10A5, 0xA200, 0xF000),
            bank_bits=0b01,
            reset_clocks=4,
            mode_latch_edges=1,
            shift_bits=48,
            mode_drop_edges=1,
            target_uo_out=0xA5,
            edges_after_mode_drop_to_target=3,
            hold_clocks=16,
            mentions_bank_00=False,
            has_false_byte_for_byte_claim=False,
        )
        t_bank = simulate_python_model(build_pin_steps(buggy_bank))
        m_bank = 4 + 1 + 48
        self.assertNotEqual(t_bank[m_bank + 3], 0xA5)

        # 3. Missing HALT (2 words with proper MODE-latch edge -> reaches 0xA5 at edge 3, then
        #    executes unloaded SRAM and fails to hold 0xA5!)
        buggy_no_halt = QuickstartSpec(
            words=(0x10A5, 0xA200),
            bank_bits=0b00,
            reset_clocks=4,
            mode_latch_edges=1,
            shift_bits=32,
            mode_drop_edges=1,
            target_uo_out=0xA5,
            edges_after_mode_drop_to_target=3,
            hold_clocks=16,
            mentions_bank_00=True,
            has_false_byte_for_byte_claim=False,
        )
        t_no_halt = simulate_python_model(build_pin_steps(buggy_no_halt))
        m_no_halt = 4 + 1 + 32
        self.assertEqual(t_no_halt[m_no_halt + 3], 0xA5)
        self.assertIsNone(t_no_halt[m_no_halt + 4], "without HALT, edge 4 must hit unloaded SRAM")

        if find_iverilog() is not None:
            rtl_drop = simulate_rtl_iverilog(build_pin_steps(buggy_dropped_bit))
            self.assertNotEqual(rtl_drop[m_drop + 3][0], f"{0xA5:08b}")

            rtl_bank = simulate_rtl_iverilog(build_pin_steps(buggy_bank))
            self.assertNotEqual(rtl_bank[m_bank + 3][0], f"{0xA5:08b}")

            rtl_no_halt = simulate_rtl_iverilog(build_pin_steps(buggy_no_halt))
            self.assertEqual(rtl_no_halt[m_no_halt + 3][0], f"{0xA5:08b}")
            # Pre-dirty SRAM has `LDI R0, 0x55; OUT UO_OUT, R0; HALT` at words 2..4,
            # so on edge 5 uo_out gets overwritten from 0xA5 to 0x55!
            self.assertEqual(rtl_no_halt[m_no_halt + 5][0], f"{0x55:08b}")


def main(argv: list[str] | None = None) -> int:
    global ALLOW_NO_IVERILOG
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--allow-no-iverilog",
        action="store_true",
        help="skip only the iverilog subprocess leg when iverilog is absent (CI lint runner)",
    )
    args, _remaining = ap.parse_known_args(argv)
    ALLOW_NO_IVERILOG = args.allow_no_iverilog
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(InfoQuickstartTests)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if res.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
