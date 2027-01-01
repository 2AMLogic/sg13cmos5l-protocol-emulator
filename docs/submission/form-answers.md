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
  disclosed in `Q28`/`Q31`. The checker also compares the SRAM instance names
  and the SRAM and power connection counts in `Q28` with the config. `Q29` discloses [`LICENSE`](../../LICENSE),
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
   - This packet covers S.6. Enter `S.6` in Q10 and the URL of
     [run 52986189525](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/52986189525)
     in Q21. That `main` run built the tagged commit `1464d0db7`, and all four jobs passed.
     If using the S.5 fallback,
     use the packet and evidence from that revision.
   - To check `Q10` and `Q21`, or to move them to a newer `main` commit or tag:
     ```bash
     # 1. Inspect the latest completed gds.yaml runs on main:
     gh run list --workflow gds.yaml --branch main --limit 5 \
       --json databaseId,headSha,status,conclusion,url

     # 2. Confirm all four jobs (gds, precheck, gl_test, viewer) succeeded:
     gh run view <RUN_ID> --json jobs \
       --jq '.jobs[] | "\(.name): \(.conclusion)"'

     # 3. The run must be for the tagged commit itself:
     git rev-parse '<RELEASE_TAG>^{commit}'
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

For S.6, enter `S.6`. The
[release tag](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/releases/tag/S.6)
points to `main` commit `1464d0db7`. For any other revision, use its `main` commit
or release tag and link the passing `gds.yaml` run of the same commit in `Q21`.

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
Give the same pins a new protocol by loading a program. Four engines run concurrently, each with 16 opcodes, four registers and 1,024 words of program memory. The instruction word alone determines how many clocks it takes, even for a conditional branch. At 50 MHz you can place an edge in a particular 20 ns slot. In S.6, two recorders timestamp pin changes in separate 1,024-word buffers. The engines can exchange messages, replay captured data and time a reply. A serial loader works even with blank memories. Every protocol, including the UART and SPI boot loaders, runs in firmware.
```
<!-- form-answer:Q12:end -->

### `Q13` — *"Which protocols have you demonstrated? (max 100 words)"* *(required, regex `^\s*\S+(\s+\S+){0,102}\s*$`)*

Help text: *"What runs on the chip vs. the host? How can we try a new protocol
without changing the RTL? Point us to an example program or config that we can
edit, build and load."*

<!-- form-answer:Q13:begin -->
```text
At 50 MHz on an Icepi Zero FPGA we checked UART, SPI, I²C, WS2812, DMX512, USB low-speed transmit, CAN, MIDI, I²S, Modbus RTU, PS/2, DALI, 1-Wire, SWD, JTAG and NEC infrared (30 bits internally, all 32 on a logic analyzer). The engines generate the signals. The host assembles firmware, loads it and checks traces. Edit firmware/asm/demo_roundtrip.asm, assemble with firmware/tools/asm.py and use firmware/tools/loadseq.py to generate a serial sequence or UART frame. See firmware/README.md. The optional two-engine 10BASE-T transmit experiment uses a separate 60 MHz clock.
```
<!-- form-answer:Q13:end -->

### `Q14` — *"Which 2-3 capabilities are you most proud of? (max 100 words)"* *(required, regex `^\s*\S+(\s+\S+){0,102}\s*$`)*

Help text: *"For each, point us to a test or result at the submitted commit.
Tell us what you tested, under what conditions and what's still untested."*

<!-- form-answer:Q14:begin -->
```text
Two Icepi Zero boards running S.6 took opposite roles. A 1,009-word SWD target uses all four program pages and one shared buffer. Its peer wrote 0xCAFEBABE and read it back. All eight SWD and four I²C cases passed over a three-wire link, including WAIT, FAULT and clock stretching (verification/records/fpga-twoboard-host-txn/records/20261230-213000-4f54cc5.md). On one board, 16 internal protocol traces at 50 MHz and eight external captures at 100 MS/s passed their checks (verification/records/fpga-16-protocol-saleae/records/20261231-161727-b93efb21e.md). Third-party target interoperability and fabricated silicon remain untested.
```
<!-- form-answer:Q14:end -->

### `Q15` — *"How did you verify your design? (max 100 words)"* *(required, regex `^\s*\S+(\s+\S+){0,102}\s*$`)*

Help text: *"Describe any unusual techniques and point us to instructions for
rerunning your tests."*

<!-- form-answer:Q15:begin -->
```text
We compared RTL pin traces against independent protocol models and checked instruction timing with Lean and RTL properties. We then tested the tests. A JTAG checker accepted damaged data because it counted clock edges. The tightened graders reject all 92 damaged or mismatched traces. On two Icepi Zero boards, all 40 recorder runs reproduced six timestamps. Deliberately wrong programs failed on both boards despite valid CRCs. For reproduction see docs/submission/verification.md and fpga/icepi_zero/README.md. Run scripts/run-rtl-benches.sh for RTL and python3 formal/verify_spine.py for the formal checks.
```
<!-- form-answer:Q15:end -->

### `Q16` — *"If you used AI tools, how did you convince yourself of the design's correctness and consistency with the spec? (max 100 words)"* *(required, regex `^\s*\S+(\s+\S+){0,102}\s*$`)*

Help text: *"For example, formal verification, testbenches, hardware testing,
etc."*

<!-- form-answer:Q16:begin -->
```text
AI agents wrote specifications, RTL, programs, proofs, tests and documentation. Review by another agent can repeat the same mistake. We required executable comparisons. For example, scripts/check_architecture.py compares the published register map with the assembler and reference model. It caught ten missing registers after the memory expansion. Separate protocol models check behavior at the pins, and we deliberately corrupt traces to challenge those models. We keep the raw FPGA and logic-analyzer captures so others can regrade them. See docs/submission/ai-use.md for the review process and its limits.
```
<!-- form-answer:Q16:end -->

### `Q17` — *"Where can we read about your design?"* *(required, paragraph — no word limit)*

Help text: *"Point us to docs on the architecture, instruction set or bitstream
format, and any unusual design techniques."*

<!-- form-answer:Q17:begin -->
```text
Project site with results, documents and a 3D layout
https://2ampe4.2amlogic.com/

Read the following paths at the judged commit in https://github.com/2AMLogic/sg13cmos5l-protocol-emulator

Start with docs/product/product-brief.pdf. The datasheet and programming guide in docs/product/ cover the pins, boot formats, timing and worked examples.

Architecture and instruction set
- docs/submission/architecture.md gives every encoding, instruction cost, control register and pin-ownership rule. Run python3 scripts/check_architecture.py to compare the tables with the tools.
- spec/decision-records/0027-multi-engine-8x4-architecture.md describes the four engines and mailboxes.
- spec/decision-records/0037-program-pages-shared-buffer-and-cycle-counter.md describes the implementation of program pages, buffer scheduling and timestamps.
- spec/decision-records/0039-second-buffer-pin-change-capture-and-watch-timer.md describes the S.6 additions of a second shared buffer, pin-change capture and a response timer.

Build and load a protocol
- firmware/README.md and firmware/asm/demo_roundtrip.asm are the starting points. firmware/tools/proto_dsl.py balances timing across branches.
- firmware/tools/pages.py links up to four pages for serial load. firmware/tools/loadseq.py emits the serial sequence or a single-page UART frame. See docs/spi-flash-boot.md for flash slots.
- docs/info.md gives the external pin assignments. fpga/icepi_zero/README.md explains how to run the FPGA version.

Evidence and limits
- docs/submission/verification.md links the FPGA traces, two-board tests and timing reports for the submitted design, then gives earlier results separately.
- docs/formal-verification.md explains the proofs and their assumptions. docs/submission/ai-use.md describes the AI workflow and checks.
- art/README.md explains how crossed gratings in two metal layers encode an owl and the 2AM LOGIC wordmark. Their appearance under directional light is modeled.
- site/README.md describes the interactive run viewer and its illustrative sample.

Workbench IO is an open-hardware board-debug tool designed around this chip (boards, housing, simulated firmware and a control software mockup; separate repository, nothing built yet) at https://github.com/2AMLogic/workbench-io
```
<!-- form-answer:Q17:end -->

---

## Section 4 (`Q18`, `Q20`): Tiny Tapeout

### `Q19` — *"Did the Tiny Tapeout flow and the hosted ttihp27a precheck pass on the exact GDS you're submitting?"* *(required, multiple choice)*

Options: `Yes, built on GitHub Actions` | `Yes, built locally` | `No`

**Verified on `main` for S.6.** `gds`, hosted `precheck`, `gl_test` and `viewer`
passed in
[run 52986189525](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/52986189525)
at the tagged commit `1464d0db7`.

<!-- form-answer:Q19:begin -->
```text
Yes, built on GitHub Actions
```
<!-- form-answer:Q19:end -->

### `Q21` — *"Link to the passing GitHub Actions run for the submitted version."* *(required on `Q20` branch — operator fills at submission time)*

For S.6, enter the URL of
[run 52986189525](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/52986189525),
the `main` run for the tagged commit `1464d0db7`. The earlier
[run 52719069817](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/52719069817)
at `3df15dc0b` was on a feature branch, where `viewer` does not run.
For any other revision, replace `<PASSING_GDS_RUN_ID_FOR_Q10>` with the passing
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
by `scripts/check_submission_form.py`. The [S.6 build](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/52719069817) supplies the layout for
[post-route timing](../../verification/records/librelane-corner-timing/records/20261230-182110-be9d350.md)
and [`librelane-pdn-bridge 20261230-182112-be9d350`](../../verification/records/librelane-pdn-bridge/records/20261230-182112-be9d350.md).

<!-- form-answer:Q28:begin -->
```text
Yes. S.6 adds a second shared buffer and places the compact passive artwork in the upper-right corner (gds run 52719069817 at 3df15dc0b passed gds, hosted precheck and gl_test).

1) Hard macros and power connections in src/config.json
- MACROS places 6 SRAM instances of IHP's RM_IHPSG13_1P_1024x16_c2_bm_bist single-port memory. Four hold programs (u_prog_mem.u_sram, u_eng1_pm.u_sram, u_eng2_pm.u_sram, u_eng3_pm.u_sram). Two hold shared data (u_ext.u_sram and u_ext.u_sram_b).
- The passive Metal2/Metal3 owl and wordmark (tt_2am_owl_emblem, instance u_owl_art) has no ports. IGNORE_DISCONNECTED_MODULES lists only this macro. See Q29 for licensing.
- PDN_MACRO_CONNECTIONS has 12 entries. Each memory connects VDD! and the bit-array supply VDDARRAY! to VPWR and VSS! to VGND.

2) Metal4 power grid in src/pdn_cfg.tcl and src/config.json
- FP_PDN_CFG selects dir::pdn_cfg.tcl. FP_PDN_VPITCH is 44.96 um, four times the SRAM stripe pitch of 11.24 um. FP_PDN_VOFFSET is 93.985 um.
- The SRAM power pins use vertical Metal4 stripes. The default 50 um pitch would short opposite supplies and ttihp27a excludes TopMetal1.drawing. With FP_PDN_MULTILAYER at 0, the script bridges the stripes on Metal4 and draws full-height VPWR and VGND pins.
- OpenROAD PSM estimated 16.4 mW total power, 27.8 mV worst VPWR drop and 30.5 mV worst VGND rise on the six-memory S.6 layout at the typical corner and 60 MHz with default switching (verification/records/librelane-pdn-bridge/records/20261230-182112-be9d350.md).

3) Timing and routing in src/config.json
- CLOCK_PERIOD targets 16.6667 ns (60 MHz). The default clock_hz in info.yaml stays at 50 MHz. GRT_RESIZER_HOLD_SLACK_MARGIN is 0.16 ns.
- PNR_SDC_FILE selects src/pnr.sdc. It loads LibreLane's base.sdc and moves the existing delay chain from the SRAM clock tree to the register clock tree during synthesis. This gives the SRAM outputs more time to reach the registers. Timing analysis sees the resulting clock tree with the base constraints.
- GRT_ADJUSTMENT is 0.15, freeing tracks that the global router would otherwise reserve.
- SYNTH_STRATEGY is AREA 2 to reduce congestion around six SRAMs. DRT_ANTENNA_REPAIR_ITERS allows up to nine rounds of antenna repair.
- LAYERS_RC estimates 0.000195 pF/um and 0.000515 kohm/um for Metal2 through Metal4 during slow-corner optimization. SET_RC_VERBOSE logs the estimates. Final timing uses extracted parasitics at all three corners.
- PL_RESIZER_SETUP_SLACK_MARGIN is 2 ns. RUN_POST_GRT_RESIZER_TIMING (1) uses GRT_RESIZER_SETUP_SLACK_MARGIN of 1 ns with GRT_RESIZER_SETUP_REPAIR_TNS_PCT at 100. RUN_POST_GRT_DESIGN_REPAIR (1) uses GRT_DESIGN_REPAIR_MAX_WIRE_LENGTH of 260 um. SYNTH_BUFFER_CELL selects sg13cmos5l_buf_2/A/X and EXTRA_EXCLUDED_CELLS excludes sg13cmos5l_buf_1 to protect SRAM input slew.

4) Physical checks in src/config.json
- RUN_MAGIC_DRC and ERROR_ON_MAGIC_DRC are both 0 because Magic lacks the SG13CMOS5L rules. The hosted Tiny Tapeout precheck uses the foundry KLayout deck. The six-memory S.6 layout 3df15dc0b passed precheck with zero layout-versus-schematic errors (https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/52719069817).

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

The following records cover S.6 (`3df15dc0b`). See [default timing and pin skew](../../verification/records/librelane-corner-timing/records/20261230-182115-be9d350.md),
[60 MHz timing](../../verification/records/librelane-corner-timing/records/20261230-182110-be9d350.md)
and [reset release](../../verification/records/librelane-corner-timing/records/20261230-182111-be9d350.md).
Check the status of delay-annotated simulation in [verification.md](verification.md) before submission.

<!-- form-answer:Q31:begin -->
```text
The default clock is 50 MHz (info.yaml, 20 ns). The S.6 layout sign-off target is 60 MHz (CLOCK_PERIOD = 16.6667 ns in src/config.json). We have no measured silicon frequency.

For the six-memory S.6 layout 3df15dc0b (gds run 52719069817), LibreLane used a propagated clock, 5% derates, 0.25 ns uncertainty and I/O delays of 20% of the period. All three corners meet setup and hold with no slew, capacitance or fanout violations. Worst setup at 1.08 V and 125 °C is +3.8737 ns at 50 MHz and +0.5404 ns at 60 MHz. The limiting path starts at Engine 0's SRAM output. Worst hold at 1.32 V and −40 °C is +0.1524 ns at both periods. See verification/records/librelane-corner-timing/records/20261230-182110-be9d350.md and verification/records/librelane-corner-timing/records/20261230-182115-be9d350.md.

Release rst_n synchronously to clk. Meet the input delay for the boot straps. At release, ui_in[7] high selects serial load, one bit per clock on ui_in[0] with ui_in[3:2] selecting the engine. Low selects the boot ROM. SPI flash boot uses a 12.5 MHz serial clock at the default 50 MHz. For asynchronous inputs see spec/decision-records/0021-async-input-sampling.md. Prefer the SCL-polling programs on slow I²C buses.

The optional two-engine 10BASE-T transmit experiment assumes a 60 MHz oscillator within 100 ppm and omits link pulses. On S.6 the static upper bounds on skew between uo_out[0] and uio_out[0] are 3.13, 3.21 and 3.24 ns at slow, typical and fast corners (1,271 ps worst measured in 3-corner SDF). These bounds stop at the tile boundary and exclude the Tiny Tapeout mux, pads, board and link partner. See spec/decision-records/0029-10base-t-transmit-in-firmware.md.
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
