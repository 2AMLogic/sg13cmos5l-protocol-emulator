# All counted runs together

Runs 3 (finished 3), slots 6000, link errors 325, hours 1.67

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 1221 | 0 | 1221 | 0 | 0 | 0 | 10.81 / 14.86 / 18.10 | 13.43 / 17.47 / 20.69 | 0 | 1063890 / 1 |
| can | 1231 | 0 | 1231 | 0 | 0 | 0 | 9.52 / 16.90 / 20.46 | 11.99 / 19.32 / 22.95 | 0 | 679764 / 15 |
| i2c | 1159 | 0 | 1159 | 0 | 0 | 0 | 0.74 / 0.84 / 0.85 | 2.31 / 2.31 / 2.43 | 0 | 1388301 / 72 |
| spi | 1214 | 0 | 1214 | 0 | 0 | 0 | 0.59 / 0.75 / 3.80 | 1.81 / 1.93 / 5.01 | 0 | 10078804 / 212 |
| ws2812 | 1175 | 0 | 1175 | 0 | 0 | 0 | 0.65 / 0.65 / 0.83 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.39, 95% 6.77, worst 13.14 (n = 6000)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('7601.jsonl', 1317, 467.24, 8, 12)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 10.06 / 17.35 / 20.46 (312) | 0.81 / 0.84 / 0.85 (291) | 0.59 / 0.60 / 0.89 (322) | 0.65 / 0.65 / 0.65 (297) |
| can | 10.78 / 14.87 / 17.29 (330) | - | 0.74 / 0.83 / 0.85 (282) | 0.53 / 0.60 / 0.89 (327) | 0.65 / 0.65 / 0.65 (291) |
| i2c | 11.63 / 15.65 / 18.10 (283) | 9.48 / 16.35 / 18.28 (315) | - | 0.53 / 3.53 / 3.80 (269) | 0.65 / 0.65 / 0.83 (292) |
| spi | 10.81 / 14.06 / 17.07 (303) | 9.56 / 16.76 / 18.63 (311) | 0.74 / 0.83 / 0.85 (305) | - | 0.65 / 0.65 / 0.83 (295) |
| ws2812 | 10.62 / 14.06 / 15.68 (305) | 9.01 / 16.82 / 18.18 (293) | 0.83 / 0.84 / 0.84 (281) | 0.60 / 0.60 / 0.90 (296) | - |
| no name | - | - | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


# Run 7601

Runs 1 (finished 1), slots 2000, link errors 111, hours 0.55

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 401 | 0 | 401 | 0 | 0 | 0 | 10.78 / 14.87 / 18.10 | 12.62 / 17.47 / 20.69 | 0 | 348169 / 0 |
| can | 398 | 0 | 398 | 0 | 0 | 0 | 9.49 / 17.21 / 20.46 | 11.97 / 19.34 / 22.95 | 0 | 219840 / 3 |
| i2c | 407 | 0 | 407 | 0 | 0 | 0 | 0.81 / 0.84 / 0.85 | 2.31 / 2.31 / 2.43 | 0 | 483646 / 31 |
| spi | 389 | 0 | 389 | 0 | 0 | 0 | 0.59 / 0.68 / 3.74 | 1.81 / 1.87 / 4.95 | 0 | 3229818 / 80 |
| ws2812 | 405 | 0 | 405 | 0 | 0 | 0 | 0.65 / 0.65 / 0.83 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.39, 95% 6.79, worst 13.14 (n = 2000)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('7601.jsonl', 1317, 467.24, 8, 12)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 9.52 / 17.87 / 20.46 (99) | 0.81 / 0.83 / 0.84 (108) | 0.59 / 0.60 / 0.89 (91) | 0.65 / 0.65 / 0.65 (104) |
| can | 10.03 / 14.87 / 16.49 (114) | - | 0.74 / 0.83 / 0.85 (89) | 0.53 / 0.60 / 0.89 (102) | 0.65 / 0.65 / 0.65 (93) |
| i2c | 10.83 / 15.68 / 18.10 (101) | 8.99 / 16.35 / 18.18 (103) | - | 0.53 / 3.53 / 3.74 (99) | 0.65 / 0.65 / 0.65 (104) |
| spi | 10.81 / 14.87 / 17.07 (92) | 9.97 / 16.76 / 18.63 (93) | 0.74 / 0.83 / 0.84 (99) | - | 0.65 / 0.65 / 0.83 (104) |
| ws2812 | 10.62 / 14.07 / 15.60 (94) | 9.43 / 17.27 / 18.17 (103) | 0.84 / 0.84 / 0.84 (111) | 0.60 / 0.60 / 0.75 (97) | - |
| no name | - | - | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


# Run 7602

Runs 1 (finished 1), slots 2000, link errors 96, hours 0.56

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 418 | 0 | 418 | 0 | 0 | 0 | 10.83 / 14.84 / 17.29 | 13.43 / 17.47 / 19.89 | 0 | 366506 / 0 |
| can | 407 | 0 | 407 | 0 | 0 | 0 | 9.49 / 16.90 / 19.33 | 11.96 / 19.03 / 21.82 | 0 | 225012 / 4 |
| i2c | 387 | 0 | 387 | 0 | 0 | 0 | 0.74 / 0.84 / 0.85 | 2.31 / 2.31 / 2.43 | 0 | 471076 / 13 |
| spi | 395 | 0 | 395 | 0 | 0 | 0 | 0.59 / 0.90 / 3.80 | 1.81 / 2.11 / 5.01 | 0 | 3306044 / 74 |
| ws2812 | 393 | 0 | 393 | 0 | 0 | 0 | 0.65 / 0.65 / 0.83 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.39, 95% 6.77, worst 12.98 (n = 2000)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): []

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 9.95 / 17.29 / 19.33 (108) | 0.81 / 0.84 / 0.84 (99) | 0.59 / 0.60 / 0.83 (111) | 0.65 / 0.65 / 0.65 (100) |
| can | 10.83 / 15.46 / 17.29 (115) | - | 0.74 / 0.83 / 0.85 (96) | 0.53 / 0.60 / 0.75 (101) | 0.65 / 0.65 / 0.65 (94) |
| i2c | 12.39 / 15.60 / 17.21 (99) | 9.44 / 15.87 / 18.17 (108) | - | 0.53 / 3.57 / 3.80 (79) | 0.65 / 0.65 / 0.83 (101) |
| spi | 10.83 / 13.26 / 15.65 (100) | 9.56 / 15.52 / 18.17 (93) | 0.74 / 0.83 / 0.85 (105) | - | 0.65 / 0.74 / 0.83 (98) |
| ws2812 | 10.03 / 14.03 / 15.68 (104) | 8.98 / 16.90 / 18.18 (98) | 0.83 / 0.84 / 0.84 (87) | 0.60 / 0.60 / 0.90 (104) | - |
| no name | - | - | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


# Run 7603

Runs 1 (finished 1), slots 2000, link errors 118, hours 0.55

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 402 | 0 | 402 | 0 | 0 | 0 | 10.81 / 14.86 / 17.88 | 13.43 / 17.47 / 19.89 | 0 | 349215 / 1 |
| can | 426 | 0 | 426 | 0 | 0 | 0 | 9.67 / 16.82 / 20.13 | 12.11 / 19.32 / 22.63 | 0 | 234912 / 8 |
| i2c | 365 | 0 | 365 | 0 | 0 | 0 | 0.74 / 0.84 / 0.85 | 2.31 / 2.31 / 2.43 | 0 | 433579 / 28 |
| spi | 430 | 0 | 430 | 0 | 0 | 0 | 0.59 / 0.75 / 3.74 | 1.81 / 1.93 / 4.95 | 0 | 3542942 / 58 |
| ws2812 | 377 | 0 | 377 | 0 | 0 | 0 | 0.65 / 0.65 / 0.83 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.39, 95% 6.71, worst 11.71 (n = 2000)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): []

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 11.40 / 17.19 / 20.13 (105) | 0.81 / 0.84 / 0.85 (84) | 0.59 / 0.60 / 0.89 (120) | 0.65 / 0.65 / 0.65 (93) |
| can | 10.78 / 14.65 / 15.65 (101) | - | 0.74 / 0.84 / 0.84 (97) | 0.53 / 0.60 / 0.75 (124) | 0.65 / 0.65 / 0.65 (104) |
| i2c | 11.61 / 15.68 / 17.88 (83) | 9.51 / 16.76 / 18.28 (104) | - | 0.53 / 3.56 / 3.74 (91) | 0.65 / 0.65 / 0.74 (87) |
| spi | 10.70 / 14.04 / 15.68 (111) | 9.07 / 16.82 / 17.35 (125) | 0.74 / 0.83 / 0.85 (101) | - | 0.65 / 0.74 / 0.83 (93) |
| ws2812 | 10.64 / 14.03 / 15.68 (107) | 8.63 / 16.37 / 18.17 (92) | 0.83 / 0.84 / 0.84 (83) | 0.60 / 0.60 / 0.83 (95) | - |
| no name | - | - | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


# Run 7600

Runs 1 (finished 1), slots 20, link errors 1, hours 0.01

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 7 | 0 | 7 | 0 | 0 | 0 | 12.45 / 15.46 / 15.46 | 15.05 / 17.47 / 17.47 | 0 | 6102 / 0 |
| can | 2 | 0 | 2 | 0 | 0 | 0 | 5.75 / 6.26 / 6.26 | 7.81 / 8.74 / 8.74 | 0 | 1057 / 0 |
| i2c | 4 | 0 | 4 | 0 | 0 | 0 | 0.73 / 0.83 / 0.83 | 2.31 / 2.31 / 2.31 | 0 | 5239 / 0 |
| spi | 5 | 0 | 5 | 0 | 0 | 0 | 0.59 / 0.60 / 0.60 | 1.81 / 1.81 / 1.81 | 0 | 41764 / 0 |
| ws2812 | 2 | 0 | 2 | 0 | 0 | 0 | 0.65 / 0.65 / 0.65 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.40, 95% 6.81, worst 6.81 (n = 19)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): []

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 5.75 / 5.75 / 5.75 (1) | 0.83 / 0.83 / 0.83 (1) | 0.59 / 0.60 / 0.60 (3) | 0.65 / 0.65 / 0.65 (1) |
| can | - | - | - | 0.59 / 0.59 / 0.59 (1) | 0.65 / 0.65 / 0.65 (1) |
| i2c | 14.87 / 15.46 / 15.46 (3) | - | - | 0.58 / 0.58 / 0.58 (1) | - |
| spi | 11.61 / 14.06 / 14.06 (3) | 6.26 / 6.26 / 6.26 (1) | 0.83 / 0.83 / 0.83 (1) | - | - |
| ws2812 | - | - | 0.73 / 0.73 / 0.73 (2) | - | - |
| no name | 5.97 / 5.97 / 5.97 (1) | - | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).

