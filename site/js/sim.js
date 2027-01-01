/*
  Copyright (c) 2026 2AMLogic
  SPDX-License-Identifier: Apache-2.0

  "Run the real design" (issue #899): the panel that runs the chip's RTL,
  compiled to WebAssembly, in a worker and shows what the two boards did. It
  adds its card to the page's panel and is the only place that creates the
  worker, so no WebAssembly is fetched until the visitor asks for a run.
  Everything shown comes from the pins of the simulated boards: the wires, the
  status byte on board B's `uo_out`, the exchanges board A reports on its own
  `uo_out`, and the speed the run actually had.
*/

import { CUSTOM, NS_PER_CYCLE, PROTOCOLS, createObserver } from "./sim-observe.js";
import { publishRun } from "./run-source.js";
import { CLOCK_HZ, FLASH_BYTES, PROGRAMS, WIRINGS, decode, hexBytes, hexWords, stimulus } from "./sim-stimulus.js";

/* The box's starting text: a square wave on the TX line, uio[5]. */
const EXAMPLE = `; Board A runs this. It transmits on uio[5] and receives on uio[6].
        LDI  R0, 0x20
        WCTL UIO_DIR, R0      ; drive uio[5]
        LDI  R1, 0x00
loop:   OUT  UIO_OUT, R0      ; line high
        WAIT 49               ; 51 cycles high including OUT
        OUT  UIO_OUT, R1      ; line low
        WAIT 48               ; 51 cycles low including JMP and OUT
        JMP  loop
`;

const WASM = new URL("../wasm/", import.meta.url);
const WINDOW_CYCLES = 100_000;      // the wires show the last 2 ms of the 50 MHz clock
const STATUS = {
  0x00: "nothing identified yet",
  0x80: "rejected the protocol it held",
  ...Object.fromEntries(Object.entries(PROTOCOLS).map(([code, name]) => [code, `accepted ${name.toUpperCase()}`])),
};
const statusText = (uo) => (STATUS[uo] ? `${STATUS[uo]} (0x${uo.toString(16).padStart(2, "0")})`
                                       : `0x${uo.toString(16).padStart(2, "0")}`);

const CSS = `
.sim-card canvas { width: 100%; height: 96px; display: block; background: #0b0f14; border-radius: 6px; margin-top: 8px; }
.sim-card .sim-row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-top: 8px; }
.sim-card select, .sim-card button { font: inherit; }
.sim-card .sim-own { margin-top: 8px; }
.sim-card textarea { width: 100%; box-sizing: border-box; font: 12px/1.4 ui-monospace, monospace; resize: vertical; margin-top: 4px; }
.sim-card .sim-error { margin-top: 6px; font-weight: 600; }
.sim-card .sim-note { font-size: 0.85em; opacity: 0.8; margin-top: 6px; }
.sim-card .sim-fact { margin-top: 6px; }
.sim-card .sim-lines { margin-top: 6px; display: grid; grid-template-columns: auto 1fr; gap: 2px 10px; }
.sim-card .sim-lines dt { opacity: 0.7 }
.sim-card .sim-lines dd { margin: 0; font-variant-numeric: tabular-nums; }
.sim-card .sim-busy { opacity: 0.6; }
`;

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (key === "text") node.textContent = value;
    else if (key === "class") node.className = value;
    else node.setAttribute(key, value);
  }
  for (const child of children) if (child) node.append(child);
  return node;
}

const ms = (cycles) => `${(cycles / (CLOCK_HZ / 1000)).toFixed(3)} ms`;

/** What the run showed, from the pins alone. */
function summarise() {
  const lines = [];
  const { a, b } = state.observer.facts;
  lines.push(["Board B status", b.status === null ? "not yet read" : statusText(b.status)]);
  if (b.acceptedAt !== null) lines.push(["Board B named a protocol at", ms(b.acceptedAt)]);
  lines.push(["Board B engines running", [..."0123"].filter((i) => (b.runMask >> i) & 1).map((i) => `E${i}`).join(" ") || "none"]);
  lines.push(state.custom ? ["Board A uo_out now", a.uo === null ? "not yet read" : `0x${a.uo.toString(16).padStart(2, "0")}`]
                          : ["Board A exchanges", `${a.good} answered, ${a.failed} failed or timed out`]);
  lines.push(["Clock", `${state.cycle.toLocaleString()} cycles = ${ms(state.cycle)}`]);
  if (state.rate !== null) {
    const slower = Math.round(1 / state.rate);
    lines.push(["Simulation speed", `${state.rate.toFixed(4)}x real time (${slower.toLocaleString()}x slower than the 50 MHz clock)`]);
  }
  return lines;
}

/* phase: "idle", "starting" (fetching, no run posted yet) or "running" (the worker has the run).
   `token` names the latest start, so a cancelled one does nothing when its fetch returns. */
const state = {
  worker: null, phase: "idle", token: 0, cycle: 0, rate: null, label: "", custom: false,
  observer: createObserver("uart", 1),
  dirty: false, frame: 0,
};

function resetState(program = "uart", loadCycles = 1) {
  state.cycle = 0;
  state.rate = null;
  state.custom = program === CUSTOM;
  state.observer = createObserver(program, loadCycles);
}

function onEvent(event) {
  const sample = decode(event.cycle, event.pins, event.obA, event.obB);
  state.cycle = sample.cycle;
  state.observer.sample(sample);
  state.dirty = true;
}

/* The run so far, for the scene and its timeline (js/main.js). */
function publish() {
  publishRun({
    log: state.observer.log(state.label, state.date),
    durationNs: state.cycle * NS_PER_CYCLE,
    live: state.phase === "running",
  });
}

function draw() {
  state.frame = 0;
  const canvas = ui.canvas;
  const width = (canvas.width = Math.max(300, Math.floor(canvas.clientWidth * devicePixelRatio)));
  const height = (canvas.height = Math.floor(96 * devicePixelRatio));
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, width, height);
  const end = Math.max(state.cycle, WINDOW_CYCLES);
  const start = end - WINDOW_CYCLES;
  const x = (cycle) => ((cycle - start) / WINDOW_CYCLES) * width;
  // The initial idle edge at cycle zero precedes or starts every window.
  const { edges } = state.observer.facts;
  const first = edges.findLastIndex((edge) => edge.cycle <= start);
  const lane = (y, pick) => {
    ctx.strokeStyle = "#7fd1ff";
    ctx.lineWidth = Math.max(1.5, devicePixelRatio);
    ctx.beginPath();
    let level = pick(edges[first]);
    ctx.moveTo(0, y - level * 14 * devicePixelRatio);
    for (let i = first + 1; i < edges.length; i++) {
      const edge = edges[i];
      const next = pick(edge);
      if (next === level) continue;
      const nx = x(edge.cycle);
      ctx.lineTo(nx, y - level * 14 * devicePixelRatio);
      ctx.lineTo(nx, y - next * 14 * devicePixelRatio);
      level = next;
    }
    ctx.lineTo(width, y - level * 14 * devicePixelRatio);
    ctx.stroke();
    ctx.fillStyle = "rgba(255,255,255,0.6)";
    ctx.font = `${11 * devicePixelRatio}px system-ui, sans-serif`;
    ctx.fillText(`${ms(start)} .. ${ms(end)}`, 6 * devicePixelRatio, 12 * devicePixelRatio);
  };
  lane(height * 0.42, (e) => e.aToB);
  lane(height * 0.95, (e) => e.bToA);
  const rows = summarise().map(([term, value]) => el("div", { class: "sim-lines" },
    el("dt", { text: term }), el("dd", { text: value })));
  ui.facts.replaceChildren(...rows);
  state.dirty = false;
}

function scheduleDraw() {
  if (state.frame || !state.dirty) return;
  state.frame = requestAnimationFrame(draw);
}

function setPhase(phase) {
  state.phase = phase;
  ui.run.textContent = phase === "idle" ? "Run the simulation" : "Stop";
  ui.program.disabled = ui.wiring.disabled = ui.source.disabled = phase !== "idle";
  ui.card.classList.toggle("sim-busy", phase === "starting");
}

const fetchText = (name) => fetch(new URL(name, WASM)).then((r) => {
  if (!r.ok) throw new Error(`${name}: HTTP ${r.status}`);
  return r.text();
});

/* A worker that failed is dropped; the next run starts a fresh one. */
function fail(message) {
  state.worker?.terminate();
  state.worker = null;
  setPhase("idle");
  ui.message.textContent = message;
}

/* The visitor's source, assembled in the page; null when it is rejected (the reason is shown).
   The source goes no further than this: only the words reach the worker. */
function assembleSource(assemble, source) {
  try {
    const words = assemble(source);
    if (!words.length) throw new Error("the program has no instructions");
    return words;
  } catch (error) {
    ui.error.textContent = `Not assembled, so nothing ran: ${error.message}`;
    return null;
  }
}

async function start() {
  if (state.phase !== "idle") return;
  const custom = ui.program.value === "own";
  const program = custom ? CUSTOM : ui.program.value;
  const wiring = custom ? ui.wiring.value : PROGRAMS[program].wiring;
  const token = ++state.token;
  setPhase("starting");          // reserved before the first await: one start at a time
  ui.error.textContent = "";
  let own = null;
  if (custom) {
    const source = ui.source.value;
    let assembler;
    try {
      assembler = await import("./asm.js");
    } catch (error) {
      if (token === state.token) fail(`Could not load the assembler: ${error.message}`);
      return;
    }
    if (token !== state.token) return;
    own = assembleSource(assembler.assemble, source);
    if (!own) {
      setPhase("idle");
      return;
    }
  }
  ui.message.textContent = "Fetching the WebAssembly build and the firmware images...";
  resetState(program);
  state.dirty = true;
  scheduleDraw();
  try {
    const [flash, image] = await Promise.all([fetchText("images/flash_watch.hex"), custom ? null : fetchText(PROGRAMS[program].image)]);
    if (token !== state.token) return;
    const run = stimulus(wiring, own ?? hexWords(image));
    resetState(program, run.load.length);
    state.label = `this run, in your browser: board A runs ${custom ? CUSTOM : `the ${PROGRAMS[program].name}`}`;
    state.date = new Date().toISOString().slice(0, 10);
    if (!state.worker) state.worker = new Worker(new URL("js/sim-worker.js", document.baseURI), { name: "chip-simulation" });
    state.worker.onmessage = ({ data }) => onMessage(data);
    state.worker.onerror = (error) => fail(`The simulation stopped: ${error.message}`);
    state.worker.postMessage({ type: "run", load: run.load, run: run.run, cycles: run.cycles,
      flashA: new Uint8Array(FLASH_BYTES).fill(0xFF), flashB: hexBytes(flash) });
    setPhase("running");
    ui.message.textContent = "Running...";
    scheduleDraw();
  } catch (error) {
    if (token === state.token) fail(`Could not start the simulation: ${error.message}`);
  }
}

function stop() {
  if (state.phase === "starting") {
    state.token += 1;
    setPhase("idle");
    ui.message.textContent = "Stopped before the run began: nothing was simulated.";
  } else if (state.phase === "running") {
    state.worker.postMessage({ type: "stop" });
  }
}

function finished(type, cycles) {
  const { a, b } = state.observer.facts;
  const named = b.acceptedAt !== null
    ? `Board B named a protocol at ${ms(b.acceptedAt)}`
      + (state.custom ? ` while board A ran ${CUSTOM}; its status was ${statusText(b.status)}.` : `; board A then had ${a.good} exchanges answered.`)
    : b.status === null
      ? `Board B's status was not read in the ${ms(cycles)} simulated.`
      : `Board B named no protocol in the ${ms(cycles)} simulated; its status was ${statusText(b.status)}.`;
  return `${type === "done" ? "Finished. " : "Stopped. "}${named}`;
}

function onMessage(data) {
  switch (data.type) {
    case "loading":
      ui.message.textContent = data.step === "chip.js" ? "Loading the WebAssembly build..." : "Starting the model...";
      break;
    case "ready":
      state.rate = null;
      break;
    case "events":
      for (const event of data.events) onEvent(event);
      scheduleDraw();
      break;
    case "progress":
      state.rate = data.realtime;
      state.cycle = data.cycle;
      ui.message.textContent = `Running: cycle ${data.cycle.toLocaleString()}`
        + (data.realtime === null ? "" : ` at ${data.realtime.toFixed(4)}x real time`);
      state.dirty = true;
      scheduleDraw();
      publish();
      break;
    case "done":
    case "stopped":
      state.rate = data.realtime;
      state.cycle = data.cycle;
      setPhase("idle");
      ui.message.textContent = finished(data.type, data.cycle);
      state.dirty = true;
      scheduleDraw();
      if (data.cycle > 0) publish();
      break;
    case "error":
      fail(`The simulation failed: ${data.message}`);
      break;
    default:
  }
}

let ui = null;

function build() {
  if (ui) return ui;
  document.head.append(el("style", { text: CSS }));
  const options = Object.entries(PROGRAMS).map(([id, p]) => el("option", { value: id, text: p.name }));
  options.push(el("option", { value: "own", text: "Your own program" }));
  const program = el("select", { id: "sim-program", "aria-label": "What board A sends" }, ...options);
  const run = el("button", { type: "button", id: "sim-run", text: "Run the simulation" });
  const message = el("p", { class: "sim-fact", role: "status", "aria-live": "polite",
    text: "Nothing has run yet. The WebAssembly build is fetched only when you run it." });
  const notes = el("p", { class: "sim-note" });
  const facts = el("div");
  const canvas = el("canvas", { id: "sim-wires", role: "img",
    "aria-label": "Transmit levels over the last two milliseconds, board A above and board B below" });
  const source = el("textarea", { id: "sim-source", rows: "12", wrap: "off", spellcheck: "false", autocapitalize: "off" });
  source.value = EXAMPLE;
  const wiring = el("select", { id: "sim-wiring" },
    ...Object.entries(WIRINGS).map(([id, text]) => el("option", { value: id, text })));
  wiring.value = "crossed";
  const error = el("p", { class: "sim-error", role: "alert" });
  const own = el("div", { class: "sim-own" },
    el("label", { for: "sim-source", text: "Board A's program (assembly, at most 256 words). It is assembled here; nothing is uploaded." }),
    source,
    el("div", { class: "sim-row" }, el("label", { for: "sim-wiring", text: "Wires" }), wiring),
    error);
  const card = el("section", { class: "card sim-card", id: "sim-card", "aria-labelledby": "sim-title" },
    el("h2", { id: "sim-title", text: "Run the real design" }),
    el("p", { text: "Simulation: this repository's RTL, compiled to WebAssembly, steps in a worker while you watch. " +
      "Board A takes its program over its pins; board B boots from its flash and is not told anything. " +
      "Both boards are the design of the scene above, and what they do is whatever the run produced." }),
    el("div", { class: "sim-row" }, el("label", { for: "sim-program", text: "Board A runs" }), program, run),
    own, notes, message, canvas, facts);
  ui = { program, run, message, notes, facts, canvas, card, source, wiring, error };
  const showNote = () => {
    const p = PROGRAMS[program.value];      // none for the visitor's own
    own.hidden = Boolean(p);
    notes.textContent = p ? p.note + (p.fact ? ` ${p.fact}` : "") : "";
  };
  program.addEventListener("change", showNote);
  run.addEventListener("click", () => {
    if (state.phase === "idle") start();
    else stop();
  });
  new ResizeObserver(() => { state.dirty = true; scheduleDraw(); }).observe(canvas);
  showNote();
  resetState();
  state.dirty = true;
  return ui;
}

export function mount(panel = document.querySelector("#panel") || document.body) {
  const ui = build();
  panel.append(ui.card);
  scheduleDraw();
  return ui;
}

if (typeof document !== "undefined" && document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", () => mount());
} else if (typeof document !== "undefined") {
  mount();
}
