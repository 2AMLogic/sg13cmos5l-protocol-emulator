/* SPDX-License-Identifier: Apache-2.0 */
// Replay of the four pulse.py engines. One revolution is one captured loop.
(function () {
  "use strict";
  const clocksPerUs = 50;
  const number = n => n.toLocaleString("en-US");
  const active = new WeakMap();

  function analyze(events) {
    // Measure the loop between shared rising edges. Keep clock numbers absolute
    // for inspection and use loop-relative offsets for the dial and scope.
    const counts = [3, 4, 5, 7];
    const rises = counts.map(() => []);
    const falls = counts.map(() => []);
    const together = [];
    let previous = 0, last = -1;
    for (const [tick, value] of events) {
      if (!Number.isSafeInteger(tick) || tick <= last ||
          !Number.isInteger(value) || value < 0 || value > 15) {
        throw new Error("Invalid pulse event");
      }
      if (value === 15 && !previous) together.push(tick);
      counts.forEach((_, pin) => {
        const mask = 1 << pin;
        if ((value ^ previous) & mask) (value & mask ? rises : falls)[pin].push(tick);
      });
      previous = value;
      last = tick;
    }
    const first = together[0], period = together[1] - first;
    const width = falls[0][0] - first;
    if (together.length !== 4 || period !== 42000 || width !== 500) {
      throw new Error("Missing or mistimed pulse loop");
    }
    const hits = [];
    const lanes = counts.map((count, pin) => {
      const times = rises[pin];
      if (times.length !== count * 3 + 1 || falls[pin].length !== times.length ||
          times.some((tick, i) => tick !== first + i * period / count ||
                    falls[pin][i] !== tick + width)) {
        throw new Error("Inconsistent pulse train on UO" + pin);
      }
      return times.slice(0, count).map((tick, index) => {
        const offset = tick - first;
        const fraction = `${index}/${count}`;
        const label = `UO${pin} · clock ${number(tick)} · ${fraction} of loop`;
        const hit = { pin, tick, offset, phase: offset / period, fraction, label, id: hits.length };
        hits.push(hit);
        return hit;
      });
    });
    return { first, period, width, hits, lanes };
  }

  function point(radius, phase) {
    const angle = phase * Math.PI * 2;
    return [200 + Math.sin(angle) * radius, 200 - Math.cos(angle) * radius]
      .map(n => +n.toFixed(3));
  }

  function dial({ lanes, period }) {
    const marks = Array.from({ length: 60 }, (_, i) =>
      `M${point(i % 5 ? 192 : 185, i / 60)}L${point(196, i / 60)}`).join("");
    const buttons = [];
    const rings = lanes.map((lane, pin) => {
      const r = 56 + pin * 40;
      const points = lane.map(hit => {
        const [x, y] = point(r, hit.phase);
        buttons.push(`<button type="button" class="rh-hit rh-${pin}" data-hit="${hit.id}"
          style="left:${x / 4}%;top:${y / 4}%" title="${hit.label}" aria-label="${hit.label}"></button>`);
        return [x, y];
      });
      return `<g class="rh-${pin}" stroke="currentColor">
        <polygon points="${points.join(" ")}" opacity=".22" fill="currentColor" fill-opacity=".12"/>
        <circle cx="200" cy="200" r="${r}" opacity=".58" fill="none" stroke-width="1.4"/>
      </g>`;
    });
    return `<div class="rh-dial" role="group" aria-label="Inspect pulse timing">
      <svg viewBox="0 0 400 400" aria-hidden="true">
        <path d="${marks}" stroke="#759399" stroke-width="1.3"/>
        ${rings.join("")}
        <g class="rh-hand">
          <path d="M200 202V9" stroke="white" stroke-width="1.7"/>
          <circle cx="200" cy="9" r="3" fill="white"/>
        </g>
        <circle cx="200" cy="200" r="44" fill="#0a1c29" stroke="#34505d"/>
        <g text-anchor="middle" fill="currentColor">
          <text x="200" y="201" font-size="29" font-weight="700">${period / clocksPerUs}</text>
          <text x="200" y="219" fill="#c5d6de" font-size="13">µs / loop</text>
        </g>
      </svg>
      ${buttons.join("")}
    </div>`;
  }

  function score({ lanes, period, width }, images) {
    const rows = lanes.map((lane, pin) => {
      const pulses = lane.map(({ offset }) =>
        `H${1000 * offset / period}V6H${1000 * (offset + width) / period}V26`).join("");
      const name = `engine${pin}`;
      const title = `Download engine ${pin} program (.hex)`;
      const download = images && images[name] ?
        `<a download="${name}.hex" title="${title}" aria-label="${title}"
            href="data:text/plain;charset=utf-8,${encodeURIComponent(images[name])}">
          <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true">
            <path d="M8 1v9m-4-4 4 4 4-4M2 11v3h12v-3" fill="none" stroke="currentColor" stroke-width="1.6"/>
          </svg>HEX</a>` : "";
      return `<div class="rh-lane rh-${pin}">
        <span>UO${pin} ×${lane.length}</span>
        <div class="rh-track" data-pin="${pin}" aria-hidden="true">
          <svg viewBox="0 0 1000 32" preserveAspectRatio="none">
            <path d="M0 26${pulses}H1000" stroke="currentColor" fill="currentColor"
              fill-opacity=".3" vector-effect="non-scaling-stroke" stroke-width="1.8"/>
          </svg>
        </div>
        ${download}
      </div>`;
    });
    return `<div class="rh-score">${rows.join("")}</div>`;
  }

  function markup(data, images) {
    const ratio = data.lanes.map((lane, pin) => `<b class="rh-${pin}">${lane.length}</b>`).join(" : ");
    return `<div class="rh-copy">
        <div class="rh-kicker">${ratio}<span>50 MHz FPGA replay</span></div>
        <h2>Four pins, one downbeat</h2>
        <p>Each engine raises its pin for ${data.width / clocksPerUs} µs per pulse.
          All four rise together every ${number(data.period)} clocks.</p>
      </div>
      ${dial(data)}
      ${score(data, images)}
      <div class="rh-tools">
        <button type="button" class="rh-play"></button>
        <select aria-label="Playback speed">
          <option value="5000">5,000× slower</option>
          <option value="10000" selected>10,000× slower</option>
          <option value="20000">20,000× slower</option>
        </select>
        <span class="rh-status" role="status">Select a pulse to inspect it.</span>
      </div>`;
  }

  function advance(offset, elapsedMs, slowdown, period) {
    return (offset + elapsedMs * 1000 * clocksPerUs / slowdown) % period;
  }

  function drawRhythm(root, events, images) {
    const data = analyze(events);
    active.get(root)?.();
    root.innerHTML = markup(data, images);
    const play = root.querySelector(".rh-play");
    const status = root.querySelector(".rh-status");
    const speed = root.querySelector("select");
    const buttons = root.querySelectorAll(".rh-hit");
    const rows = root.querySelectorAll(".rh-lane");
    let offset = 0, frame = 0, previous = null, playing = false;

    function paint() {
      const phase = offset / data.period;
      root.style.setProperty("--rh-phase", phase * 100 + "%");
      root.style.setProperty("--rh-angle", phase * 360 + "deg");
      data.lanes.forEach((lane, pin) => {
        let high = false;
        for (const hit of lane) {
          const on = offset >= hit.offset && offset < hit.offset + data.width;
          buttons[hit.id].classList.toggle("rh-high", on);
          high ||= on;
        }
        rows[pin].classList.toggle("rh-high", high);
      });
    }

    function animate(now) {
      if (!root.isConnected || !playing) return;
      if (previous !== null) offset = advance(offset, now - previous, +speed.value, data.period);
      previous = now;
      paint();
      frame = requestAnimationFrame(animate);
    }

    function setPlaying(run, hit) {
      cancelAnimationFrame(frame);
      playing = run;
      previous = null;
      play.textContent = run ? "Pause" : "Play";
      play.classList.toggle("rh-playing", run);
      buttons.forEach((button, index) => button.classList.toggle("rh-selected", index === hit?.id));
      if (hit) offset = hit.offset;
      status.textContent = hit ? hit.label : run || !offset ? "Select a pulse to inspect it."
        : `Clock ${number(data.first + Math.floor(offset))} · ${(offset / clocksPerUs).toFixed(1)} µs into loop`;
      paint();
      if (run) frame = requestAnimationFrame(animate);
    }

    play.addEventListener("click", () => setPlaying(!playing));
    buttons.forEach((button, index) => button.addEventListener("click", () => setPlaying(false, data.hits[index])));
    root.querySelectorAll(".rh-track").forEach((track, pin) => {
      track.addEventListener("click", event => {
        const rect = track.getBoundingClientRect();
        const lane = data.lanes[pin];
        const nearest = Math.round((event.clientX - rect.left) / rect.width * lane.length);
        setPlaying(false, lane[Math.max(0, Math.min(lane.length - 1, nearest))]);
      });
    });
    active.set(root, () => cancelAnimationFrame(frame));
    setPlaying(!window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }

  if (typeof window !== "undefined") window.drawRhythm = drawRhythm;
  if (typeof module !== "undefined") module.exports = { analyze, advance, markup };
})();
