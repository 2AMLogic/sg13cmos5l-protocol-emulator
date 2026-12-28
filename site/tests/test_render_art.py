"""Input checks of the optical renderer. Needs the environment in site/home/README.md."""

import hashlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "home"))
try:
    import klayout.db as db
    import render_art as art
except ImportError as error:
    raise unittest.SkipTest(f"renderer dependencies are missing: {error}")

GROUPS = {
    # Opposite corners give the cell its full size and leave room for extra metal.
    "Metal3": {"gold": db.Region(db.Box(0, 0, 1000, 1000))
               + db.Region(db.Box(art.W - 1000, art.H - 1000, art.W, art.H))},
    "Metal2": {"field": db.Region(db.Box(2000, 0, 3000, 1000))},
}


def write_gds(path, child_metal=False):
    layout = db.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("art")
    for name, number in (("Metal3", 30), ("Metal2", 10)):
        for region in GROUPS[name].values():
            top.shapes(layout.layer(number, 0)).insert(region)
    if child_metal:
        child = layout.create_cell("child")
        child.shapes(layout.layer(30, 0)).insert(db.Box(0, 0, 50000, 50000))
        top.insert(db.CellInstArray(child.cell_index(), db.Trans(db.Vector(100000, 100000))))
    layout.write(str(path))


class RenderInputs(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.dir = Path(scratch.name)
        self.gds = self.dir / "art.gds"
        patch = mock.patch.object(art, "OUTPUT", self.dir)
        patch.start()
        self.addCleanup(patch.stop)

    def test_matching_layout_is_accepted(self):
        write_gds(self.gds)
        art.visible_metal(self.gds, GROUPS)

    def test_metal_in_a_child_cell_is_checked(self):
        write_gds(self.gds, child_metal=True)
        with self.assertRaisesRegex(ValueError, "Metal3"):
            art.visible_metal(self.gds, GROUPS)

    def test_digest_is_of_the_rendered_bytes(self):
        write_gds(self.gds)
        rendered = self.gds.read_bytes()
        owl = self.dir / "owl.json"
        owl.write_text("{}", encoding="utf-8")
        generator = types.SimpleNamespace(
            artwork_groups=lambda _: GROUPS, DEFAULT_OWL_JSON=owl, CELL_NAME="art", LINES={})
        with mock.patch.dict(sys.modules, {"gen_cmos5l_artwork": generator}), \
                mock.patch.object(sys, "argv", ["render_art.py", "--art", str(self.dir)]), \
                mock.patch.object(sys, "path", list(sys.path)), \
                mock.patch.object(art, "render", lambda *_: self.gds.write_bytes(b"replaced")):
            art.main()
        digest = (self.dir / "layout.sha256").read_text(encoding="utf-8").strip()
        self.assertEqual(digest, hashlib.sha256(rendered).hexdigest())


if __name__ == "__main__":
    unittest.main()
