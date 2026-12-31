# 0035: Low-Speed USB Receive-Only on the Frozen Four-Engine ISA — The Receive Path, Its Report Pins, and the Amendment of DR 0015

Status: **Proposed 2026-12-28.** It goes to ratification through the two
`RATIFY-KEY` mechanism on the PR that carries it (`spec/README.md`, "How
ratification works here"), because it **amends DR 0015** (below) for receive only.
DR 0010 now inventories the `usb_ls_rx` pin-role phase. It adds no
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
packets* — on the RTL top under cocotb (`verification/test_usb_ls_rx.py`,
twelve tests, Icarus), on the frozen four-engine netlist at zero delay, and on
the routed netlist with SDF for a reduced envelope (§7). It is
not a claim that the chip is a USB device on a cable: the pad circuit is
deferred by name in §6.

## 2. The design, and where it departs from DR 0031's plan

| Engine | Program | Words | Job |
|---|---|---|---|
| 0 | `usb_ls_rx_e0_supervisor.asm` | 9 | hands `uo_out[7:0]` and `uio[4:3]` to Engine 3, starts 1–3, halts |
| 1 | `usb_ls_rx_e1_line.asm` | 162 | NRZI on the DR 0031 §5.1 schedule, SE0 crossover filter, EOP qualification and line recovery |
| 2 | `usb_ls_rx_e2_protocol.asm` | 79 | de-stuff with its own P2, assemble bytes and report packet-end codes |
| 3 | `usb_ls_rx_e3_report.asm` | 250 | CRC a byte at a time, SYNC, PID and field-length checks, and the report pins |

DR 0031 §5.2 planned the CRC on Engine 2 with a verdict taken at every byte
boundary and kept in the program counter, because a dribble bit would
otherwise reach P1 after the last byte. **This record puts the CRC on Engine 3
instead**, which receives only whole bytes: a dribble bit never completes a
byte, so it never reaches P1. That is the field gate, made structural rather
than scheduled, and it is why Engine 2's byte boundary needs no gate at all.
Engine 2 hands each byte on as two self-describing messages (the low nibble as
`0x80 | n`, then the high nibble as `n`; bits [7:6] carry the type) and the
packet end as `0xC0 | code` (`0xC1` EOP, `0xC4` partial byte at EOP,
`0xC8` bit-stuffing error, `0xD0` sustained SE1). Engine 1 sends one
end event. `0x81` means SE0 returned to J through the guard, `0x82` means
a malformed return from SE0, and `0x80` means sustained SE1 in the packet.
Engine 2 maps `0x82` to the truncation event (`0xC4`) and resets its assembly
state and P2 on every end event. When a brief J after SE0 is interrupted or
SE1 aborts the body, Engine 1 discards the rest of that body through the
next confirmed SE0. It then waits for three J samples before arming SOP.
A K or SE1 immediately after SE0 goes straight to that J qualification.
Each message occupies one mailbox byte.

At EOP on a byte boundary, Engine 2 probes P2 for a pending stuff slot.
Six trailing ones require a stuffed zero even at the end of the packet.
One de-stuffed bit past the boundary is dribble only if the last **wire**
bit was an unstuffed one. A stuffed zero is a line transition even when
the last bit left in the assembly register is a one.

**Observable output** (the gap DR 0031 left to this issue): Engine 3 owns
`uo_out[7:0]` = `RX_DATA`, `uio_out[4]` = `RX_STROBE` (one toggle per report)
and `uio_out[3]` = `RX_STATUS` (low for a byte of the packet, high for its
verdict). A byte report is the byte in Engine 2's order (first received bit in
bit 7, SYNC first). Verdict codes: `0xA0` CRC good, `0xA1` CRC bad, `0xA2`
bit-stuffing error, `0xA3` truncated or malformed EOP, `0xA4` no CRC field (a handshake PID),
`0xA5` EOP before the PID was complete, `0xA6` PID rejected (the complement
check failed, or the type is not OUT, IN, SOF, SETUP, DATA0, DATA1, ACK, NAK
or STALL),
`0xA7` malformed frame (SYNC wrong, or the bytes after the PID do not fit the
type: handshake 0, token 2, DATA 2 to 10), and `0xA8` sustained SE1 in the
packet body. Engine 3 counts bytes in `R3[7:6]`
(saturating at 3) and, past three, in its own P2 (stuff after 7 ones), which
flags the eleventh byte.
The D+/D- pair is never driven: `uio_oe[1:0]` is 0 on every cycle the bench
samples.

**Pins.** `uio[0]` = D+, `uio[1]` = D−, inputs; `uio[4:3]`, `uo_out[7:0]`
outputs as above; `UIO_DIR = 0x18`, `UIO_OD = 0`. DR 0010's table carries the
phase as `usb_ls_rx` / `usb_ls_rx_result`, and
`scripts/check_protocol_pin_roles.py` checks all four bank-local images
(including Engine 0's pin hand-off) and the bench's pin constants. The RTL
bench checks the four images and their cycle listings against the assembler.

## 3. Cycle counts, from the assembler's listings

All [counted] from `verification/cocotb/usb_ls_rx/*.cycles.txt` (frozen
assembler, `firmware/tools/asm.py`). The filters and SE1 check keep the
next-cell schedule from DR 0031 §5.1. They change when some writes arrive
within that schedule.

| Path | Cycles | DR 0031 |
|---|---|---|
| E1 `found`, the change path, entry to the next cell's first `IN` | 20 | 20 ✓ |
| E1 `single_ended`, crossover confirmed differential, `found` to the next cell's first `IN` | 20 | same exit as `found` |
| E1 `idle_se0`, the glitch exit at a start of packet, first cell `IN` at I+21 | 21 from the idle `IN` | new; same exit as `sop` |
| E1 qualified EOP, first J sample to the event write / next idle poll | 18 / 20 | waits for J at offsets 0, 5, 9 and 13 |
| E1 sustained SE1, from the cell poll that saw a change to the event write | 19 | counted from `found` and `single_ended` |
| E1 cell A / cell B `1` bit | 33 / 34 | ✓ |
| E2 ordinary bit, stuffed bit | 14 / 15 | 14 / 14 |
| **E2 byte boundary** (two nibble messages, 7 cycles apart) | **26** | ≤ 27 (§5.4) |
| E2 qualified EOP / malformed EOP / SE1 event, pop to the next poll | at most 30 / 21 / 22 | includes the six-cycle reset in `e2_init` |

`WAIT n` takes `n + 1` cycles.

**E1 to E2 during the packet.** An ordinary zero, a filtered crossover,
and a one are written 13, 5, and 4–5 clocks before the next window opens.
The first SYNC write is 15 clocks before that window (4 via the idle
crossover path). Windows advance by at least 24 clocks and the earliest
write in a window is 11 clocks after it opens. Thus writes `n` messages
apart are separated by at least `24n − 9` clocks through the packet.

An idle E2 pops within 6 clocks of a write (three clocks of polling phase
and three from the status read to the pop). With a pending write, the next
pop is at most 18 clocks after an ordinary or stuffed bit pop, or 29
after a byte-ending pop. Before a byte boundary the extra delay is at most
3 clocks, since `18n − (24n − 9)` is at most 3 for `n ≥ 1`. A byte-ending
pop can therefore lag its write by 9 clocks. For the `n`th pop after that
boundary, a continuously busy E2 takes at most `9 + 29 + 18(n − 1)` clocks
from the boundary write. The following write is at least `24(n + 1) − 9`
clocks after the boundary write, leaving `6n − 5` clocks. The backlog
recovers well before the next byte boundary, at least eight wire bits later.

**End of packet and re-arm.** The SE0 confirmation poll can lag the
first changed poll by 12 clocks. That first poll can lag the physical
edge by at most 10 clocks in the stated envelope. The 24-clock gap after
a detected edge cannot increase the lag because consecutive legal edges
are at least `(656.81 − 142) ns / 20 ns` apart, over 25 clocks. An event at
SE0 confirmation would be written 16 clocks or more into that cell's
window, hence at least 20 clocks after the previous bit write. With at
least 670 ns of SE0, delaying the event until 18 clocks after the first J
sample adds at least `670 / 20 + 18 − 26 = 25.5` clocks. E2 has finished
processing the last bit by then and pops EOP within 6 clocks of its write.

The 3-cycle SE0 poll makes the EOP write at most 21 clocks after the
physical return to J. E2 can pop it, run the 30-clock handler, and pop a
pending first SYNC bit by clock `21 + 6 + 30 + 3 = 60` after that return.
The second SYNC write requires one idle bit (at least 32.84 clocks) plus
21 clocks to the first cell poll and at least 11 more to its write. It
therefore arrives after clock 64. The subsequent SYNC writes advance at
least 24 clocks per cell, so any backlog at re-arm drains before the first
byte. The J guard examines the return to idle, with full SE0 and J duration
grading in the reference receiver.

**E2 to E3.** The low nibble is popped within 6 clocks and the high
nibble arrives 7 clocks after it. E3 polls again 12 clocks after the
low-nibble pop, so it pops the high nibble within 14 clocks of its write.
The shortest direct end-event path writes its event at least 19 clocks
after a preceding high nibble (`29 + 13 − 23` from the last bit pop).
A following byte requires eight more wire bits. The bench samples
the E1 write and E2 pop strobes and the pre-edge inbox-valid flag on
every clock of the shortest-EOP and shortest-idle trains. It checks
that E2 pops every EOP before the next write and within the derived
delay. **[counted and tested]**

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
the CRC. The committed `UsbLsReceiver` grades the same positive waveforms
with the host edge tolerance, a 670 ns EOP floor, one held dribble bit, and
SE0 crossover filtering below 210 ns. The grader requires one packet clock
within ±1.5 % to place every edge, including SOP and the start of SE0, within
the edge allowance and sampling resolution. A 1 ns sample step can show
656 ns for a legal 656.81 ns idle interval. The transmitter bench uses the
default per-span and packet-average checks.

Dribble: one held bit time before the EOP, on packets whose wire bits end in
five `1`s and on ones that do not, at both clock offsets, is accepted
(`0xA0`) and the packet behind it decodes; the five-`1` fixtures (OUT to
address 31 endpoint 0, DATA0 `F0`) assert their last wire bits. Appending a
sixth data one and its stuffed zero to either fixture gives `0xA3`.
The DATA0 `F9` fixture requires a final stuffed zero. The intact packet
passes, and omitting that zero gives `0xA2`, as does a seventh one.
The reference receiver flags both types of illegal tail. Both receivers
accept an 80 ns SE0 at a crossover inside a packet or at its start and
100 ns of SE0 on an idle line. A 500 ns mid-packet crossover and an SE0
ending on K or SE1 each report a single `0xA3` followed by the intact
token's bytes and `0xA0`. The model grades the 500 ns pulse consistently
from transitions and from 1 ns samples. A sustained SE1 replacing a K
span gives `0xA8` and the next
token decodes, including when the SE1 is first seen as a short SE0. While
draining the damaged packet, E1 takes SE0 as its end only if a second read
240 ns later still sees it, so a crossover's short SE0 inside that packet
does not re-arm reception (fixture: SE1, then a 100 ns SE0 at a later edge,
reports one `0xA8` and then the next token).

## 5. The unresolved `IN` sample: costed, not bounded

DR 0021 stands: `IN` has no synchronizer and E1 samples the asynchronous
line every 4 cycles while it waits. Three things can happen to a sample that
is still metastable when it reaches the Z flag or the PC:

1. **It resolves to the wrong level in a cell poll.** The poll enters `found`
   (a false `0` bit and a re-timed window) or misses a real change (a false
   `1`). It can corrupt the de-stuffed bit stream. The false `0` can also
   re-time the window from a false edge and affect later bits. The CRC and
   stuffing checks detect the tested corruptions. Some erroneous streams
   can still pass the packet checks.
2. **It resolves to the wrong level in `found`'s re-read or in the glitch
   filter.** A false differential level can inject a spurious zero. A
   false SE0 that passes the filter can end a packet early. If the
   shortened frame has a legal length and a valid CRC residual, the
   receiver can silently accept it. For example, placing EOP just after
   the first two zero payload bytes of DATA0 `00 00 42` makes those bytes
   look like a valid CRC-16 for an empty DATA0. The report is
   `01 C3 00 00` with verdict `0xA0`.
3. **It resolves to a wrong *instruction* (the PC or an operand).** This is
   the one the CRC does not contain: the line engine can jump anywhere in its
   256 words. It is also the rarest: the sample must be metastable for the
   whole fetch-to-execute path, which is several gate delays long, where the
   two cases above need only one register's setup window. **No MTBF figure is
   given here.** The classical bound needs the pad's and the first latch's
   aperture (τ) and the sampling rate (E1: one `IN` every 4 cycles, 12.5 MHz);
   τ for the sg13cmos5l input path and the TT pad is not measured in this
   program, and DR 0031 §8 is right that restating DR 0021 is not a bound.
   **Case 3 can lose the packet and leave the line engine needing a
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
- **Reset timing** (DR 0031 §5.5). An idle SE0, including a keep-alive or
  reset, re-arms reception on J without producing a packet verdict. The
  2–8 ms reset threshold belongs to #914.

## 7. Receive evidence and limits

PR #1059 supplied the four programs and the independent host model. Engine 0
hands the report pins to Engine 3 before starting the receiver. D+ and D−
remain inputs, and Engine 3 drives the byte bus, status and strobe. The phase
uses the flash-bus row and runs stand-alone. [DR 0010 pin roles](0010-protocol-pin-roles.md)
and [DR 0030 pin map](0030-emulator-pin-map-and-flash-layout.md).

The firmware roster and catalog list the four bank images beside their bench.
The roster checker reassembles each image, checks its hex and cycle listing,
and matches the pins against DR 0010. The updated roster also reproduces
all 1,000 classifier answers and commit times in the [roster-v4 replay](../../verification/records/firmware-classify-rules/records/20261230-173543-0f05c4c.md).

USB stays excluded from the two-board demo. A TX-to-RX run between two cores and ratification of the receive
amendment are still needed for that demo. The follow-on device shares the
line reader and enumerates on a resolved pair. [DR 0040](0040-low-speed-usb-endpoint-zero.md). [Firmware roster](../../firmware/roster.json) and
[protocol catalog](../../firmware/protocol_catalog.json).

| Leg | Coverage | Evidence |
|---|---|---|
| RTL | Full suite, including engine ownership, mailbox overrun and shortest EOP/idle checks | [12/12 passed](../../verification/records/firmware-usb-ls-rx/records/20261230-215252-dde9668.md) |
| Zero-delay routed gates | Full suite with external byte, verdict and enable grading. Two injected faults exercise E1 timing and the status output enable. | [Gate results](../../verification/records/firmware-usb-ls-rx/artifacts/20261230-182256-be9d350/gates/results.json) |
| Routed SDF | One load and eight waveform captures per corner on the four-engine LibreLane netlist from gds run 52719069817 (the six-memory S.6 layout) | [Typical](../../verification/records/firmware-usb-ls-rx/artifacts/20261230-182256-be9d350/typ/results.json), [slow](../../verification/records/firmware-usb-ls-rx/artifacts/20261230-182256-be9d350/slow/results.json), [fast](../../verification/records/firmware-usb-ls-rx/artifacts/20261230-182256-be9d350/fast/results.json) |

Of the twelve RTL and zero-delay tests, ten exercise the DUT, one reassembles
the banks, and one grades the host waveforms with the independent receiver.

Each timing leg grades token, data and handshake packets at ±1.5% rate offset
and ±71 ns jitter. CRC-5/16 errors, a seventh one, truncation and a slipped
edge exercise rejection and recovery. The receiver accepts one dribble bit
after five ones and the 670 ns EOP with one bit of idle. The SE0-filter,
EOP-return, SE1, trailing-transition and PID-table tests run on RTL and
zero-delay gates. Each corner sampled 73,491 receive clocks. The latest data transitions were
2.17 ns (typical), 3.41 ns (slow) and 1.43 ns (fast) after the clock edge, and
the latest status or strobe transition was at 4.87 ns (slow). Every one
preceded the output deadline, 16 ns into the 20 ns clock. The enable monitor recorded zero transitions during all 24 captures. The record includes the SDF digests and model revisions. [Routed receive record](../../verification/records/firmware-usb-ls-rx/records/20261230-182256-be9d350.md).

The envelope in §4 excludes the paired-edge case. Icarus applies partial SDF
annotation with conditional arcs dropped or unapplied and timing checks
omitted. The SRAM uses a functional model with the layout's clock-to-output delay on
every bit, and the line uses ideal digital levels. Sections 5–6 describe the asynchronous input, pad and board
clock limits. The RTL bench exercises the mailbox timing bounds in §3.
A cycle-by-cycle comparison with the DR 0031 multi-engine model remains open.

## 8. Amendment of DR 0015 (needs both keys)

DR 0015's verdict row "Low-speed USB RX — Defer — P4 — until P4 is admitted"
and its 2026-12-12 note (item 3, deferred past 2027-01-18) are amended **for
low-speed USB receive only**: the reopening condition "by admitting P4" is
replaced by "by a receive path on the frozen engines that decodes and
CRC-checks modelled low-speed packets on the RTL top, recorded under
`verification/records/`" — which the RTL record of §7 meets. Nothing else in DR 0015 moves: full speed stays out of reach
(DR 0031 §8), the transmit verdict is untouched, and the amendment does not
make target-spec row 2 met. **Until this record is ratified, row 2 reads as it
does today.**

## Appendix A — how the figures are reproduced

```
python3 firmware/tools/asm.py verification/cocotb/usb_ls_rx/usb_ls_rx_e2_protocol.asm --check --out-dir verification/cocotb/usb_ls_rx
klt functional-verification verification/request-usb-ls-rx.json --format json
```

The first command checks the committed listing. At the byte boundary,
`e2_byte_end` takes 13 cycles and starts 13 cycles after the mailbox pop.
The second command runs the twelve RTL tests. For the netlist legs, set
`PDK_ROOT` to an IHP-Open-PDK checkout at
`e73adb4045731ddec21634146d536380057f6a26` and `KLT_BIN` to klt with
Icarus and cocotb available as specified in the routed record.

```sh
python3 flow/usb_ls_rx_netlist.py gates
python3 flow/usb_ls_rx_netlist.py sdf
```

To repeat the D+ enable regression, run
`USB_LS_RX_ROUTED_TEST=1 python3 flow/test_usb_ls_rx_netlist.py` with the same
PDK and simulator. It injects a 1 ns pulse after a report strobe and checks
both transition times and the receive assertion.

Each netlist command checks its results and writes them under
`flow/post-layout-sdf/usb-ls-rx/`. Use `--out` with a fresh directory inside
the repository to publish the envelopes, JUnit XML and timing reports. The
RTL record links its published envelope. To retrieve its JUnit report from
a checkout, run `python3 verification/results_report.py copy --envelope
PATH/TO/klt-functional-verification.json DEST.xml`.
