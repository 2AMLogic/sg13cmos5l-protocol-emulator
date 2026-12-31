Runs 3 (finished 3), slots 6000, link errors 244, hours 1.67

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 1221 | 0 | 1221 | 0 | 0 | 0 | 10.82 / 14.86 / 18.69 | 13.43 / 17.47 / 20.69 | 0 | 1063858 / 0 |
| can | 1231 | 0 | 1231 | 0 | 0 | 0 | 9.55 / 16.82 / 21.07 | 11.99 / 19.26 / 23.55 | 0 | 679751 / 18 |
| i2c | 1159 | 0 | 1159 | 0 | 0 | 0 | 0.81 / 0.84 / 0.85 | 2.31 / 2.31 / 3.31 | 0 | 1388247 / 91 |
| spi | 1214 | 0 | 1214 | 0 | 0 | 0 | 0.59 / 0.68 / 3.74 | 1.81 / 1.87 / 4.95 | 0 | 10078565 / 146 |
| ws2812 | 1175 | 0 | 1175 | 0 | 0 | 0 | 0.65 / 0.65 / 0.83 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.39, 95% 6.77, worst 13.74 (n = 5999)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('7602.jsonl', 509, 395.902, 2, 14)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 10.06 / 17.19 / 21.07 (311) | 0.81 / 0.84 / 0.85 (291) | 0.59 / 0.60 / 0.89 (322) | 0.65 / 0.65 / 0.65 (297) |
| can | 10.78 / 14.87 / 17.21 (330) | - | 0.74 / 0.83 / 0.85 (282) | 0.53 / 0.60 / 0.89 (327) | 0.65 / 0.65 / 0.65 (291) |
| i2c | 11.63 / 15.68 / 18.69 (283) | 9.47 / 16.43 / 18.17 (315) | - | 0.53 / 3.50 / 3.74 (269) | 0.65 / 0.65 / 0.74 (292) |
| spi | 10.81 / 14.03 / 16.49 (303) | 9.97 / 16.82 / 19.54 (311) | 0.74 / 0.83 / 0.85 (305) | - | 0.65 / 0.74 / 0.83 (295) |
| ws2812 | 10.62 / 14.06 / 15.68 (305) | 8.99 / 16.35 / 18.18 (293) | 0.84 / 0.84 / 0.84 (281) | 0.60 / 0.60 / 0.90 (296) | - |
| no name | - | 4.41 / 4.41 / 4.41 (1) | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).
