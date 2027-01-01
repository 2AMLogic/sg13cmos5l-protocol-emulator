Rules fixed before the runs, 2026-12-29T01:34:15Z. Commit e69275bcdca4057b6faeb0676b5441a6a104d506, bitstream a4bbac8147bc82d5cb4e53f36d5ab69e2cd266c0bee20be365cb2ddfcfe1976e on both boards (pair 2).
Why: the first tables of the classifier failed in simulation on UART bytes sent without pauses. New tables, same chip design.
Board B: listen.asm and the three classifier programs of that commit, loaded once per run and not touched during it. Board A: 30 ms of silence, then 30 ms of signal. Every signal counts: right name, wrong name, unknown, no answer, time from the first edge to the name.
1. framed: the 76 UART, CAN, I2C and SPI settings of record 20261228-125100-02a0f10 x 60, seed 7400.
2. gapless: the 16 settings of gapless_uart.py x 100, seed 7402.
3. raw-ws2812: the 11 WS2812 settings x 200 over the raw wire, seed 7401. Slower than about 125 % of the bit time is outside the standard and should be unknown.
4. gapless-old-tables: run 2 again, same seed, with classifier_decide.hex of commit 9e5df471e on Board B, for comparison only.
