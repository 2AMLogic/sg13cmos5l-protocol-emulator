import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const read = name => readFileSync(new URL("../"+name, import.meta.url), "utf8");
// 52 dispatcher words, 12 writer words, 236 classifier words.
// The bridge reads each bank's CRC and the timestamp trails sampling.
const counterBase=(52+12+236)*16 + 3*2 + 2 + 3;
const archive = JSON.parse(read("sample/recognition.json"));
const {decodeTrace} = runInNewContext(read("js/examples.js")+"\n({decodeTrace})");

test("the recognition timeline is a readout of the two physical rings", () => {
  const known = Object.values(archive.cases).filter(c=>c.status==="ok");
  assert.equal(known.length,5);
  for (const board of archive.boards) {
    let count=0, prefix=0;
    for (const item of known) {
      const raw = board.cases[item.protocol];
      const trace = decodeTrace({windows:[raw],cycles:raw.last});
      const at = tick=>trace.findLast(([t])=>t<=tick)[1];
      assert.equal(at(item.tick),item.answer);
      assert.equal(at(item.tick-1),0);
      assert.equal(at(item.tick+4),item.records[0][1]);
      let prior=0;
      for(const [sample,pins,out] of item.records.slice(1)) {
        assert(sample>prior && sample<out && item.tick<out);
        assert.equal(at(out-13),0xa5);
        assert.equal(at(out-12),0x5a);
        assert.equal(at(out-2),pins);
        assert.equal(((at(out-10) | at(out-8)<<8) - counterBase) & 65535, sample);
        prior=sample;
        count++;
        if(sample<item.tick) prefix++;
      }
    }
    assert.equal(count,322);
    assert.equal(prefix,137);
    for(const [name,code] of [["silence",0xc0],["limit",0xee]]) {
      const raw=board.cases[name];
      assert.equal(decodeTrace({windows:[raw],cycles:raw.last}).at(-1)[1],code);
    }
  }
});

test("the 60 MHz demonstration has 24 measured high pulses and a long reset", () => {
  for(const board of archive.pixels) {
    const raw={first:0,last:20000,pages:[board.replies.slice(36)]};
    const trace=decodeTrace({windows:[raw],cycles:raw.last});
    const high=trace.filter(([,pins])=>pins & 0x4000);
    assert.equal(high.length,24);
    let pixel=0;
    for (const [n,[t]] of high.entries()) {
      const width=trace.find(([at])=>at>t)[0]-t;
      assert([24,48].includes(width));
      assert.equal(t,6+75*n);
      pixel=pixel*2+Number(width===48);
    }
    assert.equal(pixel,0x353535);
    assert(20001-trace.at(-1)[0]>=18000);
    assert.equal(board.clock_hz,60_000_000);
  }
});
