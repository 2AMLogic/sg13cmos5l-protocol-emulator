#!/usr/bin/env python3
"""Self-test for `verification/remint_records.py` (#193).

Builds a throwaway git repo (reusing `test_check_records.py`'s fixture
helpers), copies the real tool in, and runs it as a subprocess. The re-run
path uses a stub `klt` (a shell script emitting a canned envelope) so no
simulator runs. Also confirms a re-minted record passes the real linter and
that the old record's bytes are untouched.

Usage: python3 verification/test_remint_records.py
"""

from __future__ import annotations

import contextlib
import datetime as datetime_mod
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextvars import ContextVar
from pathlib import Path
from unittest.mock import patch

import test_check_records as T

REQ = "verification/request-demo.json"
OLD_ID = "20260101-000000-abc1234"
NEW_RTL = T.DUMMY_RTL + "// changed\n"
SCRIPTS = ("check_records.py", "_repo_utils.py", "remint_records.py", "results_report.py")
# A run-host name no real machine has, assembled at run time so this file
# never carries the attribute `scripts/check_evidence_hostnames.py` fails on.
HOST_NAME = "dispatch-" + "box-7"
HOST_ATTRIBUTE = "hostname=" + json.dumps(HOST_NAME)
BLANK_ATTRIBUTE = "hostname=" + json.dumps("")

STUB_PASS = """#!/bin/sh
case "$1" in --version) echo "klt 9.9.9"; exit 0;; esac
echo '{"status":"pass","engine":"icarus","test_count":2,"passed_count":2,"environment":{}}'
"""
# Like STUB_PASS, plus a minimal `klt artifact put` that writes a manifest.
STUB_STORE = STUB_PASS.replace(
    'echo \'{"status"',
    '''if [ "$1" = artifact ]; then
  [ "$2" = put ] && [ "$3" = --help ] && exit 0
  M="$4"; shift 6
  printf '{"schema_version":1,"entries":[' > "$M"; sep=""
  for f in "$@"; do
    printf '%s{"sha256":"%064d","size":3,"kind":"evidence","name":"%s","uri":"artifact:evidence/x/00/%064d"}' "$sep" 7 "$f" 7 >> "$M"; sep=","
  done
  printf ']}' >> "$M"; exit 0
fi
echo \'{"status"''')
STUB_FAIL = STUB_PASS.replace('"pass"', '"fail"')


def stub_with_results(env_results: str, create: bool = True) -> str:
    """A klt stub whose envelope reports `env_results` verbatim as
    `environment.results_xml` (a `{path, scope, sha256}` document or a
    legacy bare string, #552). With `create`, writes the repo-relative XML
    first; the stub runs with cwd=REPO_ROOT, as the real tool invokes it."""
    write = ""
    if create:
        write = ("mkdir -p verification/.klt\n"
                 "printf 'xml-doc-for-%s' \"$(basename \"$2\" .json)\""
                 " > verification/.klt/results.xml\n")
    return ("#!/bin/sh\n"
            "case \"$1\" in --version) echo \"klt 9.9.9\"; exit 0;; esac\n"
            + write
            + "echo '{\"status\":\"pass\",\"engine\":\"icarus\",\"test_count\":1,"
              "\"passed_count\":1,\"environment\":{\"results_xml\":" + env_results + "}}'\n")


def blank(raw: str) -> str:
    """`raw` with every hostname attribute of this file's fixtures emptied."""
    return raw.replace(HOST_ATTRIBUTE, BLANK_ATTRIBUTE)


def junit(hostname: str | None = HOST_NAME) -> str:
    """A cocotb-style JUnit report whose testsuite names `hostname` in its
    attribute (no attribute when `None`)."""
    attr = "" if hostname is None else "hostname=" + json.dumps(hostname)
    return (
        "<?xml version='1.0' encoding='utf-8'?>\n"
        '<testsuites name="cocotb tests">\n'
        f'<testsuite name="test_demo" tests="2" failures="0" time="0.030" {attr}>\n'
        '<testcase classname="test_demo" name="test_a" time="0.010" />\n'
        '<testcase classname="test_demo" name="test_b" time="0.020" />\n'
        "</testsuite>\n</testsuites>\n"
    )


def stub_with_junit(doc: str, report: str | None = None) -> str:
    """A klt stub that writes a real JUnit report naming the run host and
    reports the simulator toolchain plus `doc` as `environment.results_xml`."""
    import base64
    payload = base64.b64encode((junit() if report is None else report).encode("utf-8")).decode("ascii")
    return ("#!/bin/sh\n"
            "case \"$1\" in --version) echo \"klt 9.9.9\"; exit 0;; esac\n"
            "mkdir -p verification/.klt\n"
            f"printf '%s' '{payload}' | base64 -d > verification/.klt/results.xml\n"
            "echo '{\"status\":\"pass\",\"engine\":\"icarus\",\"test_count\":2,\"passed_count\":2,"
            "\"environment\":{\"engine\":\"icarus\",\"engine_version\":\"13.0\","
            "\"cocotb_version\":\"2.1.0\",\"results_xml\":" + doc + "}}'\n")


def records_dir(repo: Path, experiment: str) -> Path:
    return repo / "verification" / "records" / experiment / "records"


def records(repo: Path, experiment: str = "demo") -> list[str]:
    return sorted(p.stem for p in records_dir(repo, experiment).glob("*.md"))


def init_fixture_repo(tmp: Path, *scripts: str) -> Path:
    """A new, uncommitted repo under `tmp`: the dummy RTL on disk and the
    named scripts copied into `verification/` from SCRIPT_DIR."""
    repo = tmp.resolve() / "fixture"
    (repo / "rtl").mkdir(parents=True)
    (repo / "verification").mkdir()
    (repo / "rtl" / "dut.v").write_text(T.DUMMY_RTL, encoding="utf-8")
    for name in scripts:
        shutil.copyfile(T.SCRIPT_DIR / name, repo / "verification" / name)
    return repo


def finalize_fixture_repo(repo: Path, stub: str | None = None) -> Path:
    """Install the `klt` stub (if the case re-runs), commit the fixture and
    point BASE_REF at that commit."""
    if stub is not None:
        klt = repo / "klt-stub"
        klt.write_text(stub, encoding="utf-8")
        klt.chmod(0o755)
    T._git(repo, "init", "--quiet")
    T._commit(repo, "fixture")
    T._git(repo, "update-ref", T.BASE_REF, "HEAD")
    return repo


def build(tmp: Path, with_request: bool = True, rtl_path: str = "rtl/dut.v") -> Path:
    repo = init_fixture_repo(tmp, *SCRIPTS, "artifact_store.py")
    req = '{"schema": "demo"}\n'
    inputs = [(rtl_path, T._sha256_text(T.DUMMY_RTL))]
    if with_request:
        (repo / REQ).write_text(req, encoding="utf-8")
        inputs.append((REQ, T._sha256_text(req)))
    records_dir(repo, "demo").mkdir(parents=True)
    T.record_path(repo, "demo", OLD_ID).write_text(
        T.make_record(OLD_ID, "demo", inputs=inputs), encoding="utf-8")
    return finalize_fixture_repo(repo, STUB_PASS)


STUB_XML = """#!/bin/sh
case "$1" in --version) echo "klt 9.9.9"; exit 0;; esac
mkdir -p verification/.klt
X="$PWD/verification/.klt/results.xml"
printf 'xml-for-%s' "$(basename "$2" .json)" > "$X"
echo '{"status":"pass","engine":"icarus","test_count":1,"passed_count":1,"environment":{"results_xml":"'"$X"'"}}'
"""


def build_multi(tmp: Path) -> Path:
    """Experiment `demo` has TWO live stale records (both hash request-a);
    experiment `multi` has one record hashing request-a AND request-b. All
    requests share one results_xml path (as klt does)."""
    repo = init_fixture_repo(tmp, *SCRIPTS)
    reqs = {}
    for n in ("a", "b"):
        rel = f"verification/request-{n}.json"
        text = f'{{"schema": "{n}"}}\n'
        (repo / rel).write_text(text, encoding="utf-8")
        reqs[n] = (rel, T._sha256_text(text))
    rtl = ("rtl/dut.v", T._sha256_text(T.DUMMY_RTL))
    plan = [("demo", OLD_ID, ["a"]), ("demo", "20260101-000005-abc1234", ["a"]),
            ("multi", OLD_ID, ["a", "b"])]
    for exp, rid, ns in plan:
        records_dir(repo, exp).mkdir(parents=True, exist_ok=True)
        T.record_path(repo, exp, rid).write_text(
            T.make_record(rid, exp, inputs=[rtl, *[reqs[n] for n in ns]]), encoding="utf-8")
    return finalize_fixture_repo(repo, STUB_XML)


def stale_rtl(repo: Path) -> None:
    (repo / "rtl" / "dut.v").write_text(NEW_RTL, encoding="utf-8")


def stale(repo: Path) -> None:
    stale_rtl(repo)
    T._commit(repo, "change rtl")


def scoped_report_cases(failures: list) -> None:
    with fixture_repo(build_multi, make_stale=True) as repo:
        # An attempted read of the unrelated experiment would fail to decode.
        T.record_path(repo, "multi", OLD_ID).write_bytes(b"\xff")
        code, out = tool(repo, "--only", "demo")
        check("--only reads just the two demo records",
              code == 1 and out.count("STALE: verification/records/demo/") == 2, out, failures)
        for name in ("unknown", "*", "../demo", ""):
            code, out = tool(repo, "--only", name)
            check(f"--only {name!r} has no records",
                  (code, out) == (0, "no stale live records\n"), out, failures)
        code, out = tool(repo, "--collapse", "signoff-baseline")
        check("--collapse reads just its own experiment",
              code == 0 and "nothing to collapse" in out, out, failures)


def input_path_spelling_cases(failures: list) -> None:
    for rel in ("rtl/dut.v/", "rtl/dut.v/."):
        with fixture_repo(build, rtl_path=rel, make_stale=True) as repo:
            code, out = tool(repo, "--rerun", "--only", "demo", "--klt", "./klt-stub")
            check(f"--rerun skips directory spelling {rel!r}",
                  (code, out) == (0, "no stale live records\n") and records(repo) == [OLD_ID],
                  out, failures)

    rel = "./rtl//dut.v"
    with fixture_repo(build, rtl_path=rel, make_stale=True) as repo:
        code, out = tool(repo, "--only", "demo")
        check("leading ./ and internal separators still name the tracked input",
              code == 1 and f"input {rel}: recorded" in out, out, failures)


def pathspec_report_cases(failures: list) -> None:
    """A spelling Git may read as pathspec syntax gets Git's own tracking
    decision with the original spelling -- the linter's rule (#723) -- instead
    of literal membership in the index inventory, which admits the committed
    file `:notes.txt` that Git says names nothing (#740). Ordinary inputs keep
    the batched inventory and the per-report hash cache (#724)."""
    import _repo_utils
    import remint_records as rr

    wildcard = "rtl/a*b.v"
    with fixture_repo(build) as repo:
        (repo / T.NOTES_NAME).write_text(T.NOTES_BODY, encoding="utf-8")
        (repo / wildcard).write_text(T.DUMMY_RTL, encoding="utf-8")
        T._commit(repo, "fixture: track the pathspec-sensitive inputs")
        (repo / T.NOTES_NAME).write_text("changed\n", encoding="utf-8")
        (repo / wildcard).write_text(NEW_RTL, encoding="utf-8")
        (repo / "rtl" / "dut.v").write_text(NEW_RTL, encoding="utf-8")
        inputs = [{"path": p, "content_hash": T._sha256_text(old)} for p, old in (
            (T.NOTES_NAME, T.NOTES_BODY), (wildcard, T.DUMMY_RTL), ("rtl/dut.v", T.DUMMY_RTL))]
        leaves = [(T.record_path(repo, "demo", rid), {"provenance": {"inputs": inputs}})
                  for rid in LEAF_IDS]
        with (patch.object(rr, "REPO_ROOT", repo), patch.object(rr.cr, "REPO_ROOT", repo),
              patch.object(rr.cr, "RECORDS_ROOT", repo / "verification/records"),
              patch.object(_repo_utils, "REPO_ROOT", repo),
              patch.object(subprocess, "run", wraps=subprocess.run) as git,
              patch.object(rr, "sha256_of", wraps=rr.sha256_of) as sha):
            report = rr.stale_report(leaves)
        new = T._sha256_text(NEW_RTL)
        expected = [(wildcard, T._sha256_text(T.DUMMY_RTL), new),
                    ("rtl/dut.v", T._sha256_text(T.DUMMY_RTL), new)]
        check("the pathspec spelling names no input; inputs Git tracks stay stale",
              [(e["record_id"], e["stale"]) for e in report]
              == [(rid, expected) for rid in LEAF_IDS], str(report), failures)
        scans = [c.args[0] for c in git.call_args_list if "--error-unmatch" not in c.args[0]]
        lookups = [c.args[0] for c in git.call_args_list if "--error-unmatch" in c.args[0]]
        check("one inventory scan, one Git lookup per pathspec spelling, one hash per input",
              scans == [["git", "ls-files", "-z"]]
              and lookups == [["git", "ls-files", "-z", "--error-unmatch", "--", p]
                              for p in (T.NOTES_NAME, wildcard)]
              and [c.args[0].resolve() for c in sha.call_args_list]
              == [(repo / wildcard).resolve(), (repo / "rtl/dut.v").resolve()],
              str((git.call_args_list, sha.call_args_list)), failures)

    pattern = ":*.txt"
    with fixture_repo(build, with_request=False, rtl_path=pattern) as repo:
        (repo / pattern).write_text(T.DUMMY_RTL, encoding="utf-8")
        T._track_non_utf8_empty(
            repo, b"note\xff.txt", "fixture: track a non-UTF-8 filename matching the input pathspec"
        )
        code, out = T.run_linter(repo)
        check("linter accepts a pathspec with a non-UTF-8 match", code == 0, out, failures)
        code, out = tool(repo)
        check("report accepts a fresh input with a non-UTF-8 pathspec match",
              (code, out) == (0, "no stale live records\n"), out, failures)
        (repo / pattern).write_text(NEW_RTL, encoding="utf-8")
        code, out = tool(repo)
        check("report detects a change to that same input",
              code == 1 and f"input {pattern}: recorded" in out, out, failures)


def cached_report_cases(failures: list) -> None:
    import _repo_utils
    import remint_records as rr

    with fixture_repo(build) as repo:
        # The first index entry starts with a space and contains a carriage
        # return. Text-mode git output would strip or translate these bytes.
        rel = "./ bench\rinput.v"
        (repo / rel).write_text(T.DUMMY_RTL, encoding="utf-8")
        missing_request = "verification/request-missing.json"
        exempt = "layout/toolchain.json"
        (repo / exempt).parent.mkdir()
        (repo / exempt).touch()
        (repo / "missing").touch()
        outside = repo.parent / "outside"
        outside.touch()
        (repo / "escape").symlink_to(outside)
        (repo / "directory").symlink_to("rtl", target_is_directory=True)
        T._commit(repo, "track input paths")
        (repo / "missing").unlink()
        (repo / "untracked").touch()

        old_hash = T._sha256_text("")
        inputs = [{"path": p, "content_hash": old_hash}
                  for p in (rel, missing_request, "missing", "untracked", "escape", "directory", exempt)]
        leaves = [(T.record_path(repo, "demo", rid), {"provenance": {"inputs": inputs}})
                  for rid in LEAF_IDS]
        with (patch.object(rr, "REPO_ROOT", repo), patch.object(rr.cr, "REPO_ROOT", repo),
              patch.object(rr.cr, "RECORDS_ROOT", repo / "verification/records"),
              patch.object(_repo_utils, "REPO_ROOT", repo),
              patch.object(subprocess, "run", wraps=subprocess.run) as git,
              patch.object(rr, "sha256_of", wraps=rr.sha256_of) as sha):
            check("empty report skips git", rr.stale_report([]) == [] and not git.called,
                  str(git.call_args_list), failures)
            report = rr.stale_report(leaves)
            expected = [(rel, old_hash, T._sha256_text(T.DUMMY_RTL))]
            check("both leaves report the shared input and list the missing request",
                  [(e["record_id"], e["stale"], e["requests"]) for e in report]
                  == [(rid, expected, [missing_request]) for rid in LEAF_IDS], str(report), failures)
            check("one tracked-file scan and one hash for the two leaves",
                  [call.args[0] for call in git.call_args_list] == [["git", "ls-files", "-z"]]
                  and [call.args[0] for call in sha.call_args_list] == [repo / rel],
                  str((git.call_args_list, sha.call_args_list)), failures)
            (repo / rel).write_bytes(b"")
            check("a new report sees a changed file", rr.stale_report(leaves) == [], "", failures)


# --- #472: --collapse ---------------------------------------------------------


def build_collapsible(tmp: Path, leaves: int = 2, claim_vary: bool = False,
                      with_request: bool = False) -> Path:
    """Experiment `signoff-baseline` with N interchangeable live leaves
    (identical inputs, claim and result), optionally hashing a request
    file, optionally one leaf asserting a different claim."""
    repo = init_fixture_repo(tmp, *SCRIPTS)
    inputs = [("rtl/dut.v", T._sha256_text(T.DUMMY_RTL))]
    if with_request:
        (repo / REQ).write_text('{"schema": "demo"}\n', encoding="utf-8")
        inputs.append((REQ, T._sha256_text('{"schema": "demo"}\n')))
    records_dir(repo, "signoff-baseline").mkdir(parents=True)
    for i in range(leaves):
        rid = f"20260101-{i:06d}-abc1234"
        text = T.make_record(rid, "signoff-baseline", inputs=inputs)
        if claim_vary and i == 1:
            text = text.replace("fixture claim", "a different claim")
        T.record_path(repo, "signoff-baseline", rid).write_text(text, encoding="utf-8")
    return finalize_fixture_repo(repo)


LEAF_IDS = ["20260101-000000-abc1234", "20260101-000001-abc1234"]


def collapse_cases(failures: list) -> None:
    with fixture_repo(build_collapsible) as repo:
        code, out = tool(repo, "--collapse", "demo")
        check("--collapse refuses a non-interchangeable experiment",
              code == 1 and "refuses" in out and "--rerun" not in out.splitlines()[0]
              and records(repo, "signoff-baseline") == LEAF_IDS, out, failures)

    with fixture_repo(build_collapsible) as repo:
        code, out = tool(repo, "--collapse", "signoff-baseline")
        check("--collapse with nothing stale mints nothing",
              code == 0 and "nothing to collapse" in out
              and records(repo, "signoff-baseline") == LEAF_IDS, out, failures)

    with fixture_repo(build_collapsible, with_request=True, make_stale=True) as repo:
        code, out = tool(repo, "--collapse", "signoff-baseline")
        check("--collapse refuses stale leaves that hash request files",
              code == 1 and "--rerun" in out
              and records(repo, "signoff-baseline") == LEAF_IDS, out, failures)

    with fixture_repo(build_collapsible, claim_vary=True, make_stale=True) as repo:
        code, out = tool(repo, "--collapse", "signoff-baseline")
        check("--collapse refuses leaves with differing claims",
              code == 1 and "not interchangeable" in out
              and records(repo, "signoff-baseline") == LEAF_IDS, out, failures)

    with fixture_repo(build_collapsible, make_stale=True) as repo:
        code, out = tool(repo, "--collapse", "signoff-baseline", "--rerun")
        check("--collapse and --rerun are mutually exclusive",
              code == 2 and "not allowed with argument" in out, out, failures)

    with fixture_repo(build_collapsible, make_stale=True) as repo:
        olds = {rid: T.record_path(repo, "signoff-baseline", rid).read_text(encoding="utf-8")
                for rid in LEAF_IDS}
        code, out = tool(repo, "--collapse", "signoff-baseline")
        new = [r for r in records(repo, "signoff-baseline") if r not in LEAF_IDS]
        check("--collapse mints exactly one record for two stale leaves",
              code == 0 and len(new) == 1 and "MINTED" in out
              and "collapses 2 stale live leaves" in out, out, failures)
        if new:
            text = T.record_path(repo, "signoff-baseline", new[0]).read_text(encoding="utf-8")
            check("collapsed record's supersedes lists both leaves",
                  f'"supersedes": [\n    "{LEAF_IDS[0]}",\n    "{LEAF_IDS[1]}"\n  ]' in text
                  and T._sha256_text(NEW_RTL) in text, text, failures)
            check("collapsed record fails closed on the Result/Run configuration placeholders",
                  "- **Result**: (fill in)" in text
                  and "- **Run configuration**: (fill in)" in text
                  and "no run was performed" in text, text, failures)
            check("old leaves are byte-identical (append-only)",
                  all(T.record_path(repo, "signoff-baseline", r).read_text(encoding="utf-8") == olds[r]
                      for r in LEAF_IDS), "", failures)
            T._commit(repo, "collapse mint")
            r = lint(repo)
            check("linter rejects the collapse mint until the placeholders are filled",
                  r.returncode == 1 and "empty/placeholder" in r.stdout
                  and "`Result`" in r.stdout and "`Run configuration`" in r.stdout,
                  r.stdout, failures)
            filled = (text
                      .replace("- **Result**: (fill in)",
                               "- **Result**: **Overall: PASS** (re-run by hand)")
                      .replace("- **Run configuration**: (fill in)",
                               "- **Run configuration**: re-run by hand")
                      .replace("- **Design provenance**: (fill in)",
                               "- **Design provenance**: rtl re-run by hand"))
            T.record_path(repo, "signoff-baseline", new[0]).write_text(filled, encoding="utf-8")
            T._commit(repo, "fill the placeholders")
            r = lint(repo)
            check("filled collapse mint passes the real linter", r.returncode == 0,
                  r.stdout, failures)
            # Exactly one live record remains: the next change stales one record.
            (repo / "rtl" / "dut.v").write_text(NEW_RTL + "// v3\n", encoding="utf-8")
            T._commit(repo, "v3")
            code, out = tool(repo)
            stale_lines = [l for l in out.splitlines() if l.startswith("STALE")]
            check("two leaves collapsed to one live record",
                  code == 1 and stale_lines == [
                      f"STALE: verification/records/signoff-baseline/records/{new[0]}.md"
                  ], out, failures)


def wrapped_result(text: str, verdict: str, indent: str) -> str:
    """Give a leaf's Result a first line shared by every leaf and a wrapped
    continuation (indented or flush-left) that carries the verdict."""
    return text.replace(
        "- **Result**: **Overall: PASS** (fixture)",
        f"- **Result**: Item 9 status\n{indent}{verdict} (wrapped)",
    ).replace(
        "- **Run configuration**: fixture run, no real simulator invoked",
        f"- **Run configuration**: fixture run\n{indent}run configuration tail",
    )


def collapse_wrapped_cases(failures: list) -> None:
    differ = dict(zip(LEAF_IDS, ("PASS", "FAIL")))
    for label, indent in (("indented", "  "), ("flush-left", "")):
        with fixture_repo(build_collapsible) as repo:
            commit_leaves(repo, lambda rid, text, indent=indent:
                          wrapped_result(text, differ[rid], indent))
            code, out = tool(repo, "--collapse", "signoff-baseline")
            check(f"--collapse refuses leaves whose {label} Result continuations differ",
                  code == 1 and "not interchangeable" in out
                  and records(repo, "signoff-baseline") == LEAF_IDS, out, failures)

        with fixture_repo(build_collapsible) as repo:
            commit_leaves(repo, lambda rid, text, indent=indent:
                          wrapped_result(text, "PASS", indent))
            code, out = tool(repo, "--collapse", "signoff-baseline")
            new = [r for r in records(repo, "signoff-baseline") if r not in LEAF_IDS]
            check(f"--collapse accepts identical {label} wrapped Results", code == 0
                  and len(new) == 1, out, failures)
            if new:
                text = T.record_path(repo, "signoff-baseline", new[0]).read_text(encoding="utf-8")
                check(f"collapsed record replaces the whole {label} wrapped Result body",
                      "- **Result**: (fill in)" in text and "PASS (wrapped)" not in text
                      and "run configuration tail" not in text, text, failures)

    with fixture_repo(build_collapsible, make_stale=True) as repo:
        code, out = tool(repo, "--collapse", "signoff-baseline")
        first = [r for r in records(repo, "signoff-baseline") if r not in LEAF_IDS]
        draft = T.record_path(repo, "signoff-baseline", first[0]) if first else None
        if draft:
            edited = draft.read_text(encoding="utf-8") + "\noperator note\n"
            draft.write_text(edited, encoding="utf-8")
        code2, out2 = tool(repo, "--collapse", "signoff-baseline")
        check("a repeat --collapse points at the pending draft and mints nothing",
              code == 0 and code2 == 1 and "already pending" in out2
              and bool(draft) and first[0] in out2
              and [r for r in records(repo, "signoff-baseline") if r not in LEAF_IDS] == first
              and draft.read_text(encoding="utf-8") == edited, out2, failures)


def mixed_list_cases(failures: list) -> None:
    """A valid entry beside an invalid sibling still supersedes its target in
    the minter's liveness view (#472)."""
    for label, sibs in (("an int", [7]), ("nulls", [None, None]),
                        ("a duplicate", None)):
        with fixture_repo(build_collapsible, leaves=3) as repo:
            ids = [f"20260101-{i:06d}-abc1234" for i in range(3)]
            sup = ([ids[0], *sibs] if sibs is not None
                   else [ids[0], ids[0], ids[1]])
            nid = "20260102-000000-abc1234"
            T.record_path(repo, "signoff-baseline", nid).write_text(
                T.make_record(nid, "signoff-baseline", supersedes=sup,
                              inputs=[("rtl/dut.v", T._sha256_text(T.DUMMY_RTL))]),
                encoding="utf-8")
            stale_rtl(repo)
            T._commit(repo, "mixed list")
            code, out = tool(repo)
            stale_ids = {l.rsplit("/", 1)[-1][:-3] for l in out.splitlines()
                         if l.startswith("STALE")}
            expected = {ids[1], ids[2], nid} if sibs is not None else {ids[0], ids[2], nid}
            check(f"minter keeps a valid entry beside {label} effective",
                  code == 1 and stale_ids == expected, out, failures)


def tool(repo: Path, *args: str, broker: str | None = None,
         cwd: Path | None = None) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k != "KLT_ARTIFACT_BROKER"}
    if broker:
        env["KLT_ARTIFACT_BROKER"] = broker
    r = subprocess.run([sys.executable, str(repo / "verification" / "remint_records.py"), *args],
                       cwd=cwd or repo, capture_output=True, text=True, env=env)
    return r.returncode, r.stdout + r.stderr


def check(name: str, ok: bool, out: str, failures: list) -> None:
    print(("OK:   " if ok else "FAIL: ") + name)
    if not ok:
        failures.append(name)
        print("  | " + out.replace("\n", "\n  | "))


def lint(repo: Path, require_append_only: bool = True) -> subprocess.CompletedProcess:
    args = [sys.executable, str(repo / "verification" / "check_records.py"),
            "--base-ref", T.BASE_REF]
    if require_append_only:
        args.append("--require-append-only")
    return subprocess.run(args, cwd=repo, capture_output=True, text=True)


_TEMPLATE_CACHE: ContextVar[tuple[Path, dict[tuple, Path]] | None] = ContextVar(
    "template_cache", default=None)


@contextlib.contextmanager
def fixture_repo(build, *args, make_stale: bool = False, **kwargs):
    """Yield an isolated repo. Clone a shared template during main(), or
    build the fixture directly when a case is run on its own."""
    with tempfile.TemporaryDirectory(prefix="remint-selftest-") as d:
        cache = _TEMPLATE_CACHE.get()
        if cache is None:
            repo = build(Path(d), *args, **kwargs)
            if make_stale:
                stale(repo)
        else:
            home, templates = cache
            clean = (build, args, tuple(sorted(kwargs.items())))
            if clean not in templates:
                templates[clean] = build(home / str(len(templates)), *args, **kwargs)
            template = templates[clean]
            if make_stale:
                key = (*clean, True)
                if key not in templates:
                    variant = shutil.copytree(template, home / str(len(templates)), symlinks=True)
                    stale(variant)
                    templates[key] = variant
                template = templates[key]
            repo = shutil.copytree(template, Path(d).resolve() / "fixture", symlinks=True)
        yield repo


def commit_leaves(repo: Path, edit) -> None:
    for rid in LEAF_IDS:
        p = T.record_path(repo, "signoff-baseline", rid)
        p.write_text(edit(rid, p.read_text(encoding="utf-8")), encoding="utf-8")
    stale_rtl(repo)
    T._commit(repo, "edit leaves")


def collapse_boundary_cases(failures: list) -> None:
    """Comparison and replacement share one complete field boundary; an
    unidentifiable field refuses the mint (#477 review)."""
    def blank_indented(verdict):
        def edit(rid, text):
            v = verdict[rid]
            return text.replace(
                "- **Result**: **Overall: PASS** (fixture)",
                f"\n  - **Result**: Item 9 status\n  {v} (indented)",
            ).replace(
                "- **Run configuration**: fixture run, no real simulator invoked",
                f"\n - **Run configuration**: fixture run {v}",
            )
        return edit

    def second_para(field, value, verdict, paragraph="  {verdict} second paragraph"):
        def edit(rid, text):
            tail = paragraph.format(verdict=verdict[rid])
            return text.replace(
                f"- **{field}**: {value}",
                f"- **{field}**: Item 9 status\n\n{tail}")
        return edit

    claim = "`docs/baseline.md#the-measurement` -- fixture claim"
    result = "**Overall: PASS** (fixture)"
    differ = dict(zip(LEAF_IDS, ("PASS", "FAIL")))
    same = dict(zip(LEAF_IDS, ("PASS", "PASS")))
    cases = (
        ("blank-line indented field bullets", blank_indented),
        ("a Claim second paragraph", lambda v: second_para("Claim", claim, v)),
        ("a Result second paragraph", lambda v: second_para("Result", result, v)),
    )
    for label, mk in cases:
        with fixture_repo(build_collapsible) as repo:
            commit_leaves(repo, mk(differ))
            code, out = tool(repo, "--collapse", "signoff-baseline")
            check(f"--collapse mints nothing for conflicting leaves ({label})",
                  code == 1 and records(repo, "signoff-baseline") == LEAF_IDS, out, failures)
        with fixture_repo(build_collapsible) as repo:
            commit_leaves(repo, mk(same))
            code, out = tool(repo, "--collapse", "signoff-baseline")
            new = [r for r in records(repo, "signoff-baseline") if r not in LEAF_IDS]
            check(f"--collapse accepts equivalent leaves ({label})",
                  code == 0 and len(new) == 1, out, failures)
            if new:
                text = T.record_path(repo, "signoff-baseline", new[0]).read_text(encoding="utf-8")
                check(f"draft drops every inherited Result/Run configuration line ({label})",
                      "(indented)" not in text and "fixture run PASS" not in text
                      and ("second paragraph" in text) == ("Claim" in label), text, failures)
                T._commit(repo, "draft")
                r = lint(repo)
                check(f"draft fails lint on Result and Run configuration ({label})",
                      r.returncode == 1 and "`Result`" in r.stdout
                      and "`Run configuration`" in r.stdout, r.stdout, failures)

    for label, field, value, verdicts, paragraph in (
        ("flush-left prose", "Result", result, differ, "{verdict} second paragraph"),
        ("blockquote", "Result", result, differ, "> {verdict}"),
        ("fenced code", "Result", result, differ, "```\n{verdict}\n```"),
        ("matching prose", "Run configuration", "fixture run, no real simulator invoked",
         same, "{verdict} second paragraph"),
    ):
        with fixture_repo(build_collapsible) as repo:
            commit_leaves(repo, second_para(field, value, verdicts, paragraph))
            code, out = tool(repo, "--collapse", "signoff-baseline")
            check(f"--collapse refuses {label} after a blank line in {field}",
                  code == 1 and f"`{field}`" in out and "ambiguous" in out
                  and records(repo, "signoff-baseline") == LEAF_IDS, out, failures)

    with fixture_repo(build_collapsible) as repo:
        commit_leaves(repo, lambda rid, t: t + "- **Result**: a second Result bullet\n")
        code, out = tool(repo, "--collapse", "signoff-baseline")
        check("--collapse refuses a leaf with a repeated required field",
              code == 1 and "not identifiable exactly once" in out
              and records(repo, "signoff-baseline") == LEAF_IDS, out, failures)


def collapse_successor_cases(failures: list) -> None:
    """The successor cites its own evidence, not the predecessor's."""
    with fixture_repo(build_collapsible) as repo:

        def edit(rid, text):
            return (text.replace("- **Links**: Design under test: `rtl/dut.v`",
                                 f"- **Links**: [verdict](../artifacts/{rid}/report.json)")
                    .replace("rtl (`rtl/dut.v` @ `" + "0" * 40 + "`)",
                             "rtl at `" + "0" * 40 + "`"))
        commit_leaves(repo, edit)
        code, out = tool(repo, "--collapse", "signoff-baseline")
        new = [r for r in records(repo, "signoff-baseline") if r not in LEAF_IDS]
        check("--collapse mints for leaves with artifact links", code == 0 and len(new) == 1,
              out, failures)
        if new:
            text = T.record_path(repo, "signoff-baseline", new[0]).read_text(encoding="utf-8")
            prose = text.split("-->", 1)[1]
            check("successor heading uses the new ID",
                  f"# Record {new[0]}" in prose and f"# Record {LEAF_IDS[1]}" not in prose,
                  text, failures)
            check("record-specific links point at the successor's artifacts",
                  f"../artifacts/{new[0]}/report.json" in prose
                  and f"artifacts/{LEAF_IDS[1]}/" not in prose, text, failures)
            check("run-specific Design provenance must be filled and the old one is historical",
                  "- **Design provenance**: (fill in)" in prose
                  and "Historical, from the predecessor" in prose, text, failures)
            T._commit(repo, "draft")
            r = lint(repo)
            check("lint requires Design provenance to be completed",
                  r.returncode == 1 and "`Design provenance`" in r.stdout, r.stdout, failures)

    with fixture_repo(build_collapsible) as repo:
        commit_leaves(repo, lambda rid, t: t.replace(
            "N/A (fixture)", f"N/A, derived from {rid} elsewhere"))
        code, out = tool(repo, "--collapse", "signoff-baseline")
        check("--collapse refuses when a kept block cites the predecessor ambiguously",
              code == 1 and "nothing minted" in out
              and records(repo, "signoff-baseline") == LEAF_IDS, out, failures)


# --- #1081: --refresh-baseline -------------------------------------------------
# One real render stands in for the runner: the fixture's
# scripts/signoff-report.sh is a stub under the real script's exit contract
# (0 once the report is written, unmet items included), driving a klt stub
# whose `signoff` exits 3 -- "at least one T1 item unmet" -- and whose
# `version --format json` is the identity the record commits.

BASE_IDENTITY = {"schema_version": 1, "version": "9.9.9", "git_commit": "f" * 40,
                 "git_tag": "v9.9.9", "is_release": True,
                 "grading_ruleset_id": "sha256:" + "1" * 64}
BASE_ITEMS = [
    {"tier": "T1", "id": 1, "status": "met"},
    {"tier": "T1", "id": 2, "status": "met"},
    {"tier": "T1", "id": 3, "status": "unmet", "reason": "check_failed"},
    {"tier": "T1", "id": 4, "partition": "digital", "status": "met_by_composition",
     "reason": "composed_from_sub_blocks_only"},
    {"tier": "T1", "id": 6, "status": "not_applicable"},
    {"tier": "T2", "id": 12, "status": "unmet", "reason": "tier_not_supported"},
]
BASE_REPORT = {"schema_version": 1, "block": "fixture", "kind": "digital", "tier": None,
               "t1_item_count": 11, "t1_met_count": 2, "t1_not_applicable_count": 1,
               "build": {"version": "9.9.9"}, "items": BASE_ITEMS}


def _heredoc(doc: dict) -> str:
    return "cat <<'JSON'\n" + json.dumps(doc, indent=2) + "\nJSON\n"


BASE_KLT = ("#!/bin/sh\ncase \"$1\" in\n  version)\n" + _heredoc(BASE_IDENTITY)
            + "  exit 0;;\n  signoff)\n" + _heredoc(BASE_REPORT)
            + "  exit 3;;\nesac\nexit 1\n")
# Exit 3 from `klt signoff` is the normal all-unmet render; the runner maps it to 0.
BASE_MANIFEST = "manifests/sg13cmos5l-protocol-emulator.json"
BASE_MANIFEST_TEXT = json.dumps({"evidence": {"3": {"file": "rtl/dut.v"}}})
BASE_RUNNER = (f"""#!/bin/sh
[ "$1" = --out ] || {{ echo "usage: --out FILE" >&2; exit 1; }}
[ -n "${{KLT_BIN:-}}" ] || {{ echo "KLT_BIN unset" >&2; exit 1; }}
"$KLT_BIN" signoff --manifest {BASE_MANIFEST} --format json > "$2"
case $? in 0|3) exit 0 ;; *) exit 1 ;; esac
""")
BASE_RUNNER_FAIL = "#!/bin/sh\necho 'error: klt signoff exitted 1' >&2\nexit 1\n"
# The digest of the report bytes the stub commits (klt's serialization plus
# its trailing newline), as the record's Result states it.
BASE_DIGEST = hashlib.sha256((json.dumps(BASE_REPORT, indent=2) + "\n").encode()).hexdigest()
EXTRA_INPUT = "docs/other.md"
EXTRA_BODY = "other evidence\n"


def build_baseline(tmp: Path, leaves: int = 1, vary: bool = False,
                   extra_input: bool = False, runner: str = BASE_RUNNER,
                   klt: str = BASE_KLT) -> Path:
    """Experiment `signoff-baseline` with N live leaves. `vary` gives the
    first leaf its own claim and result; `extra_input` has the second leaf
    hash `docs/other.md` instead of the RTL, so an RTL change leaves that
    sibling fresh while the first goes stale. The runner stub is committed
    as `scripts/signoff-report.sh`."""
    repo = init_fixture_repo(tmp, *SCRIPTS)
    (repo / "scripts").mkdir()
    (repo / "scripts" / "signoff-report.sh").write_text(runner, encoding="utf-8")
    shutil.copyfile(T.SCRIPT_DIR.parent / "scripts" / "signoff_movement_diff.py",
                    repo / "scripts" / "signoff_movement_diff.py")
    (repo / BASE_MANIFEST).parent.mkdir()
    (repo / BASE_MANIFEST).write_text(BASE_MANIFEST_TEXT, encoding="utf-8")
    (repo / EXTRA_INPUT).parent.mkdir(parents=True)
    (repo / EXTRA_INPUT).write_text(EXTRA_BODY, encoding="utf-8")
    records_dir(repo, "signoff-baseline").mkdir(parents=True)
    for i in range(leaves):
        rid = f"20260101-{i:06d}-abc1234"
        inputs = [("rtl/dut.v", T._sha256_text(T.DUMMY_RTL))]
        if i == 1 and extra_input:
            inputs = [(EXTRA_INPUT, T._sha256_text(EXTRA_BODY))]
        text = T.make_record(rid, "signoff-baseline", inputs=inputs)
        if i == 0 and vary:
            text = text.replace("fixture claim", "the branch's own claim").replace(
                "**Overall: PASS** (fixture)", "**Overall: FAIL** (branch)")
        T.record_path(repo, "signoff-baseline", rid).write_text(text, encoding="utf-8")
    return finalize_fixture_repo(repo, klt)


def baseline_artifacts(repo: Path, new_id: str) -> Path:
    return repo / "verification" / "records" / "signoff-baseline" / "artifacts" / new_id


def new_baseline(repo: Path) -> list[str]:
    return [r for r in records(repo, "signoff-baseline") if r not in LEAF_IDS]


def refresh_baseline_cases(failures: list) -> None:
    klt = lambda repo: str(repo / "klt-stub")

    with fixture_repo(build_baseline, make_stale=True) as repo:
        before = {r: T.record_path(repo, "signoff-baseline", r).read_text(encoding="utf-8")
                  for r in LEAF_IDS[:1]}
        code, out = tool(repo, "--refresh-baseline", "--klt", klt(repo))
        new = new_baseline(repo)
        check("a single stale leaf: one record minted, superseding it by id",
              code == 0 and len(new) == 1 and "MINTED" in out
              and f"supersedes 1 live record: {LEAF_IDS[0]}" in out, out, failures)
        if not new:
            return
        nid = new[0]
        text = T.record_path(repo, "signoff-baseline", nid).read_text(encoding="utf-8")
        meta = json.loads(text.split("-->", 1)[0].split("record-meta", 1)[1])
        check("refresh supersedes exactly the live leaf and re-hashes its input",
              meta["supersedes"] == LEAF_IDS[0] and meta["git_revision"] == T._git(repo, "rev-parse", "HEAD").strip()
              and meta["provenance"]["klt_version"] == "9.9.9"
              and meta["provenance"]["inputs"] == [
                  {"path": "rtl/dut.v", "content_hash": T._sha256_text(NEW_RTL)},
                  {"path": BASE_MANIFEST, "content_hash": T._sha256_text(BASE_MANIFEST_TEXT)}],
              text, failures)
        check("Result renders each T1 row, partition, status and applicable reason",
              "- **Result**: 2 of 11 T1 items met; item 1 met; item 2 met; "
              "item 3 unmet (check_failed); item 4.digital met_by_composition "
              "(composed_from_sub_blocks_only); item 6 not_applicable; the overall tier is `null`" in text
              and "tier_not_supported" not in text
              and f"report SHA-256 `{BASE_DIGEST}`" in text,
              text, failures)
        check("Supersedes prose names the stale input; grader identity is the stub's",
              f"`{LEAF_IDS[0]}` -- hashed input(s) changed: `rtl/dut.v`" in text
              and "klt 9.9.9, tag `v9.9.9`; grading ruleset" in text
              and "a release build" in text, text, failures)
        art = baseline_artifacts(repo, nid)
        check("own artifacts committed: the rendered report and the grader identity",
              (art / "signoff-report.json").is_file() and (art / "klt-version.json").is_file()
              and json.loads((art / "signoff-report.json").read_text(encoding="utf-8")) == BASE_REPORT
              and json.loads((art / "klt-version.json").read_text(encoding="utf-8")) == BASE_IDENTITY
              and f"../artifacts/{nid}/signoff-report.json" in text
              and f"../artifacts/{nid}/klt-version.json" in text, "", failures)
        check("the stale leaf is byte-identical (append-only)",
              all(T.record_path(repo, "signoff-baseline", r).read_text(encoding="utf-8") == t
                  for r, t in before.items()), "", failures)
        T._commit(repo, "refresh mint")
        r = lint(repo)
        check("refreshed record passes the real linter with no manual edits",
              r.returncode == 0, r.stdout + r.stderr, failures)

    with fixture_repo(build_baseline, leaves=2, vary=True, extra_input=True,
                      make_stale=True) as repo:
        olds = {r: T.record_path(repo, "signoff-baseline", r).read_text(encoding="utf-8")
                for r in LEAF_IDS}
        report_code, report_out = tool(repo)
        check("control: the default report sees only the stale leaf; the sibling is fresh",
              report_code == 1 and [l for l in report_out.splitlines() if l.startswith("STALE")] == [
                  f"STALE: verification/records/signoff-baseline/records/{LEAF_IDS[0]}.md"], report_out, failures)
        code, out = tool(repo, "--refresh-baseline", "--klt", klt(repo))
        new = new_baseline(repo)
        check("divergent leaves (claim, result, inputs) plus a fresh sibling: one record supersedes all",
              code == 0 and len(new) == 1
              and f"supersedes 2 live records: {LEAF_IDS[0]}, {LEAF_IDS[1]}" in out, out, failures)
        if new:
            text = T.record_path(repo, "signoff-baseline", new[0]).read_text(encoding="utf-8")
            meta = json.loads(text.split("-->", 1)[0].split("record-meta", 1)[1])
            check("supersedes lists exactly the stale and the fresh leaf",
                  meta["supersedes"] == LEAF_IDS, text, failures)
            check("input set is the union of the leaves', re-hashed from the tree",
                  [i["path"] for i in meta["provenance"]["inputs"]] ==
                  [EXTRA_INPUT, "rtl/dut.v", BASE_MANIFEST]
                  and T._sha256_text(NEW_RTL) in text and T._sha256_text(EXTRA_BODY) in text,
                  text, failures)
            check("Supersedes prose tells the stale leaf from the fresh one",
                  f"`{LEAF_IDS[0]}` -- hashed input(s) changed: `rtl/dut.v`" in text
                  and f"`{LEAF_IDS[1]}` -- no hashed input changed" in text, text, failures)
            check("Result comes from the run, not from either leaf",
                  "**Overall: FAIL** (branch)" not in text and "**Overall: PASS** (fixture)" not in text
                  and "2 of 11 T1 items met" in text, text, failures)
            check("both leaves are byte-identical (append-only)",
                  all(T.record_path(repo, "signoff-baseline", r).read_text(encoding="utf-8") == t
                      for r, t in olds.items()), "", failures)
            T._commit(repo, "refresh mint")
            check("linter: the fork is resolved, no manual edits",
                  lint(repo).returncode == 0, "", failures)
            (repo / "rtl" / "dut.v").write_text(NEW_RTL + "// v3\n", encoding="utf-8")
            T._commit(repo, "v3")
            code, out = tool(repo)
            check("afterwards exactly one record is live: the next change stales one",
                  code == 1 and [l for l in out.splitlines() if l.startswith("STALE")] == [
                      f"STALE: verification/records/signoff-baseline/records/{new[0]}.md"], out, failures)

    with fixture_repo(build_baseline, leaves=2) as repo:
        code, out = tool(repo, "--collapse", "signoff-baseline")
        collapse_mints = [r for r in new_baseline(repo)]
        code, out = tool(repo, "--refresh-baseline", "--klt", klt(repo))
        new = new_baseline(repo)
        check("grader-only drift: --collapse mints nothing, the refresh still supersedes both",
              code == 0 and not collapse_mints and len(new) == 1
              and f"supersedes 2 live records: {LEAF_IDS[0]}, {LEAF_IDS[1]}" in out, out, failures)
        if new:
            text = T.record_path(repo, "signoff-baseline", new[0]).read_text(encoding="utf-8")
            check("unchanged input hashes: Supersedes says so for every leaf",
                  text.count("-- no hashed input changed (a baseline fork or grader-only drift)") == 2
                  and T._sha256_text(T.DUMMY_RTL) in text, text, failures)
            T._commit(repo, "refresh mint")
            check("linter: one live baseline, no manual edits",
                  lint(repo).returncode == 0, "", failures)
            code2, out2 = tool(repo, "--refresh-baseline", "--klt", klt(repo))
            later = [r for r in new_baseline(repo) if r != new[0]]
            check("a refresh on a single fresh leaf mints its successor (grader-only drift)",
                  code2 == 0 and len(later) == 1
                  and f"supersedes 1 live record: {new[0]}" in out2, out2, failures)

    with fixture_repo(build_baseline, runner=BASE_RUNNER_FAIL, make_stale=True) as repo:
        code, out = tool(repo, "--refresh-baseline", "--klt", klt(repo))
        check("a failing runner mints nothing: no record, no artifact directory",
              code == 1 and "exited 1" in out and "nothing minted" in out
              and new_baseline(repo) == []
              and not (repo / "verification/records/signoff-baseline/artifacts").exists(), out, failures)

    with fixture_repo(build_baseline, klt="#!/bin/sh\nexit 1\n", make_stale=True) as repo:
        code, out = tool(repo, "--refresh-baseline", "--klt", klt(repo))
        check("a grader that does not identify itself mints nothing",
              code == 1 and "version --format json" in out and "nothing minted" in out
              and new_baseline(repo) == []
              and not (repo / "verification/records/signoff-baseline/artifacts").exists(), out, failures)

    with fixture_repo(build_baseline) as repo:
        stale_rtl(repo)  # modified, uncommitted
        code, out = tool(repo, "--refresh-baseline", "--klt", klt(repo))
        check("a dirty tracked tree is refused before anything runs",
              code == 1 and "commit or stash" in out and new_baseline(repo) == [], out, failures)

    with fixture_repo(build_baseline, make_stale=True) as repo:
        code, out = tool(repo, "--refresh-baseline", "--klt", "uvx --from klayout-tools==9.9.9 klt")
        check("a multi-word --klt is refused (the runner's KLT_BIN is one path)",
              code == 1 and "ONE executable" in out and new_baseline(repo) == [], out, failures)
        code, out = tool(repo, "--refresh-baseline", "--rerun", "--klt", klt(repo))
        check("--refresh-baseline and --rerun are mutually exclusive",
              code == 2 and "not allowed with argument" in out, out, failures)
        code, out = tool(repo, "--refresh-baseline", "--only", "signoff-baseline", "--klt", klt(repo))
        check("--only conflicts with --refresh-baseline", code == 2 and "--only" in out, out, failures)
        for modes in (("--refresh-baseline", "--collapse", "signoff-baseline"),
                      ("--collapse", "signoff-baseline", "--refresh-baseline")):
            code, out = tool(repo, *modes, "--klt", klt(repo))
            check("refresh and collapse cannot be combined in either order",
                  code == 2 and "not allowed with argument" in out
                  and new_baseline(repo) == [], out, failures)

    with fixture_repo(build_baseline, leaves=2, make_stale=True) as repo:
        code, out = tool(repo)
        check("the default report points a stale baseline at the refresh",
              code == 1 and out.count("--refresh-baseline --klt <klt> (every live leaf, stale or not)") == 2
              and "re-mint by hand" not in out, out, failures)
        code, out = tool(repo, "--refresh-baseline", "--klt", klt(repo))
        first = new_baseline(repo)
        code2, out2 = tool(repo, "--refresh-baseline", "--klt", klt(repo))
        check("a repeat refresh points at the pending draft and mints nothing",
              code == 0 and code2 == 1 and "already pending" in out2 and first
              and new_baseline(repo) == first, out2, failures)

    with fixture_repo(build_baseline) as repo:
        # A formerly tracked file has an identical, untracked working copy.
        T._git(repo, "rm", "--cached", "rtl/dut.v")
        T._git(repo, "commit", "-m", "remove tracked input")
        code, out = tool(repo, "--refresh-baseline", "--klt", klt(repo))
        check("untracked working copy cannot supply a pinned input",
              code == 1 and "not tracked by git" in out and not new_baseline(repo)
              and not baseline_artifacts(repo, "").exists(), out, failures)

    with fixture_repo(build_baseline) as repo:
        outside = repo.parent / "outside.v"
        outside.write_text(T.DUMMY_RTL, encoding="utf-8")
        (repo / "rtl/dut.v").unlink()
        (repo / "rtl/dut.v").symlink_to(outside)
        T._commit(repo, "input symlink escapes the repository")
        code, out = tool(repo, "--refresh-baseline", "--klt", klt(repo))
        check("a tracked input resolving outside the repository is refused",
              code == 1 and "resolves outside the repo" in out and not new_baseline(repo),
              out, failures)

    with fixture_repo(build_baseline) as repo:
        path_bin = repo / "path-bin"
        path_bin.mkdir()
        other = path_bin / "klt"
        other.write_text(BASE_KLT.replace("9.9.9", "8.8.8"), encoding="utf-8")
        other.chmod(0o755)
        with patch.dict(os.environ, {"KLT_BIN": klt(repo),
                                    "PATH": str(path_bin) + os.pathsep + os.environ["PATH"]}):
            code, out = tool(repo, "--refresh-baseline")
            new = new_baseline(repo)
            check("omitted --klt honors KLT_BIN before PATH",
                  code == 0 and len(new) == 1
                  and json.loads((baseline_artifacts(repo, new[0]) / "klt-version.json")
                                 .read_text())["version"] == "9.9.9", out, failures)
            T._commit(repo, "first grader refresh")
            code, out = tool(repo, "--refresh-baseline", "--klt", str(other))
            later = [r for r in new_baseline(repo) if r not in new]
            check("explicit --klt takes precedence over inherited KLT_BIN",
                  code == 0 and len(later) == 1
                  and json.loads((baseline_artifacts(repo, later[0]) / "klt-version.json")
                                 .read_text())["version"] == "8.8.8", out, failures)

    # Pause the runner after it has read the graded input. This makes both
    # the revision race and the overlap reproducible, without timing guesses.
    blocking_runner = BASE_RUNNER.replace(
        'case $? in 0|3) exit 0 ;; *) exit 1 ;; esac',
        '''case $? in 0|3) ;; *) exit 1 ;; esac
cat rtl/dut.v > "$READ_INPUT"
printf '%s' "$PWD" > "$READY"
while [ ! -f "$RELEASE" ]; do sleep 0.02; done
exit 0
''')
    for change in ("commit", "dirty", "overlap"):
        with fixture_repo(build_baseline, runner=blocking_runner) as repo:
            ready, release, read_input = (repo / n for n in ("ready", "release", "read-input"))
            env = dict(os.environ, READY=str(ready), RELEASE=str(release),
                       READ_INPUT=str(read_input))
            proc = subprocess.Popen(
                [sys.executable, str(repo / "verification/remint_records.py"),
                 "--refresh-baseline", "--klt", klt(repo)], cwd=repo, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            reached = False
            other_code, other_out = None, ""
            try:
                deadline = time.monotonic() + 20
                while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                reached = ready.exists()
                if reached and change == "overlap":
                    other_code, other_out = tool(repo, "--refresh-baseline", "--klt", klt(repo))
                elif reached:
                    (repo / "rtl/dut.v").write_text(NEW_RTL, encoding="utf-8")
                    if change == "commit":
                        T._git(repo, "add", "rtl/dut.v")
                        T._git(repo, "commit", "-m", "move HEAD during grading")
            finally:
                release.touch()
                out, _ = proc.communicate(timeout=30)
            check(f"{change}: runner read the pinned snapshot, in an independent checkout",
                  reached and read_input.read_text() == T.DUMMY_RTL
                  and Path(ready.read_text()) != repo, out, failures)
            new = new_baseline(repo)
            if change == "overlap":
                check("overlapping refreshes publish exactly one successor",
                      proc.returncode == 0 and other_code == 1
                      and "another baseline mint is in progress" in other_out
                      and len(new) == 1, out + other_out, failures)
                T._commit(repo, "commit the sole refresh draft")
                check("overlapping refresh leaves a lintable tree",
                      lint(repo).returncode == 0, out, failures)
            else:
                check(f"{change}: checkout change during grading refuses publication",
                      proc.returncode == 1 and "checkout changed" in out and not new
                      and not baseline_artifacts(repo, "").exists(), out, failures)


def refresh_pointer_cases(failures: list) -> None:
    """A citation's JSON Pointer selects the envelope whose inputs are pinned,
    for every pointer into one composite file."""
    klt = lambda repo: str(repo / "klt-stub")
    envelope = lambda name: {"provenance": {"input": {"path": name}}}
    composite = {"drc": envelope("drc.gds"), "a/b": [envelope("lvs.gds")]}
    manifest = {"evidence": {
        "3": {"file": "evidence/composite.json", "pointer": "/drc"},
        "4": [{"file": "evidence/composite.json", "pointer": "/a~1b/0"},
              {"file": "evidence/composite.json", "pointer": "/absent"}]}}
    with fixture_repo(build_baseline) as repo:
        (repo / "evidence").mkdir()
        (repo / "evidence/composite.json").write_text(json.dumps(composite), encoding="utf-8")
        for name in ("drc.gds", "lvs.gds"):
            (repo / "evidence" / name).write_text(name, encoding="utf-8")
        (repo / BASE_MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
        T._commit(repo, "cite envelopes by JSON Pointer")
        code, out = tool(repo, "--refresh-baseline", "--klt", klt(repo))
        new = new_baseline(repo)
        text = T.record_path(repo, "signoff-baseline", new[0]).read_text(
            encoding="utf-8") if new else ""
        check("inputs of every pointer-selected envelope are pinned",
              code == 0 and '"evidence/drc.gds"' in text and '"evidence/lvs.gds"' in text,
              out + text, failures)


# Interrupt the publication just after one of its filesystem calls has acted.
INTERRUPTED_REFRESH = """
import os, sys
from pathlib import Path
sys.path.insert(0, "verification")
import remint_records as r
owner, name = {"staging": (Path, "write_text"), "rename": (os, "rename"),
               "link": (os, "link")}[sys.argv[1]]
real = getattr(owner, name)
def interrupted(*args, **kwargs):
    real(*args, **kwargs)
    if sys.argv[1] != "staging" or args[0].name == "record.md":
        raise KeyboardInterrupt
setattr(owner, name, interrupted)
sys.exit(r.main(["--refresh-baseline", "--klt", sys.argv[2]]))
"""


def refresh_interrupt_cases(failures: list) -> None:
    klt = lambda repo: str(repo / "klt-stub")
    for point in ("staging", "rename", "link"):
        with fixture_repo(build_baseline) as repo:
            proc = subprocess.run(
                [sys.executable, "-c", INTERRUPTED_REFRESH, point, klt(repo)],
                cwd=repo, capture_output=True, text=True)
            artifacts = baseline_artifacts(repo, "")
            check(f"interrupted at {point}: no record and no artifact directory left",
                  "KeyboardInterrupt" in proc.stderr and not new_baseline(repo)
                  and not (artifacts.exists() and any(artifacts.iterdir())),
                  proc.stdout + proc.stderr, failures)
            code, out = tool(repo, "--refresh-baseline", "--klt", klt(repo))
            check(f"interrupted at {point}: the retry publishes one complete mint",
                  code == 0 and len(new_baseline(repo)) == 1
                  and [p.name for p in artifacts.iterdir()] == new_baseline(repo),
                  out, failures)


def refresh_merge_cases(failures: list) -> None:
    with fixture_repo(build_baseline) as repo:
        candidate = "measurements/candidate.json"
        (repo / candidate).parent.mkdir()
        layout = "measurements/new-layout.gds"
        spec = "measurements/spec.json"
        (repo / layout).write_text("layout bytes")
        (repo / spec).write_text("{}")
        (repo / candidate).write_text(json.dumps({
            "status": "clean", "file": {"scope": "repo", "path": f"./{layout}"},
            "provenance": {"input": {"content_hash": T._sha256_text("layout bytes")}}}))
        T._commit(repo, "add a candidate measurement")
        T._git(repo, "branch", "update-measurement")
        T._git(repo, "switch", "-c", "use-measurement")
        sub = "manifests/sub-block.json"
        (repo / sub).write_text(json.dumps({"block": "child", "evidence": {"7": EXTRA_INPUT}}))
        manifest = {"evidence": {"3": {"file": candidate},
                                 "5": [[candidate, candidate]],
                                 "6": {"not_applicable": {"spec": {"file": spec},
                                                          "statement": {"file": "rtl/dut.v"}}}},
                    "composed_of": [sub]}
        (repo / BASE_MANIFEST).write_text(json.dumps(manifest))
        T._commit(repo, "switch the DRC citation")
        code, out = tool(repo, "--refresh-baseline", "--klt", str(repo / "klt-stub"))
        new = new_baseline(repo)
        check("refresh after a citation switches paths", code == 0 and len(new) == 1, out, failures)
        if new:
            record = T.record_path(repo, "signoff-baseline", new[0]).read_text()
            meta = json.loads(record.split("-->", 1)[0].split("record-meta", 1)[1])
            inputs = meta["provenance"]["inputs"]
            expected = {"rtl/dut.v", BASE_MANIFEST, candidate, layout, spec, EXTRA_INPUT, sub}
            check("pin the current citations and inherited inputs once each",
                  len(inputs) == len(expected) and {i["path"]: i["content_hash"] for i in inputs}
                  == {p: T._sha256_text((repo / p).read_text()) for p in expected}, record, failures)
            T._commit(repo, "commit the refresh")
            check("citation-change branch passes record lint", lint(repo).returncode == 0, "", failures)
            T._git(repo, "switch", "update-measurement")
            (repo / candidate).write_text('{"status": "violations"}')
            (repo / layout).write_text("revised layout bytes")
            T._commit(repo, "revise the candidate while it is uncited")
            check("measurement-change branch passes record lint", lint(repo).returncode == 0, "", failures)
            T._git(repo, "merge", "--no-edit", "use-measurement")
            result = lint(repo)
            check("the conflict-free merge fails on the newly cited measurement",
                  result.returncode == 1 and candidate in result.stdout and layout in result.stdout
                  and new[0] in result.stdout,
                  result.stdout, failures)

    with fixture_repo(build_baseline) as repo:
        T._git(repo, "switch", "-c", "upstream")
        other = "20260102-010000-abc1234"
        T.record_path(repo, "signoff-baseline", other).write_text(
            T.make_record(other, "signoff-baseline", supersedes=LEAF_IDS[0],
                          inputs=[("rtl/dut.v", T._sha256_text(T.DUMMY_RTL))]))
        T._commit(repo, "independently supersede the original leaf")
        T._git(repo, "switch", "-c", "topic", "HEAD^")
        (repo / EXTRA_INPUT).write_text("topic\n")
        T._commit(repo, "topic work")
        code, out = tool(repo, "--refresh-baseline", "--klt", str(repo / "klt-stub"))
        new = new_baseline(repo)
        check("mint a topic draft before rebasing", code == 0 and len(new) == 1, out, failures)
        if new:
            draft = T.record_path(repo, "signoff-baseline", new[0])
            with draft.open("a") as f:
                f.write("\nReviewer's local edit.\n")
            files = [draft, *baseline_artifacts(repo, new[0]).iterdir()]
            original = {p: p.read_bytes() for p in files}
            T._git(repo, "rebase", "upstream")
            code, out = tool(repo, "--refresh-baseline", "--klt", str(repo / "klt-stub"))
            check("rebased draft is named and preserved with its original artifacts",
                  code == 1 and "already pending" in out and str(draft.relative_to(repo)) in out
                  and set(new_baseline(repo)) == {other, new[0]}
                  and list(baseline_artifacts(repo, "").iterdir()) == [baseline_artifacts(repo, new[0])]
                  and original == {p: p.read_bytes() for p in files}, out, failures)


def refresh_movement_cases(failures: list) -> None:
    """The record discloses what moved against each superseded saved report."""
    old_hash, new_hash = "sha256:" + "a" * 64, "sha256:" + "b" * 64
    old = json.loads(json.dumps(BASE_REPORT))
    old["source_doc_content_hash"] = old_hash
    old["items"][0]["text"] = "old wording"
    old["items"][2].update(status="met", reason=None)
    new = dict(BASE_REPORT, source_doc_content_hash=new_hash)
    klt_text = BASE_KLT.replace(_heredoc(BASE_REPORT), _heredoc(new))
    with fixture_repo(build_baseline, klt=klt_text) as repo:
        shared = "20251231-000000-abc1234"  # the leaf links another record's report
        saved = baseline_artifacts(repo, shared)
        saved.mkdir(parents=True)
        leaf = T.record_path(repo, "signoff-baseline", LEAF_IDS[0])
        with leaf.open("a", encoding="utf-8") as f:
            f.write(f"\n- **Links**: [Signoff report](../artifacts/{shared}/signoff-report.json).\n")
        (saved / "signoff-report.json").write_text(json.dumps(old), encoding="utf-8")
        T._commit(repo, "save the predecessor's report")
        code, out = tool(repo, "--refresh-baseline", "--klt", str(repo / "klt-stub"))
        ids = new_baseline(repo)
        text = T.record_path(repo, "signoff-baseline", ids[0]).read_text(
            encoding="utf-8") if ids else ""
        check("record gives both checklist hashes, changed text and graded moves",
              code == 0 and old_hash in text and new_hash in text
              and "moved T1 item 1 text" in text
              and "graded T1 item 3: met (None) -> unmet (check_failed)" in text,
              out + text, failures)


# Fail like a cross-mount rename for anything staged under the Git directory.
CROSS_DEVICE_REFRESH = """
import errno, os, sys
sys.path.insert(0, "verification")
import remint_records as r
def guard(real):
    def moved(src, dst):
        if ".git" in os.fspath(src).split(os.sep):
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        real(src, dst)
    return moved
os.rename, os.link = guard(os.rename), guard(os.link)
sys.exit(r.main(["--refresh-baseline", "--klt", sys.argv[1]]))
"""


def refresh_staging_cases(failures: list) -> None:
    with fixture_repo(build_baseline) as repo:
        proc = subprocess.run([sys.executable, "-c", CROSS_DEVICE_REFRESH, str(repo / "klt-stub")],
                              cwd=repo, capture_output=True, text=True)
        exp = baseline_artifacts(repo, "").parent
        check("publication never moves files across from the Git directory, and "
              "leaves no staging directory",
              proc.returncode == 0 and len(new_baseline(repo)) == 1
              and not list(exp.glob(".remint-staging-*")), proc.stdout + proc.stderr, failures)


def results_xml_cases(failures: list) -> None:
    """`environment.results_xml` must anchor on REPO_ROOT, never the
    process's cwd, and a reported-but-unreadable XML is an error, not an
    optional extra (#552)."""
    def run_stub(repo: Path, doc: str, *, create: bool = True,
                 cwd: Path | None = None) -> tuple[int, str]:
        """Replace the fixture's `klt` stub with one whose envelope reports
        `doc` as `environment.results_xml`, and re-run through it."""
        (repo / "klt-stub").write_text(stub_with_results(doc, create), encoding="utf-8")
        return tool(repo, "--rerun", "--klt", str(repo / "klt-stub"), cwd=cwd)

    for doc, marker, mint_name, xml_name in (
            ('{"path":"verification/.klt/results.xml","scope":"repo","sha256":"sha256:0000"}',
             "MINTED", "repo-scoped results_xml re-mints from a subdirectory",
             "subdirectory re-mint carries the results XML"),
            ('"verification/.klt/results.xml"', None,
             "legacy relative-string results_xml resolves against REPO_ROOT",
             "legacy string re-mint carries the results XML")):
        with fixture_repo(build, make_stale=True) as repo:
            code, out = run_stub(repo, doc, cwd=repo / "rtl")
            new = [r for r in records(repo) if r != OLD_ID]
            check(mint_name, code == 0 and len(new) == 1
                  and (marker is None or marker in out), out, failures)
            if new:
                xml = (repo / "verification/records/demo/artifacts" / new[0]
                       / "results_icarus.xml")
                check(xml_name, xml.is_file()
                      and xml.read_text(encoding="utf-8") == "xml-doc-for-request-demo",
                      out, failures)

    for name, doc, create in (
            ("missing results_xml (repo-scoped document) fails the re-mint",
             '{"path":"verification/.klt/never-written.xml","scope":"repo"}', False),
            ("missing results_xml (legacy string) fails the re-mint",
             '"verification/.klt/never-written.xml"', False),
            ("unreadable results_xml (external scope) fails the re-mint",
             '{"path":null,"scope":"external"}', True),
            ("unreadable results_xml (unknown scope) fails the re-mint",
             '{"path":"verification/.klt/results.xml","scope":"wat"}', True),
            ("unreadable results_xml (absent scope with a non-null path) fails the re-mint",
             '{"path":"verification/.klt/results.xml","scope":"absent"}', True),
            ("unreadable results_xml (missing scope) fails the re-mint",
             '{"path":"verification/.klt/results.xml"}', True),
            ("repo-scoped path escaping the repo root fails the re-mint",
             '{"path":"../outside-results.xml","scope":"repo"}', False)):
        with fixture_repo(build, make_stale=True) as repo:
            (repo.parent / "outside-results.xml").write_text("outside", encoding="utf-8")
            code, out = run_stub(repo, doc, create=create)
            check(name, code == 1 and records(repo) == [OLD_ID]
                  and "ERROR" in out and "results_xml" in out, out, failures)

    with fixture_repo(build, make_stale=True) as repo:
        code, out = run_stub(repo, '{"path":null,"scope":"absent"}', create=False)
        new = [r for r in records(repo) if r != OLD_ID]
        check("absent results_xml (null path) mints a record",
              code == 0 and len(new) == 1, out, failures)
        if new:
            art = repo / "verification/records/demo/artifacts" / new[0]
            check("absent results_xml mints the envelope only",
                  (art / "klt-functional-verification.json").is_file()
                  and not list(art.glob("results_*.xml")), out, failures)


def rerun_links_cases(failures: list) -> None:
    """A `--rerun` mint retargets the copied Links block's artifact
    references at the successor's own `artifacts/<new-id>/` directory; the
    predecessor stays cited only in the "Re-mint of" note (#588)."""
    with fixture_repo(build) as repo:
        links = (f"[klt result](../artifacts/{OLD_ID}/klt-functional-verification.json), "
                 f"[test cases](../artifacts/{OLD_ID}/results_icarus.xml)")
        inputs = [("rtl/dut.v", T._sha256_text(T.DUMMY_RTL)),
                  (REQ, T._sha256_text('{"schema": "demo"}\n'))]
        T.record_path(repo, "demo", OLD_ID).write_text(
            T.make_record(OLD_ID, "demo", inputs=inputs, links=links),
            encoding="utf-8")
        old_art = repo / "verification/records/demo/artifacts" / OLD_ID
        old_art.mkdir(parents=True)
        (old_art / "klt-functional-verification.json").write_text("{}", encoding="utf-8")
        (old_art / "results_icarus.xml").write_text("<testsuites/>", encoding="utf-8")
        T._commit(repo, "record with artifact links")
        T._git(repo, "update-ref", T.BASE_REF, "HEAD")
        stale(repo)
        (repo / "klt-stub").write_text(STUB_XML, encoding="utf-8")
        code, out = tool(repo, "--rerun", "--klt", str(repo / "klt-stub"))
        new = [r for r in records(repo) if r != OLD_ID]
        check("--rerun mints one superseding record (links fixture)",
              code == 0 and len(new) == 1 and "MINTED" in out, out, failures)
        if new:
            text = T.record_path(repo, "demo", new[0]).read_text(encoding="utf-8")
            check("re-minted [klt result]/[test cases] point at the successor's artifacts",
                  f"[klt result](../artifacts/{new[0]}/klt-functional-verification.json)" in text
                  and f"[test cases](../artifacts/{new[0]}/results_icarus.xml)" in text,
                  text, failures)
            prose = text.split("-->", 1)[1]
            check("the predecessor's artifact dir is cited only via the Re-mint note",
                  f"artifacts/{OLD_ID}/" not in prose
                  and f"Re-mint of `records/{OLD_ID}.md`" in prose, text, failures)
            T._commit(repo, "remint")
            r = lint(repo)
            check("retargeted links resolve (re-minted tree passes the real linter)",
                  r.returncode == 0, r.stdout + r.stderr, failures)

    # Multi-id and no-artifact-reference edges, exercised on the renderer
    # directly (the --rerun CLI never passes more than one supersedes id).
    import remint_records as rr
    other = "20260101-000005-abc1234"
    new_id = "20260102-000000-abc1234"
    meta = {"record_id": OLD_ID, "supersedes": None, "git_revision": "0" * 40,
            "provenance": {"inputs": [{"path": "rtl/protocol_core.v",
                                       "content_hash": "0" * 64}]}}
    old_text = T.make_record(
        OLD_ID, "demo", inputs=[("rtl/protocol_core.v", "0" * 64)],
        links=(f"[klt result](../artifacts/{OLD_ID}/klt-functional-verification.json), "
               f"[shared](../artifacts/{other}/results.xml), "
               "[bench](../../../test_firmware_swd.py)"))
    env = {"verification/request-demo.json":
           {"status": "pass", "passed_count": 1, "test_count": 1}}
    names = {"verification/request-demo.json":
             ["klt-functional-verification.json", "results_icarus.xml"]}
    rendered = rr.render_record(
        old_text, meta, new_id, "0" * 40, env, names,
        datetime_mod.datetime(2026, 1, 2, tzinfo=datetime_mod.timezone.utc),
        ["rtl/protocol_core.v"], "9.9.9", supersede_ids=[OLD_ID, other])
    check("multi-id retarget rewrites every superseded id's artifact refs",
          f"[klt result](../artifacts/{new_id}/klt-functional-verification.json)" in rendered
          and f"[shared](../artifacts/{new_id}/results.xml)" in rendered
          and f"artifacts/{OLD_ID}/" not in rendered
          and f"artifacts/{other}/" not in rendered, rendered, failures)
    check("a Links line with no artifact reference is left unchanged",
          "[bench](../../../test_firmware_swd.py)" in rendered, rendered, failures)

    # Re-mint of an already-re-minted record: the predecessor's Links block
    # carries inherited `Re-mint of` bullets naming ANCESTORS' artifact dirs.
    # They are history and must survive byte-identical; only the record's own
    # top-level citations retarget (#588 review).
    anc1, anc2 = "20250101-000001-aaa1111", "20250101-000002-bbb2222"
    inherited = [
        f"  - Re-mint of `records/20241231-000000-ccc0000.md` (superseded, untouched); artifacts `artifacts/{anc1}/`.",
        f"  - Re-mint of `records/{anc1}.md` (superseded, untouched); artifacts `artifacts/{anc2}/`.",
        f"  - Re-mint of `records/{anc2}.md` (superseded, untouched); artifacts `artifacts/{OLD_ID}/`.",
    ]
    chain_text = T.make_record(
        OLD_ID, "demo", inputs=[("rtl/protocol_core.v", "0" * 64)],
        links=(f"[klt result](../artifacts/{OLD_ID}/klt-functional-verification.json), "
               f"[test cases](../artifacts/{OLD_ID}/results_icarus.xml)\n"
               + "\n".join(inherited)))
    chained = rr.render_record(
        chain_text, meta, new_id, "0" * 40, env, names,
        datetime_mod.datetime(2026, 1, 2, tzinfo=datetime_mod.timezone.utc),
        ["rtl/protocol_core.v"], "9.9.9")
    check("a multi-hop re-mint retargets the top-level [klt result]/[test cases]",
          f"[klt result](../artifacts/{new_id}/klt-functional-verification.json)" in chained
          and f"[test cases](../artifacts/{new_id}/results_icarus.xml)" in chained,
          chained, failures)
    check("inherited Re-mint lineage bullets are byte-identical after the mint",
          all(b in chained.split("\n") for b in inherited), chained, failures)
    check("the new Re-mint note is appended after the inherited bullets",
          chained.index(inherited[-1])
          < chained.index(f"  - Re-mint of `records/{OLD_ID}.md`"), chained, failures)


def grand_predecessor_cases(failures: list) -> None:
    """#596: a predecessor whose H1 names a grand-predecessor (it was itself
    a re-mint whose heading was never rewritten) still gets its H1 rewritten
    to the new Record ID."""
    grand = "20260101-000001-aaaaaaa"
    with fixture_repo(build) as repo:
        old = T.record_path(repo, "demo", OLD_ID)
        text = old.read_text(encoding="utf-8")
        check("fixture predecessor H1 names its own id",
              f"\n# Record {OLD_ID}\n" in text, text, failures)
        old.write_text(text.replace(f"\n# Record {OLD_ID}\n",
                                    f"\n# Record {grand}\n"), encoding="utf-8")
        T._commit(repo, "grand-predecessor H1")
        T._git(repo, "update-ref", T.BASE_REF, "HEAD")
        stale(repo)
        code, out = tool(repo, "--rerun", "--klt", str(repo / "klt-stub"))
        new = [r for r in records(repo) if r != OLD_ID]
        check("grand-predecessor H1: re-mint succeeds", code == 0 and len(new) == 1,
              out, failures)
        if new:
            prose = T.record_path(repo, "demo", new[0]).read_text(
                encoding="utf-8").split("-->", 1)[1]
            check("grand-predecessor H1 is rewritten to the new Record ID",
                  f"\n# Record {new[0]}\n" in prose and f"# Record {grand}" not in prose,
                  prose, failures)
            check("grand-predecessor: Supersedes still names the predecessor",
                  f"- **Supersedes**: `{OLD_ID}`" in prose, prose, failures)

    with fixture_repo(build_collapsible) as repo:
        commit_leaves(repo, lambda rid, text: text.replace(
            f"\n# Record {rid}\n", f"\n# Record {grand}\n"))
        code, out = tool(repo, "--collapse", "signoff-baseline")
        new = [rid for rid in records(repo, "signoff-baseline") if rid not in LEAF_IDS]
        check("grand-predecessor H1: collapse succeeds", code == 0 and len(new) == 1,
              out, failures)
        if new:
            text = T.record_path(repo, "signoff-baseline", new[0]).read_text(encoding="utf-8")
            check("collapse rewrites a grand-predecessor H1 to the new Record ID",
                  f"\n# Record {new[0]}\n" in text and f"# Record {grand}" not in text,
                  text, failures)


OTHER_ID = "20260101-000005-abc1234"
GRAND_ID = "20260101-000001-aaaaaaa"
ANCESTOR_ID = "20250101-000001-aaa1111"
SHARED_NEW_ID = "20260102-000000-abc1234"
RENDER_NOW = datetime_mod.datetime(2026, 1, 2, tzinfo=datetime_mod.timezone.utc)
RENDER_REVISION = "1" * 40
# Digests of the six renders in `_render_variants`, with the live hash of
# `rtl/protocol_core.v` replaced by `<live-hash>`. The collapse renders still
# carry the bytes captured BEFORE #708 deduplicated the two renderers
# (b93a1a547), so they pin the contract the shared helper has to keep. The
# rerun renders were re-pinned for #789, when **Run configuration** stopped
# being inherited and became generated from the run (pinned at 8 CPUs here so
# the digest does not depend on the machine); nothing else in them moved.
GOLDEN_DIGESTS = {
    "rerun-own": "6a073e9e7700ea0199c9d72ddbefe4d1f3517226bd1db71a76d3c875dd4cfe5f",
    "rerun-grand": "6a073e9e7700ea0199c9d72ddbefe4d1f3517226bd1db71a76d3c875dd4cfe5f",
    "stored-multi-own": "d32d0eed221ef435971608f321830084a8f77fc0513cea4a01cd98dca4019f45",
    "stored-multi-grand": "d32d0eed221ef435971608f321830084a8f77fc0513cea4a01cd98dca4019f45",
    "collapse-own": "a21cc41434a02e3b068d0777fc0505f0693c0985b570d9b6d493954ead958500",
    "collapse-grand": "a21cc41434a02e3b068d0777fc0505f0693c0985b570d9b6d493954ead958500",
}


def shared_renderer_fixture(h1_id: str) -> tuple[str, dict]:
    """A predecessor exercising every block shape both renderers share: a
    `# Record` H1 naming `h1_id` (own or grand-predecessor), the eight
    collapse-required fields, then an extra (not collapse-required) field
    with indented, flush-hard-wrapped and trailing-blank lines, and after
    its blank line -- where `_require_fields` tolerates them -- a plain
    block, an `artifacts/<old-id>/` citation OUTSIDE Links (the plain
    renderer keeps it, the collapse renderer retargets it) and a block
    citing the other superseded id. All after a blank line, so each is a
    block of its own rather than a hard-wrapped continuation of a bullet."""
    text = T.make_record(
        OLD_ID, "demo", inputs=[("rtl/protocol_core.v", "0" * 64)],
        links=(f"[klt result](../artifacts/{OLD_ID}/klt-functional-verification.json), "
               f"[shared](../artifacts/{OTHER_ID}/results.xml)\n"
               f"  - Re-mint of `records/{ANCESTOR_ID}.md` (superseded, untouched); "
               f"artifacts `artifacts/{ANCESTOR_ID}/`."),
        prose_extra=("\n- **Extra**: first line\n"
                     "  indented continuation\n"
                     "hard-wrapped flush-left continuation\n"
                     "\nNotes\n"
                     f"Raw envelope kept under `artifacts/{OLD_ID}/klt-functional-verification.json`.\n"
                     f"Shared bench outputs also under artifacts/{OTHER_ID}/results.xml.\n"))
    meta = {"record_id": OLD_ID, "supersedes": None, "git_revision": "0" * 40,
            "provenance": {"klt_version": "0.0.0-selftest",
                           "inputs": [{"path": "rtl/protocol_core.v",
                                       "content_hash": "0" * 64}]}}
    return text.replace(f"\n# Record {OLD_ID}\n", f"\n# Record {h1_id}\n"), meta


def render_variants(rr) -> dict[str, str]:
    """The six renders of `shared_renderer_fixture`: a plain re-mint (one
    supersedes id, klt version recorded), an artifact-store re-mint with
    two supersedes ids and no klt version, and a collapse mint -- each over
    a record whose H1 names its own id and one whose H1 names a
    grand-predecessor. `rr` is the module to exercise, so the same calls
    render through the pre-#708 and the deduplicated code. The rerun renders
    pin the CPU count to 8: it is the one input that varies by machine."""
    req = "verification/request-demo.json"
    env = {req: {"status": "pass", "passed_count": 1, "test_count": 1}}
    names = {req: ["klt-functional-verification.json", "results_icarus.xml"]}
    stale = ["rtl/protocol_core.v"]
    out = {}
    for label, h1 in (("own", OLD_ID), ("grand", GRAND_ID)):
        text, meta = shared_renderer_fixture(h1)
        out[f"rerun-{label}"] = rr.render_record(
            text, meta, SHARED_NEW_ID, RENDER_REVISION, env, names, RENDER_NOW,
            stale, "9.9.9", cpus=8)
        out[f"stored-multi-{label}"] = rr.render_record(
            text, meta, SHARED_NEW_ID, RENDER_REVISION, env, names, RENDER_NOW,
            stale, None, "manifests/artifacts/demo-x.manifest.json",
            supersede_ids=[OLD_ID, OTHER_ID], cpus=8)
        out[f"collapse-{label}"] = rr.render_collapsed_record(
            text, meta, SHARED_NEW_ID, [OLD_ID, OTHER_ID], RENDER_REVISION,
            RENDER_NOW, stale)
    return out


def shared_renderer_cases(failures: list) -> None:
    """#708: `render_record` and `render_collapsed_record` share one
    record-rewriting pipeline. Their outputs stay byte-identical to the
    pre-deduplication renderers, the metadata contract keeps each caller's
    `supersedes` shape and optional klt version, and the collapse path
    parses each record once instead of three or four times."""
    import hashlib
    import re
    import remint_records as rr

    rendered = render_variants(rr)
    live_hash = rr.sha256_of(rr.REPO_ROOT / "rtl/protocol_core.v")
    for name, text in rendered.items():
        digest = hashlib.sha256(text.replace(live_hash, "<live-hash>").encode("utf-8")).hexdigest()
        check(f"shared renderer: {name} is byte-identical to the pre-#708 render",
              digest == GOLDEN_DIGESTS[name], text, failures)

    single, multi, collapse = (rendered["rerun-own"], rendered["stored-multi-own"],
                               rendered["collapse-own"])
    check("one supersedes id is written as a scalar",
          f'"supersedes": "{OLD_ID}"' in single, single, failures)
    check("several supersedes ids are written as a list",
          f'"supersedes": [\n    "{OLD_ID}",\n    "{OTHER_ID}"\n  ]' in multi, multi, failures)
    check("a collapse mint writes its supersedes as a list",
          f'"supersedes": [\n    "{OLD_ID}",\n    "{OTHER_ID}"\n  ]' in collapse,
          collapse, failures)
    check("a klt version is recorded into provenance",
          '"klt_version": "9.9.9"' in single, single, failures)
    check("no klt version leaves the predecessor's provenance.klt_version",
          '"klt_version": "0.0.0-selftest"' in multi, multi, failures)
    check("input hashes are refreshed from the tree in every render",
          all(text.count(live_hash) == 1 for text in rendered.values()), "", failures)
    check("one compiled record-meta pattern serves _prose_body and the renderers",
          isinstance(getattr(rr, "_META_RE", None), re.Pattern)
          and rr._prose_body(f"<!-- record-meta\n{{}}\n-->\nbody {OLD_ID}") == f"\nbody {OLD_ID}"
          and rr._prose_body(f"no meta\nbody {OLD_ID}") == f"no meta\nbody {OLD_ID}",
          "", failures)

    # The plain renderer keeps a non-Links block that cites the predecessor
    # verbatim; the collapse renderer refuses it unless an artifacts/
    # retarget removes the citation.
    text, meta = shared_renderer_fixture(OLD_ID)
    citing = text.replace("Notes\n", f"Notes\nThe predecessor `records/{OLD_ID}.md` measured 7 cycles.\n")
    plain = rr.render_record(
        citing, meta, SHARED_NEW_ID, RENDER_REVISION, {}, {}, RENDER_NOW,
        ["rtl/protocol_core.v"], "9.9.9")
    check("the plain renderer keeps a non-Links block citing the predecessor verbatim",
          f"The predecessor `records/{OLD_ID}.md` measured 7 cycles.\n" in plain,
          plain, failures)
    try:
        rr.render_collapsed_record(citing, meta, SHARED_NEW_ID, [OLD_ID],
                                   RENDER_REVISION, RENDER_NOW, ["rtl/protocol_core.v"])
        refused = ""
    except ValueError as exc:
        refused = str(exc)
    check("the collapse renderer refuses a kept block that still cites the predecessor",
          f"still cites the predecessor `{OLD_ID}`" in refused, refused, failures)

    # Each record is parsed once on the collapse path: the renderer and the
    # fingerprint comparison both used to split the same prose 3-4 times.
    real_split = rr._split_blocks
    calls: list[str] = []
    rr._split_blocks = lambda body: (calls.append(body), real_split(body))[1]
    try:
        rr.render_collapsed_record(text, meta, SHARED_NEW_ID, [OLD_ID],
                                   RENDER_REVISION, RENDER_NOW, ["rtl/protocol_core.v"])
        check("render_collapsed_record splits the prose once", len(calls) == 1,
              f"{len(calls)} _split_blocks calls", failures)
        del calls[:]
        with tempfile.TemporaryDirectory() as tmp:
            record = Path(tmp) / f"{OLD_ID}.md"
            record.write_text(text, encoding="utf-8")
            fingerprint = rr._collapse_fingerprint({"path": record})
        check("_collapse_fingerprint splits the prose once", len(calls) == 1,
              f"{len(calls)} _split_blocks calls", failures)
        check("the fingerprint still carries the input paths, Claim and Result",
              fingerprint == (("rtl/protocol_core.v",),
                              "- **Claim**: `docs/baseline.md#the-measurement` -- fixture claim",
                              "- **Result**: **Overall: PASS** (fixture)"),
              repr(fingerprint), failures)
    finally:
        rr._split_blocks = real_split


def _machine_cpus() -> int:
    """The CPU count the renderer is expected to state: what this process may
    use, or the machine's count where the platform has no affinity mask."""
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return os.cpu_count()


def _run_configuration(rendered: str) -> str:
    found = re.search(r"^\s*-\s+\*\*Run configuration\*\*:(.*)$", rendered, re.M)
    return found.group(1).strip() if found else "(no Run configuration field)"


def published_report_cases(failures: list) -> None:
    """#789: a re-mint publishes its results XML with an empty `hostname`
    before any digest of it is taken, and writes its own **Run configuration**
    from the run's toolchain and CPU count instead of inheriting the
    predecessor's prose, which may describe the worker it ran on."""
    import hashlib
    import xml.etree.ElementTree as ET

    cpus = f"{_machine_cpus()} CPU" + ("" if _machine_cpus() == 1 else "s")
    doc = '{"path":"verification/.klt/results.xml","scope":"repo","sha256":"sha256:0000"}'
    raw = junit().replace('name="test_demo"', 'name="pulse > 0"')
    example = " hostname=" + repr(HOST_NAME)
    tag = "<testsuite" + example + ">"
    output = (
        f"  <!-- {tag} -->\r\n"
        f"  <system-out>example:{example}\r\n<![CDATA[{tag}]]></system-out>\r\n"
    )
    raw = raw.replace("</testsuite>", output + "</testsuite>")
    expected_report = blank(raw).encode("utf-8")
    with fixture_repo(build, make_stale=True) as repo:
        (repo / "klt-stub").write_text(stub_with_junit(doc, raw), encoding="utf-8")
        code, out = tool(repo, "--rerun", "--klt", str(repo / "klt-stub"))
        new = [r for r in records(repo) if r != OLD_ID]
        check("re-mint through a klt whose report names the run host succeeds",
              code == 0 and len(new) == 1, out, failures)
        if not new:
            return
        art = repo / "verification/records/demo/artifacts" / new[0]
        published = (art / "results_icarus.xml").read_bytes()
        report = published.decode("utf-8")
        try:
            root = ET.fromstring(published)
            cases = [(c.get("name"), c.get("time")) for c in root.iter("testcase")]
            suite = next(root.iter("testsuite"))
            counts = (suite.get("tests"), suite.get("failures"), suite.get("time"), suite.get("hostname"))
        except ET.ParseError as exc:
            root, cases, counts = None, [], repr(exc)
        check("the parsed report has an empty hostname with cases, counts and timing intact",
              root is not None and cases == [("test_a", "0.010"), ("test_b", "0.020")]
              and counts == ("2", "0", "0.030", ""), f"{cases} {counts}", failures)
        check("re-mint keeps comments, logs and CDATA byte-for-byte", published == expected_report,
              report, failures)
        envelope = json.loads((art / "klt-functional-verification.json").read_text(encoding="utf-8"))
        recorded = envelope["environment"]["results_xml"]["sha256"]
        check("the envelope's results_xml digest describes the published bytes",
              recorded == "sha256:" + hashlib.sha256(published).hexdigest(), recorded, failures)
        prose = T.record_path(repo, "demo", new[0]).read_text(encoding="utf-8").split("-->", 1)[1]
        expected = (f"`klt functional-verification {REQ} --format json`; klt 9.9.9; "
                    f"(icarus 13.0, cocotb 2.1.0); {cpus}.")
        check("Run configuration names the request, the toolchain and this machine's CPU count",
              _run_configuration(prose) == expected, _run_configuration(prose), failures)
        check("Run configuration is not inherited from the predecessor",
              "fixture run, no real simulator invoked" not in _run_configuration(prose),
              _run_configuration(prose), failures)
        check("the other fields are still the predecessor's",
              "- **Statistical convention**: N/A (fixture)" in prose
              and "- **Claim**: `docs/baseline.md#the-measurement` -- fixture claim" in prose,
              prose, failures)
        T._commit(repo, "remint")
        r = lint(repo)
        check("the re-minted tree with the blank report passes the real linter",
              r.returncode == 0, r.stdout + r.stderr, failures)

        # The CLI the shell runners and a hand-frozen evidence tree use.
        cli = [sys.executable, str(repo / "verification" / "results_report.py")]
        env_path, dst = repo / "envelope.json", repo / "frozen" / "results_icarus.xml"
        raw_path = repo / "verification/.klt/results.xml"
        raw_digest = "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()
        source_envelope = json.loads(doc)
        source_envelope["sha256"] = raw_digest
        original_envelope = json.dumps({"status": "pass", "environment": {"results_xml": source_envelope}})
        env_path.write_text(original_envelope, encoding="utf-8")
        r = subprocess.run([*cli, "copy", "--envelope", str(env_path), str(dst)],
                           cwd=repo, capture_output=True, text=True, check=False)
        check("CLI copy --envelope blanks the attribute and keeps comments, logs and CDATA",
              r.returncode == 0 and dst.is_file() and dst.read_bytes() == expected_report,
              r.stdout + r.stderr, failures)
        frozen_env = dst.with_name("klt-functional-verification.json")
        r = subprocess.run([*cli, "copy", "--envelope", str(env_path),
                            "--output-envelope", str(frozen_env), str(dst)],
                           cwd=repo, capture_output=True, text=True, check=False)
        frozen = json.loads(frozen_env.read_text(encoding="utf-8")) if frozen_env.is_file() else {}
        expected_digest = "sha256:" + hashlib.sha256(expected_report).hexdigest()
        check("CLI manual freeze publishes a report and envelope with matching path and digest",
              r.returncode == 0 and dst.is_file() and dst.read_bytes() == expected_report
              and frozen == {"status": "pass", "environment": {"results_xml": {
                  "path": "frozen/results_icarus.xml", "scope": "repo", "sha256": expected_digest}}},
              r.stdout + r.stderr, failures)
        check("CLI manual freeze preserves source report and envelope",
              raw_path.is_file() and raw_path.read_bytes() == raw.encode("utf-8")
              and env_path.read_text(encoding="utf-8") == original_envelope, r.stderr, failures)
        env_path.write_text(original_envelope.replace(raw_digest, expected_digest), encoding="utf-8")
        bad_report = dst.with_name("unmatched.xml")
        bad_envelope = dst.with_name("unmatched.json")
        r = subprocess.run([*cli, "copy", "--envelope", str(env_path),
                            "--output-envelope", str(bad_envelope), str(bad_report)],
                           cwd=repo, capture_output=True, text=True, check=False)
        check("CLI manual freeze rejects a changed source report before publishing",
              r.returncode == 1 and "does not match" in r.stderr
              and not bad_report.exists() and not bad_envelope.exists(), r.stdout + r.stderr, failures)
        env_path.write_text(json.dumps({"environment": {"results_xml": {"path": None, "scope": "absent"}}}),
                            encoding="utf-8")
        dst.unlink(missing_ok=True)
        r = subprocess.run([*cli, "copy", "--envelope", str(env_path), str(dst)],
                           cwd=repo, capture_output=True, text=True, check=False)
        check("CLI copy writes nothing when the envelope names no report",
              r.returncode == 0 and not dst.exists(), r.stdout + r.stderr, failures)
        env_path.write_text(json.dumps({"environment": {
            "results_xml": {"path": "verification/.klt/never-written.xml", "scope": "repo"}}}),
            encoding="utf-8")
        r = subprocess.run([*cli, "copy", "--envelope", str(env_path), str(dst)],
                           cwd=repo, capture_output=True, text=True, check=False)
        check("CLI copy fails when the report the envelope names is missing",
              r.returncode == 1 and not dst.exists() and "never-written" in r.stderr,
              r.stdout + r.stderr, failures)
        scratch = repo / "scratch"
        (scratch / "a").mkdir(parents=True)
        (scratch / "a" / "results.xml").write_bytes(raw.encode("utf-8"))
        (scratch / "b.xml").write_text(junit(None), encoding="utf-8")
        (scratch / "bin.xml").write_bytes(b"\0" + junit().encode("utf-8"))
        r = subprocess.run([*cli, "normalize", str(scratch)], cwd=repo, capture_output=True, text=True,
                           check=False)
        check("CLI normalize blanks every report under a directory in place and leaves the rest",
              r.returncode == 0
              and (scratch / "a" / "results.xml").read_bytes() == expected_report
              and (scratch / "b.xml").read_text(encoding="utf-8") == junit(None)
              and (scratch / "bin.xml").read_bytes() == b"\0" + junit().encode("utf-8")
              and " 1 " in r.stdout, r.stdout + r.stderr, failures)

    # The renderer alone: what **Run configuration** says for each shape of run.
    import remint_records as rr
    text, meta = shared_renderer_fixture(OLD_ID)
    toolchain = {"engine": "icarus", "engine_version": "13.0", "cocotb_version": "2.1.0"}
    rendered = rr.render_record(text, meta, SHARED_NEW_ID, RENDER_REVISION,
                                {REQ: {"status": "pass", "environment": toolchain}}, {}, RENDER_NOW,
                                ["rtl/protocol_core.v"], "9.9.9")
    check("renderer: one request, every toolchain fact, the CPU count, nothing about the host",
          _run_configuration(rendered) == f"`klt functional-verification {REQ} --format json`; "
          f"klt 9.9.9; (icarus 13.0, cocotb 2.1.0); {cpus}.", _run_configuration(rendered), failures)
    rendered = rr.render_record(text, meta, SHARED_NEW_ID, RENDER_REVISION,
                                {"verification/request-a.json": {"status": "pass"},
                                 "verification/request-b.json": {"status": "pass", "environment": toolchain}},
                                {}, RENDER_NOW, [], None)
    check("renderer: several requests, no klt version, a toolchain stated once",
          _run_configuration(rendered) == "`klt functional-verification verification/request-a.json "
          "--format json`; `klt functional-verification verification/request-b.json --format json`; "
          f"(icarus 13.0, cocotb 2.1.0); {cpus}.", _run_configuration(rendered), failures)
    rendered = rr.render_record(text, meta, SHARED_NEW_ID, RENDER_REVISION,
                                {REQ: {"status": "pass"}}, {}, RENDER_NOW, [], None)
    check("renderer: no klt version and no toolchain still names the request and the CPUs",
          _run_configuration(rendered) == f"`klt functional-verification {REQ} --format json`; {cpus}.",
          _run_configuration(rendered), failures)

    # The normalizer itself.
    sys.path.insert(0, str(T.SCRIPT_DIR))
    try:
        import results_report as rs
    except ImportError as exc:
        check("verification/results_report.py is importable", False, str(exc), failures)
        return
    raw = junit()
    check("blank_hostname empties the attribute and keeps every other byte",
          rs.blank_hostname(raw) == blank(raw), rs.blank_hostname(raw), failures)
    check("blank_hostname is idempotent", rs.blank_hostname(blank(raw)) == blank(raw), "", failures)
    for label, unchanged in (("absent", junit(None)), ("already empty", blank(raw)),
                             ("single-quoted empty", raw.replace(HOST_ATTRIBUTE, "hostname=" + repr("")))):
        check(f"a report with the hostname {label} is returned unchanged",
              rs.blank_hostname(unchanged) == unchanged, unchanged, failures)
    single = rs.blank_hostname(raw.replace(HOST_ATTRIBUTE, "hostname=" + repr(HOST_NAME)))
    check("a single-quoted hostname is blanked", single == blank(raw), single, failures)
    wrapped = raw.replace(HOST_ATTRIBUTE, "\n      " + HOST_ATTRIBUTE)
    check("an attribute on its own line of a multi-line tag is blanked",
          rs.blank_hostname(wrapped) == blank(wrapped), rs.blank_hostname(wrapped), failures)
    broken = "<testsuites><testsuite " + HOST_ATTRIBUTE  # never closed: unparseable
    check("a report that does not parse passes through with the attribute blanked",
          rs.blank_hostname(broken) == blank(broken), rs.blank_hostname(broken), failures)
    with tempfile.TemporaryDirectory() as d:
        src, dst = Path(d) / "results.xml", Path(d) / "out.xml"
        src.write_text(raw, encoding="utf-8")
        digest = rs.publish(src, dst)
        check("publish writes the blanked bytes and returns their digest",
              dst.read_bytes() == blank(raw).encode("utf-8")
              and digest == "sha256:" + hashlib.sha256(dst.read_bytes()).hexdigest(), digest, failures)
    check("resolve_results_xml anchors a repo-scoped path on the repo root",
          rs.resolve_results_xml(json.loads(doc)) == rs.REPO_ROOT / "verification/.klt/results.xml",
          repr(rs.resolve_results_xml(json.loads(doc))), failures)
    check("resolve_results_xml: an absent document is None, a legacy string resolves",
          rs.resolve_results_xml({"path": None, "scope": "absent"}) is None
          and rs.resolve_results_xml("verification/.klt/results.xml")
          == rs.REPO_ROOT / "verification/.klt/results.xml", "", failures)


def run_cases(failures: list) -> int:
    with fixture_repo(build) as repo:
        code, out = tool(repo)
        check("fresh tree reports nothing, exit 0", code == 0 and "no stale" in out, out, failures)

    with fixture_repo(build, make_stale=True) as repo:
        code, out = tool(repo)
        check("stale input reported with request, exit 1",
              code == 1 and "STALE" in out and "rtl/dut.v" in out
              and f"request(s): {REQ}" in out and "rtl/dut.v: recorded" in out, out, failures)
        check("report-only mints nothing", records(repo) == [OLD_ID], out, failures)

    with fixture_repo(build, with_request=False, make_stale=True) as repo:
        code, out = tool(repo)
        check("record with no request file says re-mint by hand",
              code == 1 and "no request file" in out, out, failures)

    with fixture_repo(build, make_stale=True) as repo:
        # Superseded records are exempt: add a fresh superseding record first.
        code, out = tool(repo, "--rerun", "--klt", str(repo / "klt-stub"))
        old = T.record_path(repo, "demo", OLD_ID)
        before = old.read_text(encoding="utf-8")
        new = [r for r in records(repo) if r != OLD_ID]
        check("--rerun mints exactly one superseding record",
              len(new) == 1 and "MINTED" in out, out, failures)
        if new:
            text = T.record_path(repo, "demo", new[0]).read_text(encoding="utf-8")
            prose = text.split("-->", 1)[1]
            check("re-minted record's H1 equals its Record ID",
                  f"\n# Record {new[0]}\n" in prose
                  and f"- **Record ID**: {new[0]}" in prose
                  and f"# Record {OLD_ID}" not in prose, text, failures)
            check("Supersedes and Links still name the predecessor",
                  f"- **Supersedes**: `{OLD_ID}`" in text
                  and f"records/{OLD_ID}.md" in text, text, failures)
            check("new record supersedes old, rehashed, artifacts written",
                  f'"supersedes": "{OLD_ID}"' in text and T._sha256_text(NEW_RTL) in text
                  and (repo / "verification/records/demo/artifacts" / new[0]
                       / "klt-functional-verification.json").is_file()
                  and '"klt_version": "9.9.9"' in text, text, failures)
            T._commit(repo, "remint")
            r = lint(repo)
            check("re-minted tree passes the real linter (old record untouched)",
                  r.returncode == 0 and old.read_text(encoding="utf-8") == before,
                  r.stdout + r.stderr, failures)
            code, out = tool(repo)
            check("after re-mint nothing is stale", code == 0, out, failures)

    with fixture_repo(build, make_stale=True) as repo:
        (repo / "klt-stub").write_text(STUB_FAIL, encoding="utf-8")
        code, out = tool(repo, "--rerun", "--klt", str(repo / "klt-stub"))
        check("failing request mints nothing, exit 1",
              code == 1 and records(repo) == [OLD_ID] and "no record minted" in out, out, failures)

    with fixture_repo(build_multi, make_stale=True) as repo:
        code, out = tool(repo, "--rerun", "--klt", str(repo / "klt-stub"))
        check("multi: rerun succeeds", code == 0, out, failures)
        recs = repo / "verification/records"
        demo_new = sorted(p.stem for p in (recs / "demo/records").glob("*.md")
                          if p.stem not in (OLD_ID, "20260101-000005-abc1234"))
        check("two stale records in one experiment each get a distinct new record",
              len(demo_new) == 2 and len(set(demo_new)) == 2
              and demo_new[0] > "20260101-000005-abc1234", out, failures)
        for new in demo_new:
            xml = recs / "demo/artifacts" / new / "results_icarus.xml"
            check(f"cached reuse keeps request-a XML ({new})",
                  xml.is_file() and xml.read_text() == "xml-for-request-a", out, failures)
        multi_new = [p.stem for p in (recs / "multi/records").glob("*.md") if p.stem != OLD_ID]
        check("multi-request experiment minted one record", len(multi_new) == 1, out, failures)
        if multi_new:
            art = recs / "multi/artifacts" / multi_new[0]
            for n in ("a", "b"):
                f = art / f"results_icarus-{n}.xml"
                check(f"multi-request record keeps request-{n} XML",
                      f.is_file() and f.read_text() == f"xml-for-request-{n}", out, failures)
        T._commit(repo, "remint")
        r = lint(repo)
        check("multi: both stale records superseded and tree passes check_records",
              r.returncode == 0, r.stdout + r.stderr, failures)
        code, out = tool(repo)
        check("multi: nothing stale afterwards", code == 0, out, failures)

    with fixture_repo(build, make_stale=True) as repo:
        (repo / "klt-stub").write_text(STUB_STORE, encoding="utf-8")
        code, out = tool(repo, "--rerun", "--klt", str(repo / "klt-stub"),
                         "--artifact-store", "demo")
        check("artifact store without a broker fails closed, mints nothing",
              code == 1 and records(repo) == [OLD_ID] and "KLT_ARTIFACT_BROKER" in out
              and not (repo / "manifests").exists()
              and not (repo / "verification/records/demo/artifacts").exists(), out, failures)
        code, out = tool(repo, "--rerun", "--klt", str(repo / "klt-stub"),
                         "--artifact-store", "demo", broker="http://broker.invalid")
        new = [r for r in records(repo) if r != OLD_ID]
        check("artifact store mints a record with a manifest and no committed bytes",
              code == 0 and len(new) == 1
              and not (repo / "verification/records/demo/artifacts").exists()
              and (repo / "manifests/artifacts" / f"demo-{new[0]}.manifest.json").is_file()
              if new else False, out, failures)
        if new:
            text = T.record_path(repo, "demo", new[0]).read_text(encoding="utf-8")
            check("stored record carries the name/size/sha256 summary",
                  "| name | size | sha256 |" in text and "artifact store" in text
                  and "klt-functional-verification.json" in text, text, failures)
            T._commit(repo, "remint")
            r = lint(repo, require_append_only=False)
            check("stored record passes the real linter", r.returncode == 0,
                  r.stdout + r.stderr, failures)

    # Sanitized XML must still parse (#192): a literal `<repo>` in an attribute
    # is not well-formed XML, so the XML path escapes the placeholder.
    sys.path.insert(0, str(T.SCRIPT_DIR))
    import xml.etree.ElementTree as ET
    import remint_records as rr
    raw = (f'<testsuites>\n<property name="file" value="{rr.REPO_ROOT}/v/t.py"/>'
           f'<property name="h" value="{Path.home()}/x"/>'
           '<testcase name="t" classname="<scratch>/c">stdout <PDK_ROOT>/a</testcase>'
           '</testsuites>').replace('<testcase name="t" classname="<scratch>/c">',
                                    '<testcase name="t" classname="&lt;scratch&gt;/c">')
    clean = rr._sanitize_xml(raw)
    try:
        root = ET.fromstring(clean)
        parsed = root.find("property").get("value")
    except ET.ParseError as exc:
        root, parsed = None, f"ParseError: {exc}"
    check("sanitized XML parses and decodes to the <repo> placeholder",
          root is not None and parsed == "<repo>/v/t.py", str(parsed), failures)
    check("sanitized XML carries no literal placeholder",
          not any(f"<{n}>" in clean for n in rr.PLACEHOLDERS), clean, failures)
    check("plain _sanitize (JSON/text path) still writes the literal <repo>",
          rr._sanitize(f"{rr.REPO_ROOT}/a") == "<repo>/a", "", failures)

    published_report_cases(failures)
    scoped_report_cases(failures)
    input_path_spelling_cases(failures)
    pathspec_report_cases(failures)
    cached_report_cases(failures)
    collapse_cases(failures)
    collapse_wrapped_cases(failures)
    mixed_list_cases(failures)
    collapse_boundary_cases(failures)
    collapse_successor_cases(failures)
    refresh_baseline_cases(failures)
    refresh_pointer_cases(failures)
    refresh_interrupt_cases(failures)
    refresh_merge_cases(failures)
    refresh_movement_cases(failures)
    refresh_staging_cases(failures)
    results_xml_cases(failures)
    rerun_links_cases(failures)
    grand_predecessor_cases(failures)
    shared_renderer_cases(failures)

    print()
    if failures:
        print(f"FAIL: {len(failures)} case(s)")
        return 1
    print("PASS: all remint_records cases behaved as specified")
    return 0


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="remint-templates-") as home:
        token = _TEMPLATE_CACHE.set((Path(home), {}))
        try:
            return run_cases([])
        finally:
            _TEMPLATE_CACHE.reset(token)


if __name__ == "__main__":
    sys.exit(main())
