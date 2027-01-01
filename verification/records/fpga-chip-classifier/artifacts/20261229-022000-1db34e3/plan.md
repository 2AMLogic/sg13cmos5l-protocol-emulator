Rules fixed before the runs, 2026-12-29T02:08:43Z. Commit 1db34e37b (third version of the tables), bitstream a4bbac8147bc82d5cb4e53f36d5ab69e2cd266c0bee20be365cb2ddfcfe1976e on both boards (pair 2).
Board B: listen.asm and the three classifier programs of that commit, loaded once per run and not touched during it. Board A: 30 ms of silence, then 30 ms of signal. Every signal counts: right name, wrong name, unknown, no answer, time from the first edge to the name.
1. framed: the 76 UART, CAN, I2C and SPI settings of record 20261228-125100-02a0f10 x 60, seed 7500.
2. gapless: the 16 settings of gapless_uart.py x 100, seed 7502.
3. raw-ws2812: the 11 WS2812 settings x 200 over the raw wire, seed 7501. Slower than about 125 % of the bit time is outside the standard and should be unknown.
Known before: seeds 7400 to 7402 ran the second version of the tables, which missed most CAN and WS2812 signals. The senders of these runs, simulated, were used to choose the settings of the third version, so these runs show that the chip does what the model said; they are not an exam on unseen devices.
