// Serial-load the actual Tiny Tapeout top. Read integer test vectors from
// rtl.py and stream back only changes at the external pins, including OE.
#include "Vchip.h"
#include "verilated.h"
#include <cstdint>
#include <iostream>
#include <string>

int main(int argc, char **argv) {
    VerilatedContext context;
    context.commandArgs(argc, argv);
    Vchip dut(&context);
    const auto clock = [&]() {
        dut.clk = 0;
        dut.eval();
        context.timeInc(10);
        dut.clk = 1;
        dut.eval();
        context.timeInc(10);
    };
    unsigned words, changes;
    uint64_t cycles;
    if (!(std::cin >> words >> cycles >> changes) || words > 1024 || words == 0)
        return 1;

    dut.ena = 1;
    dut.rst_n = 0;
    dut.ui_in = 128;
    dut.uio_in = 0;
    for (int i = 0; i < 10; ++i) clock();
    dut.rst_n = 1;
    clock();
    for (unsigned i = 0; i < words; ++i) {
        unsigned word;
        if (!(std::cin >> word) || word > 65535) return 1;
        for (int j = 15; j >= 0; --j) {
            dut.ui_in = 128 | ((word >> j) & 1);
            clock();
        }
    }
    // The Icepi bridge holds MODE for two more clocks to read PM_CRC
    // (ST_EXEC_CRC_LO, ST_EXEC_CRC_HI). The free-running CYC includes both.
    if (argc == 2 && std::string(argv[1]) == "+icp2") {
        dut.ui_in = 128;
        clock();
        dut.ui_in = 130;
        clock();
    }
    dut.ui_in = 0;
    clock();
    uint64_t next = 0;
    unsigned ui = 0, io = 0;
    int previous = -1;
    for (uint64_t edge = 0; edge <= cycles; ++edge) {
        if (edge) clock();
        int pins = (dut.uo_out << 16) | (dut.uio_out << 8) | dut.uio_oe;
        if (pins != previous) {
            std::cout << edge << " " << pins << "\n";
            previous = pins;
        }
        // Apply each stimulus before the specified rising edge.
        while (next <= edge + 1) {
            dut.ui_in = ui;
            dut.uio_in = io;
            if (!changes) {
                next = cycles + 2;
                break;
            }
            if (!(std::cin >> next >> ui >> io)) return 1;
            --changes;
        }
    }
    dut.final();
}
