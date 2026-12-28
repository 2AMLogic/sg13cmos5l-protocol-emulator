### roster-v4 set, RTL results of classify_roster.hex: member x answer

| label \ answer | uart | can_2a | i2c | midi | dmx512 | ws2812 | i2s | modbus_rtu | ps2 | spi | onewire | dali | swd | nec_ir | jtag | usb_ls | unknown | no answer |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| uart | 26 | 4 | 0 | 7 | 0 | 0 | 0 | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 8 |
| can_2a | 0 | 41 | 0 | 0 | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 5 |
| i2c | 0 | 0 | 42 | 0 | 0 | 0 | 0 | 0 | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 4 | 0 |
| midi | 0 | 0 | 0 | 48 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 2 |
| dmx512 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| ws2812 | 0 | 0 | 0 | 0 | 0 | 40 | 0 | 0 | 0 | 0 | 0 | 0 | 10 | 0 | 0 | 0 | 0 | 0 |
| i2s | 0 | 0 | 0 | 0 | 0 | 0 | 36 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 10 | 4 |
| modbus_rtu | 0 | 1 | 0 | 10 | 0 | 0 | 0 | 33 | 0 | 0 | 1 | 5 | 0 | 0 | 0 | 0 | 0 | 0 |
| ps2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 47 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 |
| spi | 0 | 0 | 8 | 0 | 0 | 0 | 7 | 0 | 1 | 28 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 6 |
| onewire | 8 | 1 | 0 | 0 | 0 | 0 | 0 | 2 | 0 | 0 | 39 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| dali | 0 | 0 | 0 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 46 | 0 | 0 | 0 | 0 | 0 | 2 |
| swd | 0 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 2 | 10 | 22 |
| nec_ir | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 |
| jtag | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 16 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 33 |
| usb_ls | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 45 | 2 | 3 |
| unknown | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 4 | 0 | 0 | 0 | 0 | 27 | 98 | 69 |

### family x family of the answer

| family \ answer | uart-like | bit-stuffed | clocked | single-wire-pulses | manchester | unknown | no answer |
|---|---|---|---|---|---|---|---|
| uart-like | 179 | 5 | 0 | 1 | 5 | 0 | 10 |
| bit-stuffed | 4 | 86 | 0 | 0 | 0 | 2 | 8 |
| clocked | 0 | 4 | 204 | 0 | 0 | 24 | 68 |
| single-wire-pulses | 10 | 1 | 10 | 129 | 0 | 0 | 0 |
| manchester | 2 | 0 | 0 | 0 | 46 | 0 | 2 |
| unknown | 0 | 27 | 2 | 4 | 0 | 98 | 69 |

### rates

| rate | value % [95 % Wilson] | k / n |
|---|---|---|
| wrong name, all traces (#869 rule) | 13.40 % [11.43, 15.65] | 134 / 1000 |
| wrong family, all traces | 7.50 % [6.03, 9.30] | 75 / 1000 |
| uart: member named | 52.00 % [38.51, 65.20] | 26 / 50 |
| uart: family named (member or family) | 76.00 % [62.59, 85.70] | 38 / 50 |
| uart: answered unknown | 16.00 % [8.34, 28.51] | 8 / 50 |
| uart: named wrong (#869 rule) | 32.00 % [20.76, 45.81] | 16 / 50 |
| can_2a: member named | 82.00 % [69.20, 90.23] | 41 / 50 |
| can_2a: family named (member or family) | 82.00 % [69.20, 90.23] | 41 / 50 |
| can_2a: answered unknown | 10.00 % [4.35, 21.36] | 5 / 50 |
| can_2a: named wrong (#869 rule) | 8.00 % [3.15, 18.84] | 4 / 50 |
| i2c: member named | 84.00 % [71.49, 91.66] | 42 / 50 |
| i2c: family named (member or family) | 92.00 % [81.16, 96.85] | 46 / 50 |
| i2c: answered unknown | 8.00 % [3.15, 18.84] | 4 / 50 |
| i2c: named wrong (#869 rule) | 8.00 % [3.15, 18.84] | 4 / 50 |
| midi: member named | 96.00 % [86.54, 98.90] | 48 / 50 |
| midi: family named (member or family) | 96.00 % [86.54, 98.90] | 48 / 50 |
| midi: answered unknown | 4.00 % [1.10, 13.46] | 2 / 50 |
| midi: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| dmx512: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| dmx512: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| dmx512: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| dmx512: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| ws2812: member named | 80.00 % [66.96, 88.76] | 40 / 50 |
| ws2812: family named (member or family) | 80.00 % [66.96, 88.76] | 40 / 50 |
| ws2812: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| ws2812: named wrong (#869 rule) | 20.00 % [11.24, 33.04] | 10 / 50 |
| i2s: member named | 72.00 % [58.33, 82.53] | 36 / 50 |
| i2s: family named (member or family) | 72.00 % [58.33, 82.53] | 36 / 50 |
| i2s: answered unknown | 28.00 % [17.47, 41.67] | 14 / 50 |
| i2s: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| modbus_rtu: member named | 66.00 % [52.15, 77.56] | 33 / 50 |
| modbus_rtu: family named (member or family) | 86.00 % [73.81, 93.05] | 43 / 50 |
| modbus_rtu: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| modbus_rtu: named wrong (#869 rule) | 34.00 % [22.44, 47.85] | 17 / 50 |
| ps2: member named | 94.00 % [83.78, 97.94] | 47 / 50 |
| ps2: family named (member or family) | 94.00 % [83.78, 97.94] | 47 / 50 |
| ps2: answered unknown | 6.00 % [2.06, 16.22] | 3 / 50 |
| ps2: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| spi: member named | 56.00 % [42.31, 68.84] | 28 / 50 |
| spi: family named (member or family) | 88.00 % [76.20, 94.38] | 44 / 50 |
| spi: answered unknown | 12.00 % [5.62, 23.80] | 6 / 50 |
| spi: named wrong (#869 rule) | 32.00 % [20.76, 45.81] | 16 / 50 |
| onewire: member named | 78.00 % [64.76, 87.25] | 39 / 50 |
| onewire: family named (member or family) | 78.00 % [64.76, 87.25] | 39 / 50 |
| onewire: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| onewire: named wrong (#869 rule) | 22.00 % [12.75, 35.24] | 11 / 50 |
| dali: member named | 92.00 % [81.16, 96.85] | 46 / 50 |
| dali: family named (member or family) | 92.00 % [81.16, 96.85] | 46 / 50 |
| dali: answered unknown | 4.00 % [1.10, 13.46] | 2 / 50 |
| dali: named wrong (#869 rule) | 4.00 % [1.10, 13.46] | 2 / 50 |
| swd: member named | 28.00 % [17.47, 41.67] | 14 / 50 |
| swd: family named (member or family) | 28.00 % [17.47, 41.67] | 14 / 50 |
| swd: answered unknown | 64.00 % [50.14, 75.86] | 32 / 50 |
| swd: named wrong (#869 rule) | 8.00 % [3.15, 18.84] | 4 / 50 |
| nec_ir: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| nec_ir: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| nec_ir: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| nec_ir: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| jtag: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| jtag: family named (member or family) | 34.00 % [22.44, 47.85] | 17 / 50 |
| jtag: answered unknown | 66.00 % [52.15, 77.56] | 33 / 50 |
| jtag: named wrong (#869 rule) | 34.00 % [22.44, 47.85] | 17 / 50 |
| usb_ls: member named | 90.00 % [78.64, 95.65] | 45 / 50 |
| usb_ls: family named (member or family) | 90.00 % [78.64, 95.65] | 45 / 50 |
| usb_ls: answered unknown | 10.00 % [4.35, 21.36] | 5 / 50 |
| usb_ls: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| family uart-like: named | 89.50 % [84.48, 93.03] | 179 / 200 |
| family uart-like: named wrong (another family) | 5.50 % [3.10, 9.58] | 11 / 200 |
| family bit-stuffed: named | 86.00 % [77.86, 91.47] | 86 / 100 |
| family bit-stuffed: named wrong (another family) | 4.00 % [1.57, 9.84] | 4 / 100 |
| family clocked: named | 68.00 % [62.52, 73.02] | 204 / 300 |
| family clocked: named wrong (another family) | 1.33 % [0.52, 3.38] | 4 / 300 |
| family single-wire-pulses: named | 86.00 % [79.54, 90.66] | 129 / 150 |
| family single-wire-pulses: named wrong (another family) | 14.00 % [9.34, 20.46] | 21 / 150 |
| family manchester: named | 92.00 % [81.16, 96.85] | 46 / 50 |
| family manchester: named wrong (another family) | 4.00 % [1.10, 13.46] | 2 / 50 |
| known traffic: member named | 73.12 % [69.95, 76.08] | 585 / 800 |
| known traffic: family named (member or family) | 80.50 % [77.61, 83.10] | 644 / 800 |
| known traffic: named wrong (another family) | 5.25 % [3.91, 7.02] | 42 / 800 |
| known traffic: named wrong (#869 rule) | 12.62 % [10.50, 15.11] | 101 / 800 |
| unknown traffic named (wrong) | 16.50 % [12.00, 22.27] | 33 / 200 |
| unknown kind noise: named (wrong) | 10.00 % [3.96, 23.05] | 4 / 40 |
| unknown kind idle: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind stuck: named (wrong) | 5.00 % [1.38, 16.50] | 2 / 40 |
| unknown kind eth_10bt: named (wrong) | 17.50 % [8.75, 31.95] | 7 / 40 |
| unknown kind usb_fs: named (wrong) | 50.00 % [35.20, 64.80] | 20 / 40 |

### time to a correct answer (from the first edge)

| | n | median µs | 95th µs | median bit times | 95th bit times |
|---|---|---|---|---|---|
| uart (member named) | 26 | 537.1 | 8088.6 | 93.46 | 139.24 |
| can_2a (member named) | 41 | 221.5 | 646.4 | 43.51 | 86.48 |
| i2c (member named) | 42 | 83.3 | 299.0 | 13.07 | 17.05 |
| midi (member named) | 48 | 985.3 | 1190.4 | 30.51 | 37.18 |
| dmx512 (member named) | 50 | 270.5 | 316.1 | 68.08 | 79.43 |
| ws2812 (member named) | 40 | 40.4 | 42.1 | 31.54 | 36.84 |
| i2s (member named) | 36 | 41.7 | 49.7 | 126.26 | 304.48 |
| modbus_rtu (member named) | 33 | 4709.1 | 12115.8 | 55.67 | 203.09 |
| ps2 (member named) | 47 | 593.1 | 735.9 | 7.34 | 9.57 |
| spi (member named) | 28 | 38.4 | 59.9 | 75.86 | 305.83 |
| onewire (member named) | 39 | 1785.3 | 2032.1 | 21.34 | 24.92 |
| dali (member named) | 46 | 10289.3 | 11463.3 | 12.32 | 13.57 |
| swd (member named) | 14 | 37.5 | 44.4 | 72.90 | 75.58 |
| nec_ir (member named) | 50 | 25130.3 | 28537.4 | 45.10 | 51.10 |
| jtag (member named) | 0 | n/a | n/a | n/a | n/a |
| usb_ls (member named) | 45 | 46.7 | 52.0 | 70.07 | 77.89 |
| family uart-like (named) | 179 | 962.8 | 12681.3 | 52.78 | 105.89 |
| family bit-stuffed (named) | 86 | 52.4 | 564.5 | 66.80 | 80.15 |
| family clocked (named) | 204 | 50.5 | 685.1 | 17.14 | 199.92 |
| family single-wire-pulses (named) | 129 | 1841.2 | 27880.3 | 30.27 | 47.13 |
| family manchester (named) | 46 | 10289.3 | 11463.3 | 12.32 | 13.57 |
| all known traffic (family named) | 644 | 314.2 | 23428.1 | 38.96 | 126.30 |
