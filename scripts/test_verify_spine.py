#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit and integration self-tests for `formal/verify_spine.py`.

Static/pure-Python tests (Lean source/comment/axiom audit, 116-theorem inventory,
fault-anchor integrity across all RTL files, Boot-ROM 3-way check, and 65,536-word
`asm.py` <-> `isa.py` + `.cycles.txt` cycle-table check) always run on stdlib-only
runners (`npm run lint`). Live solver/kernel tests (`lean`, `yosys`, `yosys-abc`,
`z3`, IHP `sg13cmos5l_stdcell.v`) run automatically whenever the formal toolchain
is present (or unconditionally when `REQUIRE_FORMAL_TOOLS=1` is set).
"""

from __future__ import annotations

import contextlib
from dataclasses import replace
from functools import cache
import hashlib
import inspect
import io
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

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


_STUB_LEAN = r"""#!/usr/bin/env python3
import pathlib
import re
import sys

here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
with open(here / "calls.log", "a", encoding="utf-8") as log:
    log.write(" ".join(args) + "\n")
if args[:1] == ["--run"]:
    sys.stdout.write((here / "export.txt").read_text(encoding="utf-8"))
elif "-o" in args:
    out = pathlib.Path(args[args.index("-o") + 1])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"olean")
    sys.exit(0)
else:
    with open(args[0], encoding="utf-8") as src:
        for line in src:
            m = re.match(r"#print axioms (\S+)", line)
            if m:
                print(f"'{m.group(1)}' does not depend on any axioms")
"""


def _write_stub_lean(td_p: Path) -> Path:
    """Write `_STUB_LEAN` and an empty `export.txt` under `td_p/bin/`; return the stub's path."""
    stub_dir = td_p / "bin"
    stub_dir.mkdir()
    stub = stub_dir / "lean"
    stub.write_text(_STUB_LEAN, encoding="utf-8")
    stub.chmod(0o755)
    (stub_dir / "export.txt").write_text("", encoding="utf-8")
    return stub


def _write_stub_lean_module(td_p: Path) -> Path:
    """A one-theorem Lean module for the stub-`lean` tests."""
    src = td_p / "CleanComments.lean"
    src.write_text(
        "namespace CleanComments\n"
        "theorem add_ok (n : Nat) : n + 0 = n := Nat.add_zero n\n"
        "end CleanComments\n",
        encoding="utf-8",
    )
    return src


def _stub_export_stdout() -> list[str]:
    """A complete `exportSpineData` transcript: 256 ROM words, all Layer 9
    image tables and 256 `CYC_ROW` lines of 256 entries."""
    lines = ["ROM256:" + ",".join(f"{w:04X}" for w in range(256))]
    for tag, _ in verify_spine.LAYER9_HEX:
        lines.append(f"{tag}:" + ",".join(f"{(w * 7) & 0xFFFF:04X}" for w in range(256)))
    row = ",".join(str(1 + (c % 3)) for c in range(256))
    lines.extend(f"CYC_ROW:{hi:02X}:{row}" for hi in range(256))
    return lines


class VerifySpineTests(unittest.TestCase):
    tools_cache = None
    tools_error: str | None = None
    lean_cache = None

    @classmethod
    def setUpClass(cls) -> None:
        require_all = os.environ.get("REQUIRE_FORMAL_TOOLS") == "1"
        try:
            cls.tools_cache = verify_spine.discover_tools(require_stdcell=False)
            if require_all:
                assert cls.tools_cache.lean is not None
                cls.lean_cache = verify_spine.verify_lean_spine(cls.tools_cache.lean)
        except (TypeError, verify_spine.SpineVerificationError) as exc:
            if require_all:
                raise
            cls.tools_error = str(exc)

    def _require_formal_tools(self) -> None:
        if self.tools_cache is None:
            self.skipTest(f"Formal toolchain not installed on this runner: {self.tools_error}")

    def test_fault_catalog_covers_all_8_layers_gl_and_rtl_anchors(self) -> None:
        self.assertGreaterEqual(len(verify_spine.FAULT_CATALOG), 20)
        names = [f.name for f in verify_spine.FAULT_CATALOG]
        self.assertEqual(len(names), len(set(names)))

        layers_blob = " | ".join(f.layer for f in verify_spine.FAULT_CATALOG)
        for layer_idx in range(1, 10):
            self.assertIn(f"Layer {layer_idx}", layers_blob)
        self.assertIn("Gate-Level", layers_blob)

        lean_proof_faults = [f for f in verify_spine.FAULT_CATALOG if f.kind == "lean_proof"]
        self.assertGreaterEqual(len(lean_proof_faults), 4)

        # Every RTL and Lean-proof fault anchor must match the unmodified source file exactly once.
        for fault in verify_spine.FAULT_CATALOG:
            if fault.kind in ("rtl", "lean_proof"):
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

    def test_lean_static_audit_zero_sorry_zero_axioms_and_100_plus_theorems(self) -> None:
        theorems_by_mod = verify_spine.audit_lean_sources_and_extract_theorems()
        total_theorems = sum(len(v) for v in theorems_by_mod.values())
        self.assertGreaterEqual(total_theorems, 160)
        self.assertIn("lean.Layer8MultiEngine", theorems_by_mod)
        self.assertIn("lean.Layer9FirmwareTiming", theorems_by_mod)
        self.assertIn("lean.Layer9PassiveListen", theorems_by_mod)
        self.assertIn("lean.Layer9Eth10btComplement", theorems_by_mod)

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

    def test_verify_lean_spine_without_exporter_returns_under_stub_lean(self) -> None:
        """`run_exporter=False` returns without running the exporter (#997); no real Lean needed."""
        with tempfile.TemporaryDirectory(prefix="test_lean_no_exporter_") as td:
            td_p = Path(td)
            src = _write_stub_lean_module(td_p)
            stub = _write_stub_lean(td_p)
            res = verify_spine.verify_lean_spine(
                stub, modules=[("CleanComments", src)], run_exporter=False
            )
            self.assertEqual(res["theorem_count"], 1)
            self.assertEqual(res["theorems_by_module"], {"CleanComments": 1})
            self.assertEqual(res["rom256"], [])
            self.assertEqual(res["lean_cycles"], [])
            self.assertEqual(res["eth10bt"], {})
            calls = (stub.parent / "calls.log").read_text(encoding="utf-8").splitlines()
            self.assertFalse([c for c in calls if c.startswith("--run")], msg=calls)

    def test_verify_lean_spine_exporter_guards_raise_under_stub_lean(self) -> None:
        """The default `run_exporter=True` checks still reject a malformed export (#997)."""
        good = _stub_export_stdout()
        p = next(i for i, ln in enumerate(good) if ln.startswith("ETH10BT_P:"))
        n = next(i for i, ln in enumerate(good) if ln.startswith("ETH10BT_N:"))
        cases = {
            "missing ETH10BT_N": (good[:n] + good[n + 1 :], "Expected Layer 9 exports"),
            "missing CLASSIFY_RULES": ([ln for ln in good if not ln.startswith("CLASSIFY_RULES:")], "Expected Layer 9 exports"),
            "short ETH10BT_P": (good[:p] + [good[p].rsplit(",", 1)[0]] + good[p + 1 :], "256 ETH10BT_P"),
            "short ROM256": ([good[0].rsplit(",", 1)[0]] + good[1:], "256 ROM words"),
        }
        with tempfile.TemporaryDirectory(prefix="test_lean_stub_exporter_") as td:
            td_p = Path(td)
            src = _write_stub_lean_module(td_p)
            stub = _write_stub_lean(td_p)
            export = stub.parent / "export.txt"
            export.write_text("\n".join(good) + "\n", encoding="utf-8")
            res = verify_spine.verify_lean_spine(stub, modules=[("CleanComments", src)])
            self.assertEqual(res["theorem_count"], 1)
            self.assertEqual(res["rom256"], list(range(256)))
            self.assertEqual(len(res["lean_cycles"]), 65536)
            self.assertEqual(set(res["eth10bt"]), {tag for tag, _ in verify_spine.LAYER9_HEX})
            self.assertTrue(all(len(words) == 256 for words in res["eth10bt"].values()))
            for label, (lines, message) in cases.items():
                with self.subTest(case=label):
                    export.write_text("\n".join(lines) + "\n", encoding="utf-8")
                    with self.assertRaisesRegex(verify_spine.SpineVerificationError, message):
                        verify_spine.verify_lean_spine(stub, modules=[("CleanComments", src)])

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

    def test_cycle_report_with_embedded_literal(self) -> None:
        cycles = _python_reference_isa_cycles()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for rel in ("firmware/tools/asm.py", "verification/reference_models/isa.py"):
                dest = root / rel
                dest.parent.mkdir(parents=True)
                shutil.copyfile(REPO_ROOT / rel, dest)
            src = root / "firmware/mixed.asm"
            src.write_text(".cyclesec mixed\nWAIT 239\nHALT\n.word 0xBEEF\n.word 0xB0EF\n.endcyclesec\n")
            assembler = root / "firmware/tools/asm.py"
            assemble = [sys.executable, assembler, src]
            subprocess.run(assemble, check=True, capture_output=True)
            report = (root / "firmware/build/mixed.cycles.txt").read_text()
            self.assertIn("WORD 0xB0EF WAIT 239 cycles=240", report)
            self.assertIn("WORD 0xBEEF .word 0xbeef cycles=1", report)
            self.assertIn("TOTAL-CYCLES 243", report)
            self.assertIn("start=0 end=3 cycles=243", report)
            result = verify_spine.verify_cycle_table_and_reports(cycles, repo_root=root)
            self.assertEqual(result["report_instruction_rows"], 2)
            self.assertEqual(result["report_data_rows"], 2)

            # Mutate the report writer and regenerate so byte-for-byte assembly
            # still agrees. The independent timing audit must reject this WAIT.
            assembler.write_text(assembler.read_text().replace(
                "cycles={ins.cycles}", "cycles={1 if ins.mnemonic == 'WAIT' else ins.cycles}"
            ))
            subprocess.run(assemble, check=True, capture_output=True)
            with self.assertRaisesRegex(verify_spine.SpineVerificationError, "report cycles=1 != Lean=240"):
                verify_spine.verify_cycle_table_and_reports(cycles, repo_root=root)

    def test_lean_kernel_compile_print_axioms_and_exports(self) -> None:
        self._require_formal_tools()
        if self.lean_cache is None:
            self.skipTest(
                "Set REQUIRE_FORMAL_TOOLS=1 to run the full 9-module cold Lean rebuild inside unittest"
            )
        self.assertGreaterEqual(self.lean_cache["theorem_count"], 100)
        self.assertEqual(len(self.lean_cache["rom256"]), 256)
        self.assertEqual(len(self.lean_cache["lean_cycles"]), 65536)
        self.assertEqual(self.lean_cache["lean_cycles"], _python_reference_isa_cycles())

    def test_gl_dsec_wrapper_4_sram_ports(self) -> None:
        wrapper = verify_spine.build_gl_dsec_wrapper_verilog(4)
        self.assertIn("module gl_dsec_wrap", wrapper)
        for bank in range(4):
            self.assertIn(f"in_sram{bank}_A_DOUT", wrapper)
            self.assertIn(f"o_sram{bank}_AA", wrapper)

    def test_pinned_stdcell_fetch_sha256_verify_cache_and_clean_env(self) -> None:
        sample_bytes = b"// Apache-2.0 mock sg13cmos5l_stdcell.v\nmodule sg13cmos5l_inv_1(output Y, input A); assign Y = ~A; endmodule\n"
        sample_sha = hashlib.sha256(sample_bytes).hexdigest()
        calls = 0

        class _FakeResp:
            def __init__(self, payload: bytes) -> None:
                self._payload = payload

            def read(self) -> bytes:
                return self._payload

            def __enter__(self) -> "_FakeResp":
                return self

            def __exit__(self, *exc: object) -> None:
                return None

        def fake_urlopen(url: str, timeout: int = 30) -> _FakeResp:
            nonlocal calls
            calls += 1
            return _FakeResp(sample_bytes)

        with tempfile.TemporaryDirectory(prefix="test_stdcell_fetch_") as td:
            cache_dir = Path(td) / "cache"
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                fetched = verify_spine.fetch_pinned_stdcell(
                    cache_dir=cache_dir,
                    url="https://example.invalid/sg13cmos5l_stdcell.v",
                    expected_sha256=sample_sha,
                )
                self.assertTrue(fetched.is_file())
                self.assertEqual(fetched.read_bytes(), sample_bytes)
                self.assertEqual(calls, 1)

                # Second call must hit cache without network I/O.
                cached = verify_spine.fetch_pinned_stdcell(
                    cache_dir=cache_dir,
                    url="https://example.invalid/sg13cmos5l_stdcell.v",
                    expected_sha256=sample_sha,
                )
                self.assertEqual(cached, fetched)
                self.assertEqual(calls, 1)

                # Wrong expected SHA-256 must raise SpineVerificationError and not trust bad bytes.
                bad_cache = Path(td) / "bad_cache"
                with self.assertRaisesRegex(verify_spine.SpineVerificationError, "SHA-256"):
                    verify_spine.fetch_pinned_stdcell(
                        cache_dir=bad_cache,
                        url="https://example.invalid/sg13cmos5l_stdcell.v",
                        expected_sha256="0" * 64,
                    )
                self.assertFalse((bad_cache / "sg13cmos5l_stdcell.v").exists())

            # Verify clean-machine discovery with PDK_ROOT/IHP_PDK_ROOT unset and no local PDK.
            fake_bin = Path(td) / "bin"
            fake_bin.mkdir()
            for tool in ("lean", "yosys", "yosys-abc", "z3"):
                p = fake_bin / tool
                p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                p.chmod(0o755)
            empty_home = Path(td) / "empty_home"
            empty_home.mkdir()
            clean_env = {
                "HOME": str(empty_home),
                "PATH": str(fake_bin),
                "LEAN_BIN": str(fake_bin / "lean"),
                "YOSYS_BIN": str(fake_bin / "yosys"),
                "YOSYS_ABC_BIN": str(fake_bin / "yosys-abc"),
                "Z3_BIN": str(fake_bin / "z3"),
            }
            clean_cache = Path(td) / "clean_stdcell_cache"
            with mock.patch.dict(os.environ, clean_env, clear=True), mock.patch(
                "pathlib.Path.home", return_value=empty_home
            ):
                with self.assertRaisesRegex(
                    verify_spine.SpineVerificationError, "sg13cmos5l_stdcell.v"
                ):
                    verify_spine.discover_tools(
                        allow_fetch_stdcell=False, stdcell_cache_dir=clean_cache
                    )

                with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), mock.patch.object(
                    verify_spine, "PINNED_STDCELL_SHA256", sample_sha
                ):
                    tp = verify_spine.discover_tools(
                        allow_fetch_stdcell=True, stdcell_cache_dir=clean_cache
                    )
                    self.assertEqual(tp.stdcell_v, clean_cache / "sg13cmos5l_stdcell.v")
                    self.assertIn("fetched:", tp.stdcell_source)

    def test_equivalence_wrapper_exposes_every_sram_pin(self) -> None:
        """Count wrapper output bits from its text: 24 pad bits and 93 per SRAM."""
        for srams in (1, 5, 6):
            text = verify_spine.build_gl_dsec_wrapper_verilog(srams)
            ports = text.split(");", 1)[0]
            bits = 0
            for msb, names in re.findall(r"output wire (?:\[(\d+):0\] )?([^;]*?)(?=,?\n)", ports):
                bits += (int(msb or 0) + 1) * len([n for n in names.split(",") if n.strip()])
            self.assertEqual(bits, 24 + 93 * srams)
        self.assertEqual(verify_spine.aiger_output_count(b"aig 9 3 2 489 4\n489\n"), 489)
        with self.assertRaises(verify_spine.SpineVerificationError):
            verify_spine.aiger_output_count(b"aag 1\n")

    def test_quick_mode_skips_lean_and_labels_output_partial(self) -> None:
        fake_tools = verify_spine.ToolPaths(
            lean=None,
            yosys=Path("/bin/echo"),
            yosys_abc=Path("/bin/echo"),
            z3=Path("/bin/echo"),
            ric3=None,
            stdcell_v=Path("/bin/echo"),
        )
        fake_smt = {
            "suites_verified": 7,
            "total_checks": 50,
            "suites": {},
            "models_cache": {},
            "elapsed_sec": 1.23,
        }
        fake_gl = {
            "gl_netlist": "verification/records/librelane-gds-signoff-check/artifacts/20261228-204000-222e0d4/reference-asrouted.v",
            "sram_macros_verified": 4,
            "output_bits_verified": 24 + 93 * 4,
            "address_controls_caught": ["sram0_A_ADDR[9]"],
            "assertions_proved": 47,
            "assertions_total": 47,
            "elapsed_sec": 2.34,
            "_cache": {},
        }
        fake_se = {
            "second_engine_ic3_pdr_sec": 0.5,
            "serial_load_unbounded_pdr_ric3_sec": 0.6,
            "serial_load_16385_edge_replay_sec": 0.4,
            "assertions_proved": 27,
            "ric3_used": False,
            "elapsed_sec": 0.8,
        }

        def fake_eval_fault(fault: verify_spine.FaultSpec, *args: object, **kwargs: object) -> dict[str, object]:
            if fault.kind in verify_spine.LEAN_EXPORT_FAULT_KINDS:
                raise AssertionError(f"{fault.name} should be skipped in --quick mode")
            return {
                "name": fault.name,
                "layer": fault.layer,
                "target": fault.target,
                "killed": True,
                "kill_reason": "mocked kill",
                "elapsed_sec": 0.05,
            }

        with tempfile.TemporaryDirectory(prefix="test_quick_mode_") as td:
            for flag in ("--quick", "--skip-lean"):
                json_out = Path(td) / f"summary_{flag.lstrip('-')}.json"
                out_buf = io.StringIO()
                with (
                    mock.patch.object(verify_spine, "discover_tools", return_value=fake_tools) as m_disc,
                    mock.patch.object(verify_spine, "verify_lean_spine") as m_lean,
                    mock.patch.object(
                        verify_spine,
                        "verify_all_rtl_smt_suites",
                        side_effect=lambda *a, **k: dict(fake_smt),
                    ),
                    mock.patch.object(
                        verify_spine,
                        "verify_gate_level_equiv",
                        side_effect=lambda *a, **k: dict(fake_gl),
                    ),
                    mock.patch.object(
                        verify_spine,
                        "verify_second_engine_and_serial_load",
                        return_value=dict(fake_se),
                    ),
                    mock.patch.object(verify_spine, "evaluate_single_fault", side_effect=fake_eval_fault),
                    contextlib.redirect_stdout(out_buf),
                ):
                    rc = verify_spine.main([flag, "--json-out", str(json_out)])

                self.assertEqual(rc, 0)
                m_lean.assert_not_called()
                self.assertFalse(m_disc.call_args.kwargs.get("require_lean", True))
                stdout = out_buf.getvalue()
                self.assertIn("PARTIAL (Lean rebuild skipped)", stdout)
                self.assertIn("[SKIPPED in --quick] Stage 1", stdout)
                self.assertIn("[SKIPPED in --quick] Stage 2", stdout)
                self.assertIn("[SKIPPED in --quick] Stage 2b", stdout)
                self.assertIn("[SKIPPED in --quick] Stage 3", stdout)
                self.assertIn("rIC3 not installed", stdout)
                self.assertNotIn("8-Layer Silicon-to-Host Formal Spine verified", stdout)

                report = json.loads(json_out.read_text(encoding="utf-8"))
                self.assertEqual(report["status"], "PARTIAL")
                self.assertTrue(report["partial"])
                self.assertTrue(report["quick_mode"])
                self.assertIsNone(report["lean"])
                self.assertIsNone(report["boot_rom"])
                self.assertIsNone(report["eth10bt_images"])
                self.assertIsNone(report["cycle_table"])
                self.assertEqual(report["mutants"]["killed"], 20)
                self.assertEqual(report["mutants"]["total"], 20)
                self.assertEqual(
                    report["mutants"]["skipped"],
                    [
                        "asm_cycle_table_drift",
                        "eth_10bt_p_hex_word_drift",
                        "eth_10bt_n_hex_word_drift",
                        "eth_10bt_p_halfbit_off_by_one",
                        "eth_10bt_p_missing_midbit_transition",
                        "eth_10bt_n_polarity_flip",
                        "eth_10bt_align_wait_off_by_one",
                        "classifier_supervisor_grants_bus_pin",
                    ],
                )
                self.assertGreaterEqual(len(report["skipped"]), 4)

            err_buf = io.StringIO()
            with (
                mock.patch.object(verify_spine, "discover_tools", return_value=fake_tools),
                contextlib.redirect_stderr(err_buf),
            ):
                rc_fault = verify_spine.main(["--quick", "--inject-fault", "asm_cycle_table_drift"])
            self.assertEqual(rc_fault, 1)
            self.assertIn("--quick", err_buf.getvalue())

    def test_eth10bt_hex_drift_is_rejected(self) -> None:
        tables: dict[str, list[int]] = {}
        for tag, path in verify_spine.LAYER9_HEX:
            words = [int(ln, 16) for ln in path.read_text(encoding="utf-8").split()]
            tables[tag] = words + [0] * (256 - len(words))
        ok = verify_spine.verify_eth10bt_hex_consistency(tables)
        self.assertEqual(ok["ETH10BT_P"]["padded_words"], 256)
        for tag, _ in verify_spine.LAYER9_HEX:
            drifted = {k: list(v) for k, v in tables.items()}
            drifted[tag][0] ^= 1
            with self.assertRaises(verify_spine.SpineVerificationError):
                verify_spine.verify_eth10bt_hex_consistency(drifted)

    def test_eth10bt_hex_mutant_is_not_killed_without_a_clean_baseline(self) -> None:
        fault = next(f for f in verify_spine.FAULT_CATALOG if f.name == "eth_10bt_p_hex_word_drift")
        args = (fault, None, Path("unused"), [], [])
        with self.assertRaises(RuntimeError):
            verify_spine.evaluate_single_fault(*args, lean_eth={})

    def test_full_mode_binds_mutant_sweep_arguments_by_position(self) -> None:
        """The sweep submits `evaluate_single_fault` positionally; a shifted slot must fail."""
        signature = inspect.signature(verify_spine.evaluate_single_fault)
        bound: list[dict[str, object]] = []

        def fake_eval_fault(*args: object) -> dict[str, object]:
            call = signature.bind(*args).arguments
            bound.append(call)
            fault = call["fault"]
            return {"name": fault.name, "killed": True}

        gl_cache = {"marker": "gl"}
        eth = {"ETH10BT_P": [1], "ETH10BT_N": [2]}
        olean_cache = {"lean.Layer1Isa": b"olean"}
        lean = {
            "theorem_count": 1,
            "rom256": [3],
            "lean_cycles": [4],
            "eth10bt": eth,
            "olean_cache": olean_cache,
            "elapsed_sec": 0.0,
        }
        with (
            mock.patch.object(verify_spine, "discover_tools") as m_disc,
            mock.patch.object(verify_spine, "verify_lean_spine", return_value=lean),
            mock.patch.object(
                verify_spine,
                "verify_boot_rom_consistency",
                return_value={"shipped_words": 1, "elapsed_sec": 0.0},
            ),
            mock.patch.object(
                verify_spine,
                "verify_eth10bt_hex_consistency",
                return_value={"ETH10BT_P": {"shipped_words": 1}, "elapsed_sec": 0.0},
            ),
            mock.patch.object(
                verify_spine,
                "verify_cycle_table_and_reports",
                return_value={"words_verified": 1, "reports_verified": 1, "elapsed_sec": 0.0},
            ),
            mock.patch.object(
                verify_spine,
                "verify_all_rtl_smt_suites",
                return_value={"total_checks": 1, "suites_verified": 1, "models_cache": {}, "elapsed_sec": 0.0},
            ),
            mock.patch.object(
                verify_spine,
                "verify_gate_level_equiv",
                return_value={
                    "assertions_proved": 1,
                    "assertions_total": 1,
                    "output_bits_verified": 1,
                    "address_controls_caught": [],
                    "gl_netlist": "x",
                    "elapsed_sec": 0.0,
                    "_cache": gl_cache,
                },
            ),
            mock.patch.object(verify_spine, "evaluate_single_fault", side_effect=fake_eval_fault),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            m_disc.return_value.stdcell_v = None
            m_disc.return_value.stdcell_source = "local"
            rc = verify_spine.main(["--skip-second-engine"])

        self.assertEqual(rc, 0)
        self.assertEqual(len(bound), len(verify_spine.FAULT_CATALOG))
        for call in bound:
            self.assertIs(call["gl_cache"], gl_cache)
            self.assertEqual(call["repo_root"], verify_spine.REPO_ROOT)
            self.assertIs(call["allow_auto_synth"], True)
            self.assertIs(call["lean_eth"], eth)
            self.assertIs(call["lean_olean_cache"], olean_cache)

    def test_lean_proof_mutant_rebuilds_transitive_dependencies_and_checks_expected_error(self) -> None:
        fault = verify_spine.FAULT_BY_NAME["eth_10bt_p_halfbit_off_by_one"]
        image = "Layer9Eth10btImage.lean"
        timing = "Layer9FirmwareTiming.lean"
        complement = "Layer9Eth10btComplement.lean"
        cache = {mod: b"clean" for mod, _ in verify_spine.LEAN_MODULES}
        tools = verify_spine.ToolPaths(
            lean=Path("/bin/echo"), yosys=Path("/bin/echo"),
            yosys_abc=Path("/bin/echo"), z3=Path("/bin/echo"), ric3=None, stdcell_v=None,
        )

        def evaluate():
            return verify_spine.evaluate_single_fault(
                fault, tools, Path("unused"), [], [], lean_olean_cache=cache,
            )

        def run_case(case):
            compiled = []

            def compile_lean(args, *, env, **kwargs):
                src = Path(args[-1])
                olean = Path(args[args.index("-o") + 1])
                self.assertEqual(args[1], "--json")
                self.assertFalse(olean.exists(), "a clean affected module shadowed the mutant")
                compiled.append(src.name)
                if src.name == image and case == "bad image":
                    return subprocess.CompletedProcess(args, 1, "", "bad image syntax")
                if src.name == timing and case != "survives":
                    image_olean = Path(env["LEAN_PATH"]) / "lean/Layer9Eth10btImage.olean"
                    self.assertEqual(image_olean.read_bytes(), b"rebuilt")
                    line = next(
                        i for i, ln in enumerate(src.read_text().splitlines(), 1)
                        if ln.endswith("-- proof-obligation: td-plus-halfbit")
                    )
                    err = {
                        "severity": "error", "fileName": str(src), "pos": {"line": line},
                        "data": "Tactic `rfl` failed: expected opcode 0",
                    }
                    rc = 1
                    if case == "missing import":
                        err.update(pos={"line": 1}, data="object file Layer7OpenDrain.olean does not exist")
                    if case == "wrong obligation":
                        err["pos"]["line"] -= 1
                    if case == "signalled":
                        rc = -9
                    return subprocess.CompletedProcess(args, rc, json.dumps(err), "")
                olean.write_bytes(b"rebuilt")
                return subprocess.CompletedProcess(args, 0, "", "")

            with (
                mock.patch.object(verify_spine.subprocess, "run", side_effect=compile_lean),
                mock.patch.object(verify_spine, "verify_eth10bt_hex_consistency", side_effect=AssertionError(
                    "Stage 2b hex comparison must not run"
                )),
            ):
                if case == "survives":
                    self.assertFalse(evaluate()["killed"])
                    self.assertEqual(compiled, [image, timing, "Layer9PassiveListen.lean", complement])
                elif case == "expected failure":
                    result = evaluate()
                    self.assertTrue(result["killed"])
                    self.assertIn(timing, result["kill_reason"])
                    self.assertIn("td-plus-halfbit", result["kill_reason"])
                    self.assertEqual(compiled, [image, timing])
                elif case == "bad image":
                    with self.assertRaisesRegex(RuntimeError, "Mutated Layer9Eth10btImage.lean failed"):
                        evaluate()
                    self.assertEqual(compiled, [image])
                else:
                    with self.assertRaisesRegex(RuntimeError, "Unexpected Lean failure"):
                        evaluate()

        for case in ("survives", "expected failure", "bad image", "missing import", "wrong obligation", "signalled"):
            with self.subTest(case=case):
                run_case(case)

        del cache["lean.Layer7OpenDrain"]
        with self.assertRaisesRegex(RuntimeError, "Incomplete clean Lean cache.*Layer7OpenDrain"):
            evaluate()

    @classmethod
    @cache
    def _mutation_toolchain(cls) -> tuple[Path, dict[str, bytes]]:
        lean = verify_spine._find_binary("lean", ())
        if lean is None:
            raise unittest.SkipTest("Lean is required to compile the firmware mutation controls")
        baseline = cls.lean_cache or verify_spine.verify_lean_spine(lean, run_exporter=False)
        return lean, baseline["olean_cache"]

    def test_waveform_proofs_accept_equivalent_encodings(self) -> None:
        lean, cache = self._mutation_toolchain()
        controls = {
            "eth_10bt_p_halfbit_off_by_one": "0xB000#16 -- 0x45",
            "eth_10bt_p_missing_midbit_transition": "0xA201#16 -- 0x2C",
            "eth_10bt_n_polarity_flip": "0xA701#16 -- 0x1C",
            "eth_10bt_align_wait_off_by_one": "0xB104#16 -- 0x0A",
        }
        for name, encoding in controls.items():
            with self.subTest(fault=name, encoding=encoding):
                equivalent = replace(verify_spine.FAULT_BY_NAME[name], new_text=encoding)
                verify_spine.check_lean_proof_mutant(equivalent, lean, REPO_ROOT, cache)

    def test_classifier_loader_rejects_mask_write_before_crc_verdict(self) -> None:
        lean, cache = self._mutation_toolchain()
        fault = replace(
            verify_spine.FAULT_BY_NAME["classifier_supervisor_grants_bus_pin"],
            name="classifier_loader_writes_pin_mask",
            old_text="0x2800#16 -- supervisor 0x9B",
            new_text="0xA41C#16 -- supervisor 0x9B",
            lean_proof_obligation="classifier-loader-ownership",
        )
        with self.assertRaisesRegex(verify_spine.SpineVerificationError, "classifier-loader-ownership"):
            verify_spine.check_lean_proof_mutant(fault, lean, REPO_ROOT, cache)

    def test_classifier_handoff_rejects_pin_mask_read(self) -> None:
        lean, cache = self._mutation_toolchain()
        fault = replace(
            verify_spine.FAULT_BY_NAME["classifier_supervisor_grants_bus_pin"],
            name="classifier_handoff_reads_pin_mask",
            old_text="0x921A#16 -- supervisor 0xA6",
            new_text="0x921C#16 -- supervisor 0xA6",
            lean_proof_obligation="classifier-start-ownership",
        )
        with self.assertRaisesRegex(verify_spine.SpineVerificationError, "classifier-start-ownership"):
            verify_spine.check_lean_proof_mutant(fault, lean, REPO_ROOT, cache)

    def test_classifier_ownership_proofs_reject_dependence_on_physical_pins(self) -> None:
        lean, cache = self._mutation_toolchain()
        baseline = verify_spine.FAULT_BY_NAME["classifier_supervisor_grants_bus_pin"]
        phases = (
            ("release", "0x24", "1C00", "9C00", "9D00", "classifier-listen-mask"),
            ("start", "0xA9", "5200", "9000", "9100", "classifier-start-ownership"),
        )
        for phase, address, original, ui_read, uio_read, obligation in phases:
            for port, encoding in (("UI_IN", ui_read), ("UIO_IN", uio_read)):
                with self.subTest(phase=phase, port=port):
                    # Both replaced instructions normally leave zero in the
                    # destination register on this path. A pin read can change it.
                    fault = replace(
                        baseline,
                        name=f"classifier_{phase}_reads_{port.lower()}",
                        old_text=f"0x{original}#16 -- supervisor {address}",
                        new_text=f"0x{encoding}#16 -- supervisor {address}",
                        lean_proof_obligation=obligation,
                    )
                    with self.assertRaisesRegex(verify_spine.SpineVerificationError, obligation):
                        verify_spine.check_lean_proof_mutant(fault, lean, REPO_ROOT, cache)


if __name__ == "__main__":
    unittest.main()
