# Second ratification batch (preparation — executed 2026-12-12)

Status: **Recorded 2026-10-13** (issue #299; executed 2026-12-12 in
[`decision-records/0028-second-two-key-ratification-act.md`](decision-records/0028-second-two-key-ratification-act.md))
-- the worksheet for the second two-key act, not itself a decision or a
ratification. Following the Release `S.3` two-key act recorded in DR 0028
(after PR #242 / DR 0009, PR #483 / DR 0026, and PR #826 / DR 0027), seventeen
of the eighteen decision records originally listed here (`DRs 0005, 0007, 0008,
0010, 0012–0018, 0020–0025`) and both unratified target-spec rows (`row 13` and
`row 14`, plus row 6's `DR 0013` clause) are now **Ratified**. Of those, only `DR 0011`
remains `Proposed`, explicitly deferred past the **2027-01-18** submission
deadline per its `defer` recommendation below. — **2026-12-24 (issue #858):**
`DR 0031` is a further `Proposed` record, listed below: a feasibility study and
go/no-go whose Step 2 is filed (#913, #914) and not started.

## How to read it

* One line per still-`Proposed` decision record and per unratified row.
  `Status today` is read from the record's own `Status:` line.
* `Recommendation` is advice to the keys, never a decision. It is one of:
  **ratify** (bind as written), **amend first** (a dated note or edit is
  needed before it can be bound as written), **defer** (leave `Proposed` past
  2027-01-18; the deferral is then written into the record itself, per the
  deadline-discipline rule in `CLAUDE.md`).
* `scripts/check_ratification_batch.py` (in `npm run lint`) fails when a
  decision record cited by number in `rtl/` or `src/` is neither `Ratified`
  nor listed below, when any `Proposed` record is missing from the table, or
  when a recommendation is not one of the three words above.
  *Dated note 2026-12-25 (issue #954):* the worksheet-completeness lint rules
  above were retired after the 2026-12-12 execution of Batch 2 in
  [`decision-records/0028-second-two-key-ratification-act.md`](decision-records/0028-second-two-key-ratification-act.md)
  (operator ruling 2026-12-24, option `reduce`). `scripts/check_ratification_batch.py`
  remains active in `npm run lint` to enforce that every decision record cited
  in `rtl/*.v` or `src/*.v` exists and is `Ratified` (and prints still-`Proposed`
  uncited records on stdout); this worksheet stays intact as the historical
  record DR 0028 cites, and current `Proposed` records are indexed in
  [`decision-records/README.md`](decision-records/README.md).

## Decision records

| Item | Status today | Shipped design depends on it | Last dated note | Open blockers | Recommendation |
|---|---|---|---|---|---|
| DR 0011 | Proposed baseline 2026-10-09 | Nothing shipped: hand-counted current-ISA USB-LS and 10BASE-T baselines carrying no verdict (ratified DR 0015 carries the stretch-protocol verdicts and Low-Speed USB 1.1 TX evidence). Explicitly deferred past 2027-01-18 in its 2026-12-12 dated note | 2026-12-12 (issue #299 deferral note) | none | defer |
| DR 0029 | Proposed 2026-12-24 | Nothing in the RTL. 10BASE-T transmit firmware only; replaces DR 0015's deferral of 10BASE-T TX | none | A routed-netlist run | amend first |
| DR 0030 | Proposed 2026-12-24 | Nothing shipped: the emulator pin map and flash layout of epic #862 (issue #865) -- firmware, a layout manifest and the checker's fifth result. No RTL, ISA or ratified text changes; it binds #866, #867, #868 and #870, none of which exists yet | 2026-12-24 (issue #865) | the supervisor (#866) and the classifiers (#867, #868) that will run on this map | defer |
| DR 0031 | Proposed 2026-12-24 | Nothing shipped: cycle budgets counted from assembled sketches and a go/no-go for low-speed USB receive on the four-engine ISA. Step 2 (#913 receive-only, #914 enumeration) is filed and not started; DR 0015's deferral stands until #913's own record | 2026-12-24 (issue #858) | The CRC field gate is unassembled and must fit §5.4's 27-cycle packet-end drain bound (estimated 26; #913); E2's request path is unwritten and the turnaround has not run on the RTL (#914) | amend first |
| DR 0032 | Proposed 2026-12-24 | Nothing in `rtl/` or `src/`. Trade-off record for v1 control-plane silicon reuse (`Engine 0` + `boot_rom.asm` + reset-latched 2-wire shift) and deferred post-submission v2 out-of-band 2-wire hot-swap loader (#946, `loom:frozen`) | none | None for v1 (binds no target-spec row); before v2 is costed, synthesis of its loader to replace the `~650`–`1,000` NAND2-equivalent hand count (#946) | amend first |

DRs 0001–0005, 0007, 0008, 0010, 0012–0018, 0020–0027 are `Ratified` (every
decision record cited anywhere in `rtl/` or `src/` is `Ratified`). DRs 0006,
0009 and 0028 are `Recorded` (a finding and two act records, not decisions) and
need no key. DR 0019 does not exist in `spec/decision-records/`.

## Rows

All fourteen rows of `spec/target-spec.md` are now ratified as binding targets
(rows 1–12 by DR 0009 / PR #242, with row 7's 8x4 allocation bound by DR 0026 /
PR #483; rows 13 and 14, plus row 6's DR 0013 clause, by DR 0028 on the Release
`S.3` carrying pull request). Zero unratified rows remain.
