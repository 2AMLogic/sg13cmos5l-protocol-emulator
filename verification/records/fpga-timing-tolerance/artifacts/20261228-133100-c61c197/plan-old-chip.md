Rules fixed before the formal runs, 2026-12-28T03:28:23Z. Commit 9c87a6afbb90b9d64af8a7060a50581fb11c9c20, bitstream 49fac97c, variants.json SHA-256 0c962eacf7bf201afe9082c1705f6f0fa9a9e8f449a415cca2e5de855b7659a6.

Pair 2 only. Pair 1 is left out because its link shows damaged frames and CAN losses in fpga-follow-demo; that was known before this plan.

**Sweep.** Question: how far can the sender's bit time be from nominal before Board B (a) stops naming the protocol, (b) stops answering correctly?
- Only Board A's programs change. Board B keeps the frozen classifier, programs and image of fpga-follow-demo, all at nominal timing.
- 87 settings of protocol and bit time, 30 slots each, random order, never the same protocol twice in a row, mean 2 s per slot (1.5 to 2.5 s), seed 5001. The bit time of every setting is measured on the ISA model and on no board.
- Named: the right name appears in the slot. A wrong name is counted even if the right one follows.
- Naming range: the settings around nominal, without a gap, where all 30 switches are named and none wrongly.
- Answering range: the settings around nominal, without a gap, where every slot is answered and at least 99 % of the exchanges in the second half are right.
- Settings the 256-word program memory or the shortest delay cannot hold are left out; they are listed by --build.

**Long run.** Question: how rare are misses and wrong names at nominal timing?
- fpga-follow-demo's follow_demo.py, unchanged. Five protocols, 20,000 slots, mean 1 s, seed 5002, after the sweep.
- Reported with one-sided exact 95 % upper bounds. This run stands alone; its count is not added to earlier runs.

**Both.** Every slot counts. A run that breaks off is reported with the slots it has, then repeated in full with seed +10. No change to firmware, image or scripts during the runs. Damaged status readings (back to the same status within 20 us) are listed apart, as before.

Seen before this plan: one pilot, seed 9001, 243 slots of 1 s, 3 per setting. It set the grid and the slot length (UART below 90 % of nominal took up to 0.54 s to name). It is kept, and not counted.

Changed 2026-12-28T03:29:26Z: the sweep was stopped after its first few minutes and starts again with seed 5011. Reason: a rounding fault gave two CAN settings the bit time of their neighbours (397 and 401 cycles twice, 398 and 402 never). Its slots are kept in aborted-sweep.jsonl and not counted. New commit b1f4254612d221d0ad07b40ab9da255cc5386a3f, variants.json SHA-256 387d95111504e6f7a4a1c6b3686c7f5d0fa3ce38b678cfcfca322f01b244d266. Nothing else changed.
