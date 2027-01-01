import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

// Execute the same standalone script the downloadable, file:// scope uses.
const read = name => readFileSync(new URL(name, import.meta.url), "utf8");
const { decodeTrace, readMorse } = runInNewContext(
  read("../js/examples.js") + "\n({decodeTrace,readMorse})"
);
const { programs, runs } = JSON.parse(read("../sample/icepi.json"));
const states = capture => Array.from(decodeTrace(capture), ([t,v])=>[t,v&255,(v>>8)&255,v>>16]);
const refs = {};
for (const group of ["interfaces","instruments","measurements","controllers","keyboards",
                     "parallel","heritage","telegraph","industrial"]) {
  const records = JSON.parse(read("../../firmware/examples/protocols/records/"+group+".json"));
  for (const [key,record] of Object.entries(records)) refs[key] = record.events;
}
Object.assign(refs,JSON.parse(read("../../fpga/icepi_zero/examples/icp2_stamps.json")));

test("each FPGA recording decodes into the exact RTL pin events", () => {
  const all = Object.keys(refs).sort();
  assert.deepEqual(Object.keys(programs).sort(), [...new Set(all.map(id=>id.split(".")[0]))].sort());
  const replays = runs.filter(run=>run.fixture==="replay");
  assert.deepEqual(replays.map(run=>run.unit).sort(),["A","B"]);
  for (const run of runs) {
    assert.equal(run.clock_hz, 50000000);
    assert.equal(run.is_silicon,false);
    if (run.fixture==="replay") assert.deepEqual(Object.keys(run.cases).sort(),all);
    for (const [name,capture] of Object.entries(run.cases)) {
      assert.deepEqual(states(capture),refs[name],name+" on board "+run.unit);
    }
  }
});

test("the Morse labels follow the recorded pulse lengths and letter gaps", () => {
  const letters = readMorse(decodeTrace(runs[0].cases.morse));
  assert.equal(letters.map(l=>l.text).join(""),"2AM");
  assert.equal(letters.map(l=>l.code).join(" "),"..--- .- --");
});

test("bad pages, gaps and conflicting overlaps cannot silently become traces", () => {
  const capture = structuredClone(runs[0].cases.morse);
  const page = capture.windows[0].pages[0];
  capture.windows[0].pages[0] = page.slice(0,-2)+(page.endsWith("00")?"01":"00");
  assert.throws(()=>decodeTrace(capture),/Invalid trace page/);
  const sd = runs.find(r=>r.fixture==="replay").cases.sd_1bit;
  const missing = structuredClone(sd);
  missing.windows.splice(1,1);
  assert.throws(()=>decodeTrace(missing),/Invalid capture window/);
  const overlap = structuredClone(sd);
  const bytes = Buffer.from(overlap.windows[1].pages[0],"hex");
  // Damage UO in the first unmasked run and repair XOR so only the overlap catches it.
  bytes[13] ^= 1;
  bytes[bytes.length-1] ^= 1;
  overlap.windows[1].pages[0] = bytes.toString("hex");
  assert.throws(()=>decodeTrace(overlap),/Windows disagree/);
});
