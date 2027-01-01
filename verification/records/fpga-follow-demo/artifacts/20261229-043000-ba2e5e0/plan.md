# Plan, written before the first run (2026-12-29T02:47:49Z)

Board pair 2, bitstream a4bbac8147bc82d5cb4e53f36d5ab69e2cd266c0bee20be365cb2ddfcfe1976e, firmware at 34888879db189d80721b4d218056922599803906.
Only `can_sender_step.hex` (Board A) and `can_peer.hex` (Board B) differ from record 20261228-232500-af2423f.
Three runs of 2,000 random switches between UART, CAN, I2C, SPI and WS2812, one second each on average, seeds 7601, 7602 and 7603.
A run that breaks off is kept, counted, and repeated once with seed + 100. Same rules and report script as that record.
