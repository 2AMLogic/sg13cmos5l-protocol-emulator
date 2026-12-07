# Work Log Archive — 2026-10

Sections moved byte-for-byte from [WORK_LOG.md](../WORK_LOG.md) by `loom-daemon work-docs archive`.

### 2026-10-07

- **PR #80**: chore: delete retired direct-Yosys synthesis stopgap
- **Issue #32** (closed): Remove flow/run_synthesize_direct_yosys.py (retired stopgap) and its stale doc references

### 2026-10-04

- **Issue #23** (closed): Firmware: UART, SPI and I2C programs from DR 0001's cycle-budget sketches (target-spec rows 1, 10, 11, 12)

### 2026-10-03

- **PR #79**: spec: propose DR 0008 for silicon-true open-drain uio_oe wiring
- **Issue #75** (closed): Pin-plan decision record: silicon-true open-drain SCL/SDA needs uio_oe wiring (DR 0001's flagged open question, surfaced by the I2C firmware)

### 2026-10-02

- **PR #78**: spec: propose DR 0007 — row 4's corner set under the 3-corner macro
- **PR #77**: feat: add four-mode SPI controller firmware and its DUT-facing bench
- **PR #76**: feat: add bit-banged I2C controller firmware for both speed grades and its DUT-facing bench
- **PR #74**: feat: bit-banged 8N1 UART TX firmware with reference-model-graded bench
- **PR #70**: evidence: row-4 timing on the LibreLane leg (partial: 3 of 6 corners)
- **Issue #73** (closed): Firmware: I2C program(s) + DUT-facing bench for row 1/12, Standard+Fast mode (part of #23)
- **Issue #72** (closed): Firmware: SPI program(s) + DUT-facing bench for row 1/11, all four modes (part of #23)
- **Issue #71** (closed): Firmware: UART program + DUT-facing bench for row 1/10 (part of #23)
- **Issue #69** (closed): Decision record needed: target-spec row 4's corner-set bar is unreachable by construction for the macro-backed design (3 characterized corners vs 6 declared)

### 2026-10-01

- **PR #68**: docs(records): klt drc/extract/lvs against the LibreLane routed GDS; manifest items 3/4 cited
- **PR #67**: fix: stop SHF from erasing the lint's governing-flag record
- **PR #64**: fix(librelane): bridge the SRAM macro's Metal4-only power pins with a same-layer PDN
- **PR #63**: chore: drop unused pytest pin from test requirements
- **PR #61**: ci: drop the dead workflow_dispatch trigger from the ratification gate
- **Issue #66** (closed): Remove asm.py's dead FLAG_SETTING_OPS and the SHF flag-setter branch: SHF writes C only, and that branch silences the data-dependent-latency lint
- **Issue #65** (closed): T1 items 3/4: run klt drc/extract/lvs against the LibreLane-produced macro-backed GDS (#60 unblocked this, klayout-tools#2635 does not block it)
- **Issue #62** (closed): Remove unused pytest dependency from test/requirements.txt
- **Issue #60** (closed): LibreLane: PDN cannot reach the SRAM macro's Metal4-only power pins — gds blocked at OpenROAD.GeneratePDN
- **Issue #51** (closed): ratification-gate.yml's workflow_dispatch trigger is dead: job condition excludes it

