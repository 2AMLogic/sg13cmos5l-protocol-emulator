#!/usr/bin/env python3
"""Tests for scripts/check_datasheet.py (issue #110, README catalog #843, rate/framing #981).

    python3 scripts/test_check_datasheet.py
"""
import ast
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_datasheet  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


def copy_tree(dst: Path) -> None:
    (dst / "docs").mkdir()
    shutil.copy(REPO / "docs" / "info.md", dst / "docs" / "info.md")
    shutil.copy(REPO / "README.md", dst / "README.md")
    shutil.copy(REPO / "docs" / "silicon-assurance-audit.md", dst / "docs")
    for rel in (
        "docs/formal-proofs.md", "docs/formal-verification.md", "formal/README.md",
        "docs/submission/row13-ps2.md", "docs/submission/verification.md",
        "docs/ROADMAP.md", "docs/submission/README.md", "docs/submission/architecture.md",
    ):
        (dst / rel).parent.mkdir(exist_ok=True)
        shutil.copy(REPO / rel, dst / rel)
    (dst / "docs" / "data").mkdir()
    shutil.copy(REPO / "docs" / "data" / "silicon_assurance_summary.json", dst / "docs" / "data")
    shutil.copytree(REPO / "firmware" / "asm", dst / "firmware" / "asm")
    shutil.copytree(REPO / "firmware" / "build", dst / "firmware" / "build")
    if (REPO / "firmware" / "protocol_catalog.json").is_file():
        shutil.copy(
            REPO / "firmware" / "protocol_catalog.json",
            dst / "firmware" / "protocol_catalog.json",
        )
    if (REPO / "firmware" / "roster.json").is_file():
        shutil.copy(REPO / "firmware" / "roster.json", dst / "firmware" / "roster.json")
    (dst / "scripts").mkdir()
    shutil.copy(REPO / "scripts" / "run_silicon_assurance.py", dst / "scripts" / "run_silicon_assurance.py")
    (dst / "firmware" / "tools").symlink_to(REPO / "firmware" / "tools")
    # only link targets are needed; share the checkout's tree, read-only
    (dst / "verification").symlink_to(REPO / "verification")


class TreeTestCase(unittest.TestCase):
    """A scratch copy of every tree the checker reads."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        copy_tree(self.root)

    def tearDown(self):
        self.tmp.cleanup()


class DatasheetDrift(TreeTestCase):
    def test_committed_tree_is_in_step(self):
        self.assertEqual(check_datasheet.check(self.root), [])

    def test_added_image_fails(self):
        (self.root / "firmware/asm/new_proto.asm").write_text("HALT\n")
        errs = check_datasheet.check(self.root)
        self.assertTrue(any("new_proto" in e and "no row" in e for e in errs), errs)

    def test_removed_image_fails(self):
        (self.root / "firmware/asm/uart_tx.asm").unlink()
        errs = check_datasheet.check(self.root)
        self.assertTrue(any("lists `uart_tx`" in e for e in errs), errs)

    def test_missing_build_artefact_fails(self):
        (self.root / "firmware/build/spi_mode0.hex").unlink()
        errs = check_datasheet.check(self.root)
        self.assertTrue(any("spi_mode0.hex missing" in e for e in errs), errs)

    def test_stale_numbers_fail(self):
        p = self.root / "firmware/build/uart_tx.cycles.txt"
        p.write_text(p.read_text().replace("WORDS 34", "WORDS 35"))
        errs = check_datasheet.check(self.root)
        self.assertTrue(any("uart_tx" in e and "Words" in e for e in errs), errs)

    def test_row_deleted_from_table_fails(self):
        p = self.root / "docs/info.md"
        lines = [ln for ln in p.read_text().splitlines(True) if not ln.startswith("| [`i2c_std`]")]
        p.write_text("".join(lines))
        errs = check_datasheet.check(self.root)
        self.assertTrue(any("i2c_std.asm is committed" in e for e in errs), errs)


class ReadmeCatalogDrift(TreeTestCase):
    """README.md's firmware catalog checks Words, nominal rate, cycle counts,
    framing, direction titles, and DR 0015 P1/P2 claims (#843, #981)."""

    def edit_readme(self, old: str, new: str) -> None:
        p = self.root / "README.md"
        text = p.read_text()
        self.assertEqual(text.count(old), 1, old)
        p.write_text(text.replace(old, new))

    def readme_errors(self) -> list:
        return [e for e in check_datasheet.check(self.root) if e.startswith("README.md")]

    def test_only_the_readme_error_is_reported_for_a_count_edit(self):
        self.edit_readme("| `ws2812.asm` | `60` |", "| `ws2812.asm` | `70` |")
        self.assertEqual(
            check_datasheet.check(self.root),
            ["README.md catalog row 5 (`ws2812.asm`): Words `70` != committed reports `60`"],
        )

    def test_range_edit_fails_and_names_the_expected_range(self):
        self.edit_readme("`uart_tx_9600.asm` | `34–177` |", "`uart_tx_9600.asm` | `34–54` |")
        errs = self.readme_errors()
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("README.md catalog row 1 (`uart_tx.asm`, `uart_tx_115200.asm`, `uart_tx_9600.asm`): "
                      "Words `34–54` != committed reports `34–177` (uart_tx 34, uart_tx_115200 177, "
                      "uart_tx_9600 177)", errs[0])

    def test_single_count_rejected_where_images_differ(self):
        self.edit_readme("`uart_tx_9600.asm` | `34–177` |", "`uart_tx_9600.asm` | `34` |")
        errs = self.readme_errors()
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("row 1", errs[0])
        self.assertIn("Words `34` != committed reports `34–177`", errs[0])

    def test_mixed_quoted_and_unquoted_images_all_contribute_to_range(self):
        self.edit_readme("| `uart_tx.asm`,", "| uart_tx.asm,")
        self.assertEqual(self.readme_errors(), [])
        self.edit_readme("`uart_tx_9600.asm` | `34–177` |", "`uart_tx_9600.asm` | `177` |")
        errs = self.readme_errors()
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("README.md catalog row 1", errs[0])
        self.assertIn("Words `177` != committed reports `34–177`", errs[0])

    def test_unparsed_text_after_image_fails(self):
        self.edit_readme("| `ws2812.asm` |", "| `ws2812.asm` plus another image |")
        errs = self.readme_errors()
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("README.md catalog row 5", errs[0])
        self.assertIn("Firmware Image(s)", errs[0])

    def test_range_rejected_where_images_agree(self):
        self.edit_readme("| `swd_probe.asm` | `256` |", "| `swd_probe.asm` | `256–256` |")
        errs = self.readme_errors()
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("row 7", errs[0])
        self.assertIn("Words `256–256` != committed reports `256`", errs[0])

    def test_catalog_table_missing_fails(self):
        p = self.root / "README.md"
        header = "| # | Protocol | Firmware Image(s) | Words (`/256`) |"
        text = p.read_text()
        self.assertEqual(text.count(header), 1)
        p.write_text("".join(ln for ln in text.splitlines(True) if not ln.startswith(header)))
        errs = self.readme_errors()
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("README.md: firmware catalog table missing", errs[0])

    def test_catalog_requires_a_matching_delimiter_row(self):
        delimiter = "|---:|---|---|---:|---|---|---|\n"
        path = self.root / "README.md"
        original = path.read_text()
        for replacement in ("", delimiter.replace("---:", "bad"), delimiter.replace("|---|", "|", 1)):
            with self.subTest(replacement=replacement):
                path.write_text(original)
                self.edit_readme(delimiter, replacement)
                errs = self.readme_errors()
                self.assertEqual(len(errs), 1, errs)
                self.assertIn("delimiter", errs[0])

    def test_empty_catalog_table_fails(self):
        path = self.root / "README.md"
        head, sep, body = path.read_text().partition("| 1 | **UART 8N1 TX**")
        self.assertTrue(sep)
        _, blank, rest = body.partition("\n\n")
        path.write_text(head + blank + rest)
        errs = self.readme_errors()
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("no data rows", errs[0])

    def test_row_without_outer_pipes_is_still_checked(self):
        path = self.root / "README.md"
        lines = path.read_text().splitlines()
        for i, line in enumerate(lines):
            if line.startswith(("|---:|---|---|---:|", "| 5 | **WS2812B")):
                lines[i] = line.strip("|")
        path.write_text("\n".join(lines) + "\n")
        self.assertEqual(self.readme_errors(), [])
        self.edit_readme("| `ws2812.asm` | `60` |", "| `ws2812.asm` | `70` |")
        self.assertEqual(self.readme_errors(), [
            "README.md catalog row 5 (`ws2812.asm`): Words `70` != committed reports `60`",
        ])

    def test_image_report_missing_fails(self):
        (self.root / "firmware/build/ws2812.cycles.txt").unlink()
        errs = check_datasheet.check_readme(self.root)
        self.assertEqual(errs, ["README.md catalog row 5 (`ws2812.asm`): unreadable cycle report: "
                                "firmware/build/ws2812.cycles.txt missing"], errs)

    def test_image_report_without_words_header_fails(self):
        p = self.root / "firmware/build/ws2812.cycles.txt"
        p.write_text(p.read_text().replace("WORDS 60", "WORDS sixty"))
        errs = self.readme_errors()
        self.assertEqual(errs, ["README.md catalog row 5 (`ws2812.asm`): unreadable cycle report: "
                                "firmware/build/ws2812.cycles.txt has no `WORDS n` header"], errs)

    def test_image_name_typo_fails(self):
        self.edit_readme("| `ws2812.asm` |", "| `ws2812_tx.asm` |")
        errs = self.readme_errors()
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("README.md catalog row 5 (`ws2812_tx.asm`): unreadable cycle report: "
                      "firmware/build/ws2812_tx.cycles.txt missing", errs[0])

    def test_brace_abbreviation_fails(self):
        self.edit_readme("`spi_mode0.asm`, `spi_mode1.asm`, `spi_mode2.asm`",
                         "`spi_mode{0,1,2}.asm`")
        errs = self.readme_errors()
        self.assertEqual(errs, ["README.md catalog row 3: Firmware Image(s) names `spi_mode{0,1,2}.asm`, "
                                "which is not a plain `<stem>.asm` basename "
                                "(one committed image per name)"], errs)

    def test_emptied_images_cell_fails(self):
        self.edit_readme("| `ws2812.asm` | `60` |", "|  | `60` |")
        errs = self.readme_errors()
        self.assertEqual(errs, ["README.md catalog row 5: no `.asm` image named in the "
                                "Firmware Image(s) cell"], errs)

    def test_rate_drift_fails(self):
        self.edit_readme("`125 kbit/s` (`400` cyc/bit", "`1 Mbit/s` (`50` cyc/bit")
        errs = self.readme_errors()
        self.assertTrue(any("row 9" in e and "125 kbit/s" in e for e in errs), errs)
        self.assertTrue(any("row 9" in e and "1 Mbit/s" in e for e in errs), errs)

    def test_jtag_peak_and_steady_scan_figures_are_required(self):
        readme = self.root / "README.md"
        original = readme.read_text()
        row = next(line for line in original.splitlines() if "| `jtag_probe.asm` |" in line)
        for figure in ("25 MHz", "5.56 MHz", "2.94 MHz", "2 cyc/TCK", "9 cyc/TCK", "17 cyc/TCK"):
            with self.subTest(figure=figure):
                cells = row.split("|")
                cells[5] = cells[5].replace("`", "").replace(figure, "")
                readme.write_text(original.replace(row, "|".join(cells)))
                self.assertTrue(any("row 16" in err and f"`{figure}`" in err
                                    for err in self.readme_errors()))

    def test_framing_or_hardware_crc_drift_fails(self):
        self.edit_readme("8N2 + software `CRC-16/MODBUS`", "8N1 + hardware-assisted `CRC-16/MODBUS`")
        errs = self.readme_errors()
        self.assertTrue(any("row 11" in e and "8N2" in e for e in errs), errs)
        self.assertTrue(any("row 11" in e and "P1 / hardware-assisted" in e for e in errs), errs)

    def test_tx_only_title_on_bidirectional_image_fails(self):
        self.edit_readme("**CAN 2.0A Node (TX + RX)**", "**CAN 2.0A Frame TX**")
        errs = self.readme_errors()
        self.assertTrue(any("row 9" in e and "says TX only" in e for e in errs), errs)

    def test_i2s_or_ws2812_or_ps2_rate_drift_fails(self):
        self.edit_readme("`3.125 MHz` BCLK", "`1.5625 MHz` BCLK")
        self.edit_readme("`793.7 kbit/s`", "`800 kbit/s`")
        self.edit_readme("`12.2–12.4 kHz`", "`12.5 kHz`")
        errs = self.readme_errors()
        self.assertTrue(any("row 15" in e and "3.125 MHz" in e for e in errs), errs)
        self.assertTrue(any("row 5" in e and "793.7 kbit/s" in e for e in errs), errs)
        self.assertTrue(any("row 6" in e and "12.2–12.4 kHz" in e for e in errs), errs)

    def test_duplicate_catalog_key_fails(self):
        # json keeps the last duplicate, which would silently shadow the checked entry
        p = self.root / "firmware/protocol_catalog.json"
        text = p.read_text(encoding="utf-8")
        marker = '"images": {'
        self.assertEqual(text.count(marker), 1)
        p.write_text(text.replace(marker, marker + '"eth_10bt_p": {},'), encoding="utf-8")
        errs = check_datasheet.check_protocol_catalog(self.root)
        self.assertTrue(any("duplicate key 'eth_10bt_p'" in e for e in errs), errs)

    def test_catalog_matches_receive_bank_assignment(self):
        path = self.root / "firmware/protocol_catalog.json"
        doc = json.loads(path.read_text())
        doc["images"]["usb_ls_rx_e3_report"]["bank"] = 2
        path.write_text(json.dumps(doc))
        errors = check_datasheet.check_protocol_catalog(self.root)
        self.assertTrue(any("usb_ls_rx_e3_report must match roster bank 3" in e for e in errors), errors)

    def test_protocol_catalog_json_checked_against_firmware(self):
        cat_path = self.root / "firmware" / "protocol_catalog.json"
        doc = json.loads(cat_path.read_text(encoding="utf-8"))
        doc["images"]["modbus_rtu"]["uses_p1_crc"] = True
        doc["images"]["modbus_rtu"]["cycles_per_unit"] = [50, 50]
        cat_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        errs = check_datasheet.check(self.root)
        self.assertTrue(any("modbus_rtu" in e and "uses_p1_crc" in e for e in errs), errs)
        self.assertTrue(any("modbus_rtu" in e and "BIT-PERIOD-CYCLES 434" in e for e in errs), errs)


class AssuranceCountDrift(TreeTestCase):
    """Audit-report and README image / run counts vs the summary JSON."""

    def edit(self, rel: str, old: str, new: str) -> None:
        p = self.root / rel
        text = p.read_text()
        self.assertEqual(text.count(old), 1, old)
        p.write_text(text.replace(old, new))

    def _track1(self) -> dict:
        doc = json.loads((self.root / "docs/data/silicon_assurance_summary.json").read_text())
        return doc["tracks"]["track1_post_pnr_sdf_protocols"]

    def image_count(self) -> int:
        return self._track1()["firmware_image_count"]

    def committed_image_count(self) -> int:
        return len(list((self.root / "firmware/build").glob("*.hex")))

    def cycle_report_count(self) -> int:
        return len(list((self.root / "firmware/build").rglob("*.cycles.txt")))

    def all_sdf_runs(self) -> int:
        t1 = self._track1()
        return t1["total_sdf_corner_runs"] + t1["multi_engine_sdf"]["total_sdf_corner_runs"]

    def total_runs(self) -> int:
        t1 = self._track1()
        multi = t1["multi_engine_sdf"]
        return (
            t1["total_sdf_corner_runs"]
            + multi["total_sdf_corner_runs"]
            + t1["total_rtl_reference_runs"]
            + multi["total_rtl_reference_runs"]
        )

    def _write_pending_map(self, mapping: dict) -> None:
        scripts_dir = self.root / "scripts"
        scripts_dir.mkdir(exist_ok=True)
        runner = scripts_dir / "run_silicon_assurance.py"
        # Keep the docstring: the checker grades the run counts quoted in it.
        docstring = ast.get_docstring(ast.parse(runner.read_text(encoding="utf-8")), clean=False)
        elsewhere, _ = check_datasheet._load_images_checked_elsewhere(self.root)
        runner.write_text(
            f'''"""{docstring}"""\nPENDING_COVERAGE_IMAGES: dict[str, str] = {mapping!r}\n'''
            f"IMAGES_CHECKED_ELSEWHERE: dict[str, str] = {elsewhere!r}\n",
            encoding="utf-8",
        )

    def test_stale_audit_run_count_fails(self):
        total, stale = self.total_runs(), self.total_runs() - 4
        self.edit("docs/silicon-assurance-audit.md", f"`{total}/{total}` PASS", f"`{stale}/{stale}` PASS")
        errs = check_datasheet.check(self.root)
        self.assertTrue(any(f"[{stale}, {stale}]" in e and f"[{total}, {total}]" in e for e in errs), errs)

    def test_stale_readme_image_count_fails(self):
        n = self.committed_image_count()
        self.edit("README.md", f"suite to `{n}` images", f"suite to `{n - 1}` images")
        errs = check_datasheet.check(self.root)
        self.assertTrue(any("README.md" in e and f"[{n - 1}]" in e for e in errs), errs)

    def test_submission_counts_left_at_pre_merge_totals_fail(self):
        n = self.image_count()
        total = self.total_runs()
        self.edit("docs/submission/row13-ps2.md", f"{n} single-engine images",
                  f"{n - 1} single-engine images")
        self.edit("docs/submission/verification.md", f"`{total}/{total}` Track 1 runs PASS",
                  f"`{total - 4}/{total - 4}` Track 1 runs PASS")
        errs = check_datasheet.check_assurance_counts(self.root)
        self.assertEqual({e.split(":")[0] for e in errs},
                         {"docs/submission/row13-ps2.md", "docs/submission/verification.md"})

    def test_combined_track1_run_counts_follow_the_measurements(self):
        total = self.total_runs()
        pages = ("docs/ROADMAP.md", "docs/submission/README.md", "docs/submission/architecture.md")
        for rel in pages:
            self.edit(rel, f"`{total}/{total}` Track 1", f"`{total - 4}/{total - 4}` Track 1")
        errors = check_datasheet.check_assurance_counts(self.root)
        self.assertEqual({err.split(":", 1)[0] for err in errors}, set(pages))

    def test_stale_readme_cycle_report_count_fails(self):
        c = self.cycle_report_count()
        self.edit("README.md", f"`+ {c}` `.cycles.txt` reports", f"`+ {c - 1}` `.cycles.txt` reports")
        errs = check_datasheet.check(self.root)
        self.assertTrue(any("README.md" in e and f"[{c - 1}]" in e for e in errs), errs)

    def test_new_cycle_report_requires_updating_all_documented_counts(self):
        c = self.cycle_report_count()
        (self.root / "firmware/build/new_proto.cycles.txt").touch()
        errs = check_datasheet.check_assurance_counts(self.root)
        self.assertEqual({err.split(":", 1)[0] for err in errs}, {
            "README.md", "docs/formal-proofs.md", "docs/formal-verification.md", "formal/README.md",
        }, errs)
        for err in errs:
            self.assertIn(f"says [{c}], data says [{c + 1}]", err)

    def test_stale_formal_doc_cycle_report_count_fails(self):
        c = self.cycle_report_count()
        stale = c - 1
        for rel, claim in (
            ("docs/formal-proofs.md", "`{}` `.cycles.txt` reports"),
            ("docs/formal-proofs.md", "+ {} .cycles.txt matched"),
            ("docs/formal-verification.md", "`{}` `.cycles.txt` reports"),
            ("docs/formal-verification.md", "**{} firmware reports**"),
            ("docs/formal-verification.md", "`{}` committed `.cycles.txt`"),
            ("formal/README.md", "+ {} `.cycles.txt` match"),
        ):
            path = self.root / rel
            original = path.read_text()
            # Corrupt one count at a time, including repeated claims in the same document.
            matches = list(re.finditer(re.escape(claim.format(c)), original))
            self.assertTrue(matches, (rel, claim))
            for match in matches:
                with self.subTest(rel=rel, claim=claim, offset=match.start()):
                    path.write_text(original[:match.start()] + claim.format(stale) + original[match.end():])
                    errs = check_datasheet.check_assurance_counts(self.root)
                    self.assertTrue(any(rel in e and f"[{stale}]" in e for e in errs), errs)
            path.write_text(original)

    def test_multi_engine_and_pending_images_count_in_readme_but_not_single_engine_audit(self):
        pending, pending_errs = check_datasheet._load_pending_coverage_images(self.root)
        self.assertEqual(pending_errs, [])
        elsewhere, elsewhere_errs = check_datasheet._load_images_checked_elsewhere(self.root)
        self.assertEqual(elsewhere_errs, [])
        multi_stems = set(self._track1()["multi_engine_sdf"]["covered_firmware_images"])
        self.assertIn("eth_10bt_p", multi_stems)
        self.assertIn("eth_10bt_n", multi_stems)
        self.assertEqual(
            self.committed_image_count() - self.image_count(),
            len(multi_stems | set(pending) | set(elsewhere)),
        )
        self.assertEqual(check_datasheet.check_assurance_counts(self.root), [])

    def test_image_checked_elsewhere_needs_a_record_and_an_image(self):
        # `verification` is a link to the checkout: edit the list, never the records.
        runner = self.root / "scripts/run_silicon_assurance.py"
        text = runner.read_text(encoding="utf-8")
        entry = '"swd_target": "firmware-swd-target-gate-level"'
        self.assertIn(entry, text)
        runner.write_text(text.replace(entry, '"swd_target": "no-such-experiment"'), encoding="utf-8")
        (self.root / "firmware/build/edge_capture.hex").unlink()
        errs = check_datasheet.check_assurance_counts(self.root)
        self.assertTrue(any("swd_target" in e and "no record" in e for e in errs), errs)
        self.assertTrue(any("missing firmware/build/edge_capture.hex" in e for e in errs), errs)

    def test_missing_pending_list_is_an_error(self):
        (self.root / "scripts/run_silicon_assurance.py").unlink()
        errs = check_datasheet.check_assurance_counts(self.root)
        self.assertTrue(any("run_silicon_assurance.py: missing" in e for e in errs), errs)

    def test_new_image_not_in_summary_fails(self):
        n = self.image_count()
        (self.root / "firmware/build/new_proto.hex").write_text("F000\n")
        errs = check_datasheet.check_assurance_counts(self.root)
        self.assertTrue(any(f"summary.json covers {n} images" in e for e in errs), errs)
        self.assertTrue(any("new_proto" in e for e in errs), errs)

    def test_missing_single_engine_inventory_fails(self):
        summary_path = self.root / "docs/data/silicon_assurance_summary.json"
        doc = json.loads(summary_path.read_text(encoding="utf-8"))
        del doc["tracks"]["track1_post_pnr_sdf_protocols"]["firmware_images"]
        summary_path.write_text(json.dumps(doc), encoding="utf-8")
        errs = check_datasheet.check_assurance_counts(self.root)
        self.assertTrue(any("no usable firmware_images" in e for e in errs), errs)

    def test_missing_single_engine_hash_fails(self):
        summary_path = self.root / "docs/data/silicon_assurance_summary.json"
        doc = json.loads(summary_path.read_text())
        entry = doc["tracks"]["track1_post_pnr_sdf_protocols"]["firmware_images"][0]
        del entry["hex_sha256"]
        summary_path.write_text(json.dumps(doc))
        errs = check_datasheet.check_assurance_counts(self.root)
        self.assertTrue(any(entry["image"] in e and "hex_sha256" in e for e in errs), errs)

    def test_multi_engine_sha256_mismatch_fails(self):
        summary_path = self.root / "docs/data/silicon_assurance_summary.json"
        doc = json.loads(summary_path.read_text(encoding="utf-8"))
        demos = doc["tracks"]["track1_post_pnr_sdf_protocols"]["multi_engine_sdf"]["demos"]
        eth_demo = next(d for d in demos if d["demo_id"] == "multi_engine_eth_10bt")
        eth_demo["loaded_banks"]["0"]["sha256"] = "0" * 64
        summary_path.write_text(json.dumps(doc), encoding="utf-8")
        errs = check_datasheet.check_assurance_counts(self.root)
        self.assertTrue(any("eth_10bt_p" in e for e in errs), errs)

    def test_pending_coverage_image_must_be_explicitly_recorded(self):
        base_pending, pending_errs = check_datasheet._load_pending_coverage_images(self.root)
        self.assertEqual(pending_errs, [])
        n = self.committed_image_count()
        (self.root / "firmware/build/pending_proto.hex").write_text("F000\n")
        self.edit("README.md", f"suite to `{n}` images", f"suite to `{n + 1}` images")

        self._write_pending_map(base_pending)
        errs = check_datasheet.check_assurance_counts(self.root)
        self.assertTrue(any("pending_proto" in e for e in errs), errs)

        updated = dict(base_pending)
        updated["pending_proto"] = "#9999"
        self._write_pending_map(updated)
        self.assertEqual(check_datasheet.check_assurance_counts(self.root), [])

    def test_multi_engine_demo_coverage_passes_when_pending_emptied(self):
        import hashlib

        base_pending, _ = check_datasheet._load_pending_coverage_images(self.root)
        elsewhere, _ = check_datasheet._load_images_checked_elsewhere(self.root)
        n = self.committed_image_count()
        extra_hex = self.root / "firmware/build/lockstep_demo.hex"
        extra_hex.write_text("1090\n", encoding="utf-8")
        self.edit("README.md", f"suite to `{n}` images", f"suite to `{n + 1}` images")

        summary_path = self.root / "docs/data/silicon_assurance_summary.json"
        doc = json.loads(summary_path.read_text(encoding="utf-8"))
        demos = doc["tracks"]["track1_post_pnr_sdf_protocols"]["multi_engine_sdf"]["demos"]
        stems_to_bind = sorted(set(base_pending) | {"lockstep_demo"})
        self.edit("docs/submission/verification.md",
                  f"covers all {n - len(base_pending) - len(elsewhere)} loadable images",
                  f"covers all {n + 1 - len(elsewhere)} loadable images")
        banks = {}
        for idx, stem in enumerate(stems_to_bind):
            hpath = self.root / "firmware/build" / f"{stem}.hex"
            banks[str(idx)] = {
                "image": stem,
                "sha256": hashlib.sha256(hpath.read_bytes()).hexdigest(),
            }
        demos[0]["loaded_banks"].update({f"extra_{k}": v for k, v in banks.items()})
        summary_path.write_text(json.dumps(doc), encoding="utf-8")

        self._write_pending_map({})
        self.assertEqual(check_datasheet.check_assurance_counts(self.root), [])

        self._write_pending_map({"lockstep_demo": "#980"})
        errs = check_datasheet.check_assurance_counts(self.root)
        self.assertTrue(any("lockstep_demo" in e and "PENDING_COVERAGE_IMAGES" in e for e in errs), errs)

    def test_submission_single_engine_count_cannot_include_the_ethernet_pair(self):
        singles = self.image_count()
        self.edit(
            "docs/submission/verification.md",
            f"{singles} single-engine images",
            f"{self.committed_image_count()} single-engine images",
        )
        errs = check_datasheet.check_assurance_counts(self.root)
        self.assertTrue(any("docs/submission/verification.md" in err for err in errs), errs)

    def test_stale_runner_docstring_count_fails(self):
        sdf = self._track1()["total_sdf_corner_runs"]
        self.edit(
            "scripts/run_silicon_assurance.py",
            f"= {sdf} post-PnR SDF GLS runs",
            f"= {sdf - 3} post-PnR SDF GLS runs",
        )
        errs = check_datasheet.check_assurance_counts(self.root)
        self.assertTrue(any("run_silicon_assurance.py" in e and str(sdf - 3) in e for e in errs), errs)

    def test_removed_claim_fails(self):
        sdf = self.all_sdf_runs()
        self.edit("docs/silicon-assurance-audit.md", f"across all `{sdf}` SDF runs", "across all SDF runs")
        errs = check_datasheet.check(self.root)
        self.assertTrue(any("not found" in e for e in errs), errs)

if __name__ == "__main__":
    unittest.main()
