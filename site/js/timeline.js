import { DIRS } from "./runlog.js";

export const STATES = ["reset", "booting", "talking", "rejecting", "listening", "loading"];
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
  return index < 0 ? (lane.idle ?? 1) : lane.levels[index];
}

export function edgesBetween(lane, t0, t1) {
  const first = lowerBound(lane.times, t0);
  const last = lowerBound(lane.times, t1);
  return lane.times.slice(first, last).map((time, i) => ({ t: time, level: lane.levels[first + i] }));
}

function isStimulusEdge(event) {
  return event.kind === "edge" && (event.stimulus ?? event.dir === "a_to_b");
}

function makeEpisode(index, from, to, markerEvent, start, end, events) {
  const marker = markerEvent ? markerEvent.t : null;
  const slotKind = markerEvent?.slotKind ?? "protocol";
  const truth = markerEvent ? (markerEvent.truthProtocol !== undefined ? markerEvent.truthProtocol : to) : null;
  const interaction = markerEvent?.interaction ?? (slotKind === "protocol" ? "round_trip" : "none");
  const priorProtocol = markerEvent ? (markerEvent.priorProtocol !== undefined ? markerEvent.priorProtocol : from) : null;
  const applicable = {
    rejection: slotKind !== "silence" && priorProtocol !== null && !(slotKind === "protocol" && priorProtocol === truth),
    acceptance: slotKind === "protocol" && priorProtocol !== truth,
    conversation: slotKind === "protocol" && interaction === "round_trip",
  };
  const episode = {
    index,
    from,
    to,
    truthProtocol: truth,
    priorProtocol,
    slotKind,
    interaction,
    applicable,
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
    tLanesEnd: markerEvent?.lanesEnd ?? null,
    times: { rejection: null, acceptance: null, conversation: null },
    roundTrips: { ok: 0, failed: 0 },
    events,
  };
  if (marker === null) return episode;
  let currentB = priorProtocol;
  const judged = slotKind !== "custom";   // a visitor's program: no name is right or wrong
  for (const event of events) {
    if (episode.tFirstEdge === null) {
      if (isStimulusEdge(event)) episode.tFirstEdge = event.t;
      else if (event.kind === "rejected") currentB = null;
      else if (event.kind === "accepted") {
        currentB = event.protocol;
        if (judged && (slotKind !== "protocol" || event.protocol !== truth)) episode.wrongNames.push(event.protocol);
      }
      continue;
    }
    if (event.kind === "rejected") {
      if (applicable.rejection && currentB !== null && currentB !== truth && episode.tRejected === null) {
        episode.tRejected = event.t;
      }
      currentB = null;
    }
    if (event.kind === "accepted") {
      currentB = event.protocol;
      if (episode.acceptedName === null) episode.acceptedName = event.protocol;
      if (applicable.acceptance && event.protocol === truth && episode.tAccepted === null) episode.tAccepted = event.t;
      else if (judged && event.protocol !== truth) episode.wrongNames.push(event.protocol);
    }
    if (event.kind === "load_start" && event.board === "B" && episode.tLoadStart === null) episode.tLoadStart = event.t;
    if (event.kind === "load_end" && event.board === "B" && episode.tLoadStart !== null && episode.tLoadEnd === null) {
      episode.tLoadEnd = event.t;
    }
    if (event.kind === "round_trip") {
      const ok = event.ok && (!event.protocol || event.protocol === truth);
      episode.roundTrips[ok ? "ok" : "failed"] += 1;
      if (applicable.conversation && ok && episode.tReply === null) episode.tReply = event.t;
    }
  }
  const first = episode.tFirstEdge;
  for (const measure of MEASURES) {
    const end = episode[END_OF[measure]];
    episode.times[measure] = applicable[measure] && first !== null && end !== null ? end - first : null;
  }
  return episode;
}

export function buildStates(episodes, events, startsInReset = false, listening = false) {
  const transitions = episodes
    .filter((episode) => episode.tFirstEdge !== null)
    .map((episode) => ({
      t: episode.tFirstEdge,
      // B held no protocol before a visitor's program either, so its first edge finds B listening.
      kind: episode.slotKind === "custom"
        || (episode.applicable && !episode.applicable.rejection && episode.applicable.acceptance) ? "cold_edge" : "first_edge",
    }));
  const isLoadKind = (kind) => kind === "load_start" || kind === "load_end";
  for (const event of events) {
    const isStatus = event.kind === "rejected" || event.kind === "accepted";
    const isLoad = isLoadKind(event.kind) && event.board === "B";
    if (isStatus || isLoad || event.kind === "switch") transitions.push(event);
  }
  transitions.sort((a, b) => a.t - b.t);
  let booting = startsInReset;
  let state = booting ? "reset" : listening ? "listening" : "talking";
  const steps = [{ t: booting ? 0 : (events[0]?.t ?? 0), state }];
  const set = (t, next) => {
    if (next !== state) {
      state = next;
      steps.push({ t, state });
    }
  };
  // An acceptance needs a load only if a B load event follows it before the next switch or verdict.
  const loadFollows = (index) => {
    for (let next = index + 1; next < transitions.length; next++) {
      const kind = transitions[next].kind;
      if (kind !== "first_edge" && kind !== "cold_edge") return isLoadKind(kind);
    }
    return false;
  };
  transitions.forEach(({ t, kind, responderRunning, classifierRunning, noImage }, index) => {
    // A's traffic starts the measurements even while B is still booting.
    if (kind === "first_edge" && !booting) set(t, "rejecting");
    if (kind === "cold_edge" && !booting) set(t, "listening");
    if (kind === "rejected") set(t, "listening");
    // A name B holds no program for starts no load and no conversation.
    if (kind === "accepted" && noImage) set(t, "listening");
    else if (kind === "accepted") set(t, (responderRunning ?? !loadFollows(index)) ? "talking" : "loading");
    if (kind === "load_start") set(t, "loading");
    if (kind === "load_end" && state === "loading") {
      booting = booting && classifierRunning === false && responderRunning === false;
      if (booting) set(t, "booting");
      else set(t, responderRunning === false ? "listening" : "talking");
    }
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

export function buildTimeline(log, { durationNs = 0, live = false } = {}) {
  const events = log.events;
  const markers = events.filter((event) => event.kind === "switch");
  const start = log.startsInReset ? 0 : (events[0]?.t ?? 0);
  const end = Math.max(events.at(-1)?.t ?? 0, durationNs);
  const episodes = [];
  const bounds = [{ marker: null, t: start }, ...markers.map((marker) => ({ marker, t: marker.t }))];
  let sliceStart = 0;
  for (let i = 0; i < bounds.length; i++) {
    const { marker, t: episodeStart } = bounds[i];
    const from = marker ? marker.from : (markers[0]?.from ?? "unknown");
    const to = marker ? marker.to : null;
    const next = bounds[i + 1]?.t;
    const episodeEnd = next ?? (live ? null : end);
    let sliceEnd = events.length;
    if (next !== undefined) {
      sliceEnd = sliceStart;
      while (sliceEnd < events.length && events[sliceEnd].t < next) sliceEnd += 1;
    }
    const slice = events.slice(sliceStart, sliceEnd);
    episodes.push(makeEpisode(i, from, to, marker, episodeStart, episodeEnd, slice));
    sliceStart = sliceEnd;
  }
  const states = buildStates(episodes, events, log.startsInReset, log.header?.bench);
  const lanes = {};
  for (const dir of DIRS) {
    lanes[dir] = [];
    for (let lane = 0; lane < log.lanes[dir]; lane++) {
      const idle = log.idleLevels?.[dir]?.[lane] ?? 1;
      lanes[dir].push({ times: [], levels: [], idle });
    }
  }
  for (const event of events) {
    if (event.kind !== "edge") continue;
    const lane = lanes[event.dir]?.[event.lane];
    if (!lane) continue; // Legacy logs can include edges beyond the declared lane count.
    lane.times.push(event.t);
    lane.levels.push(event.level);
  }
  const pairs = [];
  for (const episode of episodes) {
    if (
      episode.marker !== null
      && episode.slotKind === "protocol"
      && episode.priorProtocol !== null
      && !pairs.some(([a, b]) => a === episode.from && b === episode.to)
    ) {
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
    pairs,
    hasScores: events.some((event) => event.kind === "score"),
    scoreEvents: events.filter((event) => event.kind === "score"),
  };
}

export function measureAt(episode, measure, t) {
  const first = episode.tFirstEdge;
  if (episode.marker === null || (episode.applicable && !episode.applicable[measure])) return { status: "none", value: null };
  if (first === null) return { status: episode.tEnd === null ? "waiting" : "none", value: null };
  const final = episode.times[measure];
  if (t < first) return { status: "waiting", value: null };
  if (final !== null) {
    return t < first + final ? { status: "counting", value: t - first } : { status: "frozen", value: final };
  }
  // The lanes were not sampled long enough to show a reply, so its absence says nothing.
  if (measure === "conversation" && episode.tLanesEnd != null && t >= episode.tLanesEnd) return { status: "uncaptured", value: null };
  if (episode.tEnd === null || t < episode.tEnd) return { status: "counting", value: t - first };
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
  const truth = episode.truthProtocol !== undefined ? episode.truthProtocol : episode.to;
  for (const event of episode.events) {
    if (event.t > t) break;
    if (event.kind === "round_trip") {
      const ok = event.ok && (!event.protocol || event.protocol === truth);
      seen[ok ? "ok" : "failed"] += 1;
    }
    if (event.kind === "accepted" && episode.slotKind !== "custom" && event.protocol !== truth) seen.wrongNames.push(event.protocol);
  }
  return seen;
}

export function viewAt(timeline, t) {
  const episode = episodeAt(timeline, t);
  const aLoad = loadAt(timeline, "A", t);
  const aSenderEngine = aLoad && !aLoad.loading ? aLoad.engine : null;   // unknown unless the log names it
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
    aLoad,
    aSenderEngine,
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
