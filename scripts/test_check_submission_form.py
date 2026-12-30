#!/usr/bin/env python3
"""Tests for scripts/check_submission_form.py (issue #991). Stdlib only.

Every required failure mode is tested on an isolated mutated copy of the
committed submission packet or config file; committed repository files are
only read.

    python3 scripts/test_check_submission_form.py
"""

from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_submission_form as csf  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
DOC = REPO / csf.DOC_REL
CONFIG = REPO / csf.CONFIG_REL


def replace_answer(text: str, qid: str, new_answer: str | None) -> str:
    """Replace `qid`'s fenced answer body, or drop the whole block if None."""
    pattern = re.compile(
        rf"<!--\s*form-answer:{re.escape(qid)}:begin\s*-->.*?"
        rf"<!--\s*form-answer:{re.escape(qid)}:end\s*-->",
        re.S,
    )
    m = pattern.search(text)
    if not m:
        raise AssertionError(f"missing {qid} block in committed fixture")
    if new_answer is None:
        return text[: m.start()] + text[m.end() :]
    replacement = (
        f"<!-- form-answer:{qid}:begin -->\n"
        f"```text\n{new_answer}\n```\n"
        f"<!-- form-answer:{qid}:end -->"
    )
    return text[: m.start()] + replacement + text[m.end() :]


class SubmissionFormCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.doc_text = DOC.read_text(encoding="utf-8")
        cls.cfg_data = json.loads(CONFIG.read_text(encoding="utf-8"))

    def run_doc_check(
        self,
        text: str,
        *,
        cfg: dict[str, object] | None = None,
        readme_text: str | None = None,
        max_inline_words: int = csf.MAX_INLINE_WORDS,
    ) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            # Mirror docs/submission/ depth under a scratch path, while passing
            # repo_root=REPO so working-tree paths resolve against REPO.
            sub_dir = tmp_dir / "docs" / "submission"
            sub_dir.mkdir(parents=True, exist_ok=True)
            doc_path = sub_dir / "form-answers.md"
            doc_path.write_text(text, encoding="utf-8")

            cfg_path = CONFIG
            if cfg is not None:
                cfg_path = tmp_dir / "config.json"
                cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

            readme_path = REPO / csf.README_REL
            if readme_text is not None:
                readme_path = sub_dir / "README.md"
                readme_path.write_text(readme_text, encoding="utf-8")

            return csf.check_submission_form(
                REPO,
                doc_path=doc_path,
                config_path=cfg_path,
                readme_path=readme_path,
                max_inline_words=max_inline_words,
            )

    def assertFails(self, errs: list[str], *needles: str) -> None:
        self.assertTrue(errs, "expected check_submission_form to fail, but it passed")
        for needle in needles:
            self.assertTrue(
                any(needle in e for e in errs),
                f"expected an error mentioning {needle!r}, got: {errs}",
            )

    # --- committed repository passes ---------------------------------------
    def test_committed_packet_passes(self) -> None:
        self.assertEqual(csf.check_submission_form(REPO), [])

    def test_cli_exits_zero_on_committed_repo(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = csf.main(["--root", str(REPO)])
        self.assertEqual(rc, 0, err.getvalue())
        self.assertIn("PASS", out.getvalue())

    # --- Q12-Q16 <=100 words and Google Form regex -------------------------
    def test_missing_q12_to_q16_answer_fails(self) -> None:
        for qid in csf.INLINE_WORD_LIMIT_IDS:
            with self.subTest(qid=qid):
                errs = self.run_doc_check(replace_answer(self.doc_text, qid, None))
                self.assertFails(errs, qid, "missing")

    def test_empty_or_whitespace_q12_to_q16_answer_fails(self) -> None:
        for qid in csf.INLINE_WORD_LIMIT_IDS:
            for blank in ("", "   \t  "):
                with self.subTest(qid=qid, blank=blank):
                    errs = self.run_doc_check(replace_answer(self.doc_text, qid, blank))
                    self.assertFails(errs, qid, "empty")

    def test_q12_to_q16_exceeding_100_words_fails_even_when_form_regex_matches(self) -> None:
        # 101 words matches ^\s*\S+(\s+\S+){0,102}\s*$ (up to 103 words),
        # so the binding <= 100-word check must still reject it.
        over_100 = " ".join(f"w{i}" for i in range(101))
        self.assertIsNotNone(csf.FORM_WORD_RE.fullmatch(over_100))
        for qid in csf.INLINE_WORD_LIMIT_IDS:
            with self.subTest(qid=qid):
                errs = self.run_doc_check(replace_answer(self.doc_text, qid, over_100))
                self.assertFails(errs, qid, "101", "100")

    def test_q12_to_q16_failing_google_form_regex_fails(self) -> None:
        # 104 words violates ^\s*\S+(\s+\S+){0,102}\s*$; even if max_inline_words
        # were raised above 104, the independent Google Form regex check fails.
        over_regex = " ".join(f"w{i}" for i in range(104))
        self.assertIsNone(csf.FORM_WORD_RE.fullmatch(over_regex))
        errs = self.run_doc_check(
            replace_answer(self.doc_text, "Q14", over_regex),
            max_inline_words=110,
        )
        self.assertFails(errs, "Q14", r"^\s*\S+(\s+\S+){0,102}\s*$")

    # --- path and GitHub blob/tree link verification -----------------------
    def test_missing_repo_relative_path_in_answer_fails(self) -> None:
        bad = replace_answer(
            self.doc_text,
            "Q13",
            "Protocols run in firmware; edit firmware/asm/does_not_exist.asm and rebuild.",
        )
        errs = self.run_doc_check(bad)
        self.assertFails(errs, "firmware/asm/does_not_exist.asm")

    def test_missing_repo_relative_path_in_prose_code_span_fails(self) -> None:
        bad = self.doc_text + "\nBroken reference: `scripts/no_such_checker.py`.\n"
        errs = self.run_doc_check(bad)
        self.assertFails(errs, "scripts/no_such_checker.py")

    def test_missing_relative_markdown_link_fails(self) -> None:
        bad = self.doc_text + "\nSee [missing doc](no-such-submission-doc.md).\n"
        errs = self.run_doc_check(bad)
        self.assertFails(errs, "no-such-submission-doc.md")

    def test_missing_github_blob_link_fails(self) -> None:
        bad = (
            self.doc_text
            + "\nhttps://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/"
            "c47f080b4b7e9d9b71f18cfdf2d58ad829c6f90c/docs/submission/not_there.md\n"
        )
        errs = self.run_doc_check(bad)
        self.assertFails(errs, "docs/submission/not_there.md")

    # --- dynamic src/config.json template-deviation disclosure -------------
    def test_old_memory_and_power_counts_fail(self) -> None:
        bad = self.doc_text.replace("6 SRAM instances", "5 SRAM instances")
        bad = bad.replace("12 entries", "10 entries")
        self.assertFails(self.run_doc_check(bad), "6 SRAM instances", "12 entries")

    def test_second_buffer_does_not_count_as_first_buffer(self) -> None:
        bad = self.doc_text.replace("u_ext.u_sram and u_ext.u_sram_b", "u_ext.u_sram_b")
        self.assertFails(self.run_doc_check(bad), "missing SRAM instance u_ext.u_sram")

    def test_config_changed_under_packet(self) -> None:
        config = json.loads(json.dumps(self.cfg_data))
        memory = next(v for k, v in config["MACROS"].items() if k.startswith("RM_IHPSG13_"))
        memory["instances"]["u_ext.u_sram_c"] = {}
        config["PDN_MACRO_CONNECTIONS"].pop()
        errs = self.run_doc_check(self.doc_text, cfg=config)
        self.assertFails(errs, "7 SRAM instances", "u_ext.u_sram_c", "11 entries")

    def test_omitting_existing_deviating_config_key_fails(self) -> None:
        bad = self.doc_text.replace("FP_PDN_VPITCH", "OMITTED_PITCH_KEY")
        errs = self.run_doc_check(bad)
        self.assertFails(errs, "FP_PDN_VPITCH")

    def test_newly_added_deviating_config_key_is_caught_dynamically(self) -> None:
        mutated_cfg = dict(self.cfg_data)
        mutated_cfg["BRAND_NEW_CUSTOM_FLOW_KNOB"] = 42
        errs = self.run_doc_check(self.doc_text, cfg=mutated_cfg)
        self.assertFails(errs, "BRAND_NEW_CUSTOM_FLOW_KNOB")

    def test_newly_modified_template_config_key_is_caught_dynamically(self) -> None:
        mutated_cfg = dict(self.cfg_data)
        mutated_cfg["PL_TARGET_DENSITY_PCT"] = 77
        errs = self.run_doc_check(self.doc_text, cfg=mutated_cfg)
        self.assertFails(errs, "PL_TARGET_DENSITY_PCT")

    def test_removed_template_config_key_is_caught_dynamically(self) -> None:
        mutated_cfg = dict(self.cfg_data)
        del mutated_cfg["MAGIC_WRITE_LEF_PINONLY"]
        errs = self.run_doc_check(self.doc_text, cfg=mutated_cfg)
        self.assertFails(errs, "MAGIC_WRITE_LEF_PINONLY")

    # --- Q29 license & owl-emblem disclosure and README link ---------------
    def test_q29_missing_owl_notice_or_issue_992_fails(self) -> None:
        bad = replace_answer(
            self.doc_text,
            "Q29",
            "Everything in this repo is Apache-2.0 (LICENSE) and MIT (site/vendor/three/LICENSE).",
        )
        errs = self.run_doc_check(bad)
        self.assertFails(errs, "art/owl/NOTICE", "#992")

    def test_unlinked_from_submission_readme_fails(self) -> None:
        errs = self.run_doc_check(self.doc_text, readme_text="# Submission tracker\nNo link here.\n")
        self.assertFails(errs, "form-answers.md")


if __name__ == "__main__":
    unittest.main()
