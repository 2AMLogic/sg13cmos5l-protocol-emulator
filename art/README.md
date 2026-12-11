# `art/` — Precheck-Clean IHP SG13CMOS5L Silicon Artwork

Passive, decorative hard macro (`tt_2am_owl_emblem`) combining the **Two AM Logic Owl** mark (adapted from `2AMLogic/gf180-chip-art`) with a synchronized four-channel digital protocol waveform emblem (`UART` / `SPI` / `I2C` / `USB-LS NRZI`) and `"2AM LOGIC"` / `"SG13CMOS5L"` pixel typography for the IHP SG13CMOS5L (`M1`–`M4`–`TopMetal1`) open PDK.

![KLayout render of tt_2am_owl_emblem](tt_2am_owl_emblem_preview.png)

## Physical & Precheck Summary

| Property | Value |
|---|---|
| Macro / cell name | `tt_2am_owl_emblem` |
| Footprint (`SIZE`) | `288.000 x 264.600 um` (`76,204.80 um^2`) |
| `CoreSite` grid alignment (`0.48 x 3.78 um`) | Exact `600 x 70` standard-cell sites |
| Manufacturing grid | `5 nm` (`0.005 um`); all vertices snapped to `0.100 um` (`100` DBU) |
| GDS layers used | `Metal2.drawing` (`10/0`), `Metal2.nofill` (`10/23`), `Metal3.drawing` (`30/0`), `Metal3.nofill` (`30/23`), `prBoundary.boundary` (`189/4`) |
| Tiny Tapeout `ihp-sg13cmos5l` precheck allowlist | 100% on `flow/tt-cmos5l-reference.json` (`valid_layers_ihp_sg13cmos5l`); zero `TopMetal1.*`, `Via4`, `Metal5`, or `TopMetal2` shapes |
| LEF obstructions (`OBS`) | `Metal2` and `Metal3` ONLY — `Metal1` standard-cell rails and `Metal4` vertical `VPWR`/`VGND` PDN straps pass 100% unobstructed |
| Electrical ports / devices | None (`CLASS BLOCK`, portless `(* blackbox *) module tt_2am_owl_emblem ();` for LVS / synthesis / Verilator lint) |
| Feature geometry bounds | Width `>= 1.00 um`, Euclidean spacing `>= 1.00 um`, max continuous metal width `< 10.00 um` (`<= 4.00 um` micro-slotted bars), perimeter inset `>= 2.40 um` |
| `Metal2.drawing` (`10/0`) density | `40.23%` (`30,660.56 um^2`, 4-quadrant window range `35.85%..45.40%`) |
| `Metal3.drawing` (`30/0`) density | `38.72%` (`29,510.12 um^2`, 4-quadrant window range `36.67%..40.36%`) |
| Foundry DRC (`klt drc` + KLayout `ihp-sg13cmos5l.drc` + `sg13cmos5l_maximal.drc` + `Metal2`/`Metal3` `density.drc`) | **0 violations** |

## Files

- `owl/NOTICE` — Two AM Logic Inc. copyright and trademark reservation covering the owl mark (`owl/owl_mark.json`) and generated layouts derived from it (**not** Apache-2.0).
- `owl/owl_mark.json` — Deterministic multi-channel scanline geometry extracted from `2AMLogic/gf180-chip-art`'s `art/owl/source/owl.png`.
- `gen_cmos5l_artwork.py` — Deterministic generator producing byte-reproducible `tt_2am_owl_emblem.{gds,lef,v}` and `tt_2am_owl_emblem_preview.png` (Apache-2.0).
- `tt_2am_owl_emblem.gds` — Committed GDSII hard macro (`gds2_write_timestamps = False`).
- `tt_2am_owl_emblem.lef` — `CoreSite`-aligned LEF macro abstract (`OBS` on `Metal2` and `Metal3` only).
- `tt_2am_owl_emblem.v` — Portless Verilog blackbox stub for LibreLane `MACROS[...].vh` and Yosys/Verilator.
- `tt_2am_owl_emblem_preview.png` — KLayout `LayoutView` preview rendered with `sg13cmos5l.lyp`.

## Rebuild & Verification

```sh
# Rebuild GDS, LEF, Verilog blackbox, and KLayout PNG preview
PDK_ROOT=/path/to/pdk-root python3 art/gen_cmos5l_artwork.py

# Run precheck layer-allowlist, CoreSite, density, reproducibility, and foundry DRC verification
PDK_ROOT=/path/to/pdk-root python3 scripts/test_cmos5l_artwork.py --require-pdk
```

## License

`gen_cmos5l_artwork.py` is licensed under the Apache License 2.0 (see root `LICENSE`).
The Two AM Logic owl mark (`owl/owl_mark.json`) and the generated owl emblem files (`tt_2am_owl_emblem.gds`, `tt_2am_owl_emblem.lef`, `tt_2am_owl_emblem_preview.png`) are trademarks and copyrighted works of Two AM Logic Inc. — see [`owl/NOTICE`](owl/NOTICE).
