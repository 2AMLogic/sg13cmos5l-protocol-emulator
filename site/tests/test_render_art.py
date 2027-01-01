"""Input checks of the optical renderer. Needs the environment in site/home/README.md."""

import hashlib
import json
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
               + db.Region(db.Box(art.REFERENCE.width - 1000, art.REFERENCE.height - 1000, art.REFERENCE.width, art.REFERENCE.height))},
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
        art.visible_metal(self.gds, GROUPS, self.dir, art.REFERENCE)

    def test_reference_cannot_be_resized_to_impersonate_crest(self):
        write_gds(self.gds)
        with self.assertRaisesRegex(ValueError, "86400 x 83160"):
            art.visible_metal(self.gds, GROUPS, self.dir, art.CREST)

    def test_crest_lens_is_the_committed_gds(self):
        with mock.patch.object(sys, "path", [str(build.ROOT / "art"), *sys.path]):
            import gen_cmos5l_artwork as generator
        owl = json.loads(generator.DEFAULT_OWL_JSON.read_text())
        gds = build.ROOT / "art/tt_2am_owl_emblem.gds"
        masks = art.visible_metal(gds, generator.artwork_groups(owl), self.dir, art.CREST)
        self.assertEqual({plane.shape for plane in masks.values()}, {(924, 960)})
        published = build.ROOT / "site/home/die-art/s6"
        self.assertEqual((self.dir / "metal.svg").read_bytes(), (published / "metal.svg").read_bytes())
        self.assertEqual((published / "layout.sha256").read_text().strip(), hashlib.sha256(gds.read_bytes()).hexdigest())

    def test_track_bands_keep_stroke_ends_and_account_for_upper_metal(self):
        # A vertical 1 µm line covers a quarter of the horizontal 4 µm stroke.
        groups = {
            "Metal3": {"cyan": db.Region(db.Box(2000, 1000, 3000, 6000))},
            "Metal2": {"gold": db.Region(db.Box(1000, 3000, 5000, 4000))},
        }
        lines = {"cyan": (2000, 1000), "gold": (2000, 1000)}
        xyz = art.np.ones(3, dtype=art.np.float32)
        with mock.patch.object(art, "response", return_value=xyz):
            tracks = art.track_art(groups, lines, 1)
        self.assertEqual(tracks["owl"]["paths"], ["M1500 77160h2000v5000h-2000z"])
        self.assertEqual(tracks["wordmark"]["paths"], ["M1000 78660h4000v2000h-4000z"])
        for mode, fraction in (("owl", 1 / 2), ("wordmark", 3 / 8)):
            expected = "#%02x%02x%02x" % tuple(art.srgb_bytes(xyz * fraction, 1))
            self.assertEqual(tracks[mode]["colors"][135], [expected])

    def test_builder_rejects_a_swapped_cell(self):
        out = self.dir / "die-art"
        (out / "s6").mkdir(parents=True)
        for folder in (out, out / "s6"):
            (folder / "layout.sha256").write_text(build.REFERENCE_ART)
        with self.assertRaisesRegex(SystemExit, "s6/layout.sha256"):
            build.art_status(self.dir)

    def test_metal_in_a_child_cell_is_checked(self):
        write_gds(self.gds, child_metal=True)
        with self.assertRaisesRegex(ValueError, "Metal3"):
            art.visible_metal(self.gds, GROUPS, self.dir, art.REFERENCE)

    def refresh(self, render):
        """Run main() on the scratch layout with a stand-in for the slow optics."""
        owl = self.dir / "owl.json"
        owl.write_text("{}", encoding="utf-8")
        generator = types.SimpleNamespace(
            artwork_groups=lambda _: GROUPS, DEFAULT_OWL_JSON=owl, CELL_NAME="art", LINES={})
        with mock.patch.dict(sys.modules, {"gen_cmos5l_artwork": generator}), \
                mock.patch.object(sys, "argv", ["render_art.py", "--reference", "--art", str(self.dir)]), \
                mock.patch.object(sys, "path", list(sys.path)), \
                mock.patch.object(art, "render", render):
            art.main()

    def published(self):
        return {name: (self.dir / name).read_bytes()
                for name in ("metal.svg", "bright.webp", "layout.sha256")}

    def publish_first_set(self):
        write_gds(self.gds)
        self.refresh(lambda _areas, _lines, out, _grid: (out / "bright.webp").write_bytes(b"first"))
        return self.published()

    def test_digest_is_of_the_rendered_bytes(self):
        write_gds(self.gds)
        rendered = self.gds.read_bytes()

        def render(_areas, _lines, out, _grid):
            self.gds.write_bytes(b"replaced")
            (out / "bright.webp").write_bytes(b"first")

        self.refresh(render)
        digest = (self.dir / "layout.sha256").read_text(encoding="ascii").strip()
        self.assertEqual(digest, hashlib.sha256(rendered).hexdigest())

    def test_interrupted_render_changes_nothing(self):
        first = self.publish_first_set()

        def render(_areas, _lines, out, _grid):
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
        (out / "s6").mkdir()
        art.shutil.copyfile(build.ROOT / "site/home/die-art/s6/layout.sha256", out / "s6/layout.sha256")
        copy = art.shutil.copyfile
        copied = []

        def copy_once(source, target):
            if copied:
                raise KeyboardInterrupt
            copied.append(copy(source, target))

        with mock.patch.object(art, "OUTPUT", out):
            self.refresh(lambda _areas, _lines, staged, _grid: (staged / "bright.webp").write_bytes(b"first"))
            with mock.patch.object(build, "REFERENCE_ART", hashlib.sha256(self.gds.read_bytes()).hexdigest()):
                build.art_status(home)  # a complete set is accepted
            with mock.patch.object(art.shutil, "copyfile", copy_once), \
                    self.assertRaises(KeyboardInterrupt):
                self.refresh(lambda _areas, _lines, staged, _grid: (staged / "bright.webp").write_bytes(b"second"))
        with self.assertRaisesRegex(SystemExit, "layout.sha256"):
            build.art_status(home)


if __name__ == "__main__":
    unittest.main()
