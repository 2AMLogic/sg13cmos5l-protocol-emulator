# SPDX-FileCopyrightText: 2026 2AMLogic
# SPDX-License-Identifier: Apache-2.0
"""Replay the S.6 model fixtures on the serially loaded RTL, one clock at a time."""

import unittest

from cocotb.triggers import FallingEdge

from reference_models.isa import MultiEngineEmulator
from test_s6_examples import S6Examples


class _Recording(MultiEngineEmulator):
    def __init__(self, images):
        self.images = images
        # Reset release, 16 serial bits per word, then the MODE falling edge.
        self.run_cycle = 2 + 16 * sum(len(words) for words in images.values())
        super().__init__(images, cyc=self.run_cycle)
        self.edges = []

    def step(self, ui_in=0, uio_in=0):
        row = super().step(ui_in, uio_in)
        outputs = row.uo_out, row.uio_out, row.uio_oe, row.eng_run_mask
        self.edges.append((ui_in, uio_in, outputs))
        return row


class _ReplayExamples(S6Examples):
    def setUp(self):
        self.runs = []

    def make_model(self, images, *, cyc=0):
        # Replace synthetic starting timestamps with the actual loader timing.
        model = _Recording(images)
        self.runs.append(model)
        return model


async def replay_firmware(dut, load_banks):
    """Run every fixture's own assertions before replaying its checked trace."""
    scenarios = edges = 0
    signals = dut.uo_out, dut.uio_out, dut.uio_oe, dut.eng_run_mask
    for name in unittest.defaultTestLoader.getTestCaseNames(_ReplayExamples):
        case = _ReplayExamples(name)
        case.debug()  # propagate model and protocol decoder failures to cocotb
        for index, run in enumerate(case.runs):
            label = f"{name}[{index}]"
            start = await load_banks(dut, run.images, start_clock=(scenarios == 0))
            assert start == run.run_cycle, f"{label} load took {start} clocks, expected {run.run_cycle}"
            for step, (ui, uio, expected) in enumerate(run.edges):
                dut.ui_in.value = ui
                dut.uio_in.value = uio
                await FallingEdge(dut.clk)
                actual = tuple(int(signal.value) for signal in signals)
                assert actual == expected, (
                    f"{label} edge {step}, UI={ui:#04x} UIO={uio:#04x}, "
                    f"(UO, UIO, OE, run mask) RTL {actual} != model {expected}"
                )
            assert int(dut.u_core.halted.value), f"{label} engine 0 did not halt"
            if 2 in run.images:
                assert int(dut.u_eng2_core.halted.value), f"{label} engine 2 did not halt"
            scenarios += 1
            edges += len(run.edges)
    assert scenarios, "no S.6 firmware scenarios collected"
    dut._log.info("Matched %d firmware scenarios across %d run edges", scenarios, edges)
