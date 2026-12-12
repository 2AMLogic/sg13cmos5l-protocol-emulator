#!/usr/bin/env bash
#
# Cold-start runner: serial-load shift-in and load-to-run handoff
# (issue #529 step 2, target-spec row 3, characterization row 3).
#
# Binds the shipped `rtl/protocol_program_memory.v` (unmodified) in two
# complementary models (`verification/formal/formal_top_load.v` +
# `verification/formal/serial_load_latency.sv`):
#
#   [1/8] Standalone loader (`formal_top_load_seq`, 5 assertions):
#         - Z3 BMC to depth $SEQ_BMC_DEPTH (default 60) + covers (5 monitor covers);
#         - ABC `scorr; pdr -a` unbounded proof (5/5 proved);
#         - `rIC3` (`multi-prop --no-parallel`) independent unbounded proof
#           (5/5 proved; required when `REQUIRE_RIC3=1` or `RIC3` is present).
#
#   [2/8] Integrated loader + 8-word aliased synchronous SRAM + shipped
#         `rtl/protocol_core.v` (`-D INTEGRATED_LOAD`, `formal_top_load`):
#         replaces `formal_top.v`'s constant-table / `free_serial_loaded`
#         abstraction with the real shift-in path and checks BOTH the
#         byte-identical `no_data_dependent_latency.sv` (8 assertions) AND
#         `serial_load_latency` (6 assertions: `run_phase`, `exec_phase`,
#         actual core issue after one priming cycle, `serial_loaded`, `pm_crc`,
#         and symbolic-slot shifted-word fetch `instr_word == obs_word`):
#         - Z3 BMC to depth $INT_BMC_DEPTH (default 14) + all 14 covers to
#           depth $INT_COV_DEPTH (default 40);
#         - ABC `scorr; pdr -a` unbounded proof of all 14 assertions;
#         - `rIC3` (`ic3` on `-D INTEGRATED_LOAD -D CORE_PROP_ONLY`) independent
#           unbounded proof of all 8 `no_data_dependent_latency` assertions over
#           the real shift-in + 8-word SRAM + core transition system.
#
#   [3/8]..[5/8] Three scratch-copy loader mutants (`rtl/` is never edited):
#         - `exit`: load exit delayed while `serial_in` is high;
#         - `bit`:  intra-word shift/bit-counter stall when `serial_in` is high
#                   at `bit_cnt == 4'd7`;
#         - `addr`: commit write-address stalls when `load_word == 16'hA5A5`.
#         Every mutant must be disproved by Z3 BMC, by ABC PDR, and (when
#         present/required) by `rIC3`; a tool crash fails the gate.
#   [6/8] Integrated exit-stall mutant, checked with ABC and optionally rIC3.
#   [7/8] Replay 256 complete words followed by excess bits on the standalone
#         harness. Suppressing only the final SRAM write must fail serial_commit.
#   [8/8] Suppress the first core issue after loading WCTL PM_CRC_LO at address 0.
#         Z3 must fail first_serial_issue and emit a trace on the integrated model.

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$REPO_ROOT" || exit 1

ART_ARG="${1:-$REPO_ROOT/.loom/formal-scratch/serial-load-shift-in}"
mkdir -p "$ART_ARG"
ART_DIR="$(cd "$ART_ARG" && pwd)"

SEQ_BMC_DEPTH="${SEQ_BMC_DEPTH:-60}"
INT_BMC_DEPTH="${INT_BMC_DEPTH:-14}"
INT_COV_DEPTH="${INT_COV_DEPTH:-40}"
PDR_TIME="${PDR_TIME:-300}"
MUT_PDR_TIME="${MUT_PDR_TIME:-30}"
RIC3_TIME="${RIC3_TIME:-300}"
RIC3_BIN="${RIC3:-ric3}"
REQUIRE_RIC3="${REQUIRE_RIC3:-0}"
REQUIRE_SMTBMC="${REQUIRE_SMTBMC:-0}"
export RAYON_NUM_THREADS="${RAYON_NUM_THREADS:-2}"
fail=0

for t in yosys yosys-abc; do
  command -v "$t" >/dev/null 2>&1 || { echo "ERROR: $t not found on PATH" >&2; exit 1; }
done

HAVE_SMTBMC=0
if command -v yosys-smtbmc >/dev/null 2>&1 && command -v z3 >/dev/null 2>&1; then
  HAVE_SMTBMC=1
elif [ "$REQUIRE_SMTBMC" = "1" ]; then
  echo "ERROR: REQUIRE_SMTBMC=1, but yosys-smtbmc/z3 were not found on PATH" >&2
  exit 1
fi

HAVE_RIC3=0
if command -v "$RIC3_BIN" >/dev/null 2>&1; then
  HAVE_RIC3=1
elif [ "$REQUIRE_RIC3" = "1" ]; then
  echo "ERROR: REQUIRE_RIC3=1, but rIC3 binary ($RIC3_BIN) was not found" >&2
  exit 1
fi

sha256_files () {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$@"
  else
    shasum -a 256 "$@"
  fi
}

sanitize_log () {
  local f="$1"
  [ -f "$f" ] || return 0
  sed \
    -e "s|$ART_DIR/|<art>/|g" \
    -e "s|$REPO_ROOT/||g" \
    "$f" >"$f.tmp" && mv "$f.tmp" "$f"
}

echo "== toolchain =="
yosys -V
if [ "$HAVE_SMTBMC" -eq 1 ]; then
  z3 --version
  yosys-smtbmc --help 2>&1 | head -1
else
  echo "yosys-smtbmc/z3: not installed on host (SMT2/BMC legs skipped; ABC PDR and Yosys sim legs active)"
fi
if [ "$HAVE_RIC3" -eq 1 ]; then "$RIC3_BIN" --version; fi

echo
echo "== input hashes (no_data_dependent_latency.sv stays byte-identical) =="
sha256_files \
  verification/formal/no_data_dependent_latency.sv \
  verification/formal/serial_load_latency.sv \
  verification/formal/formal_top_load.v \
  verification/formal/formal_top_load_replay.v \
  rtl/protocol_program_memory.v \
  rtl/protocol_core.v

elab_seq_smt2 () {
  local out="$1" mem_v="$2"
  yosys -ql "$out.log" -p "read_verilog -formal -sv $mem_v verification/formal/serial_load_latency.sv verification/formal/formal_top_load.v; hierarchy -top formal_top_load_seq; proc; flatten; opt_expr; opt_merge; opt_muxtree; opt_reduce; opt_merge; opt_dff; opt_clean; async2sync; dffunmap; write_smt2 -wires $out"
  local rc=$?
  sanitize_log "$out.log"
  [ "$rc" -eq 0 ] && [ -s "$out" ]
}

elab_seq_aig () {
  local out="$1" mem_v="$2"
  yosys -ql "$out.yosys.log" -p "read_verilog -formal -sv $mem_v verification/formal/serial_load_latency.sv verification/formal/formal_top_load.v; hierarchy -top formal_top_load_seq; proc; flatten; opt_expr; opt_merge; opt_muxtree; opt_reduce; opt_merge; opt_dff; opt_clean; async2sync; dffunmap; setundef -anyseq; chformal -remove -cover; techmap; opt_clean; aigmap; opt_clean; write_aiger -zinit -ywmap ${out%.aig}.ywb $out" 2>"$out.yosys.stderr"
  local rc=$?
  sanitize_log "$out.yosys.log"
  sanitize_log "$out.yosys.stderr"
  [ "$rc" -eq 0 ] && [ -s "$out" ]
}

# Add an observation port on the existing core net in the formal netlist.
# A missing or renamed net must stop elaboration.
issue_probe='select -assert-count 1 protocol_core/w:executing; expose protocol_core/w:executing'
tie_obs_cmd='cd formal_top_load; select -assert-count 1 w:u_load_prop.obs_idx; select -assert-count 1 w:dut_mem.u_sram.sym_addr; select -clear; connect -nomap -set \u_load_prop.obs_idx \dut_mem.u_sram.sym_addr; cd ..'

elab_int_smt2 () {
  local out="$1" mem_v="$2" core_v="${3:-rtl/protocol_core.v}" extra_def="${4:-}"
  local tie=""
  case " $extra_def " in
    *" CORE_PROP_ONLY "*|*" FULL_256_SRAM "*|*" ALIASED_8_SRAM "*) tie="" ;;
    *) tie="$tie_obs_cmd;" ;;
  esac
  yosys -ql "$out.log" -p "read_verilog -formal -sv $core_v $mem_v; $issue_probe; read_verilog -formal -sv -nomem2reg -D INTEGRATED_LOAD $extra_def verification/formal/no_data_dependent_latency.sv verification/formal/serial_load_latency.sv verification/formal/formal_top_load.v; hierarchy -top formal_top_load; proc; flatten; $tie opt_expr; opt_merge; opt_muxtree; opt_reduce; opt_merge; opt_dff; opt_clean; async2sync; dffunmap; write_smt2 -wires $out"
  local rc=$?
  sanitize_log "$out.log"
  [ "$rc" -eq 0 ] && [ -s "$out" ]
}

elab_int_aig () {
  local out="$1" mem_v="$2" extra_def="${3:-}"
  local tie=""
  case " $extra_def " in
    *" CORE_PROP_ONLY "*|*" FULL_256_SRAM "*|*" ALIASED_8_SRAM "*) tie="" ;;
    *) tie="$tie_obs_cmd;" ;;
  esac
  yosys -ql "$out.yosys.log" -p "read_verilog -formal -sv rtl/protocol_core.v $mem_v; $issue_probe; read_verilog -formal -sv -nomem2reg -D INTEGRATED_LOAD $extra_def verification/formal/no_data_dependent_latency.sv verification/formal/serial_load_latency.sv verification/formal/formal_top_load.v; hierarchy -top formal_top_load; proc; flatten; $tie opt_expr; opt_merge; opt_muxtree; opt_reduce; opt_merge; opt_dff; opt_clean; async2sync; dffunmap; setundef -anyseq; chformal -remove -cover; techmap; opt_clean; aigmap; opt_clean; write_aiger -zinit -ywmap ${out%.aig}.ywb $out" 2>"$out.yosys.stderr"
  local rc=$?
  sanitize_log "$out.yosys.log"
  sanitize_log "$out.yosys.stderr"
  [ "$rc" -eq 0 ] && [ -s "$out" ]
}

pdr_summary () {
  local aig="$1" log="$2" tlim="${3:-$PDR_TIME}" line
  yosys-abc -c "read_aiger $aig; scorr; pdr -a -T $tlim" >"$log" 2>&1
  local rc=$?
  sanitize_log "$log"
  [ "$rc" -eq 0 ] || { echo "-1 0 0 0"; return; }
  line="$(grep -E 'Properties: +All = ' "$log" | tail -1)"
  [ -n "$line" ] || { echo "-1 0 0 0"; return; }
  echo "$line" | sed -E 's/.*All = ([0-9]+)\. Proved = ([0-9]+)\. Disproved = ([0-9]+)\. Undecided = ([0-9]+).*/\1 \2 \3 \4/'
}

pdr_expect_proved () {
  local label="$1" aig="$2" want_all="$3" all proved disproved undecided
  read -r all proved disproved undecided <<<"$(pdr_summary "$aig" "${aig%.aig}-pdr.log" "$PDR_TIME")"
  if [ "$all" -eq "$want_all" ] && [ "$proved" -eq "$want_all" ] && [ "$disproved" -eq 0 ] && [ "$undecided" -eq 0 ]; then
    echo "$label: ABC PDR PROVED all $all assertions UNBOUNDED"
  else
    echo "$label: ABC PDR did not prove all $want_all assertions (all=$all proved=$proved disproved=$disproved undecided=$undecided)" >&2
    fail=1
  fi
}

pdr_expect_disproved () {
  local label="$1" aig="$2" all proved disproved undecided
  read -r all proved disproved undecided <<<"$(pdr_summary "$aig" "${aig%.aig}-pdr.log" "$MUT_PDR_TIME")"
  if [ "$all" -lt 0 ]; then
    echo "$label: solver/tool failure in ABC PDR (not evidence of a counterexample)" >&2
    fail=1
  elif [ "$disproved" -ge 1 ]; then
    echo "$label: ABC PDR disproved $disproved of $all assertions as required"
  else
    echo "$label: ABC PDR disproved nothing (all=$all proved=$proved undecided=$undecided)" >&2
    fail=1
  fi
}

expect_cex () {
  local label="$1" smt2="$2" vcd="$3" depth="$4" log="${2%.smt2}-bmc.log"
  local assertion="$5"
  shift 5
  rm -f "$vcd" "$log"
  if yosys-smtbmc -s z3 -t "$depth" "$@" --dump-vcd "$vcd" "$smt2" >"$log" 2>&1; then
    sanitize_log "$log"
    echo "$label: NO counterexample -- property missed a data-dependent load stall" >&2
    fail=1
  else
    sanitize_log "$log"
    if grep -Fq "$assertion" "$log" && grep -q 'BMC failed!' "$log" && [ -s "$vcd" ]; then
      echo "$label: Z3 BMC counterexample found as required"
    else
      echo "$label: solver/tool failure in Z3 BMC -- no assertion counterexample/VCD" >&2
      tail -5 "$log" >&2
      fail=1
    fi
  fi
}

ric3_expect_disproved () {
  local label="$1" aig="$2" log="${2%.aig}-ric3.log"
  rm -f "$log"
  "$RIC3_BIN" check --ui false "$aig" ic3 --time-limit "$RIC3_TIME" >"$log" 2>&1
  local rc=$?
  sanitize_log "$log"
  if [ "$rc" -ne 0 ]; then
    echo "$label: solver/tool failure in rIC3 (rc=$rc)" >&2
    fail=1
  elif grep -qE '^SAT(\(p[0-9]+\))?$' "$log" && grep -qE 'IC3 found a counterexample (for prop [0-9]+ )?at depth' "$log"; then
    echo "$label: rIC3 disproved mutant as required"
  else
    echo "$label: rIC3 failed to disprove mutant" >&2
    tail -5 "$log" >&2
    fail=1
  fi
}

echo
echo "== [1/10] standalone loader (formal_top_load_seq): BMC depth $SEQ_BMC_DEPTH + covers + ABC PDR + rIC3 =="
if [ "$HAVE_SMTBMC" -eq 1 ]; then
if elab_seq_smt2 "$ART_DIR/load-seq.smt2" rtl/protocol_program_memory.v; then
  sanitize_log "$ART_DIR/load-seq.smt2"
  if yosys-smtbmc -s z3 -t "$SEQ_BMC_DEPTH" "$ART_DIR/load-seq.smt2" >"$ART_DIR/load-seq-bmc.log" 2>&1; then
    sanitize_log "$ART_DIR/load-seq-bmc.log"
    echo "standalone loader BMC: PASS (depth $SEQ_BMC_DEPTH)"
  else
    sanitize_log "$ART_DIR/load-seq-bmc.log"
    echo "standalone loader BMC: FAILED" >&2
    tail -5 "$ART_DIR/load-seq-bmc.log" >&2
    fail=1
  fi
  if yosys-smtbmc -s z3 -c -t "$SEQ_BMC_DEPTH" "$ART_DIR/load-seq.smt2" >"$ART_DIR/load-seq-cover.log" 2>&1; then
    sanitize_log "$ART_DIR/load-seq-cover.log"
    echo "standalone loader covers: all reachable"
  else
    sanitize_log "$ART_DIR/load-seq-cover.log"
    echo "standalone loader covers: at least one cover unreachable" >&2
    tail -5 "$ART_DIR/load-seq-cover.log" >&2
    fail=1
  fi
else
  echo "standalone loader SMT2 elaboration failed" >&2
  fail=1
fi
fi

if elab_seq_aig "$ART_DIR/load-seq.aig" rtl/protocol_program_memory.v; then
  pdr_expect_proved "standalone loader" "$ART_DIR/load-seq.aig" 5
  if [ "$HAVE_RIC3" -eq 1 ]; then
    "$RIC3_BIN" check --ui false "$ART_DIR/load-seq.aig" multi-prop --no-parallel --time-limit "$RIC3_TIME" >"$ART_DIR/load-seq-ric3.log" 2>&1
    rc=$?
    sanitize_log "$ART_DIR/load-seq-ric3.log"
    unsat_cnt="$(grep -cE '^UNSAT(\(p[0-9]+\))?$' "$ART_DIR/load-seq-ric3.log")"
    if [ "$rc" -eq 0 ] && [ "$unsat_cnt" -eq 5 ] && ! grep -qE '^(SAT|UNKNOWN)(\(p[0-9]+\))?$' "$ART_DIR/load-seq-ric3.log"; then
      echo "standalone loader: rIC3 PROVED all 5 assertions UNBOUNDED"
    else
      echo "standalone loader: rIC3 did not prove all 5 assertions (rc=$rc unsat=$unsat_cnt)" >&2
      fail=1
    fi
  fi
else
  echo "standalone loader AIGER export failed" >&2
  fail=1
fi

echo
echo "== [2/10] integrated loader + 256-addr symbolic-slot SRAM + free mid-run reset + core (formal_top_load): ABC PDR (8 core + 6 load = 14/14) + optional BMC/rIC3 =="
if [ "$HAVE_SMTBMC" -eq 1 ]; then
if elab_int_smt2 "$ART_DIR/load-integrated.smt2" rtl/protocol_program_memory.v; then
  sanitize_log "$ART_DIR/load-integrated.smt2"
  if yosys-smtbmc -s z3 -t "$INT_BMC_DEPTH" "$ART_DIR/load-integrated.smt2" >"$ART_DIR/load-integrated-bmc.log" 2>&1; then
    sanitize_log "$ART_DIR/load-integrated-bmc.log"
    echo "integrated loader+core BMC: PASS (depth $INT_BMC_DEPTH)"
  else
    sanitize_log "$ART_DIR/load-integrated-bmc.log"
    echo "integrated loader+core BMC: FAILED" >&2
    tail -5 "$ART_DIR/load-integrated-bmc.log" >&2
    fail=1
  fi
  if yosys-smtbmc -s z3 -c -t "$INT_COV_DEPTH" --dump-vcd "$ART_DIR/load-integrated-cover%.vcd" "$ART_DIR/load-integrated.smt2" >"$ART_DIR/load-integrated-cover.log" 2>&1; then
    sanitize_log "$ART_DIR/load-integrated-cover.log"
    echo "integrated loader+core covers: all reachable (depth $INT_COV_DEPTH)"
  else
    sanitize_log "$ART_DIR/load-integrated-cover.log"
    echo "integrated loader+core covers: at least one cover unreachable" >&2
    tail -5 "$ART_DIR/load-integrated-cover.log" >&2
    fail=1
  fi
else
  echo "integrated loader+core SMT2 elaboration failed" >&2
  fail=1
fi
fi

if elab_int_aig "$ART_DIR/load-integrated-coreprop.aig" rtl/protocol_program_memory.v "-D CORE_PROP_ONLY"; then
  pdr_expect_proved "integrated loader+core (8 no_data_dependent_latency assertions, 256-addr + free mid-run reset)" "$ART_DIR/load-integrated-coreprop.aig" 8
else
  echo "integrated loader+core CORE_PROP_ONLY AIGER export failed" >&2
  fail=1
fi

if elab_int_aig "$ART_DIR/load-integrated-loadprop.aig" rtl/protocol_program_memory.v "-D LOAD_PROP_ONLY"; then
  pdr_expect_proved "integrated loader+core (6 serial_load_latency assertions, 256-addr + free mid-run reset)" "$ART_DIR/load-integrated-loadprop.aig" 6
else
  echo "integrated loader+core LOAD_PROP_ONLY AIGER export failed" >&2
  fail=1
fi

if [ "$HAVE_RIC3" -eq 1 ]; then
  if elab_int_aig "$ART_DIR/load-integrated-coreprop.aig" rtl/protocol_program_memory.v "-D CORE_PROP_ONLY"; then
    "$RIC3_BIN" check --ui false "$ART_DIR/load-integrated-coreprop.aig" ic3 --time-limit "$RIC3_TIME" >"$ART_DIR/load-integrated-coreprop-ric3.log" 2>&1
    rc=$?
    sanitize_log "$ART_DIR/load-integrated-coreprop-ric3.log"
    if [ "$rc" -eq 0 ] && grep -qE '^UNSAT(\(p[0-9]+\))?$' "$ART_DIR/load-integrated-coreprop-ric3.log" && grep -qE 'IC3 proved (the property|prop [0-9]+)' "$ART_DIR/load-integrated-coreprop-ric3.log"; then
      echo "integrated loader+core (no_data_dependent_latency): rIC3 PROVED all 8 assertions UNBOUNDED"
    else
      echo "integrated loader+core (no_data_dependent_latency): rIC3 did not prove unbounded (rc=$rc)" >&2
      fail=1
    fi
  else
    echo "integrated loader+core CORE_PROP_ONLY AIGER export failed" >&2
    fail=1
  fi
fi

run_mutant () {
  local label="$1" tag="$2" expr="$3" want="$4"
  local mut_v="$ART_DIR/protocol_program_memory_mut_${tag}.v" n
  sed "$expr" rtl/protocol_program_memory.v >"$mut_v"
  n="$(diff rtl/protocol_program_memory.v "$mut_v" | grep -c '^>')"
  if [ "$n" -ne "$want" ]; then
    echo "ERROR: $label substitution applied to $n line(s), expected $want" >&2
    fail=1
    return
  fi
  if [ "$HAVE_SMTBMC" -eq 1 ]; then
    if elab_seq_smt2 "$ART_DIR/mut-$tag.smt2" "$mut_v"; then
      expect_cex "$label" "$ART_DIR/mut-$tag.smt2" "$ART_DIR/mut-$tag-cex.vcd" "$SEQ_BMC_DEPTH" "Assert failed in"
    else
      echo "$label: SMT2 elaboration failed" >&2
      fail=1
    fi
  fi
  if elab_seq_aig "$ART_DIR/mut-$tag.aig" "$mut_v"; then
    pdr_expect_disproved "$label" "$ART_DIR/mut-$tag.aig"
    if [ "$HAVE_RIC3" -eq 1 ]; then
      ric3_expect_disproved "$label" "$ART_DIR/mut-$tag.aig"
    fi
  else
    echo "$label: AIGER export failed" >&2
    fail=1
  fi
}

echo
echo "== [3/8] loader mutant exit-stall (load exit delayed while serial_in is high) =="
run_mutant "mutant exit-stall" exit \
  's/^        if (!mode_pin) begin$/        if (!mode_pin \&\& !serial_in) begin/' 1

echo "== [4/8] loader mutant bit-stall (intra-word shift stalls at bit 7 when serial_in is high) =="
run_mutant "mutant bit-stall" bit \
  's/^            bit_cnt <= bit_cnt + 4'"'"'d1;$/            bit_cnt <= (bit_cnt == 4'"'"'d7 \&\& serial_in) ? bit_cnt : (bit_cnt + 4'"'"'d1);/' 1

echo "== [5/8] loader mutant addr-stall (commit write-address stalls when load_word == 0xA5A5) =="
run_mutant "mutant addr-stall" addr \
  's/^                wr_addr <= wr_addr + 8'"'"'d1;$/                wr_addr <= (load_word == 16'"'"'hA5A5) ? wr_addr : (wr_addr + 8'"'"'d1);/' 1

echo "== [6/8] integrated end-to-end mutant check (loader exit-stall disproved via integrated model) =="
if elab_int_aig "$ART_DIR/mut-int-exit.aig" "$ART_DIR/protocol_program_memory_mut_exit.v"; then
  pdr_expect_disproved "integrated mutant exit-stall" "$ART_DIR/mut-int-exit.aig"
  if [ "$HAVE_RIC3" -eq 1 ]; then
    ric3_expect_disproved "integrated mutant exit-stall" "$ART_DIR/mut-int-exit.aig"
  fi
else
  echo "integrated mutant exit-stall: AIGER export failed" >&2
  fail=1
fi

echo "== [7/8] last-word write at the SRAM pins =="
# A directed trace reaches the 4096th serial bit cheaply. Constants below
# apply only to this replay. The unbounded proofs use free loader inputs.
replay_full_load () {
  local mem_v="$1" log="$2"
  yosys -Q -T -q -p "
    read_verilog -formal -sv $mem_v verification/formal/serial_load_latency.sv verification/formal/formal_top_load.v
    prep -top formal_top_load_seq -flatten
    cd formal_top_load_seq
    delete -input w:mode_pin w:serial_in
    connect -set mode_pin 1
    connect -set serial_in 1
    chformal -cover -remove
    async2sync
    chformal -lower
    sim -q -clock clk -n 4116 -assert
  " >"$log" 2>&1
}

final_mut="$ART_DIR/protocol_program_memory_mut_final.v"
sed "s/\.A_WEN      (mem_wen_pin)/.A_WEN      (mem_wen_pin \&\& !(load_active \&\& wr_addr == 8'hff \&\& serial_in))/" \
  rtl/protocol_program_memory.v >"$final_mut"
if [ "$(diff rtl/protocol_program_memory.v "$final_mut" | grep -c '^>')" -ne 1 ]; then
  echo "ERROR: final-write substitution must change exactly one line" >&2
  fail=1
elif ! replay_full_load rtl/protocol_program_memory.v "$ART_DIR/full-load.log"; then
  echo "Unmodified loader failed the 256-word replay" >&2
  fail=1
elif replay_full_load "$final_mut" "$ART_DIR/mut-final.log" ||
     ! grep -Eq '^ERROR: Assertion formal_top_load_seq\.mon\.serial_commit .* failed\.$' "$ART_DIR/mut-final.log"; then
  echo "Missing serial_commit failure on the final-write mutant" >&2
  fail=1
else
  echo "Final-write replay: original passed through saturation; suppressed SRAM write failed serial_commit"
fi

echo "== [8/10] first serial instruction issue on the core =="
# Delay fetch_valid only in the issue path so PC and harness phase can advance.
issue_mut="$ART_DIR/protocol_core_mut_first_issue.v"
awk '
/^  wire       executing = / {
  print "  reg fetch_valid_d;"
  print "  always @(posedge clk or negedge rst_n)"
  print "    if (!rst_n) fetch_valid_d <= 0; else fetch_valid_d <= fetch_valid;"
  sub(/;$/, " \\&\\& (fetch_valid_d || !serial_loaded || !port_ui_in[0]);")
}
{ print }
' rtl/protocol_core.v >"$issue_mut"
if [ "$(diff rtl/protocol_core.v "$issue_mut" | grep -c '^>')" -ne 4 ]; then
  echo "ERROR: first-issue substitution must add the delayed valid and change executing" >&2
  fail=1
elif [ "$HAVE_SMTBMC" -eq 1 ]; then
  if elab_int_smt2 "$ART_DIR/mut-first-issue.smt2" rtl/protocol_program_memory.v "$issue_mut"; then
    # Replay WCTL PM_CRC_LO (0xa006) MSB first in steps 2..17, exit load
    # at step 18, and hold the data pin high through the expected issue.
    # These inputs apply only to the counterexample replay.
    cat >"$ART_DIR/first-issue.smtc" <<'EOF'
state 1 2 4 15 16
assume (= [ui_in] #x81)
state 3 5:14 17
assume (= [ui_in] #x80)
state 18:21
assume (= [ui_in] #x01)
state 1:21
assume (= [rst_n_in] true)
EOF
    expect_cex "first_serial_issue" "$ART_DIR/mut-first-issue.smt2" \
      "$ART_DIR/mut-first-issue-cex.vcd" 22 \
      "Assert failed in formal_top_load: u_load_prop.first_serial_issue" \
      --smtc "$ART_DIR/first-issue.smtc"
  else
    echo "First-issue mutant: SMT2 elaboration failed" >&2
    fail=1
  fi
fi

replay_int () {
  local name="$1" defs="$2" obs="$3" cycs="$4" core_v="${5:-rtl/protocol_core.v}"
  local log="$ART_DIR/${name}.log"
  local vcd="$ART_DIR/${name}.vcd"
  rm -f "$log" "$vcd"
  yosys -Q -T -q -p "
    read_verilog -formal -sv $core_v rtl/protocol_program_memory.v
    $issue_probe
    read_verilog -formal -sv -nomem2reg -D INTEGRATED_LOAD $defs verification/formal/no_data_dependent_latency.sv verification/formal/serial_load_latency.sv verification/formal/formal_top_load.v verification/formal/formal_top_load_replay.v
    prep -top formal_top_load_replay -flatten
    cd formal_top_load_replay
    connect -nomap -set \dut.u_load_prop.obs_idx $obs
    chformal -cover -remove
    async2sync
    chformal -lower
    sim -q -clock clk -n $cycs -assert -vcd $vcd
  " >"$log" 2>&1
  local rc=$?
  sanitize_log "$log"
  return "$rc"
}

echo
echo "== [9/10] full 256x16 SRAM witness (formerly aliased addresses 0 and 8) + aliasing negative control =="
if ! replay_int "witness-alias-obs0" "-D FULL_256_SRAM" "8'd0" 155; then
  echo "Full-256 SRAM witness (obs_idx=0): FAILED" >&2
  tail -5 "$ART_DIR/witness-alias-obs0.log" >&2
  fail=1
elif ! replay_int "witness-alias-obs8" "-D FULL_256_SRAM" "8'd8" 155; then
  echo "Full-256 SRAM witness (obs_idx=8): FAILED" >&2
  tail -5 "$ART_DIR/witness-alias-obs8.log" >&2
  fail=1
elif replay_int "negctrl-alias-obs0" "-D ALIASED_8_SRAM" "8'd0" 155 ||
     ! grep -Eq 'Assertion formal_top_load_replay\.dut\.u_load_prop\.obs_fetch_match .* failed\.' "$ART_DIR/negctrl-alias-obs0.log"; then
  echo "Aliasing negative control did not fail obs_fetch_match as required" >&2
  tail -5 "$ART_DIR/negctrl-alias-obs0.log" >&2
  fail=1
else
  echo "Full-256 SRAM witness: PASS (distinct words 0xC008@0 and 0xC000@8 fetched and issued; aliased-8 negative control failed obs_fetch_match)"
fi

echo
echo "== [10/10] mid-run reset witness (run -> reset -> fresh serial load -> first issue) + post-reset first-issue negative control =="
if ! replay_int "witness-midrun-reset" "-D FULL_256_SRAM -D REPLAY_RESET" "8'd0" 50; then
  echo "Mid-run reset witness: FAILED" >&2
  tail -5 "$ART_DIR/witness-midrun-reset.log" >&2
  fail=1
elif replay_int "negctrl-postreset-first-issue" "-D FULL_256_SRAM -D REPLAY_RESET" "8'd0" 50 "$issue_mut" ||
     ! grep -Eq 'Assertion formal_top_load_replay\.dut\.u_load_prop\.first_serial_issue .* failed\.' "$ART_DIR/negctrl-postreset-first-issue.log"; then
  echo "Post-reset first-issue negative control did not fail first_serial_issue as required" >&2
  tail -5 "$ART_DIR/negctrl-postreset-first-issue.log" >&2
  fail=1
else
  echo "Mid-run reset witness: PASS (pre-reset run -> reset -> post-reset load & first issue; suppressed post-reset first issue failed first_serial_issue)"
fi

echo
if [ "$fail" -eq 0 ]; then
  echo "RESULT: all expectations met (standalone + integrated shift-in proofs closed, covers reached, all loader mutants disproved)"
else
  echo "RESULT: FAILED -- do not mint a record from this run" >&2
fi
exit "$fail"
