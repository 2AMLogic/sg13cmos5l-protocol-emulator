#!/usr/bin/env bash
#
# flow/run-post-layout-sdf-eth-10bt.sh -- issue #877: the 10BASE-T transmit
# bench (`verification/test_multi_engine_eth_10bt.py` through its wrapper
# `verification/sdf_protocol_eth_10bt.py`) against the post-route netlist
# with real SDF delays, per corner, at 60 MHz.
#
# It goes THROUGH flow/run-post-layout-sdf.sh, unchanged, for the same
# reason flow/run-post-layout-sdf-reset-offsets.sh does: that runner does the
# acquisition (gds run artifacts), the macro-model wrapper, the instance
# renames, the SDF normalization and the SDC alignment, and its core-suite klt
# run per corner is also the "RTL bench unchanged under SDF" leg; and it is a
# provenance input of live evidence records (verification/check_records.py),
# so it is not edited. This script then reuses the files the runner left in
# flow/post-layout-sdf/ (netlist/*.sim.v, sdf/<corner>.normalized.sdf,
# <corner>/request.json, sdc/alignment.json) and runs one more klt
# functional-verification per corner with only the testbench module swapped
# (sdf_alignment -> sdf_protocol_eth_10bt). The grading is
# flow/post_layout_eth_10bt.py, which registers eth_10bt in the pinned
# grader's registries for its own process only.
#
# Clock. This protocol always runs at 60 MHz, whatever clock the core-suite
# runs use (PE_SDF_CLOCK_NS, else the SDC's own period). The layout is built
# and signed off at 60 MHz (verification/records/librelane-corner-timing/
# records/20261228-203500-222e0d4.md), which makes a half-bit exactly 3 cycles. The
# eth_10bt runs therefore get this protocol's own period (the bench's
# even-picosecond 16,666 ps) with the SDC's input and output delays unchanged
# -- `post_layout_eth_10bt.py alignment`, evaluated from the run's own
# alignment.json -- while the core-suite runs above keep the SDC's own three.
# The wrapper fails on any other period, and the grader fails a report whose
# alignment is not this protocol's.
#
# The runner also exports PE_SDF_CORNER, the SDF corner of the cell, which
# the wrapper's TD+/TD- skew measurement holds to that corner's STA bound.
#
# Usage (arguments are the runner's own; corners optional):
#   ./flow/run-post-layout-sdf-eth-10bt.sh --run-id <gds-workflow-run-id>
#   ./flow/run-post-layout-sdf-eth-10bt.sh --from <dir> nom_typ_1p20V_25C
#
# Writes flow/post-layout-sdf-eth-10bt-results.json (gitignored) and
# per-corner artifacts under flow/post-layout-sdf/<corner>-eth-10bt/, each
# run's JUnit report among them as results_icarus.xml, published through
# verification/results_report.py with the run host's `hostname` blanked, and
# a copy of the envelope carrying the published report's path and digest
# (#789). Corners run strictly one at a time. Exit non-zero if the runner
# fails, a run is not SDF-annotated or not graded a pass, or a run that
# passed has no published report.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRATCH_DIR="${REPO_ROOT}/flow/post-layout-sdf"
RESULTS_FILE="${REPO_ROOT}/flow/post-layout-sdf-eth-10bt-results.json"
HELPER="${REPO_ROOT}/flow/post_layout_eth_10bt.py"
BENCH_MODULE="sdf_protocol_eth_10bt"
PROTO_DIR="${SCRATCH_DIR}/eth-10bt"

source "${REPO_ROOT}/flow/_klt.sh"
klt_resolve
klt_require_verbs "functional-verification"

# Corners named on the command line (positional, i.e. not a --flag value).
CORNERS=()
args=("$@")
i=0
while [ $i -lt ${#args[@]} ]; do
  case "${args[$i]}" in
    --run-id|--from) i=$((i + 2)) ;;
    --suite|--protocol)
      echo "FATAL: this runner takes no ${args[$i]}: it runs the eth_10bt protocol alone, through the core suite." >&2
      exit 1 ;;
    -h|--help) sed -n '2,47p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) CORNERS+=("${args[$i]}"); i=$((i + 1)) ;;
  esac
done

# The pinned runner: acquisition, macro models, renames, normalization, the
# SDC alignment and the core-suite klt run, per corner.
"${REPO_ROOT}/flow/run-post-layout-sdf.sh" "$@"

if [ "${#CORNERS[@]}" -eq 0 ]; then
  while IFS= read -r f; do
    CORNERS+=("$(basename "$f" .normalized.sdf)")
  done < <(find "${SCRATCH_DIR}/sdf" -name '*.normalized.sdf' -type f | sort)
fi

# This protocol's alignment from the run's own: its period, the SDC's input
# and output delays. The SDC's output delay is kept for the grader.
ALIGNMENT_JSON="${SCRATCH_DIR}/sdc/alignment.json"
eval "$(python3 - "$ALIGNMENT_JSON" "$HELPER" <<'PYEOF'
import json
import subprocess
import sys

alignment_path, helper = sys.argv[1:3]
a = json.load(open(alignment_path, encoding="utf-8"))
out = subprocess.run(
    [sys.executable, helper, "alignment",
     "--period", repr(a["clock_period_ns"]), "--drive", repr(a["drive_offset_ns"]),
     "--sample", repr(a["sample_offset_ns"])],
    capture_output=True, text=True,
)
if out.returncode != 0:
    sys.stderr.write(out.stderr)
    sys.exit(out.returncode)
sys.stdout.write(out.stdout)
print(f"ETH_OUTPUT_DELAY_NS={a['clock_period_ns'] - a['sample_offset_ns']!r}")
PYEOF
)"
if [ -z "${PE_ALIGN_CLK_PERIOD_NS:-}" ] || [ -z "${ETH_OUTPUT_DELAY_NS:-}" ]; then
  echo "FATAL: could not derive the eth_10bt alignment from ${ALIGNMENT_JSON}." >&2
  exit 1
fi
export PE_ALIGN_CLK_PERIOD_NS PE_ALIGN_DRIVE_OFFSET_NS PE_ALIGN_SAMPLE_OFFSET_NS
echo "== eth_10bt alignment: period ${PE_ALIGN_CLK_PERIOD_NS} ns (this protocol's), drive +${PE_ALIGN_DRIVE_OFFSET_NS} ns, sample +${PE_ALIGN_SAMPLE_OFFSET_NS} ns" >&2

rm -rf "$PROTO_DIR"
mkdir -p "${PROTO_DIR}/entries"
echo "== eth_10bt x ${CORNERS[*]} (serial) ==" >&2
seq_no=0
for corner in "${CORNERS[@]}"; do
  src_request="${SCRATCH_DIR}/${corner}/request.json"
  if [ ! -f "$src_request" ]; then
    echo "FATAL: ${src_request} missing: the core runner did not produce corner '${corner}'." >&2
    exit 1
  fi
  seq_no=$((seq_no + 1))
  run_dir="${SCRATCH_DIR}/${corner}-eth-10bt"
  rm -rf "$run_dir"
  mkdir -p "$run_dir"
  python3 - "$src_request" "${run_dir}/request.json" "$BENCH_MODULE" <<'PYEOF'
import json, sys
src, dst, module = sys.argv[1:4]
req = json.load(open(src, encoding="utf-8"))
# Same request, resolved from the same directory depth (sibling of the
# corner dir), only the testbench module differs.
req["testbench"]["module"] = module
json.dump(req, open(dst, "w", encoding="utf-8"), indent=2)
open(dst, "a", encoding="utf-8").write("\n")
PYEOF
  report="${run_dir}/protocol-report.json"
  echo "== ${corner} / eth_10bt (${BENCH_MODULE}) at ${PE_ALIGN_CLK_PERIOD_NS} ns ==" >&2
  start_ts=$(date +%s)
  set +e
  PE_SDF_PROTOCOL_REPORT="$report" PE_SDF_CORNER="$corner" "$KLT" functional-verification "${run_dir}/request.json" --format json \
    > "${run_dir}/klt-functional-verification.json" 2> "${run_dir}/fv-console.txt"
  run_rc=$?
  set -e
  elapsed=$(( $(date +%s) - start_ts ))
  # The JUnit report klt's envelope names, published through verification/
  # results_report.py with the run host's `hostname` blanked, beside a copy
  # of the envelope carrying the published report's path and digest (#789).
  # A run klt failed may have left nothing to publish (the grade below fails
  # that corner); a run klt passed whose report is not published is FATAL.
  publish_rc=0
  python3 "${REPO_ROOT}/verification/results_report.py" copy \
    --envelope "${run_dir}/klt-functional-verification.json" \
    --output-envelope "${run_dir}/klt-functional-verification.published.json" \
    "${run_dir}/results_icarus.xml" || publish_rc=$?
  if [ "$publish_rc" -ne 0 ] && [ "$run_rc" -eq 0 ]; then
    echo "FATAL: klt exited 0 but its results XML was not published to ${run_dir}/results_icarus.xml (verification/results_report.py exit ${publish_rc})." >&2
    exit 1
  fi
  entry="${PROTO_DIR}/entries/$(printf '%03d' "$seq_no")-${corner}-eth_10bt.json"
  if ! python3 "$HELPER" grade --corner "$corner" --envelope "${run_dir}/klt-functional-verification.json" \
      --rc "$run_rc" --report "$report" --elapsed "$elapsed" \
      --output-delay "$ETH_OUTPUT_DELAY_NS" --out "$entry"; then
    FAILED=1
  fi
  echo "   rc=${run_rc} elapsed_s=${elapsed}" >&2
done

NORMALIZATION_REPORTS=()
MACRO_TYPES="$(grep -oE '^[[:space:]]*RM_[A-Za-z0-9_]+' "${SCRATCH_DIR}/netlist/tt_um_2amlogic_protocol_emulator.v" | tr -d ' \t' | sort -u || true)"
for corner in "${CORNERS[@]}"; do
  NORMALIZATION_REPORTS+=("${SCRATCH_DIR}/sdf/${corner}.normalization.json")
done
if ! python3 "$HELPER" aggregate --entries-dir "${PROTO_DIR}/entries" --corners "${CORNERS[@]}" \
    --alignment "$ALIGNMENT_JSON" --renames "${SCRATCH_DIR}/netlist/macro-rename.json" \
    --macro-types ${MACRO_TYPES} --normalization "${NORMALIZATION_REPORTS[@]}" \
    --out "$RESULTS_FILE"; then
  FAILED=1
fi
echo "wrote ${RESULTS_FILE}" >&2
if [ "${FAILED:-0}" -ne 0 ]; then
  echo "FATAL: eth_10bt is not a pass at every corner -- see ${RESULTS_FILE} and the per-run fv-console.txt files under ${SCRATCH_DIR}/<corner>-eth-10bt/." >&2
  exit 1
fi
