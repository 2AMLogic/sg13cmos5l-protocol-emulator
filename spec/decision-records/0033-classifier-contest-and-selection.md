# 0033: Held-Out RTL Classifier Contest, Reduced Auto-Identification Protocol Set, and Default Classifier Selection

Status: **Proposed 2026-12-25.** Not ratified; that takes the two `RATIFY-KEY`
reviews (`docs/ratification-gate.md`). It changes no RTL, no ISA file and no
target-spec value, relaxes no ratified text, and makes no target-spec row met.
Date: 2026-12-25
Issues: #869 (phase 2 of epic #862); consumes #864 (frozen test set and scorer),
#867 (`classify_rules.asm`), #868 (`classify_learned.asm`), and #878
(`sigrok-dumps` held-back real captures); unblocks #870 (epic #862 phase 3) and
#891 (epic #888).

**Numbering note.** `0031` is reserved by open PR #929
(`0031-low-speed-usb-receive-feasibility.md`), and `0032` is already on `main`
([`0032-control-plane-silicon-reuse-and-v2-loader.md`](0032-control-plane-silicon-reuse-and-v2-loader.md)).
This record is therefore **0033**.

## Context

Epic #862 asks the chip to listen passively on DR [`0030`](0030-emulator-pin-map-and-flash-layout.md)'s
unknown-bus row (`uio[7:4]` = `W0..W3`, `PIN_UIO_MASK = 0x00`, `uio_oe[7:4] == 0`),
identify the active bus protocol inside one secondary engine (`Engine 1`, `256`
16-bit SRAM words on the frozen DR [`0017`](0017-submission-isa-freeze.md) ISA),
and send a single-byte verdict to `Engine 0` (`firmware/asm/supervisor.asm`,
#866) so `Engine 0` can load the matching protocol peer from SPI flash into
`Engine 2`.

Two independent single-engine classifier firmware images were built and frozen
against `--split train` (`3,600` traces, `seed = 864001`) before any held-out
contest evaluation:

1. **`firmware/asm/classify_rules.asm`** (#867, `236 / 256` words, `243` static
   cycles, [`docs/classifier-flowchart.md`](../../docs/classifier-flowchart.md)):
   11-cycle passive poll loop with a `+4`-cycle (`80 ns` at `50 MHz`) two-sample
   glitch filter, 7-bit log-width `fp7` normalization (`+8`/octave), multi-wire
   popcount topology check (`SPI` >= 3 active wires, `I2C` = 2 active wires),
   sub-microsecond idle-low `WS2812` check, and single-wire NRZ harmonic /
   bit-stuffing rules (`UART` vs `CAN`). On `--split train` it gave `1 / 3,600`
   (`0.03%`) wrong names and `>= 65.0%` known-protocol recall.
2. **`firmware/asm/classify_learned.asm`** (#868, `243 / 256` words, `250`
   static cycles, generated deterministically from
   `verification/classifier/learned.json` via
   `firmware/tools/gen_classify_learned.py`): 7-cycle quiet poll loop, 14-cycle
   back-to-back burst capture of `13` changes into `PM[243..255]`, and a
   `54`-byte (`27`-word) packed ternary (`{-1, 0, +1}`) linear score table with
   saturating updates and `margin = 11` early stopping. On the `720`-trace
   validation carve of `--split train` (`verification/classifier/validation.md`)
   it gave `0 / 720` (`0.00%`) wrong names and `336 / 600` (`56.00%`)
   known-protocol recall.

*(Note on third hybrid candidate, #869 comment `8027560731`: #868 closed
shipping one RTL firmware candidate, `classify_learned.asm`; no hybrid
rules+learned RTL firmware image exists on `main` at contest execution.)*

Issue #869 fixed the three-clause choosing rule up front:
1. Qualify only with wrong protocol names on **at most `1%` of test traces**
   (answering `"unknown"` is not a wrong name).
2. Among qualifiers, **lower median time to recognition** wins.
3. If times are **within `10%`**, **`classify_rules.asm` wins** for explainability
   and auditability; if **neither qualifies**, **cut the protocol list and
   record that without relaxing the `1%` threshold**.

## Pre-Registered Definitions (Committed Before `--split test` Scoring)

To prevent post-hoc threshold or metric selection, every open operational point
from #869's curation notes was fixed and committed first in
[`verification/classifier/contest_protocol.json`](../../verification/classifier/contest_protocol.json)
(Commit 1: `541c344de7cd50e0d3700ea9e1aa69b31f13b0fc`, SHA-256
`2f80e23f13bad7d46ea9e14e80801018135f85bf51cf203a588886a9f929afc5`) before
either classifier was scored on `--split test`:

1. **`<= 1%` wrong-name denominator**: fraction of **all `1,400` test traces**
   (`1,000` known-protocol traces + `400` `"unknown"` traces). Giving any known
   protocol name to an `"unknown"` trace, or a wrong protocol name to a known
   trace, counts as a wrong name; emitting `"unknown"` (`0xC0`) or giving no
   answer before `trace.duration_ns` does not. Gate: point estimate
   `wrong_count / 1400 <= 0.01` (`wrong_count <= 14`), with 95% Wilson score
   intervals (`Z = 1.959963984540054`) reported beside every rate.
2. **Closing the `AlwaysUnknown` gap**: #869's rule 1 alone places no upper
   bound on `"unknown"` answers, so the trivial `AlwaysUnknown` baseline scores
   `0 / 1,400` (`0.00%`) wrong names by naming `0 / 1,000` known traces. Without
   altering or relaxing rule 1's `<= 1%` wrong-name ceiling, Commit 1
   pre-registered a conjunctive minimum known-protocol recognition floor of
   **`>= 50.0%` (`correct_known >= 500` of `1,000` known test traces)** plus at
   least `1` correctly named trace on each of the five target protocols (`uart`,
   `can`, `i2c`, `spi`, `ws2812`), grounded strictly in pre-test figures
   (`classify_learned.asm`: `56.0%` on validation; `classify_rules.asm`:
   `>= 65.0%` on training).
3. **Pooled median time to recognition**: `(commit_ns - first_edge_ns) / 1000.0`
   in `µs`, evaluated over the **shared-correct intersection `S_both`** of
   known-protocol test traces that **both** qualifying finalists name correctly
   (preventing an easy-trace selection bias where abstaining on slow UART bursts
   artificially lowers a classifier's unconditioned median), while publishing
   unconditioned pooled and per-protocol medians and nearest-rank 95th
   percentiles in `µs` and transmitter bit times alongside `S_both`.
4. **`10%` simplicity tie-break**: when both qualify, `classify_learned.asm`
   wins if and only if `median_learned_intersection_us < 0.90 * median_rules_intersection_us`
   (exact integer nanosecond test `10 * median_learned_ns < 9 * median_rules_ns`);
   otherwise `(median_rules_us - median_learned_us) <= 0.10 * median_rules_us`
   and `classify_rules.asm` wins.
5. **Companion real-capture check (#878)**: per #869 comment `8026378851`, both
   finalists are also run once on #878's `76` held-back `sigrok-dumps`
   `final_exam` real captures (`can` and `ws2812` reported strictly as integer
   counts); the choosing rule stays on #864's `1,400`-trace test set, and any
   directional disagreement is disclosed to the operator in this record.

## Held-Out RTL Contest Results

**Clock basis (`CLAUDE.md`, two flows / one record of truth).** All `µs` and
wall-clock bit-rate conversions below are cycle arithmetic at a `20.0 ns`
(`50 MHz`) nominal clock period. `50 MHz` is target-spec row 4 (**unmet /
unconfirmed on silicon**): post-route static timing closes `20.0 ns` setup and
hold across the 3 macro-characterized corners in both the **Tiny Tapeout
LibreLane `3.1.0rc1` OpenSTA flow**
([`librelane-corner-timing 20261212-021620-420f513`](../../verification/records/librelane-corner-timing/records/20261212-021620-420f513.md))
and the **`klt sta` post-route DEF/SPEF sweep**
([`sta-corner-sweep 20261212-021630-420f513`](../../verification/records/sta-corner-sweep/records/20261212-021630-420f513.md)),
and closes `52.98 MHz` on the Lattice ECP5 FPGA twin. Primary hardware rate
ceilings are stated in clock-independent **core cycles per bit**.

- **Verification record**:
  [`classifier-contest 20261225-120116-541c344`](../../verification/records/classifier-contest/records/20261225-120116-541c344.md)
  ([`contest_summary.json`](../../verification/records/classifier-contest/artifacts/20261225-120116-541c344/contest_summary.json))
- **Generated submission table & accuracy-vs-time SVG chart**:
  [`docs/submission/classifier-contest.md`](../../docs/submission/classifier-contest.md)
  and
  [`docs/submission/classifier-accuracy-vs-time.svg`](../../docs/submission/classifier-accuracy-vs-time.svg)
  (`python3 scripts/render_classifier_contest.py --check` in `npm run lint`)
- **Frozen `#864` `--split test` SHA-256 verified before execution**:
  `ad5fec91a718bf960d8d8cbf83abd601ef1b69a82abff1e383312d162c41469e` (`1,400`
  traces: `60%` continuous-rate generator + `40%` zero-shared-code independent
  source, `seed = 864002`)

### 1. Primary `#864` Held-Out `--split test` Comparison (`1,400` Traces on RTL)

| Metric | `classify_rules.asm` (#867) | `classify_learned.asm` (#868) | `AlwaysUnknown` (host floor) | `BitWidthGuess` (host floor) |
|---|---|---|---|---|
| **RTL parity & passive-bus safety** | `1,400 / 1,400` exact host match, `0` `uio_oe[7:4]` violations | `1,400 / 1,400` exact host match, `0` `uio_oe[7:4]` violations | Host baseline only | Host baseline only |
| **Words used** | **`236 / 256`** (`<= 255` single-image CRC budget) | **`243 / 256`** (`27`w table + `216`w code, `13`w capture) | — | — |
| **Wrong names (all `1,400` traces, `<= 1.00%` gate)** | **`31 / 1,400` (`2.21%` `[1.56%, 3.13%]`) — FAIL** | **`46 / 1,400` (`3.29%` `[2.47%, 4.35%]`) — FAIL** | `0 / 1,400` (`0.00%`) | `845 / 1,400` (`60.36%`) |
| **Known traffic named correctly (`>= 50.00%` floor)** | **`636 / 1,000` (`63.60%` `[60.57%, 66.52%]`) — PASS** | **`562 / 1,000` (`56.20%` `[53.11%, 59.25%]`) — PASS** | `0 / 1,000` (`0.00%`) — FAIL | `499 / 1,000` (`49.90%`) |
| **`"unknown"` rate on known traffic (`1,000` traces)** | `355 / 1,000` (`35.50%`: `314` `0xC0` + `41` no-ans) | `421 / 1,000` (`42.10%`: `324` `0xC0` + `97` no-ans) | `1,000 / 1,000` (`100%`) | `0 / 1,000` (`0%`) |
| **Wrong protocol on known traffic (`1,000` traces)** | **`9 / 1,000` (`0.90%`, all `uart -> can`; `0 / 800` on other 4)** | `17 / 1,000` (`1.70%`: `11` `uart->can`, `3` `spi->i2c`, `2` `i2c->can`, `1` `can->uart`) | `0 / 1,000` | `501 / 1,000` |
| **False-ID rate on `"unknown"` traffic (`400` traces)** | **`22 / 400` (`5.50%`: `22 / 100` `noise`, `0 / 300` structured)** | `29 / 400` (`7.25%`: `16 / 75` `dali`, `13 / 100` `noise`, `0 / 225` idle/stuck/1-Wire) | `0 / 400` (`0%`) | `344 / 400` (`86.00%`) |
| **Shared-correct `S_both` (`n = 468`) median / 95th (µs)** | **`30.89 µs`** / `169.86 µs` | **`102.63 µs`** / `200.67 µs` | n/a | n/a |
| **Shared-correct `S_both` (`n = 468`) median / 95th (bit times)** | **`22.02`** / `109.75` | **`69.95`** / `213.11` | n/a | n/a |
| **Unconditioned median / 95th (µs, own correct known)** | `36.05 µs` / `1,079.17 µs` (`n = 636`) | `108.69 µs` / `244.65 µs` (`n = 562`) | n/a | `267.05 µs` / `9,017.74 µs` |
| **Per-protocol recall (`uart / can / i2c / spi / ws2812`, `/200`)** | `46 / 48 / 197 / 174 / 171` | `2 / 106 / 144 / 117 / 193` | `0 / 0 / 0 / 0 / 0` | — |
| **Highest bit rate handled on RTL (core cycles/bit)** | SPI `6.25` cyc/SCLK, CAN `50.0` cyc/bit, WS2812 `62.5` cyc/bit, UART `108.5` cyc/bit, I2C `125.0` cyc/SCL | `14.0` cyc/bit NRZ capture stride (aliases at `13` cyc/bit) | — | — |

### 2. Step-by-Step Arithmetic Check of the Decision Rule

1. **Qualification Gate 1 (`wrong_count <= 14` of `1,400` = `1.00%`)**:
   - `classify_rules.asm`: `31 / 1,400 = 0.02214 > 0.01000` (`31 > 14`) -> **does not qualify** on the full 5-protocol list.
   - `classify_learned.asm`: `46 / 1,400 = 0.03286 > 0.01000` (`46 > 14`) -> **does not qualify** on the full 5-protocol list.
2. **Qualification Gate 2 (`correct_known >= 500` of `1,000` = `50.00%`, and `>= 1` per protocol)**:
   - `classify_rules.asm`: `636 >= 500`, `min_proto = 46 >= 1` -> **passes Gate 2**.
   - `classify_learned.asm`: `562 >= 500`, `min_proto = 2 >= 1` -> **passes Gate 2** (though continuous-baud `uart` drops to `2 / 200 = 1.0%`).
3. **Speed & `10%` tie-break check (recorded for transparency on `S_both`, `n = 468`)**:
   - `median_rules_intersection_ns = 30,891.5 ns` (`30.89 µs`); `0.90 × 30.8915 µs = 27.80235 µs`.
   - `median_learned_intersection_ns = 102,632.5 ns` (`102.63 µs` > `30.89 µs`): `classify_rules.asm` is **`3.32×` faster** on their shared-correct intersection.
4. **Rule verdict on full 5-protocol set**: **`neither_qualifies`**. Per #869
   (*"If neither qualifies, cut the protocol list and record that. Do not relax
   the threshold after seeing results."*), **the `1.00%` (`14 / 1,400`)
   threshold is not relaxed**.

### 3. Why `--split test` Exceeded `1.00%` and How Cutting the Protocol List Resolves It

Two distribution shifts between `--split train` (where `classify_rules.asm`
scored `0.03%` wrong names and `classify_learned.asm` scored `0.00%` on
validation) and `--split test` explain the wrong-name counts:

1. **Continuous untabulated bit rates in the single-wire `UART` / `CAN` overlap
   band (`50 kbit/s .. 460.8 kbaud`)**: `--split train` drew baud rates from
   discrete common-rate tables (`RANGES`), whereas `--split test` drew rates
   continuously across the band with wider clock offsets and `25%` mid-frame
   starts. In `classify_rules.asm`, `9 / 200` continuous-baud UART traces had an
   early `>= 14T` inter-byte idle gap without a `6T..9T` low run in the first
   `18` edges (`uart -> can`), while `0 / 800` cross-confusions occurred across
   `{can, i2c, spi, ws2812}`. In `classify_learned.asm`, the `16` fixed
   poll-width buckets overfit the discrete training baud table, causing
   continuous-baud UART recall to collapse to `2 / 200` (`1.0%`) with `11 / 200`
   `uart -> can` wrong names.
2. **Unconstrained uniform random-edge broadband `noise` (`100` of the `400`
   `"unknown"` traces)**: On **structured** unknown protocols and line faults
   (`idle` `50`, `stuck` `100`, `dali` `75`, `onewire` `75` = `300` traces),
   `classify_rules.asm` committed **`0 / 300` (`0.00%`) false protocol IDs**
   (versus `16 / 75` DALI-as-WS2812 false IDs on `classify_learned.asm`). All
   `22` unknown-traffic errors of `classify_rules.asm` came from broadband
   random `noise` (`7 -> can`, `9 -> i2c`, `2 -> spi`, `4 -> uart`).

Cutting the single-wire asynchronous NRZ pair from the `<= 1.00%`-guaranteed
passive pulse-width auto-identification set satisfies the unrelaxed `<= 1.00%`
(`<= 14 / 1,400`) wrong-name threshold on `classify_rules.asm`:

| Admitted auto-identification protocol list | `classify_rules.asm` wrong names (all `1,400` traces) | `classify_rules.asm` recall on admitted protocols | `classify_learned.asm` wrong names (all `1,400` traces) | Qualifies at unrelaxed `<= 1.00%` (`<= 14 / 1,400`)? |
|---|---|---|---|---|
| Full 5-protocol set (`uart, can, i2c, spi, ws2812`) | `31 / 1,400` (`2.21%` `[1.56%, 3.13%]`) | `636 / 1,000` (`63.6%`) | `46 / 1,400` (`3.29%`) | Neither |
| **Cut single-wire NRZ (`i2c, spi, ws2812`)** | **`11 / 1,400` (`0.79%` `[0.44%, 1.40%]`)** | **`542 / 600` (`90.3%`, `0` known cross-confusions)** | `28 / 1,400` (`2.00%`) | **`classify_rules.asm` ONLY** |
| **Cut `can` & `i2c` (`uart, spi, ws2812`)** | **`6 / 1,400` (`0.43%` `[0.20%, 0.93%]`)** | **`391 / 600` (`65.2%`, `0` known cross-confusions)** | `27 / 1,400` (`1.93%`) | **`classify_rules.asm` ONLY** |

### 4. Companion Held-Back Real-Capture Check (`#878`, `76` `sigrok-dumps` Captures on RTL)

Running both RTL firmware images once on `#878`'s `76` held-back public-domain
logic-analyser captures (`sigrokproject/sigrok-dumps` @ `0ad13477`, set SHA-256
`f40e4c9f2b24a12531669c1986483275726c12034ae84b7c9b9d0e4ad8b269aa`; `can` and
`ws2812` reported strictly as integer counts per `#878`):

- **`classify_rules.asm`**: **`39 / 65` known captures named** (`i2c`: `30/31`,
  `uart`: `8/20`, `ws2812`: `1` of `1` count-only, `can`: `0` of `6` count-only,
  `spi`: `0/7`), **`4 / 76` wrong names** (`1` on `spi`, `3` on `unknown`),
  unconditioned median `90.66 µs`, `S_both` (`n = 7`) median **`165.68 µs`**.
- **`classify_learned.asm`**: **`10 / 65` known captures named** (`i2c`: `6/31`,
  `uart`: `2/20`, `spi`: `1/7`, `ws2812`: `1` of `1` count-only, `can`: `0` of
  `6` count-only), **`2 / 76` wrong names** (`0` on known, `2` on `unknown`),
  unconditioned median `189.08 µs`, `S_both` (`n = 7`) median **`175.42 µs`**.

**Operator review note (#869 comment `8026378851`).** While `classify_rules.asm`
names **`3.9×` more real known captures** (`39/65` vs `10/65`) and is faster on
`S_both` (`165.68 µs` vs `175.42 µs`), `classify_learned.asm` committed fewer
raw wrong names on the real-capture set (`2/76` vs `4/76`) by abstaining
(`"unknown"`) on `55 / 65` (`84.6%`) of real known captures. Because the primary
5-protocol contest outcome is `neither_qualifies` and the real-capture raw
wrong-name count leans toward `classify_learned.asm`'s high-abstention regime,
this `Proposed` record places the protocol-list cut and default Slot-1 choice
explicitly before the operator.

## Decision (Proposed)

1. **Record `neither_qualifies` on the unrelaxed 5-protocol `#864` contest and
   cut the `<= 1.00%`-claimed passive pulse-width auto-identification set to
   `{i2c, spi, ws2812}`** (`11 / 1,400 = 0.79%` wrong names, `542 / 600 = 90.3%`
   recall on `classify_rules.asm`), without relaxing the `1.00%` threshold.
2. **Select `firmware/asm/classify_rules.asm` (`236` words) as the default
   Slot-1 classifier firmware for Epic #862 Phase 3 (#870) and #891**, with the
   following explicit engineering contract for single-wire `CAN` and `UART`:
   - `classify_rules.asm` outperforms `classify_learned.asm` on every `#864`
     summary metric (`2.21%` vs `3.29%` wrong names, `63.60%` vs `56.20%` known
     recall, `23.0%` vs `1.0%` continuous-baud UART recall, `30.89 µs` vs
     `102.63 µs` `S_both` median time to recognition, and `236` vs `243` words)
     and is the only candidate that recognizes continuous-baud UART often enough
     to exercise `#870`'s UART and CAN legs.
   - Because single-wire `CAN` / `UART` pulse-width classification alone carries
     a `2.21%` wrong-name rate when exposed to unconstrained broadband noise,
     any protocol peer loaded into `Engine 2` by `supervisor.asm` on a `0x04`
     (`can`) or `0x02` (`uart`) verdict **must remain passive (`uio_oe[7:4] == 0`)
     until it observes a valid bus-idle window and frame-level framing/CRC** before
     driving `TXD` / `ACK` (matching `#870`'s bus-idle + CRC-checked retry
     acknowledgement design).
3. **Keep `firmware/asm/classify_learned.asm` (`243` words) shipped, verified,
   and documented in the repository** alongside `classify_rules.asm`:
   - It uses the identical DR 0030 `VERDICT_MBOX_BYTES` mailbox contract and
     `uio[7:4]` passive-listening pin map, so swapping Slot 1 between
     `classify_rules.hex` and `classify_learned.hex` requires zero changes to
     `supervisor.asm` or any protocol slot.
   - It achieves `2.2×` higher CAN recall (`106 / 200 = 53.0%` vs `48 / 200 = 24.0%`)
     and `96.5%` WS2812 recall (`193 / 200`) on `--split test`, providing a
     reproducible `54`-byte ternary machine-learning baseline on the frozen
     16-opcode ISA (`verification/classifier/train.py --check`,
     `firmware/tools/gen_classify_learned.py --check`).
