# Protocol switches through the watch chain (issue #886, DR 0034 section 5)

Host model (`classifier/watch.py`) at the 20 ns clock; 120 switches per pair, seeds in `switch_set.json`, numbers in `switch_results.json`. Regenerate with `python3 verification/classifier/switch_measure.py --write-switch`. `--check-switch` verifies the switch measurements and table. `--write` also remeasures steady traffic.

| switch | traces | time to rejection: defined | median µs | 95th µs | time to acceptance: defined | median µs | 95th µs |
|---|---|---|---|---|---|---|---|
| can to can | 120 | 0 | n/a | n/a | 36 | 180.7 | 2136.3 |
| can to uart | 120 | 8 | 9898.1 | 26260.8 | 29 | 5026.8 | 51001.2 |
| uart to can | 120 | 10 | 810.6 | 1434.5 | 42 | 262.5 | 2733.1 |
| uart to uart | 120 | 0 | n/a | n/a | 22 | 2606.8 | 63463.4 |

Wrong names on the switched traces: 45 of 357 committed names, over 480 traces.
Same protocol at a new rate (240 traces): 0 drops of a correctly held name after the switch. Rejections correcting an earlier wrong name: 1.

**Historical steady traffic.** These rows were measured at `e8dd8e303` using `score.false_rejections (at most one drop per trace)`. They describe that revision only.

| steady traffic | traces | false rejections | simulated hours |
|---|---|---|---|
| steady-can-1000000 | 2 | 0 | 0.0333 |
| steady-can-125000 | 2 | 0 | 0.0333 |
| steady-can-500000 | 2 | 0 | 0.0333 |
| steady-uart-19200 | 2 | 0 | 0.0333 |
| steady-uart-38400 | 2 | 0 | 0.0333 |
| steady-uart-9600 | 2 | 0 | 0.0333 |

False rejections on steady traffic: 0 in 0.2000 h of simulated bus time (with none seen, the 95 % upper bound is about 15.0 per hour).
