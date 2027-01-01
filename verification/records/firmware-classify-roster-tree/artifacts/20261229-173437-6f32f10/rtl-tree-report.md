### roster-v4 set, results from rtl-results.jsonl: member x answer

| label \ answer | uart | can_2a | i2c | midi | dmx512 | ws2812 | i2s | modbus_rtu | ps2 | spi | onewire | dali | swd | nec_ir | jtag | usb_ls | unknown | no answer |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| uart | 32 | 4 | 0 | 1 | 0 | 0 | 0 | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 8 |
| can_2a | 0 | 34 | 0 | 0 | 4 | 7 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 5 |
| i2c | 0 | 0 | 44 | 0 | 0 | 0 | 0 | 0 | 4 | 0 | 0 | 0 | 2 | 0 | 0 | 0 | 0 | 0 |
| midi | 0 | 0 | 0 | 48 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 2 |
| dmx512 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| ws2812 | 0 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| i2s | 0 | 0 | 0 | 0 | 0 | 0 | 36 | 0 | 0 | 0 | 0 | 0 | 10 | 0 | 0 | 0 | 0 | 4 |
| modbus_rtu | 8 | 1 | 0 | 2 | 0 | 0 | 0 | 33 | 0 | 0 | 1 | 5 | 0 | 0 | 0 | 0 | 0 | 0 |
| ps2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 47 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 |
| spi | 0 | 0 | 1 | 0 | 0 | 0 | 7 | 0 | 0 | 15 | 0 | 0 | 0 | 0 | 19 | 0 | 2 | 6 |
| onewire | 8 | 1 | 0 | 0 | 0 | 0 | 0 | 2 | 0 | 0 | 39 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| dali | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 46 | 0 | 0 | 0 | 0 | 0 | 2 |
| swd | 0 | 0 | 0 | 0 | 0 | 16 | 0 | 0 | 0 | 0 | 0 | 0 | 10 | 0 | 0 | 2 | 0 | 22 |
| nec_ir | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 |
| jtag | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 17 | 0 | 0 | 32 |
| usb_ls | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 45 | 1 | 3 |
| unknown | 0 | 0 | 2 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 5 | 0 | 14 | 0 | 0 | 27 | 82 | 69 |

### family x family of the answer

| family \ answer | uart-like | bit-stuffed | clocked | single-wire-pulses | manchester | unknown | no answer |
|---|---|---|---|---|---|---|---|
| uart-like | 179 | 5 | 0 | 1 | 5 | 0 | 10 |
| bit-stuffed | 4 | 79 | 1 | 7 | 0 | 1 | 8 |
| clocked | 0 | 2 | 213 | 16 | 0 | 2 | 67 |
| single-wire-pulses | 10 | 1 | 0 | 139 | 0 | 0 | 0 |
| manchester | 2 | 0 | 0 | 0 | 46 | 0 | 2 |
| unknown | 0 | 27 | 17 | 5 | 0 | 82 | 69 |

### rates

| rate | value % [95 % Wilson] | k / n |
|---|---|---|
| wrong name, all traces (#869 rule) | 16.30 % [14.14, 18.72] | 163 / 1000 |
| wrong family, all traces | 10.30 % [8.57, 12.34] | 103 / 1000 |
| uart: member named | 64.00 % [50.14, 75.86] | 32 / 50 |
| uart: family named (member or family) | 76.00 % [62.59, 85.70] | 38 / 50 |
| uart: answered unknown | 16.00 % [8.34, 28.51] | 8 / 50 |
| uart: named wrong (#869 rule) | 20.00 % [11.24, 33.04] | 10 / 50 |
| can_2a: member named | 68.00 % [54.19, 79.24] | 34 / 50 |
| can_2a: family named (member or family) | 68.00 % [54.19, 79.24] | 34 / 50 |
| can_2a: answered unknown | 10.00 % [4.35, 21.36] | 5 / 50 |
| can_2a: named wrong (#869 rule) | 22.00 % [12.75, 35.24] | 11 / 50 |
| i2c: member named | 88.00 % [76.20, 94.38] | 44 / 50 |
| i2c: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| i2c: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| i2c: named wrong (#869 rule) | 12.00 % [5.62, 23.80] | 6 / 50 |
| midi: member named | 96.00 % [86.54, 98.90] | 48 / 50 |
| midi: family named (member or family) | 96.00 % [86.54, 98.90] | 48 / 50 |
| midi: answered unknown | 4.00 % [1.10, 13.46] | 2 / 50 |
| midi: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| dmx512: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| dmx512: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| dmx512: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| dmx512: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| ws2812: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| ws2812: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| ws2812: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| ws2812: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| i2s: member named | 72.00 % [58.33, 82.53] | 36 / 50 |
| i2s: family named (member or family) | 92.00 % [81.16, 96.85] | 46 / 50 |
| i2s: answered unknown | 8.00 % [3.15, 18.84] | 4 / 50 |
| i2s: named wrong (#869 rule) | 20.00 % [11.24, 33.04] | 10 / 50 |
| modbus_rtu: member named | 66.00 % [52.15, 77.56] | 33 / 50 |
| modbus_rtu: family named (member or family) | 86.00 % [73.81, 93.05] | 43 / 50 |
| modbus_rtu: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| modbus_rtu: named wrong (#869 rule) | 34.00 % [22.44, 47.85] | 17 / 50 |
| ps2: member named | 94.00 % [83.78, 97.94] | 47 / 50 |
| ps2: family named (member or family) | 94.00 % [83.78, 97.94] | 47 / 50 |
| ps2: answered unknown | 6.00 % [2.06, 16.22] | 3 / 50 |
| ps2: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| spi: member named | 30.00 % [19.10, 43.75] | 15 / 50 |
| spi: family named (member or family) | 84.00 % [71.49, 91.66] | 42 / 50 |
| spi: answered unknown | 16.00 % [8.34, 28.51] | 8 / 50 |
| spi: named wrong (#869 rule) | 54.00 % [40.40, 67.03] | 27 / 50 |
| onewire: member named | 78.00 % [64.76, 87.25] | 39 / 50 |
| onewire: family named (member or family) | 78.00 % [64.76, 87.25] | 39 / 50 |
| onewire: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| onewire: named wrong (#869 rule) | 22.00 % [12.75, 35.24] | 11 / 50 |
| dali: member named | 92.00 % [81.16, 96.85] | 46 / 50 |
| dali: family named (member or family) | 92.00 % [81.16, 96.85] | 46 / 50 |
| dali: answered unknown | 4.00 % [1.10, 13.46] | 2 / 50 |
| dali: named wrong (#869 rule) | 4.00 % [1.10, 13.46] | 2 / 50 |
| swd: member named | 20.00 % [11.24, 33.04] | 10 / 50 |
| swd: family named (member or family) | 20.00 % [11.24, 33.04] | 10 / 50 |
| swd: answered unknown | 44.00 % [31.16, 57.69] | 22 / 50 |
| swd: named wrong (#869 rule) | 36.00 % [24.14, 49.86] | 18 / 50 |
| nec_ir: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| nec_ir: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| nec_ir: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| nec_ir: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| jtag: member named | 34.00 % [22.44, 47.85] | 17 / 50 |
| jtag: family named (member or family) | 36.00 % [24.14, 49.86] | 18 / 50 |
| jtag: answered unknown | 64.00 % [50.14, 75.86] | 32 / 50 |
| jtag: named wrong (#869 rule) | 2.00 % [0.35, 10.50] | 1 / 50 |
| usb_ls: member named | 90.00 % [78.64, 95.65] | 45 / 50 |
| usb_ls: family named (member or family) | 90.00 % [78.64, 95.65] | 45 / 50 |
| usb_ls: answered unknown | 8.00 % [3.15, 18.84] | 4 / 50 |
| usb_ls: named wrong (#869 rule) | 2.00 % [0.35, 10.50] | 1 / 50 |
| family uart-like: named | 89.50 % [84.48, 93.03] | 179 / 200 |
| family uart-like: named wrong (another family) | 5.50 % [3.10, 9.58] | 11 / 200 |
| family bit-stuffed: named | 79.00 % [70.02, 85.83] | 79 / 100 |
| family bit-stuffed: named wrong (another family) | 12.00 % [7.00, 19.81] | 12 / 100 |
| family clocked: named | 71.00 % [65.63, 75.84] | 213 / 300 |
| family clocked: named wrong (another family) | 6.00 % [3.83, 9.28] | 18 / 300 |
| family single-wire-pulses: named | 92.67 % [87.35, 95.86] | 139 / 150 |
| family single-wire-pulses: named wrong (another family) | 7.33 % [4.14, 12.65] | 11 / 150 |
| family manchester: named | 92.00 % [81.16, 96.85] | 46 / 50 |
| family manchester: named wrong (another family) | 4.00 % [1.10, 13.46] | 2 / 50 |
| known traffic: member named | 74.50 % [71.37, 77.40] | 596 / 800 |
| known traffic: family named (member or family) | 82.00 % [79.19, 84.51] | 656 / 800 |
| known traffic: named wrong (another family) | 6.75 % [5.21, 8.70] | 54 / 800 |
| known traffic: named wrong (#869 rule) | 14.25 % [12.00, 16.84] | 114 / 800 |
| unknown traffic named (wrong) | 24.50 % [19.06, 30.90] | 49 / 200 |
| unknown kind noise: named (wrong) | 12.50 % [5.46, 26.11] | 5 / 40 |
| unknown kind idle: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind stuck: named (wrong) | 7.50 % [2.58, 19.86] | 3 / 40 |
| unknown kind eth_10bt: named (wrong) | 35.00 % [22.13, 50.49] | 14 / 40 |
| unknown kind usb_fs: named (wrong) | 67.50 % [52.02, 79.92] | 27 / 40 |

### time to a correct answer (from the first edge)

| | n | median µs | 95th µs | median bit times | 95th bit times |
|---|---|---|---|---|---|
| uart (member named) | 32 | 1119.7 | 15617.3 | 85.11 | 139.50 |
| can_2a (member named) | 34 | 257.6 | 719.6 | 41.75 | 86.65 |
| i2c (member named) | 44 | 80.6 | 299.6 | 13.48 | 17.26 |
| midi (member named) | 48 | 986.3 | 1191.3 | 30.54 | 37.21 |
| dmx512 (member named) | 50 | 271.1 | 316.6 | 68.22 | 79.57 |
| ws2812 (member named) | 50 | 39.5 | 41.7 | 32.03 | 38.11 |
| i2s (member named) | 36 | 42.3 | 50.3 | 128.11 | 308.15 |
| modbus_rtu (member named) | 33 | 4709.6 | 12116.4 | 55.70 | 203.09 |
| ps2 (member named) | 47 | 593.6 | 736.5 | 7.35 | 9.58 |
| spi (member named) | 15 | 71.3 | 152.3 | 14.57 | 66.33 |
| onewire (member named) | 39 | 1785.9 | 2032.6 | 21.35 | 24.93 |
| dali (member named) | 46 | 10289.9 | 11463.9 | 12.32 | 13.57 |
| swd (member named) | 10 | 44.7 | 67.4 | 220.57 | 269.94 |
| nec_ir (member named) | 50 | 25130.8 | 28538.0 | 45.11 | 51.10 |
| jtag (member named) | 17 | 38.5 | 40.4 | 39.41 | 154.83 |
| usb_ls (member named) | 45 | 47.3 | 52.5 | 70.91 | 78.73 |
| family uart-like (named) | 179 | 963.7 | 12682.3 | 52.84 | 106.15 |
| family bit-stuffed (named) | 79 | 51.9 | 574.6 | 67.81 | 80.26 |
| family clocked (named) | 213 | 51.0 | 685.7 | 17.26 | 257.15 |
| family single-wire-pulses (named) | 139 | 1785.9 | 27880.9 | 31.32 | 49.10 |
| family manchester (named) | 46 | 10289.9 | 11463.9 | 12.32 | 13.57 |
| all known traffic (family named) | 656 | 306.1 | 23428.7 | 38.00 | 136.51 |
