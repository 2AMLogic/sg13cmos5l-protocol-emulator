"""The contest domain's pinned presentation builds against the tagged design (#1167).

Main's builder follows main's firmware and evidence and does not build against S.6. The stager
therefore builds two pinned commits, and this check keeps that pair coherent: a pin that points
main's presentation at the tag, or a tag that moved, fails here instead of at a deploy.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOME = Path(__file__).resolve().parents[1] / "home"
sys.path.insert(0, str(HOME))
from cloudflare import stage  # noqa: E402

PIN = json.loads((stage.HERE / "contest.json").read_text(encoding="utf-8"))


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


class ContestPin(unittest.TestCase):
    def test_the_pin_names_two_full_commits_and_the_tag_still_points_at_the_design(self):
        self.assertEqual(sorted(PIN), ["layout_record", "layout_run", "presentation", "source", "source_tag"])
        for key in ("source", "presentation"):
            self.assertRegex(PIN[key], "^[0-9a-f]{40}$")
        self.assertIsInstance(PIN["layout_run"], int)
        self.assertRegex(PIN["layout_record"], r"^verification/records/[a-z0-9-]+/artifacts/[0-9a-f-]+$")
        self.assertEqual(stage.pinned(), (PIN["source"], PIN["presentation"]))
        self.assertEqual(stage.commit("refs/tags/" + PIN["source_tag"]), PIN["source"])

    def test_the_pinned_presentation_stages_over_the_tagged_design(self):
        source, presentation = PIN["source"], PIN["presentation"]
        tracked = set(subprocess.check_output(["git", "ls-tree", "-r", "--name-only", source], cwd=stage.ROOT, text=True).splitlines())
        with tempfile.TemporaryDirectory() as out:
            stage.stage(None, source, presentation, Path(out))
            assets = Path(out) / "assets"
            for page in assets.rglob("*.html"):
                html = page.read_text(encoding="utf-8")
                # Every repository link names the tagged design and a file it holds.
                for kind in ("blob", "tree"):
                    revisions = re.findall(re.escape(f"{stage.REPO}/{kind}/") + r"([0-9a-f]{7,40})/", html)
                    self.assertFalse(set(revisions) - {source}, page)
                for name in re.findall(re.escape(f"{stage.REPO}/blob/{source}/") + r'([^"#?]+)', html):
                    self.assertIn(name, tracked, page)
            home = (assets / "index.html").read_text(encoding="utf-8")
            self.assertRegex(home, re.escape(f"{stage.REPO}/blob/{source}/"))
            # The tagged I²C program, not main's 135-cycle one from #1132.
            self.assertIn("I²C 400 kHz", text_of(home))
            self.assertNotIn("370.4 kHz", text_of(home))
            # The demo plays the tagged run with the tagged simulator; no layout in a dry run.
            self.assertTrue((assets / "demo/sample/handmade-log.json").is_file())
            self.assertFalse((assets / "demo/recorded").exists())
            self.assertFalse(list(assets.glob("tinytapeout.*")))

    def test_a_presentation_with_other_die_images_is_refused(self):
        """The die images are those of the tagged layout; S.5 predates them."""
        with tempfile.TemporaryDirectory() as out:
            with self.assertRaisesRegex(ValueError, "changes the die images"):
                stage.stage(None, PIN["source"], "refs/tags/S.5", Path(out))

    def test_this_branch_presentation_does_not_build_against_the_tag(self):
        """The mismatch of #1167. If this passes, the pin can be advanced to this branch."""
        head = stage.commit("HEAD")
        result = subprocess.run([sys.executable, "-B", str(stage.HERE / "stage.py"), "--check", "--presentation", head],
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("site/home/build.py", result.stderr)


if __name__ == "__main__":
    unittest.main()
