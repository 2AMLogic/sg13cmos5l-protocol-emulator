import { DIRS } from "./runlog.js";

export const STATES = ["talking", "rejecting", "listening", "loading"];
export const MEASURES = ["rejection", "acceptance", "conversation"];
export const END_OF = { rejection: "tRejected", acceptance: "tAccepted", conversation: "tReply" };
export const LOAD_ENGINE = 2;

export function lowerBound(values, t) {
  let lo = 0;
  let hi = values.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (values[mid] < t) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

export function levelAt(lane, t) {
  const index = lowerBound(lane.times, t + 1) - 1;
  return index < 0 ? 1 : lane.levels[index];
}

export function edgesBetween(lane, t0, t1) {
  const first = lowerBound(lane.times, t0);
  const last = lowerBound(lane.times, t1);
  return lane.times.slice(first, last).map((time, i) => ({ t: time, level: lane.levels[first + i] }));
}

function makeEpisode(index, from, to, marker, start, end, events) {
  const episode = {
    index,
    from,
    to,
    marker,
    tStart: start,
    tEnd: end,
    tFirstEdge: null,
    tRejected: null,
    tAccepted: null,
    acceptedName: null,
    wrongNames: [],
    tLoadStart: null,
    tLoadEnd: null,
    tReply: null,
    times: { rejection: null, acceptance: null, conversation: null },
    roundTrips: { ok: 0, failed: 0 },
    scores: [],
    events,
  };
  if (marker === null) return episode;
  for (const event of events) {
    if (episode.tFirstEdge === null) {
      if (event.kind === "edge" && event.dir === "a_to_b") episode.tFirstEdge = event.t;
      continue;
    }
    if (event.kind === "rejected" && episode.tRejected === null) episode.tRejected = event.t;
    if (event.kind === "accepted") {
      if (episode.acceptedName === null) episode.acceptedName = event.protocol;
      if (event.protocol === to && episode.tAccepted === null) episode.tAccepted = event.t;
      else if (event.protocol !== to) episode.wrongNames.push(event.protocol);
    }
    if (event.kind === "load_start" && event.board === "B" && episode.tLoadStart === null) episode.tLoadStart = event.t;
    if (event.kind === "load_end" && event.board === "B" && episode.tLoadStart !== null && episode.tLoadEnd === null) {
      episode.tLoadEnd = event.t;
    }
    if (event.kind === "round_trip") {
      episode.roundTrips[event.ok ? "ok" : "failed"] += 1;
      if (event.ok && episode.tReply === null) episode.tReply = event.t;
    }
    if (event.kind === "score") episode.scores.push(event);
  }
  const first = episode.tFirstEdge;
  for (const measure of MEASURES) {
    const end = episode[END_OF[measure]];
    episode.times[measure] = first !== null && end !== null ? end - first : null;
  }
  return episode;
}

export function buildStates(episodes, events) {
  const transitions = episodes
    .filter((episode) => episode.tFirstEdge !== null)
    .map((episode) => ({ t: episode.tFirstEdge, kind: "first_edge" }));
  const isLoadKind = (kind) => kind === "load_start" || kind === "load_end";
  for (const event of events) {
    const isStatus = event.kind === "rejected" || event.kind === "accepted";
    const isLoad = isLoadKind(event.kind) && event.board === "B";
    if (isStatus || isLoad || event.kind === "switch") transitions.push({ t: event.t, kind: event.kind });
  }
  transitions.sort((a, b) => a.t - b.t);
  const steps = [{ t: events.length ? events[0].t : 0, state: "talking" }];
  let state = "talking";
  const set = (t, next) => {
    if (next !== state) {
      state = next;
      steps.push({ t, state });
    }
  };
  // An acceptance needs a load only if a B load event follows it before the next switch or verdict.
  const loadFollows = (index) => isLoadKind(transitions.slice(index + 1).find((next) => next.kind !== "first_edge")?.kind);
  transitions.forEach(({ t, kind }, index) => {
    if (kind === "first_edge") set(t, "rejecting");
    if (kind === "rejected") set(t, "listening");
    if (kind === "accepted") set(t, loadFollows(index) ? "loading" : "talking");
    if (kind === "load_start") set(t, "loading");
    if (kind === "load_end" && state === "loading") set(t, "talking");
  });
  return steps;
}

export function stateAt(timeline, t) {
  const index = Math.max(0, lowerBound(timeline.stateTimes, t + 1) - 1);
  return timeline.states[index].state;
}

export function episodeAt(timeline, t) {
  let index = 0;
  for (let i = 0; i < timeline.episodes.length; i++) {
    if (timeline.episodes[i].tStart <= t) index = i;
  }
  return timeline.episodes[index];
}

export function aProtocolAt(timeline, t) {
  let protocol = timeline.episodes[0].from;
  for (const episode of timeline.episodes) {
    if (episode.marker !== null && episode.marker <= t) protocol = episode.to;
  }
  return protocol;
}

export function loadAt(timeline, board, t) {
  let start = null;
  for (const event of timeline.events) {
    if (event.kind === "load_start" && event.board === board && event.t <= t) start = event;
  }
  if (start === null) return null;
  const end = timeline.events.find((event) => event.kind === "load_end" && event.board === board && event.engine === start.engine && event.t >= start.t);
  const done = end !== undefined && end.t <= t;
  return {
    program: start.program,
    engine: start.engine,
    progress: done ? 1 : end === undefined ? null : (t - start.t) / (end.t - start.t),
    loading: !done,
    tStart: start.t,
    tEnd: done ? end.t : null,
  };
}

// The wording for a load in progress. A percentage appears only when the log gives both ends.
export function loadText(load, program) {
  if (!load?.loading) return `is about to load ${program} into E${LOAD_ENGINE}`;
  const percent = load.progress === null ? "" : ` (${Math.round(load.progress * 100)} %)`;
  return `loads ${load.program} into E${load.engine}${percent}`;
}

export function bProgramAt(timeline, t) {
  let program = timeline.episodes[0].from;
  for (const event of timeline.events) {
    if (event.t > t) break;
    if (event.kind === "accepted") program = event.protocol;
    if (event.kind === "load_end" && event.board === "B" && event.engine === LOAD_ENGINE) program = event.program;
  }
  return program;
}

export function buildTimeline(log) {
  const events = log.events;
  const markers = events.filter((event) => event.kind === "switch");
  const start = events.length ? events[0].t : 0;
  const end = events.length ? events[events.length - 1].t : 0;
  const episodes = [];
  const bounds = [{ marker: null, t: start }, ...markers.map((marker) => ({ marker, t: marker.t }))];
  for (let i = 0; i < bounds.length; i++) {
    const { marker, t: episodeStart } = bounds[i];
    const from = marker ? marker.from : (markers[0]?.from ?? "unknown");
    const to = marker ? marker.to : null;
    const episodeEnd = bounds[i + 1]?.t ?? end;
    const sliceEnd = bounds[i + 1]?.t ?? Infinity;
    const slice = events.filter((event) => event.t >= episodeStart && event.t < sliceEnd);
    episodes.push(makeEpisode(i, from, to, marker ? marker.t : null, episodeStart, episodeEnd, slice));
  }
  const states = buildStates(episodes, events);
  const lanes = {};
  for (const dir of DIRS) {
    const own = events.filter((event) => event.kind === "edge" && event.dir === dir);
    lanes[dir] = [];
    for (let lane = 0; lane < log.lanes[dir]; lane++) {
      const edges = own.filter((event) => event.lane === lane);
      lanes[dir].push({ times: edges.map((event) => event.t), levels: edges.map((event) => event.level) });
    }
  }
  const protocols = [...new Set(events.flatMap((event) => [event.protocol, event.program, event.from, event.to]).filter(Boolean))];
  const pairs = [];
  for (const episode of episodes) {
    if (episode.marker !== null && !pairs.some(([a, b]) => a === episode.from && b === episode.to)) {
      pairs.push([episode.from, episode.to]);
    }
  }
  return {
    log,
    events,
    episodes,
    states,
    stateTimes: states.map((step) => step.t),
    lanes,
    duration: end,
    protocols,
    pairs,
    hasScores: events.some((event) => event.kind === "score"),
    scoreEvents: events.filter((event) => event.kind === "score"),
  };
}

export function measureAt(episode, measure, t) {
  const first = episode.tFirstEdge;
  if (first === null) return { status: "none", value: null };
  const final = episode.times[measure];
  if (t < first) return { status: "waiting", value: null };
  if (final !== null) {
    return t < first + final ? { status: "counting", value: t - first } : { status: "frozen", value: final };
  }
  if (t < episode.tEnd) return { status: "counting", value: t - first };
  return { status: "missed", value: null };
}

export function scoresAt(timeline, t) {
  const episode = episodeAt(timeline, t);
  const latest = new Map();
  for (const event of timeline.scoreEvents) {
    if (event.t >= episode.tStart && event.t <= t) latest.set(event.protocol, event.score);
  }
  return [...latest.entries()].map(([protocol, score]) => ({ protocol, score }));
}

export function seenUpTo(episode, t) {
  const seen = { ok: 0, failed: 0, wrongNames: [] };
  if (episode.tFirstEdge === null) return seen;
  for (const event of episode.events) {
    if (event.t > t) break;
    if (event.kind === "round_trip") seen[event.ok ? "ok" : "failed"] += 1;
    if (event.kind === "accepted" && event.protocol !== episode.to) seen.wrongNames.push(event.protocol);
  }
  return seen;
}

export function viewAt(timeline, t) {
  const episode = episodeAt(timeline, t);
  return {
    t,
    episode,
    seen: seenUpTo(episode, t),
    bState: stateAt(timeline, t),
    aProtocol: aProtocolAt(timeline, t),
    bProgram: bProgramAt(timeline, t),
    times: Object.fromEntries(MEASURES.map((measure) => [measure, measureAt(episode, measure, t)])),
    scores: scoresAt(timeline, t),
    lanes: DIRS.flatMap((dir) => timeline.lanes[dir].map((lane, index) => ({ dir, lane: index, level: levelAt(lane, t) }))),
    aLoad: loadAt(timeline, "A", t),
    bLoad: loadAt(timeline, "B", t),
  };
}

export function nextSwitch(timeline, t, pair) {
  const matches = (episode) => episode.marker !== null && (pair === null || (episode.from === pair[0] && episode.to === pair[1]));
  const later = timeline.episodes.find((episode) => matches(episode) && episode.marker > t);
  const first = timeline.episodes.find(matches);
  return (later ?? first)?.marker ?? null;
}

export function formatDuration(ns) {
  if (ns === null || ns === undefined) return "—";
  if (ns >= 1e6) return `${(ns / 1e6).toFixed(2)} ms`;
  return `${(ns / 1e3).toFixed(1)} µs`;
}
