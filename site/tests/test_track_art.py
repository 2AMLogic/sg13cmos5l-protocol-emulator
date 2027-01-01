"""Check the S.6 detail frames in the standard-library site build."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "home"))
import build


class TrackArt(unittest.TestCase):
    def test_both_views_at_every_tilt(self):
        frames = build.track_frames(build.ROOT / "site/home")
        self.assertEqual(set(frames), build.TRACK_FILES)
        self.assertEqual(len(frames), 62)
        for frame in frames.values():
            self.assertIn('viewBox="0 0 86400 83160" shape-rendering="crispEdges"', frame)

    def test_stale_layout_and_incomplete_palette_stop_the_build(self):
        data = json.loads((build.ROOT / "site/home/track-art.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            digest = home / "die-art/s6/layout.sha256"
            digest.parent.mkdir(parents=True)
            digest.write_text("0" * 64)
            (home / "track-art.json").write_text(json.dumps(data))
            with self.assertRaisesRegex(SystemExit, "Stale S.6"):
                build.track_frames(home)
            digest.write_text(data["layout"])
            del data["wordmark"]["colors"]["135"]
            (home / "track-art.json").write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "wordmark track colors at 13.5"):
                build.track_frames(home)


if __name__ == "__main__":
    unittest.main()
