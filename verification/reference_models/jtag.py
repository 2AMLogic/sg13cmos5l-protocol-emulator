"""Independent IEEE 1149.1 JTAG TAP reference model (issue #859).

Written directly from the IEEE Std 1149.1 Test Access Port and Boundary-Scan
Architecture state machine and mandatory register rules, with zero imports or
derivation from `rtl/`, `firmware/`, or any bench:

* **16-state TAP controller**: transitions strictly on rising `TCK` edges as a
  function of `TMS` alone. Five consecutive `TCK` rising edges with `TMS = 1`
  force `Test-Logic-Reset` from any starting state.
* **Instruction Register (`IR`)**: configurable `ir_length >= 2`. In
  `Capture-IR` (rising `TCK` edge leaving `Capture-IR`), `ir_shift` loads a
  fixed pattern whose two least-significant bits are binary `01` (mandatory in
  IEEE 1149.1 so scan-chain integrity is observable). In `Shift-IR` (rising
  `TCK` edge leaving `Shift-IR`), `ir_shift` shifts one bit toward `TDO` (LSB
  first) and shifts `TDI` into bit `ir_length - 1`. On the falling `TCK` edge
  in `Update-IR`, `ir_latched` updates from `ir_shift`. On the falling `TCK`
  edge in `Test-Logic-Reset`, `ir_latched` initializes to `IDCODE` (when
  `idcode` is implemented) or `BYPASS` (all ones, `(1 << ir_length) - 1`).
* **Data Registers (`DR`)**:
  - `IDCODE` (32 bits, bit 0 mandatory `1`): captures the 32-bit `idcode` on
    the rising `TCK` edge in `Capture-DR` and shifts LSB first on rising `TCK`
    edges in `Shift-DR`.
  - `BYPASS` (mandatory all-ones `IR` opcode, 1-bit shift stage): captures `0`
    on the rising `TCK` edge in `Capture-DR` and shifts `TDI` through a single
    flip-flop on rising `TCK` edges in `Shift-DR` (1-`TCK` delay).
* **`TDO` timing and tri-state discipline**: `TDO` (`self.tdo` / `self.drive`)
  changes *only* on falling `TCK` edges. Outside `Shift-IR` and `Shift-DR`,
  `TDO` is high-impedance (`None`), disabling on the falling `TCK` edge after
  exiting `Shift-*` into `Exit1-*`. A controller must therefore sample `TDO`
  in the `TCK`-low window before the rising `TCK` edge; sampling after the
  falling `TCK` edge observes the *next* shifted bit (or tri-state on the
  final bit).
* **Protocol hygiene grading**: records violations if a scan begins before
  `>= 5` consecutive `TMS = 1` reset clocks (`tms-reset-short`, when
  `require_tms_reset=True`), if `TMS` or `TDI` changes at a rising edge
  (`tms-zero-setup`, `tdi-zero-setup`) or later while `TCK` is high
  (`tms-change-while-high`, `tdi-change-while-high`), if the controller drives
  the target-owned `TDO` pad (`tdo-driven-by-controller`), or if `finish()` is
  called outside `Run-Test/Idle` (`not-in-run-test-idle`) or with `TCK` left
  high (`tck-stopped-high`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

TEST_LOGIC_RESET = "Test-Logic-Reset"
RUN_TEST_IDLE = "Run-Test/Idle"
SELECT_DR_SCAN = "Select-DR-Scan"
CAPTURE_DR = "Capture-DR"
SHIFT_DR = "Shift-DR"
EXIT1_DR = "Exit1-DR"
PAUSE_DR = "Pause-DR"
EXIT2_DR = "Exit2-DR"
UPDATE_DR = "Update-DR"
SELECT_IR_SCAN = "Select-IR-Scan"
CAPTURE_IR = "Capture-IR"
SHIFT_IR = "Shift-IR"
EXIT1_IR = "Exit1-IR"
PAUSE_IR = "Pause-IR"
EXIT2_IR = "Exit2-IR"
UPDATE_IR = "Update-IR"

ALL_STATES: Tuple[str, ...] = (
    TEST_LOGIC_RESET,
    RUN_TEST_IDLE,
    SELECT_DR_SCAN,
    CAPTURE_DR,
    SHIFT_DR,
    EXIT1_DR,
    PAUSE_DR,
    EXIT2_DR,
    UPDATE_DR,
    SELECT_IR_SCAN,
    CAPTURE_IR,
    SHIFT_IR,
    EXIT1_IR,
    PAUSE_IR,
    EXIT2_IR,
    UPDATE_IR,
)

#: IEEE Std 1149.1 TAP state transition table: state -> (next_tms_0, next_tms_1).
NEXT_STATE: Dict[str, Tuple[str, str]] = {
    TEST_LOGIC_RESET: (RUN_TEST_IDLE, TEST_LOGIC_RESET),
    RUN_TEST_IDLE: (RUN_TEST_IDLE, SELECT_DR_SCAN),
    SELECT_DR_SCAN: (CAPTURE_DR, SELECT_IR_SCAN),
    CAPTURE_DR: (SHIFT_DR, EXIT1_DR),
    SHIFT_DR: (SHIFT_DR, EXIT1_DR),
    EXIT1_DR: (PAUSE_DR, UPDATE_DR),
    PAUSE_DR: (PAUSE_DR, EXIT2_DR),
    EXIT2_DR: (SHIFT_DR, UPDATE_DR),
    UPDATE_DR: (RUN_TEST_IDLE, SELECT_DR_SCAN),
    SELECT_IR_SCAN: (CAPTURE_IR, TEST_LOGIC_RESET),
    CAPTURE_IR: (SHIFT_IR, EXIT1_IR),
    SHIFT_IR: (SHIFT_IR, EXIT1_IR),
    EXIT1_IR: (PAUSE_IR, UPDATE_IR),
    PAUSE_IR: (PAUSE_IR, EXIT2_IR),
    EXIT2_IR: (SHIFT_IR, UPDATE_IR),
    UPDATE_IR: (RUN_TEST_IDLE, SELECT_DR_SCAN),
}

#: Mandatory synchronous reset length without TRST*: 5 TCK rises with TMS=1.
TMS_RESET_MIN_CLOCKS = 5
#: One core cycle at target-spec row 4's unconfirmed 50 MHz target clock.
NS_PER_CYCLE = 20.0


@dataclass
class Violation:
    t: float
    kind: str
    detail: str

    def __str__(self) -> str:
        return f"{self.t:.0f} ns: {self.kind}: {self.detail}"


@dataclass
class ScanRecord:
    """One captured/shifted IR or DR scan transaction."""

    kind: str  # "IR" or "DR"
    instruction: str  # "IR", "IDCODE", or "BYPASS"
    captured: int
    length: int
    tdi_bits: List[int] = field(default_factory=list)  # wire order (LSB first)
    tdo_bits: List[int] = field(default_factory=list)  # wire order (LSB first)
    shifted_in: int = 0
    shifted_out: int = 0
    updated: bool = False


class JtagTap:
    """Interactive IEEE 1149.1 TAP target model and protocol waveform grader."""

    def __init__(
        self,
        *,
        ir_length: int = 5,
        idcode: Optional[int] = 0x4BA00477,
        ir_capture: Optional[int] = None,
        idcode_ir: Optional[int] = None,
        initial_state: str = TEST_LOGIC_RESET,
        require_tms_reset: bool = True,
    ):
        if ir_length < 2:
            raise ValueError(
                f"ir_length={ir_length} must be >= 2 (IEEE 1149.1 requires "
                "the two LSBs of IR capture to load binary 01)"
            )
        ir_mask = (1 << ir_length) - 1
        cap = 0x01 if ir_capture is None else ir_capture
        if not (0 <= cap <= ir_mask) or (cap & 0b11) != 0b01:
            raise ValueError(
                f"ir_capture={cap:#x} invalid for ir_length={ir_length}; "
                "lowest two bits must be binary 01"
            )
        if idcode is not None:
            if not (0 <= idcode <= 0xFFFFFFFF) or (idcode & 1) != 1:
                raise ValueError(
                    f"idcode={idcode:#010x} invalid; IEEE 1149.1 IDCODE is "
                    "32 bits with mandatory bit 0 == 1"
                )
        bypass_opcode = ir_mask
        default_idcode_ir = ir_mask - 1  # 0b11...10 (distinct from BYPASS & EXTEST=0)
        chosen_idcode_ir = default_idcode_ir if idcode_ir is None else idcode_ir
        if not (0 <= chosen_idcode_ir <= ir_mask) or chosen_idcode_ir == bypass_opcode:
            raise ValueError(
                f"idcode_ir={chosen_idcode_ir:#x} invalid for ir_length={ir_length} "
                "(must fit in IR and not collide with all-ones BYPASS)"
            )
        if initial_state not in NEXT_STATE:
            raise ValueError(f"unknown TAP state {initial_state!r}")

        self.ir_length: int = ir_length
        self.ir_mask: int = ir_mask
        self.ir_capture: int = cap
        self.idcode: Optional[int] = idcode
        self.bypass_ir: int = bypass_opcode
        self.idcode_ir: int = chosen_idcode_ir
        self.require_tms_reset: bool = require_tms_reset

        self.state: str = initial_state
        self.ir_latched: int = (
            (self.idcode_ir if self.idcode is not None else self.bypass_ir)
            if initial_state == TEST_LOGIC_RESET
            else self.bypass_ir
        )
        self.ir_shift: int = 0
        self.dr_shift: int = 0
        self.dr_latched: int = 0
        self.tdo: Optional[int] = None

        self.violations: List[Violation] = []
        self.scans: List[ScanRecord] = []
        self.ir_updates: List[int] = []
        self.dr_updates: List[Tuple[str, int]] = []
        #: (pre_state, post_state, tms, tdi, tdo_before_rise) per TCK rising edge
        self.wire: List[Tuple[str, str, int, int, Optional[int]]] = []
        self.rise_count: int = 0
        self.fall_count: int = 0
        self.max_tms_high_run: int = 0
        self.reset_completed: bool = False

        #: Overall and per-state TCK high/low pulse widths in ns: state -> [min, max]
        self.high_widths_ns: Dict[str, List[float]] = {}
        self.low_widths_ns: Dict[str, List[float]] = {}
        self.overall_high_ns: Optional[List[float]] = None
        self.overall_low_ns: Optional[List[float]] = None

        self._tms_high_run: int = 0
        self._open_ir_scan: Optional[ScanRecord] = None
        self._open_dr_scan: Optional[ScanRecord] = None
        self._last_tck: Optional[int] = None
        self._last_tms: Optional[int] = None
        self._last_tdi: Optional[int] = None
        self._input_changed_at: Dict[str, float] = {}
        self._rise_t: Optional[float] = None
        self._fall_t: Optional[float] = None
        self._state_at_rise: Optional[str] = None
        self._state_at_fall: Optional[str] = None
        self._flagged_short_reset: bool = False
        self._flagged_tdo_driven: bool = False
        self._flagged_not_driven: bool = False

    @property
    def drive(self) -> Optional[int]:
        """Alias matching `SwdTarget.drive`: `None` when tri-stated, else 0/1."""
        return self.tdo

    @property
    def active_instruction(self) -> str:
        if self.ir_latched == self.bypass_ir:
            return "BYPASS"
        if self.idcode is not None and self.ir_latched == self.idcode_ir:
            return "IDCODE"
        return "BYPASS"

    @property
    def active_dr_length(self) -> int:
        return 32 if self.active_instruction == "IDCODE" else 1

    def _v(self, t: float, kind: str, detail: str) -> None:
        self.violations.append(Violation(t, kind, detail))

    def _record_width(self, state_key: str, width_ns: float, *, high: bool) -> None:
        table = self.high_widths_ns if high else self.low_widths_ns
        entry = table.setdefault(state_key, [width_ns, width_ns])
        entry[0] = min(entry[0], width_ns)
        entry[1] = max(entry[1], width_ns)
        if high:
            if self.overall_high_ns is None:
                self.overall_high_ns = [width_ns, width_ns]
            else:
                self.overall_high_ns[0] = min(self.overall_high_ns[0], width_ns)
                self.overall_high_ns[1] = max(self.overall_high_ns[1], width_ns)
        else:
            if self.overall_low_ns is None:
                self.overall_low_ns = [width_ns, width_ns]
            else:
                self.overall_low_ns[0] = min(self.overall_low_ns[0], width_ns)
                self.overall_low_ns[1] = max(self.overall_low_ns[1], width_ns)

    def on_pad(
        self,
        t: float,
        tck: int,
        tms: int,
        tdi: int,
        *,
        tck_host_oe: bool = True,
        tms_host_oe: bool = True,
        tdi_host_oe: bool = True,
        tdo_host_oe: bool = False,
    ) -> None:
        """Process one settled pad observation at time `t` (nanoseconds)."""
        tck_b = int(tck) & 1
        tms_b = int(tms) & 1
        tdi_b = int(tdi) & 1

        if tdo_host_oe and not self._flagged_tdo_driven:
            self._flagged_tdo_driven = True
            self._v(
                t,
                "tdo-driven-by-controller",
                "controller enabled output driver on TDO (uio[2] is a TAP output)",
            )

        rising = tck_b == 1 and self._last_tck == 0
        if rising:
            self._rise_t = t
            if not (tck_host_oe and tms_host_oe and tdi_host_oe) and not self._flagged_not_driven:
                self._flagged_not_driven = True
                self._v(
                    t,
                    "controller-outputs-not-driven",
                    "TCK rose while one or more of TCK/TMS/TDI were not driven",
                )
            if self._fall_t is not None and self._state_at_fall is not None:
                self._record_width(self._state_at_fall, t - self._fall_t, high=False)
            self._state_at_rise = self.state
            self._on_rise(t, tms_b, tdi_b)
        elif tck_b == 0 and self._last_tck == 1:
            if self._rise_t is not None and self._state_at_rise is not None:
                self._record_width(self._state_at_rise, t - self._rise_t, high=True)
            self._fall_t = t
            self._state_at_fall = self.state
            self._on_fall(t)

        # The routed log can report data and clock in either order at one
        # timestamp. Check on a rise and on an input change using pad times.
        for pin, level, previous in (("tms", tms_b, self._last_tms), ("tdi", tdi_b, self._last_tdi)):
            changed = previous is not None and level != previous
            if changed:
                self._input_changed_at[pin] = t
            if tck_b and (rising or changed):
                if self._input_changed_at.get(pin) == self._rise_t == t:
                    self._v(t, f"{pin}-zero-setup", f"{pin.upper()} changed at the TCK rising edge")
                elif changed:
                    self._v(t, f"{pin}-change-while-high", f"{pin.upper()} changed while TCK was high")

        self._last_tck = tck_b
        self._last_tms = tms_b
        self._last_tdi = tdi_b

    def _on_rise(self, t: float, tms: int, tdi: int) -> None:
        self.rise_count += 1
        pre_state = self.state
        tdo_before = self.tdo

        if tms == 1:
            self._tms_high_run += 1
            if self._tms_high_run > self.max_tms_high_run:
                self.max_tms_high_run = self._tms_high_run
            if self._tms_high_run >= TMS_RESET_MIN_CLOCKS:
                self.reset_completed = True
        else:
            self._tms_high_run = 0

        if (
            self.require_tms_reset
            and not self.reset_completed
            and not self._flagged_short_reset
            and pre_state in (SELECT_DR_SCAN, SELECT_IR_SCAN)
            and tms == 0
        ):
            self._flagged_short_reset = True
            self._v(
                t,
                "tms-reset-short",
                f"entered scan from {pre_state} after at most "
                f"{self.max_tms_high_run} consecutive TMS=1 clock(s); "
                f"IEEE 1149.1 requires >= {TMS_RESET_MIN_CLOCKS}",
            )

        if pre_state == CAPTURE_IR:
            self.ir_shift = self.ir_capture
            self._open_ir_scan = ScanRecord(
                kind="IR",
                instruction="IR",
                captured=self.ir_capture,
                length=self.ir_length,
            )
        elif pre_state == SHIFT_IR:
            out_bit = self.ir_shift & 1
            if self._open_ir_scan is not None:
                self._open_ir_scan.tdo_bits.append(out_bit)
                self._open_ir_scan.tdi_bits.append(tdi)
            self.ir_shift = ((tdi & 1) << (self.ir_length - 1)) | (self.ir_shift >> 1)
        elif pre_state == CAPTURE_DR:
            inst = self.active_instruction
            dr_len = self.active_dr_length
            cap = self.idcode if (inst == "IDCODE" and self.idcode is not None) else 0
            self.dr_shift = cap
            self._open_dr_scan = ScanRecord(
                kind="DR",
                instruction=inst,
                captured=cap,
                length=dr_len,
            )
        elif pre_state == SHIFT_DR:
            dr_len = (
                self._open_dr_scan.length
                if self._open_dr_scan is not None
                else self.active_dr_length
            )
            out_bit = self.dr_shift & 1
            if self._open_dr_scan is not None:
                self._open_dr_scan.tdo_bits.append(out_bit)
                self._open_dr_scan.tdi_bits.append(tdi)
            if dr_len == 1:
                self.dr_shift = tdi & 1
            else:
                self.dr_shift = ((tdi & 1) << (dr_len - 1)) | (self.dr_shift >> 1)

        post_state = NEXT_STATE[pre_state][tms]
        self.state = post_state
        self.wire.append((pre_state, post_state, tms, tdi, tdo_before))

    def _on_fall(self, _t: float) -> None:
        self.fall_count += 1
        st = self.state

        if st == TEST_LOGIC_RESET:
            self.ir_latched = (
                self.idcode_ir if self.idcode is not None else self.bypass_ir
            )
            self._open_ir_scan = None
            self._open_dr_scan = None
        elif st == UPDATE_IR:
            self.ir_latched = self.ir_shift & self.ir_mask
            self.ir_updates.append(self.ir_latched)
            if self._open_ir_scan is not None:
                scan = self._open_ir_scan
                scan.shifted_in = self.ir_latched
                scan.shifted_out = sum(
                    b << i for i, b in enumerate(scan.tdo_bits[: scan.length])
                )
                scan.updated = True
                self.scans.append(scan)
                self._open_ir_scan = None
        elif st == UPDATE_DR:
            self.dr_latched = self.dr_shift
            self.dr_updates.append((self.active_instruction, self.dr_latched))
            if self._open_dr_scan is not None:
                scan = self._open_dr_scan
                scan.shifted_in = self.dr_latched
                scan.shifted_out = sum(
                    b << i for i, b in enumerate(scan.tdo_bits[: scan.length])
                )
                scan.updated = True
                self.scans.append(scan)
                self._open_dr_scan = None

        if st == SHIFT_IR:
            self.tdo = self.ir_shift & 1
        elif st == SHIFT_DR:
            self.tdo = self.dr_shift & 1
        else:
            self.tdo = None

    def finish(self, t_end: float, *, require_idle: bool = True) -> None:
        """Final end-of-run checks once the controller halts."""
        if require_idle and self.state != RUN_TEST_IDLE:
            self._v(
                t_end,
                "not-in-run-test-idle",
                f"controller halted in {self.state}, expected {RUN_TEST_IDLE}",
            )
        if self._last_tck == 1:
            self._v(
                t_end,
                "tck-stopped-high",
                "controller stopped with TCK high instead of resting TCK low",
            )

    def report(self) -> dict:
        def cyc_map(table: Dict[str, List[float]]) -> Dict[str, Tuple[float, float]]:
            return {
                k: (round(lo / NS_PER_CYCLE, 1), round(hi / NS_PER_CYCLE, 1))
                for k, (lo, hi) in sorted(table.items())
            }

        overall_hi_cyc = (
            (
                round(self.overall_high_ns[0] / NS_PER_CYCLE, 1),
                round(self.overall_high_ns[1] / NS_PER_CYCLE, 1),
            )
            if self.overall_high_ns is not None
            else None
        )
        overall_lo_cyc = (
            (
                round(self.overall_low_ns[0] / NS_PER_CYCLE, 1),
                round(self.overall_low_ns[1] / NS_PER_CYCLE, 1),
            )
            if self.overall_low_ns is not None
            else None
        )
        return {
            "state": self.state,
            "ir_length": self.ir_length,
            "active_instruction": self.active_instruction,
            "ir_latched": self.ir_latched,
            "reset_completed": self.reset_completed,
            "max_tms_high_run": self.max_tms_high_run,
            "rises": self.rise_count,
            "falls": self.fall_count,
            "tck_high_cycles_overall": overall_hi_cyc,
            "tck_low_cycles_overall": overall_lo_cyc,
            "tck_high_cycles": cyc_map(self.high_widths_ns),
            "tck_low_cycles": cyc_map(self.low_widths_ns),
            "scans": [
                {
                    "kind": s.kind,
                    "instruction": s.instruction,
                    "captured": s.captured,
                    "length": s.length,
                    "bits": len(s.tdo_bits),
                    "shifted_in": s.shifted_in,
                    "shifted_out": s.shifted_out,
                    "updated": s.updated,
                }
                for s in self.scans
            ],
            "violations": [str(v) for v in self.violations],
        }


def assert_bypass_load(tap: JtagTap, scan_bits: int) -> None:
    """Check the controller's single all-ones IR scan, including excess bits on short TAPs."""
    ir_scans = [scan.tdi_bits for scan in tap.scans if scan.kind == "IR"]
    assert ir_scans == [[1] * scan_bits], f"BYPASS Shift-IR TDI bits: {ir_scans}"
    assert tap.ir_updates == [tap.bypass_ir] and tap.ir_latched == tap.bypass_ir, (
        f"BYPASS Update-IR: latched {tap.ir_latched:#x}, expected {tap.bypass_ir:#x}"
    )
