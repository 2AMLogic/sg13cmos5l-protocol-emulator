/*
  Copyright (c) 2026 2AMLogic
  SPDX-License-Identifier: Apache-2.0

  The worker behind "Run the real design" (issue #899). js/sim.js creates it
  when the visitor asks for the simulation; only then does anything here fetch
  the Emscripten glue (wasm/chip.js) and the WebAssembly (wasm/chip.wasm). The
  page sends the whole run -- board A's input words, the run word, both flash
  images -- so this file holds no protocol, pin or stimulus knowledge: it steps
  the model and reports every clock on which a pin or an observed field
  changed, as BigInt words that js/sim-stimulus.js decodes. Nothing leaves
  the browser.

  pins word: {uio_in_b[63:56], uio_in_a[55:48], uio_out_b[47:40], uio_oe_b[39:32],
              uo_out_b[31:24], uio_out_a[23:16], uio_oe_a[15:8], uo_out_a[7:0]}

  Messages in:  {type: "run", load: [words], run: word, cycles, flashA, flashB}
                {type: "stop"}
  Messages out: {type: "loading", step}   {type: "ready", cycles}
                {type: "events", events: [{cycle, pins, obA, obB}]}
                {type: "progress", cycle, clocksPerSecond, realtime}
                {type: "done" | "stopped", cycle, clocksPerSecond, realtime}
                {type: "error", message}
*/

let Module = null;
let active = false;          // a run is in progress: one at a time
let running = false;         // false: the run in progress was asked to stop

const CHUNK = 20_000;        // clocks per sim_run call at most
const PROGRESS_MS = 250;
const CLOCK_HZ = 50_000_000;
const OB_UI_MASK = 0xFFFFFFFFF80003FFn;   // harness.cpp's: includes secondary SRAM writes

async function loadModule() {
  if (Module) return Module;
  self.postMessage({ type: "loading", step: "chip.js" });
  self.importScripts("../wasm/chip.js");
  Module = await self.createChipModule({ locateFile: (name) => new URL("../wasm/" + name, self.location.href).href });
  return Module;
}

function writeFlash(board, bytes) {
  const ptr = Module._malloc(bytes.length);
  Module.HEAPU8.set(bytes, ptr);
  const rc = Module._sim_flash_write(board, 0, bytes.length, ptr);
  Module._free(ptr);
  if (rc !== 0) throw new Error(`sim_flash_write(${board}) refused ${bytes.length} bytes`);
}

const u64 = (v) => BigInt.asUintN(64, v);

async function run({ load, run: runWord, cycles, flashA, flashB }) {
  const Module_ = await loadModule();
  self.postMessage({ type: "loading", step: "chip.wasm" });
  Module_._sim_destroy();      // no state (SRAM, flash) carries over from an earlier run
  Module_._sim_create();
  writeFlash(0, flashA);
  writeFlash(1, flashB);
  const total = load.length + cycles;
  self.postMessage({ type: "ready", cycles: total });

  const started = performance.now();
  let lastProgress = started;
  const batch = [];
  let i = 0;
  let lastPins, lastMaskedA, lastMaskedB;
  while (i < total && running) {
    let pins;
    if (i < load.length) {               // one clock per input word
      Module_._sim_input(load[i] >>> 0);
      pins = Module_._sim_step();
      i += 1;
    } else {                             // the run word, many clocks, until something observed changes
      i += Module_._sim_run(runWord >>> 0, Math.min(CHUNK, total - i));
      pins = Module_._sim_pins();
    }
    const obB = Module_._sim_ob_b();
    const obA = Module_._sim_ob_a();
    const maskedA = obA & OB_UI_MASK;
    const maskedB = obB & OB_UI_MASK;
    if (pins !== lastPins || maskedA !== lastMaskedA || maskedB !== lastMaskedB) {
      lastPins = pins;
      lastMaskedA = maskedA;
      lastMaskedB = maskedB;
      batch.push({ cycle: i - 1, pins: u64(pins), obA: u64(obA), obB: u64(obB) });
    }
    const now = performance.now();
    if (now - lastProgress >= PROGRESS_MS) {
      if (batch.length) self.postMessage({ type: "events", events: batch.splice(0) });
      const seconds = (now - started) / 1000;
      self.postMessage({ type: "progress", cycle: i, ...speed(i, seconds) });
      lastProgress = now;
      await new Promise((resolve) => setTimeout(resolve, 0));   // let a "stop" arrive
    }
  }
  if (batch.length) self.postMessage({ type: "events", events: batch.splice(0) });
  const seconds = (performance.now() - started) / 1000;
  self.postMessage({ type: running ? "done" : "stopped", cycle: i, ...speed(i, seconds) });
}

/* A speed is reported only when there is something to measure. */
const speed = (cycles, seconds) => (cycles > 0 && seconds > 0
  ? { clocksPerSecond: cycles / seconds, realtime: cycles / CLOCK_HZ / seconds }
  : { clocksPerSecond: null, realtime: null });

self.onmessage = (event) => {
  const message = event.data || {};
  if (message.type === "stop") {
    running = false;
    return;
  }
  if (message.type === "run" && Array.isArray(message.load) && !active) {
    active = running = true;
    run(message)
      .catch((error) => self.postMessage({ type: "error", message: String((error && error.message) || error) }))
      .finally(() => { active = running = false; });
  }
};
