## Unattended, both complete runs: formal2-pair1, formal-pair2

Runs 2 (finished 2), slots 1500, link errors 5374, hours 4.16

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 218 | 13 | 205 | 0 | 0 | 0 | 10.64 / 14.65 / 16.41 | 12.62 / 16.66 / 18.27 | 0 | 1900225 / 3 |
| can | 220 | 9 | 211 | 0 | 0 | 2 | 10.35 / 18.21 / 21.91 | 12.45 / 20.29 / 23.99 | 0 | 1215243 / 132 |
| i2c | 216 | 17 | 199 | 0 | 0 | 0 | 0.74 / 0.84 / 0.85 | 2.31 / 2.31 / 2.43 | 0 | 2561094 / 653 |
| spi | 201 | 6 | 195 | 0 | 0 | 0 | 0.53 / 0.68 / 3.56 | 1.75 / 1.87 / 4.77 | 0 | 16577602 / 1186 |
| ws2812 | 229 | 15 | 214 | 0 | 0 | 0 | 0.65 / 0.65 / 0.74 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.31, 95% 7.58, worst 16.43 (n = 1022)

noise: 208 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 208 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('formal2-pair1.jsonl', 165, 4512.243, 2, 14), ('formal2-pair1.jsonl', 179, 8632.368, 2, 14), ('formal2-pair1.jsonl', 252, 5933.627, 2, 14), ('formal2-pair1.jsonl', 282, 1834.384, 8, 10), ('formal2-pair1.jsonl', 307, 4575.196, 2, 14), ('formal2-pair1.jsonl', 331, 7678.006, 8, 12), ('formal2-pair1.jsonl', 338, 6206.269, 8, 12), ('formal2-pair1.jsonl', 392, 2473.457, 2, 14), ('formal2-pair1.jsonl', 418, 5609.434, 2, 14), ('formal2-pair1.jsonl', 481, 415.591, 2, 14), ('formal2-pair1.jsonl', 697, 2796.898, 8, 10), ('formal2-pair1.jsonl', 703, 1595.167, 2, 14)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 9.48 / 18.59 / 21.91 (54) | 0.74 / 0.84 / 0.84 (47) | 0.53 / 0.60 / 0.60 (38) | 0.65 / 0.65 / 0.65 (66) |
| can | 10.64 / 14.04 / 15.60 (55) | - | 0.74 / 0.83 / 0.84 (47) | 0.53 / 0.60 / 0.60 (61) | 0.65 / 0.65 / 0.65 (47) |
| i2c | 11.43 / 14.84 / 15.68 (45) | 11.27 / 17.80 / 18.21 (52) | - | 0.53 / 3.33 / 3.56 (48) | 0.65 / 0.65 / 0.65 (54) |
| spi | 10.03 / 14.07 / 16.41 (50) | 10.47 / 18.27 / 19.08 (52) | 0.74 / 0.83 / 0.85 (47) | - | 0.65 / 0.74 / 0.74 (46) |
| ws2812 | 10.03 / 14.06 / 15.46 (55) | 8.62 / 18.63 / 19.08 (53) | 0.83 / 0.84 / 0.84 (57) | 0.58 / 0.60 / 0.90 (48) | - |
| no name | - | - | 0.41 / 0.41 / 0.41 (1) | - | 0.39 / 0.39 / 0.39 (1) |

Pair cells: name time in ms, median / 95% / worst (switches).


## Unattended, pair 1, broken off after 440 slots: formal-pair1

Runs 1 (finished 0), slots 440, link errors 3087, hours 1.22

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 71 | 5 | 66 | 0 | 0 | 0 | 10.78 / 14.06 / 14.87 | 12.62 / 16.66 / 17.47 | 0 | 600758 / 3 |
| can | 56 | 3 | 53 | 0 | 0 | 0 | 8.96 / 16.81 / 17.80 | 11.06 / 18.91 / 20.24 | 0 | 315204 / 44 |
| i2c | 58 | 2 | 56 | 0 | 0 | 0 | 0.74 / 0.84 / 0.84 | 2.31 / 2.31 / 2.31 | 0 | 691278 / 342 |
| spi | 56 | 3 | 53 | 0 | 0 | 0 | 0.53 / 0.60 / 0.68 | 1.75 / 1.81 / 1.87 | 0 | 4558576 / 607 |
| ws2812 | 61 | 5 | 56 | 0 | 0 | 0 | 0.65 / 0.65 / 0.74 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.31, 95% 6.00, worst 11.35 (n = 283)

noise: 77 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 61 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('formal-pair1.jsonl', 39, 895.157, 8, 10), ('formal-pair1.jsonl', 50, 6435.683, 7, 12), ('formal-pair1.jsonl', 174, 6494.665, 8, 10), ('formal-pair1.jsonl', 249, 6439.938, 2, 14)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 9.87 / 16.47 / 16.81 (20) | 0.74 / 0.84 / 0.84 (17) | 0.59 / 0.60 / 0.60 (15) | 0.65 / 0.65 / 0.65 (14) |
| can | 10.03 / 14.87 / 14.87 (18) | - | 0.73 / 0.83 / 0.83 (14) | 0.53 / 0.53 / 0.53 (9) | 0.65 / 0.65 / 0.65 (12) |
| i2c | 10.83 / 13.26 / 13.26 (12) | 8.52 / 17.80 / 17.80 (12) | - | 0.53 / 0.60 / 0.60 (18) | 0.65 / 0.65 / 0.65 (14) |
| spi | 10.78 / 14.87 / 14.87 (17) | 7.25 / 15.49 / 15.49 (10) | 0.74 / 0.81 / 0.81 (10) | - | 0.65 / 0.74 / 0.74 (16) |
| ws2812 | 10.80 / 13.23 / 13.23 (18) | 8.63 / 15.49 / 15.49 (11) | 0.83 / 0.84 / 0.84 (15) | 0.53 / 0.68 / 0.68 (11) | - |
| no name | 4.38 / 4.38 / 4.38 (1) | - | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## Live, both pairs: live-pair1, live-pair2

Runs 2 (finished 2), slots 40, link errors 965, hours 0.67

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 9 | 0 | 9 | 0 | 0 | 0 | 10.78 / 14.06 / 14.06 | 12.62 / 16.66 / 16.66 | 0 | 467855 / 3 |
| can | 5 | 0 | 5 | 0 | 0 | 0 | 6.36 / 8.96 / 8.96 | 8.44 / 11.41 / 11.41 | 0 | 186376 / 22 |
| i2c | 4 | 0 | 4 | 0 | 0 | 0 | 0.74 / 0.81 / 0.81 | 2.31 / 2.31 / 2.31 | 0 | 291342 / 27 |
| spi | 6 | 0 | 6 | 0 | 0 | 0 | 0.53 / 3.09 / 3.09 | 1.75 / 4.28 / 4.28 | 0 | 2751673 / 195 |
| ws2812 | 4 | 0 | 4 | 0 | 0 | 0 | 0.65 / 0.65 / 0.65 | one way | - | - |

Old name dropped after the first new edge, ms: median 1.64, 95% 6.80, worst 8.38 (n = 28)

noise: 8 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 4 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('live-pair1.jsonl', 2, 14743.365, 2, 14)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 6.36 / 8.96 / 8.96 (4) | 0.81 / 0.81 / 0.81 (1) | 0.53 / 0.60 / 0.60 (3) | - |
| can | 10.02 / 10.82 / 10.82 (2) | - | - | 0.53 / 0.59 / 0.59 (2) | 0.65 / 0.65 / 0.65 (2) |
| i2c | 10.02 / 10.80 / 10.80 (2) | - | - | 3.09 / 3.09 / 3.09 (1) | 0.65 / 0.65 / 0.65 (1) |
| spi | 10.00 / 10.00 / 10.00 (1) | - | 0.74 / 0.74 / 0.74 (3) | - | 0.65 / 0.65 / 0.65 (1) |
| ws2812 | 10.78 / 14.06 / 14.06 (4) | 4.89 / 4.89 / 4.89 (1) | - | - | - |
| no name | - | - | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## Fast run, both pairs: pairs-pair1, pairs-pair2

Runs 2 (finished 2), slots 3000, link errors 1166, hours 0.83

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 595 | 0 | 595 | 0 | 0 | 0 | 10.81 / 14.84 / 18.91 | 13.43 / 17.47 / 21.50 | 0 | 517327 / 0 |
| can | 600 | 0 | 600 | 0 | 0 | 0 | 9.54 / 18.26 / 20.78 | 11.97 / 20.68 / 22.85 | 0 | 332880 / 31 |
| i2c | 610 | 0 | 610 | 0 | 0 | 0 | 0.74 / 0.84 / 0.85 | 2.31 / 2.31 / 2.43 | 0 | 728959 / 179 |
| spi | 596 | 0 | 596 | 0 | 0 | 0 | 0.59 / 0.90 / 3.81 | 1.81 / 2.11 / 5.01 | 0 | 4945704 / 331 |
| ws2812 | 599 | 0 | 599 | 0 | 0 | 0 | 0.65 / 0.65 / 0.83 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.39, 95% 7.37, worst 15.30 (n = 2999)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('pairs-pair1.jsonl', 606, 873.48, 7, 10)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 10.80 / 18.62 / 20.78 (144) | 0.81 / 0.83 / 0.84 (176) | 0.59 / 0.60 / 0.90 (131) | 0.65 / 0.65 / 0.65 (145) |
| can | 10.83 / 14.07 / 16.41 (139) | - | 0.74 / 0.83 / 0.85 (146) | 0.53 / 0.60 / 0.89 (148) | 0.65 / 0.65 / 0.65 (166) |
| i2c | 10.83 / 15.65 / 18.91 (146) | 9.48 / 18.62 / 19.13 (170) | - | 0.53 / 3.51 / 3.81 (161) | 0.65 / 0.65 / 0.74 (132) |
| spi | 10.03 / 14.07 / 17.29 (145) | 9.40 / 17.83 / 18.73 (142) | 0.74 / 0.83 / 0.85 (153) | - | 0.65 / 0.74 / 0.83 (156) |
| ws2812 | 10.72 / 14.07 / 16.41 (165) | 9.01 / 18.15 / 19.53 (143) | 0.83 / 0.84 / 0.84 (135) | 0.60 / 0.60 / 0.90 (156) | - |
| no name | - | 4.38 / 4.38 / 4.38 (1) | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## Hold test, pair 1: hold-pair1

Runs 1 (finished 1), slots 240, link errors 3990, hours 1.99

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 120 | 0 | 120 | 0 | 0 | 0 | 9.81 / 13.85 / 15.68 | 11.82 / 15.85 / 18.27 | 0 | 3032650 / 9 |
| can | 120 | 0 | 120 | 0 | 0 | 16 | 10.07 / 19.26 / 21.91 | 12.48 / 21.37 / 23.99 | 0 | 2024978 / 617 |
| i2c | 0 | 0 | 0 | 0 | 0 | 0 | - / - / - | - / - / - | 0 | 0 / 0 |
| spi | 0 | 0 | 0 | 0 | 0 | 0 | - / - / - | - / - / - | 0 | 0 / 0 |
| ws2812 | 0 | 0 | 0 | 0 | 0 | 0 | - / - / - | one way | - | - |

Old name dropped after the first new edge, ms: median 4.13, 95% 10.30, worst 16.43 (n = 239)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('hold-pair1.jsonl', 11, 16946.78, 8, 10), ('hold-pair1.jsonl', 12, 11742.716, 8, 12), ('hold-pair1.jsonl', 50, 15527.266, 9, 12), ('hold-pair1.jsonl', 52, 20952.501, 7, 12), ('hold-pair1.jsonl', 68, 15563.371, 8, 12), ('hold-pair1.jsonl', 126, 450.242, 8, 12), ('hold-pair1.jsonl', 168, 20613.536, 8, 12), ('hold-pair1.jsonl', 186, 26047.855, 8, 12)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 10.07 / 19.82 / 21.91 (119) | - | - | - |
| can | 9.81 / 13.85 / 15.68 (120) | - | - | - | - |
| i2c | - | - | - | - | - |
| spi | - | - | - | - | - |
| ws2812 | - | - | - | - | - |
| no name | - | 4.37 / 4.37 / 4.37 (1) | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## Hold test, pair 2: hold-pair2

Runs 1 (finished 1), slots 240, link errors 226, hours 1.99

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 120 | 0 | 120 | 0 | 0 | 0 | 10.03 / 14.07 / 17.29 | 12.62 / 16.66 / 19.89 | 0 | 3115886 / 2 |
| can | 120 | 0 | 120 | 0 | 0 | 0 | 9.92 / 18.44 / 20.17 | 12.22 / 20.87 / 22.25 | 0 | 1964904 / 28 |
| i2c | 0 | 0 | 0 | 0 | 0 | 0 | - / - / - | - / - / - | 0 | 0 / 0 |
| spi | 0 | 0 | 0 | 0 | 0 | 0 | - / - / - | - / - / - | 0 | 0 / 0 |
| ws2812 | 0 | 0 | 0 | 0 | 0 | 0 | - / - / - | one way | - | - |

Old name dropped after the first new edge, ms: median 4.36, 95% 10.48, worst 14.70 (n = 239)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): []

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 9.95 / 18.44 / 20.17 (119) | - | - | - |
| can | 10.03 / 14.07 / 17.29 (120) | - | - | - | - |
| i2c | - | - | - | - | - |
| spi | - | - | - | - | - |
| ws2812 | - | - | - | - | - |
| no name | - | 3.99 / 3.99 / 3.99 (1) | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## formal-pair1: formal-pair1

Runs 1 (finished 0), slots 440, link errors 3087, hours 1.22

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 71 | 5 | 66 | 0 | 0 | 0 | 10.78 / 14.06 / 14.87 | 12.62 / 16.66 / 17.47 | 0 | 600758 / 3 |
| can | 56 | 3 | 53 | 0 | 0 | 0 | 8.96 / 16.81 / 17.80 | 11.06 / 18.91 / 20.24 | 0 | 315204 / 44 |
| i2c | 58 | 2 | 56 | 0 | 0 | 0 | 0.74 / 0.84 / 0.84 | 2.31 / 2.31 / 2.31 | 0 | 691278 / 342 |
| spi | 56 | 3 | 53 | 0 | 0 | 0 | 0.53 / 0.60 / 0.68 | 1.75 / 1.81 / 1.87 | 0 | 4558576 / 607 |
| ws2812 | 61 | 5 | 56 | 0 | 0 | 0 | 0.65 / 0.65 / 0.74 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.31, 95% 6.00, worst 11.35 (n = 283)

noise: 77 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 61 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('formal-pair1.jsonl', 39, 895.157, 8, 10), ('formal-pair1.jsonl', 50, 6435.683, 7, 12), ('formal-pair1.jsonl', 174, 6494.665, 8, 10), ('formal-pair1.jsonl', 249, 6439.938, 2, 14)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 9.87 / 16.47 / 16.81 (20) | 0.74 / 0.84 / 0.84 (17) | 0.59 / 0.60 / 0.60 (15) | 0.65 / 0.65 / 0.65 (14) |
| can | 10.03 / 14.87 / 14.87 (18) | - | 0.73 / 0.83 / 0.83 (14) | 0.53 / 0.53 / 0.53 (9) | 0.65 / 0.65 / 0.65 (12) |
| i2c | 10.83 / 13.26 / 13.26 (12) | 8.52 / 17.80 / 17.80 (12) | - | 0.53 / 0.60 / 0.60 (18) | 0.65 / 0.65 / 0.65 (14) |
| spi | 10.78 / 14.87 / 14.87 (17) | 7.25 / 15.49 / 15.49 (10) | 0.74 / 0.81 / 0.81 (10) | - | 0.65 / 0.74 / 0.74 (16) |
| ws2812 | 10.80 / 13.23 / 13.23 (18) | 8.63 / 15.49 / 15.49 (11) | 0.83 / 0.84 / 0.84 (15) | 0.53 / 0.68 / 0.68 (11) | - |
| no name | 4.38 / 4.38 / 4.38 (1) | - | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## formal2-pair1: formal2-pair1

Runs 1 (finished 1), slots 750, link errors 5099, hours 2.08

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 112 | 6 | 106 | 0 | 0 | 0 | 10.78 / 14.06 / 16.41 | 12.62 / 16.66 / 18.27 | 0 | 988310 / 3 |
| can | 112 | 3 | 109 | 0 | 0 | 2 | 10.47 / 17.80 / 21.91 | 12.89 / 20.24 / 23.99 | 0 | 608911 / 119 |
| i2c | 105 | 6 | 99 | 0 | 0 | 0 | 0.74 / 0.84 / 0.85 | 2.31 / 2.31 / 2.43 | 0 | 1246369 / 600 |
| spi | 108 | 3 | 105 | 0 | 0 | 0 | 0.53 / 0.60 / 3.47 | 1.75 / 1.81 / 4.65 | 0 | 8922561 / 1062 |
| ws2812 | 117 | 7 | 110 | 0 | 0 | 0 | 0.65 / 0.65 / 0.74 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.31, 95% 7.62, worst 16.43 (n = 528)

noise: 97 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 99 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('formal2-pair1.jsonl', 165, 4512.243, 2, 14), ('formal2-pair1.jsonl', 179, 8632.368, 2, 14), ('formal2-pair1.jsonl', 252, 5933.627, 2, 14), ('formal2-pair1.jsonl', 282, 1834.384, 8, 10), ('formal2-pair1.jsonl', 307, 4575.196, 2, 14), ('formal2-pair1.jsonl', 331, 7678.006, 8, 12), ('formal2-pair1.jsonl', 338, 6206.269, 8, 12), ('formal2-pair1.jsonl', 392, 2473.457, 2, 14), ('formal2-pair1.jsonl', 418, 5609.434, 2, 14), ('formal2-pair1.jsonl', 481, 415.591, 2, 14), ('formal2-pair1.jsonl', 697, 2796.898, 8, 10), ('formal2-pair1.jsonl', 703, 1595.167, 2, 14)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 10.53 / 17.39 / 21.91 (25) | 0.74 / 0.84 / 0.84 (26) | 0.59 / 0.60 / 0.60 (23) | 0.65 / 0.65 / 0.65 (32) |
| can | 10.78 / 13.26 / 13.85 (24) | - | 0.74 / 0.83 / 0.83 (25) | 0.53 / 0.60 / 0.60 (30) | 0.65 / 0.65 / 0.65 (29) |
| i2c | 11.43 / 14.84 / 14.84 (24) | 11.78 / 17.80 / 18.21 (26) | - | 0.53 / 3.33 / 3.47 (24) | 0.65 / 0.65 / 0.65 (25) |
| spi | 10.62 / 14.87 / 16.41 (28) | 10.47 / 18.15 / 19.07 (29) | 0.74 / 0.85 / 0.85 (24) | - | 0.65 / 0.65 / 0.74 (24) |
| ws2812 | 10.03 / 13.85 / 15.46 (30) | 8.04 / 17.72 / 18.63 (29) | 0.81 / 0.84 / 0.84 (23) | 0.58 / 0.60 / 0.60 (28) | - |
| no name | - | - | 0.41 / 0.41 / 0.41 (1) | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## formal-pair2: formal-pair2

Runs 1 (finished 1), slots 750, link errors 275, hours 2.08

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 106 | 7 | 99 | 0 | 0 | 0 | 10.03 / 14.65 / 15.68 | 12.62 / 16.66 / 18.27 | 0 | 911915 / 0 |
| can | 108 | 6 | 102 | 0 | 0 | 0 | 9.95 / 18.27 / 19.26 | 12.40 / 20.68 / 21.37 | 0 | 606332 / 13 |
| i2c | 111 | 11 | 100 | 0 | 0 | 0 | 0.74 / 0.84 / 0.84 | 2.31 / 2.31 / 2.31 | 0 | 1314725 / 53 |
| spi | 93 | 3 | 90 | 0 | 0 | 0 | 0.53 / 0.68 / 3.56 | 1.75 / 1.87 / 4.77 | 0 | 7655041 / 124 |
| ws2812 | 112 | 8 | 104 | 0 | 0 | 0 | 0.65 / 0.65 / 0.74 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.31, 95% 7.52, worst 13.80 (n = 494)

noise: 111 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 109 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): []

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 8.76 / 18.59 / 19.26 (29) | 0.74 / 0.83 / 0.84 (21) | 0.53 / 0.60 / 0.60 (15) | 0.65 / 0.65 / 0.65 (34) |
| can | 10.02 / 14.87 / 15.60 (31) | - | 0.74 / 0.84 / 0.84 (22) | 0.53 / 0.60 / 0.60 (31) | 0.65 / 0.65 / 0.65 (18) |
| i2c | 10.84 / 15.46 / 15.68 (21) | 9.97 / 17.34 / 18.21 (26) | - | 0.53 / 3.33 / 3.56 (24) | 0.65 / 0.65 / 0.65 (29) |
| spi | 10.03 / 12.45 / 14.07 (22) | 10.79 / 18.27 / 19.08 (23) | 0.74 / 0.83 / 0.83 (23) | - | 0.65 / 0.74 / 0.74 (22) |
| ws2812 | 10.03 / 14.06 / 14.06 (25) | 8.97 / 19.08 / 19.08 (24) | 0.83 / 0.84 / 0.84 (34) | 0.53 / 0.60 / 0.90 (20) | - |
| no name | - | - | - | - | 0.39 / 0.39 / 0.39 (1) |

Pair cells: name time in ms, median / 95% / worst (switches).


## live-pair1: live-pair1

Runs 1 (finished 1), slots 20, link errors 913, hours 0.34

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 5 | 0 | 5 | 0 | 0 | 0 | 10.78 / 12.44 / 12.44 | 12.62 / 15.05 / 15.05 | 0 | 258217 / 3 |
| can | 3 | 0 | 3 | 0 | 0 | 0 | 5.78 / 8.96 / 8.96 | 8.27 / 11.41 / 11.41 | 0 | 112175 / 22 |
| i2c | 0 | 0 | 0 | 0 | 0 | 0 | - / - / - | - / - / - | 0 | 0 / 0 |
| spi | 2 | 0 | 2 | 0 | 0 | 0 | 0.53 / 0.53 / 0.53 | 1.75 / 1.75 / 1.75 | 0 | 917368 / 145 |
| ws2812 | 3 | 0 | 3 | 0 | 0 | 0 | 0.65 / 0.65 / 0.65 | one way | - | - |

Old name dropped after the first new edge, ms: median 2.54, 95% 6.80, worst 6.80 (n = 13)

noise: 4 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 3 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('live-pair1.jsonl', 2, 14743.365, 2, 14)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 5.78 / 8.96 / 8.96 (2) | - | 0.53 / 0.53 / 0.53 (2) | - |
| can | 10.02 / 10.82 / 10.82 (2) | - | - | - | 0.65 / 0.65 / 0.65 (2) |
| i2c | - | - | - | - | - |
| spi | 10.00 / 10.00 / 10.00 (1) | - | - | - | 0.65 / 0.65 / 0.65 (1) |
| ws2812 | 10.78 / 12.44 / 12.44 (2) | 4.89 / 4.89 / 4.89 (1) | - | - | - |
| no name | - | - | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## live-pair2: live-pair2

Runs 1 (finished 1), slots 20, link errors 52, hours 0.33

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 4 | 0 | 4 | 0 | 0 | 0 | 10.78 / 14.06 / 14.06 | 12.62 / 16.66 / 16.66 | 0 | 209638 / 0 |
| can | 2 | 0 | 2 | 0 | 0 | 0 | 6.36 / 8.90 / 8.90 | 8.44 / 10.99 / 10.99 | 0 | 74201 / 0 |
| i2c | 4 | 0 | 4 | 0 | 0 | 0 | 0.74 / 0.81 / 0.81 | 2.31 / 2.31 / 2.31 | 0 | 291342 / 27 |
| spi | 4 | 0 | 4 | 0 | 0 | 0 | 0.59 / 3.09 / 3.09 | 1.81 / 4.28 / 4.28 | 0 | 1834305 / 50 |
| ws2812 | 1 | 0 | 1 | 0 | 0 | 0 | 0.65 / 0.65 / 0.65 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.38, 95% 8.38, worst 8.38 (n = 15)

noise: 4 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 1 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): []

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 6.36 / 8.90 / 8.90 (2) | 0.81 / 0.81 / 0.81 (1) | 0.60 / 0.60 / 0.60 (1) | - |
| can | - | - | - | 0.53 / 0.59 / 0.59 (2) | - |
| i2c | 10.02 / 10.80 / 10.80 (2) | - | - | 3.09 / 3.09 / 3.09 (1) | 0.65 / 0.65 / 0.65 (1) |
| spi | - | - | 0.74 / 0.74 / 0.74 (3) | - | - |
| ws2812 | 10.78 / 14.06 / 14.06 (2) | - | - | - | - |
| no name | - | - | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## pairs-pair1: pairs-pair1

Runs 1 (finished 1), slots 1500, link errors 1096, hours 0.41

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 294 | 0 | 294 | 0 | 0 | 0 | 10.81 / 14.84 / 18.91 | 13.43 / 17.47 / 21.50 | 0 | 252366 / 0 |
| can | 307 | 0 | 307 | 0 | 0 | 0 | 9.59 / 18.21 / 20.78 | 12.08 / 20.68 / 22.85 | 0 | 168731 / 27 |
| i2c | 304 | 0 | 304 | 0 | 0 | 0 | 0.74 / 0.84 / 0.85 | 2.31 / 2.31 / 2.43 | 0 | 362842 / 168 |
| spi | 301 | 0 | 301 | 0 | 0 | 0 | 0.59 / 2.75 / 3.66 | 1.81 / 3.92 / 4.89 | 0 | 2488104 / 294 |
| ws2812 | 294 | 0 | 294 | 0 | 0 | 0 | 0.65 / 0.65 / 0.74 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.39, 95% 7.14, worst 15.30 (n = 1500)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('pairs-pair1.jsonl', 606, 873.48, 7, 10)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 11.18 / 18.62 / 20.78 (82) | 0.81 / 0.84 / 0.84 (90) | 0.53 / 0.60 / 0.60 (63) | 0.65 / 0.65 / 0.65 (60) |
| can | 10.84 / 14.07 / 14.87 (77) | - | 0.74 / 0.83 / 0.85 (71) | 0.53 / 0.60 / 0.89 (82) | 0.65 / 0.65 / 0.65 (76) |
| i2c | 10.83 / 15.68 / 18.91 (68) | 9.44 / 16.42 / 19.13 (84) | - | 0.53 / 3.51 / 3.66 (81) | 0.65 / 0.65 / 0.65 (71) |
| spi | 10.03 / 14.07 / 17.29 (64) | 8.60 / 18.21 / 18.66 (70) | 0.74 / 0.83 / 0.85 (80) | - | 0.65 / 0.65 / 0.74 (87) |
| ws2812 | 10.70 / 14.84 / 16.41 (85) | 9.40 / 18.19 / 19.53 (71) | 0.83 / 0.84 / 0.84 (63) | 0.60 / 0.60 / 0.90 (75) | - |
| no name | - | - | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## pairs-pair2: pairs-pair2

Runs 1 (finished 1), slots 1500, link errors 70, hours 0.42

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 301 | 0 | 301 | 0 | 0 | 0 | 10.81 / 14.79 / 17.21 | 13.43 / 16.66 / 19.08 | 0 | 264961 / 0 |
| can | 293 | 0 | 293 | 0 | 0 | 0 | 9.52 / 18.43 / 19.92 | 11.96 / 20.68 / 22.40 | 0 | 164149 / 4 |
| i2c | 306 | 0 | 306 | 0 | 0 | 0 | 0.81 / 0.84 / 0.84 | 2.31 / 2.31 / 2.31 | 0 | 366117 / 11 |
| spi | 295 | 0 | 295 | 0 | 0 | 0 | 0.59 / 0.90 / 3.81 | 1.81 / 2.11 / 5.01 | 0 | 2457600 / 37 |
| ws2812 | 305 | 0 | 305 | 0 | 0 | 0 | 0.65 / 0.65 / 0.83 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.39, 95% 7.39, worst 13.65 (n = 1499)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): []

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 10.09 / 18.44 / 19.92 (62) | 0.81 / 0.83 / 0.84 (86) | 0.59 / 0.83 / 0.90 (68) | 0.65 / 0.65 / 0.65 (85) |
| can | 10.80 / 14.06 / 16.41 (62) | - | 0.74 / 0.83 / 0.84 (75) | 0.53 / 0.60 / 0.68 (66) | 0.65 / 0.65 / 0.65 (90) |
| i2c | 11.59 / 14.87 / 17.21 (78) | 9.50 / 18.62 / 19.13 (86) | - | 0.53 / 3.56 / 3.81 (80) | 0.65 / 0.65 / 0.74 (61) |
| spi | 10.03 / 14.04 / 16.27 (81) | 10.38 / 17.73 / 18.73 (72) | 0.74 / 0.83 / 0.84 (73) | - | 0.65 / 0.74 / 0.83 (69) |
| ws2812 | 10.72 / 14.04 / 14.84 (80) | 8.98 / 17.83 / 19.04 (72) | 0.83 / 0.84 / 0.84 (72) | 0.60 / 0.60 / 0.68 (81) | - |
| no name | - | 4.38 / 4.38 / 4.38 (1) | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## hold-pair1: hold-pair1

Runs 1 (finished 1), slots 240, link errors 3990, hours 1.99

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 120 | 0 | 120 | 0 | 0 | 0 | 9.81 / 13.85 / 15.68 | 11.82 / 15.85 / 18.27 | 0 | 3032650 / 9 |
| can | 120 | 0 | 120 | 0 | 0 | 16 | 10.07 / 19.26 / 21.91 | 12.48 / 21.37 / 23.99 | 0 | 2024978 / 617 |
| i2c | 0 | 0 | 0 | 0 | 0 | 0 | - / - / - | - / - / - | 0 | 0 / 0 |
| spi | 0 | 0 | 0 | 0 | 0 | 0 | - / - / - | - / - / - | 0 | 0 / 0 |
| ws2812 | 0 | 0 | 0 | 0 | 0 | 0 | - / - / - | one way | - | - |

Old name dropped after the first new edge, ms: median 4.13, 95% 10.30, worst 16.43 (n = 239)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('hold-pair1.jsonl', 11, 16946.78, 8, 10), ('hold-pair1.jsonl', 12, 11742.716, 8, 12), ('hold-pair1.jsonl', 50, 15527.266, 9, 12), ('hold-pair1.jsonl', 52, 20952.501, 7, 12), ('hold-pair1.jsonl', 68, 15563.371, 8, 12), ('hold-pair1.jsonl', 126, 450.242, 8, 12), ('hold-pair1.jsonl', 168, 20613.536, 8, 12), ('hold-pair1.jsonl', 186, 26047.855, 8, 12)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 10.07 / 19.82 / 21.91 (119) | - | - | - |
| can | 9.81 / 13.85 / 15.68 (120) | - | - | - | - |
| i2c | - | - | - | - | - |
| spi | - | - | - | - | - |
| ws2812 | - | - | - | - | - |
| no name | - | 4.37 / 4.37 / 4.37 (1) | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## hold-pair2: hold-pair2

Runs 1 (finished 1), slots 240, link errors 226, hours 1.99

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 120 | 0 | 120 | 0 | 0 | 0 | 10.03 / 14.07 / 17.29 | 12.62 / 16.66 / 19.89 | 0 | 3115886 / 2 |
| can | 120 | 0 | 120 | 0 | 0 | 0 | 9.92 / 18.44 / 20.17 | 12.22 / 20.87 / 22.25 | 0 | 1964904 / 28 |
| i2c | 0 | 0 | 0 | 0 | 0 | 0 | - / - / - | - / - / - | 0 | 0 / 0 |
| spi | 0 | 0 | 0 | 0 | 0 | 0 | - / - / - | - / - / - | 0 | 0 / 0 |
| ws2812 | 0 | 0 | 0 | 0 | 0 | 0 | - / - / - | one way | - | - |

Old name dropped after the first new edge, ms: median 4.36, 95% 10.48, worst 14.70 (n = 239)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): []

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 9.95 / 18.44 / 20.17 (119) | - | - | - |
| can | 10.03 / 14.07 / 17.29 (120) | - | - | - | - |
| i2c | - | - | - | - | - |
| spi | - | - | - | - | - |
| ws2812 | - | - | - | - | - |
| no name | - | 3.99 / 3.99 / 3.99 (1) | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## Simulation

| Protocol | Switches named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst |
|---|---|---|---|---|---|
| uart | 30 | 0 | 0 | 0 | 10.78 / 13.26 / 14.88 |
| can | 25 | 0 | 0 | 0 | 9.54 / 16.36 / 17.35 |
| i2c | 31 | 0 | 0 | 0 | 0.74 / 0.83 / 0.84 |
| spi | 36 | 0 | 0 | 0 | 0.53 / 0.60 / 0.60 |
| ws2812 | 34 | 0 | 0 | 0 | 0.65 / 0.74 / 0.74 |

slots 240; noise or silence 72, 0 with a name accepted
