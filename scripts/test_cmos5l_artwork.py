#!/usr/bin/env python3
"""Verification suite for the IHP SG13CMOS5L silicon artwork (`art/tt_2am_owl_emblem.*`).

Verifies:
  1. Tiny Tapeout `ihp-sg13cmos5l` precheck layer allowlist compliance against
     `flow/tt-cmos5l-reference.json` (`precheck_valid_layers.layer_names`) and
     `sg13cmos5l.lyp`, asserting zero shapes on `TopMetal1.drawing` (126/0),
     `TopMetal1.pin` (126/2), `TopMetal1.label` (126/1), `Via4` (66/0),
     `Metal5` (67/0), `TopMetal2` (134/0), `Metal1.*` (8/*), or `Metal4.*` (50/*).
  2. Exact `CoreSite` (`0.48 x 3.78 um`) alignment (`86.400 x 83.160 um` =
     `180 x 22` sites), `5 nm` manufacturing grid alignment, perimeter inset
     (`>= 2.00 um` inside `prBoundary.boundary`), LEF `OBS` restricted strictly
     to `Metal2` and `Metal3` (`Metal1` and `Metal4` clear for PDN), portless
     Verilog blackbox stub, high-resolution PNG preview, and verbatim Two AM
     Logic Inc. attribution in `art/owl/NOTICE`.
  3. Local (4-quadrant) and global `Metal2.drawing` / `Metal3.drawing` density
     inside `30.0%..55.0%` (and inside `density.drc`'s `35.0%..60.0%` window),
     plus negative-control tests proving forbidden layers and off-grid shapes
     are caught.
  4. When KLayout / `klt` / `$PDK_ROOT` are installed (or unconditionally when
     `--require-pdk` is given):
       * `klayout.db.Region` Euclidean width (`>= 1.00 um`), Euclidean spacing
         (`>= 1.00 um`), max continuous width (`< 10.00 um`), and byte-identical
         rebuild reproducibility of `art/gen_cmos5l_artwork.py`.
       * `klt drc` (`--deck sg13cmos5l`, curated and PDK-native KLayout engines)
         asserting 0 DRC violations.
       * Direct KLayout batch execution of `ihp-sg13cmos5l.drc` with
         `feol=true`, `beol=true`, `offgrid=true`, `density=true` asserting
         0 DRC violations.
       * Direct KLayout batch execution of `rule_decks/density.drc` asserting
         0 `Metal2` / `Metal3` global, local-window, or slit violations, and
         `rule_decks/sg13cmos5l_maximal.drc` asserting 0 DRC violations.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ART_DIR = REPO_ROOT / "art"
GDS_PATH = ART_DIR / "tt_2am_owl_emblem.gds"
LEF_PATH = ART_DIR / "tt_2am_owl_emblem.lef"
VERILOG_PATH = ART_DIR / "tt_2am_owl_emblem.v"
PREVIEW_PATH = ART_DIR / "tt_2am_owl_emblem_preview.png"
NOTICE_PATH = ART_DIR / "owl" / "NOTICE"
OWL_JSON_PATH = ART_DIR / "owl" / "owl_mark.json"
GEN_SCRIPT = ART_DIR / "gen_cmos5l_artwork.py"
TT_REF_JSON = REPO_ROOT / "flow" / "tt-cmos5l-reference.json"

CELL_NAME = "tt_2am_owl_emblem"
EXPECTED_W_DBU = 86400   # 180 * 480 DBU = 86.400 um
EXPECTED_H_DBU = 83160   #  22 * 3780 DBU = 83.160 um
SITE_W_DBU = 480
SITE_H_DBU = 3780
GRID_DBU = 5

# Canonical fallback map from `ihp-sg13cmos5l/libs.tech/klayout/tech/sg13cmos5l.lyp`
# so precheck allowlist validation works even in tool-light CI without `$PDK_ROOT`.
FALLBACK_LYP_MAP: dict[str, tuple[int, int]] = {
    "Substrate.drawing": (40, 0),
    "Substrate.text": (40, 25),
    "Activ.drawing": (1, 0),
    "Activ.label": (1, 1),
    "Activ.pin": (1, 2),
    "Activ.nofill": (1, 23),
    "GatPoly.drawing": (5, 0),
    "GatPoly.label": (5, 1),
    "GatPoly.pin": (5, 2),
    "GatPoly.nofill": (5, 23),
    "PolyRes.drawing": (128, 0),
    "PolyRes.label": (128, 1),
    "PolyRes.pin": (128, 2),
    "NWell.drawing": (31, 0),
    "NWell.label": (31, 1),
    "NWell.pin": (31, 2),
    "PWell.block": (46, 21),
    "pSD.drawing": (14, 0),
    "nSD.drawing": (7, 0),
    "nSD.block": (7, 21),
    "SalBlock.drawing": (28, 0),
    "ThickGateOx.drawing": (44, 0),
    "Cont.drawing": (6, 0),
    "Metal1.drawing": (8, 0),
    "Metal1.label": (8, 1),
    "Metal1.pin": (8, 2),
    "Metal1.nofill": (8, 23),
    "Metal1.slit": (8, 24),
    "Metal1.text": (8, 25),
    "Metal1.res": (8, 29),
    "Via1.drawing": (19, 0),
    "Metal2.drawing": (10, 0),
    "Metal2.label": (10, 1),
    "Metal2.pin": (10, 2),
    "Metal2.nofill": (10, 23),
    "Metal2.slit": (10, 24),
    "Metal2.text": (10, 25),
    "Metal2.res": (10, 29),
    "Via2.drawing": (29, 0),
    "Via2.net": (29, 3),
    "Via2.boundary": (29, 4),
    "Metal3.drawing": (30, 0),
    "Metal3.label": (30, 1),
    "Metal3.pin": (30, 2),
    "Metal3.nofill": (30, 23),
    "Metal3.slit": (30, 24),
    "Metal3.text": (30, 25),
    "Metal3.res": (30, 29),
    "Via3.drawing": (49, 0),
    "Metal4.drawing": (50, 0),
    "Metal4.label": (50, 1),
    "Metal4.pin": (50, 2),
    "Metal4.nofill": (50, 23),
    "Metal4.slit": (50, 24),
    "Metal4.text": (50, 25),
    "Metal4.res": (50, 29),
    "TopMetal1.nofill": (126, 23),
    "TEXT.drawing": (63, 0),
    "Recog.drawing": (99, 0),
    "Recog.pin": (99, 2),
    "Recog.esd": (99, 30),
    "Recog.diode": (99, 31),
    "Recog.tsv": (99, 32),
    "Recog.pdiode": (99, 33),
    "Recog.mom": (99, 39),
    "RES.drawing": (24, 0),
    "RES.label": (24, 1),
    "SRAM.drawing": (25, 0),
    "DigiBnd.drawing": (16, 0),
    "HeatRes.drawing": (52, 0),
    "EXTBlock.drawing": (111, 0),
    "prBoundary.drawing": (189, 0),
    "prBoundary.label": (189, 1),
    "prBoundary.boundary": (189, 4),
}

FORBIDDEN_ARTWORK_LAYERS: dict[tuple[int, int], str] = {
    (126, 0): "TopMetal1.drawing (forbidden by Tiny Tapeout ihp-sg13cmos5l precheck)",
    (126, 1): "TopMetal1.label (forbidden by Tiny Tapeout ihp-sg13cmos5l precheck)",
    (126, 2): "TopMetal1.pin (forbidden by Tiny Tapeout ihp-sg13cmos5l precheck)",
    (125, 0): "TopVia1.drawing",
    (66, 0): "Via4.drawing (forbidden in CMOS5L)",
    (67, 0): "Metal5.drawing (forbidden in CMOS5L)",
    (133, 0): "TopVia2.drawing (forbidden in CMOS5L)",
    (134, 0): "TopMetal2.drawing (forbidden in CMOS5L)",
    (8, 0): "Metal1.drawing (reserved for standard-cell followpin rails)",
    (50, 0): "Metal4.drawing (reserved for vertical VPWR/VGND PDN straps)",
}

EXPECTED_NOTICE_TEXT = """Copyright (c) 2026 Two AM Logic, Inc.

The owl artwork files in this repository are licensed under the Apache
License, Version 2.0 (see LICENSE at the root of this repository):

  art/gen_cmos5l_artwork.py
  art/owl/owl_mark.json
  art/tt_2am_owl_emblem.gds
  art/tt_2am_owl_emblem.lef
  art/tt_2am_owl_emblem.lib
  art/tt_2am_owl_emblem.v
  art/tt_2am_owl_emblem_preview.png

The owl mark is a trademark of Two AM Logic, Inc. As section 6 of the Apache
License states, the license does not grant permission to use the trademark,
except as required for reasonable and customary use in describing the origin
of the work and reproducing the content of this notice.
"""

REQUIRE_PDK = False


# ---------------------------------------------------------------------------
# Pure-stdlib binary GDSII parser (runs anywhere, including tool-light CI)
# ---------------------------------------------------------------------------

def _decode_gds_real8(raw8: bytes) -> float:
    if raw8 == b"\x00" * 8:
        return 0.0
    b0 = raw8[0]
    sign = -1.0 if (b0 & 0x80) else 1.0
    exp = (b0 & 0x7F) - 64
    mant = int.from_bytes(raw8[1:], "big") / float(1 << 56)
    return sign * mant * (16.0 ** exp)


def parse_gds_stream(data: bytes) -> dict:
    """Parse cells, polygons, layers, and units from a binary GDSII stream."""
    pos = 0
    n = len(data)
    user_unit = 0.001
    meter_unit = 1e-9
    cells: dict[str, list[dict]] = {}
    cur_cell: str | None = None
    in_elem = False
    elem_kind: str | None = None
    cur_layer: int | None = None
    cur_dtype: int | None = None
    cur_xy: list[tuple[int, int]] = []

    while pos < n:
        if pos + 4 > n:
            raise ValueError("Truncated GDSII record header")
        rec_len, rec_type, data_type = struct.unpack(">HBB", data[pos:pos + 4])
        if rec_len < 4 or pos + rec_len > n:
            raise ValueError(f"Invalid GDSII record length {rec_len} at offset {pos}")
        payload = data[pos + 4:pos + rec_len]
        pos += rec_len
        tag = (rec_type << 8) | data_type

        if tag == 0x0305:  # UNITS
            user_unit = _decode_gds_real8(payload[:8])
            meter_unit = _decode_gds_real8(payload[8:16])
        elif tag == 0x0606:  # STRNAME
            cur_cell = payload.rstrip(b"\x00").decode("ascii")
            cells.setdefault(cur_cell, [])
        elif tag == 0x0700:  # ENDSTR
            cur_cell = None
        elif tag in (0x0800, 0x0900, 0x0A00, 0x0B00, 0x0C00, 0x2D00):  # BOUNDARY/PATH/SREF/AREF/TEXT/BOX
            in_elem = True
            elem_kind = {
                0x0800: "BOUNDARY",
                0x0900: "PATH",
                0x0A00: "SREF",
                0x0B00: "AREF",
                0x0C00: "TEXT",
                0x2D00: "BOX",
            }[tag]
            cur_layer = None
            cur_dtype = None
            cur_xy = []
        elif tag in (0x0D02,):  # LAYER
            (cur_layer,) = struct.unpack(">h", payload)
        elif tag in (0x0E02, 0x1602, 0x2E02):  # DATATYPE / TEXTTYPE / BOXTYPE
            (cur_dtype,) = struct.unpack(">h", payload)
        elif tag == 0x1003:  # XY
            pts = []
            for i in range(0, len(payload), 8):
                x, y = struct.unpack(">ii", payload[i:i + 8])
                pts.append((x, y))
            cur_xy = pts
        elif tag == 0x1100 and in_elem:  # ENDEL
            if cur_cell is not None:
                cells[cur_cell].append({
                    "kind": elem_kind,
                    "layer": cur_layer,
                    "datatype": cur_dtype,
                    "xy": cur_xy,
                })
            in_elem = False

    return {
        "dbu_um": round(meter_unit / 1e-6, 9),
        "user_unit": user_unit,
        "cells": cells,
    }


def polygon_signed_area_dbu2(pts: list[tuple[int, int]]) -> int:
    if len(pts) < 3:
        return 0
    s = 0
    for i in range(len(pts) - 1):
        x0, y0 = pts[i]
        x1, y1 = pts[i + 1]
        s += x0 * y1 - x1 * y0
    if pts[0] != pts[-1]:
        s += pts[-1][0] * pts[0][1] - pts[0][0] * pts[-1][1]
    return abs(s) // 2


# ---------------------------------------------------------------------------
# Toolchain discovery (zero hardcoded user home directories)
# ---------------------------------------------------------------------------

def resolve_pdk_root() -> Path | None:
    env_val = os.environ.get("PDK_ROOT")
    candidates = []
    if env_val:
        candidates.append(Path(env_val))
    candidates.append(Path.home() / "pdks" / "pdk-root")
    for c in candidates:
        if (c / "ihp-sg13cmos5l" / "libs.tech" / "klayout" / "tech" / "sg13cmos5l.lyp").is_file():
            return c
    return None


def resolve_klt_bin() -> Path | None:
    env_val = os.environ.get("KLT_BIN")
    if env_val and Path(env_val).is_file():
        return Path(env_val)
    found = shutil.which("klt")
    if found:
        return Path(found)
    candidate = Path.home() / ".local" / "bin" / "klt"
    return candidate if candidate.is_file() else None


def resolve_klayout_python() -> Path | None:
    try:
        import klayout.db  # noqa: F401
        return Path(sys.executable)
    except ImportError:
        pass
    candidate = Path.home() / ".local" / "share" / "uv" / "tools" / "klayout-tools" / "bin" / "python"
    if candidate.is_file():
        return candidate
    return None


def resolve_klayout_app() -> Path | None:
    env_val = os.environ.get("KLT_KLAYOUT_BINARY")
    if env_val and Path(env_val).is_file():
        return Path(env_val)
    found = shutil.which("klayout")
    if found:
        return Path(found)
    mac_app = Path("/Applications/KLayout/klayout.app/Contents/MacOS/klayout")
    return mac_app if mac_app.is_file() else None


def load_valid_layer_pairs(pdk_root: Path | None) -> set[tuple[int, int]]:
    ref = json.loads(TT_REF_JSON.read_text(encoding="utf-8"))
    allowed_names: list[str] = ref["precheck_valid_layers"]["layer_names"]

    lyp_map = dict(FALLBACK_LYP_MAP)
    if pdk_root is not None:
        lyp_file = pdk_root / "ihp-sg13cmos5l" / "libs.tech" / "klayout" / "tech" / "sg13cmos5l.lyp"
        tree = ET.parse(lyp_file)
        lyp_map.clear()
        for prop in tree.getroot().findall("properties"):
            name = prop.findtext("name")
            src = prop.findtext("source")
            if name and src and "/" in src:
                l_str, d_str = src.split("/", 1)
                lyp_map[name.strip()] = (int(l_str), int(d_str))

    pairs: set[tuple[int, int]] = set()
    for lname in allowed_names:
        if lname not in lyp_map:
            raise AssertionError(f"Allowlisted layer {lname!r} missing from lyp map")
        pairs.add(lyp_map[lname])
    return pairs


def validate_gds_against_precheck(gds_bytes: bytes, valid_pairs: set[tuple[int, int]]) -> list[str]:
    """Return a list of precheck / grid / forbidden-layer errors for `gds_bytes`."""
    errors: list[str] = []
    parsed = parse_gds_stream(gds_bytes)
    if abs(parsed["dbu_um"] - 0.001) > 1e-9:
        errors.append(f"Expected GDS dbu=0.001 um, got {parsed['dbu_um']}")
    cells = parsed["cells"]
    if list(cells.keys()) != [CELL_NAME]:
        errors.append(f"Expected single cell {CELL_NAME!r}, got {list(cells.keys())!r}")
        return errors

    for elem in cells[CELL_NAME]:
        pair = (elem["layer"], elem["datatype"])
        if pair in FORBIDDEN_ARTWORK_LAYERS:
            errors.append(f"Forbidden layer {pair}: {FORBIDDEN_ARTWORK_LAYERS[pair]}")
        if pair not in valid_pairs:
            errors.append(f"Layer {pair} not in Tiny Tapeout valid_layers_ihp_sg13cmos5l")
        for x, y in elem["xy"]:
            if x % GRID_DBU != 0 or y % GRID_DBU != 0:
                errors.append(f"Off-grid vertex ({x}, {y}) on layer {pair} (5 nm = 5 DBU grid)")
                break
    return errors


def parse_lyrdb_violations(lyrdb_path: Path) -> dict[str, int]:
    tree = ET.parse(lyrdb_path)
    root = tree.getroot()
    cat_counts: dict[str, int] = {}
    items = root.find("items")
    if items is None:
        return cat_counts
    for item in items.findall("item"):
        cat = (item.findtext("category") or "").strip().strip("'")
        cat_counts[cat] = cat_counts.get(cat, 0) + 1
    return cat_counts


# ---------------------------------------------------------------------------
# Test cases
# ---------------------------------------------------------------------------

class TestCmos5lArtwork(unittest.TestCase):
    def test_01_notice_and_files_exist(self) -> None:
        for p in (GDS_PATH, LEF_PATH, VERILOG_PATH, PREVIEW_PATH, NOTICE_PATH, OWL_JSON_PATH, GEN_SCRIPT):
            self.assertTrue(p.is_file(), f"Missing required deliverable: {p}")

        notice_text = NOTICE_PATH.read_text(encoding="utf-8")
        self.assertEqual(
            notice_text,
            EXPECTED_NOTICE_TEXT,
            "art/owl/NOTICE must keep the Apache-2.0 grant and trademark reservation verbatim",
        )

    def test_02_preview_png_dimensions(self) -> None:
        raw = PREVIEW_PATH.read_bytes()
        self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n", "Preview is not a valid PNG")
        length, ctype = struct.unpack(">I4s", raw[8:16])
        self.assertEqual(ctype, b"IHDR")
        w, h = struct.unpack(">II", raw[16:24])
        self.assertGreaterEqual(w, 1200)
        self.assertGreaterEqual(h, 1000)

    def test_03_lef_coresite_and_obs_only_m2_m3(self) -> None:
        lef = LEF_PATH.read_text(encoding="utf-8")
        self.assertIn(f"MACRO {CELL_NAME}", lef)
        self.assertIn("CLASS BLOCK ;", lef)
        self.assertIn(f"FOREIGN {CELL_NAME} 0.000 0.000 ;", lef)
        self.assertIn("SYMMETRY X Y ;", lef)
        self.assertNotIn("PIN ", lef, "Passive decorative macro must have zero LEF PIN definitions")

        m_size = re.search(r"SIZE\s+([0-9.]+)\s+BY\s+([0-9.]+)\s*;", lef)
        self.assertIsNotNone(m_size, "LEF missing SIZE statement")
        w_um = float(m_size.group(1))
        h_um = float(m_size.group(2))
        w_dbu = int(round(w_um * 1000))
        h_dbu = int(round(h_um * 1000))
        self.assertEqual(w_dbu, EXPECTED_W_DBU)
        self.assertEqual(h_dbu, EXPECTED_H_DBU)
        self.assertEqual(w_dbu % SITE_W_DBU, 0, "LEF width is not an integer multiple of 0.48 um CoreSite")
        self.assertEqual(h_dbu % SITE_H_DBU, 0, "LEF height is not an integer multiple of 3.78 um CoreSite")

        obs_layers = re.findall(r"LAYER\s+([A-Za-z0-9_]+)\s*;", lef)
        self.assertEqual(
            set(obs_layers),
            {"Metal2", "Metal3"},
            f"LEF OBS must obstruct ONLY Metal2 and Metal3 (leaving Metal1 and Metal4 clear for PDN), got {obs_layers}",
        )

    def test_04_verilog_blackbox_stub(self) -> None:
        v_src = VERILOG_PATH.read_text(encoding="utf-8")
        self.assertIn("(* blackbox *)", v_src)
        self.assertRegex(v_src, rf"module\s+{CELL_NAME}\s*\(\s*\)\s*;")
        self.assertIn("endmodule", v_src)
        self.assertNotRegex(v_src, r"\b(input|output|inout)\b", "Passive artwork blackbox must have zero ports")

    def test_05_precheck_layers_grid_bounds_and_density_stdlib(self) -> None:
        pdk_root = resolve_pdk_root()
        valid_pairs = load_valid_layer_pairs(pdk_root)
        gds_bytes = GDS_PATH.read_bytes()

        errs = validate_gds_against_precheck(gds_bytes, valid_pairs)
        self.assertEqual(errs, [], f"Precheck/grid validation errors: {errs}")

        parsed = parse_gds_stream(gds_bytes)
        elems = parsed["cells"][CELL_NAME]
        present_layers = {(e["layer"], e["datatype"]) for e in elems}
        self.assertEqual(
            present_layers,
            {(10, 0), (10, 23), (30, 0), (30, 23), (189, 4)},
            f"Unexpected GDS layers present: {sorted(present_layers)}",
        )
        self.assertNotIn((126, 0), present_layers, "TopMetal1.drawing (126/0) is strictly forbidden")

        # Verify boundary & nofill boxes match (0, 0, EXPECTED_W_DBU, EXPECTED_H_DBU)
        for b_layer in ((10, 23), (30, 23), (189, 4)):
            b_elems = [e for e in elems if (e["layer"], e["datatype"]) == b_layer]
            self.assertEqual(len(b_elems), 1, f"Expected single bounding box on {b_layer}")
            xs = [p[0] for p in b_elems[0]["xy"]]
            ys = [p[1] for p in b_elems[0]["xy"]]
            self.assertEqual((min(xs), min(ys), max(xs), max(ys)), (0, 0, EXPECTED_W_DBU, EXPECTED_H_DBU))

        # Verify Metal2.drawing and Metal3.drawing inset >= 2.0 um and non-overlapping merged density in 30%..55%
        macro_area_dbu2 = EXPECTED_W_DBU * EXPECTED_H_DBU
        for lname, pair in (("Metal2.drawing", (10, 0)), ("Metal3.drawing", (30, 0))):
            m_elems = [e for e in elems if (e["layer"], e["datatype"]) == pair]
            self.assertGreater(len(m_elems), 150, f"{lname} has unexpectedly few polygons")
            total_area_dbu2 = 0
            for e in m_elems:
                self.assertEqual(e["kind"], "BOUNDARY", f"Unexpected non-polygon element {e['kind']} on {lname}")
                pts = e["xy"]
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                self.assertGreaterEqual(min(xs), 2000, f"{lname} shape within <2.0 um of left prBoundary")
                self.assertGreaterEqual(min(ys), 2000, f"{lname} shape within <2.0 um of bottom prBoundary")
                self.assertLessEqual(max(xs), EXPECTED_W_DBU - 2000, f"{lname} shape within <2.0 um of right prBoundary")
                self.assertLessEqual(max(ys), EXPECTED_H_DBU - 2000, f"{lname} shape within <2.0 um of top prBoundary")
                # Check Manhattan orthogonality on every edge
                for i in range(len(pts) - 1):
                    dx = abs(pts[i + 1][0] - pts[i][0])
                    dy = abs(pts[i + 1][1] - pts[i][1])
                    self.assertTrue(dx == 0 or dy == 0, f"Non-Manhattan edge in {lname}: {pts[i]} -> {pts[i+1]}")
                area = polygon_signed_area_dbu2(pts)
                self.assertGreaterEqual(area, 1_000_000, f"{lname} polygon area {area} dbu^2 < 1.0 um^2")
                total_area_dbu2 += area

            density_pct = 100.0 * total_area_dbu2 / macro_area_dbu2
            self.assertGreaterEqual(density_pct, 35.0, f"{lname} density {density_pct:.2f}% < 35.0%")
            self.assertLessEqual(density_pct, 55.0, f"{lname} density {density_pct:.2f}% > 55.0%")

    def test_05b_owl_and_wordmark_use_orthogonal_tracks(self) -> None:
        """Check the actual stream, including on hosts without KLayout."""
        elements = parse_gds_stream(GDS_PATH.read_bytes())["cells"][CELL_NAME]
        owl = json.loads(OWL_JSON_PATH.read_text(encoding="utf-8"))
        self.assertEqual(owl["format"], "owl-track-spans-v1")
        self.assertEqual(owl["grid_nm"], 100)
        m3_pitches = {1100: 2100, 1300: 2500, 1400: 2800, 1700: 4200, 2000: 5000}
        m3_seen_widths = set()
        word_rows = set()
        m3_field_count = 0
        m2_field_count = 0
        for e in elements:
            if (e["layer"], e["datatype"]) not in {(10, 0), (30, 0)}:
                continue
            pts = e["xy"]
            self.assertEqual(len(pts), 5)
            self.assertTrue(all(x % 100 == y % 100 == 0 for x, y in pts))
            xs, ys = zip(*pts)
            x, y = min(xs), min(ys)
            if e["layer"] == 30:
                width = max(xs) - x
                if width == 2400:
                    self.assertEqual((x - 2100) % 4200, 0)
                    m3_field_count += 1
                else:
                    self.assertIn(width, m3_pitches)
                    self.assertEqual(x % m3_pitches[width], 0)
                    m3_seen_widths.add(width)
            else:
                width = max(ys) - y
                if width == 2400:
                    self.assertEqual((y - 2500) % 4200, 0)
                    m2_field_count += 1
                    continue
                pitch = {1100: 2100, 1300: 2500}[width]
                self.assertEqual(y % pitch, 0)
                self.assertEqual(width, 1100 if y < EXPECTED_H_DBU // 2 else 1300)
                word_rows.add(width)
        self.assertEqual(word_rows, {1100, 1300})
        self.assertEqual(m3_seen_widths, set(m3_pitches.keys()))
        self.assertGreater(m3_field_count, 10)
        self.assertGreater(m2_field_count, 10)

    def test_06_negative_controls_catch_forbidden_layer_and_offgrid(self) -> None:
        valid_pairs = load_valid_layer_pairs(resolve_pdk_root())
        orig = GDS_PATH.read_bytes()

        # Mutate first LAYER record (0x0D02 + int16(10)) to TopMetal1.drawing (126/0)
        needle = struct.pack(">HBBhHBBh", 6, 0x0D, 0x02, 10, 6, 0x0E, 0x02, 0)
        self.assertIn(needle, orig)
        mutated_tm1 = orig.replace(
            needle,
            struct.pack(">HBBhHBBh", 6, 0x0D, 0x02, 126, 6, 0x0E, 0x02, 0),
            1,
        )
        errs_tm1 = validate_gds_against_precheck(mutated_tm1, valid_pairs)
        self.assertTrue(
            any("TopMetal1.drawing" in e for e in errs_tm1),
            f"Negative control failed to catch TopMetal1.drawing: {errs_tm1}",
        )

        # Mutate an XY coordinate by +1 DBU (1 nm -> off 5 nm grid)
        xy_header = struct.pack(">HBB", 44, 0x10, 0x03)
        idx = orig.find(xy_header)
        self.assertGreater(idx, 0)
        x_val = struct.unpack(">i", orig[idx + 4:idx + 8])[0]
        mutated_offgrid = orig[:idx + 4] + struct.pack(">i", x_val + 1) + orig[idx + 8:]
        errs_grid = validate_gds_against_precheck(mutated_offgrid, valid_pairs)
        self.assertTrue(
            any("Off-grid" in e for e in errs_grid),
            f"Negative control failed to catch 1 nm off-grid vertex: {errs_grid}",
        )

    def test_07_klayout_region_reproducibility_and_foundry_drc(self) -> None:
        pdk_root = resolve_pdk_root()
        kl_py = resolve_klayout_python()
        klt_bin = resolve_klt_bin()
        kl_app = resolve_klayout_app()

        if pdk_root is None or kl_py is None or klt_bin is None:
            msg = (
                f"PDK/KLayout toolchain not fully installed on this host "
                f"(pdk_root={pdk_root}, klayout_py={kl_py}, klt={klt_bin})"
            )
            if REQUIRE_PDK:
                self.fail(f"--require-pdk set: {msg}")
            self.skipTest(msg)

        with tempfile.TemporaryDirectory() as tmp:
            tmpdir = Path(tmp)

            # 7a. Byte-identical rebuild check via art/gen_cmos5l_artwork.py
            regen_dir = tmpdir / "regen"
            proc_gen = subprocess.run(
                [str(kl_py), str(GEN_SCRIPT), "--no-preview", "--outdir", str(regen_dir)],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_gen.returncode, 0, f"Generator failed: {proc_gen.stderr}")
            self.assertEqual(
                (regen_dir / "tt_2am_owl_emblem.gds").read_bytes(),
                GDS_PATH.read_bytes(),
                "Regenerated GDS is not byte-identical to committed art/tt_2am_owl_emblem.gds",
            )
            self.assertEqual(
                (regen_dir / "tt_2am_owl_emblem.lef").read_bytes(),
                LEF_PATH.read_bytes(),
                "Regenerated LEF is not byte-identical to committed art/tt_2am_owl_emblem.lef",
            )
            self.assertEqual(
                (regen_dir / "tt_2am_owl_emblem.v").read_bytes(),
                VERILOG_PATH.read_bytes(),
                "Regenerated Verilog is not byte-identical to committed art/tt_2am_owl_emblem.v",
            )

            # 7b. KLayout Region Euclidean width/space/wide-metal & 4-quadrant local density check
            region_check_code = """
import json, sys
import klayout.db as db

gds_path = sys.argv[1]
ly = db.Layout()
ly.read(gds_path)
top = ly.top_cell()
W, H = 86400, 83160
report = {}
for name, lnum in [("Metal2", 10), ("Metal3", 30)]:
    reg = db.Region(top.begin_shapes_rec(ly.layer(lnum, 0)))
    quads = []
    for qy in (0, H // 2):
        for qx in (0, W // 2):
            qb = db.Region(db.Box(qx, qy, qx + W // 2, qy + H // 2))
            quads.append(round(100.0 * (reg & qb).area() / float((W // 2) * (H // 2)), 2))
    report[name] = {
        "width_lt_1um": reg.width_check(1000).count(),
        "space_lt_1um": reg.space_check(1000).count(),
        "wide_ge_9p8um": reg.sized(-4900).count(),
        "global_density_pct": round(100.0 * reg.area() / float(W * H), 2),
        "quadrant_density_pct": quads,
    }
print(json.dumps(report))
"""
            proc_reg = subprocess.run(
                [str(kl_py), "-c", region_check_code, str(GDS_PATH)],
                capture_output=True,
                text=True,
                check=True,
            )
            reg_metrics = json.loads(proc_reg.stdout)
            for lname in ("Metal2", "Metal3"):
                m = reg_metrics[lname]
                self.assertEqual(m["width_lt_1um"], 0, f"{lname} has shapes < 1.0 um wide")
                self.assertEqual(m["space_lt_1um"], 0, f"{lname} has Euclidean spacing < 1.0 um")
                self.assertEqual(m["wide_ge_9p8um"], 0, f"{lname} has wide metal >= 9.8 um")
                self.assertTrue(35.0 <= m["global_density_pct"] <= 55.0, f"{lname} global density out of range: {m}")
                for qd in m["quadrant_density_pct"]:
                    self.assertTrue(30.0 <= qd <= 55.0, f"{lname} local quadrant density {qd}% outside 30%..55%")

            # 7c. klt drc curated engine (and klayout native engine when standalone klayout exists)
            env = dict(os.environ)
            env["PDK_ROOT"] = str(pdk_root)
            if kl_app is not None:
                env["PATH"] = f"{kl_app.parent}:{env.get('PATH', '')}"

            proc_klt = subprocess.run(
                [
                    str(klt_bin), "drc",
                    "--format", "json",
                    "--engine", "curated",
                    "--deck", "sg13cmos5l",
                    "--pdk", "ihp-sg13cmos5l",
                    "--top", CELL_NAME,
                    str(GDS_PATH),
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(
                proc_klt.returncode, 0,
                f"klt drc (curated) failed (rc={proc_klt.returncode}):\n{proc_klt.stdout}\n{proc_klt.stderr}",
            )
            klt_json = json.loads(proc_klt.stdout)
            self.assertEqual(klt_json.get("status"), "clean", f"klt drc not clean: {klt_json}")
            self.assertEqual(klt_json.get("total_violations", 0), 0)

            # 7d. Direct KLayout batch execution of ihp-sg13cmos5l.drc, density.drc, and sg13cmos5l_maximal.drc
            if kl_app is None:
                if REQUIRE_PDK:
                    self.fail("--require-pdk set but standalone KLayout binary not found")
                return

            proc_klt_native = subprocess.run(
                [
                    str(klt_bin), "drc",
                    "--format", "json",
                    "--engine", "klayout",
                    "--pdk", "ihp-sg13cmos5l",
                    "--top", CELL_NAME,
                    "--deck-var", "no_feol=false",
                    "--deck-var", "no_beol=false",
                    "--deck-var", "no_offgrid=false",
                    "--deck-var", "no_angle=false",
                    "--deck-var", "no_forbidden=false",
                    "--deck-var", "no_pin=false",
                    str(GDS_PATH),
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            # klt drc exits 0 for clean (known coverage) and 4 for 0-violation native deck runs
            # whose DSL rule execution coverage is uninstrumented ("coverage_unknown").
            self.assertIn(
                proc_klt_native.returncode, (0, 4),
                f"klt drc (klayout native) failed (rc={proc_klt_native.returncode}):\n"
                f"{proc_klt_native.stdout}\n{proc_klt_native.stderr}",
            )
            klt_native_json = json.loads(proc_klt_native.stdout)
            self.assertIn(klt_native_json.get("status"), ("clean", "coverage_unknown"))
            self.assertEqual(klt_native_json.get("violations"), [])
            self.assertEqual(klt_native_json.get("total_violations", 0), 0)

            drc_dir = pdk_root / "ihp-sg13cmos5l" / "libs.tech" / "klayout" / "tech" / "drc"

            # Main deck with feol=true, beol=true, offgrid=true, density=true
            main_rdb = tmpdir / "ihp_main.lyrdb"
            main_log = tmpdir / "ihp_main.log"
            subprocess.run(
                [
                    str(kl_app), "-b",
                    "-r", str(drc_dir / "ihp-sg13cmos5l.drc"),
                    "-rd", f"input={GDS_PATH}",
                    "-rd", f"topcell={CELL_NAME}",
                    "-rd", f"report={main_rdb}",
                    "-rd", f"log={main_log}",
                    "-rd", "feol=true",
                    "-rd", "beol=true",
                    "-rd", "offgrid=true",
                    "-rd", "density=true",
                ],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            main_viols = parse_lyrdb_violations(main_rdb)
            self.assertEqual(main_viols, {}, f"ihp-sg13cmos5l.drc reported violations: {main_viols}")

            # Density & wide-metal slit deck
            dens_rdb = tmpdir / "ihp_density.lyrdb"
            dens_log = tmpdir / "ihp_density.log"
            subprocess.run(
                [
                    str(kl_app), "-b",
                    "-r", str(drc_dir / "rule_decks" / "density.drc"),
                    "-rd", f"input={GDS_PATH}",
                    "-rd", f"topcell={CELL_NAME}",
                    "-rd", f"report={dens_rdb}",
                    "-rd", f"log={dens_log}",
                ],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            dens_viols = parse_lyrdb_violations(dens_rdb)
            # Only the 5 unused global chip layers (Activ, GatPoly, M1, M4, TM1) may appear on standalone macro run;
            # ALL Metal2 and Metal3 global, local-window, and slit rules must have 0 violations!
            m2_m3_viols = {
                k: v for k, v in dens_viols.items()
                if any(tag in k for tag in ("M2", "M3", "Slt", "LBE", "DEN.BND"))
            }
            self.assertEqual(
                m2_m3_viols, {},
                f"density.drc reported Metal2/Metal3 density or slit violations: {m2_m3_viols}",
            )

            # Maximal deck
            max_rdb = tmpdir / "ihp_maximal.lyrdb"
            subprocess.run(
                [
                    str(kl_app), "-b",
                    "-r", str(drc_dir / "rule_decks" / "sg13cmos5l_maximal.drc"),
                    "-rd", f"input={GDS_PATH}",
                    "-rd", f"topcell={CELL_NAME}",
                    "-rd", f"report={max_rdb}",
                ],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            max_viols = parse_lyrdb_violations(max_rdb)
            self.assertEqual(max_viols, {}, f"sg13cmos5l_maximal.drc reported violations: {max_viols}")


def main(argv: list[str] | None = None) -> int:
    global REQUIRE_PDK
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--require-pdk",
        action="store_true",
        help="Fail instead of skipping if PDK_ROOT / KLayout / klt are not installed",
    )
    args, remaining = ap.parse_known_args(argv)
    REQUIRE_PDK = args.require_pdk

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestCmos5lArtwork)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
