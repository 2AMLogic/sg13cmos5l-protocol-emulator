#!/usr/bin/env python3
"""Generate the SG13CMOS5L two-view owl and 2AM LOGIC wordmark.

Copyright (c) 2026 Two AM Logic, Inc. Licensed under Apache-2.0.
See art/owl/NOTICE for artwork and trademark terms.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import klayout.db as db

CELL_NAME = "tt_2am_owl_emblem"
DBU_UM = 0.001
GRID_DBU = 5  # 5 nm manufacturing grid

# IHP SG13CMOS5L CoreSite = 0.48 x 3.78 um (480 x 3780 DBU)
SITE_W_DBU = 480
SITE_H_DBU = 3780
SITES_X = 600  # 600 * 0.48 um = 288.000 um
SITES_Y = 70   #  70 * 3.78 um = 264.600 um
WIDTH_DBU = SITES_X * SITE_W_DBU   # 288,000 DBU = 288.000 um
HEIGHT_DBU = SITES_Y * SITE_H_DBU  # 264,600 DBU = 264.600 um

# Allowed SG13CMOS5L GDS layers (all in `valid_layers_ihp_sg13cmos5l`)
LAYER_METAL2_DRAWING = (10, 0)
LAYER_METAL2_NOFILL = (10, 23)
LAYER_METAL3_DRAWING = (30, 0)
LAYER_METAL3_NOFILL = (30, 23)
LAYER_PRBOUNDARY = (189, 4)

ART_DIR = Path(__file__).resolve().parent
DEFAULT_OWL_JSON = ART_DIR / "owl" / "owl_mark.json"

# Orthogonal zero-jog block typography (6x8 unit cell, all strokes >= 1.4 units,
# all internal gaps >= 1.1 units, zero diagonal-only corner touches).
GLYPH_STROKES: dict[str, list[tuple[float, float, float, float]]] = {
    "2": [(0, 6.6, 6, 8), (4.6, 3.3, 6, 8), (0, 3.3, 6, 4.7), (0, 0, 1.4, 4.7), (0, 0, 6, 1.4)],
    "A": [(0, 0, 1.4, 8), (4.6, 0, 6, 8), (0, 6.6, 6, 8), (0, 3.3, 6, 4.7)],
    "M": [(0, 0, 1.4, 8), (4.6, 0, 6, 8), (0, 6.6, 6, 8), (2.3, 2.2, 3.7, 8)],
    "L": [(0, 0, 1.4, 8), (0, 0, 6, 1.4)],
    "O": [(0, 0, 1.4, 8), (4.6, 0, 6, 8), (0, 6.6, 6, 8), (0, 0, 6, 1.4)],
    "G": [(0, 0, 1.4, 8), (0, 6.6, 6, 8), (0, 0, 6, 1.4), (4.6, 0, 6, 4.6), (2.6, 3.2, 6, 4.6)],
    "I": [(0.6, 6.6, 5.4, 8), (0.6, 0, 5.4, 1.4), (2.3, 0, 3.7, 8)],
    "C": [(0, 0, 1.4, 8), (0, 6.6, 6, 8), (0, 0, 6, 1.4)],
}


def resolve_pdk_lyp(explicit_lyp: Path | None = None) -> Path | None:
    if explicit_lyp is not None and explicit_lyp.is_file():
        return explicit_lyp
    candidates: list[Path] = []
    env_root = os.environ.get("PDK_ROOT")
    if env_root:
        candidates.append(Path(env_root) / "ihp-sg13cmos5l" / "libs.tech" / "klayout" / "tech" / "sg13cmos5l.lyp")
    candidates.append(Path.home() / "pdks" / "pdk-root" / "ihp-sg13cmos5l" / "libs.tech" / "klayout" / "tech" / "sg13cmos5l.lyp")
    for c in candidates:
        if c.is_file():
            return c
    return None


# Pitch and width in nm. The field uses half duty to suppress its second order.
LINES = {
    "cyan": (2100, 1100),
    "gold": (2500, 1300),
    "ember": (2800, 1400),
    "teal": (4200, 1700),
    "bronze": (5000, 2100),
    "field": (4200, 2100),
}
GAP = 1000
INSET = 2300


def owl_lines(owl: dict) -> dict[str, db.Region]:
    """Each stroke is [track number, start, stop] in the local 100 nm grid."""
    if owl["format"] != "owl-track-spans-v1" or owl["grid_nm"] != 100:
        raise ValueError("Unknown owl track format")
    groups = {}
    for ink in ("cyan", "gold", "ember", "teal", "bronze"):
        pitch, width = LINES[ink]
        groups[ink] = db.Region()
        for track, start, stop in owl[ink]:
            x = track * pitch
            groups[ink].insert(db.Box(x, 100 * start, x + width, 100 * stop))
    return groups


def wordmark_lines() -> dict[str, db.Region]:
    """Sample the block lettering at the centres of the horizontal tracks."""
    groups = {}
    # Both rows span 260 um. Wide spacing keeps the M and G open.
    for ink, text, y0, gap in (("gold", "2AM", 143000, 16000), ("cyan", "LOGIC", 16000, 10000)):
        pitch, width = LINES[ink]
        letter = (260000 - gap * (len(text) - 1)) // len(text)
        strokes = db.Region()
        for i, char in enumerate(text):
            x0 = 14000 + i * (letter + gap)
            for left, bottom, right, top in GLYPH_STROKES[char]:
                x1 = x0 + 100 * round(left * letter / 600)
                x2 = x0 + 100 * round(right * letter / 600)
                lo, hi = y0 + bottom * 13200, y0 + top * 13200
                for y in range(0, HEIGHT_DBU, pitch):
                    if lo <= y + width // 2 < hi:
                        strokes.insert(db.Box(x1, y, x2, y + width))
        groups[ink] = strokes.merged()
    return groups


def add_field(groups: dict[str, db.Region], vertical: bool) -> None:
    """Fill unoccupied tracks, reserving a 1 um gap around the picture."""
    pitch, width = LINES["field"]
    across, along = (WIDTH_DBU, HEIGHT_DBU) if vertical else (HEIGHT_DBU, WIDTH_DBU)
    boxes = [poly.bbox() for region in groups.values() for poly in region.each()]
    fill = db.Region()
    for u in range(pitch, across - INSET - width + 1, pitch):
        blocked = []
        for b in boxes:
            x1, y1, x2, y2 = b.left, b.bottom, b.right, b.top
            if not vertical:
                x1, y1, x2, y2 = y1, x1, y2, x2
            if x1 - GAP < u + width and x2 + GAP > u:
                blocked.append((y1 - GAP, y2 + GAP))
        cursor = INSET
        end = along - INSET
        for start, stop in sorted(blocked) + [(end, end)]:
            if start - cursor >= GAP:
                box = db.Box(u, cursor, u + width, start) if vertical else db.Box(cursor, u, start, u + width)
                fill.insert(box)
            cursor = max(cursor, stop)
    groups["field"] = fill


def artwork_groups(owl: dict) -> dict[str, dict[str, db.Region]]:
    planes = {"Metal2": wordmark_lines(), "Metal3": owl_lines(owl)}
    for name, groups in planes.items():
        add_field(groups, vertical=name == "Metal3")
    return planes


def build_artwork_regions(owl: dict) -> tuple[db.Region, db.Region]:
    planes = artwork_groups(owl)
    m2 = sum(planes["Metal2"].values(), db.Region()).merged()
    m3 = sum(planes["Metal3"].values(), db.Region()).merged()
    return m2, m3



def format_lef() -> str:
    w_um = WIDTH_DBU * DBU_UM
    h_um = HEIGHT_DBU * DBU_UM
    return (
        "VERSION 5.7 ;\n"
        "BUSBITCHARS \"[]\" ;\n"
        "DIVIDERCHAR \"/\" ;\n\n"
        f"MACRO {CELL_NAME}\n"
        "  CLASS BLOCK ;\n"
        "  ORIGIN 0.000 0.000 ;\n"
        f"  FOREIGN {CELL_NAME} 0.000 0.000 ;\n"
        f"  SIZE {w_um:.3f} BY {h_um:.3f} ;\n"
        "  SYMMETRY X Y ;\n"
        "  OBS\n"
        "    LAYER Metal2 ;\n"
        f"      RECT 0.000 0.000 {w_um:.3f} {h_um:.3f} ;\n"
        "    LAYER Metal3 ;\n"
        f"      RECT 0.000 0.000 {w_um:.3f} {h_um:.3f} ;\n"
        "  END\n"
        f"END {CELL_NAME}\n"
        "END LIBRARY\n"
    )


def format_verilog() -> str:
    return (
        "// Passive SG13CMOS5L decorative silicon artwork macro (Metal2 + Metal3 only).\n"
        "// Zero electrical ports or devices; see art/owl/NOTICE for mark attribution.\n\n"
        "`default_nettype none\n\n"
        "(* blackbox *)\n"
        f"module {CELL_NAME} ();\n"
        "endmodule\n\n"
        "`default_nettype wire\n"
    )


def generate_all(
    outdir: Path,
    owl_json: Path = DEFAULT_OWL_JSON,
    lyp_path: Path | None = None,
    render_preview: bool = True,
) -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    owl = json.loads(owl_json.read_text(encoding="utf-8"))
    m2_all, m3_all = build_artwork_regions(owl)

    ly = db.Layout()
    ly.dbu = DBU_UM
    top = ly.create_cell(CELL_NAME)
    top.shapes(ly.layer(*LAYER_METAL2_DRAWING)).insert(m2_all)
    top.shapes(ly.layer(*LAYER_METAL3_DRAWING)).insert(m3_all)

    bound = db.Box(0, 0, WIDTH_DBU, HEIGHT_DBU)
    top.shapes(ly.layer(*LAYER_METAL2_NOFILL)).insert(bound)
    top.shapes(ly.layer(*LAYER_METAL3_NOFILL)).insert(bound)
    top.shapes(ly.layer(*LAYER_PRBOUNDARY)).insert(bound)

    gds_path = outdir / f"{CELL_NAME}.gds"
    opts = db.SaveLayoutOptions()
    opts.gds2_write_timestamps = False
    ly.write(str(gds_path), opts)

    lef_path = outdir / f"{CELL_NAME}.lef"
    lef_path.write_text(format_lef(), encoding="utf-8")

    v_path = outdir / f"{CELL_NAME}.v"
    v_path.write_text(format_verilog(), encoding="utf-8")

    preview_path = outdir / f"{CELL_NAME}_preview.png"
    if render_preview:
        import klayout.lay as lay

        resolved_lyp = resolve_pdk_lyp(lyp_path)
        lv = lay.LayoutView()
        lv.load_layout(str(gds_path), True)
        if resolved_lyp is not None:
            lv.load_layer_props(str(resolved_lyp))
        lv.max_hier()
        lv.zoom_fit()
        lv.save_image(str(preview_path), 1440, 1323)

    macro_area_um2 = (WIDTH_DBU * DBU_UM) * (HEIGHT_DBU * DBU_UM)
    m2_area_um2 = m2_all.area() * (DBU_UM ** 2)
    m3_area_um2 = m3_all.area() * (DBU_UM ** 2)
    return {
        "cell": CELL_NAME,
        "width_um": round(WIDTH_DBU * DBU_UM, 3),
        "height_um": round(HEIGHT_DBU * DBU_UM, 3),
        "sites": [SITES_X, SITES_Y],
        "area_um2": round(macro_area_um2, 2),
        "metal2_polygons": m2_all.count(),
        "metal2_area_um2": round(m2_area_um2, 2),
        "metal2_density_pct": round(100.0 * m2_area_um2 / macro_area_um2, 2),
        "metal3_polygons": m3_all.count(),
        "metal3_area_um2": round(m3_area_um2, 2),
        "metal3_density_pct": round(100.0 * m3_area_um2 / macro_area_um2, 2),
        "gds": str(gds_path),
        "lef": str(lef_path),
        "verilog": str(v_path),
        "preview": str(preview_path) if render_preview else None,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--outdir",
        type=Path,
        default=ART_DIR,
        help="Output directory for GDS, LEF, Verilog, and PNG preview (default: art/)",
    )
    ap.add_argument(
        "--owl-json",
        type=Path,
        default=DEFAULT_OWL_JSON,
        help="Path to deterministic owl track spans (default: art/owl/owl_mark.json)",
    )
    ap.add_argument(
        "--lyp",
        type=Path,
        default=None,
        help="Optional explicit path to sg13cmos5l.lyp for PNG preview rendering",
    )
    ap.add_argument(
        "--no-preview",
        action="store_true",
        help="Skip KLayout LayoutView PNG rendering (useful for headless byte-repro tests)",
    )
    args = ap.parse_args(argv)

    summary = generate_all(
        outdir=args.outdir,
        owl_json=args.owl_json,
        lyp_path=args.lyp,
        render_preview=not args.no_preview,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
