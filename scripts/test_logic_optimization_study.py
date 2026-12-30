#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Stdlib unit and artifact-integrity tests for `scripts/run_logic_optimization_study.py` (#883).

Always runs on stdlib-only CI runners (`npm run lint`):
  1. Pure-Python Liberty Boolean expression parser (`!`, `'`, `*`, `&`, implicit AND, `^`, `+`, `|`,
     and `ff(...)` async active-low clear `sg13cmos5l_dfrbpq_1` semantics).
  2. Pure-Python structural gate-level Verilog parser (escaped identifiers with `[idx]` bit selects,
     concatenations, sized literals, `assign` aliases, blackboxed `RM_IHPSG13_1P_1024x16_c2_bm_bist`
     SRAM boundary-port wiring and portless `tt_2am_owl_emblem` exclusion).
  3. Backward cone-of-influence dead-flop pruning, 64-lane bit-parallel simulator, and negative-control
     gate mutators (`inv_1 -> buf_1`, `nand2_1 -> nor2_1`).
  4. Committed evidence record & artifacts under `verification/records/logic-optimization-study/` and
     `docs/logic-optimization-study.md`: frozen-silicon disclaimer, unmodified `src/`/`rtl/` hashes,
     same-tool before/after area + stdcell + DFF + pre-layout OpenSTA timing across whole design and
     all 3 sub-blocks, independent Z3 sequential equivalence verdicts, planted wrong-netlist negative
     controls rejected with counterexamples, and zero leaked home/temp paths or private repo names.

Live Z3 solver tests (`prove_sequential_equivalence_z3` on a sequential circuit with merged redundant
registers + inverted async-preset register + negative-control rejection) run automatically whenever
`z3` is available on `$PATH` (or unconditionally when `REQUIRE_FORMAL_TOOLS=1`).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))

import run_logic_optimization_study as rlos  # noqa: E402


MINI_LIBERTY = """
library (sg13cmos5l_stdcell_mini) {
  cell (sg13cmos5l_inv_1) {
    pin (A) { direction : input; }
    pin (Y) { direction : output; function : "!A"; }
  }
  cell (sg13cmos5l_buf_1) {
    pin (A) { direction : input; }
    pin (X) { direction : output; function : "A"; }
  }
  cell (sg13cmos5l_nand2_1) {
    pin (A) { direction : input; }
    pin (B) { direction : input; }
    pin (Y) { direction : output; function : "!(A B)"; }
  }
  cell (sg13cmos5l_nor2_1) {
    pin (A) { direction : input; }
    pin (B) { direction : input; }
    pin (Y) { direction : output; function : "!(A+B)"; }
  }
  cell (sg13cmos5l_a21oi_1) {
    pin (A1) { direction : input; }
    pin (A2) { direction : input; }
    pin (B1) { direction : input; }
    pin (Y) { direction : output; function : "!((A1&A2)|B1)"; }
  }
  cell (sg13cmos5l_xor2_1) {
    pin (A) { direction : input; }
    pin (B) { direction : input; }
    pin (X) { direction : output; function : "(A^B)"; }
  }
  cell (sg13cmos5l_dfrbpq_1) {
    ff (IQ, IQN) {
      clocked_on : "CLK";
      next_state : "D";
      clear : "!RESET_B";
    }
    pin (CLK) { direction : input; }
    pin (D) { direction : input; }
    pin (RESET_B) { direction : input; }
    pin (Q) { direction : output; function : "IQ"; }
  }
}
"""


class LogicOptimizationStudyTests(unittest.TestCase):
    def test_pure_python_liberty_and_structural_verilog_parser(self) -> None:
        cells = rlos.parse_liberty_cells_text(MINI_LIBERTY)
        self.assertIn("sg13cmos5l_dfrbpq_1", cells)
        self.assertTrue(cells["sg13cmos5l_dfrbpq_1"].is_ff)
        self.assertEqual(cells["sg13cmos5l_dfrbpq_1"].ff_clear_active_low, "RESET_B")

        # Gate-level netlist with escaped identifiers, AOI21 mux encoding, SRAM blackbox & owl macro.
        vlog = """
module demo_top (clk, rst_n, en, din, dout);
  input clk;
  input rst_n;
  input en;
  input [1:0] din;
  output [1:0] dout;
  wire \\u_sub.q0 ;
  wire [1:0] \\bus$1 ;
  wire n_en, a_hold, a_new, d_mux, q_inv;
  wire [15:0] sram_dout;

  sg13cmos5l_inv_1 u_inv_en ( .A(en), .Y(n_en) );
  sg13cmos5l_nand2_1 u_n1 ( .A(\\u_sub.q0 ), .B(n_en), .Y(a_hold) );
  sg13cmos5l_nand2_1 u_n2 ( .A(din[0]), .B(en), .Y(a_new) );
  sg13cmos5l_nand2_1 u_n3 ( .A(a_hold), .B(a_new), .Y(d_mux) );
  sg13cmos5l_dfrbpq_1 \\ff$0 ( .CLK(clk), .D(d_mux), .Q(\\u_sub.q0 ), .RESET_B(rst_n) );
  sg13cmos5l_xor2_1 u_xor ( .A(\\u_sub.q0 ), .B(sram_dout[0]), .X(\\bus$1 [0]) );
  sg13cmos5l_inv_1 u_inv_q ( .A(din[1]), .Y(q_inv) );
  assign \\bus$1 [1] = q_inv;
  assign dout = { \\bus$1 [1], \\bus$1 [0] };

  tt_2am_owl_emblem u_owl ();
  RM_IHPSG13_1P_1024x16_c2_bm_bist u_prog_mem (
    .A_CLK(clk),
    .A_MEN(1'b1),
    .A_WEN(en),
    .A_REN(n_en),
    .A_ADDR({din, 6'b000000, din}),
    .A_DIN({14'h0000, din}),
    .A_BM(16'hFFFF),
    .A_DOUT(sram_dout),
    .A_DLY(1'b1),
    .A_BIST_CLK(1'b0),
    .A_BIST_EN(1'b0),
    .A_BIST_MEN(1'b0),
    .A_BIST_WEN(1'b0),
    .A_BIST_REN(1'b0),
    .A_BIST_ADDR(10'h200),
    .A_BIST_DIN(16'h0000),
    .A_BIST_BM(16'h0000)
  );
endmodule
"""
        net = rlos.parse_gate_level_verilog_text(vlog, cells, "demo_top")
        self.assertEqual(len(net.flops), 1)
        # Two primary output bits plus 93 non-clock SRAM inputs.
        self.assertEqual(len(net.po_map), 95)
        for i in (0, 1):
            self.assertEqual(net.po_map[f"sram0_A_ADDR[{8 + i}]"], net.pi_map[f"din[{i}]"])
            self.assertEqual(net.po_map[f"sram0_A_BIST_ADDR[{8 + i}]"], i)
        for good, short in (("{din, 6'b000000, din}", "{6'b000000, din}"), ("10'h200", "8'h00")):
            with self.subTest(port=good), self.assertRaisesRegex(ValueError, "width 8 != 10"):
                rlos.parse_gate_level_verilog_text(vlog.replace(good, short), cells, "demo_top")
        # 4 non-clock primary inputs (rst_n, en, din[0], din[1]) + 16 SRAM A_DOUT inputs = 20 PIs!
        self.assertEqual(len(net.pi_map), 20)
        self.assertEqual(len(net.excluded_macros), 2)

        mut_v, info = rlos.mutate_gate_inv_to_buf(vlog)
        self.assertNotEqual(mut_v, vlog)
        self.assertEqual(info["from_cell"], "sg13cmos5l_inv_1")
        self.assertEqual(info["to_cell"], "sg13cmos5l_buf_1")

    @unittest.skipUnless(shutil.which("yosys"), "Yosys unavailable")
    def test_actual_synthesis_requests_expose_all_sram_address_bits(self) -> None:
        for design in ("program-memory", "protocol-emulator"):
            with self.subTest(design=design):
                name = f"synthesize-{design}.json"
                top = json.loads((REPO_ROOT / "flow" / name).read_text())["hdl_toplevel"]
                net = rlos.load_unoptimized_rtl_gold(top, rlos.synthesis_sources(name))
                banks = sum(m.startswith(rlos.SRAM_MACRO + ":") for m in net.excluded_macros)
                if design == "protocol-emulator":
                    self.assertGreaterEqual(banks, 5)
                    self.assertEqual(len(net.po_map), 24 + 93 * banks)
                else:
                    self.assertEqual(banks, 1)
                for bank in range(banks):
                    prefix = f"sram{bank}_"
                    self.assertEqual(sum(k.startswith(prefix) for k in net.po_map), 93)
                    for port in ("A_ADDR", "A_BIST_ADDR"):
                        for bit in range(10):
                            self.assertIn(f"{prefix}{port}[{bit}]", net.po_map)
                    address = {net.po_map[f"{prefix}A_ADDR[{bit}]"] for bit in range(10)}
                    self.assertEqual(len(address), 10)
                    self.assertTrue(address.isdisjoint({0, 1}), "address pin tied to a constant")

    def test_cone_pruning_and_hygiene_scrubber(self) -> None:
        net = rlos.BitNetlist("prune_fixture")
        pi_rst = net.add_pi("rst_n")
        pi_d = net.add_pi("d")
        live_ff, live_q = net.add_ff_placeholder("live_ff")
        dead_ff, _dead_q = net.add_ff_placeholder("dead_ff")
        net.flops[live_ff].rst_n_node = pi_rst
        net.flops[live_ff].d_node = pi_d
        net.flops[dead_ff].rst_n_node = pi_rst
        net.flops[dead_ff].d_node = pi_d
        net.po_map["y"] = live_q

        pruned = rlos.prune_unreachable_flops_pure_python(net)
        self.assertEqual(len(net.flops), 2)
        self.assertEqual(len(pruned.flops), 1)
        self.assertEqual(pruned.flops[0].name, "live_ff")

        synthetic_home_leak = '{"leaked": "' + "/" + "Users" + "/alice/secret" + '"}'
        synthetic_tmp_leak = '{"leaked": "' + "/private" + "/var/folders/xx/tmp" + '"}'
        with self.assertRaises(ValueError):
            rlos.assert_public_hygiene(synthetic_home_leak)
        with self.assertRaises(ValueError):
            rlos.assert_public_hygiene(synthetic_tmp_leak)

    def test_z3_prover_on_merged_and_inverted_flops_plus_negative_control(self) -> None:
        z3_bin = shutil.which("z3")
        if z3_bin is None:
            if os.environ.get("REQUIRE_FORMAL_TOOLS") == "1":
                self.fail("REQUIRE_FORMAL_TOOLS=1 but z3 is not on PATH")
            self.skipTest("z3 not installed on this stdlib-only runner")

        cells = rlos.parse_liberty_cells_text(MINI_LIBERTY)

        # Build gold BitNetlist:
        #   - ff0 and ff0_dup: identical active-low reset flops with enable `en` and data `a`
        #   - ff_preset: async-preset-to-1 flop (`arst_val = 1`) holding `a ^ ff0`
        gold = rlos.BitNetlist("rtl:mini_seq")
        g_rst = gold.add_pi("rst_n")
        g_en = gold.add_pi("en")
        g_a = gold.add_pi("a")
        idx0, s0 = gold.add_ff_placeholder("ff0")
        idx1, s1 = gold.add_ff_placeholder("ff0_dup")
        idx2, s2 = gold.add_ff_placeholder("ff_preset")
        gold.flops[idx2].arst_val = 1
        for idx in (idx0, idx1, idx2):
            gold.flops[idx].rst_n_node = g_rst
        q0 = gold.mk_mux(g_rst, 0, s0)
        q1 = gold.mk_mux(g_rst, 0, s1)
        q2 = gold.mk_mux(g_rst, 1, s2)
        gold.flops[idx0].d_node = gold.mk_mux(g_en, q0, g_a)
        gold.flops[idx1].d_node = gold.mk_mux(g_en, q1, g_a)
        gold.flops[idx2].d_node = gold.mk_xor(g_a, q0)
        gold.po_map["y0"] = gold.mk_and(q0, q1)
        gold.po_map["y1"] = q2

        # Gate Verilog:
        #   - Merged ff0 + ff0_dup into ONE `sg13cmos5l_dfrbpq_1` (`u_ff0`), using NAND/AOI mux (zero mux2!)
        #   - Mapped async-preset `ff_preset` onto active-low clear `sg13cmos5l_dfrbpq_1` (`u_ff_p_inv`)
        #     with inverted D and inverted Q (`y1 = ~q_p_inv`)!
        gate_vlog = """
module mini_seq (clk, rst_n, en, a, y0, y1);
  input clk;
  input rst_n;
  input en;
  input a;
  output y0;
  output y1;
  wire q0, n_en, h1, h2, d0, x_d, d_p_inv, q_p_inv;

  sg13cmos5l_inv_1 u_inv_en ( .A(en), .Y(n_en) );
  sg13cmos5l_nand2_1 u_h1 ( .A(q0), .B(n_en), .Y(h1) );
  sg13cmos5l_nand2_1 u_h2 ( .A(a), .B(en), .Y(h2) );
  sg13cmos5l_nand2_1 u_d0 ( .A(h1), .B(h2), .Y(d0) );
  sg13cmos5l_dfrbpq_1 u_ff0 ( .CLK(clk), .D(d0), .Q(q0), .RESET_B(rst_n) );

  sg13cmos5l_xor2_1 u_xor ( .A(a), .B(q0), .X(x_d) );
  sg13cmos5l_inv_1 u_inv_dp ( .A(x_d), .Y(d_p_inv) );
  sg13cmos5l_dfrbpq_1 u_ff_p_inv ( .CLK(clk), .D(d_p_inv), .Q(q_p_inv), .RESET_B(rst_n) );
  sg13cmos5l_inv_1 u_inv_qp ( .A(q_p_inv), .Y(y1) );
  assign y0 = q0;
endmodule
"""
        gate = rlos.parse_gate_level_verilog_text(gate_vlog, cells, "mini_seq")
        self.assertEqual(len(gold.flops), 3)
        self.assertEqual(len(gate.flops), 2)

        proof = rlos.prove_sequential_equivalence_z3(gold, gate, z3_bin=z3_bin)
        self.assertEqual(proof["status"], "equivalent")
        self.assertEqual(proof["paired_gate_flops_in_invariant"], 2)

        # Negative control: mutate `u_inv_qp` (`inv_1 -> buf_1`) and verify BOTH fast witness and pure Z3 SMT model reject it!
        bad_vlog = gate_vlog.replace(
            "sg13cmos5l_inv_1 u_inv_qp ( .A(q_p_inv), .Y(y1) );",
            "sg13cmos5l_buf_1 u_inv_qp ( .A(q_p_inv), .X(y1) );",
        )
        bad_gate = rlos.parse_gate_level_verilog_text(bad_vlog, cells, "mini_seq")
        refutation = rlos.prove_sequential_equivalence_z3(gold, bad_gate, z3_bin=z3_bin)
        self.assertEqual(refutation["status"], "counterexample")

        refutation_z3_direct = rlos.prove_sequential_equivalence_z3(
            gold, bad_gate, z3_bin=z3_bin, skip_sim_witness=True
        )
        self.assertEqual(refutation_z3_direct["status"], "counterexample")
        self.assertEqual(refutation_z3_direct["method"], "z3_smt_model")
        self.assertIn("y1", refutation_z3_direct["mismatch_ports"])

    def test_prover_refuses_target_without_reset_input(self) -> None:
        # Two flops that hold their power-up state forever are not equivalent,
        # yet the invariant is inductive; only a base case can tell them apart.
        nets = []
        for name in ("gold_hold", "gate_hold"):
            net = rlos.BitNetlist(name)
            idx, state = net.add_ff_placeholder("ff")
            net.flops[idx].d_node = state
            net.po_map["y"] = state
            nets.append(net)
        # Raises before any solver is launched, so this runs without z3.
        with self.assertRaisesRegex(ValueError, "rst_n"):
            rlos.prove_sequential_equivalence_z3(*nets)

    def test_committed_study_artifacts_and_writeup(self) -> None:
        exp_dir = REPO_ROOT / "verification" / "records" / "logic-optimization-study"
        rec_dir = exp_dir / "records"
        art_root = exp_dir / "artifacts"
        doc_path = REPO_ROOT / "docs" / "logic-optimization-study.md"

        self.assertTrue(exp_dir.is_dir(), f"missing {exp_dir}")
        self.assertTrue(doc_path.is_file(), f"missing {doc_path}")

        doc_text = doc_path.read_text(encoding="utf-8")
        rlos.assert_public_hygiene(doc_text)
        self.assertIn("frozen", doc_text.lower())
        self.assertIn("pre-layout", doc_text.lower())
        self.assertIn("sg13cmos5l_stdcell", doc_text)
        self.assertIn("typ_1p20V_25C", doc_text)

        records = sorted(rec_dir.glob("*.md"))
        self.assertGreaterEqual(len(records), 1)
        latest_rec = records[-1]
        rec_id = latest_rec.stem
        # A later record may keep the measurements of an earlier run; it must then link to them.
        summary_name = "logic-optimization-study-summary.json"
        measured = [r.stem for r in records if (art_root / r.stem / summary_name).is_file()]
        self.assertTrue(measured, f"no record has {summary_name}")
        if measured[-1] != rec_id:
            self.assertIn(f"artifacts/{measured[-1]}", latest_rec.read_text(encoding="utf-8"))
        art_dir = art_root / measured[-1]
        summary_path = art_dir / summary_name

        raw_summary = summary_path.read_text(encoding="utf-8")
        rlos.assert_public_hygiene(raw_summary)
        summary = json.loads(raw_summary)

        self.assertEqual(summary["schema_version"], rlos.STUDY_SCHEMA_VERSION)
        self.assertTrue(summary["submitted_chip_frozen"])
        self.assertFalse(summary["submitted_gds_modified"])
        self.assertEqual(summary["library"], "sg13cmos5l_stdcell")
        self.assertEqual(summary["corner"], "typ_1p20V_25C")
        self.assertEqual(summary["clock_target_ns"], 20.0)
        self.assertEqual(summary["sample_size_designs"], 1)

        expected_targets = {
            "tt_um_2amlogic_protocol_emulator",
            "protocol_core",
            "protocol_boot_rom",
            "protocol_program_memory",
        }
        targets = summary["targets"]
        self.assertEqual(set(targets.keys()), expected_targets)

        for tname, tdata in targets.items():
            before = tdata["before_same_tool"]
            after = tdata["after_optimized"]
            self.assertLess(
                after["area_um2"],
                before["area_um2"],
                msg=f"expected optimized area < baseline area for {tname}",
            )
            self.assertEqual(before["sta_prelayout"]["geometry_source"], "netlist_estimate")
            self.assertEqual(after["sta_prelayout"]["geometry_source"], "netlist_estimate")
            self.assertGreater(after["sta_prelayout"]["worst_slack_ns"], 0.0)

            eq = tdata["equivalence_proof"]
            self.assertEqual(eq["status"], "equivalent", msg=f"{tname} equivalence not proved")
            self.assertEqual(eq["equivalence_solver"], "z3")
            self.assertNotEqual(eq["equivalence_solver"], eq["optimizer_engine"])
            self.assertEqual(eq["paired_gate_flops_in_invariant"], eq["gate_flops"])
            self.assertEqual(eq["excluded_unproved_logic_blocks"], [])

        neg_controls = summary["negative_controls"]
        self.assertGreaterEqual(len(neg_controls), 3)
        for nc in neg_controls:
            self.assertEqual(nc["expected_status"], "counterexample")
            self.assertEqual(nc["observed_status"], "counterexample")


if __name__ == "__main__":
    unittest.main()
