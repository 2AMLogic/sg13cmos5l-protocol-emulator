#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for `scripts/render_die.py` (stdlib-safe in CI, KLayout+PIL tested when available)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
import render_die  # noqa: E402

HAS_KLAYOUT_AND_PIL = (
    importlib.util.find_spec("klayout") is not None
    and importlib.util.find_spec("PIL") is not None
)


class RenderDieHelpersTest(unittest.TestCase):
    def test_showcase_lyp_is_valid_xml_with_expected_ihp_layers(self) -> None:
        self.assertTrue(render_die.DEFAULT_LYP.is_file())
        tree = ET.parse(render_die.DEFAULT_LYP)
        sources = {
            el.text.strip()
            for el in tree.getroot().findall("./properties/source")
            if el.text
        }
        for expected in ("1/0@1", "5/0@1", "8/0@1", "10/0@1", "30/0@1", "50/0@1", "189/4@1"):
            self.assertIn(expected, sources)

    def test_cell_classification_predicates(self) -> None:
        self.assertTrue(render_die.is_empty_core_stdcell("sg13cmos5l_fill_2"))
        self.assertTrue(render_die.is_empty_core_stdcell("sg13cmos5l_decap_8"))
        self.assertFalse(render_die.is_active_logic_stdcell("sg13cmos5l_fill_1"))
        self.assertFalse(render_die.is_active_logic_stdcell("sg13cmos5l_tiehi"))
        self.assertTrue(render_die.is_active_logic_stdcell("sg13cmos5l_dfrbpq_1"))
        self.assertTrue(render_die.is_sram_macro("RM_IHPSG13_1P_1024x16_c2_bm_bist"))
        self.assertFalse(render_die.is_sram_macro("RM_IHPSG13_1P_BITKIT_16x2_SRAM"))

    def test_memories_are_named_from_the_placement_not_the_order(self) -> None:
        placed = render_die._placed_srams()
        owners = [render_die._sram_owner(placed[k], i) for i, k in enumerate(sorted(placed))]
        self.assertEqual(owners, [
            "Engine 0", "Engine 1", "Shared buffer 1", "Shared buffer 2", "Engine 2", "Engine 3",
        ])
        self.assertEqual(render_die._sram_owner("u_ext.u_sram_b", 0), "Shared buffer 2")
        self.assertEqual(render_die._sram_owner("u_ext.u_sram", 5), "Shared buffer 1")
        self.assertTrue(render_die.is_artwork_macro("tt_2am_owl_emblem"))

    def test_image_dimensions_and_coordinate_projection(self) -> None:
        w, h = render_die.compute_image_dimensions(1724.16, 710.64, 1600)
        self.assertEqual(h, 1600)
        self.assertEqual(w, round(1600 / (710.64 / 1724.16)))

        render_box = render_die.BoxUm(0.0, 0.0, 1000.0, 500.0)
        feat = render_die.BoxUm(100.0, 50.0, 300.0, 250.0)
        left, top, right, bottom = render_die.um_to_pixel_rect(feat, render_box, 2000, 1000)
        self.assertAlmostEqual(left, 200.0)
        self.assertAlmostEqual(right, 600.0)
        # GDS +Y is up -> y1=250 maps to pixel top=500, y0=50 maps to pixel bottom=900.
        self.assertAlmostEqual(top, 500.0)
        self.assertAlmostEqual(bottom, 900.0)

    def test_crop_parser_and_metrics_csv_loader(self) -> None:
        box = render_die.parse_crop_box("91.2, 173.65, 328.0, 292.66")
        self.assertAlmostEqual(box.width, 236.8)
        with self.assertRaises(ValueError):
            render_die.parse_crop_box("300,100,100,200")

        with tempfile.TemporaryDirectory() as td:
            csv_path = Path(td) / "metrics.csv"
            csv_path.write_text(
                "timing__setup__ws,timing__hold__ws,route__drc_errors\n6.692,0.0892,0\n",
                encoding="utf-8",
            )
            m = render_die.load_metrics_summary(csv_path)
            self.assertAlmostEqual(m["timing__setup__ws"], 6.692)
            self.assertEqual(m["route__drc_errors"], 0)

            kv_csv_path = Path(td) / "librelane_metrics.csv"
            kv_csv_path.write_text(
                "Metric,Value\ntiming__setup__ws,6.69205\ntiming__hold__ws,0.08915\nir__drop__worst,0.00204\n",
                encoding="utf-8",
            )
            m2 = render_die.load_metrics_summary(kv_csv_path)
            self.assertAlmostEqual(m2["timing__setup__ws"], 6.69205)
            self.assertAlmostEqual(m2["ir__drop__worst"], 0.00204)

    @unittest.skipUnless(HAS_KLAYOUT_AND_PIL, "klayout required for layout inspection")
    def test_inspect_predecessor_and_dual_buffer_layouts(self) -> None:
        import klayout.db as db

        for count, buffers in ((5, ["Shared buffer"]), (6, ["Shared buffer 1", "Shared buffer 2"])):
            with self.subTest(count=count):
                layout = db.Layout()
                top = layout.create_cell("tt_um_2amlogic_protocol_emulator")
                memory = layout.create_cell("RM_IHPSG13_1P_1024x16_c2_bm_bist")
                memory.shapes(layout.layer(25, 0)).insert(db.DBox(0, 0, 236.8, 336.46))
                for x in [91.2, 394.68, 653.2, 911.72, 1170.24, 1440.0][:count]:
                    top.insert(db.DCellInstArray(memory.cell_index(), db.DTrans(db.DVector(x, 37.8))))
                features = render_die.inspect_layout(layout, top).sram_macros
                self.assertEqual([m.label.split(" SRAM")[0] for m in features],
                                 ["Engine 0", "Engine 1", *buffers, "Engine 2", "Engine 3"])

    @unittest.skipUnless(HAS_KLAYOUT_AND_PIL, "klayout and Pillow required for live GDS render test")
    def test_live_synthetic_gds_showcase_and_annotated_render(self) -> None:
        import klayout.db as db
        from PIL import Image

        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            gds_path = tdir / "synth.gds"
            ly = db.Layout()
            ly.dbu = 0.001
            top = ly.create_cell("tt_um_2amlogic_protocol_emulator")
            pr = ly.layer(189, 4)
            m4 = ly.layer(50, 0)
            m1 = ly.layer(8, 0)
            m2 = ly.layer(10, 0)
            top.shapes(pr).insert(db.DBox(0, 0, 1724.16, 710.64))
            top.shapes(m4).insert(db.DBox(100.0, 10.0, 102.2, 700.0))

            sram = ly.create_cell("RM_IHPSG13_1P_1024x16_c2_bm_bist")
            sram.shapes(ly.layer(25, 0)).insert(db.DBox(0, 0, 236.8, 119.0))
            top.insert(db.DCellInstArray(sram.cell_index(), db.DTrans(db.DVector(91.2, 173.65))))

            owl = ly.create_cell("tt_2am_owl_emblem")
            owl.shapes(m2).insert(db.DBox(0, 0, 288.0, 264.6))
            top.insert(db.DCellInstArray(owl.cell_index(), db.DTrans(db.DVector(1320.0, 220.0))))

            dff = ly.create_cell("sg13cmos5l_dfrbpq_1")
            dff.shapes(m1).insert(db.DBox(0, 0, 5.0, 3.78))
            top.insert(db.DCellInstArray(dff.cell_index(), db.DTrans(db.DVector(420.0, 250.0))))

            fill = ly.create_cell("sg13cmos5l_fill_2")
            fill.shapes(m1).insert(db.DBox(0, 0, 0.96, 3.78))
            top.insert(db.DCellInstArray(fill.cell_index(), db.DTrans(db.DVector(800.0, 400.0))))

            ly.write(str(gds_path))

            clean_png = tdir / "clean.png"
            annot_png = tdir / "overview.png"
            insp = render_die.render_gds(
                gds_path,
                clean_png,
                annotated_png=annot_png,
                resolution=400,
                oversampling=2,
                release_tag="S.0",
            )
            self.assertEqual(len(insp.sram_macros), 1)
            self.assertEqual(len(insp.artwork_macros), 1)
            self.assertEqual(insp.active_logic_cells, 1)
            self.assertEqual(insp.filler_decap_cells, 1)
            self.assertTrue(clean_png.is_file())
            self.assertTrue(annot_png.is_file())
            with Image.open(annot_png) as im:
                self.assertGreater(im.width, 900)
                self.assertGreater(im.height, 450)


if __name__ == "__main__":
    unittest.main()
