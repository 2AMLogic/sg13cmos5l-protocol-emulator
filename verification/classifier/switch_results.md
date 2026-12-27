# Protocol switches through the watch chain (issue #886, DR 0034 section 5)

Host model (`classifier/watch.py`) at the 20 ns clock; 120 switches per pair, seeds in `switch_set.json`, numbers in `switch_results.json`. Regenerate with `python3 verification/classifier/switch_measure.py --write`; `--check-switch` (the switch set) is in lint, `--check` (everything, about a quarter of an hour) is a local run. No RTL was involved in this table.

| switch | traces | time to rejection: defined | median µs | 95th µs | time to acceptance: defined | median µs | 95th µs |
|---|---|---|---|---|---|---|---|
| can to can | 120 | 0 | n/a | n/a | 30 | 213.9 | 2135.9 |
| can to uart | 120 | 8 | 9897.4 | 26260.0 | 29 | 5026.4 | 51001.0 |
| uart to can | 120 | 10 | 809.8 | 1433.8 | 39 | 325.4 | 4045.0 |
| uart to uart | 120 | 0 | n/a | n/a | 22 | 2606.3 | 63462.9 |

Wrong names on the switched traces: 45 of 348 committed names, over 480 traces.
Same protocol at a new rate (240 traces): 0 drops of a correctly held name after the switch, 1 rejections correcting an earlier wrong name.

| steady traffic | traces | false rejections | simulated hours |
|---|---|---|---|
| steady-can-1000000 | 2 | 0 | 0.0333 |
| steady-can-125000 | 2 | 0 | 0.0333 |
| steady-can-500000 | 2 | 0 | 0.0333 |
| steady-uart-19200 | 2 | 0 | 0.0333 |
| steady-uart-38400 | 2 | 0 | 0.0333 |
| steady-uart-9600 | 2 | 0 | 0.0333 |

False rejections on steady traffic: 0 in 0.2000 h of simulated bus time (with none seen, the 95 % upper bound is about 15.0 per hour).

The steady-traffic rows were **not** regenerated after the review of #886: they come from the earlier supervisor model and the earlier scorer (at most one drop per trace). `--check` does not reproduce them until rerun.
