# Icepi Zero ECP5 FPGA Digital Twin (`fpga/icepi_zero/`)

Cycle-accurate **50.000 MHz Lattice ECP5 (`LFE5U-25F-6BG256C`)** hardware digital
twin of the **DR 0027 4-Engine Concurrent `tt_um_2amlogic_protocol_emulator`**
targeting the open-source [**Icepi Zero**](https://github.com/cheyao/icepi-zero)
(v1.3 / v1.4) board for Deliverable D6 bench demonstration and single-cable
hardware-in-the-loop verification.

## Architecture Overview

- **Zero ASIC RTL changes:** `src/tt_um_2amlogic_protocol_emulator.v` and
  `rtl/protocol_{core,engine_shim,program_memory,boot_rom}.v` are synthesized
  **100% unmodified**.
- **Optional Two-Board Bench Stand-Ins Outside the Chip (`icepi_zero_top.v`,
  `spi_flash_bram.v`, [`BENCH.md`](BENCH.md)):** Disabled at reset (`bench_cfg =
  0x00`) so standard single-board `host_mask = 0xFF` behavior is 100% preserved.
  When enabled over `host_bridge` (`--can-wired-and`, `--flash-image`), the FPGA
  wrapper provides:
  1. **Direct 3-wire CAN jumper wired-AND (`bench_cfg[0]`):** Combines this
     board's run-phase `CAN_TXD` (`uo_out[0]`, forced to recessive `1` outside
     `run_phase` while `uo_out` carries `PM_CRC` bytes or reset `0`) with the
     other board's `CAN_TXD` arriving on Header Pin 3 (`ui_ext_in[2]`,
     `PULLMODE=UP` so an unplugged wire reads idle `1`), standing in for
     external CAN transceivers and the shared wired-AND bus without ever tying
     two push-pull `CAN_TXD` outputs together.
  2. **BRAM-backed `0x03`-READ SPI flash responder (`bench_cfg[1]`):** Holds up
     to `16,384` bytes (`32 x 512`-byte boot images in `8` ECP5 `DP16KD` EBRs)
     behind a synthesizable SPI Mode 0 `0x03` responder on internal
     `dut_uio_in[2]` (`MISO`), fitting both single 512-byte boot images and the
     entire 12-slot (`12,288`-byte) `DR 0030` `firmware/flash_layout.json`
     emulator layout without requiring an external flash breakout (while
     leaving `uio_io[3:0]` free on Header Pins `36 / 11 / 12 / 35` when
     disabled for physical 3.3 V `W25Q128JV` module testing). See
     [`BENCH.md`](BENCH.md) for full unstacking, wiring, flashing, and turnkey
     bench instructions.

     The runner checks the `ICP2` PING version before staging. Version 2 accepts
     up to 4,096 bytes. For larger images, reflash with `--flash` to load the
     version 3 bridge with 16 KiB of BRAM.
- **1:1 50 MHz ASIC Clock:** The Icepi Zero's onboard `50.000 MHz` oscillator
  (`clk_50mhz`, CABGA256 ball `M1`) drives `tt_um_2amlogic_protocol_emulator.clk`
  directly (`20.0 ns` period, zero PLL jitter or time-base scaling).
- **4× Synchronous 256×16 ECP5 EBR SRAM Shims + Artwork No-Op
  (`sram_256x16_ecp5.v`):** Implements `RM_IHPSG13_1P_256x16_c2_bm_bist` with the
  exact 17-port foundry signature, 1-cycle synchronous read, bit-masked write,
  and write-through semantics (plus an empty `tt_2am_owl_emblem` shim for the
  passive silicon artwork macro). `yosys synth_ecp5` maps all **4** engine SRAM
  instances (`u_prog_mem.u_sram`, `u_eng1_pm.u_sram`, `u_eng2_pm.u_sram`,
  `u_eng3_pm.u_sram`) directly onto **4 ECP5 `DP16KD` EBR block RAMs** with
  **zero latches**.
- **Single-Cable Multi-Bank USB-UART Host Control & 24-Channel RLE Logic Analyzer
  (`host_bridge.v`):** Lives strictly *outside* `tt_um_2amlogic_protocol_emulator`
  on the onboard FT231XQ USB-C UART (`1,000,000` baud = exact `50` clocks/bit at
  `50 MHz`). From a laptop with **only one USB-C cable** attached, the bridge:
  1. Stages `1..256` 16-bit firmware words into any subset of the 4 engine SRAM
     banks (`0..3`) inside a `1,024 × 16` `DP16KD` staging BRAM with CRC-16/XMODEM
     UART link verification (`CMD_STAGE_PROG` / `CMD_STAGE_BANK`).
  2. Pulses `rst_n`, shifts each staged bank into `ui_in[7]` (`MODE`),
     `ui_in[3:2]` (DR 0027 SRAM bank select `0..3`), and `ui_in[0]` (`serial_in`)
     at `1` bit per `50 MHz` clock with zero inter-bank stray clocks, reads back
     each loaded bank's hardware `PM_CRC` off `uo_out[7:0]` via `ui_in[1]`, and
     aborts before `run_phase` on any CRC mismatch (`CMD_EXEC`).
  3. Releases all loaded engines simultaneously into `run_phase` (or boots the
     on-chip Boot ROM under any of the 4 `ui_in[6:5]` straps) and captures a
     cycle-exact `24-bit` `{uio_oe[7:0], uio_out[7:0], uo_out[7:0]}`
     run-length-encoded (RLE) trace (`2,048 × 40-bit` records in `5` `DP16KD`
     EBRs).
  4. Streams checksummed RLE transition packets back over USB-UART for grading
     by `verification/reference_models/{uart,spi,i2c,usb_ls,ws2812,dmx512}.py`.
- **Simultaneous Live Bench Header:** All `ui_in[7:0]`, `uo_out[7:0]`, true
  bidirectional `BBPU` `uio[7:0]` (`PULLMODE=UP` for open-drain I2C / PS/2 /
  1-Wire and push-pull SPI), and 4 oscilloscope sync probes remain live on the
  Icepi Zero's 40-pin Raspberry Pi GPIO header + 5 onboard user LEDs.

## 4-Engine ECP5 Synthesis, Place-and-Route & Timing Summary

Measured on the ICP2 v3 bitstream built by `./fpga/icepi_zero/build.sh` with
OSS CAD Suite 20261009 (`fpga/icepi_zero/build_metrics.json`
and `docs/data/icepi_zero_fpga.json`, `synth_ecp5 -noccu2` with isolated wrapper
ABC9 cones (`abc9.D=1000`), `nextpnr-ecp5 --placer-heap-timingweight 40 --pre-place pre_place.py`
partitioning the 14 wrapper EBRs into the East wing (`X >= 46`), target
`LFE5U-25F-6BG256C`, speed grade `6`):

| Metric | Value | Device Available | Utilization |
|---|---:|---:|---:|
| Yosys `LUT4` | `8,752` | `24,288` | `36.03%` |
| nextpnr `TRELLIS_COMB` | `8,754` | `24,288` | `36.04%` |
| `TRELLIS_FF` | `2,159` | `24,288` | `8.89%` |
| `DP16KD` (18 Kb EBR Block RAM) | `19` | `56` | `33.93%` |
| `TRELLIS_IO` (Constrained Pads) | `38` | `197` | `19.29%` |
| `DCCA` (Global Clock Buffers) | `1` | `56` | `1.79%` |
| Inferred Latches | `0` | — | `0` |
| **`clk_50mhz` Target / Achieved `fmax`** | **`52.27 MHz`** | `50.00 MHz` target | **`PASS (+0.87 ns slack, Seed 1)`** |
| Compressed Bitstream (`icepi_zero.bit`) | `270,486 B` | — | — |

`DP16KD` breakdown (`19` total): `4` DUT engine `256×16` program SRAMs
(`u_prog_mem.u_sram`, `u_eng1_pm.u_sram`, `u_eng2_pm.u_sram`,
`u_eng3_pm.u_sram`), `1` DUT boot ROM (`protocol_boot_rom.v`), `1` host-bridge
`1024×16` (`4×256×16`) multi-bank staging BRAM, `5` host-bridge `2048×40`
RLE waveform trace BRAMs, and `8` wrapper `16,384`-byte (`16384×1`) SPI Mode 0
`0x03`-READ flash responder BRAMs (`spi_flash_bram.v`).

## 40-Pin GPIO Header & Onboard Pinout (`icepi_zero.lpf`)

Verified against the Icepi Zero v1.3 / v1.4 schematic and IPC-D-356 netlist:

| FPGA Port | ECP5 Ball | Board Net / RPi BCM | 40-Pin Header | Pull / Drive | Protocol / Bench Role |
|---|---|---|---:|---|---|
| `clk_50mhz` | `M1` | `/GLOBAL_CLK` | Onboard | `NONE` | 50.000 MHz oscillator (`20 ns` ASIC clock) |
| `usb_tx` | `K15` | `/USB/USB_RXD` | USB-C FT231X | `UP`, 4 mA | Host-bridge UART TX → FT231X pin 1 (`RXD`) |
| `usb_rx` | `K16` | `/USB/USB_TXD` | USB-C FT231X | `UP` | FT231X pin 17 (`TXD`) → Host-bridge UART RX |
| `btn_n[0]` | `C4` | `/SW0` | Onboard `SW0` | `UP` | Active-low hardware system reset |
| `btn_n[1]` | `C5` | `/SW1` | Onboard `SW1` | `UP` | Spare user button |
| `led[4:0]` | `D13,C13,E12,D14,E13` | `/LED4..LED0` | Onboard LEDs | `DOWN`, 4 mA | `[0]` heartbeat, `[1]` `rst_n`, `[2]` busy, `[3]` trace ready, `[4]` pin activity |
| `ui_ext_in[0]` | `G3` | `GPIO0` | Pin 27 | `DOWN` | `ui_in[0]` (`PROG_SER` / `CAN_RXD` when `--host-mask 0xFE`) |
| `ui_ext_in[1]` | `K3` | `GPIO1` | Pin 28 | `UP` | `ui_in[1]` (`UART_RX`, idles high when unplugged) |
| `ui_ext_in[2]` | `T2` | `GPIO2` | Pin 3 | `UP` | `ui_in[2]` (`PEER_CAN_RX` in `--can-wired-and`, idles `1` when unplugged; bank bit 0 in `MODE=1`) |
| `ui_ext_in[3]` | `R2` | `GPIO3` | Pin 5 | `DOWN` | `ui_in[3]` (DR 0027 SRAM bank bit 1 in `MODE=1`) |
| `ui_ext_in[4]` | `R1` | `GPIO4` | Pin 7 | `DOWN` | `ui_in[4]` |
| `ui_ext_in[5]` | `E1` | `GPIO5` | Pin 29 | `DOWN` | `ui_in[5]` (Boot-ROM `STRAP[0]`) |
| `ui_ext_in[6]` | `F3` | `GPIO6` | Pin 31 | `DOWN` | `ui_in[6]` (Boot-ROM `STRAP[1]`) |
| `ui_ext_in[7]` | `G1` | `GPIO7` | Pin 26 | `DOWN` | `ui_in[7]` (`PROG_MODE`) |
| `uo_out_pad[0]` | `H2` | `GPIO8` | Pin 24 | `NONE`, 8 mA | `uo_out[0]` (**UART TX** / DMX512 / **USB-LS D+**) |
| `uo_out_pad[1]` | `J1` | `GPIO9` | Pin 21 | `NONE`, 8 mA | `uo_out[1]` (**USB-LS D-**) |
| `uo_out_pad[2..6]` | `L2,G2,J3,E3,P1` | `GPIO10..14` | Pins 19,23,32,33,8 | `NONE`, 8 mA | `uo_out[2..6]` (dedicated outputs / SPI RX echo) |
| `uo_out_pad[7]` | `N1` | `GPIO15` | Pin 10 | `NONE`, 8 mA | `uo_out[7]` (**WS2812B DIN** / Engine 1 status) |
| `uio_io[0]` | `H3` | `GPIO16` | Pin 36 | `UP`, 8 mA | `uio[0]` (**SPI CS** / Multi-engine push-pull TX) |
| `uio_io[1]` | `R3` | `GPIO17` | Pin 11 | `UP`, 8 mA | `uio[1]` (**SPI MOSI** / Multi-engine open-drain envelope) |
| `uio_io[2]` | `N4` | `GPIO18` | Pin 12 | `UP`, 8 mA | `uio[2]` (**SPI MISO** / **I2C SCL** open-drain) |
| `uio_io[3]` | `E4` | `GPIO19` | Pin 35 | `UP`, 8 mA | `uio[3]` (**SPI SCLK** / **I2C SDA** open-drain) |
| `uio_io[4..7]` | `F1,F2,P2,M2` | `GPIO20..23` | Pins 38,40,15,16 | `UP`, 8 mA | `uio[4..7]` (bidirectional push-pull / open-drain) |
| `probe_run_phase` | `L1` | `GPIO24` | Pin 18 | `NONE`, 8 mA | Oscilloscope trigger: rises on `run_phase` entry |
| `probe_rst_n` | `J2` | `GPIO25` | Pin 22 | `NONE`, 8 mA | Live DUT `rst_n` monitor |
| `probe_cap_active` | `D4` | `GPIO26` | Pin 37 | `NONE`, 8 mA | High across the RLE logic-analyzer capture window |
| `probe_clk_div2` | `P3` | `GPIO27` | Pin 13 | `NONE`, 8 mA | 25.000 MHz reference clock (`clk_50mhz / 2`) |

## Quickstart Commands

### 1. Synthesize, Place-and-Route & Pack 4-Engine Bitstream

`build.sh` discovers `yosys`, `nextpnr-ecp5`, and `ecppack` from `$PATH` or
`$HOME/pdks/tools/oss-cad-suite/bin`:

```bash
./fpga/icepi_zero/build.sh
```

### 2. End-to-End `iverilog` UART Loopback & Reference-Model Grading (No Board Needed)

Runs the exact synthesizable 4-engine `icepi_zero_top.v` + `host_bridge.v` +
`sram_256x16_ecp5.v` + `protocol_engine_shim.v` +
`tt_um_2amlogic_protocol_emulator.v` over real 8N1 serial `usb_rx`/`usb_tx`
frames at `1,000,000` baud @ `50 MHz`, verifying single-engine (`uart_tx`,
`spi_mode0`, `i2c_fast`, `usb_ls_tx`, `ws2812`), concurrent 2-engine
(`Engine 0 + Engine 1` banked `ui_in[3:2]` bidirectional pad loopback + 1-cycle
mailbox round-trip), and negative-control CRC mismatch abort:

```bash
python3 fpga/icepi_zero/run_icepi_zero.py --sim-loopback
python3 scripts/test_icepi_zero_fpga.py
```

### 3. Flash Connected Icepi Zero & Run Live Single-Cable Hardware Grading

Plug the Icepi Zero into your host over a single USB-C cable:

```bash
# Program ECP5 SRAM (volatile; add --write-flash for persistent SPI flash)
python3 fpga/icepi_zero/run_icepi_zero.py --flash

# Single-engine Low-Speed USB 1.1 SETUP + DATA0 TX (P1 CRC5/CRC16 + P2 NRZI/stuffing):
python3 fpga/icepi_zero/run_icepi_zero.py \
  --port /dev/cu.usbserial-* \
  --program firmware/build/usb_ls_tx.hex \
  --grade usb_ls

# Single-engine UART / SPI / I2C / WS2812:
python3 fpga/icepi_zero/run_icepi_zero.py \
  --port /dev/cu.usbserial-* \
  --program firmware/build/uart_tx.hex \
  --grade uart_tx

python3 fpga/icepi_zero/run_icepi_zero.py \
  --port /dev/cu.usbserial-* \
  --program firmware/build/spi_mode0.hex \
  --grade spi_mode0

python3 fpga/icepi_zero/run_icepi_zero.py \
  --port /dev/cu.usbserial-* \
  --program firmware/build/i2c_fast.hex \
  --grade i2c_fast

# Concurrent DR 0027 2-engine controller + target loopback (Engine 0 + Engine 1):
python3 fpga/icepi_zero/run_icepi_zero.py \
  --port /dev/cu.usbserial-* \
  --program verification/cocotb/multi_engine_loopback/eng0_bidir_controller.hex \
  --bank1 verification/cocotb/multi_engine_loopback/eng1_bidir_target.hex \
  --grade multi_engine_loopback

# Turnkey two-board bench checks (rehearsed in --sim-loopback; see BENCH.md):
python3 fpga/icepi_zero/run_icepi_zero.py --bench smoke --sim-loopback
python3 fpga/icepi_zero/run_icepi_zero.py --bench can-handshake --sim-loopback
python3 fpga/icepi_zero/run_icepi_zero.py --bench identify --sim-loopback
```
