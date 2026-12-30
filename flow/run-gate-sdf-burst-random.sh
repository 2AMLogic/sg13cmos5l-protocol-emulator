#!/usr/bin/env bash
#
# flow/run-gate-sdf-burst-random.sh -- issue #1098: the three-byte SPI mode-0
# burst bench and the seeded constrained-random regression on the frozen
# post-route netlist, zero-delay gate level and 3-corner SDF.
#
# Netlist, SDFs and SDC are the ones frozen under
# verification/records/post-layout-sdf-regression/artifacts/20261212-022000-420f513/.
# flow/prepare_gate_sdf_burst_random.py prepares them and writes the requests.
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
export PDK_ROOT="${PDK_ROOT:-$HOME/share/pdk}"
# shellcheck source=./_klt.sh
source "${REPO_ROOT}/flow/_klt.sh"
klt_resolve
klt_require_verbs "functional-verification"

rm -rf "${OUT}/prepared" "${OUT}/runs"
python3 "${REPO_ROOT}/flow/prepare_gate_sdf_burst_random.py" "$OUT"

cat > "${OUT}/run-one.sh" <<'ONE'
#!/usr/bin/env bash
# run-one.sh <run-dir> : one klt run; SDF configs get the SDC alignment.
run="$1"; name="${run##*/}"
[[ "$name" == gate-* ]] && unset PE_ALIGN_CLK_PERIOD_NS PE_ALIGN_DRIVE_OFFSET_NS PE_ALIGN_SAMPLE_OFFSET_NS
start=$(date +%s)
PE_RUN_ID="$name" PE_SDF_PROTOCOL_REPORT="${run}/protocol-report.json" RANDOM_REGRESSION_ARTIFACT_DIR="${run}/random" \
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
# shellcheck source=/dev/null
source "${OUT}/prepared/alignment.env"
export KLT REPO_ROOT
printf '%s\0' "${OUT}"/runs/*-spi_burst "${OUT}"/runs/nom_*-random "${OUT}"/runs/gate-random \
  | xargs -0 -P "${JOBS:-2}" -n 1 bash "${OUT}/run-one.sh"

python3 "${REPO_ROOT}/flow/grade_gate_sdf_burst_random.py" "$OUT"
