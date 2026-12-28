# 0035: Low-Speed USB Receive-Only on the Frozen Four-Engine ISA — The Receive Path, Its Report Pins, and the Amendment of DR 0015

Status: **Proposed 2026-12-28.** It goes to ratification through the two
`RATIFY-KEY` mechanism on the PR that carries it (`spec/README.md`, "How
ratification works here"), because it **amends DR 0015** (below) and admits a
`usb_ls_rx` pin-role phase that DR 0010's table does not yet carry. It adds no
RTL, no instruction and no change to `firmware/asm/` (the four programs sit
beside their bench under `verification/cocotb/usb_ls_rx/`, as the DR 0027
multi-engine images do), changes no target-spec value and makes no row met.
Date: 2026-12-28
Issue: #913 (Step 2a of #858; DR [0031](0031-low-speed-usb-receive-feasibility.md) verdict (a)).
Builds on DR 0010 (pin roles), DR 0015 (P1, P2, the TX-only verdict),
DR 0021 (`IN` samples a pin with no synchronizer) and DR 0027 (four engines,
the mailbox).

## 1. What this record claims

*Decodes and CRC-checks 1.5 Mbit/s low-speed packets arriving on a modelled
line, graded by an independent host model with clock offset, jitter and broken
packets* — on the RTL top, under cocotb (`verification/test_usb_ls_rx.py`,
ten tests, Icarus). **Nothing here ran on gates or with SDF** (§7). It is
not a claim that the chip is a USB device on a cable: the pad circuit is
deferred by name in §6.

## 2. The design, and where it departs from DR 0031's plan

| Engine | Program | Words | Job |
|---|---|---|---|
| 0 | `usb_ls_rx_e0_supervisor.asm` | 9 | hands `uo_out[7:0]` and `uio[4:3]` to Engine 3, starts 1–3, halts |
| 1 | `usb_ls_rx_e1_line.asm` | 120 | DR 0031 §5.1 as written, plus the SE0 glitch filter of its §8 |
| 2 | `usb_ls_rx_e2_protocol.asm` | 67 | de-stuff with its own P2, bytes, EOP codes; **no CRC** |
| 3 | `usb_ls_rx_e3_report.asm` | 248 | the CRC, taken a byte at a time; the SYNC, PID and field-length checks; the report pins |

DR 0031 §5.2 planned the CRC on Engine 2 with a verdict taken at every byte
boundary and kept in the program counter, because a dribble bit would
otherwise reach P1 after the last byte. **This record puts the CRC on Engine 3
instead**, which receives only whole bytes: a dribble bit never completes a
byte, so it never reaches P1. That is the field gate, made structural rather
than scheduled, and it is why Engine 2's byte boundary needs no gate at all.
Engine 2 hands each byte on as two self-describing messages (the low nibble as
`0x80 | n`, then the high nibble as `n`; bits [7:6] carry the type) and the
packet end as `0xC0 | code` (`0xC1` EOP, `0xC4` EOP with a byte half
assembled, `0xC8` EOP after a bit-stuffing error). Engine 1's event bytes are
`0x81` (SE0) and `0x80` (line left SE0); bit 1 of each is 0, so Engine 2's OR
leaves the last wire bit readable. A single bit past the byte boundary is
dribble only if that bit is a 1 (the line held); a 0 is a transition and the
packet is truncated. Every message is
one mailbox byte; no pairing to lose.

**Observable output** (the gap DR 0031 left to this issue): Engine 3 owns
`uo_out[7:0]` = `RX_DATA`, `uio_out[4]` = `RX_STROBE` (one toggle per report)
and `uio_out[3]` = `RX_STATUS` (low for a byte of the packet, high for its
verdict). A byte report is the byte in Engine 2's order (first received bit in
bit 7, SYNC first). Verdict codes: `0xA0` CRC good, `0xA1` CRC bad, `0xA2`
bit-stuffing error, `0xA3` truncated, `0xA4` no CRC field (a handshake PID),
`0xA5` EOP before the PID was complete, `0xA6` PID rejected (the complement
check failed, or the type is not OUT, IN, SOF, SETUP, DATA0, DATA1, ACK, NAK
or STALL),
`0xA7` malformed frame (SYNC wrong, or the bytes after the PID do not fit the
type: handshake 0, token 2, DATA 2 to 10). Engine 3 counts them in `R3[7:6]`
(saturating at 3) and, past three, in its own P2 (stuff after 7 ones), which
flags the eleventh byte.
The D+/D- pair is never driven: `uio_oe[1:0]` is 0 on every cycle the bench
samples.

**Pins.** `uio[0]` = D+, `uio[1]` = D−, inputs; `uio[3:4]`, `uo_out[7:0]`
outputs as above; `UIO_DIR = 0x18`, `UIO_OD = 0`. DR 0010's table does not yet
carry this phase: adding a `usb_ls_rx` profile to its machine-readable table
and to `scripts/check_protocol_pin_roles.py` (which derives each phase's
`uio_dir` from the roles it drives) is the first item of the remaining work
(§7). The RTL bench checks the four images and their cycle listings against the
assembler. The firmware and pin-role checkers cover `firmware/asm/` and do not
yet cover these bench-local images.

## 3. Cycle counts, from the assembler's listings

All [counted] from `verification/cocotb/usb_ls_rx/*.cycles.txt` (frozen
assembler, `firmware/tools/asm.py`). Every DR 0031 §5.1 figure for the line
engine is unchanged by the filter except the two SE0 paths.

| Path | Cycles | DR 0031 |
|---|---|---|
| E1 `found`, the change path, entry to the next cell's first `IN` | 20 | 20 ✓ |
| E1 `se0_chk`, the glitch exit (a crossover SE0 under 240 ns at a transition), `found` to the next cell's first `IN` | 20 | new; same exit as `found` |
| E1 `idle_se0`, the glitch exit at a start of packet, first cell `IN` at I+21 | 21 from the idle `IN` | new; same exit as `sop` |
| E1 `se0`, the real SE0: `0x81` written | 2 | was 2; entered 7 cycles later than the sketch from `found`, 11 from `idle` |
| E1 cell A / cell B `1` bit | 33 / 34 | ✓ |
| E2 ordinary bit, stuffed bit | 13 / 14 | 14 / 14 (no `CRC_BIT` here) |
| **E2 byte boundary** (two nibble messages, 8 cycles apart) | **26** | ≤ 27 (§5.4) |
| E2 idle event (`0x80`), pop to the next poll | 14 | — |
| E2 SE0 event (`0x81`, `WAIT 7`), pop to the next poll | at most 34 | — |

`WAIT n` takes `n + 1` cycles.

**The drain bound.** The mailbox holds one byte, so each message must be
popped before the next is written. `0x81` follows the last bit byte by at
least 21 cycles (14 in DR 0031 §5.4, plus the filter's 7), and Engine 2 pops
it at most 8 cycles after the write. `0x80` is timed by polling the physical
SE0-to-J edge, so the filter does **not** move it: with a 670 ns SE0 it
follows `0x81` by at least 11 cycles. Engine 2 pops `0x80` at most 45 cycles
after the `0x81` write (8 + 34 + the 3-cycle poll). With one bit time of idle,
the next packet's first SYNC byte is written at least 46 cycles after a
packet's `0x81`, and its second about 29 cycles later, by when Engine 2 is
polling again (14 cycles after popping `0x80`). The tightest of these margins
is one cycle, so the bench runs the shortest EOP and idle together. Engine 3
must pop a message before the next arrives: the two nibbles are 8 cycles apart
(an idle poller pops at most 6 cycles after a write) and the EOP message at
least 20 cycles after the high nibble. **[counted]**

## 4. The input envelope, as the bench states it

A directly connected host within USB 2.0 Table 7-5's 71 ns of edge
displacement (every NRZI transition displaced by up to ±71 ns, so two
consecutive edges up to 142 ns apart from their nominal spacing), a bit rate
within ±1.5 % (s.7.1.11, modelled as the host's bit rate against our 50 MHz
clock), an EOP SE0 of at least 670 ns (2 bit times in the main sweep; 670 ns
with one bit of idle in its own test), and at least one bit time of idle J
before each SYNC (3 in the main sweep).
The sweep is 3 clock offsets × 2 jitter amplitudes × 7 packets, at two
start phases against the idle poll. **§7.1.15.1's paired-edge case (two
successive edges each a quarter bit cell from nominal in opposite directions)
is not decoded and not tested as a pass**: the negative control "an edge
slipped past the window" moves one transition 600 ns late and is rejected by
the CRC. The sweep's waveforms, jitter included, are also accepted by the
committed `UsbLsReceiver` given an edge tolerance of the jitter plus its 1 ns
sampling step, an EOP SE0 floor of 670 ns less that step, and one dribble bit
ignored past a byte boundary. The same receiver accepts the shortest-EOP,
dribble and held-bit waveforms the RTL is given, flags the trailing
transition, and flags every broken control. All three rules are off by
default, which is the unchanged transmitter grader.

Dribble: one held bit time before the EOP, on packets whose wire bits end in
five `1`s and on ones that do not, at both clock offsets, is accepted
(`0xA0`) and the packet behind it decodes; the five-`1` fixtures (OUT to
address 31 endpoint 0, DATA0 `F0`) assert their last wire bits. A seventh `1` is rejected (`0xA2`)
with no departure. An SE0 of 80 ns at a crossover, inside a packet and at its
start, and of 100 ns on an idle line, changes nothing; one of 500 ns truncates.

## 5. The unresolved `IN` sample: costed, not bounded

DR 0021 stands: `IN` has no synchronizer and E1 samples the asynchronous
line every 4 cycles while it waits. Three things can happen to a sample that
is still metastable when it reaches the Z flag or the PC:

1. **It resolves to the wrong level in a cell poll.** The poll enters `found`
   (a false `0` bit and a re-timed window) or misses a real change (a false
   `1`). Either corrupts the de-stuffed bit stream and the packet fails its
   CRC (`0xA1`) or its stuffer (`0xA2`); the bench's CRC and stuff controls
   show both rejections. The false `0` also re-times the window from a false
   edge, so later bits of that packet are likely wrong too — still rejected.
2. **It resolves to the wrong level in `found`'s re-read or in the glitch
   filter.** A false SE0 ends the packet (`0xA3`, truncated); a false level
   makes a false `0`. Both are rejected.
3. **It resolves to a wrong *instruction* (the PC or an operand).** This is
   the one the CRC does not contain: the line engine can jump anywhere in its
   256 words. It is also the rarest: the sample must be metastable for the
   whole fetch-to-execute path, which is several gate delays long, where the
   two cases above need only one register's setup window. **No MTBF figure is
   given here.** The classical bound needs the pad's and the first latch's
   aperture (τ) and the sampling rate (E1: one `IN` every 4 cycles, 12.5 MHz);
   τ for the sg13cmos5l input path and the TT pad is not measured in this
   program, and DR 0031 §8 is right that restating DR 0021 is not a bound.
   **The cost of case 3 is a lost packet *and* a line engine that may need a
   reset** (its program has no watchdog); receive-only cannot reply, so the
   host retries and the loss is a dropped transaction. Enumeration (#914),
   which replies, must bound it before it claims a device.

## 6. Deferred by name

- **The pad circuit** (DR 0031 §8, "The electrical side"): the 1.5 kΩ pull-up
  on D− that identifies a low-speed device, the edge-rate network or
  transceiver for s.7.1.2.1's 75–300 ns edges, and the pad's input thresholds
  against USB levels. No record owns it; the modelled line has ideal levels.
- **The board oscillator.** Receive requires **±1.5 % or better** (s.7.1.11
  spent whole on our own clock, §4). A reply (#914) tightens that to about
  +0.48 % / −1.5 % because the transmitter's 33-cycle slots are +1.01 % fast
  (DR 0031 §8).
- **Reset timing** (DR 0031 §5.5): E2 reports an SE0 of any length as an EOP;
  a bus reset is a keep-alive with no bytes and nothing is reported. The
  2–8 ms threshold is #914's (it only matters to something that replies).

## 7. What is not done in this slice

Landed: the four programs with their listings, the host model
(`verification/reference_models/usb_ls.py`: `render_ls_host_waveform`,
`expected_ls_bytes`), the RTL cocotb bench passing 10/10 under Icarus, this
record. **Not landed, and required before the claim of §1 is a recorded
result:** the `usb_ls_rx` profile in DR 0010's table and in
`check_protocol_pin_roles.py`; the zero-delay gate-level leg
(`flow/run-firmware-gate-level.sh` has no USB RX entry); the three-corner SDF
leg (`flow/run-post-layout-sdf.sh`, `flow/post_layout_protocols.py`); the
append-only records under `verification/records/` for each flow; the
`firmware/roster.json` and `protocol_catalog.json` entries. The DR 0031
multi-engine model's cycle alignment against the RTL (its §3) is now
exercised — the three engines run in lockstep on the RTL with the margins of
§3 — but no lockstep test compares them.

## 8. Amendment of DR 0015 (needs both keys)

DR 0015's verdict row "Low-speed USB RX — Defer — P4 — until P4 is admitted"
and its 2026-12-12 note (item 3, deferred past 2027-01-18) are amended **for
low-speed USB receive only**: the reopening condition "by admitting P4" is
replaced by "by a receive path on the frozen engines that decodes and
CRC-checks modelled low-speed packets on the RTL top, recorded under
`verification/records/`" — which this slice meets at the RTL leg once its
record is filed. Nothing else in DR 0015 moves: full speed stays out of reach
(DR 0031 §8), the transmit verdict is untouched, and the amendment does not
make target-spec row 2 met. **Until this record is ratified, row 2 reads as it
does today.**

## Appendix A — how the figures are reproduced

```
python3 firmware/tools/asm.py verification/cocotb/usb_ls_rx/usb_ls_rx_e2_protocol.asm --check --out-dir verification/cocotb/usb_ls_rx
klt functional-verification verification/request-usb-ls-rx.json --format json
```

The first re-reads the `CYCLES` lines of §3 from the committed listings; the
second runs the ten tests (`e2_byte_end` is 14 cycles from the `BZ`'s
fall-through, 12 cycles after the pop, so the boundary is 26).
