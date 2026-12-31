# Output of follow_demo.py --report for every run

## New chip, ten runs of 2,000 switches (seeds 6101 to 6110, 6110 broke off and was repeated as 6210)

Runs 11 (finished 10), slots 20730, link errors 976, hours 5.75

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 4158 | 0 | 4158 | 0 | 0 | 0 | 10.81 / 14.84 / 19.63 | 13.43 / 17.47 / 21.50 | 0 | 3611709 / 3 |
| can | 4101 | 0 | 4101 | 0 | 0 | 0 | 9.43 / 18.15 / 21.91 | 11.53 / 20.28 / 23.99 | 0 | 2257125 / 62 |
| i2c | 4143 | 0 | 4143 | 0 | 0 | 0 | 0.74 / 0.84 / 0.86 | 2.31 / 2.31 / 2.63 | 0 | 4950355 / 337 |
| spi | 4175 | 0 | 4175 | 0 | 0 | 0 | 0.59 / 0.81 / 3.76 | 1.81 / 1.99 / 4.95 | 0 | 34827015 / 619 |
| ws2812 | 4153 | 0 | 4153 | 0 | 0 | 0 | 0.65 / 0.65 / 0.83 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.39, 95% 6.81, worst 16.43 (n = 20729)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('c-6105.jsonl', 394, 1073.64, 8, 12), ('c-6105.jsonl', 1169, 436.208, 2, 14), ('c-6106.jsonl', 1295, 890.401, 2, 14), ('c-6107.jsonl', 867, 222.018, 8, 12), ('c-6108.jsonl', 1463, 827.412, 8, 12), ('c-6109.jsonl', 16, 202.36, 2, 14), ('c-6109.jsonl', 1338, 734.509, 2, 14)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 9.68 / 18.62 / 21.91 (1027) | 0.81 / 0.84 / 0.85 (1043) | 0.59 / 0.60 / 0.89 (1040) | 0.65 / 0.65 / 0.65 (1048) |
| can | 10.78 / 14.65 / 17.29 (1037) | - | 0.74 / 0.83 / 0.85 (982) | 0.53 / 0.60 / 0.90 (1033) | 0.65 / 0.65 / 0.65 (1048) |
| i2c | 11.59 / 15.65 / 19.63 (1015) | 9.40 / 17.81 / 19.54 (1017) | - | 0.53 / 3.54 / 3.76 (1085) | 0.65 / 0.65 / 0.83 (1026) |
| spi | 10.72 / 14.79 / 17.21 (1078) | 9.04 / 18.15 / 19.13 (1034) | 0.74 / 0.83 / 0.86 (1032) | - | 0.65 / 0.74 / 0.83 (1031) |
| ws2812 | 10.62 / 14.07 / 17.29 (1028) | 9.07 / 17.73 / 19.53 (1023) | 0.83 / 0.84 / 0.84 (1086) | 0.60 / 0.60 / 0.90 (1016) | - |
| no name | - | - | - | 0.30 / 0.30 / 0.30 (1) | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## New chip, noise and silence included (seed 6003)

Runs 1 (finished 1), slots 1500, link errors 153, hours 0.83

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 198 | 12 | 186 | 0 | 0 | 0 | 10.78 / 14.84 / 16.49 | 12.62 / 17.47 / 19.08 | 0 | 344189 / 0 |
| can | 221 | 13 | 208 | 0 | 0 | 0 | 9.52 / 18.15 / 20.78 | 11.96 / 20.28 / 22.85 | 0 | 244291 / 8 |
| i2c | 225 | 16 | 209 | 0 | 0 | 0 | 0.74 / 0.84 / 0.84 | 2.31 / 2.31 / 2.31 | 0 | 531699 / 41 |
| spi | 208 | 15 | 193 | 0 | 0 | 0 | 0.53 / 0.60 / 3.38 | 1.75 / 1.81 / 4.58 | 0 | 3451049 / 53 |
| ws2812 | 198 | 9 | 189 | 0 | 0 | 0 | 0.65 / 0.65 / 0.74 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.38, 95% 6.95, worst 15.30 (n = 985)

noise: 223 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 227 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): []

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 9.67 / 19.13 / 20.78 (53) | 0.74 / 0.83 / 0.84 (41) | 0.53 / 0.60 / 0.75 (48) | 0.65 / 0.65 / 0.65 (45) |
| can | 10.62 / 14.65 / 15.65 (50) | - | 0.74 / 0.84 / 0.84 (62) | 0.53 / 0.60 / 0.60 (49) | 0.65 / 0.65 / 0.65 (47) |
| i2c | 10.78 / 15.49 / 16.49 (53) | 9.06 / 18.18 / 19.53 (55) | - | 0.53 / 2.52 / 3.38 (48) | 0.65 / 0.65 / 0.65 (53) |
| spi | 10.62 / 14.06 / 16.41 (38) | 10.01 / 17.70 / 19.07 (54) | 0.74 / 0.83 / 0.84 (56) | - | 0.65 / 0.65 / 0.74 (44) |
| ws2812 | 10.78 / 14.84 / 15.68 (45) | 10.01 / 17.81 / 18.74 (46) | 0.83 / 0.84 / 0.84 (50) | 0.60 / 0.60 / 0.60 (48) | - |
| no name | - | - | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## New chip, the long run that broke off (seed 6002, 8,886 of 20,000)

Runs 1 (finished 0), slots 8886, link errors 450, hours 2.47

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 1802 | 0 | 1802 | 0 | 0 | 0 | 10.81 / 14.84 / 18.10 | 13.43 / 17.47 / 20.69 | 0 | 1576821 / 0 |
| can | 1761 | 0 | 1761 | 0 | 0 | 0 | 9.92 / 18.19 / 21.91 | 12.39 / 20.32 / 23.99 | 0 | 965609 / 18 |
| i2c | 1733 | 0 | 1733 | 0 | 0 | 0 | 0.74 / 0.84 / 0.86 | 2.31 / 2.31 / 2.43 | 0 | 2067470 / 115 |
| spi | 1766 | 0 | 1766 | 0 | 0 | 0 | 0.59 / 2.54 / 3.81 | 1.81 / 3.74 / 5.01 | 0 | 14757779 / 273 |
| ws2812 | 1824 | 0 | 1824 | 0 | 0 | 0 | 0.65 / 0.65 / 0.83 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.39, 95% 6.99, worst 16.43 (n = 8886)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): []

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 10.12 / 18.63 / 21.91 (422) | 0.81 / 0.84 / 0.85 (454) | 0.59 / 0.60 / 0.90 (450) | 0.65 / 0.65 / 0.65 (475) |
| can | 10.78 / 14.65 / 16.41 (432) | - | 0.74 / 0.83 / 0.85 (421) | 0.53 / 0.60 / 0.83 (434) | 0.65 / 0.65 / 0.65 (474) |
| i2c | 11.58 / 16.41 / 18.10 (467) | 9.87 / 18.19 / 19.53 (438) | - | 0.53 / 3.58 / 3.81 (408) | 0.65 / 0.65 / 0.83 (420) |
| spi | 10.78 / 14.06 / 17.21 (440) | 9.44 / 17.80 / 19.08 (448) | 0.74 / 0.83 / 0.86 (424) | - | 0.65 / 0.74 / 0.83 (455) |
| ws2812 | 10.62 / 14.06 / 16.27 (463) | 9.97 / 18.12 / 19.53 (453) | 0.84 / 0.84 / 0.84 (434) | 0.60 / 0.60 / 0.90 (474) | - |
| no name | - | - | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).


## Previous 256-word chip, 20,000 switches (seed 5002)

Runs 1 (finished 1), slots 20000, link errors 901, hours 5.55

| Protocol | Switches | Still held | Named | Missed | Wrong names | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst | No reply | Replies right / failed, second half |
|---|---|---|---|---|---|---|---|---|---|---|
| uart | 3989 | 0 | 3989 | 0 | 0 | 0 | 10.81 / 14.84 / 19.71 | 13.43 / 17.47 / 22.31 | 0 | 3473861 / 0 |
| can | 4051 | 0 | 4051 | 0 | 0 | 0 | 9.48 / 17.85 / 21.91 | 11.95 / 20.25 / 23.99 | 0 | 2231692 / 46 |
| i2c | 4014 | 0 | 4014 | 0 | 0 | 0 | 0.80 / 0.84 / 0.85 | 2.31 / 2.31 / 2.43 | 0 | 4816417 / 287 |
| spi | 4064 | 0 | 4064 | 0 | 0 | 0 | 0.59 / 0.81 / 4.00 | 1.81 / 1.99 / 5.19 | 0 | 33877620 / 529 |
| ws2812 | 3882 | 0 | 3882 | 0 | 0 | 0 | 0.65 / 0.65 / 0.83 | one way | - | - |

Old name dropped after the first new edge, ms: median 0.39, 95% 6.81, worst 16.43 (n = 20000)

noise: 0 slots, 0 with a name accepted, 0 where the held name was dropped
silence: 0 slots, 0 with a name accepted, 0 where the held name was dropped
Damaged status readings (back to the same status within 20 us; not counted above), as (file, slot, ms, read, true): [('long.jsonl', 10873, 1052.788, 2, 14)]

Changes between two slots, outside the logs: []

| From / to | uart | can | i2c | spi | ws2812 |
|---|---|---|---|---|---|
| uart | - | 9.95 / 18.67 / 21.91 (1031) | 0.81 / 0.83 / 0.85 (1015) | 0.59 / 0.60 / 0.90 (1023) | 0.65 / 0.65 / 0.65 (921) |
| can | 10.78 / 14.07 / 17.29 (1014) | - | 0.74 / 0.84 / 0.85 (1030) | 0.53 / 0.60 / 0.89 (1008) | 0.65 / 0.65 / 0.65 (999) |
| i2c | 11.61 / 15.65 / 19.71 (1018) | 9.54 / 17.73 / 19.96 (1023) | - | 0.53 / 3.53 / 4.00 (1025) | 0.65 / 0.65 / 0.83 (948) |
| spi | 10.80 / 14.07 / 17.21 (1016) | 9.36 / 17.75 / 19.96 (1029) | 0.74 / 0.83 / 0.85 (1005) | - | 0.65 / 0.74 / 0.83 (1014) |
| ws2812 | 10.62 / 14.07 / 16.46 (941) | 9.01 / 17.72 / 19.13 (968) | 0.83 / 0.84 / 0.84 (964) | 0.60 / 0.60 / 0.90 (1008) | - |
| no name | - | - | - | - | - |

Pair cells: name time in ms, median / 95% / worst (switches).

