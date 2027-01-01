# Protocol switches through the watch chain (issue #886, DR 0034 section 5)

Host model (`classifier/watch.py`) at the 20 ns clock; 120 switches per pair, seeds in `switch_set.json`, numbers in `switch_results.json`. Regenerate with `python3 verification/classifier/switch_measure.py --write-switch`. `--check-switch` verifies the switch measurements and table. `--write` also remeasures steady traffic.

| switch | traces | old name held | rejection: seen | missed | median µs | 95th µs | acceptance: seen | missed | median µs | 95th µs |
|---|---|---|---|---|---|---|---|---|---|---|
| can to can | 120 | - | - | - | - | - | 36 | 84 | 180.7 | 2136.3 |
| can to uart | 120 | 55 | 8 | 47 | 9898.1 | 26260.8 | 29 | 91 | 5026.8 | 51001.2 |
| uart to can | 120 | 38 | 10 | 28 | 810.6 | 1434.5 | 42 | 78 | 262.5 | 2733.1 |
| uart to uart | 120 | - | - | - | - | - | 22 | 98 | 2606.8 | 63463.4 |

Wrong names on the switched traces: 45 of 357 committed names, over 480 traces.
Same protocol at a new rate (240 traces): 0 drops of a correctly held name after the switch. Rejections correcting an earlier wrong name: 1.

Steady traffic, seed 886002.

| steady traffic | traces | false rejections | simulated hours |
|---|---|---|---|
| steady-can-1000000 | 10 | 0 | 0.1667 |
| steady-can-125000 | 10 | 0 | 0.1667 |
| steady-can-500000 | 10 | 0 | 0.1667 |
| steady-uart-19200 | 10 | 0 | 0.1667 |
| steady-uart-38400 | 10 | 0 | 0.1667 |
| steady-uart-9600 | 10 | 0 | 0.1667 |

False rejections on steady traffic: 0 in 1.0000 h of simulated bus time (with none seen, the 95 % upper bound is about 3.0 per hour).
