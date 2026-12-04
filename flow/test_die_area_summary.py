#!/usr/bin/env python3
"""Self-test for flow/die_area_summary.py, the JSON writer behind
flow/run-die-area-par.sh (issue #752), without a PDK, klt or OpenROAD.

The fixtures are the committed evidence of the run the correction is about:
verification/records/die-area-baseline/artifacts/20261120-021531-bbbae57/
holds both raw `klt place-and-route` responses and the summary the
pre-correction runner derived from them with the template comment's
~167 x 108 um tile pitch (2.24x the 2x2 "budget" of 72,144 um^2). The same
responses read through the revised comparison must give the flow of record's
windows: 131,620.2048 um^2 (2x2) and 1,225,257.0624 um^2 (8x4), so the
161,592 um^2 full-top die is 1.2277x and 13.19 % of them and the 84,204.4 um^2
program-memory die 0.6398x and 6.87 %.

Layers:

1. The writer directly: window lookup and rectangle area, the reference
   core (cross-checked against the committed macro-feasibility record's own
   artifact, which derived it from the same vendored table), the SITE size
   read from a LEF, per-design entries, the whole document, and every way a
   misnamed or missing input must fail.
2. The retired arithmetic: no pitch-derived tile count and no synthesis-only
   minimum-tile claim may appear in a document, and the runner may no longer
   carry the pitch-derived identifiers.
3. The real `flow/run-die-area-par.sh`, copied into a temporary repo root
   with a fake `klt` (on $PATH) that answers `pdk find`, writes a netlist for
   `synthesize`, and serves the archived P&R response for each top, plus a
   fake `openroad` and a one-SITE LEF. Checked: the summary the runner
   writes carries both designs with the reference-window comparison, the
   measured die/core/utilization figures are the archived ones, the request
   sent to klt keeps its shape, and a failed `place-and-route` drops only its
   own design while the runner exits 1.

Zero dependencies beyond the Python 3 standard library.

Usage:
    python3 flow/test_die_area_summary.py
Exit codes: 0 all cases pass, 1 otherwise.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

FLOW = Path(__file__).resolve().parent
REPO = FLOW.parent
sys.path.insert(0, str(FLOW))

import die_area_summary as das  # noqa: E402

ARCHIVE = (
    REPO
    / "verification/records/die-area-baseline/artifacts/20261120-021531-bbbae57"
)
FEASIBILITY = (
    REPO
    / "verification/records/program-memory-macro-feasibility/artifacts"
    / "20261011-114709-e5a0bae/sram-macro-feasibility-results.json"
)
TOP = "tt_um_2amlogic_protocol_emulator"
PMEM = "protocol_program_memory"
SITE = (0.48, 3.78)
DIE_2X2 = 131620.2048
DIE_8X4 = 1225257.0624
CORE_2X2 = 126685.0368
CORE_8X4 = 1208172.672
RETIRED_KEYS = (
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
)
RETIRED_RUNNER_TOKENS = (
    "TILE_W_UM",
    "TILE_H_UM",
    "TILE_AREA",
    "tile_budget",
    "min_tiles_at_100pct",
    "die_area_tile_equivalents",
    "budget_2x2_um2",
    "competition_max_8x4_um2",
    "tile_geometry_source",
)
LEF = textwrap.dedent(
    """\
    VERSION 5.8 ;
    BUSBITCHARS "[]" ;
    DIVIDERCHAR "/" ;
    UNITS
      DATABASE MICRONS 1000 ;
    END UNITS
    SITE  CoreSite
      CLASS       CORE ;
      SYMMETRY    Y ;
      SIZE        0.48 BY 3.78 ;
    END  CoreSite
    MACRO sg13cmos5l_inv_1
      CLASS      CORE ;
      ORIGIN     0.000 0.000 ;
      SIZE       0.48 BY 3.78 ;
    END sg13cmos5l_inv_1
    END LIBRARY
    """
)
STDCELL_LEF = "ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lef/sg13cmos5l_stdcell.lef"


def slug(top: str) -> str:
    return top.replace("_", "-")


def par_response(top: str) -> dict:
    return json.loads((ARCHIVE / f"par-{slug(top)}-response.json").read_text())


def expected_par_fields(raw: dict, req: dict) -> dict:
    stages = {stage["name"]: stage for stage in raw["stages"]}
    return {
        "stage_reached": raw["stage_reached"],
        "die_area_um2": raw["die_area_um2"],
        "core_area_um2": raw["core_area_um2"],
        "requested_utilization_pct": req["floorplan"]["utilization_pct"],
        "floorplan_utilization_pct": stages["floorplan"]["utilization_pct"],
        "utilization_pct_at_stage": stages[raw["stage_reached"]]["utilization_pct"],
        "engine_version": raw["engine_version"],
        "deck_name": raw["provenance"]["deck"]["name"],
    }


def archived_summary() -> dict:
    return json.loads((ARCHIVE / "die-area-par-results.json").read_text())


def archived_design(top: str) -> dict:
    return next(d for d in archived_summary()["designs"] if d["hdl_toplevel"] == top)


def synth_stub(top: str) -> dict:
    """The synthesis fields of the archived summary in klt's response shape
    (the synthesize responses themselves were not frozen with the record)."""
    synthesis = archived_design(top)["synthesis"]
    return {
        "instance_count": synthesis["instance_count"],
        "area_um2": synthesis["cell_area_um2"],
        "provenance": {"deck": {"name": synthesis["corner"]}},
    }


def request(top: str) -> dict:
    return {
        "hdl_toplevel": top,
        "floorplan": {
            "method": "utilization",
            "utilization_pct": 40,
            "aspect_ratio": 1.0,
            "core_margin_um": 2.0,
            "site": "CoreSite",
        },
        "io": {"layer_h": "Metal3", "layer_v": "Metal2"},
        "constraints": {"clock_port": "clk", "clock_period_ns": 20.0},
        "seed": 1,
        "target_stage": "place",
    }


def keys_of(value) -> set:
    out = set()
    if isinstance(value, dict):
        for key, item in value.items():
            out.add(key)
            out |= keys_of(item)
    elif isinstance(value, list):
        for item in value:
            out |= keys_of(item)
    return out


def window_ratio(entry: dict, window: str) -> dict:
    return {c["window"]: c for c in entry["die_area_vs_reference_windows"]}[window]


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.reference = das.load_reference(REPO / das.REFERENCE_PATH)
        self.windows = das.reference_windows(self.reference, SITE)

    def test_window_area_is_the_rectangle_area(self):
        boxes = self.reference["tile_sizes"]["die_area"]
        self.assertEqual(das.die_area_um2(boxes["2x2"]), DIE_2X2)
        self.assertEqual(das.die_area_um2(boxes["8x4"]), DIE_8X4)
        self.assertEqual(das.die_area_um2(boxes["2x2"]), (419.52 - 0.0) * (313.74 - 0.0))

    def test_window_area_ignores_the_rectangle_origin(self):
        shifted = [10.0, 20.0, 10.0 + 419.52, 20.0 + 313.74]
        self.assertEqual(das.die_area_um2(shifted), DIE_2X2)

    def test_each_named_window_is_looked_up_independently(self):
        self.assertEqual(sorted(self.windows), ["2x2", "8x4"])
        self.assertEqual(self.windows["2x2"]["die_area_um2"], DIE_2X2)
        self.assertEqual(self.windows["8x4"]["die_area_um2"], DIE_8X4)
        self.assertEqual(self.windows["2x2"]["die_um"], [0.0, 0.0, 419.52, 313.74])
        self.assertEqual(self.windows["8x4"]["die_um"], [0.0, 0.0, 1724.16, 710.64])
        self.assertEqual(self.windows["2x2"]["core_um"], [413.76, 306.18])
        self.assertEqual(self.windows["8x4"]["core_um"], [1718.4, 703.08])

    def test_windows_carry_their_roles(self):
        self.assertEqual(sorted(das.WINDOW_ROLES), ["2x2", "8x4"])
        self.assertEqual(das.TARGET_WINDOW, "2x2")
        self.assertEqual(das.ALLOCATION_WINDOW, "8x4")
        for window, block in self.windows.items():
            self.assertEqual(block["role"], das.WINDOW_ROLES[window])
        self.assertIn("row 7", self.windows["2x2"]["role"])
        self.assertIn("competition", self.windows["8x4"]["role"])

    def test_reference_core_matches_the_feasibility_record(self):
        recorded = json.loads(FEASIBILITY.read_text())["tile_budget"]["per_tiles"]
        for window in ("2x2", "8x4"):
            self.assertEqual(
                self.windows[window]["core_area_um2"], recorded[window]["core_area_um2"]
            )
            self.assertEqual(self.windows[window]["core_um"], recorded[window]["core_um"])
            self.assertEqual(
                self.windows[window]["die_area_um2"], recorded[window]["die_area_um2"]
            )
        self.assertEqual(self.windows["2x2"]["core_area_um2"], CORE_2X2)
        self.assertEqual(self.windows["8x4"]["core_area_um2"], CORE_8X4)

    def test_a_missing_named_window_is_an_error(self):
        del self.reference["tile_sizes"]["die_area"]["8x4"]
        with self.assertRaisesRegex(das.SummaryError, "8x4"):
            das.reference_windows(self.reference, SITE)

    def test_geometry_block_identifies_the_source(self):
        site_block = {
            "name": "CoreSite",
            "width_um": SITE[0],
            "height_um": SITE[1],
            "lef": STDCELL_LEF,
        }
        geometry = das.reference_geometry(self.reference, self.windows, site_block)
        vendored = self.reference["tile_sizes"]["vendored"]
        self.assertEqual(geometry["vendored"], vendored)
        for key in ("repo", "ref", "ref_commit", "path", "blob_sha", "retrieved"):
            self.assertEqual(geometry["vendored"][key], vendored[key])
        self.assertEqual(geometry["source"], das.REFERENCE_SOURCE)
        self.assertIn("tt-cmos5l-reference.json", geometry["source"])
        self.assertEqual(geometry["area_formula"], "(urx - llx) * (ury - lly)")
        self.assertIn("um^2", geometry["units"])
        self.assertEqual(geometry["site"], site_block)
        self.assertEqual(geometry["windows"], self.windows)


class SiteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.lef = self.tmp / "stdcell.lef"
        self.lef.write_text(LEF)

    def test_site_size_is_read_from_the_named_site(self):
        self.assertEqual(das.site_size(self.lef, "CoreSite"), SITE)

    def test_an_undeclared_site_is_an_error(self):
        with self.assertRaisesRegex(das.SummaryError, "NoSite"):
            das.site_size(self.lef, "NoSite")

    def test_a_sizeless_site_is_an_error(self):
        # drop the first SIZE line, which is the SITE's (the MACRO's follows)
        self.lef.write_text(re.sub(r"^.*\bSIZE\b.*\n", "", LEF, count=1, flags=re.M))
        with self.assertRaisesRegex(das.SummaryError, "CoreSite"):
            das.site_size(self.lef, "CoreSite")

    def test_site_block_reports_the_lef_relative_to_the_pdk(self):
        pdk = self.tmp / "pdk"
        lef = pdk / STDCELL_LEF
        lef.parent.mkdir(parents=True)
        shutil.copyfile(self.lef, lef)
        block = das.site_block(lef, "CoreSite", pdk)
        self.assertEqual(
            block,
            {"name": "CoreSite", "width_um": 0.48, "height_um": 3.78, "lef": STDCELL_LEF},
        )

    def test_site_block_keeps_an_unrelated_lef_path_as_given(self):
        block = das.site_block(self.lef, "CoreSite", self.tmp / "elsewhere")
        self.assertEqual(block["lef"], str(self.lef))


class DesignEntryTests(unittest.TestCase):
    def setUp(self):
        self.windows = das.reference_windows(das.load_reference(REPO / das.REFERENCE_PATH), SITE)

    def entry(self, top: str, par: dict | None = None) -> dict:
        netlist = archived_design(top)["synthesis"]["netlist_path"]
        if par is None:
            par = par_response(top)
        return das.design_entry(
            synth_stub(top), par, "flow/r.json", netlist, self.windows,
            requested_utilization_pct=request(top)["floorplan"]["utilization_pct"],
        )

    def test_full_top_die_against_both_windows(self):
        entry = self.entry(TOP)
        self.assertEqual(window_ratio(entry, "2x2")["ratio"], 1.2277)
        self.assertEqual(window_ratio(entry, "2x2")["percent"], 122.77)
        self.assertEqual(window_ratio(entry, "8x4")["ratio"], 0.1319)
        self.assertEqual(window_ratio(entry, "8x4")["percent"], 13.19)
        self.assertEqual(window_ratio(entry, "2x2")["window_die_area_um2"], DIE_2X2)
        self.assertEqual(window_ratio(entry, "8x4")["window_die_area_um2"], DIE_8X4)

    def test_program_memory_die_against_both_windows(self):
        entry = self.entry(PMEM)
        self.assertEqual(window_ratio(entry, "2x2")["ratio"], 0.6398)
        self.assertEqual(window_ratio(entry, "2x2")["percent"], 63.98)
        self.assertEqual(window_ratio(entry, "8x4")["ratio"], 0.0687)
        self.assertEqual(window_ratio(entry, "8x4")["percent"], 6.87)

    def test_every_comparison_is_labelled_with_window_and_units(self):
        for top in (TOP, PMEM):
            entry = self.entry(top)
            self.assertEqual(
                [c["window"] for c in entry["die_area_vs_reference_windows"]], ["2x2", "8x4"]
            )
            for comparison in entry["die_area_vs_reference_windows"]:
                self.assertEqual(comparison["units"], "um^2 / um^2")
                self.assertEqual(comparison["role"], das.WINDOW_ROLES[comparison["window"]])
                self.assertEqual(
                    comparison["measured_die_area_um2"], par_response(top)["die_area_um2"]
                )
            occupied = entry["occupied_core_vs_reference_core"]
            self.assertEqual(occupied["window"], "2x2")
            self.assertEqual(occupied["units"], "um^2 / um^2")
            self.assertEqual(occupied["role"], das.WINDOW_ROLES["2x2"])

    def test_measured_figures_are_klt_s_unchanged(self):
        for top in (TOP, PMEM):
            entry = self.entry(top)
            archived = archived_design(top)
            for key, value in expected_par_fields(par_response(top), request(top)).items():
                self.assertEqual(entry["place_and_route"][key], value, (top, key))
            self.assertEqual(entry["synthesis"], archived["synthesis"])
            self.assertEqual(entry["hdl_toplevel"], top)
            self.assertEqual(entry["recipe"], "flow/r.json")

    def test_occupied_core_is_core_times_placed_utilization(self):
        full = self.entry(TOP)["place_and_route"]
        pmem = self.entry(PMEM)["place_and_route"]
        self.assertEqual(full["occupied_core_area_um2_estimate"], round(156242 * 41.8306 / 100, 2))
        self.assertEqual(round(full["occupied_core_area_um2_estimate"]), 65357)
        self.assertEqual(pmem["occupied_core_area_um2_estimate"], round(80967.6 * 40.6771 / 100, 2))

    def test_occupied_core_against_the_reference_core(self):
        full = self.entry(TOP)["occupied_core_vs_reference_core"]
        self.assertEqual(full["window_core_area_um2"], CORE_2X2)
        self.assertEqual(full["occupied_core_area_um2_estimate"], round(156242 * 41.8306 / 100, 2))
        self.assertEqual(full["ratio"], 0.5159)
        self.assertEqual(full["percent"], 51.59)

    def test_conclusion_stays_at_the_legalized_placement_stage(self):
        for top in (TOP, PMEM):
            entry = self.entry(top)
            self.assertEqual(entry["place_and_route"]["stage_reached"], "place")
            self.assertEqual(entry["place_and_route"]["occupied_core_area_um2_estimate"] > entry["place_and_route"]["core_area_um2"], False)
            for verdict in ("fit", "fits", "fits_fixed_window", "verdict", "pass", "budget_met"):
                self.assertNotIn(verdict, keys_of(entry), verdict)

    def test_retired_arithmetic_is_absent(self):
        archived = archived_summary()
        self.assertEqual(archived["designs"][1]["tile_budget"]["die_area_vs_2x2_budget"], 2.2399)
        self.assertIn("tile_geometry_source", archived)
        for top in (TOP, PMEM):
            text = json.dumps(self.entry(top))
            self.assertFalse(set(RETIRED_KEYS) & keys_of(self.entry(top)))
            self.assertNotIn("72144", text)
            self.assertNotIn("577152", text)

    def test_a_missing_response_field_is_an_error(self):
        par = par_response(TOP)
        del par["utilization_pct"]
        with self.assertRaisesRegex(das.SummaryError, "utilization_pct"):
            self.entry(TOP, par)

    def test_floorplan_measurement_is_selected_by_stage_name(self):
        par = par_response(TOP)
        par["stages"].reverse()
        expected = expected_par_fields(par, request(TOP))
        result = self.entry(TOP, par)["place_and_route"]
        self.assertEqual(result["floorplan_utilization_pct"], expected["floorplan_utilization_pct"])
        par["stages"] = [s for s in par["stages"] if s["name"] != "floorplan"]
        with self.assertRaisesRegex(das.SummaryError, "floorplan"):
            self.entry(TOP, par)


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.reference = das.load_reference(REPO / das.REFERENCE_PATH)
        self.windows = das.reference_windows(self.reference, SITE)
        self.site_block = {
            "name": "CoreSite",
            "width_um": SITE[0],
            "height_um": SITE[1],
            "lef": STDCELL_LEF,
        }
        self.geometry = das.reference_geometry(self.reference, self.windows, self.site_block)
        self.entries = [
            das.design_entry(
                synth_stub(top),
                par_response(top),
                "flow/synthesize.json",
                archived_design(top)["synthesis"]["netlist_path"],
                self.windows,
                requested_utilization_pct=request(top)["floorplan"]["utilization_pct"],
            )
            for top in (PMEM, TOP)
        ]

    def document(self, floorplan=None) -> dict:
        if floorplan is None:
            floorplan = das.floorplan_inputs(request(TOP))
        return das.build_document(self.entries, floorplan, self.geometry)

    def test_floorplan_inputs_come_from_the_request(self):
        block = das.floorplan_inputs(request(TOP))
        self.assertEqual(
            block,
            {
                "method": "utilization",
                "requested_utilization_pct": 40,
                "aspect_ratio": 1.0,
                "core_margin_um": 2.0,
                "site": "CoreSite",
                "io_layers": ["Metal3", "Metal2"],
                "clock_period_ns": 20.0,
                "seed": 1,
                "target_stage": "place",
            },
        )
        self.assertEqual(block, archived_summary()["floorplan_inputs"])

    def test_document_shape(self):
        doc = self.document()
        self.assertEqual(doc["experiment"], "die-area-baseline")
        self.assertEqual(doc["designs"], self.entries)
        self.assertEqual(doc["reference_geometry"], self.geometry)
        self.assertEqual(doc["floorplan_inputs"], das.floorplan_inputs(request(TOP)))
        self.assertEqual(doc["scope"]["conclusion_stage"], "place")
        self.assertIn("legalized detailed placement", doc["scope"]["statement"])
        self.assertIn("not a fixed-window fit", doc["scope"]["statement"])

    def test_denominators_are_told_apart(self):
        denominators = self.document()["denominators"]
        self.assertEqual(
            sorted(denominators),
            sorted(
                [
                    "requested_utilization_pct",
                    "floorplan_utilization_pct",
                    "utilization_pct_at_stage",
                    "die_area_vs_reference_windows",
                    "occupied_core_vs_reference_core",
                ]
            ),
        )
        for text in denominators.values():
            self.assertTrue(text.strip())
        self.assertIn("DIE_AREA", denominators["die_area_vs_reference_windows"])
        self.assertIn("CORE_AREA", denominators["occupied_core_vs_reference_core"])
        self.assertIn("klt", denominators["utilization_pct_at_stage"])
        self.assertIn("request", denominators["requested_utilization_pct"])

    def test_no_retired_key_anywhere(self):
        doc = self.document()
        self.assertEqual(set(das.RETIRED_KEYS), set(RETIRED_KEYS))
        self.assertFalse(set(RETIRED_KEYS) & keys_of(doc), set(RETIRED_KEYS) & keys_of(doc))

    def test_conclusion_stage_is_the_requested_target_stage(self):
        req = request(TOP)
        req["target_stage"] = "floorplan"
        doc = self.document(das.floorplan_inputs(req))
        self.assertEqual(doc["scope"]["conclusion_stage"], "floorplan")

    def test_an_empty_design_list_still_writes_a_document(self):
        doc = das.build_document([], None, self.geometry)
        self.assertEqual(doc["designs"], [])
        self.assertIsNone(doc["floorplan_inputs"])

    def test_designs_must_share_one_floorplan(self):
        same = das.shared_floorplan([das.floorplan_inputs(request(TOP)), das.floorplan_inputs(request(PMEM))])
        self.assertEqual(same, das.floorplan_inputs(request(TOP)))
        self.assertIsNone(das.shared_floorplan([]))
        other = request(TOP)
        other["floorplan"]["utilization_pct"] = 45
        with self.assertRaisesRegex(das.SummaryError, "floorplan"):
            das.shared_floorplan([das.floorplan_inputs(request(TOP)), das.floorplan_inputs(other)])


class RunnerSourceTests(unittest.TestCase):
    def setUp(self):
        self.runner = (FLOW / "run-die-area-par.sh").read_text()
        self.writer = (FLOW / "die_area_summary.py").read_text()

    def test_runner_delegates_the_summary_to_the_writer(self):
        self.assertTrue('"${FLOW_DIR}/die_area_summary.py" write' in self.runner)

    def test_runner_carries_no_pitch_derived_identifiers(self):
        for token in RETIRED_RUNNER_TOKENS:
            self.assertFalse(token in self.runner, token)

    def test_the_reference_is_parsed_by_the_writer_only(self):
        # the runner names the file to hand it over; it never reads it itself
        code = "\n".join(
            line for line in self.runner.splitlines() if not line.lstrip().startswith("#")
        )
        for token in ("tile_sizes", "librelane_margins", "vendored", "json.load("):
            self.assertFalse(token in code, token)
        self.assertIn('--reference "$REFERENCE_JSON"', code)
        self.assertIn("--site-lef", code)
        self.assertIn('"flow/tt-cmos5l-reference.json"', self.writer)
        self.assertIn("tile_sizes", self.writer)


class RunnerTests(unittest.TestCase):
    """The real runner end to end over a fake klt, a fake openroad and a
    one-SITE LEF; the P&R responses are the archived ones."""

    FAKE_KLT = textwrap.dedent(
        '''\
        #!/usr/bin/env python3
        import json
        import os
        import shutil
        import sys
        from pathlib import Path

        args = sys.argv[1:]
        root = Path(os.environ["FAKE_REPO_ROOT"])
        archive = Path(os.environ["FAKE_ARCHIVE"])
        if args[:2] == ["pdk", "find"]:
            print(json.dumps({"root": os.environ["FAKE_PDK_ROOT"]}))
            sys.exit(0)
        if args[0] == "synthesize":
            recipe = json.loads(Path(args[1]).read_text())
            top = recipe["hdl_toplevel"]
            summary = json.loads((archive / "die-area-par-results.json").read_text())
            design = next(d for d in summary["designs"] if d["hdl_toplevel"] == top)
            out_dir = root / "flow/.klt/synthesize/run-fake"
            out_dir.mkdir(parents=True, exist_ok=True)
            netlist = out_dir / (top + "_synth.v")
            netlist.write_text("module " + top + "(); endmodule\\n")
            print(json.dumps({
                "schema_version": 1,
                "netlist_path": {"path": str(netlist.relative_to(root)), "scope": "repo"},
                "instance_count": design["synthesis"]["instance_count"],
                "area_um2": design["synthesis"]["cell_area_um2"],
                "provenance": {"deck": {"name": design["synthesis"]["corner"]}},
            }))
            sys.exit(0)
        if args[0] == "place-and-route":
            request = json.loads(Path(args[1]).read_text())
            top = request["hdl_toplevel"]
            if top == os.environ.get("FAKE_FAIL_TOP"):
                sys.stderr.write("fake klt: place-and-route failed for " + top + "\\n")
                sys.exit(4)
            shutil.copyfile(archive / ("par-" + top.replace("_", "-") + "-response.json"), "/dev/stdout")
            sys.exit(0)
        sys.stderr.write("fake klt: unexpected argv " + repr(args) + "\\n")
        sys.exit(2)
        '''
    )

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.write_executable(self.bin / "klt", self.FAKE_KLT)
        self.write_executable(self.bin / "openroad", "#!/bin/sh\nexit 0\n")
        self.pdk = self.root / "pdk"
        lef = self.pdk / STDCELL_LEF
        lef.parent.mkdir(parents=True)
        lef.write_text(LEF)
        (self.root / "flow").mkdir()
        for name in (
            "run-die-area-par.sh",
            "_klt.sh",
            "die_area_summary.py",
            "run-sram-macro-feasibility.py",
            "tt-cmos5l-reference.json",
            "synthesize-program-memory.json",
            "synthesize-protocol-emulator.json",
        ):
            shutil.copy2(FLOW / name, self.root / "flow" / name)

    @staticmethod
    def write_executable(path: Path, text: str) -> None:
        path.write_text(text)
        path.chmod(path.stat().st_mode | stat.S_IXOTH | stat.S_IXGRP | stat.S_IXUSR)

    def run_runner(self, fail_top: str | None = None) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["PATH"] = str(self.bin) + os.pathsep + env.get("PATH", os.defpath)
        env.pop("KLT_BIN", None)
        env.pop("PDK_ROOT", None)
        env["FAKE_REPO_ROOT"] = str(self.root)
        env["FAKE_ARCHIVE"] = str(ARCHIVE)
        env["FAKE_PDK_ROOT"] = str(self.pdk)
        if fail_top:
            env["FAKE_FAIL_TOP"] = fail_top
        return subprocess.run(
            ["bash", "flow/run-die-area-par.sh"],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            timeout=900,
        )

    def summary(self) -> dict:
        return json.loads((self.root / "flow/die-area-par-results.json").read_text())

    def run_ok(self) -> dict:
        proc = self.run_runner()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return self.summary()

    def test_both_designs_summarized_against_the_reference_windows(self):
        doc = self.run_ok()
        self.assertEqual([d["hdl_toplevel"] for d in doc["designs"]], [PMEM, TOP])
        windows = doc["reference_geometry"]["windows"]
        self.assertEqual(windows["2x2"]["die_area_um2"], DIE_2X2)
        self.assertEqual(windows["8x4"]["die_area_um2"], DIE_8X4)
        self.assertEqual(windows["2x2"]["core_area_um2"], CORE_2X2)
        self.assertEqual(windows["8x4"]["core_area_um2"], CORE_8X4)
        self.assertEqual(doc["reference_geometry"]["site"]["width_um"], 0.48)
        self.assertEqual(doc["reference_geometry"]["site"]["lef"], STDCELL_LEF)
        self.assertNotIn(str(self.root), json.dumps(doc["reference_geometry"]))
        full = doc["designs"][1]
        self.assertEqual(window_ratio(full, "2x2")["ratio"], 1.2277)
        self.assertEqual(window_ratio(full, "8x4")["percent"], 13.19)
        self.assertEqual(round(full["place_and_route"]["occupied_core_area_um2_estimate"]), 65357)
        self.assertEqual(full["occupied_core_vs_reference_core"]["percent"], 51.59)
        pmem = doc["designs"][0]
        self.assertEqual(window_ratio(pmem, "2x2")["ratio"], 0.6398)
        self.assertEqual(window_ratio(pmem, "8x4")["percent"], 6.87)

    def test_summary_never_carries_the_retired_arithmetic(self):
        self.run_ok()
        text = (self.root / "flow/die-area-par-results.json").read_text()
        for key in RETIRED_KEYS:
            self.assertFalse('"%s"' % key in text, key)

    def test_summary_carries_the_request_floorplan_and_the_archived_measurements(self):
        # Change only the request. The fake klt still serves the archived measurements.
        runner = self.root / "flow/run-die-area-par.sh"
        runner.write_text(runner.read_text().replace('UTILIZATION_PCT="40"', 'UTILIZATION_PCT="37"'))
        doc = self.run_ok()
        self.assertEqual(doc["floorplan_inputs"]["requested_utilization_pct"], 37)
        self.assertEqual(doc["scope"]["conclusion_stage"], "place")
        scratch = self.root / "flow/par-scratch"
        for design in doc["designs"]:
            top = design["hdl_toplevel"]
            archived = archived_design(top)
            sent = json.loads((scratch / f"par-{slug(top)}-request.json").read_text())
            self.assertEqual(
                doc["floorplan_inputs"]["requested_utilization_pct"],
                sent["floorplan"]["utilization_pct"],
            )
            for key, value in expected_par_fields(par_response(top), sent).items():
                self.assertEqual(design["place_and_route"][key], value, (top, key))
            for key in ("instance_count", "cell_area_um2", "corner"):
                self.assertEqual(design["synthesis"][key], archived["synthesis"][key])
            self.assertTrue(design["synthesis"]["netlist_path"].endswith("_synth.v"))

    def test_a_failed_place_and_route_drops_only_its_design_and_fails_the_run(self):
        proc = self.run_runner(fail_top=TOP)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("klt place-and-route failed for " + TOP, proc.stderr)
        doc = self.summary()
        self.assertEqual([d["hdl_toplevel"] for d in doc["designs"]], [PMEM])
        self.assertEqual(doc["floorplan_inputs"]["requested_utilization_pct"], 40)

    def test_the_request_sent_to_klt_keeps_its_shape(self):
        self.run_ok()
        req = json.loads(
            (self.root / f"flow/par-scratch/par-{slug(TOP)}-request.json").read_text()
        )
        self.assertEqual(req["schema"], "klt.place_and_route.request/1")
        self.assertEqual(
            req["floorplan"],
            {
                "method": "utilization",
                "utilization_pct": 40,
                "aspect_ratio": 1.0,
                "core_margin_um": 2.0,
                "site": "CoreSite",
            },
        )
        self.assertEqual(req["target_stage"], "place")
        self.assertEqual(req["macros"][0]["instance"], "u_prog_mem/u_sram")
        self.assertEqual(req["macros"][0]["x_um"], 7.0)
        self.assertTrue((self.root / f"flow/par-scratch/{TOP}_synth.v").is_file())


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=1).result
    sys.exit(0 if result.wasSuccessful() else 1)
