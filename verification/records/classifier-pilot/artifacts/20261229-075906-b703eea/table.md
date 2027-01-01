Test split: 1400 traces. Errors = wrong + unknown. Mean over seeds [min, max].

| word budget | arm | most words used | wrong | unknown | error % | median time to decision, µs |
|---|---|---|---|---|---|---|
| 128 | compressed | 116 | 384.0 [271.0, 535.0] | 64.3 [15.0, 118.0] | 32.0 [27.8, 42.5] | 12.7 [9.1, 18.4] |
| 128 | direct | 116 | 414.0 [337.0, 501.0] | 62.6 [15.0, 90.0] | 34.0 [30.0, 39.0] | 11.8 [2.9, 16.1] |
| 128 | direct_rules | 116 | 396.5 [327.0, 473.0] | 60.0 [11.0, 107.0] | 32.6 [29.1, 36.3] | 13.2 [8.4, 20.7] |
| 128 | distilled | 116 | 395.8 [300.0, 594.0] | 65.1 [5.0, 140.0] | 32.9 [27.1, 42.8] | 12.1 [5.4, 21.2] |
| 256 | compressed | 236 | 354.0 [265.0, 429.0] | 69.3 [27.0, 132.0] | 30.2 [28.4, 33.7] | 13.2 [8.3, 20.1] |
| 256 | direct | 236 | 331.0 [259.0, 397.0] | 69.2 [39.0, 112.0] | 28.6 [25.1, 33.3] | 15.5 [12.6, 19.3] |
| 256 | direct_rules | 236 | 355.9 [302.0, 442.0] | 61.0 [16.0, 97.0] | 29.8 [25.2, 35.6] | 14.1 [10.1, 21.1] |
| 256 | distilled | 236 | 309.5 [223.0, 474.0] | 81.9 [37.0, 143.0] | 28.0 [25.2, 36.6] | 12.7 [8.6, 16.3] |

Differences in error rate, percentage points (negative: the first arm is better). Interval level 98.75 %; smallest difference of interest 2.

| words | comparison | mean | bootstrap (seeds and traces) | t (seeds only) | seed SD | seeds needed | traces needed | verdict |
|---|---|---|---|---|---|---|---|---|
| 128 | distilled - direct | -1.12 | [-4.41, +2.45] | [-5.48, +3.24] | 4.43 | 58 | 586 | unresolved |
| 128 | compressed - direct | -2.02 | [-5.59, +2.10] | [-6.93, +2.89] | 4.99 | 73 | 621 | unresolved |
| 256 | distilled - direct | -0.63 | [-3.70, +2.82] | [-4.31, +3.05] | 3.74 | 42 | 722 | unresolved |
| 256 | compressed - direct | +1.65 | [-1.21, +4.01] | [-1.31, +4.61] | 3.01 | 29 | 531 | unresolved |
| 128 | compressed - direct_rules | -0.59 | [-3.77, +3.34] | [-4.96, +3.79] | 4.44 | 59 | 315 | unresolved |
| 256 | compressed - direct_rules | +0.46 | [-2.04, +2.64] | [-2.10, +3.01] | 2.60 | 22 | 359 | unresolved |

Decision: **no-go** (counted effects: none).
