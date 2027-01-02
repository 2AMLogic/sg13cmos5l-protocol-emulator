# independent-roster-v1 replay

## One step (host)

- At most 1% wrong names (184/1000) FAIL
- At least half exact for each member FAIL (i2c, spi, swd, jtag, usb_ls)
- Minimum recognition FAIL (bit-stuffed, usb_ls)

| Unknown traffic | False names | Explicit unknown | No answer |
|---|---|---:|---:|
| noise | i2c 2, i2s 2, onewire 3, spi 2, swd 4, usb_ls 1, ws2812 7 | 17 | 2 |
| idle | 0 | 0 | 40 |
| stuck | 0 | 0 | 40 |
| eth_10bt | swd 6 | 32 | 2 |
| usb_fs | 0 | 0 | 40 |

## Two steps (RTL)

- At most 1% wrong names (94/1000) FAIL
- At least half exact for each member FAIL (spi)
- Minimum recognition PASS

| Unknown traffic | False names | Explicit unknown | No answer |
|---|---|---:|---:|
| noise | nec_ir 1, onewire 2, ps2 3, spi 1, swd 1, ws2812 1 | 31 | 0 |
| idle | 0 | 0 | 40 |
| stuck | can_2a 2, nec_ir 1, onewire 1, uart 1 | 35 | 0 |
| eth_10bt | 0 | 40 | 0 |
| usb_fs | i2c 7, swd 1 | 32 | 0 |

### One step: member x answer

| label \ answer | uart | can_2a | i2c | midi | dmx512 | ws2812 | i2s | modbus_rtu | ps2 | spi | onewire | dali | swd | nec_ir | jtag | usb_ls | unknown | no answer |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| uart | 30 | 5 | 0 | 1 | 0 | 0 | 0 | 4 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 9 |
| can_2a | 0 | 27 | 0 | 0 | 6 | 17 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| i2c | 0 | 0 | 18 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 17 | 0 | 0 | 0 | 15 | 0 |
| midi | 0 | 0 | 0 | 48 | 0 | 0 | 0 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| dmx512 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| ws2812 | 0 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| i2s | 0 | 0 | 0 | 0 | 0 | 0 | 32 | 0 | 0 | 0 | 0 | 0 | 18 | 0 | 0 | 0 | 0 | 0 |
| modbus_rtu | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| ps2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| spi | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 5 | 0 | 0 | 0 | 0 | 39 | 0 | 3 | 3 |
| onewire | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| dali | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 40 | 0 | 10 | 0 | 0 | 0 | 0 |
| swd | 0 | 0 | 0 | 0 | 0 | 36 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 0 | 0 | 1 | 0 | 10 |
| nec_ir | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 |
| jtag | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 19 | 0 | 0 | 31 |
| usb_ls | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 50 |
| unknown | 0 | 0 | 2 | 0 | 0 | 7 | 2 | 0 | 0 | 2 | 3 | 0 | 10 | 0 | 0 | 1 | 49 | 124 |

### family x family of the answer

| family \ answer | uart-like | bit-stuffed | clocked | single-wire-pulses | manchester | unknown | no answer |
|---|---|---|---|---|---|---|---|
| uart-like | 185 | 5 | 0 | 1 | 0 | 0 | 9 |
| bit-stuffed | 6 | 27 | 0 | 17 | 0 | 0 | 50 |
| clocked | 0 | 1 | 201 | 36 | 0 | 18 | 44 |
| single-wire-pulses | 0 | 0 | 0 | 150 | 0 | 0 | 0 |
| manchester | 0 | 0 | 0 | 10 | 40 | 0 | 0 |
| unknown | 0 | 1 | 16 | 10 | 0 | 49 | 124 |

### rates

| rate | value % [95 % Wilson] | k / n |
|---|---|---|
| wrong name, all traces (#869 rule) | 18.40 % [16.12, 20.92] | 184 / 1000 |
| wrong family, all traces | 10.30 % [8.57, 12.34] | 103 / 1000 |
| uart: member named | 60.00 % [46.18, 72.39] | 30 / 50 |
| uart: family named (member or family) | 70.00 % [56.25, 80.90] | 35 / 50 |
| uart: answered unknown | 18.00 % [9.77, 30.80] | 9 / 50 |
| uart: named wrong (#869 rule) | 22.00 % [12.75, 35.24] | 11 / 50 |
| can_2a: member named | 54.00 % [40.40, 67.03] | 27 / 50 |
| can_2a: family named (member or family) | 54.00 % [40.40, 67.03] | 27 / 50 |
| can_2a: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| can_2a: named wrong (#869 rule) | 46.00 % [32.97, 59.60] | 23 / 50 |
| i2c: member named | 36.00 % [24.14, 49.86] | 18 / 50 |
| i2c: family named (member or family) | 70.00 % [56.25, 80.90] | 35 / 50 |
| i2c: answered unknown | 30.00 % [19.10, 43.75] | 15 / 50 |
| i2c: named wrong (#869 rule) | 34.00 % [22.44, 47.85] | 17 / 50 |
| midi: member named | 96.00 % [86.54, 98.90] | 48 / 50 |
| midi: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| midi: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| midi: named wrong (#869 rule) | 4.00 % [1.10, 13.46] | 2 / 50 |
| dmx512: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| dmx512: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| dmx512: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| dmx512: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| ws2812: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| ws2812: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| ws2812: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| ws2812: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| i2s: member named | 64.00 % [50.14, 75.86] | 32 / 50 |
| i2s: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| i2s: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| i2s: named wrong (#869 rule) | 36.00 % [24.14, 49.86] | 18 / 50 |
| modbus_rtu: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| modbus_rtu: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| modbus_rtu: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| modbus_rtu: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| ps2: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| ps2: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| ps2: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| ps2: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| spi: member named | 10.00 % [4.35, 21.36] | 5 / 50 |
| spi: family named (member or family) | 88.00 % [76.20, 94.38] | 44 / 50 |
| spi: answered unknown | 12.00 % [5.62, 23.80] | 6 / 50 |
| spi: named wrong (#869 rule) | 78.00 % [64.76, 87.25] | 39 / 50 |
| onewire: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| onewire: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| onewire: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| onewire: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| dali: member named | 80.00 % [66.96, 88.76] | 40 / 50 |
| dali: family named (member or family) | 80.00 % [66.96, 88.76] | 40 / 50 |
| dali: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| dali: named wrong (#869 rule) | 20.00 % [11.24, 33.04] | 10 / 50 |
| swd: member named | 6.00 % [2.06, 16.22] | 3 / 50 |
| swd: family named (member or family) | 6.00 % [2.06, 16.22] | 3 / 50 |
| swd: answered unknown | 20.00 % [11.24, 33.04] | 10 / 50 |
| swd: named wrong (#869 rule) | 74.00 % [60.45, 84.13] | 37 / 50 |
| nec_ir: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| nec_ir: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| nec_ir: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| nec_ir: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| jtag: member named | 38.00 % [25.86, 51.85] | 19 / 50 |
| jtag: family named (member or family) | 38.00 % [25.86, 51.85] | 19 / 50 |
| jtag: answered unknown | 62.00 % [48.15, 74.14] | 31 / 50 |
| jtag: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| usb_ls: member named | 0.00 % [0.00, 7.13] | 0 / 50 |
| usb_ls: family named (member or family) | 0.00 % [0.00, 7.13] | 0 / 50 |
| usb_ls: answered unknown | 100.00 % [92.87, 100.00] | 50 / 50 |
| usb_ls: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| family uart-like: named | 92.50 % [88.00, 95.40] | 185 / 200 |
| family uart-like: named wrong (another family) | 3.00 % [1.38, 6.39] | 6 / 200 |
| family bit-stuffed: named | 27.00 % [19.27, 36.43] | 27 / 100 |
| family bit-stuffed: named wrong (another family) | 23.00 % [15.84, 32.15] | 23 / 100 |
| family clocked: named | 67.00 % [61.49, 72.08] | 201 / 300 |
| family clocked: named wrong (another family) | 12.33 % [9.08, 16.54] | 37 / 300 |
| family single-wire-pulses: named | 100.00 % [97.50, 100.00] | 150 / 150 |
| family single-wire-pulses: named wrong (another family) | 0.00 % [0.00, 2.50] | 0 / 150 |
| family manchester: named | 80.00 % [66.96, 88.76] | 40 / 50 |
| family manchester: named wrong (another family) | 20.00 % [11.24, 33.04] | 10 / 50 |
| known traffic: member named | 65.25 % [61.88, 68.47] | 522 / 800 |
| known traffic: family named (member or family) | 75.38 % [72.27, 78.23] | 603 / 800 |
| known traffic: named wrong (another family) | 9.50 % [7.66, 11.73] | 76 / 800 |
| known traffic: named wrong (#869 rule) | 19.62 % [17.02, 22.52] | 157 / 800 |
| unknown traffic named (wrong) | 13.50 % [9.45, 18.93] | 27 / 200 |
| unknown kind noise: named (wrong) | 52.50 % [37.50, 67.06] | 21 / 40 |
| unknown kind idle: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind stuck: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind eth_10bt: named (wrong) | 15.00 % [7.06, 29.07] | 6 / 40 |
| unknown kind usb_fs: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |

### time to a correct answer (from the first edge)

| | n | median µs | 95th µs | median bit times | 95th bit times |
|---|---|---|---|---|---|
| uart (member named) | 30 | 877.7 | 9473.7 | 100.63 | 137.87 |
| can_2a (member named) | 27 | 320.7 | 431.6 | 43.20 | 50.32 |
| i2c (member named) | 18 | 120.4 | 125.3 | 10.95 | 16.00 |
| midi (member named) | 48 | 977.1 | 1265.6 | 30.53 | 39.55 |
| dmx512 (member named) | 50 | 352.2 | 412.5 | 88.04 | 103.14 |
| ws2812 (member named) | 50 | 40.1 | 42.0 | 32.50 | 35.34 |
| i2s (member named) | 32 | 42.0 | 46.8 | 127.04 | 137.48 |
| modbus_rtu (member named) | 50 | 2629.9 | 9850.5 | 43.78 | 53.00 |
| ps2 (member named) | 50 | 577.4 | 675.4 | 7.22 | 8.29 |
| spi (member named) | 5 | 80.6 | 81.9 | 12.22 | 14.29 |
| onewire (member named) | 50 | 1705.9 | 1757.3 | 19.91 | 22.39 |
| dali (member named) | 40 | 9459.8 | 11135.6 | 11.57 | 13.57 |
| swd (member named) | 3 | 48.0 | 51.5 | 128.92 | 141.54 |
| nec_ir (member named) | 50 | 25417.2 | 29224.2 | 45.11 | 51.11 |
| jtag (member named) | 19 | 38.2 | 39.5 | 36.64 | 45.84 |
| usb_ls (member named) | 0 | n/a | n/a | n/a | n/a |
| family uart-like (named) | 185 | 977.0 | 9433.6 | 48.82 | 113.57 |
| family bit-stuffed (named) | 27 | 320.7 | 431.6 | 43.20 | 50.32 |
| family clocked (named) | 201 | 44.2 | 630.9 | 33.04 | 253.62 |
| family single-wire-pulses (named) | 150 | 1705.9 | 27834.5 | 32.50 | 49.11 |
| family manchester (named) | 40 | 9459.8 | 11135.6 | 11.57 | 13.57 |
| all known traffic (family named) | 603 | 501.3 | 24989.8 | 38.75 | 132.99 |

### Two steps: member x answer

| label \ answer | uart | can_2a | i2c | midi | dmx512 | ws2812 | i2s | modbus_rtu | ps2 | spi | onewire | dali | swd | nec_ir | jtag | usb_ls | unknown | no answer |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| uart | 35 | 1 | 0 | 3 | 0 | 0 | 0 | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 7 | 0 |
| can_2a | 0 | 39 | 0 | 0 | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 6 | 0 |
| i2c | 0 | 0 | 26 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 7 | 0 | 0 | 0 | 17 | 0 |
| midi | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| dmx512 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| ws2812 | 0 | 0 | 0 | 0 | 0 | 46 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 4 | 0 |
| i2s | 0 | 0 | 0 | 0 | 0 | 0 | 47 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 2 | 0 |
| modbus_rtu | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 45 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| ps2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| spi | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 5 | 0 | 0 | 0 | 0 | 44 | 0 | 1 | 0 |
| onewire | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 43 | 0 | 0 | 0 | 0 | 0 | 7 | 0 |
| dali | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 49 | 0 | 0 | 0 | 0 | 1 | 0 |
| swd | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 34 | 0 | 0 | 1 | 14 | 0 |
| nec_ir | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 | 0 |
| jtag | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 50 | 0 | 0 | 0 |
| usb_ls | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 35 | 15 | 0 |
| unknown | 1 | 2 | 7 | 0 | 0 | 1 | 0 | 0 | 3 | 1 | 3 | 0 | 2 | 2 | 0 | 0 | 138 | 40 |

### family x family of the answer

| family \ answer | uart-like | bit-stuffed | clocked | single-wire-pulses | manchester | unknown | no answer |
|---|---|---|---|---|---|---|---|
| uart-like | 192 | 1 | 0 | 0 | 0 | 7 | 0 |
| bit-stuffed | 5 | 74 | 0 | 0 | 0 | 21 | 0 |
| clocked | 0 | 1 | 265 | 0 | 0 | 34 | 0 |
| single-wire-pulses | 0 | 0 | 0 | 139 | 0 | 11 | 0 |
| manchester | 0 | 0 | 0 | 0 | 49 | 1 | 0 |
| unknown | 1 | 2 | 13 | 6 | 0 | 138 | 40 |

### rates

| rate | value % [95 % Wilson] | k / n |
|---|---|---|
| wrong name, all traces (#869 rule) | 9.40 % [7.74, 11.37] | 94 / 1000 |
| wrong family, all traces | 2.90 % [2.03, 4.13] | 29 / 1000 |
| uart: member named | 70.00 % [56.25, 80.90] | 35 / 50 |
| uart: family named (member or family) | 84.00 % [71.49, 91.66] | 42 / 50 |
| uart: answered unknown | 14.00 % [6.95, 26.19] | 7 / 50 |
| uart: named wrong (#869 rule) | 16.00 % [8.34, 28.51] | 8 / 50 |
| can_2a: member named | 78.00 % [64.76, 87.25] | 39 / 50 |
| can_2a: family named (member or family) | 78.00 % [64.76, 87.25] | 39 / 50 |
| can_2a: answered unknown | 12.00 % [5.62, 23.80] | 6 / 50 |
| can_2a: named wrong (#869 rule) | 10.00 % [4.35, 21.36] | 5 / 50 |
| i2c: member named | 52.00 % [38.51, 65.20] | 26 / 50 |
| i2c: family named (member or family) | 66.00 % [52.15, 77.56] | 33 / 50 |
| i2c: answered unknown | 34.00 % [22.44, 47.85] | 17 / 50 |
| i2c: named wrong (#869 rule) | 14.00 % [6.95, 26.19] | 7 / 50 |
| midi: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| midi: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| midi: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| midi: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| dmx512: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| dmx512: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| dmx512: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| dmx512: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| ws2812: member named | 92.00 % [81.16, 96.85] | 46 / 50 |
| ws2812: family named (member or family) | 92.00 % [81.16, 96.85] | 46 / 50 |
| ws2812: answered unknown | 8.00 % [3.15, 18.84] | 4 / 50 |
| ws2812: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| i2s: member named | 94.00 % [83.78, 97.94] | 47 / 50 |
| i2s: family named (member or family) | 96.00 % [86.54, 98.90] | 48 / 50 |
| i2s: answered unknown | 4.00 % [1.10, 13.46] | 2 / 50 |
| i2s: named wrong (#869 rule) | 2.00 % [0.35, 10.50] | 1 / 50 |
| modbus_rtu: member named | 90.00 % [78.64, 95.65] | 45 / 50 |
| modbus_rtu: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| modbus_rtu: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| modbus_rtu: named wrong (#869 rule) | 10.00 % [4.35, 21.36] | 5 / 50 |
| ps2: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| ps2: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| ps2: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| ps2: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| spi: member named | 10.00 % [4.35, 21.36] | 5 / 50 |
| spi: family named (member or family) | 98.00 % [89.50, 99.65] | 49 / 50 |
| spi: answered unknown | 2.00 % [0.35, 10.50] | 1 / 50 |
| spi: named wrong (#869 rule) | 88.00 % [76.20, 94.38] | 44 / 50 |
| onewire: member named | 86.00 % [73.81, 93.05] | 43 / 50 |
| onewire: family named (member or family) | 86.00 % [73.81, 93.05] | 43 / 50 |
| onewire: answered unknown | 14.00 % [6.95, 26.19] | 7 / 50 |
| onewire: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| dali: member named | 98.00 % [89.50, 99.65] | 49 / 50 |
| dali: family named (member or family) | 98.00 % [89.50, 99.65] | 49 / 50 |
| dali: answered unknown | 2.00 % [0.35, 10.50] | 1 / 50 |
| dali: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| swd: member named | 68.00 % [54.19, 79.24] | 34 / 50 |
| swd: family named (member or family) | 70.00 % [56.25, 80.90] | 35 / 50 |
| swd: answered unknown | 28.00 % [17.47, 41.67] | 14 / 50 |
| swd: named wrong (#869 rule) | 4.00 % [1.10, 13.46] | 2 / 50 |
| nec_ir: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| nec_ir: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| nec_ir: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| nec_ir: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| jtag: member named | 100.00 % [92.87, 100.00] | 50 / 50 |
| jtag: family named (member or family) | 100.00 % [92.87, 100.00] | 50 / 50 |
| jtag: answered unknown | 0.00 % [0.00, 7.13] | 0 / 50 |
| jtag: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| usb_ls: member named | 70.00 % [56.25, 80.90] | 35 / 50 |
| usb_ls: family named (member or family) | 70.00 % [56.25, 80.90] | 35 / 50 |
| usb_ls: answered unknown | 30.00 % [19.10, 43.75] | 15 / 50 |
| usb_ls: named wrong (#869 rule) | 0.00 % [0.00, 7.13] | 0 / 50 |
| family uart-like: named | 96.00 % [92.31, 97.96] | 192 / 200 |
| family uart-like: named wrong (another family) | 0.50 % [0.09, 2.78] | 1 / 200 |
| family bit-stuffed: named | 74.00 % [64.63, 81.60] | 74 / 100 |
| family bit-stuffed: named wrong (another family) | 5.00 % [2.15, 11.18] | 5 / 100 |
| family clocked: named | 88.33 % [84.21, 91.49] | 265 / 300 |
| family clocked: named wrong (another family) | 0.33 % [0.06, 1.86] | 1 / 300 |
| family single-wire-pulses: named | 92.67 % [87.35, 95.86] | 139 / 150 |
| family single-wire-pulses: named wrong (another family) | 0.00 % [0.00, 2.50] | 0 / 150 |
| family manchester: named | 98.00 % [89.50, 99.65] | 49 / 50 |
| family manchester: named wrong (another family) | 0.00 % [0.00, 7.13] | 0 / 50 |
| known traffic: member named | 81.75 % [78.92, 84.27] | 654 / 800 |
| known traffic: family named (member or family) | 89.88 % [87.59, 91.78] | 719 / 800 |
| known traffic: named wrong (another family) | 0.88 % [0.42, 1.80] | 7 / 800 |
| known traffic: named wrong (#869 rule) | 9.00 % [7.21, 11.18] | 72 / 800 |
| unknown traffic named (wrong) | 11.00 % [7.38, 16.09] | 22 / 200 |
| unknown kind noise: named (wrong) | 22.50 % [12.32, 37.50] | 9 / 40 |
| unknown kind idle: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind stuck: named (wrong) | 12.50 % [5.46, 26.11] | 5 / 40 |
| unknown kind eth_10bt: named (wrong) | 0.00 % [0.00, 8.76] | 0 / 40 |
| unknown kind usb_fs: named (wrong) | 20.00 % [10.50, 34.76] | 8 / 40 |

### time to a correct answer (from the first edge)

| | n | median µs | 95th µs | median bit times | 95th bit times |
|---|---|---|---|---|---|
| uart (member named) | 35 | 7493.7 | 26255.6 | 767.01 | 1578.84 |
| can_2a (member named) | 39 | 5305.2 | 6568.6 | 2628.41 | 4188.18 |
| i2c (member named) | 26 | 5558.6 | 5949.5 | 531.80 | 1748.79 |
| midi (member named) | 50 | 3150.7 | 6473.1 | 98.46 | 202.28 |
| dmx512 (member named) | 50 | 1572.6 | 1664.1 | 393.15 | 416.01 |
| ws2812 (member named) | 46 | 5593.6 | 6310.9 | 4374.94 | 5372.43 |
| i2s (member named) | 47 | 5133.9 | 5167.5 | 14497.90 | 15754.67 |
| modbus_rtu (member named) | 45 | 12509.5 | 21550.4 | 120.92 | 485.37 |
| ps2 (member named) | 50 | 2383.4 | 2571.1 | 30.81 | 33.86 |
| spi (member named) | 5 | 1440.8 | 5697.9 | 218.53 | 1394.01 |
| onewire (member named) | 43 | 3571.7 | 3683.3 | 40.91 | 44.80 |
| dali (member named) | 49 | 30402.5 | 32845.1 | 36.63 | 40.25 |
| swd (member named) | 34 | 5165.4 | 5258.2 | 8328.79 | 20168.39 |
| nec_ir (member named) | 50 | 41480.3 | 43255.6 | 73.11 | 77.11 |
| jtag (member named) | 50 | 5081.4 | 8631.4 | 7851.34 | 35074.92 |
| usb_ls (member named) | 35 | 5095.8 | 5105.4 | 7643.73 | 7658.08 |
| family uart-like (named) | 192 | 3748.3 | 18729.7 | 347.38 | 1217.77 |
| family bit-stuffed (named) | 74 | 5161.4 | 6428.6 | 4187.24 | 7652.43 |
| family clocked (named) | 265 | 5133.0 | 5855.6 | 7730.64 | 33981.93 |
| family single-wire-pulses (named) | 139 | 5734.8 | 42099.7 | 74.11 | 5277.69 |
| family manchester (named) | 49 | 30402.5 | 32845.1 | 36.63 | 40.25 |
| all known traffic (family named) | 719 | 5167.0 | 41129.6 | 492.41 | 15770.67 |

### Two-step times over exact names at nominal 50 MHz

| Part | Median cycles | p95 cycles | Samples |
|---|---:|---:|---:|
| step one | 20,667.0 | 1,235,796.3 | 654 |
| load | 52,488.0 | 52,491.0 | 654 |
| step two | 201,793.0 | 979,441.0 | 654 |
| total | 256,653.4 | 2,057,818.5 | 654 |
