import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { test } from "node:test";

const SITE = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const EXTERNAL = /\bhttps?:\/\/|^\s*\/\//;

function read(path) {
  return readFileSync(resolve(SITE, path), "utf8");
}

function isLocal(url) {
  return !/^[a-z]+:/i.test(url) && !url.startsWith("//");
}

function localUrlsInHtml() {
  const html = read("index.html");
  const urls = [];
  for (const match of html.matchAll(/\b(?:src|href)\s*=\s*"([^"]+)"/g)) {
    const url = match[1];
    if (url.startsWith("#") || url.startsWith("data:")) continue;
    if (url.startsWith("https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/")) continue;
    urls.push(url);
  }
  for (const match of html.matchAll(/url\(["']?([^"')]+)["']?\)/g)) urls.push(match[1]);
  return { html, urls };
}

function referencedInJs(text) {
  const urls = [];
  for (const match of text.matchAll(/\bfrom\s+["']([^"']+)["']/g)) urls.push(match[1]);
  for (const match of text.matchAll(/\bimport\s+["']([^"']+)["']/g)) urls.push(match[1]);
  for (const match of text.matchAll(/\bfetch\(\s*["'`]([^"'`]+)["'`]/g)) urls.push(match[1]);
  for (const match of text.matchAll(/new URL\(\s*["'`]([^"'`]+)["'`]\s*,\s*import\.meta\.url\s*\)/g)) urls.push(match[1]);
  return urls;
}

test("the page and its scripts refer only to files inside site/", () => {
  const { html, urls } = localUrlsInHtml();
  assert.ok(urls.length >= 2, "the page loads a stylesheet and a script");
  // A link to the project's own repository is followed by the reader, not loaded by the page.
  const loaded = html.replace(/<a [^>]*href="https:\/\/github\.com\/2AMLogic\/sg13cmos5l-protocol-emulator\/[^"]*"[^>]*>/g, "");
  assert.doesNotMatch(loaded, EXTERNAL);
  const missing = [];
  for (const url of urls) {
    assert.ok(isLocal(url), `index.html refers to ${url}`);
    const [path, query] = url.split("?");
    assert.equal(query, undefined, `index.html refers to ${url}`);
    const target = path.replace(/^\.\//, "");
    if (!existsSync(resolve(SITE, target))) missing.push(url);
  }
  assert.deepEqual(missing, []);
  for (const file of readdirSync(resolve(SITE, "js")).filter((name) => name.endsWith(".js"))) {
    const text = read(`js/${file}`);
    assert.doesNotMatch(text, EXTERNAL, `${file} names another host`);
    for (const url of referencedInJs(text)) {
      assert.ok(isLocal(url) && url.startsWith("."), `${file} imports ${url}`);
      assert.ok(existsSync(resolve(SITE, "js", url.split("?")[0])), `${file} imports missing ${url}`);
    }
  }
  for (const file of readdirSync(resolve(SITE, "css")).filter((name) => name.endsWith(".css"))) {
    assert.doesNotMatch(read(`css/${file}`), EXTERNAL, `${file} names another host`);
  }
});

test("the sample log is labelled hand-made and is not published as a run", () => {
  const log = JSON.parse(read("sample/handmade-log.json"));
  assert.equal(log.source, "synthetic");
  assert.match(log.label, /not a run/i);
  assert.equal(log.seed, null);
  assert.equal(log.commit, null);
});

test("three.js is pinned, vendored whole and served with its licence", () => {
  const readme = read("vendor/three/README.md");
  const sums = read("vendor/three/SHA256SUMS").trim().split("\n");
  assert.ok(sums.length >= 3);
  for (const line of sums) {
    const [sum, name] = line.split(/\s+/);
    assert.match(readme, new RegExp(`\\b${name}\\b`), `${name} is not described in the vendor README`);
    const actual = createHash("sha256").update(readFileSync(resolve(SITE, "vendor/three", name))).digest("hex");
    assert.equal(actual, sum, `${name} differs from the pinned three.js release`);
  }
  assert.match(read("vendor/three/three.core.min.js"), /Copyright 2010-2026 Three\.js Authors/);
  assert.equal(existsSync(resolve(SITE, "vendor/three/LICENSE")), true);
  assert.match(read("js/scene.js"), /from "\.\.\/vendor\/three\/three\.module\.min\.js"/);
  assert.ok(read("vendor/three/three.module.min.js").includes('from"./three.core.min.js"'));
  assert.ok(read("index.html").includes('src="js/main.js"'));
});

test("the die-art viewer has local images across the full tilt range", () => {
  const section = read("home/die-art.html");
  const tilt = section.match(/<input id="art-tilt"[^>]*>/)?.[0];
  assert.ok(tilt);
  const attribute = key => Math.round(Number(tilt.match(new RegExp(key + '="([0-9.]+)"'))?.[1]) * 10);
  const [min, max, step] = ["min", "max", "step"].map(attribute);
  assert.deepEqual([min, max, step], [120, 150, 1]);
  const images = ["bright", "bright-covered", "s6/bright"];
  for (const mode of ["owl", "wordmark"]) {
    assert.ok(section.includes('data-mode="' + mode + '"'));
    for (let angle = min; angle <= max; angle += step) {
      images.push(mode + "-" + angle, "s6/" + mode + "-" + angle);
    }
  }
  for (const name of images) {
    const bytes = readFileSync(resolve(SITE, "home/die-art", name + ".webp"));
    assert.equal(bytes.toString("ascii", 8, 12), "WEBP", name);
    assert.equal(bytes.readUInt32LE(4) + 8, bytes.length, name);
  }
  assert.match(section, /loading="lazy"[^>]*src="die-art\/s6\/owl-135\.webp"/);
  assert.match(section, /<source srcset="die-art\/s6\/owl-135\.svg"/);
  assert.match(section, /id="art-track" aria-pressed="true"/);
  assert.match(section, /id="art-optical" aria-pressed="false"/);
  assert.match(section, /data-layout="s6" aria-pressed="true"/);
  assert.match(section, /data-layout="s5" aria-pressed="false"/);
  assert.doesNotMatch(read("home/die-art/art.js"), /["'](?:https?:)?\/\//);
  for (const [_, url] of read("home/die-art/art.css").matchAll(/url\("([^"]+)"\)/g)) {
    assert.ok(isLocal(url) && existsSync(resolve(SITE, "home/die-art", url)), url);
  }
});

test("S.6 track detail covers every metal stroke and tilt in the release preview", () => {
  const data = JSON.parse(read("home/track-art.json"));
  assert.equal(data.layout, read("home/die-art/s6/layout.sha256").trim());
  const layers = [...read("home/die-art/s6/metal.svg").matchAll(/<path fill="(#[0-9a-f]+)" d="([^"]+)"/g)];
  for (const [mode, color] of [["owl", "#45cecd"], ["wordmark", "#f2a943"]]) {
    const {paths, colors} = data[mode];
    const metal = layers.find(([, fill]) => fill === color)[2];
    assert.equal(paths.join("").match(/M/g).length, metal.match(/M/g).length);
    for (let angle = 120; angle <= 150; angle++) {
      assert.equal(colors[angle].length, paths.length);
      assert.ok(colors[angle].every(c => /^#[0-9a-f]{6}$/.test(c)));
    }
    assert.notDeepEqual(colors[120], colors[150]);
  }
});

test("the page has every element the live bench panel writes to", () => {
  const html = read("index.html");
  const ids = new Set([...read("js/live.js").matchAll(/\$\("([^"]+)"\)/g)].map((match) => match[1]));
  assert.ok(ids.has("bench-card"));
  assert.deepEqual([...ids].filter((id) => !html.includes(`id="${id}"`)), []);
});
