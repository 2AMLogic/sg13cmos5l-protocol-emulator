/*
  Copyright (c) 2026 2AMLogic
  SPDX-License-Identifier: Apache-2.0

  What board A is fed, cycle by cycle, by the "Run the real design" panel
  (issue #899): the same input words site/wasm/make_stimulus.py writes for the
  cycle check, built in the browser from the committed sender images. Pure:
  no DOM, no worker, no WebAssembly. site/tests/wasm.test.mjs checks these
  words against the Python, stimulus by stimulus.
*/

export const RESET_CYCLES = 10;
export const STRAP_SPI_UI_IN = 0x01 << 5;   // board B: MODE low, boot strap 01 (SPI flash)
export const MODE_UI_IN = 0x80;             // board A while loading: MODE high, serial line low
export const RUN_CYCLES = 500_000;          // after board A's load: 10 ms of the 50 MHz clock
export const CLOCK_HZ = 50_000_000;
export const FLASH_BYTES = 1 << 13;

/** The committed sender images board A can run (under `site/wasm/images/`). */
export const PROGRAMS = {
  uart: { wiring: "crossed", image: "images/uart_sender.hex", name: "UART sender", note: "sends one 8N1 frame at 1 Mbaud, waits for a reply, repeats.",
          fact: "Recorded in issue #899: board B does not name this traffic. Its classifier posts unknown for a lone frame, and the supervisor's framing check needs four back-to-back frames, which a sender waiting for a reply never gives." },
  can: { wiring: "shared", image: "images/can_sender.hex", name: "CAN sender", note: "sends a CAN 2.0A frame at 125 kbit/s, waits for an acknowledge, repeats" },
};

export const hexBytes = (text) => Uint8Array.from(text.trim().split(/\s+/), (h) => parseInt(h, 16));
export const hexWords = (text) => text.trim().split(/\s+/).map((h) => parseInt(h, 16));

/**
 * The external connection between the boards: "crossed" (each transmitter to the
 * other receiver, as the UART run) or "shared" (both receivers see the AND of the
 * transmitters, as the CAN run; stimulus bit 18).
 */
export const WIRINGS = { crossed: "Crossed, as UART", shared: "Shared bus, as CAN" };

/**
 * The stimulus of make_stimulus.py: both boards out of reset together, board A
 * (MODE high) taking `words` over its serial load pins MSB first, then MODE
 * dropping and `cycles` clocks of run -- as `load` (one word per clock) plus the
 * one `run` word that follows them.
 */
export function stimulus(wiring, words, cycles = RUN_CYCLES) {
  if (!Object.hasOwn(WIRINGS, wiring)) throw new Error(`unknown wiring ${wiring}`);
  const bus = wiring === "shared" ? 1 << 18 : 0;
  const word = (rstA, rstB, uiA, uiB) => bus | (rstB << 17) | (rstA << 16) | (uiB << 8) | uiA;
  const load = [];
  for (let i = 0; i < RESET_CYCLES; i++) load.push(word(0, 0, MODE_UI_IN, STRAP_SPI_UI_IN));
  load.push(word(1, 1, MODE_UI_IN, STRAP_SPI_UI_IN));           // the mode-sampling edge
  for (const w of words) {
    for (let bit = 15; bit >= 0; bit--) load.push(word(1, 1, MODE_UI_IN | ((w >> bit) & 1), STRAP_SPI_UI_IN));
  }
  load.push(word(1, 1, 0x00, STRAP_SPI_UI_IN));                 // MODE drops: run-phase edge 0
  return { load, run: word(1, 1, 0x00, STRAP_SPI_UI_IN), cycles: cycles - 1 };
}

const u64 = (v) => BigInt.asUintN(64, v);

/**
 * One cycle's pins word and observation words as plain numbers.
 *
 * pins: {uio_in_b[63:56], uio_in_a[55:48], uio_out_b[47:40], uio_oe_b[39:32],
 *        uo_out_b[31:24], uio_out_a[23:16], uio_oe_a[15:8], uo_out_a[7:0]}
 * ob:   {mbox_valid[63:60], mbox_data_0[59:52], eng_run_mask[51:48],
 *        uo_mask_2[47:40], uio_mask_2[39:32], sec_sw_loaded_1..3[31:29],
 *        eng2_serial_loaded[28], eng0_fetch_rom[27], eng0_pc[26:19],
 *        eng2_fetch_valid[18], eng2_pc[17:10], write_engine[9:8], write_addr[7:0]}
 * The write fields report B's just-committed secondary SRAM write, or zero.
 */
export function decode(cycle, pins, obA, obB) {
  const p = u64(pins);
  const board = (uo, uioOut, uioOe, uioIn) => ({
    uo: Number((p >> BigInt(uo)) & 0xFFn),
    uioOut: Number((p >> BigInt(uioOut)) & 0xFFn),
    uioOe: Number((p >> BigInt(uioOe)) & 0xFFn),
    uioIn: Number((p >> BigInt(uioIn)) & 0xFFn),
  });
  const observe = (o) => {
    const v = u64(o);
    return {
      mboxValid: Number((v >> 60n) & 0xFn),
      mboxData: Number((v >> 52n) & 0xFFn),
      runMask: Number((v >> 48n) & 0xFn),
      uoMask2: Number((v >> 40n) & 0xFFn),
      uioMask2: Number((v >> 32n) & 0xFFn),
      secLoaded: (Number((v >> 31n) & 1n) << 1) | (Number((v >> 30n) & 1n) << 2) | (Number((v >> 29n) & 1n) << 3),
      eng2Loaded: Number((v >> 28n) & 1n),
      eng0FetchRom: Number((v >> 27n) & 1n),
      eng0Pc: Number((v >> 19n) & 0xFFn),
      eng2FetchValid: Number((v >> 18n) & 1n),
      eng2Pc: Number((v >> 10n) & 0xFFn),
      writeEngine: Number((v >> 8n) & 3n),
      writeAddr: Number(v & 0xFFn),
    };
  };
  return {
    cycle,
    a: board(0n, 16n, 8n, 48n),
    b: board(24n, 40n, 32n, 56n),
    obA: observe(obA),
    obB: observe(obB),
  };
}
