import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";
import rhythm from "../js/rhythm.js";

const read = path => readFileSync(new URL(path, import.meta.url), "utf8");
const decode = runInNewContext(read("../js/examples.js") + "\ndecodeTrace");
const archive = JSON.parse(read("../sample/autoscan.json"));
function recording(board) {
  const raw = archive[board].poly.raw;
  return Array.from(decode({windows:[raw], cycles:raw.last}), ([tick, value]) => [tick, value]);
}
const events = recording("A");

test("both FPGA recordings yield the same 19 hits and measured 10 µs high times", () => {
  assert.deepEqual(recording("B"), events);
  const { first, period, width, lanes, hits } = rhythm.analyze(events);
  assert.deepEqual([first, period, width], [18, 42000, 500]);
  assert.deepEqual(lanes.map(l => l.length), [3, 4, 5, 7]);
  assert.equal(hits.length, 19);
  for (const hit of hits) {
    for (let loop = 0; loop < 3; loop++) {
      const rise = hit.tick + loop * period;
      assert.ok(events.find(([t, v]) => t === rise && (v & (1 << hit.pin))));
      assert.ok(events.find(([t, v]) => t === rise + width && !(v & (1 << hit.pin))));
    }
  }
  assert.equal(lanes[3][2].label, "UO3 · clock 12,018 · 2/7 of loop");
  assert.equal(lanes[1][1].phase, 0.25);
});

test("clock labels track shifted captures while a damaged repeat is rejected", () => {
  const shifted = events.map(([t, v]) => [t ? t + 1000 : 0, v]);
  const hit = rhythm.analyze(shifted).lanes[3][2];
  assert.equal(hit.label, "UO3 · clock 13,018 · 2/7 of loop");
  assert.equal(hit.phase, 2 / 7);
  shifted.at(-3)[0]--;
  assert.throws(() => rhythm.analyze(shifted), /Inconsistent/);
  assert.throws(() => rhythm.analyze(events.slice(0, -2)), /Missing/);
});

test("playback preserves the 50 MHz timebase through rate changes and wrap", () => {
  const { period } = rhythm.analyze(events);
  assert.equal(rhythm.advance(0, 1200, 10000, period), 6000);
  assert.equal(rhythm.advance(6000, 600, 5000, period), 12000);
  assert.equal(rhythm.advance(12000, 12000, 20000, period), 0);
  assert.equal(rhythm.advance(0, 8400, 10000, period), 0);
});

test("every pulse has a keyboard button and each pin links its original program locally", () => {
  const images = Object.fromEntries([0,1,2,3].map(i => ["engine" + i, "000" + i + "\nFFFF\n"]));
  const data = rhythm.analyze(events);
  const html = rhythm.markup(data, images);
  assert.equal(html.match(/data-hit=/g).length, 19);
  for (const hit of data.hits) assert.ok(html.includes(`aria-label="${hit.label}"`));
  const links = [...html.matchAll(/download="(engine\d)\.hex"[^>]+href="data:text\/plain;charset=utf-8,([^"]+)"/g)];
  assert.equal(links.length, 4);
  for (const [, key, encoded] of links) assert.equal(decodeURIComponent(encoded), images[key]);
});

test("reduced motion starts paused and either view can stop playback at a measured pulse", () => {
  const element = () => ({
    classList:{ toggle() {} },
    addEventListener(name, fn) { this[name] = fn; },
    getBoundingClientRect:() => ({left:10, width:700})
  });
  const controls = {
    ".rh-play":element(), ".rh-status":element(), select:{value:"10000"},
    ".rh-hit":Array.from({length:19}, element),
    ".rh-lane":Array.from({length:4}, element),
    ".rh-track":Array.from({length:4}, element)
  };
  const props = {};
  const root = {
    querySelector:s => controls[s], querySelectorAll:s => controls[s],
    style:{setProperty(key, value) { props[key] = value; }}, isConnected:true
  };
  let callback;
  const window = {matchMedia:() => ({matches:true})};
  runInNewContext(read("../js/rhythm.js"), {
    window,
    requestAnimationFrame(fn) { callback = fn; return 1; },
    cancelAnimationFrame() { callback = null; }
  });
  window.drawRhythm(root, events, {});
  const play = controls[".rh-play"], status = controls[".rh-status"];
  assert.equal(play.textContent, "Play");
  assert.equal(callback, null);
  play.click();
  callback(0);
  callback(2100);
  assert.equal(props["--rh-angle"], "90deg");
  assert.equal(props["--rh-phase"], "25%");
  controls[".rh-hit"][1].click();
  assert.equal(callback, null);
  assert.equal(status.textContent, "UO0 · clock 14,018 · 1/3 of loop");
  play.click();
  controls[".rh-track"][3].click({clientX:212});
  assert.equal(play.textContent, "Play");
  assert.equal(status.textContent, "UO3 · clock 12,018 · 2/7 of loop");
});
