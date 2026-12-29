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
    import build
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
        art.visible_metal(self.gds, GROUPS, self.dir)

    def test_metal_in_a_child_cell_is_checked(self):
        write_gds(self.gds, child_metal=True)
        with self.assertRaisesRegex(ValueError, "Metal3"):
            art.visible_metal(self.gds, GROUPS, self.dir)

    def refresh(self, render):
        """Run main() on the scratch layout with a stand-in for the slow optics."""
        owl = self.dir / "owl.json"
        owl.write_text("{}", encoding="utf-8")
        generator = types.SimpleNamespace(
            artwork_groups=lambda _: GROUPS, DEFAULT_OWL_JSON=owl, CELL_NAME="art", LINES={})
        with mock.patch.dict(sys.modules, {"gen_cmos5l_artwork": generator}), \
                mock.patch.object(sys, "argv", ["render_art.py", "--art", str(self.dir)]), \
                mock.patch.object(sys, "path", list(sys.path)), \
                mock.patch.object(art, "render", render):
            art.main()

    def published(self):
        return {name: (self.dir / name).read_bytes()
                for name in ("metal.svg", "bright.webp", "layout.sha256")}

    def publish_first_set(self):
        write_gds(self.gds)
        self.refresh(lambda _areas, _lines, out: (out / "bright.webp").write_bytes(b"first"))
        return self.published()

    def test_digest_is_of_the_rendered_bytes(self):
        write_gds(self.gds)
        rendered = self.gds.read_bytes()

        def render(_areas, _lines, out):
            self.gds.write_bytes(b"replaced")
            (out / "bright.webp").write_bytes(b"first")

        self.refresh(render)
        digest = (self.dir / "layout.sha256").read_text(encoding="ascii").strip()
        self.assertEqual(digest, hashlib.sha256(rendered).hexdigest())

    def test_interrupted_render_changes_nothing(self):
        first = self.publish_first_set()

        def render(_areas, _lines, out):
            (out / "bright.webp").write_bytes(b"second")
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.refresh(render)
        self.assertEqual(self.published(), first)

    def test_builder_rejects_an_interrupted_publish(self):
        self.publish_first_set()
        home = self.dir / "home"
        home.mkdir()
        out = home / "die-art"
        out.mkdir()
        copy = art.shutil.copyfile
        copied = []

        def copy_once(source, target):
            if copied:
                raise KeyboardInterrupt
            copied.append(copy(source, target))

        with mock.patch.object(art, "OUTPUT", out):
            self.refresh(lambda _areas, _lines, staged: (staged / "bright.webp").write_bytes(b"first"))
            build.art_status(home)  # a complete set is accepted
            with mock.patch.object(art.shutil, "copyfile", copy_once), \
                    self.assertRaises(KeyboardInterrupt):
                self.refresh(lambda _areas, _lines, staged: (staged / "bright.webp").write_bytes(b"second"))
        with self.assertRaisesRegex(SystemExit, "layout.sha256"):
            build.art_status(home)


if __name__ == "__main__":
    unittest.main()
