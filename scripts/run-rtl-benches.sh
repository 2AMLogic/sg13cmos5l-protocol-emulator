#!/usr/bin/env bash
# scripts/run-rtl-benches.sh -- pass/fail gate over the PDK-free RTL-level
# cocotb benches under verification/ (issue #117). Used by ci.yml's
# `rtl-benches` job; also runnable locally.
#
# Each bench is driven by `klt functional-verification` against its
# verification/request-*.json (the requests carry the sources, the recorded
# random seed and the defines the benches assert on, so plain cocotb/make
# is NOT an equivalent route). Needs `klt` + cocotb on PATH (see
# scripts/setup-env.sh) and `iverilog`. No PDK.
#
# This is a gate, not an evidence run: klt's JSON envelope and per-bench
# build/sim artifacts (--outdir) go to an isolated temp dir that is deleted
# on exit; nothing is written under verification/records/ or verification/.klt/
# (append-only evidence comes only from deliberate local runs).
#
# Concurrency: runs up to `--jobs N` / `-j N` / `$RTL_BENCH_JOBS` benches in
# parallel (default: detected CPU count, fallback 4; pass `--jobs 1` for
# serial). Portable to macOS bash 3.2 (no `mapfile`, no `wait -n`).
#
# Sharding: `--shard I/N` (1 <= I <= N) runs every Nth bench of the inventory
# starting at the Ith, so the N shards together run each bench exactly once.
# The inventory is sorted longest-first, which spreads the long benches over
# the shards. ci.yml uses it to stay inside GitHub's 6 h job limit.
# `--list` prints the selected bench names and exits without running them.
# Exit 0 = every bench passed; 1 = one or more benches failed; 2 = bad usage.
set -u

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT" || exit 1

detect_cpus() {
  local n=""
  if command -v nproc >/dev/null 2>&1; then
    n="$(nproc 2>/dev/null || true)"
  elif command -v getconf >/dev/null 2>&1; then
    n="$(getconf _NPROCESSORS_ONLN 2>/dev/null || true)"
  elif command -v sysctl >/dev/null 2>&1; then
    n="$(sysctl -n hw.ncpu 2>/dev/null || true)"
  fi
  case "$n" in
    ''|*[!0-9]*|0) echo 4 ;;
    *) echo "$n" ;;
  esac
}

usage() {
  echo "Usage: $0 [--jobs N | -j N] [--shard I/N] [--list]" >&2
  echo "  Runs all included PDK-free RTL cocotb benches with up to N workers" >&2
  echo "  (default: \$RTL_BENCH_JOBS or detected CPU count)." >&2
}

JOBS="${RTL_BENCH_JOBS:-}"
SHARD="1/1"
LIST=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    -j|--jobs)
      if [ "$#" -lt 2 ]; then
        echo "ERROR: $1 requires a positive integer argument" >&2
        usage
        exit 2
      fi
      JOBS="$2"
      shift 2
      ;;
    --jobs=*)
      JOBS="${1#--jobs=}"
      shift
      ;;
    --shard)
      if [ "$#" -lt 2 ]; then
        echo "ERROR: $1 requires I/N" >&2
        usage
        exit 2
      fi
      SHARD="$2"
      shift 2
      ;;
    --shard=*)
      SHARD="${1#--shard=}"
      shift
      ;;
    --list)
      LIST=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: unknown argument: $1" >&2
      usage
      exit 2
      ;;
  esac
done

if [ -z "$JOBS" ]; then
  JOBS="$(detect_cpus)"
fi
case "$JOBS" in
  ''|*[!0-9]*|0)
    echo "ERROR: jobs must be a positive integer (got: '$JOBS')" >&2
    exit 2
    ;;
esac

if ! [[ "$SHARD" =~ ^([1-9][0-9]{0,2})/([1-9][0-9]{0,2})$ ]] \
  || [ "${BASH_REMATCH[1]}" -gt "${BASH_REMATCH[2]}" ]; then
  echo "ERROR: shard must be I/N with 1 <= I <= N (got: '$SHARD')" >&2
  exit 2
fi
SHARD_I="${SHARD%/*}"
SHARD_N="${SHARD#*/}"

# The bench list lives in scripts/rtl-bench-inventory.txt (issue #225), which
# classifies every verification/request-*.json as included here or excluded
# with a reason; the check below fails on an unclassified or stale entry.
python3 scripts/check_rtl_bench_inventory.py >&2 || exit 1
# Portable read loop (not `mapfile`, which needs bash >= 4; macOS ships 3.2).
# Capture first so a failing lister is caught rather than hidden by the loop.
bench_list="$(python3 scripts/check_rtl_bench_inventory.py --list-includes)" || exit 1
BENCHES=()
n=0
while IFS= read -r line; do
  [ -n "$line" ] || continue
  if [ $((n % SHARD_N)) -eq $((SHARD_I - 1)) ]; then BENCHES+=("$line"); fi
  n=$((n + 1))
done <<EOF
$bench_list
EOF
if [ "${#BENCHES[@]}" -eq 0 ]; then
  echo "ERROR: shard $SHARD of the bench inventory has no benches" >&2
  exit 1
fi
if [ "$LIST" -eq 1 ]; then
  printf '%s\n' "${BENCHES[@]}"
  exit 0
fi

command -v klt >/dev/null || { echo "ERROR: klt not on PATH (run scripts/setup-env.sh)" >&2; exit 1; }
command -v iverilog >/dev/null || { echo "ERROR: iverilog not on PATH" >&2; exit 1; }

OUT="$(mktemp -d)"
mkdir -p "$OUT/work" "$OUT/done" "$OUT/elapsed"

active_pids=()
active_benches=()

cleanup() {
  local pid
  if [ "${#active_pids[@]}" -gt 0 ]; then
    for pid in "${active_pids[@]}"; do
      kill "$pid" 2>/dev/null || true
    done
  fi
  rm -rf "$OUT"
}
trap 'cleanup' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

run_bench() {
  local b="$1"
  local req="verification/request-$b.json"
  local start=$SECONDS
  local rc=0
  # Each bench gets its own --outdir so concurrent Icarus/cocotb builds never
  # collide in verification/.klt/functional-verification/sim_build_icarus/.
  klt functional-verification "$req" --outdir "$OUT/work/$b" --format json \
    >"$OUT/$b.json" 2>"$OUT/$b.err" || rc=$?
  if [ "$rc" -eq 0 ] && [ "$b" = firmware-host-txn ]; then
    python3 verification/check_host_txn_record.py --run "$OUT/$b.json" \
      --log "$OUT/work/$b/test_icarus.log" >>"$OUT/$b.err" 2>&1 || rc=$?
  fi
  printf '%s\n' "$((SECONDS - start))" >"$OUT/elapsed/$b"
  printf '%s\n' "$rc" >"$OUT/done/$b.tmp"
  mv "$OUT/done/$b.tmp" "$OUT/done/$b"
  return "$rc"
}

failed=()
report_bench() {
  local b="$1"
  local rc="$2"
  local elapsed
  elapsed="$(cat "$OUT/elapsed/$b" 2>/dev/null || echo 0)"
  if [ "$rc" -eq 0 ]; then
    echo "PASS  $b (${elapsed}s)"
  else
    echo "FAIL  $b (${elapsed}s)"
    failed+=("$b")
    # klt puts the simulator exception after the per-test timing fields.
    # Include it in the job log before the temporary directory is removed.
    python3 - "$OUT/$b.json" <<'PY'
import json
import sys

with open(sys.argv[1]) as f:
    try:
        report = json.load(f)
    except ValueError:
        report = {}  # A runner that failed before writing JSON may have stderr.
for case in report.get("tests", []):
    if case.get("status") == "failed":
        print("  {name} ({sim_time_ns} ns)".format(**case))
        if case.get("error_message"):
            print("  {}: {}".format(case.get("error_type", "Error"), case["error_message"]))
PY
    tail -20 "$OUT/$b.err"
  fi
}

# Reap any finished workers (detected via atomic done-marker files rather than
# `kill -0`, which still returns 0 on unreaped zombie children; periodic ps
# fallback guards against SIGKILL'd workers).
poll_ticks=0
reap_finished() {
  local check_zombies="${1:-0}"
  local next_pids=()
  local next_benches=()
  local i pid b rc state finished
  for ((i = 0; i < ${#active_pids[@]}; i++)); do
    pid="${active_pids[$i]}"
    b="${active_benches[$i]}"
    finished=0
    if [ -f "$OUT/done/$b" ]; then
      finished=1
    elif [ "$check_zombies" -eq 1 ]; then
      state="$(ps -o state= -p "$pid" 2>/dev/null | tr -d ' ' || true)"
      case "$state" in
        ''|Z*) finished=1 ;;
      esac
    fi
    if [ "$finished" -eq 1 ]; then
      rc=0
      wait "$pid" || rc=$?
      report_bench "$b" "$rc"
    else
      next_pids+=("$pid")
      next_benches+=("$b")
    fi
  done
  if [ "${#next_pids[@]}" -gt 0 ]; then
    active_pids=("${next_pids[@]}")
    active_benches=("${next_benches[@]}")
  else
    active_pids=()
    active_benches=()
  fi
}

echo "Running ${#BENCHES[@]} RTL benches (shard=$SHARD, jobs=$JOBS)"
wall_start=$SECONDS

if [ "$JOBS" -eq 1 ]; then
  for b in "${BENCHES[@]}"; do
    rc=0
    run_bench "$b" || rc=$?
    report_bench "$b" "$rc"
  done
else
  for b in "${BENCHES[@]}"; do
    while [ "${#active_pids[@]}" -ge "$JOBS" ]; do
      sleep 0.1
      poll_ticks=$((poll_ticks + 1))
      if [ $((poll_ticks % 50)) -eq 0 ]; then
        reap_finished 1
      else
        reap_finished 0
      fi
    done
    run_bench "$b" &
    active_pids+=("$!")
    active_benches+=("$b")
  done

  while [ "${#active_pids[@]}" -gt 0 ]; do
    sleep 0.1
    poll_ticks=$((poll_ticks + 1))
    if [ $((poll_ticks % 50)) -eq 0 ]; then
      reap_finished 1
    else
      reap_finished 0
    fi
  done
fi

wall_elapsed=$((SECONDS - wall_start))
if [ "${#failed[@]}" -ne 0 ]; then
  echo "FAILED benches (${#failed[@]}/${#BENCHES[@]}, ${wall_elapsed}s wall): ${failed[*]}" >&2
  exit 1
fi
echo "all ${#BENCHES[@]} RTL benches passed (${wall_elapsed}s wall, shard=$SHARD, jobs=$JOBS)"
