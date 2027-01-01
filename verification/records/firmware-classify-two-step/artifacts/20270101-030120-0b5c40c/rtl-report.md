### roster-v4 set, two steps, results from rtl-results.jsonl: member x answer

| label \ answer | uart | can_2a | i2c | midi | dmx512 | ws2812 | i2s | modbus_rtu | ps2 | spi | onewire | dali | swd | nec_ir | jtag | usb_ls | unknown | no answer |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| uart | 28 | 0 | 0 | 2 | 0 | 0 | 0 | 3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 17 | 0 |
| can_2a | 2 | 38 | 0 | 1 | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 5 | 0 |
| i2c | 0 | 0 | 50 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| midi | 2 | 0 | 0 | 48 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| dmx512 | 2 | 0 | 0 | 0 | 48 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| ws2812 | 0 | 0 | 0 | 0 | 0 | 40 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 9 | 0 |
| i2s | 0 | 0 | 0 | 0 | 0 | 0 | 49 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 |
| modbus_rtu | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 44 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 4 | 0 |
| ps2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 49 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 |
| spi | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 0 | 0 | 18 | 0 | 0 | 0 | 0 | 30 | 0 | 0 | 0 |
| onewire | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 45 | 0 | 0 | 0 | 0 | 0 | 5 | 0 |
| dali | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 46 | 0 | 0 | 0 | 0 | 3 | 0 |
| swd | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 30 | 0 | 0 | 3 | 16 | 0 |
| nec_ir | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 |
| jtag | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 |
| usb_ls | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 39 | 11 | 0 |
| unknown | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 0 | 0 | 3 | 154 | 40 |

### family x family of the answer

| family \ answer | uart-like | bit-stuffed | clocked | single-wire-pulses | manchester | unknown | no answer |
|---|---|---|---|---|---|---|---|
| uart-like | 179 | 0 | 0 | 0 | 0 | 21 | 0 |
| bit-stuffed | 7 | 77 | 0 | 0 | 0 | 16 | 0 |
| clocked | 0 | 3 | 280 | 0 | 0 | 17 | 0 |
| single-wire-pulses | 0 | 0 | 1 | 135 | 0 | 14 | 0 |
| manchester | 1 | 0 | 0 | 0 | 46 | 3 | 0 |
| unknown | 0 | 3 | 3 | 0 | 0 | 154 | 40 |

### rates

| rate | value % [95 % Wilson] | k / n |
|---|---|---|
| wrong name, all traces (#869 rule) | 6.30 % [4.95, 7.98] | 63 / 1000 |
| wrong family, all traces | 1.80 % [1.14, 2.83] | 18 / 1000 |
| uart: member named | 56.00 % [42.31, 68.84] | 28 / 50 |
| uart: family named (member or family) | 66.00 % [52.15, 77.56] | 33 / 50 |
| uart: answered unknown | 34.00 % [22.44, 47.85] | 17 / 50 |
| uart: named wrong (#869 rule) | 10.00 % [4.35, 21.36] | 5 / 50 |
| can_2a: member named | 76.00 % [62.59, 85.70] | 38 / 50 |
| can_2a: family named (member or family) | 76.00 % [62.59, 85.70] | 38 / 50 |
| can_2a: answered unknown | 10.00 % [4.35, 21.36] | 5 / 50 |
| can_2a: named wrong (#869 rule) | 14.00 % [6.95, 26.19] | 7 / 50 |
| i2c: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| i2c: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| i2c: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| i2c: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| midi: member named | 96.00 % [86.54, 98.90] | 48 / 50 |
| midi: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| midi: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| midi: named wrong (#869 rule) | 4.00 % [1.10, 13.46] | 2 / 50 |
| dmx512: member named | 96.00 % [86.54, 98.90] | 48 / 50 |
| dmx512: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| dmx512: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| dmx512: named wrong (#869 rule) | 4.00 % [1.10, 13.46] | 2 / 50 |
| ws2812: member named | 80.00 % [66.96, 88.76] | 40 / 50 |
| ws2812: family named (member or family) | 80.00 % [66.96, 88.76] | 40 / 50 |
| ws2812: answered unknown | 18.00 % [9.77, 30.80] | 9 / 50 |
| ws2812: named wrong (#869 rule) | 2.00 % [0.35, 10.50] | 1 / 50 |
| i2s: member named | 98.00 % [89.50, 99.65] | 49 / 50 |
| i2s: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| i2s: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| i2s: named wrong (#869 rule) | 2.00 % [0.35, 10.50] | 1 / 50 |
| modbus_rtu: member named | 88.00 % [76.20, 94.38] | 44 / 50 |
| modbus_rtu: family named (member or family) | 92.00 % [81.16, 96.85] | 46 / 50 |
| modbus_rtu: answered unknown | 8.00 % [3.15, 18.84] | 4 / 50 |
| modbus_rtu: named wrong (#869 rule) | 4.00 % [1.10, 13.46] | 2 / 50 |
| ps2: member named | 98.00 % [89.50, 99.65] | 49 / 50 |
| ps2: family named (member or family) | 98.00 % [89.50, 99.65] | 49 / 50 |
| ps2: answered unknown | 2.00 % [0.35, 10.50] | 1 / 50 |
| ps2: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| spi: member named | 36.00 % [24.14, 49.86] | 18 / 50 |
| spi: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| spi: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| spi: named wrong (#869 rule) | 64.00 % [50.14, 75.86] | 32 / 50 |
| onewire: member named | 90.00 % [78.64, 95.65] | 45 / 50 |
| onewire: family named (member or family) | 90.00 % [78.64, 95.65] | 45 / 50 |
| onewire: answered unknown | 10.00 % [4.35, 21.36] | 5 / 50 |
| onewire: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| dali: member named | 92.00 % [81.16, 96.85] | 46 / 50 |
| dali: family named (member or family) | 92.00 % [81.16, 96.85] | 46 / 50 |
| dali: answered unknown | 6.00 % [2.06, 16.22] | 3 / 50 |
| dali: named wrong (#869 rule) | 2.00 % [0.35, 10.50] | 1 / 50 |
| swd: member named | 60.00 % [46.18, 72.39] | 30 / 50 |
| swd: family named (member or family) | 62.00 % [48.15, 74.14] | 31 / 50 |
| swd: answered unknown | 32.00 % [20.76, 45.81] | 16 / 50 |
| swd: named wrong (#869 rule) | 8.00 % [3.15, 18.84] | 4 / 50 |
| nec_ir: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| nec_ir: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| nec_ir: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| nec_ir: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| jtag: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| jtag: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| jtag: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| jtag: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| usb_ls: member named | 78.00 % [64.76, 87.25] | 39 / 50 |
| usb_ls: family named (member or family) | 78.00 % [64.76, 87.25] | 39 / 50 |
| usb_ls: answered unknown | 22.00 % [12.75, 35.24] | 11 / 50 |
| usb_ls: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| family uart-like: named | 89.50 % [84.48, 93.03] | 179 / 200 |
| family uart-like: named wrong (another family) | 0.00 % [0.00, 1.88] | 0 / 200 |
| family bit-stuffed: named | 77.00 % [67.85, 84.16] | 77 / 100 |
| family bit-stuffed: named wrong (another family) | 7.00 % [3.43, 13.75] | 7 / 100 |
| family clocked: named | 93.33 % [89.93, 95.64] | 280 / 300 |
| family clocked: named wrong (another family) | 1.00 % [0.34, 2.90] | 3 / 300 |
| family single-wire-pulses: named | 90.00 % [84.16, 93.85] | 135 / 150 |
| family single-wire-pulses: named wrong (another family) | 0.67 % [0.12, 3.68] | 1 / 150 |
| family manchester: named | 92.00 % [81.16, 96.85] | 46 / 50 |
| family manchester: named wrong (another family) | 2.00 % [0.35, 10.50] | 1 / 50 |
| known traffic: member named | 84.00 % [81.30, 86.38] | 672 / 800 |
| known traffic: family named (member or family) | 89.62 % [87.32, 91.55] | 717 / 800 |
| known traffic: named wrong (another family) | 1.50 % [0.86, 2.60] | 12 / 800 |
| known traffic: named wrong (#869 rule) | 7.12 % [5.54, 9.12] | 57 / 800 |
| unknown traffic named (wrong) | 3.00 % [1.38, 6.39] | 6 / 200 |
| unknown kind noise: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind idle: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind stuck: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind eth_10bt: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind usb_fs: named (wrong) | 15.00 % [7.06, 29.07] | 6 / 40 |

### time to a correct answer (from the first edge)

| | n | median µs | 95th µs | median bit times | 95th bit times |
|---|---|---|---|---|---|
| uart (member named) | 28 | 8441.0 | 25929.1 | 356.48 | 2557.86 |
| can_2a (member named) | 38 | 4400.1 | 6360.0 | 799.16 | 4915.41 |
| i2c (member named) | 50 | 1602.1 | 6267.0 | 301.15 | 1794.17 |
| midi (member named) | 48 | 3185.7 | 8664.1 | 99.65 | 268.51 |
| dmx512 (member named) | 48 | 1490.8 | 1553.1 | 373.21 | 388.64 |
| ws2812 (member named) | 40 | 5225.8 | 6381.9 | 4030.81 | 5167.35 |
| i2s (member named) | 49 | 5205.6 | 5410.8 | 15318.64 | 31640.85 |
| modbus_rtu (member named) | 44 | 12627.3 | 39140.7 | 120.68 | 341.80 |
| ps2 (member named) | 49 | 2548.6 | 8682.1 | 33.26 | 110.39 |
| spi (member named) | 18 | 1475.5 | 6140.3 | 441.80 | 2891.74 |
| onewire (member named) | 45 | 3585.3 | 3865.4 | 43.00 | 47.27 |
| dali (member named) | 46 | 30481.4 | 38550.9 | 36.48 | 45.99 |
| swd (member named) | 30 | 5146.7 | 5409.4 | 10458.46 | 25745.85 |
| nec_ir (member named) | 50 | 40787.2 | 45414.6 | 73.12 | 77.12 |
| jtag (member named) | 50 | 5116.5 | 18623.7 | 20167.93 | 93258.47 |
| usb_ls (member named) | 39 | 5289.6 | 5505.3 | 7931.40 | 8256.21 |
| family uart-like (named) | 179 | 3314.7 | 31342.4 | 262.01 | 1116.35 |
| family bit-stuffed (named) | 77 | 5272.5 | 6227.3 | 7636.71 | 8254.59 |
| family clocked (named) | 280 | 5133.9 | 8637.8 | 5355.73 | 50189.64 |
| family single-wire-pulses (named) | 135 | 5535.1 | 43717.6 | 73.11 | 4535.02 |
| family manchester (named) | 46 | 30481.4 | 38550.9 | 36.48 | 45.99 |
| all known traffic (family named) | 717 | 5188.8 | 39940.5 | 346.35 | 25569.24 |

Times over known members named exactly, cycles (median, p95, samples):
  step one: 15684, 1168041, 672
  load: 52488, 52490, 672
  step two: 202282, 922200, 672
  total: 258717, 2002108, 672

Times to an explicit unknown, cycles (median, p95, samples):
  step one, correct: 184885, 1197422, 128
  step one, on known traffic: 2629, 181709, 20
  step two, correct: 496026, 4310339, 26
  step two, on known traffic: 292113, 1548062, 51

Step-one verdicts by true label:
  uart: bit-stuffed 4, single-wire-pulses 11, uart-like 33, unknown 2
  can_2a: bit-stuffed 38, clocked 1, single-wire-pulses 4, uart-like 7
  i2c: clocked 50
  midi: uart-like 50
  dmx512: uart-like 50
  ws2812: clocked 10, single-wire-pulses 40
  i2s: clocked 50
  modbus_rtu: bit-stuffed 1, single-wire-pulses 1, uart-like 47, unknown 1
  ps2: clocked 49, single-wire-pulses 1
  spi: clocked 50
  onewire: single-wire-pulses 45, uart-like 2, unknown 3
  dali: manchester 47, uart-like 3
  swd: bit-stuffed 5, clocked 38, single-wire-pulses 3, unknown 4
  nec_ir: single-wire-pulses 50
  jtag: clocked 50
  usb_ls: bit-stuffed 39, clocked 1, unknown 10
  unknown: bit-stuffed 5, clocked 21, no answer 40, single-wire-pulses 5, uart-like 1, unknown 128
