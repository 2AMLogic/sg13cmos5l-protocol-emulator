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
import { execFileSync, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createRequire } from "node:module";
import { test } from "node:test";

import { AsmError, WORD_COUNT, assemble } from "../js/asm.js";
import { FLASH_BYTES, PROGRAMS, RESET_CYCLES, RUN_CYCLES, WIRINGS, decode, hexBytes, hexWords, stimulus } from "../js/sim-stimulus.js";
import { CUSTOM, LOADABLE, NS_PER_CYCLE, createObserver } from "../js/sim-observe.js";
import { buildTimeline, viewAt } from "../js/timeline.js";
import { loadChip, runStimulus } from "../wasm/run_node.mjs";

const SITE = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const ROOT = resolve(SITE, "..");
const read = (path) => readFileSync(resolve(SITE, path), "utf8");

test("the stimulus the page builds is the one the cycle check ran", () => {
  const dir = mkdtempSync(resolve(tmpdir(), "wasm-stimulus-"));
  try {
    execFileSync("python3", [resolve(SITE, "wasm/make_stimulus.py"), "--out", dir], { stdio: ["ignore", "ignore", "inherit"] });
    for (const name of ["uart", "can"]) {
      const python = readFileSync(resolve(dir, `stimulus_${name}.hex`), "utf8").trim().split(/\s+/).map((h) => parseInt(h, 16));
      const js = stimulus(PROGRAMS[name].wiring, hexWords(read(`wasm/images/${name}_sender.hex`)), RUN_CYCLES);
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
  const obB = (0x3n << 60n) | (0xc0n << 52n) | (0x7n << 48n) | (0xf0n << 40n) | (0xf0n << 32n) | (1n << 28n) | (1n << 27n) | (0x42n << 19n) | (1n << 18n) | (0x10n << 10n) | 0x28an;
  const got = decode(1234, pins, 0n, obB);
  assert.equal(got.cycle, 1234);
  assert.deepEqual(got.b, { uo: 0x44, uioOut: 0xa5, uioOe: 0x20, uioIn: 0xf1 });
  assert.deepEqual(got.a, { uo: 0x5a, uioOut: 0x3c, uioOe: 0x0b, uioIn: 0xf1 });
  assert.deepEqual(got.obB, { mboxValid: 0x3, mboxData: 0xc0, runMask: 0x7, uoMask2: 0xf0, uioMask2: 0xf0,
    secLoaded: 0, eng2Loaded: 1, eng0FetchRom: 1, eng0Pc: 0x42, eng2FetchValid: 1, eng2Pc: 0x10,
    writeEngine: 2, writeAddr: 0x8a });
});

test("a cached compiler with a different version stops the build before generation", (t) => {
  const sdk = mkdtempSync(resolve(tmpdir(), "wasm-sdk-"));
  t.after(() => rmSync(sdk, { recursive: true, force: true }));
  const bin = resolve(sdk, "upstream/emscripten");
  mkdirSync(bin, { recursive: true });
  // emsdk 6.0.13 clears inherited EMSDK_* variables in its environment script.
  writeFileSync(resolve(sdk, "emsdk_env.sh"),
    'for name in EMSDK_DIR EMSDK_VERSION; do if printenv "$name" >/dev/null; then unset "$name"; fi; done\n');
  for (const name of ["emcc", "em++"]) {
    writeFileSync(resolve(bin, name), '#!/bin/sh\ntest "$1" = -dumpversion || exit 2\necho 6.0.12\n', { mode: 0o755 });
  }
  const out = resolve(sdk, "out");
  const result = spawnSync(resolve(SITE, "wasm/build.sh"), ["--out", out], {
    encoding: "utf8", env: { ...process.env, EMSDK_DIR: sdk, EMSDK_VERSION: "6.0.13" },
  });
  assert.equal(result.status, 1, result.stderr);
  assert.match(result.stderr, /expected Emscripten 6\.0\.13, found 6\.0\.12/);
  assert.deepEqual(readdirSync(out), []);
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

/* js/sim-worker.js itself, on the committed build, with `self` standing in for the worker scope. */
function loadWorker() {
  const messages = [];
  let settle;
  const self = {
    location: { href: pathToFileURL(resolve(SITE, "js/sim-worker.js")).href },
    postMessage(message) {
      messages.push(message);
      if (["done", "stopped", "error"].includes(message.type)) settle();
    },
    importScripts() {
      const factory = createRequire(import.meta.url)(resolve(SITE, "wasm/chip.js"));
      self.createChipModule = () => factory({ wasmBinary: readFileSync(resolve(SITE, "wasm/chip.wasm")) });
    },
  };
  new Function("self", read("js/sim-worker.js"))(self);
  const send = (data) => self.onmessage({ data });
  const finished = () => new Promise((done) => { settle = done; });
  return { messages, send, finished };
}

const runMessage = (program) => {
  return message(stimulus(PROGRAMS[program].wiring, hexWords(read(`wasm/images/${program}_sender.hex`))));
};
const message = (run) => {
  return { type: "run", load: run.load, run: run.run, cycles: run.cycles,
    flashA: new Uint8Array(FLASH_BYTES).fill(0xFF), flashB: hexBytes(read("wasm/images/flash_watch.hex")) };
};

/* The reference: the same build stepped clock by clock, keeping each clock on which an observed field changed. */
async function perCycle(program, message) {
  const Module = await loadChip(resolve(SITE, "wasm/chip.js"));
  const mask = 0xFFFFFFFFF80003FFn;
  const events = [];
  const edges = [{ cycle: 0, aToB: 1, bToA: 1 }];
  const tx = (board) => (board.uioOe & 0x20) ? (board.uioOut >> 5) & 1 : 1;
  let last = "";
  await runStimulus(Module, [...message.load, ...new Array(message.cycles).fill(message.run)], message.flashA, message.flashB,
    (cycle, pins, obA, obB) => {
      const { a, b } = decode(cycle, pins, obA, obB);
      const aToB = tx(a), bToA = tx(b);
      const shared = aToB & bToA;
      assert.equal((a.uioIn >> 6) & 1, program === "can" ? shared : bToA, `A RX at clock ${cycle}`);
      assert.equal((b.uioIn >> 6) & 1, program === "can" ? shared : aToB, `B RX at clock ${cycle}`);
      if (aToB !== edges.at(-1).aToB || bToA !== edges.at(-1).bToA) edges.push({ cycle, aToB, bToA });
      const key = `${pins} ${obB & mask} ${obA & mask}`;
      if (key !== last) events.push({ cycle, pins: BigInt.asUintN(64, pins), obA: BigInt.asUintN(64, obA), obB: BigInt.asUintN(64, obB) });
      last = key;
    });
  assert.ok(edges.some(({ aToB, bToA }) => aToB !== bToA), "stimulus distinguishes shared and crossed wiring");
  return { events, edges };
}

async function observed(program) {
  const worker = loadWorker();
  const message = runMessage(program);
  const done = worker.finished();
  worker.send(message);
  worker.send(message);          // a second run while one is in progress is ignored
  await done;
  assert.equal(worker.messages.filter((m) => m.type === "done").length, 1);
  assert.equal(worker.messages.filter((m) => m.type === "ready").length, 1);
  const events = worker.messages.filter((m) => m.type === "events").flatMap((m) => m.events);
  const observer = createObserver(program, message.load.length);
  for (const e of events) observer.sample(decode(e.cycle, e.pins, e.obA, e.obB));
  return { message, events, observer };
}

test("DR 0039: board A archives two messages in the second buffer and reads back the first", async () => {
  const chip = await loadChip(resolve(SITE, "wasm/chip.js"));
  const words = hexWords(read("../firmware/examples/s6/s6_message_archive.hex"));
  const { load, run } = stimulus("crossed", words);
  const inputs = [...load];
  const hold = (uiA, clocks) => inputs.push(...new Array(clocks).fill(run | uiA));
  hold(0, 12);
  // Drive the same two-strobe messages as test_s6_dr0039_extensions.py.
  for (const [tag, payload] of [[1, 0x4a], [2, 0xa5]]) {
    hold(0x80 | (tag << 4) | (payload >> 4), 14);
    hold(0, 10);
    hold(0x80 | (payload & 0x0f), 48);
    hold(0, 10);
  }
  hold(0xf0, 40); // Query record zero after the second commit.
  const outputs = [];
  const { flashA, flashB } = runMessage("uart");
  await runStimulus(chip, inputs, flashA, flashB, (cycle, pins) => {
    if (cycle >= load.length) outputs.push(Number(pins & 0xffn));
  });
  const changes = outputs.filter((value, i) => i && value !== outputs[i - 1]);
  // MSG_COUNT twice, then the first record's header, payload and CRC-8/ATM.
  assert.deepEqual(changes.slice(0, 5), [1, 2, 0x14, 0x4a, 0xf1]);
});

test("DR 0039: the assembled loopback reports both recorders and detects a disconnected channel", async () => {
  const original = read("../fpga/icepi_zero/examples/s6_buffer_loopback.asm");
  // On the Icepi both pads feed back. The browser bench wires A[6] to B's transmitter.
  // Move just the second recorder and its driver from bit 6 to the local pull-up on bit 7.
  const local = original.replaceAll("0x50", "0x90").replaceAll("0x40", "0x80");
  const programs = [original, local].map(assemble);
  assert.deepEqual(programs, python([original, local]).map(result => result.words));
  const chip = await loadChip(resolve(SITE, "wasm/chip.js"));
  for (const [index, words] of programs.entries()) {
    const second = index === 0 ? 0x40 : 0x80;
    const { load, run, flashA, flashB } = message(stimulus("crossed", words));
    const a = [], b = [], bytes = [];
    let previous = 0xff;
    await runStimulus(chip, [...load, ...new Array(4096).fill(run)], flashA, flashB,
      (cycle, pins, obA, obB) => {
        if (cycle < load.length) return;
        const board = decode(cycle, pins, obA, obB).a;
        assert.equal(board.uioOe & (~(0x10 | second) | board.uioOut), 0, "only pull the selected pins low");
        // The next clock samples each pad. Two synchronizer clocks precede capture.
        const stamp = cycle - RESET_CYCLES + 3;
        const falling = previous & ~board.uioIn;
        if (falling & 0x10) a.push([board.uioIn, stamp]);
        if (falling & second) b.push([board.uioIn, stamp]);
        previous = board.uioIn;
        bytes.push(board.uo);
      });
    const start = bytes.indexOf(0xa6);
    assert.ok(start >= 0 && start + 45 < bytes.length);
    assert.equal(a.length, 3);
    if (index === 0) {
      assert.equal(b.length, 0);
      assert.deepEqual(bytes.slice(start, start + 3), [0xa6, 3, 0]);
      assert.equal(bytes.at(-1), 0xee, "the unmodified program must report the missing second channel");
      continue;
    }
    assert.equal(b.length, 3);
    assert.deepEqual(bytes.slice(start, start + 3), [0xa6, 3, 3]);
    assert.deepEqual(b.map(([, t], i) => t - a[i][1]), [8, -16, 0]);
    assert.ok((a[2][1] & 0xff) < (a[1][1] & 0xff), "the captured low byte wraps");
    for (let i = 0; i < 3; i++) {
      const pos = start + 12 * (i + 1);
      assert.deepEqual(bytes.slice(pos, pos + 4), [a[i][0], a[i][1] & 0xff, b[i][0], b[i][1] & 0xff]);
    }
    assert.ok(bytes.slice(start + 45).every(byte => byte === 0x5a));
  }
});

test("CAN: the worker reports what the per-cycle reference shows, and the timeline reads it", async () => {
  const { message, events, observer } = await observed("can");
  const reference = await perCycle("can", message);
  assert.deepEqual(events, reference.events);
  assert.deepEqual(observer.facts.edges, reference.edges, "directional traces follow each board's TX driver");
  const { a, b } = observer.facts;
  assert.deepEqual([a.good, a.failed, a.firstFailureAt], [5, 10, 27_152], "exchanges of board A's run phase");
  assert.deepEqual([b.status, b.acceptedAt], [0x44, 162_778]);
  const log = observer.log("test", "2026-01-01");
  const times = log.events.map((event) => event.t);
  assert.deepEqual(times, [...times].sort((x, y) => x - y), "events are in time order");
  const timeline = buildTimeline(log);
  const view = viewAt(timeline, timeline.duration);
  assert.equal(view.bProgram, "can");
  assert.equal(view.times.acceptance.status, "frozen");
  for (const [dir, tx] of [["a_to_b", "aToB"], ["b_to_a", "bToA"]]) {
    const changes = reference.edges.filter((e, i, all) => i > 0 && e[tx] !== all[i - 1][tx]);
    assert.ok(changes.length > 0);
    assert.deepEqual(timeline.lanes[dir][0].times, changes.map((e) => e.cycle * NS_PER_CYCLE));
    assert.deepEqual(timeline.lanes[dir][0].levels, changes.map((e) => e[tx]));
  }
  const samples = events.map(({ cycle, pins, obA, obB }) => decode(cycle, pins, obA, obB));
  const at = (cycle) => viewAt(timeline, cycle * NS_PER_CYCLE);
  assert.equal(at(0).bState, "reset");
  assert.equal(at(0).aSenderEngine, null);
  assert.equal(at(message.load.length - 2).aSenderEngine, null);
  const firstEdge = timeline.episodes[1].tFirstEdge / NS_PER_CYCLE;
  const bootEnd = samples.find(({ cycle, obB }) => cycle > 10 && !obB.eng0FetchRom).cycle;
  assert.deepEqual([firstEdge, bootEnd], [8_846, 58_804]);
  for (const cycle of [firstEdge - 1, firstEdge, 15_000, bootEnd - 1]) {
    const view = at(cycle);
    assert.equal(view.bState, "loading");
    assert.equal(view.bLoad.program, "supervisor");
    assert.equal(view.bLoad.loading, true);
    const { obA, obB } = samples.findLast((sample) => sample.cycle <= cycle);
    assert.equal(obB.eng0FetchRom, 1);
    assert.equal(view.aSenderEngine, 0);
    assert.equal(obA.runMask, 1 << view.aSenderEngine);
    assert.equal(obA.eng2Loaded, 0);
  }
  assert.equal(at(bootEnd).bState, "booting", "the supervisor runs before the classifier is ready");

  // Publish only the events that have arrived. Progress may follow the last event.
  const snapshot = (t, live) => viewAt(buildTimeline(
    { ...log, events: log.events.filter((event) => event.t <= t) }, { durationNs: t, live }), t);
  const beforeEdge = snapshot((firstEdge - 1) * NS_PER_CYCLE, true);
  assert.equal(beforeEdge.times.acceptance.status, "waiting");
  const progress = 40_000 * NS_PER_CYCLE;
  const running = snapshot(progress, true);
  const stopped = snapshot(progress, false);
  for (const measure of ["acceptance", "conversation"]) {
    assert.deepEqual(running.times[measure], { status: "counting", value: progress - firstEdge * NS_PER_CYCLE });
    assert.deepEqual(stopped.times[measure], { status: "missed", value: null });
    assert.equal(view.times[measure].status, "frozen");
  }
  const acceptance = b.acceptedAt * NS_PER_CYCLE;
  const accepted = snapshot(acceptance, true);
  assert.equal(accepted.bState, "loading", "a live acceptance precedes E2's load");
  assert.equal(accepted.times.acceptance.status, "frozen");
  assert.equal(accepted.times.conversation.status, "counting");
  for (const engine of [1, 2]) {
    const writes = samples.filter(({ obB }) => obB.writeEngine === engine);
    assert.deepEqual(writes.map(({ obB }) => obB.writeAddr), Array.from({ length: 256 }, (_, i) => i));
    const loads = log.events.filter((event) => event.board === "B" && event.engine === engine);
    const enabled = samples.find(({ obB }) => obB.runMask & (1 << engine)).cycle;
    assert.ok(enabled > writes.at(-1).cycle, "enable follows the final write and CRC check");
    assert.deepEqual(loads.map(({ kind, t }) => [kind, t / NS_PER_CYCLE]),
      [["load_start", writes[0].cycle], ["load_end", enabled]]);
    for (const cycle of [writes[128].cycle, writes[255].cycle, enabled - 1]) {
      const during = viewAt(timeline, cycle * NS_PER_CYCLE);
      assert.equal(during.bState, "loading");
      assert.equal(during.bLoad.engine, engine);
      assert.equal(during.bLoad.loading, true);
    }
    assert.equal(viewAt(timeline, enabled * NS_PER_CYCLE).bState, engine === 1 ? "listening" : "talking");
  }
});

test("UART: a status that stays 0x00 is still a status that was read", async () => {
  const { observer, message } = await observed("uart");
  const reference = await perCycle("uart", message);
  assert.deepEqual(observer.facts.edges, reference.edges);
  assert.deepEqual([observer.facts.b.status, observer.facts.b.acceptedAt], [0, null]);
});

test("a late recording cannot replace a run, and a late viewer receives the latest run", async (t) => {
  const { followSource, publishRun } = await import("../js/run-source.js");
  const originalWindow = globalThis.window;
  globalThis.window = new EventTarget();
  t.after(() => { globalThis.window = originalWindow; });
  const seen = [];
  let release;
  const pending = followSource(() => new Promise((resolve) => { release = resolve; }), (source) => seen.push(source));
  publishRun("running");
  publishRun("finished");
  release("initial recording");
  await pending;
  assert.deepEqual(seen, ["running", "finished"]);
  await followSource(() => assert.fail("already have the selected run"), (source) => seen.push(source));
  assert.deepEqual(seen, ["running", "finished", "finished"]);
});

/* js/sim.js on a stand-in page: enough DOM to press its button, a worker that records what it is sent. */
test("one start at a time; an early stop claims no run and no speed", async () => {
  const nodes = [], paths = [];
  let frame;
  const context = {
    clearRect() { paths.length = 0; },
    beginPath() { paths.push([]); },
    moveTo(x, y) { paths.at(-1).push(["move", x, y]); },
    lineTo(x, y) { paths.at(-1).push(["line", x, y]); },
    stroke() {}, fillText() {},
  };
  const node = () => {
    const n = { children: [], listeners: {}, textContent: "", value: "", disabled: false, clientWidth: 0,
      classList: { toggle() {} }, setAttribute(key, value) { if (key === "id") n.id = value; },
      append(...c) { n.children.push(...c); }, replaceChildren(...c) { n.children = c; },
      addEventListener(type, f) { n.listeners[type] = f; },
      getContext: () => context };
    nodes.push(n);
    return n;
  };
  const posted = [], fetches = [];
  let worker = null;
  Object.assign(globalThis, {
    document: { readyState: "loading", addEventListener() {}, baseURI: "http://site/", head: node(), body: node(),
      createElement: (tag) => Object.assign(node(), tag === "select" ? { value: "uart" } : {}), querySelector: () => null },
    window: { dispatchEvent() {} },
    devicePixelRatio: 1,
    ResizeObserver: class { observe() {} },
    requestAnimationFrame(draw) { frame = draw; return 1; },
    Worker: class { constructor() { worker = this; } postMessage(m) { posted.push(m); } terminate() {} },
    fetch: (url) => new Promise((answer) => fetches.push(() =>
      answer({ ok: true, text: async () => read(`wasm/images/${String(url).split("/").pop()}`) }))),
  });
  const { mount } = await import("../js/sim.js");
  const card = mount();
  const boardA = () => card.facts.children.find((row) => row.children[0].textContent.startsWith("Board A"))
    .children.map((cell) => cell.textContent);
  const button = nodes.find((n) => n.id === "sim-run");
  const program = nodes.find((n) => n.id === "sim-program");
  const message = nodes.find((n) => n.id === undefined && n.textContent.startsWith("Nothing has run yet"));
  program.value = "can";
  const settle = async () => { fetches.splice(0).forEach((answer) => answer()); await new Promise((r) => setTimeout(r, 0)); };

  button.listeners.click();                 // start
  assert.equal(program.disabled, true, "the selector is held before the fetch returns");
  button.listeners.click();                 // cancels: no second start
  await settle();
  assert.equal(posted.length, 0, "a cancelled start posts no run");
  assert.equal(program.disabled, false);

  button.listeners.click();
  await settle();
  assert.deepEqual(posted.map((m) => m.type), ["run"]);
  button.listeners.click();
  assert.equal(posted.at(-1).type, "stop");
  worker.onmessage({ data: { type: "stopped", cycle: 0, clocksPerSecond: null, realtime: null } });
  assert.match(message.textContent, /not read in the 0\.000 ms simulated/);
  assert.doesNotMatch(message.textContent, /10 ms|NaN/);
  assert.equal(button.textContent, "Run the simulation");

  const source = nodes.find((n) => n.id === "sim-source");
  const wiring = nodes.find((n) => n.id === "sim-wiring");
  const afterAssembly = () => import("../js/asm.js").then(() => new Promise(setImmediate));
  program.value = "own";
  posted.length = 0;
  // Stop before the deferred import resolves, then edit the unsubmitted text.
  source.value = "HALT";
  button.listeners.click();
  button.listeners.click();
  source.value = "LDI";
  await afterAssembly();
  assert.equal(card.error.textContent, "");
  assert.deepEqual([posted.length, fetches.length], [0, 0]);

  source.value = "NOP\nBOGUS";
  button.listeners.click();
  await afterAssembly();
  assert.match(card.error.textContent, /line 2: unknown mnemonic/);
  assert.deepEqual([posted.length, fetches.length, button.textContent], [0, 0, "Run the simulation"]);

  source.value = "HALT";
  wiring.value = "shared";
  button.listeners.click();
  await afterAssembly();
  assert.equal(fetches.length, 1, "only board B's flash image: the source needs nothing from the network");
  frame();
  assert.deepEqual(boardA(), ["Board A uo_out now", "not yet read"]);
  button.listeners.click();
  await settle();
  assert.deepEqual(boardA(), ["Board A uo_out now", "not yet read"]);
  assert.equal(posted.length, 0);

  button.listeners.click();
  await afterAssembly();
  await settle();
  const expected = stimulus("shared", assemble("HALT"));
  assert.deepEqual(posted.map((m) => m.type), ["run"]);
  assert.deepEqual(posted[0].load, expected.load);
  assert.equal(posted[0].run, expected.run);

  // A drives low and B stays idle high. The last edge is older than the 2 ms window.
  worker.onmessage({ data: { type: "events", events: [
    { cycle: 62, pins: 0x2000000000000000n, obA: 0n, obB: 0n },
  ] } });
  worker.onmessage({ data: { type: "done", cycle: 200_000, realtime: null } });
  frame();
  assert.deepEqual(boardA(), ["Board A uo_out now", "0x00"]);
  assert.deepEqual(paths, [96 * 0.42, 96 * 0.95 - 14].map((y) => [["move", 0, y], ["line", 300, y]]));

  // Board B's status byte is its uo_out, bits 31..24 of the pins.
  const statusB = () => card.facts.children.find((row) => row.children[0].textContent === "Board B status")
    .children[1].textContent;
  for (const [uo, text] of [[0x47, "accepted WS2812 (0x47)"], [0x43, "0x43"]]) {
    worker.onmessage({ data: { type: "events", events: [{ cycle: 200_000, pins: BigInt(uo) << 24n, obA: 0n, obB: 0n }] } });
    frame();
    assert.equal(statusB(), text);
  }
});

/* asm.py's own answer for each source: its words, or the line it rejects. */
function python(sources) {
  const script = `
import json, sys
sys.path.insert(0, sys.argv[1])
import asm
def run(text):
    try:
        return {"words": asm.assemble_text(text).words}
    except asm.AsmError as error:
        return {"line": error.line_no}
json.dump([run(text) for text in json.load(sys.stdin)], sys.stdout)`;
  return JSON.parse(execFileSync("python3", ["-c", script, resolve(ROOT, "firmware/tools")],
    { input: JSON.stringify(sources), encoding: "utf8", maxBuffer: 1 << 26 }));
}

const inPage = (text) => {
  try {
    return { words: assemble(text) };
  } catch (error) {
    if (!(error instanceof AsmError)) throw error;
    return { line: error.line };
  }
};

test("the in-page assembler gives asm.py's words for every committed source", () => {
  const dir = resolve(ROOT, "firmware/asm");
  const names = readdirSync(dir, { recursive: true }).filter((name) => name.endsWith(".asm")).sort();
  assert.ok(names.length >= 50);
  const sources = names.map((name) => readFileSync(resolve(dir, name), "utf8"));
  const expected = python(sources);
  names.forEach((name, i) => assert.deepEqual(inPage(sources[i]), expected[i], name));
  assert.ok(expected.filter((result) => result.words).length >= 50);
});

test("the in-page assembler rejects what asm.py rejects, on the same line", () => {
  const rejected = [
    "NOP\nFOO R0", "constructor", "LDI R0, 256", "LDI R0, -1", "LDI R0, 0b1", "WAIT 1_0", "LDI R4, 1", "LDI R0",
    "NOP R0", "SHF R0, UP", "IN R0, UO_OUT", "IN R0, UIO_OUT", "OUT UI_IN, R0", "OUT UIO_IN, R0", "IN R0, toString",
    "WCTL HW_ID, R0", "RCTL R0, RUN", "WCTL 0x0A, R0", "RCTL R0, NOPE", "a:\na: NOP", "JMP nowhere", "JMP 300",
    ".word", ".word 65536", ".word 0x12345", ".word -1", "NOP\n".repeat(WORD_COUNT) + ".word 1", "WCTL CYC_LO, R0",
    "WCTL 0x30, R0", "WCTL CYC_TOP, R0", ".cyclesec", ".cyclesec a\n.cyclesec b", ".endcyclesec", ".cyclesec a\n.endcyclesec",
    ".cyclesec a\nNOP", ".cyclesec a\nNOP\n.endcyclesec\n.cyclesec a", "NOP\n".repeat(WORD_COUNT + 1),
    "NOP\n".repeat(WORD_COUNT) + "JMP end\nend:", "NOP\r\nNOP\rBAD\n",
  ];
  const accepted = [
    "", "nop ; comment", "ldi r1,0X_1f\nout uio_out , r1", "x: y : jmp y", "JMP 0x10\nBZ 007\nwctl 0x1f, r3",
    "HALT\n.word 65535\nt: .word 0xBeEf", "RCTL R2, CYC_HI\nWCTL PM_PAGE, R1\nWCTL 0x26, R0\nRCTL R3, buf_lo\nWCTL CAP2_CFG, R1\nRCTL R0, CYC_TOP\nWCTL 0x37, R2",
    "NOP\n".repeat(WORD_COUNT), "\tNOP\u00a0\u2028HALT\r\n",
  ];
  const expected = python([...rejected, ...accepted]);
  [...rejected, ...accepted].forEach((source, i) => {
    assert.equal("line" in expected[i], i < rejected.length, `asm.py on ${JSON.stringify(source.slice(0, 60))}`);
    assert.deepEqual(inPage(source), expected[i], JSON.stringify(source.slice(0, 60)));
  });
});

/* Drives TX (uio[5]) with a square wave and puts 2 then 1 on uo_out, which from a
   sender program would read as one answered and one failed exchange. */
const CUSTOM_SOURCE = `
      LDI  R0, 0x20
      WCTL UIO_DIR, R0
      LDI  R1, 2
      OUT  UO_OUT, R1
      LDI  R1, 1
      OUT  UO_OUT, R1
      LDI  R1, 0
loop: OUT  UIO_OUT, R0
      WAIT 49
      OUT  UIO_OUT, R1
      WAIT 48
      JMP  loop
`;

test("a visitor's program runs with each wiring, and nothing is claimed for it", async () => {
  assert.deepEqual(Object.keys(WIRINGS), ["crossed", "shared"]);
  for (const wiring of Object.keys(WIRINGS)) {
    const worker = loadWorker();
    const run = message(stimulus(wiring, assemble(CUSTOM_SOURCE), 80_000));
    const done = worker.finished();
    worker.send(run);
    await done;
    assert.equal(worker.messages.at(-1).type, "done", wiring);
    const observer = createObserver(CUSTOM, run.load.length);
    let aHigh = false;
    for (const e of worker.messages.filter((m) => m.type === "events").flatMap((m) => m.events)) {
      const sample = decode(e.cycle, e.pins, e.obA, e.obB);
      observer.sample(sample);
      if (e.cycle < run.load.length) continue;
      // Board B is silent this early: crossed wires leave A's receiver idle, the shared bus returns A's own TX.
      const tx = (sample.a.uioIn >> 5) & 1, rx = (sample.a.uioIn >> 6) & 1;
      assert.equal(rx, wiring === "shared" ? tx : 1, `${wiring}: A RX at clock ${e.cycle}`);
      assert.equal((sample.b.uioIn >> 6) & 1, tx, `${wiring}: B RX at clock ${e.cycle}`);
      aHigh ||= tx === 0;
    }
    assert.ok(aHigh, `${wiring}: the program drove its TX line`);
    assert.deepEqual([observer.facts.a.good, observer.facts.a.failed], [0, 0], wiring);
    const log = observer.log("test", "2026-01-01");
    assert.ok(log.events.every((event) => event.kind !== "round_trip" && event.program !== "uart" && event.program !== "can"));
    // Even if board B names something, a custom run has no right answer to hold it against.
    const last = log.events.at(-1).t;
    const timeline = buildTimeline({ ...log, events: [...log.events, { t: last + 20, kind: "accepted", protocol: "uart", by: "b_status" }] });
    const view = viewAt(timeline, timeline.duration);
    assert.equal(view.aProtocol, CUSTOM);
    assert.deepEqual(view.episode.wrongNames, []);
    assert.deepEqual(view.seen, { ok: 0, failed: 0, wrongNames: [] });
    for (const measure of Object.values(view.times)) assert.equal(measure.status, "none");
    assert.ok(!timeline.states.some(({ state }) => state === "rejecting"), "B held no protocol to reject");
  }
});

test("a name board B holds no program for is not shown as a load", () => {
  const layout = JSON.parse(readFileSync(resolve(ROOT, "firmware/flash_layout_watch.json"), "utf8"));
  assert.deepEqual([...LOADABLE].sort(), layout.slots.filter((slot) => slot.protocol).map((slot) => slot.protocol).sort());
  const observer = createObserver(CUSTOM, 100);
  const idle = { uo: 0, uioIn: 0xFF };
  const observe = (cycle, uo) => observer.sample({ cycle, a: idle, b: { ...idle, uo },
    obB: { runMask: 3, eng0FetchRom: 0, eng2Loaded: 0, secLoaded: 0, writeEngine: 0 } });
  observe(1_000, 0x00);
  observe(2_000, 0x47);
  const timeline = buildTimeline(observer.log("test", "2026-01-01"), { durationNs: 100_000 });
  assert.equal(viewAt(timeline, timeline.duration).bState, "listening");
});
