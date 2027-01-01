# Copyright (c) 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
#
# Makefile for the Icepi Zero ECP5 (`LFE5U-25F-6BG256C`) FPGA Digital Twin.

SHELL := /usr/bin/env bash
BITSTREAM := build/icepi_zero.bit
PORT ?=

.PHONY: all build flash flash-spi sim clean

all: build

build: $(BITSTREAM)

$(BITSTREAM): sram_1024x16_ecp5.v host_bridge.v icepi_zero_top.v icepi_zero.lpf \
              ../../rtl/protocol_boot_rom.v ../../rtl/protocol_core.v \
              ../../rtl/protocol_engine_shim.v \
              ../../rtl/protocol_extension.v \
              ../../rtl/protocol_program_memory.v ../../src/tt_um_2amlogic_protocol_emulator.v
	./build.sh

flash: $(BITSTREAM)
	python3 run_icepi_zero.py --flash

flash-spi: $(BITSTREAM)
	python3 run_icepi_zero.py --flash --write-flash

sim:
	python3 run_icepi_zero.py --sim-loopback

clean:
	rm -rf build
