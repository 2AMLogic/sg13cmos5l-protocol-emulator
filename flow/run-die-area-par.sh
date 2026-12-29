#!/usr/bin/env bash
#
# flow/run-die-area-par.sh -- produce target-spec row 7's missing number:
# a **die area and utilization** figure from this repo's own flow, not a
# cell count. For each of the two synthesizable tops that exist today
# (the harness-bootstrap stub `src/tt_um_2amlogic_protocol_emulator.v` and
# the real-RTL program memory `rtl/protocol_program_memory.v`, issue #19),
# this runner:
#
#   1. synthesizes fresh via `klt synthesize` at the nominal corner
#      (`typ_1p20V_25C`, 20 ns / 50 MHz constraint -- same recipe pair
#      `flow/run-sta-corner-sweep.sh` uses), then
#   2. runs `klt place-and-route` on that netlist with
#      `target_stage: "place"` -- floorplan (initialize_floorplan at the
#      stated utilization) through legalized detailed placement,
#      declaring each design's program-memory SRAM macro via
#      `request.macros` (see SRAM_CELL below) -- which
#      is what reports `die_area_um2` / `core_area_um2` and the effective
#      `utilization_pct` (issue #21's dependency note asks for "a P&R run
#      that gets as far as a floorplan"; this run goes one stage further
#      so the utilization figure is a placed, legalized one, not just the
#      requested target), then
#   3. hands the request and responses of every design that reached that
#      stage to `flow/die_area_summary.py`, which writes the one JSON
#      summary, `flow/die-area-par-results.json` (issue #752).
#
# Reference windows (the geometry source the summary names): each window
# the measured die is compared against is looked up by name in
# `flow/tt-cmos5l-reference.json` (`tile_sizes.die_area`), the DIE_AREA the
# flow of record's own tooling hardens a `tiles` value into, vendored with
# its provenance; its area is `(urx - llx) * (ury - lly)`:
#   - `2x2`: target-spec row 7's ratified "Area <= 2x2 TT tiles".
#   - `8x4`: the competition's maximum allocation.
# The reference core of a window (its die less LibreLane's margins, as
# multiples of the SITE dimensions read from the stdcell LEF) is what the
# summary sets the occupied-core estimate against. The template comment's
# order-of-magnitude tile pitch is no longer multiplied by a tile count
# here: before issue #752 the summary read `2.24x the 2x2 budget` off it for
# a die that is 1.23x the flow of record's 2x2 window, beside a
# synthesis-only minimum tile count that ignores the SRAM macro's footprint.
#
# Every number this script reports is a `klt place-and-route` /
# OpenROAD-flow number (the iteration flow of DR 0002; the docker-wrapped
# `openroad` engine). It is NOT a LibreLane number -- per CLAUDE.md's
# two-flows rule, the record that cites this summary names the flow, and
# the two are never silently interchanged.
#
# Environment requirements (docs/environment.md, flow/README.md):
#   - `klt` on $PATH at the exact commit layout/toolchain.json pins
#     (scripts/setup-env.sh provisions it). If your ambient `klt` is
#     stale, install the pinned build somewhere and point `KLT_BIN` at
#     it -- the pinned revision must postdate
#     2AMLogic/klayout-tools#1861 (single-underscore IHP liberty naming).
#   - An `openroad` binary on $PATH. On hosts where `openroad` is the
#     docker wrapper scripts/install-openroad-docker.sh generates, $PWD
#     and $PDK_ROOT are the only paths mounted into the container -- so
#     this script keeps every input path inside the repo, runs from the
#     repo root, and exports PDK_ROOT for the wrapper to mount.
#   - A resolvable `ihp-sg13cmos5l` PDK (klt pdk find).
#
# Usage:
#   ./flow/run-die-area-par.sh
#   KLT_BIN=.venv/bin/klt ./flow/run-die-area-par.sh
#
# Writes flow/die-area-par-results.json (gitignored; the evidence record
# under verification/records/die-area-baseline/artifacts/ freezes a copy).
# Exits non-zero if any individual `klt synthesize` or
# `klt place-and-route` run itself fails, or if the summary cannot be
# written from what they produced.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FLOW_DIR="${REPO_ROOT}/flow"
SCRATCH_DIR="${FLOW_DIR}/par-scratch"
RESULTS_FILE="${FLOW_DIR}/die-area-par-results.json"
PDK_VARIANT="ihp-sg13cmos5l"
CELL_LIBRARY="sg13cmos5l_stdcell"
NOMINAL_CORNER="typ_1p20V_25C"
CLOCK_PERIOD_NS="20.0"   # 50 MHz -- matches the recipes and src/config.json
# Floorplan inputs (issue #21's stated measurement point): CoreSite is the
# standard-cell SITE both sg13cmos5l_stdcell LEFs declare; 40% utilization
# with a 1:1 aspect ratio and a 2 um core margin is a conventional
# stdcell-block starting point with routing headroom, in the same family
# as the klt worked example's 38%. The utilization request sizes the die
# (floorplan method `utilization`), so a die/window ratio is a property of
# this request; the occupied-core estimate (core area times the placed
# utilization) is the figure that is not. A fixed-window fit would need a
# fixed-die floorplan run, which this runner does not make.
UTILIZATION_PCT="40"
ASPECT_RATIO="1.0"
CORE_MARGIN_UM="2.0"
SITE="CoreSite"
IO_LAYER_H="Metal3"
IO_LAYER_V="Metal2"
SEED="1"
TARGET_STAGE="place"
# Program-memory hard macro, declared to `klt place-and-route` via
# request.macros (klayout-tools#2645, in every klt release since 0.9.0):
# without it the floorplan stage dies with OpenROAD ORD-2013 ("LEF master
# RM_IHPSG13_1P_1024x16_c2_bm_bist not found") -- the BLOCKED finding every
# die-area record from 20261010-110840 to 20261027-190012 carries. The
# cell/lef/per-corner-lib shape is the one flow/run-sta-corner-sweep.sh
# already uses for `klt sta` (DR 0007 corner pairing); `instance`/`x_um`/
# `y_um` are the fixed-placement fields only the place-and-route verb
# adds on top of that shared shape. The location is the macro's lower-left
# corner, MACRO_INSET_UM inside the core's own lower-left corner (core
# margin + inset), orientation R0, no halo -- a conventional, stated-once
# starting point for a die-area measurement, not an optimized placement.
SRAM_CELL="RM_IHPSG13_1P_1024x16_c2_bm_bist"
MACRO_INSET_UM="5.0"
MACRO_X_UM="$(python3 -c "print(${CORE_MARGIN_UM} + ${MACRO_INSET_UM})")"
MACRO_Y_UM="$MACRO_X_UM"
# Flow-of-record geometry the summary compares against. It is parsed by
# flow/die_area_summary.py, never by this runner.
REFERENCE_JSON="${FLOW_DIR}/tt-cmos5l-reference.json"

# (recipe, hdl_toplevel) pairs -- both carry a `clk` clock port.
DESIGNS=(
  "flow/synthesize-program-memory.json protocol_program_memory"
  "flow/synthesize-protocol-emulator.json tt_um_2amlogic_protocol_emulator"
)

# shellcheck source=./_klt.sh
source "${FLOW_DIR}/_klt.sh"

klt_resolve
command -v openroad >/dev/null 2>&1 || {
  echo "FATAL: openroad not found on \$PATH -- see docs/environment.md." >&2
  exit 1
}

# Resolves/exports PDK_ROOT and sets PDK_ARGS -- see _klt.sh's
# klt_export_pdk_root for why this is exported even though klt itself can
# resolve the PDK without it (the openroad docker wrapper's mount).
klt_export_pdk_root "$PDK_VARIANT"

STDCELL_LEF="${PDK_ROOT_RESOLVED}/${PDK_VARIANT}/libs.ref/${CELL_LIBRARY}/lef/${CELL_LIBRARY}.lef"

rm -rf "$SCRATCH_DIR"
mkdir -p "$SCRATCH_DIR"

# (slug, recipe, netlist_path) per design whose place-and-route run succeeded.
SUMMARY_DESIGNS=()
FAILED=0

for entry in "${DESIGNS[@]}"; do
  recipe="${entry%% *}"
  top="${entry##* }"
  slug="$(echo "$top" | tr '_' '-')"
  # The synthesized netlist keeps the module hierarchy, so after
  # link_design the SRAM instance OpenROAD must place is the hierarchical
  # path for the top design and the bare name for the program-memory top.
  case "$top" in
    protocol_program_memory) macro_instance="u_sram" ;;
    tt_um_2amlogic_protocol_emulator) macro_instance="u_prog_mem/u_sram" ;;
    *) echo "FATAL: no macro instance mapped for top ${top}." >&2; exit 1 ;;
  esac

  echo "== ${top}: synthesize (nominal corner) ==" >&2
  "$KLT" synthesize "$recipe" "${PDK_ARGS[@]}" --format json \
    > "${SCRATCH_DIR}/synthesize-${slug}-response.json" 2> "${SCRATCH_DIR}/synthesize-${slug}.log"
  NETLIST_ABS="$(klt_response_path "${SCRATCH_DIR}/synthesize-${slug}-response.json" netlist_path)"
  if [ ! -f "$NETLIST_ABS" ]; then
    # scope "repo" paths are repo-root-relative
    NETLIST_ABS="${REPO_ROOT}/${NETLIST_ABS}"
  fi
  if [ ! -f "$NETLIST_ABS" ]; then
    echo "FATAL: klt synthesize reported netlist_path ${NETLIST_ABS}, which does not exist." >&2
    exit 1
  fi
  # Freeze the netlist next to the responses: every P&R number below was
  # computed from exactly these bytes.
  NETLIST_BASENAME="$(basename "$NETLIST_ABS")"
  cp "$NETLIST_ABS" "${SCRATCH_DIR}/${NETLIST_BASENAME}"

  request_path="${SCRATCH_DIR}/par-${slug}-request.json"
  # The floorplan, IO, clock, seed and stage below are the runner's declared
  # inputs above (json.loads keeps "40" an int and "1.0" a float), so the
  # request states exactly what they say and the summary, which reads the
  # request, reports exactly what was sent.
  python3 - "$request_path" "$top" "${SCRATCH_DIR}/${NETLIST_BASENAME}" \
    "$macro_instance" "$PDK_ROOT_RESOLVED" "$SRAM_CELL" "$MACRO_X_UM" "$MACRO_Y_UM" \
    "$UTILIZATION_PCT" "$ASPECT_RATIO" "$CORE_MARGIN_UM" "$CLOCK_PERIOD_NS" "$SEED" \
    "$SITE" "$IO_LAYER_H" "$IO_LAYER_V" "$TARGET_STAGE" <<'PYEOF'
import json
import os
import sys

request_path, top, netlist = sys.argv[1], sys.argv[2], sys.argv[3]
macro_instance, pdk_root, sram_cell = sys.argv[4], sys.argv[5], sys.argv[6]
macro_x_um, macro_y_um = float(sys.argv[7]), float(sys.argv[8])
utilization, aspect, core_margin, clock_ns, seed = (json.loads(a) for a in sys.argv[9:14])
site, io_h, io_v, target_stage = sys.argv[14:18]
sram = os.path.join(pdk_root, "ihp-sg13cmos5l", "libs.ref", "sg13cmos5l_sram")
repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(request_path))))
# Per-corner macro liberty, keyed by the stdcell corner name (DR 0007
# pairing) -- the same map flow/run-sta-corner-sweep.sh builds.
macro_lib = {
    "slow_1p08V_125C": "slow_1p08V_125C",
    "typ_1p20V_25C": "typ_1p20V_25C",
    "fast_1p32V_m40C": "fast_1p32V_m55C",
    # klt also reads the cell library's 1.5 V corners, which the design does not
    # use and the macro has no liberty for; this figure comes from the typical one.
    "default": "typ_1p20V_25C",
}
if top == "tt_um_2amlogic_protocol_emulator":
    # Two rows in the corner: this square, utilization-sized die is narrower
    # than the 8x4 one, whose row of five (src/config.json) does not fit.
    sram_placements = [
        ("u_prog_mem/u_sram", 7.0, 7.0),
        ("u_eng1_pm/u_sram", 260.0, 7.0),
        ("u_ext/u_sram", 513.0, 7.0),
        ("u_eng2_pm/u_sram", 7.0, 361.0),
        ("u_eng3_pm/u_sram", 260.0, 361.0),
        ("u_ext/u_sram_b", 513.0, 361.0),
    ]
    macros_list = [
        {
            "cell": sram_cell,
            "lef": os.path.join(sram, "lef", sram_cell + ".lef"),
            "lib": {
                k: os.path.join(sram, "lib", f"{sram_cell}_{v}.lib")
                for k, v in macro_lib.items()
            },
            "instance": inst,
            "x_um": x_pos,
            "y_um": y_pos,
            "orientation": "R0",
        }
        for inst, x_pos, y_pos in sram_placements
    ]
    owl_lef = os.path.join(repo_root, "art", "tt_2am_owl_emblem.lef")
    owl_lib = os.path.join(repo_root, "art", "tt_2am_owl_emblem.lib")
    if os.path.isfile(owl_lef) and os.path.isfile(owl_lib):
        macros_list.append(
            {
                "cell": "tt_2am_owl_emblem",
                "lef": owl_lef,
                "lib": {k: owl_lib for k in macro_lib},
                "instance": "u_owl_art",
                "x_um": 7.0,
                "y_um": 715.0,
                "orientation": "R0",
            }
        )
else:
    macros_list = [
        {
            "cell": sram_cell,
            "lef": os.path.join(sram, "lef", sram_cell + ".lef"),
            "lib": {
                k: os.path.join(sram, "lib", f"{sram_cell}_{v}.lib")
                for k, v in macro_lib.items()
            },
            "instance": macro_instance,
            "x_um": macro_x_um,
            "y_um": macro_y_um,
            "orientation": "R0",
        }
    ]
request = {
    "schema": "klt.place_and_route.request/1",
    "engine": "openroad",
    "netlist": netlist,
    "hdl_toplevel": top,
    "pdk": {"cell_library": "sg13cmos5l_stdcell", "corner": "typ_1p20V_25C"},
    "floorplan": {
        "method": "utilization",
        "utilization_pct": utilization,
        "aspect_ratio": aspect,
        "core_margin_um": core_margin,
        "site": site,
    },
    "io": {"layer_h": io_h, "layer_v": io_v},
    "constraints": {"clock_port": "clk", "clock_period_ns": clock_ns},
    "macros": macros_list,
    "seed": seed,
    "target_stage": target_stage,
}
with open(request_path, "w", encoding="utf-8") as handle:
    json.dump(request, handle, indent=2)
    handle.write("\n")
PYEOF

  echo "== ${top}: place-and-route (target_stage: ${TARGET_STAGE}) ==" >&2
  set +e
  "$KLT" place-and-route "$request_path" "${PDK_ARGS[@]}" --format json \
    > "${SCRATCH_DIR}/par-${slug}-response.json" 2> "${SCRATCH_DIR}/par-${slug}.log"
  run_rc=$?
  set -e
  if [ "$run_rc" -ne 0 ]; then
    echo "FATAL: klt place-and-route failed for ${top} (rc=${run_rc}) -- see ${SCRATCH_DIR}/par-${slug}.log" >&2
    FAILED=1
    continue
  fi

  # netlist_path for the summary is resolved via the shared klt_response_path
  # unwrap (issue #47) rather than an inline isinstance check.
  netlist_path_for_summary="$(klt_response_path "${SCRATCH_DIR}/synthesize-${slug}-response.json" netlist_path)"
  SUMMARY_DESIGNS+=(--design "$slug" "$recipe" "$netlist_path_for_summary")
done

# One summary from the request and responses of every design that reached
# its target stage. The writer owns the reference-window lookup, the
# occupied-core estimate and the comparisons; a failed design is simply
# absent from it, and FAILED still fails the run below.
python3 "${FLOW_DIR}/die_area_summary.py" write \
  --scratch "$SCRATCH_DIR" \
  --reference "$REFERENCE_JSON" \
  --site "$SITE" \
  --site-lef "$STDCELL_LEF" \
  --pdk-root "$PDK_ROOT_RESOLVED" \
  --out "$RESULTS_FILE" \
  ${SUMMARY_DESIGNS[@]+"${SUMMARY_DESIGNS[@]}"}

if [ "$FAILED" -ne 0 ]; then
  exit 1
fi
