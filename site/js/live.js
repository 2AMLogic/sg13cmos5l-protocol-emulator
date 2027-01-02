import { parseRunLog, SOURCE_LABELS } from "./runlog.js";

const $ = (id) => document.getElementById(id);

// At the fastest playback speed one minute without samples would take
// over three hours to replay. Never jump over an event or change its time.
export function benchJump(events, time) {
  const next = events.findIndex((e) => e.t > time);
  if (next < 1) return null;
  const start = events[next - 1].t, end = events[next].t;
  return end - start > 100_000_000 && time >= start + 2_000_000 && time < end - 20_000
    ? end - 20_000 : null;
}

export function benchPanel(timeline, view) {
  const { header } = timeline.log;
  const lost = timeline.events.find((e) => e.kind === "board_disconnect" && e.t <= view.t);
  $("bench-card").hidden = !header.bench && !lost;
  if (!header.bench && !lost) return;
  const bench = document.body.classList.contains("bench-live");
  $("bench-title").textContent = bench ? "Live bench" : "Bench replay";
  $("bench-counts").hidden = $("bench-delay").hidden = !bench || view.t < timeline.duration;
  $("bench-note").textContent = header.note + (header.bench && !bench ? " Replay skips gaps over 100 ms." : "");
  $("bench-error").textContent = lost ? `Board ${lost.board} disconnected. ${lost.reason ?? ""}` : "";
  $("bench-a").textContent = lost?.board === "A" ? "disconnected" : view.aProtocol;
  const verdict = timeline.events.findLast((e) => e.t <= view.t && (e.kind === "accepted" || e.kind === "rejected"));
  $("bench-b").textContent = lost?.board === "B" ? "disconnected"
    : verdict?.kind === "accepted" ? verdict.protocol : "listening";
  if (verdict?.noImage) $("b-line").textContent = `names ${verdict.protocol} · no reply`;
  if (lost) {
    document.body.dataset.state = "disconnected";
    $(lost.board.toLowerCase() + "-line").textContent = "disconnected";
    $("state-name").textContent = `Board ${lost.board} disconnected`;
  }
}

// One SSE message is a complete batch of v1 JSON Lines. Counts from A's
// LOG_STATUS are a separate live readout, never substituted for decoded bytes.
export function followBench(show, token) {
  document.body.classList.add("bench-live");
  const lock = (value) => {
    for (const control of document.querySelectorAll("#controls :is(button, input, select):not(#guided)")) {
      control.disabled = value;
    }
  };
  lock(true);
  $("run-record").hidden = true;
  $("lede").textContent = "The scene follows the boards’ reports. Use the logic analyser for published times.";
  $("bench-card").hidden = false;
  $("state-name").textContent = "Waiting for the boards";
  $("bench-delay").textContent = "Waiting for A’s first edge";
  const stream = new EventSource(`./stream?token=${encodeURIComponent(token)}`);
  const connected = Date.now();
  let text = "";
  let log;
  let measured = -1;
  const fail = (message) => {
    stream.close(); // no automatic rewind, reconnection or fallback recording
    $("bench-error").textContent = message;
    $("state-name").textContent = "Stream stopped";
  };
  stream.onerror = () => fail("The local bench stream disconnected.");
  stream.onmessage = ({ data }) => {
    try {
      text += data + "\n";
      log = parseRunLog(text);
      if (!log.header.bench) throw new Error("Missing bench header");
      if (!log.events.length) {
        $("source-badge").textContent = SOURCE_LABELS[log.source];
        return;
      }
      show({ log, live: true });
      const edge = log.events.findLast((event) => event.edgeUnixMs !== undefined);
      if (!edge || edge.t <= measured || edge.edgeUnixMs < connected) return;
      measured = edge.t;
      // The scene has been updated. Allow a paint opportunity before sampling.
      requestAnimationFrame(() => requestAnimationFrame(() => {
        if (edge.t !== measured) return;
        const elapsed = performance.timeOrigin + performance.now() - edge.edgeUnixMs;
        const label = log.source === "simulation" ? "Simulated wire" : "Wire";
        $("bench-delay").textContent = elapsed < 0 ? "Clock estimate unavailable"
          : `${label} to screen ≈ ${elapsed.toFixed(1)} ms. First A edge to frame after paint. USB clock bracket ${edge.syncRttMs.toFixed(1)} ms.`;
      }));
    } catch (error) {
      fail(error.message);
    }
  };
  stream.addEventListener("counts", ({ data }) => {
    const { good, bad, link_errors, discarded_status } = JSON.parse(data);
    $("bench-counts").textContent = `A counted ${good} correct and ${bad}${bad === 65535 ? "+" : ""} failed round trips · ${link_errors} link errors`
      + (discarded_status ? ` · ${discarded_status} damaged status readings discarded` : "");
  });
  stream.addEventListener("end", () => {
    stream.close();
    lock(false);
    if (log) show({ log, live: false });
  });
}
