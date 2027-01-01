#!/usr/bin/env python3
"""Generate the compact SG13CMOS5L two-view corner owl and 2AM LOGIC wordmark.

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

# IHP SG13CMOS5L CoreSite = 0.48 x 3.78 um (480 x 3780 DBU).
# S.6 compact corner crest: 180 x 22 CoreSites = 86.400 x 83.160 um (7,185.02 um^2,
# 90.6% smaller than the S.5 288 x 264.6 um macro so 6 x 1024x16 SRAMs fit in one row).
SITE_W_DBU = 480
SITE_H_DBU = 3780
SITES_X = 180  # 180 * 0.48 um = 86.400 um
SITES_Y = 22   #  22 * 3.78 um = 83.160 um
WIDTH_DBU = SITES_X * SITE_W_DBU   # 86,400 DBU = 86.400 um
HEIGHT_DBU = SITES_Y * SITE_H_DBU  # 83,160 DBU = 83.160 um

ORIG_WIDTH_DBU = 288000
ORIG_HEIGHT_DBU = 264600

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


# Pitch and width in nm. Preserves the physical diffraction wavelengths (cyan 2.1 um,
# gold 2.5 um, ember 2.8 um, teal 4.2 um, bronze 5.0 um) and >= 1.0 um line/space DRC.
LINES = {
    "cyan": (2100, 1100),
    "gold": (2500, 1300),
    "ember": (2800, 1400),
    "teal": (4200, 1700),
    "bronze": (5000, 2000),
    "field": (4200, 2400),
}
GAP = 1000
INSET = 2100
MIN_LEN = 1200
FIELD_START_X = 2100
FIELD_START_Y = 2500


def _clip_spans(
    spans: list[tuple[int, int]],
    blocked: list[tuple[int, int]],
    lo_lim: int,
    hi_lim: int,
) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    merged_blk: list[tuple[int, int]] = []
    for b0, b1 in sorted(blocked):
        if merged_blk and b0 <= merged_blk[-1][1]:
            merged_blk[-1] = (merged_blk[-1][0], max(merged_blk[-1][1], b1))
        else:
            merged_blk.append((b0, b1))
    for s0, s1 in spans:
        cur = max(s0, lo_lim)
        end = min(s1, hi_lim)
        if end - cur < MIN_LEN:
            continue
        for b0, b1 in merged_blk:
            if b1 <= cur:
                continue
            if b0 >= end:
                break
            if b0 > cur and b0 - cur >= MIN_LEN:
                out.append((cur, b0))
            cur = max(cur, b1)
        if end - cur >= MIN_LEN:
            out.append((cur, end))
    return out


def owl_lines(owl: dict) -> dict[str, db.Region]:
    """Resample the owl track spans onto the compact crest at true optical pitches."""
    if owl["format"] != "owl-track-spans-v1" or owl["grid_nm"] != 100:
        raise ValueError("Unknown owl track format")
    placed: list[tuple[int, int, int, int]] = []
    groups: dict[str, db.Region] = {}
    for ink in ("ember", "gold", "cyan", "bronze", "teal"):
        pitch, width = LINES[ink]
        pad_orig = pitch // 2
        raw_boxes: list[tuple[float, float, int, int]] = []
        for track, start, stop in owl[ink]:
            xo0 = (track * pitch - pad_orig) * WIDTH_DBU / ORIG_WIDTH_DBU
            xo1 = (track * pitch + width + pad_orig) * WIDTH_DBU / ORIG_WIDTH_DBU
            yo0 = 100 * round((100 * start * HEIGHT_DBU / ORIG_HEIGHT_DBU) / 100)
            yo1 = 100 * round((100 * stop * HEIGHT_DBU / ORIG_HEIGHT_DBU) / 100)
            raw_boxes.append((xo0, xo1, yo0, yo1))
        reg = db.Region()
        first_u = ((INSET + pitch - 1) // pitch) * pitch
        for u in range(first_u, WIDTH_DBU - INSET - width + 1, pitch):
            cand = [(yo0, yo1) for xo0, xo1, yo0, yo1 in raw_boxes if xo0 <= u + width / 2 <= xo1]
            if not cand:
                continue
            merged_cand: list[tuple[int, int]] = []
            for c0, c1 in sorted(cand):
                if merged_cand and c0 - merged_cand[-1][1] < GAP:
                    merged_cand[-1] = (merged_cand[-1][0], max(merged_cand[-1][1], c1))
                else:
                    merged_cand.append((c0, c1))
            blk = [
                (b1 - GAP, b3 + GAP)
                for b0, b1, b2, b3 in placed
                if b0 - GAP < u + width and b2 + GAP > u
            ]
            for y0, y1 in _clip_spans(merged_cand, blk, INSET, 100 * ((HEIGHT_DBU - INSET) // 100)):
                reg.insert(db.Box(u, y0, u + width, y1))
                placed.append((u, y0, u + width, y1))
        groups[ink] = reg
    return groups


def wordmark_lines() -> dict[str, db.Region]:
    """Sample the block lettering at the centres of the horizontal diffraction tracks."""
    groups: dict[str, db.Region] = {}
    span_w = WIDTH_DBU - 2 * 4200
    specs = (
        ("gold", "2AM", 0.54, 0.86, 4000),
        ("cyan", "LOGIC", 0.14, 0.46, 2400),
    )
    for ink, text, y_frac_lo, y_frac_hi, gap_nm in specs:
        pitch, width = LINES[ink]
        letter = ((span_w - gap_nm * (len(text) - 1)) // len(text) // 100) * 100
        total_w = len(text) * letter + (len(text) - 1) * gap_nm
        x_start = ((WIDTH_DBU - total_w) // 200) * 100
        y_base = 100 * round((HEIGHT_DBU * y_frac_lo) / 100)
        y_unit = (HEIGHT_DBU * (y_frac_hi - y_frac_lo)) / 8.0
        first_y = ((INSET + pitch - 1) // pitch) * pitch
        strokes = db.Region()
        for i, char in enumerate(text):
            x0 = x_start + i * (letter + gap_nm)
            for left, bottom, right, top in GLYPH_STROKES[char]:
                x1 = x0 + 100 * round(left * letter / 600)
                x2 = x0 + 100 * round(right * letter / 600)
                if x2 - x1 < MIN_LEN:
                    mid = ((x1 + x2) // 200) * 100
                    x1, x2 = mid - 600, mid + 600
                lo = y_base + bottom * y_unit
                hi = y_base + top * y_unit
                for y in range(first_y, HEIGHT_DBU - INSET - width + 1, pitch):
                    if lo <= y + width // 2 < hi:
                        strokes.insert(db.Box(x1, y, x2, y + width))
        groups[ink] = strokes.merged()
    return groups


def add_field(groups: dict[str, db.Region], vertical: bool) -> None:
    """Fill unoccupied tracks symmetrically, reserving a >= 1 um gap around strokes."""
    pitch, width = LINES["field"]
    across, along = (WIDTH_DBU, HEIGHT_DBU) if vertical else (HEIGHT_DBU, WIDTH_DBU)
    f_start = FIELD_START_X if vertical else FIELD_START_Y
    boxes = [poly.bbox() for region in groups.values() for poly in region.each()]
    fill = db.Region()
    for u in range(f_start, across - INSET - width + 1, pitch):
        blocked: list[tuple[int, int]] = []
        for b in boxes:
            x1, y1, x2, y2 = b.left, b.bottom, b.right, b.top
            if not vertical:
                x1, y1, x2, y2 = y1, x1, y2, x2
            if x1 - GAP < u + width and x2 + GAP > u:
                blocked.append((y1 - GAP, y2 + GAP))
        hi_snap = 100 * ((along - INSET) // 100)
        for start, stop in _clip_spans([(INSET, hi_snap)], blocked, INSET, hi_snap):
            box = db.Box(u, start, u + width, stop) if vertical else db.Box(start, u, stop, u + width)
            fill.insert(box)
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
        lv.save_image(str(preview_path), 1440, 1386)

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
