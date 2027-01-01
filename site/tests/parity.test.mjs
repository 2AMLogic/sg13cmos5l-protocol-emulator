import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const { draw, scan, verdict } = createRequire(import.meta.url)("../js/parity.js");

function sampleAt(offset) {
  let seed = 0x352afad, first = true;
  return draw(() => {
    if (first) {
      first = false;
      return (offset + 0.5) / 8;
    }
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 2 ** 32;
  });
}

test("every secret start survives and only eighth bits can differ between sources", () => {
  for (let start = 0; start < 8; start++) {
    const { fair, parity } = sampleAt(start);
    assert.equal(fair.length, 263);
    assert.equal(parity.length, fair.length);
    assert.notDeepEqual(fair, parity);
    for (let i = 0; i < parity.length; i++) {
      if ((i - start + 1) % 8 !== 0 || i < start) assert.equal(parity[i], fair[i]);
    }
    assert.deepEqual(scan(parity, 32).offsets, [start]);
    for (let n = 3; n <= 32; n++) {
      const result = scan(parity.slice(0, 8 * n + 7), n);
      assert(result.offsets.includes(start));
      assert.equal(result.bound, 1 / 2 ** (n - 3));
      assert.equal(result.rows.length, 8);
      for (const { offset, ones, even } of result.rows) {
        // Independent count from the original stream in complete octets.
        const groups = parity.slice(offset, offset + 8 * n).join("").match(/.{8}/g);
        const counts = groups.map(bits => bits.replaceAll("0", "").length);
        assert.deepEqual(ones, counts);
        assert.equal(even, counts.filter(count => !(count & 1)).length);
      }
    }
  }
});

test("all 128 seven-bit choices give even parity with perfectly balanced columns", () => {
  const sums = Array(8).fill(0);
  const octets = new Set();
  for (let input = 0; input < 128; input++) {
    let i = -1;
    const { parity } = draw(() => i++ < 0 ? 0 : ((input >> (i - 1)) & 1) / 2);
    const octet = parity.slice(0, 8);
    octets.add(octet.join(""));
    assert.equal(octet.reduce((a, b) => a + b) % 2, 0);
    octet.forEach((n, j) => sums[j] += n);
  }
  assert.equal(octets.size, 128);
  assert.deepEqual(sums, Array(8).fill(64));
});

test("ties stay visible, one odd group disqualifies a row, and omitted bits cannot vote", () => {
  const bits = Array(31).fill(0);
  assert.deepEqual(scan(bits, 3).offsets, [0, 1, 2, 3, 4, 5, 6, 7]);
  bits[26] = 1;
  const tied = scan(bits, 3);
  assert.deepEqual(tied.offsets, [0, 1, 2]);
  assert.equal(verdict(tied.offsets), "Offsets 0, 1 and 2 fit");
  bits[26] = 0;
  bits[7] = 1;
  assert.deepEqual(scan(bits, 3).offsets, []);
  assert.equal(verdict([]), "No offset fits");
  assert.equal(verdict([5]), "Offset 5 fits");
  for (const count of [2, 3.2, 33]) assert.throws(() => scan(Array(400).fill(1), count), RangeError);
  assert.throws(() => scan(Array(30).fill(0), 3), RangeError);
});

test("a classic script mounts only at #noise and updates controls without redrawing the sample", () => {
  const source = readFileSync(new URL("../js/parity.js", import.meta.url), "utf8");
  runInNewContext(source, { document: { getElementById: () => null } });
  const element = () => ({ classList: { toggle() {} }, setAttribute(k, v) { this[k] = v; },
    querySelectorAll: () => [] });
  const rows = Array.from({ length: 8 }, element);
  const controls = new Map();
  const root = {
    ...element(),
    set innerHTML(html) {
      for (const [, id] of html.matchAll(/id="(parity-[a-z]+)"/g)) controls.set("#" + id, element());
      controls.get("#parity-size").value = "16";
    },
    querySelector: selector => controls.get(selector),
    querySelectorAll: selector => selector === ".parity-row" ? rows : []
  };
  let calls = 0;
  const math = Object.create(Math);
  math.random = () => { calls++; return 0.5; };
  runInNewContext(source, { Math: math, document: { getElementById: id => id === "noise" && root } });
  const get = name => controls.get("#parity-" + name);
  const firstDraw = calls;
  assert.equal(firstDraw, 264);
  assert.match(get("chance").textContent, /1 in 8,192/);
  assert.equal(get("prev").disabled, true);
  rows[7].onclick();
  get("next").onclick();
  assert.equal(get("position").textContent, "Offset 7 · Group 2");
  assert.equal(rows[7]["aria-pressed"], "true");
  get("off").onclick();
  assert.equal(get("off")["aria-pressed"], "true");
  get("size").value = "3";
  get("size").oninput();
  assert.match(get("chance").textContent, /100%/);
  assert.equal(get("total").textContent, "31 ones in 31 bits");
  assert.equal(calls, firstDraw);
  get("draw").onclick();
  assert.equal(calls, 2 * firstDraw);
});
