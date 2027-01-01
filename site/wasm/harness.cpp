// Copyright (c) 2026 2AMLogic
// SPDX-License-Identifier: Apache-2.0
//
// The harness of the browser build (issue #899): one `board_pair` (two
// protocol emulator boards, `rtl/board_pair.v`) stepped one clock at a time.
// It knows nothing about protocols: inputs go in as the per-cycle words of
// `make_stimulus.py` and the pins and the two observation words come out, so
// the WebAssembly build and `rtl/board_pair_tb.v` (Icarus Verilog) see the
// design from the same places.
//
//   sim_create()               one model, all registers at their reset values
//   sim_flash_write(board, addr, len, bytes)   board A (0) or B (1), 8 KiB each;
//                              one byte per clock through `board_pair`'s write port;
//                              call it before the first sim_input releases reset
//   sim_input(word)            {can_shared, rst_n_b, rst_n_a, ui_in_b[7:0], ui_in_a[7:0]}
//   sim_step() -> pins         one clock: {uio_in_b, uio_in_a, uio_out_b, uio_oe_b,
//                              uo_out_b, uio_out_a, uio_oe_a, uo_out_a}
//   sim_run(word, n) -> ran    the same input for up to n clocks, stopping after
//                              the clock on which the pins word, or a field of
//                              either observation word the page reads
//                              (OB_UI_MASK), changed
//   sim_ob_a(), sim_ob_b()     the observation words (`board_pair.v`)
//
// The same file is compiled to WebAssembly for the page and loaded under
// node by `run_node.mjs` for the cycle check; nothing here depends on either.

#include "Vboard_pair.h"
#include "verilated.h"

#include <cstdint>

// Every entry point stays in the link and is visible to JavaScript through
// `-s EXPORTED_FUNCTIONS` (build.sh); nothing here includes <emscripten.h>,
// so the same file also links into a native Verilator build.
#define CHIP_EXPORT __attribute__((used))

#if defined(__EMSCRIPTEN__)
#include <pthread.h>
#include <sched.h>
#include <cstddef>
// Verilator's `getProcessAvailableParallelism` (verilatedos_c.h) and its NUMA
// assignment (verilated_threads.cpp) take their "Linux-like pthreads" branches
// because Emscripten declares these three and defines CPU_ZERO, but its
// single-threaded runtime has no bodies for them. The model runs on one thread
// and never calls them; each answers "not available" (-1).
extern "C" {
int pthread_getaffinity_np(pthread_t, size_t, cpu_set_t*) { return -1; }
int pthread_setaffinity_np(pthread_t, size_t, const cpu_set_t*) { return -1; }
int sched_getcpu(void) { return -1; }
}
#endif

static Vboard_pair* top = nullptr;
static uint64_t last_pins = 0;

// One clock with the inputs as they are: the falling edge between the clocks
// (the flash samples the lines the chip drove at the last rising edge), then
// the rising edge (both chips' registers). The pins are read after it and
// before the next falling edge, the instant `rtl/board_pair_tb.v` reads them.
// The clock is left high: the next call's `clk = 0` is that falling edge.
static void tick(void) {
  top->clk = 0;
  top->eval();
  top->clk = 1;
  top->eval();
}

// The pins word, packed by board_pair.v itself: the Verilog is the one place
// its layout is written, and the testbench prints the same port.
static uint64_t pins_word(const Vboard_pair* t) { return t->pins; }

// The observation fields the page reads: bits [63:27] of `board_pair.v`'s
// word (mailbox, run mask, Engine 2 pin masks, loaded flags, Engine 0's fetch
// source) and bits [9:0] (B's committed secondary SRAM write). Skip the
// fetch fields between them, which move on almost every clock.
// js/sim-worker.js compares under the same mask.
static const uint64_t OB_UI_MASK = 0xFFFFFFFFF80003FFULL;

extern "C" {

CHIP_EXPORT
int sim_create(void) {
  if (top == nullptr) top = new Vboard_pair;
  top->clk = 0;
  top->ena = 1;
  top->can_shared = 0;
  top->rst_n_a = 0;
  top->rst_n_b = 0;
  top->ui_in_a = 0x80;
  top->ui_in_b = 0x20;
  top->flash_we = 0;
  top->flash_sel = 0;
  top->flash_addr = 0;
  top->flash_data = 0;
  top->eval();
  tick();   // registers come out of reset; nothing runs while rst_n is low
  last_pins = pins_word(top);
  return 0;
}

CHIP_EXPORT
void sim_destroy(void) {
  delete top;
  top = nullptr;
}

CHIP_EXPORT
int sim_flash_bytes(void) { return 1 << 13; }

CHIP_EXPORT
int sim_flash_write(int board, int addr, int len, const uint8_t* data) {
  const int size = 1 << 13;
  if (top == nullptr || data == nullptr || addr < 0 || len < 0 || addr + len > size) return -1;
  if (board != 0 && board != 1) return -1;
  top->flash_we = 1;
  top->flash_sel = board;
  for (int i = 0; i < len; i++) {
    top->flash_addr = addr + i;
    top->flash_data = data[i];
    tick();
  }
  top->flash_we = 0;
  top->flash_addr = 0;
  top->flash_data = 0;
  top->flash_sel = 0;
  tick();
  last_pins = pins_word(top);
  return 0;
}

CHIP_EXPORT
void sim_input(uint32_t word) {
  top->can_shared = (word >> 18) & 1;
  top->rst_n_a = (word >> 16) & 1;
  top->rst_n_b = (word >> 17) & 1;
  top->ui_in_a = word & 0xFF;
  top->ui_in_b = (word >> 8) & 0xFF;
  top->ena = 1;
}

CHIP_EXPORT
uint64_t sim_step(void) {
  tick();
  last_pins = pins_word(top);
  return last_pins;
}

CHIP_EXPORT
int sim_run(uint32_t word, int n) {
  sim_input(word);
  for (int i = 0; i < n; i++) {
    const uint64_t pins = last_pins;
    const uint64_t ob_a = top->ob_a & OB_UI_MASK;
    const uint64_t ob_b = top->ob_b & OB_UI_MASK;
    sim_step();
    if (last_pins != pins || (top->ob_a & OB_UI_MASK) != ob_a || (top->ob_b & OB_UI_MASK) != ob_b) return i + 1;
  }
  return n;
}

CHIP_EXPORT
uint64_t sim_pins(void) { return last_pins; }

CHIP_EXPORT
uint64_t sim_ob_a(void) { return top->ob_a; }

CHIP_EXPORT
uint64_t sim_ob_b(void) { return top->ob_b; }

CHIP_EXPORT
int sim_version(void) { return 1; }

}  // extern "C"
