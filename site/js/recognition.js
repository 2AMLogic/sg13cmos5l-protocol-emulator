/* SPDX-License-Identifier: Apache-2.0 */
"use strict";
const el = id => document.getElementById(id);
const hex = (n, digits=2) => n.toString(16).padStart(digits,"0").toUpperCase();
const bytes = sequence => sequence.map(n=>hex(n)).join(" ");
const us = tick => Number((tick/50).toFixed(2))+" µs";
const ink = "#53e0ce", amber = "#ffba68", muted = "#93adbf";
const keyNames = {uart:"UART",can:"CAN",i2c:"I²C",spi:"SPI",ws2812:"WS2812"};
const rules = {
  uart:["One wire changes","Idle high, with long runs","The bit timing fits UART"],
  can:["One wire changes","Idle high, with shorter runs","The stuffing pattern fits CAN"],
  i2c:["Two wires change","The pulse widths pass the filter","One clock and one data line"],
  spi:["Three or four wires change","The pulse widths pass the filter","A clock, select and data lines"],
  ws2812:["One wire changes","The line starts low","Short pulses carry the data"]
};
function describe(id,p) {
  switch(id) {
    case "uart":return [bytes(p.bytes),p.baud.toLocaleString("en-US")+" baud · All four bytes recovered"];
    case "can":return ["ID "+hex(p.id,3)+"  ·  "+bytes(p.data),"500 kbit/s · CRC verified · Acknowledged"];
    case "i2c":return ["Write "+hex(p.address)+"  ·  "+bytes(p.data),p.acks.filter(Boolean).length+" acknowledgments, including the address"];
    case "spi":return ["MOSI  "+bytes(p.mosi),"MISO  "+bytes(p.miso)+"  ·  Mode "+p.mode];
    case "ws2812":return [p.grb.map(pixel=>bytes(pixel)).join("  ·  "),"Two pixels in green, red, blue order"];
  }
}

function path(d,color,stroke=1.5) {
  return '<path d="'+d+'" stroke="'+color+'" stroke-width="'+stroke+'" fill="none"/>';
}
function text(x,y,title,color=muted,align="start",size=11) {
  return '<text x="'+x+'" y="'+y+'" fill="'+color+'" text-anchor="'+align+'" font-size="'+size+'">'+title+'</text>';
}
function stamp(value) {return value.toLocaleString("en-US");}

function plot(data,tick) {
  const width = Math.max(216,el("wave").clientWidth);
  const left=41, right=width-8;
  const x = clock => +(left+(right-left)*clock/data.cycles).toFixed(2);
  const verdict=x(data.tick);
  let svg='<svg role="img" aria-label="Recorded pins and the buffer through the selected clock" viewBox="0 0 '+width+' 214">';
  svg+='<rect x="'+left+'" y="24" width="'+(verdict-left)+'" height="150" fill="#1e3241"/>';
  for (let i=0;i<=10;i++) {
    svg+=path("M"+x(data.cycles*i/10)+" 24V174","#2b4250",1);
  }
  for(let bit=0;bit<4;bit++) {
    const bottom=50+32*bit, y=v=>bottom-17*((v>>(4+bit))&1);
    let previous=y(data.records[0][1]), d="M"+left+" "+previous;
    for(const [t,levels] of data.records.slice(1)) {
      if (previous!==y(levels)) {
        previous=y(levels);
        d+="H"+x(t)+"V"+previous;
      }
    }
    svg+=text(0,bottom-4,"W"+bit)+path(d+"H"+right,["#55dfd0","#9dbfff","#d2b6ff","#fbd18b"][bit]);
  }
  svg+=text(0,172,"Ring");
  for (const [sample,,output] of data.records.slice(1)) {
    svg+=path("M"+x(sample)+" 162v12", output<=tick?ink:sample<=tick?amber:"#526677",2);
  }
  svg+=path("M"+verdict+" 21V178",amber,1);
  svg+=text(Math.max(left+20,Math.min(right-27,verdict)),14,"Verdict",amber,"middle");
  svg+='<rect x="'+x(tick)+'" y="24" width="'+(right-x(tick))+'" height="132" fill="#0c1c29" opacity=".65"/>';
  svg+=path("M"+x(tick)+" 24V181","#fff",1.5);
  svg+=text(left,201,"0 µs")+text(right,201,us(data.cycles),muted,"end");
  el("wave").innerHTML=svg+"</svg>";
}

function pixel(data) {
  const encoded=data.pixels[0].replies;
  // Skip PING, hold, EXEC and the trace header, then the first two idle runs.
  const raw=Uint8Array.from(encoded.match(/../g),h=>parseInt(h,16));
  const width=Math.max(220,el("pixel").clientWidth);
  const x=t=>+(2+(width-4)*t/1800).toFixed(2);
  let svg='<svg role="img" aria-label="24 measured pulses in three color channels" viewBox="0 0 '+width+' 100">';
  let color=0;
  for (let i=0;i<24;i++) {
    const pos=22+(2+2*i)*5, high=256*raw[pos]+raw[pos+1];
    const bit=Number(high===48), tick=i*75;
    const hue=[ink,"#ffac9e","#97beff"][Math.floor(i/8)];
    color=color*2+bit;
    svg+=path("M"+x(tick)+" 58V27H"+x(tick+high)+"V58H"+x(tick+75),hue);
    svg+=text(x(tick+37.5),80,bit,hue,"middle",width<400?9:12);
  }
  ["Green","Red","Blue"].forEach((name,i)=>{svg+=text(x(i*600+300),13,name,muted,"middle");});
  el("pixel").innerHTML=svg+"</svg>";
  el("color").textContent="GRB 0x"+hex(color,6);
  el("elapsed").textContent="Adding 30 million clocks should take half a second. The median extra time over five trials was "+
      data.elapsed[0].toFixed(4)+" s on board A and "+data.elapsed[1].toFixed(4)+" s on board B. This is a coarse host timing check.";
}

function setup(data) {
  const {cases}=data;
  el("demo").hidden=false;
  el("loading").hidden=true;
  const items=Object.values(cases).filter(c=>c.status==="ok");
  const all=items.flatMap(c=>c.records.slice(1));
  const early=items.reduce((sum,c)=>sum+c.records.slice(1).filter(([s])=>s<=c.tick).length,0);
  el("evidence").textContent="Yes, in all "+items.length+" tests on each board. We recovered all "+all.length+
      " input changes in order, including the "+early+" already sampled when the chip reported its decisions. Each timestamp matched the input within two clocks (40 ns). The two boards returned identical records.";
  el("unknown").textContent="After "+us(cases.silence.tick)+" without a signal, the chip returned “unknown” and sent no message.";
  el("limit").textContent="This program stops after 384 changes in a 512-record ring. An overload run tripped that guard at "+
      us(cases.limit.tick)+". A stopped capture is marked incomplete.";
  const slider=el("clock-position");
  let selected, item, animation, begin, base;
  function pause() {
    cancelAnimationFrame(animation);
    animation=null;
    el("play").textContent="Play";
  }
  function position(tick) {
    slider.value=tick;
    el("stamp").textContent=us(tick);
    const changes=item.records.slice(1);
    const seen=changes.filter(([sample])=>sample<=tick).length;
    const sent=changes.filter(([,,output])=>output<=tick).length;
    el("seen").textContent=seen;
    el("sent").textContent=sent;
    el("pending").textContent=seen-sent;
    el("verdict").textContent=tick<item.tick ? "Listening…" : keyNames[selected]+"  ·  0x"+hex(item.answer)+" at "+us(item.tick);
    el("title").textContent="Clock "+stamp(tick);
    const next=changes[sent];
    el("phase").textContent=tick<item.tick ? "Recording the start" :
      sent===changes.length ? "All edges returned" : sent<seen ? "Reading buffered edges" : "Caught up";
    el("head").textContent=sent<seen ?
      "Edge "+(sent+1)+" was sampled at "+us(next[0])+". Its readout completes at "+us(next[2])+"." :
      sent ? "The last record left the chip at "+us(changes[sent-1][2])+"." : "Waiting for the first change.";
    const ready=tick>=item.cycles;
    const [title,note]=ready?describe(selected,item.payload):[
      tick<item.tick?"Listening":"Reading the ring",
      sent+" of "+changes.length+" changes returned. The decoder checks the complete frame at the end."
    ];
    el("result").textContent=title;
    el("meaning").textContent=note;
    plot(item,tick);
  }
  function seek(tick) {pause();position(tick);}
  function choose(id) {
    selected=id;
    item=cases[id];
    slider.max=item.cycles;
    document.querySelectorAll(".choices button").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.id===id)));
    el("branches").replaceChildren(...rules[id].map(rule=>{
      const entry=document.createElement("li");entry.textContent=rule;return entry;
    }));
    const changes=item.records.slice(1), prefix=changes.filter(([sample])=>sample<=item.tick);
    el("prefix").textContent=prefix.length+" of "+changes.length+" changes were already in the recording. The first arrived "+us(item.tick-prefix[0][0])+" before the decision.";
    el("buffer").hidden=true;
    el("backlog").textContent="Show buffered edges";
    el("backlog").setAttribute("aria-expanded","false");
    document.querySelector("#buffer tbody").replaceChildren(...prefix.map(([sample,levels,output],i)=>{
      const row=document.createElement("tr");
      for(const cell of [i+1,stamp(sample),(levels>>4).toString(2).padStart(4,"0"),stamp(output)]){
        const td=document.createElement("td");td.textContent=cell;row.append(td);
      }
      return row;
    }));
    seek(item.cycles);
  }
  function frame(now) {
    const ratio=Math.min(1,base+(now-begin)/8500);
    position(Math.round(ratio*item.cycles));
    if (ratio<1) animation=requestAnimationFrame(frame);
    else pause();
  }
  el("play").onclick=()=>{
    if(animation) { pause();return; }
    base=slider.valueAsNumber===item.cycles?0:slider.valueAsNumber/item.cycles;
    begin=performance.now();
    el("play").textContent="Pause";
    animation=requestAnimationFrame(frame);
  };
  el("decision").onclick=()=>seek(item.tick);
  el("end").onclick=()=>seek(item.cycles);
  slider.oninput=()=>seek(slider.valueAsNumber);
  el("backlog").onclick=()=>{
    el("buffer").hidden=!el("buffer").hidden;
    el("backlog").textContent=el("buffer").hidden?"Show buffered edges":"Hide buffered edges";
    el("backlog").setAttribute("aria-expanded",String(!el("buffer").hidden));
  };
  for (const button of document.querySelectorAll(".choices button")) {
    button.onclick=()=>{
      const id=button.dataset.id;
      history.replaceState(null,"","#"+id);
      choose(id);
    };
  }
  function navigate() {
    const id=location.hash.slice(1);
    choose(Object.hasOwn(keyNames,id)?id:"uart");
    if (id==="clock") el("clock").scrollIntoView();
  }
  pixel(data);
  navigate();
  window.addEventListener("hashchange",navigate);
  window.addEventListener("resize",()=>{plot(item,slider.valueAsNumber);pixel(data);});
}

async function startup(){
  const archive=el("archive").textContent.trim();
  if(archive) {el("home").hidden=false;el("home").href="../index.html";}
  const data=archive?JSON.parse(archive):await (await fetch(new URL("sample/recognition.json",document.baseURI))).json();
  setup(data);
}
startup().catch(err=>{
  el("demo").hidden=true;el("loading").hidden=false;
  el("loading").textContent="Could not open the recognition demo. "+err.message;
});
