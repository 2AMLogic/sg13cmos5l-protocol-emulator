#!/usr/bin/env bash
#
# flow/_gate_level_run.sh -- the shared executable body of the two
# single-protocol gate-level runners, `run-ps2-gate-level.sh` and
# `run-ws2812-gate-level.sh`.
#
# SOURCE THIS FILE; DO NOT EXECUTE IT. Like flow/_klt.sh it defines
# functions and expects the caller's own `set -euo pipefail` to be already
# in effect -- it does not set its own, and nothing runs at source time. A
# runner sources it after its own `set -euo pipefail` and `REPO_ROOT` lines
# and calls `gate_level_run "$@"` as its last line, having set:
#
#   RUNNER     the runner's own path (${BASH_SOURCE[0]}), read for --help
#   REPO_ROOT  absolute repository root
#   SCRATCH    the runner's scratch directory (removed and recreated)
#   NETLIST    default gate-level netlist (--netlist overrides it)
#   MODULE     the cocotb test module, e.g. test_firmware_ps2
#   PROTOCOL   the protocol's name for the one FATAL message, e.g. PS/2
#
# Consolidated out of the two runners per issue #404: their 82-line
# executable bodies differed in 8 lines, every one a string literal
# (SCRATCH, MODULE, the --help sed range and the protocol name in two
# summary.json literals and one FATAL message). Everything below is that
# body verbatim, parameterised on the variables above; every FATAL message,
# exit code, the fault injection, the grading conditions and the
# summary.json schema are those of the runners it was copied out of. The
# golden-run condition (`g_ok`) is unchanged on purpose: it reads the
# runner's own counts and does not tell an executed testcase from a skipped
# one, the false-pass case recorded on issue #404 (2026-12-04); tightening
# it is a grading change with its own scope, and
# `scripts/check_test_results.py` is the independent check to run beside it.
#
# One runner FILE per protocol is kept on purpose: each experiment's live
# evidence record content-hashes its runner, so the files are not merged --
# only the body they execute is shared. flow/run-firmware-gate-level.sh and
# flow/run-reset-power-up-gate-level.sh are deliberately not served: they
# diverge substantially from these two (issue #404's scope note) and are
# hashed by their own live records.

# The variables the contract above names are assigned by the sourcing runner.
# shellcheck disable=SC2154

sha() { if command -v sha256sum >/dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d' ' -f1; }

run_bench() {  # run_bench <tag> <netlist>  -> prints counts, sets RC
  # shellcheck disable=SC2034  # tag names the run's directory; kept from the runners verbatim
  local tag="$1" nl="$2" dir="${SCRATCH}/${1}"
  mkdir -p "$dir"
  set +e
  (cd "$dir" && PYTHONPATH="${REPO_ROOT}/verification" make -f "${REPO_ROOT}/test/Makefile" \
      PWD="${REPO_ROOT}/test" GATES=yes GATE_LEVEL_NETLIST="$nl" \
      COCOTB_TEST_MODULES="$MODULE" SIM_BUILD="${dir}/sim_build") > "${dir}/console.txt" 2>&1
  RC=$?
  set -e
  python3 -I - "${dir}/results.xml" "$RC" <<'PYEOF'
import sys, xml.etree.ElementTree as ET
path, rc = sys.argv[1:3]
try:
    root = ET.parse(path).getroot()
except Exception:
    print(f"tests=0 failed=0 unparsed=1 rc={rc}"); sys.exit(0)
cases = list(root.iter("testcase"))
failed = [c for c in cases if c.find("failure") is not None or c.find("error") is not None]
print(f"tests={len(cases)} failed={len(failed)} unparsed=0 rc={rc}")
PYEOF
}

gate_level_run() {  # gate_level_run [--netlist FILE]
  export PDK_ROOT="${PDK_ROOT:-$HOME/share/pdk}"

  while [ $# -gt 0 ]; do
    case "$1" in
      --netlist) NETLIST="$2"; shift 2 ;;
      -h|--help) sed -n '2,/^set -euo pipefail$/p' "$RUNNER" | sed '$d'; exit 0 ;;
      *) echo "FATAL: unknown argument $1" >&2; exit 1 ;;
    esac
  done

  [ -f "$NETLIST" ] || { echo "FATAL: netlist ${NETLIST} not found." >&2; exit 1; }
  [ -f "${PDK_ROOT}/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/verilog/sg13cmos5l_stdcell.v" ] \
    || { echo "FATAL: PDK cell models not found under PDK_ROOT=${PDK_ROOT}." >&2; exit 1; }
  # shellcheck disable=SC2015  # either tool missing is fatal; kept from the runners verbatim
  command -v iverilog >/dev/null && command -v cocotb-config >/dev/null \
    || { echo "FATAL: iverilog and cocotb-config are required." >&2; exit 1; }

  rm -rf "$SCRATCH"; mkdir -p "$SCRATCH"
  MUTANT="${SCRATCH}/mutant-wait_cnt0-stuck0.v"
  python3 -I - "$NETLIST" "$MUTANT" <<'PYEOF'
import re, sys
src, dst = sys.argv[1:3]
text = open(src, encoding="utf-8").read()
# every input-pin connection (.A.., .B.., .S.. -- never .Q/.Y/.X/.D) to the net
pat = re.compile(r"(\.(?:A|B|C|D1|S|A_N|B_N|A1|A2|B1|B2)\d?)\(\\u_core\.wait_cnt\[0\] \)")
text, n = pat.subn(lambda m: m.group(1) + "(1'b0)", text)
if n == 0:
    sys.exit("FATAL: no combinational sink of \\u_core.wait_cnt[0] found to inject the fault")
open(dst, "w", encoding="utf-8").write(text)
print(f"fault injected: \\u_core.wait_cnt[0] stuck at 0 on {n} input pin(s)", file=sys.stderr)
PYEOF

  FAILED=0
  echo "== netlist: ${NETLIST} (sha256 $(sha "$NETLIST"))" >&2
  golden="$(run_bench pass "$NETLIST")"
  echo "PASS-RUN   ${MODULE}: ${golden}" >&2
  g_ok=1
  [[ "$golden" == *"unparsed=0"* && "$golden" == *"failed=0"* && "$golden" != *"tests=0 "* && "$golden" == *"rc=0" ]] || g_ok=0
  [ "$g_ok" -eq 1 ] || FAILED=1
  mutant="$(run_bench mutant "$MUTANT")"
  echo "MUTANT-RUN ${MODULE}: ${mutant}" >&2
  m_ok=1
  [[ "$mutant" == *"unparsed=0"* && "$mutant" != *"failed=0"* && "$mutant" != *"rc=0" ]] || m_ok=0
  [ "$m_ok" -eq 1 ] || FAILED=1

  python3 -I - "${SCRATCH}/summary.json" "$NETLIST" "$(sha "$NETLIST")" "$golden" "$g_ok" "$mutant" "$m_ok" "$MODULE" <<'PYEOF'
import json, sys
out, netlist, digest, golden, g_ok, mutant, m_ok, module = sys.argv[1:9]
json.dump({
    "netlist": netlist, "netlist_sha256": digest,
    "flow": "LibreLane (Tiny Tapeout gds workflow) netlist; Icarus+cocotb zero-delay simulation",
    "runs": [
        {"kind": "golden", "module": module, "result": golden, "as_required": g_ok == "1"},
        {"kind": "negative-control", "fault": "\\u_core.wait_cnt[0] stuck at 0",
         "module": module, "result": mutant, "as_required": m_ok == "1"},
    ],
}, open(out, "w"), indent=2)
PYEOF
  # shellcheck disable=SC2015  # not-as-required is the only other branch; kept from the runners verbatim
  [ "$FAILED" -eq 0 ] && echo "OK: the golden run passes and the negative control fails" >&2 \
    || { echo "FATAL: ${PROTOCOL} gate-level run not as required; see ${SCRATCH}" >&2; exit 1; }
}
