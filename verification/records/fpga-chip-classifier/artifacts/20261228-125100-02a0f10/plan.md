Rules fixed before the run, 2026-12-28T11:10:55Z. Commit ea2723705d861d83e4e396de27bd117cc2468c49, bitstream 0d21dbd8, variants.json 387d9511 (the 87 settings of the timing sweep).
Pair 2. Board B: listen.asm and the three classifier programs of that commit, loaded once and never touched again. Board A: every setting 60 times in random order, never the same protocol twice in a row, 30 ms of silence before each, 30 ms of signal, seed 7100.
Counted per setting: right name, wrong name, unknown, no answer, time from the first edge to the name. Every signal counts.
Known before: the link repeats levels in 480 ns frames, so WS2812 does not arrive as WS2812; its rows describe the link, not the chip. Trials: seed 7000, 2 per setting, with the earlier tables (led to the unanswered I2C addresses in training).
WS2812 over the raw wire, rules fixed 2026-12-28T11:30:57Z: commit 91407cd0af1524faa40cbe51778e827205f7a925, bitstream a4bbac8147bc82d5cb4e53f36d5ab69e2cd266c0bee20be365cb2ddfcfe1976e, 11 settings x 200, seed 7200, same counting.

Final runs, rules fixed 2026-12-28T11:44:24Z: commit c605d01855b27193d778a39c437f12ffcf827077, bitstream a4bbac8147bc82d5cb4e53f36d5ab69e2cd266c0bee20be365cb2ddfcfe1976e (both boards).
Exam in simulation: seed chip-exam-3, 4,200 signals, never used before. Boards: seed 7300, the 76 UART, CAN, I2C and SPI settings x 60 over the framed link; seed 7301, the 11 WS2812 settings x 200 over the raw wire. 30 ms silence, 30 ms signal. Every signal counts. The earlier runs (7000, 7100, 7200, chip-exam-1, chip-exam-2) led to changes and are not results of this version.
Expected: WS2812 slower than about 125 % of its bit time is no longer WS2812 and should be unknown.
