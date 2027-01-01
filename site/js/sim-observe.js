/*
  Copyright (c) 2026 2AMLogic
  SPDX-License-Identifier: Apache-2.0

  What a live run showed (issue #899): the worker's decoded samples in, the
  panel's facts and the run-log events the scene's timeline reads out. Pure:
  no DOM, no worker. Every event comes from a pin or observation word of the
  run, except board A's load and switch marker, which are the input words the
  page itself fed to board A.
*/

import { CLOCK_HZ, RESET_CYCLES } from "./sim-stimulus.js";

export const NS_PER_CYCLE = 1e9 / CLOCK_HZ;
/* The status bytes by which board B says it accepted a protocol (DR 0034). */
export const PROTOCOLS = Object.freeze({ 0x42: "uart", 0x44: "can", 0x45: "i2c", 0x46: "spi", 0x47: "ws2812" });

/* The program name of a visitor's own source. Nothing is known about what it
   sends, so none of the two sender programs' conventions apply to it. */
export const CUSTOM = "your program";

/* The names board B's flash holds a program for (firmware/flash_layout_watch.json).
   B can name others, which it then has nothing to load for. */
export const LOADABLE = new Set(["uart", "can"]);

/**
 * `program` is board A's ("uart", "can" or CUSTOM); `loadCycles` the number of
 * load words, the last of which is run-phase edge 0.
 */
export function createObserver(program, loadCycles) {
  const custom = program === CUSTOM;
  const runStart = loadCycles - 1;
  const loadStart = (RESET_CYCLES + 1) * NS_PER_CYCLE;
  const events = [
    { t: RESET_CYCLES * NS_PER_CYCLE, kind: "load_start", board: "B", engine: 0, program: "supervisor", by: "sim" },
    { t: loadStart, kind: "load_start", board: "A", engine: 0, program, by: "a_log" },
  ];
  const facts = {
    a: { uo: custom ? null : 0, good: 0, failed: 0, firstFailureAt: null },
    b: { status: null, acceptedAt: null, runMask: 0 },
    edges: [{ cycle: 0, aToB: 1, bToA: 1 }],   // the two wires at each change
  };
  let switched = false, booted = false, protocol = null;
  const pendingLoads = new Map();

  function sample({ cycle, a, b, obB }) {
    const t = cycle * NS_PER_CYCLE;
    // Board B's conversation engine (E2) needs both its run bit and a loaded SRAM.
    const responderRunning = Boolean((obB.runMask & 4) && (obB.eng2Loaded || (obB.secLoaded & 4)));
    const classifierRunning = Boolean(obB.runMask & 2);
    /* A sample is taken at every pin change, and MODE dropping is not one: stamp these at run-phase edge 0. */
    if (!switched && cycle >= runStart) {
      switched = true;
      const at = runStart * NS_PER_CYCLE;
      events.push(
        { t: at, kind: "load_end", board: "A", engine: 0, program, by: "a_log" },
        { t: at, kind: "switch", from: "idle", to: program, priorProtocol: null, by: "a_log",
          // A custom run has no protocol to judge board B against, and no replies to expect.
          ...(custom && { slotKind: "custom", truthProtocol: null, interaction: "none" }) });
    }
    // W1 is each transmitter's own contribution, including its idle pull-up.
    // On CAN, both W2 receivers see the AND and cannot identify the driver.
    const aToB = (a.uioIn >> 5) & 1, bToA = (b.uioIn >> 5) & 1;
    const last = facts.edges[facts.edges.length - 1];
    if (aToB !== last.aToB) events.push({ t, kind: "edge", dir: "a_to_b", lane: 0, level: aToB, by: "wire" });
    if (bToA !== last.bToA) events.push({ t, kind: "edge", dir: "b_to_a", lane: 0, level: bToA, by: "wire" });
    if (aToB !== last.aToB || bToA !== last.bToA) facts.edges.push({ cycle, aToB, bToA });
    /* Board A's `uo_out` is its sender's report only in the run phase (before it, the load CRC): a two-cycle
       pulse, bit 1 after an answered exchange, bit 0 after a failed one. A visitor's program may drive it
       for anything, so there it is only the latest value. */
    if (cycle > runStart && custom) facts.a.uo = a.uo;
    else if (cycle > runStart) {
      if (a.uo === 0x02 && facts.a.uo !== 0x02) {
        facts.a.good += 1;
        events.push({ t, kind: "round_trip", ok: true, by: "a_log" });
      }
      if (a.uo === 0x01 && facts.a.uo !== 0x01) {
        facts.a.failed += 1;
        facts.a.firstFailureAt ??= cycle;
        events.push({ t, kind: "round_trip", ok: false, by: "a_log" });
      }
      if (a.uo <= 0x02) facts.a.uo = a.uo;
    }
    /* Board B's `uo_out` is a level (DR 0034 section 2.2), once Engine 0 runs the supervisor. */
    if (cycle > RESET_CYCLES && obB.eng0FetchRom === 0) {
      if (!booted) {
        booted = true;
        events.push({ t, kind: "load_end", board: "B", engine: 0, program: "supervisor", responderRunning, classifierRunning, by: "sim" });
      }
      facts.b.runMask = obB.runMask;
      if (b.uo !== facts.b.status) {
        if (b.uo & 0x40) {
          facts.b.acceptedAt ??= cycle;
          protocol = PROTOCOLS[b.uo] ?? `0x${b.uo.toString(16)}`;
          events.push({ t, kind: "accepted", protocol, responderRunning, by: "b_status",
            ...(!LOADABLE.has(protocol) && { noImage: true }) });
        } else if (b.uo === 0x80) {
          events.push({ t, kind: "rejected", protocol: protocol ?? "current", by: "b_status" });
        }
        facts.b.status = b.uo;
      }
    }
    // The supervisor writes the stopped SRAM, checks the image CRC, then
    // enables that engine. A failed or interrupted load has no end event.
    const target = obB.writeEngine;
    if (target && !pendingLoads.has(target)) {
      const name = target === 1 ? "classifier" : target === 2 && protocol ? protocol : "program";
      pendingLoads.set(target, name);
      events.push({ t, kind: "load_start", board: "B", engine: target, program: name, by: "sim" });
    }
    for (const [engine, name] of pendingLoads) {
      if (obB.runMask & (1 << engine)) {
        events.push({ t, kind: "load_end", board: "B", engine, program: name, responderRunning, classifierRunning, by: "sim" });
        pendingLoads.delete(engine);
      }
    }
  }

  /** The run so far as the object `js/timeline.js` builds from. */
  const log = (label, date) => ({
    header: { source: "simulation", label, seed: null, commit: null, date },
    source: "simulation",
    startsInReset: true,
    custom,
    lanes: { a_to_b: 4, b_to_a: 4 },
    events,
    warnings: [],
  });

  return { sample, facts, log };
}
