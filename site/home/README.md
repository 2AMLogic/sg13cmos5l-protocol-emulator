# Contest home page

From the repository root, build the same static page as the Pages workflow.

```sh
python3 site/home/build.py --check
python3 site/home/build.py --out site/home/preview
node --test site/tests/*.test.mjs
python3 -m http.server 8080 --bind 127.0.0.1 --directory site/home/preview
```

Open [the die art](http://127.0.0.1:8080/#die-art). The HTML and its controls also work from disk. The separate three.js demo uses ES modules and needs the server. The Tiny Tapeout workflow adds the downloadable routed design to the final deployment.

## The protocol library

Open [the library](http://127.0.0.1:8080/protocols.html) or link directly to a program such as [SpaceWire](http://127.0.0.1:8080/protocols.html#spacewire). The search, assembly, scope and downloads work from disk. The site build assembles the contest examples, compares them with the checked-in images and checks the [additional pin records](../../firmware/examples/protocols/README.md). The library keeps the evidence for the two chip revisions separate.

The source template is `protocols.html`. Open the copy under `preview/` after building. Use `python3 firmware/examples/protocols/lab.py audit` for a fresh comparison with the instruction model and the generated Markdown index.

## Hardware demos

[Replay both S.6 recorders](http://127.0.0.1:8080/recorder.html) to see the
output enables and the timestamp bytes returned from memory. The page builder
runs [the offline grader](../../fpga/icepi_zero/check_s6_record.py) before
embedding the 40 normal captures and both deliberately wrong programs’ traces.
The browser compares the intervals again from those samples. The replay works
offline and needs no connection to the boards.

The [FPGA scope](http://127.0.0.1:8080/demo/captures.html) lets visitors switch between boards and inspect raw output changes. The [recognition timeline](http://127.0.0.1:8080/demo/recognition.html) shows the first edges, the reported decision and the readout of the shared buffer. The [60 MHz section](http://127.0.0.1:8080/demo/recognition.html#clock) covers a separate single-engine ROM build. Both built pages can be opened from disk. The build verifies the [board recordings](../../fpga/icepi_zero/examples/README.md) before embedding them.

## What visitors see

The reference die image links to two views of a 288 × 264.6 µm artwork cell. The owl uses vertical gratings on Metal3 and the wordmark uses horizontal gratings on Metal2. The magnifier displays the GDS rectangles. The comparison dialog also offers a fixed, earlier waveform study from the original local viewer at 13.5°. Those traces are decorative.

The model uses a camera looking down, a numerical aperture of 0.016 and one exposure for both directions across 31 tilts from 12° to 15°. It averages over nearby tracks to illustrate the color response. Bright field uses overhead illumination. The colors, brightness and fine detail await measurements on fabricated silicon. The optional Metal4 overlay comes from the reference route identified in `routing.json` and can change with routing.

The home page compares the SHA-256 digest of `art/tt_2am_owl_emblem.gds` with `die-art/layout.sha256`. It describes a different cell as a proposed version. The comparison says nothing about full-chip signoff. The die photo and recorded results retain their original provenance.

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

Use `--art path/to/art` if the color layout lives on a separate branch. The renderer checks the two generated layers against the supplied GDS before computing visible areas. It refreshes the tilt frames, bright-field views, lens geometry, strap overlay and layout digest. Images are rendered aside and copied in only when the whole set is done. If that copy is interrupted, the digest is missing and the site build fails until the refresh is rerun. The archived `trace-study.png` is separate. The 2AM Logic owl is a trademark of Two AM Logic, Inc. See [the artwork notice](../../art/owl/NOTICE).

## From pulses to symbols

The [signal lab](http://127.0.0.1:8080/demo/identify.html) uses
[raw replies from two boards](../../fpga/icepi_zero/examples/autoscan/README.md).
The builder checks each recording and evaluates the scanner at eight points
on every trace. The four-engine rhythm comes from measured pins. The
interactive parity example runs in the browser on freshly generated bits.

The [percussion study](http://127.0.0.1:8080/black-page.html) uses the
aggregate word counts and trigger totals in `percussion.json`. One isolated
Icepi ran 30 separate programs. Its private reference is the purchased
Jeff Tincher arrangement of *The Black Page #1*. The public build checks the
summary and ships the timing experiment and player without the music.
The player can open the owner's timing and WAV files locally. It compares
their SHA-256 digests with the summary before playback.

To recheck a demonstration folder containing the original bridge replies,
program images, timing CSV and render, use
`python3 site/home/performance.py --verify "$STUDY"`. Keep the folder outside
the repository. For a local presentation, build into a fresh `"$STUDY/entry"`
with `python3 site/home/build.py --out "$STUDY/entry"`, then run
`python3 site/home/performance.py --preview "$STUDY"`. Open the local
`entry/black-page.html` from disk. That copy includes the measured triggers
and reads the adjacent local audio. Use the normal build for publication.
