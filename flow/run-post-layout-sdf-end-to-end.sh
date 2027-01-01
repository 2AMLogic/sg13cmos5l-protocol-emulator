#!/usr/bin/env bash
#
# flow/run-post-layout-sdf-end-to-end.sh -- issue #870: the cold power-up
# end-to-end chain (`verification/test_firmware_end_to_end.py` through its
# pin-only wrapper `verification/sdf_protocol_end_to_end.py`) on the
# post-route netlist with real SDF delays, per corner: hear CAN, load the CAN
# program, acknowledge a retried frame; hear UART, load the UART program.
#
# Why it does not go THROUGH flow/run-post-layout-sdf.sh
# ----------------------------------------------------
# The pinned runner refuses on today's tree: its rename guard scans every
# verification/*.py for the macro instance names it renames, and
# test_firmware_classify_learned.py (#868) reads `u_eng1_pm.u_sram` (FATAL:
# "rename would change its meaning"), although no request this runner makes
# loads that bench. The pinned runner is a provenance input of live records
# and is not edited here. This runner therefore reuses the preparation
# transforms that scripts/run_silicon_assurance.py already carries -- its
# prepare_sim_netlist and normalize_sdf_text "mirror flow/run-post-layout-sdf.sh"
# (escaped-divider instance renames, the documentary header triplets, the
# all-zero INTERCONNECT drop, the SRAM macro's CELL block) -- and writes the
# same klt functional-verification request shape the pinned runner writes, so
# `environment.sdf.annotated: true` is what grades the run, never a silent
# fallback to zero delay. It additionally prunes the zero-port fill/decap
# cells (no SDF entries; vvp's $sdf_annotate lookup is the faster for it).
#
# Alignment: the gds run's own SDC (period, uniform input and output delays),
# read by flow/post_layout_end_to_end.py with the pinned runner's rules and
# exported as PE_ALIGN_*: the wrapper releases rst_n and drives uio_in at the
# SDC input delay, and every output transition must reach its pin before the
# SDC sample point.
#
# One klt run per (corner, case), each run's JUnit report published beside
# its envelope as results_icarus.xml with the run host's `hostname` attribute
# blanked (verification/results_report.py's functions, #789). klt 0.10.14
# reports the outputs of a request anchored under a git-ignored directory as
# `scope: external` with no path, which results_report.py's `copy` refuses,
# so the publish goes through flow/post_layout_end_to_end.py, which resolves
# that case to the report klt wrote beside the request and checks it against
# the envelope's digest. `--jobs 2` runs two cells at once (each in its own
# directory); the default is one.
#
# Usage:
#   KLT_BIN=<klt> ./flow/run-post-layout-sdf-end-to-end.sh --from <dir> [corner ...]
#   ./flow/run-post-layout-sdf-end-to-end.sh --from <dir> --case can --case uart nom_typ_1p20V_25C
#   ./flow/run-post-layout-sdf-end-to-end.sh --rtl                      # the reference figures
#
# <dir> for --from holds an unpacked `tt_submission` artifact (the routed
# `<top>.v` under it, not under /src/) and an unpacked `GDS_logs` artifact
# (`final/sdf/<corner>/*.sdf`, `final/sdc/<top>.sdc`): what `gh run download`
# leaves behind, or the same layout built from the frozen copies of record
# 20261212-022000-420f513. `--rtl` runs the wrapper unchanged on the RTL
# (verification/request-firmware-end-to-end.json's sources, the module
# swapped) and writes the reference document the routed runs are graded
# against (--reference): every pin-visible cycle figure of every corner must
# be within flow/post_layout_end_to_end.py's SPLIT_TOLERANCE_CYCLES of it.
#
# Writes flow/post-layout-sdf/end-to-end/{routed,rtl}/<run>/ (gitignored):
# prepare.json, alignment.json, <corner>-<case>/ (request, klt envelope and
# its published copy, results_icarus.xml, the wrapper's protocol-report.json,
# the event logs), entries/, and results.json -- the per-case, per-corner
# matrix with every cell's verdict, including any that failed or was not run.
# Exits non-zero unless every (corner, case) cell passed annotated.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRATCH_DIR="${REPO_ROOT}/flow/post-layout-sdf/end-to-end"
HELPER="${REPO_ROOT}/flow/post_layout_end_to_end.py"
BENCH_MODULE="sdf_protocol_end_to_end"
PDK_VARIANT="ihp-sg13cmos5l"
CELL_LIBRARY="sg13cmos5l_stdcell"
HDL_TOPLEVEL="tt_um_2amlogic_protocol_emulator"
JOBS=1

# shellcheck source=./_klt.sh
source "${REPO_ROOT}/flow/_klt.sh"

MODE="routed"
FROM_DIR=""
CORNERS=()
CASES=()
REFERENCE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --from) FROM_DIR="$2"; shift 2 ;;
    --rtl) MODE="rtl"; shift ;;
    --case) CASES+=("$2"); shift 2 ;;
    --jobs) JOBS="$2"; shift 2 ;;
    --reference) REFERENCE="$2"; shift 2 ;;
    -h|--help) sed -n '2,62p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) CORNERS+=("$1"); shift ;;
  esac
done
if [ "$MODE" = "routed" ] && [ -z "$FROM_DIR" ]; then
  echo "FATAL: --from <downloaded-artifacts-dir> is required (or --rtl)." >&2
  exit 1
fi
if [ "$MODE" = "rtl" ] && [ "${#CORNERS[@]}" -ne 0 ]; then
  echo "FATAL: --rtl takes no corners: the RTL reference is one zero-delay run." >&2
  exit 1
fi
case "$JOBS" in 1|2) ;; *) echo "FATAL: --jobs must be 1 or 2 (a shared run host)." >&2; exit 1 ;; esac

klt_resolve
klt_require_verbs "functional-verification"

SELECT_ARGS=()
for c in "${CASES[@]+"${CASES[@]}"}"; do SELECT_ARGS+=(--case "$c"); done
if [ "$MODE" = "rtl" ]; then SELECT_ARGS+=(--rtl); fi
mapfile -t CASES < <(python3 "$HELPER" select "${SELECT_ARGS[@]+"${SELECT_ARGS[@]}"}") || exit 1
if [ "${#CASES[@]}" -eq 0 ]; then echo "FATAL: no case selected." >&2; exit 1; fi

RUN_DIR="${SCRATCH_DIR}/${MODE}"
# One run per mode and checkout: the lock is taken before the cleanup, so a
# second invocation cannot delete or write into a live run's matrix. The cell
# workers inherit fd 9, so it is held until the last of them exits.
command -v flock >/dev/null || { echo "FATAL: flock (util-linux) is required to lock ${RUN_DIR}." >&2; exit 1; }
mkdir -p "$SCRATCH_DIR"
exec 9>"${SCRATCH_DIR}/.${MODE}.lock"
if ! flock -n 9; then
  echo "FATAL: another ${MODE} run holds ${SCRATCH_DIR}/.${MODE}.lock; ${RUN_DIR} is left untouched." >&2
  exit 1
fi
rm -rf "$RUN_DIR"
mkdir -p "$RUN_DIR/entries"
echo "== mode ${MODE}; cases: ${CASES[*]}; jobs ${JOBS}" >&2

publish_results_xml() {  # <envelope.json> <dst.xml>: prints the publisher's exit status
  local rc=0
  python3 "$HELPER" publish --envelope "$1" --dst "$2" \
    --output-envelope "${1%.json}.published.json" --repo-root "$REPO_ROOT" >/dev/null || rc=$?
  echo "$rc"
}

if [ "$MODE" = "routed" ]; then
  # --- Resolve the PDK (the cell-model sources live under libs.ref) -------
  klt_export_pdk_root "$PDK_VARIANT"
  STDCELL_V="${PDK_ROOT_RESOLVED}/${PDK_VARIANT}/libs.ref/${CELL_LIBRARY}/verilog/${CELL_LIBRARY}.v"
  UDP_V="${PDK_ROOT_RESOLVED}/${PDK_VARIANT}/libs.ref/${CELL_LIBRARY}/verilog/sg13cmos5l_udp.v"
  for model in "$STDCELL_V" "$UDP_V"; do
    if [ ! -f "$model" ]; then
      echo "FATAL: cell model ${model} not found under the resolved PDK root ${PDK_ROOT_RESOLVED}." >&2
      exit 1
    fi
  done

  # --- Acquire the artifacts (the pinned runner's find rules) -------------
  ROUTED_NETLIST="$(find "$FROM_DIR" -path "*tt_submission*" -not -path "*/src/*" -name "${HDL_TOPLEVEL}.v" -type f | sort | head -1)"
  if [ -z "$ROUTED_NETLIST" ]; then
    echo "FATAL: routed netlist ${HDL_TOPLEVEL}.v not found under ${FROM_DIR} (expected the tt_submission artifact's copy)." >&2
    exit 1
  fi
  SDC_FILE="$(find "$FROM_DIR" -path "*final/sdc/*" -name "${HDL_TOPLEVEL}.sdc" -type f | sort | head -1)"
  if [ -z "$SDC_FILE" ]; then
    echo "FATAL: final/sdc/${HDL_TOPLEVEL}.sdc not found under ${FROM_DIR}: no constraint to align the bench to." >&2
    exit 1
  fi
  mapfile -t SDF_CORNERS < <(find "$FROM_DIR" -path "*final/sdf/*" -name "*.sdf" -type f | sort | while IFS= read -r f; do basename "$(dirname "$f")"; done)
  if [ "${#SDF_CORNERS[@]}" -eq 0 ]; then
    echo "FATAL: no final/sdf/*.sdf found under ${FROM_DIR}." >&2
    exit 1
  fi
  if [ "${#CORNERS[@]}" -eq 0 ]; then CORNERS=("${SDF_CORNERS[@]}"); fi

  # --- Prepare the netlist and the SDFs (the audit runner's transforms) ---
  mkdir -p "${RUN_DIR}/netlist" "${RUN_DIR}/sdf"
  python3 - "$REPO_ROOT" "$RUN_DIR" "$ROUTED_NETLIST" "$SDC_FILE" "$FROM_DIR" \
    "${SDF_CORNERS[@]}" <<'PYEOF'
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

repo, run_dir, netlist, sdc, acquire = (Path(p) for p in sys.argv[1:6])
corners = sys.argv[6:]
sys.path.insert(0, str(repo / "scripts"))
import run_silicon_assurance as rsa  # noqa: E402
from run_silicon_assurance import sram_output_delay  # noqa: E402

top = rsa.HDL_TOPLEVEL
macro_dir = repo / "rtl" / "vendor"
macros = sorted(macro_dir.glob("RM_*.v"))


def sha(path):
    return "sha256:" + hashlib.sha256(Path(path).read_bytes()).hexdigest()


text = Path(netlist).read_text(encoding="utf-8")
sim_text, renames, pruned = rsa.prepare_sim_netlist(text)
sim_path = run_dir / "netlist" / f"{top}.sim.v"
sim_path.write_text(sim_text, encoding="utf-8")
macro_types = sorted({r["cell_type"] for r in renames if r["kind"] == "macro"})
for mtype in macro_types:
    if not (macro_dir / f"{mtype}.v").is_file():
        sys.exit(f"FATAL: netlist instantiates macro {mtype} but {macro_dir / (mtype + '.v')} does not exist")
wrapper = run_dir / "netlist" / "macro-models.sim.v"
lines = ["// Generated by flow/run-post-layout-sdf-end-to-end.sh (issue #870) -- do not edit.",
         "// Scopes `define FUNCTIONAL to the unmodified vendor SRAM models only.",
         "`define FUNCTIONAL 1"]
lines += [sram_output_delay.core_model(m) if Path(m).name == sram_output_delay.CORE_FILE else f'`include "{m}"'
          for m in macros]
lines.append("`undef FUNCTIONAL")
owl = repo / "art" / f"{rsa.OWL_ARTWORK_CELL}.v"
if owl.is_file() and re.search(rf"\b{re.escape(rsa.OWL_ARTWORK_CELL)}\b", sim_text):
    lines.append(f'`include "{owl}"')
wrapper.write_text("\n".join(lines) + "\n", encoding="utf-8")

sdf_files = {}
for path in sorted(Path(acquire).rglob("*.sdf")):
    if "/final/sdf/" in str(path):
        sdf_files.setdefault(path.parent.name, path)
normal = {}
for corner in corners:
    src = sdf_files.get(corner)
    if src is None:
        sys.exit(f"FATAL: no SDF for corner {corner} under {acquire}")
    out, stats = rsa.normalize_sdf_text(src.read_text(encoding="utf-8"), renames)
    dst = run_dir / "sdf" / f"{corner}.normalized.sdf"
    dst.write_text(out, encoding="utf-8")
    normal[corner] = {"source": str(src), "source_sha256": sha(src), "normalized": str(dst),
                      "normalized_sha256": sha(dst), **stats}
report = {
    "netlist": {"source": str(netlist), "source_sha256": sha(netlist), "sim_netlist": str(sim_path),
                "sim_sha256": sha(sim_path), "physical_only_cells_pruned": pruned,
                "instance_renames": len(renames),
                "renames_by_kind": {k: sum(1 for r in renames if r["kind"] == k) for k in sorted({r["kind"] for r in renames})}},
    "macro_models": [str(m) for m in macros] + [str(wrapper)],
    "macro_types": macro_types,
    "sdc": {"source": str(sdc), "sha256": sha(sdc)},
    "transforms": "scripts/run_silicon_assurance.py prepare_sim_netlist / normalize_sdf_text (mirror flow/run-post-layout-sdf.sh)",
    "sdf": normal,
}
(run_dir / "prepare.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
print(f"   prepared {sim_path.name}: {pruned} physical-only cells pruned, {len(renames)} instance renames; "
      f"corners {corners}", file=sys.stderr)
PYEOF
  NETLIST_FOR_FV="${RUN_DIR}/netlist/${HDL_TOPLEVEL}.sim.v"
  MACRO_WRAPPER="${RUN_DIR}/netlist/macro-models.sim.v"
  if ! python3 "$HELPER" alignment --sdc "$SDC_FILE" > "${RUN_DIR}/alignment.json"; then
    echo "FATAL: could not derive the drive/sample alignment from ${SDC_FILE}." >&2
    exit 1
  fi
else
  CORNERS=("rtl")
  python3 - "$REPO_ROOT" "${RUN_DIR}/alignment.json" <<'PYEOF'
import json, sys
repo = sys.argv[1]
json.dump({"mode": "rtl"}, open(sys.argv[2], "w"))
PYEOF
fi

eval "$(python3 - "${RUN_DIR}/alignment.json" <<'PYEOF'
import json, sys
a = json.load(open(sys.argv[1]))
if "clock_period_ns" in a:
    print(f"export PE_ALIGN_CLK_PERIOD_NS={a['clock_period_ns']!r}")
    print(f"export PE_ALIGN_DRIVE_OFFSET_NS={a['drive_offset_ns']!r}")
    print(f"export PE_ALIGN_SAMPLE_OFFSET_NS={a['sample_offset_ns']!r}")
PYEOF
)"
if [ "$MODE" = "routed" ]; then
  echo "== alignment (from SDC): period ${PE_ALIGN_CLK_PERIOD_NS} ns, drive +${PE_ALIGN_DRIVE_OFFSET_NS} ns, sample +${PE_ALIGN_SAMPLE_OFFSET_NS} ns" >&2
fi

# --- One klt functional-verification request per (corner, case) -----------
write_fv_request() {  # <request.json> <normalized.sdf|-> <testcase>
  python3 - "$1" "$2" "$3" "${NETLIST_FOR_FV:-}" "${STDCELL_V:-}" "${UDP_V:-}" "${MACRO_WRAPPER:-}" \
    "$REPO_ROOT/verification" "$HDL_TOPLEVEL" "$BENCH_MODULE" "$MODE" "$REPO_ROOT" <<'PYEOF'
import json
import os
import sys

(request_path, sdf, testcase, netlist, stdcell, udp, macro, bench_dir, top, module, mode, repo) = sys.argv[1:13]
if mode == "routed":
    request_dir = os.path.dirname(request_path)
    sources = [os.path.relpath(netlist, request_dir), stdcell, udp, macro]
else:
    request = json.load(open(os.path.join(repo, "verification", "request-firmware-end-to-end.json"), encoding="utf-8"))
    base = os.path.join(repo, "verification")
    sources = [os.path.normpath(os.path.join(base, s)) for s in request["sources"]]
    options = request["options"]
request = {
    "schema": "klt.functional_verification.request/1",
    "engine": "icarus",
    "sources": sources,
    "hdl_toplevel": top,
    "testbench": {"module": module, "search_path": bench_dir, "testcase": testcase},
    "options": {
        "coverage": False,
        "timescale": ["1ns", "1ps"],
        "random_seed": 1,
    },
}
if mode == "routed":
    # The whole point: real post-route delays. corner "typ" picks the typ
    # member of each SDF min:typ:max triplet of the corner's own file.
    request["options"]["sdf"] = {"file": os.path.relpath(sdf, request_dir), "corner": "typ"}
else:
    request["options"]["defines"] = options.get("defines", {})
with open(request_path, "w", encoding="utf-8") as handle:
    json.dump(request, handle, indent=2)
    handle.write("\n")
PYEOF
}

GRADE_ARGS=()
if [ -n "$REFERENCE" ]; then GRADE_ARGS+=(--reference "$REFERENCE"); fi
if [ "$MODE" = "rtl" ]; then GRADE_ARGS+=(--rtl); fi
if [ "$MODE" = "routed" ]; then GRADE_ARGS+=(--prepare "${RUN_DIR}/prepare.json"); fi
AGGREGATE_ARGS=()
if [ -n "$REFERENCE" ]; then AGGREGATE_ARGS+=(--reference "$REFERENCE"); fi

run_cell() {  # run_cell <corner> <case> <test> <seq>
  local corner="$1" case_name="$2" test="$3" seq="$4"
  local run_dir="${RUN_DIR}/${corner}-${case_name}"
  mkdir -p "$run_dir"
  if [ "$MODE" = "routed" ]; then
    write_fv_request "${run_dir}/request.json" "${RUN_DIR}/sdf/${corner}.normalized.sdf" "$test"
  else
    write_fv_request "${run_dir}/request.json" - "$test"
  fi
  local report="${run_dir}/protocol-report.json"
  echo "== ${corner} / ${case_name} (${test}) ==" >&2
  local start_ts end_ts elapsed rc
  start_ts=$(date +%s)
  set +e
  if [ "$MODE" = "routed" ]; then
    PE_SDF_PROTOCOL_REPORT="$report" PE_SDF_CORNER="$corner" E2E_EVENT_LOG_DIR="$run_dir" \
      "$KLT" functional-verification "${run_dir}/request.json" --format json \
      > "${run_dir}/klt-functional-verification.json" 2> "${run_dir}/fv-console.txt"
    rc=$?
  else
    PE_SDF_PROTOCOL_REPORT="$report" E2E_EVENT_LOG_DIR="$run_dir" \
      "$KLT" functional-verification "${run_dir}/request.json" --format json \
      > "${run_dir}/klt-functional-verification.json" 2> "${run_dir}/fv-console.txt"
    rc=$?
  fi
  set -e
  end_ts=$(date +%s)
  elapsed=$((end_ts - start_ts))
  local publish_rc
  publish_rc="$(publish_results_xml "${run_dir}/klt-functional-verification.json" "${run_dir}/results_icarus.xml")"
  if [ "$publish_rc" -ne 0 ] && [ "$rc" -eq 0 ]; then
    echo "FATAL: klt exited 0 but its results XML was not published to ${run_dir}/results_icarus.xml (verification/results_report.py exit ${publish_rc})." >&2
  fi
  local entry_rc=0
  python3 "$HELPER" grade --case "$case_name" --corner "$corner" \
    --envelope "${run_dir}/klt-functional-verification.json" --rc "$rc" --report "$report" \
    --elapsed "$elapsed" --publish-rc "$publish_rc" "${GRADE_ARGS[@]+"${GRADE_ARGS[@]}"}" \
    --out "${RUN_DIR}/entries/$(printf '%03d' "$seq")-${corner}-${case_name}.json" || entry_rc=$?
  echo "   ${corner} / ${case_name}: klt rc=${rc} elapsed_s=${elapsed} grade_rc=${entry_rc}" >&2
}

# Case-major: every corner's CAN cells, then every corner's UART cells, so
# the cells the issue's acceptance names complete before the rest.
seq_no=0
pids=()
for case_name in "${CASES[@]}"; do
  for corner in "${CORNERS[@]}"; do
    seq_no=$((seq_no + 1))
    test="$(python3 "$HELPER" test --case "$case_name")"
    while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do wait -n || true; done
    run_cell "$corner" "$case_name" "$test" "$seq_no" &
    pids+=($!)
  done
done
wait || true

NORMALIZATION_ARGS=()
if [ "$MODE" = "routed" ]; then NORMALIZATION_ARGS+=(--prepare "${RUN_DIR}/prepare.json"); fi
if ! python3 "$HELPER" aggregate --entries-dir "${RUN_DIR}/entries" --corners "${CORNERS[@]}" \
    --cases "${CASES[@]}" --alignment "${RUN_DIR}/alignment.json" --mode "$MODE" \
    "${NORMALIZATION_ARGS[@]+"${NORMALIZATION_ARGS[@]}"}" "${AGGREGATE_ARGS[@]+"${AGGREGATE_ARGS[@]}"}" \
    --out "${RUN_DIR}/results.json"; then
  echo "FATAL: the end-to-end chain is not a pass at every (corner, case) -- see ${RUN_DIR}/results.json and the per-run fv-console.txt files under ${RUN_DIR}/." >&2
  exit 1
fi
