### roster set, results from rtl_rules.jsonl: member x answer

| label \ answer | uart | can | i2c | spi | ws2812 | unknown | no answer |
|---|---|---|---|---|---|---|---|
| uart | 11 | 1 | 0 | 0 | 0 | 35 | 3 |
| can_2a | 0 | 6 | 0 | 0 | 0 | 39 | 5 |
| i2c | 0 | 0 | 50 | 0 | 0 | 0 | 0 |
| midi | 25 | 0 | 0 | 0 | 0 | 25 | 0 |
| dmx512 | 37 | 0 | 0 | 0 | 0 | 13 | 0 |
| ws2812 | 0 | 0 | 0 | 0 | 46 | 4 | 0 |
| i2s | 0 | 0 | 11 | 37 | 0 | 0 | 2 |
| modbus_rtu | 10 | 0 | 0 | 0 | 0 | 40 | 0 |
| ps2 | 1 | 0 | 41 | 0 | 0 | 7 | 1 |
| spi | 0 | 0 | 0 | 44 | 0 | 1 | 5 |
| onewire | 0 | 0 | 0 | 0 | 0 | 50 | 0 |
| dali | 0 | 1 | 0 | 0 | 0 | 43 | 6 |
| swd | 0 | 0 | 23 | 0 | 13 | 0 | 14 |
| nec_ir | 4 | 0 | 0 | 0 | 0 | 46 | 0 |
| jtag | 0 | 0 | 0 | 22 | 0 | 0 | 28 |
| usb_ls | 0 | 0 | 50 | 0 | 0 | 0 | 0 |
| unknown | 0 | 15 | 23 | 0 | 1 | 144 | 17 |

### family x family of the answer

| family \ answer | uart-like | bit-stuffed | clocked | single-wire-pulses | manchester | unknown | no answer |
|---|---|---|---|---|---|---|---|
| uart-like | 83 | 1 | 0 | 0 | 0 | 113 | 3 |
| bit-stuffed | 0 | 6 | 50 | 0 | 0 | 39 | 5 |
| clocked | 1 | 0 | 228 | 13 | 0 | 8 | 50 |
| single-wire-pulses | 4 | 0 | 0 | 46 | 0 | 100 | 0 |
| manchester | 0 | 1 | 0 | 0 | 0 | 43 | 6 |
| unknown | 0 | 15 | 23 | 1 | 0 | 144 | 17 |

### rates

| rate | value % [95 % Wilson] | k / n |
|---|---|---|
| wrong name, all traces (#869 rule) | 32.10 % [29.28, 35.06] | 321 / 1000 |
| wrong family, all traces | 10.90 % [9.12, 12.98] | 109 / 1000 |
| uart: member named | 22.00 % [12.75, 35.24] | 11 / 50 |
| uart: family named (member or family) | 22.00 % [12.75, 35.24] | 11 / 50 |
| uart: answered unknown | 76.00 % [62.59, 85.70] | 38 / 50 |
| uart: named wrong (#869 rule) | 2.00 % [0.35, 10.50] | 1 / 50 |
| can_2a: member named | 12.00 % [5.62, 23.80] | 6 / 50 |
| can_2a: family named (member or family) | 12.00 % [5.62, 23.80] | 6 / 50 |
| can_2a: answered unknown | 88.00 % [76.20, 94.38] | 44 / 50 |
| can_2a: named wrong (#869 rule) | 12.00 % [5.62, 23.80] | 6 / 50 |
| i2c: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| i2c: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| i2c: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| i2c: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| midi: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| midi: family named (member or family) | 50.00 % [36.64, 63.36] | 25 / 50 |
| midi: answered unknown | 50.00 % [36.64, 63.36] | 25 / 50 |
| midi: named wrong (#869 rule) | 50.00 % [36.64, 63.36] | 25 / 50 |
| dmx512: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| dmx512: family named (member or family) | 74.00 % [60.45, 84.13] | 37 / 50 |
| dmx512: answered unknown | 26.00 % [15.87, 39.55] | 13 / 50 |
| dmx512: named wrong (#869 rule) | 74.00 % [60.45, 84.13] | 37 / 50 |
| ws2812: member named | 92.00 % [81.16, 96.85] | 46 / 50 |
| ws2812: family named (member or family) | 92.00 % [81.16, 96.85] | 46 / 50 |
| ws2812: answered unknown | 8.00 % [3.15, 18.84] | 4 / 50 |
| ws2812: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| i2s: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| i2s: family named (member or family) | 96.00 % [86.54, 98.90] | 48 / 50 |
| i2s: answered unknown | 4.00 % [1.10, 13.46] | 2 / 50 |
| i2s: named wrong (#869 rule) | 96.00 % [86.54, 98.90] | 48 / 50 |
| modbus_rtu: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| modbus_rtu: family named (member or family) | 20.00 % [11.24, 33.04] | 10 / 50 |
| modbus_rtu: answered unknown | 80.00 % [66.96, 88.76] | 40 / 50 |
| modbus_rtu: named wrong (#869 rule) | 20.00 % [11.24, 33.04] | 10 / 50 |
| ps2: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| ps2: family named (member or family) | 82.00 % [69.20, 90.23] | 41 / 50 |
| ps2: answered unknown | 16.00 % [8.34, 28.51] | 8 / 50 |
| ps2: named wrong (#869 rule) | 84.00 % [71.49, 91.66] | 42 / 50 |
| spi: member named | 88.00 % [76.20, 94.38] | 44 / 50 |
| spi: family named (member or family) | 88.00 % [76.20, 94.38] | 44 / 50 |
| spi: answered unknown | 12.00 % [5.62, 23.80] | 6 / 50 |
| spi: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| onewire: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| onewire: family named (member or family) | 0.00 % [0.00, 7.13] | 0 / 50 |
| onewire: answered unknown | 100.00 % [92.87, 100.00] | 50 / 50 |
| onewire: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| dali: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| dali: family named (member or family) | 0.00 % [0.00, 7.13] | 0 / 50 |
| dali: answered unknown | 98.00 % [89.50, 99.65] | 49 / 50 |
| dali: named wrong (#869 rule) | 2.00 % [0.35, 10.50] | 1 / 50 |
| swd: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| swd: family named (member or family) | 46.00 % [32.97, 59.60] | 23 / 50 |
| swd: answered unknown | 28.00 % [17.47, 41.67] | 14 / 50 |
| swd: named wrong (#869 rule) | 72.00 % [58.33, 82.53] | 36 / 50 |
| nec_ir: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| nec_ir: family named (member or family) | 0.00 % [0.00, 7.13] | 0 / 50 |
| nec_ir: answered unknown | 92.00 % [81.16, 96.85] | 46 / 50 |
| nec_ir: named wrong (#869 rule) | 8.00 % [3.15, 18.84] | 4 / 50 |
| jtag: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| jtag: family named (member or family) | 44.00 % [31.16, 57.69] | 22 / 50 |
| jtag: answered unknown | 56.00 % [42.31, 68.84] | 28 / 50 |
| jtag: named wrong (#869 rule) | 44.00 % [31.16, 57.69] | 22 / 50 |
| usb_ls: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| usb_ls: family named (member or family) | 0.00 % [0.00, 7.13] | 0 / 50 |
| usb_ls: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| usb_ls: named wrong (#869 rule) | 100.00 % [92.87, 100.00] | 50 / 50 |
| family uart-like: named | 41.50 % [34.89, 48.43] | 83 / 200 |
| family uart-like: named wrong (another family) | 0.50 % [0.09, 2.78] | 1 / 200 |
| family bit-stuffed: named | 6.00 % [2.78, 12.48] | 6 / 100 |
| family bit-stuffed: named wrong (another family) | 50.00 % [40.38, 59.62] | 50 / 100 |
| family clocked: named | 76.00 % [70.86, 80.48] | 228 / 300 |
| family clocked: named wrong (another family) | 4.67 % [2.80, 7.68] | 14 / 300 |
| family single-wire-pulses: named | 30.67 % [23.85, 38.45] | 46 / 150 |
| family single-wire-pulses: named wrong (another family) | 2.67 % [1.04, 6.66] | 4 / 150 |
| family manchester: named | 0.00 % [0.00, 7.13] | 0 / 50 |
| family manchester: named wrong (another family) | 2.00 % [0.35, 10.50] | 1 / 50 |
| known traffic: member named | 19.62 % [17.02, 22.52] | 157 / 800 |
| known traffic: family named (member or family) | 45.38 % [41.96, 48.84] | 363 / 800 |
| known traffic: named wrong (another family) | 8.75 % [6.98, 10.91] | 70 / 800 |
| known traffic: named wrong (#869 rule) | 35.25 % [32.02, 38.62] | 282 / 800 |
| unknown traffic named (wrong) | 19.50 % [14.61, 25.54] | 39 / 200 |
| unknown kind noise: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind idle: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind stuck: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind eth_10bt: named (wrong) | 40.00 % [26.35, 55.40] | 16 / 40 |
| unknown kind usb_fs: named (wrong) | 57.50 % [42.20, 71.49] | 23 / 40 |

### time to a correct answer (from the first edge)

| | n | median µs | 95th µs | median bit times | 95th bit times |
|---|---|---|---|---|---|
| uart (member named) | 11 | 1902.6 | 3638.6 | 27.90 | 51.58 |
| can_2a (member named) | 0 | n/a | n/a | n/a | n/a |
| i2c (member named) | 50 | 71.5 | 294.9 | 11.15 | 12.65 |
| midi (member named) | 0 | n/a | n/a | n/a | n/a |
| dmx512 (member named) | 0 | n/a | n/a | n/a | n/a |
| ws2812 (member named) | 46 | 28.7 | 30.8 | 23.87 | 27.81 |
| i2s (member named) | 0 | n/a | n/a | n/a | n/a |
| modbus_rtu (member named) | 0 | n/a | n/a | n/a | n/a |
| ps2 (member named) | 0 | n/a | n/a | n/a | n/a |
| spi (member named) | 44 | 28.3 | 101.8 | 25.05 | 137.37 |
| onewire (member named) | 0 | n/a | n/a | n/a | n/a |
| dali (member named) | 0 | n/a | n/a | n/a | n/a |
| swd (member named) | 0 | n/a | n/a | n/a | n/a |
| nec_ir (member named) | 0 | n/a | n/a | n/a | n/a |
| jtag (member named) | 0 | n/a | n/a | n/a | n/a |
| usb_ls (member named) | 0 | n/a | n/a | n/a | n/a |
| family uart-like (named) | 11 | 1902.6 | 3638.6 | 27.90 | 51.58 |
| family bit-stuffed (named) | 0 | n/a | n/a | n/a | n/a |
| family clocked (named) | 94 | 45.2 | 287.9 | 11.82 | 104.79 |
| family single-wire-pulses (named) | 46 | 28.7 | 30.8 | 23.87 | 27.81 |
| family manchester (named) | 0 | n/a | n/a | n/a | n/a |
| all known traffic (family named) | 151 | 33.6 | 1152.2 | 19.19 | 96.81 |
