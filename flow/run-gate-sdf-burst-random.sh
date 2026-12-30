#!/usr/bin/env bash
#
# flow/run-gate-sdf-burst-random.sh -- issue #1098: the three-byte SPI mode-0
# burst bench and the seeded constrained-random regression on the frozen
# post-route netlist, zero-delay gate level and 3-corner SDF.
#
# Netlist, SDFs and SDC are the ones frozen under
# verification/records/post-layout-sdf-regression/artifacts/20261212-022000-420f513/.
# Acquisition, macro models, instance renames, SDF normalization and the SDC
# alignment are flow/run-post-layout-sdf.sh's own (unchanged: it is a hashed
# input of live records). That runner refuses to rename an instance any
# verification/*.py names, and a later RTL-only white-box bench names one, so
# it is run from a shadow tree that leaves those files out (they
# are listed in prepare.log; none is loaded by any run here).
#
# Usage: ./flow/run-gate-sdf-burst-random.sh <scratch-dir>
# <scratch-dir> must be new, empty or a previous run of this script, and lie inside the repository (results_report.py refuses to
# publish outside it); flow/post-layout-sdf/<name> is gitignored.
# Toolchain: klt and cocotb as the existing records name them (KLT_BIN);
# the wrappers need cocotb >= 2.1.
# Env: JOBS (default 2). The random-regression slice is fixed in
# verification/sdf_protocol_random.py.
# Results: <scratch-dir>/runs/<config>-<bench>/{request.json,
# klt-functional-verification.json,results_icarus.xml,protocol-report.json,
# random/}, and <scratch-dir>/summary.json. Exit 0 only if every run passed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ $# -eq 1 ] || { echo "usage: $0 <scratch-dir>" >&2; exit 2; }
# Refuse before touching anything: the scratch directory is inside the
# repository, and is new, empty, or one this runner marked as its own.
MARKER=".run-gate-sdf-burst-random"
OUT="$(realpath -m -- "$1")"
[[ "$OUT" == "$(realpath -- "$REPO_ROOT")"/?* ]] \
  || { echo "FATAL: ${OUT} is not inside ${REPO_ROOT}" >&2; exit 2; }
if [ -e "$OUT" ] && [ ! -f "${OUT}/${MARKER}" ]; then
  [ -d "$OUT" ] && [ -z "$(ls -A -- "$OUT")" ] \
    || { echo "FATAL: ${OUT} exists and is not a scratch directory of this runner" >&2; exit 2; }
fi
# Once a retry is accepted, even a toolchain/preparation failure must leave
# no previous verdict that could be mistaken for the result of this attempt.
mkdir -p "$OUT"
# Hold the run directory itself for the entire simulation and publication.
exec {run_lock}<"$OUT"
flock -n "$run_lock" || { echo "FATAL: ${OUT} already has an active run" >&2; exit 2; }
: > "${OUT}/${MARKER}"
rm -f -- "${OUT}/summary.json"
TOP=tt_um_2amlogic_protocol_emulator
FROZEN="${REPO_ROOT}/verification/records/post-layout-sdf-regression/artifacts/20261212-022000-420f513"
CORNERS=(nom_typ_1p20V_25C nom_slow_1p08V_125C nom_fast_1p32V_m40C)
export PDK_ROOT="${PDK_ROOT:-$HOME/share/pdk}"
# shellcheck source=./_klt.sh
source "${REPO_ROOT}/flow/_klt.sh"
klt_resolve
klt_require_verbs "functional-verification"

rm -rf "${OUT}/in" "${OUT}/shadow" "${OUT}/runs"
ACQ="${OUT}/in"; SHADOW="${OUT}/shadow"
mkdir -p "${ACQ}/tt_submission" "${ACQ}/GDS_logs/runs/frozen/final/sdc" \
  "${SHADOW}/flow" "${SHADOW}/verification" "${OUT}/runs"
cp "${FROZEN}/${TOP}.v" "${ACQ}/tt_submission/"
cp "${FROZEN}/${TOP}.sdc" "${ACQ}/GDS_logs/runs/frozen/final/sdc/"
for c in "${CORNERS[@]}"; do
  mkdir -p "${ACQ}/GDS_logs/runs/frozen/final/sdf/${c}"
  cp "${FROZEN}/${c}.sdf" "${ACQ}/GDS_logs/runs/frozen/final/sdf/${c}/${TOP}__${c}.sdf"
done
ln -s "${REPO_ROOT}/rtl" "${REPO_ROOT}/art" "${REPO_ROOT}/firmware" "${REPO_ROOT}/spec" "${SHADOW}/"
ln -s "${REPO_ROOT}/flow/run-post-layout-sdf.sh" "${REPO_ROOT}/flow/_klt.sh" "${SHADOW}/flow/"
for f in "${REPO_ROOT}"/verification/*; do
  if [[ "$f" == *.py ]] && grep -qE 'u_eng[0-9]_pm\.u_(sram|ren_drv)|u_prog_mem\.u_(sram|ren_drv)' "$f"; then
    echo "== left out of the shadow tree (names an SRAM instance): ${f##*/}" >&2
    continue
  fi
  # Copies, not links: verification/cocotb/ is a shim that locates the real
  # package relative to its own path and recurses through a symlink.
  [ "${f##*/}" = records ] || cp -R "$f" "${SHADOW}/verification/"
done
# Only the runner's preparation is wanted here, not its core-suite run (that
# bench is already recorded for this netlist): the stub declines every
# simulation, so the runner writes its netlist, normalized SDFs, alignment and
# per-corner requests and then exits non-zero by design.
cat > "${OUT}/klt-prepare-only" <<STUB
#!/usr/bin/env bash
[[ "\$1" == functional-verification && "\${2:-}" == *.json ]] && { echo '{}'; exit 1; }
exec "${KLT}" "\$@"
STUB
chmod +x "${OUT}/klt-prepare-only"
KLT_BIN="${OUT}/klt-prepare-only" "${SHADOW}/flow/run-post-layout-sdf.sh" --from "$ACQ" \
  > "${OUT}/prepare.log" 2>&1 || true
SDF_DIR="${SHADOW}/flow/post-layout-sdf"
for c in "${CORNERS[@]}"; do
  for f in "${SDF_DIR}/${c}/request.json" "${SDF_DIR}/sdf/${c}.normalized.sdf"; do
    [ -s "$f" ] || { echo "FATAL: preparation did not produce ${f}; see ${OUT}/prepare.log" >&2; exit 1; }
  done
done

# One request per (config, bench). "gate" = the frozen netlist, FUNCTIONAL
# cell and macro models, no SDF, no alignment.
python3 - "$REPO_ROOT" "$SDF_DIR" "$OUT" "${FROZEN}/${TOP}.v" "${CORNERS[@]}" <<'PYEOF'
import json, os, sys
repo, sdf_dir, out, raw_netlist, *corners = sys.argv[1:]
base = json.load(open(f"{sdf_dir}/{corners[0]}/request.json"))
cells = [os.path.normpath(os.path.join(sdf_dir, corners[0], s)) for s in base["sources"][1:3]]
for bench, module, seed in (("spi_burst", "sdf_protocol_spi_burst", 1),
                            ("random", "sdf_protocol_random", 20261009)):
    for config in ["gate", *corners]:
        run = f"{out}/runs/{config}-{bench}"
        os.makedirs(run)
        if config == "gate":
            req = {k: base[k] for k in ("schema", "engine", "hdl_toplevel")}
            req["sources"] = [raw_netlist, *cells,
                              *[f"{repo}/rtl/vendor/{n}.v" for n in (
                                  "RM_IHPSG13_1P_256x16_c2_bm_bist",
                                  "RM_IHPSG13_1P_core_behavioral_bm_bist")],
                              f"{repo}/art/tt_2am_owl_emblem.v"]
            req["options"] = {"coverage": False, "timescale": ["1ns", "1ps"],
                              "defines": {"FUNCTIONAL": "1"}}
        else:
            src = f"{sdf_dir}/{config}"
            req = json.load(open(f"{src}/request.json"))
            req["sources"] = [os.path.normpath(os.path.join(src, s)) for s in req["sources"]]
            req["options"]["sdf"]["file"] = os.path.relpath(
                os.path.normpath(os.path.join(src, req["options"]["sdf"]["file"])), run)
        req["options"]["random_seed"] = seed
        req["testbench"] = {"module": module, "search_path": f"{repo}/verification",
                            "testcase": None}
        json.dump(req, open(f"{run}/request.json", "w"), indent=2)
PYEOF

cat > "${OUT}/run-one.sh" <<'ONE'
#!/usr/bin/env bash
# run-one.sh <run-dir> : one klt run; SDF configs get the SDC alignment.
run="$1"; name="${run##*/}"
[[ "$name" == gate-* ]] && unset PE_ALIGN_CLK_PERIOD_NS PE_ALIGN_DRIVE_OFFSET_NS PE_ALIGN_SAMPLE_OFFSET_NS
start=$(date +%s)
PE_SDF_PROTOCOL_REPORT="${run}/protocol-report.json" RANDOM_REGRESSION_ARTIFACT_DIR="${run}/random" \
  "$KLT" functional-verification "${run}/request.json" --format json \
  > "${run}/klt-functional-verification.json" 2> "${run}/fv-console.txt"
rc=$?
echo "$rc" > "${run}/rc"
python3 "${REPO_ROOT}/verification/results_report.py" copy \
  --envelope "${run}/klt-functional-verification.json" \
  --output-envelope "${run}/klt-functional-verification.published.json" \
  "${run}/results_icarus.xml" || echo 1 > "${run}/publish-failed"
echo "== ${name} rc=${rc} elapsed_s=$(( $(date +%s) - start ))" >&2
ONE
eval "$(python3 -c '
import json,sys
a=json.load(open(sys.argv[1]))
for k,v in (("CLK_PERIOD","clock_period_ns"),("DRIVE_OFFSET","drive_offset_ns"),("SAMPLE_OFFSET","sample_offset_ns")):
    print(f"export PE_ALIGN_{k}_NS={a[v]!r}")
' "${SDF_DIR}/sdc/alignment.json")"
export KLT REPO_ROOT
printf '%s\n' "${OUT}"/runs/*-spi_burst "${OUT}"/runs/nom_*-random "${OUT}"/runs/gate-random \
  | xargs -P "${JOBS:-2}" -n 1 bash "${OUT}/run-one.sh"

python3 "${REPO_ROOT}/flow/grade_gate_sdf_burst_random.py" "$OUT"
