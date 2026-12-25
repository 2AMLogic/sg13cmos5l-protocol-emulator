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
   `eth_10bt_p.asm` and `eth_10bt_n.asm`, in `firmware/asm/` with the other
   committed programs (their built images and cycle reports in
   `firmware/build/`, the generator `gen_eth_10bt.py` in `firmware/tools/`).
   They started in `verification/cocotb/multi_engine_eth_10bt/` and moved
   once they had routed-netlist runs, which every image there must have
   (issue #949, with the DR 0010 `eth_10bt` pin-role profile every file
   under `firmware/asm/` needs). P3 is not built and stays not admitted.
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
- **Both images run in lockstep on the routed netlist with back-annotated
  delays.** Record
  `verification/records/post-layout-sdf-regression/records/20261224-163843-f32faa8.md`
  (`flow/run-post-layout-sdf-eth-10bt.sh`, on the same netlist and SDFs; a
  re-run from `firmware/asm/` after issue #949 moved the images, superseding
  `20261224-111630-397595c` with the same figures). At
  `nom_slow_1p08V_125C`, `nom_typ_1p20V_25C` and `nom_fast_1p32V_m40C`, at a
  16.666 ns clock, the independent receiver decodes the frame (FCS and UDP
  payload) at every corner, and all five mutants are rejected on the routed
  netlist. "TD− one cycle late" fails as an intermediate pair state with no
  differential voltage.
- **Measured skew.** The TD+ and TD− transitions one clock edge launches reach
  the pins at most 280 / 170 / 80 ps apart (slow / typ / fast), against the
  STA bounds 4.54 / 4.31 / 4.16 ns. Each line's edges are within 2342 ps (TD+)
  and 2444 ps (TD−) of the 50 ns grid at the typical corner, a figure that
  includes the bench clock's 2 ps per half-bit; against the bench clock's own
  grid they are within 140 ps.
- The SRAM macro is simulated functionally there, not timing-annotated, and
  there is no Tiny Tapeout mux, pad, board or link partner in the simulation.
- Not shown: skew through the Tiny Tapeout mux and pads, edge rate, jitter at
  the pad, and any real link partner. The bench has not been run at zero delay
  on the gate-level netlist.
- The board clock must be within 100 ppm. The organizers measured one demo
  board at +92 ppm and suggest a dedicated oscillator.
- Link pulses are not sent. Frames repeat about every 14 ms instead.
