import * as THREE from "../vendor/three/three.module.min.js";
import { edgesBetween, levelAt } from "./timeline.js";

export const WIRE_WINDOW_NS = 40000;
export const COLORS = {
  paper: 0xf4efe4,
  grid: 0xd8d0bf,
  slate: 0x334155,
  slateDark: 0x1f2937,
  metal1: 0x285999,
  metal2: 0x1f7a49,
  metal3: 0x6b3fa0,
  metal4: 0xb45309,
  gatpoly: 0x64748b,
  sram: 0xc45c44,
  nwell: 0xd6b8d8,
  activ: 0xf3e6be,
  reject: 0xc0262d,
};
export const ENGINE_ROLES = ["supervisor", "classifier", "protocol", "spare"];
const ENGINE_COLORS = [COLORS.metal1, COLORS.metal3, COLORS.metal4, COLORS.metal2];
const LAYOUT = {
  boardX: 5.9,
  boardW: 4.8,
  boardD: 3.6,
  boardH: 0.5,
  dieW: 3.8,
  dieD: 2.8,
  wireHalf: 3.5,
  laneGap: 0.4,
  laneY: 0.3,
  waveH: 0.32,
  engine: 0.8,
  engineZ: -0.6,
  memoryZ: 0.62,
};
const CAMERA_BY_STATE = {
  talking: { position: [0, 11, 14], target: [0, 0.5, 0] },
  rejecting: { position: [1.2, 4.2, 9.5], target: [1.8, 0.45, 0] },
  listening: { position: [5.9, 5.6, 6.6], target: [5.9, 0.9, 0] },
  loading: { position: [5.9, 4.4, 5.0], target: [5.9, 0.6, -0.1] },
};
const INITIAL_POINTS = 600;
const SCENE_WIDTH = 19;

function laneZ(dir, index) {
  return (dir === "a_to_b" ? -1 : 1) * LAYOUT.laneGap * (index + 1);
}

export class WaveStrip {
  constructor(color) {
    this.mesh = new THREE.Mesh(new THREE.BufferGeometry(), new THREE.MeshBasicMaterial({ color, side: THREE.DoubleSide }));
    this.mesh.frustumCulled = false;
    this.capacity = 0;
    this.grow(INITIAL_POINTS);
  }

  grow(capacity) {
    const positions = new Float32Array(capacity * 6);
    const indices = new Uint32Array((capacity - 1) * 6);
    for (let i = 0; i < capacity - 1; i++) {
      indices.set([2 * i, 2 * i + 1, 2 * i + 2, 2 * i + 1, 2 * i + 3, 2 * i + 2], i * 6);
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3).setUsage(THREE.DynamicDrawUsage));
    geometry.setIndex(new THREE.BufferAttribute(indices, 1));
    this.mesh.geometry.dispose();
    this.mesh.geometry = geometry;
    this.geometry = geometry;
    this.positions = positions;
    this.capacity = capacity;
  }

  // Every point is drawn: skipping points of a square wave would show levels the log does not have.
  set(points, halfWidth) {
    if (points.length > this.capacity) this.grow(Math.max(points.length, 2 * this.capacity));
    points.forEach(({ x, y, z }, i) => {
      this.positions.set([x, y + halfWidth, z, x, y - halfWidth, z], i * 6);
    });
    this.geometry.attributes.position.needsUpdate = true;
    this.geometry.setDrawRange(0, Math.max(0, (points.length - 1) * 6));
  }
}

function textTexture(value, background, foreground) {
  const canvas = document.createElement("canvas");
  canvas.width = 128;
  canvas.height = 96;
  const context = canvas.getContext("2d");
  context.fillStyle = background;
  context.beginPath();
  context.roundRect(8, 14, 112, 68, 14);
  context.fill();
  context.fillStyle = foreground;
  context.font = "bold 40px ui-monospace, Menlo, monospace";
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.fillText(value, 64, 49);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
}

export function createScene(canvas, timeline, { reducedMotion = false } = {}) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false });
  renderer.setPixelRatio(Math.max(1, Math.min(window.devicePixelRatio || 1, 2)));
  renderer.setClearColor(COLORS.paper, 1);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(40, 1, 0.1, 200);
  let fit = 1;
  const poseFor = (state) => {
    const goal = CAMERA_BY_STATE[state] ?? CAMERA_BY_STATE.talking;
    const target = new THREE.Vector3(...goal.target);
    return { target, position: target.clone().add(new THREE.Vector3(...goal.position).sub(target).multiplyScalar(fit)) };
  };
  const opening = poseFor("talking");
  camera.position.copy(opening.position);
  const target = opening.target.clone();
  scene.add(new THREE.HemisphereLight(0xffffff, 0x9aa3ad, 1.6));
  const sun = new THREE.DirectionalLight(0xffffff, 1.4);
  sun.position.set(4, 14, 9);
  scene.add(sun);
  const grid = new THREE.GridHelper(60, 60, COLORS.grid, COLORS.grid);
  grid.position.y = -LAYOUT.boardH - 0.02;
  scene.add(grid);

  const anchors = {};
  const anchor = (name, x, y, z) => {
    const object = new THREE.Object3D();
    object.position.set(x, y, z);
    scene.add(object);
    anchors[name] = object;
  return object;
  };
  const packageMaterial = new THREE.MeshStandardMaterial({ color: COLORS.slate, roughness: 0.75, metalness: 0.15 });
  const dieMaterial = new THREE.MeshStandardMaterial({ color: COLORS.nwell, roughness: 0.6 });
  const cellGeometry = new THREE.BoxGeometry(0.052, 0.06, 0.052);
  const memoryGeometry = new THREE.BoxGeometry(1.0, 0.08, 0.66);
  const boards = {};
  for (const [name, sign] of [["A", -1], ["B", 1]]) {
    const group = new THREE.Group();
    group.position.set(sign * LAYOUT.boardX, 0, 0);
    const body = new THREE.Mesh(new THREE.BoxGeometry(LAYOUT.boardW, LAYOUT.boardH, LAYOUT.boardD), packageMaterial);
    body.position.y = -LAYOUT.boardH / 2;
    group.add(body);
    const die = new THREE.Mesh(new THREE.BoxGeometry(LAYOUT.dieW, 0.08, LAYOUT.dieD), dieMaterial);
    die.position.y = 0.04;
    group.add(die);
    const engines = [];
    const memories = [];
    for (let index = 0; index < 4; index++) {
      const x = (index - 1.5) * 1.05;
      const material = new THREE.MeshStandardMaterial({ color: ENGINE_COLORS[index], roughness: 0.45, metalness: 0.3 });
      const engine = new THREE.Mesh(new THREE.BoxGeometry(LAYOUT.engine, 0.22, LAYOUT.engine), material);
      engine.name = `${name}-engine-${index}`;
      engine.position.set(x, 0.19, LAYOUT.engineZ);
      group.add(engine);
      engines.push(engine);
      const frame = new THREE.Mesh(memoryGeometry, new THREE.MeshStandardMaterial({ color: COLORS.slateDark, roughness: 0.9 }));
      frame.position.set(x, 0.1, LAYOUT.memoryZ);
      group.add(frame);
      const cells = new THREE.InstancedMesh(cellGeometry, new THREE.MeshBasicMaterial({ color: 0xffffff }), 256);
      const matrix = new THREE.Matrix4();
      const dark = new THREE.Color(COLORS.slateDark);
      const lit = new THREE.Color(ENGINE_COLORS[index]);
      for (let cell = 0; cell < 256; cell++) {
        matrix.setPosition(x + ((cell % 16) - 7.5) * 0.06, 0.17, LAYOUT.memoryZ + (Math.floor(cell / 16) - 7.5) * 0.078);
        cells.setMatrixAt(cell, matrix);
        cells.setColorAt(cell, index === 3 ? dark : lit);
      }
      cells.instanceColor.needsUpdate = true;
      group.add(cells);
      memories.push(cells);
      anchor(engine.name, sign * LAYOUT.boardX + x, 0.3, LAYOUT.engineZ);
    }
    scene.add(group);
    boards[name] = { group, engines, memories, sign };
    anchor(`board-${name}`, sign * LAYOUT.boardX, 0.2, -LAYOUT.dieD / 2 - 0.3);
  }
  anchor("state", LAYOUT.boardX, 1.75, 0);
  anchor("a-title", -LAYOUT.boardX, 1.3, 0);

  const wires = [];
  const lineGeometry = new THREE.BoxGeometry(2 * LAYOUT.wireHalf, 0.03, 0.03);
  for (const dir of ["a_to_b", "b_to_a"]) {
    timeline.lanes[dir].forEach((lane, index) => {
      const z = laneZ(dir, index);
      const used = lane.times.length > 0;
      const color = dir === "a_to_b" ? COLORS.metal1 : COLORS.metal4;
      const base = new THREE.Mesh(lineGeometry, new THREE.MeshBasicMaterial({ color: used ? color : COLORS.gatpoly, transparent: !used, opacity: used ? 1 : 0.5 }));
      base.position.set(0, LAYOUT.laneY, z);
      scene.add(base);
      const strip = new WaveStrip(color);
      strip.mesh.visible = used;
      scene.add(strip.mesh);
      wires.push({ dir, index, lane, strip, used, base });
      anchor(`lane-${dir}-${index}`, 0, LAYOUT.laneY + 0.05, z);
    });
  }
  const ground = new THREE.Mesh(new THREE.BoxGeometry(2 * LAYOUT.wireHalf, 0.1, 0.14), new THREE.MeshBasicMaterial({ color: COLORS.slate }));
  ground.position.set(0, LAYOUT.laneY - 0.08, 0);
  scene.add(ground);
  anchor("lane-ground", 0, LAYOUT.laneY - 0.1, 0);

  const tokenPool = [];
  const textureCache = new Map();
  const tokenTexture = (dir, value) => {
    const key = `${dir}:${value}`;
    if (!textureCache.has(key)) {
      const color = dir === "a_to_b" ? "#285999" : "#b45309";
      textureCache.set(key, textTexture(`0x${value.toString(16).padStart(2, "0").toUpperCase()}`, color, "#ffffff"));
    }
    return textureCache.get(key);
  };
  for (let i = 0; i < 12; i++) {
    const material = new THREE.SpriteMaterial({ map: tokenTexture("a_to_b", 0), transparent: true, depthTest: false });
    const sprite = new THREE.Sprite(material);
    sprite.scale.set(0.9, 0.68, 1);
    sprite.visible = false;
    scene.add(sprite);
    tokenPool.push(sprite);
  }

  const emblem = new THREE.Group();
  emblem.position.set(LAYOUT.boardX, 1.75, 0);
  const emblems = {};
  const rings = [];
  for (let i = 0; i < 3; i++) {
    const ring = new THREE.Mesh(new THREE.TorusGeometry(0.42 + i * 0.26, 0.05, 10, 48), new THREE.MeshBasicMaterial({ color: COLORS.metal2, transparent: true }));
    emblem.add(ring);
    rings.push(ring);
  }
  emblems.talking = rings;
  const cross = new THREE.Group();
  const barGeometry = new THREE.BoxGeometry(1.1, 0.14, 0.14);
  for (const angle of [Math.PI / 4, -Math.PI / 4]) {
    const bar = new THREE.Mesh(barGeometry, new THREE.MeshBasicMaterial({ color: COLORS.reject }));
    bar.rotation.z = angle;
    cross.add(bar);
  }
  const crossPlate = new THREE.Mesh(new THREE.CircleGeometry(0.9, 48), new THREE.MeshBasicMaterial({ color: 0xffffff }));
  crossPlate.position.z = -0.1;
  cross.add(crossPlate);
  emblem.add(cross);
  emblems.rejecting = [cross];
  const radar = new THREE.Group();
  radar.add(new THREE.Mesh(new THREE.RingGeometry(0.2, 0.3, 48), new THREE.MeshBasicMaterial({ color: COLORS.slate, side: THREE.DoubleSide })));
  radar.add(new THREE.Mesh(new THREE.RingGeometry(0.7, 0.78, 48), new THREE.MeshBasicMaterial({ color: COLORS.slate, side: THREE.DoubleSide })));
  const sweepShape = new THREE.Shape();
  sweepShape.moveTo(0, 0);
  sweepShape.arc(0, 0, 0.74, 0, Math.PI / 4);
  sweepShape.lineTo(0, 0);
  const sweep = new THREE.Mesh(new THREE.ShapeGeometry(sweepShape), new THREE.MeshBasicMaterial({ color: COLORS.metal3, side: THREE.DoubleSide }));
  radar.add(sweep);
  emblem.add(radar);
  emblems.listening = [radar];
  const loader = new THREE.Group();
  const frameMaterial = new THREE.MeshBasicMaterial({ color: COLORS.slate });
  for (const [x, y, w, h] of [[0, 0.9, 1.6, 0.12], [0, -0.9, 1.6, 0.12], [-0.8, 0, 0.12, 1.9], [0.8, 0, 0.12, 1.9]]) {
    const bar = new THREE.Mesh(new THREE.BoxGeometry(w, h, 0.1), frameMaterial);
    bar.position.set(x, y, 0);
    loader.add(bar);
  }
  const fill = new THREE.Mesh(new THREE.PlaneGeometry(1.5, 1.7), new THREE.MeshBasicMaterial({ color: COLORS.metal4 }));
  loader.add(fill);
  const words = [];
  for (let i = 0; i < 6; i++) {
    const word = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.12, 0.2), new THREE.MeshBasicMaterial({ color: COLORS.metal4 }));
    words.push(word);
    scene.add(word);
  }
  emblem.add(loader);
  emblems.loading = [loader, ...words];
  for (const group of Object.values(emblems)) group.forEach((object) => { object.visible = false; });
  emblem.visible = false;
  scene.add(emblem);

  let guided = true;
  const manual = { yaw: 0, pitch: 0, distance: 0, dragging: false, x: 0, y: 0, pinch: 0 };
  const readManual = () => {
    const offset = camera.position.clone().sub(target);
    manual.distance = offset.length();
    manual.pitch = Math.asin(THREE.MathUtils.clamp(offset.y / manual.distance, -1, 1));
    manual.yaw = Math.atan2(offset.x, offset.z);
  };
  const applyManual = () => {
    const pitch = THREE.MathUtils.clamp(manual.pitch, 0.12, 1.45);
    camera.position.set(
      target.x + manual.distance * Math.sin(manual.yaw) * Math.cos(pitch),
      target.y + manual.distance * Math.sin(pitch),
      target.z + manual.distance * Math.cos(manual.yaw) * Math.cos(pitch),
    );
    camera.lookAt(target);
  };
  const setGuided = (value) => {
    guided = value;
    if (!guided) readManual();
  };
  const pointer = (event) => event.target.setPointerCapture?.(event.pointerId);
  canvas.addEventListener("pointerdown", (event) => {
    if (!guided) readManual();
    manual.dragging = true;
    manual.x = event.clientX;
    manual.y = event.clientY;
    pointer(event);
  });
  canvas.addEventListener("pointermove", (event) => {
    if (!manual.dragging) return;
    if (guided) {
      setGuided(false);
      manual.dragging = true;
    }
    manual.yaw -= (event.clientX - manual.x) * 0.006;
    manual.pitch += (event.clientY - manual.y) * 0.006;
    manual.x = event.clientX;
    manual.y = event.clientY;
    applyManual();
  });
  const endDrag = () => { manual.dragging = false; };
  canvas.addEventListener("pointerup", endDrag);
  canvas.addEventListener("pointercancel", endDrag);
  canvas.addEventListener("wheel", (event) => {
    event.preventDefault();
    if (guided) setGuided(false);
    manual.distance = THREE.MathUtils.clamp(manual.distance * (1 + Math.sign(event.deltaY) * 0.1), 4, 60);
    applyManual();
  }, { passive: false });
  canvas.addEventListener("touchmove", (event) => {
    if (event.touches.length !== 2) return;
    event.preventDefault();
    const span = Math.hypot(event.touches[0].clientX - event.touches[1].clientX, event.touches[0].clientY - event.touches[1].clientY);
    if (manual.pinch && guided) setGuided(false);
    if (manual.pinch && !guided) {
      manual.distance = THREE.MathUtils.clamp(manual.distance * (manual.pinch / span), 4, 60);
      applyManual();
    }
    manual.pinch = span;
  }, { passive: false });
  canvas.addEventListener("touchend", () => { manual.pinch = 0; });

  const resize = () => {
    const width = Math.max(1, canvas.clientWidth);
    const height = Math.max(1, canvas.clientHeight);
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    const wide = poseFor("talking");
    const distance = wide.position.distanceTo(wide.target);
    const halfWidth = distance * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) * camera.aspect;
    fit = Math.max(1, SCENE_WIDTH / (2 * halfWidth));
  };
  resize();

  const projected = new THREE.Vector3();
  const project = (name) => {
    const object = anchors[name];
    if (!object) return null;
    projected.setFromMatrixPosition(object.matrixWorld).project(camera);
    return {
      x: (projected.x + 1) / 2,
      y: (1 - projected.y) / 2,
      visible: projected.z < 1,
    };
  };

  const states = { boardA: null, boardB: null };
  const paintedEngine = { A: 2, B: 2 };
  const lit = new THREE.Color(ENGINE_COLORS[2]);
  const dark = new THREE.Color(COLORS.slateDark);
  const showActive = (engine, index, active) => {
    engine.scale.y = active ? 1 : 0.35;
    engine.position.y = active ? 0.19 : 0.13;
    engine.material.color.set(active ? ENGINE_COLORS[index] : 0x94a3b8);
  };
  const paintMemory = (board, engine, progress) => {
    const cells = boards[board].memories[engine];
    const limit = Math.round(progress * 256);
    for (let cell = 0; cell < 256; cell++) cells.setColorAt(cell, cell < limit ? lit : dark);
    cells.instanceColor.needsUpdate = true;
  };

  const update = (view, clock, dt) => {
    const { t, bState, aLoad, bLoad } = view;
    for (const wire of wires) {
      if (!wire.used) continue;
      const t0 = Math.max(0, t - WIRE_WINDOW_NS);
      const senderX = wire.dir === "a_to_b" ? -LAYOUT.wireHalf : LAYOUT.wireHalf;
      const toX = (time) => senderX + (wire.dir === "a_to_b" ? 1 : -1) * 2 * LAYOUT.wireHalf * ((t - time) / WIRE_WINDOW_NS);
      const z = laneZ(wire.dir, wire.index);
      const points = [];
      let level = levelAt(wire.lane, t0 - 1);
      points.push({ x: toX(t0), y: LAYOUT.laneY + level * LAYOUT.waveH, z });
      for (const edge of edgesBetween(wire.lane, t0, t)) {
        points.push({ x: toX(edge.t), y: LAYOUT.laneY + level * LAYOUT.waveH, z });
        level = edge.level;
        points.push({ x: toX(edge.t), y: LAYOUT.laneY + level * LAYOUT.waveH, z });
      }
      points.push({ x: toX(t), y: LAYOUT.laneY + level * LAYOUT.waveH, z });
      wire.strip.set(points, 0.035);
    }
    const bytes = timeline.events.filter((event) => event.kind === "byte" && event.t <= t && event.t > t - WIRE_WINDOW_NS).slice(-tokenPool.length);
    tokenPool.forEach((sprite, index) => {
      const event = bytes[index];
      sprite.visible = event !== undefined;
      if (!event) return;
      const progress = (t - event.t) / WIRE_WINDOW_NS;
      const senderX = event.dir === "a_to_b" ? -LAYOUT.wireHalf : LAYOUT.wireHalf;
      sprite.position.set(senderX + (event.dir === "a_to_b" ? 1 : -1) * 2 * LAYOUT.wireHalf * progress, LAYOUT.laneY + LAYOUT.waveH + 0.45, laneZ(event.dir, 0));
      sprite.material.map = tokenTexture(event.dir, event.value);
      sprite.material.opacity = Math.min(1, 6 * progress, 6 * (1 - progress));
    });
    for (const [board, load] of [["A", aLoad], ["B", bLoad]]) {
      const cells = load ? (load.loading ? Math.floor((load.progress ?? 0) * 256) : 256) : 256;
      const engine = load?.engine ?? 2;
      if (states[`board${board}`] === `${engine}:${cells}`) continue;
      states[`board${board}`] = `${engine}:${cells}`;
      if (paintedEngine[board] !== engine) paintMemory(board, paintedEngine[board], 1);
      paintedEngine[board] = engine;
      paintMemory(board, engine, cells / 256);
    }
    boards.A.engines.forEach((engine, index) => showActive(engine, index, index === view.aSenderEngine));
    showActive(boards.B.engines[2], 2, bState === "talking");
    boards.B.engines[1].scale.y = bState === "listening" ? 1 + 0.5 * Math.sin(clock * 6) : 1;
    boards.B.engines[1].position.y = 0.19 * boards.B.engines[1].scale.y;
    emblem.visible = true;
    for (const [name, objects] of Object.entries(emblems)) objects.forEach((object) => { object.visible = name === bState; });
    if (bState === "talking") {
      const phase = reducedMotion ? 0 : (clock % 1.6) / 1.6;
      rings.forEach((ring, index) => {
        ring.scale.setScalar(0.4 + 0.9 * ((phase + index / 3) % 1));
        ring.material.opacity = 1 - ((phase + index / 3) % 1);
      });
    }
    if (bState === "rejecting") cross.rotation.z = reducedMotion ? 0 : Math.sin(clock * 18) * 0.18;
    if (bState === "listening") sweep.rotation.z = reducedMotion ? 0.6 : -clock * 1.6;
    if (bState === "loading") {
      const progress = bLoad?.loading ? (bLoad.progress ?? 0) : 0;
      fill.scale.y = Math.max(0.001, progress);
      fill.position.y = -0.85 + 0.85 * progress;
      fill.visible = progress > 0;
      words.forEach((word, index) => {
        const phase = (progress * 3 + index / 6) % 1;
        word.visible = progress > 0 && progress < 1;
        word.position.set(LAYOUT.boardX - 1.5 + phase * 2.0, 0.42 + Math.sin(phase * Math.PI) * 0.5, LAYOUT.engineZ);
      });
    }
    if (guided) {
      const goal = poseFor(bState);
      const ease = reducedMotion ? 1 : 1 - Math.exp(-Math.max(0, dt) * 2.5);
      camera.position.lerp(goal.position, ease);
      target.lerp(goal.target, ease);
      camera.lookAt(target);
    }
    renderer.render(scene, camera);
  };

  /* Another source on the same scene: only the wires' data and the memory fill follow the log. */
  const setTimeline = (next) => {
    timeline = next;
    for (const wire of wires) {
      wire.lane = next.lanes[wire.dir][wire.index] ?? { times: [], levels: [], idle: 1 };
      wire.used = wire.lane.times.length > 0;
      wire.strip.mesh.visible = wire.used;
      wire.base.material.color.set(wire.used ? (wire.dir === "a_to_b" ? COLORS.metal1 : COLORS.metal4) : COLORS.gatpoly);
      wire.base.material.transparent = !wire.used;
      wire.base.material.opacity = wire.used ? 1 : 0.5;
      wire.base.material.needsUpdate = true;
    }
    states.boardA = states.boardB = null;
  };

  return { update, resize, project, setTimeline, setGuided, get guided() { return guided; }, renderer, camera };
}
