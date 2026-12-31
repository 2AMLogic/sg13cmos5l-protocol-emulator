# Silicon assurance: record findings

Companion to [`silicon-assurance-audit.md`](silicon-assurance-audit.md), which
is rendered by `scripts/run_silicon_assurance.py` and is not edited by hand.
This file records why a published number differs from an earlier one, and known
limits on reproducing the published numbers. Entries are appended, not removed.

All runs below used the repo's `klt`-independent gate-level flow
(`scripts/run_silicon_assurance.py --refresh-images`, Icarus Verilog 13.0) on
the sign-off artifacts of CI run `48902157729`, written to a scratch copy of
`docs/data/silicon_assurance_summary.json`.

## F1 (2026-12-25): `i2c_fast_sr_poll` `output_transitions`, 114 vs 111

`main` at `1cc2e643a` records `114` at all three SDF corners. The 1 ps entry
that replaces it records `111`.

**`114` is not the output of a run.** It first appears in merge commit
`07f4a623e` (a conflict resolution for #885). Both parents of that commit
record `111`. In this image's entry the merge changed those three values and
nothing else: `elapsed_s`, the delays, the sample digest and the protocol
measurements are those of the earlier `111` run.

**A re-run gives `111`** at all three corners, with the standard-cell models of
both IHP-Open-PDK commits named in F2.

## F2 (2026-12-25): minimum clock-to-out depends on the standard-cell Verilog

The summary's `signoff_provenance.pdk_commit`
(`e73adb4045731ddec21634146d536380057f6a26`) is read from the sign-off
artifacts. It names the PDK that built the layout. It does not identify the
standard-cell Verilog that a simulation compiled: that comes from `--pdk-root`,
and the runner records no hash of it.

The two libraries compared here:

| IHP-Open-PDK commit | `sg13cmos5l_stdcell.v` MD5 |
|---|---|
| `e73adb4045731ddec21634146d536380057f6a26` | `72f2f331932877118969412f963f4c80` |
| `f7bca32694fe3d58be0cc7d9df4b9f5db7161a14` | `16b5923c20105e56e9bc089dea39c7c1` |

`sg13cmos5l_udp.v` is identical in both (`bec05be27227cf19fdf94b1fbcae6835`).

`min_clk_to_out_ns` at (slow, typ, fast):

| Image | Committed | Re-run, `f7bca326` | Re-run, `e73adb40` |
|---|---|---|---|
| `i2c_fast_sr_poll` | 2.244, 1.414, 0.949 | 2.244, 1.414, 0.949 | 2.374, 1.494, 1.007 |
| `uart_tx` | 2.330, 1.481, 0.992 | 2.330, 1.481, 0.992 | 2.441, 1.561, 1.032 |
| `i2c_fast_sr` | 2.244, 1.414, 0.949 | not run | 2.374, 1.494, 1.007 |
| `spi_mode0` | 2.206, 1.406, 0.948 | not run | 2.343, 1.491, 0.994 |

For these four images, `output_transitions` and `max_clk_to_out_ns` (and so the
setup margin) are the same as committed under `e73adb40`.

What this means for the published tables:

- The committed values for `i2c_fast_sr_poll` and `uart_tx` reproduce with the
  `f7bca326` library, not with the one `pdk_commit` names.
- Which library each other image entry was simulated with is not recorded and
  has not been established.
- A published minimum delay can differ between the two libraries by up to
  0.14 ns in the rows above. Images outside this table were not compared.

Not done: the entries have not been regenerated against one library, and the
runner does not yet record the library hash per entry. Both are tracked in
#1007.

## F3 (2026-12-25): full 44-image `1 ps` refresh and library hash pinning on `e73adb40` (#1007)

All 44 audited Track 1 firmware images (`132` 3-corner post-PnR SDF runs + `44`
4-state RTL reference runs) were refreshed at `1 ps` resolution on CI run
`48902157729` using the standard-cell Verilog models from `IHP-Open-PDK`
`e73adb4045731ddec21634146d536380057f6a26` (matching
`signoff_provenance.pdk_commit`), and committed directly to
`docs/data/silicon_assurance_summary.json` and `docs/silicon-assurance-audit.md`:

| File (`IHP-Open-PDK` `e73adb4045731ddec21634146d536380057f6a26`) | MD5 | SHA-256 |
|---|---|---|
| `sg13cmos5l_stdcell.v` | `72f2f331932877118969412f963f4c80` | `485945f1b167daa68354548f46c95bdbff7d931516fc5b4edd47f2e2cd555735` |
| `sg13cmos5l_udp.v` | `bec05be27227cf19fdf94b1fbcae6835` | `5491a3edf7468792b5222e7abe057e0583a407c01b2086d4fd44a55b6cf88055` |

(For comparison, `f7bca32694fe3d58be0cc7d9df4b9f5db7161a14`'s
`sg13cmos5l_stdcell.v` has SHA-256
`b0adbc84c8f78feb01c3d8d9d55e9818ee6502347d336f3a1f846e6a5d64e0a2`.)

`scripts/run_silicon_assurance.py` now records `stdcell_verilog_sha256` and
`udp_verilog_sha256` on every entry in
`tracks.track1_post_pnr_sdf_protocols.firmware_images` and records
`stdcell_verilog_v` and `udp_verilog_v` under
`signoff_provenance.artifacts_sha256` when all entries share one library;
`scripts/test_silicon_assurance.py` asserts that every entry matches those
top-level digests and that `whole_ns_timed_images()` is empty.

Outcome across the 44 images:

- **Seven previously `1 ns`-logged images refreshed to `1 ps` (`0` failures):**
  `classify_learned` (`min_clk_to_out_ns` `2.441 / 1.571 / 1.032 ns`,
  `max_clk_to_out_ns` `5.154 / 3.284 / 2.176 ns` at `slow / typ / fast`),
  `modbus_client` (`2.261 / 1.451 / 0.974 ns`, `5.154 / 3.284 / 2.176 ns`),
  `onewire_device` (`2.395 / 1.516 / 1.009 ns`, `5.154 / 3.284 / 2.176 ns`),
  `spi_device_mode0` (`2.422 / 1.543 / 1.015 ns`, `5.101 / 3.241 / 2.153 ns`),
  `spi_device_mode1` (`2.422 / 1.543 / 1.015 ns`, `5.154 / 3.284 / 2.176 ns`),
  `spi_device_mode2` (`2.422 / 1.543 / 1.015 ns`, `5.101 / 3.241 / 2.153 ns`),
  and `spi_device_mode3` (`2.422 / 1.543 / 1.015 ns`,
  `5.154 / 3.284 / 2.176 ns`). All seven passed lockstep, protocol reference
  decoding, and open-drain glitch checks without modification, removing the
  refresh-pending exception notice from `docs/silicon-assurance-audit.md`.
- **Remaining 37 already-`1 ps` images unified onto `e73adb40`:** across all 37
  images, `max_clk_to_out_ns`, `setup_margin_to_16ns_sample_ns`, and
  `samples_digest_sha256` were unchanged at every corner. Three images
  (`ps2_host`, `uart_peer`, `uart_sender`) already matched `e73adb40`
  identically. On the other 34 images (previously run against `f7bca326`),
  `min_clk_to_out_ns` shifted upward by `+0.100 .. +0.150 ns` (`slow`),
  `+0.060 .. +0.090 ns` (`typ`), and `+0.040 .. +0.060 ns` (`fast`) — matching
  the four-image comparison in F2 — and on six multi-bit `uo_out` workloads
  (`demo_roundtrip`, `i2s_tx`, `nec_ir_rx`, `uart_rx`, `uart_rx_115200`,
  `uart_rx_9600`) `fast`-corner `output_transitions` separated sub-nanosecond
  pin transitions that had coincided at identical picoseconds under `f7bca326`.

Addendum (2026-12-25, #1012 merge with `main`): `classify_rules` (#867) landed
while the refresh above was in review, making 45 audited images. It was
refreshed with the same CI run `48902157729` artifacts and the same two library
digests; RTL and all three SDF corners passed. `max_clk_to_out_ns`,
`setup_margin_to_16ns_sample_ns` and `samples_digest_sha256` were unchanged, and
`min_clk_to_out_ns` moved from `2.373 / 1.514 / 1.026 ns` to
`2.473 / 1.574 / 1.066 ns` (`slow / typ / fast`), the same shift described above
for images previously run against `f7bca326`.

Addendum 2 (2026-12-25, #1012 merge with `main` after PR #1011): `can_peer` and
`can_sender` (#885) landed on `main` logged at `1 ns` whole-nanosecond timing
without per-image library hashes, bringing the audited Track 1 total to 47
images (`141` 3-corner SDF runs + `47` 4-state RTL reference runs). Both were
refreshed at `1 ps` resolution with the same CI run `48902157729` artifacts and
the same `e73adb40` `sg13cmos5l_stdcell.v` / `sg13cmos5l_udp.v` SHA-256 digests:
RTL and all three SDF corners passed with `0` X/Z errors, `0` lockstep
mismatches, `0` protocol violations, and unchanged `output_transitions` and
`samples_digest_sha256` (`can_peer`: `min_clk_to_out_ns` `2.0 / 1.0 / 1.0 ns` ->
`2.261 / 1.451 / 0.974 ns`, `max_clk_to_out_ns` `5.0 / 3.0 / 2.0 ns` ->
`5.056 / 3.206 / 2.138 ns` at `slow / typ / fast`; `can_sender`:
`min_clk_to_out_ns` `2.0 / 1.0 / 1.0 ns` -> `2.261 / 1.451 / 0.974 ns`,
`max_clk_to_out_ns` `5.0 / 3.0 / 2.0 ns` -> `5.154 / 3.284 / 2.176 ns`).

Addendum 3 (2026-12-25, #1012 merge with `main` after PR #978): `i2c_target`
(#876) landed on `main` without per-image library hashes, bringing the audited
Track 1 total to 48 images (`144` 3-corner SDF runs + `48` 4-state RTL
reference runs). It was re-simulated with the same CI run `48902157729`
artifacts and the same `e73adb40` `sg13cmos5l_stdcell.v` /
`sg13cmos5l_udp.v` SHA-256 digests; see its entry in
`docs/data/silicon_assurance_summary.json` for the per-corner results.

Addendum (2026-12-28, issue #1074): the `can_peer` (220 words) and
`can_sender` (248 words) images changed to receive and send the stuff bit owed
after the last CRC bit. Both were refreshed with `--refresh-images` against the
same CI run `48902157729` artifacts and the same `e73adb40` library digests:
RTL and all three SDF corners passed. This audit's stimulus has no frame with a
trailing stuff bit; those frames are covered by
`verification/test_firmware_can_peer.py` on RTL, not at gate level.

On the final layout (CI run `52359005000`) both images were simulated again on
2026-12-29: RTL and all three SDF corners passed. The limit on trailing stuff
bits above still holds.

## F4 (2026-12-29): full run on the final 1,024-word layout, and two corrections to its summary

All six tracks ran in one pass on the artifacts of CI run `52359005000`
(`222e0d44c`), with `scripts/run_silicon_assurance.py` at `10fbb5c1e`. Every
simulation passed. Two things about the published summary are not direct output
of that pass:

- **Clock label.** At that commit the script wrote `50.0 MHz` and `20.0 ns` as
  the Track 5 target without reading them. The layout was timed at 60 MHz. The
  target clock and I/O delay now come from the layout's own SDC (`16.6667 ns`,
  `3.3333 ns`). The slacks and violation counts were read from the timing
  reports and did not change.
- **Final inventory check.** The pass ended with an error after all simulations:
  the check did not receive the list of images that other benches cover
  (`IMAGES_CHECKED_ELSEWHERE`), so it reported five of them as missing. The
  script had already saved its data. After the fix the same data passed the
  check and was published; nothing was simulated again.

`classifier_decide.hex` changed after that commit. Track 1 does not run it.
