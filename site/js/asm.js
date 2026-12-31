/*
  Copyright (c) 2026 2AMLogic
  SPDX-License-Identifier: Apache-2.0

  firmware/tools/asm.py's assembly pass, ported for the "your own program" box
  (issue #899): source text in, the same 16-bit program words out, or an
  AsmError with the same line number. asm.py stays the authority;
  site/tests/wasm.test.mjs compares the two on every committed source and on
  rejected ones. Not ported: the cycle report, the data-dependent-latency
  warnings (neither changes a word) and --allow-reserved. Pure: no DOM, no
  network.
*/

/* One program page (DR 0037); firmware/tools/pages.py joins four. */
export const WORD_COUNT = 256;

export class AsmError extends Error {
  constructor(line, message) {
    super(`line ${line}: ${message}`);
    this.name = "AsmError";
    this.line = line;
  }
}

/* mnemonic -> [opcode, operand kind]; WCTL and RCTL are OUT's and IN's opcodes (DR 0012). */
const OPCODES = new Map(Object.entries({
  NOP: [0x0, "none"], LDI: [0x1, "ldi"], MOV: [0x2, "rr"], ADD: [0x3, "rr"], SUB: [0x4, "rr"],
  AND: [0x5, "rr"], OR: [0x6, "rr"], XOR: [0x7, "rr"], SHF: [0x8, "shf"], IN: [0x9, "in"],
  OUT: [0xA, "out"], WAIT: [0xB, "wait"], JMP: [0xC, "branch"], BZ: [0xD, "branch"],
  BNZ: [0xE, "branch"], HALT: [0xF, "none"], WCTL: [0xA, "wctl"], RCTL: [0x9, "rctl"],
}));

/* control register -> [index, writable, readable] */
const CTL_REGS = new Map(Object.entries({
  UIO_DIR: [0x00, true, true], UIO_OD: [0x01, true, true], PM_ADDR: [0x02, true, true],
  PM_DATA_HI: [0x03, true, true], PM_DATA_LO: [0x04, true, true], RUN: [0x05, true, false],
  PM_CRC_LO: [0x06, true, true], PM_CRC_HI: [0x07, true, true], BOOT_STATUS: [0x08, false, true],
  HW_ID: [0x09, false, true], CRC_CFG: [0x10, true, true], CRC_POLY: [0x11, true, true],
  CRC_STATE: [0x12, true, true], CRC_BIT: [0x13, true, false], CRC_BYTE: [0x14, true, false],
  CRC_NEXT: [0x15, false, true], LINE_CFG: [0x16, true, true], LINE_PUT: [0x17, true, false],
  LINE_OUT: [0x18, false, true], LINE_STUF: [0x19, false, true], ENG_CTRL: [0x1A, true, true],
  PIN_UO_MASK: [0x1B, true, true], PIN_UIO_MASK: [0x1C, true, true], MBOX_DATA: [0x1D, true, true],
  MBOX_STATUS: [0x1E, true, true], SEC_PM_LO: [0x1F, true, true], PM_PAGE: [0x20, true, true],
  BUF_CFG: [0x21, true, true], BUF_WLO: [0x22, true, true], BUF_WHI: [0x23, true, true],
  BUF_RLO: [0x24, true, true], BUF_RHI: [0x25, true, true], BUF_HI: [0x26, true, true],
  BUF_LO: [0x27, true, true], CYC_LO: [0x28, false, true], CYC_HI: [0x29, false, true],
  CAP_CFG: [0x2A, true, true], CAP_MASK: [0x2B, true, true], WATCH_CFG: [0x2C, true, true],
  WATCH_MASK: [0x2D, true, true], WATCH_LO: [0x2E, true, true], WATCH_HI: [0x2F, true, true],
  BUF2_CFG: [0x31, true, true], BUF2_WLO: [0x32, true, true], BUF2_WHI: [0x33, true, true],
  BUF2_RLO: [0x34, true, true], BUF2_RHI: [0x35, true, true], BUF2_HI: [0x36, true, true],
  BUF2_LO: [0x37, true, true], CYC_TOP: [0x38, false, true], MSG_COUNT: [0x39, true, true],
  CAP2_CFG: [0x3A, true, true], CAP2_MASK: [0x3B, true, true],
}));
const CTL_BY_INDEX = new Map([...CTL_REGS].map(([name, [k]]) => [k, name]));

/* port -> [code, readable, writable] */
const PORTS = new Map(Object.entries({
  UI_IN: [0, true, false], UIO_IN: [1, true, false], UO_OUT: [2, false, true], UIO_OUT: [3, false, true],
}));
const REGISTERS = new Map([["R0", 0], ["R1", 1], ["R2", 2], ["R3", 3]]);

/* Python's whitespace and line breaks, which are not quite JavaScript's. */
const WS = "[\\t\\n\\v\\f\\r\\x1c-\\x20\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]";
const LINE_BREAK = /\r\n|[\n\v\f\r\x1c-\x1e\x85\u2028\u2029]/;
const TRIM = new RegExp(`^${WS}+|${WS}+$`, "g");
const SPACES = new RegExp(`${WS}+`);
const OPERAND_SEPARATORS = new RegExp(`(?:,|${WS})+`);
const LABEL = new RegExp(`^([A-Za-z_][A-Za-z0-9_]*)${WS}*:${WS}*`);
const IDENT = /^[A-Za-z_][A-Za-z0-9_]*$/;

function imm8(token, line) {
  let value = null;
  if (/^0[xX](?:_?[0-9a-fA-F])+$/.test(token)) value = parseInt(token.slice(2).replaceAll("_", ""), 16);
  else if (/^[0-9]+$/.test(token)) value = parseInt(token, 10);
  else if (/^-[0-9]+$/.test(token)) throw new AsmError(line, `negative immediate ${token} (imm8 is 0..255)`);
  if (value === null) throw new AsmError(line, `bad immediate '${token}' (decimal or 0x-hex)`);
  if (value > 255) throw new AsmError(line, `immediate ${token} out of range (imm8 is 0..255)`);
  return value;
}

function register(token, line) {
  const reg = REGISTERS.get(token.toUpperCase());
  if (reg === undefined) throw new AsmError(line, `bad register '${token}' (this ISA has exactly R0-R3)`);
  return reg;
}

function port(token, line, direction) {
  const name = token.toUpperCase();
  const entry = PORTS.get(name);
  if (!entry) throw new AsmError(line, `bad port '${token}' (expected one of: ${[...PORTS.keys()].join(", ")})`);
  const [code, readable, writable] = entry;
  if (direction === "read" && !readable) {
    throw new AsmError(line, `IN from write-only port ${name} is a firmware bug`
      + (name === "UO_OUT" ? ": write the control read as RCTL Rd, <control register>" : ""));
  }
  if (direction === "write" && !writable) {
    throw new AsmError(line, `OUT to read-only port ${name} is a firmware bug`
      + (name === "UI_IN" ? ": write the control write as WCTL <control register>, Rs" : ""));
  }
  return code;
}

function control(token, line, write) {
  let k;
  let name = token.toUpperCase();
  if (CTL_REGS.has(name)) k = CTL_REGS.get(name)[0];
  else {
    if (IDENT.test(token)) {
      throw new AsmError(line, `bad control register '${token}' (expected one of: ${[...CTL_REGS.keys()].join(", ")}, or a numeric index)`);
    }
    k = imm8(token, line);
    name = CTL_BY_INDEX.get(k);
  }
  const hex = `0x${k.toString(16).padStart(2, "0")}`;
  if (name === undefined) {
    throw new AsmError(line, `${write ? "WCTL" : "RCTL"} index ${hex} is reserved (unassigned in the register map)`);
  }
  const [, writable, readable] = CTL_REGS.get(name);
  if (write && !writable) throw new AsmError(line, `WCTL to read-only control register ${name} is reserved`);
  if (!write && !readable) throw new AsmError(line, `RCTL of write-only control register ${name} is reserved`);
  return k;
}

/** The program words of `text`, or an AsmError for the first mistake in it. */
export function assemble(text) {
  const words = [];
  const labels = new Map();
  const references = [];             // branches to a label, resolved at the end
  const sections = new Set();        // closed .cyclesec names
  let section = null;                // the open one: {name, start}
  const lines = text.split(LINE_BREAK);
  if (lines.at(-1) === "") lines.pop();

  for (const [index, raw] of lines.entries()) {
    const line = index + 1;
    let rest = raw.split(";", 1)[0].replace(TRIM, "");
    for (let match; (match = LABEL.exec(rest)); rest = rest.slice(match[0].length)) {
      if (labels.has(match[1])) throw new AsmError(line, `duplicate label '${match[1]}'`);
      labels.set(match[1], words.length);
    }
    if (!rest) continue;

    if (rest.startsWith(".")) {
      const parts = rest.split(SPACES);
      const directive = parts[0].toLowerCase();
      if (directive === ".cyclesec") {
        if (section) throw new AsmError(line, ".cyclesec inside another .cyclesec");
        if (parts.length !== 2 || !IDENT.test(parts[1])) throw new AsmError(line, "usage: .cyclesec <name>");
        if (sections.has(parts[1])) throw new AsmError(line, `duplicate .cyclesec name '${parts[1]}'`);
        section = { name: parts[1], start: words.length };
      } else if (directive === ".endcyclesec") {
        if (!section) throw new AsmError(line, ".endcyclesec with no open .cyclesec");
        if (words.length === section.start) throw new AsmError(line, `.cyclesec '${section.name}' is empty`);
        sections.add(section.name);
        section = null;
      } else if (directive === ".word") {
        const value = parts.length === 2 && /^(0x[0-9A-Fa-f]{1,4}|[0-9]+)$/.test(parts[1]) ? Number(parts[1]) : NaN;
        if (!(value <= 0xFFFF)) throw new AsmError(line, "usage: .word <0..65535>");
        if (words.length >= WORD_COUNT) throw new AsmError(line, `program exceeds ${WORD_COUNT} words`);
        words.push(value);
      } else {
        throw new AsmError(line, `unknown directive '${parts[0]}'`);
      }
      continue;
    }

    const written = rest.split(SPACES, 1)[0];
    const mnemonic = written.toUpperCase();
    const entry = OPCODES.get(mnemonic);
    if (!entry) throw new AsmError(line, `unknown mnemonic '${written}'`);
    const [opcode, kind] = entry;
    const operands = rest.slice(written.length).split(OPERAND_SEPARATORS).filter(Boolean);
    const count = kind === "none" ? 0 : kind === "wait" || kind === "branch" ? 1 : 2;
    if (operands.length !== count) {
      throw new AsmError(line, `${mnemonic} takes ${count} operand(s), got ${operands.length}`);
    }
    const [first, second] = operands;
    let rd = 0, low = 0, imm = 0;    // low: Rs or port, bits [9:8]
    if (kind === "ldi") {
      rd = register(first, line);
      imm = imm8(second, line);
    } else if (kind === "rr") {
      rd = register(first, line);
      low = register(second, line);
    } else if (kind === "shf") {
      rd = register(first, line);
      const direction = second.toUpperCase();
      if (direction !== "LEFT" && direction !== "RIGHT") throw new AsmError(line, `bad shift direction '${second}' (LEFT/RIGHT)`);
      low = direction === "LEFT" ? 1 : 0;
    } else if (kind === "in") {
      rd = register(first, line);
      low = port(second, line, "read");
    } else if (kind === "out") {
      low = port(first, line, "write");
      rd = register(second, line);   // OUT's source register rides the Rd field
    } else if (kind === "wctl") {
      imm = control(first, line, true);
      rd = register(second, line);
      low = 0b00;
    } else if (kind === "rctl") {
      rd = register(first, line);
      imm = control(second, line, false);
      low = 0b10;
    } else if (kind === "wait") {
      imm = imm8(first, line);
    } else if (kind === "branch") {
      if (IDENT.test(first)) references.push({ label: first, address: words.length, line });
      else imm = imm8(first, line);
    }
    if (words.length >= WORD_COUNT) throw new AsmError(line, `program exceeds the ${WORD_COUNT}-word program memory`);
    words.push((opcode << 12) | (rd << 10) | (low << 8) | imm);
  }

  if (section) throw new AsmError(lines.length, `.cyclesec '${section.name}' never closed`);
  for (const { label, address, line } of references) {
    const target = labels.get(label);
    if (target === undefined) throw new AsmError(line, `undefined label '${label}'`);
    if (target > 255) throw new AsmError(line, `label '${label}' (address ${target}) out of imm8 range`);
    words[address] = (words[address] & 0xF000) | target;
  }
  return words;
}
