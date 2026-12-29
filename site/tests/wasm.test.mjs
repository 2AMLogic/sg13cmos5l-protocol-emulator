// Copyright (c) 2026 2AMLogic
// SPDX-License-Identifier: Apache-2.0
//
// "Run the real design" (issue #899): what holds without a browser.
//   node --test site/tests/wasm.test.mjs
//
// The stimulus the page builds in JavaScript is the Python's, stimulus by
// stimulus (so the page runs what check_cycle.py compared with Icarus Verilog);
// nothing on the page fetches the WebAssembly before the visitor asks; the
// build and the firmware images are pinned by digest and served with their
// licences.

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { test } from "node:test";

import { RUN_CYCLES, decode, hexWords, stimulus } from "../js/sim-stimulus.js";

const SITE = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const ROOT = resolve(SITE, "..");
const read = (path) => readFileSync(resolve(SITE, path), "utf8");

test("the stimulus the page builds is the one the cycle check ran", () => {
  const dir = mkdtempSync(resolve(tmpdir(), "wasm-stimulus-"));
  try {
    execFileSync("python3", [resolve(SITE, "wasm/make_stimulus.py"), "--out", dir], { stdio: ["ignore", "ignore", "inherit"] });
    for (const name of ["uart", "can"]) {
      const python = readFileSync(resolve(dir, `stimulus_${name}.hex`), "utf8").trim().split(/\s+/).map((h) => parseInt(h, 16));
      const js = stimulus(hexWords(read(`wasm/images/${name}_sender.hex`)), RUN_CYCLES);
      const words = [...js.load, ...new Array(js.cycles).fill(js.run)];
      assert.equal(words.length, python.length, `${name}: cycle count`);
      assert.deepEqual(words, python, `${name}: the JavaScript input words differ from make_stimulus.py's`);
    }
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("decode reads the pins and observation words as board_pair.v lays them out", () => {
  const pins = (0xf1f1n << 48n) | (0xa5n << 40n) | (0x20n << 32n) | (0x44n << 24n) | (0x3cn << 16n) | (0x0bn << 8n) | 0x5an;
  const obB = (0x3n << 60n) | (0xc0n << 52n) | (0x7n << 48n) | (0xf0n << 40n) | (0xf0n << 32n) | (1n << 28n) | (1n << 27n) | (0x42n << 19n) | (1n << 18n) | (0x10n << 10n);
  const got = decode(1234, pins, 0n, obB);
  assert.equal(got.cycle, 1234);
  assert.deepEqual(got.b, { uo: 0x44, uioOut: 0xa5, uioOe: 0x20, uioIn: 0xf1 });
  assert.deepEqual(got.a, { uo: 0x5a, uioOut: 0x3c, uioOe: 0x0b, uioIn: 0xf1 });
  assert.deepEqual(got.obB, { mboxValid: 0x3, mboxData: 0xc0, runMask: 0x7, uoMask2: 0xf0, uioMask2: 0xf0,
    eng2Loaded: 1, eng0FetchRom: 1, eng0Pc: 0x42, eng2FetchValid: 1, eng2Pc: 0x10 });
});

test("nothing fetches the WebAssembly before the visitor asks", () => {
  const html = read("index.html");
  assert.match(html, /<script type="module" src="js\/sim\.js"><\/script>/);
  assert.doesNotMatch(html, /wasm\//);
  const scripts = readdirSync(resolve(SITE, "js")).filter((name) => name.endsWith(".js"));
  for (const name of scripts) {
    const text = read(`js/${name}`);
    if (name === "sim.js" || name === "sim-worker.js") continue;
    // a fetch, an import or a URL of the build: what loading it would take
    assert.doesNotMatch(text, /(\bfetch\(|\bimport\(|new URL\(|importScripts\()\s*["'`][^"'`]*wasm\//,
      `${name} loads the WebAssembly build`);
    assert.doesNotMatch(text, /sim-worker/, `${name} starts the simulation worker`);
  }
  const sim = read("js/sim.js");
  // The worker -- and with it the fetch of chip.js and chip.wasm -- is created in start(), the click handler's path.
  const start = sim.indexOf("async function start()");
  assert.ok(start > 0);
  assert.match(sim.slice(start), /new Worker\(/);
  assert.doesNotMatch(sim.slice(0, start), /new Worker\(/, "sim.js creates the worker outside start()");
  assert.match(sim, /run\.addEventListener\("click"/);
  assert.doesNotMatch(sim, /\bhttps?:\/\//);
  const worker = read("js/sim-worker.js");
  assert.match(worker, /importScripts\("\.\.\/wasm\/chip\.js"\)/);
  assert.doesNotMatch(worker, /\bhttps?:\/\//);
  assert.ok(existsSync(resolve(SITE, "js", "../wasm/chip.js")));
});

test("the build and the firmware images are pinned by digest and served with their licences", () => {
  const sums = read("wasm/SHA256SUMS").trim().split("\n").map((line) => line.split(/\s+/));
  assert.ok(sums.length >= 5);
  for (const [sum, name] of sums) {
    assert.doesNotMatch(name, /\.\.|^\//);
    const bytes = readFileSync(resolve(SITE, "wasm", name));
    assert.equal(createHash("sha256").update(bytes).digest("hex"), sum, `${name} differs from SHA256SUMS`);
  }
  const names = sums.map(([, name]) => name);
  for (const name of ["chip.js", "chip.wasm", "images/flash_watch.hex", "images/uart_sender.hex", "images/can_sender.hex"]) {
    assert.ok(names.includes(name), `${name} is not pinned`);
  }
  for (const name of ["LICENSE.emscripten.txt", "LICENSE.musl.txt", "LICENSE.libcxx.txt", "LICENSE.dlmalloc.txt",
    "LICENSE.verilator.lgpl-3.0.txt", "LICENSE.verilator.artistic-2.0.txt"]) {
    assert.ok(readFileSync(resolve(SITE, "wasm", name), "utf8").length > 100, `${name} is missing or empty`);
  }
  assert.match(read("wasm/chip.js"), /createChipModule/);
  const wasm = readFileSync(resolve(SITE, "wasm/chip.wasm"));
  assert.equal(wasm.readUInt32LE(0), 0x6d736100, "chip.wasm is not a WebAssembly binary");
});
