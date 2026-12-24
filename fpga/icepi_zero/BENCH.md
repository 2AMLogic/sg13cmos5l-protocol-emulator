# Icepi Zero Two-Board Hardware Bench Guide (`fpga/icepi_zero/BENCH.md`)

Complete physical setup, beginner-safe jumper wiring, toolchain installation
(clean **macOS** and **Raspberry Pi OS**), direct Raspberry Pi SPI flash
programming, turnkey one-command execution, and one-page fault list for the
two-board **Icepi Zero v1.3 (`LFE5U-25F-6BG256C`, 50.000 MHz)** hardware demo
(Epic #863, Phase 1 issue #872 -> Phase 2 issues #873 and #874).

> **Schedule & Honesty Rule:** Bench access begins around **`2027-01-15`**
> (submissions close `2027-01-18`). All tooling and turnkey commands below are
> rehearsed end-to-end in RTL simulation (`--sim-loopback`) ahead of time so
> the bench operator can wire and run without debugging host scripts. Every
> bench capture and evidence record produced from these boards **must state
> that it is an FPGA digital twin (`is_silicon = false`), never silicon**.

---

## 0. Existing Hardware Setup & CRITICAL Unstacking Warning

Five **Icepi Zero v1.3** boards are already on hand (no FPGA boards need to be
ordered). From an earlier project, each Icepi Zero is currently **stacked on a
Raspberry Pi Zero 2 W** via the 40-pin GPIO header.

### STOP — Unstack Before Loading This Bitstream

1. **Power off everything first:** Unplug USB power from both the Raspberry Pi
   Zero 2 W and the Icepi Zero. Wait until every LED on both boards is dark.
2. **Gently unstack the Icepi Zero from the Raspberry Pi Zero 2 W** by rocking
   the 40-pin connector straight upward evenly from both ends so no header pins
   bend.
3. **Why unstacking is mandatory before flashing:** Our FPGA wrapper drives 12
   dedicated `LVCMOS33` (8 mA push-pull) outputs continuously onto the 40-pin
   header (`uo_out_pad[7:0]` on Pins `24, 21, 19, 23, 32, 33, 8, 10` and
   `probe_*` on Pins `18, 22, 37, 13`) plus bidirectional `uio_io[7:0]`. The
   Raspberry Pi drives overlapping pins on that same header — for example,
   **Header Pin 8 (BCM `GPIO14`, ECP5 ball `P1`)** is `uo_out_pad[6]` here and
   **UART0 `TXD` on the Raspberry Pi Zero 2 W** (driven to 3.3 V whenever the
   Pi UART is enabled), while Pi SPI0 (`GPIO8..11`, Pins `24, 21, 19, 23`)
   collides with `uo_out_pad[0..3]`. Leaving the boards stacked connects
   push-pull outputs directly to push-pull outputs (**output-to-output
   contention**), risking permanent pad damage.
4. **Reconnect by USB ONLY to the Icepi Zero port marked `"Flash"`:**
   - Connect a USB data cable from the Raspberry Pi Zero 2 W (OTG USB port) —
     or directly from a Mac/Linux bench laptop — into the Icepi Zero USB-C
     connector silkscreened **`Flash`** (connected to onboard FT231XQ `U9`).
   - Do **not** plug into the other USB-C connector (`USB` / GPDI). Only the
     **`Flash`** USB-C port carries both JTAG programming (`openFPGALoader -b
     icepi-zero`) and the `1,000,000` baud 8N1 `host_bridge` UART link, so
     everything after physical jumper wiring can be run remotely over SSH.
   - **Immediate single-board smoke test:** The smoke test (`--bench smoke`)
     needs **zero** 40-pin header wires. As soon as **one** Icepi Zero is
     unstacked and connected via its **`Flash`** USB-C port, run the smoke test
     in Section 5.

---

## 1. Parts List

| Status | Qty | Item | Specification & Fit Notes |
|---|---:|---|---|
| **On hand** | 2 (+3 spare) | **Icepi Zero v1.3** FPGA boards | Lattice `LFE5U-25F-6BG256C`, onboard `50.000 MHz` crystal (`M1`), FT231XQ USB-C (`Flash`), 40-pin male header |
| **On hand** | 2 | **Raspberry Pi Zero 2 W** + 5 V USB PSUs | Unstacked; used as remote SSH USB hosts connected only to each Icepi Zero's **`Flash`** USB-C port |
| **On hand / verify** | 2 | **USB OTG / USB-C data cables** | Must carry USB D+/D- data (not charge-only) from Pi Zero 2 W (or Mac) to Icepi Zero **`Flash`** USB-C |
| **Not needed** | 0 | ~~CAN transceiver modules & 120 Ω resistors~~ | **Eliminated** (`#872` simplification): Board A and Board B connect directly via 3 female-to-female jumper wires + the FPGA wrapper's wired-AND gate (`icepi_zero_top.v`) |
| **Buy / verify before Jan 15** | 1 pack (≥16) | **Female-to-female 2.54 mm (`0.1"`) jumper wires** | 10 cm – 20 cm, distinct colors: **black** (`GND`), **yellow/orange** (`Board A -> Board B`), **blue/green** (`Board B -> Board A`), **white/grey** (probes / flash) |
| **Buy / verify before Jan 15** | 1 | **USB Logic Analyzer (3.3 V CMOS)** | ≥ 8 digital channels, ≥ 24 MS/s (100 MS/s preferred if measuring the 25 MHz `probe_clk_div2` clock-offset probe directly; 24 MS/s easily captures 125 kbit/s CAN + 1 Mbaud UART + `probe_run_phase`), with female 2.54 mm flying leads |
| **Optional (recommended for #874)** | 1–2 | **3.3 V Winbond `W25Q128JV` SPI flash module** (or Tiny Tapeout QSPI Pmod `mole99/qspi-pmod`) | **3.3 V `VCC` ONLY (never 5 V!).** Standard 2.54 mm pins (`VCC, GND, /CS, DI/MOSI, DO/MISO, CLK/SCK`). Check that `/WP` and `/HOLD` are pulled high to `3.3 V` on the breakout (or jumper them to `3.3 V`). *Optional because `icepi_zero_top.v` also includes an internal 4,096-byte `DP16KD` BRAM `0x03`-read SPI flash responder (`spi_flash_bram.v`); use the real `W25Q128JV` module if present on the bench.* |

---

## 2. Pin Map Check (`DR 0010`, `icepi_zero.lpf`, and `#865`) & Wrapper Disclosure

### Pin Map Baseline Checked

Every header pin number below is cross-checked against:
1. **`fpga/icepi_zero/icepi_zero.lpf`** (verified against the official
   `cheyao/icepi-zero` v1.3 / v1.4 schematic and IPC-D-356 netlist).
2. **Ratified `DR 0010`** (`spec/decision-records/0010-protocol-pin-roles.md`,
   verified at `7a106c475`, `2026-12-24`) and **`docs/spi-flash-boot.md`**.
3. **Issue `#865` compatibility check:**
   - Under `DR 0010` today, SPI flash (`uio[3:0]` = Header Pins `36, 11, 12,
     35`), CAN (`CAN_TXD` = `uo_out[0]` Pin 24; peer `CAN_TXD` = `ui_ext_in[2]`
     Pin 3; internal `CAN_RXD` = `ui_in[0]`), and UART (`UART_TX` = `uo_out[0]`
     Pin 24; `UART_RX` = `ui_in[1]` Pin 28) share **zero** pins between flash
     and the bus, so the external `W25Q128JV` flash module and the two-board
     bus jumpers can stay wired at the same time.
   - Issue `#865` (in progress for `#874` autonomous classification) keeps
     4-wire SPI flash on `uio[3:0]` (Pins `36, 11, 12, 35`) and boot straps on
     `ui_in[7:5]` (Pins `26, 31, 29`), leaving `uio[7:4]` (Pins `38, 40, 15,
     16`) and `ui_in[4:0]` (Pins `27, 28, 3, 5, 7`) free for bus and status
     lanes. Note that a plain 4-wire `W25Q128JV` breakout uses only `uio[3:0]`,
     leaving `uio[7:4]` completely free (whereas the full 8-pin Tiny Tapeout
     QSPI+PSRAM Pmod occupies `uio[7:4]` for `SD2/SD3` and PSRAM `/CS`). Re-check
     `#865`'s final pin table before `#874` autonomous runs if `#865` relocates
     any bus pin onto `uio[7:4]`.

### Architectural Disclosure (What the FPGA Wrapper Does Outside the Chip)

- **`src/` and `rtl/` are 100% unmodified.** The chip design (`tt_um_2amlogic_protocol_emulator`)
  runs at its native `50.000 MHz` (`20.0 ns`) clock with zero RTL or ISA changes.
- **FPGA-wrapper CAN wired-AND stands in for external CAN transceivers and the
  shared wired-AND bus (`icepi_zero_top.v`):**
  - Because `CAN_TXD` (`uo_out[0]`, Header Pin 24) is a push-pull output, Board A
    Pin 24 and Board B Pin 24 **must never be wired together**.
  - Instead, Board A Pin 24 connects to Board B's spare input **Header Pin 3**
    (`ui_ext_in[2]`, ball `T2`, `PULLMODE=UP`), and Board B Pin 24 connects to
    Board A's **Header Pin 3** (`ui_ext_in[2]`, `PULLMODE=UP`), plus common
    ground (**Pin 25 ↔ Pin 25**).
  - When `--can-wired-and` (`bench_cfg[0]`) is enabled (off by default, so
    standard `host_mask = 0xFF` single-board runs are unchanged), the wrapper
    in `icepi_zero_top.v` computes `own_can_txd & ui_ext_in[2]` and feeds that
    into `u_dut.ui_in[0]` (`CAN_RXD`) during `run_phase`.
  - While a board is in reset, shifting firmware (`uo_out` carries `PM_CRC`
    bytes), booting from SPI flash, or executing its first setup cycle before
    `uo_out[0]` releases high, the wrapper forces that board's `own_can_txd`
    contribution (and `uo_out_pad[0]`) to recessive **`1`** so loading one
    board never disturbs the other.
  - Because **Header Pin 3 (`ui_ext_in[2]`)** enables internal `PULLMODE=UP` in
    `icepi_zero.lpf`, an unplugged jumper wire reads cleanly as recessive idle
    **`1`** — pulling one wire immediately demonstrates the **"no acknowledge"
    (`0x61`)** half of the CAN demo with no floating input.
- **2-FF synchronizer note:** `host_bridge.v` passes `ui_ext_in[7:0]` through a
  two-flip-flop synchronizer on `clk_50mhz`, whereas the ASIC samples `ui_in`
  directly (`DR 0021`). State this in `#873` / `#874` FPGA evidence records.
- **Optional BRAM SPI flash responder (`spi_flash_bram.v`):** When `--flash-image`
  (`bench_cfg[1]`) is enabled, a `4,096`-byte `DP16KD` BRAM inside
  `icepi_zero_top.v` answers `0x03` SPI Mode 0 `READ` commands on internal
  `dut_uio_in[2]` (`MISO`) without driving the external `uio_io[2]` header pin.
  When disabled (default / `--external-flash`), `u_dut` boots directly from a
  physical `W25Q128JV` module wired to Header Pins `36 / 11 / 12 / 35`.

### 40-Pin Header Diagram & Verified Power/Ground Map

Hold the Icepi Zero with the **40-pin header along the top/right edge** and
locate **Pin 1** (marked by the square solder pad / `1` silkscreen at the inner
corner; **Pin 2** is the outer corner next to Pin 1, directly near the `+5 V`
rail — **NEVER connect anything to Pin 2 or Pin 4!**):

```text
                 Icepi Zero v1.3 — 40-Pin Header (Top View)
             Inner Row (Odd Pins)         Outer Row (Even Pins)
           +-----------------------+-----------------------+
   +3.3 V  |  1  3V3 (SAFE 3.3 V)  |  2  5V  [DO NOT USE!] |  +5 V HAZARD
PEER_CAN ->|  3  GPIO2 ui_ext_in[2]|  4  5V  [DO NOT USE!] |  +5 V HAZARD
           |  5  GPIO3 ui_ext_in[3]|  6  GND               |  GND (LA)
           |  7  GPIO4 ui_ext_in[4]|  8  GPIO14 uo_out[6]  |  (Pi TXD clash!)
      GND  |  9  GND               | 10  GPIO15 uo_out[7]  |
FLASH MOSI | 11  GPIO17 uio_io[1]  | 12  GPIO18 uio_io[2]  |  FLASH MISO
CLK_25MHZ  | 13  GPIO27 probe_clk2 | 14  GND               |  GND
           | 15  GPIO22 uio_io[6]  | 16  GPIO23 uio_io[7]  |
   +3.3 V  | 17  3V3 (FLASH VCC)   | 18  GPIO24 probe_run  |  PROBE_RUN
           | 19  GPIO10 uo_out[2]  | 20  GND               |  GND
           | 21  GPIO9  uo_out[1]  | 22  GPIO25 probe_rst_n|  PROBE_RST_N
           | 23  GPIO11 uo_out[3]  | 24  GPIO8  uo_out[0]  |<- CAN_TXD / UART_TX
      GND  | 25  GND (BUS COMMON)  | 26  GPIO7  ui_ext_in[7]
   CAN_RX0 | 27  GPIO0 ui_ext_in[0]| 28  GPIO1  ui_ext_in[1|<- UART_RX
   STRAP0  | 29  GPIO5 ui_ext_in[5]| 30  GND               |  GND
   STRAP1  | 31  GPIO6 ui_ext_in[6]| 32  GPIO12 uo_out[4]  |
           | 33  GPIO13 uo_out[5]  | 34  GND (FLASH GND)   |  GND
FLASH SCK  | 35  GPIO19 uio_io[3]  | 36  GPIO16 uio_io[0]  |  FLASH /CS
PROBE_CAP  | 37  GPIO26 probe_cap  | 38  GPIO20 uio_io[4]  |
      GND  | 39  GND               | 40  GPIO21 uio_io[5]  |
           +-----------------------+-----------------------+
```

- **Verified `+3.3 V` pins (2 total):** **Pin 1**, **Pin 17**.
- **Verified `+5 V` pins — NEVER TOUCH (2 total):** **Pin 2**, **Pin 4** (all
  ECP5 banks are `LVCMOS33` 3.3 V max; 5 V will damage the FPGA).
- **Verified `GND` pins (8 total):** **Pin 6**, **Pin 9**, **Pin 14**, **Pin 20**,
  **Pin 25**, **Pin 30**, **Pin 34**, **Pin 39**.

| Bench Signal | ASIC Port | FPGA Wrapper Port | ECP5 Ball | RPi BCM | Header Pin | Electrical / Pull |
|---|---|---|---|---|---:|---|
| `CAN_TXD` / `UART_TX` | `uo_out[0]` | `uo_out_pad[0]` | `H2` | `GPIO8` | **Pin 24** | `LVCMOS33` push-pull 8 mA |
| `PEER_CAN_RX` (from other board Pin 24) | *(wrapper -> `ui_in[0]`)* | `ui_ext_in[2]` | `T2` | `GPIO2` | **Pin 3** | `LVCMOS33` input, **`PULLMODE=UP`** |
| `UART_RX` (from other board Pin 24) | `ui_in[1]` | `ui_ext_in[1]` | `K3` | `GPIO1` | **Pin 28** | `LVCMOS33` input, **`PULLMODE=UP`** |
| `CAN_RXD` (direct external option) | `ui_in[0]` | `ui_ext_in[0]` | `G3` | `GPIO0` | **Pin 27** | `LVCMOS33` input, `PULLMODE=DOWN` |
| `FLASH /CS` (`CS0`) | `uio[0]` | `uio_io[0]` | `H3` | `GPIO16` | **Pin 36** | `LVCMOS33` bidir, `PULLMODE=UP` |
| `FLASH MOSI` (`DI`) | `uio[1]` | `uio_io[1]` | `R3` | `GPIO17` | **Pin 11** | `LVCMOS33` bidir, `PULLMODE=UP` |
| `FLASH MISO` (`DO`) | `uio[2]` | `uio_io[2]` | `N4` | `GPIO18` | **Pin 12** | `LVCMOS33` bidir, `PULLMODE=UP` |
| `FLASH SCK` (`CLK`) | `uio[3]` | `uio_io[3]` | `E4` | `GPIO19` | **Pin 35** | `LVCMOS33` bidir, `PULLMODE=UP` |
| `probe_run_phase` (LA trigger) | — | `probe_run_phase` | `L1` | `GPIO24` | **Pin 18** | `LVCMOS33` push-pull 8 mA |
| `probe_clk_div2` (`25.000 MHz` ref) | — | `probe_clk_div2` | `P3` | `GPIO27` | **Pin 13** | `LVCMOS33` push-pull 8 mA |

---

## 3. Step-by-Step Wiring Instructions (Beginner-Safe, One Wire Per Line)

> **THREE GOLDEN RULES FOR EVERY WIRING CHANGE:**
> 1. **NEVER use a 40-pin ribbon cable between Board A and Board B.** Both
>    boards drive the exact same output pins, which would short outputs to outputs.
> 2. **NEVER wire Board A Pin 24 to Board B Pin 24**, and **NEVER touch Pin 2 or Pin 4 (+5 V)**.
> 3. **ALWAYS unplug USB cables from BOTH Icepi Zero boards (all LEDs OFF)
>    before adding, moving, or removing wires** (except the deliberate 1-wire
>    CAN unplug test in Step B.6, which pulls an input-side female jumper).

Label the two unstacked Icepi Zero boards clearly with tape: **`BOARD A`** and
**`BOARD B`**.

### Stage A — Single-Board Smoke Test Wiring (0 Header Wires)

1. **Power-off check:** Confirm `BOARD A` is unstacked from any Raspberry Pi and has **zero** wires on its 40-pin header.
2. **USB connection:** Plug one USB data cable from your host (Raspberry Pi Zero 2 W or Mac) into `BOARD A`'s USB-C port marked **`Flash`**.

### Stage B — Two-Board Direct 3-Wire CAN Jumper Setup (#873)

1. **Power off:** Unplug the USB cables from **both** `BOARD A` and `BOARD B`. Confirm all onboard LEDs are **OFF**.
2. **Wire 1 (Common Ground — Black):** Connect **`BOARD A` Pin 25 (`GND`)** to **`BOARD B` Pin 25 (`GND`)**.
3. **Wire 2 (Board A `CAN_TXD` → Board B `PEER_CAN_RX` — Yellow):** Connect **`BOARD A` Pin 24 (`uo_out_pad[0]`)** to **`BOARD B` Pin 3 (`ui_ext_in[2]`)**.
4. **Wire 3 (Board B `CAN_TXD` → Board A `PEER_CAN_RX` — Blue):** Connect **`BOARD B` Pin 24 (`uo_out_pad[0]`)** to **`BOARD A` Pin 3 (`ui_ext_in[2]`)**.
5. **Complete the Photo Checklist below**, then plug USB data cables into the **`Flash`** USB-C port on `BOARD A` and the **`Flash`** USB-C port on `BOARD B`.
6. **"Pull one wire → No Acknowledge (`0x61`)" demo check:** To demonstrate a lone CAN node on an idle bus, pull the **Blue** jumper wire off **`BOARD A` Pin 3** (leaving its free socket clear of metal). `BOARD A` Pin 3's internal `PULLMODE=UP` holds it at `1`, so `BOARD A` reports `0x61` (`STAT_TX_NOACK`). Power off before sliding the socket back onto **`BOARD A` Pin 3**.

### Stage C — Two-Board Crossed 3-Wire UART Setup

1. **Power off:** Unplug the USB cables from **both** `BOARD A` and `BOARD B`. Confirm all onboard LEDs are **OFF**. Remove Stage B Wires 2 and 3 (keep Wire 1 `GND` on Pin 25 ↔ Pin 25).
2. **Wire 1 (Common Ground — Black):** Confirm **`BOARD A` Pin 25 (`GND`)** is connected to **`BOARD B` Pin 25 (`GND`)**.
3. **Wire 2 (Board A `UART_TX` → Board B `UART_RX` — Yellow):** Connect **`BOARD A` Pin 24 (`uo_out_pad[0]`)** to **`BOARD B` Pin 28 (`ui_ext_in[1]`)**.
4. **Wire 3 (Board B `UART_TX` → Board A `UART_RX` — Blue):** Connect **`BOARD B` Pin 24 (`uo_out_pad[0]`)** to **`BOARD A` Pin 28 (`ui_ext_in[1]`)**.
5. **Complete the Photo Checklist below**, then reconnect both **`Flash`** USB-C cables.

### Stage D — Optional Real 3.3 V `W25Q128JV` SPI Flash Module on `BOARD B` (#874)

*(Program the flash module first using Section 4.3 before wiring it to `BOARD B`. None of these pins overlap Stage B or Stage C, so it may remain wired alongside Stage B or Stage C.)*

1. **Power off:** Unplug the USB cables from **both** `BOARD A` and `BOARD B`. Confirm all onboard LEDs are **OFF**.
2. **Wire 1 (Flash Ground — Black):** Connect **`BOARD B` Pin 34 (`GND`)** to Flash module **`GND`**.
3. **Wire 2 (Flash 3.3 V Power — Red):** Connect **`BOARD B` Pin 17 (`3V3`, inner row)** to Flash module **`VCC`** (**3.3 V ONLY — double-check it is Pin 17, NEVER Pin 2 or Pin 4!**).
4. **Wire 3 (Flash Chip Select — White):** Connect **`BOARD B` Pin 36 (`uio_io[0]`)** to Flash module **`/CS`** (or `CS`).
5. **Wire 4 (Flash MOSI — Orange):** Connect **`BOARD B` Pin 11 (`uio_io[1]`)** to Flash module **`DI`** (or `MOSI`).
6. **Wire 5 (Flash MISO — Green):** Connect **`BOARD B` Pin 12 (`uio_io[2]`)** to Flash module **`DO`** (or `MISO`).
7. **Wire 6 (Flash Clock — Purple):** Connect **`BOARD B` Pin 35 (`uio_io[3]`)** to Flash module **`CLK`** (or `SCK`).
8. **Wire 7 (`/WP` & `/HOLD` tie-high check):** If your `W25Q128JV` breakout exposes `/WP` or `/HOLD` pins without onboard 10 kΩ pull-ups to `VCC`, connect **`/WP`** to **`BOARD B` Pin 1 (`3V3`)** and **`/HOLD`** to **`BOARD B` Pin 1 (`3V3`)** (one wire each; never leave `/HOLD` floating).

### Stage E — Logic Analyzer Connections (#873 / #874 Captures)

1. **Power off:** Unplug the USB cables from **both** `BOARD A` and `BOARD B`. Confirm all onboard LEDs are **OFF**.
2. **Wire 1 (LA Ground A — Black):** Connect Logic Analyzer **`GND`** lead 1 to **`BOARD A` Pin 6 (`GND`)**.
3. **Wire 2 (LA Ground B — Black):** Connect Logic Analyzer **`GND`** lead 2 to **`BOARD B` Pin 6 (`GND`)**.
4. **Wire 3 (LA `CH0` — `BOARD A` Run Trigger):** Connect Logic Analyzer **`CH0`** to **`BOARD A` Pin 18 (`probe_run_phase`)**.
5. **Wire 4 (LA `CH1` — `BOARD B` Run Trigger):** Connect Logic Analyzer **`CH1`** to **`BOARD B` Pin 18 (`probe_run_phase`)**.
6. **Wire 5 (LA `CH2` — `BOARD A` 25 MHz Clock Ref):** Connect Logic Analyzer **`CH2`** to **`BOARD A` Pin 13 (`probe_clk_div2`)**.
7. **Wire 6 (LA `CH3` — `BOARD B` 25 MHz Clock Ref):** Connect Logic Analyzer **`CH3`** to **`BOARD B` Pin 13 (`probe_clk_div2`)**.
8. **Wire 7 (LA `CH4` — `BOARD A` Bus TX):** Clip a Y-jumper / probe hook onto **`BOARD A` Pin 24 (`uo_out_pad[0]`)** alongside Wire 2 of Stage B/C.
9. **Wire 8 (LA `CH5` — `BOARD B` Bus TX):** Clip a Y-jumper / probe hook onto **`BOARD B` Pin 24 (`uo_out_pad[0]`)** alongside Wire 3 of Stage B/C.

### Photo Checklist (Send Before Applying USB Power!)

Before plugging any USB cable back in after wiring, take **two clear photos**
and verify every box:

- [ ] **Photo 1 (Overhead, both boards in frame):** Both Icepi Zero boards are
  **unstacked** from the Raspberry Pi Zero 2 W boards, sitting on a
  non-conductive surface (wood, ESD mat, cardboard — never bare metal).
- [ ] **Photo 2 (Close-up of both 40-pin headers from directly above):**
  - [ ] **Pins 2 and 4 (`+5 V`, outer top-right corner next to square Pin 1)**
    are **100% EMPTY** on both `BOARD A` and `BOARD B`.
  - [ ] **`BOARD A` Pin 24 is NOT connected to `BOARD B` Pin 24** (Yellow goes
    `A Pin 24 -> B Pin 3` [CAN] or `B Pin 28` [UART]; Blue goes `B Pin 24 -> A
    Pin 3` [CAN] or `A Pin 28` [UART]).
  - [ ] **Black common ground wire** connects **`BOARD A` Pin 25** to **`BOARD B`
    Pin 25**.
  - [ ] Both USB-C cables are plugged into the port marked **`Flash`** (not the
    second USB-C port).

---

## 4. Install, Build & Flash Steps (Clean macOS + Raspberry Pi OS + Flash Module)

> **Build elsewhere, flash anywhere:** `nextpnr-ecp5` uses ~1.5 GB RAM, which
> exceeds a Raspberry Pi Zero 2 W's 512 MB RAM. Build `icepi_zero.bit` on a
> **clean Mac** (or fetch the checksummed `icepi_zero_ecp5_bitstream` artifact
> from `.github/workflows/fpga.yaml`), verify its SHA-256, and copy
> `icepi_zero.bit` over `scp` to the Raspberry Pi Zero 2 W for flashing and
> bench runs over SSH.

### 4.1 Clean macOS Setup (`yosys`, `nextpnr-ecp5`, `ecppack`, `openFPGALoader`, `pyserial`)

On a clean Apple Silicon (`arm64`) or Intel (`x64`) Mac:

```bash
# 1. Download YosysHQ OSS CAD Suite (bundles yosys, nextpnr-ecp5, ecppack, openFPGALoader, iverilog)
ARCH_TAG="$( [ "$(uname -m)" = "arm64" ] && echo "darwin-arm64" || echo "darwin-x64" )"
OSS_DATE="2026-10-09"
OSS_FLAT="20261009"
mkdir -p "$HOME/pdks/tools"
curl -fL -o "/tmp/oss-cad-suite.tgz" \
  "https://github.com/YosysHQ/oss-cad-suite-build/releases/download/${OSS_DATE}/oss-cad-suite-${ARCH_TAG}-${OSS_FLAT}.tgz"
tar -xzf "/tmp/oss-cad-suite.tgz" -C "$HOME/pdks/tools"
rm -f "/tmp/oss-cad-suite.tgz"

# On macOS Gatekeeper, clear quarantine on the extracted toolchain once:
xattr -cr "$HOME/pdks/tools/oss-cad-suite"

# Put OSS CAD Suite on PATH (`build.sh` also auto-discovers $HOME/pdks/tools/oss-cad-suite/bin)
export PATH="$HOME/pdks/tools/oss-cad-suite/bin:$PATH"
yosys -V
nextpnr-ecp5 --version
ecppack --version || true
openFPGALoader -V

# 2. Install pyserial for --port hardware runs (in a venv or user site)
python3 -m venv "$HOME/.venvs/icepi"
"$HOME/.venvs/icepi/bin/pip" install --upgrade pip pyserial

# 3. Build the 50 MHz 4-engine ECP5 bitstream & verify its SHA-256
./fpga/icepi_zero/build.sh
python3 fpga/icepi_zero/run_icepi_zero.py --verify-bitstream
shasum -a 256 fpga/icepi_zero/build/icepi_zero.bit

# 4. (If flashing directly from macOS over USB-C 'Flash' port):
"$HOME/.venvs/icepi/bin/python3" fpga/icepi_zero/run_icepi_zero.py --flash
ls /dev/cu.usbserial-*
```

### 4.2 Raspberry Pi OS Setup (Remote SSH Bench Host on Raspberry Pi Zero 2 W)

Copy the built bitstream and repository checkout (or `fpga/`, `firmware/`,
`verification/`) from your Mac to the Raspberry Pi Zero 2 W, then install the
lightweight flashing and serial tools over SSH:

```bash
# From your Mac dev host: copy bitstream (and verify its SHA-256 on the Pi!)
scp fpga/icepi_zero/build/icepi_zero.bit pi@<pi-host>:~/sg13cmos5l-protocol-emulator/fpga/icepi_zero/build/

# On the Raspberry Pi Zero 2 W (Raspberry Pi OS Bookworm / Trixie):
sudo apt-get update
sudo apt-get install -y openfpgaloader python3 python3-serial flashrom

# Allow non-root USB FTDI JTAG + /dev/ttyUSB* serial access (re-login once after usermod)
sudo usermod -aG plugdev,dialout "$USER"

# Verify SHA-256 matches your Mac build before flashing!
cd ~/sg13cmos5l-protocol-emulator
sha256sum fpga/icepi_zero/build/icepi_zero.bit
python3 fpga/icepi_zero/run_icepi_zero.py --verify-bitstream

# Flash Icepi Zero volatile ECP5 SRAM over the 'Flash' USB-C cable:
python3 fpga/icepi_zero/run_icepi_zero.py --flash

# (For #874 standalone power-cycle boot ONLY: add --write-flash to program onboard config SPI flash)
# python3 fpga/icepi_zero/run_icepi_zero.py --flash --write-flash

# Confirm the FT231XQ serial device(s) appeared (/dev/ttyUSB0, /dev/ttyUSB1, or stable by-id paths):
ls -l /dev/ttyUSB* /dev/serial/by-id/
```

### 4.3 Flashing a Real 3.3 V `W25Q128JV` Module Directly from a Raspberry Pi's SPI Pins (No Separate Programmer)

You do **not** need a CH341A or dedicated programmer to put a boot image onto
the external `W25Q128JV` module — any unstacked Raspberry Pi's hardware `SPI0`
port programs it directly with `flashrom`:

1. **Enable `SPI0` on the Raspberry Pi:**
   ```bash
   sudo raspi-config nonint do_spi 0
   ls -l /dev/spidev0.0
   ```
2. **Power off the Raspberry Pi (`sudo poweroff` and unplug Pi USB power)** and
   make sure the `W25Q128JV` module is **completely disconnected from the Icepi
   Zero** so two SPI masters never share the pins.
3. **Wire the `W25Q128JV` module to the Raspberry Pi's 40-pin header (one wire per line):**
   - **Wire 1 (`GND`):** Pi **Pin 25 (`GND`)** → Flash **`GND`**
   - **Wire 2 (`3.3 V` ONLY):** Pi **Pin 17 (`3V3`)** → Flash **`VCC`** (**NEVER Pin 2 or Pin 4!**)
   - **Wire 3 (`/CS`):** Pi **Pin 24 (`GPIO8 / SPI0_CE0_N`)** → Flash **`/CS`**
   - **Wire 4 (`MOSI`):** Pi **Pin 19 (`GPIO10 / SPI0_MOSI`)** → Flash **`DI`** (`MOSI`)
   - **Wire 5 (`MISO`):** Pi **Pin 21 (`GPIO9 / SPI0_MISO`)** → Flash **`DO`** (`MISO`)
   - **Wire 6 (`SCLK`):** Pi **Pin 23 (`GPIO11 / SPI0_SCLK`)** → Flash **`CLK`** (`SCK`)
   - **Wire 7 (`/WP` & `/HOLD`):** Tie `/WP` and `/HOLD` to Pi **Pin 1 (`3V3`)** if not already pulled up on the module.
4. **Boot the Pi, build & verify the 512-byte flash image, and write sector 0 via `linux_spi`:**
   ```bash
   cd ~/sg13cmos5l-protocol-emulator

   # Build and self-check the 512-byte DR 0013 boot image (e.g. can_2a.hex or #865 multi-image layout)
   python3 firmware/tools/mkflash.py firmware/build/can_2a.hex -o /tmp/boot512.bin
   python3 firmware/tools/mkflash.py --check /tmp/boot512.bin

   # Probe the Winbond W25Q128JV (`W25Q128.V`) over Linux SPI0 at 4 MHz
   sudo flashrom -p linux_spi:dev=/dev/spidev0.0,spispeed=4000

   # Pad to 16 MiB (0xFF fill) and write ONLY the first 4 KiB sector using a flashrom layout (< 2 seconds!)
   python3 -c '
   from pathlib import Path
   img = Path("/tmp/boot512.bin").read_bytes()
   Path("/tmp/full16m.bin").write_bytes(img + b"\xff" * (16 * 1024 * 1024 - len(img)))
   Path("/tmp/boot.layout").write_text("00000000:00000fff boot4k\n", encoding="utf-8")
   '
   sudo flashrom -p linux_spi:dev=/dev/spidev0.0,spispeed=4000 -c "W25Q128.V" \
     -l /tmp/boot.layout -i boot4k --noverify-all -w /tmp/full16m.bin

   # Read back the first 4 KiB sector and verify byte-for-byte with mkflash.py --check!
   sudo flashrom -p linux_spi:dev=/dev/spidev0.0,spispeed=4000 -c "W25Q128.V" \
     -l /tmp/boot.layout -i boot4k -r /tmp/readback16m.bin
   head -c 512 /tmp/readback16m.bin > /tmp/readback512.bin
   python3 firmware/tools/mkflash.py --check /tmp/readback512.bin
   cmp -n 512 /tmp/boot512.bin /tmp/readback512.bin && echo "PASS: flash verified byte-for-byte"
   ```
5. **Power off the Raspberry Pi**, unplug the `W25Q128JV` module from the Pi,
   and wire it to `BOARD B` following **Stage D** above.

---

## 5. Turnkey One-Command Execution (Rehearsal & Bench Day)

Every turnkey command prints **`PASS`** or **`FAIL`** (non-zero exit on failure)
and writes structured `.json` and `.md` evidence files explicitly stamped with
`platform = "fpga"` (on `--port`) or `platform = "fpga_rtl_sim_rehearsal"` (on
`--sim-loopback`), `is_silicon = false`.

### Pre-Bench Simulation Rehearsal (No Hardware Required — Run Before `2027-01-14`)

```bash
# 1. Smoke test rehearsal (1 Mbaud UART TX 0x5A, 0xA5 over single-cable USB bridge)
python3 fpga/icepi_zero/run_icepi_zero.py \
  --bench smoke --sim-loopback \
  --evidence-out fpga/icepi_zero/build/bench_evidence/rehearsal_smoke

# 2. Two-board CAN 2.0A handshake rehearsal (solo unplugged -> 0x61; 3-wire connected -> A=0x41, B=0xC1)
python3 fpga/icepi_zero/run_icepi_zero.py \
  --bench can-handshake --sim-loopback \
  --evidence-out fpga/icepi_zero/build/bench_evidence/rehearsal_can_handshake

# 3. Two-board protocol switch + strap-01 0x03 SPI-flash boot rehearsal (UART 0xA5 + flash-booted CAN A=0x41, B=0xC1)
python3 fpga/icepi_zero/run_icepi_zero.py \
  --bench identify --sim-loopback \
  --evidence-out fpga/icepi_zero/build/bench_evidence/rehearsal_identify
```

### Live Hardware Commands on Bench Day (`2027-01-15`, over SSH)

*(Replace `/dev/ttyUSB0` and `/dev/ttyUSB1` with `/dev/serial/by-id/...` on Linux or `/dev/cu.usbserial-*` on macOS.)*

```bash
# 1. Single-board smoke test (Stage A wiring: zero header wires, Board A USB 'Flash' cable only)
python3 fpga/icepi_zero/run_icepi_zero.py \
  --bench smoke \
  --port /dev/ttyUSB0 \
  --evidence-out fpga/icepi_zero/build/bench_evidence/hw_smoke

# 2. Two-board CAN 2.0A handshake (Stage B 3-wire direct CAN jumper wiring, no transceivers)
python3 fpga/icepi_zero/run_icepi_zero.py \
  --bench can-handshake \
  --port /dev/ttyUSB0 \
  --port-b /dev/ttyUSB1 \
  --evidence-out fpga/icepi_zero/build/bench_evidence/hw_can_handshake

# 3a. Two-board identification / multi-protocol hop using internal wrapper DP16KD 0x03 SPI flash BRAM:
python3 fpga/icepi_zero/run_icepi_zero.py \
  --bench identify \
  --port /dev/ttyUSB0 \
  --port-b /dev/ttyUSB1 \
  --evidence-out fpga/icepi_zero/build/bench_evidence/hw_identify

# 3b. Same command using a physical 3.3 V W25Q128JV module wired to Board B Pins 36/11/12/35 (Stage D):
python3 fpga/icepi_zero/run_icepi_zero.py \
  --bench identify \
  --external-flash \
  --port /dev/ttyUSB0 \
  --port-b /dev/ttyUSB1 \
  --evidence-out fpga/icepi_zero/build/bench_evidence/hw_identify_w25q128jv

# Direct low-level header-input run with explicit --host-mask (default stays 0xFF; 0xFE opens ui_in[0], 0xFD opens ui_in[1]):
python3 fpga/icepi_zero/run_icepi_zero.py \
  --port /dev/ttyUSB0 \
  --program firmware/build/can_2a.hex \
  --host-mask 0xFE \
  --can-wired-and \
  --grade can_2a
```

---

## 6. One-Page Fault List

| Symptom | Fast Check (over SSH or at Bench) | Root Cause & Fix |
|---|---|---|
| **1. Board not found** (`openFPGALoader` fails or no `/dev/ttyUSB*` / `/dev/cu.usbserial-*`) | Run `lsusb` (Linux) or `system_profiler SPUSBDataType` (macOS) looking for FTDI `0403:6015` (FT231X). Check `LED0` power/heartbeat. | **a)** Cable plugged into the wrong USB-C port on the Icepi Zero — move it to the port silkscreened **`Flash`**. **b)** Charge-only USB cable — swap for a verified USB data cable. **c)** Permission denied on Linux — add user to `plugdev,dialout` (`sudo usermod -aG plugdev,dialout $USER`) and re-login. |
| **2. `CMD_PING` timeout or `PM_CRC` / `STAGE_BANK` CRC mismatch** | Check onboard `LED0` (~1.5 Hz blink confirms our bitstream is loaded and `50 MHz` clock is running). Run `python3 fpga/icepi_zero/run_icepi_zero.py --flash` again. | **a)** Board power-cycled after a volatile SRAM `--flash` and booted an old factory image from config flash — re-run `--flash` (or `--flash --write-flash`). **b)** Wrong serial device (e.g. talking to another USB dongle) or baud != `1000000`. **c)** Board is still stacked on the Raspberry Pi! Unpower and unstack immediately. |
| **3. No CAN acknowledge (`0x61` instead of `0x41`, or Board B != `0xC1`)** | Run `python3 fpga/icepi_zero/run_icepi_zero.py --port /dev/ttyUSB0 --read-pins` and `--port /dev/ttyUSB1 --read-pins`. At idle, `ui_ext_sync` bit 2 (`0x04`, Pin 3) MUST read `1` on both boards! | **a)** Missing common ground (`Pin 25 <-> Pin 25`). **b)** Jumper landed on Pin 5 or Pin 27 instead of **Pin 3 (`GPIO2`)**, or Pin 22/26 instead of **Pin 24 (`GPIO8`)** — re-check against the Section 2 diagram. **c)** Forgot `--can-wired-and` / `--host-mask 0xFE` on manual `--port` runs (use `--bench can-handshake`). **d)** Board B already halted after receiving an earlier frame — `--bench can-handshake` re-arms Board B before Board A transmits. |
| **4. Output contention / warm FPGA / sudden USB brown-out** | **UNPLUG BOTH USB CABLES IMMEDIATELY.** Do not debug while powered. | **a)** Board still stacked on Raspberry Pi Zero 2 W (e.g. Pin 8 `GPIO14` clash). **b)** Straight 40-pin ribbon cable used, or `Board A Pin 24` wired to `Board B Pin 24`. **c)** A wire touched **Pin 2 or Pin 4 (`+5 V`)**. Re-verify every item on the Photo Checklist before re-powering. |
| **5. SPI flash boot (`strap = 01`) does nothing (`uo_out` stays `0x00`)** | Probe **Pin 36 (`uio_io[0]`, `/CS`)** on LA: boot makes one ~1.2 ms low pulse (`4,128` SCK clocks on Pin 35). | **a)** No `/CS` pulse: `--boot-rom --strap 1` was not set. **b)** `/CS` pulses, no MISO data: `/HOLD` or `/WP` floating low on `W25Q128JV` breakout (tie both to **Pin 1 `3V3`**; or set `QE=1` if using `mole99/qspi-pmod`), or `DI`/`DO` (`Pin 11`/`Pin 12`) swapped. **c)** `/CS` pulses with data, still `0x00`: image at address `0` failed CRC or has `0x0000` signature — re-verify with `python3 firmware/tools/mkflash.py --check`. |
