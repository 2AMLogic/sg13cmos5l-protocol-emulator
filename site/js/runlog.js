export const FORMAT = "protocol-emulator-run-log";
export const UNIFIED_FORMAT = "2am-protocol-run-log";
export const SUPPORTED_VERSIONS = [1];
export const SOURCE_LABELS = {
  simulation: "Simulation",
  fpga: "FPGA hardware",
  fpga_hardware: "FPGA hardware",
  synthetic: "Hand-made, not a run",
};
export const DIRS = ["a_to_b", "b_to_a"];

const UNIFIED_SOURCES = {
  simulation: "simulation",
  fpga_hardware: "fpga",
  synthetic: "synthetic",
};
const LANE_DIRECTIONS = ["a_to_b", "b_to_a", "shared", "marker", "status"];
const OBSERVED_BY = {
  wire: "wire",
  board_b_pins: "b_status",
  board_a_log: "a_log",
  sim_internal: "sim",
};
const OBSERVED_TYPES = new Set([
  "wire_edge",
  "marker_pulse",
  "protocol_switch",
  "status_rejected",
  "status_accepted",
  "engine_load",
  "classifier_score",
  "byte_transfer",
  "round_trip",
  "one_way_decode",
  "board_disconnect",
]);
const STRUCTURAL_TYPES = new Set(["dropped_edge_span", "window_summary", "run_summary"]);
const SLOT_KINDS = ["protocol", "silence", "noise"];
const ROUND_TRIP_VERDICTS = ["ok", "wrong_reply", "timeout"];
const ONE_WAY_VERDICTS = ["ok", "wrong_value"];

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

function isPlainObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isValidDateUtc(value) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/.test(value)) return false;
  const ms = Date.parse(value);
  return !Number.isNaN(ms) && `${new Date(ms).toISOString().slice(0, 19)}Z` === value;
}

function checkByteArray(value, where) {
  if (!Array.isArray(value) || value.length === 0) {
    throw new LogError(`${where} must be a non-empty byte array`);
  }
  for (const byte of value) {
    if (!isInt(byte) || byte < 0 || byte > 255) {
      throw new LogError(`${where} contains invalid byte ${JSON.stringify(byte)}`);
    }
  }
}

function parseJsonLine(line, lineNo) {
  try {
    return JSON.parse(line);
  } catch (error) {
    throw new LogError(`line ${lineNo}: invalid JSON (${error.message})`);
  }
}

function parseJsonLinesStrict(text) {
  const trimmedEnd = text.replace(/\r?\n$/, "");
  if (!trimmedEnd) throw new LogError("run log is empty");
  const rawLines = trimmedEnd.split(/\r?\n/);
  return rawLines.map((line, index) => {
    if (!line.trim()) throw new LogError(`line ${index + 1}: blank lines are not permitted in JSON Lines`);
    const record = parseJsonLine(line, index + 1);
    if (!isPlainObject(record)) throw new LogError(`line ${index + 1}: JSON record must be an object`);
    return record;
  });
}

function parseJsonLinesLegacy(text) {
  const lines = text.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
  if (lines.length === 0) throw new LogError("run log is empty");
  const [header, ...rest] = lines.map((line, index) => parseJsonLine(line, index + 1));
  if (!isPlainObject(header)) throw new LogError("run log must be an object");
  return { ...header, events: rest };
}

function checkEvent(event, index, warnings) {
  if (!isPlainObject(event) || !isInt(event.t) || event.t < 0) {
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
  if (!isPlainObject(doc)) {
    throw new LogError("run log must be an object");
  }
  if (doc.format !== FORMAT) throw new LogError(`not a ${FORMAT} or ${UNIFIED_FORMAT} document`);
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
  const source = doc.source === "fpga_hardware" ? "fpga" : doc.source;
  return {
    header: {
      format: doc.format,
      version: doc.version,
      source,
      label: typeof doc.label === "string" ? doc.label : SOURCE_LABELS[source],
      note: typeof doc.note === "string" ? doc.note : "",
      seed: doc.seed ?? null,
      commit: doc.commit ?? null,
      date: doc.date ?? null,
      time_unit: doc.time_unit,
    },
    source,
    lanes: { a_to_b: lanes.a_to_b ?? 4, b_to_a: lanes.b_to_a ?? 4 },
    events,
    warnings,
  };
}

function validateUnified(records) {
  if (records.length === 0) throw new LogError("run log is empty");
  const header = records[0];
  if (header.type !== "header") throw new LogError("line 1: first record must have type=\"header\"");
  if (header.format !== UNIFIED_FORMAT) throw new LogError(`not a ${UNIFIED_FORMAT} document`);
  if (!isInt(header.schema_version) || !SUPPORTED_VERSIONS.includes(header.schema_version)) {
    throw new LogError(`unsupported run log schema_version ${JSON.stringify(header.schema_version)}`);
  }
  if (!Object.hasOwn(UNIFIED_SOURCES, header.source_kind)) {
    throw new LogError(`run log needs source_kind in ${Object.keys(UNIFIED_SOURCES).join(", ")}`);
  }
  if (!isInt(header.seed) || header.seed < 0) throw new LogError("header.seed must be an integer >= 0");
  if (typeof header.git_commit !== "string" || !/^[0-9a-f]{7,40}$/.test(header.git_commit)) {
    throw new LogError("header.git_commit must be 7..40 lowercase hex digits");
  }
  if (!isValidDateUtc(header.date_utc)) {
    throw new LogError("header.date_utc must be ISO-8601 UTC YYYY-MM-DDTHH:MM:SSZ");
  }
  if (header.time_unit !== "ns") throw new LogError("run log time_unit must be ns");
  if (!isInt(header.origin_t_ns) || header.origin_t_ns !== 0) {
    throw new LogError("header.origin_t_ns must be integer 0");
  }
  if (header.clock_hz !== undefined && header.clock_hz !== null && (!isInt(header.clock_hz) || header.clock_hz <= 0)) {
    throw new LogError("header.clock_hz must be a positive integer");
  }
  if (header.trimmed !== undefined && typeof header.trimmed !== "boolean") {
    throw new LogError("header.trimmed must be true or false");
  }
  if (!Array.isArray(header.lanes) || header.lanes.length === 0) {
    throw new LogError("header.lanes must be a non-empty list");
  }

  const laneMap = new Map();
  const idleLevels = { a_to_b: [], b_to_a: [] };
  let aCount = 0;
  let bCount = 0;
  header.lanes.forEach((lane, index) => {
    if (!isPlainObject(lane) || typeof lane.id !== "string" || lane.id.length === 0) {
      throw new LogError(`header.lanes[${index}] needs a non-empty id`);
    }
    if (laneMap.has(lane.id)) throw new LogError(`header.lanes[${index}] duplicates id "${lane.id}"`);
    if (!LANE_DIRECTIONS.includes(lane.direction)) {
      throw new LogError(`header.lanes[${index}] ("${lane.id}") has invalid direction`);
    }
    if (lane.idle_level !== 0 && lane.idle_level !== 1) {
      throw new LogError(`header.lanes[${index}] ("${lane.id}") idle_level must be 0 or 1`);
    }
    if (lane.direction === "a_to_b" || lane.direction === "shared") {
      laneMap.set(lane.id, { direction: lane.direction, dir: "a_to_b", index: aCount, idle: lane.idle_level });
      idleLevels.a_to_b.push(lane.idle_level);
      aCount += 1;
    } else if (lane.direction === "b_to_a") {
      laneMap.set(lane.id, { direction: lane.direction, dir: "b_to_a", index: bCount, idle: lane.idle_level });
      idleLevels.b_to_a.push(lane.idle_level);
      bCount += 1;
    } else {
      laneMap.set(lane.id, { direction: lane.direction, dir: null, index: -1, idle: lane.idle_level });
    }
  });

  const events = [];
  const warnings = [];
  const switches = [];
  const levels = new Map(header.lanes.map((lane) => [lane.id, lane.idle_level]));
  let prevT = 0;
  let expectedSlot = 0;
  let currentInteraction = null;
  let bProtocol = null;
  let lastActiveProtocol = "idle";

  for (let i = 1; i < records.length; i++) {
    const lineNo = i + 1;
    const rec = records[i];
    if (typeof rec.type !== "string") throw new LogError(`line ${lineNo}: record needs a type`);
    if (rec.type === "header") throw new LogError(`line ${lineNo}: duplicate header record`);
    if (!isInt(rec.t_ns) || rec.t_ns < 0) throw new LogError(`line ${lineNo} (${rec.type}): t_ns must be an integer >= 0`);
    if (rec.t_ns < prevT) throw new LogError(`line ${lineNo} (${rec.type}): t_ns ${rec.t_ns} is before ${prevT}`);
    prevT = Math.max(prevT, rec.t_ns);

    const isObserved = OBSERVED_TYPES.has(rec.type);
    if (!isObserved && !STRUCTURAL_TYPES.has(rec.type)) {
      warnings.push(`line ${lineNo}: unknown type "${rec.type}" ignored`);
      continue;
    }
    let by = "wire";
    if (isObserved) {
      if (!Object.hasOwn(OBSERVED_BY, rec.observed_by)) {
        throw new LogError(`line ${lineNo} (${rec.type}): invalid observed_by ${JSON.stringify(rec.observed_by)}`);
      }
      by = OBSERVED_BY[rec.observed_by];
    }

    if (header.bench === true && rec.lanes_end !== undefined) {
      const end = rec.lanes_end;
      const marker = isPlainObject(end) ? switches[end.slot] : undefined;
      if (!marker || !isInt(end.t_ns) || end.t_ns < marker.t) {
        throw new LogError(`line ${lineNo} (${rec.type}): invalid lanes_end`);
      }
      // Sampling can end after the last logged event. Keep the time within the log.
      marker.lanesEnd = Math.min(end.t_ns, rec.end_t_ns ?? rec.t_ns);
    }

    if (rec.type === "protocol_switch") {
      if (!isInt(rec.slot) || rec.slot !== expectedSlot) {
        throw new LogError(`line ${lineNo} (protocol_switch): expected slot ${expectedSlot}`);
      }
      expectedSlot += 1;
      if (!SLOT_KINDS.includes(rec.slot_kind)) {
        throw new LogError(`line ${lineNo} (protocol_switch): invalid slot_kind`);
      }
      if (rec.slot_kind === "protocol") {
        if (typeof rec.protocol !== "string" || rec.protocol.length === 0) {
          throw new LogError(`line ${lineNo} (protocol_switch): protocol slot needs protocol`);
        }
        if (rec.interaction !== "round_trip" && rec.interaction !== "one_way") {
          throw new LogError(`line ${lineNo} (protocol_switch): protocol slot needs round_trip or one_way interaction`);
        }
      } else {
        if (rec.protocol !== null) throw new LogError(`line ${lineNo} (protocol_switch): ${rec.slot_kind} slot must have protocol null`);
        if (rec.interaction !== "none") throw new LogError(`line ${lineNo} (protocol_switch): ${rec.slot_kind} slot needs interaction "none"`);
      }
      currentInteraction = rec.interaction;
      const from = bProtocol ?? lastActiveProtocol;
      const to = rec.slot_kind === "protocol" ? rec.protocol : rec.slot_kind;
      events.push({
        t: rec.t_ns,
        kind: "switch",
        from,
        to,
        truthProtocol: rec.slot_kind === "protocol" ? rec.protocol : null,
        priorProtocol: bProtocol,
        slot: rec.slot,
        slotKind: rec.slot_kind,
        interaction: rec.interaction,
        by,
      });
      switches.push(events.at(-1));
      if (rec.slot_kind === "protocol") lastActiveProtocol = rec.protocol;
    } else if (rec.type === "marker_pulse") {
      if (!isInt(rec.slot) || rec.slot < 0) throw new LogError(`line ${lineNo} (marker_pulse): invalid slot`);
      if (rec.lane !== undefined && rec.lane !== null) {
        const info = laneMap.get(rec.lane);
        if (!info || info.direction !== "marker") {
          throw new LogError(`line ${lineNo} (marker_pulse): lane must be a declared marker lane`);
        }
      }
      if (rec.levels !== undefined) {
        if (!isPlainObject(rec.levels)) throw new LogError(`line ${lineNo} (marker_pulse): levels must be an object`);
        for (const [lid, level] of Object.entries(rec.levels)) {
          const info = laneMap.get(lid);
          if (!info || info.dir === null || (level !== 0 && level !== 1)) {
            throw new LogError(`line ${lineNo} (marker_pulse): invalid levels entry for "${lid}"`);
          }
          // A level that changed while nobody sampled the lane. The time of the change is unknown.
          if (levels.get(lid) !== level) {
            events.push({ t: rec.t_ns, kind: "edge", dir: info.dir, lane: info.index, level, stimulus: false, by });
          }
          levels.set(lid, level);
        }
      }
    } else if (rec.type === "wire_edge") {
      const info = typeof rec.lane === "string" ? laneMap.get(rec.lane) : null;
      if (!info) throw new LogError(`line ${lineNo} (wire_edge): undeclared lane ${JSON.stringify(rec.lane)}`);
      if (rec.level !== 0 && rec.level !== 1) throw new LogError(`line ${lineNo} (wire_edge): level must be 0 or 1`);
      if (rec.driver !== undefined && rec.driver !== null && rec.driver !== "a" && rec.driver !== "b") {
        throw new LogError(`line ${lineNo} (wire_edge): driver must be "a" or "b"`);
      }
      levels.set(rec.lane, rec.level);
      if (info.dir !== null) {
        const stimulus = info.direction === "a_to_b" || (info.direction === "shared" && rec.driver !== "b");
        const edge = { t: rec.t_ns, kind: "edge", dir: info.dir, lane: info.index, level: rec.level, stimulus, by };
        if (header.bench === true && stimulus && Number.isFinite(rec.edge_unix_ms) && Number.isFinite(rec.sync_rtt_ms)) {
          edge.edgeUnixMs = rec.edge_unix_ms;
          edge.syncRttMs = rec.sync_rtt_ms;
        }
        events.push(edge);
      }
    } else if (rec.type === "dropped_edge_span") {
      if (!isInt(rec.end_t_ns) || rec.end_t_ns < rec.t_ns) {
        throw new LogError(`line ${lineNo} (dropped_edge_span): end_t_ns must be >= t_ns`);
      }
      prevT = Math.max(prevT, rec.end_t_ns);
      if (!isInt(rec.dropped_edges) || rec.dropped_edges < 1) {
        throw new LogError(`line ${lineNo} (dropped_edge_span): dropped_edges must be >= 1`);
      }
      if (!Array.isArray(rec.lanes) || rec.lanes.length === 0 || rec.lanes.some((id) => typeof id !== "string" || !laneMap.has(id))) {
        throw new LogError(`line ${lineNo} (dropped_edge_span): lanes must name declared lanes`);
      }
      if (!isPlainObject(rec.final_levels) || Object.keys(rec.final_levels).length === 0) {
        throw new LogError(`line ${lineNo} (dropped_edge_span): final_levels must be a non-empty object`);
      }
      for (const [lid, level] of Object.entries(rec.final_levels)) {
        const info = laneMap.get(lid);
        if (!info || (level !== 0 && level !== 1)) {
          throw new LogError(`line ${lineNo} (dropped_edge_span): invalid final_levels entry for "${lid}"`);
        }
        levels.set(lid, level);
        if (info.dir !== null) {
          events.push({ t: rec.end_t_ns, kind: "edge", dir: info.dir, lane: info.index, level, stimulus: false, trimmed: true, by: "wire" });
        }
      }
    } else if (rec.type === "status_rejected") {
      if (rec.rejected_protocol !== undefined && rec.rejected_protocol !== null && (typeof rec.rejected_protocol !== "string" || rec.rejected_protocol.length === 0)) {
        throw new LogError(`line ${lineNo} (status_rejected): rejected_protocol must be non-empty string or null`);
      }
      const protocol = rec.rejected_protocol ?? bProtocol ?? "current";
      bProtocol = null;
      events.push({ t: rec.t_ns, kind: "rejected", protocol, by });
    } else if (rec.type === "status_accepted") {
      if (typeof rec.protocol !== "string" || rec.protocol.length === 0) {
        throw new LogError(`line ${lineNo} (status_accepted): protocol must be a non-empty string`);
      }
      bProtocol = rec.protocol;
      const accepted = { t: rec.t_ns, kind: "accepted", protocol: rec.protocol, by };
      if (rec.no_image === true) accepted.noImage = true;
      events.push(accepted);
    } else if (rec.type === "engine_load") {
      if (!isInt(rec.engine) || rec.engine < 0 || rec.engine > 3) {
        throw new LogError(`line ${lineNo} (engine_load): engine must be 0..3`);
      }
      if (rec.phase !== "start" && rec.phase !== "end") {
        throw new LogError(`line ${lineNo} (engine_load): phase must be "start" or "end"`);
      }
      if (typeof rec.protocol !== "string" || rec.protocol.length === 0) {
        throw new LogError(`line ${lineNo} (engine_load): protocol must be a non-empty string`);
      }
      if (rec.word_count !== undefined && rec.word_count !== null && (!isInt(rec.word_count) || rec.word_count < 1 || rec.word_count > 1024)) {
        throw new LogError(`line ${lineNo} (engine_load): word_count must be 1..1024`);
      }
      if (rec.pm_crc !== undefined && rec.pm_crc !== null && (typeof rec.pm_crc !== "string" || !/^0x[0-9a-f]{4}$/.test(rec.pm_crc))) {
        throw new LogError(`line ${lineNo} (engine_load): pm_crc must match 0x<4 hex>`);
      }
      let board = "B";
      if (rec.board !== undefined && rec.board !== null) {
        if (rec.board !== "a" && rec.board !== "b" && rec.board !== "A" && rec.board !== "B") {
          throw new LogError(`line ${lineNo} (engine_load): board must be "a" or "b"`);
        }
        board = rec.board.toUpperCase();
      }
      events.push({
        t: rec.t_ns,
        kind: rec.phase === "start" ? "load_start" : "load_end",
        board,
        engine: rec.engine,
        program: rec.protocol,
        by,
      });
    } else if (rec.type === "classifier_score") {
      if (!isPlainObject(rec.scores) || Object.keys(rec.scores).length === 0) {
        throw new LogError(`line ${lineNo} (classifier_score): scores must be a non-empty object`);
      }
      for (const [protocol, score] of Object.entries(rec.scores)) {
        if (!protocol || typeof score !== "number" || !Number.isFinite(score)) {
          throw new LogError(`line ${lineNo} (classifier_score): invalid score for "${protocol}"`);
        }
        events.push({ t: rec.t_ns, kind: "score", protocol, score, by });
      }
    } else if (rec.type === "byte_transfer") {
      if (rec.board !== "a" && rec.board !== "b") throw new LogError(`line ${lineNo} (byte_transfer): board must be "a" or "b"`);
      if (rec.direction !== "tx" && rec.direction !== "rx") throw new LogError(`line ${lineNo} (byte_transfer): direction must be "tx" or "rx"`);
      if (typeof rec.protocol !== "string" || rec.protocol.length === 0) {
        throw new LogError(`line ${lineNo} (byte_transfer): protocol must be a non-empty string`);
      }
      checkByteArray(rec.bytes, `line ${lineNo} (byte_transfer.bytes)`);
      const dir = (rec.board === "a" && rec.direction === "tx") || (rec.board === "b" && rec.direction === "rx") ? "a_to_b" : "b_to_a";
      for (const value of rec.bytes) {
        events.push({ t: rec.t_ns, kind: "byte", dir, value, board: rec.board.toUpperCase(), protocol: rec.protocol, by });
      }
    } else if (rec.type === "round_trip") {
      if (currentInteraction === "one_way") {
        throw new LogError(`line ${lineNo} (round_trip): round_trip is invalid in a one_way window`);
      }
      if (typeof rec.protocol !== "string" || rec.protocol.length === 0) {
        throw new LogError(`line ${lineNo} (round_trip): protocol must be a non-empty string`);
      }
      if (!ROUND_TRIP_VERDICTS.includes(rec.verdict)) {
        throw new LogError(`line ${lineNo} (round_trip): invalid verdict`);
      }
      checkByteArray(rec.sent_bytes, `line ${lineNo} (round_trip.sent_bytes)`);
      if (rec.reply_bytes === null) {
        if (rec.verdict !== "timeout") throw new LogError(`line ${lineNo} (round_trip): reply_bytes null requires timeout verdict`);
      } else {
        checkByteArray(rec.reply_bytes, `line ${lineNo} (round_trip.reply_bytes)`);
      }
      if (rec.sent_t_ns !== undefined && rec.sent_t_ns !== null && (!isInt(rec.sent_t_ns) || rec.sent_t_ns < 0 || rec.sent_t_ns > rec.t_ns)) {
        throw new LogError(`line ${lineNo} (round_trip): invalid sent_t_ns`);
      }
      events.push({
        t: rec.t_ns,
        kind: "round_trip",
        protocol: rec.protocol,
        sent: rec.sent_bytes[0],
        sentBytes: rec.sent_bytes,
        reply: rec.reply_bytes ? rec.reply_bytes[0] : null,
        replyBytes: rec.reply_bytes,
        verdict: rec.verdict,
        ok: rec.verdict === "ok",
        by,
      });
    } else if (rec.type === "one_way_decode") {
      if (typeof rec.protocol !== "string" || rec.protocol.length === 0) {
        throw new LogError(`line ${lineNo} (one_way_decode): protocol must be a non-empty string`);
      }
      if (!ONE_WAY_VERDICTS.includes(rec.verdict)) {
        throw new LogError(`line ${lineNo} (one_way_decode): invalid verdict`);
      }
      checkByteArray(rec.decoded_bytes, `line ${lineNo} (one_way_decode.decoded_bytes)`);
      events.push({
        t: rec.t_ns,
        kind: "one_way_decode",
        protocol: rec.protocol,
        decodedBytes: rec.decoded_bytes,
        verdict: rec.verdict,
        ok: rec.verdict === "ok",
        by,
      });
    } else if (rec.type === "board_disconnect") {
      if (rec.board !== "a" && rec.board !== "b") {
        throw new LogError(`line ${lineNo} (board_disconnect): board must be "a" or "b"`);
      }
      events.push({
        t: rec.t_ns,
        kind: "board_disconnect",
        board: rec.board.toUpperCase(),
        reason: typeof rec.reason === "string" ? rec.reason : null,
        by,
      });
    }
  }

  const source = UNIFIED_SOURCES[header.source_kind];
  const label = typeof header.label === "string"
    ? header.label
    : header.source_kind === "synthetic"
      ? "Synthetic (development fixture — not a run)"
      : SOURCE_LABELS[source];
  return {
    header: {
      format: header.format,
      version: header.schema_version,
      source,
      source_kind: header.source_kind,
      label,
      note: typeof header.notes === "string" ? header.notes : "",
      seed: header.seed,
      commit: header.git_commit,
      date: header.date_utc,
      time_unit: header.time_unit,
      trimmed: Boolean(header.trimmed),
      bench: header.bench === true,
    },
    source,
    lanes: { a_to_b: Math.max(4, aCount), b_to_a: Math.max(4, bCount) },
    idleLevels,
    events,
    warnings,
  };
}

export function parseRunLog(text) {
  if (typeof text !== "string" || !text.trim()) throw new LogError("run log is empty");
  let single = null;
  let parsedSingle = false;
  try {
    single = JSON.parse(text);
    parsedSingle = true;
  } catch {
    parsedSingle = false;
  }
  if (parsedSingle) {
    if (isPlainObject(single) && (single.format === UNIFIED_FORMAT || single.type === "header")) {
      return validateUnified(parseJsonLinesStrict(text));
    }
    return validate(single);
  }
  const firstNonEmpty = text.split(/\r?\n/).find((line) => line.trim().length > 0);
  const firstObj = parseJsonLine(firstNonEmpty, 1);
  if (isPlainObject(firstObj) && (firstObj.format === UNIFIED_FORMAT || firstObj.type === "header")) {
    return validateUnified(parseJsonLinesStrict(text));
  }
  return validate(parseJsonLinesLegacy(text));
}

// The page publishes what it loads as evidence, so a log may only come from an http(s) same-origin URL.
export function localLogUrl(value, base) {
  const baseUrl = new URL(base);
  if (baseUrl.protocol !== "http:" && baseUrl.protocol !== "https:") {
    throw new LogError(`the run log must be served over HTTP(S), not ${baseUrl.protocol}`);
  }
  const url = new URL(value, baseUrl);
  if (url.origin !== baseUrl.origin) throw new LogError(`the run log must be on this site, not ${value}`);
  return url.href;
}

export function loadRunLog(url) {
  return fetch(url, { mode: "same-origin" }).then((response) => {
    if (!response.ok) throw new LogError(`could not load ${url}: ${response.status}`);
    return response.text();
  }).then(parseRunLog);
}
