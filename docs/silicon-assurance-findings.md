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
