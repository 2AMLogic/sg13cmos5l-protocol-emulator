Runs 3 (finished 3), slots 6000, link errors 329, hours 1.67

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 1221 | 0 | 1221 | 0 | 0 | 0 | 10.81 / 14.84 / 17.30 | 13.43 / 17.47 / 19.89 | 0 | 1063870 / 0 |
| can | 1231 | 0 | 1231 | 0 | 0 | 0 | 9.67 / 16.89 / 20.46 | 12.00 / 19.32 / 22.95 | 0 | 685910 / 11 |
| i2c | 1159 | 0 | 1159 | 0 | 0 | 0 | 0.74 / 0.84 / 0.85 | 2.31 / 2.31 / 2.43 | 0 | 1388257 / 78 |
| spi | 1214 | 0 | 1214 | 0 | 0 | 0 | 0.59 / 0.75 / 3.77 | 1.81 / 1.93 / 4.95 | 0 | 10078621 / 142 |
| ws2812 | 1175 | 0 | 1175 | 0 | 0 | 0 | 0.65 / 0.65 / 0.83 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.39, 95% 6.79, worst 13.14 (n = 5999)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('7603.jsonl', 508, 545.846, 2, 14)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 10.19 / 17.35 / 20.46 (311) | 0.81 / 0.84 / 0.85 (291) | 0.59 / 0.60 / 0.89 (322) | 0.65 / 0.65 / 0.65 (297) |
| can | 10.81 / 14.79 / 17.21 (330) | - | 0.74 / 0.83 / 0.84 (282) | 0.53 / 0.60 / 0.74 (327) | 0.65 / 0.65 / 0.65 (291) |
| i2c | 11.64 / 15.60 / 17.30 (283) | 9.45 / 16.43 / 18.18 (315) | - | 0.58 / 3.52 / 3.77 (269) | 0.65 / 0.65 / 0.74 (292) |
| spi | 10.78 / 14.03 / 15.68 (303) | 9.92 / 16.76 / 18.63 (311) | 0.74 / 0.83 / 0.85 (305) | - | 0.65 / 0.74 / 0.83 (295) |
| ws2812 | 10.03 / 14.06 / 15.68 (305) | 9.43 / 16.84 / 19.09 (293) | 0.84 / 0.84 / 0.84 (281) | 0.60 / 0.60 / 0.90 (296) | - |
| no name | - | 4.41 / 4.41 / 4.41 (1) | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).

