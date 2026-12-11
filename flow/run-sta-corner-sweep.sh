#!/usr/bin/env bash
#
# flow/run-sta-corner-sweep.sh -- run a standalone multi-corner static
# timing analysis (`klt sta`, verilog mode) over **one freshly synthesized
# gate-level netlist** of the current top, at every `sg13cmos5l_stdcell`
# liberty corner the IHP SG13CMOS5L PDK ships, and collect each run's
# timing/power metrics into one JSON summary.
#
# Ported from 2AMLogic/sky130-modexp's flow/run-sta-corner-sweep.sh per
# CLAUDE.md's "Harness bootstrap" section (issue #20), adapted where this
# repo's flow genuinely differs:
#
#   - sky130-modexp sweeps a *committed routed DEF* (`layout/modexp.def`);
#     this runner sweeps the **synthesized gate-level netlist** the
#     `klt synthesize` leg produces (`geometry_source: "netlist_estimate"` --
#     cell delays plus the liberty's own default wire-load model `"1k"`, mode
#     `"top"`, never real routing parasitics). For post-route timing over the
#     flow-of-record DEF/SPEF, use `flow/run-sta-post-route-sweep.sh`.
#   - All corner set: the three corners for which the program-memory macro
#     ships a liberty (DR 0007).
#   - One fixed netlist, N corners: the netlist is synthesized ONCE
#     (at the recipe's nominal corner, `typ_1p20V_25C`) and every corner
#     run loads the identical netlist, byte for byte.
#
# I/O constraints (issue #522): the request carries `clock_period_ns`,
# `input_delay_ns` and `output_delay_ns` strictly parsed from the
# flow-of-record SDC by `flow/sdc_constraints.py` (never invented here and
# never passed through shell code generation). The reader requires exact
# coverage of all 42 non-clock I/O ports (18 inputs + 24 outputs) before
# emitting scalar I/O delays, so a partial-port SDC is rejected rather than
# silently widened to `[all_inputs]` / `[all_outputs]`. Override the source
# with `--sdc <path>` (default: the newest frozen
# `post-layout-sdf-regression` SDC).
#
# Usage:
#   ./flow/run-sta-corner-sweep.sh                    # all 3 macro corners
#   ./flow/run-sta-corner-sweep.sh slow_1p08V_125C    # a single named corner
#   ./flow/run-sta-corner-sweep.sh --sdc <frozen.sdc> # another SDC freeze
#   KLT_BIN=.venv/bin/klt ./flow/run-sta-corner-sweep.sh
#
# Writes flow/sta-corner-sweep-results.json (gitignored; the evidence
# record under verification/records/sta-corner-sweep/artifacts/ freezes a
# copy). Exits non-zero if any individual `klt sta` run itself fails --
# negative slack is a *result*, not a run failure, and does not affect the
# exit code.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FLOW_DIR="${REPO_ROOT}/flow"
REQUEST_DIR="${FLOW_DIR}/sta-corners"
NETLIST_SCRATCH="${FLOW_DIR}/sta-sweep"
RESULTS_FILE="${FLOW_DIR}/sta-corner-sweep-results.json"
SYNTH_RECIPE="${FLOW_DIR}/synthesize-protocol-emulator.json"
SDC_HELPER="${FLOW_DIR}/sdc_constraints.py"
PDK_VARIANT="ihp-sg13cmos5l"
HDL_TOPLEVEL="tt_um_2amlogic_protocol_emulator"

ALL_CORNERS=(
  slow_1p08V_125C
  typ_1p20V_25C
  fast_1p32V_m40C
)

CORNER_ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --sdc)
      SDC_SRC_ARG="$2"; shift 2 ;;
    -h|--help)
      sed -n '2,50p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *)
      CORNER_ARGS+=("$1"); shift ;;
  esac
done
CORNERS=("${CORNER_ARGS[@]}")
if [ "${#CORNERS[@]}" -eq 0 ]; then
  CORNERS=("${ALL_CORNERS[@]}")
fi

# --- IO delays from the flow-of-record SDC (issue #522) -------------------
if [ -n "${SDC_SRC_ARG:-}" ]; then
  SDC_FILE="$SDC_SRC_ARG"
else
  SDC_FILE="$(find "${REPO_ROOT}"/verification/records/post-layout-sdf-regression/artifacts -mindepth 2 -maxdepth 2 -name "${HDL_TOPLEVEL}.sdc" -type f 2>/dev/null | sort | tail -1)"
fi
if [ -z "$SDC_FILE" ]; then
  echo "FATAL: no flow-of-record SDC found (expected a frozen verification/records/post-layout-sdf-regression/artifacts/*/tt_um_2amlogic_protocol_emulator.sdc, or pass --sdc <path>): no IO delays to constrain the sweep with." >&2
  exit 1
fi

mkdir -p "$NETLIST_SCRATCH"
CONSTRAINTS_JSON="${NETLIST_SCRATCH}/constraints-derived.json"
python3 "$SDC_HELPER" derive --allow-ideal-clock "$SDC_FILE" "$CONSTRAINTS_JSON"

# shellcheck source=./_klt.sh
source "${FLOW_DIR}/_klt.sh"

klt_resolve
klt_export_pdk_root "$PDK_VARIANT"

# --- Step 1: synthesize ONCE at the recipe's nominal corner -------------
echo "== synthesizing (nominal corner, once per sweep) ==" >&2
"$KLT" synthesize "$SYNTH_RECIPE" "${PDK_ARGS[@]}" --format json \
  > "${NETLIST_SCRATCH}/synthesize-response.json" 2> "${NETLIST_SCRATCH}/synthesize.log"
NETLIST_ABS="$(klt_response_path "${NETLIST_SCRATCH}/synthesize-response.json" netlist_path)"
if [ ! -f "$NETLIST_ABS" ]; then
  NETLIST_ABS="${REPO_ROOT}/${NETLIST_ABS}"
fi
if [ ! -f "$NETLIST_ABS" ]; then
  echo "FATAL: klt synthesize reported netlist_path ${NETLIST_ABS}, which does not exist." >&2
  exit 1
fi
NETLIST_BASENAME="$(basename "$NETLIST_ABS")"
cp "$NETLIST_ABS" "${NETLIST_SCRATCH}/${NETLIST_BASENAME}"
NETLIST_FOR_STA="${NETLIST_SCRATCH}/${NETLIST_BASENAME}"

# --- Step 2: one `klt sta` run per corner, over that one netlist --------
echo "[" > "${RESULTS_FILE}"
first=1
FAILED=0

for corner in "${CORNERS[@]}"; do
  corner_dir="${REQUEST_DIR}/${corner}"
  mkdir -p "${corner_dir}"
  request_path="${corner_dir}/sta-protocol-emulator.json"
  python3 "$SDC_HELPER" build-netlist-request \
    "$CONSTRAINTS_JSON" "$request_path" "$corner" \
    "$NETLIST_FOR_STA" "$PDK_ROOT_RESOLVED"

  echo "== ${corner} ==" >&2
  start_ts=$(date +%s)
  set +e
  "$KLT" sta "${request_path}" "${PDK_ARGS[@]}" --format json \
    > "${corner_dir}/sta-output.json" 2> "${corner_dir}/sta-output.log"
  run_rc=$?
  set -e
  end_ts=$(date +%s)
  elapsed=$((end_ts - start_ts))
  if [ "$run_rc" -eq 0 ]; then
    status="ok"
  else
    status="failed"
    FAILED=1
  fi
  echo "   status=${status} elapsed_s=${elapsed}" >&2

  if [ "$first" -eq 0 ]; then
    echo "," >> "${RESULTS_FILE}"
  fi
  first=0
  python3 - "$corner" "${corner_dir}/sta-output.json" "$status" "$elapsed" >> "${RESULTS_FILE}" <<'PYEOF'
import json
import sys

corner, output_path, status, elapsed = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
try:
    with open(output_path, encoding="utf-8") as handle:
        data = json.load(handle)
except (OSError, json.JSONDecodeError):
    data = None
entry = {"corner": corner, "run_status": status, "elapsed_s": int(elapsed), "response": data}
print(json.dumps(entry, indent=2), end="")
PYEOF
done

echo "]" >> "${RESULTS_FILE}"
python3 - "$RESULTS_FILE" <<'PYEOF'
import json
import sys
with open(sys.argv[1], encoding="utf-8") as handle:
    json.load(handle)
PYEOF
echo "wrote ${RESULTS_FILE}" >&2

if [ "$FAILED" -ne 0 ]; then
  echo "FATAL: at least one klt sta run failed -- see ${RESULTS_FILE} and the per-corner sta-output.log files under ${REQUEST_DIR}/." >&2
  exit 1
fi
