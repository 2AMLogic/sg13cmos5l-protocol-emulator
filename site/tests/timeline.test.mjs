import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { parseRunLog } from "../js/runlog.js";
import { createPlayback } from "../js/playback.js";
import { benchJump } from "../js/live.js";
import {
  MEASURES,
  STATES,
  buildTimeline,
  edgesBetween,
  formatDuration,
  levelAt,
  loadText,
  measureAt,
  nextSwitch,
  stateAt,
  viewAt,
} from "../js/timeline.js";

const SAMPLE = readFileSync(new URL("../sample/handmade-log.json", import.meta.url), "utf8");
const UNIFIED_SAMPLE = readFileSync(new URL("../../docs/data/run_log_sample.jsonl", import.meta.url), "utf8");
const RECORDED = readFileSync(new URL("../recorded/follow-sim.jsonl", import.meta.url), "utf8");
const HEADER = { format: "protocol-emulator-run-log", version: 1, source: "simulation", time_unit: "ns", seed: 7, commit: "abc", date: "2026-12-24" };

function timelineOf(events, extra = {}) {
  return buildTimeline(parseRunLog(JSON.stringify({ ...HEADER, ...extra, events })));
}

const sample = buildTimeline(parseRunLog(SAMPLE));

test("bench playback skips only long unsampled gaps and preserves the next event", () => {
  const events = [{ t: 0 }, { t: 4e6 }, { t: 60e9 }, { t: 60e9 + 100 }];
  assert.equal(benchJump(events, 3e6), null);
  assert.equal(benchJump(events, 5e6), null);
  assert.equal(benchJump(events, 6e6), 60e9 - 20000);
  assert.equal(benchJump(events, 60e9 - 20000), null);
  assert.equal(benchJump(events, 60e9 + 100), null);
});

const BENCH_HEADER = {
  type: "header", format: "2am-protocol-run-log", schema_version: 1, source_kind: "simulation", seed: 1, git_commit: "abc1234",
  date_utc: "2027-01-01T00:00:00Z", time_unit: "ns", origin_t_ns: 0, trimmed: true, bench: true,
  lanes: [...["a_to_b", "b_to_a"].flatMap((direction) => [0, 1].map((n) => ({ id: `${direction}_${n}`, direction, idle_level: 1 }))),
    { id: "sw_marker", direction: "marker", idle_level: 0 }],
};
const benchLog = (events) => parseRunLog([BENCH_HEADER, ...events]
  .map((event) => JSON.stringify(event.type === "header" ? event : { observed_by: "board_a_log", ...event })).join("\n"));
const benchSwitch = (t_ns, slot, protocol, levels) => [
  { type: "protocol_switch", t_ns, slot, slot_kind: "protocol", protocol, interaction: "round_trip" },
  { type: "marker_pulse", t_ns, slot, lane: "sw_marker", levels },
];
const benchEdge = (t_ns, lane, level, extra = {}) => ({ type: "wire_edge", t_ns, lane, level, ...extra });

test("marker levels correct lanes that moved while nobody sampled them, without starting the clock", () => {
  const high = { a_to_b_0: 1, a_to_b_1: 1, b_to_a_0: 1, b_to_a_1: 1 };
  const log = benchLog([
    ...benchSwitch(0, 0, "spi", high), benchEdge(100, "a_to_b_1", 0), benchEdge(200, "b_to_a_0", 0),
    { type: "dropped_edge_span", t_ns: 300, end_t_ns: 400, dropped_edges: 2, lanes: ["a_to_b_0"], final_levels: { a_to_b_0: 0 } },
    ...benchSwitch(5000, 1, "uart", { ...high, b_to_a_0: 0 }), benchEdge(6000, "a_to_b_0", 0),
  ]);
  const timeline = buildTimeline(log);
  const levels = (t) => Object.values(timeline.lanes).flatMap((lanes) => lanes.slice(0, 2).map((lane) => levelAt(lane, t)));
  assert.deepEqual(levels(4999), [0, 0, 0, 1]);
  assert.deepEqual(levels(5000), [1, 1, 0, 1]);
  assert.deepEqual(levels(6000), [0, 1, 0, 1]);
  assert.equal(log.events.filter((event) => event.kind === "edge" && event.t === 5000).length, 2);
  assert.equal(log.events.filter((event) => event.kind === "edge" && event.t === 0).length, 0);
  assert.equal(timeline.episodes[2].tFirstEdge, 6000);
  for (const bad of [{ sw_marker: 1 }, { nope: 1 }, { a_to_b_0: 2 }, [], null]) {
    assert.throws(() => benchLog(benchSwitch(0, 0, "spi", bad)), /levels/);
  }
});

test("a reply outside the sampled lanes is not captured, a fully sampled slot without one is missed", () => {
  const conversation = (log, slot, t, options) => measureAt(buildTimeline(log, options).episodes[slot + 1], "conversation", t);
  const events = (extra) => [...benchSwitch(0, 0, "spi"), benchEdge(100, "a_to_b_0", 0), benchEdge(200, "a_to_b_0", 1, extra)];
  const ended = { lanes_end: { slot: 0, t_ns: 200 } };
  for (const options of [{ live: true }, {}]) {
    assert.deepEqual(conversation(benchLog(events(ended)), 0, 199, options), { status: "counting", value: 99 });
    assert.deepEqual(conversation(benchLog(events(ended)), 0, 200, options), { status: "uncaptured", value: null });
  }
  assert.equal(conversation(benchLog(events()), 0, 200).status, "missed");
  // Noted on the last logged event although sampling ended a little later, or on an event of the next slot.
  assert.equal(conversation(benchLog(events({ lanes_end: { slot: 0, t_ns: 250 } })), 0, 200).status, "uncaptured");
  const late = benchLog([...events(), ...benchSwitch(900, 1, "uart"), benchEdge(950, "a_to_b_0", 0, ended)]);
  assert.equal(conversation(late, 0, 899).status, "uncaptured");
  assert.equal(conversation(late, 1, 950).status, "missed");
  for (const bad of [{ slot: 1, t_ns: 200 }, { slot: 0, t_ns: -1 }, { slot: 0 }, null]) {
    assert.throws(() => benchLog(events({ lanes_end: bad })), /lanes_end/);
  }
});

test("the sample log yields one episode per switch plus the opening conversation", () => {
  assert.equal(sample.episodes.length, 4);
  assert.deepEqual(sample.pairs, [["uart", "can"], ["can", "uart"], ["uart", "i2c"]]);
  assert.deepEqual(sample.episodes.map((episode) => episode.marker), [null, 420000, 1700000, 2700000]);
  assert.deepEqual(sample.episodes.map((episode) => episode.tFirstEdge), [null, 504000, 1784000, 2784000]);
  assert.equal(sample.duration, 3392300);
});

test("the three times run from the first edge of the new protocol, never from A's marker", () => {
  const expected = [
    [null, null, null],
    [24000, 212000, 590000],
    [30000, 175000, 468774],
    [22000, 140000, 404700],
  ];
  sample.episodes.forEach((episode, i) => {
    assert.deepEqual(MEASURES.map((measure) => episode.times[measure]), expected[i], `episode ${i}`);
  });
  const first = sample.episodes[1];
  assert.equal(first.tRejected - first.marker, 108000);
  assert.equal(first.times.rejection, first.tRejected - first.tFirstEdge);
  assert.deepEqual(first.roundTrips, { ok: 3, failed: 3 });
  assert.deepEqual(first.wrongNames, []);
  assert.equal(first.acceptedName, "can");
});

test("board B walks talking, rejecting, listening, loading, talking at every switch", () => {
  assert.deepEqual(sample.states, [
    { t: 20000, state: "talking" },
    { t: 504000, state: "rejecting" },
    { t: 528000, state: "listening" },
    { t: 716000, state: "loading" },
    { t: 801920, state: "talking" },
    { t: 1784000, state: "rejecting" },
    { t: 1814000, state: "listening" },
    { t: 1959000, state: "loading" },
    { t: 2044920, state: "talking" },
    { t: 2784000, state: "rejecting" },
    { t: 2806000, state: "listening" },
    { t: 2924000, state: "loading" },
    { t: 3009920, state: "talking" },
  ]);
  assert.ok(sample.states.every((step) => STATES.includes(step.state)));
  assert.equal(stateAt(sample, 0), "talking");
  assert.equal(stateAt(sample, 503999), "talking");
  assert.equal(stateAt(sample, 504000), "rejecting");
  assert.equal(stateAt(sample, 715999), "listening");
  assert.equal(stateAt(sample, 716000), "loading");
  assert.equal(stateAt(sample, 801919), "loading");
  assert.equal(stateAt(sample, 801920), "talking");
  assert.equal(stateAt(sample, sample.duration), "talking");
});

test("B does not answer while it is rejecting, listening or loading", () => {
  for (const episode of sample.episodes.slice(1)) {
    const quiet = sample.events.filter((event) => event.kind === "edge" && event.dir === "b_to_a" && event.t >= episode.tFirstEdge && event.t < episode.tLoadEnd);
    assert.deepEqual(quiet, [], `episode ${episode.index}`);
  }
});

test("the live counters count, freeze at the logged event, and never invent a time", () => {
  const episode = sample.episodes[1];
  assert.deepEqual(measureAt(episode, "rejection", 420000), { status: "waiting", value: null });
  assert.deepEqual(measureAt(episode, "rejection", 504000), { status: "counting", value: 0 });
  assert.deepEqual(measureAt(episode, "rejection", 520000), { status: "counting", value: 16000 });
  assert.deepEqual(measureAt(episode, "rejection", 528000), { status: "frozen", value: 24000 });
  assert.deepEqual(measureAt(episode, "rejection", 900000), { status: "frozen", value: 24000 });
  assert.deepEqual(measureAt(episode, "conversation", 900000), { status: "counting", value: 396000 });
  assert.deepEqual(measureAt(episode, "conversation", 1094000), { status: "frozen", value: 590000 });
  assert.deepEqual(measureAt(sample.episodes[0], "rejection", 100000), { status: "none", value: null });
});

test("a time the log does not reach is reported as missed, not as zero", () => {
  const timeline = timelineOf([
    { t: 0, kind: "switch", from: "uart", to: "can", by: "a_log" },
    { t: 1000, kind: "edge", dir: "a_to_b", lane: 0, level: 0, by: "wire" },
    { t: 2000, kind: "edge", dir: "a_to_b", lane: 0, level: 1, by: "wire" },
    { t: 2500, kind: "rejected", protocol: "uart", by: "b_status" },
  ]);
  const [episode] = timeline.episodes.slice(1);
  assert.deepEqual(episode.times, { rejection: 1500, acceptance: null, conversation: null });
  assert.deepEqual(measureAt(episode, "acceptance", 2000), { status: "counting", value: 1000 });
  assert.deepEqual(measureAt(episode, "acceptance", 2500), { status: "missed", value: null });
  assert.equal(stateAt(timeline, 2500), "listening");
});

test("a switch with no new edges has no first edge and no times", () => {
  const timeline = timelineOf([
    { t: 0, kind: "switch", from: "uart", to: "silence", by: "a_log" },
    { t: 5000, kind: "rejected", protocol: "uart", by: "b_status" },
  ]);
  const episode = timeline.episodes[1];
  assert.equal(episode.tFirstEdge, null);
  assert.deepEqual(episode.times, { rejection: null, acceptance: null, conversation: null });
  assert.equal(stateAt(timeline, 5000), "listening");
});

test("without engine loads in the log, B goes from accepted straight to talking", () => {
  const events = [
    { t: 0, kind: "switch", from: "uart", to: "can", by: "a_log" },
    { t: 1000, kind: "edge", dir: "a_to_b", lane: 0, level: 0, by: "wire" },
    { t: 2000, kind: "rejected", protocol: "uart", by: "b_status" },
    { t: 3000, kind: "accepted", protocol: "can", by: "b_status" },
  ];
  const timeline = timelineOf(events);
  assert.deepEqual(timeline.states.map((step) => step.state), ["talking", "rejecting", "listening", "talking"]);
  assert.deepEqual(timeline.states.map((step) => step.t), [0, 1000, 2000, 3000]);
  assert.equal(viewAt(timeline, 3500).bProgram, "can");
});

test("a wrong name is counted, and only the correct name ends the acceptance time", () => {
  const events = [
    { t: 0, kind: "switch", from: "uart", to: "can", by: "a_log" },
    { t: 1000, kind: "edge", dir: "a_to_b", lane: 0, level: 0, by: "wire" },
    { t: 2000, kind: "rejected", protocol: "uart", by: "b_status" },
    { t: 3000, kind: "accepted", protocol: "i2c", by: "b_status" },
    { t: 3000, kind: "load_start", board: "B", engine: 2, program: "i2c", by: "sim" },
    { t: 4000, kind: "load_end", board: "B", engine: 2, program: "i2c", by: "sim" },
    { t: 4500, kind: "rejected", protocol: "i2c", by: "b_status" },
    { t: 6000, kind: "accepted", protocol: "can", by: "b_status" },
    { t: 6000, kind: "load_start", board: "B", engine: 2, program: "can", by: "sim" },
    { t: 7000, kind: "load_end", board: "B", engine: 2, program: "can", by: "sim" },
  ];
  const timeline = timelineOf(events);
  const episode = timeline.episodes[1];
  assert.deepEqual(episode.wrongNames, ["i2c"]);
  assert.equal(episode.acceptedName, "i2c");
  assert.equal(episode.times.acceptance, 5000);
  assert.deepEqual(timeline.states.map((step) => step.state), ["talking", "rejecting", "listening", "loading", "talking", "listening", "loading", "talking"]);
  assert.equal(viewAt(timeline, 4100).bProgram, "i2c");
  assert.equal(viewAt(timeline, 7100).bProgram, "can");
});

test("the sample log has no classifier scores and the view shows none", () => {
  assert.equal(sample.hasScores, false);
  for (let t = 0; t <= sample.duration; t += 20000) {
    assert.deepEqual(viewAt(sample, t).scores, []);
  }
});

test("classifier scores appear only as logged, latest per protocol within the episode", () => {
  const events = [
    { t: 0, kind: "switch", from: "uart", to: "can", by: "a_log" },
    { t: 1000, kind: "edge", dir: "a_to_b", lane: 0, level: 0, by: "wire" },
    { t: 1500, kind: "score", protocol: "uart", score: 0.4, by: "sim" },
    { t: 1600, kind: "rejected", protocol: "uart", by: "b_status" },
    { t: 2000, kind: "score", protocol: "can", score: 0.35, by: "sim" },
    { t: 2600, kind: "score", protocol: "can", score: 0.8, by: "sim" },
    { t: 2600, kind: "score", protocol: "i2c", score: 0.1, by: "sim" },
  ];
  const timeline = timelineOf(events);
  assert.equal(timeline.hasScores, true);
  assert.deepEqual(viewAt(timeline, 1000).scores, []);
  assert.deepEqual(viewAt(timeline, 2000).scores, [{ protocol: "uart", score: 0.4 }, { protocol: "can", score: 0.35 }]);
  assert.deepEqual(viewAt(timeline, 2600).scores, [{ protocol: "uart", score: 0.4 }, { protocol: "can", score: 0.8 }, { protocol: "i2c", score: 0.1 }]);
});

test("lane levels follow the logged edges only", () => {
  const lane = sample.lanes.a_to_b[0];
  assert.equal(levelAt(lane, 0), 1);
  assert.equal(levelAt(lane, 503999), 1);
  assert.equal(levelAt(lane, 504000), 0);
  assert.equal(levelAt(lane, 506000), 1);
  assert.deepEqual(edgesBetween(lane, 503000, 508000).map((edge) => edge.t), [504000, 506000]);
  const view = viewAt(sample, 506000);
  assert.deepEqual(view.lanes.find((entry) => entry.dir === "a_to_b" && entry.lane === 0), { dir: "a_to_b", lane: 0, level: 1 });
});

test("jump to the next switch honours the protocol pair and wraps at the end", () => {
  assert.equal(nextSwitch(sample, 0, null), 420000);
  assert.equal(nextSwitch(sample, 420000, null), 1700000);
  assert.equal(nextSwitch(sample, 3392300, null), 420000);
  assert.equal(nextSwitch(sample, 0, ["can", "uart"]), 1700000);
  assert.equal(nextSwitch(sample, 1700000, ["can", "uart"]), 1700000);
  assert.equal(nextSwitch(sample, 0, ["i2c", "uart"]), null);
});

test("scrubbing backwards gives the same view as playing to that point", () => {
  let now = 0;
  const changes = [];
  const playback = createPlayback({ duration: sample.duration, onChange: (time) => changes.push(time) });
  const snapshot = (time) => JSON.stringify(viewAt(sample, Math.round(time)));
  playback.play();
  const stopAt = 1700000;
  while (playback.time < stopAt) {
    now += 250;
    playback.tick(now);
  }
  const played = snapshot(playback.time);
  playback.seek(0);
  now += 250;
  playback.tick(now);
  playback.seek(stopAt);
  assert.equal(snapshot(playback.time), played);
  assert.equal(viewAt(sample, stopAt).bState, "talking");
  assert.equal(changes.at(-1), stopAt);
});

test("every time in the log gives one of the four states and the same view either way", () => {
  let seed = 12345;
  const random = () => {
    seed = (seed * 1103515245 + 12345) & 0x7fffffff;
    return seed / 0x7fffffff;
  };
  for (let i = 0; i < 2000; i++) {
    const t = Math.floor(random() * sample.duration);
    const view = viewAt(sample, t);
    assert.ok(STATES.includes(view.bState));
    assert.equal(view.aProtocol, view.episode.to ?? view.episode.from);
    assert.equal(JSON.stringify(view), JSON.stringify(viewAt(sample, t)));
  }
});

test("the view counts replies and wrong names only up to the playhead", () => {
  assert.deepEqual(viewAt(sample, 504000).seen, { ok: 0, failed: 0, wrongNames: [] });
  assert.deepEqual(viewAt(sample, 770000).seen, { ok: 0, failed: 1, wrongNames: [] });
  assert.deepEqual(viewAt(sample, 1094000).seen, { ok: 1, failed: 3, wrongNames: [] });
  assert.deepEqual(viewAt(sample, 1699999).seen, { ok: 3, failed: 3, wrongNames: [] });
  assert.deepEqual(viewAt(sample, 100000).seen, { ok: 0, failed: 0, wrongNames: [] });
  const wrong = timelineOf([
    { t: 0, kind: "switch", from: "uart", to: "can", by: "a_log" },
    { t: 1000, kind: "edge", dir: "a_to_b", lane: 0, level: 0, by: "wire" },
    { t: 2000, kind: "accepted", protocol: "i2c", by: "b_status" },
    { t: 3000, kind: "accepted", protocol: "can", by: "b_status" },
  ]);
  assert.deepEqual(viewAt(wrong, 2500).seen.wrongNames, ["i2c"]);
  assert.deepEqual(viewAt(wrong, 1000).seen.wrongNames, []);
});

test("loading progress comes from the load events of each board", () => {
  assert.equal(viewAt(sample, 419999).aLoad, null);
  assert.equal(viewAt(sample, 420000).aLoad.loading, true);
  assert.equal(viewAt(sample, 420000).aLoad.progress, 0);
  const half = viewAt(sample, 420000 + 40960).aLoad;
  assert.equal(half.loading, true);
  assert.ok(Math.abs(half.progress - 0.5) < 1e-9);
  assert.equal(viewAt(sample, 501920).aLoad.loading, false);
  assert.equal(viewAt(sample, 501920).aLoad.progress, 1);
  assert.equal(viewAt(sample, 501920).aLoad.program, "can");
  assert.equal(viewAt(sample, 500000).bLoad, null);
  assert.equal(viewAt(sample, 760000).bLoad.loading, true);
  assert.equal(viewAt(sample, 801920).bLoad.loading, false);
  assert.equal(viewAt(sample, 801920).bProgram, "can");
});

test("durations are formatted from nanoseconds", () => {
  assert.equal(formatDuration(24000), "24.0 µs");
  assert.equal(formatDuration(590000), "590.0 µs");
  assert.equal(formatDuration(1500000), "1.50 ms");
  assert.equal(formatDuration(null), "—");
});

const edge = (t) => ({ t, kind: "edge", dir: "a_to_b", lane: 0, level: 0, by: "wire" });
const load = (t, kind, program) => ({ t, kind, board: "B", engine: 2, program, by: "sim" });
const verdict = (t, kind, protocol) => ({ t, kind, protocol, by: "b_status" });
const change = (t, from, to) => ({ t, kind: "switch", from, to, by: "a_log" });

test("legacy waveforms keep tied edges in log order and ignore undeclared lanes", () => {
  const events = [
    edge(10),
    { ...edge(10), dir: "b_to_a" },
    { t: 10, kind: "byte", dir: "a_to_b", lane: 0, value: 42, by: "a_log" },
    { ...edge(10), level: 1 },
    { ...edge(20), lane: 1 },
    { ...edge(20), dir: "b_to_a", lane: 1 },
  ];
  const timeline = timelineOf(events, { lanes: { a_to_b: 2, b_to_a: 1 } });
  assert.deepEqual(timeline.events, events);
  assert.deepEqual(timeline.lanes, {
    a_to_b: [
      { times: [10, 10], levels: [0, 1], idle: 1 },
      { times: [20], levels: [0], idle: 1 },
    ],
    b_to_a: [{ times: [10], levels: [0], idle: 1 }],
  });
  assert.equal(levelAt(timeline.lanes.a_to_b[0], 10), 1);
});

test("rebuilding a live log picks up appended edges and preserves earlier waveforms", () => {
  const log = {
    lanes: { a_to_b: 1, b_to_a: 1 },
    idleLevels: { b_to_a: [0] },
    events: [edge(10)],
  };
  const first = buildTimeline(log, { live: true });
  log.events.push({ ...edge(20), level: 1 }, { ...edge(30), dir: "b_to_a", level: 1 });
  const next = buildTimeline(log, { live: true });
  assert.deepEqual(first.lanes.a_to_b[0], { times: [10], levels: [0], idle: 1 });
  assert.deepEqual(first.lanes.b_to_a[0], { times: [], levels: [], idle: 0 });
  assert.deepEqual(next.lanes.a_to_b[0], { times: [10, 20], levels: [0, 1], idle: 1 });
  assert.deepEqual(next.lanes.b_to_a[0], { times: [30], levels: [1], idle: 0 });
});

test("an acceptance with no load of its own goes straight to talking, even if another switch loads", () => {
  const withLoad = (at) => [verdict(at, "accepted", "can"), load(at + 10, "load_start", "can"), load(at + 20, "load_end", "can")];
  const resident = (at) => [verdict(at, "accepted", "uart")];
  const steps = (first, second) => timelineOf([
    change(0, "uart", "can"), edge(10), verdict(20, "rejected", "uart"), ...first(30),
    change(100, "can", "uart"), edge(110), verdict(120, "rejected", "can"), ...second(130),
  ]).states.map((step) => `${step.t}:${step.state}`);
  assert.deepEqual(steps(withLoad, resident), ["0:talking", "10:rejecting", "20:listening", "30:loading", "50:talking", "110:rejecting", "120:listening", "130:talking"]);
  assert.deepEqual(steps(resident, withLoad), ["0:talking", "10:rejecting", "20:listening", "30:talking", "110:rejecting", "120:listening", "130:loading", "150:talking"]);
});

test("a derived edge marker between an acceptance and its B load does not hide the load", () => {
  const events = [verdict(10, "accepted", "uart"), edge(20), load(30, "load_start", "uart"), load(40, "load_end", "uart")];
  const steps = (states) => states.map((step) => `${step.t}:${step.state}`);
  assert.deepEqual(steps(timelineOf([change(0, "uart", "can"), ...events]).states), ["0:talking", "10:loading", "20:rejecting", "30:loading", "40:talking"]);
  const cold = { ...change(0, "uart", "can"), priorProtocol: null };
  assert.deepEqual(steps(timelineOf([cold, ...events]).states), ["0:talking", "10:loading", "20:listening", "30:loading", "40:talking"]);
});

test("a new switch leaves any state, and an unfinished load shows no percentage", () => {
  const timeline = timelineOf([
    change(0, "uart", "can"), edge(10), verdict(20, "accepted", "can"), load(30, "load_start", "can"),
    change(100, "can", "uart"), edge(110), load(120, "load_end", "can"),
  ]);
  assert.equal(stateAt(timeline, 90), "loading");
  assert.equal(stateAt(timeline, 110), "rejecting");
  assert.equal(stateAt(timeline, 120), "rejecting");
  const open = timelineOf([change(0, "uart", "can"), edge(10), load(30, "load_start", "can"), verdict(90, "rejected", "can")]);
  assert.equal(loadText(viewAt(open, 60).bLoad, "can"), "loads can into E2");
});

test("loading text never states a figure the log does not give", () => {
  assert.equal(loadText(viewAt(sample, 420000 + 40960).aLoad), "loads can into E2 (50 %)");
  assert.equal(loadText(null, "can"), "is about to load can into E2");
  assert.equal(loadText(viewAt(sample, 900000).bLoad, "uart"), "is about to load uart into E2");
});

test("switches that share a timestamp leave the earlier ones empty and give the last every event at that time", () => {
  const tied = [edge(100), change(100, "can", "i2c"), change(100, "i2c", "spi"), verdict(100, "accepted", "spi"), change(100, "spi", "uart"), edge(100)];
  const events = [change(0, "uart", "can"), edge(10), verdict(20, "rejected", "uart"), ...tied, edge(110)];
  const timeline = timelineOf(events);
  const [opening, cold, first, middle, last] = timeline.episodes;
  assert.deepEqual(opening.events, []);
  assert.deepEqual(cold.events, events.slice(0, 3));
  assert.deepEqual([first.events, middle.events], [[], []]);
  assert.deepEqual(last.events, events.slice(3));
  assert.deepEqual(timeline.episodes.map((episode) => [episode.tStart, episode.tEnd]), [[0, 0], [0, 100], [100, 100], [100, 100], [100, 110]]);
  assert.deepEqual(timeline.episodes.map((episode) => episode.tFirstEdge), [null, 10, null, null, 100]);
});

test("the unified 2am-protocol-run-log sample matches check_run_log.py window summaries", () => {
  const unified = buildTimeline(parseRunLog(UNIFIED_SAMPLE));
  const summaries = UNIFIED_SAMPLE.trim().split("\n")
    .map((line) => JSON.parse(line))
    .filter((rec) => rec.type === "window_summary");
  assert.equal(summaries.length, 4);
  const windows = unified.episodes.slice(1);
  assert.equal(windows.length, summaries.length);
  summaries.forEach((expected, index) => {
    const episode = windows[index];
    assert.equal(episode.tFirstEdge, expected.first_edge_t_ns, `slot ${expected.slot} first_edge_t_ns`);
    assert.equal(episode.times.rejection, expected.rejection_ns, `slot ${expected.slot} rejection_ns`);
    assert.equal(episode.times.acceptance, expected.acceptance_ns, `slot ${expected.slot} acceptance_ns`);
    assert.equal(episode.times.conversation, expected.conversation_ns, `slot ${expected.slot} conversation_ns`);
  });
  // Cold start (slot 0) and one-way protocol (slot 3) report non-applicable times as none, never missed or zero.
  assert.deepEqual(measureAt(windows[0], "rejection", 20000), { status: "none", value: null });
  assert.deepEqual(measureAt(windows[3], "conversation", 400000), { status: "none", value: null });
  // WS2812 lane (a_to_b_1) honours idle_level 0 before its first edge and across dropped_edge_span records.
  assert.equal(levelAt(unified.lanes.a_to_b[1], 0), 0);
  assert.equal(levelAt(unified.lanes.a_to_b[0], 137000), 0);
  assert.deepEqual(unified.pairs, [["uart", "can_2a"], ["can_2a", "ws2812"]]);
  assert.equal(stateAt(unified, 6000), "listening");
  assert.equal(stateAt(unified, 11000), "loading");
  assert.equal(stateAt(unified, 320000), "talking");
  assert.equal(stateAt(unified, 344000), "rejecting");
  assert.equal(stateAt(unified, 355000), "listening");
  assert.equal(stateAt(unified, 370000), "talking");
});

test("board A's engine is highlighted only when the log names it", () => {
  const recorded = buildTimeline(parseRunLog(RECORDED));
  const marker = recorded.episodes[2].marker;
  // stopped before the first start, first right SPI reply, and around the restart at a switch
  for (const t of [0, 21000, 1652500, marker - 1, marker + 1, recorded.episodes[2].tFirstEdge, recorded.duration]) {
    assert.equal(viewAt(recorded, t).aSenderEngine, null, `at ${t} ns`);
  }
  assert.equal(viewAt(sample, 419999).aSenderEngine, null);   // nothing logged yet
  assert.equal(viewAt(sample, 420000).aSenderEngine, null);   // still loading
  assert.equal(viewAt(sample, 501920).aSenderEngine, 2);
});
