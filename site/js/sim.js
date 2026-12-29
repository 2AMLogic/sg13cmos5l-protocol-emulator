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

import { CLOCK_HZ, FLASH_BYTES, PROGRAMS, decode, hexBytes, hexWords, stimulus } from "./sim-stimulus.js";

const WASM = new URL("../wasm/", import.meta.url);
const WINDOW_CYCLES = 100_000;      // the wires show the last 2 ms of the 50 MHz clock
const STATUS = {
  0x00: "nothing identified yet",
  0x80: "rejected the protocol it held",
  0x42: "accepted UART", 0x44: "accepted CAN", 0x45: "accepted I2C", 0x46: "accepted SPI", 0x47: "accepted WS2812",
};
const statusText = (uo) => (STATUS[uo] ? `${STATUS[uo]} (0x${uo.toString(16).padStart(2, "0")})`
                                       : `0x${uo.toString(16).padStart(2, "0")}`);

const CSS = `
.sim-card canvas { width: 100%; height: 96px; display: block; background: #0b0f14; border-radius: 6px; margin-top: 8px; }
.sim-card .sim-row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-top: 8px; }
.sim-card select, .sim-card button { font: inherit; }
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
  const b = state.b;
  lines.push(["Board B status", b.status === null ? "not yet read" : statusText(b.status)]);
  if (b.acceptedAt !== null) lines.push(["Board B named a protocol at", ms(b.acceptedAt)]);
  lines.push(["Board B engines running", [..."0123"].filter((i) => (b.runMask >> i) & 1).map((i) => `E${i}`).join(" ") || "none"]);
  lines.push(["Board A exchanges", `${state.a.good} answered, ${state.a.failed} failed or timed out`]);
  lines.push(["Clock", `${state.cycle.toLocaleString()} cycles = ${ms(state.cycle)}`]);
  if (state.rate !== null) {
    const slower = Math.round(1 / state.rate);
    lines.push(["Simulation speed", `${state.rate.toFixed(4)}x real time (${slower.toLocaleString()}x slower than the 50 MHz clock)`]);
  }
  return lines;
}

const state = {
  worker: null, running: false, cycle: 0, rate: null,
  a: { uo: 0, good: 0, failed: 0, rxd: 1 },
  b: { uo: 0, status: null, acceptedAt: null, runMask: 0, rxd: 1 },
  edges: [],          // {cycle, aToB, bToA}: the two wires at each change
  dirty: false, frame: 0,
};

function resetState() {
  state.cycle = 0;
  state.rate = null;
  state.a = { uo: 0, good: 0, failed: 0, rxd: 1 };
  state.b = { uo: 0, status: null, acceptedAt: null, runMask: 0, rxd: 1 };
  state.edges = [{ cycle: 0, aToB: 1, bToA: 1 }];
}

function onEvent(event) {
  const { cycle, a, b, obB } = decode(event.cycle, event.pins, event.obA, event.obB);
  state.cycle = cycle;
  /* Board A's `uo_out`: a two-cycle pulse, bit 1 after an answered exchange, bit 0 after a failed one. */
  if (a.uo === 0x02 && state.a.uo !== 0x02) state.a.good += 1;
  if (a.uo === 0x01 && state.a.uo !== 0x01) state.a.failed += 1;
  if (a.uo <= 0x02) state.a.uo = a.uo;
  /* Board B's `uo_out` is a level (DR 0034 section 2.2), once Engine 0 runs the supervisor. */
  if (obB.eng0FetchRom === 0) {
    if (b.uo !== state.b.uo) {
      if ((b.uo & 0x40) && state.b.acceptedAt === null) state.b.acceptedAt = cycle;
      state.b.status = b.uo;
    }
    state.b.uo = b.uo;
    state.b.runMask = obB.runMask;
  }
  const aToB = (b.uioIn >> 6) & 1, bToA = (a.uioIn >> 6) & 1;
  if (aToB !== state.a.rxd || bToA !== state.b.rxd) {
    state.a.rxd = aToB;
    state.b.rxd = bToA;
    state.edges.push({ cycle, aToB, bToA });
  }
  state.dirty = true;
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
  const lane = (y, pick) => {
    ctx.strokeStyle = "#7fd1ff";
    ctx.lineWidth = Math.max(1.5, devicePixelRatio);
    ctx.beginPath();
    let level = 1, begun = false, px = 0;
    for (const edge of state.edges) {
      if (edge.cycle < start) { level = pick(edge); continue; }
      if (!begun) { begun = true; px = 0; ctx.moveTo(px, y - level * 14 * devicePixelRatio); }
      const nx = x(edge.cycle);
      const next = pick(edge);
      if (next !== level) {
        ctx.lineTo(nx, y - level * 14 * devicePixelRatio);
        ctx.lineTo(nx, y - next * 14 * devicePixelRatio);
        level = next;
      }
      px = nx;
    }
    ctx.lineTo(width, y - level * 14 * devicePixelRatio);
    if (!begun) ctx.lineTo(width, y - 14 * devicePixelRatio);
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

function setRunning(running) {
  state.running = running;
  ui.run.textContent = running ? "Stop" : "Run the simulation";
  ui.program.disabled = running;
  ui.card.classList.toggle("sim-busy", false);
}

async function start() {
  const program = ui.program.value;
  const base = new URL(PROGRAMS[program].image, WASM);
  ui.card.classList.add("sim-busy");
  ui.message.textContent = "Fetching the WebAssembly build and the firmware images...";
  resetState();
  try {
    const [flash, image] = await Promise.all([
      fetch(new URL("images/flash_watch.hex", WASM)).then((r) => { if (!r.ok) throw new Error(`flash_watch.hex: HTTP ${r.status}`); return r.text(); }),
      fetch(base).then((r) => { if (!r.ok) throw new Error(`${PROGRAMS[program].image}: HTTP ${r.status}`); return r.text(); }),
    ]);
    const run = stimulus(hexWords(image));
    if (!state.worker) state.worker = new Worker(new URL("js/sim-worker.js", document.baseURI), { name: "chip-simulation" });
    state.worker.onmessage = ({ data }) => onMessage(data);
    state.worker.onerror = (error) => { ui.message.textContent = `The simulation stopped: ${error.message}`; setRunning(false); };
    state.worker.postMessage({ type: "run", load: run.load, run: run.run, cycles: run.cycles,
      flashA: new Uint8Array(FLASH_BYTES).fill(0xFF), flashB: hexBytes(flash) });
    setRunning(true);
    ui.message.textContent = "Running...";
    scheduleDraw();
  } catch (error) {
    ui.message.textContent = `Could not start the simulation: ${error.message}`;
    ui.card.classList.remove("sim-busy");
  }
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
      ui.message.textContent = `Running: cycle ${data.cycle.toLocaleString()} at ${data.realtime.toFixed(4)}x real time`;
      state.dirty = true;
      scheduleDraw();
      break;
    case "done":
    case "stopped": {
      state.rate = data.realtime;
      setRunning(false);
      ui.card.classList.remove("sim-busy");
      const named = state.b.acceptedAt === null
        ? "Board B's status never left 0x00 in this run: it named nothing in the 10 ms shown."
        : `Board B named a protocol at ${ms(state.b.acceptedAt)}; board A then had ${state.a.good} exchanges answered.`;
      ui.message.textContent = (data.type === "done" ? "Finished. " : "Stopped. ") + named;
      state.dirty = true;
      scheduleDraw();
      break;
    }
    case "error":
      setRunning(false);
      ui.card.classList.remove("sim-busy");
      ui.message.textContent = `The simulation failed: ${data.message}`;
      break;
    default:
  }
}

let ui = null;

function build() {
  if (ui) return ui;
  document.head.append(el("style", { text: CSS }));
  const options = Object.entries(PROGRAMS).map(([id, p]) => el("option", { value: id, text: p.name }));
  const program = el("select", { id: "sim-program", "aria-label": "What board A sends" }, ...options);
  const run = el("button", { type: "button", id: "sim-run", text: "Run the simulation" });
  const message = el("p", { class: "sim-fact", role: "status", "aria-live": "polite",
    text: "Nothing has run yet. The WebAssembly build is fetched only when you run it." });
  const notes = el("p", { class: "sim-note" });
  const facts = el("div");
  const canvas = el("canvas", { id: "sim-wires", role: "img",
    "aria-label": "The two wires between the boards over the last two milliseconds" });
  const card = el("section", { class: "card sim-card", id: "sim-card", "aria-labelledby": "sim-title" },
    el("h2", { id: "sim-title", text: "Run the real design" }),
    el("p", { text: "Simulation: this repository's RTL, compiled to WebAssembly, steps in a worker while you watch. " +
      "Board A takes its program over its pins; board B boots from its flash and is not told anything. " +
      "Both boards are the design of the scene above, and what they do is whatever the run produced." }),
    el("div", { class: "sim-row" }, el("label", { for: "sim-program", text: "Board A runs" }), program, run),
    notes, message, canvas, facts);
  ui = { program, run, message, notes, facts, canvas, card };
  const showNote = () => {
    const p = PROGRAMS[program.value];
    notes.textContent = p.note + (p.fact ? ` ${p.fact}` : "");
  };
  program.addEventListener("change", showNote);
  run.addEventListener("click", () => {
    if (state.running) {
      state.worker.postMessage({ type: "stop" });
      return;
    }
    start();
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
