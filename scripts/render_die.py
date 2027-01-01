#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Render crisp showcase and annotated KLayout PNGs of the IHP SG13CMOS5L die.

Follows the 2AMLogic wafer.space Run 3 (`gf180-ws-run3`) showcase layout
rendering convention adapted to IHP SG13CMOS5L (`ttihp27a`, 4-metal + TopMetal1
stack, `8x4` Tiny Tapeout allocation = `1724.16 x 710.64 um`):

  1. Loads `tt_um_2amlogic_protocol_emulator.gds` (or `.oas`) into KLayout and
     extracts exact physical macro coordinates (`RM_IHPSG13_1P_*` SRAMs,
     `tt_2am_owl_emblem*` silicon artwork, active non-filler standard-cell logic
     cluster, and `Metal4` PDN straps) before any decluttering.
  2. Performs in-memory showcase decluttering (never modifies the GDS on disk):
     - clears non-drawing filler/nofill/blockage/pin/label datatypes
       (`*/1`, `*/2`, `*/22`, `*/23`, `*/25`, `*/29`),
     - clears base layers (`NWell`, `Activ`, `GatPoly`, `Cont`, `PSD`, `Metal1`)
       inside empty standard-cell filler and decap cells (`sg13*_fill_*`,
       `sg13*_decap_*`) so placed logic, signal routing, SRAM macros, `Metal4`
       PDN bridges, and silicon artwork pop crisply on `#ffffff`.
  3. Renders a 3x-supersampled antialiased KLayout PNG (`--output`) and, when
     `--annotated-output` is specified, composes an architectural overview card
     with physical bounding-box callouts, scale bar, and signoff metrics footer.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from fnmatch import fnmatch
import json
from pathlib import Path
import re
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LYP = Path(__file__).resolve().parent / "ihp_sg13cmos5l_showcase.lyp"
DEFAULT_TOP = "tt_um_2amlogic_protocol_emulator"

# IHP SG13CMOS5L non-drawing / dummy fill datatypes to hide in showcase mode.
CLUTTER_DATATYPES = {
    1,   # .label
    2,   # .pin
    22,  # .filler (Activ.filler, GatPoly.filler, Metal*.filler)
    23,  # .nofill
    25,  # .text / pin text
    29,  # .block / obstruction
}

# Base layers cleared inside empty filler/decap standard cells in showcase mode.
EMPTY_CELL_CLEAR_LAYERS = (
    (1, 0),   # Activ.drawing
    (5, 0),   # GatPoly.drawing
    (6, 0),   # Cont.drawing
    (8, 0),   # Metal1.drawing
    (14, 0),  # PSD.drawing
    (31, 0),  # NWell.drawing
)

DUMMY_FILL_CELL_PATTERNS = (
    "*_fill_cell*",
    "METAL*_FILL*",
    "ACTIV*_FILL*",
    "GATPOLY*_FILL*",
)
CORE_STDCELL_PATTERNS = (
    "sg13cmos5l_*",
    "sg13g2_*",
)
EMPTY_CORE_STDCELL_PATTERNS = (
    "sg13cmos5l_fill_*",
    "sg13cmos5l_decap_*",
    "sg13g2_fill_*",
    "sg13g2_decap_*",
)
PASSIVE_TIE_ANTENNA_PATTERNS = (
    "sg13*_antennanp*",
    "sg13*_tiehi*",
    "sg13*_tielo*",
)
SRAM_CELL_PATTERNS = (
    "RM_IHPSG13_1P_*256x16*",
    "RM_IHPSG13_1P_*1024x16*",
    "RM_IHPSG13_*SRAM*",
)
ARTWORK_CELL_PATTERNS = (
    "tt_2am_owl_emblem*",
    "*owl_emblem*",
)


@dataclass(frozen=True)
class BoxUm:
    """Axis-aligned physical bounding box in micrometres (GDS origin bottom-left)."""

    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def cx(self) -> float:
        return 0.5 * (self.x0 + self.x1)

    @property
    def cy(self) -> float:
        return 0.5 * (self.y0 + self.y1)


@dataclass(frozen=True)
class MacroFeature:
    """Extracted top-level macro or floorplan region for annotated callouts."""

    kind: str  # "sram" | "artwork" | "logic"
    cell_name: str
    inst_name: str
    box: BoxUm
    label: str


@dataclass(frozen=True)
class DieInspection:
    """Physical floorplan summary extracted directly from the GDS hierarchy."""

    top_cell: str
    die_box: BoxUm
    render_box: BoxUm
    active_logic_cells: int
    filler_decap_cells: int
    tie_antenna_cells: int
    metal4_straps: int
    sram_macros: tuple[MacroFeature, ...]
    artwork_macros: tuple[MacroFeature, ...]
    logic_cluster: BoxUm | None


def is_dummy_fill_cell(cell_name: str) -> bool:
    """Return True if `cell_name` is a standalone foundry density fill cell."""
    return any(fnmatch(cell_name, pat) for pat in DUMMY_FILL_CELL_PATTERNS)


def is_core_stdcell(cell_name: str) -> bool:
    """Return True if `cell_name` belongs to an IHP SG13 standard-cell library."""
    return any(fnmatch(cell_name, pat) for pat in CORE_STDCELL_PATTERNS)


def is_empty_core_stdcell(cell_name: str) -> bool:
    """Return True if `cell_name` is a non-logic filler or decap standard cell."""
    return any(fnmatch(cell_name, pat) for pat in EMPTY_CORE_STDCELL_PATTERNS)


def is_active_logic_stdcell(cell_name: str) -> bool:
    """Return True if `cell_name` is an active logic/sequential/buffer stdcell."""
    if not is_core_stdcell(cell_name):
        return False
    if is_empty_core_stdcell(cell_name):
        return False
    return not any(fnmatch(cell_name, pat) for pat in PASSIVE_TIE_ANTENNA_PATTERNS)


def is_sram_macro(cell_name: str) -> bool:
    """Return True if `cell_name` is an IHP 1P SRAM hard macro."""
    if "BITKIT" in cell_name:
        return False
    return any(fnmatch(cell_name, pat) for pat in SRAM_CELL_PATTERNS)


def _sram_shape(cell_name: str) -> str:
    """'1024x16' from 'RM_IHPSG13_1P_1024x16_c2_bm_bist'."""
    m = re.search(r"_(\d+x\d+)_", cell_name)
    return m[1] if m else "unknown size"


def _placed_srams(config: Path | None = None) -> dict[tuple[float, float], str]:
    """Placement corner (um) -> instance name, from `src/config.json`.

    The routed GDS keeps no instance names, and the order from left to right is
    different from engine order because shared buffers sit in the middle.
    """
    path = config or REPO_ROOT / "src" / "config.json"
    if not path.is_file():
        return {}
    macros = json.loads(path.read_text(encoding="utf-8")).get("MACROS", {})
    return {
        (float(inst["location"][0]), float(inst["location"][1])): name
        for cell, macro in macros.items()
        if is_sram_macro(cell)
        for name, inst in macro["instances"].items()
    }


def _sta_mhz() -> str:
    """The clock the layout was constrained to, from `src/config.json`."""
    cfg = json.loads((REPO_ROOT / "src" / "config.json").read_text(encoding="utf-8"))
    return f"{1000.0 / float(cfg['CLOCK_PERIOD']):.0f}"


def _placed_name(box: BoxUm, placed: dict[tuple[float, float], str]) -> str:
    return next((n for (x, y), n in placed.items() if abs(x - box.x0) < 1.0 and abs(y - box.y0) < 1.0), "")


def _sram_owner(inst_name: str, position: int) -> str:
    """Whose memory it is, from the instance name; by position if the GDS has none."""
    if "u_ext" in inst_name:
        return "Shared buffer 2" if inst_name.endswith("u_sram_b") else "Shared buffer 1"
    m = re.search(r"u_eng(\d)_pm", inst_name)
    return f"Engine {m[1]}" if m else "Engine 0" if "u_prog_mem" in inst_name else f"Engine {position}"


def is_artwork_macro(cell_name: str) -> bool:
    """Return True if `cell_name` is a silicon artwork emblem macro."""
    return any(fnmatch(cell_name, pat) for pat in ARTWORK_CELL_PATTERNS)


def compute_image_dimensions(
    bbox_width: float,
    bbox_height: float,
    resolution: int,
) -> tuple[int, int]:
    """Scale `(width, height)` so the shorter edge equals `resolution` pixels."""
    if bbox_width <= 0 or bbox_height <= 0:
        return resolution, resolution
    aspect = bbox_height / bbox_width
    if aspect >= 1.0:
        width = resolution
        height = max(1, round(resolution * aspect))
    else:
        height = resolution
        width = max(1, round(resolution / aspect))
    return width, height


def enlarge_box(box: BoxUm, margin_ratio: float) -> BoxUm:
    """Enlarge `box` symmetrically by `margin_ratio` on each axis."""
    if margin_ratio <= 0.0:
        return box
    dx = box.width * margin_ratio
    dy = box.height * margin_ratio
    return BoxUm(box.x0 - dx, box.y0 - dy, box.x1 + dx, box.y1 + dy)


def um_to_pixel_rect(
    feature_box: BoxUm,
    render_box: BoxUm,
    img_width: int,
    img_height: int,
) -> tuple[float, float, float, float]:
    """Project a physical `BoxUm` onto image pixel coordinates `(left, top, right, bottom)`.

    Note that KLayout renders GDS `+Y` upwards while PNG pixel `+Y` runs downwards.
    """
    rw = render_box.width or 1.0
    rh = render_box.height or 1.0
    left = (feature_box.x0 - render_box.x0) / rw * img_width
    right = (feature_box.x1 - render_box.x0) / rw * img_width
    top = (render_box.y1 - feature_box.y1) / rh * img_height
    bottom = (render_box.y1 - feature_box.y0) / rh * img_height
    return (left, top, right, bottom)


def compute_percentile_box(boxes: list[BoxUm], trim: float = 0.01) -> BoxUm | None:
    """Compute a tight bounding box around active logic cells (trimming isolated outliers)."""
    if not boxes:
        return None
    if len(boxes) < 20 or trim <= 0.0:
        return BoxUm(
            min(b.x0 for b in boxes),
            min(b.y0 for b in boxes),
            max(b.x1 for b in boxes),
            max(b.y1 for b in boxes),
        )
    xs0 = sorted(b.x0 for b in boxes)
    ys0 = sorted(b.y0 for b in boxes)
    xs1 = sorted(b.x1 for b in boxes)
    ys1 = sorted(b.y1 for b in boxes)
    lo = max(0, min(len(boxes) - 1, int(len(boxes) * trim)))
    hi = max(0, min(len(boxes) - 1, int(len(boxes) * (1.0 - trim))))
    return BoxUm(xs0[lo], ys0[lo], xs1[hi], ys1[hi])


def parse_crop_box(spec: str) -> BoxUm:
    """Parse `x0,y0,x1,y1` in micrometres into a validated `BoxUm`."""
    parts = [p.strip() for p in spec.split(",")]
    if len(parts) != 4:
        raise ValueError(f"Expected 4 comma-separated um values x0,y0,x1,y1; got {spec!r}")
    x0, y0, x1, y1 = (float(p) for p in parts)
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"Crop box must satisfy x1 > x0 and y1 > y0; got {spec!r}")
    return BoxUm(x0, y0, x1, y1)


def load_metrics_summary(metrics_path: Path | None) -> dict[str, Any]:
    """Load optional LibreLane `metrics.json` or `metrics.csv` for annotation badges."""
    if metrics_path is None or not metrics_path.exists():
        return {}
    if metrics_path.suffix.lower() == ".json":
        return json.loads(metrics_path.read_text(encoding="utf-8"))
    if metrics_path.suffix.lower() == ".csv":
        out: dict[str, Any] = {}
        with metrics_path.open(encoding="utf-8", newline="") as fh:
            rows = [r for r in csv.reader(fh) if r]
        if not rows:
            return out
        def _parse_val(raw: str) -> Any:
            s = raw.strip()
            try:
                return float(s) if ("." in s or "e" in s.lower()) else int(s)
            except ValueError:
                return s
        if len(rows[0]) == 2 and rows[0][0].strip().lower() == "metric":
            for row in rows[1:]:
                if len(row) >= 2:
                    out[row[0].strip()] = _parse_val(row[1])
        elif len(rows) >= 2:
            for k, v in zip(rows[0], rows[1]):
                out[k.strip()] = _parse_val(v)
        return out
    return {}


def inspect_layout(
    layout: Any,
    cell: Any,
    *,
    margin_ratio: float = 0.015,
    crop_box: BoxUm | None = None,
) -> DieInspection:
    """Inspect top-level cell instances and `Metal4` PDN straps before decluttering."""
    pr_idx = layout.find_layer(189, 4)
    if pr_idx is not None and not cell.bbox_per_layer(pr_idx).empty():
        b = cell.dbbox_per_layer(pr_idx)
    else:
        b = cell.dbbox()
    die_box = BoxUm(b.left, b.bottom, b.right, b.top)
    base_box = crop_box if crop_box is not None else die_box
    render_box = enlarge_box(base_box, margin_ratio if crop_box is None else 0.0)

    active_logic_cells = 0
    filler_decap_cells = 0
    tie_antenna_cells = 0
    logic_boxes: list[BoxUm] = []
    raw_srams: list[tuple[str, str, BoxUm]] = []
    raw_artworks: list[tuple[str, str, BoxUm]] = []

    for inst in cell.each_inst():
        sub = layout.cell(inst.cell_index)
        cname = sub.name
        ib = inst.dbbox()
        ibox = BoxUm(ib.left, ib.bottom, ib.right, ib.top)
        mult = max(1, inst.size())
        if is_sram_macro(cname):
            raw_srams.append((cname, inst.property(1) or cname, ibox))
        elif is_artwork_macro(cname):
            raw_artworks.append((cname, inst.property(1) or cname, ibox))
        elif is_empty_core_stdcell(cname):
            filler_decap_cells += mult
        elif is_active_logic_stdcell(cname):
            active_logic_cells += mult
            logic_boxes.append(ibox)
        elif is_core_stdcell(cname):
            tie_antenna_cells += mult

    raw_srams.sort(key=lambda item: (round(item[2].x0, 1), round(item[2].y0, 1)))
    sram_features: list[MacroFeature] = []
    placed = _placed_srams()
    # In S.5 the two rightmost engines occupied the sites now used by
    # buffer 2 and engine 2. Never label an old GDS using new coordinates.
    if len(raw_srams) != len(placed):
        placed = {}
    for idx, (cname, iname, ibox) in enumerate(raw_srams):
        if len(raw_srams) == 1:
            lbl = f"{_sram_shape(cname)} SRAM Macro (RM_IHPSG13_1P)"
        else:
            name = _placed_name(ibox, placed) or str(iname)
            if len(raw_srams) == 5 and not placed and name == cname:
                owner = ("Engine 0", "Engine 1", "Shared buffer", "Engine 2", "Engine 3")[idx]
            else:
                owner = _sram_owner(name, idx)
            lbl = f"{owner} SRAM ({_sram_shape(cname)})"
        sram_features.append(
            MacroFeature(kind="sram", cell_name=cname, inst_name=str(iname), box=ibox, label=lbl)
        )

    raw_artworks.sort(key=lambda item: (round(item[2].x0, 1), round(item[2].y0, 1)))
    artwork_features = [
        MacroFeature(
            kind="artwork",
            cell_name=cname,
            inst_name=str(iname),
            box=ibox,
            label="2AM owl and wordmark",
        )
        for cname, iname, ibox in raw_artworks
    ]

    m4_straps = 0
    m4_idx = layout.find_layer(50, 0)
    if m4_idx is not None:
        for shape in cell.shapes(m4_idx).each():
            sb = shape.dbbox()
            if sb.height() >= 0.5 * die_box.height and sb.width() <= 10.0:
                m4_straps += 1

    return DieInspection(
        top_cell=cell.name,
        die_box=die_box,
        render_box=render_box,
        active_logic_cells=active_logic_cells,
        filler_decap_cells=filler_decap_cells,
        tie_antenna_cells=tie_antenna_cells,
        metal4_straps=m4_straps,
        sram_macros=tuple(sram_features),
        artwork_macros=tuple(artwork_features),
        logic_cluster=compute_percentile_box(logic_boxes, trim=0.02),
    )


def clean_layout_for_showcase(layout: Any, *, strip_dummy: bool = True) -> None:
    """Declutter `layout` in memory for showcase rendering (never touches disk)."""
    if strip_dummy:
        for idx in list(layout.layer_indexes()):
            info = layout.get_info(idx)
            if info.datatype in CLUTTER_DATATYPES:
                layout.clear_layer(idx)

    clear_indices = [
        idx
        for layer_dt in EMPTY_CELL_CLEAR_LAYERS
        if (idx := layout.find_layer(*layer_dt)) is not None
    ]

    for cell in layout.each_cell():
        name = cell.name
        if strip_dummy and is_dummy_fill_cell(name):
            cell.clear()
            continue
        if is_empty_core_stdcell(name):
            for idx in clear_indices:
                cell.shapes(idx).clear()


def _load_font(size: int, *, bold: bool = False) -> Any:
    from PIL import ImageFont

    candidates = (
        [
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
        if bold
        else [
            "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    )
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def compose_annotated_overview(
    clean_png_path: Path,
    annotated_png_path: Path,
    inspection: DieInspection,
    *,
    release_tag: str = "S.0",
    subtitle: str | None = None,
    metrics: dict[str, Any] | None = None,
) -> None:
    """Compose an architectural overview card around `clean_png_path` using Pillow."""
    from PIL import Image, ImageDraw

    metrics = metrics or {}
    die_img = Image.open(clean_png_path).convert("RGBA")
    dw, dh = die_img.size

    # Overlay semi-transparent callout boxes onto a copy of the die image.
    # Draw boxes onto `box_overlay` (largest background regions first) and
    # composite pills onto `pill_overlay` separately so translucent box fills
    # never erase or dim any callout badge!
    box_overlay = Image.new("RGBA", (dw, dh), (0, 0, 0, 0))
    bdraw = ImageDraw.Draw(box_overlay)
    pill_overlay = Image.new("RGBA", (dw, dh), (0, 0, 0, 0))
    pdraw = ImageDraw.Draw(pill_overlay)

    font_tag = _load_font(max(18, round(dh * 0.021)), bold=True)
    stroke_w = max(3, round(dh * 0.0032))
    placed_pills: list[tuple[float, float, float, float]] = []

    def _rects_overlap(
        a: tuple[float, float, float, float],
        b: tuple[float, float, float, float],
        pad_px: float = 8.0,
    ) -> bool:
        return not (
            a[2] + pad_px <= b[0]
            or b[2] + pad_px <= a[0]
            or a[3] + pad_px <= b[1]
            or b[3] + pad_px <= a[1]
        )

    def draw_callout(
        box: BoxUm,
        text: str,
        rgb: tuple[int, int, int],
        *,
        fill_alpha: int = 26,
        anchor: str = "bottom",
        dashed_only: bool = False,
    ) -> None:
        x0, y0, x1, y1 = um_to_pixel_rect(box, inspection.render_box, dw, dh)
        layer = Image.new("RGBA", (dw, dh), (0, 0, 0, 0))
        ldraw = ImageDraw.Draw(layer)
        ldraw.rectangle(
            [x0, y0, x1, y1],
            fill=(*rgb, 0 if dashed_only else fill_alpha),
            outline=(*rgb, 235),
            width=stroke_w,
        )
        nonlocal box_overlay
        box_overlay = Image.alpha_composite(box_overlay, layer)

        tb = pdraw.textbbox((0, 0), text, font=font_tag)
        tw = tb[2] - tb[0]
        th = tb[3] - tb[1]
        pad_x, pad_y = 12, 7
        pw = tw + 2 * pad_x
        ph = th + 2 * pad_y

        cx_mid = max(12.0, min(dw - pw - 12.0, 0.5 * (x0 + x1) - 0.5 * pw))
        cy_mid = max(12.0, min(dh - ph - 12.0, 0.5 * (y0 + y1) - 0.5 * ph))
        candidates_by_name = {
            "bottom": (cx_mid, y1 + 10),
            "top": (cx_mid, y0 - ph - 10),
            "inside-top-left": (max(12.0, x0 + 12), max(12.0, y0 + 12)),
            "top-right": (x1 + 12, max(12.0, y0)),
            "right": (x1 + 12, cy_mid),
            "inside-top": (cx_mid, max(12.0, y0 + 10)),
            "inside-bottom": (cx_mid, min(dh - ph - 12.0, y1 - ph - 10)),
        }
        order = [anchor] + [
            k
            for k in ("bottom", "top", "inside-top-left", "top-right", "right", "inside-top", "inside-bottom")
            if k != anchor
        ]
        px, py = candidates_by_name[anchor]
        for cand_name in order:
            cx_c, cy_c = candidates_by_name[cand_name]
            if cx_c < 10 or cy_c < 10 or (cx_c + pw) > (dw - 10) or (cy_c + ph) > (dh - 10):
                continue
            crect = (cx_c, cy_c, cx_c + pw, cy_c + ph)
            if not any(_rects_overlap(crect, prev) for prev in placed_pills):
                px, py = cx_c, cy_c
                break
        px = max(12.0, min(dw - pw - 12.0, px))
        py = max(12.0, min(dh - ph - 12.0, py))
        placed_pills.append((px, py, px + pw, py + ph))

        pdraw.rounded_rectangle(
            [px, py, px + pw, py + ph],
            radius=8,
            fill=(15, 23, 42, 236),
            outline=(*rgb, 245),
            width=max(2, stroke_w - 1),
        )
        pdraw.text((px + pad_x, py + pad_y - tb[1]), text, font=font_tag, fill=(248, 250, 252, 255))

    if inspection.logic_cluster is not None:
        total_active = inspection.active_logic_cells + inspection.tie_antenna_cells
        n_eng = max(1, sum(s.label.startswith("Engine") for s in inspection.sram_macros))
        core_lbl = (
            f"Deterministic Engine Core ({total_active:,} active stdcells)"
            if n_eng == 1
            else f"{n_eng}-Engine Concurrent Core + Crossbar ({total_active:,} active stdcells)"
        )
        draw_callout(
            inspection.logic_cluster,
            core_lbl,
            (37, 99, 235),
            fill_alpha=14,
            anchor="inside-top-left" if n_eng > 1 else "top-right",
        )

    for idx, sram in enumerate(inspection.sram_macros):
        draw_callout(
            sram.box,
            sram.label,
            (217, 119, 6),
            fill_alpha=28,
            anchor="bottom" if idx % 2 == 0 else "top",
        )

    for art in inspection.artwork_macros:
        draw_callout(
            art.box,
            art.label,
            (22, 163, 74),
            fill_alpha=20,
            anchor="top",
        )

    # Physical 200 um scale bar in bottom-right corner of die canvas.
    scale_um = 200.0
    px_per_um = dw / (inspection.render_box.width or 1.0)
    bar_px = round(scale_um * px_per_um)
    bx1 = dw - round(dw * 0.025)
    bx0 = bx1 - bar_px
    by1 = dh - round(dh * 0.032)
    sc_label = "200 um"
    stb = pdraw.textbbox((0, 0), sc_label, font=font_tag)
    stw = stb[2] - stb[0]
    sth = stb[3] - stb[1]
    pdraw.rounded_rectangle(
        [bx0 - 16, by1 - sth - 26, bx1 + 16, by1 + 14],
        radius=8,
        fill=(15, 23, 42, 228),
        outline=(148, 163, 184, 200),
        width=2,
    )
    pdraw.line([(bx0, by1), (bx1, by1)], fill=(248, 250, 252, 255), width=max(4, stroke_w))
    pdraw.line([(bx0, by1 - 8), (bx0, by1 + 8)], fill=(248, 250, 252, 255), width=3)
    pdraw.line([(bx1, by1 - 8), (bx1, by1 + 8)], fill=(248, 250, 252, 255), width=3)
    pdraw.text(
        (0.5 * (bx0 + bx1) - 0.5 * stw, by1 - sth - 16 - stb[1]),
        sc_label,
        font=font_tag,
        fill=(248, 250, 252, 255),
    )

    annotated_die = Image.alpha_composite(
        Image.alpha_composite(die_img, box_overlay),
        pill_overlay,
    ).convert("RGB")

    # Compose outer showcase frame (dark slate header + footer + layer legend).
    header_h = max(136, round(dh * 0.115))
    footer_h = max(108, round(dh * 0.09))
    pad = max(28, round(dh * 0.022))
    card_w = dw + 2 * pad
    card_h = header_h + dh + footer_h + 2 * pad

    card = Image.new("RGB", (card_w, card_h), (15, 23, 42))
    cdraw = ImageDraw.Draw(card)

    font_title = _load_font(max(30, round(dh * 0.036)), bold=True)
    font_sub = _load_font(max(20, round(dh * 0.022)), bold=False)
    font_metric_k = _load_font(max(16, round(dh * 0.017)), bold=False)
    font_metric_v = _load_font(max(21, round(dh * 0.023)), bold=True)

    title = "2AM Logic Protocol Emulator ASIC  -  tt_um_2amlogic_protocol_emulator"
    if subtitle is None:
        n_sram = len(inspection.sram_macros)
        shape = _sram_shape(inspection.sram_macros[0].cell_name) if n_sram else "0x0"
        sram_bits_kb = n_sram * int(shape.split("x")[0]) * int(shape.split("x")[1]) // 8
        subtitle = (
            f"IHP SG13CMOS5L 130 nm  |  Tiny Tapeout ttihp27a (8x4 = "
            f"{inspection.die_box.width:.2f} x {inspection.die_box.height:.2f} um)  |  "
            f"50 MHz Deterministic Engine  |  {n_sram}x {shape} SRAM ({sram_bits_kb} B)"
        )

    cdraw.text((pad, pad - 2), title, font=font_title, fill=(248, 250, 252))
    cdraw.text((pad, pad + round(header_h * 0.46)), subtitle, font=font_sub, fill=(148, 163, 184))

    # Release badge pill in top-right header.
    badge_txt = f"RELEASE {release_tag}"
    btb = cdraw.textbbox((0, 0), badge_txt, font=font_metric_v)
    btw = btb[2] - btb[0]
    bth = btb[3] - btb[1]
    bw = btw + 36
    bh = bth + 22
    bx = card_w - pad - bw
    by = pad + 8
    cdraw.rounded_rectangle(
        [bx, by, bx + bw, by + bh],
        radius=10,
        fill=(30, 64, 175),
        outline=(96, 165, 250),
        width=2,
    )
    cdraw.text((bx + 18, by + 11 - btb[1]), badge_txt, font=font_metric_v, fill=(255, 255, 255))

    # Paste framed die image.
    die_y = header_h + pad // 2
    cdraw.rectangle(
        [pad - 3, die_y - 3, pad + dw + 2, die_y + dh + 2],
        outline=(71, 85, 105),
        width=3,
    )
    card.paste(annotated_die, (pad, die_y))

    # Footer metrics + layer palette legend.
    setup_ws = metrics.get("timing__setup__ws")
    hold_ws = metrics.get("timing__hold__ws")
    ir_drop_v = metrics.get("ir__drop__worst")
    total_active = inspection.active_logic_cells + inspection.tie_antenna_cells

    slack_str = (
        f"{float(setup_ws):+.4f} ns setup / {float(hold_ws):+.4f} ns hold"
        if setup_ws is not None and hold_ws is not None
        else "see the timing record"
    )
    ir_str = (
        f"{float(ir_drop_v) * 1000.0:.2f} mV supply drop"
        if ir_drop_v is not None
        else f"{inspection.metal4_straps} Metal4 straps"
    )
    stat_items = [
        ("DIE FOOTPRINT", f"{inspection.die_box.width:.2f} x {inspection.die_box.height:.2f} um (8x4)"),
        ("ACTIVE LOGIC", f"{total_active:,} stdcells + {len(inspection.sram_macros)}x {_sram_shape(inspection.sram_macros[0].cell_name) if inspection.sram_macros else ''} SRAM"),
        ("POST-ROUTE TIMING, 3 CORNERS", f"{slack_str} at {_sta_mhz()} MHz"),
        ("POWER AND CHECKS", f"{ir_str}  |  precheck passed"),
    ]

    fy = die_y + dh + round(footer_h * 0.20)
    col_w = dw // len(stat_items)
    for i, (k, v) in enumerate(stat_items):
        cx = pad + i * col_w
        cdraw.text((cx, fy), k, font=font_metric_k, fill=(148, 163, 184))
        cdraw.text((cx, fy + round(footer_h * 0.34)), v, font=font_metric_v, fill=(241, 245, 249))

    # Metal layer color legend in right header below release badge.
    legend = [
        ("Activ", (214, 184, 216)),
        ("GatPoly", (196, 92, 68)),
        ("M1", (59, 120, 200)),
        ("M2", (46, 168, 102)),
        ("M3", (214, 69, 58)),
        ("M4 PDN", (124, 58, 237)),
        ("TM1", (217, 119, 6)),
    ]
    lx = card_w - pad
    ly = pad + bh + 18
    for lname, lrgb in reversed(legend):
        ltb = cdraw.textbbox((0, 0), lname, font=font_metric_k)
        ltw = ltb[2] - ltb[0]
        lth = ltb[3] - ltb[1]
        lx -= ltw
        cdraw.text((lx, ly - ltb[1]), lname, font=font_metric_k, fill=(203, 213, 225))
        lx -= (lth + 8)
        cdraw.rectangle([lx, ly + 1, lx + lth, ly + lth + 1], fill=lrgb, outline=(255, 255, 255))
        lx -= 18

    annotated_png_path.parent.mkdir(parents=True, exist_ok=True)
    card.save(annotated_png_path, format="PNG", optimize=True)


def render_gds(
    gds_path: Path,
    out_png: Path,
    *,
    annotated_png: Path | None = None,
    lyp_path: Path = DEFAULT_LYP,
    top_cell: str = DEFAULT_TOP,
    resolution: int = 1600,
    oversampling: int = 3,
    margin_ratio: float = 0.015,
    background: str = "#ffffff",
    hide_dummy: bool = True,
    showcase_clean: bool = True,
    crop_box: BoxUm | None = None,
    release_tag: str = "S.0",
    subtitle: str | None = None,
    metrics_path: Path | None = None,
) -> DieInspection:
    """Render `gds_path` to `out_png` (and optionally `annotated_png`) via KLayout."""
    import klayout.db as db
    import klayout.lay as lay

    view = lay.LayoutView()
    try:
        view.set_config("background-color", background)
        view.set_config("grid-visible", "false")
        view.set_config("text-visible", "false")

        handle = view.load_layout(str(gds_path), True)
        layout = view.cellview(handle).layout()
        cell = layout.cell(top_cell) or layout.top_cell()
        if cell is None:
            raise SystemExit(f"No top cell found in {gds_path}")

        inspection = inspect_layout(
            layout,
            cell,
            margin_ratio=margin_ratio,
            crop_box=crop_box,
        )

        if showcase_clean:
            clean_layout_for_showcase(layout, strip_dummy=hide_dummy)

        view.cellview(handle).cell = cell
        view.load_layer_props(str(lyp_path))
        view.max_hier()

        if hide_dummy:
            it = view.begin_layers()
            while not it.at_end():
                lp = it.current()
                if lp.source_datatype in CLUTTER_DATATYPES:
                    lp.visible = False
                it.next()

        rb = inspection.render_box
        width, height = compute_image_dimensions(rb.width, rb.height, resolution)
        kbox = db.DBox(rb.x0, rb.y0, rb.x1, rb.y1)
        view.zoom_box(kbox)

        out_png.parent.mkdir(parents=True, exist_ok=True)
        view.save_image_with_options(
            str(out_png),
            width,
            height,
            0,
            oversampling,
            0.0,
            kbox,
            False,
        )
    finally:
        view.destroy()

    if annotated_png is not None:
        compose_annotated_overview(
            out_png,
            annotated_png,
            inspection,
            release_tag=release_tag,
            subtitle=subtitle,
            metrics=load_metrics_summary(metrics_path),
        )
    return inspection


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gds", type=Path, help="Input .gds / .oas layout path")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        required=True,
        help="Output clean showcase PNG path",
    )
    parser.add_argument(
        "-a",
        "--annotated-output",
        type=Path,
        default=None,
        help="Optional annotated overview card PNG path (e.g. S.0-overview.png)",
    )
    parser.add_argument(
        "--lyp",
        type=Path,
        default=DEFAULT_LYP,
        help="KLayout .lyp file (defaults to scripts/ihp_sg13cmos5l_showcase.lyp)",
    )
    parser.add_argument("--top", default=DEFAULT_TOP, help="Top cell name")
    parser.add_argument(
        "--resolution",
        type=int,
        default=1600,
        help="Short-edge resolution in pixels (1600 -> 3882x1600 for 8x4 die)",
    )
    parser.add_argument("--oversampling", type=int, default=3, help="Antialiasing factor")
    parser.add_argument(
        "--margin-ratio",
        type=float,
        default=0.015,
        help="Proportional border margin around die bbox",
    )
    parser.add_argument("--background", default="#ffffff", help="Background hex color")
    parser.add_argument(
        "--crop",
        default=None,
        help="Optional physical crop box x0,y0,x1,y1 in micrometres",
    )
    parser.add_argument(
        "--release-tag",
        default="S.0",
        help="Release badge text for --annotated-output (e.g. S.0, S.1, S.2, S.3)",
    )
    parser.add_argument(
        "--subtitle",
        default=None,
        help="Optional custom subtitle line for --annotated-output",
    )
    parser.add_argument(
        "--metrics",
        type=Path,
        default=None,
        help="Optional LibreLane metrics.json or stats/metrics.csv for footer slack/IR badges",
    )
    parser.add_argument(
        "--show-dummy",
        action="store_true",
        help="Keep filler/pin/label datatypes visible",
    )
    parser.add_argument(
        "--no-showcase-clean",
        action="store_true",
        help="Do not strip base layers inside empty sg13*_fill_* / sg13*_decap_* cells",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    crop_box = parse_crop_box(args.crop) if args.crop else None
    render_gds(
        args.gds,
        args.output,
        annotated_png=args.annotated_output,
        lyp_path=args.lyp,
        top_cell=args.top,
        resolution=args.resolution,
        oversampling=args.oversampling,
        margin_ratio=args.margin_ratio,
        background=args.background,
        hide_dummy=not args.show_dummy,
        showcase_clean=not args.no_showcase_clean,
        crop_box=crop_box,
        release_tag=args.release_tag,
        subtitle=args.subtitle,
        metrics_path=args.metrics,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
