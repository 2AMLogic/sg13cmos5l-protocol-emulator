# Icepi Zero ECP5 FPGA Digital Twin (`fpga/icepi_zero/`)

Cycle-accurate **50.000 MHz Lattice ECP5 (`LFE5U-25F-6BG256C`)** hardware digital
twin of the **DR 0027 4-Engine Concurrent `tt_um_2amlogic_protocol_emulator`**
targeting the open-source [**Icepi Zero**](https://github.com/cheyao/icepi-zero)
(v1.3 / v1.4) board for Deliverable D6 bench demonstration and single-cable
hardware-in-the-loop verification.

Earlier two-board results for S.5 are on the [project site](https://2amlogic.github.io/sg13cmos5l-protocol-emulator/#results) and in the
[verification report](../../docs/submission/verification.md).

## Architecture Overview

- **Zero ASIC RTL changes:** `src/tt_um_2amlogic_protocol_emulator.v` and
  `rtl/protocol_{core,engine_shim,program_memory,boot_rom,extension}.v` are synthesized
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

     For serial program loads, bit 6 (`0x40`) of the PING status advertises
     1,024 words per engine bank. With this bit clear the host limits each
     bank to 256 words, including on version 3 bridges with 16 KiB of flash.
- **1:1 50 MHz ASIC Clock:** The Icepi Zero's onboard `50.000 MHz` oscillator
  (`clk_50mhz`, CABGA256 ball `M1`) drives `tt_um_2amlogic_protocol_emulator.clk`
  directly (`20.0 ns` period, zero PLL jitter or time-base scaling).
- **6× Synchronous 1024×16 ECP5 EBR SRAM Shims + Artwork No-Op
  (`sram_1024x16_ecp5.v`):** Implements `RM_IHPSG13_1P_1024x16_c2_bm_bist` with the
  exact 17-port foundry signature, 1-cycle synchronous read, bit-masked write,
  and write-through semantics (plus an empty `tt_2am_owl_emblem` shim for the
  passive silicon artwork macro). `yosys synth_ecp5` maps the four engine SRAMs
  (`u_prog_mem.u_sram`, `u_eng1_pm.u_sram`, `u_eng2_pm.u_sram`,
  `u_eng3_pm.u_sram`) and both buffers (`u_ext.u_sram` and `u_ext.u_sram_b`) onto **6 ECP5
  `DP16KD` EBR block RAMs** with
  **zero latches**.
- **Single-Cable Multi-Bank USB-UART Host Control & 24-Channel RLE Logic Analyzer
  (`host_bridge.v`):** Lives strictly *outside* `tt_um_2amlogic_protocol_emulator`
  on the onboard FT231XQ USB-C UART (`1,000,000` baud = exact `50` clocks/bit at
  `50 MHz`). From a laptop with **only one USB-C cable** attached, the bridge:
  1. Stages `1..1,024` 16-bit firmware words into any subset of the 4 engine SRAM
     banks (`0..3`) inside a `4,096 × 16` `DP16KD` staging BRAM with CRC-16/XMODEM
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

The S.6 candidate uses six SRAMs and the ICP2 v3 bridge. The numbers
below describe the image that `bash fpga/icepi_zero/build.sh` builds from
this source, including the raw receive fix in `lane_link.v`. The
[metrics file](build_metrics.json) includes tool versions and the compressed
bitstream hash. The copy in [docs/data](../../docs/data/icepi_zero_fpga.json)
comes from the same build. The board tests of 29 December 2026 used an
earlier image without that fix. Each board record names the hash of the image
it ran.

| Metric | S.6 result | Available | Utilization |
|---|---:|---:|---:|
| Yosys `LUT4` | 12,710 | 24,288 | 52.33% |
| nextpnr `TRELLIS_COMB` | 12,712 | 24,288 | 52.34% |
| `TRELLIS_FF` | 2,970 | 24,288 | 12.23% |
| `DP16KD` | 24 | 56 | 42.86% |
| `TRELLIS_IO` | 38 | 197 | 19.29% |
| `DCCA` | 1 | 56 | 1.79% |
| Inferred latches | 0 | | |
| Compressed bitstream | 340,064 bytes | | |

The chip uses seven EBRs for the four program memories, two buffers
and boot ROM. The bridge uses four for staging, five for the RLE trace
and eight for the 16 KiB flash responder. The placement script groups
the 17 wrapper EBRs in the east and the seven chip EBRs in the west.

The onboard oscillator and the LPF set **50 MHz**. The reported routed
maximum is **50.546 MHz** with +0.216 ns slack (seed 83, heap timing weight
120). The `--freq 60` option alone does not change this clock's explicit
LPF constraint. These figures describe ECP5 static timing on the
S.6 RTL. ASIC corner timing and physical board operation need
separate checks.

### Test both recorders through the FPGA bridge

This fixture loads [a 73-word program](examples/s6_buffer_loopback.asm)
through the bridge's UART. It pulls two released pins low in three
different orders. Each recorder watches one pin. Firmware then reads
both SRAMs and reports each pin snapshot and timestamp on `UO`. The
host independently checks those bytes against the bridge's output-enable
trace. The firmware stops capture before releasing the pins, so the test
measures falling-edge timing only.

Start with the Icarus loopback from the repository root.

```sh
out=$(mktemp -d)
python3 firmware/tools/asm.py fpga/icepi_zero/examples/s6_buffer_loopback.asm --out-dir "$out"
python3 fpga/icepi_zero/run_icepi_zero.py --sim-loopback \
  --program "$out/s6_buffer_loopback.hex" --grade s6_buffer_loopback
```

For a physical run, use a board with the matching S.6 bitstream, follow
[the bench setup](BENCH.md#0-stacked-pi-header-contention-and-the-usb-only-setup)
and verify the pad levels before loading firmware. Keep the peer idle,
disable lane mode and leave all eight UIO pins pulled high with no
external drivers. Check the Pi pull settings when stacked. A pull-down
can change a recorded byte even if the GPIO is an input. Only `UIO[4]`
(A, header pin 38) and `UIO[6]` (B, header pin 15) drive, both open drain.
Use the same command with `--port "$PORT"` in place of `--sim-loopback`
on the verified fixture.

**Pass criteria at 50 MHz**

- The bridge accepts the program CRC `0x13C9` and runs without trace
  overflow. The measurement spans 4,096 clocks plus its initial sample.
- Both pins start released. Each falls three times and both release
  together after each pair. At least 1,024 clocks elapse before each
  pair. The intervals B minus A are +8, −16 and 0 clocks in order.
- The response begins with `0xA6`, gives counts 3 and 3, then returns
  A/B pin bytes `EF/AF`, `AF/BF`, `AF/AF` in order and ends in `0x5A`.
  All six low timestamp bytes match the falling-edge times modulo 256
  after subtracting one common offset. A fault code of `0xEE` fails.
- The regression also stages a second image with a valid CRC that
  substitutes A's timestamp for B's. The grader must reject it.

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
| `ui_ext_in[1]` | `K3` | `GPIO1` | Pin 28 | `UP` | **One-way `LANE0_IN`** (`W0` in lane mode; legacy `UART_RX`, idles `1` when unplugged) |
| `ui_ext_in[2]` | `T2` | `GPIO2` | Pin 3 | `UP` | **One-way `LANE1_IN`** (`W1` in lane mode; legacy `PEER_CAN_RX`, idles `1` when unplugged) |
| `ui_ext_in[3]` | `R2` | `GPIO3` | Pin 5 | `UP` | **One-way `LANE2_IN`** (`W2` listen wire in lane mode, idles `1` when unplugged) |
| `ui_ext_in[4]` | `R1` | `GPIO4` | Pin 7 | `UP` | **One-way `LANE3_IN`** (`W3` in lane mode, idles `1` when unplugged) |
| `ui_ext_in[5]` | `E1` | `GPIO5` | Pin 29 | `DOWN` | `ui_in[5]` (Boot-ROM `STRAP[0]`) |
| `ui_ext_in[6]` | `F3` | `GPIO6` | Pin 31 | `DOWN` | `ui_in[6]` (Boot-ROM `STRAP[1]`) |
| `ui_ext_in[7]` | `G1` | `GPIO7` | Pin 26 | `DOWN` | `ui_in[7]` (`PROG_MODE`) |
| `uo_out_pad[0]` | `H2` | `GPIO8` | Pin 24 | `NONE`, 8 mA | `uo_out[0]` (DR 0030 status output / legacy **UART TX** / DMX512 / **USB-LS D+**) |
| `uo_out_pad[1]` | `J1` | `GPIO9` | Pin 21 | `NONE`, 8 mA | `uo_out[1]` (sender good-exchange pulse / **USB-LS D-**) |
| `uo_out_pad[2]` | `L2` | `GPIO10` | Pin 19 | `NONE`, 8 mA | `uo_out[2]` (dedicated output) |
| `uo_out_pad[3]` | `G2` | `GPIO11` | Pin 23 | `NONE`, 8 mA | **Board A `SW_MARKER` pulse** in lane mode (**logic analyzer ONLY, never Board B**); `uo_out[3]` otherwise |
| `uo_out_pad[4..7]` | `J3,E3,P1,N1` | `GPIO12..15` | Pins 32,33,8,10 | `NONE`, 8 mA | **One-way `LANE0_OUT..LANE3_OUT`** in lane mode (forced idle `1` in reset/load); `uo_out[4..7]` otherwise |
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
`sram_1024x16_ecp5.v` + `protocol_engine_shim.v` + `protocol_extension.v` +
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
python3 fpga/icepi_zero/run_icepi_zero.py --bench hop --sim-loopback
```

## Issue #887: Board A Random Protocol Hopper, Zero-Contention One-Way Lanes & Truth Log

While Board A has switched protocols and Board B has not yet recognized the
change, the two boards disagree about which DR 0030 bus-row pins (`uio[7:4]`,
wires `W3..W0`) are push-pull outputs. To make two-driver contention physically
impossible while keeping `src/` and `rtl/` **100% unmodified** and keeping
`uio_io[3:0]` (Header Pins `36, 11, 12, 35`) completely free for 4-wire
`W25Q128JV` SPI flash modules on **both** boards, `icepi_zero_top.v` and
`host_bridge.v` provide an optional 4+4 one-way lane harness
(`BENCH_ONEWAY_LANES`, `bench_cfg[3] = 1`, disabled at reset):

### 1. Physical One-Way Inter-Board Jumper Harness & Switch Marker

- **4 lanes `Board A -> Board B`:** `Board A` `uo_out_pad[4..7]` (Header Pins
  `32, 33, 8, 10`) -> `Board B` `ui_ext_in[1..4]` (Header Pins `28, 3, 5, 7`).
- **4 lanes `Board B -> Board A`:** `Board B` `uo_out_pad[4..7]` (Header Pins
  `32, 33, 8, 10`) -> `Board A` `ui_ext_in[1..4]` (Header Pins `28, 3, 5, 7`).
- **Common Ground:** `Board A` Pin `25` (`GND`) <-> `Board B` Pin `25` (`GND`).
- **Logic-Analyzer-Only Switch Marker (`SW_MARKER`):** `Board A`
  `uo_out_pad[3]` (**Header Pin 23**, `GPIO11`) pulses high once for `64`
  clocks (`1.28 µs` at `50 MHz`) on each `CMD_PULSE_MARKER` (`0x05`) protocol
  switch. **Connect Pin 23 ONLY to the logic analyzer — never to Board B.**
- **Zero two-driver contention:** Every inter-board jumper connects exactly one
  push-pull CMOS output (`uo_out_pad[4..7]`) to one `PULLMODE=UP` high-Z input
  (`ui_ext_in[1..4]`), while external `uio_io[7:4]` pads are held tri-stated.
  Incoming lanes feed the wrapper's lane combiner directly via `ui_ext_sync[4:1]`
  (bypassing `host_bridge.v`'s default `ui_host_mask = 0xFF`), and outgoing
  lanes are gated by `sys_rst_n && dut_rst_n && dut_in_run && dut_uio_oe[4+k]`
  so reset, `MODE=1` serial load (`PM_CRC` on `uo_out`), and flash-boot phases
  hold all outgoing lanes cleanly at idle `1`.

### 2. Fixed Protocol-Blind Board B Combiner vs. Board A Lane Mux

- **Board B (`bench_cfg = 0x08`, `DIRECT`, never changed):** Board B is never
  told the active protocol. Its wrapper permanently maps `b2a[3:0] =
  b_own_drv[3:0]` and `B.dut_uio_in[7:4] = a2b_sync[3:0] & b_own_drv[3:0]` (`0`
  from either side wins).
- **Board A (`bench_cfg[5:4]`):**
  - `2'b01` (`UART_CROSS`, `0x18`): routes `A.W1 (TXD) -> a2b[2] -> B.W2 (RXD)`
    and `B.W1 (TXD, b2a[1]) -> A.W2 (RXD)` so UART/MIDI/Modbus/DALI transmit
    and receive wires stay strictly separate with zero self-echo (also used by
    `board_a_noise.hex` to place non-protocol noise onto `B.W2`).
  - `2'b10` (`CAN_SHARED`, `0x28`): forms the shared wired-AND CAN bus
    `can_bus = A.W1 & B.W1` (`0` from either side wins) and feeds `can_bus`
    onto both `a2b[2]` (`-> B.W2 CAN_RXD`) and `A.W2 CAN_RXD`, so Board B's
    `CAN_RXD` observes both Board A's `CAN_TXD` and Board B's own `CAN_TXD` as
    through a physical CAN transceiver.
  - `2'b00` (`DIRECT`, `0x08`): 1-to-1 `W0..W3` wired-AND for I²C, SPI, PS/2,
    1-Wire, and SWD.
  - `2'b11` (`MUTE`, `0x38`): holds all outgoing `A -> B` lanes at idle `1`.

### 3. Unplugged / Released Lane Idle Levels & Low-Idle Protocol Rules

- **Idle `1` (`HIGH`) protocols — UART, MIDI, Modbus, DALI, CAN 2.0A, I²C,
  PS/2, 1-Wire, SWD (`SWDIO`), and SPI `/CS` (`W0`):** `PULLMODE=UP` on
  `ui_ext_in[1..4]` ensures every unplugged or released lane reads `1`,
  matching their idle/recessive state.
- **SPI Mode 0 & Mode 1 `SCLK` (`W3`):** Idles `0` when actively driven by an
  SPI Mode 0/1 controller, whereas an unplugged or released lane reads `1` via
  `PULLMODE=UP`. This does not falsely clock `spi_device_mode{0,1}.asm` because
  SPI framing is gated by active-low `/CS` (`W0`), which idles `1` (not
  selected) when unplugged or released, and an active controller drives
  `SCLK = 0` before asserting `/CS = 0`.
- **WS2812 (excluded from the DR 0030 unknown-bus row):** WS2812 idles `0` for
  `> 50 µs` reset/latch; per DR 0030 §4a/§6, `ws2812` transmits on `uo_out[7]`
  and `ws2812_rx` is barred from the emulator flash layout (its push-pull byte
  strobes occupy `uio[5..7]`, and an unplugged `PULLMODE=UP` lane reads `1`).

### 4. Board A Reloading, Seeded PRNG (`splitmix64-v1`) & Truth Log

`fpga/icepi_zero/board_a_hopper.py` and `run_icepi_zero.py --bench hop`
support both reload mechanisms permitted by `#887`:

1. **On-chip self-reload via `#866`'s `firmware/asm/supervisor.asm`
   (`--reload-mode supervisor`, default):** Pack Board A's 5-slot SPI flash
   image (`Slot 0 = supervisor.hex`, `Slot 1 = board_a_director.hex`, `Slot 2 =
   uart_sender.hex`, `Slot 3 = can_sender.hex`, `Slot 4 = board_a_noise.hex`)
   onto Board A's `W25Q128JV` flash module (`uio_io[0..3]`):
   ```bash
   python3 fpga/icepi_zero/run_icepi_zero.py \
     --build-board-a-flash /tmp/board_a_flash.bin
   ```
   The marker command selects the lane mux and toggles the director's slot
   request on the same FPGA clock. The wrapper keeps A's lanes idle until
   the supervisor has selected and released the flash, which prevents the
   previous sender from driving the new protocol window. Engine 1
   (`board_a_director.hex`) forwards the requested
   slot index (`0` = stop/silence, `2` = UART, `3` = CAN, `4` = noise) over
   the DR 0027 mailbox to Engine 0's unmodified `supervisor.asm`, which stops
   Engine 2, streams and CRC-16-verifies the 256-word sender image over SPI,
   and starts Engine 2 on `uio[7:4]`.
2. **Laptop USB-UART host-bridge reload (`--reload-mode host-bridge`):**
   Fallback when no external flash module is wired to Board A; stages and
   hardware-`PM_CRC`-verifies each sender image over Board A's `Flash` USB-C
   port while outgoing lanes stay gated to idle `1`.

SplitMix64 (`splitmix64-v1`) picks protocol, silence and noise slots and
their durations. A rehearsal uses the same protocol draw for a given seed and
slot count, with intervals shortened for simulation. The default span is 45–75 seconds (`--mean-interval-s 60`).
Use `--mean-interval-s 10` for 7.5–12.5 seconds. To rehearse both wrappers
with asynchronous clocks and Board B's fixed passive `classify_rules` image:

```bash
python3 fpga/icepi_zero/run_icepi_zero.py \
  --bench hop --sim-loopback --seed 887001 --slots 6 --reload-mode supervisor
```

For a live run, start Board B's intended detector/responder image
independently. `--bench hop` refuses `--flash`: reconfiguring a board leaves its
DUT in reset, so program both bitstreams and then start B's image before the
hop. Before configuring either board, the runner checks bit 5
(`0x20`) of each bridge's `PING` status byte for one-way lane support.
It then selects Board B's fixed `0x08` lane mapping once via
`--port-b`, leaving its program running throughout the hop. Board A owns the
entire schedule. A laptop reload pre-stages the next image and holds A's DUT
in reset on the marker edge until the new image starts. A pulsed marker at
the end closes the final slot and puts A's lanes in idle. If a deadline or
bridge command fails during the schedule, the runner attempts the same reset
and mute before closing A's serial port. Only a completed schedule can be
graded. The next ordinary capture explicitly configures its bench flags and
RLE format.

1. Arm a continuously recording analyzer at 50 MHz or faster on all eight
   one-way lanes and A's Header Pin 23. Start before the first pulse and stop
   after the final pulse has fallen. Keep all transitions in one timebase.
2. Run the boards. The command writes a schedule file and reports
   `CAPTURE PENDING`.
   ```bash
   python3 fpga/icepi_zero/run_icepi_zero.py --bench hop \
     --port /dev/ttyUSB0 --port-b /dev/ttyUSB1 --seed 887001 --slots 20 \
     --mean-interval-s 60 --evidence-out /tmp/live-hop
   ```
3. Export or normalize the analyzer's transition table to whitespace-separated
   `t_ns a2b_hex b2a_hex marker` rows. Start with an initial sample with the
   marker low, give each lane bank as a hex nibble with lane 0 in bit 0, and
   finish the file with `# SUMMARY end_ns=<last captured ns>`. Include quiet
   periods in the capture duration. The two-board simulation's `.la.txt`
   export is also accepted.
   ```bash
   python3 fpga/icepi_zero/run_icepi_zero.py --bench hop \
     --hop-trace /tmp/analyzer.txt --evidence-out /tmp/live-hop
   ```

The decoder writes `board-a-truth-log/v1` JSONL and grades the entire
marker-to-marker window using the UART and CAN reference receivers. Each
exchange records sent data, reply start and end times, payloads, and receiver
violations. In either UART direction, the start bit must be low at its
midpoint to qualify a byte. A reply that starts after the sender's final
receive poll is recorded as `wrong` with a `late_reply` violation. At 50 MHz the last UART
start on B's lane is 29.86 µs after A's start bit, including the two input
synchronizer clocks. On the combined CAN bus, the first three bit periods
after request EOF must be recessive. At 125 kbit/s the earliest valid reply
SOF is 24 µs after EOF and the last receive poll is at 115.86 µs. An early
reply keeps its payload and timestamps and is graded `wrong` with a
`can_intermission` violation. CAN grading also checks B's transmit lane for
the reply body and B's ACK to A's request.

A reply that starts before a marker belongs to the preceding request, even
when it finishes in the next slot. Keep recording through the end of an
in-flight reply at the closing marker. An otherwise valid reply cut off at A
by a switch is recorded as `interrupted`. For CAN this includes a start
seen only on B's transmit lane during the last two A clocks (40 ns), while
the start is still passing through A's input synchronizer. The grader checks
the payload when the analyzer sees the rest of the frame. If the recording ends before the
reply finishes, the exchange is graded `wrong` with an `incomplete_reply`
violation. Its start time is retained without inventing a payload or end
time. A quiet slot requires idle lanes after that frame drains.

A noise slot must show the firmware's repeating burst through the end of the
slot, with no new peer activity. A rising edge on the marker itself may be
the previous mux releasing a dominant lane and is excluded from the noise
pattern. The first falling edge must follow the marker within the reload
budget. The supervisor has 1.2 ms to dispatch and read its
256-word flash image. A live host-bridge run records elapsed time through the
successful EXEC response, with 67 clocks allowed for the firmware lead-in.
Older host schedules use a 150 µs bridge budget plus 5 ms of USB jitter.
The audit checks timestamps to one 50 MHz sample (20 ns) and physical marker
intervals within 5 ms of their seeded duration. Missing marker boundaries or
a protocol slot without a gradeable request fail the observation.
The rehearsal verifies the staged word count, staging CRC, hardware CRC and
RUN status for each serially loaded image. It checks RUN on Board A's
supervisor boot as well. Board A can time out waiting for a reply from
Board B's passive classifier. Unexplained traffic or missing stimulus
fails the rehearsal. Physical grading reports a failure for wrong
replies or timeouts. The evidence and truth header name the acquisition,
grading attempt and analyzer file digest. Retrying a grade at the same stem
publishes the new attempt's status even if the new trace cannot be decoded.
Acquisition and grading commands sharing a stem take turns under its
`.lock` file so each completed summary refers to its own truth log.

## Issues #874 and #886: Follow Demo over the CAN Jumpers

Board A switches protocol at random. Board B is told nothing: it names what it
hears, drops the name when it stops fitting, loads the matching program and
answers. The one-way lanes above need nine wires; `lane_link.v` carries the same
four lanes over the CAN jumpers of `BENCH.md` Stage B (Pin 24 to the other
board's Pin 3, both ways, and ground), so no other wire is needed.

| Piece | What it does |
|---|---|
| `lane_link.v` | Sends the four lane levels, and a 4-bit status, over one wire each way. It knows no protocol. A change is sent at once in a 480 ns frame; the delay from lane to lane is 533 ± 10 ns (`tb_lane_link.v`). Each bit is decided by 2 of 3 samples and each frame has a parity bit. Pulses shorter than one frame are stretched: the WS2812 sender's 400 ns "0" pulse arrives as about 480 ns, so Board B does not see true WS2812 timing. |
| `firmware/follower.asm` | Board B, Engine 0. Restarts the frozen classifier (`firmware/build/classify_rules.hex`) for as long as it runs. Drops the held name after 3 matching contrary answers, takes a name after 4 matching answers in a row, then loads that program from flash. "Unknown" counts for neither. |
| `firmware/*_sender*.asm` | Board A's side of each conversation. Each exchange carries a new value, and a reply counts only if it fits that value. |
| `follow_demo.py` | Runs the demo on boards or in simulation and writes one JSON line per slot, with the raw event log. `--report` recomputes every figure from those logs. |
| `clock_diff.py` | Measures the clock difference between two linked boards. |

`firmware/gen_follow.py` generates all of this firmware; `--check` compares it
with the committed files. `scripts/test_follow_demo.py` tests link, firmware and
analysis, with two boards in RTL simulation.

```bash
python3 fpga/icepi_zero/follow_demo.py --sim --slots uart,can,i2c,spi --slot-ms 25
python3 fpga/icepi_zero/follow_demo.py --setup-b /dev/ttyUSB0          # Board B's host, once
python3 fpga/icepi_zero/follow_demo.py --run-a /dev/ttyUSB0 --slot-s 60 --count 20 --live --out live.jsonl
python3 fpga/icepi_zero/follow_demo.py --report live.jsonl
```

All times come from Board A's event log, on one 50 MHz clock (20 ns), and start
at the first edge of the new protocol. Board B's name and state reach that log as
the link's status nibble. After `--setup-b`, no host command reaches Board B.

**Things to know when reading a result**

- The classifier needs 18 edges before a long gap. An unanswered CAN frame with
  one data byte often has fewer: 208 of its 256 values are never named, in the
  host model. `can_sender.asm` repeats an unanswered value, so it would be named
  either at once or never. `can_sender_step.asm` moves on to a new value instead,
  and every slot starts from a random one.
- Board B hears its own replies. While UART or CAN is held, it listens without
  W1, the wire it transmits on. For I2C that is not possible: SDA is shared.
  `i2c_target_one_byte.asm` therefore acknowledges one data byte per write. The
  original acknowledges without end, and when cut off inside a write it answered
  the next protocol's pulses; on the wires that is I2C, and B kept the name.
- UART runs at 38,400 baud. At 115,200 the classifier seldom names it.
- WS2812 is one way, so it has no conversation time.

### Live bench

Use one laptop, both USB cables and the same Stage B jumpers as the follow demo.
Build and load the current wrapper on both boards. Reset both wrappers with SW0
before each session. The local program does the complete setup, including B's flash
image, using the same commands and CRC checks as `follow_demo.py`. Run from the
repository root with a fresh output filename.

```sh
# Rehearsal. Icarus runs the two boards once, including both USB UARTs.
python3 fpga/icepi_zero/live_sim.py pair.json
python3 fpga/icepi_zero/live_demo.py --sim pair.json --out rehearsal.jsonl

# Bench. Check which device is A before starting. This loads both boards.
python3 fpga/icepi_zero/live_demo.py --port-a /dev/ttyUSB0 --port-b /dev/ttyUSB1 \
    --seed 901 --slot-s 60 --count 20 --out bench.jsonl
```

Open the printed loopback URL (`http://127.0.0.1:8080/?live=<token>` by default) to start.
The token is new for each run. Another web page cannot start the boards without it.
Keep the tab visible. The program serves the local `site/` directory and streams
batches of v1 JSON Lines over server-sent events. Each batch is flushed to disk
before display. The browser can leave without stopping the recording. After the
last slot, open `?log=run.jsonl` to replay or press Ctrl-C to exit. B ignores
USB commands until its next reset. No network connection is needed.

The bench draws its slots from the four protocols the rehearsal covers: SPI, I2C,
UART and CAN. WS2812, noise and silence slots are not rehearsed through the live
path, so the live bench does not choose them. `follow_demo.py` still runs them.

The rehearsal replays the simulated pair's UART replies, checks every command,
paces reads at 1 Mbaud and pauses between slots for viewing. The same reader
processes hardware and simulated bytes. To test playback and losing either board with
Python Playwright and Chromium installed, run
`python3 site/tests/check_live.py pair.json`. Verify a saved run with
`python3 scripts/check_run_log.py rehearsal.jsonl --publish`.

**What reaches the screen**

- A's `A5 09` command selects live logging and returns its 32-bit clock, flags
  and XOR check byte. `READ_TRACE` now returns 24-bit ticks, the existing flags
  and peer status byte, then A's outgoing and incoming lane nibbles. Half-wrap
  samples keep time unambiguous across long slots. To fit the UART, A samples
  changes through the first good reply or 1,024 records per slot, whichever
  comes first. The remaining RAM holds status and result changes. The host
  trims each batch to 96 edges with `dropped_edge_span` records. Both the header
  and panel flag the omitted traffic. A's running totals come from `LOG_STATUS`.
  A replay includes the first correct reply only when the decoder recovered
  the actual request and reply bytes from the trace. If sampling stops without
  one, the next event carries `lanes_end` with the slot and time, and the panel
  shows the conversation time as "not captured". A's totals can still be good.
- Lanes can move while A is not sampling them. Each slot's `marker_pulse` lists
  the `levels` A saw at the switch, so the next edges start from the right state.
- B's last setup command `A5 08` starts autonomous eight-byte reports
  (`B5 sequence tick[31:0] flags XOR`, big endian). Flags give the follower's
  status nibble, flash select, heartbeat, queue overflow and stopped state
  from low to high. A 10.5 ms heartbeat covers quiet periods. The reader
  checks sequence and checksum and matches B's status changes to the same
  nibble received by A. A frame split between reads has one read timeout to
  finish. A cut-off frame, a missing stream or damaged batch ends the run with
  a `board_disconnect` and its reason. No polling or recovery writes go to B.
- A damaged link frame can pass the parity bit and change A's copy of B's status
  until the next refresh. As in `follow_demo.py`, a reading that reverts within
  20 us is discarded before matching, even if the revert arrives in the next
  snapshot. The next event lists it under `discarded_status` with its time and
  value, and the panel shows the count. A change that stays still needs a B report.
- A's clock timestamps the switch, first outgoing edge, incoming B status
  and verified reply. Thus rejection and acceptance include the return link
  delay. B's status going to zero is rejection, a new name is acceptance,
  and bit 3 means the responder image passed its CRC. For Engine 2 the start
  is B's flash select after acceptance, measured as a short delta on B's
  own clock and added to the matching acceptance on A's timeline.
- The wire-to-screen estimate starts at A's first outgoing transition. The
  host maps A's clock to laptop time at the midpoint of the clock query and
  shows the full request/reply interval as the clock bracket. The browser
  samples its clock on the next animation frame after a chance to paint the
  updated scene. USB asymmetry, browser scheduling and display scanout limit
  precision. A simulated number uses the recorded edge's age at the query
  plus the local UART replay and rendering time. **Use the logic analyser
  capture for published times.**

### How far off can the sender's timing be? (`timing_sweep.py`)

Board A plays the same senders with the bit time multiplied by 0.25 to 3; nothing
on Board B changes. `--build` makes the 87 senders and measures their bit time on
the ISA model, so the file it writes can be rebuilt byte for byte.

```bash
python3 fpga/icepi_zero/timing_sweep.py --build variants.json
python3 fpga/icepi_zero/timing_sweep.py --run-a /dev/ttyUSB0 --variants variants.json --seed 1 --reps 30 --slot-s 2 --out sweep.jsonl
python3 fpga/icepi_zero/timing_sweep.py --report sweep.jsonl
```

### The classifier of DR 0037 on the boards (`chip_classifier.py`)

Board B runs `firmware/asm/classifier/listen.asm` and the three classifier
programs, and only listens. Board A is silent for 30 ms before each signal, so
every signal is a fresh decision. The link's 480 ns frames would blur WS2812:
with `--raw` on both sides the wire carries that one lane directly.

Each host checks the mode returned by `CMD_SET_LINK` before proceeding. Board A
expects `07` for raw transmit and Board B expects `0B` for raw receive. Both
expect `03` for framed operation. Older bridges return only the low two bits,
so raw setup stops on those images. The archived raw runs recorded the request
without a readback of the raw bits.

Raw receive now holds the framed decoder in its resynchronization state and
reports no frame errors. In the archived bitstream, ordinary raw transitions
could increment Board B's framed-link error counter. The counter from that
bitstream cannot diagnose the quality of its raw input. The archived classifier
logs also discarded the original USB reply checksum. Their reported names can
be recounted, but the integrity of those replies cannot be checked afterwards.
The corrected controller validates every reply and saves its complete bytes,
including the checksum. Use `--legacy-payload` for an explicitly marked
historical recount of an old payload-only archive.

```bash
python3 fpga/icepi_zero/chip_classifier.py --setup-b /dev/ttyUSB0              # Board B's host, once
python3 fpga/icepi_zero/chip_classifier.py --run-a /dev/ttyUSB0 --variants variants.json --reps 60 --out run.jsonl
python3 fpga/icepi_zero/chip_classifier.py --report run.jsonl --variants variants.json
```

Those senders pause after every byte. `gapless_uart.py variants-gapless.json` writes
senders that do not: text and random bytes at eight rates, for the same `--run-a`.

`scripts/test_chip_classifier.py` tests these tools without a board.
