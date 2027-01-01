Rules fixed 2026-12-28T12:03:26Z, before the runs. New chip (DR 0037), commit c605d01855b27193d778a39c437f12ffcf827077, bitstream a4bbac8147bc82d5cb4e53f36d5ab69e2cd266c0bee20be365cb2ddfcfe1976e, pair 2 only (pair 1's wiring is known to damage frames). Senders, classifier, programs, scripts and counting rules are those of the earlier plan (plan.md); only the chip image is new.
1. Timing sweep: 87 settings x 30, mean 2 s, seed 6011.
2. All seven kinds, noise and silence included: 1,500 slots, mean 2 s, seed 6003.
3. Long run: five protocols, 20,000 slots, mean 1 s, seed 6002.
Every slot counts. A run that breaks off is reported with the slots it has, then repeated in full with seed + 10.

Changed before the runs of seeds 6101 to 6110 (first start 2026-12-28T17:12:57Z): the long run of point 3 broke off after 8,886 slots because one USB command got no reply. Point "repeated in full with seed + 10" is replaced: ten runs of 2,000 slots, seeds 6101 to 6110, so that a break costs less. A run that breaks off is kept, counted with the slots it has, and repeated once in full with seed + 100. Everything else is unchanged.

The 20,000-slot run on the previous chip (seed 5002) follows the earlier plan in ../../../../fpga-timing-tolerance.
