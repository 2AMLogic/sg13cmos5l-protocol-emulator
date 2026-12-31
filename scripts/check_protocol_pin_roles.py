#!/usr/bin/env python3
"""Protocol pin-role drift checker (issue #94, decision record 0010).

`spec/decision-records/0010-protocol-pin-roles.md` carries a fenced
machine-readable JSON table (info string `json pin-roles`) that assigns each
of the 24 physical pins (`ui_in[7:0]`, `uo_out[7:0]`, `uio[7:0]`) an
electrical role, a load-phase role and a role per protocol phase. This script
compares that table against the places the repository actually encodes pin
assignments, so the record and the sources cannot drift apart silently.

Five separate results are reported -- they are different claims and are never
merged into one green/red bit:

1. `schema`                 the table is well formed (24 pins, no duplicates,
                            no unknown ports, bits in range, consistent
                            electrical roles, known extraction patterns,
                            every committed firmware file inventoried).
2. `metadata-capability`    `info.yaml` pin keys, directions and *generic* ISA
                            labels, plus the top-level load wiring, agree with
                            the table. A generic label ("ISA output port 10
                            bit 3") is a statement about an ISA capability,
                            NOT evidence that any UART/SPI/I2C assignment or
                            open-drain pad is implemented.
3. `concrete-firmware-bench` every committed assembly variant, the I2C
                            generator, and every pin-observing bench uses the
                            pins the table assigns. A mismatch names the file,
                            the site and the pin. There is deliberately no
                            switch that suppresses a mismatch: a proposal
                            that moves a pin makes this result FAIL until the
                            follow-up edits land.
4. `implementation`         which proposed electrical roles are not wired in
                            the top level (e.g. `uio_oe = 8'h00` leaves every
                            open-drain role unwired), plus prerequisites such
                            as the `uio_out` reset value. Since issue #135 the
                            top level has DR 0012's runtime pin mode
                            (`uio_oe` from the UIO_OD / UIO_DIR control
                            registers); in that shape an open-drain role is
                            "wired" when each I2C program sets the table's
                            mask with `WCTL UIO_OD` after releasing the
                            lines, and the registers must reset to 0. Since
                            issue #155 a `uio` pin may be `runtime`: its
                            electrical role is set per firmware image
                            (push-pull for a driven SPI line, open-drain for
                            an I2C line), the table's `pin_modes` declares
                            the UIO_DIR / UIO_OD value each profile's images
                            must write, and every inventoried SPI / I2C
                            program is held to it. Default success
                            means results 1-3 agree with the Proposed record;
                            `--require-implemented` additionally fails while
                            this list is non-empty.
5. `emulator-map`           DR 0030's pin map of the identify-then-join
                            emulator (epic #862): the flash, the unknown bus
                            (the lower `uio` Pmod row) and the status output
                            are usable at once. The map's own table (fence
                            `json emulator-map` in the record
                            `--emulator-record` names, the repository's
                            `0030-emulator-pin-map-and-flash-layout.md` by
                            default) is held to DR 0010's table (the flash
                            pins are DR 0010's SPI pins; the bus wires have no
                            role there, except the phases the map lists as
                            `bus.standalone_phases`, whose images no layout
                            slot may carry), to the boot ROM's own flash pin use,
                            to the top level's reset pin masks (no engine can
                            drive a bus wire from reset), to the flash layout
                            manifest and to `mkflash.py`. An inventory entry
                            of that record with an `on` key is an emulator
                            image or bench: it is held to the same profile
                            recipe as any other, on the map's wires for that
                            protocol instead of DR 0010's pins, and reported
                            on `concrete-firmware-bench`. The layer also
                            derives, from the two tables, which committed
                            programs already sit on the map and which need a
                            bus-row variant.

Zero dependencies beyond the Python 3 standard library.

Usage:
    python3 scripts/check_protocol_pin_roles.py
    python3 scripts/check_protocol_pin_roles.py --require-implemented
    python3 scripts/check_protocol_pin_roles.py --repo-root DIR --format json
    python3 scripts/check_protocol_pin_roles.py --record DR0010.md --emulator-record DR0030.md

Exit codes: 0 pass, 1 a checked layer failed (or, with
`--require-implemented`, an electrical role is unwired), 2 usage error.
"""

from __future__ import annotations

import argparse
import ast
import json
import posixpath
import re
import sys
from contextlib import contextmanager
from pathlib import Path

DEFAULT_RECORD = "spec/decision-records/0010-protocol-pin-roles.md"
TABLE_FENCE_RE = re.compile(r"^```json pin-roles[ \t]*\n(.*?)^```[ \t]*$", re.M | re.S)
# DR 0030 (issue #865): the emulator's pin map, in its own record and fence.
DEFAULT_EMULATOR_RECORD = "spec/decision-records/0030-emulator-pin-map-and-flash-layout.md"
EMULATOR_FENCE_RE = re.compile(r"^```json emulator-map[ \t]*\n(.*?)^```[ \t]*$", re.M | re.S)
PIN_LABEL_RE = re.compile(r"^(ui_in|uo_out|uio)\[([0-7])\]$")
FLASH_SIGNALS = ("CS", "MOSI", "MISO", "SCLK")
EMU_SLOT_ROLES = ("boot", "classifier", "protocol")
LAYOUT_SCHEMA = "mkflash.layout/1"
# The emulator's bus row (DR 0030). A protocol's image on the row has one of
# these DR 0010 inventory profiles (its recipe) and is placed by one phase:
# the profile -> phase map is what lets the checker hold a bus-row variant
# to the same recipe as the committed image, on the map's wires.
EMU_PROFILE_PHASE = {
    "uart_tx": "uart_tx", "uart_rx": "uart_rx", "spi": "spi_transfer",
    "i2c": "i2c_transfer", "i2c_target": "i2c_transfer",
    "ps2": "ps2", "dali": "dali", "onewire": "onewire",
    "swd": "swd", "can": "can", "modbus": "modbus",
}
EMU_PHASE_PROFILE = {ph: prof for prof, ph in EMU_PROFILE_PHASE.items()}

PORTS = ("ui_in", "uo_out", "uio")
ELECTRICAL = ("input", "push_pull", "open_drain", "runtime")
RUNTIME = "runtime"

# DR 0012 pin-mode profiles (issue #155): the phases whose roles decide what
# a profile's firmware images must write to UIO_DIR / UIO_OD for the table's
# `runtime` pins, and the inventory profile of those images.
PIN_MODE_PROFILES = {
    "uart": ("uart_tx", "uart_rx"),
    "spi": ("spi_transfer",),
    "i2c": ("i2c_transfer",),
    "i2c_txn": ("i2c_txn",),
    "swd_txn": ("swd_txn",),
    "ps2": ("ps2",),
    "dali": ("dali",),
    "swd": ("swd",),
    "onewire": ("onewire",),
    "dmx512_rx": ("dmx512_rx",),
    "i2s_rx": ("i2s_rx",),
    "ws2812_rx": ("ws2812_rx",),
    "jtag": ("jtag",),
    # DR 0029 item 1 (issue #949): of the two 10BASE-T images only the TD-
    # image drives a runtime pin (`uio[0]`, push-pull); the TD+ image drives a
    # dedicated output and has no entry.
    "eth_10bt_n": ("eth_10bt",),
    # DR 0035 (issue #913): of the four low-speed USB receive images only
    # Engine 3's reporter drives runtime pins (RX_STROBE, RX_STATUS).
    "usb_ls_rx_report": ("usb_ls_rx",),
    "usb_ls_device_tx": ("usb_ls_device",),
}
# Profiles whose driven pins idle LOW, which is `uio_out`'s reset value: there
# is no idle image to write before enabling the driver (their handler requires
# the program's first `OUT UIO_OUT` to write 0).
IDLE_ZERO_PROFILES = frozenset({"usb_ls_rx_report"})
PIN_MODE_REGS = ("uio_dir", "uio_od")
# DR 0012 control registers the WCTL checks name, by index: the slice of
# `firmware/tools/asm.py`'s CTL_REGS that a `WCTL` site is matched on, with
# DR 0027's per-engine pin masks (the 10BASE-T images, issue #949).
CTL_REG_BY_INDEX = {0x00: "UIO_DIR", 0x01: "UIO_OD", 0x02: "PM_ADDR",
                    0x1A: "ENG_CTRL", 0x1B: "PIN_UO_MASK", 0x1C: "PIN_UIO_MASK"}
CTL_REG_NAMES = frozenset(CTL_REG_BY_INDEX.values())
UNUSED = "unused"
# PROG_SER / PROG_MODE are the serial program-load inputs. CRC_BYTE_SEL (an
# input) and CRC_READOUT (the eight outputs) are DR 0013 layer 1's load-phase
# CRC readout (issue #137, table roles added by #218).
LOAD_ROLES = ("PROG_SER", "PROG_MODE", "CRC_BYTE_SEL", "CRC_READOUT", "none")
LOAD_ROLE_PORT = {"PROG_SER": "ui_in", "PROG_MODE": "ui_in",
                  "CRC_BYTE_SEL": "ui_in", "CRC_READOUT": "uo_out"}

# Role classes (what the role does electrically).
DRIVE_PP = {"TX", "CS", "SCLK", "MOSI", "DIN", "IR_TX", "SWCLK", "SWDIO", "DE",
            "CAN_TXD", "BCLK", "WS", "SD", "USB_DP", "USB_DM", "TD+", "TD-",
             "CH1_STB", "CH2_STB", "CH3_STB", "L_HI_STB", "L_LO_STB", "R_HI_STB", "R_LO_STB",
             "G_STB", "R_STB", "B_STB", "RESULT_STB", "TMS", "TDI", "TCK",
             "RX_STATUS", "RX_STROBE", "DEV_DP", "DEV_DM", "CONFIGURED"} | {f"RESULT[{i}]" for i in range(8)}
DRIVE_OD = {"SCL", "SDA", "PS2_CLK", "PS2_DATA", "DQ"}
# DR 0010 can section: the CAN image's UIO_DIR scratch use (issue #450 review).
CAN_UIO_DIR_WRITE_SITES = 7
CAN_UIO_DIR_SETUP = 0x05

SAMPLE = {"MISO", "RX", "IR_RX", "SWDIO", "CAN_RXD", "RX_WS", "RX_BCLK", "RX_SD", "TDO",
          "RX_DP", "RX_DM", "DEV_DP", "DEV_DM"}

# Phase role vocabulary (the record's `phases` object must match exactly).
PHASE_VOCAB = {
    "uart_tx": {"TX"},
    "uart_rx": {"RX"},
    "uart_rx_result": {f"RESULT[{i}]" for i in range(8)},
    "spi_transfer": {"CS", "SCLK", "MOSI", "MISO"},
    "spi_result": {f"RESULT[{i}]" for i in range(8)},
    "i2c_transfer": {"SCL", "SDA"},
    "i2c_txn": {"SCL", "SDA", "RESULT_STB"} | {f"RESULT[{i}]" for i in range(8)},
    "swd_txn": {"SWCLK", "SWDIO", "RESULT_STB"} | {f"RESULT[{i}]" for i in range(8)},
    "i2c_result": {f"RESULT[{i}]" for i in range(8)},
    # Row 13 (DR 0018, issue #141): the WS2812 data line, an output only.
    "ws2812": {"DIN"},
    # Post-DR 0028 WS2812 receiver (#905): single-wire input plus one-hot
    # push-pull G/R/B byte strobes on uio and byte stream on uo_out.
    "ws2812_rx": {"RX", "G_STB", "R_STB", "B_STB"},
    "ws2812_rx_result": {f"RESULT[{i}]" for i in range(8)},
    # Row 13 stretch (DR 0018 note, issue #235): the PS/2 device's two lines.
    "ps2": {"PS2_CLK", "PS2_DATA"},
    "dali": {"TX", "RX"},
    "dali_result": {f"RESULT[{i}]" for i in range(8)},
    # Multi-protocol extra credit (issue #447): the 1-Wire master's single
    # open-drain data line, driven low and sampled high.
    "onewire": {"DQ"},
    "onewire_result": {f"RESULT[{i}]" for i in range(8)},
    # Multi-protocol extra credit (issue #445): the DMX512 transmitter's
    # line, driven push-pull through an external RS-485 transceiver.
    "dmx512": {"TX"},
    # Post-DR 0028 DMX512 receiver (issue #906): RS-485 R input on ui_in[1],
    # one-hot push-pull channel 1..3 strobes on uio[5..7], and channel bytes
    # on uo_out[7:0].
    "dmx512_rx": {"RX", "CH1_STB", "CH2_STB", "CH3_STB"},
    "dmx512_rx_result": {f"RESULT[{i}]" for i in range(8)},
    # Multi-protocol extra credit (issue #451): the I2S transmitter's three
    # lines, all driven push-pull on uo_out (no pin is read).
    "i2s": {"BCLK", "WS", "SD"},
    # Multi-protocol extra credit (issue #448): the NEC infrared
    # transmitter's carrier line (push-pull through a transistor to an IR
    # LED) and the demodulating receiver module's input.
    "nec_ir_tx": {"IR_TX"},
    "nec_ir_rx": {"IR_RX"},
    # Multi-protocol extra credit (issue #488): the NEC infrared receiver's
    # result publication, the uart_rx_result precedent (address then
    # command byte on uo_out).
    "nec_ir_rx_result": {f"RESULT[{i}]" for i in range(8)},
    # Multi-protocol extra credit (issue #452): the SWD probe's two lines.
    # SWCLK is always driven push-pull; SWDIO is driven push-pull in the
    # probe's write phases and released (sampled, with a pull-up) for the
    # target's response phases.
    "swd": {"SWCLK", "SWDIO"},
    # Multi-protocol extra credit (issue #450): the CAN 2.0A node's two
    # lines through an external transceiver. CAN_TXD (the transceiver's D
    # input) is push-pull; CAN_RXD (its R output) is an input.
    "can": {"CAN_TXD", "CAN_RXD"},
    # Multi-protocol extra credit (issue #446): the Modbus RTU server's
    # three line-side signals, all through an external RS-485
    # transceiver: the received line, the driven line, and the
    # transceiver's driver-enable (DE and /RE tied).
    "modbus": {"RX", "TX", "DE"},
    # DR 0015 P1 + P2 end-to-end: Low-Speed USB 1.1 differential transmitter
    # on dedicated push-pull outputs (USB_DP = D+, USB_DM = D-).
    "usb_ls_tx": {"USB_DP", "USB_DM"},
    # DR 0035 (issue #913): the Low-Speed USB receive-only path on the four
    # engines. The host's pair is sampled on uio[0] (D+) and uio[1] (D-);
    # Engine 3 reports bytes and verdicts on uo_out with a toggle strobe and
    # a verdict flag on uio.
    "usb_ls_rx": {"RX_DP", "RX_DM", "RX_STATUS", "RX_STROBE"},
    "usb_ls_rx_result": {f"RESULT[{i}]" for i in range(8)},
    "usb_ls_device": {"DEV_DP", "DEV_DM", "CONFIGURED"},
    # DR 0027 Engine 0 live UART host-command supervisor (issue #944):
    # Tiny Tapeout USB-UART Option B (RX = ui_in[1], TX = uo_out[0]).
    "host_supervisor": {"RX", "TX"},
    # Post-DR 0028 Philips I2S stereo receiver (issue #907): WS, BCLK, and SD
    # sampled on dedicated inputs, recovered stereo bytes on uo_out[7:0], and
    # one-hot push-pull byte strobes on uio[4..7].
    "i2s_rx": {
        "RX_WS", "RX_BCLK", "RX_SD",
        "L_HI_STB", "L_LO_STB", "R_HI_STB", "R_LO_STB",
    },
    "i2s_rx_result": {f"RESULT[{i}]" for i in range(8)},
    # Post-DR 0028 IEEE 1149.1 JTAG controller (issue #859) on the Digilent
    # 6-pin upper uio row: TMS, TDI and TCK push-pull outputs; TDO input.
    "jtag": {"TMS", "TDI", "TDO", "TCK"},
    # DR 0029 item 1 (issue #949): the 10BASE-T transmitter's differential
    # pair, two images in lockstep -- TD+ push-pull on a dedicated output
    # from Engine 0, TD- push-pull on a runtime uio pin from Engine 1.
    "eth_10bt": {"TD+", "TD-"},
}

# Extraction patterns this script implements. An inventory entry naming any
# other pattern is rejected (unsupported extraction pattern).
PATTERNS = {
    "asm_ports",            # set of OUT / IN port names used by the file
    "uart_tx_mask",         # first `LDI R1, imm` == TX bit mask; ALU mask LDIs
    "uart_rx_debug",        # every OUT UIO_OUT in uart_rx*.asm is a declared bench-debug write
    "uart_rx_mask",         # first `LDI R1, imm` == RX bit mask; ALU masks; IN/AND masks
    "nec_ir_rx_mask",       # first `LDI R1, imm` == IR_RX mask; IN/AND sample sites; computed result write
    "spi_images",           # LDI R2 -> OUT UO_OUT pin images
    "spi_miso_mask",        # IN UIO_IN ... AND Rx, Ry nearest-LDI mask
    "spi_device_pins",      # spi_device_mode{0..3}.asm: tri-state MISO on UIO_DIR, CS/MOSI/SCLK masks on UIO_IN
    "bench_spi_device",     # CS_BIT, MOSI_BIT, MISO_BIT, SCLK_BIT = n, m, k, l on uio
    "i2c_idle_start",       # first two `LDI R3, imm` before OUT UIO_OUT, R3
    "i2c_alu_masks",        # LDI Rn,imm immediately followed by AND/OR/XOR use
    "i2c_in_masks",         # IN UIO_IN ... AND Rx, Ry nearest-LDI mask
    "i2c_poll_mask",        # `LDI R3, imm` before `pollN: IN`
    "i2c_target_images",    # i2c_target.asm: idle image before the first OUT, before WCTL UIO_OD
    "i2c_target_masks",     # i2c_target.asm: every IN UIO_IN masked with the SDA mask (SCL via SHF LEFT)
    "gen_strings",          # instruction string literals of gen_i2c_sr.py
    "ws2812_din",           # first `LDI R2, imm` == DIN pin image; every OUT UO_OUT from R1/R2
    "ws2812_rx_mask",       # first `LDI R1, imm` == RX bit mask; IN/AND sample sites
    "ws2812_rx_strobes",    # G_STB / R_STB / B_STB one-hot strobes on UIO_OUT + computed G/R/B OUT UO_OUT
    "i2s_images",           # i2s_tx.asm: OUT UO_OUT only from R1; ALU-mask LDIs are the table's SD/BCLK/WS masks (or the PM_ADDR wrap constant); R1 images are 0 / WS / SD
    "bench_i2s",            # BCLK_PIN, BCLK_BIT / WS_PIN, WS_BIT / SD_PIN, SD_BIT = "port", n
    "i2s_rx_masks",         # i2s_rx.asm: first LDI R1 == RX_BCLK mask (preserved); ALU-mask LDIs and IN UI_IN -> AND masks in {RX_WS, RX_BCLK, RX_SD}, all three sampled
    "i2s_rx_strobes",       # i2s_rx.asm: OUT UIO_OUT writes 0 or one-hot (L_HI_STB, L_LO_STB, R_HI_STB, R_LO_STB) in order; >= 4 computed OUT UO_OUT byte writes
    "bench_i2s_rx",         # WS_PIN/BIT, BCLK_PIN/BIT, SD_PIN/BIT + L_HI_STB_BIT..R_LO_STB_BIT on uio
    "bench_uart_tx",        # TX_PIN, TX_BIT = "port", n
    "bench_dmx512_rx",      # RX_PIN, RX_BIT = "port", n; CH1_STB_BIT, CH2_STB_BIT, CH3_STB_BIT = n, m, k
    "dmx512_rx_mask",       # first `LDI R1, imm` == RX bit mask; IN/AND sample sites
    "dmx512_rx_strobes",    # CH1_STB / CH2_STB / CH3_STB one-hot strobes on UIO_OUT + computed CH1..3 OUT UO_OUT
    "bench_nec_ir_rx",      # RX_PIN, RX_BIT = "port", n
    "bench_ws2812",         # DIN_PIN, DIN_BIT = "port", n
    "bench_ws2812_rx",      # RX_PIN, RX_BIT = "port", n; G_STB_BIT, R_STB_BIT, B_STB_BIT = n, m, k
    "ps2_images",           # ps2_device.asm: release images, CLK mask, DATA images, bit moves, UIO_OD value
    "ps2_shifts",           # ps2_device.asm: the shift recipe after each IN UIO_IN
    "ps2_host_images",      # ps2_host.asm: 4 open-drain images in R3, CLK mask in R2, bit moves, UIO_OD value
    "ps2_host_shifts",      # ps2_host.asm: CLK-alone and DATA-alone shift recipes after each IN UIO_IN
    "dali_levels",          # TX pin images, RX shift and mask
    "bench_dali",           # TX_BIT, RX_BIT = n, m
    "bench_ps2",            # CLK_BIT, DATA_BIT = n, m
    "swd_images",           # swd_probe.asm: preloaded image pair, per-bit images, UIO_DIR values, no UIO_OD
    "swd_sample",           # swd_probe.asm: each IN UIO_IN followed by AND Rx, R0 (the SWDIO mask)
    "bench_swd",            # SWCLK_BIT, SWDIO_BIT = n, m
    "modbus_images",        # modbus_rtu.asm: RX mask LDI, IN/AND sample
                            #  sites, and role-clean uo_out images
    "bench_modbus",         # RX_BIT / TX_BIT / DE_BIT = n
    "can_images",           # can_2a.asm: pin images from LINE_OUT pairs/status words
    "can_sample",           # can_2a.asm: each IN UI_IN followed by AND Rx, R3 (the RXD mask)
    "bench_can",            # TX_PIN/TX_BIT + RX_BIT = port, n, n
    "usb_ls_images",        # usb_ls_tx.asm: Low-Speed idle-J, LINE_OUT pair, SE0, LINE_CFG polarity
    "bench_usb_ls",         # DP_PIN/DP_BIT + DM_PIN/DM_BIT = "port", n
    "usb_ls_device_handoff", "usb_ls_device_drive", "bench_usb_ls_device", "bench_usb_ls_device_hdl",
    "usb_ls_rx_handoff",    # usb_ls_rx_e0: PIN_UIO_MASK = STROBE|STATUS, PIN_UO_MASK = 0xFF, no IN/OUT/pin mode
    "usb_ls_rx_pair",       # usb_ls_rx_e1: R3/R2/R1 = DP|DM / DP (K) / DM (J); each IN UIO_IN is followed by AND Rx, R3
    "usb_ls_rx_nopins",     # usb_ls_rx_e2: no IN, OUT, pin mask or pin mode
    "usb_ls_rx_report_images", # usb_ls_rx_e3: UIO_DIR = STROBE|STATUS, first OUT UIO_OUT writes 0, strobe = status mask << 1
    "bench_usb_ls_rx",      # one `<ROLE>_BIT = n` line each for RX_DP, RX_DM, RX_STROBE, RX_STATUS
    "jtag_images",          # jtag_probe.asm: idle TMS preload, UIO_DIR=TMS|TDI|TCK, no UIO_OD, output images within TMS|TDI|TCK
    "jtag_sample",          # jtag_probe.asm: each IN UIO_IN masked immediately by AND Rx, R0 with R0 == TDO mask
    "bench_jtag",           # TMS_BIT, TDI_BIT, TDO_BIT, TCK_BIT = n0, n1, n2, n3
    "host_supervisor_link", # host_supervisor.asm: TX idle/start/data/stop on TX mask, RX poll+shift on RX mask, TX pin guard, no UIO_DIR/UIO_OD
    "bench_host_supervisor",# RX_PIN/RX_BIT + TX_PIN/TX_BIT = "port", n
    "eth_10bt_p_images",    # eth_10bt_p.asm: every OUT UO_OUT from R0/R1; PIN_UO_MASK / PIN_UIO_MASK are the TD+ / TD- masks; no pin-mode register
    "eth_10bt_n_images",    # eth_10bt_n.asm: every OUT UIO_OUT from R0/R1; no UIO_OD (UIO_DIR = 0x01 by runtime_pin_mode)
    "bench_eth_10bt",       # P_PIN/P_BIT + N_PIN/N_BIT = "port", n
    "onewire_images",       # onewire_{master,device}.asm: every LDI -> OUT UIO_OUT pin image is 0 or the DQ mask
    "onewire_in_mask",      # onewire_{master,device}.asm: each IN UIO_IN sample is masked with the DQ bit
    "onewire_device",       # onewire_device.asm: bus responder drives DQ alone (forbids UO_OUT result port)
    "bench_onewire",        # DQ_BIT = n; pads calls name DQ_BIT; no uio_in writes
    "bench_spi_consts",     # CS/SCLK/MOSI/MISO constants and capture ports
    "bench_i2c_consts",     # SCL/SDA constants, LINE_PIN, CAPTURE_SPECS, i2c_board(scl=, sda=), pad calls
    "bench_i2c_sr_consts",  # imports from test_firmware_i2c, pad calls by named bit, no uio_in write
    "bench_load_pins",      # load_program ui_in MODE / serial assignments
    "top_load_wiring",      # .mode_pin(ui_in[n]) / .serial_in(ui_in[n])
    "top_uio_oe",           # assign uio_oe = <literal | DR 0008 mask | DR 0012 pin-mode rule>;
    "top_port_passthrough", # .port_*(whole-port) connections; uo_out may pass through
                            # DR 0013's `run_phase ? <core net> : <load CRC>` mux
    "core_uio_out_reset",   # port_uio_out reset literal
    "isa_port_table",       # firmware/tools/asm.py PORTS codes
    "info_pinout",          # info.yaml pinout block
    "supervisor_flash_pins", # supervisor.asm: flash CS/MOSI/SCLK UIO_DIR 0x0B -> 0x00, MISO mask, PIN_UIO_MASK 0x00/bus row
    "uart_row_masks",       # uart_peer/uart_sender.asm: IN/AND RXD masks, TXD images, WCTL UIO_DIR, on DR 0030's wires
    "classifier_bus_listen", # classify_*.asm: passive unknown-bus listener on UIO_IN & 0xF0, zero UIO_DIR/UIO_OD, MBOX -> Engine 0
}

# Bench-debug writes a profile may make that are NOT pin roles. The table's
# optional `bench_debug` block declares the bit of each; nothing else may be
# written to that port by the profile.
BENCH_DEBUG_VOCAB = {"uart_rx": {"SAMPLE_MARK", "FRAME_ERROR"}}

# Inventory profiles whose source file is a metadata document (DR 0010's `info`
# profile reads `info.yaml`) rather than firmware, a bench script or RTL:
# `run_inventory` reports a missing file for one of these on
# `metadata-capability`, and for every other profile on
# `concrete-firmware-bench`. Classify each new `prof_*` handler's profile here
# (metadata) or leave it out (concrete); the test suite's `structure:` case
# fails while a handler's classification is undecided.
METADATA_PROFILES = frozenset({"info"})

#: Fewest masked pin samples `prof_i2c_target` accepts (see the check site).
I2C_TARGET_MIN_SAMPLES = 24

ISA_PORT_CODES = {"UI_IN": 0, "UIO_IN": 1, "UO_OUT": 2, "UIO_OUT": 3}
PORT_ASM = {
    ("ui_in", "in"): "UI_IN",
    ("uio", "in"): "UIO_IN",
    ("uo_out", "out"): "UO_OUT",
    ("uio", "out"): "UIO_OUT",
}


class Layer:
    """One reported result: a name, a list of failure diagnostics, notes."""

    def __init__(self, name: str):
        self.name = name
        self.errors: list[str] = []
        self.notes: list[str] = []
        self.sites = 0

    def err(self, msg: str) -> None:
        self.errors.append(msg)

    @property
    def ok(self) -> bool:
        return not self.errors


def ctl_reg_name(tok: str) -> str | None:
    """The canonical DR 0012 name of a `WCTL` control-register operand, or
    `None` when it is none of `CTL_REG_NAMES`: the name in any case, or its
    index as a `0x`-hex or a decimal literal -- the spellings
    `firmware/tools/asm.py:_parse_ctl` assembles to the same word."""
    name = tok.upper()
    if name in CTL_REG_NAMES:
        return name
    try:
        if name.startswith("0X"):
            idx = int(name, 16)
        elif name.isdigit():
            idx = int(name, 10)
        else:
            return None
    except ValueError:  # a bare `0x`, or a digit int() cannot read
        return None
    return CTL_REG_BY_INDEX.get(idx)


def format_instr(instr: dict) -> str:
    """Render an extracted instruction with the operand spellings from its source."""
    return f"{instr['m']} {', '.join(instr['raw_ops'])}"


def adjacent_pairs(ins: list[dict]) -> list[tuple[dict, dict]]:
    """Each instruction and the next one when nothing unmodeled sits between
    them (issue #662): the only pairs an "immediately followed by" pattern
    may count. `parse_lines` drops the unmodeled instructions, so zipping the
    list against its own tail would read across one."""
    return [(a, b) for a, b in zip(ins, ins[1:]) if not b["gap"]]


def sample_masks(c: Layer, rel: str, ins: list[dict], port: str, mask_reg: str, why: str) -> None:
    """The swd/can sample rule, once (issues #662/#664/#669): every `IN Rx,
    <port>` is one site, and it is a masked sample only when the instruction
    immediately after it -- paired by `adjacent_pairs`, so an unmodeled slot in
    between breaks the pair -- is `AND Rx, <mask_reg>`. `why` names the mask
    register's value for the diagnostic."""
    after = {id(a): b for a, b in adjacent_pairs(ins)}
    for i in ins:
        if not (i["m"] == "IN" and i["ops"][1] == port):
            continue
        c.sites += 1
        nxt = after.get(id(i))
        if not (nxt and nxt["m"] == "AND" and nxt["ops"][0] == i["ops"][0]
                and nxt["ops"][1] == mask_reg):
            c.err(f"{rel}:{i['no']}: IN {port} must be followed by "
                  f"AND {i['raw_ops'][0]}, {mask_reg} ({why}) "
                  "to isolate the sampled bit")


class Checker:
    def __init__(self, root: Path, record: str, emulator_record: str | None = None):
        self.root = root
        self.record = record
        self.emulator_record_path = emulator_record
        self.schema = Layer("schema")
        self.meta = Layer("metadata-capability")
        self.concrete = Layer("concrete-firmware-bench")
        self.emu = Layer("emulator-map")
        self.unwired: list[str] = []
        self.uart_rx_debug: dict[str, set[int]] = {}  # file -> values written to UIO_OUT
        self.table: dict | None = None
        self.pins: dict[tuple[str, int], dict] = {}
        self._cache: dict[str, str | None] = {}
        # Filled by the schema layer (load_table -> validate_table -> validate_*),
        # read by the inventory and implementation layers. Declared here so every
        # reader sees the same pre-`run()` defaults instead of an AttributeError.
        self.od_mask = 0
        self.pp_mask = 0
        self.pin_modes: dict[str, dict[str, int]] = {}
        self.inv: dict[str, dict] = {}
        self.debug_bits: dict[str, dict[str, int]] = {}
        # DR 0030's emulator map, and what the layer derives from it: the bus
        # wires, each protocol's phase -> role -> wire, the pin-mode values
        # those imply per phase, the variant matrix of the committed programs
        # and the flash layout's slots.
        self.emu_table: dict | None = None
        self.emu_wires: dict[str, tuple[str, int]] = {}
        self.emu_protocols: dict[str, dict[str, dict[str, str]]] = {}
        self.emu_modes: dict[str, dict[str, int]] = {}
        self.emu_debug: dict[str, dict[str, int]] = {}
        self.emu_matrix: dict[str, dict] = {}
        self.emu_slots: list[dict] = []
        # Filled by the concrete layer (run_inventory -> prof_top / prof_core),
        # read by the implementation layer.
        self.core_text: str | None = None
        self.uio_oe_expr: str | None = None
        self.uio_out_expr: str | None = None
        self.uio_out_reset: int | None = None

    # ------------------------------------------------------------ file access
    def read(self, rel: str, layer: Layer) -> str | None:
        if rel not in self._cache:
            p = self.root / rel
            self._cache[rel] = p.read_text(encoding="utf-8") if p.is_file() else None
        text = self._cache[rel]
        if text is None:
            layer.err(f"{rel}: missing source file (listed in the inventory)")
        return text

    # ----------------------------------------------------------------- schema
    def load_table(self) -> bool:
        s = self.schema
        text = self.read(self.record, s)
        if text is None:
            return False
        found = TABLE_FENCE_RE.findall(text)
        if len(found) != 1:
            s.err(
                f"{self.record}: expected exactly one ```json pin-roles fenced "
                f"table, found {len(found)}"
            )
            return False
        try:
            self.table = json.loads(found[0])
        except json.JSONDecodeError as exc:
            s.err(f"{self.record}: pin-roles table is not valid JSON: {exc}")
            return False
        return self.validate_table()

    def validate_table(self) -> bool:
        s, t = self.schema, self.table
        assert t is not None
        for key in ("schema", "open_drain_mask", "push_pull_mask", "phases", "pins", "inventory"):
            if key not in t:
                s.err(f"table: missing top-level key {key!r}")
        if s.errors:
            return False
        phases = t["phases"]
        if set(phases) != set(PHASE_VOCAB):
            s.err(f"table.phases: keys {sorted(phases)} != {sorted(PHASE_VOCAB)}")
        else:
            for ph in PHASE_VOCAB:
                roles = phases[ph]
                if not isinstance(roles, list) or len(set(roles)) != len(roles):
                    s.err(f"table.phases.{ph}: must be a list of distinct roles")
                    continue
                if set(roles) != PHASE_VOCAB[ph]:
                    s.err(
                        f"table.phases.{ph}: roles {sorted(roles)} != the "
                        f"supported vocabulary {sorted(PHASE_VOCAB[ph])}"
                    )

        seen: dict[tuple[str, int], dict] = {}
        for i, pin in enumerate(t["pins"]):
            where = f"table.pins[{i}]"
            for key in ("pin", "port", "bit", "electrical_role", "load_role",
                        "metadata_class", "protocol_roles", "shared_pin_rationale"):
                if key not in pin:
                    s.err(f"{where}: missing key {key!r}")
            if any(k not in pin for k in ("port", "bit", "electrical_role", "protocol_roles")):
                continue
            port, bit = pin["port"], pin["bit"]
            if port not in PORTS:
                s.err(f"{where}: unknown port {port!r} (expected one of {PORTS})")
                continue
            if not isinstance(bit, int) or isinstance(bit, bool) or not 0 <= bit <= 7:
                s.err(f"{where}: bit {bit!r} out of range 0..7")
                continue
            label = f"{port}[{bit}]"
            if pin.get("pin") != label:
                s.err(f"{where}: pin name {pin.get('pin')!r} != {label!r}")
            if (port, bit) in seen:
                s.err(f"{where}: duplicate entry for {label}")
                continue
            seen[(port, bit)] = pin
            if pin["electrical_role"] not in ELECTRICAL:
                s.err(f"{label}: unknown electrical_role {pin['electrical_role']!r}")
            if pin.get("load_role") not in LOAD_ROLES:
                s.err(f"{label}: unknown load_role {pin.get('load_role')!r}")
            if pin.get("metadata_class") != "generic_isa_capability":
                s.err(f"{label}: metadata_class must be 'generic_isa_capability'")
            pr = pin["protocol_roles"]
            if set(pr) != set(PHASE_VOCAB):
                s.err(f"{label}: protocol_roles keys {sorted(pr)} != {sorted(PHASE_VOCAB)}")
        for port in PORTS:
            for bit in range(8):
                if (port, bit) not in seen:
                    s.err(f"table: missing pin {port}[{bit}]")
        if len(t["pins"]) != 24:
            s.err(f"table.pins: {len(t['pins'])} entries, expected exactly 24")
        if s.errors:
            return False
        self.pins = seen
        self.validate_roles()
        self.validate_masks()
        self.validate_pin_modes()
        self.validate_inventory()
        self.validate_bench_debug()
        return s.ok

    def validate_bench_debug(self) -> None:
        """`bench_debug` declares writes that are NOT pin roles but that a
        profile must still account for bit by bit. Only `uart_rx` has any."""
        s = self.schema
        self.debug_bits = {}
        bd = self.table.get("bench_debug", {})
        if not isinstance(bd, dict) or set(bd) - set(BENCH_DEBUG_VOCAB):
            s.err(f"table.bench_debug: keys must be a subset of {sorted(BENCH_DEBUG_VOCAB)}")
            return
        for prof, ent in bd.items():
            where = f"table.bench_debug.{prof}"
            bits = ent.get("bits") if isinstance(ent, dict) else None
            if not isinstance(ent, dict) or ent.get("port") != "uio" or not isinstance(bits, dict):
                s.err(f"{where}: must be {{\"port\": \"uio\", \"bits\": {{name: bit}}}}")
                continue
            if set(bits) != BENCH_DEBUG_VOCAB[prof]:
                s.err(f"{where}.bits: names {sorted(bits)} != {sorted(BENCH_DEBUG_VOCAB[prof])}")
                continue
            vals = list(bits.values())
            if any(not isinstance(b, int) or isinstance(b, bool) or not 0 <= b <= 7 for b in vals) \
                    or len(set(vals)) != len(vals):
                s.err(f"{where}.bits: each bit must be a distinct integer 0..7")
                continue
            self.debug_bits[prof] = dict(bits)

    def validate_roles(self) -> None:
        s = self.schema
        for (port, bit), pin in sorted(self.pins.items()):
            label = f"{port}[{bit}]"
            el = pin["electrical_role"]
            runtime = el == RUNTIME
            # electrical role vs port
            if runtime and port != "uio":
                s.err(f"{label}: electrical_role runtime (DR 0012 pin mode) exists only on uio")
                continue
            if port == "ui_in" and el != "input":
                s.err(f"{label}: dedicated input cannot be {el}")
            if port == "uo_out" and el != "push_pull":
                s.err(f"{label}: dedicated output must be push_pull, not {el}")
            driving = set()
            for ph, role in pin["protocol_roles"].items():
                if role == UNUSED:
                    continue
                if ph in PHASE_VOCAB and role not in PHASE_VOCAB[ph]:
                    s.err(f"{label}: role {role!r} not in phase {ph} vocabulary")
                    continue
                if role in DRIVE_PP:
                    driving.add("push_pull")
                    if port == "ui_in":
                        s.err(f"{label}: output role {role} on a dedicated input")
                    if el != "push_pull" and not runtime:
                        s.err(f"{label}: {role} ({ph}) needs push_pull, table says {el}")
                elif role in DRIVE_OD:
                    driving.add("open_drain")
                    if port != "uio":
                        s.err(f"{label}: open-drain role {role} must sit on uio")
                    if el != "open_drain" and not runtime:
                        s.err(f"{label}: {role} ({ph}) needs open_drain, table says {el}")
                elif role in SAMPLE:
                    if port == "uo_out":
                        s.err(f"{label}: input role {role} on a dedicated output")
            kinds = driving
            if len(kinds) > 1 and not runtime:
                s.err(f"{label}: contradictory driven roles across phases: {sorted(kinds)}")
            if len(kinds) > 1 and runtime and not str(pin["shared_pin_rationale"]).strip():
                s.err(f"{label}: runtime pin is {' and '.join(sorted(kinds))} in different "
                      f"phases but has no shared_pin_rationale")
            if pin["load_role"] != "none" and port != LOAD_ROLE_PORT[pin["load_role"]]:
                s.err(f"{label}: load role {pin['load_role']} must be on "
                      f"{LOAD_ROLE_PORT[pin['load_role']]}")
            sampled = any(r in SAMPLE for r in pin["protocol_roles"].values())
            if sampled and el != "input" and not driving and not runtime:
                s.err(f"{label}: sampled-only role needs electrical_role input, table says {el}")
            if sampled and driving and not str(pin["shared_pin_rationale"]).strip():
                s.err(f"{label}: input role shares a driven pad but has no shared_pin_rationale")
            if el != "input" and not driving:
                s.err(f"{label}: electrical_role {el} with no driving protocol role")
        # every phase role placed exactly once
        for ph, roles in self.table["phases"].items():
            placed: dict[str, list[str]] = {}
            for (port, bit), pin in self.pins.items():
                role = pin["protocol_roles"].get(ph, UNUSED)
                if role != UNUSED:
                    placed.setdefault(role, []).append(f"{port}[{bit}]")
            for role in roles:
                where = placed.get(role, [])
                if len(where) != 1:
                    s.err(f"phase {ph}: role {role} placed on {where or 'no pin'}, expected exactly one")
            for role in placed:
                if role not in roles:
                    s.err(f"phase {ph}: role {role} placed but not declared in table.phases")
            for r, where in placed.items():
                if r.startswith("RESULT[") and where != [f"uo_out[{r[7]}]"]:
                    s.err(f"phase {ph}: {r} must sit on uo_out[{r[7]}], found {where}")
        placed_loads: dict[str, list[str]] = {}
        for k, p in self.pins.items():
            if p["load_role"] != "none":
                placed_loads.setdefault(p["load_role"], []).append(f"{k[0]}[{k[1]}]")
        for role in ("PROG_SER", "PROG_MODE"):
            if len(placed_loads.get(role, [])) != 1:
                s.err(f"load role {role} placed on {placed_loads.get(role) or 'no pin'}; "
                      f"need exactly one pin")
        # the readout is all-or-nothing: one byte-select pin and the whole uo_out bus
        readout = sorted(placed_loads.get("CRC_READOUT", []))
        sel = placed_loads.get("CRC_BYTE_SEL", [])
        if readout != sorted(f"uo_out[{b}]" for b in range(8)) and readout:
            s.err(f"load role CRC_READOUT placed on {readout}; need all of uo_out[7:0] or none")
        if bool(readout) != bool(sel) or len(sel) > 1:
            s.err(f"load roles CRC_READOUT {readout or 'none'} and CRC_BYTE_SEL {sel or 'none'}; "
                  f"need the whole readout with exactly one byte-select pin, or neither")

    def validate_masks(self) -> None:
        s = self.schema
        od = pp = 0
        for (port, bit), pin in self.pins.items():
            if port != "uio":
                continue
            if pin["electrical_role"] == "open_drain":
                od |= 1 << bit
            elif pin["electrical_role"] == "push_pull":
                pp |= 1 << bit
        for name, derived in (("open_drain_mask", od), ("push_pull_mask", pp)):
            try:
                declared = int(self.table[name], 0)
            except (TypeError, ValueError):
                s.err(f"table.{name}: {self.table[name]!r} is not an integer literal")
                continue
            if declared != derived:
                s.err(
                    f"table.{name} 0x{declared:02X} != 0x{derived:02X} derived "
                    f"from the per-pin electrical roles on uio"
                )
        self.od_mask, self.pp_mask = od, pp

    def derived_pin_modes(self) -> dict[str, dict[str, int]]:
        """Per profile, the UIO_DIR / UIO_OD values its images must write:
        a runtime pin's bit is set in UIO_DIR where the profile's phases
        give it a push-pull role and in UIO_OD where they give it an
        open-drain role (DR 0012; issue #155)."""
        out = {}
        for prof, phases in PIN_MODE_PROFILES.items():
            d = o = 0
            for (port, bit), pin in self.pins.items():
                if pin["electrical_role"] != RUNTIME:
                    continue
                for ph in phases:
                    role = pin["protocol_roles"].get(ph, UNUSED)
                    if role in DRIVE_PP:
                        d |= 1 << bit
                    elif role in DRIVE_OD:
                        o |= 1 << bit
            out[prof] = {"uio_dir": d, "uio_od": o}
        return out

    def validate_pin_modes(self) -> None:
        """`pin_modes` declares, per profile, the DR 0012 pin-mode register
        values; they must equal what the runtime pins' roles derive."""
        s = self.schema
        self.pin_modes = self.derived_pin_modes()
        has_runtime = any(p["electrical_role"] == RUNTIME for p in self.pins.values())
        pm = self.table.get("pin_modes")
        if pm is None:
            if has_runtime:
                s.err("table: runtime pins need a top-level `pin_modes` object (DR 0012)")
            return
        if not isinstance(pm, dict) or set(pm) != set(PIN_MODE_PROFILES):
            s.err(f"table.pin_modes: keys must be exactly {sorted(PIN_MODE_PROFILES)}")
            return
        for prof in PIN_MODE_PROFILES:
            ent = pm[prof]
            if not isinstance(ent, dict) or set(ent) != set(PIN_MODE_REGS):
                s.err(f"table.pin_modes.{prof}: must be {{\"uio_dir\": ..., \"uio_od\": ...}}")
                continue
            for reg in PIN_MODE_REGS:
                try:
                    declared = int(ent[reg], 0)
                except (TypeError, ValueError):
                    s.err(f"table.pin_modes.{prof}.{reg}: {ent[reg]!r} is not an integer literal")
                    continue
                derived = self.pin_modes[prof][reg]
                if declared != derived:
                    s.err(f"table.pin_modes.{prof}.{reg} 0x{declared:02X} != 0x{derived:02X} "
                          f"derived from the runtime pins' {prof} roles")

    def validate_inventory(self) -> None:
        s = self.schema
        self.inv = {}
        for i, ent in enumerate(self.table["inventory"]):
            if self.inventory_entry(ent, f"table.inventory[{i}]", s):
                self.inv[ent["file"]] = ent
        self.merge_emulator_inventory()
        asm_dir = self.root / "firmware" / "asm"
        if asm_dir.is_dir():
            for f in sorted(asm_dir.glob("*.asm")):
                rel = f"firmware/asm/{f.name}"
                if rel not in self.inv:
                    s.err(
                        f"{rel}: committed firmware file is not in the inventory "
                        f"(add it with its pin-role patterns; do not claim coverage "
                        f"for files not on this tree)"
                    )
        for rel in self.inv:
            if not (self.root / rel).is_file():
                s.err(f"{rel}: inventory lists a file that is not on this tree")

    def inventory_entry(self, ent, where: str, layer: Layer) -> bool:
        """One inventory row of either table: well formed, its extraction
        patterns implemented, not listed twice. `run_inventory` reads the
        row, so `patterns` must be a list and `profile` a string."""
        if not isinstance(ent, dict) or "file" not in ent or "patterns" not in ent or "profile" not in ent:
            layer.err(f"{where}: needs file, profile, patterns")
            return False
        if not isinstance(ent["patterns"], list) or not isinstance(ent["profile"], str):
            layer.err(f"{where}: patterns must be a list and profile a string")
            return False
        if ent["file"] in self.inv:
            layer.err(f"{where}: duplicate inventory file {ent['file']}")
            return False
        for pat in ent["patterns"]:
            if pat not in PATTERNS:
                layer.err(f"{where} ({ent['file']}): unsupported extraction pattern {pat!r}")
        return True

    # -------------------------------------------------------- emulator (0030)
    def load_emulator(self) -> None:
        """Read DR 0030's `json emulator-map` table, when one is checked."""
        e = self.emu
        self.emu_table = None
        if self.emulator_record_path is None:
            e.notes.append("not checked: no emulator record was given (--emulator-record)")
            return
        text = self.read(self.emulator_record_path, e)
        if text is None:
            return
        found = EMULATOR_FENCE_RE.findall(text)
        if len(found) != 1:
            e.err(f"{self.emulator_record_path}: expected exactly one ```json emulator-map "
                  f"fenced table, found {len(found)}")
            return
        try:
            self.emu_table = json.loads(found[0])
        except json.JSONDecodeError as exc:
            e.err(f"{self.emulator_record_path}: emulator-map table is not valid JSON: {exc}")
            return
        if not isinstance(self.emu_table, dict):
            e.err(f"{self.emulator_record_path}: emulator-map table must be a JSON object")
            self.emu_table = None
            return
        self.derive_emulator()

    @staticmethod
    def pin_label(label) -> tuple[str, int] | None:
        m = PIN_LABEL_RE.match(label) if isinstance(label, str) else None
        return (m.group(1), int(m.group(2))) if m else None

    def derive_emulator(self) -> None:
        """The map's wires, each protocol's phase -> role -> wire, and the
        UIO_DIR / UIO_OD values those roles imply per phase (a push-pull role
        sets the wire's UIO_DIR bit, an open-drain role its UIO_OD bit)."""
        t = self.emu_table
        self.emu_wires, self.emu_protocols, self.emu_modes = {}, {}, {}
        self.emu_debug = {}
        bus, protos = t.get("bus"), t.get("protocols")
        if isinstance(bus, dict) and isinstance(bus.get("wires"), dict):
            wires = {w: self.pin_label(p) for w, p in bus["wires"].items()}
            self.emu_wires = {w: p for w, p in wires.items() if p}
        debug = t.get("bench_debug")
        if isinstance(debug, dict):
            # the shape `emu_bench_debug` validates; only whole rows are read here
            self.emu_debug = {prof: {n: b for n, b in ent["bits"].items() if isinstance(b, int)}
                              for prof, ent in debug.items()
                              if isinstance(ent, dict) and ent.get("port") == "uio" and isinstance(ent.get("bits"), dict)}
        if not isinstance(protos, dict):
            return
        for name, phases in protos.items():
            if not isinstance(phases, dict):
                continue
            self.emu_protocols[name] = {}
            for phase, roles in phases.items():
                if phase in PHASE_VOCAB and isinstance(roles, dict):
                    self.emu_protocols[name][phase] = dict(roles)
                    d = o = 0
                    for role, wire in roles.items():
                        pin = self.emu_wires.get(wire)
                        if pin is None:
                            continue
                        if role in DRIVE_PP:
                            d |= 1 << pin[1]
                        elif role in DRIVE_OD:
                            o |= 1 << pin[1]
                    self.emu_modes[phase] = {"uio_dir": d, "uio_od": o}

    def merge_emulator_inventory(self) -> None:
        """The emulator record's `inventory` rows join DR 0010's: a committed
        `firmware/asm/*.asm` file listed in either is inventoried. A row with
        an `on` key is an emulator image or bench, held to the map's wires for
        that protocol by `run_inventory`."""
        e, t = self.emu, self.emu_table
        rows = (t or {}).get("inventory", [])
        if t is not None and not isinstance(rows, list):
            e.err("emulator-map: `inventory` must be a list")
            rows = []
        for i, ent in enumerate(rows):
            where = f"emulator-map.inventory[{i}]"
            if not self.inventory_entry(ent, where, e):
                continue
            if "on" in ent and ent["on"] not in self.emu_protocols:
                e.err(f"{where} ({ent['file']}): on {ent['on']!r} is not a protocol of the "
                      "emulator map")
                continue
            self.inv[ent["file"]] = ent

    @contextmanager
    def on_map(self, protocol: str):
        """While held, DR 0010's pin lookups answer with `protocol`'s roles on
        the emulator map's wires, so a profile handler checks a bus-row image
        or bench with the recipe it applies to the committed one."""
        saved, saved_debug = self.pins, self.debug_bits
        pins = {k: {**p, "protocol_roles": dict(p["protocol_roles"])} for k, p in self.pins.items()}
        for phase, roles in self.emu_protocols[protocol].items():
            for role, wire in roles.items():
                for p in pins.values():
                    if p["protocol_roles"].get(phase) == role:
                        p["protocol_roles"][phase] = UNUSED
                pins[self.emu_wires[wire]]["protocol_roles"][phase] = role
        self.pins = pins
        self.debug_bits = {ph: b for ph, b in self.emu_debug.items() if ph in self.emu_protocols[protocol]}
        try:
            yield
        finally:
            self.pins, self.debug_bits = saved, saved_debug

    # -------------------------------------------------------------- pin lookup
    def role_pin(self, phase: str, role: str) -> tuple[str, int] | None:
        for (port, bit), pin in self.pins.items():
            if pin["protocol_roles"].get(phase) == role:
                return port, bit
        return None

    def mask_of(self, phase: str, role: str) -> int:
        pb = self.role_pin(phase, role)
        return 0 if pb is None else 1 << pb[1]

    # --------------------------------------------------------- asm extraction
    INSTR_RE = re.compile(r"^\s*(?:(\w+):)?\s*([A-Za-z]+)\s+(.*?)\s*$")
    MNEM = {"LDI": 2, "MOV": 2, "IN": 2, "OUT": 2, "AND": 2, "OR": 2, "XOR": 2,
            "ADD": 2, "SUB": 2, "SHF": 2,
            "WCTL": 2, "RCTL": 2}  # DR 0012 control space (issue #135)
    WRITES = {"LDI", "MOV", "IN", "AND", "OR", "XOR", "ADD", "SUB", "SHF", "RCTL"}

    # ISA instructions the checker does not model. They still occupy a slot,
    # so one between two modeled instructions breaks their adjacency.
    UNMODELED = {"NOP", "WAIT", "JMP", "BZ", "BNZ", "HALT"}
    BARE_RE = re.compile(r"^\s*(?:\w+:)?\s*([A-Za-z]+)\s*$")
    # gen_i2c_sr.py's timing placeholder: `phase()` replaces every `WAIT*`
    # (optionally tagged) by a real WAIT before assembly, so it is a slot too.
    WAIT_STAR_RE = re.compile(r"^\s*(?:\w+:)?\s*WAIT\*", re.I)

    def parse_lines(self, lines) -> list[dict]:
        out = []
        gap = False  # an unmodeled instruction sits before the next modeled one
        for no, raw in lines:
            line = raw.split(";", 1)[0]
            m = self.INSTR_RE.match(line)
            if not m:
                bare = self.BARE_RE.match(line)
                if ((bare and bare.group(1).upper() in self.UNMODELED)
                        or self.WAIT_STAR_RE.match(line)):
                    gap = True
                continue
            label, mnem, rest = m.group(1), m.group(2).upper(), m.group(3)
            if mnem not in self.MNEM:
                if mnem in self.UNMODELED:
                    gap = True
                continue
            raw_ops = [o.strip() for o in rest.split(",")]
            if len(raw_ops) != self.MNEM[mnem]:
                continue  # prose that starts with a mnemonic, not an instruction
            if not all(re.fullmatch(r"\w+", o) for o in raw_ops):
                gap = True  # a slot the checker cannot read, e.g. `LDI R0, 0x%02X`
                continue
            # Compare ISA registers, IN/OUT ports and the SHF direction case-insensitively.
            # Other operands keep their spelling, and raw_ops is for diagnostics.
            ops = [o.upper() if o in ("r0", "r1", "r2", "r3") else o for o in raw_ops]
            if mnem == "IN":
                ops[1] = ops[1].upper()
            elif mnem == "OUT":
                ops[0] = ops[0].upper()
            elif mnem == "SHF":
                ops[1] = ops[1].upper()
            out.append({"no": no, "label": label, "m": mnem, "ops": ops, "raw_ops": raw_ops,
                        "gap": gap})
            gap = False
        return out

    @staticmethod
    def imm(tok: str) -> int | None:
        try:
            return int(tok, 0)
        except ValueError:
            return None

    def asm_instrs(self, text: str) -> list[dict]:
        return self.parse_lines(enumerate(text.splitlines(), 1))

    @staticmethod
    def string_exprs(tree: ast.AST):
        """Every complete string expression in `tree`, each once (issue #721):
        a string literal, or a whole f-string. The literal fragments of an
        f-string are parts of that one string, not strings of their own; an
        expression interpolated into it is visited, since a string inside one
        is a string of its own. A format specifier is text of the same string:
        its own `JoinedStr` is skipped, and only the expressions inside a
        dynamic specifier (`{x:{width}}`) are visited."""
        stack = [tree]
        while stack:
            node = stack.pop()
            if isinstance(node, ast.JoinedStr):
                yield node
                stack.extend(v for v in node.values if isinstance(v, ast.FormattedValue))
            elif isinstance(node, ast.FormattedValue):
                stack.append(node.value)
                if node.format_spec is not None:
                    stack.extend(v for v in node.format_spec.values
                                 if isinstance(v, ast.FormattedValue))
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                yield node
            else:
                stack.extend(ast.iter_child_nodes(node))

    def gen_instrs(self, text: str) -> list[dict]:
        pieces = []
        for node in self.string_exprs(ast.parse(text)):
            if isinstance(node, ast.JoinedStr):
                s = "".join(
                    v.value if isinstance(v, ast.Constant) else "0" for v in node.values
                )
            else:
                s = node.value
            pieces.append((node.lineno, node.col_offset, s))
        pieces.sort()
        lines = []
        for no, _col, s in pieces:
            for sub in s.splitlines():
                lines.append((no, sub))
        return self.parse_lines(lines)

    def check_ports(self, rel: str, ins: list[dict], need_out: set, need_in: set, *,
                    extra_out: set = frozenset()) -> None:
        c = self.concrete
        outs = {i["ops"][0] for i in ins if i["m"] == "OUT"}
        ins_ = {i["ops"][1] for i in ins if i["m"] == "IN"}
        c.sites += len(outs) + len(ins_)
        allowed_out = need_out | extra_out
        for p in sorted(outs - allowed_out):
            c.err(f"{rel}: OUT to port {p}; the table allows {sorted(allowed_out)} for this profile")
        for p in sorted(need_out - outs):
            c.err(f"{rel}: no OUT to port {p}; the table assigns pins on it")
        for p in sorted(ins_ - need_in):
            c.err(f"{rel}: IN from port {p}; the table allows {sorted(need_in)} for this profile")
        for p in sorted(need_in - ins_):
            c.err(f"{rel}: no IN from port {p}; the table assigns pins on it")

    def check_mask_sites(self, rel: str, ins: list[dict], mask_ok: set, name: str) -> None:
        """LDI Rn,imm immediately followed by AND/OR/XOR Rx,Rn must use a pin mask."""
        c = self.concrete
        for a, b in adjacent_pairs(ins):
            if (a["m"] == "LDI" and b["m"] in ("AND", "OR", "XOR")
                    and b["ops"][1].upper() == a["ops"][0].upper()):
                v = self.imm(a["ops"][1])
                c.sites += 1
                if v not in mask_ok:
                    c.err(
                        f"{rel}:{a['no']}: {name} mask {format_instr(a)} feeding "
                        f"{b['m']} is not a pin mask of this profile "
                        f"{sorted(f'0x{m:02X}' for m in mask_ok)}"
                    )

    def in_and_sites(self, rel: str, ins: list[dict], want_for, port: str = "UIO_IN") -> None:
        """For each IN Rx,<port>, the next AND Rx,Ry takes its mask from the
        nearest write of Ry: an `LDI` immediate is compared with the table's
        mask, and any other writer, or none, leaves the mask unresolved."""
        c = self.concrete
        for idx, i in enumerate(ins):
            if not (i["m"] == "IN" and i["ops"][1] == port):
                continue
            rx = i["ops"][0]
            found = None
            for j in range(idx + 1, len(ins)):
                k = ins[j]
                if k["m"] == "IN":
                    break
                if k["m"] == "AND" and k["ops"][0] == rx:
                    found = (j, k)
                    break
            if not found:
                continue
            j, k = found
            want, what = want_for(i)
            c.sites += 1
            _j, w = self.prev_write(ins, j, k["ops"][1])
            if w is None or w["m"] != "LDI":
                ry = k["raw_ops"][1]
                why = (f"the nearest write of {ry} is `{format_instr(w)}` "
                       f"(line {w['no']}), not an `LDI`" if w
                       else f"{ry} has no earlier write in this file")
                c.err(
                    f"{rel}:{i['no']}: IN {port} at line {i['no']} is masked by "
                    f"`{format_instr(k)}` at line {k['no']} with an unresolved mask: "
                    f"{why}; the table's {what} is 0x{want:02X}"
                )
                continue
            v = self.imm(w["ops"][1])
            if v != want:
                c.err(
                    f"{rel}:{w['no']}: IN {port} at line {i['no']} is masked with "
                    f"{w['raw_ops'][1]} but the table's {what} is 0x{want:02X}"
                )

    def check_first_ldi_mask(self, rel, ins, reg, phase, role, site, mask_what, pattern):
        """The first `LDI <reg>, imm` of an image is the table's
        <phase>.<role> pin mask / pin image (the check shared by every
        transmitter and receiver profile): one site, compared with
        `mask_of(phase, role)`. `site` and `mask_what` name it in the two
        diagnostics and `pattern` is the inventory's extraction pattern.
        Returns the LDI, or None when the image has none."""
        c = self.concrete
        mask = self.mask_of(phase, role)
        first = next((i for i in ins if i["m"] == "LDI" and i["ops"][0] == reg), None)
        if first is None:
            c.err(f"{rel}: no `LDI {reg}, imm` {site} site found (pattern {pattern})")
            return None
        c.sites += 1
        if self.imm(first["ops"][1]) != mask:
            c.err(f"{rel}:{first['no']}: {mask_what} {format_instr(first)} but the table's "
                  f"{phase} {role} pin {self.role_pin(phase, role)} is 0x{mask:02X}")
        return first

    def check_in_and_role(self, rel, ins, phase, role, mask_label, site_label, *, pattern=None):
        """A required sample (issue #702): the image must read the table's
        <phase>.<role> pin -- `in_and_sites` on the port that pin sits on,
        every isolation mask compared with `mask_of(phase, role)` -- and at
        least one such site must exist; none is an error, never a pass.
        `mask_label` and `site_label` name the role's mask and site in the
        diagnostics."""
        c = self.concrete
        pb = self.role_pin(phase, role)
        if pb is None:
            return
        port = PORT_ASM[(pb[0], "in")]
        before = c.sites
        self.in_and_sites(rel, ins, lambda _i: (self.mask_of(phase, role), mask_label), port=port)
        if c.sites == before:
            what = f"{site_label} sample site found"
            if pattern:
                what += f" (pattern {pattern})"
            c.err(f"{rel}: no `IN Rx, {port}` ... `AND Rx, Ry` {what}")

    def map_usable(self, protocol: str) -> bool:
        """Whether `on_map(protocol)` can be applied: the map places the
        protocol, on wires that are all `uio` pins. A broken map is already
        an emulator-map error; running a row through it would crash."""
        return protocol in self.emu_protocols and all(
            self.emu_wires.get(wire, ("", 0))[0] == "uio"
            for roles in self.emu_protocols[protocol].values() for wire in roles.values())

    def run_inventory(self) -> None:
        for rel, ent in self.inv.items():
            prof = ent["profile"]
            fn = getattr(self, f"prof_{prof}", None)
            if fn is None:
                self.schema.err(f"{rel}: unsupported inventory profile {prof!r}")
                continue
            # `info` reports a missing file on metadata-capability, all other
            # profiles on concrete-firmware-bench; a missing file skips the
            # handler, not the `patterns` check below.
            text = self.read(rel, self.meta if prof in METADATA_PROFILES else self.concrete)
            if text is not None and ("on" not in ent or self.map_usable(ent["on"])):
                if "on" in ent:
                    with self.on_map(ent["on"]):
                        fn(rel, ent, text)
                else:
                    fn(rel, ent, text)
            if prof != "demo" and not ent["patterns"]:
                self.schema.err(f"{rel}: no extraction patterns listed")

    def phase_ports(self, phase, roles, direction):
        """The assembly ports the table assigns to `roles` of `phase`, in
        the given direction ("out" or "in"): one port name per distinct pin
        port. A profile requests only the sets it consumes; a result
        phase's whole vocabulary (PHASE_VOCAB[phase]) requests its full
        result port set."""
        ports = set()
        for r in roles:
            pb = self.role_pin(phase, r)
            if pb:
                ports.add(PORT_ASM[(pb[0], direction)])
        return ports

    # ---------------------------------------------------------- profile: uart
    def check_tx_firmware(self, rel, text, phase, label, role="TX"):
        """The TX-transmitter firmware check shared by `prof_uart_tx`,
        `prof_dmx512` and `prof_nec_ir` (DR 0010 gives all the same check
        shape): the role's pin driven on the table's <phase>.<role> pin --
        UART and DMX512 pass TX, NEC passes IR_TX, whose first `LDI R1,
        imm` is the carrier-high pin image -- the first `LDI R1, imm` is
        the pin bit mask / idle level, every ALU-mask LDI must be a pin
        mask, and an `AND Rx, R1` bit-isolation site must exist. The
        program reads no pin, so no IN port is allowed."""
        c = self.concrete
        carrier = role == "IR_TX"  # NEC's mask LDI doubles as the carrier image
        site = "carrier-image" if carrier else "TX bit-mask"
        mask_what = f"{role} mask" if carrier else "TX bit mask"
        ins = self.asm_instrs(text)
        outs = self.phase_ports(phase, [role], "out")
        self.check_ports(rel, ins, outs, set())
        mask = self.mask_of(phase, role)
        self.check_first_ldi_mask(rel, ins, "R1", phase, role, site, mask_what, "uart_tx_mask")
        self.check_mask_sites(rel, ins, {mask}, label)
        # the bit isolated by AND must come from the R1 mask
        if not any(i["m"] == "AND" and i["ops"][1] == "R1" for i in ins):
            c.err(f"{rel}: no `AND Rx, R1` bit-isolation site found")

    def prof_uart_tx(self, rel, ent, text):
        self.check_tx_firmware(rel, text, "uart_tx", "UART TX")

    def prev_write(self, ins: list[dict], idx: int, reg: str):
        """(index, instr) of the nearest instruction before `idx` that writes `reg`."""
        reg = reg.upper()
        for j in range(idx - 1, -1, -1):
            if ins[j]["m"] in self.WRITES and ins[j]["ops"][0] == reg:
                return j, ins[j]
        return None, None

    def uart_rx_debug_value(self, text, ins, idx, mask_reg, mask, rx_port):
        """The set of values `OUT UIO_OUT, <reg>` at ins[idx] can write, when
        the source is one of the three recognised debug shapes; else None.

          constant     nearest write is `LDI reg, imm`           -> {imm}
          countdown    nearest write is `SUB reg, x` whose next
                       source line is `BNZ` (loop exits at zero) -> {0}
          frame error  IN reg, <RX port>; AND reg, M; XOR reg, M;
                       SHF reg, LEFT   (M = the RX mask register) -> {0, mask << 1}
        """
        reg = ins[idx]["ops"][1]
        j, w = self.prev_write(ins, idx, reg)
        if w is None:
            return None
        if w["m"] == "LDI":
            v = self.imm(w["ops"][1])
            return None if v is None else {v}
        if w["m"] == "SUB":
            following = [l.split(";", 1)[0].split() for l in text.splitlines()[w["no"]:]]
            nxt = next((t for t in following if t), None)
            return {0} if nxt and nxt[0].upper() == "BNZ" else None
        if w["m"] == "SHF" and w["ops"][1] == "LEFT":
            j2, x = self.prev_write(ins, j, reg)
            j3, a = self.prev_write(ins, j2, reg) if x else (None, None)
            _j4, i = self.prev_write(ins, j3, reg) if a else (None, None)
            if (x and a and i and x["m"] == "XOR" and a["m"] == "AND" and i["m"] == "IN"
                    and x["ops"][1] == mask_reg and a["ops"][1] == mask_reg
                    and i["ops"][1] == rx_port):
                return {0, (mask << 1) & 0xFF}
        return None

    def prof_uart_rx(self, rel, ent, text):
        """UART receive: RX sampled from the table's uart_rx.RX pin, the byte
        written to the uart_rx_result port.

        The RX programs also write `UIO_OUT` as a bench observability aid: a
        sample mark and a frame-error flag. Those are NOT pin roles, but they
        are checked: the table's `bench_debug.uart_rx` block names the two
        bits, every `OUT UIO_OUT` must be one of the recognised debug shapes
        (`uart_rx_debug_value`) and may only write 0, the mark bit, or the
        frame-error bit. Anything else -- the received byte in particular --
        is an error, and the received byte must reach the result port.

        These writes are electrically inert ONLY while the top level has
        `uio_oe = 8'h00`. Under DR 0010's proposed open-drain mask they would
        pull the open-drain uio pins low; `implementation()` reports that as
        an unmet prerequisite (DR 0010 "UART receive")."""
        c = self.concrete
        ins = self.asm_instrs(text)
        in_ports = self.phase_ports("uart_rx", ["RX"], "in")
        res = self.phase_ports("uart_rx_result", PHASE_VOCAB["uart_rx_result"], "out")
        dbg = self.debug_bits.get("uart_rx")
        self.check_ports(rel, ins, res, in_ports, extra_out={"UIO_OUT"} if dbg else set())
        mask = self.mask_of("uart_rx", "RX")
        self.check_first_ldi_mask(rel, ins, "R1", "uart_rx", "RX", "RX bit-mask", "RX bit mask",
                                  "uart_rx_mask")
        self.check_mask_sites(rel, ins, {mask}, "UART RX")
        self.check_in_and_role(rel, ins, "uart_rx", "RX", "uart_rx RX mask", "RX")
        pb = self.role_pin("uart_rx", "RX")
        # the received byte: at least one OUT to the result port carries a
        # computed value (the initial `LDI 0` clear does not count)
        for port in sorted(res):
            c.sites += 1
            computed = False
            for idx, i in enumerate(ins):
                if i["m"] == "OUT" and i["ops"][0] == port:
                    _j, w = self.prev_write(ins, idx, i["ops"][1])
                    computed |= w is not None and w["m"] != "LDI"
            if not computed:
                c.err(f"{rel}: no `OUT {port}, Rx` emits a received (computed) byte; only "
                      f"constants reach the uart_rx_result port (pattern uart_rx_debug)")
        if not dbg:
            return
        self.uart_rx_debug.setdefault(rel, set())
        mark, ferr = 1 << dbg["SAMPLE_MARK"], 1 << dbg["FRAME_ERROR"]
        rx_port = PORT_ASM[(pb[0], "in")] if pb else "UI_IN"
        seen = set()
        for idx, i in enumerate(ins):
            if not (i["m"] == "OUT" and i["ops"][0] == "UIO_OUT"):
                continue
            c.sites += 1
            vals = self.uart_rx_debug_value(text, ins, idx, "R1", mask, rx_port)
            if vals is None:
                c.err(f"{rel}:{i['no']}: {format_instr(i)} is not a recognised bench-debug "
                      f"write (constant, countdown-to-zero, or the frame-error shape); the "
                      f"uart_rx profile allows only the sample mark and frame-error flag on "
                      f"uio_out, and the received byte belongs on the uart_rx_result port")
                continue
            bad = sorted(v for v in vals if v not in (0, mark, ferr))
            if bad:
                c.err(f"{rel}:{i['no']}: {format_instr(i)} writes "
                      f"{', '.join(f'0x{v:02X}' for v in bad)}; bench_debug.uart_rx allows only 0, "
                      f"SAMPLE_MARK 0x{mark:02X} and FRAME_ERROR 0x{ferr:02X}")
            seen |= vals
            self.uart_rx_debug[rel] |= vals
        for name, bit in (("SAMPLE_MARK", mark), ("FRAME_ERROR", ferr)):
            if bit not in seen:
                c.err(f"{rel}: no OUT UIO_OUT writes the declared {name} bit 0x{bit:02X} "
                      f"(pattern uart_rx_debug)")

    # ----------------------------------------------------------- profile: spi
    def _prof_spi_device(self, rel, ent, text):
        """SPI 4-mode device responder on DR 0030's bus row (issue #893):
        drives ONLY `MISO` push-pull via `WCTL UIO_DIR` (`0x00` when `CS` is
        high, `miso` mask when `CS` is low; zero `UIO_OD` writes; zero `UO_OUT`
        writes), outputs only `0x00` or isolated `MISO` on `UIO_OUT`, and
        samples `CS`, `CS | SCLK`, and `MOSI` on `UIO_IN`."""
        c = self.concrete
        if not re.search(r"spi_device_mode([0-3])\.asm$", rel):
            c.err(f"{rel}: SPI device profile file name must be spi_device_modeN.asm")
            return
        ins = self.asm_instrs(text)
        outs = self.phase_ports("spi_transfer", ["MISO"], "out")
        ins_p = self.phase_ports("spi_transfer", ["CS", "MOSI", "SCLK"], "in")
        self.check_ports(rel, ins, outs, ins_p)

        cs = self.mask_of("spi_transfer", "CS")
        mosi = self.mask_of("spi_transfer", "MOSI")
        miso = self.mask_of("spi_transfer", "MISO")
        sclk = self.mask_of("spi_transfer", "SCLK")

        dir_sites = [
            (k, i) for k, i in enumerate(ins)
            if i["m"] == "WCTL" and ctl_reg_name(i["ops"][0]) == "UIO_DIR"
        ]
        c.sites += 1
        if not dir_sites:
            c.err(f"{rel}: no `WCTL UIO_DIR` MISO tri-state site found (pattern spi_device_pins)")
        else:
            seen_dir: set[int] = set()
            for k, site in dir_sites:
                c.sites += 1
                _j, w = self.prev_write(ins, k, site["ops"][1])
                val = self.imm(w["ops"][1]) if w and w["m"] == "LDI" else None
                if val not in (0, miso):
                    c.err(
                        f"{rel}:{site['no']}: `WCTL UIO_DIR` writes "
                        f"{'unresolved' if val is None else f'0x{val:02X}'}; "
                        f"spi_device may only drive MISO (0x{miso:02X}) or release (0x00)"
                    )
                else:
                    seen_dir.add(val)
            c.sites += 1
            first_k, first_site = dir_sites[0]
            _j, first_w = self.prev_write(ins, first_k, first_site["ops"][1])
            first_val = self.imm(first_w["ops"][1]) if first_w and first_w["m"] == "LDI" else None
            if first_val != 0:
                c.err(
                    f"{rel}:{first_site['no']}: spi_device's first `WCTL UIO_DIR` writes "
                    f"{'unresolved' if first_val is None else f'0x{first_val:02X}'}, expected 0x00"
                )
            c.sites += 1
            if miso not in seen_dir:
                c.err(f"{rel}: no `WCTL UIO_DIR` enables MISO mask 0x{miso:02X}")

        for i in ins:
            if i["m"] == "WCTL" and ctl_reg_name(i["ops"][0]) == "UIO_OD":
                c.sites += 1
                c.err(f"{rel}:{i['no']}: writes UIO_OD; spi_device drives MISO push-pull only")

        for idx, i in enumerate(ins):
            if not (i["m"] == "OUT" and i["ops"][0] == "UIO_OUT"):
                continue
            c.sites += 1
            j, w = self.prev_write(ins, idx, i["ops"][1])
            if w and w["m"] == "LDI" and self.imm(w["ops"][1]) == 0:
                continue
            if w and w["m"] == "AND":
                _jm, mw = self.prev_write(ins, j, w["ops"][1])
                if mw and mw["m"] == "LDI" and self.imm(mw["ops"][1]) == miso:
                    continue
            c.err(
                f"{rel}:{i['no']}: {format_instr(i)} must write 0x00 or a register masked "
                f"by MISO 0x{miso:02X} (pattern spi_device_pins)"
            )

        allowed_in_masks = {cs, mosi, cs | sclk}
        seen_in_masks: set[int] = set()
        tainted_regs: set[str] = set()
        for idx, i in enumerate(ins):
            op = i["m"]
            if op == "IN" and i["ops"][1] == "UIO_IN":
                tainted_regs.add(i["ops"][0])
            elif op == "MOV" and i["ops"][1] in tainted_regs:
                tainted_regs.add(i["ops"][0])
            elif op == "AND" and i["ops"][0] in tainted_regs:
                c.sites += 1
                _jw, w = self.prev_write(ins, idx, i["ops"][1])
                val = self.imm(w["ops"][1]) if w and w["m"] == "LDI" else None
                if val not in allowed_in_masks:
                    shown = "unresolved" if w is None or val is None else w["raw_ops"][1]
                    c.err(
                        f"{rel}:{i['no']}: UIO_IN mask {shown} is not one of the SPI device "
                        f"input masks {sorted(f'0x{m:02X}' for m in allowed_in_masks)}"
                    )
                else:
                    seen_in_masks.add(val)
                tainted_regs.discard(i["ops"][0])
            elif op in self.WRITES:
                tainted_regs.discard(i["ops"][0])

        c.sites += 1
        if seen_in_masks != allowed_in_masks:
            c.err(
                f"{rel}: observed UIO_IN masks {sorted(f'0x{m:02X}' for m in seen_in_masks)} "
                f"!= required {sorted(f'0x{m:02X}' for m in allowed_in_masks)} (CS, MOSI, CS|SCLK)"
            )

    def prof_spi(self, rel, ent, text):
        if "spi_device_pins" in ent.get("patterns", ()):
            self._prof_spi_device(rel, ent, text)
            return
        c = self.concrete
        m = re.search(r"spi_mode([0-3])(?:_[a-z0-9]+)?\.asm$", rel)
        if not m:
            c.err(f"{rel}: SPI profile file name must be spi_modeN.asm")
            return
        cpol = int(m.group(1)) >> 1
        ins = self.asm_instrs(text)
        outs = self.phase_ports("spi_transfer", ["CS", "SCLK", "MOSI"], "out")
        ins_p = self.phase_ports("spi_transfer", ["MISO"], "in")
        res = self.phase_ports("spi_result", PHASE_VOCAB["spi_result"], "out")
        self.check_ports(rel, ins, outs, ins_p, extra_out=res)
        cs = self.mask_of("spi_transfer", "CS")
        sclk = self.mask_of("spi_transfer", "SCLK")
        mosi = self.mask_of("spi_transfer", "MOSI")
        ports = {self.role_pin("spi_transfer", r)[0] for r in ("CS", "SCLK", "MOSI")
                 if self.role_pin("spi_transfer", r)}
        if len(ports) != 1:
            c.err(f"{rel}: the table splits CS/SCLK/MOSI across ports {sorted(ports)}; "
                  f"pattern spi_images needs one pin-image port")
            return
        img_port = PORT_ASM[(ports.pop(), "out")]
        idle_s = sclk if cpol else 0
        allowed = {(idle_s ^ (sclk * a)) | (mosi * b) for a in (0, 1) for b in (0, 1)} | {cs | idle_s}
        # A pin-image LDI may be separated from its OUT by `IN`s into other
        # registers: the CPHA=1 functional bursts place the MISO sample
        # just before the sampling-edge OUT (issue #309), after the image
        # LDI. An intervening IN that overwrote the image register would
        # break the pairing, so it is not skipped; nor is an unmodeled
        # instruction before a skipped IN or the OUT (the `gap` flag).
        pairs = []
        for i, a in enumerate(ins):
            if a["m"] != "LDI":
                continue
            j = i + 1
            while (j < len(ins) and not ins[j]["gap"] and ins[j]["m"] == "IN"
                   and ins[j]["ops"][0] != a["ops"][0]):
                j += 1
            if j >= len(ins):
                continue
            b = ins[j]
            if (not b["gap"] and b["m"] == "OUT" and b["ops"][0] == img_port
                    and b["ops"][1] == a["ops"][0]):
                pairs.append((a, b))
        if not pairs:
            c.err(f"{rel}: no LDI -> OUT {img_port} pin-image sites found (pattern spi_images)")
            return
        # An LDI constant written straight to any other output port is a pin
        # image on the wrong port (the result port only ever carries the
        # assembled byte, a computed value).
        for a, b in adjacent_pairs(ins):
            if (a["m"] == "LDI" and b["m"] == "OUT" and b["ops"][1] == a["ops"][0]
                    and b["ops"][0] != img_port):
                c.sites += 1
                c.err(f"{rel}:{b['no']}: constant pin image {a['raw_ops'][1]} written to "
                      f"{b['ops'][0]}; the table puts CS/SCLK/MOSI on {img_port}")
        first_img = self.imm(pairs[0][0]["ops"][1])
        c.sites += 1
        if first_img != (cs | idle_s):
            c.err(f"{rel}:{pairs[0][0]['no']}: idle image {pairs[0][0]['raw_ops'][1]} but the table "
                  f"(CS {self.role_pin('spi_transfer','CS')}, CPOL {cpol}) gives 0x{cs | idle_s:02X}")
        seen_sclk = seen_mosi = False
        for a, _b in pairs:
            v = self.imm(a["ops"][1])
            c.sites += 1
            if v not in allowed:
                c.err(f"{rel}:{a['no']}: pin image {a['raw_ops'][1]} uses bits outside the table's "
                      f"CS/SCLK/MOSI pins (allowed images "
                      f"{sorted(f'0x{x:02X}' for x in allowed)})")
            seen_sclk |= v is not None and bool(v & sclk) != bool(idle_s)
            seen_mosi |= v is not None and bool(v & mosi)
        if not seen_sclk:
            c.err(f"{rel}: no image toggles the SCLK pin (table bit mask 0x{sclk:02X})")
        if not seen_mosi:
            c.err(f"{rel}: no image sets the MOSI pin (table bit mask 0x{mosi:02X})")
        if "spi_miso_mask" not in ent["patterns"]:
            # A ceiling-rate-only program (spi_mode0_burst3, issue #286)
            # samples MISO with a bare IN and extracts nothing: there is no
            # isolation AND to check, and the inventory says so by omitting
            # the pattern. Every other SPI image keeps the check.
            return
        self.check_in_and_role(rel, ins, "spi_transfer", "MISO", "MISO pin mask", "MISO",
                               pattern="spi_miso_mask")

    # ----------------------------------------------------------- profile: i2c
    def i2c_checks(self, rel, ins, poll_label_prefix="poll"):
        c = self.concrete
        scl = self.mask_of("i2c_transfer", "SCL")
        sda = self.mask_of("i2c_transfer", "SDA")
        # idle / START images: the two `LDI R3` immediately preceding the first two OUT UIO_OUT
        firsts = []
        for idx, i in enumerate(ins):
            if i["m"] == "OUT" and i["ops"][0] == "UIO_OUT":
                firsts.append(self.prev_write(ins, idx, i["ops"][1])[1])
                if len(firsts) == 2:
                    break
        if len(firsts) < 2 or any(f is None or f["m"] != "LDI" for f in firsts):
            c.err(f"{rel}: cannot locate the idle/START `LDI R3` -> OUT UIO_OUT sites (pattern i2c_idle_start)")
        else:
            c.sites += 2
            idle, start = self.imm(firsts[0]["ops"][1]), self.imm(firsts[1]["ops"][1])
            if idle != (scl | sda):
                c.err(f"{rel}:{firsts[0]['no']}: bus-idle image {firsts[0]['raw_ops'][1]} but the table's "
                      f"SCL|SDA (uio bits {self.role_pin('i2c_transfer','SCL')}, "
                      f"{self.role_pin('i2c_transfer','SDA')}) is 0x{scl | sda:02X}")
            if start != scl:
                c.err(f"{rel}:{firsts[1]['no']}: START image {firsts[1]['raw_ops'][1]} (SCL high, SDA low) "
                      f"but the table's SCL mask is 0x{scl:02X}")
        # every adjacent LDI -> ALU mask is an SCL or SDA mask
        self.check_mask_sites(rel, ins, {scl, sda}, "I2C")
        # poll mask
        for idx, i in enumerate(ins):
            if i["m"] == "IN" and i["label"] and i["label"].startswith(poll_label_prefix):
                _j, prev = self.prev_write(ins, idx, "R3")
                c.sites += 1
                if prev is None:
                    value, shown = None, "(none)"
                elif prev["m"] != "LDI":
                    value = None
                    shown = (f"`{format_instr(prev)}` "
                             f"(line {prev['no']}), not an `LDI`")
                else:
                    value, shown = self.imm(prev["ops"][1]), prev["raw_ops"][1]
                if value != scl:
                    c.err(f"{rel}:{i['no']}: SCL poll mask {shown} != table SCL mask 0x{scl:02X}")

    def prof_i2c(self, rel, ent, text):
        c = self.concrete
        ins = self.asm_instrs(text)
        outs = self.phase_ports("i2c_transfer", ["SCL", "SDA"], "out")
        ins_p = self.phase_ports("i2c_transfer", ["SCL", "SDA"], "in")
        res = self.phase_ports("i2c_result", PHASE_VOCAB["i2c_result"], "out")
        self.check_ports(rel, ins, outs, ins_p, extra_out=res)
        self.i2c_checks(rel, ins)
        scl = self.mask_of("i2c_transfer", "SCL")
        sda = self.mask_of("i2c_transfer", "SDA")

        def want(i):
            if i["label"] and i["label"].startswith("poll"):
                return scl, "SCL poll mask"
            return sda, "SDA pin mask"

        self.in_and_sites(rel, ins, want)

    def prof_i2c_target(self, rel, ent, text):
        """The I2C target (issue #876), a bus-row variant: it never raises a
        START, so the controller recipe does not fit. What is checked: it
        writes only UIO_OUT, reads only UIO_IN, enables open-drain with
        exactly SCL|SDA, and every pin sample is masked with SDA's own bit
        -- directly (an SDA test) or after a `SHF LEFT`, which puts the pin
        one bit below SDA under that mask, so that pin must be SCL."""
        c = self.concrete
        ins = self.asm_instrs(text)
        outs = self.phase_ports("i2c_transfer", ["SCL", "SDA"], "out")
        ins_p = self.phase_ports("i2c_transfer", ["SCL", "SDA"], "in")
        self.check_ports(rel, ins, outs, ins_p)
        scl = self.mask_of("i2c_transfer", "SCL")
        sda = self.mask_of("i2c_transfer", "SDA")
        for idx, i in enumerate(ins):
            if i["m"] == "OUT" or (i["m"] == "WCTL" and i["ops"][0].upper() == "UIO_OD"):
                _j, prev = self.prev_write(ins, idx, i["ops"][1])
                c.sites += 1
                value = self.imm(prev["ops"][1]) if prev and prev["m"] == "LDI" else None
                if value != scl | sda:
                    what = "OUT" if i["m"] == "OUT" else "WCTL UIO_OD"
                    c.err(f"{rel}:{i['no']}: the image before this {what} is "
                          f"{prev['raw_ops'][1] if prev else '(none)'}, not the bus-idle "
                          f"SCL|SDA 0x{scl | sda:02X} (pattern i2c_target_images)")
                if i["m"] == "OUT":
                    break
        scl_at, sda_at = self.role_pin("i2c_transfer", "SCL"), self.role_pin("i2c_transfer", "SDA")
        if scl_at is None or sda_at is None:
            c.err(f"{rel}: the table gives i2c_transfer no pin for SCL and SDA")
            return
        scl_pin, sda_pin = scl_at[1], sda_at[1]
        if scl_pin != sda_pin - 1:
            # A property of the image, not of DR 0030: a re-map of the bus row
            # means rewriting the `SHF R2, LEFT` SCL tests in
            # firmware/asm/i2c_target.asm, not just this check.
            c.err(f"{rel}: SCL is uio[{scl_pin}] and SDA uio[{sda_pin}]; this image "
                  "finds SCL one bit below SDA with `SHF LEFT` under SDA's mask")
        sites, unmatched = 0, 0
        for idx, i in enumerate(ins):
            if not (i["m"] == "IN" and i["ops"][1] == "UIO_IN"):
                continue
            rx = i["ops"][0]
            found = None
            for pos, k in enumerate(ins[idx + 1:], idx + 1):
                if k["m"] == "IN":
                    break
                if k["m"] == "AND" and k["ops"][0] == rx:
                    found = pos
                    break
            if found is None:
                unmatched += 1
                continue
            _j, w = self.prev_write(ins, found, ins[found]["ops"][1])
            sites += 1
            if w is None or w["m"] != "LDI" or self.imm(w["ops"][1]) != sda:
                c.err(f"{rel}:{i['no']}: IN UIO_IN masked with "
                      f"{w['raw_ops'][1] if w else '(none)'}; the table's SDA mask is 0x{sda:02X} "
                      "(pattern i2c_target_masks)")
        # A floor against a vacuous pass (samples deleted or no longer
        # recognised), set below the committed image's 29 static sample sites.
        # It is not derived from the protocol: raise it with the image.
        if sites < I2C_TARGET_MIN_SAMPLES or unmatched:
            c.err(f"{rel}: {sites} masked pin samples ({unmatched} unmasked); expected "
                  f"at least {I2C_TARGET_MIN_SAMPLES}, every IN UIO_IN masked (pattern i2c_target_masks)")
        c.notes.append(f"{rel}: {sites} masked pin samples on SCL uio[{scl_pin}] / SDA uio[{sda_pin}]")

    def prof_i2c_gen(self, rel, ent, text):
        try:
            ins = self.gen_instrs(text)
        except SyntaxError as exc:
            self.concrete.err(f"{rel}: cannot parse generator: {exc}")
            return
        if not ins:
            self.concrete.err(f"{rel}: no instruction string literals found (pattern gen_strings)")
            return
        self.i2c_checks(rel, ins)

    def prof_demo(self, rel, ent, text):
        ins = self.asm_instrs(text)
        # generic ISA demo: whole-port use, no protocol pin roles asserted
        self.check_ports(rel, ins, {"UO_OUT"}, {"UI_IN"})

    # --------------------------------------------------- profile: uart_row
    def prof_uart_row(self, rel, ent, text):
        """A UART image that both receives and answers on DR 0030's bus row
        (issue #885). DR 0010 has no phase for it, so the wires come from the
        emulator map's `uart` protocol: `IN UIO_IN` samples are masked with
        uart_rx.RX, `OUT UIO_OUT` writes only 0 or the uart_tx.TX bit, and the
        one pin-mode write is `WCTL UIO_DIR` with that bit. `OUT UO_OUT` is
        the sender's status pulse and carries no protocol role."""
        c = self.concrete
        roles = self.emu_protocols.get("uart", {}) if self.emu_table else {}
        rx = self.emu_wires.get(roles.get("uart_rx", {}).get("RX")) if roles else None
        tx = self.emu_wires.get(roles.get("uart_tx", {}).get("TX")) if roles else None
        if not rx or not tx or rx[0] != "uio" or tx[0] != "uio":
            c.err(f"{rel}: the emulator map places no `uart` RX and TX on uio wires")
            return
        rx_mask, tx_mask = 1 << rx[1], 1 << tx[1]
        ins = self.asm_instrs(text)
        outs = {i["ops"][0] for i in ins if i["m"] == "OUT"}
        self.check_ports(rel, ins, {"UIO_OUT"}, {"UIO_IN"}, extra_out=outs & {"UO_OUT"})
        self.in_and_sites(rel, ins, lambda _i: (rx_mask, "RXD mask"))
        for idx, i in enumerate(ins):
            if not (i["m"] == "OUT" and i["ops"][0] == "UIO_OUT"):
                continue
            c.sites += 1
            j, w = self.prev_write(ins, idx, i["ops"][1])
            if w and w["m"] == "LDI" and self.imm(w["ops"][1]) in (0, tx_mask):
                continue
            # a data bit: `AND r, m` (m loaded with 1) then `SHF r, LEFT` up to TXD
            shifts = 0
            while w and w["m"] == "SHF" and w["ops"][1] == "LEFT":
                shifts += 1
                j, w = self.prev_write(ins, j, i["ops"][1])
            if w and w["m"] == "AND" and shifts == tx[1]:
                _, m = self.prev_write(ins, j, w["ops"][1])
                loads = {self.imm(x["ops"][1]) for x in ins
                         if x["m"] == "LDI" and x["ops"][0] == w["ops"][1]}
                if m and loads == {1}:
                    continue
            c.err(f"{rel}:{i['no']}: OUT UIO_OUT may only write 0, 0x{tx_mask:02X}, or one data "
                  f"bit moved to uio[{tx[1]}]")
        modes = [(k, i) for k, i in enumerate(ins) if i["m"] == "WCTL"
                 and ctl_reg_name(i["ops"][0]) in ("UIO_DIR", "UIO_OD")]
        c.sites += 1
        if [ctl_reg_name(i["ops"][0]) for _, i in modes] != ["UIO_DIR"]:
            c.err(f"{rel}: needs exactly one `WCTL UIO_DIR` and no `WCTL UIO_OD`")
            return
        k, site = modes[0]
        _, w = self.prev_write(ins, k, site["ops"][1])
        if not (w and w["m"] == "LDI" and self.imm(w["ops"][1]) == tx_mask):
            c.err(f"{rel}:{site['no']}: `WCTL UIO_DIR` must write 0x{tx_mask:02X} (TXD only)")
        if not any(x["m"] == "OUT" and x["ops"][0] == "UIO_OUT" for x in ins[:k]):
            c.err(f"{rel}:{site['no']}: `WCTL UIO_DIR` precedes the first `OUT UIO_OUT`")

    def prof_supervisor(self, rel, ent, text):
        """DR 0030 Engine 0 runtime loader (`firmware/asm/supervisor.asm`,
        issue #866): talks to the SPI flash on DR 0010's `spi_transfer` pins
        (`CS`, `MOSI`, `SCLK` push-pull on `UIO_DIR` after a CS-high `UIO_OUT`
        write, released back to `0x00` before judging the CRC, `MISO` sampled
        on `UIO_IN`, zero `UIO_OD` writes) and hands secondary engines either
        `0x00` (undriven) or the emulator map's unknown-bus wires (`W0..W3`)
        through `PIN_UIO_MASK` -- never a flash pin."""
        c = self.concrete
        ins = self.asm_instrs(text)
        self.check_ports(rel, ins, {"UIO_OUT"}, {"UIO_IN"})
        cs = self.mask_of("spi_transfer", "CS")
        mosi = self.mask_of("spi_transfer", "MOSI")
        sclk = self.mask_of("spi_transfer", "SCLK")
        drive = cs | mosi | sclk
        dir_sites = [
            (k, i) for k, i in enumerate(ins)
            if i["m"] == "WCTL" and ctl_reg_name(i["ops"][0]) == "UIO_DIR"
        ]
        c.sites += 1
        if not dir_sites:
            c.err(f"{rel}: no `WCTL UIO_DIR` flash-driver site found (pattern supervisor_flash_pins)")
        else:
            for k, site in dir_sites:
                c.sites += 1
                _j, w = self.prev_write(ins, k, site["ops"][1])
                val = self.imm(w["ops"][1]) if w and w["m"] == "LDI" else None
                if val not in (0, drive):
                    c.err(
                        f"{rel}:{site['no']}: `WCTL UIO_DIR` writes "
                        f"{'unresolved' if val is None else f'0x{val:02X}'}; supervisor may only "
                        f"drive flash CS|MOSI|SCLK (0x{drive:02X}) or release (0x00)"
                    )
            for which, (k, site), want in (
                ("first", dir_sites[0], drive),
                ("last", dir_sites[-1], 0),
            ):
                c.sites += 1
                _j, w = self.prev_write(ins, k, site["ops"][1])
                val = self.imm(w["ops"][1]) if w and w["m"] == "LDI" else None
                if val != want:
                    c.err(
                        f"{rel}:{site['no']}: supervisor's {which} `WCTL UIO_DIR` writes "
                        f"{'unresolved' if val is None else f'0x{val:02X}'}, expected 0x{want:02X}"
                    )
            c.sites += 1
            first_k = dir_sites[0][0]
            idle = any(
                a["m"] == "LDI" and self.imm(a["ops"][1]) == cs and not b["gap"]
                and b["m"] == "OUT" and b["ops"][0] == "UIO_OUT" and b["ops"][1] == a["ops"][0]
                for a, b in adjacent_pairs(ins[:first_k])
            )
            if not idle:
                c.err(
                    f"{rel}: supervisor does not write the CS-high image 0x{cs:02X} to UIO_OUT "
                    "before enabling `WCTL UIO_DIR` (pattern supervisor_flash_pins)"
                )
        for i in ins:
            if i["m"] == "WCTL" and ctl_reg_name(i["ops"][0]) == "UIO_OD":
                c.sites += 1
                c.err(f"{rel}:{i['no']}: writes UIO_OD; supervisor uses push-pull SPI flash pins only")
        self.check_in_and_role(
            rel, ins, "spi_transfer", "MISO", "flash MISO mask", "flash MISO",
            pattern="supervisor_flash_pins",
        )
        bus_mask = sum(1 << p[1] for p in self.emu_wires.values())
        if bus_mask:
            seen_masks: set[int] = set()
            for k, i in enumerate(ins):
                if i["m"] == "WCTL" and (
                    i["ops"][0].upper() == "PIN_UIO_MASK" or self.imm(i["ops"][0]) == 0x1C
                ):
                    c.sites += 1
                    _j, w = self.prev_write(ins, k, i["ops"][1])
                    val = self.imm(w["ops"][1]) if w and w["m"] == "LDI" else None
                    if val not in (0, bus_mask):
                        c.err(
                            f"{rel}:{i['no']}: `WCTL PIN_UIO_MASK` writes "
                            f"{'unresolved' if val is None else f'0x{val:02X}'}; supervisor may only "
                            f"assign 0x00 (undriven) or bus row 0x{bus_mask:02X} (pattern supervisor_flash_pins)"
                        )
                    else:
                        seen_masks.add(val)
            c.sites += 1
            if seen_masks != {0, bus_mask}:
                c.err(
                    f"{rel}: `WCTL PIN_UIO_MASK` values {sorted(f'0x{x:02X}' for x in seen_masks)} "
                    f"must cover both 0x00 (release) and 0x{bus_mask:02X} (bus row)"
                )

    def prof_recorder(self, rel, ent, text):
        """DR 0037 edge recorder (`edge_capture.asm`): samples `UIO_IN` and
        drives nothing -- no `OUT`, and no write to a register that enables a
        pin or gives the engine one."""
        c = self.concrete
        ins = self.asm_instrs(text)
        self.check_ports(rel, ins, set(), {"UIO_IN"})
        for i in ins:
            c.sites += 1
            if i["m"] == "WCTL" and (reg := ctl_reg_name(i["ops"][0])) in (
                "UIO_DIR", "UIO_OD", "PIN_UO_MASK", "PIN_UIO_MASK"
            ):
                c.err(f"{rel}:{i['no']}: writes {reg}; a recorder must leave every pin undriven")

    def prof_classifier(self, rel, ent, text):
        """DR 0030 Engine 1 passive unknown-bus classifier (`classify_*.asm`,
        issues #867 / #868): listens passively on `UIO_IN` masked to the
        emulator map's unknown-bus wires (`W0..W3`, `0xF0`), mirrors its final
        verdict byte on `UO_OUT` (gated to `0x00` on Engine 1 when
        `PIN_UO_MASK = 0x00`), never writes `UIO_OUT`, `UIO_DIR`, or `UIO_OD`
        (`uio_oe[7:4] == 0`), routes its mailbox to Engine 0
        (`WCTL MBOX_STATUS, 0`), and posts its verdict via `WCTL MBOX_DATA`."""
        c = self.concrete
        ins = self.asm_instrs(text)
        self.check_ports(rel, ins, {"UO_OUT"}, {"UIO_IN"})
        for i in ins:
            if i["m"] == "WCTL" and (reg_name := ctl_reg_name(i["ops"][0])) in ("UIO_DIR", "UIO_OD"):
                c.sites += 1
                c.err(f"{rel}:{i['no']}: writes {reg_name}; classifier must keep all uio pins undriven (0x00)")
        bus_mask = sum(1 << p[1] for p in self.emu_wires.values()) or 0xF0
        before_sites = c.sites
        self.in_and_sites(
            rel, ins, lambda _i: (bus_mask, "emulator bus-row mask"), port="UIO_IN"
        )
        if c.sites == before_sites:
            c.err(f"{rel}: no `IN Rx, UIO_IN` ... `AND Rx, Ry` unknown-bus sample site found "
                  "(pattern classifier_bus_listen)")
        mbox_status_sites = [
            (k, i) for k, i in enumerate(ins)
            if i["m"] == "WCTL" and (
                i["ops"][0].upper() == "MBOX_STATUS" or self.imm(i["ops"][0]) == 0x1E
            )
        ]
        c.sites += 1
        if not mbox_status_sites:
            c.err(f"{rel}: no `WCTL MBOX_STATUS` destination setup site found (pattern classifier_bus_listen)")
        else:
            for k, site in mbox_status_sites:
                c.sites += 1
                _j, w = self.prev_write(ins, k, site["ops"][1])
                val = self.imm(w["ops"][1]) if w and w["m"] == "LDI" else None
                if val != 0:
                    c.err(
                        f"{rel}:{site['no']}: `WCTL MBOX_STATUS` writes "
                        f"{'unresolved' if val is None else f'0x{val:02X}'}, expected 0x00 (Engine 0)"
                    )
        c.sites += 1
        has_mbox_data = any(
            i["m"] == "WCTL" and (
                i["ops"][0].upper() == "MBOX_DATA" or self.imm(i["ops"][0]) == 0x1D
            )
            for i in ins
        )
        if not has_mbox_data:
            c.err(f"{rel}: no `WCTL MBOX_DATA` verdict send site found (pattern classifier_bus_listen)")

    # ------------------------------------------------------ profile: ws2812
    def prof_ws2812(self, rel, ent, text):
        """Row 13's WS2812 program (DR 0018, issue #141): DIN on the table's
        pin, written only through `OUT UO_OUT` from the DIN pin image (R2)
        or from R1, which holds that image ANDed with the data or zero."""
        c = self.concrete
        ins = self.asm_instrs(text)
        outs = self.phase_ports("ws2812", ["DIN"], "out")
        self.check_ports(rel, ins, outs, set())
        first = self.check_first_ldi_mask(rel, ins, "R2", "ws2812", "DIN", "DIN pin-image",
                                          "DIN pin image", "ws2812_din")
        if not any(i["m"] == "AND" and i["ops"][1] == "R2" for i in ins):
            c.err(f"{rel}: no `AND Rx, R2` bit-isolation site found")
        for i in ins:
            if i["m"] == "OUT" and i["ops"][0] == "UO_OUT":
                c.sites += 1
                if i["ops"][1] not in ("R1", "R2"):
                    c.err(f"{rel}:{i['no']}: OUT UO_OUT from {i['raw_ops'][1]}; only R2 (the DIN image) "
                          "or R1 (DIN image AND data, or 0) may drive DIN")
            if i["m"] == "LDI" and i["ops"][0] == "R2" and i is not first:
                c.err(f"{rel}:{i['no']}: R2 is reloaded; it must hold the DIN pin image throughout")
        # R1 also carries loop counts and the table address. Which value an
        # OUT from R1 drives is a dataflow question this text check does not
        # answer; the bench grades every DIN level the program produces.

    # -------------------------------------------------- profile: ws2812_rx
    def prof_ws2812_rx(self, rel, ent, text):
        """Post-DR 0028 WS2812 receiver (issue #905): RX sampled on
        ws2812_rx.RX (`ui_in[1]`), decoded pixel-0 `(G, R, B)` bytes emitted to
        ws2812_rx_result (`uo_out[7:0]`), and one-hot push-pull byte strobes
        `G_STB`, `R_STB`, `B_STB` emitted in order on `uio` (`UIO_DIR` checked
        by `runtime_pin_mode`)."""
        c = self.concrete
        ins = self.asm_instrs(text)
        rx_in = self.phase_ports("ws2812_rx", ["RX"], "in")
        stb_out = self.phase_ports("ws2812_rx", ["G_STB", "R_STB", "B_STB"], "out")
        res_out = self.phase_ports("ws2812_rx_result", PHASE_VOCAB["ws2812_rx_result"], "out")
        self.check_ports(rel, ins, stb_out | res_out, rx_in)
        self.check_first_ldi_mask(
            rel, ins, "R1", "ws2812_rx", "RX", "RX bit-mask", "RX bit mask", "ws2812_rx_mask"
        )
        self.check_in_and_role(
            rel, ins, "ws2812_rx", "RX", "ws2812_rx RX mask", "RX", pattern="ws2812_rx_mask"
        )
        g_stb = self.mask_of("ws2812_rx", "G_STB")
        r_stb = self.mask_of("ws2812_rx", "R_STB")
        b_stb = self.mask_of("ws2812_rx", "B_STB")
        allowed_stb = {0, g_stb, r_stb, b_stb}
        nonzero_strobes: list[int] = []
        for idx, i in enumerate(ins):
            if not (i["m"] == "OUT" and i["ops"][0] == "UIO_OUT"):
                continue
            c.sites += 1
            _j, w = self.prev_write(ins, idx, i["ops"][1])
            val = self.imm(w["ops"][1]) if w and w["m"] == "LDI" else None
            if val not in allowed_stb:
                c.err(
                    f"{rel}:{i['no']}: {format_instr(i)} writes "
                    f"{'unresolved' if val is None else f'0x{val:02X}'}; ws2812_rx allows only "
                    f"0x00 and one-hot G_STB/R_STB/B_STB masks "
                    f"(0x{g_stb:02X}, 0x{r_stb:02X}, 0x{b_stb:02X}; pattern ws2812_rx_strobes)"
                )
            elif val != 0:
                nonzero_strobes.append(val)
        c.sites += 1
        if nonzero_strobes != [g_stb, r_stb, b_stb]:
            c.err(
                f"{rel}: non-zero UIO_OUT strobes {[f'0x{x:02X}' for x in nonzero_strobes]} "
                f"!= expected [0x{g_stb:02X}, 0x{r_stb:02X}, 0x{b_stb:02X}] (G_STB, R_STB, B_STB)"
            )
        for port in sorted(res_out):
            c.sites += 1
            computed_count = 0
            for idx, i in enumerate(ins):
                if i["m"] == "OUT" and i["ops"][0].upper() == port:
                    _j, w = self.prev_write(ins, idx, i["ops"][1])
                    if w is not None and w["m"] != "LDI":
                        computed_count += 1
            if computed_count < 3:
                c.err(
                    f"{rel}: expected 3 computed (G, R, B) `OUT {port}, Rx` sites, found "
                    f"{computed_count} (pattern ws2812_rx_strobes)"
                )

    # -------------------------------------------------------- profile: dali
    def prof_dali(self, rel, ent, text):
        ins = self.asm_instrs(text)
        outs = self.phase_ports("dali", ["TX"], "out")
        inputs = self.phase_ports("dali", ["RX"], "in")
        result = self.phase_ports("dali_result", PHASE_VOCAB["dali_result"], "out")
        self.check_ports(rel, ins, outs | result, inputs)
        tx = self.mask_of("dali", "TX")
        rx = self.mask_of("dali", "RX")
        for idx, inst in enumerate(ins):
            op, args = inst["m"], inst["ops"]
            if op == "OUT" and args[0] in outs:
                _, writer = self.prev_write(ins, idx, args[1])
                value = self.imm(writer["ops"][1]) if writer and writer["m"] == "LDI" else None
                self.concrete.sites += 1
                if value not in (0, tx):
                    self.concrete.err(f"{rel}:{inst['no']}: TX pin image must be zero or 0x{tx:02X}")
            if op == "IN" and args[1] in inputs:
                reg = args[0]
                tail = ins[idx + 1:idx + 3]
                self.concrete.sites += 1
                if (rx != 2 or [(i["m"], i["ops"]) for i in tail] !=
                        [("SHF", [reg, "RIGHT"]), ("AND", [reg, "R1"])]
                        or any(i["gap"] for i in tail)):
                    self.concrete.err(f"{rel}:{inst['no']}: RX sample must isolate the table's dali.RX bit")
        # R1 is also the post-shift RX mask, so it must stay one.
        writes = [i for i in ins if i["m"] in self.WRITES and i["ops"][0] == "R1"]
        if len(writes) != 1 or writes[0]["m"] != "LDI" or self.imm(writes[0]["ops"][1]) != 1:
            self.concrete.err(f"{rel}: RX mask R1 must be initialized to one and preserved")

    # --------------------------------------------------------- profile: ps2
    def prof_ps2(self, rel, ent, text):
        """Row 13's stretch program (`ps2_device.asm`, DR 0018 note of
        2026-10-11, issue #235) and its host counterpart (`ps2_host.asm`,
        issue #903): PS/2 on two open-drain lines. Checks the pin images the
        program loads, the bit moves and the shift recipes against the
        table's `ps2` phase."""
        c = self.concrete
        ins = self.asm_instrs(text)
        clk, data = self.mask_of("ps2", "PS2_CLK"), self.mask_of("ps2", "PS2_DATA")
        if not clk or not data:
            c.err(f"{rel}: the table's ps2 phase has no PS2_CLK / PS2_DATA pin")
            return
        cb, db = clk.bit_length() - 1, data.bit_length() - 1
        outs = self.phase_ports("ps2", ["PS2_CLK", "PS2_DATA"], "out")
        ins_p = self.phase_ports("ps2", ["PS2_CLK", "PS2_DATA"], "in")
        if "ps2_host_images" in ent["patterns"]:
            self._prof_ps2_host(rel, ins, clk, data, cb, db, outs, ins_p)
            return
        self.check_ports(rel, ins, outs, ins_p)
        # every `LDI R3, imm` that feeds `OUT UIO_OUT, R3` is the released image;
        # every one that feeds `OR R3, R1` is the CLK mask
        for a, b in adjacent_pairs(ins):
            if a["m"] != "LDI" or a["ops"][0] != "R3":
                continue
            v = self.imm(a["ops"][1])
            if b["m"] == "OUT" and b["ops"][0] == "UIO_OUT" and b["ops"][1] == "R3":
                c.sites += 1
                if v != (clk | data):
                    c.err(f"{rel}:{a['no']}: released-bus image {a['raw_ops'][1]} but the table's "
                          f"PS2_CLK|PS2_DATA is 0x{clk | data:02X}")
            elif b["m"] == "OR" and b["ops"] == ["R3", "R1"]:
                c.sites += 1
                if v != clk:
                    c.err(f"{rel}:{a['no']}: CLK mask {a['raw_ops'][1]} but the table's PS2_CLK is 0x{clk:02X}")
        # pin images in R1 (the CLK-low image): never the CLK bit; the
        # transmit images are exactly 0 (start bit) and the DATA mask (stop)
        seen = set()
        for i in ins:
            if i["m"] == "LDI" and i["ops"][0] == "R1":
                c.sites += 1
                v = self.imm(i["ops"][1])
                if v is None:
                    continue
                if v & clk:
                    c.err(f"{rel}:{i['no']}: {format_instr(i)} sets the CLK bit 0x{clk:02X}; "
                          "R1 holds the CLK-low image")
                if v & ~(clk | data) == 0:  # a pure pin image (no direction flag)
                    seen.add(v)
        if seen != {0, data}:
            c.err(f"{rel}: the pure pin images in LDI R1 are {sorted(seen)}; "
                  f"a PS/2 transmitter drives DATA low (start) and releases it (stop): 0 and 0x{data:02X} are expected")
        # a data bit is moved from bit 0 to the DATA pin by a run of ADD Rx, Rx
        run = 0
        for i in ins + [{"m": "", "ops": ["", ""], "no": 0}]:
            if i["m"] == "ADD" and i["ops"][0] == i["ops"][1]:
                run += 1
                continue
            if run:
                c.sites += 1
                if run != db:
                    c.err(f"{rel}:{i['no']}: a bit is moved by {run} doubling(s), but PS2_DATA is "
                          f"uio bit {db}")
            run = 0
        # the program's pin-mode write is checked with the other profiles'
        # (runtime_pin_mode); the first LDI R3 of the file is the idle image
        first = next((i for i in ins if i["m"] == "LDI" and i["ops"][0] == "R3"), None)
        c.sites += 1
        if first is None or self.imm(first["ops"][1]) != (clk | data):
            c.err(f"{rel}: the first `LDI R3` is not the released-bus image 0x{clk | data:02X}")
        # shift recipes after each IN UIO_IN
        expected = {
            (("LEFT", 7 - db), ("RIGHT", 6)): "bus state (DATA << 1 | CLK)",
            (("LEFT", 7 - cb), ("RIGHT", 7)): "CLK alone",
            (("LEFT", 7 - db), ("RIGHT", 7), ("LEFT", 7)): "DATA moved to bit 7",
        }
        if cb != db - 1:
            c.err(f"{rel}: the bus-state recipe needs PS2_CLK one bit below PS2_DATA "
                  f"(uio bits {cb}, {db})")
        for idx, i in enumerate(ins):
            if not (i["m"] == "IN" and i["ops"][1] == "UIO_IN"):
                continue
            rx, groups = i["ops"][0], []
            for k in ins[idx + 1:]:
                if k["gap"]:
                    break
                if k["m"] == "SHF" and k["ops"][0] == rx:
                    d = k["ops"][1]
                    if groups and groups[-1][0] == d:
                        groups[-1][1] += 1
                    else:
                        groups.append([d, 1])
                elif k["m"] == "OR" and k["ops"] == [rx, rx] and not groups:
                    continue
                else:
                    break
            sig = tuple((d, n) for d, n in groups)
            c.sites += 1
            if sig not in expected:
                c.err(f"{rel}:{i['no']}: IN UIO_IN is followed by shifts {list(sig)}, which is none of "
                      f"the recipes the table's PS2_CLK uio[{cb}] / PS2_DATA uio[{db}] allow: "
                      f"{[list(k) for k in expected]}")

    def _prof_ps2_host(self, rel, ins, clk, data, cb, db, outs, ins_p):
        """`ps2_host.asm` (issue #903): open-drain PS/2 host on PS2_CLK and
        PS2_DATA, publishing verified echoes / 0xFE retry markers on UO_OUT."""
        c = self.concrete
        self.check_ports(rel, ins, outs, ins_p, extra_out={"UO_OUT"})
        allowed_images = {0, clk, data, clk | data}
        seen_const_images = set()

        for i in ins:
            if i["m"] == "OUT" and i["ops"][0] == "UIO_OUT":
                c.sites += 1
                if i["ops"][1] != "R3":
                    c.err(f"{rel}:{i['no']}: OUT UIO_OUT from {i['raw_ops'][1]}; only R3 "
                          "(the open-drain pin-image register) may drive UIO_OUT")

        saw_clk_or = False
        for a, b in adjacent_pairs(ins):
            if (a["m"] == "LDI" and b["m"] == "OUT"
                    and b["ops"][0] == "UIO_OUT" and b["ops"][1] == a["ops"][0]):
                c.sites += 1
                v = self.imm(a["ops"][1])
                if v not in allowed_images:
                    c.err(f"{rel}:{a['no']}: open-drain pin image {a['raw_ops'][1]} is not one of "
                          f"0x00 / 0x{clk:02X} / 0x{data:02X} / 0x{clk | data:02X}")
                else:
                    seen_const_images.add(v)
            elif a["m"] == "LDI" and a["ops"][0] == "R2" and b["m"] == "OR" and b["ops"] == ["R3", "R2"]:
                c.sites += 1
                saw_clk_or = True
                if self.imm(a["ops"][1]) != clk:
                    c.err(f"{rel}:{a['no']}: CLK-release mask {a['raw_ops'][1]} feeding OR R3, R2 "
                          f"is not the table's PS2_CLK 0x{clk:02X}")

        if seen_const_images != allowed_images:
            c.err(f"{rel}: constant OUT UIO_OUT images are {sorted(seen_const_images)}; "
                  f"expected all four PS/2 host states {sorted(allowed_images)}")
        if not saw_clk_or:
            c.err(f"{rel}: missing `LDI R2, 0x{clk:02X}; OR R3, R2` CLK-release bit-drive site")

        run = 0
        saw_doubling = False
        for i in ins + [{"m": "", "ops": ["", ""], "no": 0}]:
            if i["m"] == "ADD" and i["ops"][0] == i["ops"][1]:
                run += 1
                continue
            if run:
                c.sites += 1
                saw_doubling = True
                if run != db:
                    c.err(f"{rel}:{i['no']}: a bit is moved by {run} doubling(s), but PS2_DATA is "
                          f"uio bit {db}")
            run = 0
        if not saw_doubling:
            c.err(f"{rel}: no `ADD Rx, Rx` bit-positioning run found for PS2_DATA uio[{db}]")

        first = next((i for i in ins if i["m"] == "LDI" and i["ops"][0] == "R3"), None)
        c.sites += 1
        if first is None or self.imm(first["ops"][1]) != (clk | data):
            c.err(f"{rel}: the first `LDI R3` is not the released-bus image 0x{clk | data:02X}")

        expected = {
            (("LEFT", 7 - cb), ("RIGHT", 7)): "CLK",
            (("LEFT", 7 - db), ("RIGHT", 7)): "DATA",
        }
        seen_shifts = set()
        for idx, i in enumerate(ins):
            if not (i["m"] == "IN" and i["ops"][1] == "UIO_IN"):
                continue
            rx, groups = i["ops"][0], []
            for k in ins[idx + 1:]:
                if k["gap"]:
                    break
                if k["m"] == "SHF" and k["ops"][0] == rx:
                    d = k["ops"][1]
                    if groups and groups[-1][0] == d:
                        groups[-1][1] += 1
                    else:
                        groups.append([d, 1])
                else:
                    break
            sig = tuple((d, n) for d, n in groups)
            c.sites += 1
            if sig not in expected:
                c.err(f"{rel}:{i['no']}: IN UIO_IN is followed by shifts {list(sig)}, which is none of "
                      f"the host recipes PS2_CLK uio[{cb}] / PS2_DATA uio[{db}] allow: "
                      f"{[list(k) for k in expected]}")
            else:
                seen_shifts.add(expected[sig])
        if seen_shifts != {"CLK", "DATA"}:
            c.err(f"{rel}: IN UIO_IN sites isolate {sorted(seen_shifts)}; expected both CLK and DATA")

    # --------------------------------------------------------- profile: onewire
    def prof_onewire(self, rel, ent, text):
        """The 1-Wire master (issue #447) and DS18B20 device (issue #904): DQ
        on the table's pin, open-drain (`UIO_OD`, checked with the other
        profiles in runtime_pin_mode), every pin image either 0 (assert) or
        the DQ mask (released), and every DQ sample masked with the DQ bit.
        Master images publish received bytes on the `onewire_result` port;
        `onewire_device` responder images drive DQ alone and touch no
        `uo_out` pin."""
        c = self.concrete
        ins = self.asm_instrs(text)
        outs = self.phase_ports("onewire", ["DQ"], "out")
        ins_p = self.phase_ports("onewire", ["DQ"], "in")
        is_device = "onewire_device" in ent.get("patterns", ())
        res = set() if is_device else self.phase_ports("onewire_result", PHASE_VOCAB["onewire_result"], "out")
        self.check_ports(rel, ins, outs | res, ins_p)
        mask = self.mask_of("onewire", "DQ")
        if not mask:
            c.err(f"{rel}: the table's onewire phase has no DQ pin")
            return
        # every LDI feeding an OUT UIO_OUT is the low image (0) or released
        for a, b in adjacent_pairs(ins):
            if a["m"] != "LDI" or b["m"] != "OUT":
                continue
            if b["ops"][0] != "UIO_OUT" or b["ops"][1] != a["ops"][0]:
                continue
            c.sites += 1
            v = self.imm(a["ops"][1])
            if v not in (0, mask):
                c.err(f"{rel}:{a['no']}: pin image {a['raw_ops'][1]} for OUT UIO_OUT; a 1-Wire "
                      f"{'device' if is_device else 'master'} writes only 0 (assert) or the released DQ mask 0x{mask:02X}")
        # each IN on the DQ pin's port: the next AND (on the IN's destination) masks the DQ bit
        self.check_in_and_role(rel, ins, "onewire", "DQ", "onewire DQ mask", "DQ")
        # and for master images, the byte results reach the result port
        if not is_device and not any(i["m"] == "OUT" and i["ops"][0] in res for i in ins):
            c.err(f"{rel}: no OUT to the onewire_result port; the received bytes "
                  "belong there")

    # -------------------------------------------------------- profile: dmx
    def prof_dmx512(self, rel, ent, text):
        """The DMX512 transmitter (issue #445): the same check shape as
        `prof_uart_tx`, against the table's own dmx512.TX pin."""
        self.check_tx_firmware(rel, text, "dmx512", "DMX512 TX")

    def prof_dmx512_rx(self, rel, ent, text):
        """Post-DR 0028 DMX512 receiver (issue #906): RX sampled on
        dmx512_rx.RX (`ui_in[1]`), decoded channel 1..3 bytes emitted to
        dmx512_rx_result (`uo_out[7:0]`), and one-hot push-pull channel strobes
        `CH1_STB`, `CH2_STB`, `CH3_STB` emitted in slot order on `uio[5..7]`
        (`UIO_DIR` checked by `runtime_pin_mode`)."""
        c = self.concrete
        ins = self.asm_instrs(text)
        rx_in = self.phase_ports("dmx512_rx", ["RX"], "in")
        stb_out = self.phase_ports("dmx512_rx", ["CH1_STB", "CH2_STB", "CH3_STB"], "out")
        res_out = self.phase_ports("dmx512_rx_result", PHASE_VOCAB["dmx512_rx_result"], "out")
        self.check_ports(rel, ins, stb_out | res_out, rx_in)
        self.check_first_ldi_mask(
            rel, ins, "R1", "dmx512_rx", "RX", "RX bit-mask", "RX bit mask", "dmx512_rx_mask"
        )
        self.check_in_and_role(
            rel, ins, "dmx512_rx", "RX", "dmx512_rx RX mask", "RX", pattern="dmx512_rx_mask"
        )
        ch1_stb = self.mask_of("dmx512_rx", "CH1_STB")
        ch2_stb = self.mask_of("dmx512_rx", "CH2_STB")
        ch3_stb = self.mask_of("dmx512_rx", "CH3_STB")
        allowed_stb = {0, ch1_stb, ch2_stb, ch3_stb}
        nonzero_strobes: list[int] = []
        for idx, i in enumerate(ins):
            if not (i["m"] == "OUT" and i["ops"][0] == "UIO_OUT"):
                continue
            c.sites += 1
            _j, w = self.prev_write(ins, idx, i["ops"][1])
            val = self.imm(w["ops"][1]) if w and w["m"] == "LDI" else None
            if val not in allowed_stb:
                c.err(
                    f"{rel}:{i['no']}: {format_instr(i)} writes "
                    f"{'unresolved' if val is None else f'0x{val:02X}'}; dmx512_rx allows only "
                    f"0x00 and one-hot CH1_STB/CH2_STB/CH3_STB masks "
                    f"(0x{ch1_stb:02X}, 0x{ch2_stb:02X}, 0x{ch3_stb:02X}; pattern dmx512_rx_strobes)"
                )
            elif val != 0:
                nonzero_strobes.append(val)
        c.sites += 1
        if nonzero_strobes != [ch1_stb, ch2_stb, ch3_stb]:
            c.err(
                f"{rel}: non-zero UIO_OUT strobes {[f'0x{x:02X}' for x in nonzero_strobes]} "
                f"!= expected [0x{ch1_stb:02X}, 0x{ch2_stb:02X}, 0x{ch3_stb:02X}] "
                "(CH1_STB, CH2_STB, CH3_STB)"
            )
        for port in sorted(res_out):
            c.sites += 1
            computed_count = 0
            for idx, i in enumerate(ins):
                if i["m"] == "OUT" and i["ops"][0].upper() == port:
                    _j, w = self.prev_write(ins, idx, i["ops"][1])
                    if w is not None and w["m"] != "LDI":
                        computed_count += 1
            if computed_count < 3:
                c.err(
                    f"{rel}: expected 3 computed (CH1..CH3) `OUT {port}, Rx` sites, found "
                    f"{computed_count} (pattern dmx512_rx_strobes)"
                )

    # ------------------------------------------------------ profile: nec_ir
    def prof_nec_ir(self, rel, ent, text):
        """The NEC infrared transmitter (issue #448): IR_TX driven on the
        table's nec_ir_tx.IR_TX pin, the same shape as `prof_dmx512` --
        the first `LDI R1, imm` is the carrier-high pin image (also the
        bit-7 mask), every ALU-mask LDI must be a pin mask, and an
        `AND Rx, R1` bit-isolation site must exist. The program reads no
        pin: the receiver-module input (nec_ir_rx.IR_RX on ui_in) is
        sampled by `nec_ir_rx.asm` (`prof_nec_ir_rx`), not this TX image,
        so no IN port is allowed."""
        self.check_tx_firmware(rel, text, "nec_ir_tx", "NEC IR TX", "IR_TX")

    # -------------------------------------------------- profile: nec_ir_rx
    def prof_nec_ir_rx(self, rel, ent, text):
        """The NEC infrared receiver (issue #488): IR_RX sampled from the
        table's nec_ir_rx.IR_RX pin, the frame's result bytes written to
        the nec_ir_rx_result port (address, then command). The recipe the
        table pins: the first `LDI R1, imm` is the IR_RX bit mask, every
        `IN Rx, UI_IN` sample is masked by `AND Rx, Ry` whose nearest LDI
        is that mask, and at least one `OUT UO_OUT` must carry a computed
        value (a byte read back from program memory, never a constant).
        The program writes nothing else: no uio port, no pin-mode
        register."""
        c = self.concrete
        ins = self.asm_instrs(text)
        in_ports = self.phase_ports("nec_ir_rx", ["IR_RX"], "in")
        res = self.phase_ports("nec_ir_rx_result", PHASE_VOCAB["nec_ir_rx_result"], "out")
        self.check_ports(rel, ins, res, in_ports)
        self.check_first_ldi_mask(rel, ins, "R1", "nec_ir_rx", "IR_RX", "IR_RX bit-mask",
                                  "IR_RX mask", "nec_ir_rx_mask")
        self.check_in_and_role(rel, ins, "nec_ir_rx", "IR_RX", "nec_ir_rx IR_RX mask",
                               "IR_RX", pattern="nec_ir_rx_mask")
        for port in sorted(res):
            c.sites += 1
            computed = False
            for idx, i in enumerate(ins):
                if i["m"] == "OUT" and i["ops"][0].upper() == port:
                    _j, w = self.prev_write(ins, idx, i["ops"][1])
                    computed |= w is not None and w["m"] not in ("LDI",)
            if not computed:
                c.err(f"{rel}: no `OUT {port}, Rx` emits a decoded (computed) byte; only "
                      f"constants reach the nec_ir_rx_result port (pattern nec_ir_rx_mask)")

    # -------------------------------------------------------- profile: i2s
    def prof_i2s(self, rel, ent, text):
        """The I2S transmitter (issue #451): BCLK, WS and SD all driven on
        the table's i2s pins and nothing read. Every `OUT UO_OUT` comes from
        R1 (the pin image); every `LDI Rn, imm` feeding an AND/OR/XOR is one
        of the table's three pin masks (as either operand: `AND R1, R0` after
        `LDI R1, SD` isolates SD), or the PM_ADDR wrap constant when the
        result goes straight to `WCTL PM_ADDR`; every `LDI R1, imm` is an
        image of the idle/pad levels (0, the WS mask) or the SD mask, or the
        table-base constant that goes to `WCTL PM_ADDR`. The three masks
        must each be used (SD isolated by `AND Rx, R0`, BCLK and WS ORed in)."""
        c = self.concrete
        ins = self.asm_instrs(text)
        outs = self.phase_ports("i2s", ["BCLK", "WS", "SD"], "out")
        self.check_ports(rel, ins, outs, set())
        m = {r: self.mask_of("i2s", r) for r in ("BCLK", "WS", "SD")}
        pin_masks = set(m.values())
        used = set()

        def pm_addr_next(idx, reg, hops):
            """True when `reg` reaches a `WCTL PM_ADDR, reg` within `hops`
            instructions (no other write to it in between)."""
            for k in ins[idx + 1: idx + 1 + hops]:
                if k["m"] == "WCTL" and ctl_reg_name(k["ops"][0]) == "PM_ADDR" and k["ops"][1] == reg:
                    return True
                if k["m"] in self.WRITES and k["ops"][0] == reg:
                    return False
            return False

        for idx, i in enumerate(ins):
            if i["m"] == "OUT" and i["ops"][0] == "UO_OUT":
                c.sites += 1
                if i["ops"][1] != "R1":
                    c.err(f"{rel}:{i['no']}: OUT UO_OUT from {i['raw_ops'][1]}; only R1 (the pin image) may drive the pins")
            nxt = ins[idx + 1] if idx + 1 < len(ins) else None
            if i["m"] == "LDI" and nxt is not None and not nxt["gap"] \
                    and nxt["m"] in ("AND", "OR", "XOR") and i["ops"][0] in nxt["ops"]:
                v = self.imm(i["ops"][1])
                c.sites += 1
                if v in pin_masks:
                    used.add(v)
                elif not pm_addr_next(idx + 1, nxt["ops"][0], 3):
                    c.err(f"{rel}:{i['no']}: ALU mask {format_instr(i)} feeding {nxt['m']} is not one of "
                          f"the table's i2s pin masks {sorted(f'0x{x:02X}' for x in pin_masks)} "
                          "(nor a PM_ADDR wrap constant)")
            if i["m"] == "LDI" and i["ops"][0] == "R1":
                v = self.imm(i["ops"][1])
                c.sites += 1
                if v not in (0, m["WS"], m["SD"]) and not pm_addr_next(idx, "R1", 1):
                    c.err(f"{rel}:{i['no']}: pin image {format_instr(i)} is not 0, the table's WS mask "
                          f"0x{m['WS']:02X} or SD mask 0x{m['SD']:02X}")
        for role in ("BCLK", "WS", "SD"):
            if m[role] not in used:
                c.err(f"{rel}: no ALU-mask site uses the table's i2s {role} mask 0x{m[role]:02X} (pattern i2s_images)")
        if not any(i["m"] == "AND" and i["ops"][1] == "R0" for i in ins):
            c.err(f"{rel}: no `AND Rx, R0` SD-isolation site found")

    # ----------------------------------------------------- profile: i2s_rx
    def prof_i2s_rx(self, rel, ent, text):
        """Philips I2S stereo receiver (issue #907): RX_WS, RX_BCLK, and RX_SD
        sampled on dedicated inputs (UI_IN), recovered stereo bytes published
        on i2s_rx_result (UO_OUT), and one-hot push-pull byte strobes driven on
        UIO_OUT (with WCTL UIO_DIR / UIO_OD checked against pin_modes.i2s_rx by
        runtime_pin_mode)."""
        c = self.concrete
        ins = self.asm_instrs(text)
        stb_roles = ("L_HI_STB", "L_LO_STB", "R_HI_STB", "R_LO_STB")
        in_roles = ("RX_WS", "RX_BCLK", "RX_SD")
        outs = self.phase_ports("i2s_rx", stb_roles, "out")
        res = self.phase_ports("i2s_rx_result", PHASE_VOCAB["i2s_rx_result"], "out")
        in_ports = self.phase_ports("i2s_rx", in_roles, "in")
        self.check_ports(rel, ins, outs | res, in_ports)
        if len(in_ports) != 1:
            c.err(f"{rel}: i2s_rx inputs span ports {sorted(in_ports)}; "
                  "single-IN simultaneous capture requires one input port")
            return
        in_port = next(iter(in_ports))
        first_r1 = self.check_first_ldi_mask(
            rel, ins, "R1", "i2s_rx", "RX_BCLK",
            "RX_BCLK bit-mask", "RX_BCLK mask", "i2s_rx_masks",
        )
        for i in ins:
            if i["m"] in self.WRITES and i["ops"][0] == "R1" and i is not first_r1:
                c.sites += 1
                c.err(f"{rel}:{i['no']}: R1 is overwritten by `{format_instr(i)}`; "
                      "R1 must preserve the RX_BCLK mask throughout")
        in_masks = {r: self.mask_of("i2s_rx", r) for r in in_roles}
        mask_set = set(in_masks.values())
        self.check_mask_sites(rel, ins, mask_set, "I2S RX")
        seen_in_masks: set[int] = set()
        for idx, i in enumerate(ins):
            if not (i["m"] == "IN" and i["ops"][1] == in_port):
                continue
            rx = i["ops"][0]
            found = None
            for j in range(idx + 1, len(ins)):
                k = ins[j]
                if k["m"] == "IN":
                    break
                if k["m"] == "AND" and k["ops"][0] == rx:
                    found = (j, k)
                    break
            c.sites += 1
            if not found:
                c.err(f"{rel}:{i['no']}: IN {in_port} into {rx} has no isolating "
                      f"`AND {rx}, Ry` before the next IN (pattern i2s_rx_masks)")
                continue
            j, k = found
            _jw, w = self.prev_write(ins, j, k["ops"][1])
            v = self.imm(w["ops"][1]) if w and w["m"] == "LDI" else None
            if v not in mask_set:
                c.err(f"{rel}:{k['no']}: IN {in_port} at line {i['no']} is masked by "
                      f"`{format_instr(k)}` ({'unresolved' if v is None else f'0x{v:02X}'}), "
                      f"expected one of {sorted(f'0x{m:02X}' for m in mask_set)}")
            else:
                seen_in_masks.add(v)
        for role, mask_val in in_masks.items():
            if mask_val not in seen_in_masks:
                c.err(f"{rel}: no `IN Rx, {in_port}` sample isolates the table's "
                      f"i2s_rx {role} mask 0x{mask_val:02X} (pattern i2s_rx_masks)")

        stb_masks = [self.mask_of("i2s_rx", r) for r in stb_roles]
        allowed_uio = {0, *stb_masks}
        seen_strobes: list[int] = []
        for idx, i in enumerate(ins):
            if not (i["m"] == "OUT" and i["ops"][0] == "UIO_OUT"):
                continue
            c.sites += 1
            _jw, w = self.prev_write(ins, idx, i["ops"][1])
            v = self.imm(w["ops"][1]) if w and w["m"] == "LDI" else None
            if v not in allowed_uio:
                c.err(f"{rel}:{i['no']}: `{format_instr(i)}` writes "
                      f"{'non-constant' if v is None else f'0x{v:02X}'} to UIO_OUT; "
                      f"i2s_rx allows only 0x00 and one-hot strobes "
                      f"{[f'0x{m:02X}' for m in stb_masks]} (pattern i2s_rx_strobes)")
            elif v != 0:
                seen_strobes.append(v)
        if seen_strobes != stb_masks:
            c.err(f"{rel}: non-zero OUT UIO_OUT strobe sequence is "
                  f"{[f'0x{m:02X}' for m in seen_strobes]}, expected one-hot "
                  f"(L_HI_STB, L_LO_STB, R_HI_STB, R_LO_STB) = "
                  f"{[f'0x{m:02X}' for m in stb_masks]} (pattern i2s_rx_strobes)")

        # Map any instruction index preceded by an unconditional `JMP`/`HALT`
        # and a `<lbl>:` target to its `BZ <lbl>` / `BNZ <lbl>` branch site so
        # `prev_write` resolves across the conditional branch rather than
        # scanning through dead fall-through before the `JMP`.
        branch_site_for_ins: dict[int, int] = {}
        raw_lines = text.splitlines()
        lbl_only_re = re.compile(r"^\s*(\w+):\s*$")
        for idx, i in enumerate(ins):
            prev_line_no = ins[idx - 1]["no"] if idx > 0 else 0
            saw_uncond = False
            entry_lbl: str | None = None
            for ln in raw_lines[prev_line_no: i["no"] - 1]:
                code = ln.split(";", 1)[0].strip()
                if not code:
                    continue
                m_lbl = lbl_only_re.match(code)
                if m_lbl:
                    if saw_uncond:
                        entry_lbl = m_lbl.group(1)
                    continue
                toks = code.split()
                if toks and toks[0].upper() in ("JMP", "HALT"):
                    saw_uncond = True
            if saw_uncond and i["label"]:
                entry_lbl = i["label"]
            if entry_lbl:
                for lno, raw_ln in enumerate(raw_lines, 1):
                    toks = raw_ln.split(";", 1)[0].strip().split()
                    if len(toks) == 2 and toks[0].upper() in ("BZ", "BNZ") and toks[1] == entry_lbl:
                        b_idx = max((k for k, ins_k in enumerate(ins) if ins_k["no"] <= lno), default=-1)
                        if b_idx >= 0:
                            branch_site_for_ins[idx] = b_idx + 1
                        break

        def prev_write_cfg(idx: int, reg: str):
            reg_u = reg.upper()
            cur = idx
            visited: set[int] = set()
            while cur > 0 and cur not in visited:
                visited.add(cur)
                if cur in branch_site_for_ins:
                    cur = branch_site_for_ins[cur]
                    continue
                j = cur - 1
                if ins[j]["m"] in self.WRITES and ins[j]["ops"][0] == reg_u:
                    return j, ins[j]
                cur = j
            return None, None

        computed_uo = 0
        for idx, i in enumerate(ins):
            if i["m"] == "OUT" and i["ops"][0] == "UO_OUT":
                c.sites += 1
                _jw, w = prev_write_cfg(idx, i["ops"][1])
                if w is not None and w["m"] != "LDI":
                    computed_uo += 1
        if computed_uo < 4:
            c.err(f"{rel}: expected >= 4 computed stereo byte `OUT UO_OUT` writes, "
                  f"found {computed_uo} (pattern i2s_rx_strobes)")

    # -------------------------------------------------------- profile: swd
    def prof_swd(self, rel, ent, text):
        """The SWD probe (issue #452, DR 0018 note of 2026-11-19): SWCLK and
        SWDIO push-pull on the table's swd pins, SWDIO released (its UIO_DIR
        bit cleared) for the target-driven response phases. Checks the
        preloaded image pair, every per-bit pin image, the UIO_DIR values
        and the sample mask against the table's `swd` phase."""
        c = self.concrete
        ins = self.asm_instrs(text)
        clk, dio = self.mask_of("swd", "SWCLK"), self.mask_of("swd", "SWDIO")
        if not clk or not dio:
            c.err(f"{rel}: the table's swd phase has no SWCLK / SWDIO pin")
            return
        outs = self.phase_ports("swd", ["SWCLK", "SWDIO"], "out")
        ins_p = self.phase_ports("swd", ["SWDIO"], "in")
        # the probe reports each response sample on the result port UO_OUT
        # (as every result-carrying image does); the swd phase itself has no
        # uo_out pin role, so it is allowed here explicitly
        self.check_ports(rel, ins, outs, ins_p, extra_out={"UO_OUT"})
        images = {0, clk, dio, clk | dio}
        # the preloaded pair: R0 holds the SWCLK-low/SWDIO-high image (which
        # doubles as the SWDIO mask), R1 the SWCLK-high/SWDIO-high image
        first: dict[str, int | None] = {"R0": None, "R1": None}
        for i in ins:
            if i["m"] == "LDI" and i["ops"][0] in first and first[i["ops"][0]] is None:
                first[i["ops"][0]] = self.imm(i["ops"][1])
        c.sites += 2
        if first["R0"] != dio or first["R1"] != (clk | dio):
            c.err(f"{rel}: the preloaded images are R0={first['R0']} R1={first['R1']}; "
                  f"the SWDIO-high pair is 0x{dio:02X} (SWCLK low) and 0x{clk | dio:02X} "
                  "(SWCLK high)")
        # every LDI immediately feeding OUT UIO_OUT is one of the four images
        for a, b in adjacent_pairs(ins):
            if (a["m"] == "LDI" and b["m"] == "OUT"
                    and b["ops"][0] == "UIO_OUT" and b["ops"][1] == a["ops"][0]):
                c.sites += 1
                if self.imm(a["ops"][1]) not in images:
                    c.err(f"{rel}:{a['no']}: pin image {a['raw_ops'][1]} is not one of "
                          f"0x00 / 0x{clk:02X} / 0x{dio:02X} / 0x{clk | dio:02X} "
                          "(the four SWCLK x SWDIO combinations)")
        # every OUT UIO_OUT reads a preloaded image register or the scratch
        for i in ins:
            if i["m"] == "OUT" and i["ops"][0] == "UIO_OUT":
                c.sites += 1
                if i["ops"][1] not in ("R0", "R1", "R3"):
                    c.err(f"{rel}:{i['no']}: OUT UIO_OUT from {i['raw_ops'][1]}; only R0/R1 "
                          "(the preloaded pair) or R3 (a per-bit image) may drive the lines")
        # every WCTL UIO_DIR releases SWDIO or drives both; UIO_OD never appears
        for a, b in adjacent_pairs(ins):
            if (a["m"] == "LDI" and b["m"] == "WCTL"
                    and ctl_reg_name(b["ops"][0]) == "UIO_DIR"
                    and b["ops"][1] == a["ops"][0]):
                c.sites += 1
                if self.imm(a["ops"][1]) not in (clk, clk | dio):
                    c.err(f"{rel}:{a['no']}: WCTL UIO_DIR writes {a['raw_ops'][1]}; the probe "
                          f"uses 0x{clk:02X} (SWDIO released) and 0x{clk | dio:02X} (both driven)")
        if any(i["m"] == "WCTL" and ctl_reg_name(i["ops"][0]) == "UIO_OD" for i in ins):
            c.sites += 1
            c.err(f"{rel}: writes WCTL UIO_OD; the swd profile drives push-pull only")
        # the swd_sample pattern: each response sample isolates the SWDIO bit
        # with the mask register that holds the SWDIO-high image (R0)
        sample_masks(c, rel, ins, "UIO_IN", "R0", f"R0 = 0x{dio:02X}, the SWDIO mask")

    # -------------------------------------- profiles: host transactions (#1045)
    def check_txn(self, rel, text, phase, inputs):
        """Check every transaction-template mode write against the phase's roles."""
        c = self.concrete
        ins = self.asm_instrs(text)
        self.check_ports(rel, ins, self.phase_ports(phase, PHASE_VOCAB[phase], "out"),
                         self.phase_ports(phase, inputs, "in"))
        modes = self.pin_modes[phase]
        required = {"UIO_DIR": {modes["uio_dir"]}, "UIO_OD": set()}
        if modes["uio_od"]:
            required["UIO_OD"].add(modes["uio_od"])
        if phase == "swd_txn":
            required["UIO_DIR"].add(modes["uio_dir"] & ~self.mask_of(phase, "SWDIO"))
        seen = {"UIO_DIR": set(), "UIO_OD": set()}
        lines = text.splitlines()
        for idx, inst in enumerate(ins):
            if inst["m"] != "WCTL":
                continue
            reg = ctl_reg_name(inst["ops"][0])
            if reg not in required:
                continue
            c.sites += 1
            _, writer = self.prev_write(ins, idx, inst["ops"][1])
            value = None
            if writer and writer["m"] == "LDI":
                # Only a straight-line literal reaches this write. OUT may
                # preload the pad latch between the LDI and the mode change.
                span = lines[writer["no"]:inst["no"]]
                if not any(":" in line.split(";", 1)[0] for line in span):
                    value = self.imm(writer["ops"][1])
            if value not in required[reg]:
                c.err(f"{rel}:{inst['no']}: WCTL {reg} needs a literal mode from "
                      f"{sorted(required[reg])}, got {value}")
            else:
                seen[reg].add(value)
        for reg, values in required.items():
            for missing in sorted(values - seen[reg]):
                c.err(f"{rel}: missing WCTL {reg} mode 0x{missing:02X}")

    def check_txn_i2c_masks(self, rel, text):
        """Bind each line mask to its role: a poll loop (`BZ` back to its own
        `IN`) waits for SCL, every other sample reads SDA, or both lines when
        an `XOR` compares them."""
        c = self.concrete
        ins = self.asm_instrs(text)
        scl, sda = self.mask_of("i2c_txn", "SCL"), self.mask_of("i2c_txn", "SDA")
        lines = text.splitlines()
        polls = samples = 0
        for idx, inst in enumerate(ins[:-1]):
            if inst["m"] != "IN" or inst["ops"][1] != "UIO_IN":
                continue
            c.sites += 1
            test = ins[idx + 1]
            # `parse_lines` omits branches: read the one after the test.
            after = [code.split() for code in (line.split(";", 1)[0] for line in lines[test["no"]:])
                     if code.strip()]
            branch = after[0] if after else [""]
            value = None
            if test["m"] == "AND" and test["ops"][0] == inst["ops"][0]:
                _, writer = self.prev_write(ins, idx + 1, test["ops"][1])
                if writer and writer["m"] == "LDI":
                    value = self.imm(writer["ops"][1])
            poll = False
            if branch[0].upper() == "BZ":
                label = branch[1] + ":"
                for line in reversed(lines[:inst["no"] - 1]):
                    code = line.split(";", 1)[0].strip()
                    if code:
                        poll = code.upper() == label.upper()
                        break
            if poll:
                polls += 1
                want = scl
            elif branch[0].upper() == "XOR":
                want = scl | sda
            else:
                samples += 1
                want = sda
            if value != want:
                c.err(f"{rel}:{inst['no']}: this {'SCL poll' if poll else 'line sample'} "
                      f"needs the literal mask 0x{want:02X}, got {value}")
        if not polls or not samples:
            c.err(f"{rel}: expected both SCL polls and SDA samples")

    def check_txn_swd_masks(self, rel, text):
        """The preloaded images and the sample mask name SWDIO and SWCLK."""
        c = self.concrete
        ins = self.asm_instrs(text)
        clk, dio = self.mask_of("swd_txn", "SWCLK"), self.mask_of("swd_txn", "SWDIO")
        first = {"R0": None, "R1": None}
        for inst in ins:
            if inst["m"] == "LDI" and inst["ops"][0] in first and first[inst["ops"][0]] is None:
                first[inst["ops"][0]] = self.imm(inst["ops"][1])
        c.sites += 2
        if first != {"R0": dio, "R1": clk | dio}:
            c.err(f"{rel}: preloaded images {first}; want R0=0x{dio:02X} (SWDIO) "
                  f"and R1=0x{clk | dio:02X} (SWCLK|SWDIO)")
        sample_masks(c, rel, ins, "UIO_IN", "R0", f"R0 = 0x{dio:02X}, the SWDIO mask")

    def prof_i2c_txn(self, rel, ent, text):
        self.check_txn(rel, text, "i2c_txn", ["SCL", "SDA"])
        self.check_txn_i2c_masks(rel, text)

    def prof_swd_txn(self, rel, ent, text):
        self.check_txn(rel, text, "swd_txn", ["SWDIO"])
        self.check_txn_swd_masks(rel, text)

    # ------------------------------------------------------- profile: jtag
    def prof_jtag(self, rel, ent, text):
        """IEEE 1149.1 JTAG controller (issue #859): TMS, TDI and TCK driven
        push-pull on the table's `jtag` pins (UIO_DIR = TMS|TDI|TCK, UIO_OD = 0)
        and TDO sampled on `jtag.TDO`, streaming masked TDO samples onto UO_OUT.
        Checks: ports match, first LDI R0 is the idle TMS-high/TCK-low image
        and first LDI R1 is the push-pull UIO_DIR mask, every UIO_OUT write uses
        only TMS|TDI|TCK bits (and exercises all three), UIO_OD is never
        written, and every IN UIO_IN is immediately masked by AND Rx, R0 whose
        nearest LDI R0 equals the TDO mask."""
        c = self.concrete
        ins = self.asm_instrs(text)
        tms = self.mask_of("jtag", "TMS")
        tdi = self.mask_of("jtag", "TDI")
        tdo = self.mask_of("jtag", "TDO")
        tck = self.mask_of("jtag", "TCK")
        if not (tms and tdi and tdo and tck):
            c.err(f"{rel}: the table's jtag phase is missing TMS / TDI / TDO / TCK")
            return
        out_mask = tms | tdi | tck
        outs = self.phase_ports("jtag", ["TMS", "TDI", "TCK"], "out")
        ins_p = self.phase_ports("jtag", ["TDO"], "in")
        self.check_ports(rel, ins, outs, ins_p, extra_out={"UO_OUT"})

        first: dict[str, int | None] = {"R0": None, "R1": None}
        for i in ins:
            if i["m"] == "LDI" and i["ops"][0] in first and first[i["ops"][0]] is None:
                first[i["ops"][0]] = self.imm(i["ops"][1])
        c.sites += 2
        if first["R0"] != tms or first["R1"] != out_mask:
            c.err(
                f"{rel}: preloaded setup registers are R0={first['R0']} R1={first['R1']}; "
                f"expected R0=0x{tms:02X} (idle TMS=1, TCK=0) and R1=0x{out_mask:02X} "
                "(UIO_DIR = TMS|TDI|TCK)"
            )

        def possible_bits(idx, reg):
            """Bound the local pin-image expression; pattern data may have any bit set."""
            pos, w = self.prev_write(ins, idx, reg)
            if w is None:
                return 0xFF
            op = w["m"]
            lhs, rhs = w["ops"]
            if op == "LDI":
                value = self.imm(rhs)
                return 0xFF if value is None else value
            if op == "AND":
                return possible_bits(pos, lhs) & possible_bits(pos, rhs)
            if op == "OR":
                return possible_bits(pos, lhs) | possible_bits(pos, rhs)
            if op == "SHF" and rhs == "LEFT":
                return (possible_bits(pos, lhs) << 1) & 0xFF
            return 0xFF

        driven_union = 0
        for idx, i in enumerate(ins):
            if i["m"] != "OUT" or i["ops"][0] != "UIO_OUT":
                continue
            c.sites += 1
            reg = i["ops"][1]
            pos, w = self.prev_write(ins, idx, reg)
            bits = possible_bits(idx, reg)
            if bits & ~out_mask:
                c.err(f"{rel}:{i['no']}: pin image {format_instr(i)} sets bit(s) outside "
                      f"TMS|TDI|TCK mask 0x{out_mask:02X} (possible bits 0x{bits:02X})")
            elif w is None or w["m"] not in ("LDI", "SHF", "OR"):
                c.err(f"{rel}:{i['no']}: unrecognised OUT UIO_OUT source {reg}")
            elif w["m"] == "SHF" and bits != tdi:
                c.err(f"{rel}:{i['no']}: shifted data mask 0x{bits:02X}, expected jtag.TDI 0x{tdi:02X}")
            elif w["m"] == "OR":
                # TCK must be high on every iteration, even when the pattern bit is zero.
                _, clock = self.prev_write(ins, pos, reg)
                fixed_clock = clock and clock["m"] == "LDI" and self.imm(clock["ops"][1]) == tck
                if not fixed_clock or possible_bits(pos, w["ops"][1]) != tdi:
                    c.err(f"{rel}:{i['no']}: computed OUT UIO_OUT must OR the fixed TCK mask "
                          f"0x{tck:02X} with the shifted TDI bit")
            driven_union |= bits
        c.sites += 1
        if driven_union != out_mask:
            c.err(
                f"{rel}: OUT UIO_OUT images cover mask 0x{driven_union:02X}, expected "
                f"all of TMS|TDI|TCK = 0x{out_mask:02X}"
            )

        for idx, i in enumerate(ins):
            if i["m"] == "WCTL":
                reg_name = ctl_reg_name(i["ops"][0])
                if reg_name == "UIO_DIR":
                    c.sites += 1
                    _k, w = self.prev_write(ins, idx, i["ops"][1])
                    v = self.imm(w["ops"][1]) if (w and w["m"] == "LDI") else None
                    if v != out_mask:
                        c.err(
                            f"{rel}:{i['no']}: WCTL UIO_DIR writes "
                            f"{None if v is None else f'0x{v:02X}'}, expected 0x{out_mask:02X}"
                        )
                elif reg_name == "UIO_OD":
                    c.sites += 1
                    c.err(f"{rel}:{i['no']}: writes WCTL UIO_OD; the jtag profile drives push-pull only")

        sample_masks(c, rel, ins, "UIO_IN", "R0", f"R0 = 0x{tdo:02X}, the TDO mask")
        for idx, i in enumerate(ins):
            if i["m"] == "IN" and i["ops"][1] == "UIO_IN":
                c.sites += 1
                _k, w = self.prev_write(ins, idx, "R0")
                v = self.imm(w["ops"][1]) if (w and w["m"] == "LDI") else None
                if v != tdo:
                    c.err(
                        f"{rel}:{i['no']}: R0 holds {None if v is None else f'0x{v:02X}'} at IN UIO_IN, "
                        f"expected TDO mask 0x{tdo:02X}"
                    )

    # ------------------------------------------------------ profile: can
    def prof_can(self, rel, ent, text):
        """The CAN 2.0A node (issue #450 on DR 0010's pins; issue #885 bus-row
        conversation pair when `on: "can"` is set in DR 0030's inventory).
        CAN_TXD is driven push-pull on the table's can.CAN_TXD pin and CAN_RXD
        is sampled on can.CAN_RXD. On DR 0010 (`can_2a.asm`), UIO_DIR is scratch
        (7 writes starting at 0x05) and R3 holds 0x01; on DR 0030's bus row
        (`can_peer.asm`, `can_sender.asm`), UIO_DIR is written once (`0x20`,
        checked with `UIO_OD = 0x00` by `runtime_pin_mode`), R1 holds the
        permanent CAN_RXD mask (`0x40`), and every `OUT UIO_OUT` writes `0x00`
        (dominant) or `0x20` (recessive)."""
        c = self.concrete
        ins = self.asm_instrs(text)
        outs = self.phase_ports("can", ["CAN_TXD"], "out")
        ins_p = self.phase_ports("can", ["CAN_RXD"], "in")
        self.check_ports(rel, ins, outs, ins_p, extra_out={"UO_OUT"})
        mask = self.mask_of("can", "CAN_RXD")
        tx_mask = self.mask_of("can", "CAN_TXD")
        in_port = next(iter(ins_p), "UI_IN")
        out_port = next(iter(outs), "UO_OUT")
        on_row = "on" in ent
        mask_reg = "R1" if on_row else "R3"
        self.check_first_ldi_mask(rel, ins, mask_reg, "can", "CAN_RXD", "CAN_RXD-mask", "CAN_RXD mask",
                                  "can_images")
        dir_writes = [i for i in ins
                      if i["m"] == "WCTL" and ctl_reg_name(i["ops"][0]) == "UIO_DIR"]
        if on_row:
            self.in_and_sites(rel, ins, lambda _i: (mask, "CAN_RXD mask"), port=in_port)
            c.sites += 1
            if len(dir_writes) != 1:
                c.err(f"{rel}: {len(dir_writes)} `WCTL UIO_DIR` sites; bus-row CAN must write "
                      "WCTL UIO_DIR once (0x20, never as scratch)")
            for idx, i in enumerate(ins):
                if i["m"] == "OUT" and i["ops"][0] == out_port:
                    c.sites += 1
                    _j, w = self.prev_write(ins, idx, i["ops"][1])
                    val = self.imm(w["ops"][1]) if w and w["m"] == "LDI" else None
                    if val not in (0, tx_mask):
                        c.err(f"{rel}:{i['no']}: OUT {out_port} must write 0x00 (dominant) or "
                              f"0x{tx_mask:02X} (recessive CAN_TXD)")
        else:
            # DR 0010 records that this image uses UIO_DIR as scratch (no
            # pin_modes entry can express it): pin the write-site count and the
            # setup value, so a change to the scratch use must update the record.
            c.sites += 1
            if len(dir_writes) != CAN_UIO_DIR_WRITE_SITES:
                c.err(f"{rel}: {len(dir_writes)} `WCTL UIO_DIR` sites but DR 0010's can "
                      f"section records {CAN_UIO_DIR_WRITE_SITES} (UIO_DIR scratch use); "
                      "update the record and CAN_UIO_DIR_WRITE_SITES together")
            first_dir = dir_writes[0] if dir_writes else None
            prev = None
            if first_dir is not None:
                idx0 = ins.index(first_dir)
                prev = ins[idx0 - 1] if idx0 else None
            c.sites += 1
            if not (prev and not first_dir["gap"]
                    and prev["m"] == "LDI" and prev["ops"][0] == first_dir["ops"][1]
                    and self.imm(prev["ops"][1]) == CAN_UIO_DIR_SETUP):
                c.err(f"{rel}: the first `WCTL UIO_DIR` is not preceded by `LDI <reg>, "
                      f"0x{CAN_UIO_DIR_SETUP:02X}` (DR 0010's can section records the "
                      "scratch counter starting there)")
            for i in ins:
                if i["m"] == "OUT" and i["ops"][0] == "UO_OUT":
                    c.sites += 1
                    if i["ops"][1] not in ("R1", "R3"):
                        c.err(f"{rel}:{i['no']}: OUT UO_OUT from {i['raw_ops'][1]}; only R1 "
                              "(the LINE_OUT pair / status register) or R3 (recessive) "
                              "may drive CAN_TXD")
        sample_masks(c, rel, ins, in_port, mask_reg, f"{mask_reg} = 0x{mask:02X}, the CAN_RXD mask")

    # ------------------------------------------------------- profile: benches
    def need(self, text, pattern, rel, what, flags=re.M):
        m = re.search(pattern, text, flags)
        if not m:
            self.concrete.err(f"{rel}: cannot find {what} (unsupported/missing extraction pattern)")
        else:
            self.concrete.sites += 1
        return m

    def check_pb(self, rel, what, port, bit, phase, role):
        """Bench (port, bit) vs the table; bench ports uio_in/uio_out both mean uio."""
        want = self.role_pin(phase, role)
        norm = "uio" if port in ("uio_in", "uio_out") else port
        if want is None:
            self.concrete.err(f"{rel}: table has no {phase}.{role} pin to compare with {what}")
        elif (norm, bit) != want:
            self.concrete.err(
                f"{rel}: {what} is {port}[{bit}] but the table assigns {phase}.{role} to "
                f"{want[0]}[{want[1]}]"
            )

    def check_bench_pin(self, rel, text, phase, role="TX", name="TX"):
        """The bench pin extraction shared by every `<NAME>_PIN, <NAME>_BIT`
        bench (`prof_bench_uart`, `prof_bench_dmx512`, `prof_bench_nec_ir`,
        `prof_bench_i2s`, `prof_bench_ws2812`, `prof_bench_can`,
        `prof_bench_spi`, `prof_bench_i2c` and `prof_bench_eth_10bt`): the bench's
        <name>_PIN/<name>_BIT against the table's <phase>.<role> pin. Returns
        the bench's port, or None when the constants are not found."""
        m = self.need(text, rf'^{name}_PIN,\s*{name}_BIT\s*=\s*"(\w+)",\s*(\d+)', rel,
                      f"{name}_PIN, {name}_BIT")
        if not m:
            return None
        self.check_pb(rel, f"{name}_PIN/{name}_BIT", m.group(1), int(m.group(2)), phase, role)
        return m.group(1)

    def check_bench_bits(self, rel, text, port, phase, specs):
        """The `<NAME>_BIT` extraction shared by every bench that states its
        pins as bare bit numbers on one port (`prof_bench_dali`,
        `prof_bench_ps2`, `prof_bench_can`, `prof_bench_swd`,
        `prof_bench_onewire`, `prof_bench_modbus`): each `specs` entry is
        `(names, roles)`, one `<A>_BIT[, <B>_BIT] = n[, m]` assignment line
        whose constants are each compared with the table's <phase>.<role>
        pin on `port`."""
        for names, roles in specs:
            pattern = (r",\s*".join(f"{n}_BIT" for n in names)
                       + r"\s*=\s*(\d+)" + r",\s*(\d+)" * (len(names) - 1))
            m = self.need(text, "^" + pattern, rel, ", ".join(f"{n}_BIT" for n in names))
            if m:
                for name, role, bit in zip(names, roles, m.groups()):
                    self.check_pb(rel, f"{name}_BIT", port, int(bit), phase, role)

    def prof_bench_uart(self, rel, ent, text):
        self.check_bench_pin(rel, text, "uart_tx")

    def prof_bench_dmx512(self, rel, ent, text):
        self.check_bench_pin(rel, text, "dmx512")

    def prof_bench_dmx512_rx(self, rel, ent, text):
        self.check_bench_pin(rel, text, "dmx512_rx", "RX", "RX")
        self.check_bench_bits(
            rel, text, "uio", "dmx512_rx",
            [(("CH1_STB", "CH2_STB", "CH3_STB"), ("CH1_STB", "CH2_STB", "CH3_STB"))],
        )

    def prof_bench_i2s(self, rel, ent, text):
        for name in ("BCLK", "WS", "SD"):
            self.check_bench_pin(rel, text, "i2s", name, name)

    def prof_bench_i2s_rx(self, rel, ent, text):
        for name, role in (("WS", "RX_WS"), ("BCLK", "RX_BCLK"), ("SD", "RX_SD")):
            self.check_bench_pin(rel, text, "i2s_rx", role, name)
        stb = ("L_HI_STB", "L_LO_STB", "R_HI_STB", "R_LO_STB")
        self.check_bench_bits(rel, text, "uio", "i2s_rx", [(stb, stb)])

    def prof_bench_nec_ir(self, rel, ent, text):
        self.check_bench_pin(rel, text, "nec_ir_tx", "IR_TX")

    def prof_bench_nec_ir_rx(self, rel, ent, text):
        self.check_bench_pin(rel, text, "nec_ir_rx", "IR_RX", "RX")

    def prof_bench_ws2812(self, rel, ent, text):
        self.check_bench_pin(rel, text, "ws2812", "DIN", "DIN")

    def prof_bench_ws2812_rx(self, rel, ent, text):
        self.check_bench_pin(rel, text, "ws2812_rx", "RX", "RX")
        self.check_bench_bits(
            rel, text, "uio", "ws2812_rx",
            [(("G_STB", "R_STB", "B_STB"), ("G_STB", "R_STB", "B_STB"))],
        )

    def prof_bench_dali(self, rel, ent, text):
        self.check_bench_bits(rel, text, "uio", "dali", [(("TX", "RX"), ("TX", "RX"))])

    def prof_bench_ps2(self, rel, ent, text):
        self.check_bench_bits(rel, text, "uio", "ps2", [(("CLK", "DATA"), ("PS2_CLK", "PS2_DATA"))])

    def prof_bench_jtag(self, rel, ent, text):
        self.check_bench_bits(
            rel,
            text,
            "uio",
            "jtag",
            [(("TMS", "TDI", "TDO", "TCK"), ("TMS", "TDI", "TDO", "TCK"))],
        )

    def prof_bench_can(self, rel, ent, text):
        self.check_bench_pin(rel, text, "can", "CAN_TXD")
        self.check_bench_bits(rel, text, "ui_in", "can", [(("RX",), ("CAN_RXD",))])

    # ------------------------------------------------- profile: usb_ls_tx
    def prof_usb_ls_tx(self, rel, ent, text):
        """Low-Speed USB 1.1 transmitter (DR 0015 P1 + P2): USB_DP and USB_DM
        driven push-pull on uo_out[1:0] directly from P2's `RCTL R1, LINE_OUT`
        (`{~line_lvl, line_lvl}`), with no pin reads and no uio pin-mode writes.
        Under USB 1.1 section 7.1.7.1 Low-Speed polarity, idle J is D- = 1,
        D+ = 0 (`USB_DM` mask) and SE0 is 0x00."""
        c = self.concrete
        ins = self.asm_instrs(text)
        outs = self.phase_ports("usb_ls_tx", ["USB_DP", "USB_DM"], "out")
        self.check_ports(rel, ins, outs, set())
        dp = self.mask_of("usb_ls_tx", "USB_DP")
        dm = self.mask_of("usb_ls_tx", "USB_DM")
        c.sites += 1
        if {dp, dm} != {0x01, 0x02}:
            c.err(f"{rel}: table places USB_DP/USB_DM at masks (0x{dp:02X}, 0x{dm:02X}); "
                  "P2's `RCTL LINE_OUT` drives bits [1:0] (`{~level, level}`) directly")
            return
        self.check_first_ldi_mask(rel, ins, "R1", "usb_ls_tx", "USB_DM",
                                  "Low-Speed idle-J", "Low-Speed idle-J pin image",
                                  "usb_ls_images")
        want_line_cfg = 0x65 if (dp == 0x01 and dm == 0x02) else 0xE5
        saw_line_out = saw_se0 = saw_line_cfg = False
        for idx, i in enumerate(ins):
            if i["m"] == "LDI" and i["ops"][0] == "R1":
                c.sites += 1
                v = self.imm(i["ops"][1])
                if v not in (0, dm):
                    c.err(f"{rel}:{i['no']}: {format_instr(i)} is not SE0 (0x00) or "
                          f"Low-Speed J (USB_DM mask 0x{dm:02X}; pattern usb_ls_images)")
            if i["m"] == "OUT" and i["ops"][0] == "UO_OUT":
                c.sites += 1
                if i["ops"][1] != "R1":
                    c.err(f"{rel}:{i['no']}: OUT UO_OUT from {i['raw_ops'][1]}; only R1 "
                          "(the differential pin-image register) may drive USB_DP/USB_DM")
                    continue
                _j, w = self.prev_write(ins, idx, "R1")
                if w and w["m"] == "RCTL" and (
                        w["ops"][1].upper() == "LINE_OUT" or self.imm(w["ops"][1]) == 0x18):
                    saw_line_out = True
                elif w and w["m"] == "XOR" and w["ops"][0] == "R1" and w["ops"][1] == "R1":
                    saw_se0 = True
                elif w and w["m"] == "LDI" and self.imm(w["ops"][1]) in (0, dm):
                    if self.imm(w["ops"][1]) == 0:
                        saw_se0 = True
                else:
                    c.err(f"{rel}:{i['no']}: {format_instr(i)} is not fed by `RCTL R1, LINE_OUT`, "
                          f"Low-Speed J (`LDI R1, 0x{dm:02X}`), or SE0 (`XOR R1, R1` / `LDI R1, 0`)")
            if i["m"] == "WCTL":
                reg_name = ctl_reg_name(i["ops"][0])
                if reg_name in ("UIO_DIR", "UIO_OD"):
                    c.sites += 1
                    c.err(f"{rel}:{i['no']}: writes {reg_name}; usb_ls_tx leaves every uio pin an input")
                elif i["ops"][0].upper() == "LINE_CFG" or self.imm(i["ops"][0]) == 0x16:
                    c.sites += 1
                    saw_line_cfg = True
                    _j, w = self.prev_write(ins, idx, i["ops"][1])
                    cfg = self.imm(w["ops"][1]) if w and w["m"] == "LDI" else None
                    if cfg != want_line_cfg:
                        c.err(f"{rel}:{i['no']}: `WCTL LINE_CFG` writes "
                              f"{'unresolved' if cfg is None else f'0x{cfg:02X}'}, expected "
                              f"0x{want_line_cfg:02X} (NRZI zero-toggles, stuff-6, initial Low-Speed J)")
        if not saw_line_out:
            c.err(f"{rel}: no `RCTL R1, LINE_OUT` -> `OUT UO_OUT, R1` differential site found")
        if not saw_se0:
            c.err(f"{rel}: no SE0 (0x00) EOP `OUT UO_OUT, R1` site found")
        if not saw_line_cfg:
            c.err(f"{rel}: no `WCTL LINE_CFG` configuration site found")

    def prof_bench_usb_ls(self, rel, ent, text):
        self.check_bench_pin(rel, text, "usb_ls_tx", "USB_DP", "DP")
        self.check_bench_pin(rel, text, "usb_ls_tx", "USB_DM", "DM")

    # ------------------------------------------------ profiles: usb_ls_rx (#913)
    def usb_ls_rx_no_pin_modes(self, rel, ins: list[dict], regs=("UIO_DIR", "UIO_OD")) -> None:
        for i in ins:
            if i["m"] != "WCTL":
                continue
            name = ctl_reg_name(i["ops"][0])
            if name in regs:
                self.concrete.sites += 1
                self.concrete.err(f"{rel}:{i['no']}: writes {name}, which this "
                                  "low-speed USB receive image must not")

    def usb_ls_rx_ldi(self, rel, ins: list[dict], idx: int, reg: str, want: int, what: str) -> None:
        """The nearest write of `reg` before `ins[idx]` must be `LDI reg, want`."""
        _j, w = self.prev_write(ins, idx, reg)
        val = self.imm(w["ops"][1]) if w and w["m"] == "LDI" else None
        self.concrete.sites += 1
        if val != want:
            self.concrete.err(f"{rel}:{ins[idx]['no']}: {what} is "
                              f"{'unresolved' if val is None else f'0x{val:02X}'}, table wants 0x{want:02X}")

    def usb_ls_rx_report_mask(self) -> int:
        return (self.mask_of("usb_ls_rx", "RX_STROBE")
                | self.mask_of("usb_ls_rx", "RX_STATUS"))

    def prof_usb_ls_rx_sup(self, rel, ent, text):
        """Engine 0 hands the report pins to Engine 3 and drives nothing."""
        ins = self.asm_instrs(text)
        self.check_ports(rel, ins, set(), set())
        self.usb_ls_rx_no_pin_modes(rel, ins)
        want = {"PIN_UIO_MASK": self.usb_ls_rx_report_mask(), "PIN_UO_MASK": 0xFF}
        seen = set()
        selected = started = False
        for idx, i in enumerate(ins):
            if i["m"] != "WCTL":
                continue
            name = ctl_reg_name(i["ops"][0])
            if name == "ENG_CTRL":
                if not selected:
                    self.usb_ls_rx_ldi(rel, ins, idx, i["ops"][1], 0xB0, "select report engine")
                    selected = True
                else:
                    self.usb_ls_rx_ldi(rel, ins, idx, i["ops"][1], 0x0F, "start receive engines")
                    started = True
            elif name in want:
                if not selected or started:
                    self.concrete.err(f"{rel}:{i['no']}: {name} must be handed to Engine 3 before start")
                seen.add(name)
                self.usb_ls_rx_ldi(rel, ins, idx, i["ops"][1], want[name], f"WCTL {name}")
        for name in sorted(set(want) - seen):
            self.concrete.err(f"{rel}: no `WCTL {name}`: the report pins are never handed to Engine 3")
        if not started:
            self.concrete.err(f"{rel}: missing ENG_CTRL selection or receive engine start")

    def prof_usb_ls_rx_line(self, rel, ent, text):
        """Engine 1 samples the pair on uio[1:0] and drives no pin."""
        c = self.concrete
        ins = self.asm_instrs(text)
        self.check_ports(rel, ins, set(), self.phase_ports("usb_ls_rx", ["RX_DP", "RX_DM"], "in"))
        self.usb_ls_rx_no_pin_modes(rel, ins, ("UIO_DIR", "UIO_OD", "PIN_UO_MASK", "PIN_UIO_MASK"))
        dp = self.mask_of("usb_ls_rx", "RX_DP")
        dm = self.mask_of("usb_ls_rx", "RX_DM")
        for reg, want, what in (("R3", dp | dm, "D+/D- sample mask"),
                                ("R2", dp, "Low-Speed K level"),
                                ("R1", dm, "Low-Speed J level")):
            first = next((i for i in ins if i["m"] == "LDI" and i["ops"][0] == reg), None)
            c.sites += 1
            if first is None or self.imm(first["ops"][1]) != want:
                c.err(f"{rel}: the first `LDI {reg}` ({what}) is not 0x{want:02X}")
        sample_masks(c, rel, ins, "UIO_IN", "R3", f"the D+/D- mask 0x{dp | dm:02X}")

    def prof_usb_ls_rx_proto(self, rel, ent, text):
        """Engine 2 works on mailbox messages only: no pin at all."""
        ins = self.asm_instrs(text)
        self.check_ports(rel, ins, set(), set())
        self.usb_ls_rx_no_pin_modes(rel, ins, ("UIO_DIR", "UIO_OD", "PIN_UO_MASK", "PIN_UIO_MASK"))

    def prof_usb_ls_rx_report(self, rel, ent, text):
        """Engine 3 reports on uo_out[7:0], RX_STATUS and RX_STROBE."""
        c = self.concrete
        ins = self.asm_instrs(text)
        outs = (self.phase_ports("usb_ls_rx", ["RX_STROBE", "RX_STATUS"], "out")
                | self.phase_ports("usb_ls_rx_result", [f"RESULT[{i}]" for i in range(8)], "out"))
        self.check_ports(rel, ins, outs, set())
        self.usb_ls_rx_no_pin_modes(rel, ins, ("UIO_OD",))
        mask = self.usb_ls_rx_report_mask()
        status = self.mask_of("usb_ls_rx", "RX_STATUS")
        strobe = self.mask_of("usb_ls_rx", "RX_STROBE")
        c.sites += 1
        if strobe != status << 1:
            c.err(f"{rel}: the program derives the strobe image as the status mask shifted "
                  f"left once, but the table places them at 0x{strobe:02X} / 0x{status:02X}")
        dirs = [k for k, i in enumerate(ins)
                if i["m"] == "WCTL" and ctl_reg_name(i["ops"][0]) == "UIO_DIR"]
        c.sites += 1
        if len(dirs) != 1:
            c.err(f"{rel}: expected exactly one `WCTL UIO_DIR`, found {len(dirs)}")
        else:
            self.usb_ls_rx_ldi(rel, ins, dirs[0], ins[dirs[0]]["ops"][1], mask, "WCTL UIO_DIR")
        sites = [k for k, i in enumerate(ins) if i["m"] == "OUT" and i["ops"][0] == "UIO_OUT"]
        for n, k in enumerate(sites):
            reg = ins[k]["ops"][1]
            _j, w = self.prev_write(ins, k, reg)
            c.sites += 1
            if n == 0:
                if not (w and w["m"] == "XOR" and w["ops"][0] == w["ops"][1] == reg):
                    c.err(f"{rel}:{ins[k]['no']}: the first OUT UIO_OUT must write 0 (`XOR R, R`)")
                continue
            if not (w and ((w["m"] == "SHF" and w["ops"][1] == "LEFT") or w["m"] == "OR")):
                c.err(f"{rel}:{ins[k]['no']}: OUT UIO_OUT is not fed by the strobe shift "
                      "or the status OR")
                continue
            ldi = next((i for i in reversed(ins[:k]) if i["m"] == "LDI" and i["ops"][0] == "R0"), None)
            if ldi is None or self.imm(ldi["ops"][1]) != status:
                c.err(f"{rel}:{ins[k]['no']}: the strobe/status mask before this OUT UIO_OUT "
                      f"is not 0x{status:02X} (RX_STATUS)")

    def prof_bench_usb_ls_rx(self, rel, ent, text):
        c = self.concrete
        for role in ("RX_DP", "RX_DM", "RX_STROBE", "RX_STATUS"):
            found = re.findall(rf"^{role}_BIT = (\d+)$", text, re.M)
            pb = self.role_pin("usb_ls_rx", role)
            c.sites += 1
            if pb is None or found != [str(pb[1])]:
                c.err(f"{rel}: {role}_BIT is {found or 'missing'}; the table places {role} on "
                      f"{'no pin' if pb is None else f'uio[{pb[1]}]'}")

    def prof_usb_ls_device_control(self, rel, ent, text):
        phase = "usb_ls_device"
        ins = self.asm_instrs(text)
        self.check_ports(rel, ins, self.phase_ports(phase, ["CONFIGURED"], "out"),
                         self.phase_ports(phase, ["DEV_DP", "DEV_DM"], "in"))
        self.usb_ls_rx_no_pin_modes(rel, ins, ("UIO_DIR", "UIO_OD", "PIN_UO_MASK"))
        mask = self.pin_modes["usb_ls_device_tx"]["uio_dir"]
        sites = [(idx, i) for idx, i in enumerate(ins)
                 if i["m"] == "WCTL" and ctl_reg_name(i["ops"][0]) == "PIN_UIO_MASK"]
        if len(sites) != 1:
            self.concrete.err(f"{rel}: E0 must assign the USB pair once")
        for idx, i in sites:
            self.usb_ls_rx_ldi(rel, ins, idx, i["ops"][1], mask, "assign the USB pair")
            selects = [k for k in range(idx) if ins[k]["m"] == "WCTL"
                       and ctl_reg_name(ins[k]["ops"][0]) == "ENG_CTRL"]
            if selects:
                k = selects[-1]
                self.usb_ls_rx_ldi(rel, ins, k, ins[k]["ops"][1], 0xA0, "select E2")
            else:
                self.concrete.err(f"{rel}: missing E2 selection")
        if self.role_pin(phase, "CONFIGURED") != ("uo_out", 0):
            self.concrete.err(f"{rel}: configuration value 0/1 is reported on uo_out[0]")

    def prof_usb_ls_device_tx(self, rel, ent, text):
        phase = "usb_ls_device"
        ins = self.asm_instrs(text)
        self.check_ports(rel, ins, self.phase_ports(phase, ["DEV_DP", "DEV_DM"], "out"), set())
        self.usb_ls_rx_no_pin_modes(rel, ins, ("UIO_OD", "PIN_UIO_MASK", "PIN_UO_MASK"))
        sites = [k for k, i in enumerate(ins)
                 if i["m"] == "WCTL" and ctl_reg_name(i["ops"][0]) == "UIO_DIR"]
        if len(sites) != 2:
            self.concrete.err(f"{rel}: expected one pair enable and one release")
            return
        mask = self.pin_modes["usb_ls_device_tx"]["uio_dir"]
        for k, expected in zip(sites, (mask, 0)):
            self.usb_ls_rx_ldi(rel, ins, k, ins[k]["ops"][1], expected, "UIO_DIR")
        for role, rx_role in (("DEV_DP", "RX_DP"), ("DEV_DM", "RX_DM")):
            if self.role_pin(phase, role) != self.role_pin("usb_ls_rx", rx_role):
                self.concrete.err(f"{rel}: {role} must share the DR 0035 line reader's {rx_role}")
        writes = [k for k, i in enumerate(ins) if i["m"] == "OUT" and i["ops"][0] == "UIO_OUT"]
        if not writes or not writes[0] < sites[0] < writes[-1] < sites[1]:
            self.concrete.err(f"{rel}: expected J preload, enable, EOP J and release in order")
            return
        for k in (writes[0], writes[-1]):
            self.usb_ls_rx_ldi(rel, ins, k, ins[k]["ops"][1], self.mask_of(phase, "DEV_DM"), "idle J")

    def prof_bench_usb_ls_device(self, rel, ent, text):
        pair = re.findall(r"^DP, DM = (\d+), (\d+)$", text, re.M)
        pins = [self.role_pin("usb_ls_device", role) for role in ("DEV_DP", "DEV_DM")]
        expected = tuple(str(pin[1]) if pin else None for pin in pins)
        self.concrete.sites += 1
        if pair != [expected]:
            self.concrete.err(f"{rel}: resolved DP, DM {pair} differ from device phase {expected}")

    def prof_bench_usb_ls_device_hdl(self, rel, ent, text):
        """Check the host and device sides of the resolved SDF test pins."""
        phase = "usb_ls_device"
        source = re.sub(r"\s+", "", re.sub(r"//[^\n]*", "", text))
        for signal, role, pull in (("dp", "DEV_DP", 0), ("dm", "DEV_DM", 1)):
            pin = self.role_pin(phase, role)
            if pin is None or pin[0] != "uio":
                self.concrete.err(f"{rel}: {role} needs a bidirectional pin")
                continue
            bit = pin[1]
            expected = (f"tri{pull}{signal};",
                        f"assign{signal}=host_on?host_value[{bit}]:1'bz;",
                        f"assign{signal}=uio_oe[{bit}]?uio_out[{bit}]:1'bz;")
            for connection in expected:
                self.concrete.sites += 1
                if connection not in source:
                    self.concrete.err(f"{rel}: {role} on uio[{bit}] requires {connection}")
        self.concrete.sites += 1
        if "uio_in=attached?{6'b0,dm,dp}:load_uio;" not in source:
            self.concrete.err(f"{rel}: resolved pair must feed uio_in[1:0] as D-, D+")

    # ------------------------------------------ profile: host_supervisor (#944)
    def prof_host_supervisor(self, rel, ent, text):
        """Engine 0 live UART host-command supervisor (#944, DR 0027):
        samples RX on `host_supervisor.RX` (`ui_in[1]`), drives TX push-pull on
        `host_supervisor.TX` (`uo_out[0]`), guards `uo_out[0]` against
        `OP_SET_MASKS`, and writes neither `UIO_DIR` nor `UIO_OD`."""
        c = self.concrete
        ins = self.asm_instrs(text)
        outs = self.phase_ports("host_supervisor", ["TX"], "out")
        in_ports = self.phase_ports("host_supervisor", ["RX"], "in")
        self.check_ports(rel, ins, outs, in_ports)
        tx_mask = self.mask_of("host_supervisor", "TX")
        rx_mask = self.mask_of("host_supervisor", "RX")
        rx_pb = self.role_pin("host_supervisor", "RX")
        rx_bit_idx = rx_pb[1] if rx_pb is not None else -1
        self.check_first_ldi_mask(rel, ins, "R1", "host_supervisor", "TX",
                                  "TX idle/bit-mask", "TX bit mask",
                                  "host_supervisor_link")
        saw_poll = saw_shift = saw_tx_data = saw_tx_guard = False
        for idx, i in enumerate(ins):
            if i["m"] == "WCTL":
                reg_name = ctl_reg_name(i["ops"][0])
                if reg_name in ("UIO_DIR", "UIO_OD"):
                    c.sites += 1
                    c.err(f"{rel}:{i['no']}: writes {reg_name}; host_supervisor leaves Engine 0's uio_dir/uio_od at 0x00")
                elif i["ops"][0].upper() == "PIN_UO_MASK" or self.imm(i["ops"][0]) == 0x1B:
                    c.sites += 1
                    # Every site needs its own earlier `LDI Rg, tx_mask` -> `AND Rg, Rsrc`
                    # guard on the register it writes; the search stops at the previous
                    # `PIN_UO_MASK` write so one guard cannot vouch for two sites.
                    guarded = False
                    for g_idx in range(idx - 2, max(0, idx - 12) - 1, -1):
                        g0, g1 = ins[g_idx], ins[g_idx + 1]
                        if g1["m"] == "WCTL" and (g1["ops"][0].upper() == "PIN_UO_MASK"
                                                  or self.imm(g1["ops"][0]) == 0x1B):
                            break
                        if (g0["m"] == "LDI" and not g1["gap"] and g1["m"] == "AND"
                                and g1["ops"] == [g0["ops"][0], i["ops"][1]]
                                and self.imm(g0["ops"][1]) == tx_mask):
                            guarded = True
                            break
                    saw_tx_guard |= guarded
                    if not guarded:
                        c.err(f"{rel}:{i['no']}: `WCTL PIN_UO_MASK` is not preceded by an "
                              f"`LDI <reg>, 0x{tx_mask:02X}` + `AND` guard protecting TX (pattern host_supervisor_link)")
            elif i["m"] == "IN" and i["ops"][1] == "UI_IN":
                c.sites += 1
                rx_reg = i["ops"][0]
                nxt = ins[idx + 1] if idx + 1 < len(ins) else None
                if nxt and not nxt["gap"] and nxt["m"] == "AND" and nxt["ops"][0] == rx_reg:
                    _j, w = self.prev_write(ins, idx + 1, nxt["ops"][1])
                    val = self.imm(w["ops"][1]) if w and w["m"] == "LDI" else None
                    if val != rx_mask:
                        c.err(f"{rel}:{i['no']}: `IN {rx_reg}, UI_IN` masked with "
                              f"{'unresolved' if val is None else f'0x{val:02X}'}, "
                              f"expected RX mask 0x{rx_mask:02X} (pattern host_supervisor_link)")
                    else:
                        saw_poll = True
                else:
                    # Data-bit sample site: `rx_bit_idx` SHF RIGHT followed by 7 SHF LEFT
                    rights = 0
                    p = idx + 1
                    while (p < len(ins) and not ins[p]["gap"] and ins[p]["m"] == "SHF"
                           and ins[p]["ops"] == [rx_reg, "RIGHT"]):
                        rights += 1
                        p += 1
                    lefts = 0
                    while (p < len(ins) and not ins[p]["gap"] and ins[p]["m"] == "SHF"
                           and ins[p]["ops"] == [rx_reg, "LEFT"]):
                        lefts += 1
                        p += 1
                    if rights == rx_bit_idx and lefts == 7:
                        saw_shift = True
                    else:
                        c.err(f"{rel}:{i['no']}: `IN {rx_reg}, UI_IN` sample uses {rights} RIGHT + "
                              f"{lefts} LEFT shifts; RX on ui_in[{rx_bit_idx}] requires "
                              f"{rx_bit_idx} RIGHT + 7 LEFT shifts (pattern host_supervisor_link)")
            elif i["m"] == "OUT" and i["ops"][0] == "UO_OUT":
                c.sites += 1
                src_reg = i["ops"][1]
                w_idx, w = self.prev_write(ins, idx, src_reg)
                if w and w["m"] == "LDI" and self.imm(w["ops"][1]) in (0, tx_mask):
                    pass
                elif w and w["m"] == "AND" and w_idx is not None:
                    _m_idx, mw = self.prev_write(ins, w_idx, w["ops"][1])
                    mval = self.imm(mw["ops"][1]) if mw and mw["m"] == "LDI" else None
                    if mval == tx_mask:
                        saw_tx_data = True
                    else:
                        c.err(f"{rel}:{i['no']}: `{format_instr(i)}` data-bit mask is "
                              f"{'unresolved' if mval is None else f'0x{mval:02X}'}, expected "
                              f"TX mask 0x{tx_mask:02X} (pattern host_supervisor_link)")
                else:
                    c.err(f"{rel}:{i['no']}: `{format_instr(i)}` is not a constant {{0x00, 0x{tx_mask:02X}}} "
                          f"or TX-masked data bit (pattern host_supervisor_link)")
        if not saw_poll:
            c.err(f"{rel}: no `IN Rx, UI_IN` + `AND` RX start-edge poll site found")
        if not saw_shift:
            c.err(f"{rel}: no `IN Rx, UI_IN` + shift data-bit sample site found")
        if not saw_tx_data:
            c.err(f"{rel}: no TX-masked data-bit `OUT UO_OUT` site found")

    def prof_bench_host_supervisor(self, rel, ent, text):
        self.check_bench_pin(rel, text, "host_supervisor", "RX", "RX")
        self.check_bench_pin(rel, text, "host_supervisor", "TX", "TX")

    # ------------------------------------------------------ profile: eth_10bt
    def eth_10bt_out_regs(self, rel, ins, role):
        """Both 10BASE-T images alternate one line between an octet (held in
        R0 or R1) and its complement (in the other): every `OUT` reads one of
        the two. (`check_ports` has already held the OUT ports to the
        table's.)"""
        c = self.concrete
        for i in ins:
            if i["m"] == "OUT":
                c.sites += 1
                if i["ops"][1] not in ("R0", "R1"):
                    c.err(f"{rel}:{i['no']}: OUT {i['ops'][0]} from {i['raw_ops'][1]}; only R0 and R1 "
                          f"(the octet and its complement) may drive the eth_10bt {role} pin")

    def prof_eth_10bt_p(self, rel, ent, text):
        """The 10BASE-T TD+ image (DR 0029 item 1, issue #949): Engine 0
        drives TD+ push-pull on the table's eth_10bt.TD+ pin, a dedicated
        output, and reads no pin. Before it starts Engine 1 it configures
        both engines' DR 0027 pin masks: `WCTL PIN_UIO_MASK` is loaded with
        the table's TD- mask (the pin it hands to Engine 1) and `WCTL
        PIN_UO_MASK` with the TD+ mask, each by its nearest `LDI`. It writes
        no pin-mode register: TD+ is a dedicated output, and the TD- image
        (`eth_10bt_n`) is the one that sets `UIO_DIR`."""
        c = self.concrete
        ins = self.asm_instrs(text)
        self.check_ports(rel, ins, self.phase_ports("eth_10bt", ["TD+"], "out"), set())
        self.eth_10bt_out_regs(rel, ins, "TD+")
        for reg, role in (("PIN_UO_MASK", "TD+"), ("PIN_UIO_MASK", "TD-")):
            mask = self.mask_of("eth_10bt", role)
            sites = [(k, i) for k, i in enumerate(ins)
                     if i["m"] == "WCTL" and ctl_reg_name(i["ops"][0]) == reg]
            c.sites += 1
            if not sites:
                c.err(f"{rel}: no `WCTL {reg}` site found (pattern eth_10bt_p_images)")
            for k, i in sites:
                c.sites += 1
                _j, w = self.prev_write(ins, k, i["ops"][1])
                val = self.imm(w["ops"][1]) if w and w["m"] == "LDI" else None
                if val != mask:
                    c.err(f"{rel}:{i['no']}: `WCTL {reg}` writes "
                          f"{'unresolved' if val is None else f'0x{val:02X}'}, but the table's "
                          f"eth_10bt {role} pin {self.pin_name(self.role_pin('eth_10bt', role))} "
                          f"is 0x{mask:02X} (pattern eth_10bt_p_images)")
        for i in ins:
            name = ctl_reg_name(i["ops"][0]) if i["m"] == "WCTL" else None
            if name in ("UIO_DIR", "UIO_OD"):
                c.sites += 1
                c.err(f"{rel}:{i['no']}: writes {name}; eth_10bt_p drives TD+ on a dedicated "
                      "output and leaves every uio pin to the eth_10bt_n image")

    def prof_eth_10bt_n(self, rel, ent, text):
        """The 10BASE-T TD- image (DR 0029 item 1, issue #949): Engine 1
        drives TD- push-pull on the table's eth_10bt.TD- pin, a runtime
        `uio` pin, through the same R0/R1 alternation as the TD+ image, and
        reads no pin. Its pin mode is the table's `pin_modes.eth_10bt_n`
        (`UIO_DIR = 0x01`, written after the idle image; held by
        `runtime_pin_mode`); `UIO_OD` never appears."""
        c = self.concrete
        ins = self.asm_instrs(text)
        self.check_ports(rel, ins, self.phase_ports("eth_10bt", ["TD-"], "out"), set())
        self.eth_10bt_out_regs(rel, ins, "TD-")
        for i in ins:
            if i["m"] == "WCTL" and ctl_reg_name(i["ops"][0]) == "UIO_OD":
                c.sites += 1
                c.err(f"{rel}:{i['no']}: writes WCTL UIO_OD; eth_10bt_n drives TD- push-pull "
                      "only (UIO_DIR, the table's pin_modes.eth_10bt_n; pattern eth_10bt_n_images)")

    def prof_bench_eth_10bt(self, rel, ent, text):
        self.check_bench_pin(rel, text, "eth_10bt", "TD+", "P")
        self.check_bench_pin(rel, text, "eth_10bt", "TD-", "N")

    def prof_bench_swd(self, rel, ent, text):
        self.check_bench_bits(rel, text, "uio", "swd", [(("SWCLK", "SWDIO"), ("SWCLK", "SWDIO"))])

    def prof_bench_onewire(self, rel, ent, text):
        self.check_bench_bits(rel, text, "uio", "onewire", [(("DQ",), ("DQ",))])
        # the slave drives DQ through the pad model, by named bit, and the
        # bench must not write uio_in itself
        self.pad_calls(rel, text, required=(("pull_low", "DQ_BIT"), ("release", "DQ_BIT")),
                       names=("DQ_BIT",))

    # ------------------------------------------------- profile: modbus
    def modbus_image_values(self, ins: list[dict], idx: int):
        """The set of values `OUT <port>, <reg>` at ins[idx] can write when
        the source is one of the two recognised Modbus image shapes; else
        None.

          constant   nearest write is `LDI reg, imm` (the idle image
                     tx_mask, the driver-enable de_mask, the stop image
                     tx_mask|de_mask)                    -> {imm}
          data bit   nearest write is `OR reg, Ra` whose operands' nearest
                     writes are `LDI Ra, imm2` (imm2 a driver image) and
                     `AND reg, Rb` with `LDI Rb, tx_mask` (the isolated
                     TX bit)                             -> {imm2, imm2|tx_mask}
          shifted bit  the same, with `SHF reg, LEFT` sites between the AND
                     and the OR (the client isolates bit 0 and shifts
                     it up to the TX pin): the bit is Rb\'s imm shifted
                     left that many times
        """
        reg = ins[idx]["ops"][1]
        j, w = self.prev_write(ins, idx, reg)
        if w is None:
            return None
        if w["m"] == "LDI":
            v = self.imm(w["ops"][1])
            return None if v is None else {v}
        if w["m"] == "OR":
            ja, a = self.prev_write(ins, j, w["ops"][1])
            if not a or a["m"] != "LDI":
                return None
            base = self.imm(a["ops"][1])
            if base is None:
                return None
            jb, b = self.prev_write(ins, j, reg)
            shift = 0
            while b and b["m"] == "SHF" and b["ops"][1].upper() == "LEFT":
                shift += 1
                jb, b = self.prev_write(ins, jb, reg)
            if not b or b["m"] != "AND":
                return None
            jc, cc = self.prev_write(ins, jb, b["ops"][1])
            bit = self.imm(cc["ops"][1]) if cc and cc["m"] == "LDI" else None
            if bit is None:
                return None
            return {base, base | ((bit << shift) & 0xFF)}
        return None

    def prof_modbus(self, rel, ent, text):
        """The Modbus RTU server (issue #446): RX sampled from the table's
        modbus.RX pin (the RS-485 transceiver's R output), TX driven on
        modbus.TX (its D input) and the driver-enable bit on modbus.DE
        (DE and /RE tied). Checks the RX mask's LDI site, the IN/AND
        sample sites, and that every output image is role-clean: the idle
        image (TX high, DE low), the driver-enable image (DE, TX low) and
        the stop image (both), or the data-bit image built from the
        isolated TX bit OR a driver image."""
        c = self.concrete
        ins = self.asm_instrs(text)
        outs = self.phase_ports("modbus", ["TX", "DE"], "out")
        in_ports = self.phase_ports("modbus", ["RX"], "in")
        self.check_ports(rel, ins, outs, in_ports)
        # TX and DE share one port: `uo_out` in DR 0010's table, `uio` when
        # the emulator map's wires are in force (an `on` row, issue #893).
        port = next(iter(self.phase_ports("modbus", ["TX"], "out")), None)
        tx_mask = self.mask_of("modbus", "TX")
        de_mask = self.mask_of("modbus", "DE")
        self.check_first_ldi_mask(rel, ins, "R1", "modbus", "RX", "RX bit-mask", "RX bit mask",
                                  "modbus_images")
        self.check_in_and_role(rel, ins, "modbus", "RX", "modbus RX mask", "RX",
                               pattern="modbus_images")
        allowed = {tx_mask, de_mask, tx_mask | de_mask}
        saw_enable = saw_data = False
        for idx, i in enumerate(ins):
            if not (i["m"] == "OUT" and i["ops"][0] == port):
                continue
            c.sites += 1
            vals = self.modbus_image_values(ins, idx)
            if vals is None:
                c.err(f"{rel}:{i['no']}: {format_instr(i)} is not a recognised modbus "
                      f"image shape (a constant image or the isolated-TX-bit OR; pattern "
                      f"modbus_images)")
                continue
            bad = sorted(v for v in vals if v not in allowed)
            if bad:
                c.err(f"{rel}:{i['no']}: {format_instr(i)} can write "
                      f"{', '.join(f'0x{v:02X}' for v in bad)}; the modbus profile allows only "
                      f"the idle 0x{tx_mask:02X}, driver-enable 0x{de_mask:02X} and stop "
                      f"0x{tx_mask | de_mask:02X} images (pattern modbus_images)")
            if de_mask in vals or (tx_mask | de_mask) in vals:
                saw_enable = True
            if len(vals) > 1:
                saw_data = True
        if not saw_enable:
            c.err(f"{rel}: no OUT {port} drives the DE image 0x{de_mask:02X}")
        if not saw_data:
            c.err(f"{rel}: no OUT {port} drives a data-bit image (the isolated-TX-bit OR)")

    def prof_bench_modbus(self, rel, ent, text):
        self.check_bench_bits(rel, text, "ui_in", "modbus", [(("RX",), ("RX",))])
        self.check_bench_bits(rel, text, "uo_out", "modbus", [(("TX", "DE"), ("TX", "DE"))])

    def prof_bench_spi(self, rel, ent, text):
        if "bench_spi_device" in ent.get("patterns", ()):
            self.check_bench_bits(
                rel, text, "uio", "spi_transfer",
                [(("CS", "MOSI", "MISO", "SCLK"), ("CS", "MOSI", "MISO", "SCLK"))],
            )
            return
        m = self.need(text, r"^CS_BIT,\s*SCLK_BIT,\s*MOSI_BIT\s*=\s*(\d+),\s*(\d+),\s*(\d+)", rel,
                      "CS_BIT, SCLK_BIT, MOSI_BIT")
        bits = dict(zip(("CS", "SCLK", "MOSI"), (int(v) for v in m.groups()))) if m else {}
        miso_port = self.check_bench_pin(rel, text, "spi_transfer", "MISO", "MISO")
        if miso_port is not None and miso_port != "uio_in":
            self.concrete.err(f"{rel}: MISO_PIN {miso_port!r} must be the input path uio_in")
        # Each driven line is graded where the bench captures it: on uo_out,
        # or (issue #155) as the pad-resolved uio line read on uio_in via
        # LINE_PIN. The capture's port and bit together must be the table's.
        line = re.search(r'^LINE_PIN\s*=\s*"(\w+)"', text, re.M)
        on_uio = False
        for name in ("CS", "SCLK", "MOSI"):
            m = self.need(text, rf'"{name.lower()}":\s*\((LINE_PIN|"\w+"),\s*{name}_BIT\)', rel,
                          f"{name.lower()} capture spec")
            if not m or name not in bits:
                continue
            port = m.group(1).strip('"') if m.group(1) != "LINE_PIN" else (line.group(1) if line else None)
            if port is None:
                self.concrete.err(f"{rel}: {name.lower()} is captured on LINE_PIN but LINE_PIN is not defined")
                continue
            if port in ("uio_in", "uio_out") and port != "uio_in":
                self.concrete.err(f"{rel}: {name.lower()} captured on {port}; a driven uio line is "
                                  f"graded as the pad-resolved line on uio_in")
            on_uio |= port == "uio_in"
            self.check_pb(rel, f"{name}_BIT (captured on {port})", port, bits[name], "spi_transfer", name)
        m = self.need(text, r'\[f"uo\{(\w+)\}"\]\s*=\s*\("(\w+)",\s*\1\)', rel, "result-byte capture")
        if m and m.group(2) != "uo_out":
            self.concrete.err(f"{rel}: RESULT bits captured on {m.group(2)}, table says uo_out")
        if on_uio:
            # The lines are the pad model's (verification/uio_pads.py), wired
            # by named bit; the bench must not write uio_in itself.
            self.need(text, r"spi_board\(\s*dut,\s*cs=CS_BIT,\s*sclk=SCLK_BIT,\s*mosi=MOSI_BIT,"
                            r"\s*miso=MISO_BIT\s*\)", rel,
                      "spi_board(dut, cs=CS_BIT, sclk=SCLK_BIT, mosi=MOSI_BIT, miso=MISO_BIT)")
            self.pad_calls(rel, text, required=(("level", "CS_BIT"), ("level", "SCLK_BIT"),
                                                ("drive", "MISO_BIT")),
                           names=("CS_BIT", "SCLK_BIT", "MOSI_BIT", "MISO_BIT"))

    def prof_bench_i2c(self, rel, ent, text):
        for role in ("SCL", "SDA"):
            port = self.check_bench_pin(rel, text, "i2c_transfer", role, role)
            if port is not None and port != "uio_out":
                self.concrete.err(f"{rel}: {role}_PIN {port!r}; controller intent is uio_out")
        # Issue #136: the bus is the pad-resolved line (verification/uio_pads.py),
        # read on uio_in. The bench names the lines only through SCL_BIT /
        # SDA_BIT, so the pin plan is stated once in this file.
        m = self.need(text, r'^LINE_PIN\s*=\s*"(\w+)"', rel, "LINE_PIN")
        if m and m.group(1) != "uio_in":
            self.concrete.err(f"{rel}: LINE_PIN {m.group(1)!r}; the pad-resolved line is read on uio_in")
        for key, role, pin in (("scl", "SCL", "LINE_PIN"), ("sda", "SDA", "LINE_PIN"),
                               ("ctl_scl", "SCL", "SCL_PIN"), ("ctl_sda", "SDA", "SDA_PIN")):
            self.need(text, rf'"{key}":\s*\({pin},\s*{role}_BIT\)', rel,
                      f'"{key}": ({pin}, {role}_BIT) capture spec')
        self.need(text, r"i2c_board\(\s*dut,\s*scl=SCL_BIT,\s*sda=SDA_BIT\s*\)", rel,
                  "i2c_board(dut, scl=SCL_BIT, sda=SDA_BIT)")
        self.pad_calls(rel, text, required=(("level", "SCL_BIT"), ("pull_low", "SDA_BIT"),
                                            ("release", "SDA_BIT")))

    PAD_CALL_RE = re.compile(r"\bpads\.(level|line|drive|release|pull_low|set_open_drain)\(\s*([^,)\s]+)")

    def pad_calls(self, rel, text, required, names=("SCL_BIT", "SDA_BIT")) -> None:
        """Every call that names a pad (`pads.level(...)`, `pads.pull_low(...)`,
        ...) must name it as SCL_BIT or SDA_BIT -- a literal pin number here
        would be a second copy of the pin plan -- and the bench must not write
        `uio_in` itself: the pad model owns that port (issue #136)."""
        calls = self.PAD_CALL_RE.findall(text)
        for method, arg in calls:
            self.concrete.sites += 1
            if arg not in names:
                self.concrete.err(f"{rel}: pads.{method}({arg}, ...) names a pad other than "
                                  f"{' / '.join(names)} (would re-derive the pin)")
        for method, arg in required:
            self.concrete.sites += 1
            if (method, arg) not in calls:
                self.concrete.err(f"{rel}: cannot find pads.{method}({arg}) "
                                  f"(unsupported/missing extraction pattern)")
        self.concrete.sites += 1
        if re.search(r"\bdut\.uio_in\.value\s*=", text):
            self.concrete.err(f"{rel}: writes dut.uio_in directly; the uio lines are resolved by "
                              f"the pad model (verification/uio_pads.py), which owns uio_in")

    def prof_bench_i2c_sr(self, rel, ent, text):
        m = self.need(text, r"from test_firmware_i2c import \((.*?)^\)", rel,
                      "constant import from test_firmware_i2c", re.S | re.M)
        if m:
            body = re.sub(r"#[^\n]*", "", m.group(1))
            names = {n.strip() for n in body.split(",")}
            for n in ("SCL_BIT", "SDA_BIT", "CAPTURE_SPECS", "i2c_pads"):
                if n not in names:
                    self.concrete.err(f"{rel}: does not import {n} from test_firmware_i2c "
                                      f"(would re-derive the pin)")
        # The peripheral drives the two lines through the pad model, by named
        # bit; and the board and the captures are test_firmware_i2c's own.
        self.pad_calls(rel, text, required=(("level", "SCL_BIT"), ("set_open_drain", "SDA_BIT"),
                                            ("set_open_drain", "SCL_BIT")))
        self.need(text, r"\bi2c_pads\(dut\)", rel, "i2c_pads(dut)")
        self.need(text, r"capture_pin_bits\(dut,\s*CAPTURE_SPECS\b", rel,
                  "capture_pin_bits(dut, CAPTURE_SPECS, ...)")
        if re.search(r"\bi2c_board\(", text):
            self.concrete.err(f"{rel}: calls i2c_board() itself; use test_firmware_i2c.i2c_pads "
                              f"(would re-derive the pin)")

    def prof_bench_load(self, rel, ent, text):
        mode_pin = next((k for k, p in self.pins.items() if p["load_role"] == "PROG_MODE"), None)
        ser_pin = next((k for k, p in self.pins.items() if p["load_role"] == "PROG_SER"), None)
        m = re.search(r"async def load_program\(.*?(?=^async def |^def |\Z)", text, re.S | re.M)
        if not m:
            self.concrete.err(f"{rel}: cannot find load_program (pattern bench_load_pins)")
            return
        body = m.group(0)
        assigns = re.findall(r"dut\.ui_in\.value\s*=\s*([^#\n]+)", body)
        self.concrete.sites += len(assigns)
        mode_mask = 1 << mode_pin[1]
        ser_shift = ser_pin[1]
        mode_hi = self.need(body, r"dut\.ui_in\.value\s*=\s*(0x[0-9A-Fa-f]+)\s*#\s*MODE high", rel,
                            "MODE-high ui_in literal")
        if mode_hi and int(mode_hi.group(1), 16) != mode_mask:
            self.concrete.err(f"{rel}: MODE-high literal {mode_hi.group(1)} != table PROG_MODE "
                              f"ui_in[{mode_pin[1]}] mask 0x{mode_mask:02X}")
        comp = self.need(body, r"dut\.ui_in\.value\s*=\s*(0x[0-9A-Fa-f]+)\s*\|\s*(\(serial\s*<<\s*(\d+)\)|serial)",
                         rel, "`MODE | serial` composition")
        if comp:
            if int(comp.group(1), 16) != mode_mask:
                self.concrete.err(f"{rel}: load composition MODE literal {comp.group(1)} != "
                                  f"table PROG_MODE mask 0x{mode_mask:02X}")
            shift = int(comp.group(3)) if comp.group(3) else 0
            if shift != ser_shift:
                self.concrete.err(f"{rel}: serial data driven on ui_in[{shift}] but the table's "
                                  f"PROG_SER is ui_in[{ser_shift}]")
        drop = self.need(body, r"dut\.ui_in\.value\s*=\s*(0x[0-9A-Fa-f]+)\s*#\s*MODE drop", rel,
                         "MODE-drop ui_in literal")
        if drop and int(drop.group(1), 16) & mode_mask:
            self.concrete.err(f"{rel}: MODE-drop literal {drop.group(1)} still sets the PROG_MODE bit")

    def prof_top(self, rel, ent, text):
        for pat, role in ((r"\.mode_pin\s*\(\s*ui_in\[(\d+)\]\s*\)", "PROG_MODE"),
                          (r"\.serial_in\s*\(\s*ui_in\[(\d+)\]\s*\)", "PROG_SER")):
            m = self.need(text, pat, rel, f"{role} connection", re.M)
            want = next((k for k, p in self.pins.items() if p["load_role"] == role), None)
            for hit in re.finditer(pat, text, re.M):
                if want != ("ui_in", int(hit.group(1))):
                    self.meta.err(f"{rel}: {role} wired to ui_in[{hit.group(1)}] but the table says "
                                  f"{want[0]}[{want[1]}]")
                    break
        sel_pin = next((k for k, p in self.pins.items() if p["load_role"] == "CRC_BYTE_SEL"), None)
        readout = any(p["load_role"] == "CRC_READOUT" for p in self.pins.values())
        for port in ("ui_in", "uio_in", "uo_out", "uio_out"):
            m = re.search(rf"\.port_{port}\s*\(\s*(\w+)\s*\)", text)
            self.meta.sites += 1
            if m and port == "uo_out" and readout:
                # The table gives uo_out the CRC_READOUT load role (DR 0013
                # layer 1): outside the run phase uo_out shows the selected
                # PM_CRC byte. The accepted shape is a mux whose run-phase arm
                # is the core's port (or DR 0027's disjoint 4-engine crossbar
                # `core_uo_out` built from `(eng0_core_uo_out & uo_mask_0)` with
                # `uo_mask_0 <= 8'hFF` at reset), whole, and whose byte select
                # is the table's CRC_BYTE_SEL pin:
                #   assign uo_out = run_phase ? <core net> : ui_in[n] ? ... : ...;
                eff_uo = m.group(1)
                if (
                    eff_uo == "eng0_core_uo_out"
                    and re.search(
                        r"wire\s*\[7:0\]\s*core_uo_out\s*=\s*\(\s*eng0_core_uo_out\s*&\s*uo_mask_0\s*\)",
                        text,
                    )
                    and re.search(r"uo_mask_0\s*<=\s*8'h[Ff]{2}\s*;", text)
                ):
                    eff_uo = "core_uo_out"
                mux = re.search(r"assign\s+uo_out\s*=\s*run_phase\s*\?\s*(\w+)\s*:"
                                r"\s*ui_in\[(\d+)\]\s*\?", text)
                if mux and mux.group(1) == eff_uo and sel_pin == ("ui_in", int(mux.group(2))):
                    continue
                self.meta.err(f"{rel}: the table gives uo_out the CRC_READOUT load role, so the top "
                              f"must have `assign uo_out = run_phase ? {eff_uo} : "
                              f"ui_in[{sel_pin[1]}] ? ... : ...;` (run-phase arm the core's whole "
                              f"port, byte select the CRC_BYTE_SEL pin)")
                continue
            eff_uio = m.group(1) if m else None
            if (
                port == "uio_out"
                and eff_uio == "eng0_core_uio_out"
                and re.search(
                    r"wire\s*\[7:0\]\s*core_uio_out\s*=\s*\(\s*eng0_core_uio_out\s*&\s*uio_mask_0\s*\)",
                    text,
                )
                and re.search(r"uio_mask_0\s*<=\s*8'h[Ff]{2}\s*;", text)
            ):
                eff_uio = "core_uio_out"
            if m and port == "uio_out" and eff_uio == "core_uio_out":
                # DR 0020 (issue #244): the core's port-11 register reaches
                # the pads through the open-drain pad-data mask, not directly.
                # The one accepted shape masks the whole port with ~uio_od;
                # runtime_pin_mode() checks that uio_oe is built from the
                # same net.
                pad = re.search(r"assign\s+uio_out\s*=\s*([^;]+);", text)
                self.uio_out_expr = pad.group(1).strip() if pad else None
                if pad and re.sub(r"\s+", "", pad.group(1)) == self.DR0020_UIO_OUT:
                    continue
                self.meta.err(f"{rel}: core port_uio_out is on `core_uio_out`, so the top must have "
                              f"`assign uio_out = core_uio_out & ~uio_od;` (DR 0020: the whole port, "
                              f"open-drain pins' pad data tied to 0)")
                continue
            if not m or m.group(1) != port:
                self.meta.err(f"{rel}: core port_{port} is not connected to the whole {port} bus")
        m = re.search(r"assign\s+uio_oe\s*=\s*([^;]+);", text)
        self.uio_oe_expr = m.group(1).strip() if m else None
        if m is None:
            self.concrete.err(f"{rel}: no `assign uio_oe = ...;` found (pattern top_uio_oe)")

    def prof_core(self, rel, ent, text):
        self.core_text = text
        m = re.search(r"port_uio_out\s*<=\s*8'h([0-9A-Fa-f]{2})\s*;", text)
        self.uio_out_reset = int(m.group(1), 16) if m else None
        if m is None:
            self.concrete.err(f"{rel}: no `port_uio_out <= 8'hXX;` reset literal (pattern core_uio_out_reset)")

    def prof_isa_ports(self, rel, ent, text):
        for name, code in ISA_PORT_CODES.items():
            m = re.search(rf'"{name}":\s*\(0b([01]{{2}}),', text)
            self.concrete.sites += 1
            if not m or int(m.group(1), 2) != code:
                self.concrete.err(f"{rel}: ISA port {name} is not code {code:02b} "
                                  f"(info.yaml labels port codes 00/01/10/11)")

    # ------------------------------------------------------------- metadata
    def prof_info(self, rel, ent, text):
        m = self.meta
        block = re.search(r"^pinout:\s*\n(.*?)^yaml_version", text, re.S | re.M)
        if not block:
            m.err(f"{rel}: no pinout block found (pattern info_pinout)")
            return
        section = None
        seen: dict[str, str] = {}
        sect_for = {"Inputs": "ui", "Outputs": "uo", "Bidirectional pins": "uio"}
        for line in block.group(1).splitlines():
            h = re.match(r"^\s*#\s*(Inputs|Outputs|Bidirectional pins)\s*$", line)
            if h:
                section = sect_for[h.group(1)]
                continue
            k = re.match(r'^\s{2}((?:ui|uo|uio)\[(\d+)\]):\s*"(.*)"\s*$', line)
            if not k:
                continue
            key, desc = k.group(1), k.group(3)
            if key in seen:
                m.err(f"{rel}: duplicate pinout key {key}")
            seen[key] = desc
            if section != re.match(r"[a-z]+", key).group(0):
                m.err(f"{rel}: {key} sits under the wrong direction section ({section!r})")
        expected = {f"{p}[{b}]" for p in ("ui", "uo", "uio") for b in range(8)}
        for key in sorted(expected - set(seen)):
            m.err(f"{rel}: pinout key {key} missing (exactly 24 keys required)")
        for key in sorted(set(seen) - expected):
            m.err(f"{rel}: unexpected pinout key {key}")
        generic = {"ui_in": "ISA input port 00 bit {b}", "uo_out": "ISA output port 10 bit {b}",
                   "uio": "ISA input port 01 bit {b}"}
        short = {"ui_in": "ui", "uo_out": "uo", "uio": "uio"}
        for (port, bit), pin in sorted(self.pins.items()):
            key = f"{short[port]}[{bit}]"
            desc = seen.get(key)
            if desc is None:
                continue
            m.sites += 1
            want = generic[port].format(b=bit)
            if want not in desc:
                m.err(f"{rel}: {key} lacks the generic ISA capability label {want!r}")
            for role in ("PROG_SER", "PROG_MODE"):
                has = role in desc
                if has != (pin["load_role"] == role):
                    m.err(f"{rel}: {key} {'names' if has else 'omits'} {role} but the table's "
                          f"load_role is {pin['load_role']!r}")
            claimed = set(re.findall(r"\b(TX|RX|SCLK|MOSI|MISO|CS|SCL|SDA)\b", desc))
            have = {r for r in pin["protocol_roles"].values() if r != UNUSED}
            for tok in sorted(claimed - have):
                m.err(f"{rel}: {key} claims protocol role {tok} but the table does not assign it "
                      f"to {port}[{bit}] (generic metadata must not assert concrete roles)")
        m.notes.append(
            "info.yaml labels are generic ISA capabilities; they are not evidence that any "
            "UART/SPI/I2C assignment or open-drain pad is implemented."
        )

    # -------------------------------------------------------- implementation
    def implementation(self) -> None:
        expr = self.uio_oe_expr
        pp, od = self.pp_mask, self.od_mask
        lit = re.fullmatch(r"(?:8)?'h([0-9A-Fa-f]+)|(\d+)'h([0-9A-Fa-f]+)", expr or "")
        if expr is None:
            self.unwired.append("uio_oe: no assignment found; every proposed uio electrical role is unwired")
            return
        if lit:
            val = int((lit.group(1) or lit.group(3)), 16)
            for bit in range(8):
                role = self.pins[("uio", bit)]["electrical_role"]
                bitset = (val >> bit) & 1
                if role == RUNTIME:
                    self.unwired.append(
                        f"uio[{bit}] runtime: its electrical role is set per firmware image "
                        f"(DR 0012 UIO_DIR / UIO_OD); a top level with `uio_oe = {expr}` cannot serve it")
                elif role == "open_drain":
                    self.unwired.append(
                        f"uio[{bit}] open_drain: needs uio_oe[{bit}] = ~uio_out[{bit}]; top level has "
                        f"`uio_oe = {expr}`")
                elif role == "push_pull" and not bitset:
                    self.unwired.append(f"uio[{bit}] push_pull: needs uio_oe[{bit}] = 1; top level has `uio_oe = {expr}`")
                elif role == "input" and bitset:
                    self.concrete.err(
                        f"src top: uio[{bit}] is an input in the table but uio_oe = {expr} drives it")
        elif "uio_od" in expr or "uio_dir" in expr:
            # the DR 0012 shape: pin mode is two runtime control registers
            # (issue #135). See runtime_pin_mode().
            self.runtime_pin_mode(expr)
            return
        elif "uio_out" in expr:
            # the DR 0008 shape: PUSH_PULL | (OPEN_DRAIN & ~uio_out)
            if f"{od:02X}".lower() not in expr.lower() or "~" not in expr:
                self.unwired.append(f"uio_oe expression `{expr}` does not visibly realise open-drain mask 0x{od:02X}")
            for bit in range(8):
                if self.pins[("uio", bit)]["electrical_role"] == RUNTIME:
                    self.unwired.append(
                        f"uio[{bit}] runtime: its electrical role is set per firmware image "
                        f"(DR 0012 UIO_DIR / UIO_OD); DR 0008's synthesis-time mask cannot serve it")
        else:
            self.concrete.err(f"top-level `uio_oe = {expr}` is an unsupported extraction pattern")
        reset = self.uio_out_reset
        if od and reset is not None and (reset & od) != od:
            self.unwired.append(
                f"prerequisite: port_uio_out resets to 8'h{reset:02X}; open-drain pins (mask "
                f"0x{od:02X}) must reset to 1 (released) or the pad asserts low from reset"
            )

        # UART RX bench-debug writes: every write leaves the open-drain bits it
        # does not set at 0, which under `uio_oe = od & ~uio_out` asserts them.
        if od and self.uart_rx_debug:
            always = od
            sometimes = 0
            for vals in self.uart_rx_debug.values():
                for v in vals:
                    always &= ~v
                    sometimes |= od & ~v
            sometimes &= ~always
            names = lambda m: ", ".join(f"uio[{b}]" for b in range(8) if (m >> b) & 1) or "none"
            self.unwired.append(
                f"prerequisite: {len(self.uart_rx_debug)} uart_rx program(s) write bench-debug "
                f"values to UIO_OUT; under the open-drain mask 0x{od:02X} that asserts low "
                f"continuously: {names(always)}; except while a debug bit is set: "
                f"{names(sometimes)}. Inert only while uio_oe is 8'h00 -- move or remove the "
                f"debug writes, or make the mask per-image (DR 0012), before the uio_oe wiring lands"
            )

    #: DR 0012's pin-mode rule as the top builds it since DR 0020 (issue
    #: #244): from the core's port-11 register `core_uio_out`, with the pad
    #: data `uio_out` masked to 0 on open-drain pins. The pre-DR-0020 form,
    #: which derived `uio_oe` from the pad data itself and let an open-drain
    #: pad see oe=1 with out=1 under routed delays, is refused by name.
    DR0012_UIO_OE = "(uio_od&~core_uio_out)|(~uio_od&uio_dir)"
    DR0020_UIO_OUT = "core_uio_out&~uio_od"
    PRE_DR0020_UIO_OE = "(uio_od&~uio_out)|(~uio_od&uio_dir)"

    def runtime_pin_mode(self, expr: str) -> None:
        """DR 0012 (issue #135): `uio_oe` is driven by the core's `UIO_OD` /
        `UIO_DIR` control registers, so no electrical role is wired at
        synthesis time. What can still drift, and is checked here:

        - the top-level expression is DR 0012's pin-mode rule (open-drain
          wins, then push-pull, else input) -- anything else is an error;
        - the pad data is DR 0020's (issue #244): `uio_out` is the core's
          port-11 register with every open-drain pin's bit tied to 0, so
          no relative delay of `uio_out` and `uio_oe` can make an
          open-drain pad drive high;
        - both registers reset to 0, so every uio pin is an input from
          reset (an error otherwise: a pin would be driven before any
          program asked);
        - each runtime pin's role is a *firmware* convention (issue
          #155): every inventoried file of a profile with derived pin modes
          must write its profile's `pin_modes` values (`WCTL UIO_DIR` for
          its push-pull lines, `WCTL UIO_OD` for its open-drain lines), must
          write no pin-mode register its profile leaves at 0, and must
          have written its idle image (`OUT UIO_OUT`) first, because
          `uio_out` resets to 0 and a driver or an open-drain pin enabled
          on a 0 asserts the line. A file that does not is reported as
          unwired, not as an error.

        The DR 0008 prerequisite "uio_out must reset released" does not
        apply in this shape: the pins are inputs at reset whatever
        `uio_out` holds."""
        flat = re.sub(r"\s+", "", expr)
        if flat == self.PRE_DR0020_UIO_OE:
            self.concrete.err(
                f"top-level `uio_oe = {expr}` is the pre-DR-0020 wiring: it derives the "
                "open-drain enable from the pad data, so an open-drain pad can see oe=1 with "
                "out=1 under routed delays (issue #244). DR 0020 requires "
                "`uio_out = core_uio_out & ~uio_od` and "
                "`uio_oe = (uio_od & ~core_uio_out) | (~uio_od & uio_dir)`")
        elif flat != self.DR0012_UIO_OE:
            self.concrete.err(
                f"top-level `uio_oe = {expr}` is not DR 0012's pin-mode rule "
                "`(uio_od & ~core_uio_out) | (~uio_od & uio_dir)`")
        self.concrete.sites += 1
        pad = self.uio_out_expr
        if pad is None or re.sub(r"\s+", "", pad) != self.DR0020_UIO_OUT:
            self.concrete.err(
                f"top-level `uio_out = {pad}` is not DR 0020's pad data "
                "`core_uio_out & ~uio_od` (an open-drain pin's pad data must be the constant 0)")
        core = self.core_text or ""
        for reg in ("uio_dir", "uio_od"):
            self.concrete.sites += 1
            m = re.search(rf"\b{reg}\s*<=\s*8'h([0-9A-Fa-f]{{2}})\s*;", core)
            if not m:
                self.concrete.err(f"core: no `{reg} <= 8'hXX;` reset literal found (DR 0012 reset value)")
            elif int(m.group(1), 16) != 0:
                self.concrete.err(
                    f"core: {reg} resets to 8'h{m.group(1)}; DR 0012 requires 0 (every uio pin an input at reset)")
        # UART RX bench-debug writes to UIO_OUT (issue #154). Under a
        # synthesis-time open-drain mask they would pull uio pins low (the
        # prerequisite reported in the other shapes). Under DR 0012 they
        # enable no pin as long as the program never writes a pin-mode
        # register, so that -- not the write itself -- is what is checked.
        for rel in sorted(self.uart_rx_debug):
            text = self.read(rel, self.concrete)
            if text is None:
                continue
            self.concrete.sites += 1
            modes = sorted({name for x in self.asm_instrs(text)
                            if x["m"] == "WCTL"
                            and (name := ctl_reg_name(x["ops"][0])) in ("UIO_DIR", "UIO_OD")})
            if modes:
                self.unwired.append(
                    f"prerequisite: {rel} writes bench-debug values to UIO_OUT and also writes "
                    f"{', '.join(modes)}: the debug values would reach uio pads (DR 0012; issue #154)")
        # Every inventoried profile with derived pin modes must put its
        # runtime pins in the table's mode: write the profile's `pin_modes`
        # value to UIO_DIR / UIO_OD, after its first `OUT UIO_OUT` (uio_out
        # resets to 0, so enabling a driver or an open-drain pin first would
        # assert the line), and write no pin-mode register the profile leaves
        # at 0. A file that does not is reported as unwired, not as an error.
        what = {"uio_dir": ("UIO_DIR", "push-pull"), "uio_od": ("UIO_OD", "open-drain")}
        for rel, ent in sorted(self.inv.items()):
            prof = ent["profile"]
            # an emulator image is held to its phase's values on the map
            modes = self.emu_modes if "on" in ent else self.pin_modes
            if prof not in modes:
                continue
            text = self.read(rel, self.concrete)
            if text is None:
                continue
            ins = self.asm_instrs(text)
            for reg in PIN_MODE_REGS:
                name, kind = what[reg]
                want = modes[prof][reg]
                sites = [i for i, x in enumerate(ins) if x["m"] == "WCTL"
                         and ctl_reg_name(x["ops"][0]) == name]
                self.concrete.sites += 1
                if not want and prof != "dali":
                    if sites:
                        self.unwired.append(
                            f"{rel}: writes {name}, but the table's {prof} profile drives no "
                            f"{kind} pin (pin_modes.{prof}.{reg} = 0x00)")
                    continue
                if not sites:
                    self.unwired.append(
                        f"{rel}: drives {kind} pins (mask 0x{want:02X}) but has no `WCTL {name}` "
                        "(DR 0012: the pins stay inputs and never reach the bus)")
                    continue
                site = sites[0]
                _, writer = self.prev_write(ins, site, ins[site]["ops"][1])
                val = self.imm(writer["ops"][1]) if writer and writer["m"] == "LDI" else None
                if val != want:
                    self.unwired.append(
                        f"{rel}: `WCTL {name}` writes {val if val is None else hex(val)}, "
                        f"table {kind} mask is 0x{want:02X}")
                released = prof in IDLE_ZERO_PROFILES or any(
                    x["m"] == "OUT" and x["ops"][0] == "UIO_OUT" for x in ins[:site])
                if not released:
                    self.unwired.append(
                        f"{rel}: `WCTL {name}` precedes the first `OUT UIO_OUT` (uio_out resets to 0: "
                        f"the {kind} pins would be asserted low until the image is written)")

    def check_emulator(self) -> None:
        """DR 0030's emulator map against DR 0010's table and the sources
        that encode it: the map's own shape first, then (only once it is
        sound) the boot ROM's flash pins, the top level's reset pin masks,
        the flash layout manifest and the committed programs' place on the
        row."""
        e, t = self.emu, self.emu_table
        if self.emulator_record_path is None or t is None or not self.pins:
            return
        for key, kind in (("schema", int), ("flash", dict), ("bus", dict), ("status", dict),
                          ("protocols", dict), ("pin_modes", dict), ("layout", dict)):
            if not isinstance(t.get(key), kind) or (kind is int and isinstance(t.get(key), bool)):
                e.err(f"emulator-map: {key!r} must be {'a number' if kind is int else 'an object'}")
        if e.errors:
            return
        flash = self.emu_flash_pins()
        bus = self.emu_bus_pins(flash)
        self.emu_status_pins()
        self.emu_protocol_wiring(bus)
        self.emu_pin_modes()
        if not e.errors:
            self.emu_bench_debug()
        if e.errors:
            return
        self.emu_boot_rom(flash)
        self.emu_top_reset()
        self.emu_layout()
        self.emu_variants()

    @staticmethod
    def pin_name(pin: tuple[str, int] | None) -> str:
        return "no pin" if pin is None else f"{pin[0]}[{pin[1]}]"

    def emu_flash_pins(self) -> dict[str, tuple[str, int]]:
        """The flash's pins as the map declares them: the four signals, each
        on the pin DR 0010 gives the same SPI role -- the boot ROM reads the
        flash on those, and they are the pins the bus must stay off."""
        e = self.emu
        flash = self.emu_table["flash"]
        pins = flash.get("pins")
        out: dict[str, tuple[str, int]] = {}
        if (not isinstance(pins, dict) or set(pins) != set(FLASH_SIGNALS)
                or not isinstance(flash.get("boot_rom"), str) or not flash["boot_rom"]):
            e.err(f"emulator-map.flash: needs `boot_rom` and `pins` for exactly {', '.join(FLASH_SIGNALS)}")
            return out
        for sig in FLASH_SIGNALS:
            pin = self.pin_label(pins[sig])
            e.sites += 1
            if pin is None or pin[0] != "uio":
                e.err(f"emulator-map.flash.pins.{sig}: {pins[sig]!r} is not a uio pin label")
                continue
            out[sig] = pin
            want = self.role_pin("spi_transfer", sig)
            if want != pin:
                e.err(f"emulator-map.flash.pins.{sig}: {pins[sig]} but DR 0010 places the SPI "
                      f"{sig} on {self.pin_name(want)}; the boot ROM reads the flash on "
                      "DR 0010's SPI pins")
        if len(set(out.values())) != len(out):
            e.err(f"emulator-map.flash.pins: the signals share a pin: {pins}")
        return out

    def emu_bus_pins(self, flash: dict[str, tuple[str, int]]) -> dict[str, tuple[str, int]]:
        """The bus wires: distinct `uio` pins, none a flash pin, and each one
        DR 0010 leaves free -- no load role and no protocol role, and an
        input -- so no committed single-engine image or boot strap touches
        the unknown bus. The exception is `bus.standalone_phases` (issue
        #970): the roles of a listed phase may sit on the row, as `runtime`
        pins (undriven from reset), because `emu_layout` refuses its images
        in every slot, so the emulator never loads one."""
        e = self.emu
        bus = self.emu_table["bus"]
        standalone = self.emu_standalone_phases()
        raw = bus.get("wires")
        if not isinstance(raw, dict) or not raw or len(self.emu_wires) != len(raw):
            e.err("emulator-map.bus.wires: must be a non-empty object of wire name -> pin label")
        listen = bus.get("listen_wire")
        if listen not in self.emu_wires:
            e.err(f"emulator-map.bus.listen_wire: {listen!r} is not one of the bus wires")
        taken: dict[tuple[str, int], str] = {}
        flash_pins = set(flash.values())
        for name, pin in sorted(self.emu_wires.items()):
            e.sites += 1
            label = self.pin_name(pin)
            if pin[0] != "uio":
                e.err(f"emulator-map.bus.wires.{name}: {label} is not a uio pin: a bus wire "
                      "must be able to stay undriven (uo_out is always an output, and ui_in "
                      "cannot transmit)")
            if pin in flash_pins:
                e.err(f"emulator-map.bus.wires.{name}: {label} is a flash pin")
            if pin in taken:
                e.err(f"emulator-map.bus.wires.{name}: {label} is already wire {taken[pin]}")
            taken[pin] = name
            if pin not in self.pins:
                continue
            dr = self.pins[pin]
            used = {ph for ph, r in dr["protocol_roles"].items() if r != UNUSED}
            roles = sorted(used - standalone)
            allowed = ("input", RUNTIME) if used & standalone else ("input",)
            if dr["load_role"] != "none":
                e.err(f"emulator-map.bus.wires.{name}: DR 0010 gives {label} the load role "
                      f"{dr['load_role']}; a live bus must not sit on a boot or load strap")
            if dr["electrical_role"] not in allowed or roles:
                e.err(f"emulator-map.bus.wires.{name}: DR 0010 gives {label} electrical role "
                      f"{dr['electrical_role']} and protocol roles {roles}; the bus row must "
                      "have no role there, or a committed single-engine image drives the bus")
        for phase in sorted(standalone):
            if not any(self.pins[pin]["protocol_roles"].get(phase, UNUSED) != UNUSED
                       for pin in self.emu_wires.values() if pin in self.pins):
                e.err(f"emulator-map.bus.standalone_phases.{phase}: DR 0010 gives the phase no role "
                      "on a bus wire; drop the entry")
        return dict(self.emu_wires)

    def emu_standalone_phases(self) -> set[str]:
        """The phases of `bus.standalone_phases` (optional: phase -> why).
        Each is a DR 0010 phase the map does not place: a protocol of the row
        has its roles on the row's wires, never on an exception."""
        e = self.emu
        raw = self.emu_table["bus"].get("standalone_phases", {})
        if not isinstance(raw, dict):
            e.err("emulator-map.bus.standalone_phases: must be an object of phase -> reason")
            return set()
        placed = {ph for phases in self.emu_protocols.values() for ph in phases}
        out: set[str] = set()
        for phase, why in sorted(raw.items()):
            where = f"emulator-map.bus.standalone_phases.{phase}"
            e.sites += 1
            if phase not in PHASE_VOCAB:
                e.err(f"{where}: not a phase of DR 0010's table")
            elif phase in placed:
                e.err(f"{where}: the map places this phase on the row; it cannot also be an exception")
            elif not isinstance(why, str) or not why.strip():
                e.err(f"{where}: needs the reason")
            else:
                out.add(phase)
        return out

    def emu_status_pins(self) -> None:
        """The status output: `uo_out` pins, which are always outputs, owned
        by Engine 0 -- it owns `uo_out` at reset (DR 0027)."""
        e = self.emu
        st = self.emu_table["status"]
        pins = st.get("pins")
        if not isinstance(pins, list) or not pins:
            e.err("emulator-map.status.pins: must be a non-empty list of uo_out pin labels")
            pins = []
        if st.get("owner_engine") != 0:
            e.err(f"emulator-map.status.owner_engine: {st.get('owner_engine')!r}; Engine 0 owns "
                  "uo_out at reset (DR 0027), so the status output is Engine 0's")
        seen: set[tuple[str, int]] = set()
        for label in pins:
            pin = self.pin_label(label)
            e.sites += 1
            if pin is None or pin[0] != "uo_out":
                e.err(f"emulator-map.status.pins: {label!r} is not a uo_out pin label: the status "
                      "output cannot share a pin with the bus or the flash")
            elif pin in seen:
                e.err(f"emulator-map.status.pins: {label} listed twice")
            seen.add(pin)

    def emu_protocol_wiring(self, bus: dict[str, tuple[str, int]]) -> None:
        """Every protocol places each role of each of its phases on exactly
        one wire, the phases are DR 0010's and belong to one protocol each,
        every phase a profile recipe can check is placed, and every protocol
        has a role on the listen wire (what a single-wire front end watches)."""
        e = self.emu
        protos = self.emu_protocols
        if not protos:
            e.err("emulator-map.protocols: must be a non-empty object of protocol -> phase -> "
                  "role -> wire")
            return
        listen = self.emu_table["bus"].get("listen_wire")
        owner: dict[str, str] = {}
        for name, phases in sorted(protos.items()):
            listens = False
            if not phases:
                e.err(f"emulator-map.protocols.{name}: no phase")
            for phase, roles in sorted(phases.items()):
                where = f"emulator-map.protocols.{name}.{phase}"
                if phase not in PHASE_VOCAB:
                    e.err(f"{where}: not a phase of DR 0010's table")
                    continue
                if phase in owner:
                    e.err(f"{where}: the {phase} phase is already {owner[phase]}'s")
                owner[phase] = name
                if phase not in EMU_PHASE_PROFILE:
                    e.err(f"{where}: no profile recipe can check an image of this phase on the row")
                e.sites += 1
                if set(roles) != PHASE_VOCAB[phase]:
                    e.err(f"{where}: roles {sorted(roles)} != the phase's {sorted(PHASE_VOCAB[phase])}; "
                          "each role goes on exactly one wire")
                for role, wire in sorted(roles.items()):
                    if wire not in bus:
                        e.err(f"{where}.{role}: unknown wire {wire!r}")
                    elif wire == listen:
                        listens = True
            if phases and not listens:
                e.err(f"emulator-map.protocols.{name}: no role on the listen wire {listen!r}; a "
                      "single-wire front end could not watch it")
        for prof, phase in sorted(EMU_PROFILE_PHASE.items()):
            if phase not in owner:
                e.err(f"emulator-map.protocols: no protocol places the {phase} phase, so a "
                      f"{prof} image cannot be held to the row")

    def emu_pin_modes(self) -> None:
        """`pin_modes` declares, per placed phase, the UIO_DIR / UIO_OD values
        its roles' wires imply; the checker derives them again."""
        e = self.emu
        pm = self.emu_table["pin_modes"]
        if set(pm) != set(self.emu_modes):
            e.err(f"emulator-map.pin_modes: keys {sorted(pm)} must be exactly the placed phases "
                  f"{sorted(self.emu_modes)}")
            return
        for phase, ent in sorted(pm.items()):
            if not isinstance(ent, dict) or set(ent) != set(PIN_MODE_REGS):
                e.err(f"emulator-map.pin_modes.{phase}: must be {{\"uio_dir\": ..., \"uio_od\": ...}}")
                continue
            for reg in PIN_MODE_REGS:
                e.sites += 1
                try:
                    declared = int(ent[reg], 0)
                except (TypeError, ValueError):
                    e.err(f"emulator-map.pin_modes.{phase}.{reg}: {ent[reg]!r} is not an integer literal")
                    continue
                derived = self.emu_modes[phase][reg]
                if declared != derived:
                    e.err(f"emulator-map.pin_modes.{phase}.{reg} 0x{declared:02X} != 0x{derived:02X} "
                          f"derived from the {phase} roles' wires")

    def emu_bench_debug(self) -> None:
        """The map's `bench_debug` names, per placed phase, the uio bits a
        profile's bench-debug writes may touch on the row (the vocabulary is
        DR 0010's: only `uart_rx` has any). Each must be a bus wire's bit, so
        the writes stay on pins the image may be given and off the flash."""
        e = self.emu
        self.emu_debug = {}
        bd = self.emu_table.get("bench_debug", {})
        e.sites += 1
        if not isinstance(bd, dict) or set(bd) - set(BENCH_DEBUG_VOCAB):
            e.err(f"emulator-map.bench_debug: keys must be a subset of {sorted(BENCH_DEBUG_VOCAB)}")
            return
        for prof, ent in sorted(bd.items()):
            where = f"emulator-map.bench_debug.{prof}"
            bits = ent.get("bits") if isinstance(ent, dict) else None
            if not isinstance(ent, dict) or ent.get("port") != "uio" or not isinstance(bits, dict):
                e.err(f'{where}: must be {{"port": "uio", "bits": {{name: bit}}}}')
                continue
            if prof not in self.emu_modes:
                e.err(f"{where}: {prof} is not a phase placed on the row")
                continue
            if set(bits) != BENCH_DEBUG_VOCAB[prof]:
                e.err(f"{where}.bits: names {sorted(bits)} != {sorted(BENCH_DEBUG_VOCAB[prof])}")
                continue
            vals = list(bits.values())
            if any(not isinstance(b, int) or isinstance(b, bool) or not 0 <= b <= 7 for b in vals) \
                    or len(set(vals)) != len(vals):
                e.err(f"{where}.bits: each bit must be a distinct integer 0..7")
                continue
            off = [b for b in vals if ("uio", b) not in self.emu_wires.values()]
            if off:
                e.err(f"{where}.bits: bit(s) {off} are not bus wires: a debug write must stay on the row")
                continue
            self.emu_debug[prof] = dict(bits)

    def emu_boot_rom(self, flash: dict[str, tuple[str, int]]) -> None:
        """The boot ROM's SPI boot (pattern `boot_flash_pins`) drives exactly
        the flash's CS, MOSI and SCLK pins: from the `spi_boot:` label to the
        end of the program, its first `WCTL UIO_DIR` is loaded with that
        mask, the CS-high image reaches `UIO_OUT` before it (uio_out resets
        to 0), and its last one is loaded with 0 before the handover, so no
        flash pin is driven while the supervisor runs until it asks."""
        e = self.emu
        rel = self.emu_table["flash"]["boot_rom"]
        text = self.read(rel, e)
        if text is None:
            return
        start = next((n for n, line in enumerate(text.splitlines(), 1) if re.match(r"^spi_boot:", line)), None)
        if start is None:
            e.err(f"{rel}: cannot find the `spi_boot:` label (pattern boot_flash_pins)")
            return
        ins = [i for i in self.asm_instrs(text) if i["no"] > start]
        cs, mosi, sclk = (1 << flash[s][1] for s in ("CS", "MOSI", "SCLK"))
        drive = cs | mosi | sclk
        sites = [(k, i) for k, i in enumerate(ins)
                 if i["m"] == "WCTL" and ctl_reg_name(i["ops"][0]) == "UIO_DIR"]
        e.sites += 1
        if not sites:
            e.err(f"{rel}: no `WCTL UIO_DIR` in the SPI boot (pattern boot_flash_pins)")
            return
        for which, (k, site) in (("first", sites[0]), ("last", sites[-1])):
            prev = ins[k - 1] if k else None
            want = drive if which == "first" else 0
            e.sites += 1
            if not (prev and not site["gap"] and prev["m"] == "LDI" and prev["ops"][0] == site["ops"][1]
                    and self.imm(prev["ops"][1]) == want):
                e.err(f"{rel}:{site['no']}: the SPI boot's {which} `WCTL UIO_DIR` is not preceded by "
                      f"`LDI <reg>, 0x{want:02X}` (the flash's "
                      + ("CS|MOSI|SCLK" if which == "first" else "release") + f" on "
                      f"{', '.join(f'{s}={self.pin_name(flash[s])}' for s in ('CS', 'MOSI', 'SCLK'))})")
        e.sites += 1
        idle = any(a["m"] == "LDI" and self.imm(a["ops"][1]) == cs and not b["gap"]
                   and b["m"] == "OUT" and b["ops"][0] == "UIO_OUT" and b["ops"][1] == a["ops"][0]
                   for a, b in adjacent_pairs(ins[:sites[0][0]]))
        if not idle:
            e.err(f"{rel}: the SPI boot does not write the CS-high image 0x{cs:02X} to UIO_OUT "
                  "before it enables the drivers: CS would assert for a cycle")

    def emu_top_reset(self) -> None:
        """The bus stays undriven until a protocol is identified (pattern
        `top_bus_reset`): Engines 1-3 own no `uio` pin from reset and the
        crossbar gates their pin-mode registers by that mask, so no engine
        but the one Engine 0 gives the wire to (`PIN_UIO_MASK`) can drive it,
        and only once that image writes `UIO_DIR` / `UIO_OD` (both reset to
        0, which `runtime_pin_mode` checks)."""
        e = self.emu
        rel = self.emu_table.get("top")
        if self.inv.get(rel, {}).get("profile") != "top":
            e.err(f"emulator-map.top: must name DR 0010's `top` inventory file, not {rel!r}")
            return
        text = self.read(rel, e)
        if text is None:
            return
        for k in (1, 2, 3):
            e.sites += 1
            m = re.search(rf"\buio_mask_{k}\s*<=\s*8'h([0-9A-Fa-f]{{2}})\s*;", text)
            if not m:
                e.err(f"{rel}: no `uio_mask_{k} <= 8'hXX;` reset literal (pattern top_bus_reset)")
            elif int(m.group(1), 16):
                e.err(f"{rel}: uio_mask_{k} resets to 8'h{m.group(1)}; Engine {k} could drive a "
                      "bus wire from reset")
            for reg in ("uio_dir", "uio_od"):
                e.sites += 1
                if not re.search(rf"\beng{k}_{reg}\s*&\s*uio_mask_{k}\b", text):
                    e.err(f"{rel}: the crossbar does not gate eng{k}_{reg} with uio_mask_{k}: "
                          f"Engine {k}'s {reg.upper()} writes would reach the pads whatever it owns")

    def emu_tool_constants(self, lay: dict) -> None:
        """The layout's geometry is `mkflash.py`'s (it builds and checks the
        flash): the slot size, the image length and the CRC word's index."""
        e = self.emu
        tool = lay.get("tool")
        text = self.read(tool, e) if isinstance(tool, str) and tool else None
        if text is None:
            e.err("emulator-map.layout.tool: must name the tool that builds the layout")
            return
        for name, key, what in (("SLOT_BYTES", "slot_bytes", "the slot size"),
                                ("WORDS", "image_words", "the image length")):
            e.sites += 1
            m = re.search(rf"^{name}\s*=\s*(\d+)\s*(?:#.*)?$", text, re.M)
            if not m:
                e.err(f"{tool}: no `{name} = <integer>` constant for {what} "
                      "(pattern layout_tool_constants)")
            elif lay.get(key) != int(m.group(1)):
                e.err(f"emulator-map.layout.{key}: {lay.get(key)!r} is not {tool}'s {name} "
                      f"{int(m.group(1))} ({what})")
        e.sites += 3
        if not re.search(r"^IMAGE_CRC_WORD\s*=\s*WORDS\s*(?:#.*)?$", text, re.M) or lay.get("crc_word") != lay.get("image_words"):
            e.err(f"emulator-map.layout.crc_word: {lay.get('crc_word')!r}; {tool} puts the image "
                  "CRC in the word after a full image (IMAGE_CRC_WORD = WORDS)")
        if lay.get("boot_bytes") != 2 * lay.get("image_words", 0):
            e.err(f"emulator-map.layout.boot_bytes: {lay.get('boot_bytes')!r}; the boot image is a "
                  "full image's worth of bytes, word 255 holding the CRC")
        if lay.get("schema") != LAYOUT_SCHEMA:
            e.err(f"emulator-map.layout.schema: {lay.get('schema')!r}; the manifest's schema is "
                  f"{LAYOUT_SCHEMA!r}")

    def emu_layout(self) -> None:
        """The flash layout manifest and the map agree: the boot image is the
        first slot (the boot program reads address 0), slots sit at multiples
        of the slot size without overlap, every protocol of the map has a
        slot and every slot's image is an inventoried program of its
        protocol. A slot marked `pending` names the issue that brings its
        image and is erased on the tree."""
        e = self.emu
        lay = self.emu_table["layout"]
        rel = lay.get("file")
        if not isinstance(rel, str) or not rel:
            e.err("emulator-map.layout.file: must name the layout manifest")
            return
        text = self.read(rel, e)
        if text is None:
            return
        self.emu_tool_constants(lay)
        try:
            doc = json.loads(text)
        except json.JSONDecodeError as exc:
            e.err(f"{rel}: not valid JSON: {exc}")
            return
        e.sites += 1
        if not isinstance(doc, dict) or doc.get("schema") != LAYOUT_SCHEMA or not isinstance(doc.get("slots"), list) \
                or not doc["slots"]:
            e.err(f"{rel}: schema must be {LAYOUT_SCHEMA!r} and `slots` a non-empty list")
            return
        slot_bytes, boot_bytes = lay.get("slot_bytes"), lay.get("boot_bytes")
        protos = self.emu_protocols
        base = (self.root / rel).parent
        end = 0
        names: set[str] = set()
        roles: list[str] = []
        self.emu_slots = []
        for i, slot in enumerate(doc["slots"]):
            where = f"{rel}: slots[{i}]"
            if not isinstance(slot, dict):
                e.err(f"{where}: must be an object")
                continue
            name, role = slot.get("name"), slot.get("role")
            if not isinstance(name, str) or not name or role not in EMU_SLOT_ROLES:
                e.err(f"{where}: needs a name and a role that is one of {', '.join(EMU_SLOT_ROLES)}")
                continue
            info = {"name": name, "role": role, "protocol": slot.get("protocol"), "source": None,
                    "on_map": None, "pending": slot.get("pending")}
            self.emu_slots.append(info)
            if name in names:
                e.err(f"{where}: duplicate slot name {name!r}")
            names.add(name)
            roles.append(role)
            addr = slot.get("address")
            info["address"] = addr
            e.sites += 1
            if (role == "boot") != (i == 0):
                e.err(f"{where}: the first slot is the boot image (the boot program reads address 0)")
            if role == "boot" and addr != 0:
                e.err(f"{where}: the boot image is at address 0; the boot program reads no other")
            if not isinstance(addr, int) or isinstance(addr, bool) or addr < 0 or addr % slot_bytes:
                e.err(f"{where}: address must be a non-negative multiple of {slot_bytes}")
                continue
            if addr < end:
                e.err(f"{where}: address {addr} overlaps the slot before it")
            end = addr + (boot_bytes if role == "boot" else slot_bytes)
            proto = slot.get("protocol")
            if (role == "protocol") != (proto is not None):
                e.err(f"{where}: {'a protocol slot names its protocol' if role == 'protocol' else 'only a protocol slot names a protocol'}")
            if role == "protocol" and proto is not None and proto not in protos:
                e.err(f"{where}: {proto!r} is not a protocol of the emulator map "
                      f"({', '.join(sorted(protos))})")
            image = slot.get("image")
            if not isinstance(image, str) or not image:
                e.err(f"{where}: needs the image (a .hex path relative to the layout file)")
                continue
            path = base / image
            present = path.is_file()
            pending = slot.get("pending")
            e.sites += 1
            if pending is not None:
                if not isinstance(pending, str) or not pending.strip():
                    e.err(f"{where}: pending must name the issue that brings the image")
                elif present:
                    e.err(f"{where}: marked pending ({pending}) but {image} is on the tree; drop the marker")
                continue
            if not present:
                e.err(f"{where}: {image} is not on the tree; commit the image or mark the slot pending")
                continue
            m = re.fullmatch(r"((?:[A-Za-z0-9_.-]+/)*)build/([A-Za-z0-9_-]+)\.hex", image)
            src = posixpath.normpath(posixpath.join(posixpath.dirname(rel), m.group(1), "asm", f"{m.group(2)}.asm")) \
                if m else None
            if src and src not in self.inv:
                template = src.replace("/asm/", "/templates/")
                if template in self.inv:
                    src = template
            ent = self.inv.get(src) if src else None
            barred = sorted(self.emu_standalone_phases().intersection(
                PIN_MODE_PROFILES.get(ent["profile"], ()))) if ent else []
            if barred:
                e.err(f"{where}: {src} is a {barred[0]} image, which `bus.standalone_phases` lets drive "
                      "the bus row; the emulator must never load one")
                continue
            if role != "protocol":
                # Boot and classifier slots load unattended: an image that
                # cannot be traced to a program could be any generated one.
                if ent is None:
                    e.err(f"{where}: {image} is not an assembled, inventoried program; a {role} slot "
                          "needs an image positively identified as eligible")
                continue
            if ent is None or proto not in protos:
                if ent is None:
                    e.err(f"{where}: {image} is not an assembled, inventoried program "
                          f"(firmware/asm/<stem>.asm of the same stem, listed in DR 0010's inventory "
                          "or the emulator map's)")
                continue
            info["source"] = src
            phase = EMU_PROFILE_PHASE.get(ent["profile"])
            if phase not in protos.get(proto, {}):
                e.err(f"{where}: {src} is a {ent['profile']} image, not one of the {proto} "
                      f"phases {sorted(protos[proto])}")
                continue
            if "on" in ent and ent["on"] != proto:
                e.err(f"{where}: {src} is the {ent['on']} bus-row variant, not a {proto} image")
                continue
            info["on_map"] = "on" in ent or self.is_on_map(src, proto)
        if roles.count("boot") > 1 or roles.count("classifier") > 1:
            e.err(f"{rel}: one boot slot and at most one classifier slot, found {roles.count('boot')} "
                  f"and {roles.count('classifier')}")
        for proto in sorted(protos):
            e.sites += 1
            if not any(s.get("protocol") == proto for s in self.emu_slots):
                e.err(f"{rel}: no slot for the {proto} protocol; the layout holds one image per protocol")
        for s in self.emu_slots:
            if s["role"] != "protocol" or s["on_map"] is None:
                continue
            e.notes.append(
                f"layout slot {s['name']} carries {s['source']}: "
                + ("on the bus row" if s["on_map"] else "on DR 0010's pins; it needs a bus-row "
                                                   "variant before it can be joined to the unknown bus"))

    def is_on_map(self, rel: str, protocol: str) -> bool:
        """Whether the committed program `rel` (a DR 0010 inventory file)
        already uses the map's wires for `protocol`, in the phase its
        profile places."""
        phase = EMU_PROFILE_PHASE[self.inv[rel]["profile"]]
        return all(self.role_pin(phase, role) == self.emu_wires.get(wire)
                   for role, wire in self.emu_protocols[protocol][phase].items())

    def emu_variants(self) -> None:
        """Which committed programs sit on the map as they are, which need a
        bus-row variant, and which bus-row variants exist: derived from the
        two tables, per protocol."""
        matrix = {name: {"phases": sorted(phases), "on_map": [], "needs_variant": [], "variants": []}
                  for name, phases in self.emu_protocols.items()}
        for rel, ent in sorted(self.inv.items()):
            phase = EMU_PROFILE_PHASE.get(ent["profile"])
            if phase is None or not rel.startswith("firmware/asm/"):
                continue
            name = next((n for n, phases in self.emu_protocols.items() if phase in phases), None)
            if name is None:
                continue
            if "on" in ent:
                matrix[name]["variants"].append(rel)
            elif self.is_on_map(rel, name):
                matrix[name]["on_map"].append(rel)
            else:
                matrix[name]["needs_variant"].append(rel)
        self.emu_matrix = matrix
        for name, m in sorted(matrix.items()):
            self.emu.notes.append(
                f"{name}: on the map {m['on_map'] or 'none'}; bus-row variants {m['variants'] or 'none'}; "
                f"need a variant {m['needs_variant'] or 'none'}")

    # -------------------------------------------------------------------- run
    def run(self) -> None:
        self.load_emulator()
        if not self.load_table():
            # nothing was inspected: an empty layer must not read as PASS
            checked = [self.meta, self.concrete]
            if self.emulator_record_path is not None:
                checked.append(self.emu)
            for layer in checked:
                layer.err("not checked: the DR 0010 table did not load (see [schema])")
            return
        self.run_inventory()
        self.check_emulator()
        # load/top/core fill state used by the implementation layer
        self.implementation()

    def summary(self) -> dict:
        return {
            "record": self.record,
            "layers": {
                l.name: {"ok": l.ok, "sites_checked": l.sites, "errors": l.errors, "notes": l.notes}
                for l in (self.schema, self.meta, self.concrete, self.emu)
            },
            "unwired_electrical_roles": self.unwired,
            "open_drain_mask": f"0x{self.od_mask:02X}",
            "emulator_map": {
                "record": self.emulator_record_path,
                "bus_wires": {w: f"{p[0]}[{p[1]}]" for w, p in sorted(self.emu_wires.items())},
                "variants": self.emu_matrix,
                "slots": self.emu_slots,
            },
        }


def format_text(ck: Checker, require_implemented: bool) -> str:
    out = [f"protocol pin-role check against {ck.record}"]
    for l in (ck.schema, ck.meta, ck.concrete, ck.emu):
        out.append(f"[{l.name}] {'PASS' if l.ok else 'FAIL'} ({l.sites} site(s) checked)")
        for e in l.errors:
            out.append(f"    ERROR: {e}")
        for n in l.notes:
            out.append(f"    note: {n}")
    out.append(f"[implementation] {'COMPLETE' if not ck.unwired else 'INCOMPLETE'}: "
               f"{len(ck.unwired)} proposed electrical role(s)/prerequisite(s) not wired")
    for u in ck.unwired:
        out.append(f"    unwired: {u}")
    consistent = ck.schema.ok and ck.meta.ok and ck.concrete.ok
    out.append(f"consistency (schema + metadata + concrete): {'PASS' if consistent else 'FAIL'}")
    if ck.emulator_record_path is not None:
        out.append(f"emulator-map ({ck.emulator_record_path}): {'PASS' if ck.emu.ok else 'FAIL'}")
    if require_implemented:
        out.append(f"--require-implemented: {'PASS' if not ck.unwired else 'FAIL'}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo-root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--record", default=DEFAULT_RECORD, help="decision record carrying the table")
    ap.add_argument("--emulator-record", default=None,
                    help="decision record carrying the emulator map's ```json emulator-map table "
                         "(default: the repository's " + DEFAULT_EMULATOR_RECORD + " when --record "
                         "is the default; none otherwise)")
    ap.add_argument("--format", choices=("text", "json"), default="text")
    ap.add_argument("--require-implemented", action="store_true",
                    help="also fail while any proposed electrical role is unwired")
    args = ap.parse_args(argv)
    root = Path(args.repo_root)
    if not root.is_dir():
        print(f"error: --repo-root {root} is not a directory", file=sys.stderr)
        return 2
    emulator = args.emulator_record or (DEFAULT_EMULATOR_RECORD if args.record == DEFAULT_RECORD else None)
    ck = Checker(root, args.record, emulator)
    ck.run()
    if args.format == "json":
        print(json.dumps(ck.summary(), indent=2))
    else:
        print(format_text(ck, args.require_implemented))
    ok = ck.schema.ok and ck.meta.ok and ck.concrete.ok and ck.emu.ok
    if args.require_implemented and (ck.unwired or not ok):
        return 1
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
