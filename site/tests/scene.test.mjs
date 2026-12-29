import assert from "node:assert/strict";
import { test } from "node:test";
import { WaveStrip } from "../js/scene.js";

test("a wave denser than the first buffer is drawn whole, point for point", () => {
  const strip = new WaveStrip(0);
  for (const length of [2, 600, 601, 700, 1200, 1201, 5000, 3]) {
    const points = Array.from({ length }, (_, i) => ({ x: i, y: i % 2, z: 0 }));
    strip.set(points, 0.5);
    assert.equal(strip.geometry.drawRange.count, (length - 1) * 6, `${length} points`);
    assert.equal(strip.positions[(length - 1) * 6], length - 1, `${length} points`);
    assert.equal(strip.mesh.geometry, strip.geometry);
    assert.ok(strip.geometry.index.array[strip.geometry.drawRange.count - 1] < 2 * length);
  }
});
