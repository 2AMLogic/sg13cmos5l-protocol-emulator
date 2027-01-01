// Each frame is an optical calculation at the angle in tenths of a degree.
(() => {
  const byId = name => document.getElementById("art-" + name);
  const stage = byId("stage"), frame = byId("frame"), tilt = byId("tilt");
  const power = byId("power"), inspect = byId("inspect"), lens = byId("lens");
  const pair = byId("pair"), early = byId("early"), pictures = pair.querySelectorAll("img");
  const buttons = byId("controls").querySelectorAll("button[data-mode]");
  const layouts = byId("controls").querySelectorAll("button[data-layout]");
  const geometry = {
    s6: {label: "S.6", width: 86.4, height: 83.16, lens: 15, pixels: 924, folder: "die-art/s6/"},
    s5: {label: "S.5", width: 288, height: 264.6, lens: 50, pixels: 882, folder: "die-art/"},
  };
  let layout = geometry.s6;
  const modes = {
    owl: [byId("caption").textContent, frame.alt, byId("info").textContent],
    wordmark: ["Metal2 · Horizontal lines", "2AM in gold above LOGIC in cyan.",
      "Horizontal lines in Metal2 spell 2AM LOGIC. The camera sees them through the gaps in the owl above."],
    bright: ["Both layers · Overhead", "The two sets of crossed metal lines under overhead illumination.",
      "With the light directly overhead, the camera sees a fine grid. The thickness of the films over the metal affects the tint."],
  };
  let mode = "owl", pending;
  const path = (name, degrees) => layout.folder + name + "-" + Math.round(degrees * 10) + ".webp";

  function update() {
    const bright = mode === "bright";
    const [caption, description, explanation] = modes[mode];
    const compact = layout === geometry.s6;
    const covered = !compact && power.checked;
    stage.classList.toggle("compact", compact);
    power.closest("label").hidden = compact;
    frame.height = layout.pixels;
    stage.querySelector(".art-scale").textContent = layout.lens + " µm";
    byId("extent").textContent = layout.width + " × " + layout.height + " µm";
    for (const button of layouts) {
      button.setAttribute("aria-pressed", String(geometry[button.dataset.layout] === layout));
    }
    const url = bright
      ? layout.folder + "bright" + (covered ? "-covered" : "") + ".webp"
      : path(mode, tilt.value);
    if (frame.getAttribute("src") !== url) frame.src = url;
    frame.alt = description + (covered ? " Twelve power straps cross the image." : "");
    byId("caption").textContent = caption;
    byId("info").textContent = explanation;
    byId("route").hidden = !covered;
    byId("key").querySelector("span").hidden = !covered;
    byId("rails").hidden = bright || !covered;
    lens.classList.toggle("covered", covered);
    stage.classList.toggle("bright", bright);
    stage.classList.toggle("wordmark", mode === "wordmark");
    tilt.disabled = bright;
    byId("degrees").value = bright ? "0°" : Number(tilt.value).toFixed(1) + "°";
    tilt.setAttribute("aria-valuetext", byId("degrees").value);
    for (const button of buttons) {
      button.setAttribute("aria-pressed", String(button.dataset.mode === mode));
    }
  }

  // The lens spans 15 µm or 50 µm. Align its centre with the corresponding point
  // on both layout maps, including when the circle clips the edge.
  function move(x, y) {
    const clamp = v => Math.max(0, Math.min(1, v));
    x = clamp(x);
    y = clamp(y);
    lens.style.left = x * 100 + "%";
    lens.style.top = y * 100 + "%";
    const offset = (fraction, size) =>
      (fraction * size - layout.lens / 2) / (size - layout.lens) * 100 + "%";
    lens.style.backgroundPosition = offset(x, layout.width) + " " + offset(y, layout.height);
  }

  function toggleLens(on) {
    inspect.setAttribute("aria-pressed", String(on));
    inspect.textContent = on ? "Close lens" : "Inspect metal";
    lens.hidden = byId("key").hidden = !on;
    stage.classList.toggle("inspecting", on);
    if (on) {
      move(.39, .51);
      stage.tabIndex = 0;
      stage.setAttribute("role", "group");
      stage.setAttribute("aria-label", "Metal layout lens. Move with the arrow keys or press Escape to close.");
      stage.focus({preventScroll: true});
      stage.scrollIntoView({block: "nearest"});
    } else {
      for (const attr of ["tabindex", "role", "aria-label"]) stage.removeAttribute(attr);
    }
  }

  function point(event) {
    if (lens.hidden) return;
    const box = stage.getBoundingClientRect();
    move((event.clientX - box.left) / box.width, (event.clientY - box.top) / box.height);
  }
  stage.addEventListener("pointermove", point);
  stage.addEventListener("pointerdown", point);
  stage.addEventListener("keydown", event => {
    if (lens.hidden) return;
    if (event.key === "Escape") {
      toggleLens(false);
      inspect.focus();
      return;
    }
    const delta = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]}[event.key];
    if (!delta) return;
    event.preventDefault();
    move((parseFloat(lens.style.left) + delta[0] * 3) / 100,
         (parseFloat(lens.style.top) + delta[1] * 3) / 100);
  });

  function compare() {
    // The earlier study has a single reference frame at the design tilt.
    const degrees = early.checked || mode === "bright" ? 13.5 : Number(tilt.value);
    for (const picture of pictures) picture.height = early.checked ? 882 : layout.pixels;
    pictures[0].src = early.checked ? "die-art/owl-135.webp" : path("owl", degrees);
    pictures[1].src = early.checked ? "die-art/trace-study.png" : path("wordmark", degrees);
    pictures[1].alt = early.checked ? "2AM LOGIC above the UART, SPI, I²C and USB traces." : modes.wordmark[1];
    byId("second").textContent = early.checked ? "Earlier sketch · 90°" : "Wordmark · 90°";
    byId("early-note").hidden = !early.checked;
    byId("pair-info").textContent = (early.checked ? "Early study" : layout.label) +
      " · Optical simulation · " + degrees.toFixed(1) + "° tilt · Power straps hidden";
  }

  for (const button of layouts) button.addEventListener("click", () => {
    layout = geometry[button.dataset.layout];
    power.checked = false;
    toggleLens(false);
    update();
  });
  for (const button of buttons) button.addEventListener("click", () => {
    mode = button.dataset.mode;
    update();
  });
  tilt.addEventListener("input", () => {
    cancelAnimationFrame(pending);
    pending = requestAnimationFrame(update);
  });
  power.addEventListener("change", update);
  inspect.addEventListener("click", () => toggleLens(lens.hidden));
  byId("compare").addEventListener("click", () => {
    early.checked = false;
    compare();
    pair.showModal();
    pair.scrollTop = 0;
  });
  early.addEventListener("change", compare);
  byId("reset").addEventListener("click", () => {
    mode = "owl";
    layout = geometry.s6;
    tilt.value = "13.5";
    power.checked = false;
    toggleLens(false);
    update();
  });
  byId("controls").hidden = false;
  update();
})();
