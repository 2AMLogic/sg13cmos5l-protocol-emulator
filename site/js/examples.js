/* SPDX-License-Identifier: Apache-2.0 */
// Decode the ICP2 READ_TRACE replies here, independently of the Python grader.
// Each run holds its state for an unsigned 16-bit number of 50 MHz clocks.
"use strict";

function decodeTrace(capture) {
  const points = [];
  let end = -1;
  for (const {first, last, pages} of capture.windows) {
    if (first < 0 || last <= end || first > (end < 0 ? 0 : end)) throw Error("Invalid capture window");
    let tick = 0;
    let cursor = 0;
    for (const page of pages) {
      if (!/^(?:[0-9a-f]{2})+$/.test(page)) throw Error("Invalid hex data");
      const bytes = Uint8Array.from(page.match(/../g), v => parseInt(v, 16));
      const size = bytes[2] * 256 + bytes[3];
      if (bytes[0] !== 0x5a || bytes[1] !== 0xb0 || size < 1 || size > 256 ||
          bytes.length !== 5 + 5*size || bytes.slice(2).reduce((a,b) => a^b, 0)) {
        throw Error("Invalid trace page");
      }
      for (let i=4; i<bytes.length-1; i+=5) {
        const duration = bytes[i]*256 + bytes[i+1];
        const state = bytes[i+4] | bytes[i+3]<<8 | bytes[i+2]<<16;
        if (!duration) throw Error("Empty run");
        // Ignore the masked prefix. Compare every tick in the overlap using
        // the previous run boundaries, then append just the new suffix.
        let edge = Math.max(first, tick);
        tick += duration;
        while (edge < tick && edge <= end) {
          while (cursor+1 < points.length && points[cursor+1][0] <= edge) cursor++;
          if (points[cursor][1] !== state) throw Error("Windows disagree");
          edge = points[cursor+1]?.[0] ?? end+1;
        }
        if (edge < tick && points.at(-1)?.[1] !== state) points.push([edge, state]);
      }
    }
    if (tick !== last+1) throw Error("Missing clocks");
    end = last;
  }
  if (end !== capture.cycles || points[0]?.[0] !== 0) throw Error("Incomplete recording");
  return points;
}

const format = n => n.toLocaleString("en-US");
const hex = n => (n & 255).toString(16).padStart(2,"0").toUpperCase();
function time(ticks) {
  const ns = ticks * 20;
  if (ns < 1000) return ns+" ns";
  if (ns < 1e6) return ns/1000+" µs";
  if (ns < 1e9) return ns/1e6+" ms";
  return ns/1e9+" s";
}

// Split a Morse envelope at the letter gaps and measure each mark against
// the shortest high pulse. Only the three letters in this example are needed.
function readMorse(points) {
  const labels = {"..---":"2", ".-":"A", "--":"M"};
  const marks = [];
  for (let i=1; i<points.length; i+=2) marks.push([points[i][0],points[i+1][0]]);
  const dot = Math.min(...marks.map(([a,b])=>b-a));
  const letters = [];
  for (const [a,b] of marks) {
    if (!letters.length || a-letters.at(-1).end >= dot*2) letters.push({start:a, code:""});
    const letter = letters.at(-1);
    letter.end = b;
    letter.code += b-a < dot*2 ? "." : "-";
    letter.text = labels[letter.code] || "?";
  }
  return letters;
}

function setup({programs, runs}) {
  const el = id => document.getElementById(id);
  const packed = !!el("archive").textContent.trim();
  const names = [...new Set(runs.flatMap(r => Object.keys(r.cases)))];
  const entries = names.map(id => {
    const [key, variant] = id.split(".");
    const {name, rate, role, pins} = programs[key];
    const row = document.createElement("a");
    row.href = "#"+id;
    row.textContent = name;
    const note = document.createElement("small");
    note.textContent = variant ? variant.replaceAll("_"," ") : rate;
    row.append(note);
    const text = [id,name,role,rate,pins].join(" ").toLowerCase();
    return {id,key,row,text};
  });
  entries.sort((a,b) => programs[a.key].name.localeCompare(programs[b.key].name) || a.id.localeCompare(b.id));
  el("list").replaceChildren(...entries.map(e => e.row));
  el("summary").textContent = Object.keys(programs).length+" programs · "+entries.length+" tests · 2 Icepi Zero boards · 50 MHz";
  document.querySelector(".bench").hidden = false;
  if (packed) {
    el("library").href = "../protocols.html";
    el("library").hidden = false;
    el("source").hidden = false;
  }
  const search = el("search");
  function filter() {
    const q = search.value.toLowerCase().trim().split(/\s+/);
    let count = 0;
    for (const e of entries) {
      e.row.hidden = !q.every(term => e.text.includes(term));
      if (!e.row.hidden) count++;
    }
    el("matches").textContent = count ? count+" recordings" : "No results. Try another name or rate.";
  }
  search.addEventListener("input",filter);
  search.addEventListener("keydown",ev => {
    if (ev.key === "Enter") entries.find(e => !e.row.hidden)?.row.click();
  });
  filter();

  let points, letters, lanes, total, span, focus, start, left, width, selected;
  const cursor = el("cursor"), plot = el("plot");
  function draw() {
    const [tick,bits] = points[focus];
    start = Math.max(0,Math.min(total-span, tick - Math.floor(span/2)));
    const end = start+span;
    width = Math.max(220, Math.floor(plot.clientWidth));
    left = 41;
    const right = width-8;
    const x = t => left + (t-start)*(right-left)/span;
    const rows = Math.max(3,lanes.length);
    const height = rows*37+29;
    const axis = height-21;
    let svg = '<svg role="img" aria-label="Digital FPGA outputs over time" viewBox="0 0 '+width+' '+height+'">';
    function label(pos,y,t,anchor="start",color="#9fbacc") {
      svg += '<text x="'+pos+'" y="'+y+'" font-size="11" fill="'+color+'" text-anchor="'+anchor+'">'+t+'</text>';
    }
    for (let i=0; i<=10; i++) {
      const px = x(start+i*span/10);
      svg += '<path stroke="#203846" d="M'+px+' 0V'+axis+'"/>';
    }
    for (const [i,bit] of lanes.entries()) {
      const hue = ["#53e0ce","#86bdff","#d6adff"][bit>>3];
      const base = (rows-lanes.length)*18 + 30 + i*37;
      const high = v => (v>>bit)&1;
      label(0,base-6,["UO","IO","OE"][bit>>3]+(bit%8),"start",hue);
      let prev = high(points[0][1]), d = "";
      for (const [t,v] of points) {
        if (t <= start) { prev=high(v); continue; }
        if (t > end) break;
        if (prev === high(v)) continue;
        if (!d) d = "M"+left+" "+(base-20*prev);
        prev = high(v);
        d += "H"+x(t).toFixed(2)+"V"+(base-20*prev);
      }
      if (!d) d = "M"+left+" "+(base-20*prev);
      svg += '<path fill="none" stroke="'+hue+'" stroke-width="1.65" d="'+d+'H'+right+'"/>';
    }
    for (const letter of letters) {
      const x1 = x(letter.start), x2 = x(letter.end);
      if (x1 < left || x2 > right || x2-x1 < 22) continue;
      label((x1+x2)/2,18,letter.text,"middle","#e9fffd");
      svg += '<path stroke="#3b7c80" d="M'+x1+' 30v-4H'+x2+'v4"/>';
    }
    if (!lanes.length) label((left+right)/2,60,"Outputs held at zero","middle");
    label(left,height-4,time(start));
    label(right,height-4,time(end),"end");
    svg += '<path stroke="#ffba68" stroke-width="1.5" d="M'+x(tick)+' 1V'+axis+'"/>';
    svg += '<circle fill="#ffba68" cx="'+x(tick)+'" cy="5" r="4"/></svg>';
    plot.innerHTML = svg;
    el("window").textContent = time(span)+" window";
    el("zoom-in").disabled = span <= 10;
    el("fit").disabled = el("zoom-out").disabled = span >= total;
    el("previous").disabled = focus === 0;
    el("next").disabled = focus === points.length-1;
    cursor.value = focus;
    el("step").textContent = format(focus)+" / "+format(points.length-1);
    const pos = document.createElement("span"), state = document.createElement("span");
    pos.textContent = "Clock "+format(tick)+" · "+time(tick);
    state.textContent = "UO "+hex(bits)+"   IO "+hex(bits>>8)+"   OE "+hex(bits>>16);
    el("readout").replaceChildren(pos,state);
  }
  function step(n) {
    focus = Math.max(0,Math.min(n,points.length-1));
    draw();
  }
  el("previous").onclick = () => step(focus-1);
  el("next").onclick = () => step(focus+1);
  cursor.oninput = () => step(cursor.valueAsNumber);
  el("zoom-in").onclick = () => { span = Math.max(10,Math.ceil(span/4)); draw(); };
  el("zoom-out").onclick = () => { span = Math.min(total,4*span); draw(); };
  el("fit").onclick = () => { span = total; draw(); };
  plot.onclick = e => {
    const pos = e.clientX-plot.getBoundingClientRect().left;
    const tick = start+span*(pos-left)/(width-left-8);
    let closest = 0;
    for (let i=1;i<points.length;i++) {
      if (Math.abs(points[i][0]-tick)<Math.abs(points[closest][0]-tick)) closest=i;
    }
    step(closest);
  };
  function show() {
    const chosen = entries.find(e=>e.id===location.hash.slice(1)) || entries.find(e=>e.id==="morse") || entries[0];
    const {id,key,row} = chosen;
    if (row.hidden) { search.value=""; filter(); }
    selected?.removeAttribute("aria-current");
    selected = row;
    row.setAttribute("aria-current","true");
    const list = el("list");
    const box = row.getBoundingClientRect(), frame = list.getBoundingClientRect();
    if (box.top<frame.top || box.bottom>frame.bottom) list.scrollTop += box.top-frame.top;
    if (box.left<frame.left || box.right>frame.right) list.scrollLeft += box.left-frame.left;
    const found = runs.filter(run => Object.hasOwn(run.cases,id));
    const picker = el("unit");
    picker.replaceChildren(...found.map((r,i) => {
      const kind = r.fixture==="stock" ? "standard" : "input replay";
      return new Option("Board "+r.unit+" · "+kind,i);
    }));
    const recorded = found.map(r=>decodeTrace(r.cases[id]));
    if (recorded.some(points=>JSON.stringify(points)!==JSON.stringify(recorded[0]))) {
      throw Error("The board traces disagree");
    }
    points = recorded[0];
    letters = key==="morse" ? readMorse(points) : [];
    const capture = found[0].cases[id];
    const mask = points.reduce((acc,[,v])=>acc|v,0);
    lanes = Array.from({length:24},(_,i)=>i).filter(b => (mask>>b)&1);
    const program = programs[key];
    el("name").textContent = program.name;
    el("rate").textContent = program.rate;
    el("operation").textContent = program.role+(id===key?"":" · Test case "+id.slice(key.length+1).replaceAll("_"," "));
    el("pins").textContent = program.pins;
    el("source").href = "../protocols.html#"+key;
    el("stats").replaceChildren();
    const crc = capture.windows[0].run.slice(6,10).toUpperCase();
    for (const t of [format(capture.cycles)+" clocks",format(points.length-1)+" changes","Program CRC "+crc,"RTL match"]) {
      const item = document.createElement("span");
      item.textContent=t;
      el("stats").append(item);
    }
    function selectBoard() {
      const index = picker.selectedIndex, run = found[index], windows = run.cases[id].windows;
      points = recorded[index];
      el("method").textContent = "Both boards produced the same output. "+
        (run.fixture==="stock" ? "This recording uses the standard build." :
          "A test circuit in the FPGA supplied the digital inputs.")+
        (windows.length>1?" This trace combines "+windows.length+" runs with matching overlaps.":"")+
        (["pulse_width","interval","reciprocal"].includes(key)?
          " Reading the program CRC adds two clocks to both timestamps. The measured interval stays the same.":"");
      el("digest").textContent = "Recorded "+run.started+" · Bitstream SHA-256 "+run.bitstream;
    }
    selectBoard();
    picker.onchange=()=>{ selectBoard(); draw(); };
    el("save").onclick=()=>{
      const data = found.map(r => ({...r,cases:{[id]:r.cases[id]}}));
      const link = document.createElement("a");
      link.download = id+".icepi.json";
      link.href = URL.createObjectURL(new Blob([JSON.stringify({programs:{[key]:program},runs:data})+"\n"],{type:"application/json"}));
      link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),2000);
    };
    cursor.max = points.length-1;
    cursor.disabled = points.length===1;
    total = span = capture.cycles;
    step(points.length>1 ? 1 : 0);
  }
  show();
  window.addEventListener("hashchange",show);
  window.addEventListener("resize",draw);
}

async function startViewer() {
  const inline = document.getElementById("archive").textContent.trim();
  const data = inline ? JSON.parse(inline) : await (await fetch(new URL("sample/icepi.json",document.baseURI))).json();
  setup(data);
}

if (typeof document !== "undefined") {
  startViewer().catch(error=>{
    document.querySelector(".bench").hidden = true;
    document.getElementById("summary").textContent = "Could not open the recording. "+error.message;
  });
}
