// SPDX-FileCopyrightText: 2026 2AMLogic
// SPDX-License-Identifier: Apache-2.0
//
// Plays signals into the chip's pins and reads its answer from its pins.
//   exam IMAGES [PAUSE] < signals > answers
// IMAGES: one line per engine, hex words. A signal is one line:
//   id settle first_level n t1 l1 t2 l2 ...     (times in clock cycles)
// The answer line is: id code cycle      (cycle since the start of play; code 0 = none
// by `settle` cycles after the last change). Each signal starts from reset and a full load.
// With PAUSE the chip is loaded once and never reset: the signals follow each other, each after
// PAUSE cycles without an edge, and engine 0 is listen.asm, whose codes are its own.
#include <cstdio>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>
#include "Vchip.h"
#include "verilated.h"
double sc_time_stamp() { return 0; }
static Vchip *d;
static void tick() { d->clk = 1; d->eval(); d->clk = 0; d->eval(); }
int main(int argc, char **argv) {
  std::vector<std::vector<int>> image;
  std::ifstream f(argv[1]);
  for (std::string line; std::getline(f, line);) {
    std::istringstream s(line); std::vector<int> w; int x;
    while (s >> std::hex >> x) w.push_back(x);
    image.push_back(w);
  }
  d = new Vchip; d->clk = 0;
  std::string id; long settle; int level, n;
  long pause = argc > 2 ? std::stol(argv[2]) : 0; bool loaded = false;
  while (std::cin >> id >> settle >> level >> n) {
    std::vector<std::pair<long, int>> ev(n);
    for (auto &e : ev) std::cin >> e.first >> e.second;
    if (!loaded) {
      d->ena = 1; d->uio_in = 0; d->ui_in = 0x80; d->rst_n = 0; d->eval();
      for (int i = 0; i < 3; i++) tick();
      d->rst_n = 1; tick();
      for (size_t e = 0; e < image.size(); e++)
        for (int w : image[e])
          for (int b = 15; b >= 0; b--) { d->ui_in = 0x80 | e << 2 | (w >> b & 1); tick(); }
    }
    loaded = pause;
    d->ui_in = 0; d->uio_in = level << 4;
    for (long i = 0; i < (pause ? pause : 200); i++) tick();
    if (d->uo_out) { fprintf(stderr, "%s: a name before the signal\n", id.c_str()); return 1; }
    long end = (n ? ev.back().first : 0) + settle, t = 0; int k = 0;
    for (; t < end && !d->uo_out; t++) {
      while (k < n && ev[k].first <= t) d->uio_in = ev[k++].second << 4;
      tick();
    }
    printf("%s %d %ld\n", id.c_str(), d->uo_out, t);
    fflush(stdout);
  }
}
