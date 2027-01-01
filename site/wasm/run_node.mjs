// Copyright (c) 2026 2AMLogic
// SPDX-License-Identifier: Apache-2.0
//
// Runs the WebAssembly build under node over one stimulus, writing the same
// two words per cycle as site/wasm/rtl/board_pair_tb.v, for check_cycle.py:
//
//   node site/wasm/run_node.mjs chip.js stimulus.hex flash_a.hex flash_b.hex out.txt
//
// chip.js is the Emscripten module next to chip.wasm (build.sh); nothing is
// simulated here, the file only feeds the harness the per-cycle input words.

import { createRequire } from "node:module";
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);

function hexBytes(path) {
  return Uint8Array.from(readFileSync(path, "utf8").trim().split(/\s+/).map((h) => parseInt(h, 16)));
}

function hexWords(path) {
  return readFileSync(path, "utf8").trim().split(/\s+/).map((h) => parseInt(h, 16));
}

export async function loadChip(chipJsPath) {
  const factory = require(resolve(chipJsPath));
  return factory({ locateFile: (name) => resolve(dirname(chipJsPath), name) });
}

export async function runStimulus(Module, stimulus, flashA, flashB, onCycle) {
  Module._sim_create();
  for (const [board, bytes] of [[0, flashA], [1, flashB]]) {
    if (bytes.length > Module._sim_flash_bytes()) throw new Error("flash image too large");
    const ptr = Module._malloc(bytes.length);
    Module.HEAPU8.set(bytes, ptr);
    Module._sim_flash_write(board, 0, bytes.length, ptr);
    Module._free(ptr);
  }
  for (let i = 0; i < stimulus.length; i++) {
    Module._sim_input(stimulus[i] >>> 0);
    const pins = Module._sim_step();
    const obB = Module._sim_ob_b();
    const obA = Module._sim_ob_a();
    onCycle(i, pins, obA, obB);
  }
  Module._sim_destroy();
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const [chipJs, stimulusPath, flashAPath, flashBPath, outPath] = process.argv.slice(2);
  if (!outPath) {
    console.error("usage: run_node.mjs chip.js stimulus.hex flash_a.hex flash_b.hex out.txt");
    process.exit(2);
  }
  const Module = await loadChip(chipJs);
  const t0 = performance.now();
  // Emscripten hands a 64-bit result over as a signed BigInt; the trace words are unsigned.
  const fmt = (v) => BigInt.asUintN(64, v).toString(16).padStart(16, "0");
  const lines = [];
  await runStimulus(Module, hexWords(stimulusPath), hexBytes(flashAPath), hexBytes(flashBPath),
    (_cycle, pins, _obA, obB) => lines.push(fmt(pins) + " " + fmt(obB)));
  const dt = performance.now() - t0;
  writeFileSync(outPath, lines.join("\n") + "\n");
  const simSeconds = lines.length * 20e-9;   // 20 ns clock (50 MHz)
  console.log(`run_node: ${lines.length} cycles in ${(dt / 1000).toFixed(1)} s ` +
              `(${(lines.length / dt / 1000).toFixed(2)} Mcycles/s; ${(simSeconds * 1e3).toFixed(2)} ms of the ` +
              `50 MHz clock: ${(simSeconds / (dt / 1000)).toFixed(5)}x real time, ${Math.round(dt / 1000 / simSeconds)}x slower)`);
}
