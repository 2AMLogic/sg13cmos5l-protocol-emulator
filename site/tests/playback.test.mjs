import assert from "node:assert/strict";
import { test } from "node:test";
import { DEFAULT_NS_PER_SECOND, SPEEDS, createPlayback, startSpeed } from "../js/playback.js";

test("playing advances the log time at the chosen slow-down", () => {
  let notified = 0;
  const playback = createPlayback({ duration: 1_000_000, onChange: () => { notified += 1; } });
  assert.equal(playback.time, 0);
  assert.equal(playback.playing, false);
  assert.equal(playback.nsPerSecond, DEFAULT_NS_PER_SECOND);
  playback.play();
  playback.tick(1000);
  assert.equal(playback.time, 0);
  playback.tick(2000);
  assert.equal(playback.time, DEFAULT_NS_PER_SECOND);
  playback.tick(2500);
  assert.equal(playback.time, DEFAULT_NS_PER_SECOND * 1.5);
  assert.equal(playback.playing, true);
  assert.ok(notified >= 2);
});

test("pausing holds the time and seeking is clamped to the log", () => {
  const playback = createPlayback({ duration: 1000 });
  playback.play();
  playback.tick(0);
  playback.tick(100);
  const held = playback.time;
  playback.pause();
  playback.tick(5000);
  assert.equal(playback.time, held);
  assert.equal(playback.playing, false);
  playback.seek(-50);
  assert.equal(playback.time, 0);
  playback.seek(999999);
  assert.equal(playback.time, 1000);
  playback.seek(400);
  assert.equal(playback.time, 400);
});

test("speed multiplies the rate and unknown speeds fall back to one", () => {
  const playback = createPlayback({ duration: 1e9 });
  for (const speed of SPEEDS) {
    playback.setSpeed(speed);
    assert.equal(playback.speed, speed);
    playback.seek(0);
    playback.play();
    playback.tick(0);
    playback.tick(1000);
    assert.equal(playback.time, DEFAULT_NS_PER_SECOND * speed);
  }
  playback.setSpeed(3);
  assert.equal(playback.speed, 1);
});

test("playback stops at the end of the log and play restarts from the beginning", () => {
  const playback = createPlayback({ duration: 1000 });
  playback.play();
  playback.tick(0);
  playback.tick(10_000);
  assert.equal(playback.time, 1000);
  assert.equal(playback.playing, false);
  playback.play();
  assert.equal(playback.time, 0);
  assert.equal(playback.playing, true);
});

test("toggle switches between playing and paused", () => {
  const playback = createPlayback({ duration: 1000 });
  playback.toggle();
  assert.equal(playback.playing, true);
  playback.toggle();
  assert.equal(playback.playing, false);
});

test("a long log starts fast enough to watch within a minute, a short one at x1", () => {
  assert.equal(startSpeed(DEFAULT_NS_PER_SECOND * 10), 1);
  assert.equal(startSpeed(40e6), 64);
  assert.equal(startSpeed(1e12), SPEEDS.at(-1));
});
