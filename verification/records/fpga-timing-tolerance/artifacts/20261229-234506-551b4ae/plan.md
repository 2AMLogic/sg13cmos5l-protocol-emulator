# Plan, written before the first run

Board pair 2. S.6 image, sha256 `91ff4438f1fcf051717f7c760c01815d9ddb0de72d3716d34f09c020f153a3d0`, on both boards in volatile memory.
Code and firmware at revision `551b4aeb0201fd227f3f2055a49d3beb2f9af78d`. No firmware image differs from the S.5 runs, only the chip does.
Rules, settings and seeds are those of the S.5 records, so the two chips can be compared.

1. Two-board I2C and SWD transactions: all 12 cases once, then a second grading from the saved traces.
2. Clock difference: three repeats.
3. Classifier exam: framed signals (seed 7510, 60 repetitions), UART without pauses (seed 7512, 100), raw WS2812 (seed 7511, 200).
4. Timing sweep: 87 settings, 30 repetitions, 2 s, seed 6021.
5. Follow demo: three runs of 2,000 switches, one second each on average, seeds 7601, 7602 and 7603.
6. CAN acknowledge: 21 batches of 25 rounds, no batch repeated. A stop caused by the network connection to a board is listed as such and is not a CAN result; every completed round counts.

Every run counts. In 3 to 5, a run that breaks off is kept and repeated once.
