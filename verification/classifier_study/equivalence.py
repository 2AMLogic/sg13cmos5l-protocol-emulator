"""Exhaustive firmware-to-model update-step equivalence checker (issue #917).

Compares every declared update step (or independent sub-step) of an exported
firmware image against the exported quantised integer model across **every**
quantised input and state combination, executing the real assembled words and
packed tables on `verification/reference_models/isa.py::Machine`.

Important scope statement (Curator notes on #917):
- This checker executes against `verification/reference_models/isa.py::Machine`
  (the cycle-accurate ISA reference model), NOT against the Verilog RTL under
  cocotb/Icarus.
- Enumeration is strictly exhaustive.  If any declared step's input x state
  domain exceeds `max_combinations`, `EquivalenceLimitError` is raised; the
  checker never samples.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import Dict, List, Mapping, Sequence, Tuple

import classifier_study  # noqa: F401
from classifier_study.export import FirmwareArtifact, SubStepSpec
from reference_models import isa  # noqa: E402

TARGET_DESCRIPTION = "verification/reference_models/isa.py::Machine (ISA model, not RTL)"
DEFAULT_MAX_COMBINATIONS = 250_000


class EquivalenceError(Exception):
    """Base error for exhaustive equivalence checking."""


class EquivalenceLimitError(EquivalenceError):
    """Raised when exhaustive enumeration would exceed `max_combinations`."""


class EquivalenceFailure(EquivalenceError):
    """Raised when firmware on `isa.py::Machine` disagrees with the model."""

    def __init__(
        self,
        *,
        step_name: str,
        inputs: Mapping[str, int],
        state: Mapping[str, int],
        expected: object,
        actual: object,
        combinations_checked: int,
    ):
        super().__init__(
            f"substep {step_name!r} diverged after {combinations_checked} combination(s) "
            f"at inputs={dict(inputs)}, state={dict(state)}: "
            f"model expected {expected!r}, firmware on isa.py produced {actual!r}"
        )
        self.step_name = step_name
        self.inputs = dict(inputs)
        self.state = dict(state)
        self.expected = expected
        self.actual = actual
        self.combinations_checked = combinations_checked


@dataclass(frozen=True)
class SubStepReport:
    name: str
    section_name: str
    start_addr: int
    stop_addr: int
    combinations: int
    max_cycles_observed: int

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "section_name": self.section_name,
            "start_addr": self.start_addr,
            "stop_addr": self.stop_addr,
            "combinations": self.combinations,
            "max_cycles_observed": self.max_cycles_observed,
        }


@dataclass(frozen=True)
class EquivalenceReport:
    passed: bool
    target: str
    combinations_checked: int
    substeps: Tuple[SubStepReport, ...]

    def to_dict(self) -> dict:
        return {
            "checked": True,
            "passed": self.passed,
            "target": self.target,
            "combinations_checked": self.combinations_checked,
            "substeps": [s.to_dict() for s in self.substeps],
        }


def _domain_size(domain: Mapping[str, Sequence[int]], label: str, step_name: str) -> int:
    if not domain:
        raise EquivalenceError(f"substep {step_name!r} declares an empty {label} mapping")
    sizes = []
    for key, values in domain.items():
        if not values:
            raise EquivalenceError(
                f"substep {step_name!r} declares no values for {label} key {key!r}"
            )
        sizes.append(len(values))
    return math.prod(sizes)


def _iter_domain(domain: Mapping[str, Sequence[int]]):
    keys = tuple(domain.keys())
    value_lists = [tuple(domain[k]) for k in keys]
    for combo in itertools.product(*value_lists):
        yield dict(zip(keys, combo))


def _reset_machine_from_template(
    m: isa.Machine,
    base_pm: Dict[int, int],
    base_crc: int,
    start_addr: int,
) -> None:
    """Restore `m` to a clean primed state at `start_addr` without re-running bit-by-bit CRC."""
    m.pm = dict(base_pm)
    m.regs = [0, 0, 0, 0]
    m.z = 0
    m.c = 0
    m.c_src = None
    m.c_src_log = [None, None]
    m.pc = start_addr
    m.halted = False
    m.uo = 0
    m.uio = 0
    m.uio_dir = 0
    m.uio_od = 0
    m.pm_addr = 0
    m.pm_hi = 0
    m.pm_lo = 0
    m.crc = base_crc
    m.crc_wm1 = m.crc_refl = m.crc_inv = m.crc_ptr = 0
    m.crc_poly = m.crc_state = 0
    m.line_cfg = m.line_lvl = m.line_prev = m.line_cnt = m.line_stuf = 0
    m.eng_id = 0
    m.eng_run_mask = 0x1
    m.cfg_target_eng = 0
    m.uo_masks = [0xFF, 0x00, 0x00, 0x00]
    m.uio_masks = [0xFF, 0x00, 0x00, 0x00]
    m.mbox_data = [0x00, 0x00, 0x00, 0x00]
    m.mbox_valid = 0x0
    m.mbox_dest = [1, 2, 3, 0]
    m.sec_crc = [0, 0, 0, 0]
    m.sec_pm = [{}, {}, {}, {}]
    m.ext = isa.Extension()
    m.ext.clock()
    m._ext_ops = []
    m.primed = True
    m.edge = 1
    m._remaining = 0
    m._pending = None
    m.events = []


def check_equivalence(
    firmware: FirmwareArtifact,
    *,
    max_combinations: int = DEFAULT_MAX_COMBINATIONS,
) -> EquivalenceReport:
    """Exhaustively compare every declared sub-step on `isa.py::Machine`."""
    if isinstance(max_combinations, bool) or not isinstance(max_combinations, int) or max_combinations < 1:
        raise ValueError(f"max_combinations must be a positive integer, got {max_combinations!r}")
    if not firmware.word_count.deployable or firmware.image is None:
        raise EquivalenceError(
            "cannot run ISA equivalence on a non-deployable (> 256-word) modelled artifact"
        )
    if not firmware.substeps:
        raise EquivalenceError("firmware declares no update sub-steps to check")

    # Compute exact total combinations up front; refuse rather than sampling.
    planned_per_step: List[Tuple[SubStepSpec, int, int, int]] = []
    total_planned = 0
    for spec in firmware.substeps:
        if spec.section_name not in firmware.sections:
            raise EquivalenceError(
                f"substep {spec.name!r} cites missing .cyclesec {spec.section_name!r}"
            )
        start_addr, stop_addr = firmware.sections[spec.section_name]
        n_in = _domain_size(spec.input_domain, "input_domain", spec.name)
        n_st = _domain_size(spec.state_domain, "state_domain", spec.name)
        step_combos = n_in * n_st
        total_planned += step_combos
        if total_planned > max_combinations:
            raise EquivalenceLimitError(
                f"exhaustive check needs at least {total_planned} combinations "
                f"(exceeding max_combinations={max_combinations}); refusing to sample"
            )
        planned_per_step.append((spec, start_addr, stop_addr, step_combos))

    machine = isa.Machine(firmware.image)
    base_pm = dict(machine.pm)
    base_crc = machine.crc

    checked = 0
    reports: List[SubStepReport] = []
    for spec, start_addr, stop_addr, step_combos in planned_per_step:
        max_cycles = 0
        for state in _iter_domain(spec.state_domain):
            for inputs in _iter_domain(spec.input_domain):
                _reset_machine_from_template(machine, base_pm, base_crc, start_addr)
                ui_in, uio_in = spec.configure_machine(machine, inputs, state)
                cycles = 0
                while not machine.halted and machine.pc != stop_addr:
                    if cycles >= spec.max_step_cycles:
                        raise EquivalenceError(
                            f"substep {spec.name!r} did not reach stop_addr={stop_addr:#04x} "
                            f"within {spec.max_step_cycles} cycles at inputs={inputs}, state={state}"
                        )
                    machine.step(ui_in=ui_in, uio_in=uio_in)
                    cycles += 1
                if cycles > max_cycles:
                    max_cycles = cycles
                checked += 1
                actual = spec.extract_machine(machine, inputs, state)
                expected = spec.reference_step(inputs, state)
                if actual != expected:
                    raise EquivalenceFailure(
                        step_name=spec.name,
                        inputs=inputs,
                        state=state,
                        expected=expected,
                        actual=actual,
                        combinations_checked=checked,
                    )
        reports.append(
            SubStepReport(
                name=spec.name,
                section_name=spec.section_name,
                start_addr=start_addr,
                stop_addr=stop_addr,
                combinations=step_combos,
                max_cycles_observed=max_cycles,
            )
        )

    return EquivalenceReport(
        passed=True,
        target=TARGET_DESCRIPTION,
        combinations_checked=checked,
        substeps=tuple(reports),
    )
