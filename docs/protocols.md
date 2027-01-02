# Protocol catalog — what this chip could speak as firmware

The **breadth** half of the competition's multi-protocol extra credit
(submissions due 2027-01-18): every serial protocol this chip could
plausibly run as firmware, ranked so the next ones to build are chosen on
evidence rather than enthusiasm. One chip, one firmware image at a time;
each image assigns its own pin roles (DR
[`0010`](../spec/decision-records/0010-protocol-pin-roles.md), DR
[`0012`](../spec/decision-records/0012-control-space-and-runtime-pin-direction.md)),
so adding a protocol costs program memory and verification effort, not pins.

This file assesses; it builds nothing. The nine protocols chosen for build
issues are linked from the [ranked shortlist](#ranked-shortlist-build-order).
The frozen ISA (DR
[`0017`](../spec/decision-records/0017-submission-isa-freeze.md)) and the
admitted protocol-neutral primitives (DR
[`0015`](../spec/decision-records/0015-stretch-protocols-with-neutral-primitives.md):
P1 CRC/LFSR step and P2 NRZI + bit stuffing, at control indices `0x10`–`0x19`)
are fixed; everything in this catalog is firmware on that ISA, per the
deadline-discipline rule. Protocols that would need new RTL are **deferred**,
never "helped along" with hardware.

## How to read the numbers

**Sourcing convention.** Every numeric demand figure in this file names its
source and retrieval date; anything that could not be verified when this was
written is marked *unsourced, not used for ranking*. Demand proxies were
measured on 2026-11-19 by three reproducible, keyless queries
([method](#sources-and-method)): the size of the Arduino Library Manager
ecosystem (`[A n]`), public GitHub repository counts (`[G n]`), and
electronics.StackExchange tag sizes (`[SE n]`). Transceiver or
optocoupler part counts at distributors were **not** used: the distributor
catalog APIs need keys this work does not have. Spec-side timing figures cite
the standard or a public summary fetched the same day; years and bit rates in
a row carry that row's citations.

**Cycles, not bauds.** Every timing figure is in core cycles at the target
clock: 50 cycles per microsecond at 50 MHz. The 50 MHz clock is
target-spec row 4's **unconfirmed target** (the klt-flow STA leg has hold
violations; see the target-spec table), so no wall-clock rate is claimed here
— the same convention [`docs/info.md`](info.md) applies to the built
protocols. Bit time = 50,000,000 / bit rate. A protocol whose timing needs
better than about ±2 % of a bit period (the cumulative drift budget
target-spec row 10 derives for UART-class links) or whose bit loop is shorter
than the demonstrated loop rate is flagged **tight** in its row.

**Program memory.** The budget is 256 × 16-bit words (target-spec row 6).
In the Build table's `Program memory (words)` column, a row whose Verdict
reads `Built` — including a partial build such as `Built (TX)` — carries the
assembled word count from that image's committed assembler report under
`firmware/build/` (the `WORDS` line of the `*.cycles.txt`); every other cell
there and in the Candidate and Deferred tables is *an estimate, not
assembled*. Anchors from the committed, measured images in
[`docs/info.md`](info.md#protocols-as-firmware): `uart_tx` 34 words,
`ws2812` 60, `ps2_device` 213, `swd_probe` 256, `i2c_fast` 245; DR
[`0011`](../spec/decision-records/0011-stretch-protocols-feasibility.md)'s
hand-counted low-speed USB TX schedule is 168 words for eight bit-copies.
For protocols needing data buffering: the ISA has four registers and
addressable program memory (DR 0012), so a buffer costs words.

## Shared constraints

- **Pins are shared across protocols; one image at a time.** The silicon does
  not decide what a pin means — the loaded firmware does (DR 0001, DR 0010).
  The roles named in the table are the *exemplar* assignments of DR 0010
  (`uart`, `spi`, `i2c`, `ps2` phases); a new protocol image assigns its own
  roles to the same `ui` / `uo` / `uio` pins through DR 0012's runtime pin
  mode, and only one image runs at a time. Only one device sits on the
  `uio` header per image (decided in #196, recorded in
  [`docs/info.md`](info.md#one-device-on-the-uio-header-at-a-time-decided-in-196-2026-10-09)).
- **Program memory and verification are the binding limits.** 256 words caps
  every row's "Words" column, and the evidence bar — a bench plus an
  independent reference model with timing checked
  ([`CLAUDE.md`](../CLAUDE.md) § "Firmware is evidence") — caps how fast a
  protocol can be claimed. A protocol is not "supported" until its program,
  model and record exist.
- **The RTL is frozen.** DR 0017 pins the eleven ISA files by sha256. Anything
  here that the frozen ISA cannot do is *deferred* (DR 0015's verdict table is
  the precedent), never an RTL change.

## Already built — reference, not re-assessed

| Protocol | Where the evidence is |
|---|---|
| UART (8N1, TX and RX at 50 / 434 / 5,208 cycles/bit) | target-spec rows 1 and 10; the firmware-images table in [`docs/info.md`](info.md#protocols-as-firmware) |
| SPI controller (modes 0–3, bursts) | target-spec row 11; [`docs/info.md`](info.md#protocols-as-firmware) |
| I2C controller (Standard and Fast mode, read, repeated START, clock stretching) | target-spec row 12; [`docs/info.md`](info.md#protocols-as-firmware) |
| WS2812 (row 13 primary column + post-DR 0028 RX #905) | [`docs/submission/row13-ws2812.md`](submission/row13-ws2812.md) (`ws2812.asm` TX, 60 words); [`ws2812_rx.asm`](../firmware/asm/ws2812_rx.asm) (RX, 164 words on `ui_in[1]`, strobed `(G, R, B)` on `uo_out[7:0]` + `uio[5..7]`, [`test_firmware_ws2812_rx.py`](../verification/test_firmware_ws2812_rx.py), record under [`verification/records/firmware-ws2812-rx/`](../verification/records/firmware-ws2812-rx/)) |
| PS/2 device and host (row 13 stretch column + #903 conversation counterpart) | [`docs/submission/row13-ps2.md`](submission/row13-ps2.md) (`ps2_device.asm`, 213 words); [`firmware/README.md`](../firmware/README.md) § `ps2_host.asm` (235 words, two-chip host↔device conversation under `verification/records/firmware-ps2-host/`) |
| SWD probe (multi-protocol extra credit, issue #452) | [`docs/submission/row13-swd.md`](submission/row13-swd.md) |
| Modbus RTU server (multi-protocol extra credit, issue #446) | [`firmware/README.md`](../firmware/README.md) § `modbus_rtu.asm`; evidence under `verification/records/firmware-modbus/` |
| Low-Speed USB 1.1 transmitter (DR 0015 P1 + P2 end-to-end) | **Built (TX)** — [`usb_ls_tx.asm`](../firmware/asm/usb_ls_tx.asm) (247 of 256 words), `USB_DP = uo_out[0]` and `USB_DM = uo_out[1]` (DR 0010 `usb_ls_tx` phase), exact 33 cycles/bit (+1.0101 % vs 1.50 Mbit/s at the unconfirmed 50 MHz target clock, inside USB 1.1 § 7.1.11's ±1.50 %), `SETUP` token + 8-byte `DATA0` payload with live P1 CRC-5/CRC-16 and P2 NRZI + 6-ones bit stuffing ([`test_firmware_usb_ls.py`](../verification/test_firmware_usb_ls.py) + [`usb_ls.py`](../verification/reference_models/usb_ls.py)); record under [`verification/records/firmware-usb-ls/`](../verification/records/firmware-usb-ls/) ([`firmware/README.md`](../firmware/README.md) § `usb_ls_tx.asm`) |
| IEEE 1149.1 JTAG controller (post-freeze firmware, issue #859) | **Built** — [`jtag_probe.asm`](../firmware/asm/jtag_probe.asm) (128 of 256 words, 0 warnings), Digilent 6-pin upper `uio` row (`TMS = uio[0]`, `TDI = uio[1]`, `TDO = uio[2]`, `TCK = uio[3]`; DR 0010 `jtag` phase, `UIO_DIR = 0x0B`), `Test-Logic-Reset` + 32-bit `IDCODE` read + 16-bit `BYPASS` IR load (`MAX_IR_LEN = 16`) + 1-bit delayed `0x4B` `BYPASS` DR scan in 77 `TCK` rises ([`test_firmware_jtag.py`](../verification/test_firmware_jtag.py) + [`jtag.py`](../verification/reference_models/jtag.py)); record under [`verification/records/firmware-jtag/`](../verification/records/firmware-jtag/) ([`firmware/README.md`](../firmware/README.md) § `jtag_probe.asm`) |

With Low-Speed USB 1.1 TX and the IEEE 1149.1 JTAG controller (#859) landed
alongside the five pre-catalog protocols and all nine shortlist protocols below,
**16 distinct serial protocols** are built and verified as firmware on the
frozen DR 0017 ISA. The four-engine low-speed USB device enumerates on a
resolved digital pair with the normal bank loader. The receive and device
profiles are proposed extensions to the ratified TX scope of DR 0015.
[Receive-only profile](../spec/decision-records/0035-low-speed-usb-receive-only.md)
· [Endpoint-zero profile and measurements](../spec/decision-records/0040-low-speed-usb-endpoint-zero.md)

## Catalog

Rows are grouped by verdict: the nine **build** protocols (issues filed),
then **candidate** (worth an issue after the nine land), **deferred**
(technically interesting, blocked on something recorded), and **not a fit**
(what is excluded, and what any committed program shows). Pins column
abbreviations: `uo` = `uo_out`, `ui` = `ui_in`,
`uio` = `uio`; open-drain (OD) means the image needs DR 0008/0012's
open-drain path on that pin.

### Build (issue filed — ranked shortlist order)

| Protocol (year, domain) | Primitive class | Pins and roles | External parts | Timing vs 50 MHz | Program memory (words) | Demand | Verdict |
|---|---|---|---|---|---|---|---|
| **MIDI** (1983, music) ([wiki MIDI](https://en.wikipedia.org/wiki/MIDI), 2026-11-19) | UART-framed, 31,250 baud (same source) | TX `uo[0]`, RX `ui[1]` — the `uart` roles of DR 0010 | 5-pin DIN + optocoupler on IN (opto-isolated current loop; [wiki MIDI](https://en.wikipedia.org/wiki/MIDI), 2026-11-19) | 1,600 cycles/bit — inside the proven UART range (50–5,208); ±2 % budget trivially met by the exact-cycle TX | 108 of 256 words (TX); 218 of 256 words (RX) | [A 293](https://downloads.arduino.cc/libraries/library_index.json) · [G 61,899](https://github.com/search?q=midi+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE 135](https://electronics.stackexchange.com/questions/tagged/midi), 2026-11-19 | **Built — #444.** Both directions landed: [`midi_tx.asm`](../firmware/asm/midi_tx.asm) (108 words — middle C, modulation and release on channel 3) and [`midi_rx.asm`](../firmware/asm/midi_rx.asm) (218 words — note-on / note-off / control-change monitor with running status on all 16 channels), 1,600 cycles/bit with the RX frames graded against that rate by the independent model ([`test_firmware_midi.py`](../verification/test_firmware_midi.py) + [`midi.py`](../verification/reference_models/midi.py)); record under [`verification/records/firmware-midi/`](../verification/records/firmware-midi/) (`firmware/README.md` § `MIDI 1.0 DIN`) |
| **1-Wire** (Dallas Semiconductor, 1990s, sensors) ([wiki 1-Wire](https://en.wikipedia.org/wiki/1-Wire), 2026-11-19) | Pulse-width / single-wire | DQ = `uio[3]`, **open-drain** (`UIO_DIR` `0x00`, `UIO_OD` `0x08` — DR 0010's `onewire` profile; received bytes and status published on `uo_out` by the master, `DQ` alone on the device) | 4.7 kΩ pull-up resistor to Vdd | reset ≥ 480 µs (24,000 cycles), write-1 pulse ≤ 15 µs (750), slots 60–120 µs (3,000–6,000) — all easy ([wiki 1-Wire](https://en.wikipedia.org/wiki/1-Wire), 2026-11-19) | 252 of 256 words (master); 239 of 256 words (device) | [A 151](https://downloads.arduino.cc/libraries/library_index.json) · [G 1,823](https://github.com/search?q=%221-wire%22+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE 90](https://electronics.stackexchange.com/questions/tagged/1-wire), 2026-11-19 | **Built — #447 (master), #904 (DS18B20 device).** Both ends landed: [`onewire_master.asm`](../firmware/asm/onewire_master.asm) (252 words — Read ROM `0x33`, polled Convert T `0x44`, and Read Scratchpad `0xBE` with software Dallas CRC-8) and [`onewire_device.asm`](../firmware/asm/onewire_device.asm) (239 words, 0 `HALT` — safe mid-traffic startup waiting for ≥ 480 µs reset low, presence pulse, `0x33` / `0xCC 0x44` / `0xCC 0xBE` with advancing temperature and live DR 0015 P1 CRC-8/MAXIM), graded independently against the DS18B20 datasheet timing table and in a live two-chip conversation on one pulled-up `DQ` wire ([`test_firmware_onewire.py`](../verification/test_firmware_onewire.py), [`test_firmware_onewire_device.py`](../verification/test_firmware_onewire_device.py) + [`onewire.py`](../verification/reference_models/onewire.py)); records under [`verification/records/firmware-onewire/`](../verification/records/firmware-onewire/) (`firmware/README.md` § `onewire_master.asm`, `onewire_device.asm`) |
| **RS-485 Modbus RTU** (Modbus 1979 / RTU framing, industrial) ([Modbus over Serial Line V1.02](https://web.archive.org/web/2024/https://www.modbus.org/docs/Modbus_over_serial_line_V1_02.pdf), retrieved 2026-11-19) | UART-framed, silent-interval delimiting | TX `uo[0]`, RX `ui[1]`; transceiver direction pin on a `uo` bit | RS-485 transceiver on a Pmod | 9,600 baud default (same spec): 5,208 cycles/bit; 3.5-char inter-frame gap ≈ 4.0 ms ≈ 200,000 cycles — long `WAIT` runs, trivial in cycles | 236 of 256 words | [A 276](https://downloads.arduino.cc/libraries/library_index.json) · [G 21,295](https://github.com/search?q=modbus+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE 155](https://electronics.stackexchange.com/questions/tagged/modbus), 2026-11-19 | **Built — #446.** The server landed: `firmware/asm/modbus_rtu.asm` (236 words, 8N2 at 434 cycles/bit = 115,207 baud at the unconfirmed row-4 clock; the software CRC-16 covers both frame check and response append, one shared engine), [`test_firmware_modbus.py`](../verification/test_firmware_modbus.py) + [`modbus_rtu.py`](../verification/reference_models/modbus_rtu.py), DR 0010 `modbus` roles RX `ui_in[1]` / TX `uo_out[0]` / DE `uo_out[1]` (`firmware/README.md` § `modbus_rtu.asm`); recorded cuts: exception replies, 8E1, broadcast, variable-length frames (the issue's word-budget fallback) |
| **DMX512** (1986, stage lighting) ([wiki DMX512](https://en.wikipedia.org/wiki/DMX512), 2026-11-19) | UART-framed (EIA-485), break/MAB framing | TX `uo[0]`; RX `ui[1]`, strobes `uio[5..7]` | RS-485 transceiver on a Pmod (E1.11 is EIA-485; same source) | 250 kbaud (same source): 200 cycles/bit, slot = 11 bits = 2,200; break ≥ 88 µs (4,400 cycles) and MAB ≥ 8 µs (400) are long `WAIT`s; ≤ 513 slots ≈ 22.6 ms per universe | 90 of 256 words (TX), 158 of 256 words (RX) | [A 90](https://downloads.arduino.cc/libraries/library_index.json) · [G 676](https://github.com/search?q=dmx512+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE 67](https://electronics.stackexchange.com/questions/tagged/dmx), 2026-11-19 | **Built (TX #445, RX #906).** The universe transmitter landed: [`dmx512_tx.asm`](../firmware/asm/dmx512_tx.asm) (90 words) — endless BREAK / MAB / `0x00` start-code / 512-slot packets, the next BREAK landing exactly on slot 512's second stop bit, at exactly 200 cycles/bit (250 kbaud) measured at the pin by the independent model ([`test_firmware_dmx512.py`](../verification/test_firmware_dmx512.py) + [`dmx512.py`](../verification/reference_models/dmx512.py)); record under [`verification/records/firmware-dmx512/`](../verification/records/firmware-dmx512/) (`firmware/README.md` § `dmx512_tx.asm`). The receiver followed (#906): [`dmx512_rx.asm`](../firmware/asm/dmx512_rx.asm) (158 words) synchronises on `ui_in[1]` BREAK (`~3,000` cycles nominal) + MAB, checks start code `0x00` and both 8N2 stop bits, and publishes channels 1..3 on `uo_out[7:0]` with one-hot strobes on `uio[5..7]`, graded by [`test_firmware_dmx512_rx.py`](../verification/test_firmware_dmx512_rx.py) (record under [`verification/records/firmware-dmx512-rx/`](../verification/records/firmware-dmx512-rx/)); shares the RS-485 Pmod with Modbus |
| **NEC infrared** (NEC, 1980s, remote control) ([sbprojects NEC](https://sbprojects.net/knowledge/ir/nec.php), 2026-11-19) | Pulse-width / single-wire over a 38 kHz carrier | one `uo[n]` push-pull to the LED (TX); one `ui[n]` from the receiver (RX) | IR LED + driver (TX); demodulating receiver module (RX) | 38 kHz carrier ≈ 1,316 cycles/period; AGC burst 9 ms, bits 560 µs burst + 560/1,680 µs space (same source) — pulse chains well inside the proven `ws2812` edge precision | 164 of 256 words (TX), 139 of 256 words (RX) | [A 14](https://downloads.arduino.cc/libraries/library_index.json) (`NEC` token) · [G 88](https://github.com/search?q=nec+infrared+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE infrared 787](https://electronics.stackexchange.com/questions/tagged/infrared), 2026-11-19 | **Built (TX #448, RX #488).** The transmitter landed: `firmware/asm/nec_ir.asm` (164 words), [`test_firmware_nec_ir.py`](../verification/test_firmware_nec_ir.py) + [`nec_ir.py`](../verification/reference_models/nec_ir.py), DR 0010 `nec_ir_tx`/`nec_ir_rx` roles (`firmware/README.md` § `nec_ir.asm`). The receiver followed: `firmware/asm/nec_ir_rx.asm` (139 words) decodes the `ui_in[4]` receiver-module envelope — leader/repeat classifier, 32 mid-space samples, complement checks — and publishes address then command on `uo_out` (DR 0010's `nec_ir_rx_result` phase), graded by [`test_firmware_nec_ir_rx.py`](../verification/test_firmware_nec_ir_rx.py) |
| **I2S** (Philips, 1986, digital audio) ([wiki I2S](https://en.wikipedia.org/wiki/I2S), 2026-11-19) | Clocked serial (3-wire, controller owns both clocks) | SCK/WS/SD on three `uio` pins — per-image assignment à la DR 0010's `spi` roles | I2S DAC on a Pmod | BCLK = 64 × fs (same source): 48 kHz → 3.072 MHz → 16.3 cycles per BCLK — **tight flag**: inside the 10-cycles/bit proven SPI path but only just; no rate-accuracy issue (the chip generates the clock) | 256 of 256 words (TX), 250 of 256 words (RX) | [A 82](https://downloads.arduino.cc/libraries/library_index.json) · [G 2,675](https://github.com/search?q=i2s+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE 161](https://electronics.stackexchange.com/questions/tagged/i2s), 2026-11-19 | **Built (TX #451, RX #907).** `firmware/asm/i2s_tx.asm` (256 words incl. a 16-frame table), [`test_firmware_i2s.py`](../verification/test_firmware_i2s.py) + [`i2s.py`](../verification/reference_models/i2s.py), DR 0010 `i2s` roles on `uo_out[5..7]` (`firmware/README.md` § `i2s_tx.asm`); exactly 16 cycles per BCLK, fs 48.83 kHz (+1.73 % vs 48 kHz) at the unconfirmed 50 MHz clock. Post-DR 0028 stereo receiver `firmware/asm/i2s_rx.asm` (250 words, zero `HALT`) recovers `(L_HI, L_LO, R_HI, R_LO)` at the same 16-cycle/BCLK rate from `ui_in[2..4]` onto `uo_out[7:0]` with one-hot strobes on `uio[4..7]` ([`test_firmware_i2s_rx.py`](../verification/test_firmware_i2s_rx.py), record under [`verification/records/firmware-i2s-rx/`](../verification/records/firmware-i2s-rx/)) |
| **CAN 2.0A** (Bosch, 1991, vehicles/industrial) ([wiki CAN](https://en.wikipedia.org/wiki/CAN_bus), 2026-11-19) | Bit-stuffing + CRC (and bitwise arbitration) | TX/RX through the transceiver on two `uio` pins; sample point via `IN` | CAN transceiver on a Pmod (dominant/recessive is the transceiver's job) | 250 kbit/s → 200 cycles/bit with a mid-bit arbitration sample; 500 kbit/s → 100, 1 Mbit/s (classic max; same source) → 50 — **tight flag** above ~250 kbit/s; CRC-15 fits P1 | 253 of 256 words | [A 257](https://downloads.arduino.cc/libraries/library_index.json) (`canbus`-class patterns) · [G 7,747](https://github.com/search?q=canbus+OR+%22can+bus%22+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE 899](https://electronics.stackexchange.com/questions/tagged/can), 2026-11-19 | **Built — #450.** The node landed, both directions in one image: [`can_2a.asm`](../firmware/asm/can_2a.asm) (253 words) — transmit a standard data frame (ID `0x5A5`, DLC 3) with bitwise arbitration and retransmission on a lost arbitration, then receive a DLC-3 frame with de-stuffing, the remainder-zero CRC-15 check and a conditional dominant ACK, at exactly 400 cycles/bit (125 kbit/s at the unconfirmed row-4 clock) with the sample point at offset 300 ([`test_firmware_can.py`](../verification/test_firmware_can.py) + [`can_2a.py`](../verification/reference_models/can_2a.py)); record under [`verification/records/firmware-can/`](../verification/records/firmware-can/) (`firmware/README.md` § `can_2a.asm`) |
| **DALI** (IEC 62386, 2001, lighting control) ([wiki DALI](https://en.wikipedia.org/wiki/Digital_Addressable_Lighting_Interface), 2026-11-19) | Manchester/biphase | TX/RX through the line interface on two `uio` pins | DALI line interface (16–22.5 V bus) on a Pmod | 1,200 bit/s Manchester (same source): half-bit 416.7 µs = 20,833 cycles — slow, exact `OUT`+`WAIT` pairs | 230 (control device), 248 (control gear) | [A 4](https://downloads.arduino.cc/libraries/library_index.json) · [G 12,054](https://github.com/search?q=dali+in%3Aname%2Cdescription%2Ctopics&type=repositories) (count includes the painter-Dalí name noise) · [SE 105](https://electronics.stackexchange.com/questions/tagged/dali), 2026-11-19 | **Built in RTL — #449, #895.** The [control-device image](../firmware/asm/dali_master.asm) sends direct arc power and queries the actual level of short address zero. The [RTL record](../verification/records/firmware-dali/records/20261230-162653-fff3f8f.md) covers valid replies, rejection and recovery. The [control-gear image](../firmware/asm/dali_gear.asm) stores levels and answers queries; its [RTL record](../verification/records/firmware-dali/records/20270102-051924-76b2eaf.md) includes a two-chip conversation with the control device. |
| **SWD** (Arm ADIv5, ~2005, debug) ([JTAG/SWD description](https://en.wikipedia.org/wiki/Joint_Test_Action_Group), 2026-11-19; spec: Arm IHI 0031, [developer.arm.com](https://developer.arm.com/documentation/ihi0031/latest/), 2026-11-19) | Clocked serial (2-wire, probe owns SWCLK) | SWCLK/SWDIO on two `uio` pins | none beyond wiring to the target's voltage | SWCLK is probe-chosen — no standard ceiling to meet; 33-bit transfer + parity per DP access is state, not speed | 256 of 256 words | [A 0](https://downloads.arduino.cc/libraries/library_index.json) · [G 12,395](https://github.com/search?q=swd+in%3Aname%2Cdescription%2Ctopics&type=repositories) (token noise included) · [SE 171](https://electronics.stackexchange.com/questions/tagged/swd), 2026-11-19 | **Built — #452.** The probe landed: [`swd_probe.asm`](../firmware/asm/swd_probe.asm) (256 stored words — 116 code, 140 table; the store is full; #500's table-driven image that replaced #452's unrolled fallback) reads one word of AP memory — line reset, IDCODE, and the SWDIO responses the target clocks back in the turnaround cycles — over 356 SWCLK rising edges, the schedule checked by the independent model ([`test_firmware_swd.py`](../verification/test_firmware_swd.py) + [`swd.py`](../verification/reference_models/swd.py)); record under [`verification/records/firmware-swd/`](../verification/records/firmware-swd/) (`firmware/README.md` § `swd_probe.asm`) |

### Candidate (worth filing after the nine land)

| Protocol (year, domain) | Primitive class | Pins and roles | External parts | Timing vs 50 MHz | Program memory (est.) | Demand | Verdict |
|---|---|---|---|---|---|---|---|
| **SMBus / PMBus** (Intel et al., 1995, system management) ([SMBus specs](https://www.smbus.org/specs/), current spec v3.3.1 dated 2024-10-20, retrieved 2026-11-19; [wiki I²C SMBus section](https://en.wikipedia.org/wiki/I2C), 2026-11-19) | Clocked serial, open-drain, address-acked | `uio[2..3]` open-drain — the proven `i2c` roles | none (same pull-ups as I2C) | SCL 10–100 kHz → 500–5,000 cycles per SCL (I2C-class; the committed 125/500-cycle SCL programs already meet the I²C minimums) | est. 200–256 (`i2c_fast` is 245 words; PEC CRC-8 fits P1) — tight | [A 10](https://downloads.arduino.cc/libraries/library_index.json) · [G 485](https://github.com/search?q=smbus+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE 62](https://electronics.stackexchange.com/questions/tagged/smbus), 2026-11-19 | Candidate — mostly a reuse of the proven I2C path plus PEC; file after I2C-focused rows settle |
| **LIN** (LIN Consortium, ~2000, automotive subbus) ([wiki LIN](https://en.wikipedia.org/wiki/Local_Interconnect_Network), 2026-11-19) | UART-framed with break sync | TX through the transceiver on one `uo` bit, RX on one `ui` bit | LIN transceiver on a Pmod | up to 19.2 kbit/s (same source) → 2,604 cycles/bit; break ≥ 13 dominant bit times → ≥ 33,855 cycles of `WAIT` | est. 120–200 (PID checksum is an XOR/add loop) | [A 31](https://downloads.arduino.cc/libraries/library_index.json) · [G 372](https://github.com/search?q=%22lin+bus%22+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE 33](https://electronics.stackexchange.com/questions/tagged/lin), 2026-11-19 | Candidate — real automotive demand, small ecosystem; UART-framed so cheap to build |
| **NMEA 0183** (NMEA, 1980s, marine) ([wiki NMEA 0183](https://en.wikipedia.org/wiki/NMEA_0183), 2026-11-19) | UART-framed sentences | TX `uo[0]`, RX `ui[1]` — the `uart` roles | line driver/receiver for RS-422-level talker pairs (or direct wiring to a 3.3 V-tolerant listener) | 4,800 baud (same source) → 10,417 cycles/bit; AIS variants 38,400 → 1,302 | TX 40–120; RX with sentence parsing 120–200 | [A 59](https://downloads.arduino.cc/libraries/library_index.json) · [G 3,499](https://github.com/search?q=nmea+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE n/a](https://electronics.stackexchange.com/tags) (no `nmea` tag), 2026-11-19 | Candidate — pure UART framing; demand concentrated in marine/GPS communities |
| **SBUS** (Futaba, ~2010s, hobby RC) ([bolderflight/sbus README](https://github.com/bolderflight/sbus), 2026-11-19) | UART-framed, inverted 100 kbaud 8E1 | RX on one `ui` bit (channel data); TX for trainer mode | none (3.3 V logic; series resistor) | 100,000 baud, 8E1 + 2 stop, 25 bytes/frame (same source) → 500 cycles/bit, 300 bits ≈ 3.0 ms; inverted logic: RX loop XORs each sample (1 instr/bit) | est. 150–256 — buffering a 25-byte frame in program memory is the squeeze | [A 28](https://downloads.arduino.cc/libraries/library_index.json) · [G 1,594](https://github.com/search?q=sbus+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE n/a](https://electronics.stackexchange.com/tags) (no `sbus` tag), 2026-11-19 | Candidate — hobby demand; no transceiver needed; buffering is the open question |
| **Microwire** (National Semiconductor, 1980s, EEPROMs) ([wiki Microwire](https://en.wikipedia.org/wiki/Microwire), 2026-11-19) | Clocked serial (SPI's predecessor, same source) | CS/data/clock on `uio[0..3]` — the `spi` roles | none | firmware-chosen clock at the proven 4–10 cycles/bit | est. ≤ 140 (the `spi_mode*` images are 110–140) | [A 2](https://downloads.arduino.cc/libraries/library_index.json) · [G 49](https://github.com/search?q=microwire+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE n/a](https://electronics.stackexchange.com/tags) (no tag), 2026-11-19 | Candidate — trivially close to built SPI; low standalone demand |
| **JTAG** (IEEE 1149.1, 1990, test/debug) ([wiki JTAG](https://en.wikipedia.org/wiki/Joint_Test_Action_Group), 2026-11-19) | Clocked serial with a TAP state machine | `TMS = uio[0]`, `TDI = uio[1]`, `TDO = uio[2]`, `TCK = uio[3]` (`UIO_DIR = 0x0B` — Digilent 6-pin upper `uio` row, DR 0010 `jtag` phase; masked `TDO` streamed on `uo_out`) | level shifting to non-3.3 V targets | TCK is firmware-chosen; the standard sets no ceiling (same source) — steady-state 9 cycles/bit (`IDCODE`/`Shift-IR`), 17 cycles/bit (`BYPASS`), `TDO` sampled in `TCK`-low 4..6 cycles after `TCK` fall | 128 of 256 words (assembled) | [A 21](https://downloads.arduino.cc/libraries/library_index.json) · [G 2,029](https://github.com/search?q=jtag+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE 375](https://electronics.stackexchange.com/questions/tagged/jtag), 2026-11-19 | **Built — #859.** Promoted from candidate and landed with zero RTL edits: [`jtag_probe.asm`](../firmware/asm/jtag_probe.asm) (128 words, 0 warnings) runs 5× `TMS=1` `Test-Logic-Reset`, 32-bit `IDCODE` read, 16-bit all-ones `BYPASS` IR load (`MAX_IR_LEN = 16`), and 9-bit `0x4B` `BYPASS` DR scan, verified across four `(ir_length, idcode)` pairs and 4 negative controls ([`test_firmware_jtag.py`](../verification/test_firmware_jtag.py) + [`jtag.py`](../verification/reference_models/jtag.py), record [`verification/records/firmware-jtag/`](../verification/records/firmware-jtag/)) plus 3-corner 4-state SDF |
| **SSI encoders** (SSI, 1980s, position feedback) ([wiki SSI](https://en.wikipedia.org/wiki/Synchronous_Serial_Interface), 2026-11-19) | Clocked serial (controller-clock latched data) | clock out on one `uio`, data in on one `ui` | RS-422 receivers for the encoder's differential pairs (same source) | clock firmware-chosen; a 25-bit position read is a short unrolled loop | est. 80–140 + gray-code decode | [A 0](https://downloads.arduino.cc/libraries/library_index.json) · [G 8](https://github.com/search?q=%22ssi+encoder%22+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE n/a](https://electronics.stackexchange.com/tags) (no tag), 2026-11-19 | Candidate — industrially real, tiny ecosystem; nearly free after SPI |
| **RC5 IR** (Philips, ~1990, remote control) ([sbprojects RC-5](https://sbprojects.net/knowledge/ir/rc5.php), 2026-11-19) | Manchester/biphase over a 36 kHz carrier | one `uo[n]` to the LED (TX); one `ui[n]` from a demod module (RX) | IR LED (TX); demodulating receiver (RX) | 36 kHz carrier, half-bit 889 µs = 44,450 cycles (same source) — DR 0015's own table notes RC-5 needs no Manchester primitive | est. 100–180 | [A 4](https://downloads.arduino.cc/libraries/library_index.json) · [G 1,595](https://github.com/search?q=rc5+in%3Aname%2Cdescription%2Ctopics&type=repositories) (count includes the RC5 cipher) · [SE n/a](https://electronics.stackexchange.com/tags) (no tag), 2026-11-19 | Candidate — feasible and slow, but demand is small next to NEC IR |
| **DShot** (betaflight community, 2016, ESC control) ([betaflight repo](https://github.com/betaflight/betaflight), 2026-11-19) | Pulse-width / single-wire, CRC4 | one `uo[n]` push-pull (TX); bidir variants read on the same pin | none (3.3 V ESC signal) | DShot300/600 → 167/83 cycles/bit with 16-unit duty inside each bit (bit-rate grades community-documented — unsourced here, not used for ranking) — **tight flag** at DShot600 | est. 120–200 (unrolled pulse chains à la `ws2812`) | [A 24](https://downloads.arduino.cc/libraries/library_index.json) · [G 313](https://github.com/search?q=dshot+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE n/a](https://electronics.stackexchange.com/tags) (no tag), 2026-11-19 | Candidate — the TX pulse chains are within the proven `ws2812` edge class; narrow demand |
| **DCC** (NMRA S-9.x, 1990s, model railroading) ([wiki DCC](https://en.wikipedia.org/wiki/Digital_Command_Control), 2026-11-19) | Pulse-width (bipolar half-bits on the rail) | two `uo` bits to the booster's direction inputs | H-bridge booster to the track (the rail signal is not 3.3 V logic) | "1" half-bits 58 µs → 2,900 cycles, "0" half-bits ≥ 90 µs (same source) — trivial cycle counts | est. 120–200 (preamble + packet encode) | [A 70](https://downloads.arduino.cc/libraries/library_index.json) · [G 100](https://github.com/search?q=%22dcc+decoder%22+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE n/a](https://electronics.stackexchange.com/tags) (no tag), 2026-11-19 | Candidate — a real installed base in hobby rail; booster needed for the rail |
| **Wiegand** (1970s, access control) ([wiki Wiegand interface](https://en.wikipedia.org/wiki/Wiegand_interface), 2026-11-19) | Pulse-pair, two one-way wires | D0/D1 on two `ui` bits (reader side); emit on two `uo` bits | none (open-collector sources with pull-ups) | pulse widths in the 10–100 µs class (pulse figures on the cited page — unsourced here, not used for ranking) → 500–5,000 cycles, easy | est. 40–80 | [A 7](https://downloads.arduino.cc/libraries/library_index.json) · [G 532](https://github.com/search?q=wiegand+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE n/a](https://electronics.stackexchange.com/tags) (no tag), 2026-11-19 | Candidate — cheap to build both directions; access-control niche |
| **N64 / GameCube controller** (Nintendo, 1996/2001, consoles) ([wiki N64 accessories](https://en.wikipedia.org/wiki/Nintendo_64_accessories), 2026-11-19) | Pulse-width / single-wire, console-polled | one `uio[n]`, **open-drain**, console drives polling | none (3.3 V single line with pull-up) | ~4 µs/bit polling (community-documented — unsourced here, not used for ranking) → 200 cycles/bit with 1–3 µs sub-pulses — **borderline flag** | est. 100–180 (emit poll-response bursts) | [A 9](https://downloads.arduino.cc/libraries/library_index.json) · [G 389](https://github.com/search?q=%22n64+controller%22+OR+%22gamecube+controller%22+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE n/a](https://electronics.stackexchange.com/tags) (no tag), 2026-11-19 | Candidate — the open-drain mid-bit-turnaround PS/2 already proved; nostalgia demand |
| **HDLC / AX.25** (ISO HDLC 1976; AX.25 1980s, amateur radio) ([wiki AX.25](https://en.wikipedia.org/wiki/AX.25), 2026-11-19) | Bit-stuffing + CRC (NRZI at the modem) | TX/RX through the modem on `uo`/`ui` bits | Bell-202-class AFSK modem for 1,200 baud (same source) | 1,200 baud → 41,667 cycles/bit — slow; stuffing and CRC-16 are exactly P2 + P1 | est. 180–256 — tight | [A 2](https://downloads.arduino.cc/libraries/library_index.json) · [G 783](https://github.com/search?q=hdlc+OR+ax25+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE n/a](https://electronics.stackexchange.com/tags) (no tag), 2026-11-19 | Candidate — the admitted primitives fit it best of anything here; the radio channel lives off-chip in the modem |
| **SMPTE LTC** (SMPTE 12M, 1980s, timecode) ([wiki linear timecode](https://en.wikipedia.org/wiki/Linear_timecode), 2026-11-19) | Manchester/biphase, audio-rate | one `uo[n]` out (TX); one `ui[n]` in (RX) | audio jack wiring; a comparator for RX level safety | 80 bits/frame × 25 fps = 2,000 bit/s (same source) → 25,000 cycles/bit — very easy | est. 120–200 | [A 0](https://downloads.arduino.cc/libraries/library_index.json) · [G 646](https://github.com/search?q=smpte+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE n/a](https://electronics.stackexchange.com/tags) (no tag), 2026-11-19 | Candidate — an easy biphase win if a media-use story is wanted |

### Deferred

| Protocol (year, domain) | Primitive class | Pins and roles | External parts | Timing vs 50 MHz | Program memory (est.) | Demand | Verdict |
|---|---|---|---|---|---|---|---|
| **MIL-STD-1553** (1973/1978, avionics) ([wiki MIL-STD-1553](https://en.wikipedia.org/wiki/MIL-STD-1553), 2026-11-19) | Manchester/biphase (Manchester II, same source) | TX/RX through transformer-coupled transceivers | mil-spec transceiver + isolation transformers — far beyond a Pmod | 1 Mbit/s (same source) → 50 cycles/bit, half-bits 25 cycles — **tight flag**; sync patterns and response windows add state | est. 180–256, unproven | [A 0](https://downloads.arduino.cc/libraries/library_index.json) · [G 76](https://github.com/search?q=%22mil-std-1553%22+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE n/a](https://electronics.stackexchange.com/tags) (no tag), 2026-11-19 | **Deferred** — half-bit loop rate is at the ISA's limit and the line interface is a project of its own; revisit only after the nine land |
| **S/PDIF** (Sony/Philips, 1980s, consumer digital audio) ([wiki S/PDIF](https://en.wikipedia.org/wiki/S/PDIF), 2026-11-19) | Biphase-mark (same source) | one `uo[n]` through a line driver | coax/optical driver (pulse transformer or TOTX) | frame = 64 bit-cells at fs; 44.1 kHz → 2.8224 Mbit/s → 17.7 cycles per cell, half-cell ≈ 9 cycles — below the demonstrated loop rate (the fastest proven bit loop is SPI at 10 cycles/bit) | not scheduled | [A 0](https://downloads.arduino.cc/libraries/library_index.json) · [G 187](https://github.com/search?q=spdif+in%3Aname%2Cdescription%2Ctopics&type=repositories) · [SE 23](https://electronics.stackexchange.com/questions/tagged/spdif), 2026-11-19 | **Deferred** — timing, not demand; would need a sub-10-cycle biphase loop the ISA has not demonstrated |

### Not a fit

Five rows below have a committed program. Each program shows one bounded
operation in digital simulation, and the last column names what it leaves
out. None is a claim that the chip supports the protocol, and none adds to
the 16 protocols counted above.

The GPIB, Centronics, HART and Kansas City programs belong to the
[example library](../firmware/examples/protocols/README.md)
([index](../firmware/examples/protocols/TABLE.md)). Their pins carry logic
levels for an external buffer, modem or audio interface; no analog interface
or real equipment is evaluated. Rates are those of the example at a 50 MHz
clock, and the 282- and 302-word images need the paged program memory of DR
[`0037`](../spec/decision-records/0037-program-pages-shared-buffer-and-cycle-counter.md).
`python3 firmware/examples/protocols/lab.py audit <key>` replays a program's
committed capture through its pin decoder and compares it with the
instruction model.

| Protocol (year, domain) | Committed program and what it shows | Still excluded |
|---|---|---|
| **GPIB** (IEEE 488, 1975, instrumentation) ([wiki IEEE-488](https://en.wikipedia.org/wiki/IEEE-488), 2026-11-19) | [`gpib`](../firmware/examples/protocols/instruments.py) (117 words): an already-addressed talker sends `*IDN?` followed by LF. It drives DIO1–8 (`uo_out[7:0]`, active low), DAV (`uio[0]`) and, with the final byte, EOI (`uio[1]`), both open drain, and reads NRFD (`ui_in[0]`) and NDAC (`ui_in[1]`) from the listener. Cases `gpib` and `gpib.stall` (the listener holds off one byte) in [`check_instruments.py`](../firmware/examples/protocols/check_instruments.py); capture [`records/instruments.json`](../firmware/examples/protocols/records/instruments.json) | Addressing and bus management: the program uses EOI but never drives or reads ATN, IFC, REN or SRQ and sends no interface commands. It has no listener or controller role; DIO is on output-only pins |
| **Centronics parallel** (1970, printers) ([wiki Centronics](https://en.wikipedia.org/wiki/Centronics), 2026-11-19) | [`centronics`](../firmware/examples/protocols/parallel.py) (78 words): a host writes `OK` followed by CR/LF. It drives the eight data lines (`uo_out[7:0]`) and nSTROBE (`uio[0]`, open drain) and samples BUSY (`ui_in[0]`) and nACK (`ui_in[1]`) from the printer. Cases `centronics` and `centronics.busy` (the printer is slower to release BUSY) in [`check_parallel.py`](../firmware/examples/protocols/check_parallel.py); capture [`records/parallel.json`](../firmware/examples/protocols/records/parallel.json) | Everything outside the data handshake: the printer's other status and control lines (paper-out, select, fault, initialize) are not read or driven, and the printer side is not implemented |
| **CAN FD** (Bosch, 2012, vehicles) ([wiki CAN FD](https://en.wikipedia.org/wiki/CAN_FD), 2026-11-19) | None | Data-phase bit rates up to 8 Mbit/s (same source) → 6.25 cycles/bit — below anything the ISA loop rate can schedule; classic CAN is row CAN 2.0A above |
| **10BASE-T** (IEEE 802.3i, 1990, Ethernet) | DR [`0015`](../spec/decision-records/0015-stretch-protocols-with-neutral-primitives.md) (ratified) deferred 10BASE-T TX because its schedule needed P3, a Manchester output stage it did not admit. DR [`0029`](../spec/decision-records/0029-10base-t-transmit-in-firmware.md) is **proposed**, not ratified, and replaces that TX deferral only: [`eth_10bt_p.asm`](../firmware/asm/eth_10bt_p.asm) (216 words, TD+ on `uo_out[0]`, Engine 0) and [`eth_10bt_n.asm`](../firmware/asm/eth_10bt_n.asm) (209 words, TD− on `uio[0]`, Engine 1) run in lockstep on two engines and transmit Manchester frames (preamble, SFD, addresses, payload, live P1 CRC-32 FCS, TP_IDL) at 10 Mbit/s with a 60 MHz clock — 6 cycles per bit, 3 per half-bit — and no P3. Bench [`test_multi_engine_eth_10bt.py`](../verification/test_multi_engine_eth_10bt.py); the receiver that decodes the frames, [`ethernet_10bt.py`](../verification/reference_models/ethernet_10bt.py), is a verification model, not firmware. Routed netlist with extracted delays, three corners: [post-layout-sdf-regression 20261230-182242-be9d350](../verification/records/post-layout-sdf-regression/records/20261230-182242-be9d350.md) | Firmware RX: DR 0015 deferred it pending P4 (sampler, not admitted) and DR 0029 leaves it deferred. Link pulses are not sent, and no analog levels, edge rates, pad skew or real link partner are evaluated |
| **HART** (1980s, process control) ([wiki HART](https://en.wikipedia.org/wiki/Highway_Addressable_Remote_Transducer_Protocol), 2026-11-19) | [`hart`](../firmware/examples/protocols/instruments.py) (282 words): a primary master requests the unique ID at address 0 after five preamble bytes, as 8O1 characters at 1,200 bit/s on `uo_out[0]`, with a TX enable for an external FSK modem on `uo_out[1]`. Case `hart` in [`check_instruments.py`](../firmware/examples/protocols/check_instruments.py); capture [`records/instruments.json`](../firmware/examples/protocols/records/instruments.json) | The physical layer: Bell-202 1,200-baud FSK superimposed on a 4–20 mA current loop (same source) lives in the external modem's analog front end, so the chip's share is a plain UART. The program only transmits; no reply is received |
| **Kansas City Standard** (1970s, cassette storage) ([wiki KCS](https://en.wikipedia.org/wiki/Kansas_City_standard), 2026-11-19) | [`kansas`](../firmware/examples/protocols/telegraph.py) (302 words): three FSK test symbols (0, 1, 0) at 300 baud, as 1,200 Hz and 2,400 Hz logic-level zero crossings on `uo_out[0]`. Case `kansas` in [`check_telegraph.py`](../firmware/examples/protocols/check_telegraph.py); capture [`records/telegraph.json`](../firmware/examples/protocols/records/telegraph.json) | Byte framing (start, data and stop bits), reading a recording, and the audio interface to the cassette. The demand proxies are ~zero ([A 0](https://downloads.arduino.cc/libraries/library_index.json) · [G 18](https://github.com/search?q=%22kansas+city+standard%22+in%3Aname%2Cdescription%2Ctopics&type=repositories), 2026-11-19) — no modern use to serve |

## Ranked shortlist (build order)

Chosen on the demand columns above, adjusted for fit and verification cost;
each entry names the issue that carries it.

1. **#444 — MIDI.** Largest ecosystem of any row (Arduino 293 libs, GitHub 61,899 repos). UART-framed at 1,600 cycles/bit — the proven UART path with a DIN-and-opto front end. Cheapest evidence of the nine.
2. **#447 — 1-Wire.** Strong sensor demand (Arduino 151, GitHub 1,823, SE 90) and the single open-drain line extends the row-13 stretch claim (a direction the core protocols never use) onto a second protocol.
3. **#446 — RS-485 Modbus RTU.** Highest industrial demand (Arduino 276, GitHub 21,295, SE 155). UART-framed; CRC-16 through the admitted P1; the only new moving part is the RS-485 Pmod.
4. **#445 — DMX512.** Transmit-only controller at 200 cycles/bit on the same RS-485 Pmod; break/MAB are long `WAIT`s. Demand solid (Arduino 90, GitHub 676, SE 67) and the role (one-way controller) keeps the bench small.
5. **#448 — NEC infrared.** Pulse-width TX plus decode from a demod module; carrier and bit times both inside the proven pulse chains; SE's `infrared` tag (787) is the broad audience signal.
6. **#451 — I2S.** Real audio demand (Arduino 82, GitHub 2,675, SE 161); clocked serial the SPI path proves, with the BCLK-period flag (≈16 cycles) stated, not hidden.
7. **#450 — CAN 2.0A.** Highest Q&A volume of the nine (SE 899; Arduino 257, GitHub 7,747) but the hardest firmware: bitwise arbitration, ACK, error states, and the ≥ 500 kbit/s tight flag. Worth the cost; scoped to the 125–250 kbit/s class.
8. **#449 — DALI.** Niche demand (SE 105; Arduino 4) but a formal IEC standard with the slowest, easiest Manchester of any row; needs the 16–22.5 V line interface.
9. **#452 — SWD.** Developer-facing breadth claim (SE 171; GitHub count carries token noise). Clocked serial at a probe-chosen clock — no standard ceiling — so the work is protocol state, not timing.

Rows not on the shortlist stay candidate/deferred/not-a-fit as their table
rows say; a shortlist promotion means filing the issue, not editing this
file's verdict silently — the ranking above is the record of the decision
taken with this catalog.

## Sources and method

All demand proxies measured 2026-11-19. The three proxies are reproducible
without keys:

- **[A n] — Arduino Library Manager index**: the file
  <https://downloads.arduino.cc/libraries/library_index.json> (56,297
  libraries that day), counted with a case-insensitive, word-bounded regex
  over each library's `name` + `sentence`. Patterns used (uppercase-only for
  the short ambiguous tokens):

  <details>
  <summary>patterns per row</summary>

  ```
  MIDI: \bMIDI\b                       DMX: \bDMX\b                    Modbus: \bModbus\b
  LIN: \bLIN\b (uppercase-only)        NMEA: \bNMEA\b                  SBUS: \bS\.?BUS\b
  I2S: \bI2S\b                         SMBus: \bSMBus\b|\bSMB\b|\bPMBus\b|\bPMB\b
  Microwire: \bMicrowire\b             JTAG: \bJTAG\b                  SWD: \bSWD\b (uppercase-only)
  SSI: \bSSI\b (uppercase-only)        1-Wire: \b1[- ]?Wire\b|\bOneWire\b
  NEC IR: \bNEC\b (uppercase-only)     RC5: \bRC5\b|\bRC-5\b           DShot: \bDShot\b
  DCC: \bDCC\b (uppercase-only)        Wiegand: \bWiegand\b            N64/GC: \bN64\b|\bGame\s?Cube\b
  DALI: \bDALI\b                       MIL-1553: \b1553\b|\bMIL[- ]?STD\b
  LTC: \bLTC\b|\bSMPTE\b|\btimecode\b  S/PDIF: \bSPDIF\b|\bS/PDIF\b
  CAN: \bCAN\s?[-]?Bus\b|\bCANBUS\b|\bCAN\d\b        HDLC/AX.25: \bHDLC\b|\bAX\s?\.?\s?25\b
  GPIB: \bGPIB\b|\bIEEE[- ]?488\b      Centronics: \bCentronics\b      CAN FD: \bCAN\s?FD\b
  HART: \bHART\b (uppercase-only)      KCS: \bKansas\s+City\b|\bKCS\b (uppercase-only)
  ```
  </details>

- **[G n] — GitHub repository counts**: `total_count` from
  `https://api.github.com/search/repositories?q=<query>&per_page=1`; the
  human-viewable query is linked from each cell. Counts are token-based and
  carry noise where a token has other meanings (noted in the affected cells:
  `dali`, `swd`, `rc5`).
- **[SE n] — electronics.StackExchange tag size**: question count for the
  named tag from `https://api.stackexchange.com/2.3/tags/<tag>/info?site=electronics`,
  linked to the public tag page per cell. Rows with no such tag say
  *no tag* — a missing measurement, not a zero.

Timing figures cite, per row, the standard or public summary fetched the same
day (linked in the row): Wikipedia summaries for MIDI, DMX512, NMEA 0183, LIN,
I2S, I²C/SMBus context, JTAG/SWD, 1-Wire, DALI, MIL-STD-1553, linear
timecode, S/PDIF, CAN, CAN FD, AX.25, DCC, Wiegand, N64 accessories, IEEE-488,
Centronics, HART, Kansas City standard, Microwire and SSI; sbprojects.net for
the NEC and RC-5 infrared encodings; the Futaba-SBUS framing from the
bolderflight/sbus project README; the Modbus serial-line framing from the
archived Modbus over Serial Line V1.02 PDF; the SMBus specification family
from smbus.org. Specifications that were not fetchable without a key are not
cited as sources for figures here; where a figure rests on community
documentation only, the cell says *unsourced, not used for ranking*.

This catalog inherits the repo's evidence rules — a protocol moves from
"build" to "built" only with program, bench, independent model and record,
and nothing here edits the frozen ISA (DR 0017) or relaxes the ratified spec.
