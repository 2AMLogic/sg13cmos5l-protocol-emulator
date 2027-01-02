# Contest home page

From the repository root, build the same static page as the Pages workflow.

```sh
python3 site/home/build.py --check
python3 site/home/build.py --out site/home/preview
node --test site/tests/*.test.mjs
python3 -B -m unittest discover -s site/tests -p 'test_*.py'
python3 -m http.server 8080 --bind 127.0.0.1 --directory site/home/preview
```

Open [the die art](http://127.0.0.1:8080/#die-art). The HTML and its controls also work from disk. The separate three.js demo uses ES modules and needs the server. The Tiny Tapeout workflow adds the downloadable routed design to the final deployment.

## Contest domain

[2ampe4.2amlogic.com](https://2ampe4.2amlogic.com/) serves a static copy of the contest site.
The [browser simulator](https://2ampe4.2amlogic.com/demo/#sim-card) runs the two-board RTL in
WebAssembly. The CAN sender gets five replies. The spaced UART frames leave the receiver
unidentified. The [cycle check](../wasm/README.md) explains both results.

GitHub Pages publishes from `main` after the layout job finishes, so it follows main's firmware
and evidence. Cloudflare uses a separate deployment that stays reproducible against the S.6
release. The stager builds it from two pinned commits recorded in
[`cloudflare/contest.json`](cloudflare/contest.json). The **source** is the tagged design: it
supplies the firmware, simulator, evidence, die images and the files that repository links
point at. The **presentation** is one reviewed later commit whose `site/home` and
`site/recognition.html` render that design. Main's own presentation expects main's evidence,
such as the 370.4 kHz I²C program of #1132 and the recorded follow-demo run, so it does not
build against the tag (#1167). Never stage from the checkout's `HEAD`. The stager exports both
commits with `git archive` and builds in a temporary directory (about 2 GB and half a minute),
so it reads nothing else from the checkout, which must be a full clone that holds both commits.
The [release workflow](https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/actions/runs/52986189525)
passed at 1464d0db7. The viewer uses the earlier layout archive from the timing run below.

```sh
scratch=$(mktemp -d)
gh run download 52719069817 -n tt_submission --dir "$scratch/layout"
python3 site/home/cloudflare/stage.py --check
python3 site/home/cloudflare/stage.py --layout "$scratch/layout/tt_submission" --out "$scratch/web"
wrangler dev --local --config "$scratch/web/wrangler.toml" --port 8787
python3 site/home/cloudflare/verify.py "$scratch/web" --base http://127.0.0.1:8787/
```

`--check` is the dry run: the pinned build and every staging check but the layout, written to a
temporary directory. The full run adds the viewer model and the download and ends with both
revisions. The preview serves the staged directory on 127.0.0.1:8787 with the deployment's
headers and redirects; run the verifier in another terminal. `site/tests/test_contest_stage.py`
repeats the dry run in `npm run lint` and fails when the tag moves or the pinned presentation no
longer builds against it. Use `npx wrangler@4` when Wrangler is not installed.

Staging checks the layout digest and workflow identity, pins source links, and
checks the browser firmware and WebAssembly digests. It uses a fresh build and
includes only public web assets. Keep private playback files outside that build.
For the hosted performance, pass `--recording "$approved_wav"` to `stage.py`.
Use the original bench recording outside the checkout. The stager compares its
SHA-256 digest with `percussion.json`, then uses FFmpeg to make a 192 kbit/s
MP3 for this deployment. This option publishes only the listening copy. It
leaves the WAV, timing CSV, sheet music and per-bar firmware outside the site.
Omit the option for the summary and local player. Cloudflare staging then
removes the Listen buttons because the hosted player has no recording.
GitHub Pages keeps its links to the hosted player.

Check the preview, publish the staged directory, then compare the live pages.
The verifier checks the MP3’s media type, ETag and any reported size with a HEAD request.

```sh
wrangler deploy --config "$scratch/web/wrangler.toml"
python3 site/home/cloudflare/verify.py "$scratch/web"
```

### Update the presentation

Move the presentation pin only to a commit whose `site/home` builds against the pinned source
and leaves the die images those of the tag. To review a candidate `N` from the repository root:

```sh
candidate=$(git rev-parse "$N")
python3 site/home/cloudflare/stage.py --check --presentation "$candidate"
python3 site/home/cloudflare/stage.py --layout "$scratch/layout/tt_submission" --presentation "$candidate" --out "$scratch/candidate"
wrangler dev --local --config "$scratch/candidate/wrangler.toml" --port 8787
python3 site/home/cloudflare/verify.py "$scratch/candidate" --base http://127.0.0.1:8787/
```

Open the home page and the protocol library in the preview and check that the figures, the
program rates and the evidence links describe the tagged design. For S.6 the I²C Fast-mode
example is the 400 kHz, 125-cycle program and the demo plays `sample/handmade-log.json`. A
candidate from `main` fails `--check` for as long as main's evidence is ahead of the tag, and a
presentation that changes `site/home/die-art` is refused. Then update `presentation` in
`cloudflare/contest.json` in the same pull request; `site/tests/test_contest_stage.py` confirms
the pair. `--source` reviews another design commit the same way. The pin's `source` stays where
the tag `source_tag` points, and `layout_run` with `layout_record` name the signoff run the
viewer and download must come from.

## The protocol library

Open [the library](http://127.0.0.1:8080/protocols.html) or link directly to a program such as [SpaceWire](http://127.0.0.1:8080/protocols.html#spacewire). The search, assembly, scope and downloads work from disk. The site build assembles the contest examples, compares them with the checked-in images and checks the [additional pin records](../../firmware/examples/protocols/README.md). The library keeps the evidence for the two chip revisions separate.

The source template is `protocols.html`. Open the copy under `preview/` after building. Use `python3 firmware/examples/protocols/lab.py audit` for a fresh comparison with the instruction model and the generated Markdown index.

## Hardware demos

The [clock comparison](http://127.0.0.1:8080/#checks) separates the full S.6
Icepi build at 50 MHz, the single-engine ROM at 60 MHz and the routed ASIC
simulation at 60 MHz. The [Ethernet packet](http://127.0.0.1:8080/#ethernet)
uses the [three simulation reports](../../verification/records/post-layout-sdf-regression/records/20261230-182242-be9d350.md).
The builder verifies each digest, decodes the frame using each output's edge times
and checks the payload against the saved receiver result. Choose a character and
timing corner to see both simulated output lines for that byte.

[Replay both S.6 recorders](http://127.0.0.1:8080/recorder.html) to see the
output enables and the timestamp bytes returned from memory. The page builder
runs [the offline grader](../../fpga/icepi_zero/check_s6_record.py) before
embedding the 40 normal captures and both deliberately wrong programs’ traces.
The browser compares the intervals again from those samples. The replay works
offline and needs no connection to the boards.

The [FPGA scope](http://127.0.0.1:8080/demo/captures.html) lets visitors switch between boards and inspect raw output changes. The [recognition timeline](http://127.0.0.1:8080/demo/recognition.html) shows the first edges, the reported decision and the readout of the shared buffer. The [60 MHz section](http://127.0.0.1:8080/demo/recognition.html#clock) covers a separate single-engine ROM build. Both built pages can be opened from disk. The build verifies the [board recordings](../../fpga/icepi_zero/examples/README.md) before embedding them.

## What visitors see

The die image shows S.6. The viewer opens on the compact S.6 crest (86.4 × 83.16 µm). Switch to S.5 to compare the original 288 × 264.6 µm cell. Both draw the owl in vertical Metal3 gratings and the wordmark in horizontal Metal2 gratings. The magnifier shows the GDS rectangles. The comparison dialog also offers the first four-trace sketch at 13.5°. Those traces are decorative.

S.6 opens in **Track detail**. This vector drawing shows one band per grating period, with the predicted color averaged over the exposed metal in that period. Each band follows the length of the actual track. Metal3 blocks part of the light from Metal2, so different strokes of a letter can have different brightness. The steps in the owl reflect the small number of tracks available. Use **Inspect metal** to see the actual line widths and gaps.

Choose **Optical simulation** to see how the original preview blends neighboring tracks. The model looks down at the artwork with a numerical aperture of 0.016. Both views share the same color model and exposure across both directions and all 31 tilts from 12° to 15°. Bright field uses overhead light. The colors and brightness await measurements on fabricated silicon. Only S.5 offers a Metal4 overlay, from the reference route in `routing.json`.

For both previews the builder checks `layout.sha256`. The S.6 digest must match `art/tt_2am_owl_emblem.gds` and the S.5 digest must match the cell from `222e0d44c`. The renderer saves the S.6 digest, band geometry and tilt palettes together in `track-art.json`. The site build checks that digest and expands the palettes into 62 SVGs, leaving the release images unchanged. These checks identify the artwork. Full-chip timing and physical checks have separate evidence.

## Refresh the optical data

The normal site build needs only the Python standard library. To recalculate the images, use the artwork generator from the color layout and an editable [chip-art checkout at eedfc67](https://github.com/2AMLogic/chip-art/tree/eedfc67619ed40338897bf78bf2c92883cad0cb3). Set `CHIP_ART_HOME` to that checkout.

```sh
scratch=$(mktemp -d)
uv venv --python 3.12 "$scratch/venv"
. "$scratch/venv/bin/activate"
uv pip install -e "$CHIP_ART_HOME" klayout==0.30.12 numpy==2.5.5 scipy==1.18.1 pillow==13.0.0 pyyaml==6.0.5
python site/home/render_art.py
python -m unittest discover -s site/tests -p 'test_render_art.py'
```

CI does not run the renderer tests, which skip without these packages.

For the S.5 preview, add `--reference --art path/to/S.5/art` with the artwork from `222e0d44c`. Each layout uses 960 pixels across, with a raster pitch of 90 nm on S.6 and 300 nm on S.5. The renderer checks the two generated layers against the supplied GDS before computing visible areas. It refreshes the tilt frames, bright-field views, lens geometry, layout digest and any available strap overlay. Images are rendered aside and copied in only when the whole set is done. If that copy is interrupted, the digest is missing and the site build fails until the refresh is rerun. The archived `trace-study.png` is separate. The 2AM Logic owl is a trademark of Two AM Logic, Inc. See [the artwork notice](../../art/owl/NOTICE).

## From pulses to symbols

The [signal lab](http://127.0.0.1:8080/demo/identify.html) uses
[raw replies from two boards](../../fpga/icepi_zero/examples/autoscan/README.md).
The builder checks each recording and evaluates the scanner at eight points
on every trace. The four-engine rhythm comes from measured pins. The
interactive parity example runs in the browser on freshly generated bits.

The [percussion study](http://127.0.0.1:8080/black-page.html) uses the
aggregate word counts and trigger totals in `percussion.json`. One isolated
Icepi ran 30 separate programs. Its private reference is the purchased
Jeff Tincher arrangement of *The Black Page #1*. The default build checks the
summary and ships the timing experiment and local player. The Cloudflare
deployment can also sync the approved recording with the 30 program bars.
The player can open the owner's timing and WAV files locally. It compares
their SHA-256 digests with the summary before playback.

The [assembly walkthrough](http://127.0.0.1:8080/black-page.html#assembly)
runs the project assembler and instruction model at build time. It includes
two isolated eight-clock triggers, the DShot600 motor-stop example and two
passes through the pulse train loop. The page shows the state after each
instruction and offers the complete source of each example. The single-hit
examples end in HALT. The bar programs continue to the next event. Local
verification checks their trigger instructions against the FPGA readback.
No arrangement, bar firmware or event schedule goes into the walkthrough.

To recheck a demonstration folder containing the original bridge replies,
program images, timing CSV and render, use
`python3 site/home/performance.py --verify "$STUDY"`. Keep the folder outside
the repository. For a local presentation, build into a fresh `"$STUDY/entry"`
with `python3 site/home/build.py --out "$STUDY/entry"`, then run
`python3 site/home/performance.py --preview "$STUDY"`. Open the local
`entry/black-page.html` from disk. That copy includes the measured triggers
and reads the adjacent local audio. Use the normal build for publication.
