/* SPDX-License-Identifier: Apache-2.0 */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const archive = $("archive").textContent.trim();
  if (!archive) return;
  const data = JSON.parse(archive);
  const num = (x) => x.toLocaleString("en-US");
  const hex = (x) => "0x" + x.toString(16).padStart(2, "0").toUpperCase();
  const node = (tag, text) => {
    const el = document.createElement(tag);
    el.textContent = text;
    return el;
  };
  function save(a, name, text) {
    a.download = name;
    a.href = "data:text/plain;charset=utf-8," + encodeURIComponent(text);
  }
  function firmware(id, label) {
    const a = node("a", label);
    save(a, id + ".hex", data.images[id]);
    return a;
  }
  function choices(root, select) {
    const buttons = Array.from(root.querySelectorAll("button"));
    function choose(index) {
      buttons.forEach((b, i) => b.setAttribute("aria-pressed", String(i === index)));
      select(index);
    }
    buttons.forEach((b, i) => b.addEventListener("click", () => choose(i)));
    choose(0);
  }
  function duration(t) {
    return t >= 50000 ? num(t / 50000) + " ms" : num(t / 50) + " µs";
  }
  function draw(row, step) {
    // Use the total span to keep the scope scale fixed. Only draw the prefix.
    const width = Math.max(200, $("plot").clientWidth || 600);
    const height = Math.max(26, Math.min(64, Math.floor(230 / row.n)));
    const extent = Math.max(1, row.events.at(-1)[0]);
    const x = (t) => 32 + ((width - 36) * t) / extent;
    const end = row.events[step.count][0];
    const at = step.count === row.events.length - 1 ? width - 4 : x(end);
    const h = row.n * height;
    let svg = `<svg viewBox="0 0 ${width} ${h}" role="img" aria-label="${row.n} digital wires through clock ${end}">`;
    for (let i = 0; i <= 8; ++i) {
      const px = x((extent * i) / 8);
      svg += `<path stroke="#2b4352" d="M${px} 0V${h}"/>`;
    }
    for (let wire = 0; wire < row.n; ++wire) {
      const y = (v) => height * (wire + ((v >> wire) & 1 ? 0.22 : 0.78));
      let d = "M32 " + y(row.events[0][1]);
      for (let i = 1; i <= step.count; ++i) {
        const [t, v] = row.events[i];
        if ((row.events[i - 1][1] ^ v) & (1 << wire)) d += `H${x(t).toFixed(2)}V${y(v)}`;
      }
      svg += `<text x="0" y="${(wire + 0.5) * height + 4}" fill="#bed1da">W${wire}</text>
        <path d="${d}H${at}" stroke="${["#67e6c6", "#86c6ff", "#ffbe74", "#f49cad"][wire % 4]}" stroke-width="1.6" fill="none"/>`;
    }
    $("plot").innerHTML = svg + `<path d="M${at} 0V${h}" stroke="#ffbe74" stroke-dasharray="4 3"/></svg>`;
  }

  const rows = new Map(data.rows.map((r) => [r.key, r]));
  let row = rows.get("ascii110");
  function show() {
    const i = +$("cursor").value;
    const step = row.steps[i - 1],
      { timing: t, count, answers } = step;
    const [tick, mask] = row.events[count];
    $("less").disabled = i === 1;
    $("more").disabled = i === 8;
    $("step").textContent = i + " / 8";
    $("wires").textContent = row.n + (row.n === 1 ? " wire" : " wires");
    $("elapsed").textContent = num(tick) + " ticks · " + duration(tick);
    $("read-count").textContent = num(count) + " of " + num(row.events.length - 1) + " changes";
    $("last-state").textContent = "Levels  " + mask.toString(2).padStart(row.n, "0");
    $("timing").textContent = t.result;
    $("gap").textContent =
      "tested" in t
        ? `${num(t.hits)} of ${num(t.tested)} later intervals match ${t.widths.length} learned gap${t.widths.length === 1 ? "" : "s"}.`
        : t.count < 24
          ? `Only ${t.count} intervals. The test needs at least 24.`
          : "Typical gaps are shorter than eight clocks. Too little timing resolution.";
    $("answer").replaceChildren();
    for (const [id, evidence] of Object.entries(answers)) {
      $("answer").append(node("h3", data.names[id]), node("p", evidence));
    }
    if (!Object.keys(answers).length) {
      $("answer").append(
        node("h3", "Unidentified"),
        node(
          "p",
          i === 8 ? "No profile fits the complete observation." : "No profile fits yet. Reveal more changes.",
        ),
      );
    }
    save($("signal"), "signal.json", JSON.stringify({ n: row.n, events: row.events.slice(0, count + 1) }) + "\n");
    draw(row, step);
  }
  function normalize(s) {
    return s
      .toLowerCase()
      .normalize("NFKD")
      .replace(/[^a-z0-9]/g, "");
  }
  const groups = [...new Set(data.rows.map((r) => r.group))];
  const category = $("category");
  for (const g of ["", ...groups]) {
    const size = data.rows.filter((r) => !g || r.group === g).length;
    category.add(new Option((g || "All inputs") + " · " + size, g));
  }
  function list() {
    const phrase = normalize($("filter").value);
    const options = data.rows.filter(
      (r) =>
        (!category.value || r.group === category.value) &&
        normalize([r.name, r.key, r.mode, ...Object.keys(r.steps.at(-1).answers)].join(" ")).includes(phrase),
    );
    $("matches").textContent = options.length
      ? options.length + " of " + rows.size + " inputs"
      : "No matches. Try another name.";
    const box = $("list");
    box.replaceChildren();
    for (const r of options) {
      const a = node("a", r.name);
      a.href = "#" + r.key;
      if (row === r) a.setAttribute("aria-current", "true");
      a.append(node("small", r.group));
      box.append(a);
    }
    const current = box.querySelector("[aria-current]");
    if (current) {
      if (box.scrollWidth > box.clientWidth) box.scrollLeft = current.offsetLeft;
      else box.scrollTop = current.offsetTop - box.clientHeight / 3;
    }
    return options;
  }
  function pick(r, scroll = false) {
    row = r;
    $("name").textContent = r.name;
    $("rate").textContent = r.mode === "native" ? "Native transmitter" : "3 clocks per sample";
    $("meta").textContent = r.group + " · Two matching recordings · " + num(r.events.length - 1) + " changes";
    $("share").href = "#" + r.key;
    const image = r.mode === "native" ? r.key.split(".")[0] : "sampler";
    $("hex").textContent = r.mode === "native" ? "Transmitter .hex" : "Sampler .hex";
    save($("hex"), image + ".hex", data.images[image]);
    $("cursor").value = 8;
    list();
    show();
    if (scroll) $("scanner").scrollIntoView();
  }
  function filter() {
    const options = list();
    if (options.length && !options.includes(row)) {
      pick(options[0]);
      history.replaceState(null, "", "#" + row.key);
    }
  }
  $("filter").oninput = filter;
  category.onchange = filter;
  $("cursor").oninput = show;
  $("less").onclick = () => {
    $("cursor").stepDown();
    show();
  };
  $("more").onclick = () => {
    $("cursor").stepUp();
    show();
  };
  function follow() {
    const target = rows.get(location.hash.slice(1));
    if (target) {
      if (!$("list").querySelector(`a[href="#${target.key}"]`)) {
        $("filter").value = "";
        category.value = "";
      }
      pick(target, true);
    }
  }
  window.addEventListener("hashchange", follow);
  window.addEventListener("resize", () => draw(row, row.steps[+$("cursor").value - 1]));
  const profiles = new Set(data.rows.flatMap((r) => Object.keys(r.steps.at(-1).answers)));
  const unknown = data.rows.filter((r) => !Object.keys(r.steps.at(-1).answers).length).length;
  $("method").textContent =
    `The first 170 inputs span ${num(data.sampled.changes)} changes on ${data.sampled.pages} pages per board. Five more sampler inputs and eleven native signals bring the total to ${rows.size} cases. Full observations yield ${profiles.size} distinct profiles, including shared families and timing patterns. ${unknown} controls stay unidentified.`;

  function chip(title, id, text, tests) {
    const panel = node("div", "");
    const buttons = node("div", "");
    buttons.className = "choices";
    const readout = node("div", "");
    readout.className = "return";
    const links = node("div", "");
    links.className = "files";
    links.append(firmware(id, "Classifier .hex"));
    if (id === "audio_id") links.append(firmware("i2s_rx", "I²S receiver .hex"));
    for (const [, name] of tests) buttons.append(node("button", name));
    const words = data.chip[tests[0][0]].words;
    panel.append(
      node("div", words + " program words"),
      node("h3", title),
      node("p", text),
      buttons,
      readout,
      links,
    );
    panel.firstChild.className = "legend";
    choices(buttons, (i) => {
      const [key, , label] = tests[i],
        result = data.chip[key];
      const trace = node("a", "Inspect input →");
      trace.href = "#" + key;
      if (!result.outputs.length) {
        readout.replaceChildren(node("strong", "No decision"), node("p", label));
        links.querySelector("a[href^='#']")?.remove();
      } else {
        const resultText = `Outputs ${result.outputs.map(hex).join(" → ")} · Last change at clock ${num(result.tick)}`;
        readout.replaceChildren(node("strong", label), node("p", resultText));
        links.querySelector("a[href^='#']")?.remove();
        links.append(trace);
      }
    });
    $("chips").append(panel);
  }
  chip(
    "Serial audio",
    "audio_id",
    "A 3.125 MHz bit clock and eight slots give the detector a chance to find the first data bit and the last active position. A separate I²S receiver recovered seven stereo frames.",
    [
      ["i2s16", "16 bit", "I²S · 16 active bits"],
      ["i2s24", "24 bit", "I²S · 24 active bits"],
      ["left16", "Left aligned", "Left-justified · 16 active bits"],
      ["zero", "Zeros", "Silent data gives away neither the width nor the alignment."],
    ],
  );
  chip(
    "Teleprinter",
    "tty_id",
    "The receiver times the first low interval and checks the data and stop cells. It sends a format tag and the first character code. The five-bit cases need another start to establish spacing.",
    [
      ["ascii110", "110 baud", "ASCII · 7E2 · first character ‘2’"],
      ["ita2", "45.45 baud", "ITA2 · code 3"],
      ["rtty", "100 baud", "Five-bit RTTY · code 19"],
      ["idle", "Idle", "The line stays at mark. There is no start bit."],
    ],
  );
  const sensor = node(
    "p",
    "The SENT receiver also recovered six data nibbles and a CRC from the measured transmitter. ",
  );
  sensor.append(firmware("sent_rx", "SENT receiver .hex"));
  $("firmware").insertBefore(sensor, $("firmware").querySelector(".note"));

  const media = [
    [
      "image",
      "Owl",
      "The picture is reconstructed in your browser from the bytes that came back over the bridge. The file header gives the host the format and dimensions.",
      "image/jpeg",
      "owl.jpg",
    ],
    [
      "text",
      "Text",
      "The characters fit ASCII. The last two bytes move the print head to the left margin and advance the paper.",
      "text/plain",
      "message.txt",
    ],
    [
      "samples",
      "Binary",
      "We sent 588 pairs of signed counters, the size of a CD audio sector. The wire trace can’t tell us those bytes are supposed to be stereo samples.",
      "application/octet-stream",
      "counters.bin",
    ],
  ];
  for (const [, label] of media) $("payload-pick").append(node("button", label));
  choices($("payload-pick"), (i) => {
    const [key, , description, mime, file] = media[i],
      item = data.payloads[key];
    const bytes = atob(item.data),
      url = "data:" + mime + ";base64," + item.data;
    $("raw").download = file;
    $("raw").href = url;
    $("format").textContent = item.format;
    $("format-text").textContent = description;
    $("bytes").textContent =
      `${num(item.bytes)} bytes · ${item.packets} transfer${item.packets === 1 ? "" : "s"} · SPI mode 0 · 500 kHz`;
    $("snippet").textContent = [...bytes.slice(0, 12)].map((c) => hex(c.charCodeAt(0)).slice(2)).join(" ");
    if (key === "image") {
      const img = new Image();
      img.alt = "Owl recovered by the SPI monitor";
      img.src = url;
      $("picture").replaceChildren(img);
    } else if (key === "text") {
      $("picture").replaceChildren(node("code", bytes.replace("\r\n", " ↵")));
    } else {
      // Show the first and last sample of the two signed big-endian ramps.
      const view = new DataView(Uint8Array.from(bytes, (c) => c.charCodeAt(0)).buffer);
      const pair = (j) => [view.getInt16(4 * j), view.getInt16(4 * j + 2)].join("   ");
      $("picture").replaceChildren(node("pre", [pair(0), pair(1), "   ⋮", pair(586), pair(587)].join("\n")));
    }
  });
  function character(mask) {
    if (!mask) return " ";
    const digit = Math.floor(Math.log2(mask)) - 2;
    const zone = mask & 7;
    return zone ? String.fromCharCode({ 1: 64, 2: 73, 4: 81 }[zone] + digit) : String(digit);
  }
  function card(weave) {
    const text = data.columns.slice(0, 9).map(character).join("");
    let s = `<svg viewBox="0 0 476 295" role="img" aria-label="${weave ? "Binary weave" : "Hollerith text " + text}">`;
    for (let y = 0; y < 12; ++y) {
      const line = [12, 11, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9][y];
      s += `<text x="12" y="${22 + 20 * y}">${line}</text>`;
      data.columns.forEach((v, x) => {
        const set = (v >> y) & 1,
          px = 33 + x * 20 + (x >= 9 ? 10 : 0),
          py = 10 + y * 20;
        const fill = weave ? (set ? "#f3bf7a" : "#256966") : set ? "#102c3b" : "#e3d5b5";
        const w = weave ? (set ? 13 : 19) : set ? 10 : 5,
          h = weave ? (set ? 19 : 13) : set ? 15 : 5;
        s += `<rect rx="1.5" x="${px + 10 - w / 2}" y="${py + 10 - h / 2}" width="${w}" height="${h}" fill="${fill}"/>`;
      });
    }
    if (!weave)
      [...text].forEach((c, x) => {
        s += `<text x="${43 + 20 * x}" y="275">${c}</text>`;
      });
    $("card").classList.toggle("woven", Boolean(weave));
    $("card").innerHTML = s + "</svg>";
    $("card-readout").textContent = weave
      ? "Each bit chooses which thread goes on top."
      : "The first nine columns spell “" + text + "”.";
  }
  choices($("card-mode"), card);

  const stats = data.stats;
  const sum = (record) => Object.values(record).reduce((a, b) => a + b, 0);
  const tests = sum(stats.clean);
  $("trials").textContent =
    `Seed ${stats.seed}. The host generates ${stats.repeats} examples of each of ${tests / stats.repeats} profiles and applies channel impairments to the same messages. Those can include shuffled wires, timing jitter, clipped starts and glitches. In a separate control it generates ${num(stats.noise)} traces with random level changes at irregular times.`;
  choices($("metric"), (timing) => {
    const labels = timing
      ? ["Structured", "Inconclusive", "Noise-like"]
      : ["Correct", "No single answer", "Other answer"];
    const hitCount = sum(stats.hits);
    const tests = ["Clean traffic", "Impaired traffic", "Random changes"];
    $("scores").replaceChildren();
    ["clean", "stress", "random"].forEach((key, i) => {
      const trial = stats[key];
      const values = timing
        ? labels.map((l) => stats.timing[key][l] || 0)
        : i === 2
          ? [0, stats.noise - hitCount, hitCount]
          : [trial.match, (trial.unknown || 0) + (trial.ambiguous || 0), trial.wrong || 0];
      const item = node("div", "");
      const bar = node("div", "");
      bar.className = "bar";
      item.append(node("h3", tests[i]), bar);
      values.forEach((v, k) => {
        const segment = node("span", "");
        segment.style.width = (v * 100) / sum(values) + "%";
        bar.append(segment);
        const line = node("div", i === 2 && !timing ? ["", "No match", "False match"][k] : labels[k]);
        line.append(node("b", num(v)));
        if (timing || i !== 2 || k !== 0) item.append(line);
      });
      $("scores").append(item);
    });
    const errors = stats.mistakes.map(
      ([kind, label, , guesses]) =>
        `${kind === "clean" ? "clean" : "impaired"} ${data.names[label]} → ${guesses.map((k) => data.names[k]).join(" / ")}`,
    );
    $("explanation").textContent = timing
      ? "A trace can contain clear structure even when we can’t name its source. A low score can also mean the timing model missed a rule."
      : `The ${hitCount} random matches were generic pulse streams. The unexpected labels were ${errors.join(", ")}. A partial family label counts as a miss here.`;
  });

  $("missing").hidden = true;
  for (const section of document.querySelectorAll("main > section[hidden]")) section.hidden = false;
  window.drawRhythm($("rhythm"), data.pulses, data.images);
  pick(row);
  follow();
})();
