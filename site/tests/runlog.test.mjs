import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { LogError, SOURCE_LABELS, UNIFIED_FORMAT, boardOf, localLogUrl, parseRunLog } from "../js/runlog.js";

const SAMPLE = readFileSync(new URL("../sample/handmade-log.json", import.meta.url), "utf8");
const UNIFIED_SAMPLE = readFileSync(new URL("../../docs/data/run_log_sample.jsonl", import.meta.url), "utf8");
const HEADER = {
  format: "protocol-emulator-run-log",
  version: 1,
  source: "synthetic",
  time_unit: "ns",
};

function logWith(events, extra = {}) {
  return JSON.stringify({ ...HEADER, ...extra, events });
}

export function sampleLog() {
  return parseRunLog(SAMPLE);
}

test("the sample log parses and is labelled as hand-made", () => {
  const log = sampleLog();
  assert.equal(log.header.source, "synthetic");
  assert.equal(SOURCE_LABELS[log.header.source], "Hand-made, not a run");
  assert.match(log.header.label, /not a run/i);
  assert.equal(log.header.seed, null);
  assert.equal(log.header.commit, null);
  assert.equal(log.events.length, 942);
  assert.equal(log.warnings.length, 0);
  assert.ok(log.events.every((event, i) => i === 0 || event.t >= log.events[i - 1].t));
  assert.deepEqual(log.lanes, { a_to_b: 4, b_to_a: 4 });
});

test("logs that are not simulation or hardware still need a known source label", () => {
  const events = [{ t: 0, kind: "switch", from: "uart", to: "can", by: "a_log" }];
  assert.throws(() => parseRunLog(logWith(events, { source: undefined })), LogError);
  assert.throws(() => parseRunLog(logWith(events, { source: "guess" })), LogError);
  assert.throws(() => parseRunLog(logWith(events, { version: 2 })), /unsupported run log version/);
  assert.throws(() => parseRunLog(logWith(events, { time_unit: "us" })), /time_unit/);
  assert.throws(() => parseRunLog(logWith(events, { format: "other" })), /not a/);
  assert.throws(() => parseRunLog(""), LogError);
});

test("malformed events are refused", () => {
  const bad = [
    [{ kind: "edge", dir: "a_to_b", lane: 0, level: 1 }],
    [{ t: 1, kind: "edge", dir: "sideways", lane: 0, level: 1 }],
    [{ t: 1, kind: "edge", dir: "a_to_b", lane: 0, level: 2 }],
    [{ t: 1, kind: "switch", from: "uart" }],
    [{ t: 1, kind: "accepted", protocol: "can", by: "b_status" }, { t: 0, kind: "rejected", protocol: "uart", by: "b_status" }],
    [{ t: 1, kind: "load_start", board: "C", engine: 2, program: "can" }],
    [{ t: 1, kind: "round_trip", sent: 1, reply: 2, by: "a_log" }],
    [{ t: 1, kind: "score", protocol: "can", score: 1.5 }],
  ];
  for (const events of bad) {
    assert.throws(() => parseRunLog(logWith(events)), LogError, JSON.stringify(events));
  }
});

test("events with the same time keep their order and unknown kinds are only warned about", () => {
  const events = [
    { t: 3, kind: "weather", by: "sim" },
    { t: 5, kind: "rejected", protocol: "uart", by: "b_status" },
    { t: 5, kind: "accepted", protocol: "can", by: "b_status" },
  ];
  const log = parseRunLog(logWith(events));
  assert.deepEqual(log.events.map((event) => event.kind), ["rejected", "accepted"]);
  assert.equal(log.warnings.length, 1);
  assert.match(log.warnings[0], /weather/);
});

test("a JSON Lines log with a header record parses like the document form", () => {
  const events = [
    { t: 0, kind: "edge", dir: "a_to_b", lane: 0, level: 0, by: "wire" },
    { t: 10, kind: "edge", dir: "a_to_b", lane: 0, level: 1, by: "wire" },
    { t: 20, kind: "accepted", protocol: "can", by: "b_status" },
  ];
  const lines = [JSON.stringify({ ...HEADER, events: undefined }), ...events.map((event) => JSON.stringify(event))].join("\n");
  const log = parseRunLog(lines);
  assert.equal(log.header.version, 1);
  assert.deepEqual(log.events, events);
});

test("a log is only fetched from the page's own origin over HTTP(S)", () => {
  const base = "https://pages.example/site/index.html";
  assert.equal(localLogUrl("sample/handmade-log.json", base), "https://pages.example/site/sample/handmade-log.json");
  assert.equal(localLogUrl("/runs/a.json", base), "https://pages.example/runs/a.json");
  for (const url of ["https://example.net/run.json", "//example.net/run.json", "\\\\example.net/run.json", " //example.net/run.json", "/\t/example.net/run.json", "data:application/json,{}", "http://pages.example/run.json"]) {
    assert.throws(() => localLogUrl(url, base), LogError, JSON.stringify(url));
  }
  assert.throws(() => localLogUrl("sample/handmade-log.json", "file:///site/index.html"), LogError);
});

test("names inherited from Object.prototype are not event kinds or sources", () => {
  const log = parseRunLog(logWith([{ t: 0, kind: "constructor" }, { t: 1, kind: "toString" }]));
  assert.equal(log.events.length, 0);
  assert.equal(log.warnings.length, 2);
  assert.throws(() => parseRunLog(logWith([], { source: "constructor" })), LogError);
});

test("boardOf attributes byte and edge events by direction or explicit board", () => {
  assert.equal(boardOf({ kind: "byte", dir: "a_to_b", value: 1 }), "A");
  assert.equal(boardOf({ kind: "byte", dir: "b_to_a", value: 2 }), "B");
  assert.equal(boardOf({ kind: "edge", dir: "a_to_b", lane: 0, level: 0 }), "A");
  assert.equal(boardOf({ kind: "edge", dir: "b_to_a", lane: 0, level: 1 }), "B");
  assert.equal(boardOf({ kind: "accepted", protocol: "can" }), "B");
  assert.equal(boardOf({ kind: "load_start", board: "A" }), "A");
});

test("the unified 2am-protocol-run-log sample parses with provenance, lanes and trimmed spans", () => {
  const log = parseRunLog(UNIFIED_SAMPLE);
  assert.equal(log.header.format, UNIFIED_FORMAT);
  assert.equal(log.header.version, 1);
  assert.equal(log.source, "synthetic");
  assert.equal(log.header.seed, 896);
  assert.equal(log.header.commit, "7a106c475");
  assert.equal(log.header.trimmed, true);
  assert.deepEqual(log.idleLevels, { a_to_b: [1, 0], b_to_a: [1] });
  assert.equal(log.warnings.length, 0);
  assert.ok(log.events.some((event) => event.kind === "score"));
  assert.ok(log.events.some((event) => event.kind === "one_way_decode"));
  assert.throws(() => parseRunLog(`${UNIFIED_SAMPLE}\n\n${UNIFIED_SAMPLE.split("\n")[1]}`), LogError);
});

test("an engine load may report a whole four-page image and no more", () => {
  const loaded = (count) => UNIFIED_SAMPLE.replace('"word_count":96', `"word_count":${count}`);
  assert.notEqual(loaded(1024), UNIFIED_SAMPLE);
  assert.doesNotThrow(() => parseRunLog(loaded(1024)));
  assert.throws(() => parseRunLog(loaded(1025)), /word_count must be 1\.\.1024/);
});
