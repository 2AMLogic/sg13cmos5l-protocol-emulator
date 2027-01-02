import { SOURCE_LABELS, loadRunLog, localLogUrl } from "./runlog.js";
import { followSource } from "./run-source.js";
import { benchJump, benchPanel, followBench } from "./live.js";
import { MEASURES, buildTimeline, formatDuration, loadText, nextSwitch, viewAt } from "./timeline.js";
import { SPEEDS, createPlayback, startSpeed } from "./playback.js";
import { createScene } from "./scene.js";

const DEFAULT_LOG = "recorded/follow-sim.jsonl";
const SWITCH_LEAD_NS = 20000;
const STATE_TEXT = {
  reset: "Reset",
  booting: "Booting",
  talking: "Talking",
  rejecting: "Rejecting",
  listening: "Listening",
  loading: "Loading",
};
const MEASURE_STATUS = {
  none: "no switch yet",
  waiting: "waiting for the first edge",
  counting: "counting",
  frozen: "frozen at this switch",
  missed: "not reached in this episode",
  uncaptured: "not captured",
};
const PROVENANCE = {
  wire: "on the wire",
  b_status: "B's status pins",
  board_b_pins: "B's status pins",
  a_log: "A's log",
  board_a_log: "A's log",
  sim: "inside the simulation",
  sim_internal: "inside the simulation",
  board: "board",
};
const EVENT_TEXT = {
  switch: (event) => `A switches ${event.from} → ${event.to}`,
  rejected: (event) => `B rejects ${event.protocol}`,
  accepted: (event) => `B accepts ${event.protocol}`,
  load_start: (event) => `board ${event.board} starts loading ${event.program} into E${event.engine}`,
  load_end: (event) => `board ${event.board} has loaded ${event.program} into E${event.engine}`,
  byte: (event) => `${event.dir === "a_to_b" ? "A sends" : "A receives"} 0x${event.value.toString(16).padStart(2, "0")}`,
  round_trip: (event) => (event.ok ? `A gets a correct reply${typeof event.reply === "number" ? ` (0x${event.reply.toString(16)})` : ""}` : "A gets no correct reply"),
  one_way_decode: (event) => `one-way ${event.protocol} decode (${event.verdict})`,
  board_disconnect: (event) => `board ${event.board} disconnected${event.reason ? ` (${event.reason})` : ""}`,
  score: (event) => `classifier score ${event.protocol} ${event.score.toFixed(2)}`,
};
const $ = (selector) => document.querySelector(selector);

function fillSelect(select, entries) {
  for (const [value, label] of entries) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = label;
    select.append(option);
  }
}

const sourceLocation = (source) => source.logUrl ?? (source.log.events.at(-1)?.kind === "board_disconnect"
  ? "run interrupted" : source.live ? "running" : "run complete");

function mountViewer(source) {
  const { log } = source;
  let timeline = buildTimeline(log, source);
  const badge = $("#source-badge");
  const pair = $("#pair");
  const showSource = ({ header, source }, where) => {
    badge.dataset.source = source;
    badge.textContent = [
      SOURCE_LABELS[source],
      header.label !== SOURCE_LABELS[source] ? header.label : null,
      `seed ${header.seed ?? "—"}`,
      `commit ${header.commit ?? "—"}`,
      header.date ?? "no date",
      where,
    ].filter(Boolean).join(" · ");
    $("#run-record").hidden = where !== DEFAULT_LOG;
    pair.replaceChildren();
    fillSelect(pair, [["", "All switches"], ...timeline.pairs.map(([a, b], index) => [String(index), `${a.toUpperCase()} → ${b.toUpperCase()}`])]);
  };
  showSource(log, sourceLocation(source));
  const speed = $("#speed");
  fillSelect(speed, SPEEDS.map((value) => [String(value), `×${value}`]));
  const scrub = $("#scrub");
  const elements = {
    play: $("#play"),
    next: $("#next"),
    guided: $("#guided"),
    clock: $("#clock"),
    stateName: $("#state-name"),
    aLine: $("#a-line"),
    bLine: $("#b-line"),
    times: Object.fromEntries(MEASURES.map((measure) => {
      const row = document.querySelector(`#times li[data-measure="${measure}"]`);
      return [measure, { row, value: row.querySelector("output"), status: row.querySelector("small") }];
    })),
    switchTitle: $("#switch-title"),
    switchDetail: $("#switch-detail"),
    scores: $("#scores"),
    scoresNote: $("#scores-note"),
    ticker: $("#ticker"),
  };

  let scene = null;
  try {
    scene = createScene($("#scene"), timeline, { reducedMotion: window.matchMedia("(prefers-reduced-motion: reduce)").matches });
  } catch (error) {
    const fallback = $("#fallback");
    fallback.hidden = false;
    fallback.textContent = "This browser cannot draw the 3D scene (WebGL is not available). The times and the event list still play.";
    const still = $("#still");
    if (!log.header.bench) {
      still.src = still.dataset.src;
      still.hidden = false;
    }
    $("#labels").hidden = true;      // nothing to pin them to; the picture has its own
  }

  let scrubbing = false;
  let following = !source.logUrl;  // follow a selected run until the visitor moves the playhead
  let lastKey = "";
  let view;  // Startup and source changes render before the next animation frame.
  const render = (time) => {
    view = viewAt(timeline, time);
    document.body.dataset.state = view.bState;
    elements.stateName.textContent = STATE_TEXT[view.bState];
    if (view.aLoad?.loading) elements.aLine.textContent = loadText(view.aLoad);
    else if (!view.aLoad && timeline.log.startsInReset) elements.aLine.textContent = view.bState === "reset" ? "in reset" : "waiting for sender";
    else elements.aLine.textContent = `${timeline.log.custom ? "runs" : "speaks"} ${view.aProtocol}` + (view.aLoad ? ` on E${view.aSenderEngine}` : "");
    elements.bLine.textContent = {
      reset: "in reset",
      booting: "supervisor running · starting the classifier",
      talking: `answers as ${view.bProgram}`,
      rejecting: `still runs ${view.bProgram}, which no longer fits`,
      listening: view.episode.priorProtocol === null
        ? "cold start · identifying protocol"
        : `dropped ${view.episode.to ? view.episode.from : view.bProgram} · identifying again`,
      loading: loadText(view.bLoad, view.bProgram),
    }[view.bState];
    if (timeline.log.header.bench && view.bState === "listening") elements.bLine.textContent = "identifying protocol";
    for (const measure of MEASURES) {
      const { status, value } = view.times[measure];
      const entry = elements.times[measure];
      entry.row.dataset.status = status;
      entry.value.textContent = formatDuration(value);
      entry.status.textContent = timeline.log.custom ? "not measured for your program" : MEASURE_STATUS[status];
    }
    const episode = view.episode;
    if (timeline.log.custom) {
      elements.switchTitle.textContent = episode.marker === null ? "Board startup" : "Your program on board A";
      elements.switchDetail.textContent = "Board A runs the program you typed. Its replies and board B's answer are not judged.";
    } else if (episode.marker === null) {
      elements.switchTitle.textContent = timeline.log.startsInReset ? "Board startup" : "Opening conversation";
      elements.switchDetail.textContent = `Round trips in the log before the first switch: ${episode.roundTrips.ok} correct, ${episode.roundTrips.failed} failed.`;
    } else {
      const lead = episode.tFirstEdge !== null ? formatDuration(episode.tFirstEdge - episode.marker) : "no new edge";
      elements.switchTitle.textContent = `Switch ${episode.index} of ${timeline.episodes.length - 1}: ${episode.from.toUpperCase()} → ${episode.to.toUpperCase()} at ${formatDuration(episode.marker)}`;
      const results = timeline.log.header.bench ? "Decoded sample" : "Round trips in the log so far";
      elements.switchDetail.textContent = `First new edge ${lead} after A's marker. ${results}: ${view.seen.ok} correct, ${view.seen.failed} failed. Wrong names so far: ${view.seen.wrongNames.length ? view.seen.wrongNames.join(", ") : "none"}.`;
    }
    const key = `${view.bState}:${view.scores.map((entry) => `${entry.protocol}=${entry.score}`).join(",")}`;
    if (key !== lastKey) {
      lastKey = key;
      elements.scores.replaceChildren();
      if (timeline.hasScores) {
        for (const { protocol, score } of view.scores) {
          const row = document.createElement("div");
          row.className = "score-row";
          const name = document.createElement("span");
          name.textContent = protocol.toUpperCase();
          const bar = document.createElement("div");
          bar.className = "score-bar";
          const fill = document.createElement("i");
          fill.style.width = `${Math.round(Math.max(0, Math.min(1, score)) * 100)}%`;
          bar.append(fill);
          const number = document.createElement("span");
          number.textContent = score.toFixed(2);
          row.append(name, bar, number);
          elements.scores.append(row);
        }
        elements.scoresNote.textContent = view.scores.length ? "Latest classifier score per protocol, as logged." : "No score logged yet in this switch.";
      } else {
        elements.scoresNote.textContent = "This log has no classifier scores, so none are shown.";
      }
    }
    const events = timeline.events.filter((event) => event.kind !== "edge" && event.kind !== "byte" && event.t <= time).slice(-6);
    elements.ticker.replaceChildren(...events.map((event) => {
      const li = document.createElement("li");
      const t = document.createElement("span");
      t.className = "t";
      t.textContent = formatDuration(event.t);
      const text = document.createElement("span");
      text.textContent = `${EVENT_TEXT[event.kind]?.(event) ?? event.kind} (${PROVENANCE[event.by] ?? event.by})`;
      li.append(t, text);
      return li;
    }));
    elements.clock.textContent = `${(time / 1e6).toFixed(3)} ms`;
    benchPanel(timeline, view);
    if (!scrubbing) scrub.value = String(Math.round((time / Math.max(1, timeline.duration)) * 1000));
    scene?.update(view, clock(), dt());
  };

  let playback = createPlayback({ duration: timeline.duration, onChange: render });
  playback.setSpeed(startSpeed(timeline.duration));
  speed.value = String(playback.speed);
  const loopStart = performance.now();
  const clock = () => (performance.now() - loopStart) / 1000;
  let previous = performance.now();
  const dt = () => {
    const now = performance.now();
    const delta = (now - previous) / 1000;
    previous = now;
    return delta;
  };
  const frame = () => {
    playback.tick(performance.now());
    if (playback.playing && timeline.log.header.bench && !scrubbing) {
      const jump = benchJump(timeline.events, playback.time);
      if (jump !== null) playback.seek(jump);
    }
    if (!playback.playing) scene?.update(view, clock(), dt());
    if (scene && elements.guided.getAttribute("aria-pressed") !== String(scene.guided)) showGuided();
    if (scene) {
      for (const label of document.querySelectorAll("#labels .label")) {
        const point = scene.project(label.dataset.anchor);
        label.hidden = !point || !point.visible;
        if (point) label.style.transform = `translate(${point.x * label.parentElement.clientWidth}px, ${point.y * label.parentElement.clientHeight}px) translate(-50%, -50%)`;
      }
    }
    requestAnimationFrame(frame);
  };

  const setPlaying = () => {
    elements.play.dataset.playing = String(playback.playing);
    elements.play.setAttribute("aria-label", playback.playing ? "Pause" : "Play");
  };
  elements.play.addEventListener("click", () => { following = false; playback.toggle(); setPlaying(); });
  scrub.addEventListener("input", () => { following = false; scrubbing = true; playback.seek((Number(scrub.value) / 1000) * timeline.duration); });
  scrub.addEventListener("change", () => { scrubbing = false; });
  scrub.addEventListener("pointerup", () => { scrubbing = false; });
  speed.addEventListener("change", () => playback.setSpeed(Number(speed.value)));
  const jump = () => {
    following = false;
    const index = pair.value === "" ? null : Number(pair.value);
    const marker = nextSwitch(timeline, playback.time, index === null ? null : timeline.pairs[index]);
    if (marker !== null) playback.seek(Math.max(0, marker - SWITCH_LEAD_NS));
  };
  elements.next.addEventListener("click", jump);
  pair.addEventListener("change", jump);
  const showGuided = () => {
    const on = scene?.guided ?? false;
    elements.guided.setAttribute("aria-pressed", String(on));
    elements.guided.textContent = `Guided camera: ${on ? "on" : "off"}`;
  };
  elements.guided.addEventListener("click", () => {
    scene?.setGuided(!scene.guided);
    showGuided();
  });
  document.addEventListener("keydown", (event) => {
    if (elements.play.disabled) return;
    if (event.target.tagName === "SELECT" || event.target.tagName === "INPUT" || event.target.tagName === "TEXTAREA") return;
    if (event.code === "Space") { event.preventDefault(); playback.toggle(); setPlaying(); }
    if (event.code.startsWith("Arrow") || event.key.toLowerCase() === "n") following = false;
    if (event.code === "ArrowRight") playback.seek(playback.time + 5000 * playback.speed);
    if (event.code === "ArrowLeft") playback.seek(playback.time - 5000 * playback.speed);
    if (event.key.toLowerCase() === "n") jump();
    if (event.key.toLowerCase() === "g") elements.guided.click();
  });
  window.addEventListener("resize", () => scene?.resize());

  const hashTime = Number(new URLSearchParams(location.hash.slice(1)).get("t"));
  if (following) playback.seek(timeline.duration);
  else if (Number.isFinite(hashTime) && hashTime > 0) playback.seek(hashTime);
  else playback.play();
  setPlaying();
  requestAnimationFrame(frame);
  for (const warning of log.warnings) console.warn(warning);

  let recording = Boolean(source.logUrl);
  return (next) => {
    if (timeline.events !== next.log.events) following = true;
    const { time, playing } = playback;
    timeline = buildTimeline(next.log, next);
    // A recording can start fast. Do not carry that speed over to a short simulator run.
    const rate = recording ? startSpeed(timeline.duration) : playback.speed;
    recording = Boolean(next.logUrl);
    speed.value = String(rate);
    showSource(next.log, sourceLocation(next));
    scene?.setTimeline(timeline);
    lastKey = "";
    playback = createPlayback({ duration: timeline.duration, onChange: render });
    playback.setSpeed(rate);
    playback.seek(following ? timeline.duration : time);
    if (playing && !following) playback.play();
    setPlaying();
  };
}

async function boot() {
  const params = new URLSearchParams(location.search);
  const logUrl = params.get("log") ?? DEFAULT_LOG;
  const readRecording = async () => ({ log: await loadRunLog(localLogUrl(logUrl, location.href)), logUrl });
  let updateViewer;
  const show = (source) => {
    if (updateViewer) updateViewer(source);
    else {
      $("#fallback").hidden = true;
      updateViewer = mountViewer(source);
    }
  };
  if (params.has("live")) followBench(show, params.get("live"));
  else await followSource(readRecording, show);
}

boot().catch((error) => {
  const fallback = $("#fallback");
  fallback.hidden = false;
  fallback.textContent = `The run log could not be loaded: ${error.message}`;
});
