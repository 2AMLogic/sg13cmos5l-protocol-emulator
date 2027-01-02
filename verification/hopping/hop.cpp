// Two independent RTL chips. The host only programs A after cold boot.
// Trace lines: absolute ns, event, value. W packs B->A above A->B.
#include "Vhop_board.h"
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

enum class Route { direct, cross, can, serial, lowPads, swd, stereo, usb, envelope, pixel, mute };

struct Pair {
    Vhop_board a{"A"}, b{"B"};
    int64_t next_a = 0, next_b = 7101;  // ps, no coincident edges
    int64_t envelope_end = 0;
    int last = 255, status = 0, result = 0, talking = 0;
    Route route = Route::mute;
    bool capturing = false, check_result = false;

    void wires(int64_t t) {
        int tx = a.drive >> 4, rx = b.drive >> 4, uo = a.status;
        int out = 15, pads = (tx & rx) << 4 | 15;
        switch (route) {
        case Route::direct:
            out = tx;
            break;
        case Route::cross:  // UART / RS-485 TX, DE and noise
            out = 10 | (tx & 1) | ((tx & 2) << 1);
            pads = 0xbf | ((rx & 2) << 5);
            break;
        case Route::can:
            out = 11 | ((tx & rx & 2) << 1);
            pads = out << 4 | 15;
            break;
        case Route::serial:  // MIDI and DMX
            out = 11 | ((uo & 1) << 2);
            break;
        case Route::lowPads: // PS/2 and 1-Wire
            out = (a.drive & 12) | 3;
            pads = 0xf3 | (out & rx & 12);
            break;
        case Route::swd: // SWDIO on W2, SWCLK on W3
            out = 3 | ((a.drive & 8) >> 1) | ((a.drive & 4) << 1);
            pads = 0xf3 | ((rx & out & 4) << 1) | ((out & 8) >> 1);
            break;
        case Route::stereo:
            out = 1 | ((uo >> 4) & 14);
            break;
        case Route::usb:
            out = 12 | (uo & 3);
            break;
        case Route::pixel:
            out = 11 | ((uo >> 5) & 4);
            break;
        case Route::envelope: // active-low NEC receiver, bridge carrier gaps
            if (uo & 128) envelope_end = t + 1000 * 20000;
            out = t < envelope_end ? 11 : 15;
            break;
        case Route::mute:
            break;
        }
        a.pads = pads;
        b.pads = (out & rx) << 4 | 15;  // always DIRECT, no side channel
        int packed = (b.miso_oe << 8) | (rx << 4) | out;
        if (capturing && last != packed)
            std::cout << t / 1000 << " W " << packed << '\n';
        last = packed;
    }

    // Advance by an integral number of A cycles. At each edge settle
    // outputs before advancing to the next edge of either clock.
    void cycles(int n) {
        const auto end = next_a + n * 20000LL;
        while (next_a < end || next_b < end) {
            bool is_a = next_a < next_b;
            auto &chip = is_a ? a : b;
            auto &next = is_a ? next_a : next_b;
            chip.clk ^= 1;
            chip.eval();
            if (chip.clk) {
                wires(next);
                if (!is_a && capturing) {
                    if (b.verdict)
                        std::cout << next / 1000 << " M " << int(b.verdict) << '\n';
                    if (talking != b.talking) {
                        talking = b.talking;
                        std::cout << next / 1000 << " T " << talking << '\n';
                    }
                    if (status != b.status) {
                        status = b.status;
                        std::cout << next / 1000 << " B " << status << '\n';
                    }
                } else if (is_a && check_result && result != a.status) {
                    result = a.status;
                    if (result) std::cout << next / 1000 << " A " << result << '\n';
                }
            }
            next += is_a ? 10000 : 9990;
        }
    }

    void boot() {
        a.clk = b.clk = a.rst_n = b.rst_n = a.flash_en = a.wr = 0;
        b.ui = 0x20;
        b.flash_en = b.wr = 1;
        a.ui = 0;
        a.pads = b.pads = 255;
        a.eval();
        b.eval();
        // Stage one byte on each B posedge while both chips are reset.
        for (int i = 0; i < 8192; ++i) {
            int byte;
            if (!(std::cin >> byte)) throw std::runtime_error("short flash");
            b.addr = i;
            b.data = byte;
            cycles(1);
        }
        b.wr = 0;
        b.rst_n = 1;
        cycles(200000);
        if (!b.listening || b.status) throw std::runtime_error("B failed to boot");
        capturing = true;
    }

    void send(const std::vector<int>& words, Route path, int dwell, bool judge) {
        a.ui = 128;
        cycles(10);
        a.rst_n = 1;
        cycles(1);
        for (int word : words) {
            for (int bit = 15; bit >= 0; --bit) {
                a.ui = 128 | ((word >> bit) & 1);
                cycles(1);
            }
        }
        a.ui = 0;
        cycles(5); // MODE drop, fetch, allow legacy UO senders to set idle
        route = path;
        result = 0;
        check_result = judge;
        cycles(dwell);
        route = Route::mute;
        check_result = false;
        a.rst_n = 0;
        cycles(200); // release in this window, never charge it to the next
    }
};

int main() {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);
    Pair pair;
    pair.boot();
    std::string kind;
    int path, dwell, repeat, judge, length;
    while (std::cin >> kind >> path >> dwell >> repeat >> judge >> length) {
        std::vector<int> words(length);
        for (int& w : words)
            if (!(std::cin >> w)) throw std::runtime_error("short program");
        std::cout << pair.next_a / 1000 << " S " << kind << '\n';
        if (!length) pair.cycles(dwell);
        else for (int i = 0; i < repeat; ++i)
            pair.send(words, static_cast<Route>(path), dwell, judge);
    }
    std::cout << pair.next_a / 1000 << " E 0\n";
}
