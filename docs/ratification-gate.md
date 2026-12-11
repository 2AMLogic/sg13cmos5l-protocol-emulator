# The ratification gate

**This document is authoritative for what the gate checks.** If
`scripts/check_ratification_gate.py` and this file ever disagree, that is a
defect in the script. The requirement it enforces is stated in
[`spec/README.md`](../spec/README.md) § "How ratification works here" and in
[`spec/decision-records/0004-target-spec-ratification.md`](../spec/decision-records/0004-target-spec-ratification.md)
§ "The binding process"; **the documented mechanism and the enforced
mechanism must name the same thing**, which is why the release signal is
described identically in all three places.

## Why it exists

The two-key (`RATIFY-KEY`) mechanism was described in prose and enforced by
nothing.
[`spec/decision-records/0006-two-key-ratification-never-ran.md`](../spec/decision-records/0006-two-key-ratification-never-ran.md)
records what that cost: PR #29 flipped five `Status:` lines to `Ratified` and
merged with **zero** pull-request reviews of any kind — 4 minutes 37 seconds
after a sweep posted a correct, specific, numbered stand-down on the PR
itself. Two things independently failed to stop it:

1. **`loom:auto-merge-ok` is an override, not a precondition.** Both
   `spec/README.md` and DR 0004 named that label as the second key-holder's
   release signal, but in the surrounding pipeline it *releases a merge-risk
   hold*. A PR with no hold merges on the normal path, so the label's
   **absence** blocked nothing. The release signal is now named as what the
   mechanism always said the act was: **the two reviews themselves**.
2. **The stand-down was a PR comment.** Nothing mechanical reads a comment,
   and a later pipeline pass re-entering at Merge had no durable state saying
   a previous pass had deferred. A failing status check is durable, survives
   re-entry, and cannot be re-derived away by a fresh read of the same diff.

Adding more prose could not fix this: the prose was already correct and
already specific. The fix has to be something a merge can fail on.

## What counts as a flip

The gate acts on a **flip**, not on "a change to `spec/`". A flip is a file
matching `spec/**/*.md` whose `Status:` line asserts ratification in the PR's
head tree but did **not** in the merge-base tree.

* A file's status assertion is read from **start-of-line `Status:`** lines
  only. Markdown emphasis (`**`, `_`, backticks) is stripped and the value is
  cut at the first delimiter (`—`, `--`, `(`, `.`, `,`, `;`, `:`), so
  `Status: **Ratified 2026-09-27** — two RATIFY-KEY reviews on PR #99` reads
  as `ratified`, and `Status: **PROPOSED — not ratified.**` reads as
  `proposed`. A quoted line (`> Status: …`, the append-only preserved-verbatim
  blocks DR 0004 and DR 0006 use) is not a start-of-line `Status:` line and is
  ignored, by design.
* A value asserts ratification when it leads with `ratified` or `in force`
  and is not negated (`not ratified`, `never ratified`, `unratified`).
* Because the comparison is **base state vs. head state per file**, these are
  *not* flips and are not gated: editing a `Proposed` record, reflowing or
  amending prose on an already-`Ratified` line, and reconciling a line *away*
  from `Ratified` (DR 0006's own repair shape). A **new file born `Ratified`**
  *is* a flip.
* A `Status: Ratified` line outside `spec/` is out of scope.

The documented status vocabulary is `DRAFT` / `Proposed` / `Ratified` /
`Recorded` (`spec/README.md` § "Status vocabulary"). The gate's self-test
asserts that every real `Status:` line under `spec/` still parses into that
vocabulary, so a new, undocumented status word is a test failure rather than
a silent hole.

## What the gate requires when a flip is present

All of the following, evaluated against the carrying PR's
`/pulls/<N>/reviews` and trusted `/issues/<N>/comments`:

| # | Requirement |
|---|---|
| 1 | At least one `<!-- RATIFY-KEY: ee … -->` marker **and** at least one `<!-- RATIFY-KEY: market … -->` marker, each in a non-`DISMISSED` PR review or in a trusted PR comment (`author_association` in `OWNER` / `MEMBER` / `COLLABORATOR` or a registered repository automation app) carrying `sha=<40-hex>` equal to the PR's current head SHA, each well-formed per its skill's § "Output format" grammar — `verdict=`, `block=`, `reviewer=`, `date=` all present, none left as the skill's `<angle-bracket>` placeholder, `date=` ISO-8601. |
| 2 | A **releasing verdict** on each: `ee` must be `approve`; `market` must be `competitive` or `adequate-for-catalog`. `request-changes` / `uncompetitive` / `escalate` is a review that happened, not a release. |
| 3 | The two markers' `reviewer=` values **distinct** (case-insensitively) — two keys means two holders. |
| 4 | **Neither key attributable to the PR or design author**: neither marker's `reviewer=` session may equal the PR author's login or any declared `Design-Author:` trailer in the PR body (and for legacy PR reviews without session-pinned comment `sha=`, the review's forge login may not equal the PR author's login). |
| 5 | The same diff must not modify the gate's own files (`scripts/check_ratification_gate.py`, `scripts/test_check_ratification_gate.py`, `.github/workflows/ratification-gate.yml`, `package.json` — where `npm run lint` invokes the gate). A PR may not ratify and rewrite its own gate in one move. |

Marker grammar comes from the installed key skills (with `sha=<40-hex head>` required on comment-carried markers):

```
<!-- RATIFY-KEY: ee     verdict=<approve|request-changes> block=<repo>#<PR-or-issue> [sha=<40-hex>] reviewer=<agent-id> date=<ISO-8601> -->
<!-- RATIFY-KEY: market verdict=<competitive|adequate-for-catalog|uncompetitive|escalate> block=<repo>#<PR-or-issue> [sha=<40-hex>] reviewer=<agent-id> date=<ISO-8601> -->
```

An untrusted PR comment, or a PR comment without `sha=<current head>` (including historical prose comments that mention `RATIFY-KEY` while disclaiming being one, as noted in DR 0006 § "One false positive to expect"), is ignored and never counts as a key.

### A rejected candidate is not a veto

A forge review list is **append-only**, and requirements 2–4 reject
*candidates*, not PRs. Those two facts together decide how a kind is scored:

* **A kind fails only when it has no usable key at all.** Rejected candidates
  are accumulated per kind and become failures only in that case. Otherwise the
  ordinary review cycle could never release a flip: the ee key-holder posts
  `request-changes`, the author fixes the finding, the same holder posts
  `approve` — and the superseded `request-changes` review is still in
  `/pulls/<N>/reviews`, permanently. The same shape applies on the market side
  (`uncompetitive` → `competitive`). It would also hand a **permanent veto** to
  anyone who can post a review on the PR — the author included — since one junk
  `RATIFY-KEY` review would be enough to make ratification unpassable.
* **Rejected candidates are still reported**, as `NOTE:` lines, so the record
  shows every marker the gate saw and why each was not the key it accepted. A
  failure is never printed for a kind whose key was accepted; the output does
  not contradict itself.
* **A reviewer speaks once per kind.** Only a reviewer's *latest* marker of a
  kind is operative (reviews arrive in chronological order), so a **withdrawn**
  key — `approve` later followed by `request-changes` from the same `reviewer=`
  — stops releasing, rather than being outvoted by its own earlier self.
  Superseding therefore works in both directions, not only the one that
  releases.

Each of these shapes has its own self-test case
(`case_rereview_after_request_changes`,
`case_market_rereview_after_uncompetitive`, `case_decoy_key_cannot_veto`,
`case_withdrawn_approval_does_not_release`).

## What the gate deliberately does not decide

DR 0006 § "Routed, not decided" routes one question to an operator: whether
two agent sessions sharing a single forge identity satisfy *"neither held by
… the design's author"*, or whether **distinct forge principals** are
required. The gate does not pre-empt that ruling. It enforces distinct
`reviewer=` values and non-authorship, and it **prints each key's forge
login** so the record shows it; when both keys share a login it emits a
`NOTE` naming the open question. Once an operator rules that distinct
principals are required, `--require-distinct-principals` (and the same flag
in the workflow step) turns that `NOTE` into a failure with no code change.

## Where it runs

| Surface | Command | Role |
|---|---|---|
| `.github/workflows/ratification-gate.yml`, job **`two-key gate (spec Status flips)`** | `check_ratification_gate.py --pr <N>` | **Authoritative.** Triggers on `pull_request` *and* `pull_request_review` — a key review arrives after the last push, so without the review trigger the gate would never see the reviews that release the PR. Also on `merge_group`: as a required check it must report on the merge queue's trial-merge commits (`--base-sha` from `merge_group.base_sha`, PR number parsed from `merge_group.head_ref`), and there it fails closed — an unresolvable base or PR is a failure, never the local mode's `SKIP`. |
| `npm run lint` → `npm run check:ci` | `test_check_ratification_gate.py`, then `check_ratification_gate.py --base-ref origin/main` | Composable local/CI copy of the same assertion, plus the gate's own self-test. |

The local invocation auto-discovers the PR for the current branch via `gh pr
view`. With a flip present and **no** resolvable PR context (no PR yet, no
`gh` auth) it prints `SKIP` and exits 0 — the unverifiable case is left to
the workflow job, which always has PR context. It never passes a flip it
*could* evaluate.

### The merge-group run has a group-size-1 precondition

The `merge_group` run pairs two scopes that are only guaranteed to coincide
while the merge queue's **maximum group size is 1**: its flips come from the
whole trial-merge tree (`merge_group.base_sha` diffed against the trial-merge
`HEAD`), but the reviews it checks those flips against come from the **one**
PR parsed out of the queue ref (`merge_group.head_ref`). A group of exactly
one PR makes tree and reviews the same change; GitHub's queue batches by
default, so if the operator raises the group size, a batched trial-merge
tree can carry sibling PRs' changes while the ref names only one of them —
and a sibling's flip then fails the group against reviews that say nothing
about it, naming (at best) the wrong PR.

The direction is **fail-closed** — the gate never passes a flip it cannot
attribute — but it can block a PR that is individually fine. The narrow
opposite risk (a false pass) is covered by the **authoritative** per-PR
`pull_request` run: a PR cannot enter the queue until its own gate passes,
so an unratified flip is blocked before it is ever queued; the
`merge_group` run is a second line of defence against batch-interactions,
not the primary gate. Accordingly, the precondition is: **the queue's
maximum group size must stay at 1** (an operator setting, made at rollout).
Raising it requires first teaching the gate to attribute each flip to the
PR that carries it — check the flip is present in the named PR's own diff,
or enumerate the group's entries and demand keys from whichever PR carries
the flip.

## Making it blocking

Branch protection is an operator-only surface — an agent token gets `403
Resource not accessible by integration` on
`repos/:owner/:repo/branches/main/protection`. To make the gate block rather
than merely report, an operator adds the job to `main`'s required status
checks:

```bash
gh api -X PATCH repos/2AMLogic/sg13cmos5l-protocol-emulator/branches/main/protection \
  -F 'required_status_checks[strict]=true' \
  -f 'required_status_checks[checks][][context]=two-key gate (spec Status flips)'
```

Until that is done the gate is a **red check on the PR** plus a failing
`npm run check:ci` — neither of which Judge approves past or Champion merges
past — rather than a forge-level block. That is strictly stronger than the
prose-only state it replaces, and the residual gap is named here rather than
assumed away.

## Known limits, stated rather than hidden

* **It is a textual gate.** A PR that asserts ratification in wording the
  vocabulary does not contain (`Status: **In effect**`) is not detected. The
  mitigation is that the vocabulary is documented and self-tested, not that
  the gate is exhaustive.
* **It does not verify a verdict's substance.** Whether an EE-key `approve`
  was *earned* is the key skill's rubric's job; the gate checks that the act
  happened, by whom, and that it released.
* **A required check gates the merge, not the repository's history.** A
  direct push to `main` bypassing a PR is outside its reach; that is what
  branch protection's "require a pull request" setting is for.
