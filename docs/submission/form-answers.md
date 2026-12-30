# Competition submission form packet

Status: **prepared 2026-12-24** against the live **Jane Street Protocol Emulator
ASIC Competition — Submission Form**
(<https://docs.google.com/forms/d/e/1FAIpQLSedL7exSkltl9oOoXaoSXMcSUmv0WwTRk4mNAC9xCSn_HaEyQ/viewform>,
deadline **2027-01-18 23:59 AoE**; re-submitting updates the entry and only the
latest submission is judged). Linked from
[`docs/submission/README.md`](README.md).

Every fenced block inside `<!-- form-answer:Q<n>:begin -->` /
`<!-- form-answer:Q<n>:end -->` markers is mechanically checked in
`npm run lint` by [`scripts/check_submission_form.py`](../../scripts/check_submission_form.py)
(unit-tested by [`scripts/test_check_submission_form.py`](../../scripts/test_check_submission_form.py)):

- **`Q12`–`Q16` inline word budget**: each answer is non-empty, has **`<= 100`**
  whitespace-delimited words (the binding limit), and matches the live Google
  Form validation regex `^\s*\S+(\s+\S+){0,102}\s*$`.
- **Working-tree path integrity**: every relative Markdown link, every
  `github.com/2AMLogic/sg13cmos5l-protocol-emulator/(blob|tree)/<ref>/<path>`
  URL, and every repository-relative path cited in prose or inside a copy-paste
  answer resolves to an existing file or directory in this checkout.
- **Template flow & license audit**: every key in [`src/config.json`](../../src/config.json)
  that deviates from `TinyTapeout/ttihp-verilog-template` (`cmos5l` branch) is
  disclosed in `Q28`/`Q31`, and `Q29` discloses [`LICENSE`](../../LICENSE),
  [`site/vendor/three/LICENSE`](../../site/vendor/three/LICENSE), and the
  Apache-2.0 `tt_2am_owl_emblem` files with a trademark reservation in
  [`art/owl/NOTICE`](../../art/owl/NOTICE) (operator decision #992).

The `Q<n>` numbers below match the live Google Form's 37 item positions
(section headers `Q1`, `Q7`, `Q11`, `Q18`, `Q20`, `Q22`, `Q25`, `Q27`, and `Q32`
included). Conditional sections `Q22`–`Q26` apply only when `Q19` is not
`"Yes, built on GitHub Actions"` and are skipped by the form.

---

## Operator pre-submission checklist (refreshing `Q10`, `Q21`, `Q29`, and `Q37`)

A committed file cannot contain its own commit SHA (`Q10`) or that commit's
GitHub Actions run URL (`Q21`). At submission time:

1. **Confirm the `#992` licensing decision before checking `Q37`.**
   The `tt_2am_owl_emblem` files are Apache-2.0 with the trademark reserved
   ([`art/owl/NOTICE`](../../art/owl/NOTICE), [`art/README.md`](../../art/README.md)),
   for Tiny Tapeout Terms §4.1 (<https://tinytapeout.com/terms/>). Check `Q29`
   again if the organizers' reply asks for anything different.
2. **Pick the judged `main` commit SHA or release tag (`Q10`) and verify its
   passing `.github/workflows/gds.yaml` run (`Q21`).**
   - Baseline verified `main` reference as of `2026-12-24`: commit
     `c47f080b4b7e9d9b71f18cfdf2d58ad829c6f90c` with passing `gds.yaml` run
     <https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/51627773059>
     (`gds`, `precheck`, `gl_test`, and `viewer` all green).
   - To refresh `Q10` and `Q21` on a newer `main` commit or release tag:
     ```bash
     # 1. Inspect the latest completed gds.yaml runs on main:
     gh run list --workflow gds.yaml --branch main --limit 5 \
       --json databaseId,headSha,status,conclusion,url

     # 2. Confirm all four jobs (gds, precheck, gl_test, viewer) succeeded:
     gh run view <RUN_ID> --json jobs \
       --jq '.jobs[] | "\(.name): \(.conclusion)"'

     # 3. Optionally tag that exact main SHA for Q10 (or paste the 40-hex headSha):
     git tag -a submission-2027-01 -m "Competition submission snapshot" <HEAD_SHA>
     git push origin submission-2027-01
     ```
   - Paste `<HEAD_SHA>` (or tag name) into `Q10` and the matching
     `https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/<RUN_ID>`
     URL into `Q21`. (If you paste immutable `blob/<HEAD_SHA>/...` links in
     `Q17` or `Q29`, replacing `/blob/main/` and `/tree/main/` with that same
     ref pins every link to the judged tree.)

---

## Section 1 (`Q1`): Team info *(operator-owned — do not invent personal data)*

### `Q2` — *"What's your team name?"* *(required, short text)*

Help text: *"If you're working alone, you can use your own name."*

<!-- form-answer:Q2:begin -->
```text
<OPERATOR_TEAM_NAME>
```
<!-- form-answer:Q2:end -->

### `Q3` — *"Who's the main contact for this entry?"* *(required, short text)*

<!-- form-answer:Q3:begin -->
```text
<OPERATOR_MAIN_CONTACT_FULL_NAME>
```
<!-- form-answer:Q3:end -->

### `Q4` — *"What email address should we use to reach you?"* *(required, email-validated)*

<!-- form-answer:Q4:begin -->
```text
<OPERATOR_CONTACT_EMAIL>
```
<!-- form-answer:Q4:end -->

### `Q5` — *"Who's on your team?"* *(required, paragraph)*

Help text: *"For each team member, including yourself, list: Name; Academic or
professional status (school, undergrad, grad, industry, etc.); Affiliation
(school or other); Personal website or LinkedIn (optional)."*

<!-- form-answer:Q5:begin -->
```text
<OPERATOR_TEAM_ROSTER: Name — Status — Affiliation — Optional Website/LinkedIn>
```
<!-- form-answer:Q5:end -->

### `Q6` — *"If selected, which country will you want your demo board shipped to?"* *(required, short text)*

<!-- form-answer:Q6:begin -->
```text
<OPERATOR_SHIPPING_COUNTRY>
```
<!-- form-answer:Q6:end -->

---

## Section 2 (`Q7`): Tapeout details

### `Q8` — *"What's your project called?"* *(required, short text)*

Matches `project.title` in [`info.yaml`](../../info.yaml).

<!-- form-answer:Q8:begin -->
```text
Protocol emulator ASIC (ISA core)
```
<!-- form-answer:Q8:end -->

### `Q9` — *"What's the URL of your public GitHub repo?"* *(required, short text)*

<!-- form-answer:Q9:begin -->
```text
https://github.com/2AMLogic/sg13cmos5l-protocol-emulator
```
<!-- form-answer:Q9:end -->

### `Q10` — *"Which commit SHA or release tag should we judge?"* *(required, short text — operator fills at submission time)*

Baseline verified `main` commit with a completed green `gds.yaml` run
([`51627773059`](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/51627773059)):
`c47f080b4b7e9d9b71f18cfdf2d58ad829c6f90c`. Replace the placeholder below with
the final `main` commit SHA (or signed release tag) whose passing `gds.yaml` run
is linked in `Q21`.

<!-- form-answer:Q10:begin -->
```text
<SUBMITTED_MAIN_COMMIT_SHA_OR_RELEASE_TAG>
```
<!-- form-answer:Q10:end -->

---

## Section 3 (`Q11`): Your chip *(inline answers; `Q12`–`Q16` strictly `<= 100` words)*

### `Q12` — *"What does your chip do, and what makes it unique? (max 100 words)"* *(required, regex `^\s*\S+(\s+\S+){0,102}\s*$`)*

<!-- form-answer:Q12:begin -->
```text
Four concurrent 16-opcode, 4-register deterministic-timing CPUs (rtl/protocol_core.v, DR 0027) on an 8x4 IHP SG13CMOS5L Tiny Tapeout die (1,724x711 um), each with a dedicated 256x16 foundry SRAM macro (1,024 words total) and zero fixed-function UART, SPI, I2C, USB, CAN, or Ethernet blocks in RTL. Every protocol is pure firmware. Uniquely, no instruction's cycle count ever depends on operand data, flags, or pin inputs (formally proved in Lean 4 and RTL), so exact pin-edge timing is computed statically from source. Disjoint pin masks and 1-cycle mailboxes isolate engines; Engine 0 (firmware/asm/supervisor.asm) hot-loads protocols from SPI flash (pre-silicon only).
```
<!-- form-answer:Q12:end -->

### `Q13` — *"Which protocols have you demonstrated? (max 100 words)"* *(required, regex `^\s*\S+(\s+\S+){0,102}\s*$`)*

Help text: *"What runs on the chip vs. the host? How can we try a new protocol
without changing the RTL? Point us to an example program or config that we can
edit, build and load."*

<!-- form-answer:Q13:begin -->
```text
Fifteen protocols run entirely on-chip as committed firmware/asm/ programs at 50 MHz (pre-silicon): UART TX/RX, SPI modes 0-3, I2C Std/Fast/stretch, WS2812 TX/RX, PS/2 device, ARM SWD probe, USB-LS TX, CAN 2.0A, 1-Wire, Modbus RTU, DMX512, DALI, MIDI TX/RX, NEC IR TX/RX, and I2S TX, plus 3-engine bridging, firmware/asm/supervisor.asm flash hot-loading, and 60 MHz 2-engine 10BASE-T TX (spec/decision-records/0029-10base-t-transmit-in-firmware.md, Proposed). The host only supplies 256-word images (2-wire serial, UART boot, or SPI flash); all framing, bit-timing, CRC, and NRZI/stuffing execute on-chip. Edit firmware/asm/demo_roundtrip.asm or use firmware/tools/proto_dsl.py, assemble via firmware/tools/asm.py, and load via firmware/tools/loadseq.py or firmware/tools/mkflash.py without changing RTL.
```
<!-- form-answer:Q13:end -->

### `Q14` — *"Which 2-3 capabilities are you most proud of? (max 100 words)"* *(required, regex `^\s*\S+(\s+\S+){0,102}\s*$`)*

Help text: *"For each, point us to a test or result at the submitted commit.
Tell us what you tested, under what conditions and what's still untested."*

<!-- form-answer:Q14:begin -->
```text
1) Live protocol following on two FPGA boards running the unmodified design: Board A switches protocol at random; Board B recognizes it, loads the matching program and replies: 1,024/1,024 unattended switches named, none wrong; CAN dropped twice, regained within 7 ms (verification/records/fpga-follow-demo/). 2) Protocols added after the ISA freeze (spec/isa-freeze.json): WS2812, PS/2, SWD, and 60 MHz 10BASE-T transmit (spec/decision-records/0029-10base-t-transmit-in-firmware.md, Proposed), all through 3-corner SDF (docs/silicon-assurance-audit.md). 3) Cycle-invariance proved down to routed gates (formal/verify_spine.py): 109 Lean 4 theorems, 47/47 LEC bundles. Untested: silicon, third-party devices, CAN transceivers, TT mux/pad skew, SRAM SDF arcs, slow-bus non-polling I2C (#821).
```
<!-- form-answer:Q14:end -->

### `Q15` — *"How did you verify your design? (max 100 words)"* *(required, regex `^\s*\S+(\s+\S+){0,102}\s*$`)*

Help text: *"Describe any unusual techniques and point us to instructions for
rerunning your tests."*

<!-- form-answer:Q15:begin -->
```text
Every protocol runs on the 4-engine RTL against an independent spec-derived oracle (verification/reference_models/), paired with fault-injected RTL, gate-level, and waveform mutants that oracles must reject. Unusual layers: 4-state (0/1/X/Z) 3-corner post-route SDF simulation across all 32 firmware/build/ images, 3 multi-engine workloads, 4 boot modes, and 10 async reset offsets (docs/silicon-assurance-audit.md); 156 ngspice-47 PSP103 3.3V pad/Pmod RC runs; RP2040/flash Digital Twin HIL (scripts/run_digital_twin_hil.py); formal proofs to routed gates (formal/verify_spine.py); and 50 MHz ECP5 boards (1,042/1,043 CAN frames acknowledged between boards; fpga/icepi_zero/README.md). No silicon yet. Rerun instructions: docs/submission/verification.md and manifests/evidence/testbenches.txt (npm run lint, scripts/run-rtl-benches.sh, python3 formal/verify_spine.py).
```
<!-- form-answer:Q15:end -->

### `Q16` — *"If you used AI tools, how did you convince yourself of the design's correctness and consistency with the spec? (max 100 words)"* *(required, regex `^\s*\S+(\s+\S+){0,102}\s*$`)*

Help text: *"For example, formal verification, testbenches, hardware testing,
etc."*

<!-- form-answer:Q16:begin -->
```text
AI agents authored RTL, firmware, proofs, benches, and docs under role-separated review (docs/submission/ai-use.md), so we relied on mechanical gates rather than agent prose: 1) Hash-pinned ISA freeze (spec/isa-freeze.json, scripts/check_isa_freeze.py) preventing silent hardware helpers, plus scripts/check_architecture.py checking docs against firmware/tools/asm.py and verification/reference_models/isa.py. 2) formal/verify_spine.py: 109 Lean 4 theorems (0 sorry), 77 unbounded Yosys/Z3/ABC-PDR RTL checks, 47/47 post-route gate-level equivalence, and 21/21 killed mutants. 3) Append-only SHA-256-checked records (verification/check_records.py), independent protocol oracles across 3-corner SDF and ngspice, and two-key RATIFY-KEY spec governance (docs/ratification-gate.md). 4) FPGA board runs. Limits: no silicon yet, no third-party devices, no independent human audit.
```
<!-- form-answer:Q16:end -->

### `Q17` — *"Where can we read about your design?"* *(required, paragraph — no word limit)*

Help text: *"Point us to docs on the architecture, instruction set or bitstream
format, and any unusual design techniques."*

<!-- form-answer:Q17:begin -->
```text
Project site (test results, documents and 3D layout): https://2amlogic.github.io/sg13cmos5l-protocol-emulator/

Start here (PDF):
- 2AMPE4 product brief, datasheet and programming guide: https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/tree/main/docs/product

Architecture, 16-opcode ISA & 4-engine concurrency:
- Architecture & ISA reference (CI-checked against firmware/tools/asm.py and verification/reference_models/isa.py by scripts/check_architecture.py): https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/architecture.md
- Frozen ISA pin manifest (DR 0017): https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/spec/isa-freeze.json and https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/spec/decision-records/0017-submission-isa-freeze.md
- 4-engine 8x4 crossbar/mailbox architecture (DR 0027) & runtime flash/bus pin map (DR 0030): https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/spec/decision-records/0027-multi-engine-8x4-architecture.md and https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/spec/decision-records/0030-emulator-pin-map-and-flash-layout.md

Program-load / flash binary formats & toolchain (including cycle-verified Python DSL):
- Firmware toolchain, 34 assembly programs, and cold-start guide: https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/firmware/README.md (round-trip starter: firmware/asm/demo_roundtrip.asm; Engine 0 SPI-flash supervisor: firmware/asm/supervisor.asm)
- Structured Python protocol DSL (cycle-balanced branches, exact timed slots, CFG pin-direction safety): https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/firmware/tools/proto_dsl.py (compiled examples in https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/tree/main/firmware/examples/dsl)
- 2-wire serial load, UART boot frame, and SPI-flash slot image formats (DR 0013): https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/spec/decision-records/0013-program-loading.md, https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/spi-flash-boot.md, firmware/tools/loadseq.py, and firmware/tools/mkflash.py

Unusual techniques, verification, formal proofs, AI governance & interactive viewer:
- Mechanized Lean 4 -> RTL -> routed-netlist formal spine: https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/formal-proofs.md and https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/formal-verification.md
- Post-freeze protocols & 60 MHz 2-engine 10BASE-T TX (Proposed): docs/submission/row13-ws2812.md, docs/submission/row13-ps2.md, docs/submission/row13-swd.md, and spec/decision-records/0029-10base-t-transmit-in-firmware.md
- Full verification & 6-track 3-corner 4-state SDF + ngspice pad audit (all pre-silicon): https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/verification.md and https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/silicon-assurance-audit.md
- AI agent workflow & two-key ratification trail: https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/submission/ai-use.md
- Physical FPGA board results (not silicon): two-board protocol following, CAN between boards, and tracking of held-out signals: https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/tree/main/verification/records/fpga-follow-demo/records, https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/tree/main/verification/records/fpga-can-handshake/records and https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/tree/main/verification/records/fpga-protocol-tracking/records
- Two-board protocol-switch 3D run-log viewer (its bundled sample is hand-made, not a run) & ECP5 FPGA build: https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/site/README.md and https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/fpga/icepi_zero/README.md
- External Pmod pinout & parts datasheet: https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/docs/info.md

What it is for:
- workbench-io, an open-hardware board-debug instrument planned around this chip (separate repository; concept stage, nothing built yet): https://github.com/2AMLogic/workbench-io
```
<!-- form-answer:Q17:end -->

---

## Section 4 (`Q18`, `Q20`): Tiny Tapeout

### `Q19` — *"Did the Tiny Tapeout flow and the hosted ttihp27a precheck pass on the exact GDS you're submitting?"* *(required, multiple choice)*

Options: `Yes, built on GitHub Actions` | `Yes, built locally` | `No`

<!-- form-answer:Q19:begin -->
```text
Yes, built on GitHub Actions
```
<!-- form-answer:Q19:end -->

### `Q21` — *"Link to the passing GitHub Actions run for the submitted version."* *(required on `Q20` branch — operator fills at submission time)*

Baseline verified passing `main` `.github/workflows/gds.yaml` run as of
`2026-12-24` (for commit `c47f080b4b7e9d9b71f18cfdf2d58ad829c6f90c`):
<https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/51627773059>.
At submission time, replace `<PASSING_GDS_RUN_ID_FOR_Q10>` with the passing
`gds.yaml` run ID for the exact `Q10` commit/tag (all four jobs `gds`,
`precheck`, `gl_test`, and `viewer` green).

<!-- form-answer:Q21:begin -->
```text
https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/<PASSING_GDS_RUN_ID_FOR_Q10>
```
<!-- form-answer:Q21:end -->

*(Form items `Q22`–`Q26` cover locally built or not-yet-passing GDS submissions
and are skipped automatically when `Q19` is `Yes, built on GitHub Actions`.)*

---

## Section 5 (`Q27`): Flow, licenses and shuttle

### `Q28` — *"Did you change anything in the flow that we or Tiny Tapeout should know about?"* *(optional on form — answer in full)*

Help text: *"For example, list any SRAM power fixes, custom timing constraints
or pinned tool versions."*

Every key in [`src/config.json`](../../src/config.json) that differs from
`TinyTapeout/ttihp-verilog-template` (`cmos5l` branch) is audited automatically
by `scripts/check_submission_form.py`. Sign-off records cited below:
[`librelane-gds-signoff-check 20261212-021600-420f513`](../../verification/records/librelane-gds-signoff-check/records/20261212-021600-420f513.md)
and [`librelane-pdn-bridge 20261212-021625-420f513`](../../verification/records/librelane-pdn-bridge/records/20261212-021625-420f513.md).

<!-- form-answer:Q28:begin -->
```text
Yes — all flow customizations in src/config.json, src/pdn_cfg.tcl, and .github/workflows/gds.yaml are self-documented and precheck-clean:

1) Hard macros & SRAM power connections (src/config.json):
- MACROS: places 4 instances of IHP's RM_IHPSG13_1P_256x16_c2_bm_bist 256x16 single-port SRAM (u_prog_mem.u_sram, u_eng1_pm.u_sram, u_eng2_pm.u_sram, u_eng3_pm.u_sram) plus 1 passive portless Metal2/Metal3 artwork macro (tt_2am_owl_emblem, instance u_owl_art; Apache-2.0 with trademark reserved, see Q29).
- IGNORE_DISCONNECTED_MODULES: ["tt_2am_owl_emblem"] for the portless passive emblem.
- PDN_MACRO_CONNECTIONS: 8 entries tying both VDD! and the bit-array supply VDDARRAY! (plus VSS!) on each of the 4 SRAM macros to VPWR/VGND.

2) Custom Metal4 SRAM PDN bridge (src/pdn_cfg.tcl + src/config.json):
- FP_PDN_CFG ("dir::pdn_cfg.tcl", i.e. src/pdn_cfg.tcl), FP_PDN_VPITCH (changed from template 50.0 to 44.96 um = 4 x 11.24 um macro stripe pitch), and FP_PDN_VOFFSET (added, 93.985 um).
- Why: the SRAM macro's supply pins are Metal4-only vertical stripes and TopMetal1.drawing is disallowed on the ttihp27a CMOS5L precheck allowlist (FP_PDN_MULTILAYER stays 0), so LibreLane's default Metal4->TopMetal1 macro connect fails (PDN-0232/0233) and a 50.0 um core strap pitch would short opposite-net macro stripes. src/pdn_cfg.tcl draws edge-directed Metal4 bridge stripes aligned to the macro's 11.24 um stripe lattice plus full-die-height Metal4 VPWR/VGND block pins. OpenROAD PSM measures 6.95 mV worst VPWR IR drop (verification/records/librelane-pdn-bridge/records/20261212-021625-420f513.md).

3) Post-CTS & post-GRT slow-corner timing/slew repair (src/config.json):
- Added PL_RESIZER_SETUP_SLACK_MARGIN (8.0), RUN_POST_GRT_RESIZER_TIMING (1), GRT_RESIZER_SETUP_SLACK_MARGIN (8.0), RUN_POST_GRT_DESIGN_REPAIR (1), GRT_DESIGN_REPAIR_MAX_WIRE_LENGTH (220), SYNTH_BUFFER_CELL ("sg13cmos5l_buf_2/A/X"), and EXTRA_EXCLUDED_CELLS (["sg13cmos5l_buf_1"]) so post-GRT repeaters never drive SRAM input pins with weak buf_1 cells (0 max_slew / max_cap / max_fanout violations across all 3 corners).

4) Magic DRC disabled in favor of foundry KLayout CMOS5L DRC & Netgen LVS (src/config.json):
- Added RUN_MAGIC_DRC: 0 and ERROR_ON_MAGIC_DRC: 0. Magic lacks SG13CMOS5L rules (reporting 29,297 false violations inside the unmodified foundry SRAM GDS while taking over 2 hours to flatten 4 SRAMs single-threaded). Physical sign-off is enforced by hosted ttihp27a precheck's deep-mode foundry KLayout deck (ihp-sg13cmos5l.drc, 0 violations), in-flow Netgen LVS (0 errors), and independent klt DRC/LVS records (verification/records/librelane-gds-signoff-check/records/20261212-021600-420f513.md).

5) Pinned CI action & gate-level XML verdict (.github/workflows/gds.yaml):
- TinyTapeout/tt-gds-action (and /precheck, /gl_test, /viewer, /docs) is pinned to commit SHA 715292c32fb10dbb8efe8e4378e66828e6977c05 (ttihp27a), checked by scripts/check_action_pins.py, and gl_test adds scripts/check_test_results.py so cocotb JUnit error elements cannot pass silently.
```
<!-- form-answer:Q28:end -->

### `Q29` — *"Which open-source licenses cover your design and documentation?"* *(required, paragraph)*

Help text: *"Link to the license files in your repo. To go on the shuttle, both
must be compatible with Apache 2.0 under Tiny Tapeout's terms (§4.1):
https://tinytapeout.com/terms/"*

> **Operator note (`#992`):** the emblem files are Apache-2.0 and the owl mark
> stays a trademark. This answer must agree with
> [`art/owl/NOTICE`](../../art/owl/NOTICE).

<!-- form-answer:Q29:begin -->
```text
1) Design RTL, firmware, verification, formal proofs, generators (including art/gen_cmos5l_artwork.py), and documentation: Apache License 2.0 — LICENSE (https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/LICENSE).

2) Vendored Three.js r185 in the static web run-log viewer (site/, website only, not part of the die or chip documentation): MIT License (Apache-2.0 compatible) — site/vendor/three/LICENSE (https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/site/vendor/three/LICENSE).

3) Passive silicon artwork macro in the GDS (tt_2am_owl_emblem, instance u_owl_art) and its source files: Apache License 2.0, with the owl mark reserved as a trademark of Two AM Logic, Inc. under Apache-2.0 Section 6 — art/owl/NOTICE (https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/art/owl/NOTICE) and art/README.md (https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/blob/main/art/README.md). Decision recorded in #992 (https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/issues/992).
```
<!-- form-answer:Q29:end -->

### `Q30` — *"If selected, could you help with any small, non-functional fixes needed for the March 2027 shuttle?"* *(required, multiple choice — operator fills)*

Help text: *"For example, re-running the build with a newer tool version."*
Options: `Yes` | `No` | `Not sure`

<!-- form-answer:Q30:begin -->
```text
<OPERATOR_CHOICE: Yes | No | Not sure>
```
<!-- form-answer:Q30:end -->

### `Q31` — *"Any timing constraints we should know about?"* *(optional on form — answer in full)*

Cites live STA/SDF records
[`librelane-corner-timing 20261212-021620-420f513`](../../verification/records/librelane-corner-timing/records/20261212-021620-420f513.md),
[`sta-corner-sweep 20261212-021630-420f513`](../../verification/records/sta-corner-sweep/records/20261212-021630-420f513.md),
[`librelane-corner-timing 20261224-075836-a6c2ee3`](../../verification/records/librelane-corner-timing/records/20261224-075836-a6c2ee3.md),
and [`post-layout-sdf-regression 20261229-031012-c0f585f`](../../verification/records/post-layout-sdf-regression/records/20261229-031012-c0f585f.md).

<!-- form-answer:Q31:begin -->
```text
1) Primary 50 MHz sign-off clock (CLOCK_PERIOD: 20 ns in src/config.json, matching template default and info.yaml clock_hz: 50000000; single CLOCK_PORT "clk"):
- Closed in post-route LibreLane OpenSTA across all 3 foundry-SRAM-characterized PVT corners (nom_slow_1p08V_125C, nom_typ_1p20V_25C, nom_fast_1p32V_m40C; DR 0007, spec/decision-records/0007-row4-corner-set-under-the-macro.md) with +6.706 ns worst slow-corner setup slack, +0.0691 ns worst fast-corner hold slack, and 0 setup/hold/slew/cap/fanout violations (verification/records/librelane-corner-timing/records/20261212-021620-420f513.md; cross-checked by klt sta in verification/records/sta-corner-sweep/records/20261212-021630-420f513.md).

2) Asynchronous pin sampling & boot/load timing contracts:
- Input pins follow the DR 0021 asynchronous sampling contract (spec/decision-records/0021-async-input-sampling.md); software protocols budget synchronizer latency explicitly, and slow open-drain I2C buses need an image checked against their edge times. The SCL-polling images (i2c_std_sr_poll.asm, i2c_fast_sr_poll.asm) and the i2c_fast.asm write passed the sampled RTL cases at a 20 ns clock with equal SCL/SDA rise delays (0/120/300 ns Fast-mode, 0/120/1000 ns Standard-mode) and zero fall delay. With finite fall delay the advice can break down: the i2c_fast.asm write at 120 ns rise and 120 ns fall gave 1,280 ns SCL low against a 1,300 ns minimum. Per-image timing on the four-engine submission with finite pad edges remains open (#821; docs/submission/verification.md).
- Program loading (DR 0013, spec/decision-records/0013-program-loading.md): MODE=1 (ui_in[7]=1 at rst_n release) shifts 1 serial bit per clk on ui_in[0] into bank ui_in[3:2]; MODE=0 runs the on-chip boot ROM supporting UART boot and 0x03 SPI-flash boot/hot-load on uio[0..3] (SCK periods at 50 MHz clk depend on the instruction sequence; docs/spi-flash-boot.md). MOSI figures below are nominal core-clock schedules, not routed-pin measurements:
  - Boot ROM (firmware/asm/boot/boot_rom.asm): 80 ns SCK period (12.5 MHz) for most of the command/address header, 40 ns (25 MHz) across the two trailing 1 bits of 0x03, and 280 ns or longer in the data loop. MOSI has 20 ns setup before the 7th SCK rising edge and 20 ns hold after the 8th (checked in RTL simulation).
  - Supervisor hot-load (firmware/asm/supervisor.asm): the command byte also reaches a 40 ns SCK period; MOSI has 20 ns setup before the 7th rising edge and, by the instruction schedule, 40 ns hold after the 8th.
  - Minimum setup/hold at the routed pins on the boot and hot-load paths is not measured.

3) Optional 60 MHz (16.667 ns) demo-board clock characterization for 2-engine lockstep 10BASE-T Ethernet TX (spec/decision-records/0029-10base-t-transmit-in-firmware.md, status Proposed — not ratified):
- On the unchanged 50 MHz routed database (no re-route), 3-corner post-route OpenSTA closes at 16.667 ns (+3.37 ns slow setup slack, 0 hold violations, <= 4.54 ns intra-tile skew bound; verification/records/librelane-corner-timing/records/20261224-075836-a6c2ee3.md), and 3-corner post-route SDF GLS decodes frames across all 3 corners with <= 280 ps measured TD+/TD- pin skew (verification/records/post-layout-sdf-regression/records/20261229-031012-c0f585f.md).
- Stated pre-silicon limits: SRAM macro simulated functionally without SDF timing arcs, requires a <= 100 ppm 60 MHz oscillator, omits link pulses, and does not model the Tiny Tapeout mux, 3.3 V I/O pads, board parasitics, or a real link partner.
```
<!-- form-answer:Q31:end -->

---

## Section 6 (`Q32`): Featuring your work & Tiny Tapeout terms *(operator-owned)*

### `Q33` — *"May Jane Street feature your project and link to your public repo on our blog, even if you don't win?"* *(required, multiple choice)*

Options: `Yes` | `No`

<!-- form-answer:Q33:begin -->
```text
<OPERATOR_CHOICE: Yes | No>
```
<!-- form-answer:Q33:end -->

### `Q34` — *"If yes, how should we credit you?"* *(optional, short text)*

Help text: *"If any team members prefer not to be named or prefer to use a
pseudonym, let us know here"*

<!-- form-answer:Q34:begin -->
```text
<OPERATOR_CREDIT_PREFERENCE>
```
<!-- form-answer:Q34:end -->

### `Q35` — *"Would anyone on your team like to hear about opportunities at Jane Street? If so, list their name and email."* *(optional, paragraph)*

Help text: *"One person per line, e.g.: Name – email"*

<!-- form-answer:Q35:begin -->
```text
<OPTIONAL_OPERATOR_RECRUITING_OPT_IN_OR_LEAVE_BLANK>
```
<!-- form-answer:Q35:end -->

### `Q36` — *"Comments"* *(optional, paragraph)*

Help text: *"Anything else we need to know?"*

<!-- form-answer:Q36:begin -->
```text
<OPTIONAL_OPERATOR_COMMENTS_OR_LEAVE_BLANK>
```
<!-- form-answer:Q36:end -->

### `Q37` — *"Do you agree to the Tiny Tapeout terms?"* *(required, checkbox — human operator act only)*

Help text: *"I've read and agree to the Tiny Tapeout terms and conditions:
https://tinytapeout.com/terms/. I understand that if my design is selected, I'll
need to submit it to the March 2027 shuttle by Tiny Tapeout's deadline. That
deadline won't be extended, and if I miss it, my design won't be manufactured"*

> **Stop condition:** Only the human rights-holder / submitter may check `I agree`
> on the live form, after reading <https://tinytapeout.com/terms/> and confirming
> `#992` (§4.1 Apache-2.0 compatibility of `tt_2am_owl_emblem`).

<!-- form-answer:Q37:begin -->
```text
<OPERATOR_CHECKBOX: I agree — check only after reviewing https://tinytapeout.com/terms/ and confirming #992>
```
<!-- form-answer:Q37:end -->
