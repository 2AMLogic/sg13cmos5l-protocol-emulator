/* SPDX-License-Identifier: Apache-2.0 */
(() => {
  "use strict";

  const width = 8, maxGroups = 32;

  function draw(random = Math.random) {
    // Seven extra bits let every proposed offset see the same number of
    // complete groups. Partial groups at either end can stay fair.
    const start = Math.floor(width * random());
    const fair = Array.from({length: width * maxGroups + width - 1}, () => Math.floor(2 * random()));
    const parity = fair.slice();
    for (let i = start; i + width <= parity.length; i += width) {
      parity[i + 7] = parity.slice(i, i + 7).reduce((a, b) => a ^ b, 0);
    }
    return {fair, parity};
  }

  function scan(bits, count) {
    if (!Number.isInteger(count) || count < 3 || count > maxGroups ||
        bits.length < count * width + width - 1) {
      throw new RangeError("Need 3–32 complete groups at every offset");
    }
    const rows = Array.from({length: width}, (_, offset) => {
      const ones = Array.from({length: count}, (_, group) => {
        const start = group * width + offset;
        return bits.slice(start, start + width).reduce((a, b) => a + b, 0);
      });
      return {offset, ones, even: ones.filter(n => n % 2 === 0).length};
    });
    const offsets = rows.filter(row => row.even === count).map(row => row.offset);
    // Union bound for eight possibly dependent tests on one fair stream.
    return {rows, offsets, bound: width * 2 ** -count};
  }

  function verdict(offsets) {
    if (!offsets.length) return "No offset fits";
    if (offsets.length === 1) return "Offset " + offsets[0] + " fits";
    return "Offsets " + offsets.slice(0, -1).join(", ") + " and " + offsets.at(-1) + " fit";
  }

  function mount(root) {
    root.setAttribute("aria-labelledby", "parity-title");
    root.innerHTML = `
      <p class="parity-kicker">Browser experiment</p>
      <h2 id="parity-title">Where does the next group start?</h2>
      <p class="parity-intro">Take seven independent fair bits. Choose the eighth so the group has an even number of ones. Every bit still has a 50–50 chance of being a one. Can we find the pattern if we start reading in the middle?</p>
      <div class="parity-lab">
        <div class="parity-panel">
          <div class="parity-controls" role="group" aria-label="Bit source">
            <button type="button" id="parity-on">Even parity</button>
            <button type="button" id="parity-off">Fair bits</button>
          </div>
          <div class="parity-range">
            <label for="parity-size">Groups per offset <output for="parity-size" id="parity-n"></output></label>
            <input type="range" min="3" max="${maxGroups}" value="16" id="parity-size">
          </div>
          <div class="parity-sample">
            <button type="button" id="parity-draw">New draw</button>
            <span id="parity-total"></span>
          </div>
          <p class="parity-tip">Row 3 skips three bits, then checks groups of eight. Select a row to inspect it. Try three groups and add more to the same draw.</p>
          <div class="parity-result" role="status" aria-atomic="true">
            <strong id="parity-verdict"></strong>
            <p id="parity-chance"></p>
          </div>
        </div>
        <div class="parity-scope">
          <div class="parity-key">
            <span>Offset</span>
            <span class="parity-legend"><span>Even</span><span>Odd</span></span>
            <span>Score</span>
          </div>
          <div id="parity-matrix" role="group" aria-label="Select an offset to inspect">
            ${Array.from({length: width}, () => '<button type="button" class="parity-row"></button>').join("")}
          </div>
          <div class="parity-inspect">
            <span id="parity-position"></span>
            <div>
              <button type="button" id="parity-prev" aria-label="Previous group">←</button>
              <button type="button" id="parity-next" aria-label="Next group">→</button>
            </div>
          </div>
          <div class="parity-readout" aria-live="polite" aria-atomic="true">
            <span id="parity-bits"></span><span id="parity-sum"></span>
          </div>
        </div>
      </div>
      <details>
        <summary>How often could fair bits pass?</summary>
        <p>In one group of eight independent fair bits, exactly one choice of the last bit gives even parity. At a fixed offset the groups don’t overlap, so the chance that all <i>N</i> groups pass is 2<sup>−N</sup>. Trying eight offsets gives an upper bound of 8 × 2<sup>−N</sup>. The rows overlap, so their results can be related.</p>
        <p>This bound applies to a single draw with the group count chosen in advance. A match alone cannot establish the source. Each new draw picks a hidden offset from 0 to 7. Switching to fair bits restores the original draw. Only the eighth bits of aligned groups can change.</p>
      </details>`;

    const get = id => root.querySelector("#parity-" + id);
    const buttons = Array.from(root.querySelectorAll(".parity-row"));
    const size = get("size");
    let sample = draw(), source = "parity", offset = 0, group = 0, report;

    function inspect() {
      const row = report.rows[offset], n = row.ones[group], start = offset + group * width;
      const bits = sample[source].slice(start, start + width);
      buttons.forEach((button, i) => {
        button.setAttribute("aria-pressed", String(i === offset));
        button.querySelectorAll("i").forEach((cell, j) => cell.classList.toggle("current", i === offset && j === group));
      });
      get("position").textContent = "Offset " + offset + " · Group " + (group + 1);
      get("bits").innerHTML = bits.map(bit => "<b>" + bit + "</b>").join(" ");
      get("sum").textContent = n + (n === 1 ? " one" : " ones") + " · " + (n % 2 ? "odd" : "even");
      get("sum").classList.toggle("odd", n % 2 === 1);
      get("prev").disabled = group === 0;
      get("next").disabled = group === row.ones.length - 1;
    }

    function select(i) {
      offset = i;
      // Jump to an actual counterexample when this alignment fails.
      group = Math.max(0, report.rows[i].ones.findIndex(n => n % 2));
      inspect();
    }

    function update() {
      const count = Number(size.value), bits = sample[source].slice(0, width * count + width - 1);
      report = scan(bits, count);
      get("on").setAttribute("aria-pressed", String(source === "parity"));
      get("off").setAttribute("aria-pressed", String(source === "fair"));
      get("n").textContent = count;
      get("total").textContent = bits.reduce((a, b) => a + b, 0) + " ones in " + bits.length + " bits";
      get("verdict").textContent = verdict(report.offsets);
      const odds = report.bound === 1 ? "100% (no useful limit yet)" :
        "1 in " + (1 / report.bound).toLocaleString("en-US");
      get("chance").textContent = "For one draw of independent fair bits, the chance that any row is all even is at most " + odds + ".";
      report.rows.forEach(({offset, ones, even}, i) => {
        const button = buttons[i];
        button.classList.toggle("perfect", even === count);
        button.setAttribute("aria-label", "Offset " + offset + ", " + even + " of " + count + " groups even");
        button.innerHTML = `<span>${offset}</span><span class="parity-cells">${ones.map(n =>
          n % 2 ? '<i class="odd"></i>' : "<i></i>").join("")}</span><span>${even}/${count}</span>`;
      });
      select(report.offsets[0] ?? 0);
    }

    get("on").onclick = () => { source = "parity"; update(); };
    get("off").onclick = () => { source = "fair"; update(); };
    get("draw").onclick = () => { sample = draw(); update(); };
    get("prev").onclick = () => { group--; inspect(); };
    get("next").onclick = () => { group++; inspect(); };
    size.oninput = update;
    buttons.forEach((button, i) => { button.onclick = () => select(i); });
    update();
  }

  if (typeof module !== "undefined") module.exports = {draw, scan, verdict};
  if (typeof document !== "undefined") {
    const root = document.getElementById("noise");
    if (root) mount(root);
  }
})();
