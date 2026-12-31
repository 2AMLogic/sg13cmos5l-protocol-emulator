# Two images in the metal

The passive `tt_2am_owl_emblem` macro fits a 288 × 264.6 µm rectangle on IHP SG13CMOS5L. Its vertical Metal3 gratings draw the Two AM Logic owl. Horizontal Metal2 gratings below them spell **2AM LOGIC** in two rows. There are no devices, terminals or vias.

The optical model predicts a different image when the light moves a quarter turn around the chip. With the camera overhead and illumination 13.5° from vertical along +X, the first diffraction order of a 2.1 µm grating peaks near 490 nm. The 2.5 µm and 2.8 µm pitches give gold and red. Along +Y the model selects the wordmark. Double-pitch gratings soften the outline of the owl. Half-duty background lines suppress the second order. Actual color and legibility depend on the optics, the dielectric stack and the power straps overhead. They have yet to be measured on silicon.

![KLayout drawing of the crossed metal gratings](tt_2am_owl_emblem_preview.png)

The preview uses the process layer colors. It shows the physical geometry.

## Reproduce the layout

The generator uses Python and KLayout. It reads the committed `owl/owl_mark.json`, with each colored stroke expressed as a track number and two endpoints in 100 nm units. The wordmark uses the block letter outlines in the generator. It computes both fill patterns from the occupied tracks. No other checkout or source image is needed.

```sh
python3 art/gen_cmos5l_artwork.py --no-preview --outdir "$(mktemp -d)"
PDK_ROOT=/path/to/pdk-root python3 art/gen_cmos5l_artwork.py
PDK_ROOT=/path/to/pdk-root python3 scripts/test_cmos5l_artwork.py --require-pdk
```

The first command writes the GDS, LEF and Verilog stub to a scratch directory. The second also renders the preview with the PDK layer properties. The third runs the allowlist and geometry checks, byte-for-byte rebuild, curated and native KLayout checks, main and maximal decks and Metal2/Metal3 density and slit checks. The standalone macro checks do not cover full-chip integration.

| Layer | Drawing | Fill marker | Rectangles | Area | Density | Quadrant range |
|---|---|---|---:|---:|---:|---:|
| Metal2 | 10/0 | 10/23 | 857 | 35,094.06 µm² | 46.05% | 45.28–46.82% |
| Metal3 | 30/0 | 30/23 | 910 | 32,699.85 µm² | 42.91% | 42.57–43.33% |

The boundary on 189/4 spans 600 × 70 CoreSites. All vertices use a 100 nm grid. Width and spacing are at least 1 µm. Metal stays at least 2.3 µm inside the boundary. The LEF blocks only Metal2 and Metal3, leaving Metal1 and Metal4 clear for power routing.

## Source and rights

The track data derives from the Two AM Logic owl in [chip-art](https://github.com/2AMLogic/chip-art/tree/eedfc67619ed40338897bf78bf2c92883cad0cb3/art/owl). The source image digest is in `owl_mark.json`. The generator and the listed artwork files are under Apache-2.0. The owl is a trademark of Two AM Logic, Inc. See [the notice](owl/NOTICE) and [the license](../LICENSE).
