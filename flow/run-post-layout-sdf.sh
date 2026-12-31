#!/usr/bin/env bash
#
# flow/run-post-layout-sdf.sh -- re-run this program's own committed cocotb
# bench (`verification/test_protocol_emulator.py`: the same file and test
# bodies, run through `verification/sdf_alignment.py` with the drive/sample
# alignment this runner enables, issue #106) against the
# **post-route gate-level netlist** of the current top, with real post-route
# delays back-annotated from the SDF files the Tiny Tapeout LibreLane flow
# (`gds` GitHub Actions workflow) emits -- the T1 checklist item 7
# ("post-layout verification") leg of this repo's evidence trail, per
# `manifests/design-evidence-tiers.md`: "the functional test suite re-run
# against the post-route gate-level netlist with back-annotated SDF timing".
#
# Where the artifacts come from: the `gds` workflow's LibreLane run. Its
# `tt_submission` artifact carries the final routed netlist (the byte-
# identical netlist the template's own zero-delay `gl_test` job compiles),
# and its `GDS_logs` artifact carries the LibreLane run directory, whose
# `runs/<name>/final/sdf/<corner>/` holds one IEEE-1497 SDF per PVT corner
# written by OpenSTA at the post-route (`stapostpnr`) stage. This script
# consumes exactly those two things and produces one `klt
# functional-verification` run per emitted SDF corner, each with
# `options.sdf` set -- the machine-checkable `environment.sdf.annotated:
# true` shape `klt signoff` grades item 7 on, never mistakable for the
# zero-delay regression the template's `gl_test` already covers.
#
# Same bench, offsets enabled by this runner, is the point (klt
# functional-verification's SDF contract): the coverage signal is "does the
# testbench's own pass/fail outcome change once real delay is present?". A
# test that passed zero-delay and fails annotated is a *finding* to record,
# not a harness bug.
#
# Drive/sample alignment (issue #106). The bench file itself is not edited,
# but it is not run raw either: it drives inputs in the same time step as the
# clock pin edge and reads outputs in that step, which is a race once the
# clock tree and output paths have real delay. The testbench module is
# therefore `sdf_alignment`, which imports the bench's tests unchanged and,
# when the three PE_ALIGN_* environment variables are set, (a) starts the
# clock at the SDC period, (b) applies every post-edge stimulus the SDC input
# delay after the pin edge and (c) samples every pin the SDC output delay
# before the next edge. This runner reads those three numbers from the gds
# run's own final SDC (`final/sdc/<top>.sdc`: `create_clock -period`, the
# uniform `set_input_delay`, the uniform `set_output_delay`) -- never from a
# constant here -- FAILS if the SDC is missing or the IO delays are not
# uniform, freezes the SDC and the derived `alignment.json` beside the
# netlist, and exports the variables to every klt run. The RTL requests never
# name `sdf_alignment`, so the RTL bench run is unchanged. The bench's one
# white-box test (`test_alu_flags_whitebox`, reads `u_core`, which a flattened
# netlist does not have) is reported SKIPPED by that module, never passed.
#
# Environment requirements (docs/environment.md, layout/toolchain.json):
#   - `klt` at the exact commit layout/toolchain.json pins (KLT_BIN
#     override honored). The SDF path needs klayout-tools' `functional-
#     verification` `options.sdf` support plus its Icarus SDF workarounds
#     (klayout-tools #962/#1004/#1056/#1619 era), so the pin must be at
#     1d964cf4 or later.
#   - Icarus Verilog >= 13.0 (options.sdf probes it: -ginterconnect does
#     not exist before 13.0).
#   - A resolvable `ihp-sg13cmos5l` PDK (klt pdk find): the request's
#     cell-model sources point into libs.ref/sg13cmos5l_stdcell/verilog/.
#     The stdcell models carry their specify blocks unconditionally (no
#     FUNCTIONAL define must be set -- klt rejects that combination), so
#     the timing branch of the cells is what simulates.
#   - `gh` (authenticated) for --run-id mode only; --from needs neither.
#
# Usage:
#   ./flow/run-post-layout-sdf.sh --run-id 35659983709            # all corners
#   ./flow/run-post-layout-sdf.sh --from <dir> nom_typ_1p20V_25C  # one corner
#   KLT_BIN=.venv/bin/klt ./flow/run-post-layout-sdf.sh --run-id 35659983709
#
# <dir> for --from is a directory holding an unpacked `tt_submission`
# artifact (with the routed `<top>.v` somewhere under it) and an unpacked
# `GDS_logs` artifact (with `final/sdf/<corner>/*.sdf` somewhere under it)
# -- exactly what `gh run download` leaves behind.
#
# Macro-backed designs (issue #102): when the routed netlist instantiates a
# hard macro (RM_IHPSG13_* SRAM), this runner (a) FAILS if any instantiated
# macro type lacks a committed model under rtl/vendor/ or the SDF lacks that
# macro's CELL block, (b) compiles the unmodified vendor models through a
# generated wrapper that scopes `define FUNCTIONAL to them alone, (c) renames
# the macro instance's escaped '.' identifier identically in netlist and SDF
# (Icarus INTERCONNECT limitation), and (d) removes the macro's SDF CELL block
# (Icarus cannot bind bus-bit IOPATHs to the model's vector path), recording
# it verbatim in the per-corner normalization report. The SRAM is therefore
# FUNCTIONALLY simulated, not timing-annotated; every other cell and net is
# annotated. See verification/records/post-layout-sdf-regression/.
#
# Writes flow/post-layout-sdf-results.json (gitignored; the evidence record
# under verification/records/post-layout-sdf-regression/artifacts/ freezes
# the bytes). Exits non-zero if any klt run fails, if any response's
# `environment.sdf.annotated` is not true, or if the regression itself
# fails -- an annotated run that silently fell back to zero delay is a
# FAILURE here, not a pass.
#
# Protocol suite (issue #217; opt-in, default off):
#   ./flow/run-post-layout-sdf.sh --suite protocols --from <dir> [corner ...]
#   ./flow/run-post-layout-sdf.sh --suite protocols --protocol spi --run-id <id>
# `--suite core` (the default) is everything above, unchanged. `--suite
# protocols` reuses the same acquisition, macro models, renames, SDF
# normalization and SDC alignment, then runs the committed UART TX, SPI
# (modes 0-3) and I2C write / repeated START / read / clock-stretch benches
# (verification/test_firmware_{uart,spi,i2c_sr}.py, byte-unchanged) through
# their wrappers verification/sdf_protocol_{uart_tx,spi,i2c_sr}.py, which
# align capture and peripherals to the routed delays and measure every
# output transition's pin delay (verification/sdf_protocol_alignment.py).
# `--protocol <name>` (repeatable: uart_tx, spi, i2c_sr) selects a subset;
# default all. One klt run per (corner, protocol), strictly one at a time,
# corner-major. Each run is graded by flow/post_layout_protocols.py (klt
# exit, environment.sdf.annotated true, every expected test passed and none
# missing or skipped, the wrapper's report present with its captures, no
# output transition at or after the observe point, nonzero pin delay seen,
# the required timing controls run and failed as required). Writes
# flow/post-layout-sdf-protocol-results.json (gitignored): the per-protocol,
# per-corner matrix, every run's entry, and the SRAM / pad / scope
# limitations. Exits non-zero unless every (corner, protocol) cell passed.
# The core results file is not written in this mode.
#
# Every klt run's JUnit report is published beside its envelope as
# results_icarus.xml through verification/results_report.py, which blanks the
# run host's `hostname` attribute (#789); the sibling *.published.json is
# klt's envelope with that report's path and digest. A run klt passed whose
# report cannot be published is a FAILURE.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRATCH_DIR="${REPO_ROOT}/flow/post-layout-sdf"
RESULTS_FILE="${REPO_ROOT}/flow/post-layout-sdf-results.json"
DOWNLOAD_DIR="${SCRATCH_DIR}/download"
PDK_VARIANT="ihp-sg13cmos5l"
CELL_LIBRARY="sg13cmos5l_stdcell"
HDL_TOPLEVEL="tt_um_2amlogic_protocol_emulator"
BENCH_MODULE="sdf_alignment"   # wraps test_protocol_emulator (issue #106)

# The corner set this script sweeps is not chosen here -- it is whatever
# the LibreLane flow itself emitted for this design (the `nom_*` corners of
# `final/sdf/`), discovered from the downloaded artifacts. These defaults
# are only the fallback listing for --help readability and for the error
# message when discovery finds nothing.
EXPECTED_CORNERS="nom_typ_1p20V_25C nom_slow_1p08V_125C nom_fast_1p32V_m40C"

# shellcheck source=./_klt.sh
source "${REPO_ROOT}/flow/_klt.sh"

klt_resolve
# Required-command check: fail loudly naming the missing verb, never skip
# silently.
klt_require_verbs "functional-verification"

RUN_ID_ARG=""
FROM_DIR=""
CORNERS=()
SUITE="core"
PROTOCOL_ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --run-id)
      RUN_ID_ARG="$2"; shift 2 ;;
    --from)
      FROM_DIR="$2"; shift 2 ;;
    --suite)
      SUITE="$2"; shift 2 ;;
    --protocol)
      PROTOCOL_ARGS+=("$2"); shift 2 ;;
    -h|--help)
      sed -n '2,120p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *)
      CORNERS+=("$1"); shift ;;
  esac
done

case "$SUITE" in
  core)
    if [ "${#PROTOCOL_ARGS[@]}" -ne 0 ]; then
      echo "FATAL: --protocol needs --suite protocols (the core suite runs the core bench only)." >&2
      exit 1
    fi ;;
  protocols)
    # Validate the selection before any download or normalization.
    PROTOCOL_HELPER="${REPO_ROOT}/flow/post_layout_protocols.py"
    SELECT_ARGS=()
    for p in "${PROTOCOL_ARGS[@]+"${PROTOCOL_ARGS[@]}"}"; do SELECT_ARGS+=(--protocol "$p"); done
    PROTOCOLS_TEXT="$(python3 "$PROTOCOL_HELPER" select "${SELECT_ARGS[@]+"${SELECT_ARGS[@]}"}")" || exit 1
    read -r -a PROTOCOLS <<< "$(echo $PROTOCOLS_TEXT)"
    ;;
  *)
    echo "FATAL: --suite must be 'core' (default) or 'protocols', got '${SUITE}'." >&2
    exit 1 ;;
esac

if [ -z "$RUN_ID_ARG" ] && [ -z "$FROM_DIR" ]; then
  echo "FATAL: exactly one of --run-id <gds-workflow-run-id> or --from <downloaded-artifacts-dir> is required." >&2
  exit 1
fi
if [ -n "$RUN_ID_ARG" ] && [ -n "$FROM_DIR" ]; then
  echo "FATAL: --run-id and --from are mutually exclusive." >&2
  exit 1
fi

# --- Resolve the PDK (cell-model sources live under libs.ref) ------------
# Also exports PDK_ROOT and sets (unused here) PDK_ARGS -- see _klt.sh's
# klt_export_pdk_root comment for why this runner accepts that new export
# even though, unlike the other two runners, it never drives the
# docker-wrapped openroad and has no mount to satisfy (issue #47).
klt_export_pdk_root "$PDK_VARIANT"
STDCELL_V="${PDK_ROOT_RESOLVED}/${PDK_VARIANT}/libs.ref/${CELL_LIBRARY}/verilog/${CELL_LIBRARY}.v"
# The UDP primitives file drops the _stdcell suffix in IHP's libs.ref
# layout (sg13cmos5l_udp.v, not sg13cmos5l_stdcell_udp.v) -- the same file
# the TT template's test/Makefile GL branch compiles.
UDP_V="${PDK_ROOT_RESOLVED}/${PDK_VARIANT}/libs.ref/${CELL_LIBRARY}/verilog/sg13cmos5l_udp.v"
for model in "$STDCELL_V" "$UDP_V"; do
  if [ ! -f "$model" ]; then
    echo "FATAL: cell model ${model} not found under the resolved PDK root ${PDK_ROOT_RESOLVED}." >&2
    exit 1
  fi
done

mkdir -p "$SCRATCH_DIR"

# --- Acquire the artifacts ------------------------------------------------
if [ -n "$RUN_ID_ARG" ]; then
  echo "== downloading gds artifacts for run ${RUN_ID_ARG} ==" >&2
  rm -rf "$DOWNLOAD_DIR"
  mkdir -p "$DOWNLOAD_DIR"
  gh run download "$RUN_ID_ARG" -R 2AMLogic/sg13cmos5l-protocol-emulator \
    -n tt_submission -D "${DOWNLOAD_DIR}/tt_submission"
  gh run download "$RUN_ID_ARG" -R 2AMLogic/sg13cmos5l-protocol-emulator \
    -n GDS_logs -D "${DOWNLOAD_DIR}/GDS_logs"
  ACQUIRE_DIR="$DOWNLOAD_DIR"
else
  ACQUIRE_DIR="$FROM_DIR"
fi

# The tt_submission artifact also carries the template's RTL copy under
# src/<top>.v; the routed netlist is the copy NOT under a `/src/` directory.
ROUTED_NETLIST="$(find "$ACQUIRE_DIR" -path "*tt_submission*" -not -path "*/src/*" -name "${HDL_TOPLEVEL}.v" -type f | sort | head -1)"
if [ -z "$ROUTED_NETLIST" ]; then
  echo "FATAL: routed netlist ${HDL_TOPLEVEL}.v not found under ${ACQUIRE_DIR} (expected the tt_submission artifact's copy)." >&2
  exit 1
fi

# Freeze the swept netlist once, next to the per-corner runs (every corner
# loads byte-identical netlist content by construction -- the same argument
# flow/run-sta-corner-sweep.sh makes for its one fixed netlist).
mkdir -p "${SCRATCH_DIR}/netlist" "${SCRATCH_DIR}/sdf"
cp "$ROUTED_NETLIST" "${SCRATCH_DIR}/netlist/${HDL_TOPLEVEL}.v"
NETLIST_FOR_FV="${SCRATCH_DIR}/netlist/${HDL_TOPLEVEL}.v"

# --- Macro models (issue #102) --------------------------------------------
# The current design instantiates hard macros (the RM_IHPSG13_* SRAM) that the
# standard-cell models do not define. Every macro cell type the routed netlist
# instantiates MUST resolve to a committed behavioural/timing model under
# rtl/vendor/ (byte-hashed by the evidence record); a missing model is a
# FATAL here, never a silent blackbox.
#
# Functional vs timing coverage of the macro: the vendor wrapper's non-
# FUNCTIONAL branch drives the SRAM through $setuphold *delayed-signal*
# nets (A_CLK_DELAY, ...), which Icarus 13.0 never drives -- the macro
# would be inert (observed: every pin reads 0). The FUNCTIONAL branch is the
# working behavioural model, but klt rejects options.defines.FUNCTIONAL
# together with options.sdf (it would strip the std-cell specify blocks the
# SDF annotates). So the macro models are compiled via a generated wrapper
# source (netlist/macro-models.sim.v) that `define FUNCTIONAL, `includes the
# unmodified vendor files by absolute path, then `undef FUNCTIONAL -- the
# define is scoped to the macro files only, std cells keep their specify
# blocks. The macro's own SDF CELL block has no modpath to bind to, so the SDF
# normalization below moves its clock-to-DOUT delays, bit by bit, onto 16
# buffers at the core model's output (flow/sram_output_delay.py). Without them
# the SRAM answers in zero time and its data can beat the clock to a flip-flop
# (found on the first 1,024-word layout). The macro's TIMINGCHECKs are not
# simulated; static timing checks them.
VENDOR_DIR="${REPO_ROOT}/rtl/vendor"
MACRO_TYPES="$(grep -oE '^[[:space:]]*RM_[A-Za-z0-9_]+' "$NETLIST_FOR_FV" | tr -d ' \t' | sort -u || true)"
MACRO_SOURCES=()
if [ -n "$MACRO_TYPES" ]; then
  for mtype in $MACRO_TYPES; do
    if [ ! -f "${VENDOR_DIR}/${mtype}.v" ]; then
      echo "FATAL: routed netlist instantiates macro '${mtype}' but ${VENDOR_DIR}/${mtype}.v (its simulation model) does not exist." >&2
      exit 1
    fi
  done
  # The wrapper model instantiates a core model; include every vendored model.
  for mfile in "${VENDOR_DIR}"/RM_*.v; do
    [ -f "$mfile" ] || { echo "FATAL: no macro models under ${VENDOR_DIR}." >&2; exit 1; }
    MACRO_SOURCES+=("$mfile")
  done
  MACRO_WRAPPER="${SCRATCH_DIR}/netlist/macro-models.sim.v"
  {
    echo "// Generated by flow/run-post-layout-sdf.sh (issue #102) -- do not edit."
    echo "// Scopes \`define FUNCTIONAL to the unmodified vendor SRAM models only."
    echo "\`define FUNCTIONAL 1"
    for mfile in "${MACRO_SOURCES[@]}"; do
      if [ "$(basename "$mfile")" = "RM_IHPSG13_1P_core_behavioral_bm_bist.v" ]; then
        python3 "${REPO_ROOT}/flow/sram_output_delay.py" "$mfile"
      else
        echo "\`include \"${mfile}\""
      fi
    done
    echo "\`undef FUNCTIONAL"
    if grep -qE '^[[:space:]]*tt_2am_owl_emblem[[:space:]]' "$NETLIST_FOR_FV"; then
      echo "\`include \"${REPO_ROOT}/art/tt_2am_owl_emblem.v\""
    fi
  } > "$MACRO_WRAPPER"
  MACRO_VENDOR_FILES=("${MACRO_SOURCES[@]}")
  MACRO_SOURCES=("$MACRO_WRAPPER")
  echo "== macro types in netlist: ${MACRO_TYPES//$'\n'/ }; models: ${MACRO_VENDOR_FILES[*]} (via ${MACRO_WRAPPER})" >&2
fi

declare -a SDF_CORNERS=()
while IFS= read -r sdf_path; do
  corner="$(basename "$(dirname "$sdf_path")")"
  cp "$sdf_path" "${SCRATCH_DIR}/sdf/${corner}.sdf"
  SDF_CORNERS+=("$corner")
done < <(find "$ACQUIRE_DIR" -path "*final/sdf/*" -name "*.sdf" -type f | sort)

if [ "${#SDF_CORNERS[@]}" -eq 0 ]; then
  echo "FATAL: no final/sdf/*.sdf found under ${ACQUIRE_DIR} (expected the GDS_logs artifact's runs/*/final/sdf/<corner>/ files: ${EXPECTED_CORNERS})." >&2
  exit 1
fi

if [ "${#CORNERS[@]}" -eq 0 ]; then
  CORNERS=("${SDF_CORNERS[@]}")
fi

echo "== swept netlist: ${NETLIST_FOR_FV}" >&2
echo "== sdf corners: ${CORNERS[*]}" >&2

# --- Drive/sample alignment from the run's own SDC (issue #106) -----------
# The external environment LibreLane's STA signed this netlist off against:
# clock period, input delay, output delay. Read from the final SDC of the
# same gds run the netlist and SDFs come from, frozen beside them, and
# exported to the sdf_alignment testbench module (see the header). Fails if
# the SDC is absent, has no clk period, or carries non-uniform IO delays (a
# per-pin delay would need a per-pin offset, which the module does not model).
SDC_FILE="$(find "$ACQUIRE_DIR" -path "*final/sdc/*" -name "${HDL_TOPLEVEL}.sdc" -type f | sort | head -1)"
if [ -z "$SDC_FILE" ]; then
  echo "FATAL: final/sdc/${HDL_TOPLEVEL}.sdc not found under ${ACQUIRE_DIR} (expected in the GDS_logs artifact): no constraint to align the bench to." >&2
  exit 1
fi
mkdir -p "${SCRATCH_DIR}/sdc"
cp "$SDC_FILE" "${SCRATCH_DIR}/sdc/${HDL_TOPLEVEL}.sdc"
ALIGNMENT_JSON="${SCRATCH_DIR}/sdc/alignment.json"
eval "$(python3 - "${SCRATCH_DIR}/sdc/${HDL_TOPLEVEL}.sdc" "$ALIGNMENT_JSON" <<'PYEOF'
import json
import os
import re
import sys

sdc_path, out_path = sys.argv[1:3]
text = open(sdc_path, encoding="utf-8").read()
clocks = re.findall(r"create_clock\s+-name\s+(\S+)\s+-period\s+([0-9.]+)\s+\[get_ports\s+\{?clk\}?\]", text)
if len(clocks) != 1:
    sys.exit(f"FATAL: expected exactly one create_clock on port clk in {sdc_path}, found {clocks}")
period = float(clocks[0][1])
ins = re.findall(r"set_input_delay\s+([0-9.]+)\s+-clock\s+\[get_clocks\s+\{?clk\}?\]\s+-add_delay\s+\[get_ports\s+\{([^}]+)\}\]", text)
outs = re.findall(r"set_output_delay\s+([0-9.]+)\s+-clock\s+\[get_clocks\s+\{?clk\}?\]\s+-add_delay\s+\[get_ports\s+\{([^}]+)\}\]", text)
if not ins or not outs:
    sys.exit(f"FATAL: {sdc_path} has no set_input_delay or no set_output_delay on clk")
in_vals = sorted({float(v) for v, _ in ins})
out_vals = sorted({float(v) for v, _ in outs})
if len(in_vals) != 1 or len(out_vals) != 1:
    sys.exit(f"FATAL: non-uniform IO delays in {sdc_path}: inputs {in_vals}, outputs {out_vals}")
# PE_SDF_CLOCK_NS: the clock to simulate, in ns (DR 0037; the layout is built
# for 16.6667 ns, the firmware benches grade nanoseconds at 20). The SDC's
# input and output delays keep their share of the period. Without it the clock
# is the SDC's own, rounded down to a whole even number of ps so that both
# half periods are whole; never slower than asked for.
sdc = {"clock_period_ns": period, "input_delay_ns": in_vals[0], "output_delay_ns": out_vals[0]}
wanted = float(os.environ.get("PE_SDF_CLOCK_NS") or period)
clock = int(wanted * 500 + 1e-6) * 2 / 1000
if clock != period:
    in_vals = [round(in_vals[0] * clock / period, 3)]
    out_vals = [round(out_vals[0] * clock / period, 3)]
    period = clock
drive, sample = in_vals[0], round(period - out_vals[0], 3)
# PE_SDF_DRIVE_NS: apply the inputs later than the SDC's input delay, which is
# stricter for the chip's inputs. The protocol suite's models read the pins
# 1 ns before they drive, so on a layout whose slow outputs settle after
# (input delay - 1 ns) they need it; never earlier than the SDC's delay.
if os.environ.get("PE_SDF_DRIVE_NS"):
    drive = float(os.environ["PE_SDF_DRIVE_NS"])
    if drive < in_vals[0]:
        sys.exit(f"FATAL: PE_SDF_DRIVE_NS {drive} is earlier than the SDC's input delay {in_vals[0]}")
if not 0 <= drive < sample < period:
    sys.exit(f"FATAL: derived alignment drive={drive} sample={sample} period={period} is not 0 <= drive < sample < period")
doc = {
    "source": "final/sdc/<top>.sdc of the gds run (frozen beside this file)",
    "sdc": sdc,
    "clock_period_ns": period,
    "input_delay_ns": in_vals[0],
    "input_delay_ports": sorted(p for _, p in ins),
    "output_delay_ns": out_vals[0],
    "output_delay_ports": sorted(p for _, p in outs),
    "drive_offset_ns": drive,
    "sample_offset_ns": sample,
    "rule": "drive = input delay, or PE_SDF_DRIVE_NS if later; sample = period - output delay; tests start the clock at clock_period_ns, with the SDC's delays as the same share of the period",
}
with open(out_path, "w", encoding="utf-8") as handle:
    json.dump(doc, handle, indent=2)
    handle.write("\n")
print(f"PE_ALIGN_CLK_PERIOD_NS={period!r}")
print(f"PE_ALIGN_DRIVE_OFFSET_NS={drive!r}")
print(f"PE_ALIGN_SAMPLE_OFFSET_NS={sample!r}")
PYEOF
)"
if [ -z "${PE_ALIGN_CLK_PERIOD_NS:-}" ]; then
  echo "FATAL: could not derive the drive/sample alignment from ${SDC_FILE}." >&2
  exit 1
fi
export PE_ALIGN_CLK_PERIOD_NS PE_ALIGN_DRIVE_OFFSET_NS PE_ALIGN_SAMPLE_OFFSET_NS
echo "== alignment (from SDC): period ${PE_ALIGN_CLK_PERIOD_NS} ns, drive +${PE_ALIGN_DRIVE_OFFSET_NS} ns, sample +${PE_ALIGN_SAMPLE_OFFSET_NS} ns" >&2

# --- Macro-instance rename (Icarus INTERCONNECT limitation) ----------------
# Flattening leaves the SRAM instance named by an escaped identifier holding
# the SDF divider ('\u_prog_mem.u_sram ' in the netlist, 'u_prog_mem\.u_sram'
# in the SDF). klt rejects such an SDF outright (Icarus upstream limitation:
# its INTERCONNECT splitter ignores the backslash escape and vvp aborts).
# The runner therefore derives, for each MACRO instance only, a divider-free
# name ('.' -> '_') and applies the SAME textual rename to the simulated
# netlist copy and to every SDF. It is a pure identifier rename: no delay,
# connection or cell type changes. The frozen originals (netlist/ and
# sdf/<corner>.sdf) stay byte-identical to the LibreLane artifacts; the
# renamed netlist is netlist/<top>.sim.v and the per-corner
# normalization report records the rename and the occurrence counts. The
# bench never references this hierarchy name (checked below).
#
# Issue #173 extends the same rename to STANDARD-CELL instances that carry
# a user-given name inside a flattened submodule (the first is the A_REN
# drive buffer `\u_prog_mem.u_ren_drv `, which rtl/protocol_program_memory.v
# instantiates by name for the LibreLane flow): the INTERCONNECT limitation
# is the same, so is the fix. Those entries carry "kind": "stdcell" and are
# never treated as macros (their SDF CELL blocks stay and are annotated).
# The flow's own tie cells on the macro's constant inputs
# (`\u_prog_mem.u_sram_<n> `) match too and are renamed the same way; they
# have no SDF entry left after the all-zero drop below, which is allowed
# for a standard cell (recorded as sdf_occurrences 0), never for a macro.
SIM_NETLIST="${SCRATCH_DIR}/netlist/${HDL_TOPLEVEL}.sim.v"
MACRO_RENAME_JSON="${SCRATCH_DIR}/netlist/macro-rename.json"
python3 - "$NETLIST_FOR_FV" "$SIM_NETLIST" "$MACRO_RENAME_JSON" "$REPO_ROOT/verification" <<'PYEOF'
import glob
import json
import re
import sys

src, dst, report, bench_dir = sys.argv[1:5]
text = open(src, encoding="utf-8").read()
inst_re = re.compile(r"^[ \t]*(RM_[A-Za-z0-9_]+)[ \t]+\\([^ \t]+)[ \t]", re.M)
stdcell_re = re.compile(r"^[ \t]*(sg13cmos5l_[A-Za-z0-9_]+)[ \t]+\\([^ \t]+)[ \t]", re.M)
renames = []
for kind, regex in (("macro", inst_re), ("stdcell", stdcell_re)):
    for m in regex.finditer(text):
        mtype, name = m.group(1), m.group(2)
        if "." in name:
            safe = name.replace(".", "_")
            if safe in text:
                sys.exit(f"FATAL: sanitized {kind} instance name {safe!r} already occurs in the netlist")
            renames.append({"kind": kind, "cell_type": mtype, "instance": name, "sim_instance": safe})
# The benches that can run on this netlist: the sdf_* modules and everything
# they import from verification/, however indirectly.
benches, todo = set(), glob.glob(bench_dir + "/sdf_*.py")
while todo:
    path = todo.pop()
    if path in benches:
        continue
    benches.add(path)
    for mod in re.findall(r"^\s*(?:from|import)\s+(\w+)", open(path, encoding="utf-8").read(), re.M):
        todo += glob.glob(f"{bench_dir}/{mod}.py")
if len(benches) < 2:
    sys.exit("FATAL: no sdf_* bench found to check for macro instance names")
for r in renames:
    for path in sorted(benches):
        if r["instance"] in open(path, encoding="utf-8").read():
            sys.exit(f"FATAL: bench {path} references macro instance {r['instance']!r}; rename would change its meaning")
    text, n = re.subn(re.escape("\\" + r["instance"]) + r"(?=[ \t])", r["sim_instance"], text)
    r["netlist_occurrences"] = n
    if n == 0:
        sys.exit(f"FATAL: macro instance {r['instance']!r} not rewritten in netlist")
open(dst, "w", encoding="utf-8").write(text)
json.dump({"renames": renames}, open(report, "w"), indent=2)
print(f"   instance renames: {[(r['kind'], r['instance'], r['sim_instance']) for r in renames]}", file=sys.stderr)
PYEOF
NETLIST_FOR_FV="$SIM_NETLIST"

# --- Normalize each frozen SDF for Icarus 13.0 annotation -----------------
# Two documented, mechanically-audited transforms, neither of which touches
# any nonzero delay (see the normalization report written beside each file):
#
#  1. Header VOLTAGE/PROCESS/TEMPERATURE triplets like `1.200::1.200`
#     (OpenSTA write_sdf omits the typ member) get the typ member filled
#     in -- under `iverilog -T typ` the empty member makes Icarus report
#     `SDF ERROR: Chosen value not defined` and klt (correctly) fails the
#     run. These header fields are documentary, not delays.
#  2. INTERCONNECT entries whose every delay-triplet member is exactly
#     zero are dropped. Icarus cannot insert an intermodpath whose
#     top-level-port endpoint is driven through a netlist `assign` alias
#     (`SDF ERROR: Could not find intermodpath!`), which is exactly the
#     shape a flow's inserted tie cells produce on constant outputs -- and
#     an all-zero entry models no delay, so dropping it cannot change any
#     simulated timing. Every entry dropped is recorded verbatim in the
#     per-corner normalization report.
for corner in "${SDF_CORNERS[@]}"; do
  python3 - "${SCRATCH_DIR}/sdf/${corner}.sdf" \
    "${SCRATCH_DIR}/sdf/${corner}.normalized.sdf" \
    "${SCRATCH_DIR}/sdf/${corner}.normalization.json" \
    "$MACRO_RENAME_JSON" "${REPO_ROOT}/flow" <<'PYEOF'
import json
import re
import sys

src_path, dst_path, report_path, rename_path, repo_flow = sys.argv[1:6]
renames = json.load(open(rename_path, encoding="utf-8"))["renames"]
header_re = re.compile(r"^(\s*\((?:VOLTAGE|PROCESS|TEMPERATURE)\s+.?)((-?\d+(?:\.\d+)?)::(-?\d+(?:\.\d+)?))(.*)$")
triplet_re = re.compile(r"\(\s*([0-9.]+)\s*:\s*([0-9.]+)\s*:\s*([0-9.]+)\s*\)")
interconnect_re = re.compile(r"^(\s*\(INTERCONNECT\s+\S+\s+\S+\s+)(\(.*\))(\s*\)\s*)$")

def all_zero(delay_text):
    nums = [float(n) for n in triplet_re.findall(delay_text) for n in n]
    triplets = triplet_re.findall(delay_text)
    if not triplets:
        return False
    return all(float(m) == 0.0 for t in triplets for m in t)

header_filled = 0
dropped = []
kept_lines = []
with open(src_path, encoding="utf-8") as handle:
    for line in handle:
        m = header_re.match(line)
        if m:
            header_filled += 1
            line = f"{m.group(1)}{m.group(3)}:{m.group(3)}:{m.group(4)}{m.group(5)}\n"
            kept_lines.append(line)
            continue
        m = interconnect_re.match(line)
        if m and all_zero(m.group(2)):
            dropped.append(m.group(0).strip())
            continue
        kept_lines.append(line)

# Macro CELL blocks (issue #102 finding): Icarus 13.0 cannot annotate the
# macro's IOPATH entries. Its parser rejects the bus-bit port spelling
# `A_DOUT[0]` outright, and the escaped spelling parses but fails with
# "Unable to match ModPath A_CLK -> A_DOUT[0]" because the vendor model
# declares one whole-vector edge-sensitive `*>` path. Left in place either
# makes klt (correctly) reject the SDF. The block is replaced here by one CELL
# per output buffer of the simulated core model, carrying the same rise and
# fall delays (flow/sram_output_delay.py); it is also preserved verbatim in
# this normalization report. Its TIMINGCHECK entries are dropped and counted.
sys.path.insert(0, repo_flow)
import sram_output_delay
sim_names = {r["instance"].replace(".", "\\."): r["sim_instance"] for r in renames}
macro_cell_types = {r["cell_type"] for r in renames if r.get("kind", "macro") == "macro"}
macro_blocks = []
lines = "".join(kept_lines).split("\n")
out_lines = []
i = 0
while i < len(lines):
    if lines[i].strip() == "(CELL" and i + 1 < len(lines):
        m = re.match(r'\s*\(CELLTYPE\s+"([^"]+)"\)', lines[i + 1])
        if m and (m.group(1) in macro_cell_types or m.group(1).startswith("RM_")):
            indent = lines[i][: len(lines[i]) - len(lines[i].lstrip())]
            j = i + 1
            while lines[j] != indent + ")":
                j += 1
            block = lines[i : j + 1]
            macro_blocks.append({
                "cell_type": m.group(1),
                "instance_line": lines[i + 2].strip(),
                "output_delays_annotated": sram_output_delay.BITS,
                "iopath_entries_dropped": sum(1 for b in block if b.strip().startswith("(IOPATH")) - sram_output_delay.BITS,
                "timingcheck_entries_dropped": sum(1 for b in block if re.match(r"\s*\((SETUP|HOLD|SETUPHOLD|WIDTH|PERIOD|RECOVERY|REMOVAL)\b", b)),
                "verbatim": block,
            })
            sdf_name = re.match(r"\s*\(INSTANCE\s+(\S+)\)", lines[i + 2]).group(1)
            out_lines += sram_output_delay.sdf_cells(block, sim_names.get(sdf_name, sdf_name))
            i = j + 1
            continue
    out_lines.append(lines[i])
    i += 1
out_text = "\n".join(out_lines)
for mt in sorted(macro_cell_types):
    if not any(b["cell_type"] == mt for b in macro_blocks):
        sys.exit(f"FATAL: {src_path} has no CELL block for macro {mt}: the SDF carries no macro timing at all")
for r in renames:
    # SDF spelling of the escaped identifier: the divider is backslash-escaped.
    sdf_name = r["instance"].replace(".", "\\.")
    out_text, n = re.subn(re.escape(sdf_name) + r"(?![A-Za-z0-9_$])", r["sim_instance"], out_text)
    r["sdf_occurrences"] = n
    # A standard cell may have no surviving SDF entry at all (the flow's
    # tie cells on the macro's constant inputs, `\u_prog_mem.u_sram_<n> `,
    # whose only INTERCONNECTs are the all-zero ones dropped above); the
    # rename then has nothing to do there and the count is recorded as 0.
    if n == 0 and r.get("kind", "macro") == "macro":
        sys.exit(f"FATAL: macro instance {sdf_name!r} not found in {src_path}: SDF does not annotate the macro")
with open(dst_path, "w", encoding="utf-8") as handle:
    handle.write(out_text)
report = {
    "source": src_path,
    "header_triplets_typ_filled": header_filled,
    "zero_delay_interconnects_dropped": len(dropped),
    "dropped_entries": dropped,
    "macro_instance_renames": renames,
    "macro_cell_blocks_dropped": macro_blocks,
}
with open(report_path, "w", encoding="utf-8") as handle:
    json.dump(report, handle, indent=2)
    handle.write("\n")
print(f"   normalized {src_path}: header_triplets_filled={header_filled} zero_delay_interconnects_dropped={len(dropped)}")
PYEOF
done

# --- The klt functional-verification request (both suites) ---------------
# write_fv_request <request.json> <normalized.sdf> <testbench-module>: the
# one request shape every run uses; only the testbench module differs
# between the core suite (sdf_alignment) and the protocol suite.
write_fv_request() {
  python3 - "$1" "$NETLIST_FOR_FV" "$2" "$STDCELL_V" "$UDP_V" \
    "$REPO_ROOT/verification" "$HDL_TOPLEVEL" "$3" "${MACRO_SOURCES[@]+"${MACRO_SOURCES[@]}"}" <<'PYEOF'
import json
import os
import sys

(request_path, netlist_abs, sdf_abs, stdcell_abs, udp_abs,
 bench_dir, hdl_toplevel, bench_module) = sys.argv[1:9]
macro_sources = sys.argv[9:]
request_dir = os.path.dirname(request_path)
netlist_rel = os.path.relpath(netlist_abs, request_dir)
sdf_rel = os.path.relpath(sdf_abs, request_dir)

request = {
    "schema": "klt.functional_verification.request/1",
    "engine": "icarus",
    "sources": [
        netlist_rel,
        stdcell_abs,   # specify blocks unconditional in the IHP models
        udp_abs,
        *macro_sources,   # SRAM macro models (rtl/vendor), issue #102
    ],
    "hdl_toplevel": hdl_toplevel,
    "testbench": {
        # The SAME committed bench the RTL request drives (its tests, via
        # the sdf_alignment wrapper, issue #106) -- resolved by path so this
        # request can live in the sweep scratch dir.
        "module": bench_module,
        "search_path": bench_dir,
        "testcase": None,
    },
    "options": {
        "coverage": False,
        "timescale": ["1ns", "1ps"],
        "random_seed": 1,
        # The whole point: real post-route delays. corner "typ" picks the
        # typ member of each SDF min:typ:max triplet (iverilog -T typ).
        "sdf": {"file": sdf_rel, "corner": "typ"},
    },
}
with open(request_path, "w", encoding="utf-8") as handle:
    json.dump(request, handle, indent=2)
    handle.write("\n")
PYEOF
}

check_corner_sdf() {  # check_corner_sdf <corner>: FATAL if no SDF was emitted for it
  if [ ! -f "${SCRATCH_DIR}/sdf/${1}.sdf" ]; then
    echo "FATAL: no SDF for corner '${1}' (have: ${SDF_CORNERS[*]})." >&2
    exit 1
  fi
}

# publish_results_xml <klt-envelope.json> <dst.xml> <klt-rc>: the JUnit report
# klt's envelope names, published to <dst.xml> through verification/
# results_report.py, which blanks the run host's `hostname` attribute and
# writes <klt-envelope>.published.json, a copy of the envelope whose
# results_xml path and digest are the published report's (#789). A run klt
# failed may have left no parsable envelope or no report; that run is
# already a graded failure, so nothing is published and the sweep goes on.
# A run klt passed whose report is not published is FATAL.
publish_results_xml() {
  local publish_rc=0
  python3 "${REPO_ROOT}/verification/results_report.py" copy \
    --envelope "$1" --output-envelope "${1%.json}.published.json" "$2" || publish_rc=$?
  if [ "$publish_rc" -ne 0 ] && [ "$3" -eq 0 ]; then
    echo "FATAL: klt exited 0 but its results XML was not published to $2 (verification/results_report.py exit ${publish_rc})." >&2
    exit 1
  fi
}

# --- Protocol suite (issue #217): one klt run per (corner, protocol) -------
if [ "$SUITE" = "protocols" ]; then
  PROTOCOL_RESULTS_FILE="${REPO_ROOT}/flow/post-layout-sdf-protocol-results.json"
  PROTO_DIR="${SCRATCH_DIR}/protocols"
  for corner in "${CORNERS[@]}"; do check_corner_sdf "$corner"; done
  rm -rf "$PROTO_DIR" "$PROTOCOL_RESULTS_FILE"
  mkdir -p "${PROTO_DIR}/entries"
  echo "== protocol suite: ${PROTOCOLS[*]} x ${CORNERS[*]} (serial)" >&2
  FAILED=0
  seq_no=0
  for corner in "${CORNERS[@]}"; do
    for proto in "${PROTOCOLS[@]}"; do
      seq_no=$((seq_no + 1))
      run_dir="${PROTO_DIR}/${corner}/${proto}"
      mkdir -p "$run_dir"
      module="$(python3 "$PROTOCOL_HELPER" module "$proto")"
      write_fv_request "${run_dir}/request.json" "${SCRATCH_DIR}/sdf/${corner}.normalized.sdf" "$module"
      report="${run_dir}/protocol-report.json"
      echo "== ${corner} / ${proto} (${module}) ==" >&2
      start_ts=$(date +%s)
      set +e
      PE_SDF_PROTOCOL_REPORT="$report" "$KLT" functional-verification "${run_dir}/request.json" --format json \
        > "${run_dir}/klt-functional-verification.json" \
        2> "${run_dir}/fv-console.txt"
      run_rc=$?
      set -e
      elapsed=$(( $(date +%s) - start_ts ))
      publish_results_xml "${run_dir}/klt-functional-verification.json" \
        "${run_dir}/results_icarus.xml" "$run_rc"
      if ! python3 "$PROTOCOL_HELPER" grade --protocol "$proto" --corner "$corner" \
          --envelope "${run_dir}/klt-functional-verification.json" --rc "$run_rc" \
          --report "$report" --elapsed "$elapsed" \
          --out "${PROTO_DIR}/entries/$(printf '%03d' "$seq_no")-${corner}-${proto}.json"; then
        FAILED=1
      fi
      echo "   rc=${run_rc} elapsed_s=${elapsed}" >&2
    done
  done
  NORMALIZATION_REPORTS=()
  for corner in "${CORNERS[@]}"; do
    NORMALIZATION_REPORTS+=("${SCRATCH_DIR}/sdf/${corner}.normalization.json")
  done
  if ! python3 "$PROTOCOL_HELPER" aggregate --entries-dir "${PROTO_DIR}/entries" \
      --corners "${CORNERS[@]}" --protocols "${PROTOCOLS[@]}" \
      --alignment "$ALIGNMENT_JSON" --renames "$MACRO_RENAME_JSON" \
      --macro-types ${MACRO_TYPES} \
      --normalization "${NORMALIZATION_REPORTS[@]}" \
      --out "$PROTOCOL_RESULTS_FILE"; then
    FAILED=1
  fi
  echo "wrote ${PROTOCOL_RESULTS_FILE}" >&2
  if [ "$FAILED" -ne 0 ]; then
    echo "FATAL: the protocol suite is not a pass at every (corner, protocol) -- see ${PROTOCOL_RESULTS_FILE} and the per-run fv-console.txt files under ${PROTO_DIR}/." >&2
    exit 1
  fi
  exit 0
fi

# --- One klt functional-verification run per SDF corner -------------------
echo "[" > "${RESULTS_FILE}"
first=1
FAILED=0

for corner in "${CORNERS[@]}"; do
  corner_dir="${SCRATCH_DIR}/${corner}"
  mkdir -p "$corner_dir"
  request_path="${corner_dir}/request.json"
  check_corner_sdf "$corner"

  write_fv_request "$request_path" "${SCRATCH_DIR}/sdf/${corner}.normalized.sdf" "$BENCH_MODULE"

  echo "== ${corner} ==" >&2
  start_ts=$(date +%s)
  set +e
  "$KLT" functional-verification "$request_path" --format json \
    > "${corner_dir}/klt-functional-verification.json" \
    2> "${corner_dir}/fv-console.txt"
  run_rc=$?
  set -e
  end_ts=$(date +%s)
  elapsed=$((end_ts - start_ts))

  annotated="false"
  status="failed"
  tests_json="null"
  if python3 - "${corner_dir}/klt-functional-verification.json" <<'PYEOF'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    doc = json.load(handle)
sdf = (doc.get("environment") or {}).get("sdf")
ok = bool(sdf) and sdf.get("annotated") is True
sys.exit(0 if ok else 1)
PYEOF
  then
    annotated="true"
    eval "$(python3 - "${corner_dir}/klt-functional-verification.json" <<'PYEOF'
import json
import shlex
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    doc = json.load(handle)
print(f"status={shlex.quote(str(doc.get('status')))}")
print(f"tests_json={shlex.quote(json.dumps({'test_count': doc.get('test_count'), 'passed_count': doc.get('passed_count'), 'failed_count': doc.get('failed_count'), 'skipped_count': doc.get('skipped_count')}))}")
PYEOF
)"
    publish_results_xml "${corner_dir}/klt-functional-verification.json" \
      "${corner_dir}/results_icarus.xml" "$run_rc"
  fi
  echo "   rc=${run_rc} annotated=${annotated} status=${status} elapsed_s=${elapsed}" >&2

  if [ "$run_rc" -ne 0 ] || [ "$annotated" != "true" ] || [ "$status" != "pass" ]; then
    FAILED=1
  fi

  if [ "$first" -eq 0 ]; then
    echo "," >> "${RESULTS_FILE}"
  fi
  first=0
  python3 - "$corner" "${corner_dir}/klt-functional-verification.json" \
    "$run_rc" "$annotated" "$status" "$elapsed" "$ALIGNMENT_JSON" >> "${RESULTS_FILE}" <<'PYEOF'
import json
import sys

corner, output_path, run_rc, annotated, status, elapsed, alignment_path = sys.argv[1:8]
try:
    with open(output_path, encoding="utf-8") as handle:
        response = json.load(handle)
except (OSError, json.JSONDecodeError):
    response = None
alignment = json.load(open(alignment_path, encoding="utf-8"))
entry = {
    "corner": corner,
    "alignment": {k: alignment[k] for k in ("clock_period_ns", "drive_offset_ns", "sample_offset_ns")},
    "run_rc": int(run_rc),
    "sdf_annotated": annotated == "true",
    "status": status,
    "elapsed_s": int(elapsed),
    "response": response,
}
print(json.dumps(entry, indent=2), end="")
PYEOF
done

echo "]" >> "${RESULTS_FILE}"
python3 -c "import json; json.load(open('${RESULTS_FILE}'))" \
  && echo "wrote ${RESULTS_FILE}" >&2

if [ "$FAILED" -ne 0 ]; then
  echo "FATAL: at least one annotated regression run failed (rc!=0, environment.sdf.annotated!=true, or status!=pass) -- see ${RESULTS_FILE} and the per-corner fv-console.txt files under ${SCRATCH_DIR}/." >&2
  exit 1
fi
