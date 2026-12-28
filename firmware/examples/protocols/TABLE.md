# Firmware example index

Each row links to the generator and its reference. Select a group’s pin record for the exact stimulus and transitions. A rate describes the example at a 50 MHz clock. See the [guide](README.md) for scope, assembly and verification.

Regenerate this index with `python3 lab.py table > TABLE.md` in this directory.

## Sensors and buses

[Pin records](records/interfaces.json) · [Decoders](check_interfaces.py)

| Program | Rate or timing | Tested operation | Pins | Words | Cases |
|---|---|---|---|---:|---:|
| [LIN](https://community.nxp.com/pwmxy87654/attachments/pwmxy87654/16-bit/18786/3/LIN_Specification_Package_2.2A.pdf)<br>[`lin`](interfaces.py) | 19.2 kbaud | Commander TX with break, sync, protected ID, two bytes and enhanced checksum | UO0 TX | 333 | 1 |
| [SENT (SAE J2716)](https://www.renesas.com/en/document/apn/rl78f13f14f15-sent-single-edge-nibble-transmission-communication-application-notes-rev100)<br>[`sent`](interfaces.py) | 3 µs tick | Fast-channel TX with status, six data nibbles and recommended CRC-4 | UO0 SENT | 133 | 1 |
| [DShot600](https://betaflight.com/docs/development/API/Dshot)<br>[`dshot600`](interfaces.py) | 600 kbit/s | 16-bit motor-stop command with telemetry request and checksum | UO0 TX | 96 | 1 |
| [S/PDIF](https://www.ti.com/lit/ug/spru878b/spru878b.pdf)<br>[`spdif`](interfaces.py) | 48 kHz stereo | Three diagnostic frame pairs with B/W/M preambles, biphase mark, V=1 and parity | UO0 TX | 693 | 1 |
| [Wiegand-26](https://soyal.com/faq.php?act=view&id=732)<br>[`wiegand26`](interfaces.py) | 1 kbit/s | Two-line open-drain TX with even and odd parity | UIO0 D0, UIO1 D1 | 453 | 1 |
| [Wiegand-34](https://soyal.com/faq.php?act=view&id=732)<br>[`wiegand34`](interfaces.py) | 1 kbit/s | Two-line open-drain TX with even and odd parity | UIO0 D0, UIO1 D1 | 598 | 1 |
| [ISO 7816-3](https://ww1.microchip.com/downloads/aemDocuments/documents/OTH/ApplicationNotes/ApplicationNotes/01370A.pdf#page=5)<br>[`iso7816`](interfaces.py) | 9,600 baud | Card-side inverse convention ATR with TS, T0 and guard time | UIO0 I/O, open drain | 58 | 1 |
| [RC-5 infrared](https://www.st.com/resource/en/application_note/an4834-implementation-of-transmitters-and-receivers-for-infrared-remote-control-protocols-with-stm32cube-stmicroelectronics.pdf)<br>[`rc5`](interfaces.py) | 36 kHz carrier | 14-bit Manchester TX with 32-pulse bursts at one-third duty | UO0 TX | 227 | 1 |
| [IEC 60870-style FT1.2](https://infosys.beckhoff.com/content/1033/ts650x_tcplc_iec60870-5-10x/11724721547.html)<br>[`ft12`](interfaces.py) | 19.2 kbaud | 8E1 variable-length link frame TX with repeated length and checksum | UO0 TX | 616 | 1 |
| [LIN sync reader](https://community.nxp.com/pwmxy87654/attachments/pwmxy87654/16-bit/18786/3/LIN_Specification_Package_2.2A.pdf)<br>[`lin_sync`](interfaces.py) | 19.2 kbaud | RX checks break length, measures sync bit time and samples the protected ID | UIO0 RX, UO count then PID | 177 | 2 |
| [Quadrature encoder](https://www.ni.com/docs/en-US/csh?context=nidaqmx_measfunds_quadencoders)<br>[`quadrature`](interfaces.py) | 1 Medge/s | Count either direction modulo 256, latch illegal two-bit jumps | UI0 A, UI1 B, UO count, UIO0 fault | 77 | 1 |
| [MDIO Clause 22](https://www.totalphase.com/support/articles/200349206-mdio-background/)<br>[`mdio`](interfaces.py) | 2.5 MHz | Read PHY 1 register 2 with turnaround and missing-PHY detection | UIO1 MDC, UIO0 MDIO, UO high then low byte | 238 | 2 |
| [SSI](https://www.rls.si/eng/faq/binary-synchronous-serial-output-ssi)<br>[`ssi`](interfaces.py) | 1 MHz | Controller reads two 16-bit positions with a 30 µs inter-frame gap | UIO1 CLK, UIO0 DATA, UO high then low byte | 183 | 1 |
| [BiSS-C](https://www.ti.com/lit/ug/tidue73b/tidue73b.pdf)<br>[`biss_c`](interfaces.py) | 2 MHz | Controller handles variable ACK, 16-bit position, nE/nW and inverted CRC-6 | UIO1 MA, UIO0 SLO, UO bytes then status | 399 | 4 |
| [HUB75](https://blog.mbedded.ninja/electronics/components/displays/led-matrix-displays/)<br>[`hub75`](interfaces.py) | 10 MHz | One 32×32 RGB bit-plane scan with row addressing, blanking and latch | UO0–5 RGB1/2, UO6 CLK, UO7 LAT, UIO0–3 A–D, UIO4 nOE | 185 | 1 |
| [SD card, native 1-bit](https://www.sdcard.org/cms/wp-content/themes/sdcard-org/dl.php?f=Part1_Physical_Layer_Simplified_Specification_Ver7.10.pdf)<br>[`sd_1bit`](interfaces.py) | 5 MHz | Selected card CMD17 read with R1 index and CRC-7, 512 bytes and CRC-16 check | UIO2 CLK, UIO1 CMD, UIO0 DAT0, UO status | 704 | 3 |
| [Apple Desktop Bus (ADB)](https://vintageapple.org/inside_o/pdf/Guide_to_Macintosh_Family_Hardware_2nd_Edition_1990.pdf#page=358)<br>[`adb`](interfaces.py) | 10 kbit/s | Host Talk command to address 2, register 0, and two-byte response RX | UIO0 bus, open drain, UO received bytes | 216 | 2 |
| [DHT22](https://www.george-smart.co.uk/wordpress/wp-content/uploads/2020/02/Aosong_DHT22_datasheet.pdf)<br>[`dht22`](interfaces.py) | 50 µs low, 26/70 µs high | Host requests and reads humidity, temperature and checksum with pass/fail | UIO0 bus, open drain, UO bytes then status | 130 | 2 |

## Instruments

[Pin records](records/instruments.json) · [Decoders](check_instruments.py)

| Program | Rate or timing | Tested operation | Pins | Words | Cases |
|---|---|---|---|---:|---:|
| [IEEE-488 / GPIB](https://www.ni.com/docs/en-US/bundle/ni-488-2/page/gpib-handshake-lines.html)<br>[`gpib`](instruments.py) | 1 µs/byte after setup | Talker sends *IDN? and LF with listener backpressure and final EOI | UO DIO1–8 active low, UI0/1 NRFD/NDAC, UIO0/1 DAV/EOI open drain | 117 | 2 |
| [HP-IL](https://literature.hpcalc.org/community/hp82166-is-en.pdf#page=86)<br>[`hpil`](instruments.py) | 100 kbit/s body, 1 µs pulses | Emit Interface Clear and a data frame with both sync polarities | UO0/1 positive/negative pulse enables for a three-level driver | 231 | 1 |
| [Mitutoyo Digimatic](https://manual.mitutoyo.co.jp/download/pdf?id=169578&type=web#page=102)<br>[`digimatic`](instruments.py) | 52 bits/reading | Request one d1 reading and collect 13 nibbles from the instrument clock | UI0/1 CK/DATA, UIO0 REQ open drain, UO3:0 nibble, UO7 valid | 71 | 2 |
| [SpaceWire](https://ecss.nl/wp-content/uploads/2019/05/ECSS-E-ST-50-12C-Rev.1%2815May2019%29.pdf#page=69)<br>[`spacewire`](instruments.py) | 10 Mbit/s | Continuous startup NULLs with data/strobe encoding, through reset only | UO0 data, UO1 strobe to LVDS drivers | 25 | 1 |
| [Chinese caliper](https://www.shumatech.com/support/chinese_scales.htm)<br>[`caliper`](instruments.py) | 90 kHz nominal | Capture the 48-bit variant with two signed 24-bit words, aligned to first bit | UI0/1 clock/data, UO3:0 nibble, UO7 valid | 66 | 1 |
| [CAMAC](https://www.quark.kj.yamagata-u.ac.jp/report/etc/CAMAC.pdf#page=151)<br>[`camac`](instruments.py) | 1 Mtransfer/s | Three fixed N1 A0 F0 reads, low byte only, strobed by S1 then S2 | UO0–3 B/N1/S1/S2, UI R1–8 all active low, UIO captured byte | 52 | 1 |
| [NIM logic](https://www.ortec-online.com/products/electronic-instruments/delays-and-gates/499)<br>[`nim`](instruments.py) | 80 ns sampling | Detect overlap of two stretched pulses, fire once per overlap | UI0/1 positive logic from receivers, UO0 gate to converter | 14 | 1 |
| [SDI-12](https://sdi-12.org/current_specification/SDI-12%20Specification%201.4%20February%2020%202023.pdf#page=13)<br>[`sdi12`](instruments.py) | 1,200 baud | Recorder break, mark and 0M! measurement command with bus release | UO0 negative-logic 7E1, UO1 enable for bidirectional buffer | 185 | 1 |
| [HART](https://www.ti.com/lit/an/slaaeh0/slaaeh0.pdf#page=7)<br>[`hart`](instruments.py) | 1,200 bit/s | Primary master requests unique ID at address 0 with five preambles | UO0 8O1 data, UO1 TX enable to external FSK modem | 282 | 1 |
| [NMEA 0183](https://receiverhelp.trimble.com/oem-gnss/nmea0183-messages-hdt.html)<br>[`nmea0183`](instruments.py) | 4,800 baud | Talker sends true heading with ASCII checksum and CR/LF | UO0 8N1 data, UO1 enable for differential line driver | 991 | 1 |
| [Nikon/Canon camera trigger](https://www.diff.net/peter/photography/canon_n3_connector_info.shtml)<br>[`camera`](instruments.py) | 10 ms steps | On trigger, sequence half press, full press, then release for a prefocused camera | UI0 trigger, UO0/1 focus/shutter to isolated contact closures | 43 | 1 |
| [IRIG-B](https://irig106.org/docs/rcc/200-16_IRIG_Serial_Time_Code_Formats.pdf#page=35)<br>[`irig_b`](instruments.py) | 100 pulses/s | Continuous DC level pulse decoder for zero, one and position markers | UI0 pulse, UO1:0 symbol 0/1/2, UO7 valid | 43 | 1 |
| [IRIG-A](https://irig106.org/docs/rcc/200-16_IRIG_Serial_Time_Code_Formats.pdf#page=35)<br>[`irig_a`](instruments.py) | 1,000 pulses/s | Continuous DC level pulse decoder for zero, one and position markers | UI0 pulse, UO1:0 symbol 0/1/2, UO7 valid | 40 | 1 |
| [SMPTE LTC](https://pub.smpte.org/pub/st12-1/st0012-1-2014.pdf#page=15)<br>[`ltc`](instruments.py) | 2 kbit/s | One 25 fps timecode word with sync and biphase polarity correction | UO0 biphase mark | 967 | 1 |
| [EnDat](https://gatchina.cnc360.ru/files/995/heidenhain-bidirection-cn.pdf#page=6)<br>[`endat`](instruments.py) | 1 MHz | Master clocks the EnDat 2.1 position request through direction reversal | UO0 clock, UO1 data, UO2 data enable to differential drivers | 63 | 1 |
| [IEEE 1451.4 Basic TEDS](https://standards.ieee.org/wp-content/uploads/import/documents/tutorials/manid.pdf#page=1)<br>[`teds`](instruments.py) | 70 µs slots | Read all 64 bits of a single DS2430A application register after presence | UIO0 open drain to digital interface, UO0 data, UO7 valid | 243 | 2 |

## Measurement

[Pin records](records/measurements.json) · [Decoders](check_measurements.py)

| Program | Rate or timing | Tested operation | Pins | Words | Cases |
|---|---|---|---|---:|---:|
| [Photon counter](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md)<br>[`photon`](measurements.py) | 4-cycle poll | Count detector logic pulses, modulo 256 | UIO0 input, UO count | 12 | 1 |
| [Two-channel coincidence](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md)<br>[`coincidence`](measurements.py) | 80 ns poll | Count overlapping digital highs, rearm on both low | UIO0/1 inputs, UO count | 12 | 1 |
| [Reciprocal frequency counter](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md)<br>[`reciprocal`](measurements.py) | 20 ns ticks | Two rising-edge stamps, host computes 50 MHz / difference, 16-bit wrap | UIO0 input, UIO6/7 strobes, UO bytes | 34 | 1 |
| [Pulse-width analyzer](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md)<br>[`pulse_width`](measurements.py) | 20 ns ticks | Rising and falling stamps, 16-bit wrap | UIO0 input, UIO6/7 strobes, UO bytes | 31 | 1 |
| [Time interval counter](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md)<br>[`interval`](measurements.py) | 20 ns ticks | Start on channel 0, stop on channel 1, 16-bit wrap | UIO0/1 input, UIO6/7 strobes, UO bytes | 32 | 1 |
| [Digital delay generator](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md)<br>[`delay`](measurements.py) | 1 µs | Sample to one-shot output, 200 ns high | UIO0 in, UO0 out | 11 | 1 |
| [Pulse train generator](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md)<br>[`pulse_train`](measurements.py) | 100 kHz | 40% duty loop, integer cycle settings | UO0 | 8 | 1 |
| [Quadrature decoder](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md)<br>[`quad_decode`](measurements.py) | 1 Medge/s | Count forward and reverse from 00, modulo 256 | UIO0/1 A/B, UO count | 73 | 1 |
| [Geiger counter interface](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md)<br>[`geiger`](measurements.py) | 5 µs holdoff | Count digital pulses with a 250-cycle inhibit | UIO0 input, UO count | 13 | 1 |
| [Laser synchronization](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md)<br>[`laser_sync`](measurements.py) | 1 µs | Gated logic timing pulse for a simulated trigger input | UIO0 trigger, UIO1 gate, UO0 sync | 11 | 1 |
| [Lock-in reference](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md)<br>[`lock_in`](measurements.py) | 500 kHz | Continuous 90° square-wave pair | UO0/1 I and Q | 13 | 1 |
| [SPI logic analyzer](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md)<br>[`spi_monitor`](measurements.py) | 500 kHz | Read back-to-back mode-0 MOSI bytes and discard a partial byte | UIO0/1/2 SCK/MOSI/CS, UO bytes | 139 | 1 |
| [Manchester clock recovery](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md)<br>[`manchester`](measurements.py) | 50–100 kbit/s | Measure a training pulse, recover four bits | UIO0 signal, UO decoded prefix | 64 | 2 |
| [Frequency divider](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md)<br>[`divider`](measurements.py) | ÷4 | Count input edges, UO0 changes every second rising edge | UIO0 in, UO0 divided clock | 14 | 1 |

## Controllers

[Pin records](records/controllers.json) · [Decoders](check_controllers.py)

| Program | Rate or timing | Tested operation | Pins | Words | Cases |
|---|---|---|---|---:|---:|
| [Atari 2600 joystick](https://nakardo.github.io/emu-docs/Atari%202600/Controllers/2600cont.html)<br>[`atari_joystick`](controllers.py) | Asynchronous | Scan five active-low contacts every 100 ns. | UIO0..4 up, down, left, right, fire → UO0..4 pressed | 6 | 1 |
| [Atari 2600 paddles](https://alienbill.com/2600/101/docs/stella.html)<br>[`atari_paddles`](controllers.py) | 10 µs resolution | Time two rising comparator edges after discharging external RC networks. | UO7 discharge, UI0..1 comparators → UO0..1 levels, UIO elapsed ticks | 30 | 1 |
| [NES controller](https://www.nesdev.org/wiki/4021)<br>[`nes`](controllers.py) | 83.33 kHz | Latch and read eight raw button bits, first bit in bit 7. | UO0 clock, UO1 latch, UI0 data → UIO byte, UO2 valid | 39 | 1 |
| [SNES controller](https://pages.hmc.edu/harris/class/e155/projects02/snes.pdf#page=5)<br>[`snes`](controllers.py) | 83.33 kHz | Latch and read 16 bits including the four trailing bits. | UO0 clock, UO1 latch, UI0 data → UIO bytes, UO2 valid | 63 | 1 |
| [Nintendo 64 Joybus](https://sites.google.com/site/consoleprotocols/home/nintendo-joy-bus-documentation/n64-specific/standardcontroller)<br>[`n64_joybus`](controllers.py) | 250 kbit/s | Send status command 01 and receive four bytes. Reset on absent reply. | UIO0 open-drain bus → UO bytes, UIO1 valid | 115 | 1 |
| [GameCube controller](https://www.int03.co.uk/crema/hardware/gamecube/gc-control.htm)<br>[`gamecube`](controllers.py) | 250 kbit/s | Send poll 40 03 00 and receive eight bytes. Reset on absent reply. | UIO0 open-drain bus → UO bytes, UIO1 valid | 251 | 1 |
| [Sega Genesis 3-button](https://www.raspberryfield.life/2019/02/15/sega-mega-drive-genesis-3-button-abc-controller/)<br>[`genesis3`](controllers.py) | 5 µs per bank | Read the two six-bit button banks. | UO0 select, UI0..5 data → UIO0..5 pressed, UO7 valid | 35 | 1 |
| [Sega Genesis 6-button](https://www.raspberryfield.life/2019/03/25/sega-mega-drive-genesis-6-button-xyz-controller/)<br>[`genesis6`](controllers.py) | 40 µs scan | Scan eight phases including the extended buttons from an idle pad. | UO0 select, UI0..5 data → UIO0..5 inverted banks, UO7 valid | 119 | 1 |
| [Sega Saturn controller](https://www.hardwarebook.info/Saturn_controller)<br>[`saturn`](controllers.py) | 5 µs per bank | Read all four nibbles of a digital pad. | UO0..1 S0/S1, UI0..3 data → UIO0..3 pressed, UO7 valid | 63 | 1 |
| [Dreamcast Maple](https://www.dreamcast.wiki/Maple_bus)<br>[`dreamcast_maple`](controllers.py) | 2 Mbit/s | Transmit a Device Info request to the main unit on port A, including XOR. | UO0 SDCKA, UO1 SDCKB → external driver | 302 | 1 |
| [PlayStation 1/2](https://nakardo.github.io/emu-docs/PlayStation/psxcont/)<br>[`playstation`](controllers.py) | 250 kHz | Poll a digital-mode pad in full duplex and abort on missing ACK. | UO0..2 CLK/CMD/ATT, UI7 DAT, UI0 ACK → UIO bytes, UO3 valid | 603 | 2 |
| [Game Boy Link Cable](https://eldred.fr/pandocs/Serial_Data_Transfer_%28Link_Cable%29.html)<br>[`gameboy`](controllers.py) | 8.192 kHz | Supply clock and exchange one byte in full duplex, MSB first. | UO0 clock, UO1 serial out, UI0 serial in → UIO received byte | 192 | 1 |
| [Game Boy Color fast link](https://eldred.fr/pandocs/Serial_Data_Transfer_%28Link_Cable%29.html)<br>[`gameboy_color`](controllers.py) | 262.144 kHz | Supply clock and exchange one byte in full duplex, MSB first. | UO0 clock, UO1 serial out, UI0 serial in → UIO received byte | 96 | 1 |
| [PC Engine / TurboGrafx-16](https://github.com/pce-devel/PCE_Controller_Info)<br>[`pc_engine`](controllers.py) | 5 µs per bank | Pulse CLR and read direction and button nibbles from a two-button pad. | UO0 SEL, UO1 CLR, UI0..3 data → UIO0..3 pressed, UO7 valid | 41 | 1 |
| [Neo Geo AES](https://www.infania.net/misc/hardwarebook/connector/userinput/neogeojoystick.html)<br>[`neo_geo`](controllers.py) | Asynchronous | Scan ten contacts every 240 ns, sampling the ports 20 ns apart. | UI directions and ABCD, UIO0..1 start/select → UO and UIO4..5 pressed | 18 | 1 |
| [Wii Nunchuk](https://dejazzer.com/coen4720/labs/lab7_nunchuck.pdf)<br>[`wii_nunchuk`](controllers.py) | 100 kHz | Read six bytes from a prepared report at I²C address 0x52, no stretching. | UIO0 SDA, UIO1 SCL open drain → UO report bytes | 254 | 2 |
| [Amiga mouse](https://www.kameli.net/marq/?p=1150)<br>[`amiga_mouse`](controllers.py) | 20k / 10k edges/s | Emulate two quadrature axes moving in opposite directions and two clicks. | UO0..3 DE9 pins 1..4, UO4..5 left/right contacts | 75 | 1 |
| [Atari ST mouse](https://www.kameli.net/marq/?p=1150)<br>[`atari_st_mouse`](controllers.py) | 20k / 10k edges/s | Emulate two quadrature axes moving in opposite directions and two clicks. | UO0..3 DE9 pins 1..4, UO4..5 left/right contacts | 75 | 1 |
| [PC gameport](https://book.martypc.net/io-devices/game-port)<br>[`pc_gameport`](controllers.py) | 10 µs resolution | Time four falling edges from external one-shots in parallel. | UO7 trigger, UI0..3 timers → UO0..3 levels, UIO elapsed ticks | 30 | 1 |
| [3DO controller](https://github.com/retronicdesign/USBJoystickAdapter_v3.2/wiki/3DO-joypad)<br>[`three_do`](controllers.py) | 250 kHz | Read two daisy-chained 16-bit pads after a 500 µs frame gap. | UO0 clock, UI0 serial data → UIO bytes, UO2 valid | 99 | 1 |

## Keyboards

[Pin records](records/keyboards.json) · [Decoders](check_keyboards.py)

| Program | Rate or timing | Tested operation | Pins | Words | Cases |
|---|---|---|---|---:|---:|
| [Commodore IEC serial bus](https://www.pagetable.com/201)<br>[`commodore_iec`](keyboards.py) | 60 µs half-bit | Receive one byte as an addressed listener, including EOI detection and ACK. | UIO0 CLK, UIO7 DATA open drain → UO byte, UIO1 EOI, UIO2 valid | 157 | 2 |
| [IBM Model F XT keyboard](https://github.com/tmk/tmk_keyboard/wiki/IBM-PC-XT-Keyboard-Protocol)<br>[`ibm_xt`](keyboards.py) | Keyboard clock | Read a scan code from the two-start-bit IBM variant. | UIO0 clock, UIO7 data → UO scan code, UIO1 valid, UIO2 error | 152 | 2 |
| [IBM AT keyboard](https://www.sra.uni-hannover.de/Lehre/WS23/L_BST/doc/ps2.html)<br>[`ibm_at`](keyboards.py) | 12.5 kHz | Send enable scanning, check ACK bit and receive an odd-parity reply. | UIO0 clock, UIO7 data open drain → UO reply, UIO1 valid, UIO2 error | 425 | 2 |
| [Sun Type 4 keyboard](https://github.com/tmk/tmk_keyboard/wiki/Sun-Keyboard-Protocol)<br>[`sun_type4`](keyboards.py) | 1,200 baud | Send reset and read the inverted 8N1 response with stop-bit checks. | UO0 TX, UI7 RX → UIO bytes, UO1 valid, UO2 framing error | 160 | 1 |
| [DEC LK201 keyboard](https://netbsd.org/docs/Hardware/Machines/DEC/lk201.html)<br>[`lk201`](keyboards.py) | 4,800 baud | Transmit the LED-enable command with a user-selected lamp mask. | UI0..3 Wait/Compose/Lock/Hold → UO0 TX to RS-423 driver, UO1 done | 208 | 2 |
| [Amiga keyboard](https://www.amigarealm.com/computing/knowledge/hardref/aph.htm)<br>[`amiga_keyboard`](keyboards.py) | 60 µs per bit | Decode an inverted, rotated key event and acknowledge for 90 µs. | UIO7 KCLK, UIO0 KDAT open drain → UO code, UIO1 valid | 147 | 2 |
| [Macintosh M0110 keyboard](https://github.com/tmk/tmk_keyboard/wiki/Apple-M0110-Keyboard-Protocol)<br>[`mac_m0110`](keyboards.py) | 400 / 330 µs per bit | Request the keyboard model and read its reply using the keyboard clock. | UIO7 clock, UIO0 data open drain → UO model, UIO1 valid | 214 | 1 |

## Parallel and terminal links

[Pin records](records/parallel.json) · [Decoders](check_parallel.py)

| Program | Rate or timing | Tested operation | Pins | Words | Cases |
|---|---|---|---|---:|---:|
| [Centronics parallel printer](https://vtda.org/docs/computing/Centronics/101_101A_101AL_102A_306_SpecificationsInterfaceInformation.pdf#page=10)<br>[`centronics`](parallel.py) | 1 µs strobe | Host prints OK and CR/LF with BUSY and ACK handshaking | UO data, UI0 BUSY, UI1 nACK, UIO0 nSTROBE open drain | 78 | 2 |
| [IEEE 1284 EPP](https://users.utcluj.ro/~baruch/sie/labor/IEEE1284/epp.pdf#page=4)<br>[`epp`](parallel.py) | Interlocked | Address write then data read with bus turnaround and peripheral WAIT | UIO data bus, UI0 WAIT, UO0–2 nWrite/nAddrStrobe/nDataStrobe, UO7:4 read nibbles, UO3 valid | 51 | 2 |
| [TI calculator link](https://debrouxl.github.io/tilp-linkguide/hardware.html)<br>[`ti_link`](parallel.py) | Asynchronous | Send one DBus byte LSB first with a two-wire handshake per bit | UIO0 tip and UIO1 ring open drain, UO0 byte complete | 98 | 1 |
| [IBM 3270 coax](https://bitsavers.trailing-edge.com/pdf/ibm/pc/3270/83X9705_IBM_3270_Connection_Technical_Reference_198704.pdf#page=14)<br>[`ibm3270`](parallel.py) | 2.3587 Mbit/s nominal | Emit a clean TT/AR response including quiesce, sync, even parity and termination | UO0 biphase data, UO1 enable to coax transceiver | 111 | 1 |
| [IBM 5250 twinax](https://www.bitsavers.org/pdf/ibm/5250_5251/5250_Information_Display_System_to_S36_S38_AS400_System_Units_Product_Attachment_Information_198910.pdf#page=23)<br>[`ibm5250`](parallel.py) | 1 Mbit/s | Emit a system-unit Poll to station 3 with bit and frame synchronization | UO0 biphase data, UO1 enable to twinax transceiver | 120 | 1 |

## Retro computing

[Pin records](records/heritage.json) · [Decoders](check_heritage.py)

| Program | Rate or timing | Tested operation | Pins | Words | Cases |
|---|---|---|---|---:|---:|
| [Apple II Disk II](https://github.com/TomHarte/CLK/wiki/Apple-GCR-disk-encoding)<br>[`disk_ii`](heritage.py) | 4 µs cell | Write a full 256-byte 6-and-2 data field with self-sync and XOR checksum | UO0 flux polarity | 363 | 1 |
| [Commodore 1541 GCR](https://www.c64copyprotection.com/wp-content/uploads/2012/11/Copy-II_64-128_V4.0_Manual.pdf#page=86)<br>[`c1541`](heritage.py) | 3.25–4 µs cell | Write one 4-to-5 GCR sector header per selectable density zone | UI1:0 zone, UO0 flux polarity | 945 | 4 |
| [PC floppy MFM](https://docs.mamedev.org/techspecs/floppy.html)<br>[`mfm`](heritage.py) | 500 kbit/s | Recover bytes from clock-aligned flux pulses including missing-clock A1 marks | UI0 read pulses, UO recovered byte, UIO0 byte strobe | 184 | 3 |
| [FM floppy](https://docs.mamedev.org/techspecs/floppy.html)<br>[`fm`](heritage.py) | 125 kbit/s | Write sync, missing-clock ID address mark, sector header and CRC-16 | UO0 flux polarity | 423 | 1 |
| [HP calculator infrared printer](https://www.keesvandersanden.nl/calculators/downloads/82240bte.pdf)<br>[`hp_ir`](heritage.py) | 32.768 kHz carrier | Two HP 82240B characters with error-correction bits, carrier and frame gap | UO0 IR TX | 886 | 1 |
| [Dallas iButton](https://www.analog.com/media/en/technical-documentation/data-sheets/ds1920.pdf)<br>[`ibutton`](heritage.py) | 70 µs slot | Single DS1920 Read ROM with presence detection and CRC-8 | UIO0 bus, open drain, UO bytes then status | 178 | 3 |

## Telegraphy and time

[Pin records](records/telegraph.json) · [Decoders](check_telegraph.py)

| Program | Rate or timing | Tested operation | Pins | Words | Cases |
|---|---|---|---|---:|---:|
| [International Morse](https://www.pa3fwm.nl/technotes/tn31-morse-timing.html)<br>[`morse`](telegraph.py) | 60 WPM | Key 2AM, configurable 5–60 WPM | UO0 logic envelope | 216 | 1 |
| [American Morse](https://www.morsetelegraphclub.com/files/OldSiteArchive/files/TelegraphCodes.pdf)<br>[`american_morse`](telegraph.py) | 30 ms unit | Landline L long dash, then E | UO0 logic envelope | 41 | 1 |
| [Baudot / ITA2](https://www.w1hkj.org/modes/rtty.htm)<br>[`ita2`](telegraph.py) | 45.45 baud | Five-bit LSB-first character, 1½ stop bits, following start | UO0 logic envelope | 77 | 1 |
| [RTTY](https://www.w1hkj.org/modes/rtty.htm)<br>[`rtty`](telegraph.py) | 100.00 baud | Five-bit LSB-first character, 1½ stop bits, following start | UO0 logic envelope | 78 | 1 |
| [Bell 103](https://files.tapr.org/product_docs/Pic-E/datasheets/73k302l.pdf)<br>[`bell103`](telegraph.py) | 300 baud | FSK test symbols, 1070/1270 Hz zero crossings | UO0 logic envelope | 273 | 1 |
| [Bell 202](https://files.tapr.org/product_docs/Pic-E/datasheets/73k302l.pdf)<br>[`bell202`](telegraph.py) | 1200 baud | FSK test symbols, 2200/1200 Hz zero crossings | UO0 logic envelope | 95 | 1 |
| [Caller ID Bell 202](https://www.edn.com/make-the-call-with-caller-id-testing/)<br>[`caller_id`](telegraph.py) | 1200 baud | 12-bit channel seizure prefix, 2200/1200 Hz zero crossings | UO0 logic envelope | 299 | 1 |
| [Kansas City Standard](https://en.wikipedia.org/wiki/Kansas_City_standard)<br>[`kansas`](telegraph.py) | 300 baud | FSK test symbols, 1200/2400 Hz zero crossings | UO0 logic envelope | 302 | 1 |
| [BBC Micro cassette](https://www.worldradiohistory.com/UK/Wireless-World/80s/Wireless-World-1985-06.pdf)<br>[`bbc_tape`](telegraph.py) | 1200 baud | FSK test symbols, 1200/2400 Hz zero crossings | UO0 logic envelope | 111 | 1 |
| [ZX Spectrum tape](https://sinclair.wiki.zxnet.co.uk/wiki/Spectrum_tape_interface)<br>[`spectrum`](telegraph.py) | 3.5 MHz T-states | Four pilot pulses, sync and one ROM-format byte | UO0 logic envelope | 197 | 1 |
| [Commodore Datasette](https://www.c64-wiki.com/wiki/Datassette_Encoding)<br>[`datasette`](telegraph.py) | PAL timing | Byte marker and one byte with odd parity | UO0 logic envelope | 374 | 1 |
| [WWVB](https://tf.nist.gov/general/pdf/1780.pdf)<br>[`wwvb`](telegraph.py) | 1 symbol/s | Power reduction marker and next second edge | UO0 logic envelope | 30 | 1 |
| [DCF77](https://www.ptb.de/cms/fileadmin/internet/fachabteilungen/abteilung_4/4.4_zeit_und_frequenz/pdf/2011_PTBMitt_50a_DCF77_engl.pdf)<br>[`dcf77`](telegraph.py) | 1 symbol/s | Logical one amplitude envelope and next second edge | UO0 logic envelope | 30 | 1 |
| [MSF](https://www.npl.co.uk/getattachment/2afd4c3b-fc8d-486c-b2b9-fc9a5a66394c/msf-time-date-code-2019.pdf)<br>[`msf`](telegraph.py) | 1 symbol/s | Minute marker and next second edge | UO0 logic envelope | 29 | 1 |
| [POCSAG](https://en.wikipedia.org/wiki/POCSAG)<br>[`pocsag`](telegraph.py) | 2,400 bit/s | Complete alternating preamble and sync word | UO0 logic envelope | 211 | 1 |
| [AX.25 HDLC](https://www.i8zse.it/wp-content/uploads/2022/04/Ax25-2.0.pdf)<br>[`ax25`](telegraph.py) | 9,600 bit/s | UI frame, FCS, zero stuffing and NRZI | UO0 logic envelope | 919 | 1 |
| [Rotary telephone dialing](https://dl.ojocv.gov.et/admin_/book/understanding%20telephone%20electronics%204th%20edition.pdf)<br>[`rotary`](telegraph.py) | 10 pulses/s | Digit 3 with 60% break | UO0 logic envelope | 63 | 1 |
| [IBM punched card reader](https://www.columbia.edu/cu/computinghistory/029.html)<br>[`card`](telegraph.py) | Strobed | Acquire two 12-row Hollerith columns | UI + UIO0–3 data, UIO7 strobe, UO output | 18 | 1 |
| [Paper tape reader](https://en.wikipedia.org/wiki/Punched_tape)<br>[`paper`](telegraph.py) | Strobed | Acquire eight parallel bits per sprocket | UI data, UIO7 strobe, UO output | 14 | 1 |

## Industrial

[Pin records](records/industrial.json) · [Decoders](check_industrial.py)

| Program | Rate or timing | Tested operation | Pins | Words | Cases |
|---|---|---|---|---:|---:|
| [Clock-and-Data / ABA Track II](https://www.keyless.com/wp-content/uploads/2018/12/K1Multi.pdf)<br>[`track2`](industrial.py) | 10 kbit/s | Synthetic ;12? with odd parity and LRC | UO0 inverted data, UO1 falling strobe | 522 | 1 |
| [F2F / Aiken biphase](https://docs.rs/magstripe-rs/latest/magstripe_rs/)<br>[`aiken`](industrial.py) | 10 kbit/s | Bit boundaries and mid-cell transitions for one byte | UO0 digital TX | 111 | 1 |
| [X10](https://ww1.microchip.com/downloads/en/AppNotes/00236B.pdf#page=13)<br>[`x10`](industrial.py) | 60 bit/s | Repeated A1 address with complemented slots, synthetic zero crossings | UO0 burst gate | 494 | 1 |
| [KNX TP1](https://www.st.com/resource/en/datasheet/stknx.pdf)<br>[`knx`](industrial.py) | 9,600 bit/s | Control octet 0xBC with even parity and 35 µs active pulses | UO0 digital TX | 70 | 1 |
| [BACnet MS/TP](https://docs.rs/bacnet-transport/latest/bacnet_transport/mstp_frame/index.html)<br>[`bacnet`](industrial.py) | 38,400 baud | Token frame from station 1 to 2 with header CRC | UO0 digital TX | 299 | 1 |
| [PROFIBUS PA](https://www.draeger.com/Content/Documents/Products/PROFIBUS-PA-system-descr_e_Aug07.pdf)<br>[`profibus`](industrial.py) | 31.25 kbit/s | Manchester preamble and start delimiter with N+ and N− symbols | UO0 digital TX | 143 | 1 |
| [IO-Link](https://io-link.com/fileadmin/user_upload/Downloads/Package_2024/IOL-Interface-Spec_10002_V114_Jun24.pdf)<br>[`io_link`](industrial.py) | 230.4 kbaud | COM3 TYPE_0 MinCycleTime read request with checksum and even parity | UO0 digital TX | 38 | 1 |
| [M-Bus](https://m-bus.com/documentation-wired/05-data-link-layer)<br>[`mbus`](industrial.py) | 2,400 baud | SND_NKE short frame with checksum to address 1 | UO0 digital TX | 223 | 1 |
| [OpenTherm](https://ihormelnyk.com/Content/Pages/opentherm_library/Opentherm%20Protocol%20v2-2.pdf)<br>[`opentherm`](industrial.py) | 1 kbit/s | Read boiler temperature, ID 25, parity and start/stop | UO0 digital TX | 567 | 1 |
| [eBUS](https://www.stroimdom.com.ua/applications/core/interface/file/attachment.php?id=418506)<br>[`ebus`](industrial.py) | 2,400 baud | SYN symbol 0xAA, 8N1 | UO0 digital TX | 74 | 1 |
| [Dallas MicroLAN](https://www.analog.com/en/resources/technical-articles/2022/07/16/06/40/software-methods-to-achieve-robust-1wirereg-communication-in-ibuttonreg-applications.html)<br>[`microlan`](industrial.py) | 70 µs slots | Reset, presence detection and Skip ROM | UIO0 open drain, UO status | 119 | 2 |
| [PSI5](https://cdn.teledynelecroy.com/files/appnotes/decoding_psl5_with_the_manchester_configurable_protocol_decoder_application_brief.pdf)<br>[`psi5`](industrial.py) | 125 kbit/s | Two start bits, 10-bit sensor word and even parity | UO0 digital TX | 60 | 1 |
| [SAE J1850 VPW](https://www.nxp.com/docs/en/application-note/AN1731.pdf)<br>[`vpw`](industrial.py) | 10.4 kbit/s nominal | Diagnostic request with CRC and alternating pulse sense | UO0 digital TX | 455 | 1 |
| [SAE J1850 PWM](https://acute-technology-inc.github.io/support-docs/protocols/sae-j1850/)<br>[`pwm`](industrial.py) | 41.6 kbit/s | Diagnostic request with CRC and passive end of frame | UO0 digital TX | 499 | 1 |
| [ISO 9141-2 K-line](https://ecad.tu-sofia.bg/et/2005/pdf/Paper098-P_Dzhelekarski2.pdf)<br>[`kline`](industrial.py) | 10,400 baud | Supported PID request with checksum and 5.77 ms gaps after initialization | UO0 digital TX | 275 | 1 |
