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

## Files

| Path | Role |
|---|---|
| `index.html`, `css/style.css` | page, panel, controls; the four-state chip and its icons |
| `js/runlog.js` | **the only module that knows the log format**: parse, validate, label |
| `js/timeline.js` | pure derivation: episodes, board B's state over time, the three times, scores, lane levels |
| `js/playback.js` | pure transport: play, pause, seek, speed, end of log |
| `js/scene.js` | the three.js scene and the guided camera |
| `js/main.js` | wires the above to the page |
| `sample/handmade-log.json` | the hand-made sample, made by `sample/make_handmade_log.py` |
| `tests/*.test.mjs` | `node --test` tests of the non-rendering logic and of the local-only assets |
| `tests/check_network_local.py` | records the page's network requests in headless Chrome |
| `tests/screenshots/` | greyscale captures of the four states, from the run in the PR |

## Run log (provisional: #896 owns the format)

A log is one JSON document, or JSON Lines whose first record is the header. The header carries
`format` (`protocol-emulator-run-log`), `version` (`1`; any other value is refused), `source`
(`simulation`, `fpga` or `synthetic`), an optional `label` and `note`, `seed`, `commit`, `date`,
`time_unit` (always `ns`, one integer time base from origin 0) and `lanes`. Events are objects in
time order; an event out of order is refused. Each event has `t` and `kind`, and `by` says what
observed it: `wire`, `b_status`, `a_log` or `sim`.

| `kind` | Fields | Meaning |
|---|---|---|
| `edge` | `dir` (`a_to_b`/`b_to_a`), `lane`, `level` (0/1) | a wire edge, idle is 1 |
| `switch` | `from`, `to` | board A's truth: it changed protocol at `t` |
| `rejected` | `protocol` | B signals that `protocol` is wrong |
| `accepted` | `protocol` | B signals the name `protocol` |
| `load_start`, `load_end` | `board`, `engine`, `program` | an engine load, with both ends |
| `byte` | `dir`, `value` | a byte A sent (`a_to_b`) or received (`b_to_a`) |
| `round_trip` | `sent`, `reply` (or null), `ok` | A's verdict on a reply |
| `score` | `protocol`, `score` (0..1) | optional classifier score |

Unknown kinds are ignored with a warning. Field names follow #896's list and will move when that
format lands; only `js/runlog.js` needs to change.

The hand-made sample is `source: "synthetic"`, labelled *Hand-made sample, not a run*: no simulator and
no board produced it. Its bit times are real (UART 115200 bit/s, CAN 500 kbit/s, I²C 400 kHz) and the
story is scripted. It has no classifier scores, because there are none to show.

## What the scene shows, and what it never invents

- **Board B's state** is a step function over the events. `talking` until the first edge of the new
  protocol on an A→B lane after A's switch; `rejecting` from that first edge until B's `rejected`;
  `listening` until B's `accepted`; `loading` from `accepted` (or `load_start`) until B's `load_end`;
  then `talking` again. An acceptance with no B load event before the next switch or verdict goes
  straight to `talking`, and the first edge of a new switch leaves any state for `rejecting`. A load
  with no `load_end` in the log shows no percentage. A
  rejection with no switch in front of it (a false rejection) moves B to `listening` the same way.
- **The three times** start at the first edge of the new protocol, never at A's marker. Rejection ends
  at `rejected`, acceptance at the first `accepted` with the *correct* name, conversation at A's first
  `round_trip` with `ok: true`. While the playhead is inside an interval the value counts up from the
  first edge; after the end event it freezes at the logged difference. A time the log does not reach is
  shown as *not reached*, never as zero. The initial conversation has no switch, so no times.
- **Wrong names** (`accepted` with another name) are counted and listed, and do not end acceptance.
- **Evidence while listening** is the latest logged `score` per protocol within the current switch.
  A log without `score` events shows the sentence *This log has no classifier scores* and no bars.
- **Wires** carry the last 40 µs of each lane as logged, newest at the sending end. Boxes are the
  `byte` events. The source label from the header is always in the badge.
- **Loading** fills Engine 2's 256-word memory in step with the board's own `load_start`/`load_end`.

Controls: play/pause (Space), scrub, speed ×0.25 to ×16 around 1 s = 20 µs, next switch (N, with a
20 µs lead), protocol pair (switches between that ordered pair only; pairs with no recording are not
offered), guided camera (G) — drag to orbit, scroll or pinch to zoom. With `prefers-reduced-motion`
the camera snaps instead of easing. Without WebGL the page says so and keeps the text playback.

## Tests

```sh
node --test site/tests/runlog.test.mjs site/tests/timeline.test.mjs site/tests/playback.test.mjs site/tests/assets.test.mjs
python3 site/tests/check_network_local.py --chrome /path/to/chrome   # local: needs Chrome
```

The node tests cover the state of board B over time, the three times (counting, frozen, missed),
scrub to any point and backwards (same view as playing there), jump to the next switch with and
without a pair, scores only as logged, and that every path in `index.html`, `js/` and `css/` is a
relative path to a file under `site/`, with the vendored three.js pinned by `SHA256SUMS`.
