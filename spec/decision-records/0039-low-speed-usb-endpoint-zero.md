# 0039. Low-speed USB endpoint zero on the shared digital pair

**Proposed 2026-12-30 · Issue #914 · DR 0031 Step 2b**

The four-engine tile can enumerate as a low-speed device with an independent,
directly connected digital host. Its external interface is endpoint zero, one
configuration, one vendor-specific interface, and eight-byte maximum packets.
The electrical interface and board clock are assumptions. This proposal extends
the DR 0035 receive demonstration to replies on the same pair. Ratification of
target-spec changes follows the existing two-key process.

## Images and transfers

The normal banked loader selects each engine, shifts in its image, checks the
tile's program CRC and starts the supervisor. Bank 1 uses the existing DR 0035
image. Each assembly source has its generated hex and per-instruction cycle
listing beside it. The counts below include both executable and literal words.
[Device images](../../verification/cocotb/usb_ls_device/)
· [Bank 1](../../verification/cocotb/usb_ls_rx/usb_ls_rx_e1_line.asm)

| Bank | Image | Loaded words | Additional working storage |
|---|---|---:|---|
| E0 | `ep0_control` | 215 | Six words at F0–F5 hold address, phase, pointer or pending value, length, PID and saved context |
| E1 | `usb_ls_rx_e1_line` | 162 | Registers |
| E2 | `ep2_bytes` | 215 | Includes two 18-word descriptor tables starting at B3 and C5 |
| E3 | `ep3_packets` | 241 | Two predecoded fields at F4–F5 and ten packet-body words at F6–FF |

E1 supplies decoded wire bits and one qualified EOP. E2 removes stuffed bits
and sends complete bytes to E3. E3 checks the exact PID, field length, endpoint
and reflected CRC-5/CRC-16 residuals. It predecodes the eight SETUP bytes while
the CRC field arrives, and releases the request to E0 only after validation.
E0 matches the current address. It starts reads at DATA1, clamps the requested
length to the available descriptor, and advances the pointer and toggle only
after the host ACK. The IN status packet for SET_ADDRESS or SET_CONFIGURATION
is a DATA1 ZLP. E0 commits the pending value on the host ACK (§9.4.6). The OUT
status stage of a read uses a host DATA1 ZLP and a device ACK.

E2 alone drives D+ and D− on `uio[0]` and `uio[1]`. E0 stops E1 while E2
drives a response. E2 checks that grant, preloads J, enables push-pull,
and generates NRZI with P2 at 33 clocks per slot. P1 calculates the data
CRC over the actual reply length. After 66 clocks of SE0 and 33 clocks of
J, E2 releases both pins and signals E0 to restart E1. A D− pull-up holds
J through the handoff. Configuration 0/1 appears on `uo_out[0]`.
[Pin map and ownership](0010-protocol-pin-roles.md)

## Bus reset and recovery

E0 samples both pins every five clocks in `count_se0`, or seven clocks at
the outer-loop boundary. Any sampled J, K or SE1 cancels the count. The
two eight-bit counters take 128 groups of 256 iterations. At 50 MHz the
loop takes `128 × (256 × 5 + 2) × 20 ns = 3.281920 ms`. Entry, engine
control and clearing the configuration pin add a few hundred nanoseconds.
The configured-device test observes the pin drop about 3.2824 ms after the
host asserts SE0. A two-bit keep-alive returns to J long before the
threshold and preserves both address and configuration.

USB 2.0 §7.1.7.5 and Table 7-14 permit reset detection from 2.5 µs to
10 ms. The host drives 10 ms of SE0 and allows 10 ms of reset recovery.
E0 holds the secondary engines reset until a non-SE0 sample. From the
first J sample it initializes address and phase, clears configuration
and starts all engines within 14 clocks (280 ns). The three-clock J
poll adds at most 60 ns from line release to that sample. After the second reset the host
checks silence at address 37 and reads the device descriptor at zero.
[USB-IF USB 2.0 specification, Chapter 7](https://www.usb.org/document-library/usb-20-specification)

## First K from the host's EOP

The timing origin is the resolved SE0→J edge at the end of the host's
packet. The end point is the first resolved K of the device SYNC. The host
uses the stricter bit-time reference at each end of the window. With nominal
bit time 666.667 ns and host bit time `B`, the window is
`[2 × max(B, 666.667), 6.5 × min(B, 666.667)] ns` (§7.1.18.1 and Table
7-14). The tightest floor and ceiling across the tests are 1,353.638 ns
and 4,269.294 ns respectively.

The table counts execution-edge differences from the assembled listings.
Each E3 column starts at its end-tag pop and ends at the command write to
E0. Each E0 column starts at the command pop and ends at its TX command
write to E2. The total includes both E2 visits. Reproduce with
`python3 spec/decision-records/sketches/0039_turnaround.py`.
[Path counter](sketches/0039_turnaround.py)

| Accepted response | E3 | E0 | Lower total | Upper total |
|---|---:|---:|---:|---:|
| Device descriptor SETUP ACK | 39 | 49 | 172 | 194 |
| Configuration descriptor SETUP ACK | 39 | 50 | 173 | 195 |
| Empty descriptor SETUP ACK | 39 | 40 | 163 | 185 |
| SET_ADDRESS or SET_CONFIGURATION ACK | 39 | 37 | 160 | 182 |
| IN, eight bytes | 43 | 59 | 186 | 208 |
| IN, short data | 43 | 58 | 185 | 207 |
| IN, zero-length status | 43 | 43 | 170 | 192 |
| ACK to OUT status data | 36 | 31 | 151 | 173 |

E1 polls SE0 every three clocks and commits EOP 18 clocks after the first
J sample. E2 spends 18 clocks from the EOP pop to the end-tag write on an
aligned byte, or 24 with one legal dribble bit. The four producer-to-pop
intervals are 4–6 clocks into E2, 4–6 into E3, 4–11 into E0, and 4–6
back into E2. Each includes visibility on the following clock and three
instructions from status to pop. The totals bound their phases independently.
When an operand follows a command, E3 sees E0's pop within three clocks and
sends the operand within seven. E0 checks for it ten clocks or more after the
first pop. E2 takes 32 clocks from the TX command pop through the grant check,
CRC/P2 initialization, J preload, enable and first K write.

The final-byte work can overlap EOP qualification. The DR 0035 E1 schedule
separates writes `n` wire bits apart by at least `24n − 9` clocks.
E2's pop-to-next-poll maximum is 16 clocks for an ordinary bit, 10 for a
stuff slot and 27 at a completed byte. With an already pending write add
three clocks to the next pop. Starting at an idle poll, the `n`th subsequent
pop is therefore at most `6 + 19n + 11 ceil(n/8)` clocks from the original
write. This is strictly earlier than the following wire write for every
`n ≥ 1`. Just before a byte boundary all of the preceding seven slots
are ordinary or stuffed, so its pop lags its write by at most ten clocks.
Its raw USB byte follows within 24 more. E3 pops the byte within six,
then stores it and runs its nine-clock CRC instruction. On the final CRC
octet the path back to its tag status read is 29 clocks, at most 69 clocks
from the final wire-bit write. E1's end write follows the last bit by at
least 45.5 clocks on a 670 ns SE0 (DR 0035 §3). E2's earliest aligned
end tag therefore follows by at least `45.5 + 4 + 18 = 67.5` clocks.
Even if E3 is finishing the CRC at this point, it reaches the status read
within the three-clock polling allowance. E0 has resumed its eight-clock
mailbox poll well before the command arrives.

The counted envelope is 3,020–4,160 ns at 50 MHz. Even the shortest tested
host bit leaves 109 ns from the conservative late bound to the ceiling before
output delay. The external-pin records below measure the routed edges directly.

## Clock and line assumptions

The test runs the core at 50 MHz and the host at nominal, +1.5% and −1.5%
bit rate relative to that clock. Host bit times span 656.814–676.819 ns.
It varies the packet-to-clock phase and uses reproducible displacements up
to ±71 ns on individual data edges, with a shortest qualifying SE0 of
670 ns. Opposite quarter-bit shifts on successive edges exceed the DR 0035
receive envelope. A 33-clock reply at nominal is 1.51515 Mbit/s. A symmetric
±0.48% oscillator budget keeps TX within ±1.5% of 1.5 Mbit/s. Receive also
requires the combined host-to-core rate offset to stay in the tested envelope.

The resolver models ideal digital drivers, a D− pull-up and a D+ pull-down.
A cable implementation needs the low-speed attach pull-up (1.5 kΩ on D−),
receiver thresholds, a transceiver or edge-rate network for the 75–300 ns
physical transitions, and a characterized oscillator. No board measurement
establishes any of those conditions.

## Unresolved asynchronous input

The E1 line sample and E0 reset sample capture D+/D− into R0 and consume
them in an ALU instruction. A wrong but settled level can corrupt a bit or
imitate a line state. A late resolution reaching the flag/branch logic can
also corrupt control flow. CRC and the E2 transmit grant cannot establish
a bound on that event. The circuit experiment targets the launch flops at
the start of these consumer paths. The frozen netlist maps R0[0:1] in
E1 to `_23821_`/`_23822_` and in E0 to `_24012_`/`_24013_`, all
`sg13cmos5l_dfrbpq_1`.

The transistor experiment sweeps D relative to CLK at 50% supply on the
actual standard-cell subcircuit. It observes Q and the two internal storage
nodes, on captures of both the old and new levels. Settling ends when all
three remain within 10% of their final rail. The two terminal cases are
100 ps D/100 ps CLK ramps with 5 fF Q load and 500 ps D/300 ps CLK ramps
with 40 fF load. The ramps refer to the digital cell terminals inside the
chip. Each polarity, case and corner has a coarse phase sweep, 23 bisections
of the captured-value boundary, and two maximum timesteps (5 ps and 2 ps).
The following are extrema of the 960 recorded transients.

| MOS corner | Supply / temperature | Longest sampled settling | Tail slope range, both sides |
|---|---|---:|---:|
| Typical | 1.20 V / 25 °C | 1.446 ns | 56–65 ps |
| Slow | 1.08 V / 125 °C | 2.395 ns | 106–117 ps |
| Fast | 1.32 V / −40 °C | 0.857 ns | 30–37 ps |

The slope is the change in settling time per natural-log reduction in phase
distance from the capture boundary, using samples 0.00005–0.3 ps from the
boundary on the same side within one sweep. The absolute boundary moved
by up to 0.081 ps between integration steps. Its last bisection digits are
numerical coordinates. The slowest **measured** resolution of 2.395 ns applies
to the sampled points. Digital simulation alone cannot generate this result.
[Transistor experiment](../../flow/usb_ls_input_characterization.py)
· [Circuit results and reproduction](../../verification/records/usb-ls-input-characterization/records/20261230-092355-c72a122.md)

For a conditional rate estimate, allow 6 ns after launch for resolution.
At a 20 ns clock the slow-corner setup slack for the entire routed design
is 6.7062 ns, including propagated clocks, derates and uncertainty. This
uses less than that slack and charges the complete cell settling time to it.
The extrapolation assumes the exponential regeneration tail continues beyond
the simulated range. Anchor the full vulnerable phase width at 10 ps at
1 ns of settling (every sampled point that late lies within 0.84 ps
of its sweep midpoint) and use a 250 ps time constant, more than double the
largest fitted slope. Then `W(6 ns) = 10 ps × exp(−5000/250) = 2.0612e−8 ps`.
[Routed STA at 20 ns](../../verification/records/librelane-corner-timing/records/20261224-075836-a6c2ee3.md)

With uniform asynchronous phase, the expected late-event rate per input
transition is at most `W / 20 ns` in that model. Charge every core clock,
up to 2 million edges/s per wire, two wires and both engines. Their summed
exposure gives about `8.24e−6` events/s and a conditional MTBF of about
33.7 hours under continuous traffic. A 50 ms demonstration then has fewer
than `4.2e−7` expected late events, within a one-in-a-million per-run budget.
We accept that exposure for the bounded digital demonstration. The estimate
depends on the terminal cases, uniform phase and extrapolated tail. The model
omits pad behavior, mismatch, noise, coupling and extracted cell parasitics.
A phase-locked adversarial edge has no uniform-phase probability bound.
Hardware reliability and USB electrical compliance require separate measurements.

## External evidence

The independent host checks every returned PID, descriptor byte, length,
toggle, applicable CRC, stuffing, EOP, output enable and release. It retries
an unacknowledged IN, reads an 18-byte descriptor as 8+8+2, truncates a read
at five bytes, checks pending and committed values, applies a keep-alive,
rejects wrong-address traffic and a corrupted SETUP, and completes a valid
transfer after reset. Early and late controls exercise the first-K assertions
at 1.9 and 6.6 nominal bits in the cocotb bench. Each enumeration leg
records the raw host J and device K timestamps, both window margins, and
enable and release times. A separate test substitutes a serial-loaded E0 with an adjustable
delay and sends deliberately early and late ACKs through the production E2
transmitter. It exercises the same receiver on actual D+/D− transitions.
[Wire timing controls](../../verification/records/usb-ls-device-turnaround-controls/records/20261230-091735-dda4635.md)
· [Enumeration evidence](../../verification/records/firmware-usb-ls-device/records/20261230-085500-46d40e7.md)


| Leg | Replies | First K, min–max (ns) | Least floor margin (ns) | Least ceiling margin (ns) | Reset threshold (ms) |
|---|---:|---:|---:|---:|---:|
| RTL | 26 | 3,138.333–3,934.000 | 1,796.295 | 349.985 | 3.282415 |
| Zero-delay gates | 26 | 3,138.333–3,934.000 | 1,796.295 | 349.985 | 3.282415 |
| Typical SDF | 26 | 3,138.450–3,965.149 | 1,795.718 | 350.489 | 3.282434 |
| Slow SDF | 26 | 3,138.451–3,965.150 | 1,795.719 | 334.467 | 3.282435 |
| Fast SDF | 26 | 3,137.864–3,964.563 | 1,796.132 | 350.075 | 3.282434 |

The RTL and zero-delay legs use cocotb with Icarus. The three full-duration
routed legs use compiled CVC and an HDL host. Both hosts drive the normal
serial loader and decode external-pin observations with the same independent
USB receiver. The compiled host records resolved D+/D−, output enables,
configuration and host-drive transitions at picosecond resolution. Its 1 ns
poll controls when it can issue another command. The recorded transition
times determine turnaround and release.

All three compiled legs use the same frozen LibreLane tile. Each normalized
corner supplies 51,133 cell IOPATHs and 25,684–26,236 nonzero interconnect
entries. CVC applies top-level input interconnect as module input port delay.
The adapter disables timing checks and ties each cell model's optional delayed
timing-check terminals to the original terminals. The SRAMs use functional
zero-delay models. The records include all source and propagation-file hashes,
the per-corner warnings, and compressed pin traces for regrading. The separate
Icarus wire-control records describe their partial annotation. The capture-cell
experiment above addresses the asynchronous input left ideal by both digital
models.
[Three-corner propagation and pin traces](../../verification/records/usb-ls-device-routed-enumeration/records/20261230-094640-1ad943f.md)
