# S.2 Six-Track Post-PnR Silicon Assurance Audit (`8x4` Quad-Engine + Buffered-`A_DOUT` Sign-Off)

**Cumulative S.5 results.** Track 1 combines measurements on the five-SRAM layout from run `52359005000` with RTL references. The final S.6 layout is run `52719069817`. Separate S.6 RTL tests do not establish routed S.6 timing.

This report records the pre-tapeout **S.2 Six-Track Silicon Assurance Audit** executed on the `8x4`-tile (`1,724.16 µm × 710.64 µm`) quad-engine ([`spec/decision-records/0027-multi-engine-8x4-architecture.md`](../spec/decision-records/0027-multi-engine-8x4-architecture.md)) post-placement-and-route LibreLane sign-off artifacts for `tt_um_2amlogic_protocol_emulator` targeting Tiny Tapeout IHP SG13CMOS5L (`ttihp27a`). Every machine-readable measurement, SHA-256 provenance digest, and per-corner verdict is archived in [`docs/data/silicon_assurance_summary.json`](data/silicon_assurance_summary.json) and rendered into this document by [`scripts/run_silicon_assurance.py`](../scripts/run_silicon_assurance.py) (regression-tested in CI by [`scripts/test_silicon_assurance.py`](../scripts/test_silicon_assurance.py)).

- **No silicon yet.** All figures in this audit come from `1 ps`-logged 4-state (`0/1/X/Z`) IEEE-1497 SDF-annotated post-PnR gate-level simulations (both single-engine across all `52` firmware images and concurrent multi-engine across all `4` multi-engine workloads: `3` DR 0027 `50 MHz` workloads plus the DR 0029 `60 MHz` two-engine lockstep `10BASE-T` pair `eth_10bt_p.hex` / `eth_10bt_n.hex`), 3-corner transistor-level `ngspice-47` PSP103/R3/junCAP2 simulations, multi-corner OpenSTA parasitic timing analysis, OpenROAD PSM IR-drop analysis, Netgen LVS, and KLayout IHP SG13CMOS5L foundry DRC (`precheck_reports/drc_sg13cmos5l.xml`) on the `8x4` sign-off database identified in §1.

---

## Executive Scorecard

| Track | Scope | Flow & Models | Headline Verdict & Margins | Status |
|---|---|---|---|---|
| **Track 1** | 4-state (`0/1/X/Z`) 3-corner `1 ps`-logged post-PnR SDF GLS across all 16 `50 MHz` shipped protocols (`17` canonical protocol suites, all `52` `firmware/build/*.hex` images in the single-engine matrix) **plus DR 0027 (`50 MHz`) & DR 0029 (`60 MHz` `10BASE-T`) concurrent multi-engine SDF GLS** (`multi_engine_bridge`, `multi_engine_loopback`, `multi_engine_sec_pm_reload_eng3`, `multi_engine_eth_10bt`) | Icarus Verilog `13.0` (`-g2012 -gspecify -ginterconnect`, `-Tmax`/`-Ttyp`/`-Tmin`, `$realtime` `1 ps` event logger) + `isa.py` / `MultiEngineEmulator` lockstep + independent `verification/reference_models/*.py` decoders | **`51/51` canonical (`156/156` total `.hex`) + `12/12` multi-engine SDF corner runs PASS** (`+ 56/56` 4-state RTL runs = **`224/224` PASS**); **`0` `X`/`Z` errors** on driven outputs in `run_phase`; **`0` RTL/ISS lockstep mismatches**; **`0` protocol decoder violations** | **PASS** |
| **Track 2** | All 4 boot straps (`MODE=1` serial + `PM_CRC`; `MODE=0` `2'b00` UART, `2'b01` SPI flash `0x03`, `2'b10` warm start + `2'b11` fallback) & 10 swept async `rst_n` release offsets | 4-state 3-corner `1 ps`-logged post-PnR SDF GLS (`slow`, `typ`, `fast`) + `UartDecoder`, `SpiFlashModel`, & `binascii.crc_hqx` | **`27/27` boot-case corner runs PASS** (including bad-complement/bad-CRC UART `0x15` NAKs and corrupt SPI/warm-start rejections); **`30/30` async `rst_n` offset runs (`0.0 .. 19.8 ns`) PASS** with **`0` persistent `X`-lockups** | **PASS** |
| **Track 3** | Transistor-level SG13CMOS5L `3.3 V` I/O padring & external Pmod RC transient audit (issue #304) | `ngspice-47` + foundry `sg13cmos5l_io.spice` (PSP103, `rhigh`/`rppd`, `cparasitic`) across `slow`/`typ`/`fast` (`156` runs, [`spice_pad_audit.json`](data/spice_pad_audit.json)) | **I2C Fast-mode write `80/55`: `9/9` and repeated START `70/55`: `9/9` valid UM10204 RC loads PASS** (vs `6/9` failing under legacy `62/63`); **DR 0020 `0.0 mA` PMOS contention** (vs `21.69 mA` naive skew); **SPI `12.5 MHz` `18/18` PASS**; **USB-LS `30 mA` `33 Ω` `V_CRS` `9/9` PASS (`1.469 .. 1.815 V`)** | **PASS** |
| **Track 4** | Whole-die SRAM macro pin capacitance, input slew & `A_DOUT` buffering audit (issues #173, #201, #208, #261, #490; DR 0027) | OpenSTA (`OpenROAD`) on routed `.v` + `.nom.spef` across `nom_slow_1p08V_125C`, `nom_typ_1p20V_25C`, `nom_fast_1p32V_m40C` | **`145` input (`5 × 29`) + `80` `A_DOUT` (`5 × 16`) explicit buffers (`225` total across `5` SRAM macros)**; **`0` `max_cap`, `0` `max_slew`, `0` `max_fanout` violations** across all 3 corners; worst `A_DOUT` load **`45.52 .. 48.32 fF <= 64.00 fF`** (`80/80` pins at fanout `1`, `>= +15.68 fF` margin) | **PASS** |
| **Track 5** | Multi-corner `60 MHz` (`16.6667 ns`) setup & fast-corner hold endpoint classification (issues #522, #677; DR 0007) | LibreLane post-PnR OpenSTA (`0.25 ns` clock uncertainty, `0.95`/`1.05` early/late derate, `3.3333 ns` I/O delay) + live OpenSTA re-verification | **Setup WS `+0.0955 ns` slow / `+6.3334 ns` typ / `+8.3893 ns` fast** (`fmax` **`60.35 / 96.77 / 148.82 MHz`**); **Hold WS `+0.6340 ns` slow / `+0.3060 ns` typ / `+0.1153 ns` fast**; **`0` setup & `0` hold violations** across all path classes | **PASS** |
| **Track 6** | Whole-die `Metal4` PDN IR-drop, Netgen LVS & foundry KLayout SG13CMOS5L DRC sign-off (issues #60, #329, #350, #360, #365; DR 0023) | OpenROAD PSM (`nom_typ_1p20V_25C`), Netgen LVS, TritonRoute antenna/DRC, parsed `precheck_reports/drc_sg13cmos5l.xml` & `klt drc` report ([`20261228-204000-222e0d4`](../verification/records/librelane-gds-signoff-check/records/20261228-204000-222e0d4.md)) | **`12.29 mV` worst `VPWR` IR drop (`1.02%` of `1.20 V`), `9.27 mV` avg** across **`227` `Metal4` strap columns** (`27` core + `200` SRAM bridge columns / `280` bridge segments); **`0` LVS, `0` antenna, `0` KLayout SG13CMOS5L DRC violations** | **PASS** | <!-- superseded-ok: archived S.5 five-memory silicon assurance audit -->

**`firmware/build/*.hex` Track 1 coverage (`54/61` committed images):** `52` single-engine images run in the `50 MHz` per-image matrix, and `2` more (`firmware/build/eth_10bt_p.hex`, Engine 0 `TD+` on `uo_out[0]`, and `firmware/build/eth_10bt_n.hex`, Engine 1 `TD-` on `uio[0]`, [`spec/decision-records/0029-10base-t-transmit-in-firmware.md`](../spec/decision-records/0029-10base-t-transmit-in-firmware.md)) run together in lockstep at `60 MHz` (`16.666 ns`) in `multi_engine_eth_10bt`, bound by hex SHA-256 in [`docs/data/silicon_assurance_summary.json`](data/silicon_assurance_summary.json). The current images awaiting SDF coverage are excluded from the counts (`dali_gear` (#895)).

---

## 1. Physical Sign-Off Database Provenance & Methodology

All six assurance tracks bind directly to the single `8x4` quad-engine + buffered-`A_DOUT` + passive `tt_2am_owl_emblem` LibreLane physical implementation database:

| Artifact / Parameter | Value / SHA-256 Digest |
|---|---|
| **LibreLane flow & PDK** | LibreLane `3.1.0rc1`, `ihp-sg13cmos5l` @ `e73adb4045731ddec21634146d536380057f6a26` |
| **Sign-off commit & CI run** | Git commit `222e0d44c6b5d17a8951aa64640e76b183037263` (CI run `52359005000`) |
| **Die & core footprint (`8x4` tiles)** | Die `1,724.16 µm × 710.64 µm` (`1,225,260 µm²`); core `1,718.40 µm × 703.08 µm` (`1,208,170 µm²`) |
| **Cell & macro inventory** | `20,301` logic stdcells (`1,346` `sg13cmos5l_dfrbpq_1` flip-flops across `4` engines), `6` hard macros (`5 × RM_IHPSG13_1P_1024x16_c2_bm_bist` `256×16` SRAM macros + `1 × tt_2am_owl_emblem` passive `Metal2`/`Metal3` emblem), `37,495` physical filler/decap instances |
| **Routed gate-level netlist (`.v`)** | `sha256:9f4a893376fe0314e8ae120edadaa84bc1fcf20d1066c692dfaa75c680018a6f` |
| **Extracted parasitics (`.nom.spef`)** | `sha256:fbd3188af1b49efe1a3d7b52ba561b9321da4ed80a6d1961c0be57dbe9c61b34` |
| **Sign-off metrics (`stats/metrics.csv`)** | `sha256:f31d761a255919d2ebfde9e56098ff698337bb13cf11c69499f6cb494c0086bc` |
| **Sign-off layout (`.gds`)** | `sha256:8a40f06b1e844f80c4403a25d16a09ca841524ab65132c42da289f10f6c873f4` |
| **Sign-off constraints (`.sdc`)** | `sha256:e9b9f8e45449a5f7697a1fd49fdcb8b5c4f133d46780dacee61e0d853241c536` |
| **Foundry KLayout DRC report (`precheck_reports/drc_sg13cmos5l.xml`)** | `sha256:84ec0a744f9afef2bf094f6533bb5269616a5a4d41a45ebf55bb5cd7bf192218` (bound to `.gds` `sha256:8a40f06b1e844f80c4403a25d16a09ca841524ab65132c42da289f10f6c873f4`, CI run `52359005000`, `332` rule categories, `0` `<item>` violations) |
| **Committed `klt drc` report ([`20261228-204000-222e0d4`](../verification/records/librelane-gds-signoff-check/records/20261228-204000-222e0d4.md))** | `sha256:21a64203eca368bf8d4cb0f47ed587ff4797395bd56c3c65b03b122dc673827b` (`provenance.input.content_hash` bound to `.gds` `sha256:8a40f06b1e844f80c4403a25d16a09ca841524ab65132c42da289f10f6c873f4`) | <!-- superseded-ok: archived S.5 five-memory silicon assurance audit -->
| **Raw SDF (`nom_slow_1p08V_125C`)** | `sha256:0dcd21f90eacb81f920657d352e0d0a2f32791b22134f245f8cc630766cc2c87` |
| **Raw SDF (`nom_typ_1p20V_25C`)** | `sha256:9ab14b46c14ff372166f1b33660b17116b969254fbea7435dd01b605149818ed` |
| **Raw SDF (`nom_fast_1p32V_m40C`)** | `sha256:2326d714b3e7d81b770d77aefd01c9de5e325dae4ddeb3171ff0978e00c11f5f` |
| **Standard-cell Verilog (`sg13cmos5l_stdcell.v`)** | `sha256:485945f1b167daa68354548f46c95bdbff7d931516fc5b4edd47f2e2cd555735` |
| **Standard-cell UDP primitives (`sg13cmos5l_udp.v`)** | `sha256:5491a3edf7468792b5222e7abe057e0583a407c01b2086d4fd44a55b6cf88055` |

### 3-Corner OpenSTA SDF Extraction & Icarus Verilog 13.0 Normalization

Three PVT timing corners span the SG13CMOS5L `1.2 V` core domain (`stdcell` + `RM_IHPSG13_1P_1024x16_c2_bm_bist` + zero-port `tt_2am_owl_emblem` Liberty models; note the foundry SRAM fast-corner `.lib` is characterized at `-55 °C` while stdcells are at `-40 °C`):

1. **`nom_slow_1p08V_125C`**: `1.08 V`, `125 °C` (`sg13cmos5l_stdcell_slow_1p08V_125C.lib` + `RM_IHPSG13_1P_1024x16_c2_bm_bist_slow_1p08V_125C.lib`), simulated with `iverilog -Tmax`.
2. **`nom_typ_1p20V_25C`**: `1.20 V`, `25 °C` (`sg13cmos5l_stdcell_typ_1p20V_25C.lib` + `RM_IHPSG13_1P_1024x16_c2_bm_bist_typ_1p20V_25C.lib`), simulated with `iverilog -Ttyp`.
3. **`nom_fast_1p32V_m40C`**: `1.32 V`, `-40 °C` (`sg13cmos5l_stdcell_fast_1p32V_m40C.lib` + `RM_IHPSG13_1P_1024x16_c2_bm_bist_fast_1p32V_m55C.lib`), simulated with `iverilog -Tmin`.

Consistent with `flow/run-post-layout-sdf.sh`, `scripts/run_silicon_assurance.py` compiles `art/tt_2am_owl_emblem.v` alongside the PDK cell models and applies four deterministic, documented transformations when preparing the routed netlist and OpenSTA SDFs for Icarus Verilog `13.0` (`-g2012 -gspecify -ginterconnect`):

1. **Documentary SDF header completion**: fills the omitted `typ` field in `(VOLTAGE v::v)` and `(TEMPERATURE t::t)` header lines so Icarus's SDF grammar parser accepts the file.
2. **Zero-delay tie/alias & physical-only antenna-diode sink pruning**: drops all-zero `(0.000:0.000:0.000)` `INTERCONNECT` lines (`9,287 .. 9,839` per corner) and dead-end `sg13cmos5l_antennanp` diode sinks (`4` instances, whose pin capacitance is already extracted in `.nom.spef`, avoiding Icarus 13.0's one-intermodpath-per-bit-selected-port limitation).
3. **Escaped hierarchical divider normalization**: rewrites escaped dotted instance names across all four SRAM hierarchies (`\u_prog_mem.u_sram`, `\u_eng1_pm.u_sram`, `\u_eng2_pm.u_sram`, `\u_eng3_pm.u_sram`, plus their explicit input/output buffer instances — `177 .. 178` SDF-referenced instances) identically in the simulation netlist and SDF so Icarus's `INTERCONNECT` path parser does not split inside escaped identifiers.
4. **Physical-only zero-port decap pruning & behavioural SRAM macro pairing**: strips the `37,495` zero-port `sg13cmos5l_{fill,decap}_* <inst> ();` physical filler instances (preserving `tt_2am_owl_emblem u_owl_art ();`) and drops the `5` `RM_IHPSG13_1P_1024x16_c2_bm_bist` `CELL` blocks because the foundry Verilog wrapper (`rtl/vendor/RM_IHPSG13_1P_1024x16_c2_bm_bist.v` under `` `define FUNCTIONAL ``) has no `specify` block for bit-blasted `IOPATH` binding. All `225` surrounding `sg13cmos5l_buf_4` / `sg13cmos5l_buf_8` SRAM input-driver and `A_DOUT` output-isolation cells and their routed `INTERCONNECT` delays remain 100% SDF-annotated in GLS, while Tracks 4 and 5 evaluate the full Liberty-characterized `RM_IHPSG13_1P_1024x16_c2_bm_bist_*.lib` setup, hold, clock-to-out, pin capacitance, and input slew arcs across all four macros in OpenSTA.

---

## 2. Track 1 — 4-State (`0/1/X/Z`) 3-Corner `1 ps`-Logged Post-PnR SDF Gate-Level Simulation Across All Single-Engine Protocols & DR 0027 / DR 0029 Multi-Engine Workloads

Every protocol supported by `tt_um_2amlogic_protocol_emulator` is implemented as firmware executing on the deterministic 16-opcode `protocol_core` ([`spec/decision-records/0001-isa.md`](../spec/decision-records/0001-isa.md)), instantiated four times (`u_core` + `u_eng1_core`..`u_eng3_core`) with four independent `256×16` SRAM banks (`1,024` instruction words total) under DR 0027 ([`spec/decision-records/0027-multi-engine-8x4-architecture.md`](../spec/decision-records/0027-multi-engine-8x4-architecture.md)). All three Verilog event loggers (single-image, boot, and multi-engine) record output transitions at `1 ps` resolution using `$realtime` under `$timeformat(-12, 0, "", 0)`.

Each Track 1 SDF measurement records its corner and Icarus delay selection (`-Tmax` for slow, `-Ttyp` for typical, `-Tmin` for fast). A partial refresh checks both fields against the expected configuration before reusing a result.

Track 1 loads one 256-word program into one engine. These images use the program pages or the shared buffer (DR 0037), so it does not run them. Their own benches run on the same routed netlist, without cell delays: `classifier_decide` ([`lockstep-gate-level`](../verification/records/lockstep-gate-level/records/)), `classifier_listen` ([`lockstep-gate-level`](../verification/records/lockstep-gate-level/records/)), `classifier_measure` ([`lockstep-gate-level`](../verification/records/lockstep-gate-level/records/)), `classifier_replay` ([`lockstep-gate-level`](../verification/records/lockstep-gate-level/records/)), `edge_capture` ([`lockstep-gate-level`](../verification/records/lockstep-gate-level/records/)), `swd_target` ([`firmware-swd-target-gate-level`](../verification/records/firmware-swd-target-gate-level/records/)).

Track 1 executes:
- **Single-Engine Audited Matrix (`208` 4-state runs)**: loads **every audited single-engine firmware image** in `firmware/build/*.hex` (`52` `.hex` images spanning all `16` `50 MHz` shipped protocols / all `17` canonical protocol suites including `usb_ls_tx` and `ws2812_rx`, plus `classify_learned`, `classify_rules`, `demo_roundtrip` exercising all 16 frozen ISA opcodes, `host_supervisor`, `i2c_target`, `midi_rx` with MIDI 1.0 running status, `midi_tx` at `31,250` baud, `supervisor` Engine 0 SPI-flash runtime engine loader, and all multi-rate/mode/clock-stretching variants) serially via `MODE = 1` at `+4.0 ns` after `posedge clk`, verifies `PM_CRC[15:8]` and `PM_CRC[7:0]` on `uo_out`, and runs the complete transaction across **4-state RTL** and **all 3 post-PnR SDF corners** (`52 × 3 = 156` post-PnR SDF runs + `52` RTL runs).
- **DR 0027 & DR 0029 Quad-Engine Concurrent Matrix (`16` 4-state runs)**: loads multiple SRAM banks via `MODE = 1` `ui_in[3:2]` bank select, verifies each bank's combinational `PM_CRC` via `load_crc_bank`, and runs `4` concurrent multi-engine workloads: `3` DR 0027 `50 MHz` (`20.0 ns`) workloads (`multi_engine_bridge`, `multi_engine_loopback`, and `multi_engine_sec_pm_reload_eng3`, exercising supervisor registers `0x1A..0x1F`, disjoint `PIN_UO_MASK`/`PIN_UIO_MASK` crossbar routing, 1-cycle `MBOX_DATA`/`MBOX_STATUS` mailboxes, and runtime Engine 3 SRAM boot/reload) plus one DR 0029 `60 MHz` (`16.666 ns`, `12.666 ns` SDC output strobe) two-engine lockstep `10BASE-T` transmit workload (`multi_engine_eth_10bt`), across **4-state RTL** and **all 3 post-PnR SDF corners** (`4 × 3 = 12` post-PnR SDF runs + `4` RTL runs).

Every simulation enforces four independent checks simultaneously:

1. **Zero `X`/`Z` propagation (`0` errors across all `168` SDF runs)**: at every clock cycle's SDC output sample point (`T - 4.0 ns`: `16.0 ns` at `50 MHz`, `12.666 ns` at `60 MHz`), all 8 bits of `uo_out`, all 8 bits of `uio_oe`, and every actively driven bidirectional pin (`uio_out[i]` where `uio_oe[i] == 1'b1`) resolve cleanly to `0` or `1`.
2. **100% cycle-exact RTL & Python ISS lockstep (`0` mismatches)**: the sampled `(uo_out, uio_out, uio_oe)` triple on every run-phase clock cycle matches the 4-state RTL simulation (and `verification/reference_models/isa.py` for all `52` single-engine images, plus `MultiEngineEmulator` for all `4` multi-engine workloads) bit-for-bit across all 3 PVT corners.
3. **Sub-nanosecond (`1 ps`) physical `clk -> out` delay & SDC setup margin**: every output transition timestamp relative to `posedge clk` satisfies `fast (<= 2.845 ns) <= typ (<= 4.320 ns) <= slow (<= 6.881 ns)` and settles `>= 9.119 ns` ahead of the `16.0 ns` `50 MHz` SDC output strobe (`>= 5.785 ns` ahead of the `60 MHz` `12.666 ns` strobe) even at `nom_slow_1p08V_125C`.
4. **Independent protocol reference-model conformance (`0` violations)**: `1 ps`-resolved pin waveforms reconstructed from the SDF gate-level trace are decoded by `verification/reference_models/*.py` (with `1 ps` continuous-time DR 0020 high-drive audits on every open-drain pin and `1 ps` one-hot strobe checks on `ws2812_rx`).

### Canonical 17-Suite Protocol Matrix (Post-PnR 3-Corner `1 ps` SDF GLS)

| Protocol Suite | Primary Image (& Verified Variants) | Run Cycles | Reference Decoder / Oracle | Max `clk -> out` (`slow` / `typ` / `fast`) | `X`/`Z` Errors | RTL / ISS Lockstep | All 3 Corners |
|---|---|---:|---|---|---:|---|---|
| **`uart_tx`** | `uart_tx` (`uart_sender`, `uart_tx_115200`, `uart_tx_9600`) | `1,709` (`.. 125,030`) | `uart.UartDecoder`: 8N1 `0x5A`, `0xA5` at `50`/`434`/`5,208` cyc/bit (`0.00%` bit drift) | `6.881 / 4.320 / 2.845 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`uart_rx`** | `uart_rx` (`uart_peer`, `uart_rx_115200`, `uart_rx_9600`) | `1,400` (`.. 145,824`) | 8N1 RX stimulus on `ui_in[1]` -> published `0x5A`, `0xA5` on `uo_out` | `6.881 / 4.320 / 2.845 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`spi_controller`** | `spi_mode0` (`spi_device_mode0`, `spi_device_mode1`, `spi_device_mode2`, `spi_device_mode3`, `spi_mode0_burst3`, `spi_mode1`, `spi_mode2`, `spi_mode3`) | `222` (`156 .. 1,350`) | `spi.check_burst` + `grade_mosi_timing` + `DeviceConversation` (`f_clk/4 = 12.5 MHz` controller ceiling, `34` cyc/bit bus-row device modes 0..3, MOSI setup/hold, MISO tri-state) | `6.881 / 4.320 / 2.845 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`i2c_controller`** | `i2c_fast_sr` (`i2c_fast`, `i2c_fast_sr_poll`, `i2c_std`, `i2c_std_sr`, `i2c_std_sr_poll`) | `5,409` (`3,185 .. 20,426`) | `i2c.check_transfer` (UM10204 `400 kHz` & `100 kHz`, repeated-START read `0xB4`, clock stretching, `0` `1 ps` DR 0020 high drives) | `6.881 / 4.320 / 2.845 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`ws2812`** | `ws2812` (`ws2812_rx`) | `33,546` (`10,086 .. 33,546`) | `ws2812.Ws2812Decoder` (8-pixel GRB stream + `> 50 µs` latch) & `ws2812_rx` (`1 ps` one-hot `uio[7:5]` GRB strobes) | `6.873 / 4.312 / 2.837 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`dmx512`** | `dmx512_tx` (`dmx512_rx`) | `1,141,333` (`43,600 .. 1,141,333`) | `dmx512.Dmx512Receiver`: complete 513-slot `250 kbaud` universe (`92.18 µs` BREAK, MAB, `0x00` start code) | `6.873 / 4.312 / 2.837 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`i2s_tx`** | `i2s_tx` (`i2s_rx`) | `18,000` (`4,256 .. 18,000`) | `i2s.I2sReceiver`: `34` 16-bit stereo PCM words at `16` cyc/BCLK (`3.125 MHz`) | `6.881 / 4.320 / 2.845 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`nec_ir`** | `nec_ir` | `3,652,000` | `nec_ir.NecIrDecoder`: `38 kHz` carrier-modulated 32-bit frame (`addr=0xA5`, `cmd=0x3C`, latched) | `6.873 / 4.312 / 2.837 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`nec_ir_rx`** | `nec_ir_rx` | `3,558,125` | Demodulated 32-bit NEC IR envelope on `ui_in[4]` -> published `addr=0x42`, `cmd=0xA5` on `uo_out` | `6.881 / 4.320 / 2.845 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`ps2_host`** | `ps2_device` (`ps2_host`) | `165,000` (`.. 205,000`) | `ps2.check`: device-to-host BAT `0xAA` + `> 100 µs` host clock-inhibit + host-to-device `0x55` + ACK & echo `0x55` | `6.881 / 4.320 / 2.845 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`dali_tx`** | `dali_master` | `2,680,026` | `dali.decode_forward`: Manchester forward `0x0054` & QUERY `0x01A0` + backward gear reply `0xA5` on `uo_out` | `6.873 / 4.312 / 2.837 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`swd_host`** | `swd_probe` | `2,637` | `swd.SwdTarget`: 5 ARM ADIv5 MEM-AP transactions (`356` SWCLK rises, `ACK=[1,0,0]`, `RDBUFF=0xCAFEF00D`) | `6.881 / 4.320 / 2.845 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`modbus_rtu`** | `modbus_rtu` (`modbus_client`) | `111,192` (`.. 336,016`) | `modbus_rtu.decode_frame` + `check_de_window`: 8N2 function `0x03` request -> 9-byte CRC-16 response `110304deadbeef7017` | `6.881 / 4.320 / 2.845 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`can_2a`** | `can_2a` (`can_peer`, `can_sender`) | `61,164` (`.. 152,055`) | `can_2a.CanReceiver`: bit-stuffed `125 kbps` TX frame (`ID=0x5A5`, `111f22`, CRC-15 OK) + transceiver ACK & RX `ID=0x123` (`uo_out=0xC1`) | `6.873 / 4.312 / 2.837 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`onewire`** | `onewire_master` (`onewire_device`) | `725,380` (`.. 1,065,450`) | `onewire.Ds18b20`: reset/presence + Read ROM (`0x33`) + Convert T (`0x44` + 3 busy slots) + Read Scratchpad (`0xBE`) + Dallas CRC-8 `STATUS_OK` (`0x01`) | `6.881 / 4.320 / 2.845 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`usb_ls_tx`** | `usb_ls_tx` | `4,912` | `usb_ls.UsbLsReceiver`: Low-Speed USB 1.1 `1.515 Mbit/s` `SETUP(addr=0x3F, endp=0, crc5=0x0E)` + 8-byte `DATA0` (`crc16=0xFBF4`) with NRZI, bit-stuffing & EOP | `6.826 / 4.285 / 2.820 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`jtag_controller`** | `jtag_probe` | `679` | `jtag.JtagTap`: IEEE 1149.1 `Test-Logic-Reset`, 32-bit `IDCODE` `0x4BA00477` read, 16-bit `BYPASS` IR load & 1-bit delayed `0x4B` `BYPASS` DR scan (`77` `TCK` rises) | `6.881 / 4.320 / 2.845 ns` | `0` | `0` mismatches | **3/3 PASS** |

*(Additional committed images verified across all 3 SDF corners in `docs/data/silicon_assurance_summary.json`: `classify_learned`, `classify_rules`, `demo_roundtrip` exercising all 16 frozen ISA opcodes, `host_supervisor`, `i2c_target`, `midi_rx` with MIDI 1.0 running status, `midi_tx` at `31,250` baud, `supervisor` Engine 0 SPI-flash runtime engine loader.)*

### DR 0027 & DR 0029 Concurrent Multi-Engine Matrix (Post-PnR 3-Corner `1 ps` SDF GLS)

| Multi-Engine Workload | Engines & Banked `PM_CRC`s | Run Cycles | Reference Decoder & Cross-Engine Conformance | Max `clk -> out` (`slow` / `typ` / `fast`) | `X`/`Z` Errors | RTL / ISS Lockstep | All 3 Corners |
|---|---|---:|---|---|---:|---|---|
| **`multi_engine_bridge`** *(DR 0027, `50 MHz`)* | Engines `0, 1, 2` (`0x156A`, `0xC105`, `0xFBEB`) | `14,302` | `spi.check_burst` + `ws2812.Ws2812Decoder`: concurrent `500 kbaud` UART RX (`ui_in[1]`) -> 1-cycle `0->1->2` `MBOX` -> `1.5625 MHz` SPI Mode-0 TX (`6` bytes `A5 3C 81 5A F0 0F`) -> `800 kHz` WS2812B TX (`2` GRB pixels); **`0.000 ns` cycle-grid cross-engine jitter**, `0.0 ps` SDF SCLK period spread across **`427` 3-way simultaneous active cycles** | `6.881 / 4.320 / 2.845 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`multi_engine_loopback`** *(DR 0027, `50 MHz`)* | Engines `0, 1` (`0xB271`, `0xB380`) | `2,600` | `uart.UartDecoder` + `1 ps` DR 0020 pad audit: concurrent Controller (Engine 0 push-pull `1.25 Mbaud` UART on `uio[0]` + DR 0020 open-drain pulses on `uio[1]`) + Target (Engine 1 `uio_in[1:0]` RX + `1->0` `MBOX_DATA` echo); `4` frames (`A5 3C 96 0F`), `0x00..0x44` verification progression, **`0` `1 ps` DR 0020 high-drive glitches** | `6.727 / 4.227 / 2.771 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`multi_engine_sec_pm_reload_eng3`** *(DR 0027, `50 MHz`)* | Engines `0, 3` (`0xC3C8` + runtime `SEC_PM_LO` `0x1F`) | `600` | Supervisor Engine 0 writes Engine 3's `256×16` SRAM at runtime via `PM_ADDR`/`PM_DATA_HI`/`SEC_PM_LO` (`0x1F`), unmasks `uo_out[6]`, exchanges `0<->3` `MBOX` (`0x55`), halts Engine 3, overwrites SRAM with Program B, restarts Engine 3, and verifies `0<->3` `MBOX` reply (`0x33`) | `6.873 / 4.312 / 2.837 ns` | `0` | `0` mismatches | **3/3 PASS** |
| **`multi_engine_eth_10bt`** *(DR 0029, `60 MHz`)* | Engines `0, 1` (`eth_10bt_p.hex` `0x0D81`, `eth_10bt_n.hex` `0x3DE6`) | `3,600` | `ethernet_10bt.decode` + `udp_payload` (`MultiEngineEmulator` ISS lockstep): 2-engine lockstep `10BASE-T` TX (`TD+` on `uo_out[0]`, `TD-` on `uio[0]`); decoded `64`-octet Ethernet/IPv4/UDP frame (`HELLO JANE STREET!` on UDP port `4660`, CRC-32 FCS & `>= 250 ns` `TP_IDL`, `927` differential pair changes ending at cycle `3,526`, `0` violations). The largest measured TD pin edge error across the three SDF corners was `2,534 ps` from the 50 ns half-bit grid (receiver tolerance `5,000 ps`). | `6.881 / 4.320 / 2.845 ns` | `0` | `0` mismatches | **3/3 PASS** |

Each multi-engine workload records the standard-cell and UDP Verilog SHA-256 digests and the `1 ps` logger resolution that produced its timing measurements. A partial refresh requires these bindings to match for every retained multi-engine workload.

**Physical Edge-0 `PM_CRC -> run_phase` Mux Settling Observation:** During `MODE = 1` serial loading, `uo_out[7:0]` combinationally outputs the active bank's `PM_CRC` ([`spec/decision-records/0013-program-loading.md`](../spec/decision-records/0013-program-loading.md), DR 0027 `load_crc_bank`). On the `posedge clk` where `MODE` drops low (`edge 0`), `run_phase` transitions `0 -> 1` and switches the `uo_out` mux to the `uo_mask_*` crossbar (`8'h00` at reset) within `<= 2.845 ns` (`fast`), `<= 4.320 ns` (`typ`), or `<= 6.881 ns` (`slow`) of physical `clk -> Q -> uo_out` propagation, settling `>= 9.119 ns` before cycle 0's `16.0 ns` SDC output strobe. The bench holds the clock low while it reads `PM_CRC` and then sets the next input values a full period less the SDC's `4.0 ns` input delay before the next rising edge.

---

## 3. Track 2 — All 4 Boot Straps & Swept Async `rst_n` Release Offsets (3-Corner `1 ps` SDF GLS)

Track 2 exercises every program-loading and Engine 0 boot-ROM path defined in DR 0013 (`rtl/protocol_boot_rom.v` / `firmware/asm/boot/boot_rom.asm`), including fault-injected negative controls, across all three post-PnR SDF corners on the 4-engine routed netlist:

| Boot Path / Strap (`ui_in[7:5]`) | Test Case & Negative Control | `slow` (`1.08 V, 125 °C`) | `typ` (`1.20 V, 25 °C`) | `fast` (`1.32 V, -40 °C`) | `X`/`Z` Errors |
|---|---|---|---|---|---:|
| **`MODE = 1`** (`1xx`) | Serial shift of 27-word `demo_roundtrip.hex` + combinational `PM_CRC` hi/lo readout (`0x068A`) + `run_phase` banner execution (`0xA5 .. 0xA0`) | **PASS** (`CRC=0x068A`) | **PASS** (`CRC=0x068A`) | **PASS** (`CRC=0x068A`) | `0` |
| **`MODE = 0, strap = 2'b00`** (`000`) | UART loader (`434` cyc/bit) bad count complement (`0xA5 0x05 0x05`) -> immediate `0x15 0x00 0x00` NAK; payload never runs | **PASS** (`150000`) | **PASS** (`150000`) | **PASS** (`150000`) | `0` |
| **`MODE = 0, strap = 2'b00`** (`000`) | UART loader corrupted payload CRC -> `0x15 0x06 0x8A` NAK (`UartDecoder` stop-bit & baud check); payload never runs | **PASS** (`15068a`) | **PASS** (`15068a`) | **PASS** (`15068a`) | `0` |
| **`MODE = 0, strap = 2'b00`** (`000`) | UART loader valid frame -> `0x06 0x06 0x8A` ACK + `WCTL RUN` handoff + full payload execution | **PASS** (`06068a` + RUN) | **PASS** (`06068a` + RUN) | **PASS** (`06068a` + RUN) | `0` |
| **`MODE = 0, strap = 2'b01`** (`001`) | SPI-flash boot (`0x03` READ of 512 bytes from `0x000000`) with 1-bit payload corruption -> releases `uio_oe = 0x00` and `HALT`s without executing payload | **PASS** (`HALT`, `oe=0x00`) | **PASS** (`HALT`, `oe=0x00`) | **PASS** (`HALT`, `oe=0x00`) | `0` |
| **`MODE = 0, strap = 2'b01`** (`001`) | SPI-flash boot valid signed 512-byte image -> `SpiFlashModel` confirms 1 transaction (`0x03`, `0x000000`, `512` B, `0` SPI Mode-0 violations, PSRAM `/CS` `uio[6:7]` undriven) + `WCTL RUN` | **PASS** (`0` SPI violations + RUN) | **PASS** (`0` SPI violations + RUN) | **PASS** (`0` SPI violations + RUN) | `0` |
| **`MODE = 0, strap = 2'b10`** (`010`) | Warm-start on preloaded 256-word SRAM with 1-bit corruption -> refuses `RUN`, falls through per DR 0013 to UART loader idle (`uo_out = 0x01`, `uio_oe = 0x00`) | **PASS** (refused, UART idle) | **PASS** (refused, UART idle) | **PASS** (refused, UART idle) | `0` |
| **`MODE = 0, strap = 2'b10`** (`010`) | Warm-start on valid signed 256-word SRAM -> 256-word `PM_CRC` residue `0x0000` + nonzero signature check + `WCTL RUN` | **PASS** (`RUN` @ `2,329`) | **PASS** (`RUN` @ `2,329`) | **PASS** (`RUN` @ `2,328`) | `0` |
| **`MODE = 0, strap = 2'b11`** (`011`) | Reserved strap `2'b11` fallback -> cleanly enters UART loader idle (`uo_out = 0x01`, `uio_oe = 0x00`) with `0` `X` states | **PASS** (`uo=0x01, oe=0x00`) | **PASS** (`uo=0x01, oe=0x00`) | **PASS** (`uo=0x01, oe=0x00`) | `0` |

### Swept Asynchronous `rst_n` Deassertion Offsets (`10` Offsets × `3` Corners = `30/30` PASS)

With a valid signed 256-word warm-start image resident in `u_prog_mem.u_sram` (`RM_IHPSG13_1P_1024x16_c2_bm_bist`), `rst_n` was released asynchronously at **10 sub-cycle offsets** across the `20.0 ns` (`50 MHz`) clock period (`0.0, 2.5, 5.0, 7.5, 10.0, 12.5, 15.0, 17.5, 19.0, 19.8 ns` after `posedge clk`):

| `rst_n` Offset After `posedge clk` | `nom_slow_1p08V_125C` First Banner Cycle (`X` Errors) | `nom_typ_1p20V_25C` First Banner Cycle (`X` Errors) | `nom_fast_1p32V_m40C` First Banner Cycle (`X` Errors) | `0xA5 -> 0x5A -> 0xA0` Sequence |
|---:|---:|---:|---:|---|
| `0.0 ns` | `2,329` (`0` `X`) | `2,329` (`0` `X`) | `2,328` (`0` `X`) | complete |
| `2.5 ns` | `2,329` (`0` `X`) | `2,329` (`0` `X`) | `2,329` (`0` `X`) | complete |
| `5.0 ns` | `2,329` (`0` `X`) | `2,329` (`0` `X`) | `2,329` (`0` `X`) | complete |
| `7.5 ns` | `2,329` (`0` `X`) | `2,329` (`0` `X`) | `2,329` (`0` `X`) | complete |
| `10.0 ns` | `2,329` (`0` `X`) | `2,329` (`0` `X`) | `2,329` (`0` `X`) | complete |
| `12.5 ns` | `2,329` (`0` `X`) | `2,329` (`0` `X`) | `2,329` (`0` `X`) | complete |
| `15.0 ns` | `2,329` (`0` `X`) | `2,329` (`0` `X`) | `2,329` (`0` `X`) | complete |
| `17.5 ns` | `2,329` (`0` `X`) | `2,329` (`0` `X`) | `2,329` (`0` `X`) | complete |
| `19.0 ns` | `2,329` (`0` `X`) | `2,329` (`0` `X`) | `2,329` (`0` `X`) | complete |
| `19.8 ns` | `2,329` (`0` `X`) | `2,329` (`0` `X`) | `2,329` (`0` `X`) | complete |

**Physical Interpretation:** `rst_n` reaches the asynchronous reset pins of the `1,346` flip-flops through a buffered tree. A release close to a clock edge can fall on either side of it, so the program starts one cycle earlier or later; the table shows which cycle each corner took. In every run all registers left reset together, with no persistent `X` state. *(Icarus Verilog models recovery and removal as nominal limits, not as metastability; a host that needs an exact cycle count should release `rst_n` synchronously to `clk`.)*

---

## 4. Track 3 — Transistor-Level `ngspice-47` PSP103 SG13CMOS5L I/O Pad & External Pmod RC Audit

Digital gate-level simulation stops at the core macro pins (`uo_out`, `uio_out`, `uio_oe`, `ui_in`, `uio_in`). Track 3 (issue #304, [`docs/data/spice_pad_audit.json`](data/spice_pad_audit.json), `sha256:8d6948b6fbe1e1ed7d8a22d780221c53e8f4e26bda23ec23b9daafebfc735f8c`) simulates the exact Tiny Tapeout `ttihp27a` (`TinyTapeout/tinytapeout-ihp-27a` / `tt_ihp_wrapper.v`) `3.3 V` I/O pad cells (`sg13cmos5l_IOPadInOut30mA` on `uio[7:0]`, `sg13cmos5l_IOPadOut30mA` on `uo_out[7:0]`, `sg13cmos5l_IOPadIn` on `ui_in[7:0]`/`clk`/`rst_n`, plus comparative `4 mA`/`16 mA` cells) in **`ngspice-47`** using IHP's transistor-level `sg13cmos5l_io.spice` netlist (`PSP103` `sg13g2_hv_pmos`/`nmos`, `rhigh`/`rppd`, `cparasitic` diodes) across `156` 3-corner (`slow`: `1.08 V / 3.00 V / 125 °C / mos_ss / res_high`; `typ`: `1.20 V / 3.30 V / 25 °C / mos_tt / res_typ`; `fast`: `1.32 V / 3.60 V / -40 °C / mos_ff / res_low`) transient runs:

### Key Analog & Protocol Pad Findings

1. **UM10204 Fast-Mode I2C Firmware Budgets Confirmed: `80/55` Write, `70/55` Repeated START:**
   - Across the `15` `(R_pu ∈ {1.5 kΩ, 2.2 kΩ, 4.7 kΩ}) × (C_bus ∈ {15, 50, 100, 200, 400 pF})` combinations, exactly **`9` RC loads** satisfy UM10204's physical Fast-Mode bus rise-time requirement `t_r(30% -> 70%) <= 300 ns` (`1.5 kΩ` up to `200 pF`, `2.2 kΩ` up to `100 pF`, `4.7 kΩ` up to `50 pF`).
   - Because active 30 mA NMOS pull-down discharges the bus in `2.24 .. 4.70 ns` while passive pull-up `R_pu * C_bus` delays `V_IL -> V_IH` threshold crossing by `60 .. 310 ns`, a naive symmetric `62/63` (`1,240 ns / 1,260 ns`) cycle split **violates UM10204 `t_LOW >= 1,300 ns` on `6/9` valid Fast-Mode RC loads**.
   - The shipped controller write (`i2c_fast`) runs **`80/55` (`1,600 ns / 1,100 ns`, about `370 kHz`)** and **passes `9/9` valid UM10204 Fast-Mode RC loads across all 3 PVT corners**, with at least `1,605 ns` low and `746.6 ns` high. An `80/45` write passes only `8/9`: at `1.5 kΩ × 200 pF` its high falls below `600 ns`.
   - The shipped repeated-START image (`i2c_fast_sr`) runs **`70/55` (`1,400 ns / 1,100 ns`)** and **passes `9/9`** of the same loads for `t_LOW` and `t_HIGH` (`V_OL <= 0.123 V << 0.4 V`). Standard-Mode I2C (`100 kHz`, `258/242`) passes **`12/12` (`100%`)** valid UM10204 `t_r <= 1,000 ns` RC loads (`12/15` swept pairs) and 1-Wire (`15.4 kbps`) passes **`15/15` (`100%`)** loads up to `4.7 kΩ × 400 pF`.
2. **DR 0020 Open-Drain Glitch Elimination (`0.0 mA` HV PMOS Contention):**
   - Holding `uio_out = 0` (`c2p = 0`) permanently during open-drain toggling ([`spec/decision-records/0020-open-drain-pad-data-tied-low.md`](../spec/decision-records/0020-open-drain-pad-data-tied-low.md)) keeps the 3.3 V HV PMOS gate of `sg13cmos5l_IOPadInOut30mA` completely cut off across all 3 corners (`0` PMOS turn-on events, `0.0 mA` contention current; `<= 0.19 mA` purely capacitive charging, `<= 0.27 mV` pad bounce).
   - By contrast, an unpatched naive mux toggling `{uio_out, uio_oe}` simultaneously with `1,200 ps` of `tt-multiplexer` routing skew (`c2p` rising `1.2 ns` ahead of `c2p_en` release) produces a **`21.69 mA` HV PMOS `iovdd` current spike** and a **`2061.8 mV` voltage glitch** on the open-drain bus at `fast` (`3.60 V, -40 °C`).
3. **High-Speed Push-Pull (`SPI 12.5 MHz`, `WS2812B 800 kbps`, `UART/CAN 1 Mbps`) & Low-Speed USB 1.1 TX:**
   - **`18/18` (`100%`)** `30 mA` SPI `12.5 MHz` (`f_clk/4`, `40 ns` half-period) runs across `15 .. 50 pF` and 3 corners pass with **`>= 39.38 ns` clean half-period eye opening** and **`<= 7.94 ns` combined TX+RX pad round-trip delay** (vs `16.0 ns` SDC/MISO budget, leaving `> 10.7 ns` board/mux headroom). `WS2812B 800 kbps` (`T0H` skew `<= 0.90 ns` vs `±150 ns` budget) and `UART 1 Mbaud` / `CAN 2.0A 1 Mbps` (`<= 0.089%` UI distortion) pass `100%`.
   - **`9/9` (`100%`)** Low-Speed USB 1.1 (`1.515 Mbit/s`, `660 ns` UI) differential `D+`/`D-` (`uo_out[0]`/`uo_out[1]` via `ttihp27a` `sg13cmos5l_IOPadInOut30mA` + external `33 Ω` series termination into `50 / 200 / 350 pF`) runs place the differential crossover voltage `V_CRS` at **`1.4686 .. 1.8147 V`**, squarely inside USB 1.1 §7.1.4's **`[1.30 V, 2.00 V]`** window across all 3 corners (`6.21 .. 81.21 ns` edge time).

---

## 5. Track 4 — Whole-Die SRAM Macro Pin Capacitance, Input Slew & `A_DOUT` Buffering Audit

In earlier unbuffered trials, long post-route nets on `RM_IHPSG13_1P_1024x16_c2_bm_bist` outputs (`A_DOUT[15:0]`, whose foundry Liberty table enforces `max_capacitance = 0.064 pF = 64.0 fF`) and unbuffered or `sg13cmos5l_buf_1`-resized macro inputs (`max_transition = 0.5952 ns` at slow / `0.476 ns` at typ / `0.380 ns` at fast) risked electrical DRC violations (issues #173, #201, #208, #261, #490). In the `8x4` quad-engine RTL (`rtl/protocol_program_memory.v`) and `src/config.json` (`RSZ_DONT_USE_CELLS` excluding `sg13cmos5l_buf_1`), all `5` `RM_IHPSG13_1P_1024x16_c2_bm_bist` instances are isolated on every active signal pin by **`225` dedicated explicit buffers (`45` per macro)**:

- **`145` explicit input drivers (`5 × 29`; `101 × sg13cmos5l_buf_4` + `42 × sg13cmos5l_buf_8` + `2 × sg13cmos5l_buf_16`)**: per macro, `u_ren_drv` (`A_REN`), `u_men_drv` (`A_MEN`), `u_wen_drv` (`A_WEN`), `u_addr_drv_0..9` (`A_ADDR[9:0]`), and `u_din_drv_0..15` (`A_DIN[15:0]`).
- **`80` explicit `A_DOUT` output isolation buffers (`5 × 16`)**: per macro, `u_dout_buf_0..15` (`54 × sg13cmos5l_buf_4` + `22 × sg13cmos5l_buf_8` + `4 × sg13cmos5l_buf_16`), isolating **all `80` `<pfx>.mem_dout[15:0]` nets at fanout = `1`** from downstream instruction-decode and `PM_CRC` logic.

### 3-Corner OpenSTA Electrical DRC Summary (`0` Violations Across Whole Die & All 5 SRAM Macros)

| Corner | `max_cap` Violations | `max_slew` Violations | `max_fanout` Violations | Tightest Whole-Die `max_cap` Pin (Cap / Limit / Slack) | Tightest Whole-Die `max_slew` Pin (Slew / Limit / Slack) | Worst `A_DOUT` SPEF Net Cap Across All `80` Pins |
|---|---:|---:|---:|---|---|---|
| **`nom_slow_1p08V_125C`** | **`0`** | **`0`** | **`0`** | `u_prog_mem.u_sram/A_DOUT[2]`: `45.52 fF / 64.00 fF` (**`+18.48 fF` MET**) | `u_ext.u_sram/A_DIN[1]`: `0.1647 ns / 0.5952 ns` (**`+0.4305 ns` MET**) | `45.52 fF` (`28.25 fF` wire + `17.28 fF` `buf_8/A`, fanout `1`) |
| **`nom_typ_1p20V_25C`** | **`0`** | **`0`** | **`0`** | `u_prog_mem.u_sram/A_DOUT[2]`: `46.76 fF / 64.00 fF` (**`+17.24 fF` MET**) | `u_ext.u_sram/A_DIN[1]`: `0.1040 ns / 0.4760 ns` (**`+0.3720 ns` MET**) | `46.76 fF` (`28.25 fF` wire + `18.51 fF` `buf_8/A`, fanout `1`) |
| **`nom_fast_1p32V_m40C`** | **`0`** | **`0`** | **`0`** | `u_prog_mem.u_sram/A_DOUT[2]`: `48.32 fF / 64.00 fF` (**`+15.68 fF` MET**) | `u_ext.u_sram/A_DIN[1]`: `0.0686 ns / 0.3800 ns` (**`+0.3114 ns` MET**) | `48.32 fF` (`28.25 fF` wire + `20.07 fF` `buf_8/A`, fanout `1`) |

Across all `80` `A_DOUT` pins (`5` macros × `16` bits), total extracted SPEF wire + receiver pin capacitance spans **`3.41 fF` to `48.32 fF`** — per-macro fast-corner maxima: `48.32 fF` (`u_prog_mem`), `44.26 fF` (`u_eng1_pm`), `38.12 fF` (`u_eng2_pm`), `24.85 fF` (`u_eng3_pm`), `7.21 fF` (`u_ext`) — maintaining **`>= +15.68 fF` (`>= 24.5%`)** headroom below the `64.00 fF` Liberty ceiling on every macro pin at every corner.

---

## 6. Track 5 — Multi-Corner 60 MHz Setup & Fast-Corner Hold Endpoint Classification

Track 5 audits multi-corner static timing closure at the target **`60 MHz` (`16.6667 ns`)** clock under the full LibreLane post-PnR SDC (`0.25 ns` clock uncertainty, `0.15 ns` input clock transition, `0.95` early / `1.05` late OCV timing derate, `3.3333 ns` input and output boundary delays, `6.0 fF` output pin load, `sg13cmos5l_buf_4` input driver) and cross-checks sign-off `metrics.csv` against a live OpenSTA re-evaluation of `.v` + `.nom.spef` (matching to `<= 1 fs` across all 3 corners):

### 3-Corner Post-PnR Timing Closure Summary

| Corner | Overall Setup WS | Reg-to-Reg Setup WS | Achieved `fmax` | Overall Hold WS | Reg-to-Reg Hold WS | Worst Clock Skew (Setup / Hold) | Setup / Hold Violations |
|---|---:|---:|---:|---:|---:|---:|---:|
| **`nom_slow_1p08V_125C`** | **`+0.0955 ns`** | **`+0.0955 ns`** | **`60.35 MHz`** | **`+0.6340 ns`** | **`+0.6340 ns`** | `1.0533 / -1.0610 ns` | **`0 / 0`** |
| **`nom_typ_1p20V_25C`** | **`+6.3334 ns`** | **`+6.3334 ns`** | **`96.77 MHz`** | **`+0.3060 ns`** | **`+0.3060 ns`** | `0.7867 / -0.7910 ns` | **`0 / 0`** |
| **`nom_fast_1p32V_m40C`** | **`+8.3893 ns`** | **`+9.9473 ns`** | **`148.82 MHz`** | **`+0.1153 ns`** | **`+0.1153 ns`** | `0.6330 / -0.6352 ns` | **`0 / 0`** |

### Endpoint Path-Class Classification (`57-openroad-stapostpnr`, top `1,000` paths/group)

| Path Class (`Start -> End`) | Architectural Role | Setup Worst Slack (`slow` / `typ` / `fast`) | Hold Worst Slack (`slow` / `typ` / `fast`) | Violations |
|---|---|---|---|---:|
| **`sram -> flop`** | `<pfx>.u_sram/A_DOUT` -> `u_dout_buf_*` -> instruction decode -> core ALU / control registers | **`+0.0955 / +6.3334 / +9.9473 ns`** | *(not among the listed worst paths)* | `0` |
| **`sram -> sram`** | `<pfx>.u_sram/A_DOUT` -> instruction decode / `PM_CRC` / `PM_DATA` -> `<pfx>.u_sram`  | `+1.0260 / +6.8196 / +10.1791 ns` | *(covered by `flop->sram` & macro min delay)* | `0` |
| **`in -> out`** | Combinational load-phase `ui_in[1]` byte-select -> `uo_out[7:0]` banked `PM_CRC` mux (input plus output delay: `6.6666 ns` of the period) | `not listed / +7.7073 / +8.3893 ns` | *(unclocked combinational mux)* | `0` |
| **`flop -> out`** | Registered `uo_out`, `uio_out`, `uio_oe` -> crossbar -> top-level tile pins | *(not listed at `slow`)* / `not listed / +10.7087 ns` | *(positive output hold margin)* | `0` |
| **`in -> flop` / `in -> sram`** | `ui_in[7:0]` (`MODE`, bank `ui_in[3:2]`, `SDATA`, RX) & `uio_in[7:0]` -> core / loader flops & SRAMs | *(not listed at `slow`)* / `+7.4912 / +9.4649 ns` | *(positive input hold margin)* | `0` |
| **`flop -> sram`** | `PC` / `PM_ADDR` / `PM_DATA` flops -> `145` input drivers -> `5 × u_sram` | *(above the top-1,000 cutoff)* | `+0.7238 / +0.3880 / +0.1934 ns` | `0` |
| **`flop -> flop`** | Core & mailbox register-to-register paths | *(above the top-1,000 cutoff)* | **`+0.6340 / +0.3060 / +0.1153 ns`** | `0` |
| **`flop -> async_flop`** | Supervisor `eng_run_mask` gated reset release -> secondary Engine `1..3` `sg13cmos5l_dfrbpq_1/RESET_B` | *(covered under `asynchronous` group)* | `+2.3335 / +1.3544 / +0.8022 ns` | `0` |
| **`in -> async_flop`** | Top-level `rst_n` -> buffered reset tree -> `sg13cmos5l_dfrbpq_1/RESET_B` (async recovery / removal) | `+8.6081 / +9.9971 / +11.1123 ns` | `+2.5897 / +2.7002 / +2.7660 ns` | `0` |

*(Cross-flow transparency note per [`spec/decision-records/0007-row4-corner-set-under-the-macro.md`](../spec/decision-records/0007-row4-corner-set-under-the-macro.md) and issues #522 / #677: the LibreLane post-PnR numbers above include propagated CTS clock trees across all `1,346` flip-flops and `5` SRAM macros, post-route SPEF parasitics, `0.95`/`1.05` OCV derating, and OpenROAD post-route hold-buffer repair, closing fast-corner hold at `+115.3 ps`. By contrast, the repository's separate pre-CTS, pre-route, ideal-clock `klt sta` netlist estimator has no hold-repair pass; per project policy the two flows are never averaged or conflated.)*

---

## 7. Track 6 — Whole-Die `Metal4` PDN IR-Drop, Netgen LVS & Foundry KLayout SG13CMOS5L DRC Sign-Off

Track 6 audits physical power integrity, layout-versus-schematic equivalence, antenna safety, and foundry design-rule sign-off on the `8x4` quad-engine routed DEF and GDSII (issues #60, #329, #350, #360, #365; [`spec/decision-records/0023-sram-macro-nwell-drc-findings.md`](../spec/decision-records/0023-sram-macro-nwell-drc-findings.md)):

### 1. Whole-Die `Metal4` Power Distribution Network & IR-Drop (`58-openroad-irdropreport`)

Because Tiny Tapeout tile projects restrict active routing below `TopMetal1`/`TopMetal2` while each of the `5` `RM_IHPSG13_1P_1024x16_c2_bm_bist` macros exposes split peripheral (`VDD!`) and bitcell-array (`VDDARRAY!`) `Metal4` power pins alongside `VSS!` (and `tt_2am_owl_emblem` sits passively in a signal-free `Metal2`/`Metal3` keepout zone), `src/pdn_cfg.tcl` synthesizes `2.81 µm`-wide vertical `Metal4` bridge straps tying every SRAM macro's `Metal4` pins directly onto the core `Metal1`/`Metal4` power grid:

| PDN / IR-Drop Metric | Measured Value (`nom_typ_1p20V_25C`, `1.20 V`, `18.8778 mW` Total Quad-Engine Power) |
|---|---|
| **Vertical `Metal4` strap columns (`VPWR` + `VGND`)** | **`227` unique x-columns** (`115` `VPWR` + `112` `VGND`, `314` total `Metal4` stripe segments) |
| **Standard core-grid `Metal4` straps (`w = 2.10 µm`)** | **`27` x-columns** (`15` `VPWR` / `19` segments + `12` `VGND` / `15` segments) |
| **Custom SRAM-bridge `Metal4` straps (`w = 2.81 µm`)** | **`200` x-columns (`5 × 40`) / `280` bridge stripe segments (`5 × 56`)** (`120` full-height + `80` bottom-anchored `VPWR->VDD!` + `80` top-anchored `VPWR->VDDARRAY!`) |
| **`VPWR` worst / average static IR drop** | **`12.2857 mV` (`1.024%` of `1.20 V`)** worst / **`9.2673 mV`** average |
| **`VGND` worst / average ground bounce** | **`15.0315 mV` (`1.253%` of `1.20 V`)** worst / **`8.8426 mV`** average |
| **OpenROAD PSM power-grid / unconnected-node violations** | **`0`** |

### 2. Netgen LVS, Antenna & Foundry KLayout SG13CMOS5L DRC (`68-netgen-lvs`, `74-misc-reportmanufacturability`, `precheck_reports/drc_sg13cmos5l.xml`)

| Sign-Off Check | Result | Notes & Provenance |
|---|---:|---|
| **Netgen LVS total errors** | **`0`** | `0` device differences, `0` net differences, `0` pin mismatches, `0` property failures across all `5` SRAMs, `tt_2am_owl_emblem`, & `20,301` stdcells |
| **TritonRoute routing DRC errors** | **`0`** | Clean detailed route across `Metal1`..`Metal4` |
| **Process antenna violations** | **`0`** | `0` violating nets, `0` violating pins |
| **Magic illegal overlap count** | **`0`** | Zero cell/macro/artwork overlap defects |
| **Foundry KLayout IHP SG13CMOS5L PDK DRC** | **`0`** | Parsed from `precheck_reports/drc_sg13cmos5l.xml` (`sha256:84ec0a744f9afef2bf094f6533bb5269616a5a4d41a45ebf55bb5cd7bf192218`, `332` rule categories, `0` `<item>` entries; explicitly bound to `.gds` `sha256:8a40f06b1e844f80c4403a25d16a09ca841524ab65132c42da289f10f6c873f4` of CI run `52359005000`) |
| **Logic, artwork & routing DRC outside SRAM macros** | **`0`** | Parsed from `verification/records/librelane-gds-signoff-check/artifacts/20261228-204000-222e0d4/klt-drc.json` (`sha256:21a64203eca368bf8d4cb0f47ed587ff4797395bd56c3c65b03b122dc673827b`, record [`20261228-204000-222e0d4`](../verification/records/librelane-gds-signoff-check/records/20261228-204000-222e0d4.md), `provenance.input.content_hash` bound to `.gds` `sha256:8a40f06b1e844f80c4403a25d16a09ca841524ab65132c42da289f10f6c873f4`) | <!-- superseded-ok: archived S.5 five-memory silicon assurance audit -->
| **Disclosed foundry SRAM bitcell exceptions (DR 0023 / #365)** | `0` foundry PDK / `87,700` `klt` (`5 × 17,540`) | Read from committed sign-off record [`20261228-204000-222e0d4`](../verification/records/librelane-gds-signoff-check/records/20261228-204000-222e0d4.md) (`87,040` `nwell.enclosing.pactiv.1` + `660` `nwell.space.2` confined **100%** inside the `5` unmodified `RM_IHPSG13_1P_1024x16_c2_bm_bist` macros on `SRAM` marker layer `25/0`, waived by `SRAM` marker `25/0` in IHP's official foundry KLayout rule deck) | <!-- superseded-ok: archived S.5 five-memory silicon assurance audit -->

---

## 8. Reproducing the Audit

```bash
# 1. Fast offline pure-Python ISS + reference-decoder co-simulation across all 52 firmware images + 4 multi-engine workloads (~19 s):
python3 scripts/run_silicon_assurance.py --dry-iss

# 2. Full 6-track post-PnR 3-corner 1 ps SDF GLS (52 single-engine + 4 DR 0027/DR 0029 multi-engine workloads) + live OpenSTA + SPICE/PDN/LVS/DRC regeneration (including docs/silicon-assurance-audit.md):
python3 scripts/run_silicon_assurance.py \
  --signoff-dir "$PE_SIGNOFF_DIR" \
  --pdk-root "$PDK_ROOT" \
  --openroad-bin "$(command -v openroad)" \
  --jobs "$(nproc)"

# 2b. Track 1 multi-engine refresh against the frozen sign-off netlist & 3-corner SDFs:
python3 scripts/run_silicon_assurance.py \
  --signoff-dir "$PE_SIGNOFF_DIR" \
  --pdk-root "$PDK_ROOT" \
  --refresh-multi-engine all

# 3. CI unit test & schema/provenance/hygiene gate (< 1 s, stdlib-only):
python3 scripts/test_silicon_assurance.py
```
