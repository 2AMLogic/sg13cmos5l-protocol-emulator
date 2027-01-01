"""Refresh the local optical previews. Pages builds use the checked-in images.

Run with the KLayout and chip-art environment described in site/home/README.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

import klayout.db as db
import numpy as np
from gf180_chip_art import optics
from gf180_chip_art.patterns import Grating, Recipe, Solid
from gf180_chip_art.process import Process
from PIL import Image
from scipy.ndimage import gaussian_filter, uniform_filter1d

HOME = Path(__file__).resolve().parent


class Grid(NamedTuple):
    """Physical dimensions and raster pitch in nanometres."""
    width: int
    height: int
    step: int


REFERENCE = Grid(288000, 264600, 300)
CREST = Grid(86400, 83160, 90)
NA = 0.016
OUTPUT = HOME / "die-art"


def raster(region, grid):
    width, height, step = grid
    areas = region.rasterize(
        db.Point(0, 0), db.Vector(step, step), width // step, height // step
    )
    return np.asarray(areas, dtype=np.float32)[::-1] / step**2


def svg(paths, grid):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {grid.width} {grid.height}">\n'
        + "".join(f'<path fill="{color}" d="{path}"/>\n' for color, path in paths)
        + "</svg>\n"
    )


def rectangle(box, grid):
    return f"M{box.left} {grid.height - box.top}h{box.width()}v{box.height()}h{-box.width()}z"


def rectangles(region, grid):
    path = []
    for polygon in region.each():
        if not polygon.is_box():
            raise ValueError("The artwork metal holds a shape that is not a rectangle")
        path.append(rectangle(polygon.bbox(), grid))
    return "".join(path)


def visible_metal(gds, groups, out, grid):
    """Reject stale generator data and derive the lens and the optical masks from one layout."""
    layout = db.Layout()
    layout.read(str(gds))
    top = layout.top_cell()
    if abs(layout.dbu - 0.001) > 1e-12 or top.bbox() != db.Box(0, 0, grid.width, grid.height):
        raise ValueError(f"The artwork must be {grid.width} x {grid.height} nm on a 1 nm grid")
    above = db.Region()
    layers = []
    masks = {}
    for name, number, color in [("Metal3", 30, "#45cecd"), ("Metal2", 10, "#f2a943")]:
        # Recursive, so metal in child cells is checked and drawn too.
        stored = db.Region(top.begin_shapes_rec(layout.layer(number, 0)))
        expected = sum(groups[name].values(), db.Region())
        if not (stored ^ expected).is_empty() or stored.area() != sum(
            r.area() for r in groups[name].values()
        ):
            raise ValueError(f"{name} in the GDS differs from the artwork generator")
        layers.append((color, rectangles(stored, grid)))
        for ink, region in groups[name].items():
            masks[name, ink] = raster(region - above, grid)
        above += stored
    masks[None, "oxide"] = raster(db.Region(top.bbox()) - above, grid)
    (out / "metal.svg").write_text(svg(reversed(layers), grid), encoding="utf-8")
    return masks


def response(stack, key, view, lines):
    """Return XYZ per visible unit area, removing chip-art's nominal duty weighting."""
    plane, ink = key
    field = optics.recipe_spectrum(Recipe.of({}), view, stack)
    if plane is None:
        return optics.spectrum_to_xyz(field)
    if plane == "Metal4":
        pattern = Solid()
    else:
        pitch, width = lines[ink]
        pattern = Grating(pitch / 1000, 90 if plane == "Metal3" else 0, width / pitch)
    duty = pattern.coverage(stack.process.layer(plane))
    total = optics.recipe_spectrum(Recipe.of({plane: pattern}), view, stack)
    return optics.spectrum_to_xyz((total - (1 - duty) * field) / duty)


def srgb_bytes(xyz, gain):
    # Vector form of chip-art's xyz_to_srgb, keeping the hue on saturation.
    rgb = np.maximum(0, xyz @ optics._M.astype(np.float32).T * gain)
    rgb /= np.maximum(1, rgb.max(-1, keepdims=True))
    srgb = np.where(rgb <= 0.0031308, 12.92 * rgb, 1.055 * rgb ** (1 / 2.4) - 0.055)
    return np.uint8(np.round(srgb * 255))


def track_art(groups, lines, gain):
    """Map each S.6 grating period to a flat band of its predicted color."""
    stack = optics.Stack(Process.load("sg13cmos5l"))
    above = db.Region()
    result = {}
    for plane, name, direction in (("Metal3", "owl", 0), ("Metal2", "wordmark", 90)):
        bands = {}
        # The generator places foreground strokes first. Paint the field first
        # so it cannot cover a foreground band where different pitches meet.
        for ink, region in reversed(groups[plane].items()):
            pitch, width = lines[ink]
            margin = (pitch - width) // 2
            for polygon in region.each():
                box = polygon.bbox()
                if not polygon.is_box() or (box.width() if plane == "Metal3" else box.height()) != width:
                    raise ValueError(f"Unexpected {plane} {ink} grating geometry")
                band = box.enlarged(margin, 0) if plane == "Metal3" else box.enlarged(0, margin)
                # Only exposed metal contributes, even for a partially hidden letter.
                fraction = (db.Region(box) - above).area() / band.area()
                bands.setdefault((ink, fraction), []).append(rectangle(band, CREST))
        colors = {}
        for tenths in range(120, 151):
            view = optics.View("oblique", tenths / 10, direction, na=NA)
            xyz = {ink: response(stack, (plane, ink), view, lines) for ink in groups[plane]}
            samples = np.array([xyz[ink] * fraction for ink, fraction in bands], dtype=np.float32)
            colors[tenths] = ["#%02x%02x%02x" % tuple(rgb) for rgb in srgb_bytes(samples, gain)]
        result[name] = {"paths": ["".join(parts) for parts in bands.values()], "colors": colors}
        above += sum(groups[plane].values(), db.Region())
    return result


def save_frame(out, name, xyz, gain):
    image = Image.fromarray(srgb_bytes(xyz, gain))
    image.save(
        out / f"{name}.webp",
        lossless=name.startswith("bright"),
        quality=91,
        method=4,
    )


def render(areas, lines, out, grid):
    stack = optics.Stack(Process.load("sg13cmos5l"))
    width, height, step = grid

    def predict(weights, view):
        xyz = np.zeros((height // step, width // step, 3), dtype=np.float32)
        for key, frac in weights.items():
            color = response(stack, key, view, lines)
            if color.max() > 1e-9:
                xyz += frac[..., None] * color.astype(np.float32)
        return xyz

    overhead = optics.View()
    direct = predict(areas, overhead)
    save_frame(out, "bright", direct, 1)
    # Only the S.5 cell has a power overlay from the reference route.
    if grid == REFERENCE:
        route = json.loads((HOME / "routing.json").read_text(encoding="utf-8"))
        rails = db.Region()
        for left, right in route["spans_nm"]:
            rails.insert(db.Box(left, 0, right, height))
        (out / "straps.svg").write_text(
            svg([("black", rectangles(rails, grid))], grid), encoding="utf-8"
        )
        cover = response(stack, ("Metal4", ""), overhead, lines).astype(np.float32)
        c = raster(rails, grid)[..., None]
        save_frame(out, "bright-covered", direct * (1 - c) + cover * c, 1)

    # Average over a local period to illustrate diffraction across a group of lines.
    averaged = {}
    for (plane, ink), v in areas.items():
        if plane is None:
            continue
        v = uniform_filter1d(
            v, round(lines[ink][0] / step), axis=1 if plane == "Metal3" else 0
        )
        if plane == "Metal2":
            v = uniform_filter1d(v, round(lines["field"][0] / step), axis=1)
        sigma = 950 if plane == "Metal3" else 640
        averaged[plane, ink] = 0.91 * gaussian_filter(
            v, sigma / step
        ) + 0.09 * gaussian_filter(v, 3800 / step)

    at_design = predict(averaged, optics.View("oblique", 13.5, 0, na=NA))
    gain = float(0.90 / np.percentile(at_design[..., 1], 99.5))
    print(f"Fixed oblique gain {gain:.3f}", flush=True)
    for name, direction in (("owl", 0), ("wordmark", 90)):
        for tenths in range(120, 151):
            view = optics.View("oblique", tenths / 10, direction, na=NA)
            save_frame(out, f"{name}-{tenths}", predict(averaged, view), gain)
    return gain


def publish(staged, digest, output, tracks=None):
    """Replace the checked-in images with a finished set.

    The digest is withdrawn first and recorded last, so the site build rejects a
    set that was only partly copied.
    """
    record = output / "layout.sha256"
    record.unlink(missing_ok=True)
    for asset in sorted(staged.iterdir()):
        shutil.copyfile(asset, output / asset.name)
    if tracks is not None:
        # The presentation data lives outside the release's pinned die-art directory.
        (output.parents[1] / "track-art.json").write_text(
            json.dumps({"layout": digest, **tracks}, separators=(",", ":")) + "\n", encoding="ascii"
        )
    record.write_text(digest + "\n", encoding="ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--art", type=Path, default=HOME.parents[1] / "art")
    parser.add_argument("--reference", action="store_true",
                        help="rebuild the larger S.5 preview using its own --art directory")
    args = parser.parse_args()
    grid = REFERENCE if args.reference else CREST
    output = OUTPUT if args.reference else OUTPUT / "s6"
    sys.path.insert(0, str(args.art.resolve()))
    import gen_cmos5l_artwork as art

    if not hasattr(art, "artwork_groups"):
        parser.error("pass --art pointing to the color owl artwork directory")
    output.mkdir(parents=True, exist_ok=True)
    owl = json.loads(art.DEFAULT_OWL_JSON.read_text(encoding="utf-8"))
    gds = args.art / f"{art.CELL_NAME}.gds"
    # Render and hash one snapshot, even if the input is replaced meanwhile.
    data = gds.read_bytes()
    with tempfile.TemporaryDirectory() as scratch:
        snapshot = Path(scratch) / gds.name
        snapshot.write_bytes(data)
        # Nothing checked in changes until every image has been rendered.
        staged = Path(scratch) / "die-art"
        staged.mkdir()
        groups = art.artwork_groups(owl)
        masks = visible_metal(snapshot, groups, staged, grid)
        gain = render(masks, art.LINES, staged, grid)
        tracks = track_art(groups, art.LINES, gain) if grid == CREST else None
        publish(staged, hashlib.sha256(data).hexdigest(), output, tracks)


if __name__ == "__main__":
    main()
