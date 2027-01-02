# Full-roster follow experiment · pre-run plan for #902

Freeze this file, the harness and the images before the measured campaign.
Baseline `4d5a16cc45f3220315c507f0146c5fa42729e721`, DR 0017.
The output plan records the actual harness commit and SHA-256 pins before
launch. Only the sender, its host and the observer have the schedule.

## Eligibility

Take every family of [#890](../../firmware/roster.json) with simulation
evidence for both roles, regardless of the follower's ability to install
the peer. This table supersedes stale inventory paths **for this run only**.
Names below are .hex stems in firmware/build, except F/ in
fpga/icepi_zero/firmware and U/ in verification/cocotb/usb_ls_rx.
C means value-dependent conversation, D means decode only. Times are
milliseconds of execution per load. Multiply by the indicated count for
reloaded one-shot programs. W0..W3 correspond to B's uio[4..7].

| Truth | Grade | A | Standalone B | A to B lanes | ms | RTL evidence |
|---|---|---|---|---|---:|---|
| uart | C | F/uart_sender_38400 | F/uart_peer_38400 | W1 crossed to W2 both ways, 1302 clocks/bit | 30 | F |
| can_2a | C | F/can_sender_step | can_peer | AND both W1 onto W2, 400 clocks/bit | 30 | C, pilot |
| i2c | C | F/i2c_sender | F/i2c_target_one_byte | direct SCL/SDA W2/3, ~500 clocks/bit | 6 | F |
| spi | C | F/spi_sender | spi_device_mode0 | direct CS/MOSI/MISO/SCK W0..3, mode 0 | 6 | F |
| midi | D | midi_tx | midi_rx | UO0 to W2 | 4 | M |
| dmx512 | D | dmx512_tx | dmx512_rx | UO0 to W2 | 24 | D |
| ws2812 | D | ws2812 | ws2812_rx | UO7 to W2 | 6 | W |
| i2s | D | i2s_tx | i2s_rx | UO5..7 to W1..3 | 1 | I |
| modbus_rtu | C | modbus_client | modbus_rtu | DE W0, crossed TX W1 to W2 | 10 | R |
| ps2 | C | ps2_host | ps2_device | UIO2/3 to W2/3, pulled up | 6 | P |
| onewire | D | onewire_master | onewire_device | UIO3 to W3, pulled up | 20 | O |
| swd | D | swd_probe | swd_target | UIO3/2 to W2/3, released high | 10 × 0.4 | S, T |
| nec_ir | D | nec_ir | nec_ir_rx | UO7 carrier to active-low W2, hold 20 µs after high | 72 | N, E |
| usb_ls | D | usb_ls_tx | U/usb_ls_rx_e{0_supervisor,1_line,2_protocol,3_report} | UO0/1 to W0/1 | 10 × 0.4 | U, V |

1-Wire temperature and the fixed SWD probe's read do not echo a fresh
value. Require a decoded command, never count presence or ACK as conversation.
USB has both TX and receive-only firmware even though the EP0 device lacks
an enumerating host. The 1,009-word SWD target and four-bank USB receiver
are eligible even though neither fits a single follower slot.

Excluded families are DALI (master only, no gear), JTAG (probe only,
no TAP) and 10BASE-T (60 MHz TX pair only, no RX). The separate inventory
exclusions are support programs (supervisor and classifier) and the three
EP0 device banks without a host. No extra family is hidden there.

Evidence keys below give experiment/record under verification/records.
The input check matches the image hashes in these records. F exercises both
ends on the RTL wrappers. C is the standalone CAN bench for the underlying
sender and peer. The pilot also exercises the exact step-on-failure CAN
variant against that peer. H pins that variant and noise in the FPGA demo.

```
F fpga-follow-demo/20270101-210907-6cddd29
C firmware-can-peer/20270102-013042-d8de436
H fpga-follow-demo/20261230-190006-e60d64a
M firmware-midi/20261230-155000-3a79f60
D firmware-dmx512-rx/20261230-154837-3a79f60
W firmware-ws2812-rx/20261230-155026-3a79f60
I firmware-i2s-rx/20261230-154958-3a79f60
R firmware-modbus-client/20261230-155002-3a79f60
P firmware-ps2-host/20261230-155007-3a79f60
O firmware-onewire/20261230-155004-3a79f60
S firmware-swd/20261230-155017-3a79f60
T firmware-swd-target/20261230-155018-3a79f60
N firmware-nec-ir/20261230-155003-3a79f60
E firmware-nec-ir-rx/20261230-170039-2d8c8cd
U firmware-usb-ls/20261230-155024-3a79f60
V firmware-usb-ls-rx/20261230-155728-bb0f334
```

## Stimulus and receiver

Two Verilated instances of the unmodified four-engine chip with the
Icepi synchronous SRAM shim. Independent clocks as in the two-wrapper
bench, A period 20 ns, B period 19.98 ns, first rises at 0 and 7.101 ns.
Order events in ps, floor to ns for capture. Ideal direct wires and
pull-ups, no cable delay, serializer, analog effects or metastability.
B always sees its own drive AND the incoming nibble. B always sends
its own released-high drive nibble. Neither marker nor truth enters B.

B boots once per seed via strap 01 and spi_flash_bram. Use follow_demo's
flash unchanged, 1024-byte stride. Slot 0 F/follower, 1 classify_rules,
7 F/classify_rules_no_w1 (ignore self TX on UART/CAN), 2/4/5/6 the C
peers above for UART/CAN/I²C/SPI. Three contrary names drop a peer,
four matching names accept, unknown has no weight. WS2812 can be named
without a load. No other image is installed or selected by the host.
This measures that frozen configuration, including the missing receivers.
No acceptance counts as a decode. A one-way success would need the
matching receiver's completed payload on B (per roster, SETUP bytes and
valid CRC for USB). The pinned flash has no such reporting path.
Modbus write/readback and PS/2 echo likewise need their absent servers.
The exporter checks Engine 2 enables against the installed names.

Use seeds 902001 through 902012, one continuous run per seed. Randomize
the outgoing lists and start of an Euler tour on the ordered family list
in experiment.py. Odd seeds take forward offsets 1..7 modulo 14, even
seeds 8..13, each set connected and balanced. Every seventh transition
has 5 ms silence, 1 ms F/board_a_noise on crossed W2, or both. Recompute
pairs from protocol windows, retaining the intervening kinds and ignoring
self transitions, initial slots and run boundaries, irrespective of B.
Require six of every ordered pair (1,092 distinct-slot changes).

At each observer marker reset A alone, serial-load MSB first and use the
table's dwell. Add 216 + 16 × image words A cycles per load for reset,
MODE, priming and the final 200 muted cycles (release belongs to that
window). Silence holds reset. Use follow_demo.values and program for
the four installed senders, including the CAN data words. All other
images run verbatim. End of window is the deadline, including for a
one-shot sender that has already halted. Do not extend a failed trial.

## Scoring and admission

* Use the #896 checker unchanged. First A stimulus edge starts all clocks,
  excluding B's own CAN contribution. Count actual transitions of B's
  UO[2:0] to zero or a name as rejection or acceptance. Retain every
  wrong name, missed switch and false rejection by the checker's rules.
  For the confusion matrix take **the first classifier mailbox write**
  from that edge through the window (from start in silence), including
  0xC0 explicit unknown. Absence of a write is no answer. A burst may
  straddle the boundary. Also report all status names independently.
* Conversation time ends at the first successful A verification pulse
  with wire-confirmed data. UART byte XOR 0x5A, CAN 0x321 → 0x322
  byte plus one modulo 256 with CRC and ACK, SPI preceding CS byte XOR
  0x5A, I²C complement of the written byte after ACKs. A failed pulse
  with a sent byte and a decoded reply is wrong, with no reply is an
  attempt timeout. Count pulses without a complete request byte separately,
  including SPI priming. No result is invented for interrupted frames.
  A slot timeout means no verified exchange or correct decode by deadline,
  even with zero completed attempts. A failed decode window lacks a correct
  payload. Count explicit wrong decode events separately.
* For each latency give nonmissing n, median (midpoint for even n),
  nearest-rank p95, maximum and missing count in ns. Include all destination
  windows and separately the actual changes by ordered pair. Inapplicable
  times are missing. No interpolation of missed switches.
* Admit a family only if **at least 95%** of all its protocol windows
  (including initial windows) avoid a missed switch, **at least 95%**
  complete a correct exchange or decode, and **at most 1%** have any
  wrong status name or false rejection. Use the same denominator for
  each gate. This allows some delayed starts but is strict on misleading
  status. Controls are diagnostic only.

## Sizing check

`python3 verification/hopping/run.py` runs the seven-slot pilot twice and
tests a CRC-signed UART peer mutant (XOR 0x5B). Seed 902 took 10.649 s
then 10.286 s for 4,420,336 A cycles each, about 415k cycles/s on the
first run. Traces matched byte for byte, all four conversations succeeded,
and the mutant produced 41 wrong replies and no success. Use 12 concurrent
processes for the roughly 70–83 million cycles per shard.
