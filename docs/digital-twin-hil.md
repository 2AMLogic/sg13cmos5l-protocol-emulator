# Zero-Mock Board-Level Digital Twin HIL (`scripts/run_digital_twin_hil.py`)

Status: **Current verification surface** (Release `S.2` / `S.3`, submission deliverable `D6`).

## Overview

[`scripts/run_digital_twin_hil.py`](../scripts/run_digital_twin_hil.py) co-simulates the unmodified four-engine Tiny Tapeout ASIC top ([`src/tt_um_2amlogic_protocol_emulator.v`](../src/tt_um_2amlogic_protocol_emulator.v)) inside a full Tiny Tapeout demo-board hardware-in-the-loop (HIL) Verilog testbench ([`verification/hil_twin/tt_demo_board_twin.v`](../verification/hil_twin/tt_demo_board_twin.v)) using Icarus Verilog (`iverilog` + `vvp`) at the nominal `50 MHz` (`20.0 ns`) system clock with **zero mocks**:

- **Persistent 4-SRAM Silicon Instance (`continuous_sram_instance: true`)**: One continuous simulation instantiates all four foundry behavioral `RM_IHPSG13_1P_256x16_c2_bm_bist` SRAM banks across **10 hot-swap `rst_n` cycles** (`682,965` simulated 50 MHz clock cycles total), so cross-reset SRAM retention (`DR 0013` warm-start), uninitialized SRAM rejection, and multi-bank hot-swapping (`DR 0027` `ui_in[3:2]` banked `MODE=1` load + runtime `0x1F` `SEC_PM_LO` writes) are exercised on the real state elements rather than fresh simulator restarts.
- **Board-Level Demo-Board Host & Multi-Slot QSPI Flash**: Models the Tiny Tapeout demo-board RP2040 host controller driving `rst_n`, `ui_in[7:0]`, and `uio` pads alongside a multi-image SPI flash programmed by [`firmware/tools/mkflash.py`](../firmware/tools/mkflash.py) (`0x03` READ, bank-selectable images, and single-bit flash corruption injection) and external protocol endpoints (WS2812B LED chain, UART host, full-duplex SPI peripheral, clock-stretching open-drain I²C target, and Low-Speed USB 1.1 differential receiver).
- **Independent Reference-Model Grading & Contention Monitoring**: Every phase captures cycle-accurate pin waveforms, checks `pad_contention_count == 0` on all bidirectional `uio[7:0]` lines, and grades every transaction through [`verification/reference_models/`](../verification/reference_models/) (`spi_flash.py`, `ws2812.py`, `uart.py`, `spi.py` + `spi_mosi_timing.py`, `i2c.py`, and `usb_ls.py`), writing machine-checked summaries to [`docs/data/digital_twin_hil_summary.json`](data/digital_twin_hil_summary.json).

## Hot-Swapped Workloads & Negative Controls

| Phase | Boot / Load Path (`ui_in`) | Firmware Image(s) | Measured Result (`docs/data/digital_twin_hil_summary.json`) |
|---|---|---|---|
| **1. Cold SPI Flash Boot -> WS2812B** | `MODE=0`, `ui_in[6:5]=01` (`SPI 0x03`, bank 0) | `ws2812.hex` (`flash_signature: 0x31ed`) | `512` bytes (`4,096` bits) read over SPI; `58,793` boot-ROM cycles; `2 × 8`-pixel GRB frames latched (`> 306 µs` reset low), `0` pad contention; `1.2×` stretched negative control rejected (`382` violations) |
| **2. Warm-Start Reset Resume** | `MODE=0`, `ui_in[6:5]=10` (warm start) | Retained `ws2812.hex` in SRAM bank 0 | Resumes without SPI reload in **`2,325` boot-ROM cycles (`25.29×` speedup** over cold SPI boot); `2 × 8`-pixel WS2812B frames latched identically |
| **3. Corrupted SPI Flash Rejection** *(negative control)* | `MODE=0`, `ui_in[6:5]=01` (bank 2, 1-bit flip @ byte 10) | Corrupted flash image | Boot ROM detects `PM_CRC` mismatch after `58,778` cycles and halts cleanly (`uio_oe = 0x00`, `uo_out = 0x00`, `user_code_executed: false`) |
| **4. UART Boot ROM NAK + Valid Load -> 1 Mbaud UART TX** | `MODE=0`, `ui_in[6:5]=00` (`115.2 kbaud` boot UART) | Bad header `a5 21 ce` then `uart_tx.hex` (`34` words) | Bad count-complement header immediately NAKed (`0x15 00 00` before any SRAM write); valid frame ACKed (`0x06 d1 07`), `0x5a`/`0xa5` transmitted at `50` cyc/bit (`0.000%` drift); `1.06×` baud-drift negative control rejected |
| **5. `MODE=1` Serial Load + `PM_CRC` Gate -> Full-Duplex SPI Mode 0** | `MODE=1` (`ui_in[7]=1`, bank `00`) | Corrupted stream then `spi_mode0.hex` (`142` words, `PM_CRC = 0x350e`) | Corrupted stream (`0x7cf7 != 0x350e`) aborted before `MODE` drop; valid image executes `12.5 MHz` (`4` cyc/bit) and `5.0 MHz` (`10` cyc/bit) bursts with MISO `0x5a` echoed on `uo_out` and MOSI setup/hold `≥ 2` and `≥ 5` cycles |
| **6. `MODE=1` Hot-Swap -> 400 kHz Open-Drain I²C Write, `Sr` Read & Clock Stretch** | `MODE=1` (`SCL=uio[2]`, `SDA=uio[3]`) | `i2c_fast.hex` (`80/55`, `0x2aee`) & `i2c_fast_sr_poll.hex` (`0x7ece`) | `t_LOW = 1,600 ns`, `t_HIGH = 1,100 ns` (`f_SCL = 370 kHz`), `uio_drove_high = 0x00`; repeated-START readback echoes `0xb4` across `3` target SCL stretch events; `0.9×` compression triggered 18 period violations and `0.8×` compression also violated the 1,300 ns low minimum |
| **7. Low-Speed USB 1.1 Differential Packet TX** | `MODE=1` (`D+/D-` on `uo_out[1:0]`) | `usb_ls_tx.hex` (`247` words, `PM_CRC = 0x9b05`) | Hardware P1 (`CRC-5 = 0x0e`, `CRC-16 = 0xfbf4`) + P2 (`NRZI` + `N = 6` bit-stuffing at bit index `22` and indices `38, 91`) decoded across `SETUP` (`ADDR=0x3f, ENDP=0`) and `8`-byte `DATA0` (`0xff` stuffing payload) |
| **8. Four-Engine Concurrent Live Bridge Hot-Swap (`DR 0027`)** | Banked `MODE=1` (`ui_in[3:2]=00,01,10`) + runtime `0x1F` `SEC_PM_LO` (`bank 3`) | Engine 0 UART RX (`150w`), Engine 1 SPI TX (`50w`), Engine 2 WS2812B TX (`69w`), Engine 3 supervisor (`3w`) | Disjoint pin masks (`pin_mask_overlap_cycles: 0`), `12` single-cycle `MBOX_DATA` transfers (`6` UART RX frames `0xa5..0x0f` bridged live to `6` SPI Mode 0 bursts with **`0.0 ns` SCLK jitter** while Engine 2 streams `2` WS2812B frames with **`0.0 ns` pulse jitter** across `434` simultaneous 3-protocol active cycles) |

## Reproducing Locally & in CI

```bash
# Run the full 10-reset, 682,965-cycle board-level Digital Twin HIL simulation
python3 scripts/run_digital_twin_hil.py

# Run the mechanical unit + simulation verification gate (part of `npm run lint`)
python3 scripts/test_digital_twin_hil.py
```
