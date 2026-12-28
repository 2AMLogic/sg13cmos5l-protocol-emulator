Rules fixed before the formal runs, 2026-12-27T13:24:24Z. Commit 8298d1a520defdb307ef90b0813be25c2c872274, bitstream 49fac97c.
- Unattended: both pairs, all seven kinds, 750 slots each, mean 10 s (7.5 to 12.5 s), seeds 1001 and 1002.
- Live: both pairs, 20 slots each, mean 60 s, seeds 2001 and 2002, after the unattended runs.
- None of these seeds was used while developing. No firmware, wrapper or script change during the runs.
- Every slot counts. A run that breaks off is reported with the slots it has, then repeated in full with the next seed (+10).
- A switch is missed if the right name never appears in its slot. A name for noise is a wrong name.
- Simulation: same firmware, seeds 901 to 908, 30 slots of 25 ms each.

Added 2026-12-27T14:03:07Z, before any of these runs, while the unattended runs were going:
- Pairs run: the five protocols only, 1500 slots per pair of boards, mean 1 s, seeds 3001 and 3002, same frozen commit. Aim: 100 or more switches for each of the 20 ordered pairs of protocols (#886).
- Clock difference: clock_diff.py, three times per pair of boards.
- CAN: 21 batches of 25 rounds per pair with every trace saved, current decoder, original CI bitstream.

Changed 2026-12-27T15:04:00Z:
- Pair 1's unattended run (seed 1001) broke off after 440 slots at 14:38Z: an upload to Board A lost bytes on USB (host controller stalls in the Pi's kernel log). The 440 slots are reported. By the rule above it is repeated in full with seed 1011.
- For the repeat and later runs the controller on Board A's host retries uploads and log reads (host_retries per slot, commit b43805c4cc727c52990ccd3d0686d2a7bfb1f658). Firmware and bitstream are the same. Pair 2's running test keeps the old controller.
- 2026-12-27T15:05:53Z: after reading pair 1's 440 slots, --report now lists status readings that return to the same status within 20 us as damaged link frames, apart from the counts. Board B needs at least four classifier answers (about 85 us each) to change its name back.
- 2026-12-27T15:30:52Z, before the CAN repeat began: it will use this branch's image (49fac97c, lane link switched off) and code, not the older CI image, so that the record matches the merged wrapper.

Added 2026-12-27T17:49:22Z, before this run:
- Hold test. Reason: pair 1's repeat (seed 1011) dropped the held name twice while CAN was still playing (slots 582 and 657) and named it again within 7 ms. Pair 2 did not do this in its unattended or pairs run.
- Question: does the drop follow pair 1's wiring, or does it also happen on pair 2? Same frozen firmware, image and scripts. UART and CAN only, 240 slots, mean 30 s, so about one hour of each on the wire. Seeds 4001 (pair 1) and 4002 (pair 2).
- A drop is counted by the existing rule: the held name is lost after it was accepted, while the same protocol plays, and the status does not return within 20 us. Rate = drops per hour on the wire, for each protocol.
- Two drops in about 0.5 h of CAN on pair 1 predict about 4 to 6 in this run. None on both pairs would not explain the two drops, only bound their rate.
- This run is extra. It does not replace or change any earlier count.
