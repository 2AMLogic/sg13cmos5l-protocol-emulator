# 0031: Low-Speed USB Receive on the Frozen Four-Engine ISA — Cycle Budgets and a Go/No-Go

Status: **Proposed 2026-12-24.** It goes to ratification through the two-key
(`RATIFY-KEY`) mechanism on the PR that carries it (`spec/README.md`, "How
ratification works here"). It adds no RTL, no instruction and no firmware
image, edits no pinned file (`scripts/check_isa_freeze.py` is unaffected),
changes no target-spec value and makes no row met. It does not edit
[`0015`](0015-stretch-protocols-with-neutral-primitives.md): that record's
verdict row "Low-speed USB RX — Defer — P4 — until P4 is admitted" and its
2026-12-12 note stand as written. The record that would lift the deferral is
Step 2's (§ 9), and it needs the keys because it revisits a ratified verdict.
Date: 2026-12-24
Issue: #858 (Step 1 of the original request; Step 2 is filed from § 9).
Builds on DR [`0001`](0001-isa.md) (instruction costs), [`0012`](0012-control-space-and-runtime-pin-direction.md)
(`UIO_DIR`, control space), [`0015`](0015-stretch-protocols-with-neutral-primitives.md) (P1 CRC, P2
NRZI/bit-stuff, the TX-only verdict and its deferral of receive),
[`0021`](0021-async-input-sampling.md) (`IN` samples a pin with no synchronizer)
and [`0027`](0027-multi-engine-8x4-architecture.md) (four engines, the
mailbox). It extends the receive part of the baseline worksheet
[`0011`](0011-stretch-protocols-feasibility.md) and changes nothing in it.

**Numbering note.** `origin/main` at `41f365834` carries DRs 0001–0029 (no
0019; 0029 is 10BASE-T transmit), and open PR #930 holds 0030. This record is
0031.

## 1. Scope

Issue #858 as curated on 2026-12-24: **Step 1 only** — a cycle budget for one
receive engine at 50 MHz and 60 MHz, a budget for answering inside the USB
turnaround limit, a resource plan, and a written go or no-go, separately for
(a) receive-only and (b) enumeration. No receive or enumeration firmware, no
host model and no bench: those are Step 2, filed in § 9 if the verdict is go.

## 2. Context

- **What exists.** `firmware/asm/usb_ls_tx.asm` transmits low-speed packets
  (DR 0015, dated note 2026-12-12: 247 words, 33 cycles per bit, graded by an
  independent decoder at RTL, gate level and with SDF). The chip cannot
  receive, so it is not a USB device.
- **Why receive was deferred.** DR 0015 § Verdicts ties both receive verdicts
  to P4, an edge-locked sampler in RTL: "until P4 is admitted". P4 was not
  admitted, and the 2026-12-12 note defers Low-Speed USB RX past 2027-01-18.
  DR 0011's baseline receive schedule is a 3-cycle poll loop with about ten
  instructions of per-bit work "estimate, not a schedule", no CRC check and no
  register allocation.
- **What changed since.** DR 0027 (ratified 2026-12-12) put four engines on
  the die, each with its own 256 words, its own P1 and P2, and a one-byte
  mailbox between them. Receive and transmit no longer share one core, one
  program memory or four registers. Nobody has budgeted receive on that
  hardware.
- **The competition.** Low-speed USB is one of the two stretch goals it
  names. Submissions are due 2027-01-18.

### 2.1 USB 2.0 figures used

Read from the USB-IF release of 2024-09-27 (`usb_20_20250603.zip`, which
contains `usb_20_20240927/usb_20.pdf`), the same release DR 0011's section
numbers were checked against. The text was downloaded and read for this
record; it is not committed. Every figure below is quoted from that text, not
from memory.

| Fact | USB 2.0 | Value used here |
|---|---|---|
| NRZI: `1` holds the level, `0` changes it | §7.1.8 | decode rule |
| A `0` is inserted after six consecutive `1`s, counting from the `1` that ends SYNC; a receiver that sees seven `1`s must ignore the packet; EOP dribble adds one bit to the last data bit, so a receiver must accept up to six full bit times with no transition before EOP | §7.1.9, §7.1.9.1, Figure 7-33 | de-stuff rule; E2 stops the CRC at the field end |
| SYNC is 3 KJ pairs then 2 K: eight symbols | §7.1.10 | E1 delivers it as bits; E2 drops the first eight |
| Low-speed device transmit rate 1.50 Mbit/s ±1.5 %; hosts and hubs ±0.05 % at any speed | §7.1.11 | worst-case offset between the host's bit and ours: 1.5 %, 0.5 cycle per bit |
| Receiver must decode transitions ±a quarter bit cell from the nominal edge position | §7.1.15.1 | ±166.7 ns = ±8.33 cycles |
| Low-speed downstream jitter budget: host source total 14 ns, hub with the low-speed device 45 ns, remaining hubs 12 ns → "Jitter Specification" 71 ns; function frequency tolerance 10 ns/bit → 70 ns over 7 bits; function receiver budget 141 ns. Note to the table: with the host directly connected it must meet the 71 ns row itself | Table 7-5 | edge displacement ±71 ns = ±3.55 cycles, on top of our own ±1.5 % |
| Transmitter's SE0 for EOP is 1.25–1.50 µs; a receiver may see as little as 670 ns; EOP is SE0 for two bit times then J for one, and SE0→J ends the packet | §7.1.13.2.1, §7.1.7.4.1, Table 7-2 | E1 reports SE0 as soon as it sees it |
| **Turnaround.** Inter-packet delay is measured from the SE0→J transition at the end of the EOP to the J→K transition that starts the next packet. A device must leave at least two bit times. A function's response is at most 6.5 bit times with a detachable cable, 7.5 with a captive one, at the device's receptacle | §7.1.18.1, Table 7-14 (`TIPD` min 2, `TRSPIPD1` max 6.5, `TRSPIPD2` max 7.5) | 66.7 to 216.7 cycles at 33.33 cycles per bit |
| A host response (an ACK to a device's data packet) is at most 7.5 bit times; the device times out between 16 and 18 bit times | §7.1.18.1, §7.1.19.1 | the host's ACK arrives ≤ 7.5 bit times after our EOP |
| Reset: a low-/full-speed device that sees SE0 for more than 2.5 µs may treat it as reset; it must have taken effect before the reset ends; hubs drive reset for at least 10 ms; recovery time 10 ms | §7.1.7.5, Table 7-14 (`TDETRST` 2.5–10 000 µs, `TRSTRCY` 10 ms) | E2's threshold sits between 2 ms and 8 ms (§5.5) |
| Low-speed rise and fall 75–300 ns, matched to ±20 %, crossover 1.3–2.0 V | §7.1.2.1 | **not** in this budget (§ 8) |

## 3. Method, and what is and is not a number

Every figure in this record carries one of three labels.

- **[counted]** is read from the assembler's own listing of a committed
  sketch, or re-added from those listings by the rule stated with it. The sketches are in `spec/decision-records/sketches/` beside this
  file and are assembled with the frozen assembler
  (`firmware/tools/asm.py`, DR 0003):
  `0031-e0-usb-ls-supervisor.asm`, `0031-e1-usb-ls-line-engine.asm`,
  `0031-e2-usb-ls-protocol-engine.asm`, `0031-e3-usb-ls-response-start.asm`.
- **[modelled]** comes from running a sketch in the ISA reference model
  (`verification/reference_models/isa.py`, `MultiEngineEmulator`) against a
  waveform built by the committed independent encoder
  (`verification/reference_models/usb_ls.py`). `0031_recount.py` in the same
  directory re-adds the [counted] figures of §5.1, §5.2 and §6 and the sketch
  sizes of §4 from the listing,
  runs E1 in that model, and runs E1 feeding E2. **It is not the RTL, not a netlist, not a cocotb bench, and nothing
  it prints is recorded under `verification/records/`.** It shows that the
  schedule's arithmetic holds; it is not evidence that the chip receives
  anything.
- **[estimated]** is a judgement with its basis stated.

**The multi-engine model is not itself checked against the RTL.** The lockstep
test (`verification/test_isa_lockstep.py`) is single-engine, and the
multi-engine cocotb benches do not use `MultiEngineEmulator`. Its cycle
alignment between engines, including the 8-cycle drain margin it measures on a
mailbox with no backpressure, is untested against RTL. §5.4's bound is
arithmetic over the listings and does not rest on that margin. Every [modelled] figure that
involves two engines carries that limit; Step 2's bench (#913) is what tests
it.

The sketches are **not firmware**. They live outside `firmware/asm/`, so
`check_firmware.py` does not build them and `check_protocol_pin_roles.py` does
not grade their pins. They are the parts of each engine whose cycle count this
record needs, written so the count is not a hand tally; Step 2 may restructure
all of them.

Not done here, in any form: an RTL, gate-level or SDF simulation of a
receiver; a pad, board or cable model; metastability (DR 0021); a real host.

## 4. The plan these budgets are for

Four engines, one job each. Engine numbers are DR 0027's.

| Engine | Job | Writes | Reads |
|---|---|---|---|
| **E0** supervisor | hands `uio[1:0]` to E3, starts E1–E3, halts | `ENG_CTRL`, `PIN_UIO_MASK` | — |
| **E1** line engine | start-of-packet, bit timing, NRZI decode, SE0 and EOP | one mailbox byte per wire bit, two event bytes | `uio_in` |
| **E2** protocol engine | de-stuff (its own P2), CRC (its own P1), bytes, PID, tokens, reset timer, decides every reply | one request byte per reply to E3 | E1's mailbox bytes |
| **E3** transmitter | the reply: SYNC, PID, data and CRC (its own P1), NRZI and stuffing (its own P2), EOP, release | `UIO_OUT`, `UIO_DIR` | E2's request bytes |

Mailbox routes are the DR 0027 reset default ring (1→2, 2→3), so no program
writes `MBOX_STATUS`.

**Pins.** `uio[0]` = D+, `uio[1]` = D−, the positions the TX profile
(`usb_ls_tx`) uses on `uo_out`, so `RCTL LINE_OUT` → `{D−, D+}` drives the pair
unchanged. Low-speed J is `0x02`, K `0x01`, SE0 `0x00`. Only E3 may drive
them: E0 writes `PIN_UIO_MASK = 0x03` for target 3, which also takes the pair
away from E0 (`uio_mask[0]` becomes `0xFC`). `UIO_DIR[1:0]` is `0` from reset
until E3 answers, `11` from before its first SYNC symbol until the EOP's J bit
time has lasted one bit, then `0` again (§7.1.7.4.1: "asserted for one bit
time and then both the D+ and D- output drivers are placed in their
high-impedance state"). `UIO_OD` stays `0`. `uio_in` is readable by every
engine whatever drives the pad, which is how E1 watches E3's own packets.
`uo_out[7:0]` and `uio[7:2]` are not used.

**Loading.** DR 0027 path A, the banked `MODE=1` serial load, in one load
phase: `ui_in[7]` stays high while the loader steps `ui_in[3:2]` through
banks 0–3 and shifts each program in on `ui_in[0]`. A bank commits only while
it is selected and holds its bit counter and write pointer otherwise
(`rtl/protocol_program_memory.v`, `load_wen`), and reports `serial_loaded`
when `MODE` drops if it committed at least one word. Path B (`SEC_PM_LO`)
cannot carry this plan: E0's 256 words cannot hold three other programs as
immediates. The boot ROM's SPI-flash and UART paths load bank 0 only.

**De-stuffing on receive, traced.** P2 was built to encode. Its run counter
also works in reverse, and this is the trace, from `rtl/protocol_core.v`
(`line_due`, `line_e`, `line_cnt_n`, the `CTL_LINE_PUT` case): with
`LINE_CFG = 0x64` (NRZ mode, rule "after N ones", N = 6), a `WCTL LINE_PUT`
presents one bit and `line_cnt` counts consecutive `1`s, resetting on a `0`.
`line_due` is true when `line_cnt == 6`, i.e. on the seventh bit presented
after six `1`s; then `line_stuf` is set, a `0` is emitted in its place and
the count returns to 0. A transmitter presents *data* bits and P2 inserts the
`0`; a receiver presents *wire* bits and P2 raises `LINE_STUF` exactly on the
`0` that follows six `1`s, which on a valid stream is the stuffed bit (§7.1.9).
Either way the counter sees the same sequence, so E2 can run its own P2 as a
de-stuffer with one `LINE_PUT` and one `RCTL LINE_STUF` per bit, and no
register spent on a count. `LINE_STUF` raised on a presented `1` is a
bit-stuffing error (§7.1.9.1).

## 5. Receive cycle budget at 50 MHz

A low-speed bit is 666.67 ns = **33.333 core cycles**. That figure assumes a
50 MHz (20 ns) core clock, which is target-spec row 4 and is **`unmet`**
(`spec/gap-to-submission.md`): post-route, the **LibreLane** sign-off flow and
`klt sta` on the same routed design both close 20 ns at the three
macro-characterized corners of DR 0007, while min/max-RC interconnect corners
and a silicon clock are unmeasured. Those are results for the design as built,
not for anything in this record.

Every number in §5.1
is [counted] from the listing of `0031-e1-usb-ls-line-engine.asm`
(`CYCLES` lines quoted in Appendix A); §5.2 is [counted] from
`0031-e2-usb-ls-protocol-engine.asm`; §5.3 and §5.4 are [modelled]; §5.5 is
[estimated].

### 5.1 E1, the line engine

E1 does not sample bit centres. For each wire bit it opens a **window of
seven polls** and asks one question: did the level change while the window was
open? A change is a `0`, none is a `1` (NRZI, §7.1.8). Every change it sees
also *times* the window that follows, so the schedule re-locks on every `0`,
and the fraction (33.333) is spent by alternating two copies of the cell, 33
and 34 cycles, while the line holds six `1`s at most. SE0 is recognised by
level, not by timing, so an EOP is caught however long the last `1` ran.

Registers: `R0` sample / bit / event code, `R1` current level (masked),
`R2` = `0x01` (K, idle poll only), `R3` = `0x03` (D+/D− mask). Mailbox bytes
to E2: `0x00` wire bit 0, `0x01` wire bit 1, `0xFF` SE0 seen, `0xFE` the line
left SE0.

| Path | Instructions | Cycles |
|---|---|---|
| Idle poll, one iteration (`IN`, `AND`, `XOR`, `BZ`, `XOR`, `BZ`) | 6 words | 6 |
| Start of packet seen: `sop` → first cell `IN` (`e1_sop`) | `LDI`,`LDI`,`WCTL`,`WAIT 12`,`JMP` | 17 |
| Cell window: seven polls of `IN`, `AND`, `XOR`, `BNZ found` (`e1_cell_a_window`, `e1_cell_b_window`) | 28 words | 28 |
| **Bit 1, cell A**: window + `LDI`, mailbox write, `WAIT 1`, `JMP` (`e1_cell_a_one` = 5) | 32 words | **33** |
| **Bit 1, cell B**: window + `LDI`, mailbox write, `WAIT 2`, `JMP` (`e1_cell_b_one` = 6) | 32 words | **34** |
| Change seen by poll *j*: cell `IN` → `found` entry | *j* polls | 4·*j* |
| `found` entry → next cell `IN` (`e1_found`: re-read, `AND`, `MOV`, `AND`, `BZ`, `LDI`, `WCTL`, `WAIT 11`, `JMP`) | 9 words | 20 |
| **Change seen by poll *j*: cell `IN` → next cell `IN** | | **4·*j* + 20** (24 … 48) |
| `found`, SE0 branch: `LDI 0xFF`, mailbox write, then a 3-cycle poll while SE0 | 9 words | not timed |
| Program | **97 words** of 256 | |

The worst-case path, re-added: a bit-1 cell is 28 + 1 + 1 + 2 + 1 = **33**
(cell A) or 28 + 1 + 1 + 3 + 1 = **34** (cell B); a change seen by the last
poll is 28 + 20 = 48 cycles from the cell's first `IN`, but that is 24 cycles
after the `IN` that saw the change, and the next change cannot come sooner
than 26 cycles after the previous one (§5.3). `0031_recount.py` re-adds each
row from the assembler's per-instruction costs and fails on any difference.

The bit-1 cell has **2 cycles of slack** (the `WAIT 1`) in cell A and 3 in
cell B. Nothing more fits in it: that is why E1 neither counts bits nor
de-stuffs (§7, alternatives 4 and 6). The change path has 12 cycles of pad.

**The level is re-read; the change is not.** The poll that sees a change
sampled the line at the edge itself, and nothing synchronises `IN` (DR 0021).
`found` reads the level again four cycles later and latches only that second
read into `R1`, so a sample that resolved the wrong way is not carried into
later polls. It does **not** check that the second read differs from the old
level: a spurious entry into `found` (a bad first sample, a glitch) writes
`0x00` anyway, which injects a false `0` bit and re-times the window from a
false edge. Nothing in E1 catches that. It is contained the way SE1 is (§8):
the packet's CRC check is expected to reject it, which is not a proof that no
false bit passes. The start-of-packet branch is single-shot too: after idle J,
K is the only state a valid bus goes to (SE0 is the other branch).

### 5.2 E2, the protocol engine

Registers: `R0` byte from the mailbox / temporary, `R1` byte under assembly,
`R2` = `0x80` (set on event bytes), `R3` bits still to come. `AND` writes its
destination, so the bit is presented to P2 and shifted into `R1` first, then
the event test destroys `R0`, and only then is the stuff flag read. The mailbox
byte is read once (§5.4). An event byte therefore also reaches P2 and `R1`;
`init` rewrites `LINE_CFG` and reloads `R3`, and `R1[0]` still tells `0xFF`
from `0xFE`. `CRC_BIT` follows the stuff
test and takes `R1[0]`, so a stuffed bit never reaches P1; the stuffed path
shifts the bit back out of `R1`. Bytes come out bit-reversed (first received
bit in bit 7).

| Path | Cycles |
|---|---|
| Inbox poll, one iteration (`RCTL MBOX_STATUS`, `AND R0,R2`, `BZ`; `e2_poll`) | 3 |
| Ordinary bit: pop, `LINE_PUT`, `SHF`, `OR`, event test, stuff test, `CRC_BIT`, count, back to the poll (`e2_bit`) | 14 |
| Byte boundary (`e2_bit` − `JMP` + `e2_byte_end`: byte out, count reloaded) | 16 |
| Stuffed bit (pop → `stuffed`: check it is `0`, undo the shift → back to the poll) | 14 |
| Reject loop after a stuff error: poll, or pop and discard one data bit (`e2_reject_poll`, `e2_reject_bit`) | 3 + 3 |
| Event byte: pop, `LINE_PUT`, `SHF`, `OR`, event test, `JMP init`, per-packet reset, back to the poll (`e2_event`, `e2_init`) | 12 |
| Sketch | 37 words |

So E2 is busy for at most 16 cycles per wire bit out of the 33 it has, **in
the sketch**. The sketch feeds `CRC_BIT` every de-stuffed bit, and 14/16
**exclude the CRC field gate**.

**The field gate. [estimated]** P1 starts after the PID, which is linear code
on the first two bytes. The end is harder: a DATA packet's length is known
only at EOP, after any dribble bit has already gone into P1, so no per-bit
test can leave it out. Instead E2 takes the CRC verdict at **every byte
boundary** and keeps the last one. A packet's data ends on a byte boundary
and dribble is one bit, so it never completes another byte; the
verdict at the last completed byte is the packet's. At a boundary `R0` and
`R1` are free (the byte has been sent): read `CRC_NEXT`, `LDI`, `XOR`, `BNZ`
for the low residual byte, the same four again for the high byte only if the
low one matched, then rewind the read pointer (`LDI`, `WCTL CRC_CFG`) and
`JMP`. The verdict's home is the program counter (two copies of the bit loop,
one for "last byte checked good", about 30 more words). By hand, the boundary
grows from 16 to about **22** cycles when the low byte differs and **26** when
both match. This is not assembled or modelled; #913 must count it, against the
27-cycle budget of §5.4.

`0031_recount.py` part 3 runs E1 and E2 together in the reference model on the
in-budget waveforms of §5.3 (single packets and a token with its data packet
back to back, clock −1.5 %, nominal, +1.5 %):
E2's de-stuffed bytes and the CRC register over them are exact in **1620 / 1620**
runs (the same six start delays), with P1 seeded from outside the sketch.
**[modelled]**

**Per-packet state.** P2's run count outlives a packet: only a `WCTL
LINE_CFG` or reset clears it (`rtl/protocol_core.v`). Five trailing `1`s and
one dribble bit leave it at 6, and the next packet's first SYNC `0` would then
be flagged as stuffed and dropped. Dribble bits also consume `R3`, the bit
count. E2 owns both: every event byte jumps back to `init`, which rewrites
`LINE_CFG` and reloads `R3`, 12 cycles from the pop. The next packet can start
no sooner than the minimum inter-packet delay after *t*ref (`TIPD` ≥ 2 bit
times, about 66 cycles), and even §6's latest pop of `0xFE`, by *t*ref + 47,
leaves those 12 cycles inside it. A rejected packet is discarded up to its event byte and leaves by the
same path. P1's seed is per-packet state too; the sketch does not set P1, so
Step 2 must re-seed it here. **[counted]**

**Dribble and P2.** Dribble (§7.1.9.1, Figure 7-33) stretches the last data
bit before EOP, so it decodes as **one** extra `1` *added to* whatever run of
`1`s the packet ends in. The stuffer bounds that run at five on the wire (a
sixth `1` is followed by a stuffed `0`), so with dribble it reaches six at most.
That is the "six full bit times with no transitions" a receiver must accept; it
is the whole run, not six dribble bits. P2 raises `LINE_STUF` only on the bit
after six `1`s, so no legal packet raises it on a `1`, and E2 rejects on a
seventh `1` as §7.1.9.1 requires, with no departure. `gf12-usb2-phy`'s EOP
bench reads dribble the same way. An earlier draft of this record read the six
as dribble alone and carried a tail loop for it; both are removed.

Part 3 runs dribble of 0 and 1 bit times over the clock and jitter settings of
§5.3 (start delay 0), on the cases above, two packets whose wire bits end in
five `1`s, and each of those two followed by a second packet, with the dribble
on every packet: E2 takes its `event` exit with the bytes unchanged in
**900 / 900** runs, and the ungated CRC register has moved in all 450 with
dribble, which is why the gate above is needed. A stuffed `0` sent as `1`
mid-packet takes the `reject` exit and the token behind it is received. A
second held bit after five `1`s (a seventh `1`) is rejected in both payloads
(control). With the per-packet reset removed, the second packet is wrong in
both pairs at one dribble bit (control). The smallest drain margin over these
runs is 8 cycles (§5.4). **[modelled]**

The rest of E2's work happens between packets, when it has at least an EOP (2
bit times, of which a receiver may see only 670 ns) and the minimum inter-packet
delay (2 bit times, the host's driven J included) — about 100 cycles from
`0xFF`, and usually far more — for each of: CRC check
(two `RCTL CRC_NEXT` and two compares, about 8), PID check and dispatch
(about 12), address match (about 8), the request to E3 (1). **[estimated]**

### 5.3 Does E1's window catch every transition? [counted + modelled]

Let *e* be a change and ê the time E1 assigns it: the `IN` of the poll that
saw it, less 2. For a change found by polls 2–7 of a cell window, the true
change fell in the four cycles before that `IN`, so ê = *e* + *q* with *q* in
±2 (a change older than its window, found by poll 1, is covered below). The
next window's `IN`s are at ê + 26, 30, …, 50.
The next change is at *e* + 33.333 + δ. δ is its displacement: the host's
jitter, up to ±71 ns = ±3.55 cycles (Table 7-5), plus our clock error over
the bits since the last change, ±1.5 % × 33.333 = ±0.5 cycle per bit
(§7.1.11), up to seven bits: |δ| ≤ 3.55 + 3.5 = 7.05. The 33/34 alternation
is already in the integer window positions below; the late side nevertheless
carries 1 extra cycle for it (δ ≤ +8.05), which is conservative.

- **Latest change still seen.** After six `1`s the seventh cell's last `IN`
  is at ê + 26 + 201 + 24 = ê + 251. The change is missed (decoded `1`, the
  packet is then lost to the CRC check) only if 233.333 + δ − *q* > 251.25,
  i.e. δ > 15.9. The budget needs δ ≤ +8.05. **Margin 7.85 cycles.**
- **Earliest change still put in its own bit.** After five `1`s the sixth
  cell's last `IN` is at ê + 26 + 167 + 24 = ê + 217. A change that lands
  there or earlier is credited to the bit before it only if 233.333 + δ − *q*
  ≤ 217.25, i.e. δ ≤ −14.08. The budget needs δ ≥ −7.05. **Margin 7.0 cycles.**
  A change that arrives before its window opens at all is still caught by the
  window's first poll and decoded in the right bit; only its timing is late.
- **Which bound these margins are against.** Both are against Table 7-5's
  141 ns budget between consecutive transitions (±71 ns of edge jitter plus
  our clock). §7.1.15.1's quarter bit cell (±8.33 cycles), taken as the
  displacement between consecutive transitions and with the clock error of
  3.5 cycles added, also fits, with less to spare: 4.07 cycles late and 2.25
  early. Two successive edges each a quarter bit from nominal in opposite
  directions (16.67 cycles) would not be decoded; this record budgets Table
  7-5, not that case. [estimated, by hand]
- **The start of packet is different.** The J→K edge that opens a packet is
  found by the 6-cycle idle poll, not a cell poll. With that `IN` at I0, the
  first cell `IN` is at I0 + 21 (`sop` entry at I0 + 4, then `e1_sop` = 17),
  so ê = I0 − 5 while the edge lies anywhere in the six cycles up to I0:
  *q* is in [−5, +1], **not ±2**, and the margins above do not apply to the
  first window. SYNC is KJKJKJKK, so its second symbol is always a change,
  one bit after the edge, with |δ| ≤ 3.55 + 0.5 = 4.05. It is due between
  ê + 33.33 − 1 − 4.05 ≈ ê + 28.3 and ê + 33.33 + 5 + 4.05 ≈ ê + 42.4, inside
  the window's ê + 26 … 50, and the cell poll that finds it re-times E1 to
  *q* in ±2 from then on.
- A change never falls between two windows unobserved: the line stays at its
  new level until the next change, a bit time away, and the first poll of the
  next window sees it.

`0031_recount.py` runs E1 under `MultiEngineEmulator` with six packets (a
SETUP token; the 8-byte SETUP payload; 8 × `0xFF`, a stuff bit every seventh
bit; 8 × `0x00`, a change every bit; 64 random bytes, about 560 wire bits;
the token followed by its data packet back to back), each with our clock at
−1.5 %, nominal and +1.5 %, edge jitter none, alternating, or seeded random,
at 0, 18 and 35 ns per edge (two consecutive edges then differ by up to 71
ns, the whole "Jitter Specification" row), and each of those with the first
packet delayed by 0 to 5 cycles, so the start-of-packet edge meets every cycle
of the 6-cycle idle poll. The paired-transition column of Table 7-5 is not
budgeted separately: E1 times each window from the last change alone and
never measures across two transitions. The rows below the SE0 row were run at
delay 0 only. **[modelled]**

| Result | Value |
|---|---|
| Packets whose mailbox stream is exactly the wire bits, then `0xFF`, `0xFE` | **1620 / 1620** |
| Latest poll index any change needed | 5 of 7 |
| Detecting `IN` after the true change | ≤ 4.00 cycles |
| Edge-time estimate error (ê − *e*), changes found by a cell poll | ≤ 2.00 cycles |
| *q* at the start of packet | −5.00 … +0.92 cycles |
| Closest two mailbox writes | 14 cycles |
| Smallest span of two consecutive inter-write gaps | 47 cycles |
| SE0 byte written, after the SE0 began | ≤ 14.23 cycles |
| Same sweep with the jitter pushed past the budget (±50, 71, 100, 120, 140, 160 ns per edge) | 54/54, 54/54, 54/54, 52/54, 49/54, 36/54 |
| Controls, which must fail: clock offset ±8 %; 160 ns per edge alternating | 2/12; 3/6 |
| For information: clock offset ±5 % | 11/12 |

The controls fail, so the check can tell a working schedule from a broken
one. It holds to 100 ns per edge (200 ns between consecutive edges, 2.8
times the budget) at every clock offset, and decodes 11 of 12 at ±5 % of
clock error, because every `0` re-times the window. It was not run on the
RTL.

### 5.4 Mailbox drain [counted from §5.1 and §5.2]

`RCTL MBOX_DATA` is a pop: it asserts `mbox_clr_2`
(`src/tt_um_2amlogic_protocol_emulator.v`). E2 reads each byte once, so the
requirement is that it pops byte *n* no later than E1 writes byte *n*+1 (a
write in the same cycle as the clear wins over it, and loses nothing). An idle
E2 pops a byte at most 6 cycles after it is written. A busy E2 is back at its
poll *B* cycles after its previous pop and pops 3 cycles after that, with
*B* = 14 for an ordinary or stuffed bit and 16 at a byte boundary in the
sketch. The gaps between E1's writes, from the table in §5.1 (the `0xFF` SE0
byte is written by the same `found` path as a change and follows its gaps):

| …then | Gap (cycles) |
|---|---|
| change, then a change seen by poll *j* | 20 + 4·*j*, so ≥ 24 |
| change, then a `1` | 43 |
| `1`, then a change seen by poll *j* | 14 + 4·(*j* − 1) (cell A), 15 + 4·(*j* − 1) (cell B), so ≥ 14 |
| `1`, then a `1` | 33 or 34 |
| start of packet, then the first change | ≥ 25 |

Call *L* the delay from a byte's write to its pop. Then
*L*(next) = max(6, *L* + *B* + 3 − gap), and nothing is lost while *L* does not
exceed the gap that follows the byte. Take the byte boundary *m* with the CRC
field gate of §5.2, *B* = 26 by hand estimate:

- **Byte *m* is a `1`.** The gap before it is at least 33, so *L*(*m*) = 6. The
  shortest gap after it is 14, to a change, so *L*(*m*+1) ≤ 6 + 29 − 14 = 21.
  A gap that starts at a change is at least 24, so *m*+2 is written no earlier
  than 38 cycles after *m*'s write and *m*+1 is popped by 35: **3 cycles
  spare**, the worst case.
- **Byte *m* is a change.** *L*(*m*) ≤ 6 + 17 − 14 = 9 and the gap after it
  is at least 24, so *L*(*m*+1) ≤ 14. That is within the next gap: at least 24
  after a second change, and after a `1` (43 cycles on) E2 is idle again.

The backlog then drains: after the first case *L*(*m*+2) ≤ 21 + 17 − 24 = 14
and *L*(*m*+3) ≤ 7. With the ungated 16-cycle boundary every *L* is smaller.
Between bit bytes the bound closes for any boundary of 29 cycles or fewer (the
first case: 6 + *B* + 3 − 14 ≤ 24).

**The end of the packet is tighter.** The last bit byte is a byte boundary,
`0xFF` can follow it by 14 cycles, and `0xFE` follows `0xFF` after the SE0, not
after a `found` path, so the table above does not cover that gap. With the
shortest SE0 a receiver must accept (670 ns = 33.5 cycles, §2.1), `0xFF` is
written at most 15 cycles into the SE0 (§5.3 models ≤ 14.23) and `0xFE` no
earlier than *t*ref + 4 (§6), a gap of at least 22.5 cycles. `0xFF` is popped
within *L* ≤ 6 + *B* + 3 − 14 = *B* − 5 of its write, so **the bound closes for
any gated boundary of 27 cycles or fewer**: at the estimated 26, 1.5 cycles
spare. The 14 and 16 are [counted], 15 is [modelled]; the gated 26 is
[estimated], and #913 must assemble the gate and hold it to 27.

The 14-cycle gap occurs only when a change arrives at the very start of its
window, which in budget takes the previous estimate 2 cycles late and the
change early at once; the model's closest gap in budget was those 14 cycles.
Part 3 of `0031_recount.py` (§5.2) runs the ungated sketch and finds at least 8
cycles between E2's pop of a byte and E1's next write, with and without
dribble. **[counted + modelled]**

An overrun would be silent loss: `mbox_valid` is cleared or the byte replaced,
the packet is one wire bit short and the RTL has no overrun flag. That is why
the budget above is an acceptance limit and is not left to the CRC check.
[counted from the RTL; not run]

### 5.5 What else each engine has to do between packets [estimated]

- **E2, per packet:** drop the eight SYNC bits (the counter starts at 8 and
  the first byte is discarded); check the PID's complement (DR 0011: a 4-bit
  type plus its complement); run CRC-5 over the 11 token bits or
  CRC-16 over the payload with `CRC_BIT` per bit and `CRC_NEXT` at the end;
  take the CRC verdict at each byte boundary and keep the last, so a dribble
  bit cannot corrupt it (§5.2); keep the address and the toggle bits in program-memory data
  words (DR 0012's `PM_DATA_*`), as `ws2812.asm` keeps its pixel table.
  All eight SYNC bits must still go through `LINE_PUT`, even though their byte
  is dropped: the stuff count opens at one on SYNC's final `1` (§2.1; the same
  rule `sky130-usb2-phy`'s DR 0010, itself still Proposed, records, where getting it wrong mis-de-stuffed
  a packet). A Step 2 that skips the SYNC bits must keep that `1` in the count.
- **E2, reset:** time the gap between `0xFF` and `0xFE` with a counted
  idle loop (two registers make a 16-bit iteration count; about 20 words) and
  call it a reset somewhere between 2 ms and 8 ms, short of the 10 ms the host
  drives. §7.1.7.5 and Table 7-14 (`TDETRST`, 2.5 µs to 10 ms) permit any
  threshold in that range; the 2 ms floor is this design's choice of margin
  against long EOPs, not a requirement. A keep-alive EOP (§7.1.7.4.1: the
  keep-alive is a low-speed EOP) is a short `0xFF`/`0xFE` pair with no bits:
  ignored.
- **E2 during E3's reply:** keep popping and discard until the `0xFF`, `0xFE`
  pair of E3's own EOP has passed, so nothing stale is taken for the first
  bit of the host's next packet.
- **E3, reply:** the committed transmitter's 33-cycle slots (`usb_ls_tx.asm`,
  `.cyclesec` 33 on every path) with `UO_OUT` replaced by `UIO_OUT`; EOP, then
  `LDI 0`, `WCTL UIO_DIR` inside the J bit time to release the bus.

### 5.6 At 60 MHz

A bit is 40 cycles. Nothing in the plan needs them: the 50 MHz schedule is
the one counted and modelled. At 60 MHz a cell carries 7 more cycles and E2
and E3 gain 7 cycles per bit, but **the §5.3 margins do not all grow**: the
jitter and clock budget is fixed in nanoseconds (|δ| ≤ 141 ns, 8.46 cycles),
while the seven-poll window is fixed in cycles (span 24) and so shrinks from
480 ns to 400 ns. With the 7 cycles added as pad after the window and in the
`found` path, the latest-change bound becomes δ > 15.25 against δ ≤ 9.46 (the
same 1-cycle allowance): the late margin falls from about 157 ns to about
97 ns. The early bound becomes δ ≤ −20.75, so that margin rises from about
141 ns to about 205 ns. Spending the cycles on two more polls instead would
widen the window (span 32 cycles, 533 ns); that variant is not written or
modelled. [estimated, re-added by hand] **60 MHz has no timing evidence** (row 4;
`info.yaml` declares 50 MHz, `src/config.json` closes at 20 ns), so no claim
in this record rests on it.

## 6. Turnaround budget: answering inside the limit

The limit (§7.1.18.1): from the host's SE0→J transition (*t*ref) to our first
K, at least 2.0 bit times (66.7 cycles at our 33-cycle bit, since the minimum
is measured "with a bit time defined in terms of the response") and at most
6.5 bit times (216.7 cycles) for a device with a detachable cable. The host
gives up between 16 and 18 bit times (§7.1.19.1).

E2 decides on the `0xFF` (SE0) event and asks E3 on the `0xFE` (idle) event, so
the reply is timed from *t*ref itself. The SE0 length still matters to the
latest case. A transmitter sends 1.25–1.50 µs, but a receiver may see only
670 ns = 33.5 cycles (§2.1), and E2 is then still busy when `0xFE` lands: it
pops `0xFF` at most 21 cycles after a write that is at most 15 cycles into the
SE0 (§5.4), then spends 12 cycles on `init` [counted] and about 29 on CRC, PID,
address and dispatch (§5.2) [estimated]. So it is back at its poll by
*t*ref − 33.5 + 15 + 21 + 12 + 29 = *t*ref + 43.5. The table is that case.

| Step | Cycles after *t*ref | Label |
|---|---|---|
| SE0→J: E1's `se0wait` poll (3) sees the line leave SE0; `AND`, `BZ`, `LDI 0xFE`, `WCTL` writes `0xFE` | ≤ 7 | [counted] (≤ 3 to the detecting `IN` — 3-cycle `se0wait`, vs §5.3's 4-cycle cell poll — + 4: `AND`, `BZ`, `LDI`, `WCTL`) |
| E2: back at its poll (≤ 43.5, above), poll sees it (≤ 3), pop (1), the request is written | ≤ 55 | [estimated]: the 29 cycles of between-packet work and ≤ 7 for the branch on `0xFE` and the request byte |
| E3: poll sees it (≤ 3), `RCTL MBOX_DATA` reads the request (*T*) | ≤ 59 | 3 [counted] + 1 |
| E3: `e3_setup`, 69 cycles, 47 of them the reply pad (`LDI`, `OUT UIO_OUT`, `WAIT 44`) | ≤ 127 | [counted] (59 + 69 − 1: the section's first instruction is the `RCTL` already counted at *T*) |
| E3: `WCTL LINE_PUT`, `RCTL LINE_OUT`, `OUT UIO_OUT` | ≤ 130 | [counted] (3; `e3_first_bit` is 4 with the read that follows) |
| **First K on the pads**, one cycle after the `OUT` (DR 0001 "Drive on edge") | **≤ 131** | 3.93 bit times; includes E2's estimates |

With an SE0 long enough that E2 is idle when `0xFE` lands, the same chain gives
≤ 94 (E2's request by *t*ref + 18).

**The 2.0 bit-time floor is cleared on counted terms.** The earliest case needs
no estimate of E2's branch, only that E2 asks for the reply after popping
`0xFE`. E1 cannot see the line leave SE0 before *t*ref, so `0xFE` is written at
*t*ref + 4 at the earliest; E2 reads the status a cycle later at best and pops
3 cycles after that (8); its request write is at least one cycle on (9); E3
reads the status after that and reads the request 3 cycles later, *T* ≥
*t*ref + 13. The first K is *T* + 72 (`e3_setup`, `e3_first_bit` to `OUT`,
drive on edge), so **≥ *t*ref + 85**, 18.3 cycles (367 ns) above the
66.7-cycle minimum. The latest case is 85.7 cycles (2.6 bit times) below the
6.5 bit-time maximum.

**Why the pad is this long.** These counts are from the transition as E1's
sample sees it. §7.1.18.1 is measured on the bus, and where inside a
low-speed edge (75–300 ns, §7.1.2.1) a CMOS input changes its reading is not
bounded here (§8). The floor's margin, 367 ns, is longer than the longest
such edge, so a threshold that reads the SE0→J early by anything up to a whole
edge still leaves the reply above 2 bit times. That is arithmetic against the
specification's edge limit, not a measurement of the pad, and it assumes the
edge is one §7.1.2.1 allows. #914 may re-size the pad once it has one.

**When our drivers turn on.** `UIO_OUT` resets to `0x00`, so driving
without loading it would put SE0 on the bus. The E3 sketch writes J (`0x02`)
to `UIO_OUT` at *T* + 21, inside the pad and with `UIO_DIR` still 0, so the
drivers come on showing J [counted from the sketch and read from the RTL;
not run]. The host drives J for one bit time after its
SE0→J (§7.1.7.4.1), so until about *t*ref + 33.3. E3 writes `UIO_DIR` last,
after the pad and just ahead of the first symbol, at *T* + 68: no earlier than
**_t_ref + 81**, about 47 cycles after the host has released, and no later than
*t*ref + 127 (with E2's estimates), 4 cycles before our first K. [counted from
the sketches; only the latest case uses an estimate]

These are sums over unexecuted listings. #914 still has to assemble E2's
request path and check both sides of the turnaround on the RTL.

The same engine states receive the host's answer to a device data packet:
E1 is already in its idle poll when the host's ACK starts, since that cannot
begin until 2 bit times after our EOP's J (§7.1.18.1), and it arrives within
7.5 bit times.

The reply itself: a handshake is SYNC, PID and EOP, 19 bit times; a data
packet adds 8·*N* + 16 bits and its stuff bits, every slot 33 cycles, as the
committed transmitter already runs them [counted in `usb_ls_tx.asm`].

## 7. Alternatives considered

1. **P4, the edge-locked sampler (DR 0015 reopening condition 1).** Rejected
   for this submission. It is an ISA change under the freeze (DR 0017), it
   needs its own admission review and area re-measurement, and DR 0015's
   2026-10-10 note already finds that at the observed estimate error P4 would
   trip its condition 4. §5 shows the frozen engines do not need it.
2. **One engine receives, decodes and answers.** DR 0011's open problem, not
   answered there: receive needs the level, the mask, the byte and a count,
   four live registers plus a scratch, in a core of four; and the committed
   transmitter alone is 247 words. Rejected.
3. **Six polls.** A variant sketch that is **not committed**, so every figure
   for it here, and every comparison with it, is **[estimated]**: it cannot be
   reproduced from this tree. 89 words, window 24
   cycles, 6 cycles of slack on a bit-1 cell. It decodes every in-budget
   packet too, but its window sits early and is unbalanced: a late change is
   missed at δ > 9.92 cycles against a budget of 8.05, a margin of 1.9
   cycles (an early one has 13), and in the model it failed 1 of 50 at 71 ns
   per edge (twice the budget between consecutive edges) and 10 of 50 at
   80 ns, both at +1.5 % clock. Rejected for the seven-poll window, which
   costs 8 words and 4 cycles of slack, is balanced, and holds to 100 ns per
   edge.
4. **De-stuff in E1.** Fits: `LINE_PUT`, `RCTL LINE_STUF`, `AND`, `BNZ` on
   the bit-1 path leaves a 2- or 3-cycle pad and nothing else. Rejected
   because it leaves E1's tightest path with no room for the stuff-error
   check, and E2 has 17 cycles to spare per bit (fewer at a byte boundary with
   the CRC gate of §5.2).
5. **Sampling bit centres without timing the edges**, the reading DR 0011's
   "3-cycle poll" sketch suggests. With no edge time there is nothing to
   re-lock on: at 1.5 % the sample point drifts half a cycle per bit and
   leaves the ±8.33-cycle window after 17 bits. Rejected.
6. **E1 assembles bytes and hands bytes over.** Needs a fifth register or
   the bit position in the program counter (eight copies of a 32-word cell).
   Rejected: one byte per bit is 14 cycles apart at the closest and E2 can
   keep up (§5.4).
**Public comparator, for scale.** V-USB implements a whole low-speed device,
enumeration included, in firmware on one 8-bit AVR core at 12 MHz and up, in
roughly 1150–1400 bytes of flash (obdev.at/vusb, as read by the market-key
review of this PR; not re-fetched here). This plan spends four engines at
50 MHz, because its instruction set, four registers and unsynchronised `IN`
differ; it claims no resource advantage.

7. **Leave the deferral as it is.** The competition names low-speed USB as a
   stretch goal and the shipped design can transmit only. §5 and §6 find no
   hardware obstacle, so the reason to defer would be effort, which §8 and
   §9 state as what it is.

## 8. Verdict

**(a) Receive-only: go to build for a directly-connected host; not yet
evidenced.** The condition is §5.3's input envelope: Table 7-5's 71 ns row,
which a directly-connected host must meet by itself. §7.1.15.1's receiver case
of two successive edges each a quarter bit cell from nominal in opposite
directions is not decoded, and this verdict does not cover it. One line engine decodes every wire bit of a
low-speed packet at 50 MHz within 33.33 cycles per bit, re-timing itself on
every change, on a worst-case path that is counted (33 and 34 cycles for a
`1`, 4·*j* + 20 after a change) and modelled (1620 of 1620 in-budget packets
exact, and still 54 of 54 with the edge jitter at 2.8 times its budget). CRC
check and de-stuffing fit on a second engine with 17 cycles per bit to spare
before the CRC field gate and, by hand estimate, about 7 at a byte boundary
with it (§5.2). The gate is not assembled; §5.4's arithmetic bound holds as
long as the gated boundary is 27 cycles or fewer (estimated 26), and #913 must
count it first. The claim Step 2 would
evidence: *decodes and CRC-checks 1.5 Mbit/s low-speed packets arriving on a
modelled line, graded by an independent host model with clock offset, jitter
and broken packets.* That is not a claim that the chip is a USB device on a
cable: the pad circuit below is outside it.

Low speed is the ceiling: full speed, 12 Mbit/s, is 4.17 cycles per bit at
50 MHz and is out of reach of this architecture.

**(b) Enumeration: go on the hardware, conditional on the date.** No cycle,
pin or word limit found here blocks it, **provided the SE0 glitch filter costed
in "What this record does not establish" assembles as costed** (by hand, not
written), **and provided Step 2 bounds or characterises the MTBF of the
unsynchronised `IN` (below) and finds it acceptable for a device that
replies**. No order of magnitude is given here. That registers suffice is
[estimated], not shown: E2's four are all in use and the CRC field gate's
verdict has to live in the program counter,
with duplicated loop bodies (§5.2), which costs words (the E2 sketch takes 37
of 256); it is not written. With the 47-cycle reply pad in the E3
sketch the first K is no earlier than 85 cycles after *t*ref (counted; the
minimum is 66.7) and no later than 131 (at the shortest SE0, with E2's
estimates; the maximum is 216.7), §6; reset detection is an idle loop with a wide legal window
(§5.5, estimated); the device state fits in program-memory data words; the four
sketches take 7 + 97 + 37 + 32 words and the full programs are estimated at
7, 97, 150–220 and 150–200 words of 256 each [estimated]. What is **not**
known is whether the firmware, the host model and the bench legs can be
finished and verified by **2027-01-10**, the original request's stop date,
17 days before the deadline. So this is a go to *start* enumeration after
receive-only is evidenced, not a promise of an enumerating device.

Neither verdict is a claim that the chip receives. Nothing here ran on the
RTL, on gates or with SDF, and no firmware is shipped by this record.

### What this record does not establish

- **Conformance of any kind.** The model check is of a sketch in the ISA
  reference model, with an ideal line and a 0.25-cycle setup margin; a real
  pad, cable and host are not in it.
- **Metastability.** DR 0021 stands: `IN` has no synchronizer. E1's
  re-read keeps a resolving sample out of `R1`, but a spurious `found` entry
  still emits a `0` (§5.1); it is a mitigation, not a bound, and the MTBF
  question is untouched. That covers a sample that resolves wrongly. A sample
  still unresolved when it reaches the Z flag or the PC is not contained by the
  re-read or the CRC, and E1 samples the asynchronous line every 4 cycles while
  it waits. No MTBF bound exists here; #913's record has to bound or cost it,
  not only restate DR 0021. Verdict (b) is conditional on that bound (§8, §9).
- **The electrical side.** A CMOS pad does not meet §7.1.2.1: the committed
  transmitter's crossover audit ran with 33 Ω series resistors, and a
  low-speed edge must take 75–300 ns. The 1.5 kΩ pull-up on D− that
  identifies a low-speed device, the edge-rate network or transceiver, and
  the pad's input thresholds against USB levels are outside the digital
  budget, exactly as DR 0011 and DR 0015 left them. No record owns that pad
  circuit today; #913's decision record must either include it or defer it by
  name.
- **The board.** The demo board's clock source and its accuracy (the 1.5 %
  spent in §5.3 is the specification's allowance, not a measurement), and a
  loader that steps `ui_in[3:2]` through four banks, are assumed. Step 2
  must state the board oscillator accuracy it requires, and the bound is not
  the same in both directions once the chip transmits. Receive alone (#913)
  is budgeted for ±1.5 %. A reply (#914) goes out in `usb_ls_tx.asm`'s
  uniform 33-cycle slots, already +1.01 % fast at exactly 50 MHz, so to stay
  inside §7.1.11's ±1.5 % the clock may be at most about 0.48 % fast (DR 0011
  gives the same allowance, rounded to 0.49 %, 4,900 ppm) and at most 1.5 %
  slow while receiving. A symmetric requirement for enumeration is therefore
  ±0.48 % or better, unless Step 2 re-times the transmitter. [counted slot
  length; the rest arithmetic]
- **SE0 glitches at the crossover.** A receiver is expected to ignore an SE0
  shorter than 210 ns at a transition (§7.1.4, as cited by the market-key
  review of this PR; not re-checked here). E1 does not: it ends the packet on
  a poll that sees a change and a re-read 80 ns later that sees SE0 (§5.1),
  so a glitch lasting past the re-read truncates the packet, which then fails
  its CRC. The sketches have no filter. **[estimated]**, by hand, what one
  costs: in `found`'s SE0 branch, one more `IN` at least 11 cycles (≥ 210 ns)
  after the detecting one, at *F* + 7 or later; if the line is no longer SE0,
  take the new level as an ordinary change and pad to the same *F* + 20, which
  fits in the 12-cycle pad. A real SE0 then writes `0xFF` about 5 cycles later
  (≤ 20 into the SE0). §6 does not move: `0xFE` still comes from `se0wait`,
  which E1 reaches before the shortest SE0 ends, and E2's latest pop is the
  same, because the longer gap after the last bit cuts *L* by the same 5
  cycles. The gap to `0xFE` falls to 17.5 against *L* ≤ *B* − 10, so §5.4's 27
  stands. The idle poll's SE0 branch (a crossover at start of packet) needs the
  same read, with its own exit into a shortened copy of `e1_sop`, inside that
  section's 13-cycle `WAIT`. About 20 more E1 words of 256. #913 must assemble
  and count both.
- **The turnaround on hardware.** §6's earliest and latest cases are sums over
  listings that have never run together, and E2's request path is not written.
- **SE1 and other error inputs.** Both lines high is decoded as a level; the
  CRC rejects the packet. A wrong sample that starts a packet is caught the
  same way.
- **The parts of E2 and E3 that are not sketches.** Their cycle counts in
  §5.5 and §6 and their sizes are estimates.

## 9. Consequences

- **On a go, Step 2 is filed at `loom:triage`**, receive-only first and
  enumeration second, carrying the original request's Step 2 bullets, its
  limits (no RTL or ISA change; the freeze stands; stop at receive-only if
  enumeration is not working by 2027-01-10) and this record's budgets. Filed
  from this record with this PR: **#913** (receive-only, which also carries
  the decision record) and **#914** (enumeration, which depends on #913 and is
  held at `loom:blocked` until then).
- **Step-2 acceptance adds three items.** #914: the turnaround is checked on
  both sides (§7.1.18.1), with a negative control in which a reply before 2 bit
  times is rejected. #913: a negative control in which a seventh `1` is rejected, with one
  dribble bit after five `1`s accepted (§5.2); and its decision record bounds
  or costs an unresolved `IN` sample (§8).
- **Step-2 acceptance also names the input envelope and the `IN` bound.** #913:
  its benches and its claim state the envelope, a directly-connected host
  within Table 7-5's ±71 ns of edge displacement; and they either test
  §7.1.15.1's paired-edge case (two successive edges each a quarter bit cell
  from nominal in opposite directions, §5.3) or disclose it as not decoded.
  #914: it does not claim an enumerating device until the MTBF of the
  unsynchronised `IN` is bounded or characterised (#913's record, or its own)
  and found acceptable.
- **This record moves no ratified text, but Step 2 has to.** DR 0015 is
  Ratified: its reopening condition 1 reopens receive only by admitting P4,
  which §7 rejects, and item 3 of its 2026-12-12 note defers Low-Speed USB RX
  past 2027-01-18. A receive path on the frozen engines does not satisfy that
  condition. The decision record of the receive-only issue (#913), the first
  work that would ship a receive path, must therefore **amend** DR 0015 (that
  reopening condition and that deferral, for low-speed USB only), through the
  keys. Until that record is
  ratified, row 2 reads as it does today.
- **If Step 2 lands, it adds:** four program images under `firmware/asm/`
  with a `usb_ls_device` profile in DR 0010's pin-role table, a host model
  beside `verification/reference_models/usb_ls.py`, cocotb benches at RTL,
  gate level and SDF, a multi-bank extension of `loadseq.py`, and records
  under `verification/records/`.
- **The sketches and `0031_recount.py` stay with this record** as the
  re-addable source of its [counted] figures. They are not in `npm run
  lint`; the command is in Appendix A.
- **DR 0011** is not superseded. Its receive baseline is now a counted
  schedule with a register allocation; it still carries no verdict.

## Appendix A — how the counted figures are reproduced

```
python3 spec/decision-records/sketches/0031_recount.py
```

prints the [counted] figures of §5.1, §5.2 and §6 and the sketch sizes of §4,
each re-added from the assembler's listing (exit 1 on any difference), then
the model run of §5.3 (exit 1 if an in-budget packet is not exact or if no
control fails), then E1 feeding E2 (exit 1 if a byte, the CRC register or the
drain check is wrong). The listings alone:

```
python3 firmware/tools/asm.py spec/decision-records/sketches/0031-e1-usb-ls-line-engine.asm --out-dir <scratch>
```

`CYCLES` lines of the four sketches (2026-12-25):

```
0031-e0: WORDS 7   e0_setup 7
0031-e1: WORDS 97  e1_init 3  e1_sop 17  e1_cell_a_window 28  e1_cell_a_one 5
                   e1_cell_b_window 28  e1_cell_b_one 6  e1_found 20
0031-e2: WORDS 37  e2_init 5  e2_poll 3  e2_bit 14  e2_byte_end 3  e2_stuffed 5
                   e2_reject_poll 3  e2_reject_bit 3
                   e2_event 1
0031-e3: WORDS 32  e3_poll 3  e3_setup 69  e3_first_bit 4
```

`e2_byte_end` is the 3 cycles added on the boundary (`e2_stuffed` 5 is the tail of the 14-cycle stuffed path); the boundary path is
`e2_bit` − 1 + `e2_byte_end` = 16. `e1_cell_a_one` is the 5 cycles after a
window on a `1`; with the window they are the 33 of the bit.

The line engine's cell and change path, as assembled (cell A; cell B differs
only in `WAIT 2` and `JMP cellA`):

```
cellA:  IN   R0, UIO_IN        ; W+0   poll 1
        AND  R0, R3            ; W+1
        XOR  R0, R1            ; W+2   Z iff the level has not changed
        BNZ  found             ; W+3
        ... polls 2..7, same four instructions, IN at W+4 .. W+24
a_one:  LDI  R0, 0x01          ; W+28  no change anywhere in the window: bit 1
        WCTL MBOX_DATA, R0     ; W+29
        WAIT 1                 ; W+30..W+31
        JMP  cellB             ; W+32  -> first IN at W+33
found:  IN   R0, UIO_IN        ; F+0   clean re-read of the level
        AND  R0, R3            ; F+1
        MOV  R1, R0            ; F+2   R1 <- new level
        AND  R1, R1            ; F+3   Z iff SE0
        BZ   se0               ; F+4
        LDI  R0, 0x00          ; F+5   a change in the cell is a 0 bit
        WCTL MBOX_DATA, R0     ; F+6
        WAIT 11                ; F+7..F+18
        JMP  cellA             ; F+19  -> first IN at F+20
```

Re-adding the worst-case paths from that listing: **`1` in cell A** = 7 × 4
+ 1 + 1 + 2 + 1 = 33. **`1` in cell B** = 28 + 1 + 1 + 3 + 1 = 34. **A change
seen by poll 7** = 28 + 7 + 1 + 12 + 1 = 48 from the cell's first `IN`, which
is 24 after the `IN` that saw it. **A change seen by poll 1** = 4 + 20 = 24.
**SE0 seen** = 4·*j* + 6 to the `0xFF` write, ≤ 14.23 cycles after the SE0
began in the model. **E2, byte boundary** = `e2_bit` without its `JMP` (13 one-cycle
instructions) + `e2_byte_end` (3) = 16. **SE0→J (`0xFE`)** = `se0wait` poll
(≤ 3) + 4 (`AND`, `BZ`, `LDI`, `WCTL`) = ≤ 7 (≤ 3.00 cycles to the detecting
`IN` in the model, vs ≤ 4.00 for §5.3's 4-cycle cell poll). **§6 first K** =
≤ 7 + (3 + 1 + 7 [estimated] in E2) + (3 + 1 in E3 to *T*) + (69 − 1 in
`e3_setup` after *T*) + 3 (`e3_first_bit` to `OUT`) + 1 (drive on edge) = ≤ 94
with E2 idle at `0xFE`. At the 670 ns SE0, E2's request is written by
⌈−33.5 + 15 + 21 + 12 + 29 + 3 + 1 + 7⌉ = 55 instead of 18, so the first K is
≤ 94 + 37 = **131**.
