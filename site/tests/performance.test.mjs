import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { Script } from "node:vm";

const cwd = fileURLToPath(new URL("../home/", import.meta.url));
const report = JSON.parse(readFileSync(new URL("../home/percussion.json", import.meta.url)));
const render = local =>
  execFileSync("python3", ["-BS", "-c",
    "import performance as p; print(p.render(p.load(), local=" + (local ? "True" : "False") + "))"
  ], {cwd, encoding:"utf8"});

test("the entry ships a program-size report without the trigger export or audio", () => {
  const html = render(false);
  assert.deepEqual(Object.keys(report).sort(), ["csv_sha256", "hits", "instants", "wav_sha256", "words"]);
  assert.equal(report.words.length, 30);
  assert.equal(Math.max(...report.words), 461);
  assert.equal(report.hits, 609);
  assert.equal(report.instants, 544);
  assert.match(html, /id="local-data"><\/script>/);
  assert.doesNotMatch(html, /@@\w+@@|data:audio|<audio[^>]+src=|bar,rise_clock|<script[^>]* src=/);
  assert.match(html, /connect-src 'none'|default-src 'none'/);
  const info = JSON.parse(html.match(/id="results">([\s\S]+?)<\/script>/)[1]);
  assert.deepEqual(info, {...report, q:27720});
  for (const divisor of [3, 4, 5, 7, 9, 11]) assert.equal(info.q % divisor, 0);
});

test("both timing page modes contain executable local player scripts", () => {
  for (const local of [true, false]) {
    const page = render(local);
    const code = page.match(/<script>([\s\S]+?)<\/script>/)[1];
    assert.doesNotThrow(() => new Script(code));
    assert.doesNotMatch(code, /fetch\(|sendBeacon|XMLHttpRequest/);
    assert.match(code, /D\.csv_sha256/);
    assert.match(code, /D\.wav_sha256/);
  }
});
