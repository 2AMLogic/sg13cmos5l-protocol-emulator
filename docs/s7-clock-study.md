# How far is S.6 from the S.7 clock goal?

The [S.7 goal](ROADMAP.md#s7-targets-80-mhz) is 80 MHz. That gives the
[existing SPI burst at four cycles per bit](../firmware/asm/spi_mode0_burst3.asm) a
20 MHz clock budget. A 50 ns Manchester half-bit in the
[10BASE-T transmitter](../firmware/tools/gen_eth_10bt.py) would have four
instruction slots, up from three at 60 MHz. Actual pin rates still need
verification with retimed firmware and the external interface.

## What the existing layout tells us

The local OpenSTA 3.1.0 sweep in LibreLane 3.1.0rc1 uses the routed **S.6**
netlist and extracted wiring delays. The [official 60 MHz result](../verification/records/librelane-corner-timing/records/20261230-182110-be9d350.md)
has 0.5404 ns of setup margin at the slow corner. Moving from 16.6667 ns
to 12.5 ns takes away 4.1667 ns. The sweep keeps the physical layout fixed
to measure the gap an S.7 design must close.

| Clock | Slow setup | Typical setup | Fast setup | Worst hold | Endpoints missing setup |
|---|---:|---:|---:|---:|---:|
| 60 MHz | +0.540 ns | +6.380 ns | +7.541 ns | +0.152 ns | 0 |
| 75 MHz | −2.793 ns | +3.248 ns | +5.541 ns | +0.152 ns | 1,063 |
| 80 MHz | −3.626 ns | +2.415 ns | +5.041 ns | +0.152 ns | 1,239 |

All misses occur at 1.08 V and 125 °C. At 80 MHz the worst path to each
failing endpoint starts in a program SRAM. Only 16 endpoints are boot-ROM
registers. The [longest path](../verification/records/librelane-corner-timing/artifacts/20261230-182110-be9d350/slow-corner-worst-path.rpt)
ends at one of them. All four engines also have failing paths outside
the boot ROM.

The first experiment is to compute the [next fetch address](../rtl/protocol_core.v#L574-L616)
and memory controls in parallel with [extension read substitution](../rtl/protocol_engine_shim.v#L80-L107).
Compare the resulting pin traces cycle by cycle with S.6. An extra cycle
per SPI bit would cut the 80 MHz burst rate from 20 to 16 MHz.

## Repeat the comparison

Run from the repository root with Docker and `PDK_ROOT` pointing to the
parent of the [IHP SG13CMOS5L installation](../verification/records/librelane-corner-timing/artifacts/20261230-182110-be9d350/pdk.json).
The script keeps the propagated clock, 5% derates and 0.25 ns uncertainty.
Only the period and the corresponding 20% I/O delays change. Each report
lists the worst failing setup path per endpoint. To identify boot-ROM
registers, match the endpoint cells in the report to their `Q` nets in
`design.v` and count the bits of `raw_rom_word_0`.

```sh
set -eu
records=verification/records
sta="$records/librelane-corner-timing/artifacts/20261230-182115-be9d350"
libs="$PDK_ROOT/ihp-sg13cmos5l/libs.ref"
work=$(mktemp -d)
mkdir "$work/lib"
cp "$records/post-layout-sdf-regression/artifacts/20261230-182240-be9d350/tt_um_2amlogic_protocol_emulator.v" "$work/design.v"
gzip -dc "$records/sta-corner-sweep/artifacts/20261230-182113-be9d350/tt_um_2amlogic_protocol_emulator.spef.gz" > "$work/design.spef"
cp "$libs"/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_*.lib \
   "$libs"/sg13cmos5l_sram/lib/RM_IHPSG13_1P_1024x16_c2_bm_bist_*.lib \
   art/tt_2am_owl_emblem.lib "$work/lib/"
cp "$sta/period-16p667.sdc" "$work/60.sdc"
sed 's/-period 16.6667 /-period 13.3333333 /; s/_delay 3.3333 /_delay 2.6666667 /' "$work/60.sdc" > "$work/75.sdc"
sed 's/-period 16.6667 /-period 12.5 /; s/_delay 3.3333 /_delay 2.5 /' "$work/60.sdc" > "$work/80.sdc"
sed -n '1,/^report_tns -min/p' "$sta/sta.tcl" > "$work/paths.tcl"
cat >> "$work/paths.tcl" <<'TCL'
report_checks -path_delay max -slack_max 0 -group_path_count 20000 -endpoint_path_count 1 -format summary -digits 6
exit
TCL
docker run --rm --network none -v "$work:/work" -w /work ghcr.io/librelane/librelane:3.1.0rc1 sh -ec '
  for c in slow_1p08V_125C typ_1p20V_25C fast_1p32V_m40C; do
    for f in 60 75 80; do
      CORNER=$c SDC=$f.sdc sta -no_init -exit paths.tcl > "$c-$f.rpt"
    done
  done'
grep '^worst slack' "$work"/*.rpt
awk '$NF ~ /^-[0-9]/ && NF == 5 {n[FILENAME]++} END {for (r in n) print r, n[r]}' "$work"/*.rpt
```
