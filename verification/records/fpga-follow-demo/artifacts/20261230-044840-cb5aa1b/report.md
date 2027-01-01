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
