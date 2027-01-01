#!/usr/bin/env bash
# scripts/signoff-report.sh -- the single entry point for rendering this
# block's `klt signoff` tier-verdict report (issue #16).
#
# Runs the pinned invocation
#
#   klt signoff --manifest manifests/sg13cmos5l-protocol-emulator.json \
#               --format json
#
# from the repo root (evidence paths inside the manifest are cwd-relative,
# so the runner -- not the caller -- owns the working directory). The
# rendered report is the verdict of record for this block's T1 state once
# committed as an evidence record under
# verification/records/signoff-baseline/ (see manifests/README.md).
#
# It does NOT gate on a klt version. Until 2026-11-14 it refused to run
# unless `klt version --format json`'s git_commit equalled
# `layout/toolchain.json`'s `klt_last_verified_commit`; the 2026-11-09
# operator ruling (2AMLogic/2am#7038) retired both the repo-level pin and
# that check -- a record keeps the version that produced it, and signoff
# stops checking a record against a repo pin (issue #371). The grading
# build's full identity is printed to stderr and travels in the rendered
# report's build block instead.
#
# The provisioned `klt` bundles all eleven T1 items in
# `docs/design-evidence-tiers.md`. Issue #52 retired the vendored copy and
# the `--tiers-doc` override once the bundled checklist included item 11.
# See "The vendored tiers doc" in manifests/README.md for the history.
#
# Store-held evidence (issue #1140). When the block manifest cites evidence
# by `artifact:` URI -- a routed GDS or DRC report held in the artifact
# store, with only its manifest in git -- every klt invocation above gains
# one `--artifact-manifest PATH` per store manifest that names a cited URI
# (scripts/check_artifact_manifests.py --cited-by). A manifest citing no URI
# is graded exactly as before, argument for argument. With a URI cited there
# are two gradings, and neither is ever skipped:
#
#   store access ($KLT_ARTIFACT_BROKER set): klt fetches each cited object
#     through the broker, verifies its sha256 and size, and grades it. The
#     report of record is the record's `signoff-report.json`; --check-latest
#     compares against it, so a changed verdict, a report bound to another
#     layout or an object the store cannot serve fails the check. A broker
#     render also fails before publication if any item is unavailable.
#   no broker (hosted CI, or --no-broker): the bytes cannot be read, and klt
#     grades each store-held item `unmet` / `artifact_unavailable` -- never
#     met. That grading is compared against the record's
#     `signoff-report.offline.json`, rendered the same way when the record
#     was minted. Every item is still graded and compared; the store-held
#     ones are reported as NOT verified from bytes here. A record without an
#     offline report fails: a grade that cannot be performed is not a pass.
#     The two committed reports must also agree on every item that is not
#     store-held, so the report of record cannot say more about tracked
#     evidence than the one checked here. The offline grading does not carry
#     a store-held citation's `content_hash` pin (klt reads it out of the
#     bytes), so the pin is bound here instead: each `artifact:` URI the
#     manifest cites must carry the pin the report of record graded it
#     against. A manifest re-pointed at another layout fails on a host with
#     no broker too. Both modes require a report of record with no unavailable
#     items and a matching pin for each cited artifact file. Use --no-broker
#     explicitly to write an offline report when minting a record.
#
# Exit codes:
#   0  Report rendered (klt exitted 0 = every item met, or 3 = at least one
#      unmet -- see manifests/README.md's "Exit-code semantics" for why an
#      all-unmet render is the normal gap state, not an error). With
#      --check-latest there is ONE grading pass (issue #779): `klt signoff
#      --check` re-grades the manifest and its JSON envelope carries that
#      grading as `fresh`, so that report is the render (stdout, --out, and
#      --diff-vs's fresh side) -- the JSON is the report the grader actually
#      compared, serialized as klt serializes a standalone render. The
#      latest committed record also still reproduces
#      (`klt signoff --check` reported status "match" -- the grader found
#      that the graded fields matched, so the
#      same pinned commit verifies from any provisioning
#      route; klayout-tools #2249/#2258). An envelope without `fresh` (an
#      older klt) falls back to the standalone render, and so does a failed
#      check when --out asked for a file (the requested report is written
#      even then, unless the broker grade is incomplete). A newer klt may additionally
#      report non-graded checklist movement in the same check envelope
#      (optional doc_drift / doc_drift_fields keys, issue #502); the runner
#      prints every supplied entry on stderr and STILL exits 0 -- that
#      movement grades nothing. With --diff-vs: the movement comparison
#      between two saved reports also ran (exit 0 whether non-graded
#      fields moved or matched -- movement is information, not a gate).
#   1  Real failure: klt missing / `signoff` missing from its subcommand
#      list; klt exitted 1 or 2 (usage or
#      error); no signoff-baseline record committed; --check-latest
#      found a drift (`klt signoff --check` exitted 3, status "drifted":
#      a graded field outside the build block -- item status/reason,
#      citation hash, t1_met_count, ... -- moved since the committed
#      report; the exact "fails rather than rotting" case that check
#      exists for). Documentation (non-graded, issue #502) movement never
#      trips this on its own -- klt exits 3 only when a graded field moved;
#      the documentation entries print alongside the graded ones. Also 1:
#      --diff-vs could not resolve its baseline (no such record ID / file)
#      or the comparison could not run (unreadable baseline, invalid JSON
#      -- see the usage block for the mode's exit-0-whether-moved-or-matched
#      rule). NOTE the exit-code trap: 3 means OPPOSITE things in
#      the two modes -- render mode's 3 is the normal all-unmet gap state
#      mapped to success above, but --check mode's 3 is DRIFT and a hard
#      failure. The two mappings are kept separate below on purpose.
#
# Usage:
#   scripts/signoff-report.sh                 # render to stdout (JSON)
#   scripts/signoff-report.sh --out FILE     # write the JSON report to FILE
#   scripts/signoff-report.sh --no-broker ...  # grade as a host with no
#                                            # artifact broker does (hosted
#                                            # CI): with --out, render the
#                                            # record's offline report;
#                                            # with --check-latest, verify
#                                            # it. No effect unless the
#                                            # manifest cites store-held
#                                            # evidence.
#   scripts/signoff-report.sh --check-latest # verify the latest evidence
#                                            # record's committed artifact
#                                            # via `klt signoff --check`
#                                            # (the grader's own comparison,
#                                            # not a byte-compare) and print
#                                            # the report that same check
#                                            # graded -- one grading pass
#   scripts/signoff-report.sh --diff-vs [X]  # render, then print the
#                                            # NON-GRADED movement (tiers
#                                            # doc hash, item text/notes,
#                                            # added/removed items) between
#                                            # the fresh render and a
#                                            # committed report (see below)
#                                            # via scripts/
#                                            # signoff_movement_diff.py.
#                                            # X is optional: a record ID
#                                            # (uses the artifact linked
#                                            # by the selected record,
#                                            # including shared reports)
#                                            # or a report JSON path; with
#                                            # no X, the same artifact
#                                            # --check-latest selects (the
#                                            # latest record). Movement is
#                                            # information, not a gate:
#                                            # exit 0 whether fields moved
#                                            # or matched. With --diff-vs
#                                            # the comparison IS the stdout
#                                            # product (the JSON render is
#                                            # suppressed unless --out
#                                            # names a file); pair
#                                            # `--out FILE --diff-vs` to
#                                            # mint an artifact and see its
#                                            # movement in one run. The output
#                                            # must differ from any baseline. With
#                                            # --check-latest too, the gate
#                                            # runs first and a drift still
#                                            # exits 1 before the movement
#                                            # is printed.
#
# klt resolution: `klt` from $PATH unless $KLT_BIN names another binary
# (used by environments that provision the pinned klt in an isolated
# `uv tool` dir). Provisioning the pin is scripts/setup-env.sh's job; this
# script deliberately does not install anything.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$REPO_ROOT"

MANIFEST="manifests/sg13cmos5l-protocol-emulator.json"
BASELINE_DIR="verification/records/signoff-baseline"
RECORDS_GLOB="$BASELINE_DIR/records/*.md"

OUT=""
CHECK_LATEST=0
DIFF_VS=0
DIFF_VS_TARGET=""
NO_BROKER=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --no-broker)
      NO_BROKER=1; shift ;;
    --out)
      [[ $# -ge 2 ]] || { echo "error: --out requires a value" >&2; exit 1; }
      OUT="$2"; shift 2 ;;
    --check-latest)
      CHECK_LATEST=1; shift ;;
    --diff-vs)
      # Optional value: a record ID or a report JSON path. Taken only when
      # the next argument exists and does not look like a flag, so
      # `--diff-vs --out F` parses as diff-vs(default) + --out F.
      DIFF_VS=1
      if [[ $# -ge 2 && "$2" != -* ]]; then DIFF_VS_TARGET="$2"; shift 2; else shift; fi ;;
    -h|--help)
      sed -n '1d; /^$/q; p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *)
      echo "error: unknown argument '$1' (see --help)" >&2; exit 1 ;;
  esac
done

KLT_BIN="${KLT_BIN:-klt}"

if ! command -v "$KLT_BIN" >/dev/null 2>&1; then
  echo "error: '$KLT_BIN' not found on \$PATH. Provision the pinned klt first: ./scripts/setup-env.sh" >&2
  exit 1
fi

# --- producer identity: RECORDED, not asserted (issue #371) ---
# This used to be a gate: it read `klt_last_verified_commit` from
# layout/toolchain.json and exitted 1 unless `klt version --format json`'s
# git_commit matched it exactly. The 2026-11-09 operator ruling
# (2AMLogic/2am#7038) retires that check along with the per-repo pin -- rule 2
# is that an evidence record keeps the klayout-tools version that produced it,
# and signoff stops checking that a record matches a repo pin. So the grading
# build's identity is now REPORTED here (and carried into the rendered
# report's own build block, which `klt signoff --check` excludes from the
# comparison) rather than used to refuse the run. A release that actually
# moves a graded field is still caught -- by --check-latest's drift
# comparison, which names the field, instead of by a version mismatch that
# pre-empted it.
if ! command -v python3 >/dev/null 2>&1; then
  echo "error: python3 required to read '$KLT_BIN version --format json'" >&2
  exit 1
fi
GRADER_ID="$(python3 -c "
import json, subprocess, sys
out = subprocess.run(['$KLT_BIN', 'version', '--format', 'json'], capture_output=True, text=True)
try:
    doc = json.loads(out.stdout)
except Exception:
    sys.exit(1)
print('version {} (git_commit {}, tag {}, is_release {}, grading_ruleset_id {})'.format(
    doc.get('version', '?'),
    doc.get('git_commit', '?'),
    doc.get('git_tag') or 'none',
    doc.get('is_release', '?'),
    doc.get('grading_ruleset_id', '?'),
))
")" || { echo "error: could not read '$KLT_BIN version --format json'" >&2; exit 1; }
echo "-- grading klt: $GRADER_ID" >&2

# --- capability check: this script's own lookup of the `signoff` verb ---
if ! "$KLT_BIN" --help 2>&1 | grep -q "signoff"; then
  echo "error: '$KLT_BIN' does not list a 'signoff' subcommand (the provisioned build is missing the verb this script needs). Provisioned build: $GRADER_ID" >&2
  exit 1
fi

# --- store-held evidence (issue #1140) ---
# STORE_MODE is `tracked` (nothing cited by artifact: URI -- the invocation is
# unchanged), `store` (cited, and the broker is configured) or `offline`
# (cited, and no broker here or --no-broker). See the header.
STORE_ARGS=()
STORE_MODE="tracked"
if [[ -f "$MANIFEST" ]]; then
  if ! STORE_MANIFESTS="$(python3 "$SCRIPT_DIR/check_artifact_manifests.py" --cited-by "$MANIFEST")"; then
    echo "error: $MANIFEST cites store-held evidence that no committed manifest under manifests/artifacts/ names (see above); it cannot be graded." >&2
    exit 1
  fi
  if [[ -n "$STORE_MANIFESTS" ]]; then
    while IFS= read -r store_manifest; do
      STORE_ARGS+=(--artifact-manifest "$store_manifest")
    done <<<"$STORE_MANIFESTS"
    if [[ "$NO_BROKER" -eq 0 && -n "${KLT_ARTIFACT_BROKER:-}" ]]; then
      STORE_MODE="store"
      echo "-- store-held evidence: grading through the artifact broker ($(( ${#STORE_ARGS[@]} / 2 )) manifest(s)); each cited object is fetched and sha256-verified before it is read" >&2
    else
      STORE_MODE="offline"
      if [[ "$NO_BROKER" -eq 0 && "$CHECK_LATEST" -eq 0 && -n "$OUT" ]]; then
        echo "error: writing a report of record requires KLT_ARTIFACT_BROKER. Use --no-broker --out FILE to render the offline report." >&2
        exit 1
      fi
      echo "-- store-held evidence: no artifact broker here; store-held items grade unmet/artifact_unavailable and are NOT verified from bytes by this run. Replay them on a worker with store access: scripts/signoff-report.sh --check-latest" >&2
    fi
  fi
fi

# Every grading call goes through here, so the store manifests and the
# broker setting are the same for the check and for the standalone render.
klt_signoff() {
  if [[ "$STORE_MODE" == "offline" ]]; then
    env -u KLT_ARTIFACT_BROKER "$KLT_BIN" signoff "$@" ${STORE_ARGS[@]+"${STORE_ARGS[@]}"}
  else
    "$KLT_BIN" signoff "$@" ${STORE_ARGS[@]+"${STORE_ARGS[@]}"}
  fi
}

# --- grade ---
# Two klt invocations can produce the report: the standalone render below,
# and `klt signoff --check`, which re-grades the manifest and carries that
# grading in its JSON envelope as `fresh` (issue #779). A --check-latest run
# grades ONCE: the check's own report is the render, so the JSON printed or
# written is the report the grader actually compared. The standalone render
# serves the modes that run no check, an older envelope without `fresh`, and
# a failed check when --out still asked for a file.
FRESH="$(mktemp)"
CHECK_OUT=""
trap 'rm -f "$FRESH" ${CHECK_OUT:+"$CHECK_OUT"}' EXIT

render_fresh() {
  set +e
  klt_signoff --manifest "$MANIFEST" --format json >"$FRESH"
  KLT_RC=$?
  set -e

  case "$KLT_RC" in
    0|3) ;; # rendered; the tier/status payload itself is the verdict (3 = at least one unmet)
    1|2)
      echo "error: klt signoff exitted $KLT_RC (see stderr above or manifests/README.md's exit-code table)." >&2
      exit 1 ;;
    *)
      echo "error: klt signoff exitted $KLT_RC (unknown)." >&2
      exit 1 ;;
  esac
}

# Write the check envelope's `fresh` report to $2 exactly as klt writes a
# standalone render: two-space indent, ASCII escapes, key order kept and a
# trailing newline (byte-identical to the standalone render on klt 0.10.0).
# Fails when the envelope is unreadable or carries no report.
extract_fresh() {
  python3 - "$1" "$2" <<'PYFRESH'
import json, sys
try:
    with open(sys.argv[1]) as f:
        envelope = json.load(f)
except (OSError, ValueError):
    sys.exit(1)
fresh = envelope.get("fresh")
if not isinstance(fresh, dict):
    sys.exit(1)
with open(sys.argv[2], "w") as f:
    f.write(json.dumps(fresh, indent=2) + "\n")
PYFRESH
}

# Older records use a code span for the artifact directory or report. Newer
# records use a Markdown link; several records can share one rendered report.
resolve_record_report() {
  local id="$1" record="$BASELINE_DIR/records/$1.md"
  local id_pattern='[0-9]{8}-[0-9]{6}-[0-9a-f]{7,40}'
  if [[ ! "$id" =~ ^${id_pattern}$ || ! -f "$record" ]]; then
    echo "error: no signoff-baseline record for '$id'." >&2
    return 1
  fi
  local links report artifact_id="$id" artifact_pattern="artifacts/($id_pattern)/"
  links="$(awk '/^- \*\*/ { in_links = /^- \*\*Links\*\*:/ } in_links' "$record")"
  # Prefer the explicit report wherever it appears in Links. Older records
  # can name just the artifact directory in a code span.
  if [[ "$links" =~ ${artifact_pattern}signoff-report\.json || "$links" =~ ${artifact_pattern}\` ]]; then
    artifact_id="${BASH_REMATCH[1]}"
  fi
  report="$BASELINE_DIR/artifacts/$artifact_id/signoff-report.json"
  if [[ ! -f "$report" ]]; then
    echo "error: record $id has no report artifact at $report." >&2
    return 1
  fi
  printf '%s\n' "$report"
}

# A matching pair of unavailable grades proves nothing. Check the broker
# report on its own, even on an offline host, before allowing differences
# between that report and its optional offline companion. Apply the same
# checks to a new broker render before publishing it.
validate_store_report() {
  python3 - "$MANIFEST" "$1" "${2:-}" <<'PYREPORT' >&2
import json, sys

manifest, report, companion = sys.argv[1:]

def load(path):
    with open(path) as f:
        return json.load(f)

def rows(path):
    result = {}
    for item in load(path)["items"]:
        key = (item["tier"], item["id"], item.get("partition"))
        if key in result:
            raise ValueError(f"{path} repeats {key}")
        result[key] = item
    return result

def pins(node):
    """The stored files and their layout pins, including detail.cited_evidence."""
    if isinstance(node, dict):
        ref = node.get("file")
        if isinstance(ref, str) and ref.startswith("artifact:"):
            yield ref, node.get("content_hash")
        for value in node.values():
            if isinstance(value, (dict, list)):
                yield from pins(value)
    elif isinstance(node, list):
        for value in node:
            yield from pins(value)
    elif isinstance(node, str) and node.startswith("artifact:"):
        yield node, None  # bare file citation without a pin

def compare_offline(store, offline):
    if store.keys() != offline.keys():
        yield "the two reports list different items"
    held = False
    for key, item in offline.items():
        if item.get("reason") == "artifact_unavailable":
            held = True
        elif key in store:
            for field in ("status", "reason", "citation"):
                if store[key].get(field) != item.get(field):
                    yield (f"{key[0]} item {key[1]}: `{field}` differs between the two reports, "
                           "and the item is not store-held")
    if not held:
        yield "the offline report has no store-held (artifact_unavailable) item, yet the manifest cites stored evidence"

try:
    store = rows(report)
    problems = [
        f"{tier} item {item_id}: artifact_unavailable in the broker report"
        for (tier, item_id, _), item in store.items()
        if item.get("reason") == "artifact_unavailable"
    ]
    graded = {}
    for item in store.values():
        for uri, pin in pins(item):
            if isinstance(pin, str) and pin:
                graded.setdefault((str(item["id"]), uri), set()).add(pin)
    for item_id, evidence in load(manifest)["evidence"].items():
        for uri, pin in pins(evidence):
            quoted = graded.get((item_id, uri))
            if not pin:
                problems.append(f"{manifest} cites {uri} without a content_hash pin")
            elif not quoted:
                problems.append(f"item {item_id}: the report of record does not quote {uri} with a content_hash pin")
            elif pin not in quoted:
                problems.append(f"{manifest} pins {uri} to {pin}, but the report of record graded it "
                                f"against {', '.join(sorted(quoted))} -- a different layout")
    if companion:
        problems.extend(compare_offline(store, rows(companion)))
except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
    sys.exit(f"error: cannot validate store-held evidence ({exc})")
for problem in problems:
    print(f"error: {report}: {problem}")
sys.exit(1 if problems else 0)
PYREPORT
}

if [[ "$CHECK_LATEST" -eq 1 || ( "$DIFF_VS" -eq 1 && -z "$DIFF_VS_TARGET" ) ]]; then
  LATEST="$(git ls-files -- "$RECORDS_GLOB" | sort | tail -1)"
  if [[ -z "$LATEST" ]]; then
    echo "error: no signoff-baseline evidence record committed under $BASELINE_DIR." >&2
    exit 1
  fi
  RECORD_ID="$(basename "$LATEST" .md)"
  REPORT_OF_RECORD="$(resolve_record_report "$RECORD_ID")"
  COMMITTED="$REPORT_OF_RECORD"
  OFFLINE_REPORT=""
  if [[ "$STORE_MODE" == "offline" ]]; then
    # The offline report sits beside the report of record. Without it there
    # is nothing this host can verify, and that is a failure, not a skip.
    OFFLINE_REPORT="${REPORT_OF_RECORD%.json}.offline.json"
    COMMITTED="$OFFLINE_REPORT"
    if [[ -z "$(git ls-files -- "$COMMITTED")" || ! -f "$COMMITTED" ]]; then
      echo "error: the manifest cites store-held evidence and there is no artifact broker here, but record $RECORD_ID has no committed offline report ($COMMITTED)." >&2
      echo "  A grade that cannot be performed is not a pass. Mint the record on a worker with" >&2
      echo "  store access with both reports: scripts/signoff-report.sh --out signoff-report.json" >&2
      echo "  and scripts/signoff-report.sh --no-broker --out signoff-report.offline.json." >&2
      exit 1
    fi
  fi
  if [[ "$STORE_MODE" != "tracked" ]]; then
    if ! validate_store_report "$REPORT_OF_RECORD" "$OFFLINE_REPORT"; then
      echo "error: record $RECORD_ID needs a graded report with matching pins. Re-mint on a worker with store access." >&2
      exit 1
    fi
  fi
fi

# --- check ---
# The grader's own comparison (klt signoff --check, klayout-tools #2258):
# re-grades the manifest and diffs the fresh result against the committed
# report EXCLUDING the build-identity block, so two legitimate installs of
# the same pinned commit -- one clean-tree, one whose build stamped .dirty
# -- both verify (the byte-compare this replaces failed on exactly that
# provisioning-route difference, #2249). Exit-code trap: under --check,
# klt's 0 = "match", 3 = "drifted" (a graded field outside build moved),
# 1/2 = missing/unparseable committed report or real error. The render
# mode's `0|3) ;;` mapping in render_fresh MUST NOT be reused here:
# --check's 3 is drift, a hard failure -- mapping it to success would leave
# this gate permanently green and blind to the manifest rot it exists to
# catch.
#
# The check is the grading pass (issue #779): on 0 and 3 its envelope
# carries the re-graded report as `fresh`, which becomes $FRESH, so what
# this script prints or writes is the report the grader compared, and the
# standalone render below stays unused. The diagnostics and the exit code
# are decided further down, after --out is served.
CHECK_RC=""
FRESH_FROM_CHECK=0
if [[ "$CHECK_LATEST" -eq 1 ]]; then
  CHECK_OUT="$(mktemp)"
  set +e
  klt_signoff --manifest "$MANIFEST" --format json \
    --check "$COMMITTED" >"$CHECK_OUT"
  CHECK_RC=$?
  set -e
  if [[ "$CHECK_RC" -eq 0 || "$CHECK_RC" -eq 3 ]] && extract_fresh "$CHECK_OUT" "$FRESH"; then
    FRESH_FROM_CHECK=1
    echo "klt signoff --check re-graded the manifest (exit $CHECK_RC; grader: $GRADER_ID); its fresh report replaces the standalone render" >&2
  fi
fi

if [[ "$DIFF_VS" -eq 1 ]]; then
  if [[ -z "$DIFF_VS_TARGET" ]]; then
    BASELINE="$COMMITTED"
    BASELINE_LABEL="latest record $RECORD_ID"
  elif [[ -f "$DIFF_VS_TARGET" ]]; then
    BASELINE="$DIFF_VS_TARGET"
    BASELINE_LABEL="$DIFF_VS_TARGET"
  else
    BASELINE="$(resolve_record_report "$DIFF_VS_TARGET")"
    BASELINE_LABEL="record $DIFF_VS_TARGET"
  fi
fi

# The standalone render serves every run without --check-latest, and under
# it a check that carried no `fresh` report while the report is still
# wanted: for --out whatever the check said (the requested report is written
# even when the check fails), or for stdout / --diff-vs when the check
# matched. A failed check with no report and no --out needs no render.
if [[ "$CHECK_LATEST" -eq 0 || -n "$OUT" || "$CHECK_RC" -eq 0 ]]; then
  if [[ "$FRESH_FROM_CHECK" -eq 0 ]]; then
    render_fresh
  fi
  # Both a standalone render and a check's fresh report can supply --out.
  if [[ "$STORE_MODE" == "store" ]]; then
    validate_store_report "$FRESH"
  fi
  if [[ "$FRESH_FROM_CHECK" -eq 0 ]]; then
    echo "klt signoff rendered OK (exit $KLT_RC; grader: $GRADER_ID)" >&2
  fi
fi

if [[ -n "$OUT" ]]; then
  if [[ "$OUT" -ef "${COMMITTED:-}" || "$OUT" -ef "${BASELINE:-}" || "$OUT" -ef "${REPORT_OF_RECORD:-}" ]]; then
    echo "error: --out '$OUT' refers to a comparison input. Choose a different output file." >&2
    exit 1
  fi
  if [[ -d "$OUT" ]]; then
    echo "error: --out requires a file, got directory '$OUT'." >&2
    exit 1
  fi
  cp "$FRESH" "$OUT"
fi

if [[ "$CHECK_LATEST" -eq 1 ]]; then
  # Non-graded checklist movement rides in the same envelope (issue #502):
  # klt builds emit it as two OPTIONAL keys, doc_drift (bool) and
  # doc_drift_fields (list of {field, committed, fresh} -- measured on
  # 0.9.2.dev111+g978f7464fae1 and 0.9.3.dev2366+g5dc34289aca1, 2026-11-20;
  # an older envelope simply lacks the keys, and layout/toolchain.json's
  # bare `klayout-tools` requirement means the runner meets them whenever
  # the current release carries them). The movement is NOT graded -- check
  # still exits 0 on it alone -- so it must not move the gate's exit code;
  # but "no drift" printed over an envelope that says doc_drift: true would
  # be a lie. Both branches below therefore surface every supplied entry on
  # stderr, clearly identified ("checklist wording moved:") with the same
  # committed=/fresh= field formatter as the graded drift.
  render_doc_drift() {
    python3 - "$1" <<'PYDOC' || true
import json, sys
with open(sys.argv[1]) as f:
    envelope = json.load(f)
fields = envelope.get("doc_drift_fields") or []
for d in fields:
    print(f"  checklist wording moved: {d.get('field')}: committed={d.get('committed')!r} fresh={d.get('fresh')!r}")
if envelope.get("doc_drift") and not fields:
    print("  checklist wording moved: grader set doc_drift but supplied no field details")
PYDOC
  }
  case "$CHECK_RC" in
    0)
      DOC_DRIFT="$(render_doc_drift "$CHECK_OUT")"
      if [[ -n "$DOC_DRIFT" ]]; then
        echo "graded fields match the latest committed record ($RECORD_ID) -- no graded drift, but this klt reports checklist wording movement (klt signoff --check: status match with doc_drift; not graded, so the gate stays green; grader build identity excluded from the comparison):" >&2
        printf '%s\n' "$DOC_DRIFT" >&2
      else
        echo "report matches the latest committed record ($RECORD_ID) -- no drift (klt signoff --check: status match; grader build identity excluded from the comparison)." >&2
      fi
      ;;
    3)
      echo "error: the committed signoff report no longer reproduces (klt signoff --check: status drifted, artifact $COMMITTED)." >&2
      echo "  A graded field outside the build block changed without a fresh" >&2
      echo "  signoff-baseline record. Merge or rebase onto the current origin/main" >&2
      echo "  first (a base merge that moves a hashed input stales leaves minted" >&2
      echo "  against the pre-merge base), then re-render with" >&2
      echo "  scripts/signoff-report.sh --out FILE." >&2
      echo "  When hashed inputs made interchangeable live leaves stale, mint once:" >&2
      echo "    python3 verification/remint_records.py --collapse signoff-baseline" >&2
      echo "  (one record for all stale live leaves, never one successor per leaf)." >&2
      echo "  When no tracked input hash changed (grader-only drift), --collapse" >&2
      echo "  mints nothing; follow the field-by-field procedure in manifests/README.md" >&2
      echo "  (issue #482): inspect the drifted: lines, investigate any changed item" >&2
      echo "  status or reason instead of re-minting over a finding, and re-mint the" >&2
      echo "  baseline only for pure report-shape additions." >&2
      python3 - "$CHECK_OUT" <<'PYDRIFT' >&2 || true
import json, sys
with open(sys.argv[1]) as f:
    envelope = json.load(f)
for d in envelope.get("drift", []):
    print(f"  drifted: {d.get('field')}: committed={d.get('committed')!r} fresh={d.get('fresh')!r}")
PYDRIFT
      render_doc_drift "$CHECK_OUT" >&2
      rm -f "$CHECK_OUT"
      exit 1
      ;;
    *)
      echo "error: klt signoff --check exitted $CHECK_RC (missing/unparseable committed report, or a real error -- see stderr above)." >&2
      rm -f "$CHECK_OUT"
      exit 1
      ;;
  esac
  rm -f "$CHECK_OUT"
fi

if [[ "$DIFF_VS" -eq 1 ]]; then
  # Some klt versions report wording changes in doc_drift_fields. The check
  # status depends on graded fields. --diff-vs reads both reports directly
  # and prints checklist movement regardless of the grader version.
  if ! python3 "$SCRIPT_DIR/signoff_movement_diff.py" "$BASELINE" "$FRESH"; then
    echo "error: movement comparison against $BASELINE_LABEL could not run (see the diagnostic above)." >&2
    exit 1
  fi
  echo "movement comparison vs $BASELINE_LABEL printed above (--diff-vs: informational, not a gate)" >&2
fi

if [[ -z "$OUT" && "$DIFF_VS" -eq 0 ]]; then
  cat "$FRESH"
fi
