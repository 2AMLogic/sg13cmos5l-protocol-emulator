#!/usr/bin/env python3
"""Offline tests for scripts/check_docs_issue_states.py's text heuristics (#238).

Nothing here calls `gh`: `live_state` is patched, so the digest, owner and
docs modes run end to end offline.

    python3 scripts/test_check_docs_issue_states.py
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_docs_issue_states as c  # noqa: E402

REPO = "2AMLogic/sg13cmos5l-protocol-emulator"


def claims(text):
    return [(n, claim) for _, n, claim, _ in c.claims_in_text(text, REPO)]


def run_cli(mode, *args):
    """(exit code, stdout, stderr) from one `main_*` mode."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = mode(*args)
    return rc, out.getvalue(), err.getvalue()


class Claims(unittest.TestCase):
    def test_state_after_and_before(self):
        self.assertEqual(claims("#217 is still open"), [(217, "open")])
        self.assertEqual(claims("open PR #248 for issue #211"), [(248, "open"), (211, "open")])
        self.assertEqual(claims("PR #84 is unmerged"), [(84, "not-merged")])
        self.assertEqual(claims("#85 is no longer open"), [(85, "closed")])

    def test_asides(self):
        self.assertEqual(claims("#244 (routed glitch) and #217 (no SDF) are still open"),
                         [(244, "open"), (217, "open")])
        self.assertEqual(claims("an open finding (F8, #211)"), [(211, "open")])
        self.assertEqual(claims("the stretch column (issue #235) is closed"), [(235, "closed")])
        self.assertEqual(claims("(for example #160, #207), so agent sessions under the account also open PRs"),
                         [])

    def test_not_state_words(self):
        self.assertEqual(claims("open-drain pins on #244"), [])
        self.assertEqual(claims("an open drain pin, #244"), [])
        self.assertEqual(claims("DR 0012's open items, #135"), [])
        self.assertEqual(claims("opened 2026-10-09 for issue #134"), [])

    def test_breaks(self):
        self.assertEqual(claims("#211 is fixed. The other one is open"), [])
        self.assertEqual(claims("| #211 | open |"), [])
        self.assertEqual(claims("**Updated (#238):** #155 closed"), [(155, "closed")])

    def test_skips(self):
        self.assertEqual(claims("klayout-tools#2635 is still open"), [])
        self.assertEqual(claims("still open: [#2635](https://github.com/2AMLogic/klayout-tools/issues/2635)"), [])
        self.assertEqual(claims(f"open [#44](https://github.com/{REPO}/issues/44)"), [(44, "open")])
        self.assertEqual(claims("#217 is still open <!-- state-ok: dated 2026-10-10 text -->"), [])

    def test_units_join_wrapped_lines(self):
        text = "- #217 is still\n  open, and\n- #44 closed\n\n| #85 | merged |\n"
        units = [" ".join(l.strip() for _, l in u) for u in c.units(text)]
        self.assertEqual(units, ["- #217 is still open, and", "- #44 closed", "| #85 | merged |"])


class Mismatch(unittest.TestCase):
    def test_compare(self):
        closed_issue = {"kind": "issue", "state": "closed", "merged": False}
        merged_pr = {"kind": "pr", "state": "closed", "merged": True}
        open_pr = {"kind": "pr", "state": "open", "merged": False}
        self.assertTrue(c.mismatch("open", closed_issue))
        self.assertFalse(c.mismatch("closed", closed_issue))
        self.assertFalse(c.mismatch("merged", merged_pr))
        self.assertTrue(c.mismatch("merged", open_pr))
        self.assertTrue(c.mismatch("not-merged", merged_pr))
        self.assertFalse(c.mismatch("merged", closed_issue))


class Digest(unittest.TestCase):
    TEXT = (
        "## Current reading\n\n| # | State | Blocking reason | Open issues | Row |\n|---|---|---|---|---|\n"
        "| 1 | unmet | r | #10, #11 | [row 1](#x) |\n"
        "| 2 | unmet | r | #12, #13 | [row 2](#x) |\n"
        "| 3 | met | r | none | [row 3](#x) |\n\n## Spec rows\n"
    )
    TEXT_SHARED = (
        "## Current reading\n\n| # | State | Blocking reason | Open issues | Row |\n|---|---|---|---|---|\n"
        "| 1 | unmet | r | #10, #11 | [row 1](#x) |\n"
        "| 2 | unmet | r | #11, #12 | [row 2](#x) |\n"
        "| 3 | met | r | #10 | [row 3](#x) |\n\n## Spec rows\n"
    )

    def test_flags_closed_pr_and_missing(self):
        live = {
            10: {"kind": "issue", "state": "open", "merged": False},
            11: {"kind": "issue", "state": "closed", "merged": False},
            12: {"kind": "pr", "state": "open", "merged": False},
        }
        self.assertEqual(
            c.digest_problems(self.TEXT, live.get),
            [(1, 11, "is closed"), (2, 12, "is a pull request"), (2, 13, "does not exist")],
        )

    def test_committed_digest_parses(self):
        text = c.check_gap_digest.DEFAULT_PATH.read_text(encoding="utf-8")
        self.assertTrue(c.check_gap_digest.digest_issues(text))


class Owners(unittest.TestCase):
    OPEN = {"kind": "issue", "state": "open", "merged": False}
    CLOSED = {"kind": "issue", "state": "closed", "merged": False}
    PR = {"kind": "pr", "state": "open", "merged": False}
    SRC = {"rows": {
        "2": {"owner": {"waits": "DR 0005 ratification"}},
        "10": {"owner": {"issues": [3]}},
        "1": {"owner": {"issues": [1, 2]}},
        "3": {"evidence": []},
        "4": {"owner": {"issues": [2, 4, 5]}},
    }}

    def run_owners(self, live):
        return c.owner_problems(self.SRC, live.get)

    def test_all_open(self):
        live = {n: self.OPEN for n in (1, 2, 3, 4, 5)}
        allrefs, bad = self.run_owners(live)
        self.assertEqual(bad, [])
        self.assertEqual([(r, n) for r, n, _ in allrefs],
                         [("1", 1), ("1", 2), ("4", 2), ("4", 4), ("4", 5), ("10", 3)])

    def test_shared_closed_missing_pr_and_wait_only(self):
        live = {1: self.OPEN, 2: self.CLOSED, 3: self.OPEN, 4: self.PR}  # 5 missing
        _, bad = self.run_owners(live)
        self.assertEqual(bad, [("1", 2, "closed"), ("4", 2, "closed"),
                               ("4", 4, "is a pull request"), ("4", 5, "does not exist")])

    def test_lookup_failure_propagates(self):
        def boom(num):
            raise c.subprocess.CalledProcessError(1, "gh", stderr="rate limited")
        with self.assertRaises(c.subprocess.CalledProcessError):
            c.owner_problems(self.SRC, boom)

    def test_committed_sources_have_owners(self):
        import json
        refs = c.owner_refs(json.loads(c.DEFAULT_SOURCES.read_text(encoding="utf-8")))
        self.assertTrue(refs)


class Lookup(unittest.TestCase):
    """`gh_lookup` asks `live_state` once per number; only a 404 is cached as None."""
    OPEN = {"kind": "issue", "state": "open", "merged": False}

    def test_repeated_numbers_are_looked_up_once(self):
        with mock.patch.object(c, "live_state", return_value=self.OPEN) as live:
            lookup = c.gh_lookup(REPO)
            self.assertEqual(c.digest_problems(Digest.TEXT_SHARED, lookup), [])
            self.assertEqual(c.owner_problems(Owners.SRC, lookup)[1], [])
        asked = {call.args for call in live.call_args_list}
        self.assertEqual(asked, {(REPO, n) for n in (1, 2, 3, 4, 5, 10, 11, 12)})
        self.assertEqual(live.call_count, len(asked))

    def test_404_is_cached_as_none(self):
        missing = c.subprocess.CalledProcessError(1, "gh", stderr="gh: Not Found (HTTP 404)")
        with mock.patch.object(c, "live_state", side_effect=missing) as live:
            lookup = c.gh_lookup(REPO)
            self.assertIsNone(lookup(9))
            self.assertIsNone(lookup(9))
        live.assert_called_once_with(REPO, 9)

    def test_other_gh_errors_propagate_uncached(self):
        live = mock.Mock(side_effect=c.subprocess.CalledProcessError(1, "gh", stderr="gh: rate limited"))
        with mock.patch.object(c, "live_state", live):
            lookup = c.gh_lookup(REPO)
            with self.assertRaises(c.subprocess.CalledProcessError):
                lookup(9)
            live.side_effect, live.return_value = None, self.OPEN
            self.assertEqual(lookup(9), self.OPEN)
        self.assertEqual(live.call_count, 2)


class Cli(unittest.TestCase):
    """Every mode keeps its stdout and reports a failed lookup as `ERROR: ...` + exit 2, never a traceback."""
    OPEN = {"kind": "issue", "state": "open", "merged": False}
    CLOSED = {"kind": "issue", "state": "closed", "merged": False}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def write(self, name, data: bytes) -> Path:
        path = self.dir / name
        path.write_bytes(data)
        return path

    def docs_dir(self) -> Path:
        docs = self.dir / "docs"
        docs.mkdir()
        (docs / "a.md").write_text("#217 is still open\n", encoding="utf-8")
        return docs

    def test_digest_stdout_and_exit_codes(self):
        path = self.write("gap.md", Digest.TEXT.encode())
        with mock.patch.object(c, "live_state", side_effect=lambda repo, n: {11: self.CLOSED}.get(n, self.OPEN)):
            rc, out, err = run_cli(c.main_digest, path, REPO)
        self.assertEqual((rc, err), (1, ""))
        self.assertIn("MISMATCH gap.md digest row 1: #11 is closed, but the digest lists it as open", out)
        self.assertIn(f"checked the digest in gap.md against {REPO}: 1 mismatch(es)", out)
        with mock.patch.object(c, "live_state", return_value=self.OPEN):
            rc, out, err = run_cli(c.main_digest, path, REPO)
        self.assertEqual((rc, err), (0, ""))
        self.assertIn(f"checked the digest in gap.md against {REPO}: 0 mismatch(es)", out)

    def test_owners_stdout_and_exit_codes(self):
        path = self.write("sources.json", json.dumps(Owners.SRC).encode())
        with mock.patch.object(c, "live_state", side_effect=lambda repo, n: {2: self.CLOSED, 4: Owners.PR}.get(n, self.OPEN)):
            rc, out, err = run_cli(c.main_owners, path, REPO)
        self.assertEqual((rc, err), (1, ""))
        self.assertIn("OK       sources.json row 1: owner #1 is open", out)
        self.assertIn("MISMATCH sources.json row 1: owner #2 closed", out)
        self.assertIn("MISMATCH sources.json row 4: owner #4 is a pull request", out)
        self.assertIn(f"checked 6 owner reference(s) in sources.json against {REPO}: 3 not open", out)
        with mock.patch.object(c, "live_state", return_value=self.OPEN):
            rc, out, err = run_cli(c.main_owners, path, REPO)
        self.assertEqual((rc, err), (0, ""))
        self.assertIn(f"checked 6 owner reference(s) in sources.json against {REPO}: 0 not open", out)

    def test_docs_stdout_and_exit_codes(self):
        docs = self.docs_dir()
        with mock.patch.object(c, "live_state", return_value=self.CLOSED):
            rc, out, err = run_cli(c.main_docs, docs, REPO)
        self.assertEqual((rc, err), (1, ""))
        self.assertIn('MISMATCH a.md:1: #217 written near "still open", live: issue closed\n    #217 is still open', out)
        self.assertIn(f"checked 1 state mention(s) of 1 issue/PR number(s) in docs/ against {REPO}: 1 mismatch(es)", out)
        with mock.patch.object(c, "live_state", return_value=self.OPEN):
            rc, out, err = run_cli(c.main_docs, docs, REPO)
        self.assertEqual((rc, err), (0, ""))
        self.assertIn(f"checked 1 state mention(s) of 1 issue/PR number(s) in docs/ against {REPO}: 0 mismatch(es)", out)

    def test_gh_failure_is_exit_2_in_every_mode(self):
        docs = self.docs_dir()
        sources = self.write("sources.json", json.dumps(Owners.SRC).encode())
        digest = self.write("gap.md", Digest.TEXT.encode())
        rate_limited = c.subprocess.CalledProcessError(1, "gh", stderr="gh: rate limited")
        with mock.patch.object(c, "live_state", side_effect=rate_limited):
            for mode, label, path in ((c.main_digest, "gh failed", digest),
                                      (c.main_owners, "owner lookup failed", sources),
                                      (c.main_docs, "gh failed", docs)):
                with self.subTest(mode=mode.__name__):
                    self.assertEqual(run_cli(mode, path, REPO), (2, "", f"ERROR: {label}: gh: rate limited\n"))

    def test_unreadable_or_invalid_input_is_exit_2(self):
        docs = self.dir / "docs"
        (docs / "x.md").mkdir(parents=True)
        bad_utf8 = self.write("bad.md", b"\xff\xfe #1 is open")
        bad_json = self.write("bad.json", b"not json")
        not_a_file = f"[Errno 21] Is a directory: '{self.dir}'"
        cases = [
            (c.main_digest, "gh failed", self.dir, not_a_file),
            (c.main_digest, "gh failed", bad_utf8, "'utf-8' codec can't decode"),
            (c.main_owners, "owner lookup failed", self.dir, not_a_file),
            (c.main_owners, "owner lookup failed", bad_json, "Expecting value"),
            (c.main_docs, "gh failed", docs, f"[Errno 21] Is a directory: '{docs / 'x.md'}'"),
        ]
        for mode, label, path, detail in cases:
            with self.subTest(mode=mode.__name__, path=path.name):
                rc, out, err = run_cli(mode, path, REPO)
                self.assertEqual((rc, out), (2, ""))
                self.assertTrue(err.startswith(f"ERROR: {label}: {detail}"), err)


if __name__ == "__main__":
    unittest.main(verbosity=1)
