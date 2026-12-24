# Unified Run-Log Format (`2am-protocol-run-log`, Schema Version 1)

Every simulated or bench protocol-hop run is saved in one line-oriented UTF-8
JSON Lines format (`.jsonl`) that the demo site replays, live bench mode streams
record-by-record, and [`scripts/check_run_log.py`](../scripts/check_run_log.py)
independently verifies from raw events.

- **Reader, writer, simulator exporters, and trimmer:** [`scripts/run_log.py`](../scripts/run_log.py)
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
| `marker_pulse` | Observed | `observed_by`, `slot` (optional `lane` with `direction: "marker"`) | Board A switch marker pulse to logic analyser (never wired to Board B) |
| `wire_edge` | Observed | `observed_by`, `lane` (declared in `header.lanes`), `level` (`0` \| `1`), optional `driver` (`"a"` \| `"b"`) | Logic transition on a wire/pin lane |
| `status_rejected` | Observed | `observed_by`, optional `rejected_protocol` (`str` \| `null`) | Board B announces its current protocol is wrong and stops its talking engine |
| `status_accepted` | Observed | `observed_by`, `protocol` (`str`) | Board B announces identification of `protocol` |
| `engine_load` | Observed *(optional)* | `observed_by`, `board` (`"a"` \| `"b"`), `engine` (`0..3`), `phase` (`"start"` \| `"end"`), `protocol` (`str`), optional `word_count` (`1..256`), `pm_crc` (`"0x...."`) | Start and end of reprogramming an engine SRAM bank on Board A or Board B (drives the scene's per-board `loading` state) |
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
- **Bench truth-log exporter (`#887`):** Board A's physical bench hop-log source
  (wrapper report stream vs. logic-analyser decode) is being defined in `#887`;
  its coupled bench-tool exporter remains open on `#896` until `#887`'s real
  output format lands.
