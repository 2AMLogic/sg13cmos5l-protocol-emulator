#!/usr/bin/env bash
#
# flow/run-sta-post-route-sweep.sh -- run a standalone multi-corner static
# timing analysis (`klt sta`, **def mode**) over the **flow-of-record
# post-route geometry** of the current top: the routed DEF, the extracted
# SPEF and the final SDC of the Tiny Tapeout LibreLane `gds` workflow run,
# at the three corners the program-memory macro ships a liberty for
# (issue #522, T1 item 5).
#
# Why this runner exists next to `flow/run-sta-corner-sweep.sh`: that
# runner times a *netlist estimate* (verilog mode, ideal clock, liberty
# wire-load, no placement/CTS/routing), so its hold numbers are a
# pre-route estimate -- its records could never be cited as routed-timing
# evidence, and its own header says to switch to `def` mode "when a
# routed DEF exists". This runner is that switch: a klt verb measuring the
# flow-of-record result, the same shape T1 item 7 already uses (item 7
# simulates the LibreLane post-route netlist under SDF; this runner times
# the LibreLane post-route DEF under its own extracted SPEF). The two
# runners stay separate because they answer different questions on
# different artifacts; every timing number each reports names its flow
# and geometry stage.
#
# What one run does, per corner (`slow_1p08V_125C`, `typ_1p20V_25C`,
# `fast_1p32V_m40C` -- the DR 0007 macro pairing, macro fast liberty
# `fast_1p32V_m55C` against stdcell `fast_1p32V_m40C`, exactly as the
# netlist-estimate runner declares it):
#
#   - loads the routed DEF (`read_lef` x2 + `read_def`), so
#     `geometry_source` is `"routed"`, never `"netlist_estimate"`;
#   - annotates the run's own extracted SPEF via `read_spef` (LibreLane
#     extracts ONE nominal-RC SPEF for the whole run -- `final/spef/nom/`
#     -- which is the same SPEF its own `stapostpnr` corner STA reads, so
#     using it at every PVT corner is like-for-like with the flow of
#     record; a run emitting more than one interconnect key is refused,
#     not guessed at);
#   - propagates the clock (`constraints.propagated_clock`: the DEF's
#     clock-tree insertion delay and skew are in the timing);
#   - applies the run's own final SDC boundary constraints, PARSED strictly
#     from that SDC by `flow/sdc_constraints.py` (never invented here and
#     never passed through shell code generation): uniform `input_delay_ns` /
#     `output_delay_ns` across all 42 non-clock I/O ports, `clock_uncertainty_ns`
#     (scalar or `-setup`/`-hold` pair), `driving_cell` across all 18 non-clock
#     input ports, and `output_load_pf` across all 24 output ports. This gives
#     complete timing-endpoint coverage (`constraint_completeness.status`
#     `"complete"`). Electrical design rules in the SDC (`set_max_fanout`) are
#     recorded in `electrical_rules_not_applied` and distinguished from
#     timing-endpoint completeness.
#
# SDC subset not applied in the `klt sta` request here (recorded in
# `not_expressible_in_request`, not silently dropped): `set_clock_transition`
# and `set_timing_derate`. The residual numeric offset vs LibreLane's own
# `stapostpnr` on the same DEF/SPEF comes from those derates, so the two
# analyses stay separately labelled wherever both are quoted.
#
# Environment requirements (docs/environment.md):
#   - `klt` on $PATH at the fleet version (KLT_BIN override honored).
#   - An `openroad` binary on $PATH (docker wrapper fine -- this script
#     keeps every input inside the repo/scratch and exports PDK_ROOT for
#     the wrapper's mount, like run-sta-corner-sweep.sh).
#   - A resolvable `ihp-sg13cmos5l` PDK (klt pdk find).
#   - `gh` (authenticated) for --run-id mode only; --from needs neither.
#
# Usage:
#   ./flow/run-sta-post-route-sweep.sh --run-id 44797672107        # all 3 corners
#   ./flow/run-sta-post-route-sweep.sh --from <dir> slow_1p08V_125C # one corner
#   KLT_BIN=.venv/bin/klt ./flow/run-sta-post-route-sweep.sh --from <dir>
#
# <dir> for --from is a directory holding an unpacked `GDS_logs` artifact
# (with `final/def/<top>.def`, `final/spef/<key>/<top>.spef` and
# `final/sdc/<top>.sdc` somewhere under it) -- exactly what
# `gh run download` leaves behind. --run-id <gds-workflow-run-id>
# downloads that artifact itself (nothing else is needed: the DEF is the
# geometry of record; the routed netlist is item 7's input, not this
# runner's).
#
# Writes flow/sta-post-route-sweep-results.json (gitignored; the evidence
# record under verification/records/sta-corner-sweep/artifacts/ freezes a
# copy, and the DEF/SPEF bytes go to the artifact store via
# verification/artifact_store.py). Per corner the runner also freezes the
# request, the response and the log next to the results, plus a
# constraints-derived.json pinning what was parsed from the SDC.
#
# Exit codes: non-zero if any `klt sta` run fails or any post-run
# invariant is violated (geometry_source not "routed", clock_mode not
# "propagated", timing_status not "constrained",
# constraint_completeness.status not "complete", missing/zero SPEF
# annotation counts, `delay_changed` not true, or any unannotated net or
# non-floating driver outside the documented non-timed exceptions `VGND`,
# `VPWR` and unused `ena`). NEGATIVE SLACK IS A RESULT, NOT A RUN FAILURE.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FLOW_DIR="${REPO_ROOT}/flow"
SCRATCH_DIR="${FLOW_DIR}/sta-post-route-sweep"
REQUEST_DIR="${SCRATCH_DIR}/corners"
RESULTS_FILE="${FLOW_DIR}/sta-post-route-sweep-results.json"
DOWNLOAD_DIR="${SCRATCH_DIR}/download"
SDC_HELPER="${FLOW_DIR}/sdc_constraints.py"
PDK_VARIANT="ihp-sg13cmos5l"
HDL_TOPLEVEL="tt_um_2amlogic_protocol_emulator"

# The declared corner set (issue #522, DR 0007): the three corners the
# program memory macro (RM_IHPSG13_1P_1024x16_c2_bm_bist) ships a liberty
# for. The stdcell fast corner is -40C but the macro's is -55C; the
# pairing below is DR 0007's, not invented here. The other three shipped
# stdcell corners (1.35/1.50/1.65 V) have no macro liberty and are
# recorded as uncharacterized, not passed. Pass a corner name to run just
# that one.
ALL_CORNERS=(
  slow_1p08V_125C
  typ_1p20V_25C
  fast_1p32V_m40C
)

RUN_ID_ARG=""
FROM_DIR=""
CORNERS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --run-id)
      RUN_ID_ARG="$2"; shift 2 ;;
    --from)
      FROM_DIR="$2"; shift 2 ;;
    -h|--help)
      sed -n '2,98p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *)
      CORNERS+=("$1"); shift ;;
  esac
done
if [ "${#CORNERS[@]}" -eq 0 ]; then
  CORNERS=("${ALL_CORNERS[@]}")
fi

if [ -z "$RUN_ID_ARG" ] && [ -z "$FROM_DIR" ]; then
  echo "FATAL: exactly one of --run-id <gds-workflow-run-id> or --from <downloaded-artifacts-dir> is required." >&2
  exit 1
fi
if [ -n "$RUN_ID_ARG" ] && [ -n "$FROM_DIR" ]; then
  echo "FATAL: --run-id and --from are mutually exclusive." >&2
  exit 1
fi

# shellcheck source=./_klt.sh
source "${FLOW_DIR}/_klt.sh"

klt_resolve
klt_require_verbs "sta"

# Resolves/exports PDK_ROOT and sets PDK_ARGS. Mandatory here even though
# klt resolves the PDK itself: the openroad docker wrapper mounts only
# $PWD and $PDK_ROOT, and without the mount read_lef fails inside the
# container with ORD-0001 on a file that exists on the host.
klt_export_pdk_root "$PDK_VARIANT"

# --- Acquire the flow-of-record post-route artifacts ----------------------
mkdir -p "$SCRATCH_DIR"
if [ -n "$RUN_ID_ARG" ]; then
  if [ -d "$DOWNLOAD_DIR" ] && [ -n "$(ls -A "$DOWNLOAD_DIR" 2>/dev/null)" ]; then
    echo "FATAL: ${DOWNLOAD_DIR} is not empty -- move it aside before re-downloading." >&2
    exit 1
  fi
  mkdir -p "$DOWNLOAD_DIR"
  echo "== downloading GDS_logs artifact of gds run ${RUN_ID_ARG} ==" >&2
  gh run download "$RUN_ID_ARG" -n GDS_logs -D "$DOWNLOAD_DIR"
  ACQUIRE_DIR="$DOWNLOAD_DIR"
else
  ACQUIRE_DIR="$FROM_DIR"
fi

DEF_FILE="$(find "$ACQUIRE_DIR" -path "*final/def/*" -name "${HDL_TOPLEVEL}.def" -type f | sort | head -1)"
if [ -z "$DEF_FILE" ]; then
  echo "FATAL: final/def/${HDL_TOPLEVEL}.def not found under ${ACQUIRE_DIR} (expected in the GDS_logs artifact): no routed geometry to time." >&2
  exit 1
fi
SDC_FILE="$(find "$ACQUIRE_DIR" -path "*final/sdc/*" -name "${HDL_TOPLEVEL}.sdc" -type f | sort | head -1)"
if [ -z "$SDC_FILE" ]; then
  echo "FATAL: final/sdc/${HDL_TOPLEVEL}.sdc not found under ${ACQUIRE_DIR} (expected in the GDS_logs artifact): no constraints to align the sweep to." >&2
  exit 1
fi
# The SPEF key axis: LibreLane extracts one nominal-RC SPEF per run
# (final/spef/nom/). More than one distinct key is refused -- picking one
# interconnect corner per PVT corner would be a policy decision this
# runner does not make.
SPEF_KEYS="$(find "$ACQUIRE_DIR" -path "*final/spef/*" -name "*.spef" -type f | sed 's|.*/final/spef/||; s|/[^/]*$||' | sort -u)"
if [ -z "$SPEF_KEYS" ]; then
  echo "FATAL: no SPEF found under ${ACQUIRE_DIR} (expected final/spef/<key>/${HDL_TOPLEVEL}.spef in the GDS_logs artifact): a post-route claim needs real parasitics." >&2
  exit 1
fi
SPEF_KEY_COUNT="$(printf '%s\n' "$SPEF_KEYS" | wc -l | tr -d ' ')"
if [ "$SPEF_KEY_COUNT" -ne 1 ]; then
  echo "FATAL: more than one SPEF interconnect key under ${ACQUIRE_DIR}: got [$SPEF_KEYS]. This runner times every PVT corner against the run's single extracted SPEF; choosing among interconnect corners is not done here." >&2
  exit 1
fi
SPEF_FILE="$(find "$ACQUIRE_DIR" -path "*final/spef/*" -name "*.spef" -type f | sort | head -1)"

# --- Derive the boundary constraints strictly as JSON data ----------------
CONSTRAINTS_JSON="${SCRATCH_DIR}/constraints-derived.json"
python3 "$SDC_HELPER" derive "$SDC_FILE" "$CONSTRAINTS_JSON"

# Freeze the analysed inputs beside the results so the evidence record
# copies the exact bytes every corner run loaded.
cp "$DEF_FILE" "${SCRATCH_DIR}/${HDL_TOPLEVEL}.def"
cp "$SPEF_FILE" "${SCRATCH_DIR}/${HDL_TOPLEVEL}.spef"
cp "$SDC_FILE" "${SCRATCH_DIR}/${HDL_TOPLEVEL}.sdc"
DEF_FOR_STA="${SCRATCH_DIR}/${HDL_TOPLEVEL}.def"
SPEF_FOR_STA="${SCRATCH_DIR}/${HDL_TOPLEVEL}.spef"

# --- One `klt sta` run per corner, over that one DEF/SPEF -----------------
echo "[" > "${RESULTS_FILE}"
first=1
FAILED=0

for corner in "${CORNERS[@]}"; do
  corner_dir="${REQUEST_DIR}/${corner}"
  mkdir -p "${corner_dir}"
  request_path="${corner_dir}/sta-protocol-emulator.json"
  python3 "$SDC_HELPER" build-post-route-request \
    "$CONSTRAINTS_JSON" "$request_path" "$corner" \
    "$DEF_FOR_STA" "$SPEF_FOR_STA" "$PDK_ROOT_RESOLVED"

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

# --- Post-run invariants & strict SPEF parasitic-annotation check ---------
python3 "$SDC_HELPER" verify-post-route-results "${RESULTS_FILE}"
