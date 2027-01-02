# Demo video: shot list, script and write-up (issue #875)

Status: **written 2026-12-29** for issue #875 (deliverable D6, epic #863) at
`main` @ `635820dcb`. **No video has been recorded or published.** This
document is the script and the write-up section the video needs. Filming,
editing and publishing need a person with the boards; until a video is
published, nothing here links to one.

**S.6 filming figures, 30 December 2026 UTC.** On two Icepi Zero boards at 50 MHz,
S.6 named 6,000 of 6,000 switches across UART, CAN, I²C, SPI and WS2812. The
longest wait was 20.46 ms. There were 329 link errors and 231 failed reply
checks in 13,216,889 attempts in the second halves of the intervals
([board logs and results](../../verification/records/fpga-follow-demo/records/20270102-075357-4327317.md)).
Keep the build ID (`58905641…`) on screen. The switching test ran on the final
S.6 image with the corrected link receiver (`lane_link.v`).
These three runs used the corrected CAN programs and 0.75 to 1.25 seconds per
interval. The cards below still describe the earlier 256-word design. Use the
S.6 figures with S.6 footage and label earlier footage with its own results.

## What exists, and what does not

- **Results the video can show.** Physical Icepi Zero v1.3 boards (Lattice
  ECP5, 50 MHz) ran the unmodified design on 2026-12-27. Each figure below
  links the record it comes from (§ Figures). These are **FPGA results, not
  silicon**.
- **The script.** Two cuts, each under two minutes: a hardware cut (§ Hardware
  cut, 116 s) and a simulation-only cut that stands on its own (§ Simulation-only
  cut, 117 s). Each scene is labelled `hardware` or `simulation`.
- **Not yet made.** The video. The filer's dates stand: the simulation-only cut
  by 2027-01-14, labelled as simulation and good enough to submit as it is;
  the final cut with hardware footage by 2027-01-17. Submissions close on
  2027-01-18.
- **Not available.** A logic analyser capture of both boards together (#874,
  still open), and the live view of the demo site (#901, open and blocked).
  The script uses neither.

## Labels

Every scene carries one of two labels, on screen for its whole length:

- `hardware`: a picture of the boards, or a number measured on them.
  Tag: **HARDWARE: our chip design on an FPGA (Lattice ECP5). Not silicon.**
- `simulation`: a picture or a number produced by the RTL simulator
  (Icarus Verilog). Tag: **SIMULATION: RTL in Icarus Verilog. No hardware in
  this picture.**

In the hardware cut the classifier contest is labelled `simulation`, because
that is where it ran. In the simulation-only cut every scene, cards included,
is `simulation`.

## Hardware cut: shot list (116 s)

The boards come first; the explanation starts at 1:00. Each switch gets 10 s.

| # | Start | Length | Label | Picture | On screen |
|---|---|---|---|---|---|
| H1 | 0:00 | 5 s | `hardware` | Wide shot: two boards on the bench, three jumpers between them, two USB leads to a laptop. | "A protocol emulator that recognises a bus and joins it." |
| H2 | 0:05 | 5 s | `hardware` | Close-up of the three jumpers, then the laptop's two-column readout. | "Three wires join them. Board A changes protocol at random. Board B is told nothing: it listens, names the protocol, loads the matching program and answers." |
| H3 | 0:10 | 50 s | `hardware` | The hopping demo: boards in frame, with a screen capture of the readout beside or over them. Five switches, 10 s each. | The readout line (§ The hopping demo) and three callouts: **drop**, **name**, **first reply**. |
| H4 | 1:00 | 10 s | `hardware` | Card over the boards: the measured table (§ Measured on the boards). | "Dec 27 bench runs · two FPGA pairs · 238-word CAN sender · 4.16 h unattended · 1,024/1,024 changes named, none wrong." |
| H5 | 1:10 | 10 s | `hardware` | Card over the boards: "What this does not show". | The three lines of § What this does not show. |
| H6 | 1:20 | 18 s | `simulation` | Card: rules versus learning (§ The contest). | "Neither qualified: the limit was 1% wrong names." |
| H7 | 1:38 | 14 s | `simulation` | Card: what each approach got wrong (§ What each approach got wrong). | Two columns, one per approach. |
| H8 | 1:52 | 4 s | `hardware` | The boards again. | "Code, firmware and records: github.com/2AMLogic/sg13cmos5l-protocol-emulator" |

## Simulation-only cut: shot list (117 s)

This cut is complete on its own. Its SIMULATION tag is on screen from the
first frame to the last, and the first scene says that the whole video is a
simulation. Each switch gets 10 s, as in the hardware cut.

| # | Start | Length | Label | Picture | On screen |
|---|---|---|---|---|---|
| S1 | 0:00 | 8 s | `simulation` | Title card. | "SIMULATION. Our chip design's RTL in Icarus Verilog, two boards. There is no hardware in this video." |
| S2 | 0:08 | 5 s | `simulation` | Block diagram: Board A, three wires, Board B. | "Board A changes protocol at random. Board B is told nothing: it listens, names the protocol, loads the matching program and answers." |
| S3 | 0:13 | 50 s | `simulation` | The hopping demo in simulation: a screen capture of five rows of an archived simulation run (§ Before filming, step 3), one row revealed every 10 s, the three times highlighted. Five switches. | The row's three times (**drop**, **name**, **reply**), the same three callouts as H3, and "Excerpts from an archived run. Each slot: 25 ms of simulated time, held 10 s on screen. Noise and silence slots left out." |
| S4 | 1:03 | 8 s | `simulation` | Card: the simulation table (§ The same firmware in simulation). | "Recorded in simulation: 156 of 156 changes named, none wrong." |
| S5 | 1:11 | 10 s | `simulation` | Card: "What this does not show". | The three lines of § What this does not show. |
| S6 | 1:21 | 18 s | `simulation` | Card: rules versus learning (§ The contest). | "Neither qualified: the limit was 1% wrong names." |
| S7 | 1:39 | 14 s | `simulation` | Card: what each approach got wrong (§ What each approach got wrong). | Two columns, one per approach. |
| S8 | 1:53 | 4 s | `simulation` | The SIMULATION tag alone. | "Code, firmware and records: github.com/2AMLogic/sg13cmos5l-protocol-emulator. Simulation; not hardware, not silicon." |

## The hopping demo (scenes H3 and S3)

Board A plays one protocol at a time and changes it at random. Board B runs
the frozen classifier (`firmware/build/classify_rules.hex`, 236 words) and a
follower rule: it drops a held name after 3 matching contrary answers, takes a
name after 4 matching answers in a row, then loads that protocol's program
from its own flash and answers. No host command reaches Board B after its
one-time set-up. In the hardware cut this is our design on an FPGA, not
silicon, and the tag says so on screen.

The readout has two columns, what A sends and what B thinks it is, and three
times in milliseconds, each counted from the first edge of the new protocol:

| Readout column | In the issue's words | What Board B did |
|---|---|---|
| `dropped` | rejection | It let go of the name it was holding. |
| `named` | acceptance | It took the new name. |
| `first reply` | conversation | It sent its first correct answer. WS2812 is one way, so this column shows `-` for it. |

The numbers on screen are those of the take. The record's figures (§ Figures)
are quoted only on the cards, with the record named. The first slot of a run
has no drop time (Board B holds no name while Board A is silent), so the take
does not use it.

## Narration

Spoken lines are short enough for their scene at about 2.5 words per second.
Everything else is read, not spoken.

| Scene | Words spoken |
|---|---|
| H1 | "This is our chip design, running on two FPGA boards. Not silicon." |
| H3, over the first switch | "Board A changes protocol every ten seconds. Board B is told nothing. Watch the drop, the name and the first reply." |
| H3, over the WS2812 switch | "WS2812 is one way, so there is no reply." |
| H4 | "On December 27, two board pairs ran unattended, four hours in total, and named all 1,024 changes, none wrongly." |
| H6 | "We tried two ways to name a protocol: rules written by hand, and a small learned model. Both are firmware on our instruction set. In the contest, neither met the one percent limit on wrong names." |
| H7 | "The rules misread UART and noise. The learned one called unknown traffic WS2812 21 times, and gave up more often." |
| S1 | "This video is a simulation: the RTL of our chip design, two boards, in Icarus Verilog. There is no hardware in it." |
| S3, over the first switch | "Each switch here is 25 milliseconds of simulation, shown for ten seconds. Watch the drop, name and first reply." |
| S3, over the WS2812 switch | As H3. |
| S4 | "In simulation, 156 changes were named, none wrongly." |

## What this does not show (scenes H5 and S5)

Three lines on one card. The S5 card changes the first line and says where
the third line's number was measured:

1. **FPGA, not silicon.** (S5: "Simulation, not hardware, and not silicon.")
2. The three wires carry a **digital link**
   ([`lane_link.v`](../../fpga/icepi_zero/lane_link.v)), not the bus wires
   themselves. It stretches the WS2812 "0" pulse from 400 to about 480 ns, so
   Board B did not see true WS2812 timing.
3. The senders are **our own firmware at fixed rates**. On held-out signals
   the classifier missed 21 of 140 changes to UART, in a separate
   single-board tracking run. (S5 adds: "measured on an FPGA board".) Record
   [`20261227-053900-582146c`](../../verification/records/fpga-protocol-tracking/records/20261227-053900-582146c.md). <!-- superseded-ok: the script quotes this earlier run; see the update at the top -->

The write-up adds what the card has no room for (§ Limits).

## Rules versus learning

Two classifiers name the protocol on one engine, each as firmware on the
frozen ISA. `classify_rules.asm` (#867) applies hand-written timing and
topology rules. `classify_learned.asm` (#868) is a small learned model,
generated to fit. Both were scored once on the frozen held-out set of #864
(`split = test`, `1,400` traces). The contest ran as committed firmware on
the RTL under Icarus Verilog and cocotb, so it is simulation evidence. The
full report is [`classifier-contest.md`](classifier-contest.md), record
[`20261226-224403-0e98092`](../../verification/records/classifier-contest/records/20261226-224403-0e98092.md). <!-- superseded-ok: the script quotes this earlier run; see the update at the top -->

**Neither classifier qualified.** The pre-registered limit is 1.00% wrong
names; the rules gave 2.21% and the learned one 3.29%. The limit was not
relaxed. The demo on the boards runs `classify_rules.hex` because it is the
one the follow demo was built and measured with; the decision record that
would select a default classifier, DR 0033, is still `Proposed`.

### The contest (card of scenes H6 and S6)

| | Rules (`classify_rules.asm`) | Learned (`classify_learned.asm`) |
|---|---|---|
| Wrong names, all 1,400 traces (limit 1.00%) | **31 / 1,400 (2.21%)** | **46 / 1,400 (3.29%)** |
| Known traffic named correctly (floor 50%) | 636 / 1,000 (63.60%) | 562 / 1,000 (56.20%) |
| Known traffic answered "unknown" | 355 / 1,000 (35.50%) | 421 / 1,000 (42.10%) |
| Wrong protocol on known traffic | 9 / 1,000 (0.90%) | 17 / 1,000 (1.70%) |
| Unknown traffic given a protocol name | 22 / 400 (5.50%) | 29 / 400 (7.25%) |
| Time to a correct name, shared-correct set (`n = 468`), median | 30.89 µs | 102.63 µs |
| Program words | 236 / 256 | 243 / 256 |
| Qualified | **No** | **No** |

### Named correctly, per protocol (200 traces each)

| Protocol | Rules | Learned |
|---|---|---|
| UART | 46 / 200 | 2 / 200 |
| CAN | 48 / 200 | 106 / 200 |
| I2C | 197 / 200 | 144 / 200 |
| SPI | 174 / 200 | 117 / 200 |
| WS2812 | 171 / 200 | 193 / 200 |

### What each approach got wrong (card of scenes H7 and S7)

Read from the confusion matrices in [`classifier-contest.md`](classifier-contest.md).

| | Rules | Learned |
|---|---|---|
| Wrong name on known traffic | 9, all UART called CAN | 17: 11 UART called CAN, 1 CAN called UART, 2 I2C called CAN, 3 SPI called I2C |
| False name on unknown traffic | 22, all on noise: 4 UART, 7 CAN, 9 I2C, 2 SPI | 29: 16 on DALI and 13 on noise; 21 of the 29 said WS2812 |
| Structured unknown traffic (idle, stuck, DALI, 1-Wire; 300 traces) | 0 false names | 16 false names, all DALI |
| Gave no name on known traffic | 355 of 1,000: UART 145 of 200, CAN 152 of 200 | 421 of 1,000: UART 187 of 200, SPI 80 of 200 |

On the 76 held-back real logic-analyser captures (#878) the same pattern
held: the rules named 39 of 65 known captures with 4 of 76 wrong; the learned
one named 10 of 65 with 2 of 76 wrong.

## Figures, and the records they come from

The H4 card carries the hardware figures and the S4 card the simulation
figures. The third line of the H5 and S5 cards quotes one figure from a
separate tracking run on a single FPGA board, and the S5 card says it was
measured on a board. Each is copied from the record named
with it.

### Measured on the boards (card of scene H4)

Two complete unattended runs, 1,500 slots of about 10 s, 4.16 h, seeds 1011
and 1002. Record
[`20261228-222846-a900051`](../../verification/records/fpga-follow-demo/records/20261228-222846-a900051.md) <!-- superseded-ok: the script quotes this earlier run; see the update at the top -->
(`fpga-follow-demo`), which reproduces every section of its acquisition
record from the raw logs. FPGA, not silicon.

| Protocol | Slots | Named | Missed | Wrong | Dropped while playing | Name, ms: median / 95% / worst | First reply, ms: median / 95% / worst |
|---|---|---|---|---|---|---|---|
| UART | 218 | 205 | 0 | 0 | 0 | 10.64 / 14.65 / 16.41 | 12.62 / 16.66 / 18.27 |
| CAN | 220 | 211 | 0 | 0 | 2 | 10.35 / 18.21 / 21.91 | 12.45 / 20.29 / 23.99 |
| I2C | 216 | 199 | 0 | 0 | 0 | 0.74 / 0.84 / 0.85 | 2.31 / 2.31 / 2.43 |
| SPI | 201 | 195 | 0 | 0 | 0 | 0.53 / 0.68 / 3.56 | 1.75 / 1.87 / 4.77 |
| WS2812 | 229 | 214 | 0 | 0 | 0 | 0.65 / 0.65 / 0.74 | one way |
| All | 1,084 | 1,024 | 0 | 0 | 2 | | |

In 60 of the 1,084 slots Board B already held that protocol's name, so they
were not switches; 1,084 minus 60 is the 1,024. The old name was dropped a
median 0.31 ms after the first new edge (95% 7.58 ms, worst 16.43 ms,
`n = 1,022`). Board B gave no name in 208 slots of noise or 208 of silence.
CAN was dropped twice while still playing and named again within 7 ms.

### The same firmware in simulation (card of scene S4)

240 slots of 25 ms, seeds 901 to 908, same record. These are simulator
figures, not hardware. The 240 slots also included 72 of noise or silence;
none got a name. A take made from today's `main` runs a different CAN sender
(§ Before filming), so its own numbers are the take's and are not these.

| Protocol | Changes named | Missed | Wrong | Name, ms: median / 95% / worst |
|---|---|---|---|---|
| UART | 30 | 0 | 0 | 10.78 / 13.26 / 14.88 |
| CAN | 25 | 0 | 0 | 9.54 / 16.36 / 17.35 |
| I2C | 31 | 0 | 0 | 0.74 / 0.83 / 0.84 |
| SPI | 36 | 0 | 0 | 0.53 / 0.60 / 0.60 |
| WS2812 | 34 | 0 | 0 | 0.65 / 0.74 / 0.74 |
| All | 156 | 0 | 0 | |

### Other hardware results the video does not show

- **CAN between the boards** (#873, still open): Board B acknowledged 1,042
  of 1,043 CAN 2.0A frames at 125 kbit/s; in the one failure its CRC check
  refused a damaged frame and it sent no acknowledge. Record
  [`20261228-051900-a891540`](../../verification/records/fpga-can-handshake/records/20261228-051900-a891540.md). <!-- superseded-ok: the script quotes this earlier run; see the update at the top -->
- **Held-out signals on one board** (#886): no wrong name while a known
  protocol played; 21 of 140 changes to UART missed and none of 568 to the
  other four. Record
  [`20261227-053900-582146c`](../../verification/records/fpga-protocol-tracking/records/20261227-053900-582146c.md). <!-- superseded-ok: the script quotes this earlier run; see the update at the top -->
  This is the figure on the H5 and S5 cards.

## Limits

The write-up states what the cards have no room for:

- The senders are our own firmware at fixed rates. On held-out signals the
  classifier also gave a name to 11 of 146 noise segments
  (record [`20261227-053900-582146c`](../../verification/records/fpga-protocol-tracking/records/20261227-053900-582146c.md)). <!-- superseded-ok: the script quotes this earlier run; see the update at the top -->
- The wires between the boards carry a digital link, not the bus wires. Its
  delay is 533 ± 10 ns each way and it stretches the WS2812 "0" pulse from
  400 to about 480 ns.
- One pair of boards is noisier: in a two-hour UART and CAN test it dropped
  CAN 16 times and the other pair never did. The wires and the boards were
  not told apart. See the two "Hold test" sections of the
  [report on every run](../../verification/records/fpga-follow-demo/artifacts/20261227-211016-b43805c/report.md), <!-- superseded-ok: archived artifacts that the live record a900051 recounts --> recounted by record
  [`20261228-222846-a900051`](../../verification/records/fpga-follow-demo/records/20261228-222846-a900051.md). <!-- superseded-ok: the script quotes this earlier run; see the update at the top -->
- The two boards' clocks differ by under 0.5 ppm, so the runs show no
  tolerance to a clock mismatch (record
  [`20261227-155204-7687939`](../../verification/records/fpga-clock-difference/records/20261227-155204-7687939.md)). <!-- superseded-ok: the script quotes this earlier run; see the update at the top -->
- The input synchroniser is in the FPGA wrapper, not in the chip (DR 0021).
- There is no logic analyser capture of both boards together; the times come
  from Board A's own event log, one 20 ns clock for both boards.

## Before filming

1. **Name the CAN sender.** The hardware record measured the stepped CAN
   sender of firmware revision `8298d1a52` (record
   [`20261228-222846-a900051`](../../verification/records/fpga-follow-demo/records/20261228-222846-a900051.md), <!-- superseded-ok: the script quotes this earlier run; see the update at the top -->
   SHA-256 `46d768f8…`). `main` carries the regenerated one from #1074
   (SHA-256 `a1b49fc5…`), which was measured on
   2026-12-29 (see the update at the top). Check the
   SHA-256 of `fpga/icepi_zero/firmware/can_sender_step.hex` on Board A's
   host with `sha256sum`. If it is not `46d768f8…`, the take runs the
   corrected sender: keep the H4 card, which quotes the record, but do not
   caption the take with the record's CAN figures as if measured on it, and
   do not call the take a repetition of the record.
2. **Five switches, ten seconds each.** Set up Board B once with
   `follow_demo.py --setup-b`, then run Board A with `--run-a`, `--slot-s 10`
   (slots of 7.5 to 12.5 s), `--kinds uart,can,i2c,spi,ws2812`, `--count 8`
   and `--live`; the commands are in the
   [FPGA README](../../fpga/icepi_zero/README.md). The draw follows the seed,
   so rehearse seeds until one visits all five protocols in five consecutive
   slots after the first, and film that seed. Trim each switch to 10 s.
3. **Simulation cut.** Scene S3 shows excerpts from the archived run
   `simulation/sim901.json`, made with the measured CAN sender. Zero-based
   rows 2, 3, 5, 6 and 7 are the switches to I2C, UART, CAN, WS2812 and SPI,
   each with a drop and a name time, and all but WS2812 with a reply time.
   This prints those five rows; screen-capture them and reveal one every 10 s:

   ```bash
   A=verification/records/fpga-follow-demo/artifacts/20261227-211016-b43805c  # <!-- superseded-ok: archived artifacts that the live record a900051 recounts -->
   D=$(mktemp -d)
   tar -xzf "$A/logs.tar.gz" -C "$D"
   python3 -c 'import json,sys; sys.path.insert(0,"fpga/icepi_zero"); from follow_demo import show; r=json.load(open(sys.argv[1])); [print(show(r[i])) for i in (2,3,5,6,7)]' "$D/simulation/sim901.json"
   ```

   No renderer for a timeline picture is in the repository.
4. **Labels.** The HARDWARE or SIMULATION tag on every scene, the FPGA line
   in H1 and H3, "simulation" in S1 and S8.
5. **No link until it exists.** Add the video link here and in the D6 row of
   [`README.md`](README.md) only after the cut is published, and keep this
   document's status line true.

## Reproducing the figures

Run these from the repository root. The first recomputes the H4 table, pooled
over both complete unattended runs, from their raw event logs:

```bash
A=verification/records/fpga-follow-demo/artifacts/20261227-211016-b43805c  # <!-- superseded-ok: archived artifacts that the live record a900051 recounts -->
D=$(mktemp -d)
tar -xzf "$A/logs.tar.gz" -C "$D"
python3 fpga/icepi_zero/follow_demo.py --report "$D/formal2-pair1.jsonl" "$D/formal-pair2.jsonl"
python3 "$A/sim_stats.py" "$D/simulation"
python3 scripts/render_classifier_contest.py --check
```

The second (`sim_stats.py`) produces the S4 table and its slot counts. It
summarises the per-slot analysis fields stored in the archived
`simulation/sim90*.json` files; it does not recompute them from raw event
logs, and it does not rerun the simulation. The third checks the contest
report. The single-board UART figure has its own commands in record
[`20261227-053900-582146c`](../../verification/records/fpga-protocol-tracking/records/20261227-053900-582146c.md). <!-- superseded-ok: the script quotes this earlier run; see the update at the top -->
