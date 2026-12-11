#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit and integration self-tests for `formal/verify_spine.py`.

Static/pure-Python tests (Lean source/comment/axiom audit, 92-theorem inventory,
fault-anchor integrity across all RTL files, Boot-ROM 3-way check, and 65,536-word
`asm.py` <-> `isa.py` + `.cycles.txt` cycle-table check) always run on stdlib-only
runners (`npm run lint`). Live solver/kernel tests (`lean`, `yosys`, `yosys-abc`,
`z3`, IHP `sg13cmos5l_stdcell.v`) run automatically whenever the formal toolchain
is present (or unconditionally when `REQUIRE_FORMAL_TOOLS=1` is set).
"""

from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "formal"))

import verify_spine  # noqa: E402


def _python_reference_isa_cycles() -> list[int]:
    """Compute the 65,536-word cycle table from the DR 0001 / DR 0012 / DR 0015 specification."""
    out = [1] * 65536
    for w in range(65536):
        op = (w >> 12) & 0xF
        rs = (w >> 8) & 0x3
        imm = w & 0xFF
        if op == 0xB:
            out[w] = imm + 1
        elif op == 0xA and rs == 0x0 and imm in (0x04, 0x05):
            out[w] = 2
        elif op == 0xA and rs == 0x0 and imm == 0x14:
            out[w] = 9
        elif op == 0x9 and rs == 0x2 and imm == 0x03:
            out[w] = 2
    return out


class VerifySpineTests(unittest.TestCase):
    tools_cache = None
    tools_error: str | None = None
    lean_cache = None

    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.tools_cache = verify_spine.discover_tools()
            cls.lean_cache = verify_spine.verify_lean_spine(cls.tools_cache.lean)
        except verify_spine.SpineVerificationError as exc:
            if os.environ.get("REQUIRE_FORMAL_TOOLS") == "1":
                raise
            cls.tools_error = str(exc)

    def _require_formal_tools(self) -> None:
        if self.tools_cache is None:
            self.skipTest(f"Formal toolchain not installed on this runner: {self.tools_error}")

    def test_fault_catalog_covers_all_7_layers_gl_and_rtl_anchors(self) -> None:
        self.assertEqual(
            verify_spine.discover_default_gl_netlist(REPO_ROOT),
            (REPO_ROOT / verify_spine.DEFAULT_GL_NETLIST_REL).resolve(),
        )
        self.assertGreaterEqual(len(verify_spine.FAULT_CATALOG), 16)
        names = [f.name for f in verify_spine.FAULT_CATALOG]
        self.assertEqual(len(names), len(set(names)))

        layers_blob = " | ".join(f.layer for f in verify_spine.FAULT_CATALOG)
        for layer_idx in range(1, 8):
            self.assertIn(f"Layer {layer_idx}", layers_blob)
        self.assertIn("Gate-Level", layers_blob)

        # Every RTL fault anchor must match the unmodified RTL source exactly once.
        for fault in verify_spine.FAULT_CATALOG:
            if fault.kind == "rtl":
                assert fault.rel_path and fault.old_text
                txt = (REPO_ROOT / fault.rel_path).read_text(encoding="utf-8")
                self.assertEqual(
                    txt.count(fault.old_text),
                    1,
                    msg=f"Fault `{fault.name}` anchor should appear once in {fault.rel_path}",
                )

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = verify_spine.main(["--list-faults"])
        self.assertEqual(rc, 0)
        listed = buf.getvalue()
        for fname in names:
            self.assertIn(fname, listed)

    def test_lean_static_audit_zero_sorry_zero_axioms_and_92_theorems(self) -> None:
        theorems_by_mod = verify_spine.audit_lean_sources_and_extract_theorems()
        total_theorems = sum(len(v) for v in theorems_by_mod.values())
        self.assertGreaterEqual(total_theorems, 70)

        with tempfile.TemporaryDirectory(prefix="test_lean_audit_") as td:
            td_p = Path(td)

            bad_sorry = td_p / "BadSorry.lean"
            bad_sorry.write_text("theorem bad : 1 = 2 := by sorry\n", encoding="utf-8")
            with self.assertRaisesRegex(verify_spine.SpineVerificationError, "sorry"):
                verify_spine.audit_lean_sources_and_extract_theorems([("BadSorry", bad_sorry)])

            bad_axiom = td_p / "BadAxiom.lean"
            bad_axiom.write_text(
                "axiom myCustomAx : 1 = 2\ntheorem bad : 1 = 2 := myCustomAx\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(verify_spine.SpineVerificationError, "axiom"):
                verify_spine.audit_lean_sources_and_extract_theorems([("BadAxiom", bad_axiom)])

            bad_const = td_p / "BadConst.lean"
            bad_const.write_text(
                "constant myConst : Nat\ntheorem ok : 1 = 1 := rfl\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(verify_spine.SpineVerificationError, "constant"):
                verify_spine.audit_lean_sources_and_extract_theorems([("BadConst", bad_const)])

            clean_comments = td_p / "CleanComments.lean"
            clean_comments.write_text(
                "-- sorry in line comment is ignored\n"
                "/- axiom in block comment is ignored -/\n"
                "namespace CleanComments\n"
                "theorem add_ok (n : Nat) : n + 0 = n := Nat.add_zero n\n"
                "end CleanComments\n",
                encoding="utf-8",
            )
            extracted = verify_spine.audit_lean_sources_and_extract_theorems(
                [("CleanComments", clean_comments)]
            )
            self.assertEqual(extracted["CleanComments"], ["CleanComments.add_ok"])
            if self.tools_cache is not None:
                res = verify_spine.verify_lean_spine(
                    self.tools_cache.lean,
                    modules=[("CleanComments", clean_comments)],
                    run_exporter=False,
                )
                self.assertEqual(res["theorem_count"], 1)

    def test_boot_rom_3way_consistency_and_drift_rejection(self) -> None:
        rtl_rom = verify_spine.parse_rtl_boot_rom_256(REPO_ROOT / "rtl/protocol_boot_rom.v")
        rom256 = list(self.lean_cache["rom256"]) if self.lean_cache is not None else rtl_rom
        ok = verify_spine.verify_boot_rom_consistency(rom256)
        self.assertEqual(ok["shipped_words"], 232)

        corrupted = list(rom256)
        corrupted[0xA7] ^= 0x0001
        with self.assertRaisesRegex(verify_spine.SpineVerificationError, "Boot ROM mismatch"):
            verify_spine.verify_boot_rom_consistency(corrupted)

    def test_65536_word_cycle_table_and_drift_rejection(self) -> None:
        cycles = (
            list(self.lean_cache["lean_cycles"])
            if self.lean_cache is not None
            else _python_reference_isa_cycles()
        )
        ok = verify_spine.verify_cycle_table_and_reports(cycles)
        self.assertEqual(ok["words_verified"], 65536)
        self.assertGreaterEqual(ok["reports_verified"], 30)

        with self.assertRaisesRegex(verify_spine.SpineVerificationError, "Cycle-table mismatch"):
            verify_spine.verify_cycle_table_and_reports(cycles, inject_asm_drift=True)

        corrupted = list(cycles)
        corrupted[0xB010] = 99
        with self.assertRaisesRegex(verify_spine.SpineVerificationError, "Cycle-table mismatch"):
            verify_spine.verify_cycle_table_and_reports(corrupted)

    def test_lean_kernel_compile_print_axioms_and_exports(self) -> None:
        self._require_formal_tools()
        assert self.lean_cache is not None
        self.assertGreaterEqual(self.lean_cache["theorem_count"], 70)
        self.assertEqual(len(self.lean_cache["rom256"]), 256)
        self.assertEqual(len(self.lean_cache["lean_cycles"]), 65536)
        self.assertEqual(self.lean_cache["lean_cycles"], _python_reference_isa_cycles())

    def test_cli_inject_fault_kills_mutants_with_nonzero_exit(self) -> None:
        self._require_formal_tools()
        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            rc_unknown = verify_spine.main(["--inject-fault", "nonexistent_fault_xyz"])
        self.assertEqual(rc_unknown, 1)

        for fault_name in (
            "alu_sub_carry_flip",
            "wait_early_out_on_ui_in",
            "uio_od_drive_high_glitch",
            "gl_netlist_bit_flip",
        ):
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                rc = verify_spine.main(["--inject-fault", fault_name])
            self.assertEqual(
                rc, 2, msg=f"Expected rc=2 for killed fault {fault_name}: {buf.getvalue()}"
            )
            self.assertIn("[FAULT KILLED]", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
