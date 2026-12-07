#!/usr/bin/env python3
"""Self-test for `verification/check_docs_records.py`.

Builds one throwaway records tree (a chain A <- B <- C in one experiment, one
unrelated live record, list-form supersedes) and gives each case its own docs
directory, then runs the real entry point as a subprocess. Each violation
class must fail; the clean docs must pass. A link whose text names a record
id or timestamp must name the record its target points at (#691), wrapped
across one line break too (#694). Record ids whose suffix is 8 to 40 hex
digits are cited, resolved and labelled exactly like seven-digit ones, the
width `check_records.RECORD_ID_RE` accepts (#754). A second
table calls `check()` in process under a `Path.read_text` spy: only the
records that can settle a citation may be read (#672). Record-meta in
single-line, space-padded, malformed and non-dict form is read through the
shared `check_records` extractor (#701).

Usage: python3 verification/test_check_docs_records.py
Exit codes: 0 all cases behave as specified, 1 otherwise.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_docs_records as cdr  # noqa: E402
from check_records import RECORD_ID_RE  # noqa: E402

LINT = Path(__file__).resolve().parent / "check_docs_records.py"
SHIPPED_DOCS = LINT.parent.parent / "docs"
A, B, C = "20261001-000001-aaaaaaa", "20261002-000002-bbbbbbb", "20261003-000003-ccccccc"
OTHER = "20261004-000004-ddddddd"
MISSING = "20261005-000005-eeeeeee"
# #472: a list-form supersession collapses leaves L1+L2 into LISTC.
L1, L2 = "20261006-000006-ffffff1", "20261007-000007-ffffff2"
LISTC = "20261008-000008-ffffff3"
# #701: PAD_B (single-line meta) supersedes PAD_A, PAD_C (space-padded meta)
# supersedes PAD_B; BAD_B (malformed JSON) and BAD_C (non-dict) supersede nothing.
PAD_A, PAD_B, PAD_C = "20261009-000009-1111111", "20261010-000010-2222222", "20261011-000011-3333333"
BAD_A, BAD_B, BAD_C = "20261012-000012-4444444", "20261013-000013-5555555", "20261014-000014-6666666"
WIDE_A, WIDE_B = "20261015-000015-7ce27e41", "20261016-000016-9529d09"
WIDE_SHORT, WIDE_LONG = "20261019-000019-aaaaaaa", "20261019-000019-aaaaaaa1"
WIDE_MAX = "20261020-000020-" + "f" * 40
WIDE_MISSING = "20261021-000021-0badf00d"


def write_record_text(root: Path, exp: str, rid: str, text: str) -> None:
    d = root / exp / "records"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{rid}.md").write_text(text)


def write_record(root: Path, exp: str, rid: str, supersedes) -> None:
    meta = json.dumps({"record_id": rid, "experiment": exp, "supersedes": supersedes})
    write_record_text(root, exp, rid, f"<!-- record-meta\n{meta}\n-->\n- **Claim**: x\n")


def link(exp: str, rid: str, text: str = "r") -> str:
    return f"[{text}](../../verification/records/{exp}/records/{rid}.md)"


def write_fixture_records(root: Path) -> None:
    write_record(root, "exp", A, None)
    write_record(root, "exp", B, A)
    write_record(root, "exp", C, B)
    write_record(root, "other", OTHER, None)
    write_record(root, "listy", L1, None)
    write_record(root, "listy", L2, None)
    write_record(root, "listy", LISTC, [L1, L2])
    write_record(root, "mixed", L1, [L2])
    write_record(root, "mixed", L2, None)
    write_record(root, "mixed", LISTC, [L1, L2, L2, LISTC, None])
    write_record(root, "padmeta", PAD_A, None)
    pad_meta = json.dumps({"record_id": PAD_B, "supersedes": PAD_A})
    write_record_text(root, "padmeta", PAD_B, f"<!-- record-meta {pad_meta} -->\n- **Claim**: x\n")
    pad_meta = json.dumps({"record_id": PAD_C, "supersedes": PAD_B})
    write_record_text(root, "padmeta", PAD_C, f"<!--   record-meta   {pad_meta}   -->\n- **Claim**: x\n")
    write_record(root, "badmeta", BAD_A, None)
    write_record_text(root, "badmeta", BAD_B, "<!-- record-meta {not json -->\n- **Claim**: x\n")
    write_record_text(root, "badmeta", BAD_C, "<!-- record-meta\n[]\n-->\n- **Claim**: x\n")
    write_record(root, "wide", WIDE_A, None)
    write_record(root, "wide", WIDE_B, WIDE_A)
    write_record(root, "wide", WIDE_SHORT, None)
    write_record(root, "wide", WIDE_LONG, None)
    write_record(root, "wide", WIDE_MAX, None)


def write_docs(tmp: Path, docs_text: dict) -> Path:
    docs = Path(tempfile.mkdtemp(prefix="docs-", dir=tmp))
    for name, text in docs_text.items():
        (docs / name).write_text(text)
    return docs


def read_scope(docs: Path, records: Path) -> tuple[list[tuple[str, str]], list[str]]:
    """(experiment, id) of each record file `check()` reads, in order, and its errors."""
    seen = []
    read_text = Path.read_text

    def spy(path, *args, **kw):
        seen.append(path)
        return read_text(path, *args, **kw)

    with mock.patch.object(Path, "read_text", spy):
        errors = cdr.check(docs, records)
    return [(p.parent.parent.name, p.stem) for p in seen if p.parent.name == "records"], errors


def report(name: str, good: bool, detail: str) -> int:
    print(("ok:   " if good else "FAIL: ") + name)
    if not good:
        print(detail)
    return 0 if good else 1


CASES = [
    ("live record by link passes", {"a.md": link("exp", C) + "\n"}, 0, ""),
    ("live bare id passes", {"a.md": f"see {OTHER} here\n"}, 0, ""),
    ("no citations passes", {"a.md": "nothing\n"}, 0, ""),
    ("superseded by link fails", {"a.md": link("exp", A) + "\n"}, 1, A),
    ("superseded middle of chain fails", {"a.md": f"cites `{B}`\n"}, 1, B),
    ("missing record fails", {"a.md": f"cites {MISSING}\n"}, 1, "not a record"),
    ("marker with reason excuses superseded", {"a.md": f"{link('exp', A)} <!-- superseded-ok: history -->\n"}, 0, ""),
    ("marker without reason fails", {"a.md": f"{link('exp', A)} <!-- superseded-ok: -->\n"}, 1, "needs a reason"),
    ("marker does not excuse a missing record", {"a.md": f"{MISSING} <!-- superseded-ok: history -->\n"}, 1, "not a record"),
    ("marker covers only its own line", {"a.md": f"{link('exp', A)} <!-- superseded-ok: h -->\n{link('exp', B)}\n"}, 1, B),
    ("every doc is scanned", {"a.md": "ok\n", "b.md": link("exp", A) + "\n"}, 1, "b.md:1"),
    # #472: every id in a list-form supersedes is superseded.
    ("duplicate and forward targets remain live", {"a.md": link("mixed", L2)}, 0, ""),
    ("self target remains live", {"a.md": link("mixed", LISTC)}, 0, ""),
    ("valid sibling is superseded", {"a.md": link("mixed", L1)}, 1, L1),
    ("leaf named in a supersedes list fails", {"a.md": link("listy", L1) + "\n"}, 1, L1),
    ("second leaf named in a supersedes list fails", {"a.md": f"see `{L2}` here\n"}, 1, L2),
    ("the list-superseding record itself is live", {"a.md": link("listy", LISTC) + "\n"}, 0, ""),
    # #691: link text that names a record must name the record it links to.
    ("link text naming the target's full id passes", {"a.md": link("exp", C, f"`{C}`") + "\n"}, 0, ""),
    ("link text naming the target's timestamp passes", {"a.md": link("exp", C, f"exp {C[:15]}") + "\n"}, 0, ""),
    ("link text without a timestamp passes", {"a.md": link("exp", C, "the gate-level record (`704a3fb`)") + "\n"}, 0, ""),
    ("historical link whose text names its target passes",
     {"a.md": link("exp", A, f"exp {A[:15]}") + " <!-- superseded-ok: history -->\n"}, 0, ""),
    ("link text naming another timestamp fails", {"a.md": link("exp", C, f"exp {A[:15]}") + "\n"}, 1, "names a different record"),
    ("link text with the target's timestamp but another suffix fails",
     {"a.md": link("exp", C, f"`{C[:15]}-aaaaaaa`") + "\n"}, 1, "names a different record"),
    ("each link's text is checked against its own target",
     {"a.md": link("exp", C, f"other {OTHER[:15]}") + " " + link("other", OTHER, f"exp {C[:15]}") + "\n"},
     1, "names a different record"),
    ("marker does not excuse link text naming another record",
     {"a.md": link("exp", A, f"exp {B[:15]}") + " <!-- superseded-ok: history -->\n"}, 1, "names a different record"),
    # #694: a link whose text wraps across one line break is still checked.
    ("wrapped link text naming the target's timestamp passes", {"a.md": link("exp", C, f"exp {C[:15]}\nrecord") + "\n"}, 0, ""),
    ("wrapped link text naming the target's full id passes", {"a.md": link("exp", C, f"`{C}`\nrecord") + "\n"}, 0, ""),
    ("wrapped link text without a timestamp passes", {"a.md": link("exp", C, "the gate-level\nrecord (`704a3fb`)") + "\n"}, 0, ""),
    ("wrapped link text naming another timestamp on its first line fails",
     {"a.md": link("exp", C, f"exp {A[:15]}\nrecord") + "\n"}, 1, "names a different record"),
    ("wrapped link text naming another timestamp on its second line fails",
     {"a.md": link("exp", C, f"record\nexp {A[:15]}") + "\n"}, 1, "names a different record"),
    ("a wrapped link is reported on its target's line",
     {"a.md": "first\nsecond " + link("exp", C, f"exp {A[:15]}\nrecord") + "\n"}, 1, "a.md:3: link text"),
    ("marker on the first line does not excuse wrapped link text naming another record",
     {"a.md": "<!-- superseded-ok: history --> " + link("exp", A, f"exp {B[:15]}\nrecord") + "\n"}, 1, "names a different record"),
    ("marker on the target's line does not excuse wrapped link text naming another record",
     {"a.md": link("exp", A, f"exp {B[:15]}\nrecord") + " <!-- superseded-ok: history -->\n"}, 1, "names a different record"),
    ("an unclosed bracket with a stale timestamp before a valid link passes",
     {"a.md": f"[note exp {A[:15]} is stale\nsee {link('exp', C, f'exp {C[:15]}')}\n"}, 0, ""),
    ("an unclosed bracket across a blank line before a valid link passes",
     {"a.md": f"[note exp {A[:15]} is stale\n\nsee {link('exp', C, f'exp {C[:15]}')}\n"}, 0, ""),
    ("a bracket closed across a blank line is not a link",
     {"a.md": f"[note exp {A[:15]}\n\nrecord](../../verification/records/exp/records/{C}.md)\n"}, 0, ""),
    # #701: a single-line or space-padded record-meta supersedes like the block form.
    ("single-line record-meta supersedes", {"a.md": link("padmeta", PAD_A) + "\n"}, 1, PAD_A),
    ("space-padded record-meta supersedes", {"a.md": link("padmeta", PAD_B) + "\n"}, 1, PAD_B),
    ("head above single-line and padded metas is live", {"a.md": link("padmeta", PAD_C) + "\n"}, 0, ""),
    ("malformed and non-dict record-meta supersede nothing", {"a.md": link("badmeta", BAD_A) + "\n"}, 0, ""),
    ("a superseded eight-digit id fails by link",
     {"a.md": link("wide", WIDE_A) + "\n"}, 1, f"cites `{WIDE_A}` (wide), which a later record supersedes"),
    ("a superseded eight-digit id fails bare", {"a.md": f"cites `{WIDE_A}`\n"}, 1, WIDE_A),
    ("a missing eight-digit id fails bare", {"a.md": f"cites {WIDE_MISSING}\n"}, 1, "not a record"),
    ("a missing eight-digit id fails by link", {"a.md": link("wide", WIDE_MISSING) + "\n"}, 1, "not a record"),
    ("a live eight-digit id passes by link", {"a.md": link("wide", WIDE_LONG) + "\n"}, 0, ""),
    ("a live forty-digit id passes by link", {"a.md": link("wide", WIDE_MAX) + "\n"}, 0, ""),
    ("a live forty-digit id passes bare", {"a.md": f"see `{WIDE_MAX}` here\n"}, 0, ""),
    ("marker with reason excuses a superseded eight-digit id",
     {"a.md": link("wide", WIDE_A) + " <!-- superseded-ok: history -->\n"}, 0, ""),
    ("marker does not excuse a missing eight-digit id",
     {"a.md": f"{WIDE_MISSING} <!-- superseded-ok: history -->\n"}, 1, "not a record"),
    ("link text naming an eight-digit target's full id passes",
     {"a.md": link("wide", WIDE_LONG, f"`{WIDE_LONG}`") + "\n"}, 0, ""),
    ("link text naming an eight-digit target's timestamp passes",
     {"a.md": link("wide", WIDE_LONG, f"wide {WIDE_LONG[:15]}") + "\n"}, 0, ""),
    ("link text naming a forty-digit target's full id passes",
     {"a.md": link("wide", WIDE_MAX, f"`{WIDE_MAX}`") + "\n"}, 0, ""),
    ("link text naming a forty-digit target's timestamp passes",
     {"a.md": link("wide", WIDE_MAX, f"wide {WIDE_MAX[:15]}") + "\n"}, 0, ""),
    ("link text that is a seven-digit prefix of its target fails",
     {"a.md": link("wide", WIDE_LONG, f"`{WIDE_SHORT}`") + "\n"}, 1, "names a different record"),
    ("link text naming the longer sibling of its target fails",
     {"a.md": link("wide", WIDE_SHORT, f"`{WIDE_LONG}`") + "\n"}, 1, "names a different record"),
    ("link text with a forty-digit target's timestamp and a shorter suffix fails",
     {"a.md": link("wide", WIDE_MAX, f"`{WIDE_MAX[:16]}{'e' * 39}`") + "\n"}, 1, "names a different record"),
    ("a forty-one-digit suffix is not a citation", {"a.md": f"cites `{WIDE_MAX}f` here\n"}, 0, ""),
    ("an uppercase suffix is not a citation", {"a.md": "cites `20261015-000015-7CE27E41` here\n"}, 0, ""),
    ("an id followed by a hyphen and more hex is not a citation", {"a.md": f"cites `{WIDE_A}-abc` here\n"}, 0, ""),
    ("an id glued to the end of a word is not a citation", {"a.md": f"cites {WIDE_A}x here\n"}, 0, ""),
    ("an id glued to the start of a word is not a citation", {"a.md": f"cites x{WIDE_A} here\n"}, 0, ""),
    ("a link to a forty-one-digit id is not a citation", {"a.md": link("wide", WIDE_MAX + "f") + "\n"}, 0, ""),
]

# #672: a record can only supersede an earlier record of its own experiment, so
# uncited experiments and records at or below the earliest cited id are never read.
READ_SCOPE = [
    ("uncited experiments are never read; a superseding record is read and fails",
     {"a.md": link("exp", A)}, [("exp", B), ("exp", C)], 1, A),
    ("citing the live head reads no record", {"a.md": link("exp", C)}, [], 0, ""),
    ("a bare id reads only the later records of every experiment holding it",
     {"a.md": f"see `{L2}` here\n"}, [("listy", LISTC), ("mixed", LISTC)], 1, L2),
    ("a missing id reads no record", {"a.md": f"cites {MISSING}\n"}, [], 1, "not a record"),
    ("link text naming another record reads no record", {"a.md": link("exp", C, f"exp {A[:15]}")}, [], 1, "names a different record"),
    ("wrapped link text naming another record reads no record", {"a.md": link("exp", C, f"exp\n{A[:15]}")}, [], 1, "names a different record"),
    # #701: single-line and padded metas are read and supersede; malformed and
    # non-dict metas are read and skipped, never fatal.
    ("single-line and padded metas are read and supersede",
     {"a.md": link("padmeta", PAD_A)}, [("padmeta", PAD_B), ("padmeta", PAD_C)], 1, PAD_A),
    ("malformed and non-dict metas are read and skipped",
     {"a.md": link("badmeta", BAD_A)}, [("badmeta", BAD_B), ("badmeta", BAD_C)], 0, ""),
    ("a superseded eight-digit id reads only the later records of its experiment",
     {"a.md": f"cites `{WIDE_A}` here\n"},
     [("wide", WIDE_B), ("wide", WIDE_SHORT), ("wide", WIDE_LONG), ("wide", WIDE_MAX)], 1, WIDE_A),
    ("a missing eight-digit id reads no record", {"a.md": f"cites {WIDE_MISSING}\n"}, [], 1, "not a record"),
    ("citing the live forty-digit head reads no record", {"a.md": link("wide", WIDE_MAX)}, [], 0, ""),
    ("a forty-one-digit token reads no record", {"a.md": f"cites `{WIDE_MAX}f` here\n"}, [], 0, ""),
]


def main() -> int:
    bad = 0
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        records = tmp / "records"
        write_fixture_records(records)
        for name, docs_text, want_rc, want_text in CASES:
            docs = write_docs(tmp, docs_text)
            p = subprocess.run(
                [sys.executable, str(LINT), "--docs", str(docs), "--records", str(records)],
                capture_output=True, text=True,
            )
            rc, out = p.returncode, p.stdout + p.stderr
            good = rc == want_rc and want_text in out
            bad += report(name, good, f"      rc={rc} (want {want_rc}); wanted {want_text!r} in:\n{out}")
        for name, docs_text, want_reads, want_rc, want_text in READ_SCOPE:
            reads, errors = read_scope(write_docs(tmp, docs_text), records)
            rc, out = (1 if errors else 0), "\n".join(errors)
            good = reads == want_reads and rc == want_rc and want_text in out
            bad += report(
                name, good,
                f"      read {reads} (want {want_reads}); rc={rc} (want {want_rc}); "
                f"wanted {want_text!r} in:\n{out}",
            )
    for suffix in ("a" * 6, "a" * 7, "a" * 8, "a" * 39, "a" * 40, "a" * 41, "A" * 7):
        rid = f"20261001-000001-{suffix}"
        want = [rid] if RECORD_ID_RE.fullmatch(rid) else []
        got = (
            cdr.ID_RE.findall(f"`{rid}`"),
            [t[1] for t in cdr.LINK_RE.findall(f"records/exp/records/{rid}.md")],
            cdr.TEXT_ID_RE.findall(f"`{rid}`"),
        )
        bad += report(
            f"a `{suffix[0]}` suffix {len(suffix)} digits long is a citation exactly when the validator accepts it",
            got == (want, want, want),
            f"      bare ids {got[0]}, link targets {got[1]}, link text {got[2]}; want {want} for each",
        )
    # The shipped docs must be clean against the shipped records.
    p = subprocess.run([sys.executable, str(LINT)], capture_output=True, text=True)
    bad += report("shipped docs/submission cite only live records", p.returncode == 0, p.stdout)
    p = subprocess.run([sys.executable, str(LINT), "--docs", str(SHIPPED_DOCS)], capture_output=True, text=True)
    bad += report("shipped docs cite only live records", p.returncode == 0, p.stdout)
    print(f"\n{bad} failure(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
