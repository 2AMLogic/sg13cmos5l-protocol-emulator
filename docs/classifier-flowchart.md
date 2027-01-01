# Rules-Based Protocol Classifier Flow Chart (`classify_rules.asm`, Issue #867)

Human-readable decision flow, wire contract, frozen `fp7` pulse-width thresholds,
program-memory budget, and cycle-level bit-rate limits for the epic #862 Phase 2
passive multi-protocol bus classifier:

- **Host-side cycle-exact model**: [`verification/classifier/rules.py`](../verification/classifier/rules.py) (`classify(waveform) -> (answer, commit_ns)` and `RulesClassifier`)
- **Shared answer-byte & bus-wire contract**: [`verification/classifier/answers.py`](../verification/classifier/answers.py)
- **Firmware image**: [`firmware/asm/classify_rules.asm`](../firmware/asm/classify_rules.asm) (`firmware/build/classify_rules.hex`, `firmware/build/classify_rules.cycles.txt`)
- **Simulator-free self-test**: [`verification/test_classifier_rules.py`](../verification/test_classifier_rules.py) (`--split train` only)
- **RTL cocotb equivalence & cold-boot bench**: [`verification/test_firmware_classify_rules.py`](../verification/test_firmware_classify_rules.py) (`1,400/1,400` `--split test` exact model-to-RTL match)

---

## Recognize and replay

The [interactive recording](../site/recognition.html) and [board instructions](../fpga/icepi_zero/examples/README.md) show the rules classifier with a second program that records edges concurrently. Build the contest site to use the recording from disk. The section below describes this three-engine demonstration. The original single-classifier wiring, mailbox and individual branches follow in sections 1–3.

```mermaid
flowchart TD
    A["Engine 0 starts the same three programs on every run"] --> B["Engine 1 samples four input lines"]
    A --> C["Engine 2 watches the same lines"]
    B --> D["Write timestamp, levels and changed mask into shared SRAM"]
    D --> E{"384 changes recorded?"}
    E -- Yes --> L["Stop and flag an incomplete burst"]
    E -- No --> B
    C --> F["Reject glitches and measure pulse lengths"]
    F --> G{"What changed?"}
    G -- "No reliable pattern" --> U["Report unknown"]
    G -- "One line" --> N["Idle level, width, harmonics and stuffing tests"]
    G -- "Several lines" --> M["Count active wires and check gaps"]
    N --> H{"Recognized?"}
    M --> H
    H -- No --> U
    H -- Yes --> I["Send UART, CAN, I²C, SPI or WS2812 verdict to Engine 0"]
    I --> J["Read complete records from word zero"]
    D -. "Writer continues during readout" .-> J
    J --> K["Host decodes the returned edges using the reported protocol"]
    K --> P["Check the entire message, including the first byte"]
```

### What crossed the handoff

Two Icepi Zero boards independently ran these five deterministic waveforms at 50 MHz. The boards returned identical sequences. These figures count changes, excluding the sampled initial level. One change can involve more than one wire.

| Protocol | Verdict clock | Earlier changes | All changes | Decoded from the returned records |
|---|---:|---:|---:|---|
| UART | 36,152 | 19 | 28 | `55 A6 69 81` at 31,250 baud |
| CAN | 5,507 | 25 | 34 | Identifier `123`, data `12 34 56 78`, valid CRC and ACK |
| I²C | 5,777 | 22 | 98 | Write `A5 69 3C` to address `52`, four acknowledgments |
| SPI | 2,942 | 25 | 66 | Mode 0, MOSI `9F 00 00 00` and MISO `00 EF 41 15` |
| WS2812 | 4,391 | 46 | 96 | Two GRB pixels, `1F 2E 3D` and `F0 E1 D2` |
| Total per board | | 137 | 322 | No missing, duplicated or out-of-order changes |

For UART the first transition was recorded 713.04 µs before the verdict. Starting a receiver at the verdict would miss the beginning of the message. [Engine 0](../fpga/icepi_zero/examples/replay_rules.asm) instead starts with the first stored timestamp. Capture continues while the read pointer catches up. The same routine handles both queued and later changes.

[Engine 1](../firmware/asm/edge_capture.asm) writes two words per change. It commits the timestamp first, then the sampled levels and the mask of changed pins. Engine 0 reads the write pointer as a snapshot and rounds it down to an even word count. It exposes the classifier's answer on UO, followed by the initial level and one `A5 5A` marker per record. Relative to the `5A` marker the timestamp bytes appear at +2 and +4 clocks, then the levels and changed mask at +10 and +12. UIO output and enable remain zero.

The [grader](../fpga/icepi_zero/examples/recognize.py) reconstructs each record from those pins. It removes the known program load, CRC and sampling offset from the 16-bit counter. The [host decoder](../fpga/icepi_zero/examples/flow_cases.py) selects a receiver using the observed verdict. Only after decoding does the grader compare the payload, edge count, levels and timing to the input. All returned transitions were within two sample clocks (40 ns) of their sources. The [raw replies](../site/sample/recognition.json) support offline verification.

### Limits and negative controls

* The recorder polls every three clocks while idle and needs eleven clocks after a change. Pulses between samples may be lost. The bursts fit one 16-bit timestamp interval and the receiver uses known pin order, serial rate settings and SPI mode.
* The physical ring holds 512 changes. This firmware stops when the write pointer reaches 384 changes, reserving headroom. A dense input caused `EE` at clock 10,050. The grader rejects the incomplete burst. Silence produced `C0` at clock 179,495 and no payload.
* The FPGA test circuit supplies digital inputs. These tests establish first-frame recovery for the five shown messages. The wider classification exams still include unknown or mistaken verdicts. A wrong name, an undersampled pulse or an overwritten buffer can prevent recovery.
* The separately tested 64-record software queue is a host model. The demonstration above decodes records returned from the chip's shared SRAM.


## 1. Bus-Wire Mapping & Passive-Listening Invariant (DR 0030 §§2–4)

The classifier runs on **Engine 1** (`PIN_UIO_MASK = 0x00`, `PIN_UO_MASK = 0x00`)
and reads only the upper nibble of `UIO_IN` (`uio[7:4]`, mask `0xF0`), corresponding
to DR 0030's unknown-bus row `W0..W3`:

| Logical trace wire | Chip pad | Bit mask | DR 0030 role examples | Unconnected bench level |
|---|---|---:|---|---|
| `wires[0]` (`W0`) | `uio[4]` | `0x10` | SPI `CS` | `1` (pulled high, DR 0030 §4) |
| `wires[1]` (`W1`) | `uio[5]` | `0x20` | UART/CAN `TXD`, SPI `MOSI` | `1` (pulled high, DR 0030 §4) |
| `wires[2]` (`W2`) | `uio[6]` | `0x40` | Listen wire (`RXD`, `SCL`, `MISO`, `WS2812`) | `1` (pulled high, DR 0030 §4) |
| `wires[3]` (`W3`) | `uio[7]` | `0x80` | I2C `SDA`, SPI `SCLK` | `1` (pulled high, DR 0030 §4) |

**Passive-bus guarantee**: `classify_rules.asm` contains **zero** `WCTL UIO_DIR`,
`WCTL UIO_OD`, or `OUT UIO_OUT` instructions (`uio_oe[7:4] == 0` on every picosecond
of reset, boot, classification, and `HALT`).

---

## 2. Canonical Mailbox Answer-Byte Contract (`MBOX_DATA` `0x1D`)

Engine 1 sets `MBOX_STATUS` (`0x1E`) destination to `0` (Engine 0), writes one
non-zero verdict byte to `MBOX_DATA` (`0x1D`), mirrors that byte on `UO_OUT` for
single-engine gate-level verification, and executes `HALT`. Every byte is directly
valid as an Engine 0 [`supervisor.asm`](../firmware/asm/supervisor.asm) command:

| Verdict (`traces.ANSWERS`) | Byte | `cmd[7:6]` (target) | `cmd[5:0]` (slot) | `supervisor.asm` action |
|---|---:|---|---:|---|
| `uart` | `0x02` | `00` (Engine 2) | `2` | Load flash Slot 2 (`uart`) into Engine 2 with `PIN_UIO_MASK = 0xF0` |
| `can` | `0x04` | `00` (Engine 2) | `4` | Load flash Slot 4 (`can`) into Engine 2 with `PIN_UIO_MASK = 0xF0` |
| `i2c` | `0x05` | `00` (Engine 2) | `5` | Load flash Slot 5 (`i2c`) into Engine 2 with `PIN_UIO_MASK = 0xF0` |
| `spi` | `0x06` | `00` (Engine 2) | `6` | Load flash Slot 6 (`spi`) into Engine 2 with `PIN_UIO_MASK = 0xF0` |
| `ws2812` | `0x80` | `10` (Engine 2) | `0` | Stop/no-load (`NO_FLASH_SLOT_MASK = 0x80`, zero flash traffic, `uio[7:4]` undriven) |
| `unknown` | `0xC0` | `11` (Engine 3) | `0` | Stop/no-load (`NO_FLASH_SLOT_MASK = 0x80`, zero flash traffic, `uio[7:4]` undriven) |

---

## 3. Decision Flow Chart

```mermaid
flowchart TD
    A["Reset / Start: dest = Engine 0, sample init_bus = UIO_IN & 0xF0 at edge 7"] --> B["Stage 1 Poll Loop: sample UIO_IN & 0xF0 every 11 cycles, R1 += 2, wrap -> LINE_CFG++"]
    B --> C{"Transition on uio[7:4]?"}
    C -- "No" --> D{"LINE_CFG == CRC_CFG timeout?"}
    D -- "No" --> B
    D -- "Yes (3.58 ms idle or 84.5 us post-burst)" --> E{"Any wire held LOW at timeout?"}
    E -- "Yes (stuck / break)" --> UNK["Commit UNKNOWN (0xC0) -> MBOX_DATA, UO_OUT, HALT"]
    E -- "No (all wires HIGH)" --> F["Set to_flag = 1 in CRC_POLY[2]"]
    C -- "Yes" --> G["Re-sample UIO_IN & 0xF0 after +4 cycles (+80 ns glitch filter)"]
    G --> H{"Transition still present?"}
    H -- "No (< 80 ns glitch)" --> B
    H -- "Yes (confirmed edge)" --> I["Store {poll_hi, poll_lo} in PM[0xEC..0xFD], active |= delta"]
    I --> J{"18 edges captured (PM_ADDR == 0xFE)?"}
    J -- "No ( tighten CRC_CFG = 3 at 8th edge )" --> B
    J -- "Yes (to_flag = 0)" --> K
    F --> K{"n_edges >= 8?"}
    K -- "No (< 8 edges: idle / stuck / short noise)" --> UNK
    K -- "Yes" --> L["Stage 2: Convert 17 pulses PM[0xED..end] to 7-bit log2 fp7 (+8/octave); track min_fp7 & or_fp7"]
    L --> M{"popcount(active) >= 2 (multi-wire)?"}
    M -- "Yes" --> N{"or_fp7 < 64 AND to_flag == 0?"}
    N -- "No (wide-gap or timed-out noise)" --> UNK
    N -- "Yes" --> O{"popcount(active) >= 3?"}
    O -- "Yes (3 or 4 wires: CS, SCLK, MOSI[, MISO])" --> SPI["Commit SPI (0x06) -> MBOX_DATA, UO_OUT, HALT"]
    O -- "No (2 wires: SCL, SDA)" --> I2C["Commit I2C (0x05) -> MBOX_DATA, UO_OUT, HALT"]
    M -- "No (single active wire)" --> P{"(or_fp7 & 0x70) == 0 (all pulses sub-us)?"}
    P -- "Yes" --> Q{"(init_bus & active) == 0 (idle-low start)?"}
    Q -- "Yes" --> WS["Commit WS2812 (0x80) -> MBOX_DATA, UO_OUT, HALT"]
    Q -- "No (idle-high Manchester / DALI)" --> UNK
    P -- "No" --> R["NRZ Harmonic & Stuffing Scan: m = (fp7 - min_fp7) >> 2 across pulses"]
    R --> S{"Any LOW m >= 10 OR HIGH m >= 12?"}
    S -- "Yes (1-Wire reset / stuck / non-harmonic noise)" --> UNK
    S -- "No (count s35 for m in 3..5; set uart_sig for LOW 6..9 or HIGH 6; set can_eof for HIGH 8..11)" --> T{"min_fp7 < 17 (> ~500 kbit/s)?"}
    T -- "Yes (above UART ceiling)" --> U{"s35 >= 4 AND to_flag == 0?"}
    U -- "Yes" --> CAN["Commit CAN (0x04) -> MBOX_DATA, UO_OUT, HALT"]
    U -- "No" --> UNK
    T -- "No (min_fp7 >= 17)" --> V{"uart_sig == 1 (>= 6T unstuffed run)?"}
    V -- "Yes" --> UART["Commit UART (0x02) -> MBOX_DATA, UO_OUT, HALT"]
    V -- "No" --> W{"min_fp7 >= 45 (< ~45 kbaud, below 50 kbit/s CAN floor)?"}
    W -- "Yes" --> UART
    W -- "No (50k..460k overlap band)" --> X{"can_eof == 1 (>= 14T EOF+IFS) AND to_flag == 0?"}
    X -- "Yes" --> CAN
    X -- "No (ambiguous short burst -> do not guess)" --> UNK
```

---

## 4. Frozen `fp7` Micro-Float Encoding & Thresholds

All thresholds were selected on `--split train` (`3,600` traces: `0 / 3,000`
known-protocol cross-confusions, `1 / 3,600` = `0.03 %` overall wrong-name rate,
95 % Wilson upper bound `0.16 % < 1.0 %`) and committed in `3d426bdd3` prior to
any `--split test` run.

- **`fp7` pulse-width normalization (`s2_nloop`)**: Each confirmed inter-edge
  interval `{poll_hi, poll_lo}` (in half-poll units of `5.5` core cycles =
  `110 ns` at `50 MHz`, initialized to `POST_EDGE_R1_INIT = 0x02` after each
  edge to offset Stage 1's constant `32`-cycle storage path) is shifted right
  until `poll_hi == 0` and `poll_lo < 16`, adding `+8` per octave shift:
  `fp7 = 8 * shifts + mantissa` (`0..127`).
- **Two-sample glitch filter**: Candidate transitions on `poll_sample` are
  re-sampled `+4` cycles later (`edge_cand`), rejecting glitches shorter than
  `4` core cycles (`80 ns` at `50 MHz`) without resetting the pulse accumulator.
- **Observation budgets**:
  - `MIN_EDGES = 8` (`(n_edges & 0xF8) != 0`), `MAX_EDGES = 18` (`PM[0xEC..0xFD]`,
    `17` inter-edge pulses, sentinel `{0xFF, 0xFF}` at `PM[0xFE]`).
  - `IDLE_TIMEOUT_WRAPS = 0x7F` (`127 * 128 * 11 = 178,816` cycles = `3.58 ms`
    at `50 MHz`); tightens after the 8th edge (`PM_ADDR == 0xF4`) to
    `BURST_TIMEOUT_WRAPS = 0x03` (`3 * 128 * 11 = 4,224` cycles = `84.5 µs` at
    `50 MHz`). Timed-out idle or ambiguous bursts always emit `"unknown"`
    (`0xC0`), never a guessed protocol.

---

## 5. Program-Memory Budget & Fastest Recognized Bit Rates

### Exact Firmware Size

| Metric | Value | Limit / Notes |
|---|---:|---|
| Program words (`WORDS`) | **`236` words** (`0x00..0xEB`) | `<= 255` words (`19` words spare below single-image `mkflash.py` CRC-16 limit; `<= 256` SRAM limit) |
| Static cycle total (`TOTAL-CYCLES`) | **`243` cycles** | `firmware/build/classify_rules.cycles.txt` (`.cyclesec poll_loop = 11` cycles) |
| Runtime scratch window | **`19` words** (`0xEC..0xFE`) | `18` edge words + `1` sentinel word; code `0x00..0xEB` and CRC slot `0xFF` (`255`) are never written |

### Fastest Bit Rate Handled on RTL (Core Cycles per Bit)

Primary limits are stated in **core clock cycles per bit** (independent of clock
frequency). Wall-clock conversions are shown under all three documented clock
references so flows never disagree silently (`CLAUDE.md`, "Two flows, one record
of truth"):

1. **Target-spec row 4 nominal target clock**: `50 MHz` (`20 ns/cycle`,
   **unconfirmed** pre-silicon in `spec/target-spec.md` / `spec/gap-to-submission.md`;
   used by the cocotb classifier benches).
2. **Tiny Tapeout LibreLane post-route OpenSTA (`gds.yaml` flow)**: closes the
   shipped 8×4 layout at `60 MHz` (`16.67 ns/cycle`) over nominal SPEF
   (`+0.5404 ns` worst setup slack at 60 MHz, `+3.8737 ns` with 4 ns I/O delays at 50 MHz,
   `librelane-corner-timing` record `20261230-182110-be9d350`).
3. **Icepi Zero Lattice ECP5 FPGA synthesis/place-and-route flow**: closes at
   `52.98 MHz` (`18.88 ns/cycle`, `fpga/icepi_zero/README.md`).

| Protocol | Fastest bit / clock period verified on RTL (core cycles) | At 50 MHz (target-spec row 4, unconfirmed) | At 52.98 MHz (Icepi Zero FPGA fmax) | At 60 MHz (LibreLane post-route OpenSTA nom SPEF) | Limiting mechanism in `classify_rules.asm` |
|---|---:|---:|---:|---:|---|
| **SPI** (3/4-wire) | **`6.25` cycles / SCLK** (`>= 4` cycles/half-phase confirm window across multi-wire burst) | **`8.0 MHz` SCLK** | **`8.48 MHz` SCLK** | **`9.60 MHz` SCLK** | Multi-wire topology (`popcount(active) >= 3` across `CS`, `SCLK`, `MOSI`[, `MISO`] surviving `+4`-cycle glitch confirm) |
| **CAN 2.0A** | **`50.0` cycles / bit** | **`1.00 Mbit/s`** | **`1.06 Mbit/s`** | **`1.20 Mbit/s`** | `11`-cycle poll + `39`-cycle edge-capture loop resolves `1T` (`50` cyc) vs `3T..5T` (`150..250` cyc) stuffed pulses (`s35 >= 4`) |
| **WS2812** | **`62.5` cycles / bit** (`T0H = 20` cyc, `T1H = 40` cyc) | **`800 kbit/s`** | **`847.7 kbit/s`** | **`960 kbit/s`** | `+4`-cycle confirm passes `>= 20`-cycle (`400 ns`) high pulses while `(or_fp7 & 0x70) == 0` and idle-low start separate WS2812 from NRZ/DALI |
| **UART 8N1** | **`108.5` cycles / bit** | **`460.8 kbaud`** | **`488.3 kbaud`** | **`553.0 kbaud`** | `min_fp7 >= 17` separates `<= 460.8 kbaud` UART (`>= 108.5` cyc/bit) from `>= 500 kbit/s` fast CAN while `uart_sig` detects `>= 6T` runs |
| **I2C** (2-wire) | **`125.0` cycles / SCL** (Fast-mode grade) | **`400 kHz` SCL** | **`423.8 kHz` SCL** | **`480 kHz` SCL** | 2-wire open-drain topology (`popcount(active) == 2` on `SCL`, `SDA` with `or_fp7 < 64` and `to_flag == 0`) |
