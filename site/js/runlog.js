export const FORMAT = "protocol-emulator-run-log";
export const SUPPORTED_VERSIONS = [1];
export const SOURCE_LABELS = {
  simulation: "Simulation",
  fpga: "FPGA hardware",
  synthetic: "Hand-made, not a run",
};
export const DIRS = ["a_to_b", "b_to_a"];
export const BOARD_EVENTS = {
  switch: "A",
  rejected: "B",
  accepted: "B",
  score: "B",
  round_trip: "A",
  byte: "A",
};

export class LogError extends Error {
  constructor(message) {
    super(message);
    this.name = "LogError";
  }
}

const KINDS = {
  edge: ["dir", "lane", "level"],
  switch: ["from", "to"],
  rejected: ["protocol"],
  accepted: ["protocol"],
  load_start: ["board", "engine", "program"],
  load_end: ["board", "engine", "program"],
  byte: ["dir", "value"],
  round_trip: ["sent", "ok"],
  score: ["protocol", "score"],
};

function isInt(value) {
  return Number.isInteger(value);
}

function parseJsonLines(text) {
  const lines = text.split("\n").map((line) => line.trim()).filter(Boolean);
  if (lines.length === 0) throw new LogError("run log is empty");
  const [header, ...rest] = lines.map((line) => JSON.parse(line));
  return { ...header, events: rest };
}

function checkEvent(event, index, warnings) {
  if (typeof event !== "object" || event === null || !isInt(event.t) || event.t < 0) {
    throw new LogError(`event ${index}: needs an integer time t >= 0`);
  }
  if (typeof event.kind !== "string") {
    throw new LogError(`event ${index}: needs a kind`);
  }
  const fields = Object.hasOwn(KINDS, event.kind) ? KINDS[event.kind] : null;
  if (!fields) {
    warnings.push(`event ${index}: unknown kind "${event.kind}" ignored`);
    return;
  }
  for (const field of fields) {
    if (!(field in event)) {
      throw new LogError(`event ${index}: ${event.kind} needs ${field}`);
    }
  }
  if (event.kind === "edge") {
    if (!DIRS.includes(event.dir)) throw new LogError(`event ${index}: edge dir must be a_to_b or b_to_a`);
    if (!isInt(event.lane) || event.lane < 0) throw new LogError(`event ${index}: edge lane must be an integer >= 0`);
    if (event.level !== 0 && event.level !== 1) throw new LogError(`event ${index}: edge level must be 0 or 1`);
  }
  if ((event.kind === "load_start" || event.kind === "load_end") && event.board !== "A" && event.board !== "B") {
    throw new LogError(`event ${index}: ${event.kind} needs board A or B`);
  }
  if (event.kind === "round_trip" && typeof event.ok !== "boolean") {
    throw new LogError(`event ${index}: round_trip needs ok true or false`);
  }
  if (event.kind === "score" && !(typeof event.score === "number" && event.score >= 0 && event.score <= 1)) {
    throw new LogError(`event ${index}: score must be a number from 0 to 1`);
  }
}

function validate(doc) {
  if (typeof doc !== "object" || doc === null || Array.isArray(doc)) {
    throw new LogError("run log must be an object");
  }
  if (doc.format !== FORMAT) throw new LogError(`not a ${FORMAT} document`);
  if (!SUPPORTED_VERSIONS.includes(doc.version)) {
    throw new LogError(`unsupported run log version ${JSON.stringify(doc.version)}`);
  }
  if (!Object.hasOwn(SOURCE_LABELS, doc.source)) {
    throw new LogError(`run log needs a source label: ${Object.keys(SOURCE_LABELS).join(", ")}`);
  }
  if (doc.time_unit !== "ns") throw new LogError("run log time_unit must be ns");
  if (!Array.isArray(doc.events)) throw new LogError("run log needs an events array");
  const warnings = [];
  doc.events.forEach((event, index) => checkEvent(event, index, warnings));
  let previous = -1;
  for (let i = 0; i < doc.events.length; i++) {
    const { t } = doc.events[i];
    if (isInt(t) && t < previous) throw new LogError(`event ${i}: time ${t} is before the previous event`);
    previous = isInt(t) ? t : previous;
  }
  const events = doc.events.filter((event) => Object.hasOwn(KINDS, event.kind)).map((event) => ({ ...event }));
  const lanes = doc.lanes ?? { a_to_b: 4, b_to_a: 4 };
  return {
    header: {
      format: doc.format,
      version: doc.version,
      source: doc.source,
      label: typeof doc.label === "string" ? doc.label : SOURCE_LABELS[doc.source],
      note: typeof doc.note === "string" ? doc.note : "",
      seed: doc.seed ?? null,
      commit: doc.commit ?? null,
      date: doc.date ?? null,
      time_unit: doc.time_unit,
    },
    source: doc.source,
    lanes: { a_to_b: lanes.a_to_b ?? 4, b_to_a: lanes.b_to_a ?? 4 },
    events,
    warnings,
  };
}

export function parseRunLog(text) {
  let doc;
  try {
    doc = JSON.parse(text);
  } catch {
    doc = parseJsonLines(text);
  }
  return validate(doc);
}

// The page publishes what it loads as evidence, so a log may only come from the page's own origin.
export function localLogUrl(value, base) {
  const url = new URL(value, base);
  if (url.origin !== new URL(base).origin) throw new LogError(`the run log must be on this site, not ${value}`);
  return url.href;
}

export function loadRunLog(url) {
  return fetch(url, { mode: "same-origin" }).then((response) => {
    if (!response.ok) throw new LogError(`could not load ${url}: ${response.status}`);
    return response.text();
  }).then(parseRunLog);
}

export function boardOf(event) {
  if (event.kind === "edge") return event.dir === "a_to_b" ? "A" : "B";
  return (Object.hasOwn(BOARD_EVENTS, event.kind) ? BOARD_EVENTS[event.kind] : event.board) ?? null;
}
