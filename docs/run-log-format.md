# Unified Run-Log Format (`2am-protocol-run-log`, Schema Version 1)

Every simulated or bench protocol-hop run is saved in one line-oriented UTF-8
JSON Lines format (`.jsonl`) that the demo site replays, live bench mode streams
record-by-record, and [`scripts/check_run_log.py`](../scripts/check_run_log.py)
independently verifies from raw events.

- **Reader, writer, simulator exporters, and trimmer:** [`scripts/run_log.py`](../scripts/run_log.py)
- **Board A hopper capture exporter:** [`scripts/export_board_a_run_log.py`](../scripts/export_board_a_run_log.py)
- **Independent verifier and three-time recomputation checker:** [`scripts/check_run_log.py`](../scripts/check_run_log.py)
- **Committed UI development sample:** [`docs/data/run_log_sample.jsonl`](data/run_log_sample.jsonl)

---

## 1. File Container & Streaming Contract

1. **Encoding:** UTF-8 JSON Lines (`.jsonl`), one compact JSON object per
   `\n`-terminated line. Blank lines and multi-line objects are rejected so
   both offline readers and browser streaming (`ReadableStream` / `WebSocket`
   line splitting) parse each line independently with `JSON.parse`.
2. **Record order:** Line 1 is always the single `"header"` record. Every
   subsequent record carries an integer nanosecond timestamp `"t_ns" >= 0` in
   **non-decreasing chronological order** from the single run origin `0`
   (for `"dropped_edge_span"`, subsequent records must satisfy
   `next.t_ns >= span.end_t_ns >= span.t_ns`). Equal-timestamp records are
   ordered causally in file order.
3. **Versioning:** `"header.format"` is `"2am-protocol-run-log"` and
   `"header.schema_version"` is integer `1`. `check_run_log.py` rejects any
   version it does not know. Requiring `"board"` (`"a"` \| `"b"`) on
   `"engine_load"` remains within `schema_version: 1` (no version bump): no
   published `simulation` or `fpga_hardware` v1 logs existed prior to adding
   `"board"`, the committed synthetic sample was updated in place, and v1
   playback consumers already accept `schema_version: 1` with
   `"engine_load.board"`.

---

## 2. Run Header & Provenance Label (`type: "header"`)

Line 1 declares the run's provenance, reproducibility metadata, single time
base, and wire/pin lanes:

```json
{
  "type": "header",
  "format": "2am-protocol-run-log",
  "schema_version": 1,
  "source_kind": "simulation",
  "seed": 896001,
  "git_commit": "7a106c475",
  "date_utc": "2026-12-24T08:55:00Z",
  "time_unit": "ns",
  "origin_t_ns": 0,
  "clock_hz": 50000000,
  "lanes": [
    {"id": "a_to_b_0", "direction": "a_to_b", "idle_level": 1, "description": "Lane 0 A->B"},
    {"id": "b_to_a_0", "direction": "b_to_a", "idle_level": 1, "description": "Lane 0 B->A"},
    {"id": "sw_marker", "direction": "marker", "idle_level": 0, "description": "Board A switch pulse to logic analyser"},
    {"id": "b_status_0", "direction": "status", "idle_level": 0, "description": "Board B status output"}
  ]
}
```

### Required Header Fields

| Field | Type | Rule |
|---|---|---|
| `type` | `"header"` | Must appear on line 1 and nowhere else |
| `format` | `"2am-protocol-run-log"` | Format discriminator |
| `schema_version` | `1` | Strict integer (`bool` rejected); unknown versions fail closed |
| `source_kind` | `"simulation"` \| `"fpga_hardware"` \| `"synthetic"` | Run label always shown by the site (`Simulation`, `FPGA hardware`, or `Synthetic (development fixture — not a run)`). **`check_run_log.py --publish` refuses `"synthetic"`** so hand-made development logs can never be published as measured runs |
| `seed` | `int >= 0` | Seed of the protocol-hop generator or deterministic test |
| `git_commit` | `str` | Lowercase hexadecimal Git SHA (`7..40` hex characters) |
| `date_utc` | `str` | Valid ISO-8601 UTC timestamp (`YYYY-MM-DDTHH:MM:SSZ`) |
| `time_unit` | `"ns"` | Single integer time unit across the whole file |
| `origin_t_ns` | `0` | Single integer time origin (`0 ns`) |
| `lanes` | `list[object]` | Non-empty list of unique lane descriptors (`id`, `direction` in `{"a_to_b", "b_to_a", "shared", "marker", "status"}`, `idle_level` in `{0, 1}`, optional `pin`, `description`) |

Optional header fields: `clock_hz` (positive integer, e.g. `50000000`),
`trimmed` (`true` once `trim_run_log` has dropped interior wire edges), and
`notes` (string).

---

## 3. Per-Event Observation Provenance & Optionality

Every observed event record carries `"observed_by"` naming what observed it:

- `"wire"` — captured on the physical inter-board lanes / marker probe (e.g., logic analyser) or top-level wire net
- `"board_b_pins"` — observed on Board B's external status outputs
- `"board_a_log"` — recorded by Board A's ground-truth sender/verifier log
- `"sim_internal"` — observed inside RTL/host simulation only

**No fabricated fields:** `engine_load` and `classifier_score` events are
directly observable inside simulation (and optional wrapper reporting) but may
not be observable on physical board pins. They are **optional**: when a run does
not observe them, they are omitted and never synthesized.

---

## 4. Event & Summary Record Types

All post-header records carry integer `"t_ns" >= 0`.

| `type` | Kind | Required Fields (besides `type`, `t_ns`) | Purpose |
|---|---|---|---|
| `protocol_switch` | Observed | `observed_by`, `slot` (`0, 1, 2, ...`), `slot_kind` (`"protocol"` \| `"silence"` \| `"noise"`), `protocol` (`str` or `null`), `interaction` (`"round_trip"` \| `"one_way"` \| `"none"`) | Board A ground-truth start of slot `slot` |
| `marker_pulse` | Observed | `observed_by`, `slot` (optional `lane` with `direction: "marker"`, optional `levels` (`{lane: 0\|1}`)) | Board A switch marker pulse to logic analyser (never wired to Board B). `levels` gives the sampled lanes at the switch. They are not edges and do not start the clock |
| `wire_edge` | Observed | `observed_by`, `lane` (declared in `header.lanes`), `level` (`0` \| `1`), optional `driver` (`"a"` \| `"b"`) | Logic transition on a wire/pin lane |
| `status_rejected` | Observed | `observed_by`, optional `rejected_protocol` (`str` \| `null`) | Board B announces its current protocol is wrong and stops its talking engine |
| `status_accepted` | Observed | `observed_by`, `protocol` (`str`) | Board B announces identification of `protocol` |
| `engine_load` | Observed *(optional)* | `observed_by`, `board` (`"a"` \| `"b"`), `engine` (`0..3`), `phase` (`"start"` \| `"end"`), `protocol` (`str`), optional `word_count` (`1..1024`), `pm_crc` (`"0x...."`) | Start and end of reprogramming an engine SRAM bank on Board A or Board B (drives the scene's per-board `loading` state) |
| `classifier_score` | Observed *(optional)* | `observed_by`, `scores` (`{protocol: number, ...}`), optional `candidate`, `engine` | Real classifier evidence scores while listening; omitted when the classifier or bench has none |
| `byte_transfer` | Observed | `observed_by`, `board` (`"a"` \| `"b"`), `direction` (`"tx"` \| `"rx"`), `protocol` (`str`), `bytes` (`list[0..255]`) | Bytes transmitted or received |
| `round_trip` | Observed | `observed_by`, `protocol` (`str`), `sent_bytes` (`list[0..255]`), `reply_bytes` (`list[0..255]` or `null` on timeout), `verdict` (`"ok"` \| `"wrong_reply"` \| `"timeout"`), optional `sent_t_ns` | Board A verification of a reply that depends on `sent_bytes` |
| `one_way_decode` | Observed | `observed_by`, `protocol` (`str`), `decoded_bytes` (`list[0..255]`), `verdict` (`"ok"` \| `"wrong_value"`) | Decoded payload for one-way protocols (such as WS2812 or MIDI) that have no reply |
| `board_disconnect` | Observed *(optional)* | `observed_by`, `board` (`"a"` \| `"b"`), optional `reason` | Live-mode notice when a USB board stream disconnects without fabricating gap data |
| `dropped_edge_span` | Structural | `end_t_ns` (`>= t_ns`), `dropped_edges` (`>= 1`), `lanes` (`list[str]`), `final_levels` (`{lane: 0\|1}`) | Marks interior `wire_edge` transitions removed by `trim_run_log` and records resting lane levels |
| `window_summary` | Summary *(optional)* | `slot`, `slot_kind`, `protocol`, `first_edge_t_ns`, `rejection_ns`, `acceptance_ns`, `conversation_ns` (+ optional count fields) | Stored per-window metrics; **rejected by `check_run_log.py` if any field disagrees with raw events** |
| `run_summary` | Summary *(optional)* | `window_count`, `protocol_window_count`, `silence_window_count`, `noise_window_count`, `missing_*_count`, error and transfer counts | Stored run totals; **rejected by `check_run_log.py` if any field disagrees with raw events** |

### Board Attribution on `engine_load`

Both boards run the same four-engine architecture (`engine` in `0..3`) — for
example, Board A reloads Engine 2 when switching protocols while Board B loads
Engine 2 after accepting a protocol — so `engine` alone cannot identify which
board is loading. Every `engine_load` record therefore carries `"board"` set to
lowercase `"a"` or `"b"` (the same two-value set used by `byte_transfer.board`,
`board_disconnect.board`, and `wire_edge.driver`). `RunLogBuilder.add_engine_load`
requires `board` and `scripts/check_run_log.py` rejects any `engine_load` record
with a missing or unknown `"board"`.

---

## 5. Exact Definition of the Three Demo Times & Missing Values

Each `protocol_switch` event $S_i$ opens window $W_i$, lasting until the next
`protocol_switch` $S_{i+1}$ (or end of log).

### Reference Start (`first_edge_t_ns`)

All three times start at **`first_edge_t_ns`** — the `t_ns` of the **first
stimulus `wire_edge`** in $W_i$ (a `wire_edge` on a lane with `direction` in
`{"a_to_b", "shared"}`, excluding `"driver": "b"` on shared simulation lanes).
Edges on `"marker"`, `"status"`, or `"b_to_a"` lanes, and Board A's
`protocol_switch` timestamp itself, **never** start the clock.

### Recomputed Times

| Metric | Definition from Raw Events (for `t_event >= first_edge_t_ns`) | When `null` (Missing — Never `0`) |
|---|---|---|
| `rejection_ns` | `t_rejected - first_edge_t_ns` for the first `status_rejected` while Board B still held a prior active protocol $P_{\text{old}} \neq P_{\text{truth}}$ | `no_prior_protocol` (cold start or after prior rejection), `silence`, `same_protocol`, `no_wire_edge`, or `missed_rejection` |
| `acceptance_ns` | `t_accepted - first_edge_t_ns` for the first `status_accepted` in a `"protocol"` window naming `protocol == P_truth` | `silence`, `noise`, `no_wire_edge`, `already_accepted`, `wrong_name`, or `missed_switch` |
| `conversation_ns` | `t_round_trip - first_edge_t_ns` for the first `round_trip` in a `"round_trip"` window with `protocol == P_truth` and `verdict == "ok"` | `one_way_protocol` (reports `one_way_decode` instead), `silence`, `noise`, `no_wire_edge`, or `no_valid_reply` |

### Fault & Integrity Accounting

- **Silence retention:** Per the protocol-change specification, silence is not
  contrary evidence: Board B retains its previously accepted protocol across a
  `"silence"` window, and emitting `status_rejected` during `"silence"` (or
  after already accepting $P_{\text{truth}}$ in steady traffic) increments
  `false_rejection_count`.
- **Wrong names:** Any `status_accepted` naming a protocol other than
  $P_{\text{truth}}$ (including any `status_accepted` during `"silence"` or
  `"noise"`) increments `wrong_name_count`.
- **Missed switches:** A `"protocol"` window where `prior_b_protocol != P_truth`
  and Board B never emits `status_accepted` with `P_truth` marks
  `missed_switch = true` and increments `missed_switch_count`.
- **Missing times are never `0`:** Missing times serialize as JSON `null` and
  are counted in `missing_rejection_count`, `missing_acceptance_count`, and
  `missing_conversation_count` (with per-reason breakdowns). Claiming `0` for a
  missing time in `window_summary` fails `check_run_log.py`.

---

## 6. Trimming & Browser Size Budgets

Long runs can produce millions of wire transitions while the three demo times
and status transitions depend only on non-edge events and each window's first
stimulus wire edge.

`run_log.trim_run_log(records, max_edges_per_window=256, tail_edges_per_window=32, max_bytes=...)`:

1. **Drops `wire_edge` records only.** Every non-edge record is kept verbatim in
   chronological order.
2. **Pins the first stimulus edge of every window** (even at
   `max_edges_per_window=1`), so `first_edge_t_ns`, `rejection_ns`,
   `acceptance_ns`, and `conversation_ns` are **identical** before and after
   trimming.
3. **Marks every omitted span** in place with a `dropped_edge_span` record
   carrying `[t_ns, end_t_ns]`, `dropped_edges`, `lanes`, and `final_levels` (so
   scrubbing across a trimmed span preserves exact resting wire levels), and sets
   `"trimmed": true` in `header`.

### Size Budgets

- **Committed development sample (`docs/data/run_log_sample.jsonl`):** capped at
  **`65,536` bytes (`64 KiB`)** (`run_log.SAMPLE_MAX_BYTES`), enforced in
  `scripts/test_check_run_log.py`, leaving >97% of the page's 3 MB total
  first-load budget for static HTML, scripts, and pinned `three.js`.
- **Trimmed replay logs:** `run_log.DEFAULT_BROWSER_MAX_BYTES = 524,288`
  (`512 KiB`) default `max_bytes` target for multi-switch runs loaded in the
  browser.

---

## 7. Exporters

- **Simulator & waveform exporters (`scripts/run_log.py`):**
  - `RunLogBuilder.add_waveform_signals(...)` exports
    `verification/reference_models/waveform.Signal` traces directly onto the
    integer `t_ns` time base.
  - `RunLogBuilder.add_rle_trace(...)` exports 50 MHz cycle-accurate
    `fpga/icepi_zero/run_icepi_zero.py` `RleRecord` traces.
  - `RunLogBuilder.add_pin_events(...)` exports board-twin
    `scripts/run_digital_twin_hil.py` `PinEvent` traces.
  - `RunLogBuilder.add_logic_analyzer_csv(...)` imports digital logic-analyzer
    CSV captures (`t_ns` or `Time [s]` columns).

### Two-board follow demo simulation (the demo's default run)

`scripts/export_follow_demo_run_log.py` simulates the two FPGA wrappers running
the follow demo's firmware, saves a trace of the probed signals
(`fpga/icepi_zero/tb_follow_probe.v`) and turns that trace into a run log. Its
docstring says which signal each record type comes from. Board A's senders
change their byte after every attempt, so each `round_trip` shows the bytes
decoded from the lanes during that attempt. A byte's time is the moment its last
bit is on its own lane. The trace does not show which engine runs Board A's
program, so there is no `engine_load` for Board A. A failed attempt that put no byte on
the lanes has no `round_trip`, and `header.notes` counts those. The log holds
every captured edge and no `dropped_edge_span`. The site's
`site/recorded/follow-sim.jsonl` is that export, saved with its trace under
`verification/records/fpga-follow-demo/`.

### Board A hopper captures

Run these commands from the repository root to produce and replay a four-slot
RTL rehearsal. Record the commit when building or running the experiment.

```bash
run_dir=$(mktemp -d)
run_commit=$(git rev-parse HEAD)
python3 fpga/icepi_zero/run_icepi_zero.py --bench hop --sim-loopback \
  --seed 887001 --slots 4 --reload-mode supervisor --evidence-out "$run_dir/hop"
python3 scripts/export_board_a_run_log.py "$run_dir/hop.truth.jsonl" "$run_dir/hop.la.txt" \
  --git-commit "$run_commit" -o "$run_dir/run.jsonl"
python3 scripts/check_run_log.py "$run_dir/run.jsonl" --publish
python3 scripts/run_log.py trim "$run_dir/run.jsonl" -o "$run_dir/browser.jsonl"
python3 scripts/check_run_log.py "$run_dir/browser.jsonl" --publish --max-bytes 524288
```

For a physical run, grade the continuous recording with `--bench hop --hop-trace`
as described in the [hopper bench instructions](../fpga/icepi_zero/README.md#4-board-a-reloading-seeded-prng-splitmix64-v1--truth-log).
Pass the resulting `.truth.jsonl`, the **exact analyzer file supplied to that
grade**, and the experiment's commit to the same exporter. The file must match
the truth header's `trace_sha256`, including comments and line endings. A
pending acquisition or a v1 header without a digest needs a grade with the
original analyzer file. The exporter checks the saved switches and exchange
records against the marker windows, seeded schedule, and reference wire decoder.
A captured wrong reply or timeout is a valid exportable outcome.

The header copies the acquisition seed, UTC date, and Board A clock. The truth
platform `fpga` maps to `fpga_hardware`, and `fpga_rtl_sim_rehearsal` maps to
`simulation`. The optional `board_a_truth` object retains the source header,
including its acquisition ID, grading attempt ID when present, and trace digest.

| Hopper evidence | Unified replay |
|---|---|
| Initial analyzer sample and subsequent transitions | Initial lane levels and every observed edge on the four `a_to_b` lanes, four `b_to_a` lanes, and `sw_marker`, in the original analyzer nanoseconds. |
| `slot_switch` | One `protocol_switch` with the recorded slot number, kind and protocol at `switch_t_ns`. The opening marker also gives a `marker_pulse`. The final marker closes the recording's last slot. |
| Decoded request and replies | A `byte_transfer` for the transmitted byte at exchange `t_ns` and for each unambiguously timed incoming payload at its `reply_end_ns` within the slot. RX denotes a payload the hopper grader decoded as a reply. |
| `ok` or `wrong` with timed payloads | A `round_trip` at the final reply end with `sent_t_ns`, sent and reply bytes, and verdict `ok` or `wrong_reply`. Multiple payloads appear in order. Receiver violations accompany the verdict. |
| `timeout` | A `round_trip` with `reply_bytes: null`. The producer supplies only the request timestamp, so `time_basis: "request_start"` marks the timeout's anchor. It does not end the conversation timer. |

Interrupted frames, errors without decodable bytes, replies finishing beyond
the switch, ambiguous payload timing, and noise/silence diagnostics cannot all
be expressed as v1 round trips. The originating switch retains those source
records in its optional `unmapped_exchanges` array. For early v1 records
without reply timestamps, the matching wire decode supplies them. The source truth
file also carries expected replies, reply starts, nominal cycles, and planned
reload details. Board B acceptance, rejection, and engine load times require
separate observations and remain absent in these captures.
