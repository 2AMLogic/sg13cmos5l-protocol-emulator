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

| Clock | Slow setup | Typical setup | Fast setup | Worst hold | Setup misses (slow / typical / fast) |
|---|---:|---:|---:|---:|---:|
| 60 MHz | +0.540 ns | +6.380 ns | +7.541 ns | +0.152 ns | 0 / 0 / 0 |
| 75 MHz | −2.793 ns | +3.248 ns | +5.541 ns | +0.152 ns | 1,063 / 0 / 0 |
| 80 MHz | −3.626 ns | +2.415 ns | +5.041 ns | +0.152 ns | 1,239 / 0 / 0 |
| 100 MHz | −6.126 ns | −0.085 ns | +3.392 ns | +0.152 ns | 1,571 / 1 / 0 |

At 80 MHz all 1,239 failing endpoints are at the slow corner (1.08 V,
125 °C). Each endpoint's worst path starts in a program SRAM. **1,186 of
those paths start at instruction bits 1 through 5**, which the engines use
to [decode control operations](../rtl/protocol_engine_shim.v#L80-L107).
The [longest path](../verification/records/librelane-corner-timing/artifacts/20261230-182110-be9d350/slow-corner-worst-path.rpt)
ends at a boot-ROM register. Only 16 misses end there. All four engines
also have failing paths outside the boot ROM.

## What would 100 MHz take?

The [core clock specification, row 4](../spec/target-spec.md#rows) lists
**100 MHz (10 ns) as a stretch goal**. At that speed the four-cycle SPI
schedule would allow 25 MHz and each 10BASE-T half-bit would span five
cycles. The typical corner misses by 85 ps at one boot-ROM register.
The slow corner needs 6.126 ns of improvement on its worst path, another
2.5 ns beyond the 80 MHz goal.

Consider engine 1 reading an instruction and driving its own SRAM write
enable. At the slow corner, `A_DOUT[4]` arrives 7.613 ns after the SRAM
clock edge. The path back to `A_WEN` takes another 7.310 ns across 16 logic
cells (4.172 ns), 11 buffers (3.033 ns) and their connections (0.105 ns).

| Clock | Time available after SRAM read | Time used | Setup slack |
|---|---:|---:|---:|
| 80 MHz | 4.335 ns | 7.310 ns | −2.975 ns |
| 100 MHz | 1.835 ns | 7.310 ns | −5.475 ns |

These budgets include clock arrival times, uncertainty and SRAM setup.
Even the logic cells alone exceed the 100 MHz budget. The buffers drive
real loads, so removing them would change the other delays. The first
question is how few decisions need to wait for the SRAM output.

## Experiments in priority order

| Technique | What to try on S.7 | What to check |
|---|---|---|
| 1. Parallel decode | Derive [memory strobes](../rtl/protocol_core.v#L467-L480) and the [next fetch address](../rtl/protocol_core.v#L574-L616) from the selected raw instruction while the shim handles extension reads. | Compare write enable, memory enable and address arrival times. Verify that stalled instructions cannot write twice. |
| 2. Logic duplication | Give memory, execution and extension controls local copies of the decode logic. | Check that synthesis kept the copies. Measure fanout, area and added load on the instruction bits. |
| 3. Precomputation | Extend the existing `pc + 1` calculation by preparing the hold, branch and data-access selections early. Give the boot ROM its own address logic. | Check both branch outcomes, `WAIT`, `RUN` and the ROM handoff. |
| 4. Placement | Group each engine's fetch and write controls near its SRAM pins. | Compare extracted loads, wire lengths and routing congestion with all six SRAMs in the 8×4 allocation. |
| 5. Gate sizing | Try stronger drivers on the remaining slow transitions and split heavily loaded nets. | Check upstream load, area, hold slack and the [SRAM pin limits](../rtl/protocol_program_memory.v#L332-L357). |
| 6. Useful clock skew | Compare any clock-tree change with [S.6's early SRAM clock](../src/pnr.sdc#L1-L7). | An earlier memory clock can help SRAM-to-register paths. It gives no extra time from an SRAM back to itself. Check fast-corner hold. |
| 7. Pipelining | If the feedback path still dominates, test whether an earlier fetch can hide an internal stage. | Preserve every visible cycle, including taken branches and program writes. An extra cycle per SPI bit would cut the 80 MHz burst rate from 20 to 16 MHz. |

Route the first two changes separately, then together. Compare each with
an unchanged design built under the same constraints. At 75 and 80 MHz,
record worst setup and hold slack, total negative slack, failing endpoints
and area. Check pin traces cycle by cycle against S.6, including CRC stalls
and simultaneous output changes. Repeat at 100 MHz on the best variant.
For either target, [verify timing at all three corners and run the
delay-annotated protocol tests](ROADMAP.md#s7-targets-80-mhz) at that speed.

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
sed 's/-period 16.6667 /-period 10.0 /; s/_delay 3.3333 /_delay 2.0 /' "$work/60.sdc" > "$work/100.sdc"
sed -n '1,/^report_tns -min/p' "$sta/sta.tcl" > "$work/paths.tcl"
cat >> "$work/paths.tcl" <<'TCL'
report_checks -path_delay max -slack_max 0 -group_path_count 20000 -endpoint_path_count 1 -format summary -digits 6
set mhz [file rootname $::env(SDC)]
if {$c eq "slow_1p08V_125C" && $mhz in {80 100}} {
    report_checks -to [get_pins u_eng1_pm.u_sram/A_WEN] -path_delay max -digits 6 \
        -format full -fields {fanout capacitance slew net input_pin} > wen-$mhz.txt
}
exit
TCL
docker run --rm --network none -v "$work:/work" -w /work ghcr.io/librelane/librelane:3.1.0rc1 sh -ec '
  for c in slow_1p08V_125C typ_1p20V_25C fast_1p32V_m40C; do
    for f in 60 75 80 100; do
      CORNER=$c SDC=$f.sdc sta -no_init -exit paths.tcl > "$c-$f.rpt"
    done
  done'
grep '^worst slack' "$work"/*.rpt
awk 'FNR == 1 {n[FILENAME]=0} NF == 5 && $NF < 0 {n[FILENAME]++}
     END {for (r in n) print r, n[r]}' "$work"/*.rpt
awk '$1 ~ /A_DOUT\[[1-5]\]$/ && $NF < 0 {n++}
     END {print "80 MHz paths from bits 1–5", n}' "$work"/slow_*-80.rpt
grep -E 'A_DOUT|A_WEN|slack' "$work"/wen-*.txt
```

In each `wen-*.txt` report, subtract the `Time` at `A_DOUT[4]` from the
arrival and required times at `A_WEN` to get the time used and available.
Between those pins, sum the `Delay` column at buffer outputs
(`sg13cmos5l_buf_*`), other cell outputs and input pins separately.
Input-pin delays account for the connections.
