### roster-v4 set, results from rtl-results.jsonl: member x answer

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
| onewire | 10 | 0 | 0 | 0 | 0 | 40 | 0 |
| dali | 31 | 0 | 0 | 0 | 0 | 19 | 0 |
| swd | 0 | 0 | 19 | 0 | 14 | 1 | 16 |
| nec_ir | 4 | 0 | 0 | 0 | 0 | 46 | 0 |
| jtag | 0 | 0 | 0 | 26 | 0 | 0 | 24 |
| usb_ls | 0 | 0 | 50 | 0 | 0 | 0 | 0 |
| unknown | 0 | 0 | 63 | 0 | 0 | 117 | 20 |

### family x family of the answer

| family \ answer | uart-like | bit-stuffed | clocked | single-wire-pulses | manchester | unknown | no answer |
|---|---|---|---|---|---|---|---|
| uart-like | 83 | 1 | 0 | 0 | 0 | 113 | 3 |
| bit-stuffed | 0 | 6 | 50 | 0 | 0 | 39 | 5 |
| clocked | 1 | 0 | 228 | 14 | 0 | 9 | 48 |
| single-wire-pulses | 14 | 0 | 0 | 46 | 0 | 90 | 0 |
| manchester | 31 | 0 | 0 | 0 | 0 | 19 | 0 |
| unknown | 0 | 0 | 63 | 0 | 0 | 117 | 20 |

### rates

| rate | value % [95 % Wilson] | k / n |
|---|---|---|
| wrong name, all traces (#869 rule) | 38.00 % [35.04, 41.05] | 380 / 1000 |
| wrong family, all traces | 17.40 % [15.18, 19.87] | 174 / 1000 |
| uart: member named | 22.00 % [12.75, 35.24] | 11 / 50 |
| uart: family named (member or family) | 22.00 % [12.75, 35.24] | 11 / 50 |
| uart: answered unknown | 76.00 % [62.59, 85.70] | 38 / 50 |
| uart: named wrong (#869 rule) | 2.00 % [0.35, 10.50] | 1 / 50 |
| can_2a: member named | 12.00 % [5.62, 23.80] | 6 / 50 |
| can_2a: family named (member or family) | 12.00 % [5.62, 23.80] | 6 / 50 |
| can_2a: answered unknown | 88.00 % [76.20, 94.38] | 44 / 50 |
| can_2a: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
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
| onewire: answered unknown | 80.00 % [66.96, 88.76] | 40 / 50 |
| onewire: named wrong (#869 rule) | 20.00 % [11.24, 33.04] | 10 / 50 |
| dali: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| dali: family named (member or family) | 0.00 % [0.00, 7.13] | 0 / 50 |
| dali: answered unknown | 38.00 % [25.86, 51.85] | 19 / 50 |
| dali: named wrong (#869 rule) | 62.00 % [48.15, 74.14] | 31 / 50 |
| swd: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| swd: family named (member or family) | 38.00 % [25.86, 51.85] | 19 / 50 |
| swd: answered unknown | 34.00 % [22.44, 47.85] | 17 / 50 |
| swd: named wrong (#869 rule) | 66.00 % [52.15, 77.56] | 33 / 50 |
| nec_ir: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| nec_ir: family named (member or family) | 0.00 % [0.00, 7.13] | 0 / 50 |
| nec_ir: answered unknown | 92.00 % [81.16, 96.85] | 46 / 50 |
| nec_ir: named wrong (#869 rule) | 8.00 % [3.15, 18.84] | 4 / 50 |
| jtag: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| jtag: family named (member or family) | 52.00 % [38.51, 65.20] | 26 / 50 |
| jtag: answered unknown | 48.00 % [34.80, 61.49] | 24 / 50 |
| jtag: named wrong (#869 rule) | 52.00 % [38.51, 65.20] | 26 / 50 |
| usb_ls: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| usb_ls: family named (member or family) | 0.00 % [0.00, 7.13] | 0 / 50 |
| usb_ls: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| usb_ls: named wrong (#869 rule) | 100.00 % [92.87, 100.00] | 50 / 50 |
| family uart-like: named | 41.50 % [34.89, 48.43] | 83 / 200 |
| family uart-like: named wrong (another family) | 0.50 % [0.09, 2.78] | 1 / 200 |
| family bit-stuffed: named | 6.00 % [2.78, 12.48] | 6 / 100 |
| family bit-stuffed: named wrong (another family) | 50.00 % [40.38, 59.62] | 50 / 100 |
| family clocked: named | 76.00 % [70.86, 80.48] | 228 / 300 |
| family clocked: named wrong (another family) | 5.00 % [3.05, 8.08] | 15 / 300 |
| family single-wire-pulses: named | 30.67 % [23.85, 38.45] | 46 / 150 |
| family single-wire-pulses: named wrong (another family) | 9.33 % [5.64, 15.06] | 14 / 150 |
| family manchester: named | 0.00 % [0.00, 7.13] | 0 / 50 |
| family manchester: named wrong (another family) | 62.00 % [48.15, 74.14] | 31 / 50 |
| known traffic: member named | 19.62 % [17.02, 22.52] | 157 / 800 |
| known traffic: family named (member or family) | 45.38 % [41.96, 48.84] | 363 / 800 |
| known traffic: named wrong (another family) | 13.88 % [11.65, 16.44] | 111 / 800 |
| known traffic: named wrong (#869 rule) | 39.62 % [36.29, 43.06] | 317 / 800 |
| unknown traffic named (wrong) | 31.50 % [25.46, 38.23] | 63 / 200 |
| unknown kind noise: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind idle: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind stuck: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind eth_10bt: named (wrong) | 100.00 % [91.24, 100.00] | 40 / 40 |
| unknown kind usb_fs: named (wrong) | 57.50 % [42.20, 71.49] | 23 / 40 |

### time to a correct answer (from the first edge)

| | n | median µs | 95th µs | median bit times | 95th bit times |
|---|---|---|---|---|---|
| uart (member named) | 11 | 1902.6 | 3638.6 | 27.90 | 51.58 |
| can_2a (member named) | 6 | 65.4 | 97.9 | 49.32 | 56.06 |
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
| family uart-like (named) | 83 | 486.7 | 1986.3 | 51.58 | 76.69 |
| family bit-stuffed (named) | 6 | 65.4 | 97.9 | 49.32 | 56.06 |
| family clocked (named) | 228 | 36.9 | 629.0 | 26.84 | 217.06 |
| family single-wire-pulses (named) | 46 | 28.7 | 30.8 | 23.87 | 27.81 |
| family manchester (named) | 0 | n/a | n/a | n/a | n/a |
| all known traffic (family named) | 363 | 47.8 | 866.5 | 27.15 | 167.03 |
