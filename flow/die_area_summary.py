#!/usr/bin/env python3
"""Reference-window comparison for `flow/run-die-area-par.sh` (issue #752).

The runner owns the klt dispatch: synthesize both tops, run `klt
place-and-route` on each to the conclusion stage, keep the responses. This
file owns the summary document, `flow/die-area-par-results.json`, and every
decision in it that has to be testable without a PDK, klt or OpenROAD
(`flow/test_die_area_summary.py`):

- the reference windows, each looked up by name in
  `flow/tt-cmos5l-reference.json` (`tile_sizes.die_area`: the DIE_AREA the
  flow of record's own tooling hardens a `tiles` value into, vendored with
  its provenance), the area of each computed as `(urx - llx) * (ury - lly)`;
- the reference core of a window: the die inset by LibreLane's margin
  multiples of the SITE dimension, the model `flow/run-sram-macro-feasibility.py`
  applies (its `core_box`, imported from it so the two cannot drift);
- what klt measured -- die area, core area and the utilization at the
  conclusion stage -- and, from those, the occupied-core estimate
  `core_area_um2 * utilization_pct_at_stage / 100`;
- the comparisons: the measured die against each named window's die area and
  the occupied-core estimate against the target window's core area, each
  labelled with its window and units.

What it deliberately does not emit (PR #689 review finding F3): the summary
no longer multiplies the template comment's order-of-magnitude tile pitch by
a tile count (`tile_area_um2`, `budget_2x2_um2`, `competition_max_8x4_um2`,
`die_area_tile_equivalents`), and no longer derives a minimum tile count from
the synthesis cell area alone (`min_tiles_at_100pct_utilization`), which a
blackbox SRAM macro contributes nothing to. `RETIRED_KEYS` names every such
field and the writer refuses to emit a document carrying one.

A die/window ratio compares two areas. The floorplan here is sized by the
requested utilization, so the die grows with that request: the ratio is a
property of this run, not a fixed-window fit, which only a fixed-die
floorplan run can establish.

Zero dependencies beyond the Python 3 standard library. Subcommand:

    write --scratch DIR --reference FILE --site NAME --site-lef FILE
          [--pdk-root DIR] --out FILE
          --design SLUG RECIPE NETLIST_PATH [--design ...]
        For each design read `par-<slug>-request.json`,
        `synthesize-<slug>-response.json` and `par-<slug>-response.json`
        from DIR and write the summary to FILE; prints FILE.

Exit codes: 0 written, 1 a missing or malformed input, 2 usage error.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from functools import cache
from pathlib import Path

FLOW = Path(__file__).resolve().parent
REFERENCE_PATH = "flow/tt-cmos5l-reference.json"
FEASIBILITY_SCRIPT = FLOW / "run-sram-macro-feasibility.py"
# spec/target-spec.md row 7, "Area <= 2x2 TT tiles" (ratified), and the
# competition's maximum allocation. Each is looked up by name; neither is
# derived from the other.
TARGET_WINDOW = "2x2"
ALLOCATION_WINDOW = "8x4"
WINDOWS = (TARGET_WINDOW, ALLOCATION_WINDOW)
WINDOW_ROLES = {
    "2x2": "target-spec row 7 budget (ratified 'Area <= 2x2 TT tiles')",
    "8x4": "competition maximum allocation",
}
REFERENCE_SOURCE = (
    "flow/tt-cmos5l-reference.json tile_sizes.die_area: the LibreLane DIE_AREA per "
    "`tiles` value that the flow of record (tt-support-tools "
    "Project.create_user_config) hardens into, vendored with repo/ref/blob-sha "
    "provenance"
)
AREA_FORMULA = "(urx - llx) * (ury - lly)"
UNITS = "um^2 / um^2"
CORE_AREA_MODEL = (
    "LibreLane insets the core from the die by MARGIN_MULT * SITE dimension "
    "(tile_sizes.librelane_margins, this repo's src/config.json); the model "
    "flow/run-sram-macro-feasibility.py applies"
)
STAGE_WORDS = {
    "floorplan": "the initialized floorplan",
    "place": "legalized detailed placement",
}
# Fields of the pre-issue-752 summary, kept here so the self-test and the
# writer itself can refuse them.
RETIRED_KEYS = frozenset(
    {
        "tile_budget",
        "tile_um",
        "tile_area_um2",
        "budget_2x2_um2",
        "competition_max_8x4_um2",
        "cell_area_vs_2x2_budget",
        "die_area_vs_2x2_budget",
        "die_area_tile_equivalents",
        "min_tiles_at_100pct_utilization",
        "tile_geometry_source",
    }
)
# Sources and denominators for the utilization figures and area ratios.
DENOMINATORS = {
    "requested_utilization_pct": (
        "target core utilization in the request (floorplan.utilization_pct), "
        "used to size the floorplan before site snapping"
    ),
    "floorplan_utilization_pct": (
        "occupied area as a percentage of klt's initialized core area, "
        "measured at the floorplan stage"
    ),
    "utilization_pct_at_stage": (
        "placed standard-cell and macro area as a percentage of klt's own "
        "core_area_um2 of that utilization-sized die, measured at the conclusion stage"
    ),
    "die_area_vs_reference_windows": (
        "klt's measured die_area_um2 over the reference DIE_AREA of the named window"
    ),
    "occupied_core_vs_reference_core": (
        "occupied_core_area_um2_estimate (core_area_um2 * utilization_pct_at_stage "
        "/ 100) over the reference CORE_AREA of the named window, after the "
        "LibreLane margins"
    ),
}


class SummaryError(Exception):
    """A missing or malformed input; the runner reports it and exits non-zero."""


def keys_of(value) -> set[str]:
    out: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            out.add(key)
            out |= keys_of(item)
    elif isinstance(value, list):
        for item in value:
            out |= keys_of(item)
    return out


def read_json(path: Path, what: str) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SummaryError(f"cannot read the {what} {path}: {exc}") from exc


def load_reference(path: Path) -> dict:
    reference = read_json(path, "tile reference")
    die_area = reference.get("tile_sizes", {}).get("die_area")
    if not isinstance(die_area, dict) or not die_area:
        raise SummaryError(f"{path}: tile_sizes.die_area is missing or empty")
    return reference


def die_area_um2(box) -> float:
    """Area of a LibreLane DIE_AREA 4-tuple (llx lly urx ury), in um^2."""
    try:
        llx, lly, urx, ury = (float(value) for value in box)
    except (TypeError, ValueError) as exc:
        raise SummaryError(f"{box!r} is not a DIE_AREA 4-tuple") from exc
    if urx < llx or ury < lly:
        raise SummaryError(f"{box!r} has its upper corner below its lower corner")
    return round((urx - llx) * (ury - lly), 4)


def site_size(lef_path: Path, site_name: str) -> tuple[float, float]:
    """(width_um, height_um) of the named SITE in a LEF."""
    try:
        text = Path(lef_path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise SummaryError(f"cannot read the LEF {lef_path}: {exc}") from exc
    name = re.escape(site_name)
    block = re.search(
        rf"^SITE\s+{name}\s*$.*?^END\s+{name}\s*$", text, re.M | re.S
    )
    if block is None:
        raise SummaryError(f"{lef_path}: declares no SITE {site_name}")
    size = re.search(r"\bSIZE\s+([0-9.]+)\s+BY\s+([0-9.]+)\s*;", block.group(0))
    if size is None:
        raise SummaryError(f"{lef_path}: SITE {site_name} has no SIZE statement")
    return float(size.group(1)), float(size.group(2))


def site_block(lef_path: Path, site_name: str, pdk_root: Path | None) -> dict:
    """The SITE as the summary reports it; the LEF is shown relative to the
    PDK root when it lies under one."""
    width, height = site_size(lef_path, site_name)
    lef = Path(lef_path)
    shown = str(lef)
    if pdk_root is not None:
        try:
            shown = str(lef.resolve().relative_to(Path(pdk_root).resolve()))
        except ValueError:
            pass
    return {"name": site_name, "width_um": width, "height_um": height, "lef": shown}


@cache
def _feasibility():
    spec = importlib.util.spec_from_file_location(
        "sram_macro_feasibility", FEASIBILITY_SCRIPT
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def reference_windows(reference: dict, site: tuple[float, float]) -> dict[str, dict]:
    """The named windows: die box, die area and the core LibreLane leaves in it."""
    boxes = reference["tile_sizes"]["die_area"]
    margins = reference.get("librelane_margins")
    if not isinstance(margins, dict):
        raise SummaryError("the tile reference carries no librelane_margins")
    try:
        core_box = _feasibility().core_box
    except (OSError, SyntaxError, AttributeError) as exc:
        raise SummaryError(f"cannot import {FEASIBILITY_SCRIPT}: {exc}") from exc
    out: dict[str, dict] = {}
    for name in WINDOWS:
        if name not in boxes:
            raise SummaryError(f"tile_sizes.die_area has no {name!r} window")
        box = [float(value) for value in boxes[name]]
        core_w, core_h = core_box(box[2] - box[0], box[3] - box[1], site, margins)
        out[name] = {
            "role": WINDOW_ROLES[name],
            "die_um": box,
            "die_area_um2": die_area_um2(box),
            "core_um": [core_w, core_h],
            "core_area_um2": round(core_w * core_h, 4),
        }
    return out


def reference_geometry(reference: dict, windows: dict, site: dict) -> dict:
    return {
        "source": REFERENCE_SOURCE,
        "units": "um; areas in um^2",
        "area_formula": AREA_FORMULA,
        "vendored": reference["tile_sizes"]["vendored"],
        "core_area_model": CORE_AREA_MODEL,
        "librelane_margins": reference["librelane_margins"],
        "site": site,
        "windows": windows,
    }


def floorplan_inputs(request: dict) -> dict:
    """What the runner asked klt for, read from the request it sent."""
    try:
        floorplan = request["floorplan"]
        return {
            "method": floorplan["method"],
            "requested_utilization_pct": floorplan["utilization_pct"],
            "aspect_ratio": floorplan["aspect_ratio"],
            "core_margin_um": floorplan["core_margin_um"],
            "site": floorplan["site"],
            "io_layers": [request["io"]["layer_h"], request["io"]["layer_v"]],
            "clock_period_ns": request["constraints"]["clock_period_ns"],
            "seed": request["seed"],
            "target_stage": request["target_stage"],
        }
    except (KeyError, TypeError) as exc:
        raise SummaryError(f"a place-and-route request is missing {exc}") from exc


def shared_floorplan(blocks: list[dict | None]) -> dict | None:
    """The one floorplan every design ran with; None when there is no design."""
    distinct = {json.dumps(b, sort_keys=True) for b in blocks if b is not None}
    if len(distinct) > 1:
        raise SummaryError(
            "designs ran with different floorplan inputs; the summary reports one: "
            + "; ".join(sorted(distinct))
        )
    return next((b for b in blocks if b is not None), None)


def design_entry(
    synth: dict, par: dict, recipe: str, netlist_path: str, windows: dict,
    *, requested_utilization_pct: float,
) -> dict:
    """One design in the summary: what klt measured, and against what."""
    try:
        die = par["die_area_um2"]
        core = par["core_area_um2"]
        utilization = par["utilization_pct"]
        stages = {stage["name"]: stage for stage in par["stages"]}
        floorplan_utilization = stages["floorplan"]["utilization_pct"]
        deck_name = par["provenance"]["deck"]["name"]
        synth_deck = synth["provenance"]["deck"]["name"]
    except (KeyError, TypeError) as exc:
        raise SummaryError(f"a klt response is missing {exc}") from exc
    occupied = core * utilization / 100.0
    return {
        "recipe": recipe,
        "hdl_toplevel": par["hdl_toplevel"],
        "synthesis": {
            "instance_count": synth["instance_count"],
            "cell_area_um2": synth["area_um2"],
            "corner": synth_deck,
            "netlist_path": netlist_path,
        },
        "place_and_route": {
            "stage_reached": par["stage_reached"],
            "die_area_um2": die,
            "core_area_um2": core,
            "utilization_pct_at_stage": utilization,
            "requested_utilization_pct": requested_utilization_pct,
            "floorplan_utilization_pct": floorplan_utilization,
            "occupied_core_area_um2_estimate": round(occupied, 2),
            "engine_version": par["engine_version"],
            "deck_name": deck_name,
        },
        "die_area_vs_reference_windows": [
            {
                "window": name,
                "role": windows[name]["role"],
                "units": UNITS,
                "measured_die_area_um2": die,
                "window_die_area_um2": windows[name]["die_area_um2"],
                "ratio": round(die / windows[name]["die_area_um2"], 4),
                "percent": round(100.0 * die / windows[name]["die_area_um2"], 2),
            }
            for name in WINDOWS
        ],
        "occupied_core_vs_reference_core": {
            "window": TARGET_WINDOW,
            "role": windows[TARGET_WINDOW]["role"],
            "units": UNITS,
            "occupied_core_area_um2_estimate": round(occupied, 2),
            "window_core_area_um2": windows[TARGET_WINDOW]["core_area_um2"],
            "ratio": round(occupied / windows[TARGET_WINDOW]["core_area_um2"], 4),
            "percent": round(100.0 * occupied / windows[TARGET_WINDOW]["core_area_um2"], 2),
        },
    }


def scope_statement(stage: str | None) -> str:
    if stage is None:
        return "No design has a place-and-route response; nothing is concluded."
    where = STAGE_WORDS.get(stage, f"stage {stage!r}")
    return (
        f"The die, core and occupied-core estimate are reported at {where} (the "
        "requested target stage) over a utilization-sized floorplan: no CTS, routing, "
        "PDN, tap cells or fill. A die/window ratio compares two areas; it is not a "
        "fixed-window fit, which only a fixed-die floorplan run can establish."
    )


def build_document(entries: list[dict], floorplan: dict | None, geometry: dict) -> dict:
    stage = floorplan["target_stage"] if floorplan else None
    document = {
        "experiment": "die-area-baseline",
        "flow": "klt synthesize + klt place-and-route (OpenROAD, iteration flow of DR 0002)",
        "scope": {"conclusion_stage": stage, "statement": scope_statement(stage)},
        "reference_geometry": geometry,
        "floorplan_inputs": floorplan,
        "denominators": DENOMINATORS,
        "designs": entries,
    }
    retired = RETIRED_KEYS & keys_of(document)
    if retired:
        raise SummaryError(f"retired fields in the summary: {sorted(retired)}")
    return document


def write_summary(
    scratch: Path,
    designs: list[tuple[str, str, str]],
    reference_path: Path,
    site_name: str,
    site_lef: Path,
    pdk_root: Path | None,
    out_path: Path,
) -> dict:
    """Build and write the summary from the runner's scratch directory.

    `designs` holds (slug, recipe, netlist_path) per design whose
    place-and-route run succeeded.
    """
    scratch = Path(scratch)
    reference = load_reference(reference_path)
    site = site_block(site_lef, site_name, pdk_root)
    windows = reference_windows(reference, (site["width_um"], site["height_um"]))
    blocks: list[dict | None] = []
    entries: list[dict] = []
    for slug, recipe, netlist_path in designs:
        request = read_json(scratch / f"par-{slug}-request.json", "place-and-route request")
        synth = read_json(scratch / f"synthesize-{slug}-response.json", "synthesize response")
        par = read_json(scratch / f"par-{slug}-response.json", "place-and-route response")
        floorplan = floorplan_inputs(request)
        blocks.append(floorplan)
        if request["floorplan"]["site"] != site_name:
            raise SummaryError(
                f"{slug}: ran with SITE {request['floorplan']['site']!r}, not {site_name!r}"
            )
        entries.append(design_entry(
            synth, par, recipe, netlist_path, windows,
            requested_utilization_pct=floorplan["requested_utilization_pct"],
        ))
    document = build_document(
        entries, shared_floorplan(blocks), reference_geometry(reference, windows, site)
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="die_area_summary.py", description=__doc__.splitlines()[0]
    )
    sub = parser.add_subparsers(dest="command", required=True)
    write = sub.add_parser("write", help="write the die-area summary document")
    write.add_argument("--scratch", type=Path, required=True)
    write.add_argument("--reference", type=Path, default=Path(REFERENCE_PATH))
    write.add_argument("--site", required=True)
    write.add_argument("--site-lef", type=Path, required=True)
    write.add_argument("--pdk-root", type=Path, default=None)
    write.add_argument("--out", type=Path, required=True)
    write.add_argument(
        "--design",
        nargs=3,
        action="append",
        default=[],
        metavar=("SLUG", "RECIPE", "NETLIST_PATH"),
    )
    args = parser.parse_args(argv)
    try:
        write_summary(
            args.scratch,
            args.design,
            args.reference,
            args.site,
            args.site_lef,
            args.pdk_root,
            args.out,
        )
    except SummaryError as exc:
        print(f"die_area_summary: {exc}", file=sys.stderr)
        return 1
    print(args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
