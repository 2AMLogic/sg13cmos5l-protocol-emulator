# Plan, written before the first run

Board pair 2. Final S.6 image with the corrected bridge, sha256 `58905641efd45bb1ef44d329cc4dec31a4fcabaa05a8bb6f61d1b6676e40a408`, on both boards in volatile memory.
Firmware images are byte for byte those of the earlier S.6 runs. The bridge and the bench software changed.
Rules, settings and seeds are those of the earlier S.6 and S.5 records, so the results can be compared.

0. Pin-change recorders: 20 runs on each board, then one run of a wrong program that the grader must reject.
1. Two-board I2C and SWD transactions: all 12 cases once, then a second grading from the saved traces.
2. Clock difference: three repeats.
3. Classifier exam: framed signals (seed 7510, 60 repetitions), UART without pauses (seed 7512, 100), raw WS2812 (seed 7511, 200).
4. Timing sweep: 87 settings, 30 repetitions, 2 s, seed 6021.
5. Follow demo: three runs of 2,000 switches, one second each on average, seeds 7601, 7602 and 7603.
6. CAN acknowledge: 21 batches of 25 rounds, no batch repeated. A stop caused by the network connection to a board is listed as such and is not a CAN result; every completed round counts.

Every run counts. In 3 to 5, a run that breaks off is kept and repeated once.
