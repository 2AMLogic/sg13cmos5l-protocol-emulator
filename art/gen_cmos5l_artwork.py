#!/usr/bin/env python3
"""Deterministic IHP SG13CMOS5L silicon artwork generator (`tt_2am_owl_emblem`).

Generates the passive, precheck-clean Two AM Logic Owl + Protocol Waveform
Emblem hard macro for the IHP SG13CMOS5L open PDK:

  * `art/tt_2am_owl_emblem.gds` -- GDSII layout (`dbu = 0.001 um`, timestamps
    omitted for byte-identical rebuilds) using ONLY Tiny Tapeout CMOS5L
    precheck-allowed layers:
      - `Metal2.drawing`      (10/0)
      - `Metal2.nofill`       (10/23)
      - `Metal3.drawing`      (30/0)
      - `Metal3.nofill`       (30/23)
      - `prBoundary.boundary` (189/4)
    `TopMetal1.*`, `Via*`, `Metal1.*`, `Metal4.*`, and all FEOL layers are
    completely absent.
  * `art/tt_2am_owl_emblem.lef` -- Exact `CoreSite`-aligned (`0.48 x 3.78 um`)
    LEF abstract (`288.000 x 264.600 um` = `600 x 70` sites) with `OBS` ONLY
    on `Metal2` and `Metal3`, leaving `Metal1` standard-cell rails and
    `Metal4` vertical PDN straps 100% unobstructed.
  * `art/tt_2am_owl_emblem.v`   -- Portless Verilog blackbox declaration.
  * `art/tt_2am_owl_emblem_preview.png` -- High-resolution KLayout
    `LayoutView` render using the PDK's `sg13cmos5l.lyp` layer properties.

Licensing note:
  This generator script is Apache-2.0. The Two AM Logic owl mark encoded in
  `art/owl/owl_mark.json` and the generated owl emblem layouts derived from
  it are trademarks and copyrighted works of Two AM Logic Inc., governed by
  `art/owl/NOTICE` (NOT Apache-2.0).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import sys
import zlib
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

# CIE Lab palette matching `2AMLogic/gf180-chip-art` (`art/owl/owl.yaml`)
OWL_INKS: list[tuple[str, list[str]]] = [
    ("cyan",        ["#2ee8f3", "#5af0ff", "#288ca2"]),
    ("orange",      ["#efa242", "#ffc060", "#d07a2a"]),
    ("eyes",        ["#ff5a3c", "#ff3a28", "#e04030"]),
    ("cyan_glow",   ["#275e6c", "#203a45"]),
    ("orange_glow", ["#843e1c", "#5a3018"]),
    ("bg",          ["#1a1c23", "#25272c", "#101216"]),
]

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
    "S": [
        (0, 6.6, 6, 8), (4.6, 5.8, 6, 8), (0, 3.3, 1.4, 8),
        (0, 3.3, 6, 4.7), (4.6, 0, 6, 4.7), (0, 0, 6, 1.4), (0, 0, 1.4, 2.2),
    ],
    "5": [(0, 6.6, 6, 8), (0, 3.5, 1.4, 8), (0, 3.5, 5.2, 4.9), (3.8, 0, 5.2, 4.9), (0, 0, 5.2, 1.4)],
    "1": [(0.8, 6.6, 3.7, 8), (2.3, 0, 3.7, 8), (0.6, 0, 5.4, 1.4)],
    "3": [(0, 6.6, 6, 8), (4.6, 0, 6, 8), (1.2, 3.3, 6, 4.7), (0, 0, 6, 1.4)],
    "U": [(0, 0, 1.4, 8), (4.6, 0, 6, 8), (0, 0, 6, 1.4)],
    "R": [(0, 0, 1.4, 8), (0, 6.6, 6, 8), (4.6, 3.5, 6, 8), (0, 3.5, 6, 4.9), (3.2, 0, 4.6, 4.9)],
    "T": [(0, 6.6, 6, 8), (2.3, 0, 3.7, 8)],
    "P": [(0, 0, 1.4, 8), (0, 6.6, 6, 8), (4.6, 3.5, 6, 8), (0, 3.5, 6, 4.9)],
    "B": [(0, 0, 1.4, 8), (0, 6.6, 5.2, 8), (3.8, 3.4, 5.2, 8), (0, 3.4, 6, 4.8), (4.6, 0, 6, 4.8), (0, 0, 6, 1.4)],
    "-": [(1.0, 3.3, 5.0, 4.7)],
    " ": [],
}

# Synchronized 14-bit digital protocol waveforms representing the emulator's core target protocols:
#   * UART   : 8N1 frame for ASCII '2' (0x32 LSB-first: Idle=1,1, Start=0, 0,1,0,0,1,1,0,0, Stop=1,1,1)
#   * SPI    : Synchronized MOSI burst frame (0,1,1,0,1,0,1,1,0,1,1,0,1,0)
#   * I2C    : SDA START + address/data byte + ACK=0 + STOP transition
#   * USB    : USB-LS NRZI SYNC K-J-K-J-K-J-K-K differential bit transitions + PID
PROTOCOL_WAVEFORMS: list[tuple[str, list[int], int, str]] = [
    ("UART", [1, 1, 0, 0, 1, 0, 0, 1, 1, 0, 0, 1, 1, 1], 83200, "m3"),
    ("SPI",  [0, 1, 1, 0, 1, 0, 1, 1, 0, 1, 1, 0, 1, 0], 66400, "m2"),
    ("I2C",  [1, 0, 1, 1, 0, 1, 0, 1, 1, 0, 0, 1, 1, 1], 49600, "m3"),
    ("USB",  [1, 0, 1, 0, 1, 0, 1, 1, 0, 1, 1, 0, 1, 1], 32800, "m2"),
]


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


def decode_png_rgb(path: Path) -> tuple[int, int, list[bytearray]]:
    """Pure-stdlib 8-bit RGB PNG decoder (no Pillow dependency)."""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path}: not a PNG file")
    pos = 8
    idat = bytearray()
    w = h = 0
    while pos < len(data):
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            w, h, bd, ct, comp, filt, interlace = struct.unpack(">IIBBBBB", chunk)
            if (bd, ct, comp, filt, interlace) != (8, 2, 0, 0, 0):
                raise ValueError(f"{path}: expected non-interlaced 8-bit RGB PNG")
        elif ctype == b"IDAT":
            idat.extend(chunk)
    raw = zlib.decompress(bytes(idat))
    bpp = 3
    stride = w * bpp
    rows: list[bytearray] = []
    prev = bytearray(stride)
    idx = 0
    for _ in range(h):
        ft = raw[idx]
        cur = bytearray(raw[idx + 1:idx + 1 + stride])
        idx += 1 + stride
        if ft == 1:
            for i in range(bpp, stride):
                cur[i] = (cur[i] + cur[i - bpp]) & 0xFF
        elif ft == 2:
            for i in range(stride):
                cur[i] = (cur[i] + prev[i]) & 0xFF
        elif ft == 3:
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif ft == 4:
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[i] = (cur[i] + pr) & 0xFF
        rows.append(cur)
        prev = cur
    return w, h, rows


def _srgb_to_lab(r: int, g: int, b: int) -> tuple[float, float, float]:
    def lin(c: int) -> float:
        v = c / 255.0
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    rl, gl, bl = lin(r), lin(g), lin(b)
    x = (0.4124564 * rl + 0.3575761 * gl + 0.1804375 * bl) / 0.95047
    y = (0.2126729 * rl + 0.7151522 * gl + 0.0721750 * bl) / 1.00000
    z = (0.0193339 * rl + 0.1191920 * gl + 0.9503041 * bl) / 1.08883

    def f(t: float) -> float:
        return t ** (1.0 / 3.0) if t > 0.008856 else 7.787 * t + 16.0 / 116.0

    fx, fy, fz = f(x), f(y), f(z)
    return (116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz))


def _hex_to_lab(h: str) -> tuple[float, float, float]:
    s = h.lstrip("#")
    return _srgb_to_lab(int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


_PALETTE_LAB = [(name, [_hex_to_lab(c) for c in cols]) for name, cols in OWL_INKS]


def _classify_owl_pixel(r: int, g: int, b: int) -> tuple[str, float]:
    luma = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
    if luma < 0.13:
        return "bg", luma
    lab = _srgb_to_lab(r, g, b)
    best_name, best_d = "bg", 1e18
    for name, targets in _PALETTE_LAB:
        for t in targets:
            d = (lab[0] - t[0]) ** 2 + (lab[1] - t[1]) ** 2 + (lab[2] - t[2]) ** 2
            if d < best_d:
                best_d = d
                best_name = name
    return best_name, luma


def _clean_intervals(
    mask_bool: list[bool],
    step_dbu: int = 500,
    min_len_dbu: int = 1600,
    min_gap_dbu: int = 1200,
) -> list[list[int]]:
    runs: list[list[int]] = []
    n = len(mask_bool)
    i = 0
    while i < n:
        if mask_bool[i]:
            j = i
            while j < n and mask_bool[j]:
                j += 1
            runs.append([i * step_dbu, j * step_dbu])
            i = j
        else:
            i += 1
    if not runs:
        return []
    merged = [runs[0]]
    for s, e in runs[1:]:
        if s - merged[-1][1] < min_gap_dbu:
            merged[-1][1] = e
        else:
            merged.append([s, e])
    final: list[tuple[int, int]] = []
    for s, e in merged:
        if e - s >= min_len_dbu:
            final.append((s, e))
        elif e - s >= 1000:
            mid = ((s + e) // 2 // 100) * 100
            half = (min_len_dbu // 2 // 100) * 100
            ns = max(0, mid - half)
            final.append((ns, ns + min_len_dbu))
    if not final:
        return []
    out = [list(final[0])]
    for s, e in final[1:]:
        if s - out[-1][1] < min_gap_dbu:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [[int(s), int(e)] for s, e in out]


def extract_owl_mark_from_png(png_path: Path) -> dict:
    """Extract deterministic scanline intervals from `gf180-chip-art`'s `owl.png`."""
    sha256 = hashlib.sha256(png_path.read_bytes()).hexdigest()
    w, h, rows = decode_png_rgb(png_path)

    left_pts, right_pts = [], []
    for py in range(390, 505):
        row = rows[py]
        for px in range(300, 720):
            r, g, b = row[px * 3], row[px * 3 + 1], row[px * 3 + 2]
            if r > 225 and 70 < g < 155 and b < 110:
                if px < 505:
                    left_pts.append((px, py))
                else:
                    right_pts.append((px, py))
    lx_px = sum(p[0] for p in left_pts) / len(left_pts)
    ly_px = sum(p[1] for p in left_pts) / len(left_pts)
    rx_px = sum(p[0] for p in right_pts) / len(right_pts)
    ry_px = sum(p[1] for p in right_pts) / len(right_pts)

    x0, x1 = 118, 886
    y0, y1 = 174, 726
    width_dbu = 188000
    nx = width_dbu // 500
    row_pitch_dbu = 3200
    sheath_h_dbu = 2200
    core_h_dbu = 1700
    ny = 40
    height_dbu = ny * row_pitch_dbu

    def png_to_local(px: float, py: float) -> tuple[float, float]:
        return (
            (px - x0) / (x1 - x0) * width_dbu,
            (1.0 - (py - y0) / (y1 - y0)) * height_dbu,
        )

    leye_x, leye_y = png_to_local(lx_px, ly_px)
    reye_x, reye_y = png_to_local(rx_px, ry_px)
    eye_clear_r = 15400

    m2_s_rows, m2_c_rows, m3_s_rows, m3_c_rows = [], [], [], []
    for ry in range(ny):
        yc_local = (ry + 0.5) * row_pitch_dbu
        frac_y = 1.0 - (ry + 0.5) / ny
        py = min(h - 1, max(0, int(y0 + frac_y * (y1 - y0))))
        m2_s = [False] * nx
        m2_c = [False] * nx
        m3_s = [False] * nx
        m3_c = [False] * nx
        for cx in range(nx):
            xc_local = (cx + 0.5) * 500
            d_eye = min(
                math.hypot(xc_local - leye_x, yc_local - leye_y),
                math.hypot(xc_local - reye_x, yc_local - reye_y),
            )
            if d_eye <= eye_clear_r:
                if d_eye <= 5800:
                    m3_s[cx] = True
                    if d_eye <= 4400:
                        m2_s[cx] = True
                elif 8400 <= d_eye <= 12000:
                    m3_s[cx] = True
                continue

            px = int(x0 + (cx + 0.5) * (x1 - x0) / nx)
            r, g, b = rows[py][px * 3], rows[py][px * 3 + 1], rows[py][px * 3 + 2]
            ink, luma = _classify_owl_pixel(r, g, b)
            if ink == "cyan":
                m2_s[cx] = True
                if luma >= 0.34:
                    m3_c[cx] = True
            elif ink == "cyan_glow" and luma >= 0.16:
                if (cx // 4 + ry) % 2 == 0:
                    m2_s[cx] = True
            elif ink in ("orange", "eyes"):
                m3_s[cx] = True
                if luma >= 0.32:
                    m2_c[cx] = True
            elif ink == "orange_glow" and luma >= 0.17:
                if (cx // 4 + ry) % 2 == 0:
                    m3_s[cx] = True

        m2_s_rows.append(_clean_intervals(m2_s, 500, 1600, 1200))
        m3_s_rows.append(_clean_intervals(m3_s, 500, 1600, 1200))
        m2_c_rows.append(_clean_intervals([c and not s for c, s in zip(m2_c, m2_s)], 500, 1600, 1200))
        m3_c_rows.append(_clean_intervals([c and not s for c, s in zip(m3_c, m3_s)], 500, 1600, 1200))

    return {
        "schema_version": 1,
        "notice": "Copyright (c) 2026 Two AM Logic Inc. All rights reserved. See art/owl/NOTICE.",
        "source_repo": "2AMLogic/gf180-chip-art",
        "source_path": "art/owl/source/owl.png",
        "source_sha256": sha256,
        "width_dbu": width_dbu,
        "height_dbu": height_dbu,
        "row_pitch_dbu": row_pitch_dbu,
        "sheath_h_dbu": sheath_h_dbu,
        "core_h_dbu": core_h_dbu,
        "left_eye_dbu": [int(round(leye_x)), int(round(leye_y))],
        "right_eye_dbu": [int(round(reye_x)), int(round(reye_y))],
        "m2_sheath_rows": m2_s_rows,
        "m2_core_rows": m2_c_rows,
        "m3_sheath_rows": m3_s_rows,
        "m3_core_rows": m3_c_rows,
    }


def draw_text(
    primary_reg: db.Region,
    secondary_reg: db.Region | None,
    text: str,
    cx_dbu: int,
    y0_dbu: int,
    scale_dbu: int,
    gap_dbu: int,
    left_align: bool = False,
) -> int:
    cw = int(round(6.0 * scale_dbu))
    total_w = len(text) * cw + max(0, len(text) - 1) * gap_dbu
    x_cur = cx_dbu if left_align else (cx_dbu - total_w // 2)
    x_cur = (x_cur // 100) * 100
    for ch in text:
        strokes = GLYPH_STROKES.get(ch, [])
        ch_reg = db.Region()
        for sx0, sy0, sx1, sy1 in strokes:
            bx0 = ((x_cur + int(round(sx0 * scale_dbu))) // 100) * 100
            by0 = ((y0_dbu + int(round(sy0 * scale_dbu))) // 100) * 100
            bx1 = ((x_cur + int(round(sx1 * scale_dbu))) // 100) * 100
            by1 = ((y0_dbu + int(round(sy1 * scale_dbu))) // 100) * 100
            ch_reg.insert(db.Box(bx0, by0, bx1, by1))
        ch_reg.merge()
        primary_reg.insert(ch_reg)
        if secondary_reg is not None:
            secondary_reg.insert(ch_reg)
        x_cur += cw + gap_dbu
    return total_w


def draw_protocol_waveform(
    primary_reg: db.Region,
    shade_reg: db.Region,
    bits: list[int],
    x0: int,
    y_low: int,
    y_high: int,
    bit_w: int,
    trace_w: int,
) -> None:
    half = trace_w // 2
    for i, b in enumerate(bits):
        xs = x0 + i * bit_w
        xe = x0 + (i + 1) * bit_w
        yc = y_high if b else y_low
        primary_reg.insert(db.Box(xs - half, yc - half, xe + half, yc + half))
        if i > 0 and bits[i - 1] != b:
            primary_reg.insert(db.Box(xs - half, y_low - half, xs + half, y_high + half))
        if b == 1:
            sx_min = xs + half + 1200 if (i > 0 and bits[i - 1] == 0) else xs + 500
            sx_max = xe - half - 1200 if (i + 1 < len(bits) and bits[i + 1] == 0) else xe - 500
            sy0 = y_low - half
            sy1 = y_high - half - 1100
            bx = ((sx_min + 99) // 100) * 100
            while bx + 1900 <= sx_max:
                shade_reg.insert(db.Box(bx, sy0, bx + 1900, sy1))
                primary_reg.insert(db.Box(bx, sy0, bx + 1900, sy1))
                bx += 2900
        else:
            sx_min = xs + half + 1200 if (i > 0 and bits[i - 1] == 1) else xs + 500
            sx_max = xe - half - 1200 if (i + 1 < len(bits) and bits[i + 1] == 1) else xe - 500
            sy1 = y_high + half
            bx = ((sx_min + 99) // 100) * 100
            while bx + 1900 <= sx_max:
                shade_reg.insert(db.Box(bx, sy1 - 4200, bx + 1900, sy1))
                primary_reg.insert(db.Box(bx, sy1 - 4200, bx + 1900, sy1))
                bx += 2900


def _make_stepped_circle(cx: int, cy: int, r: int) -> db.Region:
    reg = db.Region()
    for dy in range(-r, r + 1, 1000):
        dx = (int(math.sqrt(max(0, r * r - dy * dy))) // 100) * 100
        if dx >= 1000:
            reg.insert(db.Box(cx - dx, cy + dy, cx + dx, cy + dy + 1000))
    reg.merge()
    return reg


def _insert_owl_layers(
    m2_fg: db.Region,
    m3_fg: db.Region,
    owl: dict,
    owl_x0: int,
    owl_y0: int,
) -> None:
    pitch = int(owl["row_pitch_dbu"])
    sh = int(owl["sheath_h_dbu"])
    ch = int(owl["core_h_dbu"])
    c_off = (sh - ch) // 2

    def add_rows(sheath_rows: list, core_rows: list, target_reg: db.Region) -> None:
        sheath_tmp = db.Region()
        for ry, intervals in enumerate(sheath_rows):
            by0 = owl_y0 + ry * pitch
            for sx0, sx1 in intervals:
                sheath_tmp.insert(db.Box(owl_x0 + int(sx0), by0, owl_x0 + int(sx1), by0 + sh))
        sheath_tmp.merge()
        sheath_guard = sheath_tmp.sized(1200)
        core_tmp = db.Region()
        for ry, intervals in enumerate(core_rows):
            by0 = owl_y0 + ry * pitch + c_off
            for sx0, sx1 in intervals:
                core_tmp.insert(db.Box(owl_x0 + int(sx0), by0, owl_x0 + int(sx1), by0 + ch))
        core_clean = core_tmp - sheath_guard
        for poly in core_clean.each():
            bb = poly.bbox()
            if bb.width() >= 1600 and bb.height() >= ch:
                sheath_tmp.insert(bb)
        sheath_tmp.merge()
        target_reg.insert(sheath_tmp)

    add_rows(owl["m2_sheath_rows"], owl["m2_core_rows"], m2_fg)
    add_rows(owl["m3_sheath_rows"], owl["m3_core_rows"], m3_fg)


def _add_contour_slotted_cmp(
    fg_reg: db.Region,
    keepout: db.Region,
    horizontal: bool,
    bar_thick: int = 2700,
    pitch: int = 3800,
    seg_len: int = 16000,
    seg_gap: int = 1200,
) -> db.Region:
    """1-D contour-hugging micro-slotted CMP fill bars (`<= 2.7 um` wide, `>= 1.1 um` spacing)."""
    fill_reg = db.Region()
    margin = 2600
    if horizontal:
        y = margin
        row_idx = 0
        while y + bar_thick <= HEIGHT_DBU - margin:
            row_bars = db.Region()
            x = margin + (seg_len // 2 if row_idx % 2 else 0)
            if x > margin + 2000:
                row_bars.insert(db.Box(margin, y, x - seg_gap, y + bar_thick))
            while x < WIDTH_DBU - margin:
                xe = min(WIDTH_DBU - margin, x + seg_len)
                if xe - x >= 1800:
                    row_bars.insert(db.Box(x, y, xe, y + bar_thick))
                x = xe + seg_gap
            band = db.Region(db.Box(0, y, WIDTH_DBU, y + bar_thick))
            ko_in_band = keepout & band
            if ko_in_band.is_empty():
                fill_reg.insert(row_bars)
            else:
                ko_1d = db.Region()
                for p in ko_in_band.each():
                    bb = p.bbox()
                    ko_1d.insert(db.Box((bb.left // 100) * 100, y, ((bb.right + 99) // 100) * 100, y + bar_thick))
                ko_1d.merge()
                rem = row_bars - ko_1d
                for p in rem.each():
                    bb = p.bbox()
                    if bb.width() >= 1800 and bb.height() == bar_thick:
                        fill_reg.insert(bb)
            y += pitch
            row_idx += 1
    else:
        x = margin
        col_idx = 0
        while x + bar_thick <= WIDTH_DBU - margin:
            col_bars = db.Region()
            y = margin + (seg_len // 2 if col_idx % 2 else 0)
            if y > margin + 2000:
                col_bars.insert(db.Box(x, margin, x + bar_thick, y - seg_gap))
            while y < HEIGHT_DBU - margin:
                ye = min(HEIGHT_DBU - margin, y + seg_len)
                if ye - y >= 1800:
                    col_bars.insert(db.Box(x, y, x + bar_thick, ye))
                y = ye + seg_gap
            band = db.Region(db.Box(x, 0, x + bar_thick, HEIGHT_DBU))
            ko_in_band = keepout & band
            if ko_in_band.is_empty():
                fill_reg.insert(col_bars)
            else:
                ko_1d = db.Region()
                for p in ko_in_band.each():
                    bb = p.bbox()
                    ko_1d.insert(db.Box(x, (bb.bottom // 100) * 100, x + bar_thick, ((bb.top + 99) // 100) * 100))
                ko_1d.merge()
                rem = col_bars - ko_1d
                for p in rem.each():
                    bb = p.bbox()
                    if bb.height() >= 1800 and bb.width() == bar_thick:
                        fill_reg.insert(bb)
            x += pitch
            col_idx += 1

    return (fg_reg + fill_reg).merged()


def build_artwork_regions(owl: dict) -> tuple[db.Region, db.Region]:
    m2_fg = db.Region()
    m3_fg = db.Region()
    panel_keepout = db.Region()

    def add_segmented_ring(
        reg: db.Region,
        x0: int,
        y0: int,
        x1: int,
        y1: int,
        w: int,
        seg_len: int = 26000,
        gap: int = 1600,
    ) -> None:
        x = x0
        while x < x1:
            xe = min(x1, x + seg_len)
            if xe - x >= 2000:
                reg.insert(db.Box(x, y0, xe, y0 + w))
                reg.insert(db.Box(x, y1 - w, xe, y1))
            x = xe + gap
        y = y0 + w + gap
        while y < y1 - w - gap:
            ye = min(y1 - w - gap, y + seg_len)
            if ye - y >= 2000:
                reg.insert(db.Box(x0, y, x0 + w, ye))
                reg.insert(db.Box(x1 - w, y, x1, ye))
            y = ye + gap

    # 1. Outer precision double-rail reticle border (inset >= 2.40 um from prBoundary)
    for reg in (m2_fg, m3_fg):
        add_segmented_ring(reg, 2400, 2400, WIDTH_DBU - 2400, HEIGHT_DBU - 2400, 2400)
        add_segmented_ring(reg, 6000, 6000, WIDTH_DBU - 6000, HEIGHT_DBU - 6000, 2200)

    # 2. Top Header Banner: "2AM LOGIC" + flanking wing chevrons
    hdr_tw = draw_text(m3_fg, m2_fg, "2AM LOGIC", WIDTH_DBU // 2, 237600, scale_dbu=1850, gap_dbu=3000)
    hdr_x0 = WIDTH_DBU // 2 - hdr_tw // 2 - 2200
    hdr_x1 = WIDTH_DBU // 2 + hdr_tw // 2 + 2200
    panel_keepout.insert(db.Box(hdr_x0, 236000, hdr_x1, 253800))
    for is_left, (sx0, sx1) in [(True, (10400, hdr_x0 - 1600)), (False, (hdr_x1 + 1600, WIDTH_DBU - 10400))]:
        for k, dy in enumerate([236800, 240600, 244400, 248200, 252000]):
            inset = (k * 3200) if k < 4 else 12800
            bx0 = sx0 + inset if is_left else sx0
            bx1 = sx1 if is_left else sx1 - inset
            m2_fg.insert(db.Box(bx0, dy, bx1, dy + 2600))
            m3_fg.insert(db.Box(bx0, dy, bx1, dy + 2600))
        panel_keepout.insert(db.Box(sx0 - 1200, 236000, sx1 + 1200, 255400))

    # 3. Hero Centerpiece: Two AM Logic Owl Mark (`Metal2` cyan crest + `Metal3` orange face/eyes/beak)
    owl_x0 = (WIDTH_DBU - int(owl["width_dbu"])) // 2
    owl_y0 = 102800
    _insert_owl_layers(m2_fg, m3_fg, owl, owl_x0, owl_y0)
    for ex, ey in (owl["left_eye_dbu"], owl["right_eye_dbu"]):
        panel_keepout.insert(_make_stepped_circle(owl_x0 + int(ex), owl_y0 + int(ey), 14800))

    # 4. 4-Channel Synchronized Digital Protocol Waveforms (UART / SPI / I2C / USB-LS NRZI)
    panel_keepout.insert(db.Box(10400, 31400, WIDTH_DBU - 10400, 97000))
    wf_x0 = 63500
    bit_w = 15000
    for label, bits, yb, primary_layer in PROTOCOL_WAVEFORMS:
        preg, sreg = (m3_fg, m2_fg) if primary_layer == "m3" else (m2_fg, m3_fg)
        lw = draw_text(preg, sreg, label, 12000, yb + 400, scale_dbu=1350, gap_dbu=2000, left_align=True)
        lx_end = 12000 + lw + 2200
        if lx_end + 3000 < wf_x0 - 2600:
            for ry_off in (1800, 5600, 9400):
                m2_fg.insert(db.Box(lx_end, yb + ry_off, wf_x0 - 2800, yb + ry_off + 2400))
                m3_fg.insert(db.Box(lx_end, yb + ry_off, wf_x0 - 2800, yb + ry_off + 2400))
        draw_protocol_waveform(preg, sreg, bits, wf_x0, yb + 1200, yb + 11800, bit_w, 2000)

    # 5. Bottom Footer Banner: "SG13CMOS5L" + flanking calibration bars
    ftr_tw = draw_text(m2_fg, m3_fg, "SG13CMOS5L", WIDTH_DBU // 2, 11800, scale_dbu=1550, gap_dbu=2600)
    ftr_x0 = WIDTH_DBU // 2 - ftr_tw // 2 - 2200
    ftr_x1 = WIDTH_DBU // 2 + ftr_tw // 2 + 2200
    panel_keepout.insert(db.Box(ftr_x0, 10200, ftr_x1, 25400))
    for sx0, sx1 in [(10400, ftr_x0 - 1600), (ftr_x1 + 1600, WIDTH_DBU - 10400)]:
        for dy in [11400, 15400, 19400, 23400]:
            m2_fg.insert(db.Box(sx0, dy, sx1, dy + 2600))
            m3_fg.insert(db.Box(sx0, dy, sx1, dy + 2600))
        panel_keepout.insert(db.Box(sx0 - 1200, 10200, sx1 + 1200, 26600))

    m2_fg.merge()
    m3_fg.merge()
    panel_keepout.merge()

    # 6. Contour-hugging 2.00 um dark halo + orthogonal woven CMP micro-bars
    all_fg = (m2_fg + m3_fg).merged()
    halo_both = (all_fg.sized(2000) + panel_keepout).merged()

    m2_all = _add_contour_slotted_cmp(m2_fg, halo_both, horizontal=True)
    m3_all = _add_contour_slotted_cmp(m3_fg, halo_both, horizontal=False)

    # Self-verify DRC invariants before writing any output
    for lname, reg in (("Metal2.drawing", m2_all), ("Metal3.drawing", m3_all)):
        w_err = reg.width_check(1000).count()
        s_err = reg.space_check(1000).count()
        wide_err = reg.sized(-4900).count()
        if w_err or s_err or wide_err:
            raise RuntimeError(
                f"{lname} invariant failure: width<1um={w_err}, space<1um={s_err}, width>=9.8um={wide_err}"
            )

    return m2_all, m3_all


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
        help="Path to deterministic owl scanline data (default: art/owl/owl_mark.json)",
    )
    ap.add_argument(
        "--extract-from-png",
        type=Path,
        default=None,
        help="Optional source owl.png to (re-)extract art/owl/owl_mark.json before building",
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

    if args.extract_from_png is not None:
        args.owl_json.parent.mkdir(parents=True, exist_ok=True)
        extracted = extract_owl_mark_from_png(args.extract_from_png)
        args.owl_json.write_text(json.dumps(extracted, indent=2, sort_keys=True) + "\n", encoding="utf-8")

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
