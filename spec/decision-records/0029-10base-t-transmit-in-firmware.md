# 0029: 10BASE-T Transmit in Firmware, Without DR 0015's P3

Status: **Proposed 2026-12-24.** Not ratified; that takes the two `RATIFY-KEY`
reviews (`docs/ratification-gate.md`). It changes no RTL, no ISA file and no
target-spec value, and makes no row met.
Date: 2026-12-24

## Context

DR [`0015`](0015-stretch-protocols-with-neutral-primitives.md) deferred
10BASE-T transmit because it needed P3, a Manchester output stage that failed
the record's admission test. Its schedule assumed one engine, a 50 MHz clock
and a data bit isolated in software before each `OUT`.

DR [`0027`](0027-multi-engine-8x4-architecture.md) has since added per-engine
pin masks and four engines. The organizers have also confirmed that a 60 MHz
clock from the demo board is acceptable, which makes a half-bit exactly 3
cycles.

## Decision (proposed)

1. Ship 10BASE-T **transmit** as firmware on the frozen ISA:
   `eth_10bt_p.asm` and `eth_10bt_n.asm`, in
   `verification/cocotb/multi_engine_eth_10bt/` with the other multi-engine
   programs. They move to `firmware/asm/` once they have routed-netlist runs,
   which every image there must have. P3 is not built and
   stays not admitted.
2. The claim is a frame transmitter: preamble, SFD, addresses, payload, live
   CRC-32 FCS and TP_IDL at 10 Mbit/s, as a differential pair from two engines
   in lockstep.
3. This replaces DR 0015's deferral of 10BASE-T TX only. 10BASE-T RX and
   low-speed USB RX stay deferred.
4. 10BASE-T stays excluded from row 13: DR 0015 considered it before the ISA
   froze.

## Why it fits

| Per bit (6 cycles) | Slots |
|---|---|
| `OUT` complement, `OUT` data | 2 |
| shift both registers | 2 |
| `CRC_BIT` | 1 |
| free | 1 |

Fetching the next octet, testing for the last one and looping use the free
slots of an octet. The programs take 216 and 209 of 256 words.

## Evidence and limits

- `verification/test_multi_engine_eth_10bt.py` runs both images on the RTL top. An
  independent receiver (`verification/reference_models/ethernet_10bt.py`, FCS
  by zlib) decodes the frame, finds every edge on the 50 ns grid, and rejects
  five mutants.
- **60 MHz closes in post-route STA.** The shipped layout, not re-routed, has
  +3.37 ns worst setup slack at 16.667 ns (slow corner) and no hold, recovery
  or removal violations at any corner. Record
  `verification/records/librelane-corner-timing/records/20261224-075836-a6c2ee3.md`.
- That record bounds the TD+/TD− skew at 4.5 ns inside the tile (slow corner).
- Not shown: gate-level or SDF behaviour, skew through the Tiny Tapeout mux and
  pads, edge rate, jitter at the pad, and any real link partner.
- The board clock must be within 100 ppm. The organizers measured one demo
  board at +92 ppm and suggest a dedicated oscillator.
- Link pulses are not sent. Frames repeat about every 14 ms instead.
