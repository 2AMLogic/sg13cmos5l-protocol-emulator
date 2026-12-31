"""Keep the contest site's concurrency claim tied to its gate-level evidence."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "home"))
import build


class EngineEvidence(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((build.ROOT / "docs/data/silicon_assurance_summary.json").read_text())
        demos = self.data["tracks"]["track1_post_pnr_sdf_protocols"]["multi_engine_sdf"]["demos"]
        self.bridge = next(d for d in demos if d["demo_id"] == "multi_engine_bridge")
        self.corner = next(iter(self.bridge["corners"].values()))

    def test_overlap_on_all_corners(self):
        self.assertEqual(build.bridge_overlap(self.data), "427")

    def test_disagreement_in_one_corner(self):
        self.corner["multi_engine_check"]["all_three_engines_simultaneous_cycles"] -= 1
        with self.assertRaises(ValueError):
            build.bridge_overlap(self.data)

    def test_clock_spread(self):
        self.corner["multi_engine_check"]["sdf_sclk_period_spread_ps"] = 1
        with self.assertRaises(ValueError):
            build.bridge_overlap(self.data)

    def test_failed_run(self):
        self.corner["pass"] = False
        with self.assertRaises(ValueError):
            build.bridge_overlap(self.data)


if __name__ == "__main__":
    unittest.main()
