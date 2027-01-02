# `site/` — the demo scene (issue #897, epic #889)

Two protocol emulator chips face each other on the wires of #887. Board A changes protocol; the
wires change rhythm; board B hesitates, rejects, listens, names the new protocol, loads its program
into Engine 2 and talks again. Everything on screen is read from a run log. The scene is a
self-contained directory of static files: this issue adds no workflow and no hosting (#898 embeds and
publishes it).

## Serve it

ES modules do not load from `file://`, so use any static server from the repository root:

```sh
python3 -m http.server 8080 --directory site
# open http://127.0.0.1:8080/            (plays from the start)
# open http://127.0.0.1:8080/#t=760000   (paused at 760 µs; used for the screenshots)
# open http://127.0.0.1:8080/?log=sample/other-log.json
```

`?log=` must name a file on the page's own origin; any other address is refused.

Nothing is fetched from another host: three.js r185 is vendored under `vendor/three/` with its
licence, and every other path is relative (`site/tests/assets.test.mjs` checks this, and
`site/tests/check_network_local.py` records the browser's own net log against a local server).

## Live bench

Use [the two-board instructions](../fpga/icepi_zero/README.md#live-bench) to rehearse or run
the same scene offline. The local server prints a `?live=<token>` URL. Opening it starts acquisition.
The bench panel shows what A sends, B's state, the counters read from A and the estimated
delay to the display. A broken stream stops the run and leaves the last observations on screen.
No recording loads in the background.

The server writes a v1 JSON Lines file. Replay it locally at `?log=run.jsonl`, or put the
file under `site/recorded/` and open `?log=recorded/<filename>` on the static site.
The replay retains the source, sampling notice and any disconnect. During playback it
jumps over gaps longer than 100 ms between logged events, preserving the timestamps
and the full scrub range. The live USB counters and the delay to that browser are
specific to the bench session.

## Files

| Path | Role |
|---|---|
| `index.html`, `css/style.css` | page, panel, controls; the four-state chip and its icons |
| `js/runlog.js` | **the only module that knows the log format**: parse, validate, label |
| `js/timeline.js` | pure derivation: episodes, board B's state over time, the three times, scores, lane levels |
| `js/playback.js` | pure transport: play, pause, seek, speed, end of log |
| `js/scene.js` | the three.js scene and the guided camera |
| `js/main.js` | wires the above to the page |
| `js/sim.js`, `js/sim-worker.js`, `js/sim-stimulus.js`, `js/sim-observe.js` | the "Run the real design" card: the panel, its worker, the pure stimulus and decoding (`wasm/`), and what a run showed (facts and run-log events) |
| `js/asm.js` | the in-page assembler for a visitor's own program, a port of `firmware/tools/asm.py` |
| `recorded/follow-sim.jsonl` | the run the demo plays by default: a recorded two-board simulation |
| `img/scene.png` | still picture of that run, shown when WebGL is not available |
| `sample/handmade-log.json` | a hand-made sample for tests and `?log=`, made by `sample/make_handmade_log.py` |
| `tests/*.test.mjs` | `node --test` tests of the non-rendering logic and of the local-only assets |
| `tests/check_network_local.py` | records the page's network requests in headless Chrome |
| `tests/screenshots/` | greyscale captures of the four states, from the run in the PR |

## Run log (`2am-protocol-run-log` v1 and local fixture)

`js/runlog.js` reads the unified JSON Lines run-log format defined in
[`docs/run-log-format.md`](../docs/run-log-format.md) (`format: "2am-protocol-run-log"`,
`schema_version: 1`, such as [`docs/data/run_log_sample.jsonl`](../docs/data/run_log_sample.jsonl)),
as well as the local hand-made fixture `sample/handmade-log.json` (`format: "protocol-emulator-run-log"`,
`version: 1`). Unknown future record kinds are ignored with a warning, out-of-order timestamps and
blank JSONL lines fail closed, `dropped_edge_span` records preserve resting wire levels across
trimmed spans without starting any window clock, and `window_summary`/`run_summary` records are not
trusted — every frozen time is derived from the raw events and matches `scripts/check_run_log.py`.

By default the page plays `recorded/follow-sim.jsonl`, a **simulation** of two boards running the
follow demo's firmware, byte for byte the run saved in
[`verification/records/fpga-follow-demo/`](../verification/records/fpga-follow-demo/records/) (the badge
links to the record). `home/build.py --check` fails if the two differ.

The hand-made sample is `source: "synthetic"`, labelled *Hand-made sample, not a run*: no simulator and
no board produced it. Its bit times are real (UART 115200 bit/s, CAN 500 kbit/s, I²C 400 kHz) and the
story is scripted. It has no classifier scores, because there are none to show.

## What the scene shows, and what it never invents

- **Board B's state** follows the events. In the opening conversation B is `talking` until the first edge of the new
  protocol on an A→B lane after A's switch; `rejecting` from that first edge until B's `rejected`;
  `listening` until B's `accepted`; `loading` from `accepted` (or `load_start`) until B's `load_end`;
  then `talking` again. An acceptance with no B load event before the next switch or verdict goes
  straight to `talking`. In the browser simulation B starts in reset. A's first transmit edge
  starts the clock while B continues loading its supervisor. B listens once its classifier runs. A load
  with no `load_end` in the log shows no percentage. A
  rejection with no switch in front of it (a false rejection) moves B to `listening` the same way.
- **The three times** start at the first edge of the new protocol, never at A's marker. Rejection ends
  at `rejected`, acceptance at the first `accepted` with the *correct* name, conversation at A's first
  `round_trip` with `ok: true`. While the playhead is inside an interval the value counts up from the
  first edge. At a live progress update it keeps counting. The end event freezes the value at the
  logged difference. A switch or the end of the run closes the interval and marks any unfinished
  measurement as *not reached*. The initial conversation has no switch, so no times.
- **Wrong names** (`accepted` with another name) are counted and listed, and do not end acceptance.
- **Evidence while listening** is the latest logged `score` per protocol within the current switch.
  A log without `score` events shows the sentence *This log has no classifier scores* and no bars.
- **Wires** carry the last 40 µs of each lane as logged, newest at the sending end. Boxes are the
  `byte` events. The source label from the header is always in the badge.
- **Loading** fills the engine named by the board's `load_start`/`load_end` events. The browser
  simulation loads board A's sender into E0 and highlights that engine when it starts running. Without a
  load event for board A, as in the recorded run, none of its engines is highlighted.

Controls: play/pause (Space), scrub, speed ×0.25 to ×256 around 1 s = 20 µs (it starts at the slowest
speed from ×1 up that plays the whole log within a minute), next switch (N, with a
20 µs lead), protocol pair (switches between that ordered pair only; pairs with no recording are not
offered), guided camera (G) — drag to orbit, scroll or pinch to zoom. With `prefers-reduced-motion`
the camera snaps instead of easing. Without WebGL the page says so, shows a still picture and keeps
the text playback.

## Tests

```sh
node --test site/tests/runlog.test.mjs site/tests/timeline.test.mjs site/tests/playback.test.mjs site/tests/assets.test.mjs site/tests/scene.test.mjs site/tests/wasm.test.mjs
python3 site/tests/check_network_local.py --chrome /path/to/chrome   # local: needs Chrome
python3 site/tests/check_run_source.py  # local: Python Playwright and its Chromium browser
```

The node tests cover the state of board B over time, the three times (counting, frozen, missed),
scrub to any point and backwards (same view as playing there), jump to the next switch with and
without a pair, scores only as logged, and that every path in `index.html`, `js/` and `css/` is a
relative path to a file under `site/`, with the vendored three.js pinned by `SHA256SUMS`.

## Run the real design (`wasm/`, `js/sim*.js`, issue #899)

A second card on the page, **Run the real design**, runs the design itself: `src/` and `rtl/`
unmodified, compiled by Verilator and a pinned Emscripten to WebAssembly (`wasm/chip.js`,
`wasm/chip.wasm`), stepped in a worker (`js/sim-worker.js`). The visitor chooses what board A
sends (a committed sender image, shifted in over its serial pins) and watches board B boot from the
`flash_layout_watch.json` flash, listen and name the protocol, or not. It is labelled
**simulation**; the speed it ran at (clocks against wall time) is measured by the worker and shown.
While a run is going, and after it, the scene and its timeline show that run in place of the loaded
log, and the badge names the active source. The traces show each board's transmit level. Both CAN
receivers see the shared bus. Board B's secondary-engine loads run from the first observed SRAM
write through the supervisor enabling that engine after its CRC check.

Nothing of it is fetched until the visitor presses the button: `js/sim.js` creates the worker in the
click handler, and only the worker loads the build (`site/tests/wasm.test.mjs` holds that nothing
else on the page names it). Everything is served from `demo/` with its licences (`wasm/LICENSE.*`).

The build is checked against the normal simulation cycle by cycle (`wasm/check_cycle.py`, in CI):
Icarus Verilog and the WebAssembly over the same stimulus, every top-level pin of both boards,
every cycle. What the two runs show is in [`wasm/README.md`](wasm/README.md); in short, board B
names board A's CAN sender traffic and the two then talk, and does **not** name the UART sender's
(the framing check needs four back-to-back frames), which the page says before you run it.

```sh
site/wasm/build.sh                                   # rebuild chip.js + chip.wasm (pinned emsdk)
python3 site/wasm/check_cycle.py                     # Icarus vs WebAssembly, every cycle (~2 min)
python3 site/wasm/make_stimulus.py --images site/wasm/images   # after a firmware change
```

## Home page (`home/`)

`home/build.py` builds the project's public home page,
<https://2amlogic.github.io/sg13cmos5l-protocol-emulator/>, from `home/template.html` and the
committed test records. The scene above is served at `demo/`. The `viewer` job of
`.github/workflows/gds.yaml` publishes it on every push to `main`, together with the Tiny Tapeout
viewer's own files.

```sh
python3 site/home/build.py --out /tmp/home && python3 -m http.server 8080 --directory /tmp/home
```

The figures come from board pair 2. Pair 1's link damaged about 18 times as many frames in the same
test, so it is left out; the page says so and links to its results.
