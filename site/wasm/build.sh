#!/usr/bin/env bash
# Copyright (c) 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
#
# Build the browser simulation of issue #899: the unmodified RTL of `src/` and
# `rtl/` with `rtl/board_pair.v`, through Verilator (`--cc`) and a pinned
# Emscripten, to `chip.js` + `chip.wasm` next to this script.
#
#   site/wasm/build.sh [--out DIR]
#
# Emscripten is pinned below and installed into $EMSDK_DIR (default:
# `<repo>/target-wasm/emsdk`, git-ignored) on first use; nothing on the host
# outside that directory is touched. Verilator is whatever `verilator` is on
# PATH (5.054 for the committed build; the version goes into the build log).
#
# Inputs: src/tt_um_2amlogic_protocol_emulator.v, rtl/*.v, rtl/vendor/*.v,
# site/wasm/rtl/board_pair.v, site/wasm/harness.cpp. Output: chip.js, chip.wasm.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
OUT="$HERE"
while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT="$2"; shift 2 ;;
    *) echo "usage: build.sh [--out DIR]" >&2; exit 2 ;;
  esac
done

EMSDK_VERSION="${EMSDK_VERSION:-6.0.13}"
EMSDK_DIR="${EMSDK_DIR:-$ROOT/target-wasm/emsdk}"
mkdir -p "$(dirname "$EMSDK_DIR")" "$OUT"

# $EMSDK_DIR is the caller's: nothing in it is ever removed. A directory that
# is not an emsdk checkout is only cloned into when it is absent or empty.
if [ ! -f "$EMSDK_DIR/emsdk_env.sh" ]; then
  if [ -e "$EMSDK_DIR" ] && { [ ! -d "$EMSDK_DIR" ] || [ -n "$(ls -A "$EMSDK_DIR")" ]; }; then
    echo "build.sh: $EMSDK_DIR exists and is not an emsdk checkout; refusing to touch it (set EMSDK_DIR to a new or empty directory)" >&2
    exit 1
  fi
  git clone --quiet --depth 1 --branch "$EMSDK_VERSION" https://github.com/emscripten-core/emsdk "$EMSDK_DIR"
fi
if [ ! -x "$EMSDK_DIR/upstream/emscripten/emcc" ]; then
  echo "build.sh: installing emsdk $EMSDK_VERSION into $EMSDK_DIR" >&2
  (cd "$EMSDK_DIR" && ./emsdk install "$EMSDK_VERSION" >/dev/null && ./emsdk activate "$EMSDK_VERSION" >/dev/null)
fi
# emsdk_env.sh clears exported EMSDK_* overrides. Keep the caller's SDK
# and version selection in this shell for the compiler check below.
export -n EMSDK_DIR EMSDK_VERSION
# shellcheck disable=SC1091
source "$EMSDK_DIR/emsdk_env.sh" >/dev/null

# Check the compiler we will actually invoke, including on a warm checkout.
EMLIB="$EMSDK_DIR/upstream/emscripten"
compiler_version="$("$EMLIB/em++" -dumpversion)"
if [[ "$compiler_version" != "$EMSDK_VERSION" ]]; then
  echo "build.sh: expected Emscripten $EMSDK_VERSION, found $compiler_version in $EMSDK_DIR. Activate the requested SDK or select a fresh EMSDK_DIR." >&2
  exit 1
fi

VERILATOR_ROOT="$(cd "$(dirname "$(dirname "$(readlink -f "$(command -v verilator)")")")" && pwd)"
[ -f "$VERILATOR_ROOT/include/verilated.cpp" ] || VERILATOR_ROOT="$VERILATOR_ROOT/share/verilator"
[ -f "$VERILATOR_ROOT/include/verilated.cpp" ] || { echo "build.sh: verilated.cpp not found under $VERILATOR_ROOT" >&2; exit 1; }

OBJ="$OUT/obj_dir"
RTL=(
  "$ROOT/src/tt_um_2amlogic_protocol_emulator.v"
  "$ROOT/rtl/protocol_core.v"
  "$ROOT/rtl/protocol_program_memory.v"
  "$ROOT/rtl/protocol_boot_rom.v"
  "$ROOT/rtl/protocol_engine_shim.v"
  "$ROOT/rtl/protocol_extension.v"
  "$ROOT/rtl/vendor/RM_IHPSG13_1P_1024x16_c2_bm_bist.v"
  "$ROOT/rtl/vendor/RM_IHPSG13_1P_core_behavioral_bm_bist.v"
)

echo "build.sh: $(verilator --version), Emscripten $compiler_version" >&2
rm -rf "$OBJ"
# --cc only: the C++ is compiled by emcc below, never by Verilator's make.
# --no-timing: the 1024x16 macro model has one zero-delay statement (`#0`) in an
# initial block; nothing in the build depends on a delay (check_cycle.py compares it).
(cd "$ROOT" && verilator --cc --top-module board_pair -DFUNCTIONAL -Wno-fatal --no-timing --x-assign 0 --x-initial 0 \
   -O3 --Mdir "$OBJ" "${RTL[@]}" "$HERE/rtl/board_pair.v")

# Every generated C++ file but tracing and the DPI stubs (there are no DPI
# imports or exports; Verilator says its __Dpi.cpp need not be compiled then).
SOURCES=()
for cpp in "$OBJ"/*.cpp; do
  [ -f "$cpp" ] || continue
  case "${cpp##*/}" in *__Trace*|*__Dpi*) continue ;; esac
  SOURCES+=("$cpp")
done
[ "${#SOURCES[@]}" -gt 0 ] || { echo "build.sh: verilator produced no C++" >&2; exit 1; }

# VL_IGNORE_UNKNOWN_ARCH: Verilator's `verilatedos.h` has no wasm32 branch for
# VL_CPU_RELAX (a busy-wait hint); this takes its documented no-op.
"$EMLIB/em++" -O2 --no-entry -std=c++17 -DVL_IGNORE_UNKNOWN_ARCH \
  -s MODULARIZE=1 -s EXPORT_NAME=createChipModule -s ENVIRONMENT=web,node \
  -s ALLOW_MEMORY_GROWTH=1 -s INITIAL_MEMORY=16MB -s STACK_SIZE=1MB \
    -s EXPORTED_RUNTIME_METHODS=HEAPU8,HEAPU32 \
  -s EXPORTED_FUNCTIONS=_malloc,_free,_sim_create,_sim_destroy,_sim_flash_bytes,_sim_flash_write,_sim_input,_sim_step,_sim_run,_sim_pins,_sim_ob_a,_sim_ob_b,_sim_version \
  -I"$OBJ" -I"$VERILATOR_ROOT/include" -I"$VERILATOR_ROOT/include/vltstd" -I"$HERE" \
  "${SOURCES[@]}" "$VERILATOR_ROOT/include/verilated.cpp" "$VERILATOR_ROOT/include/verilated_threads.cpp" \
  "$HERE/harness.cpp" \
  -o "$OUT/chip.js"

rm -rf "$OBJ"
# The licences of the runtime code in chip.wasm and chip.js.
cp "$EMLIB/LICENSE" "$OUT/LICENSE.emscripten.txt"
cp "$EMLIB/system/lib/libc/musl/COPYRIGHT" "$OUT/LICENSE.musl.txt"
cp "$EMLIB/system/lib/libcxx/LICENSE.TXT" "$OUT/LICENSE.libcxx.txt"
cp "$EMLIB/system/lib/libcxxabi/LICENSE.TXT" "$OUT/LICENSE.libcxxabi.txt"
cp "$EMLIB/system/lib/compiler-rt/LICENSE.TXT" "$OUT/LICENSE.compiler-rt.txt"
cp "$EMLIB/system/lib/libunwind/LICENSE.TXT" "$OUT/LICENSE.libunwind.txt"
printf '%s\n' "dlmalloc (Doug Lea's malloc), as shipped in Emscripten's system/lib/dlmalloc.c," \
  "which says of itself that it is by Doug Lea and released to the public domain" \
  "(<http://creativecommons.org/publicdomain/zero/1.0/>)." \
  "This file is a notice, not a licence text: there is none to quote." > "$OUT/LICENSE.dlmalloc.txt"
echo "build.sh: wrote $OUT/chip.js $(wc -c < "$OUT/chip.js" | tr -d ' ') bytes, $OUT/chip.wasm $(wc -c < "$OUT/chip.wasm" | tr -d ' ') bytes" >&2
