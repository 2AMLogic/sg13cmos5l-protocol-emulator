#!/usr/bin/env python3
"""Stale-record report and re-mint helper for `verification/records/` (#193).

`check_records.py` fails a *live* record (one no other record supersedes)
whose `provenance.inputs[].content_hash` no longer matches the working tree.
The response is always the same chore: re-run the request that produced the
record and mint a superseding record. This tool automates the bookkeeping and
changes no semantics: freshness is decided by `check_records.check_hash_freshness`'s
own rule (recompute `sha256_of`, compare), and records stay append-only.

Default (report only, touches nothing):

    python3 verification/remint_records.py

prints, per stale live record, each stale input (recorded vs current hash)
and the `verification/request-*.json` file(s) the record hashes as inputs --
the request(s) that produced it. A record that hashes no request file (a
gate-level run, a synthesis baseline, ...) is reported as needing a by-hand
re-mint. Exit 0 if nothing is stale, 1 if something is.

With `--rerun`, for every stale record that names request file(s):

1. runs `klt functional-verification <request> --format json` once per
   distinct request (single-threaded, one at a time);
2. if every request passes, writes a NEW record
   `<experiment>/records/<new-id>.md` plus `artifacts/<new-id>/` (the klt
   envelope and its results XML, absolute paths replaced by `<repo>`/`<home>`; in the XML as
   `&lt;repo&gt;`/`&lt;home&gt;` so it stays well-formed; the XML's run-host
   `hostname` blanked before any digest of it is taken, and the envelope's
   `results_xml` digest recomputed over the published bytes, #789),
   with `supersedes` = the stale record's ID, `git_revision` = HEAD, and every
   input hash recomputed from the tree. The old record is never edited or
   deleted. The new record's prose is the old record's, with the
   `# Record` heading, Record ID, Result, Run configuration, Timestamp / author
   and Supersedes rewritten (Run configuration is generated from this run's
   toolchain and CPU count, never inherited from the predecessor, which may
   describe the worker it ran on, #789), the copied Links block's
   `artifacts/<old-id>/` references
   retargeted to `artifacts/<new-id>/` (#588; inherited `Re-mint of` lineage
   bullets are left byte-identical), and a "Re-mint" note added to Links --
   review it, and edit the Claim if the claim moved, before committing. A
   failing request mints nothing.

`--only EXPERIMENT` restricts to one experiment; `--klt CMD` picks the klt
executable (default `klt`; use `uvx --from klayout-tools==X.Y.Z klt`
quoting as needed).

`--collapse EXPERIMENT` (mutually exclusive with `--rerun`, #472) targets the
interchangeable-leaf experiments (`COLLAPSIBLE_EXPERIMENTS`, currently
`signoff-baseline`): it mints ONE record whose `supersedes` lists every stale
live leaf of the experiment, instead of one successor per leaf, so parallel
branches that each re-mint cannot double the leaf count again. It is
bookkeeping only -- nothing is re-run (those leaves hash no request file;
their experiment is re-run by hand, e.g. `scripts/signoff-report.sh`) -- so
the minted record's **Result**, **Run configuration** and **Design provenance** are `(fill in)`
placeholders that `check_records.py` rejects until the operator who re-ran
the experiment fills them in. Refused for any other experiment, for stale
leaves that hash request files (use `--rerun`), and for leaves whose input
paths, claim or result are not interchangeable.

`--refresh-baseline [--klt CMD]` (#1081, mutually exclusive with the modes
above) is the one command for a full `signoff-baseline` refresh after a
merge or rebase: it mints ONE record whose `supersedes` lists EVERY live
record of that experiment -- stale or not, one leaf or a fork of several,
whose claims, results or input sets need not agree, since the experiment
itself is re-run rather than copied -- from one real render:
`scripts/signoff-report.sh --out FILE` runs once with `KLT_BIN` = the
`--klt` executable (defaults to inherited `KLT_BIN`, then `klt`; one
path: the runner takes a single binary), and the new record commits that report and the grader's `klt version --format json`
as its own `artifacts/<new-id>/signoff-report.json` and `klt-version.json`.
Every prose field is written from the run -- the verdict with each item's
status and reason read from the report, the grader identity, the HEAD
revision, the command -- so the record needs no manual edits and passes
`check_records.py` as minted; a report with unmet items is a valid render
(the runner exits 0 on them). The record pins the manifest, its current
file citations and every inherited input from the live leaves. All hashes
come from an isolated checkout of HEAD. Nothing is written unless the grader
identifies itself, the runner exits 0, every input is tracked and resolves inside that snapshot, and the
original checkout is still clean at the pinned revision. A worktree-local
lock covers draft discovery through publication; a pending draft or
concurrent mint is refused. A failed publication removes its partial
outputs.

Heavy experiments (`ARTIFACT_STORE_EXPERIMENTS`, plus any `--artifact-store
EXPERIMENT`) do not commit their raw outputs (#344): the envelope and XML are
staged in the git-ignored `verification/.artifact-scratch/`, stored with
`klt artifact put` (see `verification/artifact_store.py`), and the new record
carries only the summary table, with the manifest under `manifests/artifacts/`.
This fails closed: with no broker the run stops before any simulation and
mints nothing.

Zero dependencies beyond the Python 3 standard library, `git` and klt.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import gzip
import hashlib
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import cache
from pathlib import Path

import check_records as cr
from _repo_utils import REPO_ROOT, run_git, sha256_of
from results_report import blank_hostname, resolve_results_xml

# Experiments whose raw run output is large; their bytes go to the artifact store.
ARTIFACT_STORE_EXPERIMENTS = frozenset({
    "librelane-gds-signoff-check",
    "post-layout-sdf-regression",
    "random-regression",
})

# Experiments whose stale live leaves are interchangeable restatements of one
# verdict -- identical input paths, claim and result, only record_id,
# supersedes and timestamp differ (measured on the 20261119 signoff-baseline
# batches, #472). `--collapse` mints ONE record superseding every stale live
# leaf of such an experiment instead of one per leaf, so two branches that
# each re-mint in parallel cannot double the live-leaf count on merge. Every
# other experiment keeps one successor per leaf (its records assert
# genuinely distinct runs).
COLLAPSIBLE_EXPERIMENTS = frozenset({
    "signoff-baseline",
})

# The experiment `--refresh-baseline` refreshes, and the runner that is its
# one real re-run: the committed report is that script's render (#1081).
BASELINE_EXPERIMENT = "signoff-baseline"
SIGNOFF_RUNNER = "scripts/signoff-report.sh"
SIGNOFF_MANIFEST = "manifests/sg13cmos5l-protocol-emulator.json"
BASELINE_ARTIFACTS = ("signoff-report.json", "klt-version.json")

HOST_TXN_REQUEST = "verification/request-firmware-host-txn.json"
REQUEST_RE = re.compile(r"^verification/request-[A-Za-z0-9._-]+\.json$")

# A spelling Git may read as pathspec syntax instead of as a literal path: a
# leading `:` introduces magic, and `*`, `?`, `[` or `\` a wildcard pattern.
_PATHSPEC_SYNTAX_RE = re.compile(r"^:|[*?[\\]")


def live_records(experiment: str | None = None, *,
                 source_root: Path | None = None) -> list[tuple[Path, dict]]:
    """Every tracked, well-laid-out, parseable record that no valid record in
    its own experiment supersedes, optionally limited to that experiment.
    Read a pinned snapshot when supplied, keeping paths relative to the
    original repository for the linter's layout and supersession helpers.
    """
    root = source_root or REPO_ROOT
    if experiment is None:
        spec = "verification/records/**/records/*.md"
    elif cr.EXPERIMENT_RE.fullmatch(experiment):
        spec = f"verification/records/{experiment}/records/*.md"
    else:
        return []
    names = run_git("-C", str(root), "ls-files", "-z", "--", spec)
    paths = [REPO_ROOT / name for name in names.split("\0") if name]
    metas: dict[Path, dict] = {}
    ids: dict[str, set] = {}
    for path in paths:
        source = root / path.relative_to(REPO_ROOT)
        if not source.is_file() or cr.layout_error(path) or cr.symlink_error(path, root):
            continue
        ids.setdefault(cr.experiment_key(path), set()).add(path.stem)
        try:
            metas[path] = cr._extract_meta_block(source.read_text(encoding="utf-8"), path)
        except cr.LintError:
            continue
    superseded = set()
    for path, meta in metas.items():
        exp = cr.experiment_key(path)
        for target in cr.effective_supersedes(
                path, meta.get("supersedes"), ids.get(exp, set())):
            superseded.add((exp, target))
    return [
        (p, m) for p, m in sorted(metas.items())
        if (cr.experiment_key(p), p.stem) not in superseded
    ]


def stale_report(records: list[tuple[Path, dict]]) -> list[dict]:
    """One entry per live record with >= 1 stale input:
    {path, experiment, record_id, stale: [(rel, recorded, current)],
    requests: [rel, ...]}. Missing/untracked inputs are not 'stale' (that
    is a different failure, left to check_records). Tracked means what it
    means to check_records: a spelling Git may read as pathspec syntax gets
    Git's own answer with the original spelling, and every other spelling is
    answered from one batched index inventory (#740). Paths in
    `check_records.FRESHNESS_EXEMPT_INPUT_PATHS` are not compared here
    either, so this tool never asks for a re-mint the linter does not want
    (#371); the exemption list is imported, never restated."""
    if not records:
        return []
    # Preserve filenames verbatim, including whitespace and non-UTF-8 bytes.
    names = subprocess.check_output(["git", "ls-files", "-z"], cwd=REPO_ROOT)
    tracked = set(os.fsdecode(names).split("\0"))
    root = REPO_ROOT.resolve()

    @cache
    def names_tracked_input(rel: str) -> bool:
        # The committed file `:notes.txt` is in the index, and still names no
        # pathspec Git matches; the linter asks Git the same way (#723).
        if _PATHSPEC_SYNTAX_RE.search(rel):
            return cr._is_tracked(rel)
        return posixpath.normpath(rel) in tracked

    @cache
    def current_hash(rel: str) -> str | None:
        # Git treats a final slash or /. as a directory, even after a tracked filename.
        if rel.endswith(("/", "/.")):
            return None
        if rel in cr.FRESHNESS_EXEMPT_INPUT_PATHS or not names_tracked_input(rel):
            return None
        try:
            resolved = (root / rel).resolve(strict=True)
        except (OSError, RuntimeError):
            return None
        if resolved.is_relative_to(root) and resolved.is_file():
            return sha256_of(resolved)
        return None

    out = []
    for path, meta in records:
        inputs = (meta.get("provenance") or {}).get("inputs")
        if not isinstance(inputs, list):
            continue
        stale, requests = [], []
        for item in inputs:
            if cr.input_error(path, item):
                continue
            rel = item["path"]
            if REQUEST_RE.match(rel):
                requests.append(rel)
            current = current_hash(rel)
            if current is not None and current != item["content_hash"]:
                stale.append((rel, item["content_hash"], current))
        if stale:
            out.append({
                "path": path,
                "experiment": cr.experiment_key(path),
                "record_id": path.stem,
                "stale": stale,
                "requests": requests,
            })
    return out


def print_report(report: list[dict]) -> None:
    if not report:
        print("no stale live records")
        return
    for e in report:
        print(f"STALE: {e['path'].relative_to(REPO_ROOT)}")
        for rel, rec, cur in e["stale"]:
            print(f"  - input {rel}: recorded {rec}, current {cur}")
        if e["requests"]:
            print(f"  request(s): {', '.join(e['requests'])}")
        elif e["experiment"] == BASELINE_EXPERIMENT:
            print(f"  refresh: python3 verification/remint_records.py "
                  f"--refresh-baseline --klt <klt> (every live leaf, stale or not)")
        else:
            print("  request(s): none hashed -- no request file; re-mint by hand")


def _sanitize(text: str) -> str:
    text = text.replace(str(REPO_ROOT), "<repo>")
    return text.replace(str(Path.home()), "<home>")


# Placeholder tokens the evidence workflow substitutes for host paths.
PLACEHOLDERS = ("repo", "home", "scratch", "PDK_ROOT")


def escape_placeholders(text: str) -> str:
    """Rewrite literal `<repo>`-style placeholders as `&lt;repo&gt;`.

    A literal `<` is forbidden in an XML attribute value, and a bare
    `<repo>` in text content is parsed as a (never closed) element, so a
    placeholder dropped into a results XML makes the file unparseable
    (#192 review). The escaped form parses back to exactly `<repo>`."""
    for name in PLACEHOLDERS:
        text = text.replace(f"<{name}>", f"&lt;{name}&gt;")
    return text


def _sanitize_xml(text: str) -> str:
    """`_sanitize` for XML: same substitutions, XML-escaped placeholders."""
    return escape_placeholders(_sanitize(text))


def run_request(klt: list[str], request: str) -> tuple[dict, str | None]:
    """Run one request; return (parsed klt envelope, results-XML text).

    The XML is read immediately: klt reuses one `results_xml` path across
    requests, so a later request overwrites it. The snapshot travels with the
    envelope (and into the cache). Raises on no JSON, on a `results_xml`
    that cannot be resolved (see `results_report.resolve_results_xml`), and
    on a reported XML missing from disk -- a miss is a real failure, not an
    optional extra."""
    proc = subprocess.run(
        [*klt, "functional-verification", request, "--format", "json"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    try:
        env = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(
            f"klt produced no JSON for {request} (exit {proc.returncode}): "
            f"{proc.stderr.strip()[-400:]}"
        )
    xml_text = None
    xml = (env.get("environment") or {}).get("results_xml") if isinstance(env, dict) else None
    target = resolve_results_xml(xml)
    if target is not None:
        if not target.is_file():
            raise RuntimeError(
                f"klt reported results_xml at {target} for {request}, but no such "
                f"file exists; refusing to mint a record without its per-test results"
            )
        xml_text = target.read_bytes().decode("utf-8")
    return env, xml_text


def allocate_id(old_id: str, exp_dir: Path, now: dt.datetime, short_rev: str,
                taken: set[str]) -> tuple[str, dt.datetime]:
    """A schema-valid record ID, lexically after `old_id`, unused in this
    experiment (records/, artifacts/) and not in `taken`. Bumps the timestamp
    one second at a time; returns (id, the timestamp that ID encodes)."""
    when = now
    while True:
        cand = f"{when.strftime('%Y%m%d-%H%M%S')}-{short_rev}"
        if (cand > old_id and cand not in taken
                and not (exp_dir / "records" / f"{cand}.md").exists()
                and not (exp_dir / "artifacts" / cand).exists()):
            return cand, when
        when += dt.timedelta(seconds=1)


# A field bullet exactly as the linter recognises it (`check_records.py`
# strips each line first, so an indented `- **Field**:` counts).
_FIELD_RE = re.compile(r"^\s*-\s+\*\*(.+?)\*\*:")
# Column-0 lines that always end a field's block.
_NEW_BLOCK_RE = re.compile(r"^(?:[-*+]\s|\d+[.)]\s|#|<!--|>|```|\|)")
# The `<!-- record-meta ... -->` comment a record opens with; its prose is
# whatever follows.
_META_RE = re.compile(r"<!--\s*record-meta\s*(.*?)-->", re.DOTALL)
# The fields the collapse path compares, replaces or relies on; each must be
# identified unambiguously (exactly one bullet) or the tool refuses to mint.
_COLLAPSE_REQUIRED = ("Record ID", "Claim", "Design provenance", "Run configuration",
                      "Result", "Links", "Timestamp / author", "Supersedes")


def _split_blocks(body: str) -> list[list[str]]:
    """Split record prose into field blocks using the linter's field
    recognition. A field bullet (at any indent) owns every following line up
    to the next field bullet, heading, comment or column-0 bullet: indented
    lines (including after a blank line, e.g. a second paragraph) and
    flush-left hard-wrapping directly after it. Blank lines that trail a
    block stay in it so replacement preserves spacing. Other lines are
    blocks of their own."""
    blocks: list[list[str]] = []
    after_blank = False
    for line in body.splitlines():
        cur = blocks[-1] if blocks else None
        in_field = cur is not None and _field_of(cur) is not None
        if _FIELD_RE.match(line):
            blocks.append([line])
        elif in_field and not line.strip():
            cur.append(line)
        elif in_field and line.strip() and (
                line.startswith((" ", "\t"))
                or (not after_blank and not _NEW_BLOCK_RE.match(line))):
            cur.append(line)
        else:
            blocks.append([line])
        after_blank = not line.strip()
    return blocks


def _field_of(block: list[str]) -> str | None:
    m = _FIELD_RE.match(block[0])
    return m.group(1).strip() if m else None


def _prose_body(text: str) -> str:
    """The record's prose: everything after its `record-meta` comment, or
    the whole text when it has none."""
    m = _META_RE.search(text)
    return text[m.end():] if m else text


def _is_record_heading(line: str) -> bool:
    """True if `line` is a `# Record <id>` H1, whatever id it names. The
    predecessor's H1 may name a grand-predecessor (it was itself a re-mint
    whose heading was never rewritten), so the id is not anchored to the
    predecessor's. One shared match for both renderers, so the plain and
    collapse re-mints rewrite the heading the same way."""
    return bool(re.fullmatch(r"#\s+Record\s+\S+", line.strip()))


def _content_lines(block: list[str]) -> list[str]:
    """The block without its trailing blank lines."""
    end = len(block)
    while end and not block[end - 1].strip():
        end -= 1
    return block[:end]


def _trailing_blanks(block: list[str]) -> list[str]:
    return block[len(_content_lines(block)):]


def _retarget_artifact_refs(lines: list[str], old_ids: list[str],
                            new_id: str, own_lines_only: bool = False) -> list[str]:
    """Point record-specific references (artifact directories) at the
    successor's own `artifacts/<new-id>/`; the predecessor stays cited only
    as history (#588).

    `own_lines_only` leaves indented continuation lines untouched. In a Links
    block those are the inherited `Re-mint of ...` lineage bullets, whose
    `artifacts/<id>/` paths name the *ancestors'* directories and are history,
    not this record's own citations (rewriting them would assert that an
    ancestor's re-mint produced the successor's artifacts)."""
    out = lines
    for old_id in old_ids:
        out = [l if (own_lines_only and l[:1].isspace())
               else l.replace(f"artifacts/{old_id}/", f"artifacts/{new_id}/")
               for l in out]
    return out


def _field_text(blocks: list[list[str]], field: str) -> str | None:
    """The COMPLETE body of a prose field -- its bullet line and every
    continuation line, indented or hard-wrapped flush-left -- with each line
    stripped so the two wrapping styles compare equal."""
    found = [b for b in blocks if _field_of(b) == field]
    if len(found) != 1:
        raise ValueError(f"field `{field}` is not identifiable exactly once "
                         f"(found {len(found)})")
    return "\n".join(line.strip() for line in _content_lines(found[0]) if line.strip())


def _require_fields(blocks: list[list[str]], names: tuple[str, ...] = _COLLAPSE_REQUIRED) -> None:
    """Require exactly one bullet with an unambiguous end for each named field."""
    counts: dict[str, int] = {}
    field_before_blank = None
    for block in blocks:
        f = _field_of(block)
        if f is not None:
            counts[f] = counts.get(f, 0) + 1
        elif field_before_blank in names:
            raise ValueError(f"ambiguous unindented block after `{field_before_blank}`: "
                             "indent field continuations after a blank line")
        field_before_blank = f if not block[-1].strip() else None
    bad = [n for n in names if counts.get(n, 0) != 1]
    if bad:
        raise ValueError("field(s) not identifiable exactly once: "
                         + ", ".join(f"`{n}` (x{counts.get(n, 0)})" for n in bad))


def _rewrite_record(old_text: str, old_meta: dict, *, new_id: str, supersedes,
                    revision: str, replacements: dict[str, str],
                    link_notes: list[str], retarget_ids: list[str],
                    klt_version: str | None = None,
                    blocks: list[list[str]] | None = None,
                    reject_predecessor_id: str | None = None) -> str:
    """The record-rewriting pipeline both renderers share. Clones `old_meta`
    as the successor's -- `record_id`, `supersedes` exactly as passed
    (scalar or list), `git_revision`, an optional `klt_version`, and every
    input hash recomputed from the tree -- then rewrites the prose block by
    block: a field in `replacements` is replaced, keeping its trailing blank
    lines; the Links block's own lines have the `artifacts/<id>/` references
    of `retarget_ids` pointed at the successor's directory, and `link_notes`
    follow them; a `# Record <id>` H1 names the successor. Every other block
    is kept as written, unless `reject_predecessor_id` is given and the
    block cites it: then an `artifacts/` retarget must remove the citation
    or the rewrite is refused. `blocks` is the prose already split, for a
    caller that parsed it (the collapse path); otherwise it is split here."""
    meta = json.loads(json.dumps(old_meta))
    meta["record_id"] = new_id
    meta["supersedes"] = supersedes
    meta["git_revision"] = revision
    if klt_version:
        meta["provenance"]["klt_version"] = klt_version
    for item in meta["provenance"]["inputs"]:
        item["content_hash"] = sha256_of(REPO_ROOT / item["path"])
    if blocks is None:
        blocks = _split_blocks(_prose_body(old_text))
    out = []
    for block in blocks:
        field = _field_of(block)
        if field in replacements:
            out.append(replacements[field])
            out.extend(_trailing_blanks(block))
        elif field == "Links":
            out.extend(_retarget_artifact_refs(_content_lines(block), retarget_ids, new_id,
                                               own_lines_only=True))
            out.extend(link_notes)
            out.extend(_trailing_blanks(block))
        elif _is_record_heading(block[0]):
            out.append(f"# Record {new_id}")
            out.extend(block[1:])
        elif reject_predecessor_id and reject_predecessor_id in "\n".join(block):
            # A record-specific reference the tool does not know how to
            # retarget would leave the reader inspecting the predecessor.
            retargeted = _retarget_artifact_refs(block, retarget_ids, new_id)
            if reject_predecessor_id in "\n".join(retargeted):
                raise ValueError(
                    f"a kept block still cites the predecessor `{reject_predecessor_id}` "
                    f"outside an artifacts/ link; cannot tell whether it is "
                    f"record-specific: {block[0].strip()[:80]!r}")
            out.extend(retargeted)
        else:
            out.extend(block)
    return ("<!-- record-meta\n" + json.dumps(meta, indent=2) + "\n-->"
            + "\n".join(out).rstrip("\n") + "\n")


def usable_cpus() -> int | None:
    """The CPU count a record states: what this process may use (its affinity
    mask -- a container limited to a few CPUs reports fewer than the machine
    has), else the machine's count. With the toolchain it is the only host
    fact a **Run configuration** carries (#789)."""
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return os.cpu_count()


def run_configuration(envelopes: dict[str, dict], klt_version: str | None,
                      cpus: int | None) -> str:
    """The **Run configuration** bullet of a re-minted record, generated from
    this run: the requests the tool re-ran, the toolchain the envelopes
    report and the CPU count. Never inherited from the predecessor, whose
    prose may describe the worker it ran on (#789); the `--klt` command is
    not echoed either, since it can name a path on the machine."""
    parts = ["; ".join(f"`klt functional-verification {req} --format json`" for req in envelopes)]
    if klt_version:
        parts.append(f"klt {klt_version}")
    toolchains: list[str] = []
    for env in envelopes.values():
        reported = env.get("environment") or {}
        bits = []
        engine = reported.get("engine") or env.get("engine")
        if engine:
            version = reported.get("engine_version")
            bits.append(f"{engine} {version}" if version else str(engine))
        if reported.get("cocotb_version"):
            bits.append(f"cocotb {reported['cocotb_version']}")
        if bits and ", ".join(bits) not in toolchains:
            toolchains.append(", ".join(bits))
    if toolchains:
        parts.append(f"({'; '.join(toolchains)})")
    if cpus:
        parts.append(f"{cpus} CPU" + ("s" if cpus != 1 else ""))
    return f"- **Run configuration**: {'; '.join(p for p in parts if p)}."


def _published_envelope(env: dict, report: str | None) -> dict:
    """A copy of klt's envelope for the artifact directory (#789). klt >= 0.9
    reports a `{path, scope, sha256}` results XML whose digest is of klt's own
    file; the committed report is that file with the hostname blanked and the
    placeholders substituted, so the digest is recomputed over the bytes
    actually published and identifies the committed file. The caller's
    envelope is left as klt wrote it -- the re-run cache shares it between
    records."""
    env = json.loads(json.dumps(env))
    doc = (env.get("environment") or {}).get("results_xml")
    if report is not None and isinstance(doc, dict) and isinstance(doc.get("sha256"), str):
        scheme, sep, _ = doc["sha256"].partition(":")
        doc["sha256"] = (scheme + sep if sep else "") + hashlib.sha256(
            report.encode("utf-8")).hexdigest()
    return env


def render_record(old_text: str, old_meta: dict, new_id: str, revision: str,
                  envelopes: dict[str, dict], artifact_names: dict[str, list[str]],
                  now: dt.datetime, stale_inputs: list[str], klt_version: str | None,
                  stored: str | None = None,
                  supersede_ids: list[str] | None = None,
                  cpus: int | None = None) -> str:
    old_id = old_meta["record_id"]
    old_ids = [old_id] if supersede_ids is None else list(supersede_ids)

    result_bits = []
    for req, env in envelopes.items():
        result_bits.append(
            f"`{req}`: **{env.get('status', '?').upper()}, "
            f"{env.get('passed_count')}/{env.get('test_count')}**"
        )
    arts = ", ".join(f"`{n}`" for names in artifact_names.values() for n in names)
    where = (f"Raw outputs stored via the artifact store (manifest `{stored}`, not in git): {arts}"
             if stored else f"Artifacts in `artifacts/{new_id}/`: {arts}")
    where_link = (f"manifest `{stored}`" if stored else f"artifacts `artifacts/{new_id}/`")
    ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    ids_listed = ", ".join(f"`{i}`" for i in old_ids)
    replacements = {
        "Record ID": f"- **Record ID**: {new_id}",
        "Run configuration": run_configuration(
            envelopes, klt_version, usable_cpus() if cpus is None else cpus),
        "Result": (
            f"- **Result**: {'; '.join(result_bits)}. {where}. Machine-generated by "
            f"`verification/remint_records.py`; per-case detail is in the envelope."
        ),
        "Timestamp / author": (
            f"- **Timestamp / author**: {ts}, `verification/remint_records.py` "
            f"(automated re-mint; review before commit)."
        ),
        "Supersedes": (
            f"- **Supersedes**: {ids_listed} -- hashed input(s) changed: "
            f"{', '.join('`' + s + '`' for s in stale_inputs)}. Re-run unchanged "
            f"(same request file(s)); no claim text was edited by the tool."
        ),
    }
    if len(old_ids) == 1:
        link_note = (f"  - Re-mint of `records/{old_id}.md` (superseded, untouched); "
                     f"{where_link}.")
    else:
        link_note = (f"  - Collapse re-mint of {len(old_ids)} stale live leaves "
                     f"({ids_listed}; superseded, untouched); {where_link}.")
    return _rewrite_record(
        old_text, old_meta, new_id=new_id,
        supersedes=old_ids[0] if len(old_ids) == 1 else old_ids,
        revision=revision, klt_version=klt_version, replacements=replacements,
        link_notes=[link_note], retarget_ids=old_ids)


def mint(entry: dict, envelopes: dict[str, dict], xmls: dict[str, str | None],
         new_id: str, revision: str, now: dt.datetime, klt_version: str | None,
         klt: list[str] | None = None, store_bytes: bool = False,
         transaction_rows: str | None = None) -> Path:
    path: Path = entry["path"]
    exp_dir = path.parent.parent
    new_rec = path.parent / f"{new_id}.md"
    art_dir = exp_dir / "artifacts" / new_id
    if new_rec.exists() or art_dir.exists():
        raise RuntimeError(f"{new_rec} or {art_dir} already exists; refusing to overwrite")
    if not new_id > entry["record_id"]:
        raise RuntimeError(f"new id {new_id} does not sort after {entry['record_id']}")
    old_text = path.read_text(encoding="utf-8")
    if entry["experiment"] == "firmware-host-txn":
        from check_host_txn_record import table_parts
        if HOST_TXN_REQUEST not in envelopes or not transaction_rows:
            raise ValueError("cannot mint host-transaction evidence without run observations")
        before, _, after = table_parts(old_text)
        old_text = before + transaction_rows + after
    if store_bytes:
        import artifact_store
        art_dir = artifact_store.scratch_dir(new_id)
    else:
        art_dir.mkdir(parents=True)
    names: dict[str, list[str]] = {}
    multi = len(envelopes) > 1
    for req, env in envelopes.items():
        suffix = "-" + Path(req).stem.removeprefix("request-") if multi else ""
        files = []
        # The report is blanked before anything digesting it exists: the
        # envelope below, then the artifact-store manifest (#789).
        xml_text = xmls.get(req)
        report = _sanitize_xml(blank_hostname(xml_text)) if xml_text is not None else None
        env_name = f"klt-functional-verification{suffix}.json"
        (art_dir / env_name).write_text(
            _sanitize(json.dumps(_published_envelope(env, report), indent=2)) + "\n",
            encoding="utf-8")
        files.append(env_name)
        if report is not None:
            x_name = f"results_{env.get('engine', 'sim')}{suffix}.xml"
            (art_dir / x_name).write_bytes(report.encode("utf-8"))
            files.append(x_name)
        names[req] = files
    old_meta = cr._extract_meta_block(old_text, path)
    summary = manifest_rel = None
    if store_bytes:
        manifest, entries = artifact_store.store(
            entry["experiment"].replace("/", "-"), new_id,
            [art_dir / n for ns in names.values() for n in ns], klt)
        manifest_rel = str(manifest.relative_to(REPO_ROOT))
        summary = artifact_store.summary_markdown(manifest, entries)
    text = render_record(old_text, old_meta, new_id, revision, envelopes, names,
                         now, [s[0] for s in entry["stale"]], klt_version, manifest_rel)
    if summary:
        text += "\n" + summary
    new_rec.write_text(text, encoding="utf-8")
    return new_rec


def _collapse_fingerprint(entry: dict) -> tuple:
    """What makes stale live leaves interchangeable: the ordered list of
    input paths they hash, and their Claim and Result prose. Recorded hashes
    are deliberately excluded -- two branches that re-minted in parallel
    recorded the hashes of their own trees, which is the exact case
    `--collapse` exists to merge (#472)."""
    text = entry["path"].read_text(encoding="utf-8")
    meta = cr._extract_meta_block(text, entry["path"])
    inputs = (meta.get("provenance") or {}).get("inputs")
    paths = tuple(i.get("path") for i in inputs) if isinstance(inputs, list) else ()
    blocks = _split_blocks(_prose_body(text))
    _require_fields(blocks)
    return (paths, _field_text(blocks, "Claim"), _field_text(blocks, "Result"))


def render_collapsed_record(old_text: str, old_meta: dict, new_id: str,
                            supersede_ids: list[str], revision: str,
                            now: dt.datetime,
                            stale_inputs: list[str]) -> str:
    """The `--collapse` mint (#472): one record whose `supersedes` lists every
    stale live leaf. Bookkeeping only -- nothing was re-run by this tool, so
    **Result**, **Run configuration** and **Design provenance** are left as `(fill in)`
    placeholders, which `check_records.py` rejects until the operator who
    re-ran the experiment fills them in."""
    old_id = old_meta["record_id"]
    blocks = _split_blocks(_prose_body(old_text))
    _require_fields(blocks)

    ids_listed = ", ".join(f"`{i}`" for i in supersede_ids)
    ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    # Design provenance names the predecessor's revision; nothing here ran,
    # so it is a placeholder (the linter rejects it) until the operator who
    # re-ran the experiment states the new one. The old text is kept, marked
    # historical, under Links.
    old_prov = next(
        _FIELD_RE.sub("", " ".join(l.strip() for l in _content_lines(b) if l.strip()),
                      count=1).strip()
        for b in blocks if _field_of(b) == "Design provenance")
    replacements = {
        "Record ID": f"- **Record ID**: {new_id}",
        "Design provenance": "- **Design provenance**: (fill in)",
        "Run configuration": "- **Run configuration**: (fill in)",
        "Result": "- **Result**: (fill in)",
        "Timestamp / author": (
            f"- **Timestamp / author**: {ts}, `verification/remint_records.py "
            f"--collapse` (bookkeeping mint; no run performed by the tool)."
        ),
        "Supersedes": (
            f"- **Supersedes**: {ids_listed} -- {len(supersede_ids)} interchangeable "
            f"stale live leaves (identical input paths, claim and result) collapsed "
            f"into this one record (#472). Hashed input(s) changed: "
            f"{', '.join('`' + s + '`' for s in stale_inputs)}."
        ),
    }
    link_notes = [
        f"  - Collapse re-mint of {len(supersede_ids)} stale live leaves "
        f"({ids_listed}; superseded, untouched) by "
        f"`verification/remint_records.py --collapse`; no run was performed "
        f"by the tool -- re-run the experiment, put its outputs in "
        f"`artifacts/{new_id}/`, then fill **Result**, **Run configuration** "
        f"and **Design provenance** before committing (`check_records.py` "
        f"fails on the placeholders until you do).",
        f"  - Historical, from the predecessor `{old_id}` (not this "
        f"record's evidence): design provenance was {old_prov}",
    ]
    return _rewrite_record(
        old_text, old_meta, new_id=new_id, supersedes=list(supersede_ids),
        revision=revision, replacements=replacements, link_notes=link_notes,
        retarget_ids=[old_id], blocks=blocks, reject_predecessor_id=old_id)


def mint_collapsed(template: dict, supersede_ids: list[str], new_id: str,
                   revision: str, now: dt.datetime,
                   stale_inputs: list[str]) -> Path:
    path: Path = template["path"]
    new_rec = path.parent / f"{new_id}.md"
    if new_rec.exists():
        raise RuntimeError(f"{new_rec} already exists; refusing to overwrite")
    latest = max(supersede_ids)
    if not new_id > latest:
        raise RuntimeError(f"new id {new_id} does not sort after {latest}")
    old_text = path.read_text(encoding="utf-8")
    old_meta = cr._extract_meta_block(old_text, path)
    rendered = render_collapsed_record(old_text, old_meta, new_id, supersede_ids,
                                       revision, now, stale_inputs)
    new_rec.write_text(rendered, encoding="utf-8")
    return new_rec


def require_no_pending_draft(experiment: str) -> None:
    """A rebase can change every live leaf and leave an untracked draft intact."""
    directory = Path("verification/records") / experiment / "records"
    names = run_git("ls-files", "-z", "--others", "--", f"{directory}/*.md")
    drafts = [name for name in names.split("\0") if Path(name).parent == directory
              and cr.RECORD_ID_RE.fullmatch(Path(name).stem)]
    if drafts:
        raise RuntimeError(f"{experiment}: a draft is already pending: {', '.join(drafts)}. "
                           "Review it against the current leaves before committing or "
                           "discarding it. Its edits are preserved.")


def _mint_context() -> tuple[str, str, dt.datetime]:
    if run_git("status", "--porcelain", "--untracked-files=no"):
        print("WARNING: working tree is dirty; git_revision will be HEAD, not the tree run")
    revision = run_git("rev-parse", "HEAD")
    short_rev = run_git("rev-parse", "--short=7", revision)
    return revision, short_rev, dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def collapse(experiment: str) -> int:
    """`--collapse EXPERIMENT`: mint ONE record superseding every stale live
    leaf of an interchangeable-leaf experiment (#472). See the module
    docstring for the guards."""
    if experiment not in COLLAPSIBLE_EXPERIMENTS:
        print(
            f"ERROR: --collapse refuses {experiment!r}: only the known "
            f"interchangeable-leaf experiments "
            f"{', '.join(sorted(COLLAPSIBLE_EXPERIMENTS))} may be collapsed; "
            f"every other experiment keeps one successor per stale leaf"
        )
        return 1
    report = stale_report(live_records(experiment))
    if not report:
        print(f"no stale live records in {experiment}; nothing to collapse")
        return 0
    if any(e["requests"] for e in report):
        print(
            f"ERROR: {experiment}: some stale leaves hash request files; re-run "
            f"them with --rerun instead (a collapse mint would skip the runs)"
        )
        return 1
    require_no_pending_draft(experiment)
    try:
        fingerprints = {_collapse_fingerprint(e) for e in report}
    except (ValueError, cr.LintError) as exc:
        print(f"ERROR: {experiment}: cannot compare the stale live leaves: {exc}; "
              f"collapse refuses to mint when a required field is ambiguous")
        return 1
    if len(fingerprints) > 1:
        print(
            f"ERROR: {experiment}: the {len(report)} stale live leaves are not "
            f"interchangeable (input paths, claim or result differ); collapse "
            f"refuses to merge records that assert different things"
        )
        return 1
    revision, short_rev, now = _mint_context()
    supersede_ids = sorted(e["record_id"] for e in report)
    template = max(report, key=lambda e: e["record_id"])  # newest leaf
    exp_dir = template["path"].parent.parent
    new_id, _ = allocate_id(supersede_ids[-1], exp_dir, now, short_rev, set())
    stale_inputs = sorted({rel for e in report for rel, _, _ in e["stale"]})
    try:
        new = mint_collapsed(template, supersede_ids, new_id, revision, now,
                             stale_inputs)
    except (RuntimeError, OSError, ValueError) as exc:
        print(f"ERROR: {experiment}: {exc}; nothing minted")
        return 1
    print(f"MINTED: {new.relative_to(REPO_ROOT)} "
          f"(collapses {len(supersede_ids)} stale live leaves: {', '.join(supersede_ids)})")
    print("NOTE: Result, Run configuration and Design provenance are `(fill in)` placeholders -- re-run "
          "the experiment and fill them before committing; check_records.py fails on "
          "the placeholders until you do")
    return 0


def grader_identity(klt: str, root: Path) -> tuple[str, dict]:
    """`<klt> version --format json` as `(raw stdout, parsed document)`. The
    stdout is committed verbatim as `klt-version.json`; the document feeds
    the record's prose. Raises when the grader does not identify itself."""
    command = f"{klt} version --format json"
    proc = subprocess.run([klt, "version", "--format", "json"],
                          cwd=root, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"`{command}` exited {proc.returncode}: {proc.stderr.strip()[-400:]}")
    try:
        doc = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"`{command}` printed no JSON: {exc}") from exc
    if (not isinstance(doc, dict) or not isinstance(doc.get("version"), str)
            or not doc["version"].strip()):
        raise RuntimeError(f"`{command}` printed no version")
    return proc.stdout, doc


def render_report(klt: str, out: Path, root: Path) -> subprocess.CompletedProcess:
    """The one real run: `scripts/signoff-report.sh --out out` with `KLT_BIN`
    = `klt`, from the repo root (the runner owns the working directory).
    Under the runner's exit contract 0 means a report was rendered, with
    every item met or with some unmet; anything else is a real failure."""
    env = dict(os.environ, KLT_BIN=klt)
    return subprocess.run(["bash", SIGNOFF_RUNNER, "--out", str(out)],
                          cwd=root, capture_output=True, text=True, env=env)


def report_result(report: dict, digest: str) -> str:
    """The **Result** bullet, read from the rendered report: klt's own T1
    counts, then every T1 item by id so an unmet one is named with its
    reason rather than counted away. `ValueError` when the report is not
    the shape klt renders, so no record is minted on a guess."""
    if not isinstance(report, dict):
        raise ValueError("report is not a JSON object")
    items = report.get("items")
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise ValueError("report carries no `items` list")
    t1 = [i for i in items if i.get("tier") == "T1"]

    met = report.get("t1_met_count", sum(i.get("status") == "met" for i in t1))
    parts = [f"{met} of {report.get('t1_item_count', len(t1))} T1 items met"]
    for item in t1:
        if item.get("id") is None or not isinstance(item.get("status"), str) or not item["status"]:
            raise ValueError("T1 report row needs an id and status")
        label = str(item["id"])
        if item.get("partition"):
            label += f".{item['partition']}"
        reason = f" ({item['reason']})" if item.get("reason") else ""
        parts.append(f"item {label} {item['status']}{reason}")
    tier = report.get("tier")
    parts.append(f"the overall tier is `{'null' if tier is None else tier}`")
    parts.append(f"report SHA-256 `{digest}`")
    return "; ".join(parts) + "."


def saved_report(record: Path) -> Path:
    """The report a baseline record links, resolved as signoff-report.sh does:
    several records can share one rendered report."""
    links, in_links = [], False
    for line in record.read_text(encoding="utf-8").splitlines():
        if line.startswith("- **"):
            in_links = line.startswith("- **Links**:")
        if in_links:
            links.append(line)
    found = re.search(r"artifacts/([0-9]{8}-[0-9]{6}-[0-9a-f]{7,40})/(?:signoff-report\.json|`)",
                      "\n".join(links))
    return (record.parent.parent / "artifacts" / (found[1] if found else record.stem)
            / BASELINE_ARTIFACTS[0])


def report_movement(leaves: list, report: dict) -> str:
    """The refresh disclosure rule (manifests/README.md, issue #403): graded
    moves, then `scripts/signoff_movement_diff.py` output (full checklist
    hashes, changed text/notes by tier and id), against each superseded
    record's saved report."""
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import signoff_movement_diff as smd

    sections = []
    for path, _ in sorted(leaves):
        saved = saved_report(path)
        if not saved.is_file():
            lines = ["no saved report; movement cannot be compared"]
        else:
            try:
                old = smd.load_report(str(saved))
                before, after = (smd.key_items(n, r) for n, r in
                                 (("old report", old), ("new report", report)))
                lines = []
                for key in (k for k in after if k in before):
                    a, b = ((i.get("status"), i.get("reason"))
                            for i in (before[key], after[key]))
                    if a != b:
                        lines.append(f"graded {smd.item_label(key)}: {a[0]} ({a[1]}) "
                                     f"-> {b[0]} ({b[1]})")
                lines = (lines or ["no item status or reason moved"]) + smd.compare(old, report)
            except smd.MovementDiffError as exc:
                raise ValueError(f"cannot compare with `{path.stem}`: {exc}") from exc
        sections.append(f"Against `{path.stem}`:\n\n~~~text\n" + "\n".join(lines) + "\n~~~\n")
    return "\n".join(sections)


def render_baseline_record(new_id: str, supersedes: list[str], revision: str,
                           inputs: list[dict], version: dict, result: str,
                           stale_by_id: dict[str, list[str]], now: dt.datetime,
                           movement: str) -> str:
    """A complete `signoff-baseline` record written from the run, not copied
    from a leaf: the leaves may disagree, and what this record asserts is
    what the report just said."""
    tag = version.get("git_tag")
    grader = (f"klayout-tools {version['version']}"
              + (f", tag `{tag}`" if tag else ", no tag")
              + (", a release build" if version.get("is_release") else ", a development build"))
    reasons = []
    for rid in supersedes:
        stale = stale_by_id.get(rid, [])
        reasons.append(f"`{rid}` -- " + (
            "hashed input(s) changed: " + ", ".join(f"`{p}`" for p in stale)
            if stale else "no hashed input changed (a baseline fork or grader-only drift)"))
    plural = "s" if len(supersedes) != 1 else ""
    meta = {
        "record_id": new_id,
        "experiment": BASELINE_EXPERIMENT,
        "supersedes": supersedes[0] if len(supersedes) == 1 else supersedes,
        "git_revision": revision,
        "provenance": {
            "klt_version": version["version"],
            "pdk": {"name": "n/a (grades committed evidence)", "version": "n/a"},
            "deck": {"content_hash": "n/a (no deck read)"},
            "inputs": inputs,
        },
    }
    fields = [
        ("Record ID", new_id),
        ("Claim", "The committed manifest and evidence in this tree grade as the "
                  "linked report states; this is the block's one current T1 baseline."),
        ("Design provenance", f"`{revision}` (HEAD at the run, clean tree). "
                              "The metadata above gives the input hashes."),
        ("Run configuration", f"`scripts/signoff-report.sh --out FILE` rendered the "
                              f"report with {grader}. The grader's full identity is "
                              "in the linked artifact."),
        ("Statistical convention", "One deterministic grading of the committed manifest "
                                   "and evidence."),
        ("Result", result),
        ("klt provenance", f"klt {version['version']}, tag `{tag or 'none'}`; grading "
                           f"ruleset `{version.get('grading_ruleset_id')}`."),
        ("Links", f"[Signoff report](../artifacts/{new_id}/signoff-report.json) and "
                  f"[grader identity](../artifacts/{new_id}/klt-version.json)."),
        ("Timestamp / author", f"{now.strftime('%Y-%m-%dT%H:%M:%SZ')}, "
                               "`verification/remint_records.py --refresh-baseline` "
                               "(automated baseline refresh; review before commit)."),
        ("Supersedes", "; ".join(reasons) + f". All {len(supersedes)} previously live "
                        f"record{plural} of `{BASELINE_EXPERIMENT}` are named, so this "
                        "is the one live baseline (#1081)."),
    ]
    bullets = "\n".join(f"- **{name}**: {value}" for name, value in fields)
    return ("<!-- record-meta\n" + json.dumps(meta, indent=2) + "\n-->\n\n"
            f"# T1 signoff baseline refreshed on `{revision[:12]}`\n\n" + bullets + "\n\n"
            "## Movement from the superseded reports\n\n" + movement)


@contextmanager
def baseline_mint_lock():
    """One publisher per worktree, including a legacy --collapse draft.
    Keep the lock file in the per-worktree Git directory: unlinking a lock
    file while another process holds it could create two distinct locks.
    """
    lock_path = Path(run_git("rev-parse", "--path-format=absolute",
                             "--git-path", "remint-baseline.lock"))
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("another baseline mint is in progress in this worktree") from exc
        yield lock_path.parent


def require_clean_revision(revision: str, root: Path = REPO_ROOT) -> None:
    if (run_git("-C", str(root), "rev-parse", "HEAD") != revision
            or run_git("-C", str(root), "status", "--porcelain", "--untracked-files=no")):
        raise RuntimeError("checkout changed or tracked files are modified; commit or stash "
                           "them first and retry on the revision to be graded")


def refresh_baseline(klt: str | None) -> int:
    """Grade and hash a pinned committed snapshot, then publish one successor
    to every live baseline leaf while holding the worktree-local lock."""
    try:
        if klt is None:
            command = [os.environ.get("KLT_BIN") or "klt"]
        elif (REPO_ROOT / klt).is_file():
            command = [klt]
        else:
            command = shlex.split(klt)
        if len(command) != 1:
            raise RuntimeError("--refresh-baseline needs --klt to name ONE executable, the "
                               "path the runner's KLT_BIN takes; install the grader in a "
                               "throwaway environment and pass its bin/klt")
        # Resolve a relative executable before changing the runner's cwd.
        executable = command[0]
        if "/" in executable:
            executable = str(REPO_ROOT / executable)
        resolved = shutil.which(executable)
        if resolved is None:
            raise RuntimeError(f"`{executable} version --format json`: executable not found")
        executable = str(Path(resolved).absolute())
        with baseline_mint_lock() as git_dir:
            revision = run_git("rev-parse", "HEAD")
            require_clean_revision(revision)
            require_no_pending_draft(BASELINE_EXPERIMENT)
            # Clone only the metadata and share objects. The checkout is
            # independent of the caller's index, tracked and untracked files,
            # and any branch movement while the grader runs. Use the repo's
            # filesystem for this potentially large snapshot.
            with tempfile.TemporaryDirectory(prefix="remint-baseline-", dir=git_dir) as tmp:
                snapshot = Path(tmp) / "tree"
                run_git("clone", "--quiet", "--shared", "--no-checkout",
                        str(REPO_ROOT), str(snapshot))
                run_git("-C", str(snapshot), "checkout", "--quiet", "--detach", revision)
                return refresh_snapshot(executable, revision, snapshot, Path(tmp))
    except (RuntimeError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        detail = exc.stderr.strip() if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        print(f"ERROR: {detail}; nothing minted")
        return 1


def citation_paths(value, *, shorthand: bool = False) -> Iterator[tuple[str, str]]:
    """`(filename, JSON Pointer)` citations; the pointer is "" for the whole
    document. File references may be nested (compound items and N/A
    spec/statement). A bare string is a filename only in evidence-entry
    position, including a member of a list of entries. Other strings can be
    hashes or prose.
    """
    if isinstance(value, list):
        for member in value:
            yield from citation_paths(member, shorthand=shorthand)
    elif isinstance(value, dict):
        for key, member in value.items():
            if key == "file":
                pointer = value.get("pointer")  # selects the envelope in `file`
                yield member, pointer if isinstance(pointer, str) else ""
            elif key in {"request", "artifact_manifest", "bare_cell_layout", "bare_cell_report"}:
                yield member, ""
            else:
                yield from citation_paths(member)
    elif shorthand and isinstance(value, str):
        yield value, ""


def manifest_citations(manifest, pin: Callable[[str], Path],
                       visited: set[str]) -> Iterator[tuple[str, str]]:
    """Read file citations from pinned manifests, including composed blocks."""
    if isinstance(manifest, str):
        if manifest in visited:
            return
        visited.add(manifest)
        manifest = json.loads(pin(manifest).read_bytes())
    if not isinstance(manifest, dict):
        raise ValueError("signoff manifest must be an object")
    evidence = manifest.get("evidence", {})
    if not isinstance(evidence, dict):
        raise ValueError("signoff manifest evidence must be an object")
    for entry in evidence.values():
        yield from citation_paths(entry, shorthand=True)
    for key, value in manifest.items():
        if key not in {"evidence", "composed_of"}:
            yield from citation_paths(value)
    sub_blocks = manifest.get("composed_of", [])
    if not isinstance(sub_blocks, list):
        raise ValueError("signoff manifest composed_of must be a list")
    for sub_block in sub_blocks:
        yield from manifest_citations(sub_block, pin, visited)


def select_pointer(document, pointer: str):
    """The value an RFC 6901 JSON Pointer selects, or None when it does not
    resolve (the grader leaves such a citation unmet: nothing to pin)."""
    if not pointer:
        return document
    if not pointer.startswith("/"):
        return None
    for token in pointer[1:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(document, dict) and token in document:
            document = document[token]
        elif (isinstance(document, list) and re.fullmatch("0|[1-9][0-9]*", token)
                and int(token) < len(document)):
            document = document[int(token)]
        else:
            return None
    return document


def envelope_input_paths(citation: str, ctx: cr.InputContext,
                         pointer: str = "") -> Iterator[str]:
    """Tracked bindings of a cited klt envelope (the one `pointer` selects), including native layout
    inputs and generic provenance.input.path / paths. Native evidence can
    also name unavailable production scratch paths, which have no tree bytes.
    """
    try:
        opener = gzip.open if citation.endswith(".gz") else open
        with opener(ctx.repo_root / citation, "rb") as stream:
            envelope = select_pointer(json.load(stream), pointer)
    except (UnicodeDecodeError, json.JSONDecodeError, gzip.BadGzipFile, EOFError):
        return  # Markdown specs and non-JSON evidence are still pinned themselves.
    if not isinstance(envelope, dict):
        return
    provenance = envelope.get("provenance")
    inputs = provenance.get("input") if isinstance(provenance, dict) else None
    if not isinstance(inputs, dict):
        return
    bindings = [envelope.get(key) for key in
                ("file", "layout", "reference", "netlist", "def_path", "verilog_path", "samples")]
    bindings.append(inputs.get("path"))
    members = inputs.get("paths")
    if isinstance(members, list):
        bindings.extend(member.get("path") for member in members if isinstance(member, dict))
    directory = Path(citation).parent
    root = os.path.realpath(ctx.repo_root)

    def tracked(name: str) -> str | None:
        """The tracked file the grader opens for this spelling, if any."""
        rel = os.path.relpath(os.path.realpath(os.path.join(root, name)), root)
        return rel if rel in ctx.inventory else None

    for binding in bindings:
        if isinstance(binding, dict):
            name = binding.get("path")
            if binding.get("scope") == "repo" and isinstance(name, str) and tracked(name):
                yield tracked(name)
        elif isinstance(binding, str) and Path(binding).name:
            # A legacy producer path can resolve beside the archived envelope.
            local = Path(binding).name if Path(binding).is_absolute() else binding
            for candidate in (binding, str(directory / local)):
                if tracked(candidate):
                    yield tracked(candidate)


def baseline_inputs(snapshot: Path, leaves: list) -> tuple[dict, dict]:
    """Re-hash the leaves' input union and the current manifest's file citations."""
    ctx = cr.InputContext(snapshot)
    current = cr.InputContext()

    def pin(rel: str) -> Path:
        error = cr.input_path_error("baseline input", rel)
        if error:
            raise RuntimeError(error)
        if rel not in ctx.hashes:
            for input_ctx in (current, ctx):
                error = cr.live_input_error(Path(SIGNOFF_MANIFEST), rel, input_ctx)
                if error:
                    raise RuntimeError(error)
            if current.sha256(rel) != ctx.sha256(rel):
                raise RuntimeError(f"input `{rel}` differs from the pinned revision")
        return snapshot / rel

    stale_by_id = {}
    for path, meta in sorted(leaves, reverse=True):
        items = (meta.get("provenance") or {}).get("inputs")
        if not isinstance(items, list) or not items:
            raise RuntimeError(f"{path}: the live leaf hashes no usable input")
        stale = []
        for item in items:
            error = cr.input_error(path, item)
            if error:
                raise RuntimeError(error)
            rel = item["path"]
            pin(rel)
            if (rel not in cr.FRESHNESS_EXEMPT_INPUT_PATHS
                    and ctx.hashes[rel] != item["content_hash"]):
                stale.append(rel)
        stale_by_id[path.stem] = sorted(set(stale))

    citations = set()
    for citation, pointer in manifest_citations(SIGNOFF_MANIFEST, pin, set()):
        pin(citation)
        if (citation, pointer) in citations:
            continue
        citations.add((citation, pointer))
        for rel in envelope_input_paths(citation, ctx, pointer):
            pin(rel)
    return ctx.hashes, stale_by_id


def publish_baseline(revision: str, scratch: Path, art_dir: Path, new_rec: Path,
                     artifacts: dict[str, bytes], text: str) -> None:
    """Stage complete files in `scratch` (on the destination filesystem), then
    move them into place.
    Any failure, including Ctrl-C, removes whatever this mint published.
    Ownership is read from the filesystem, so an interrupt that lands just
    after a publishing call returns is still rolled back.
    """
    staged_art = scratch / "artifacts"
    staged_art.mkdir()
    for name, data in artifacts.items():
        (staged_art / name).write_bytes(data)
    staged_rec = scratch / "record.md"
    staged_rec.write_text(text, encoding="utf-8")
    owned = [(art_dir, staged_art.stat()), (new_rec, staged_rec.stat())]
    art_dir.parent.mkdir(parents=True, exist_ok=True)
    if art_dir.exists():
        raise FileExistsError(f"{art_dir} already exists")
    try:
        os.rename(staged_art, art_dir)
        os.link(staged_rec, new_rec)  # atomic, and refuses an existing record
        require_clean_revision(revision)
    except BaseException:
        for path, staged in owned:
            if path.exists() and os.path.samestat(path.stat(), staged):
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
        raise


def refresh_snapshot(klt: str, revision: str, snapshot: Path, scratch: Path) -> int:
    leaves = live_records(BASELINE_EXPERIMENT, source_root=snapshot)
    if not leaves:
        raise RuntimeError(f"no live {BASELINE_EXPERIMENT} record to refresh")
    leaf_ids = sorted(path.stem for path, _ in leaves)
    hashes, stale_by_id = baseline_inputs(snapshot, leaves)

    raw_version, version = grader_identity(klt, snapshot)
    report_file = scratch / BASELINE_ARTIFACTS[0]
    proc = render_report(klt, report_file, snapshot)
    if proc.returncode != 0 or not report_file.is_file():
        tail = (proc.stderr or proc.stdout).strip()[-600:]
        raise RuntimeError(f"`{SIGNOFF_RUNNER} --out FILE` exited {proc.returncode} "
                           f"with no report: {tail}")
    report_bytes = report_file.read_bytes()
    result = report_result(json.loads(report_bytes), hashlib.sha256(report_bytes).hexdigest())

    # Refuse a render if either the grading checkout or the caller's checkout
    # changed. Also recheck draft presence before publishing any output.
    require_clean_revision(revision, snapshot)
    require_clean_revision(revision)
    require_no_pending_draft(BASELINE_EXPERIMENT)
    current = cr.InputContext()
    for rel, digest in hashes.items():
        error = cr.live_input_error(leaves[0][0], rel, current)
        if error:
            raise RuntimeError(error)
        if current.sha256(rel) != digest:
            raise RuntimeError(f"input `{rel}` changed during the render")

    short_rev = run_git("rev-parse", "--short=7", revision)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    exp_dir = REPO_ROOT / "verification" / "records" / BASELINE_EXPERIMENT
    new_id, when = allocate_id(leaf_ids[-1], exp_dir, now, short_rev, set())
    art_dir = exp_dir / "artifacts" / new_id
    new_rec = exp_dir / "records" / f"{new_id}.md"
    inputs = [{"path": rel, "content_hash": digest} for rel, digest in hashes.items()]
    text = render_baseline_record(new_id, leaf_ids, revision, inputs, version,
                                  result, stale_by_id, when,
                                  report_movement(leaves, json.loads(report_bytes)))

    # Not beside the lock: the Git directory may be on another filesystem
    # than a linked worktree, where rename and link fail with EXDEV.
    with tempfile.TemporaryDirectory(prefix=".remint-staging-", dir=exp_dir) as staging:
        publish_baseline(revision, Path(staging), art_dir, new_rec,
                         {BASELINE_ARTIFACTS[0]: report_bytes,
                          BASELINE_ARTIFACTS[1]: raw_version.encode("utf-8")}, text)
    print(f"MINTED: {new_rec.relative_to(REPO_ROOT)} (supersedes {len(leaf_ids)} live "
          f"record{'s' if len(leaf_ids) != 1 else ''}: {', '.join(leaf_ids)}); "
          f"artifacts in {art_dir.relative_to(REPO_ROOT)}; review before commit")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = ap.add_mutually_exclusive_group()
    modes.add_argument("--rerun", action="store_true",
                    help="re-run the stale records' requests and mint superseding records")
    modes.add_argument("--collapse", metavar="EXPERIMENT",
                    help="mint ONE record superseding every stale live leaf of "
                         "EXPERIMENT (interchangeable-leaf experiments only; "
                         "bookkeeping -- nothing is re-run; mutually exclusive "
                         "with --rerun)")
    modes.add_argument("--refresh-baseline", action="store_true",
                    help="mint ONE signoff-baseline record superseding every live "
                         "leaf, stale or not, from one real scripts/signoff-report.sh "
                         "render (mutually exclusive with --rerun, --collapse and --only)")
    ap.add_argument("--only", metavar="EXPERIMENT",
                    help="restrict to one experiment (path relative to verification/records/)")
    ap.add_argument("--klt", help="klt command (default: klt; refresh honors KLT_BIN)")
    ap.add_argument("--artifact-store", action="append", default=[], metavar="EXPERIMENT",
                    help="also keep this experiment's raw outputs in the artifact store "
                         "(repeatable; the heavy experiments always do)")
    args = ap.parse_args(argv)

    if args.collapse is not None:
        if args.only and args.only != args.collapse:
            ap.error("--only conflicts with --collapse EXPERIMENT")
        try:
            with baseline_mint_lock():
                return collapse(args.collapse)
        except (RuntimeError, OSError) as exc:
            print(f"ERROR: {exc}; nothing minted")
            return 1

    if args.refresh_baseline:
        if args.only:
            ap.error("--only conflicts with --refresh-baseline")
        return refresh_baseline(args.klt)

    report = stale_report(live_records(args.only))
    print_report(report)
    if not args.rerun:
        return 1 if report else 0

    todo = [e for e in report if e["requests"]]
    if not todo:
        return 1 if report else 0
    revision, short_rev, now = _mint_context()
    klt = shlex.split(args.klt or "klt")
    stored_exps = ARTIFACT_STORE_EXPERIMENTS | set(args.artifact_store)
    if any(e["experiment"] in stored_exps for e in todo):
        import artifact_store
        try:
            artifact_store.preflight(klt)
        except artifact_store.ArtifactStoreError as exc:
            print(f"ERROR: {exc}; nothing run, nothing minted")
            return 1
    taken: set[str] = set()
    try:
        v = subprocess.run([*klt, "--version"], capture_output=True, text=True, cwd=REPO_ROOT)
        klt_version = v.stdout.strip().split()[-1] if v.returncode == 0 and v.stdout.strip() else None
    except OSError:
        klt_version = None

    cache: dict[str, tuple[dict, str | None]] = {}
    host_txn_rows = None
    failed = 0
    for e in todo:
        try:
            for req in e["requests"]:
                if req not in cache:
                    print(f"running {req} ...")
                    env, xml = run_request(klt, req)
                    if req == HOST_TXN_REQUEST and env.get("status") == "pass":
                        from check_host_txn_record import rows_from_run
                        host_txn_rows = rows_from_run(env)
                    cache[req] = env, xml
        except (RuntimeError, OSError, ValueError) as exc:
            print(f"ERROR: {e['experiment']}: {exc}")
            failed += 1
            continue
        envs = {req: cache[req][0] for req in dict.fromkeys(e["requests"])}
        xmls = {req: cache[req][1] for req in envs}
        bad = [r for r, env in envs.items() if env.get("status") != "pass"]
        if bad:
            print(f"FAIL: {e['experiment']}: request(s) did not pass: {', '.join(bad)}; "
                  f"no record minted")
            failed += 1
            continue
        exp_dir = e["path"].parent.parent
        new_id, when = allocate_id(e["record_id"], exp_dir, now, short_rev, taken)
        taken.add(new_id)
        try:
            new = mint(e, envs, xmls, new_id, revision, when, klt_version, klt,
                       e["experiment"] in stored_exps, transaction_rows=host_txn_rows)
        except (RuntimeError, OSError, ValueError) as exc:
            print(f"ERROR: {e['experiment']}: {exc}")
            failed += 1
            continue
        print(f"MINTED: {new.relative_to(REPO_ROOT)} (supersedes {e['record_id']})")
    skipped = [e for e in report if not e["requests"]]
    for e in skipped:
        print(f"SKIPPED (no request file): {e['experiment']}/{e['record_id']}")
    return 1 if failed or skipped else 0


if __name__ == "__main__":
    sys.exit(main())
