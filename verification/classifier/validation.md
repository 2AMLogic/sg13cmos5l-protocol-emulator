## validation split (720 traces; training set c577247542ec)

| model | wrong names (of all) | known named | known answered unknown | unknown traffic named (wrong) | median time to recognition | 95th | in bit times (median / 95th) | table size |
|---|---|---|---|---|---|---|---|---|
| always-unknown (baseline) | 0 / 720 | 0 / 600 | 600 / 600 | 0 / 120 | n/a | n/a | n/a / n/a | - |
| bit-width (baseline) | 330 / 720 | 367 / 600 | 0 / 600 | 97 / 120 | 139.7 µs | 1918.6 µs | 32.3 / 432.6 | - |
| score-table-unigram | 0 / 720 | 472 / 600 | 128 / 600 | 0 / 120 | 25.8 µs | 1690.6 µs | 8.0 / 68.2 | 582 x 4 bit = 291 B |
| score-table-firmware | 0 / 720 | 336 / 600 | 264 / 600 | 0 / 120 | 115.0 µs | 836.0 µs | 50.2 / 104.9 | 5 x (21 + 1) x 2 bit = 54 B (27 words) |
| score-table-bigram | 0 / 720 | 544 / 600 | 56 / 600 | 0 / 120 | 23.2 µs | 1267.8 µs | 5.0 / 63.0 | 6162 x 4 bit = 3081 B |
| decision-tree | 0 / 720 | 172 / 600 | 428 / 600 | 0 / 120 | 4.1 µs | 5.0 µs | 3.6 / 6.5 | 99 nodes |
| tree-on-statistics | 18 / 720 | 583 / 600 | 5 / 600 | 6 / 120 | 612.5 µs | 3660.9 µs | 119.5 / 741.1 | 85 nodes, 142 real inputs |
| forest | 8 / 720 | 594 / 600 | 1 / 600 | 3 / 120 | 602.5 µs | 3660.9 µs | 114.6 / 741.1 | 1076 nodes, 142 real inputs |

## fit split (2880 traces; training set c577247542ec)

| model | wrong names (of all) | known named | known answered unknown | unknown traffic named (wrong) | median time to recognition | 95th | in bit times (median / 95th) | table size |
|---|---|---|---|---|---|---|---|---|
| always-unknown (baseline) | 0 / 2880 | 0 / 2400 | 2400 / 2400 | 0 / 480 | n/a | n/a | n/a / n/a | - |
| bit-width (baseline) | 1390 / 2880 | 1407 / 2400 | 0 / 2400 | 397 / 480 | 132.0 µs | 1892.6 µs | 28.3 / 425.8 | - |
| score-table-unigram | 0 / 2880 | 1892 / 2400 | 508 / 2400 | 0 / 480 | 25.6 µs | 1960.2 µs | 8.2 / 69.0 | 582 x 4 bit = 291 B |
| score-table-firmware | 17 / 2880 | 1239 / 2400 | 1160 / 2400 | 16 / 480 | 114.6 µs | 718.9 µs | 55.3 / 114.2 | 5 x (21 + 1) x 2 bit = 54 B (27 words) |
| score-table-bigram | 0 / 2880 | 2187 / 2400 | 213 / 2400 | 0 / 480 | 22.1 µs | 1203.8 µs | 5.1 / 64.0 | 6162 x 4 bit = 3081 B |
| decision-tree | 1 / 2880 | 693 / 2400 | 1706 / 2400 | 0 / 480 | 4.1 µs | 5.0 µs | 3.6 / 7.1 | 99 nodes |
| tree-on-statistics | 33 / 2880 | 2370 / 2400 | 8 / 2400 | 11 / 480 | 539.3 µs | 4245.6 µs | 114.5 / 704.1 | 85 nodes, 142 real inputs |
| forest | 11 / 2880 | 2386 / 2400 | 4 / 2400 | 1 / 480 | 535.9 µs | 4231.1 µs | 114.1 / 701.6 | 1076 nodes, 142 real inputs |

## widths moved by one poll either way (validation split)

| model | wrong -1 poll | unknown -1 | wrong +1 poll | unknown +1 |
|---|---|---|---|---|
| always-unknown (baseline) | 0 | 600 | 0 | 600 |
| bit-width (baseline) | 330 | 0 | 330 | 0 |
| score-table-unigram | 3 | 142 | 15 | 151 |
| score-table-firmware | 1 | 258 | 0 | 272 |
| score-table-bigram | 2 | 82 | 25 | 69 |
| decision-tree | 1 | 428 | 0 | 431 |
| tree-on-statistics | 36 | 20 | 19 | 14 |
| forest | 14 | 2 | 114 | 14 |
