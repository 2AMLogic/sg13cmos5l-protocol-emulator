#!/usr/bin/env python3
"""Publish a klt run's JUnit results XML without the run host's name (#789).

cocotb writes the machine's name into every report it produces, as the
`hostname` attribute of its testsuite element. Committed as evidence on a
public repository, that is infrastructure detail -- worker names, container
ids, private instance names -- which an operator ruling of 2026-12-06 on
PR #274 took off the public record. This module is the one implementation
every evidence writer blanks the attribute with, at the boundary where the
report is published and before any digest or manifest of it is taken:

    blank_hostname(text)    the report with every `hostname` attribute set to
                            `""` and nothing else changed
    publish(src, dst)       write `src` to `dst` through `blank_hostname` and
                            return the digest of the bytes written
    resolve_results_xml()   where klt's envelope says its results XML is

`verification/remint_records.py` calls them for an automated re-mint: the
report it commits has an empty `hostname`, and the `results_xml.sha256` of
the envelope beside it is recomputed over those published bytes, so the
digest identifies the committed file rather than klt's own copy.

CLI, for the shell runners under `flow/` and for evidence frozen by hand
from a scratch directory:

    python3 verification/results_report.py copy --envelope ENV.json DST.xml
        copy the results XML that klt's envelope names to DST, blanked;
        nothing is written when the envelope names none
    python3 verification/results_report.py copy SRC DST
    python3 verification/results_report.py normalize PATH [PATH ...]
        blank every `.xml` report under each PATH in place (a file, or a
        directory tree), before it is frozen into `artifacts/`

Forward only: the reports already committed are append-only and hash-pinned
and are left as they are; `scripts/check_evidence_hostnames.py` fails only a
new or changed file.

Zero dependencies beyond the Python 3 standard library.
CLI exit codes: 0 done (or nothing to do), 1 an input could not be published,
2 usage error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from _repo_utils import REPO_ROOT

# A `hostname` attribute in either quote style. An attribute name is always
# preceded by whitespace, which is what tells it from an element of that name.
HOSTNAME_ATTR_RE = re.compile(r"""(?<=\s)hostname\s*=\s*(?:"([^"]*)"|'([^']*)')""")

BLANKED = 'hostname=""'

# Only JUnit reports are rewritten in place by `normalize`; a source file
# that happens to spell the attribute is left alone.
REPORT_SUFFIX = ".xml"
_BINARY_SNIFF = 8192


def digest(data: bytes) -> str:
    """`sha256:<hex>` of `data`, the format klt's envelopes and manifests use."""
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _strip_hostnames(root: ET.Element) -> None:
    for element in root.iter():
        element.attrib.pop("hostname", None)


def _check_same_report(before: str, after: str) -> None:
    """Raise `ValueError` unless `after` is `before` with only its `hostname`
    attributes emptied. A `before` that does not parse (a truncated or foreign
    file) has no tree to keep: its attribute was still blanked and nothing is
    refused, so a report that reached the old writer unparseable still does."""
    try:
        expected = ET.fromstring(before)
    except ET.ParseError:
        return
    _strip_hostnames(expected)
    try:
        actual = ET.fromstring(after)
    except ET.ParseError as exc:
        raise ValueError(f"blanking the hostname made the report unparseable: {exc}") from exc
    if any(element.get("hostname") for element in actual.iter()):
        raise ValueError("a hostname attribute survived blanking")
    _strip_hostnames(actual)
    if ET.tostring(actual) != ET.tostring(expected):
        raise ValueError("blanking the hostname changed more than the hostname attribute")


def _blank(match: re.Match[str]) -> str:
    # An attribute that is already empty, in either quote style, is the
    # normalised value: it is left exactly as written.
    return match.group(0) if not (match.group(1) or match.group(2)) else BLANKED


def blank_hostname(text: str) -> str:
    """`text` with every non-empty `hostname="..."` / `hostname='...'`
    attribute set to the empty string, by substitution on the text itself:
    the report is never re-serialised, so its case counts, outcomes, timing
    and formatting cannot move. A report that parses is checked to parse to
    the same tree."""
    blanked = HOSTNAME_ATTR_RE.sub(_blank, text)
    _check_same_report(text, blanked)
    return blanked


def publish(src: Path, dst: Path) -> str:
    """Write `src` to `dst` with the hostname blanked; return the digest of
    the bytes written, which an envelope or manifest of `dst` should carry."""
    data = blank_hostname(src.read_bytes().decode("utf-8")).encode("utf-8")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)
    return digest(data)


def resolve_results_xml(xml: object) -> Path | None:
    """Anchor klt's `environment.results_xml` on REPO_ROOT (#552).

    klt >= 0.9 reports a `{path, scope, sha256}` document: `scope: "repo"`
    means `path` is relative to the repo (never this process's cwd), and
    `scope: "absent"` with a null path means no XML was produced. klt < 0.9
    reported a bare string (absolute, or repo-relative). Everything else --
    an unreadable or missing scope, a non-string/empty/absolute repo path,
    a path escaping REPO_ROOT, a non-string/non-dict value -- raises: klt
    named the results, so silently dropping them would mint a record that
    looks complete but is not. Returns None only for a missing value or an
    explicit absent document."""
    if xml is None:
        return None
    if isinstance(xml, dict):
        scope, path = xml.get("scope"), xml.get("path")
        if scope == "absent" and path is None:
            return None
        if scope == "repo":
            if not isinstance(path, str) or not path:
                raise RuntimeError(f"results_xml: 'repo' scope without a usable path: {xml!r}")
            rel = Path(path)
            if rel.is_absolute():
                raise RuntimeError(f"results_xml: 'repo' scope path is absolute: {xml!r}")
            target = (REPO_ROOT / rel).resolve()
            if not target.is_relative_to(REPO_ROOT.resolve()):
                raise RuntimeError(f"results_xml: 'repo' scope path escapes the repo root: {xml!r}")
            return target
        raise RuntimeError(f"results_xml: unreadable scope {scope!r}: {xml!r}")
    if isinstance(xml, str):
        if not xml:
            raise RuntimeError("results_xml: empty path")
        p = Path(xml)
        return p if p.is_absolute() else REPO_ROOT / p
    raise RuntimeError(f"results_xml: unexpected value: {xml!r}")


def _copy(envelope: Path | None, src: Path | None, dst: Path) -> int:
    if envelope is not None:
        try:
            doc = json.loads(envelope.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"ERROR: cannot read the envelope {envelope}: {exc}", file=sys.stderr)
            return 1
        try:
            src = resolve_results_xml(
                (doc.get("environment") or {}).get("results_xml") if isinstance(doc, dict) else None)
        except RuntimeError as exc:
            print(f"ERROR: {envelope}: {exc}", file=sys.stderr)
            return 1
        if src is None:
            print(f"{envelope} names no results XML; nothing copied to {dst}")
            return 0
    if not src.is_file():
        print(f"ERROR: the results XML {src} does not exist; nothing copied", file=sys.stderr)
        return 1
    try:
        publish(src, dst)
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"ERROR: cannot publish {src}: {exc}", file=sys.stderr)
        return 1
    return 0


def _normalize(paths: list[Path]) -> int:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files.extend(sorted(p for p in path.rglob(f"*{REPORT_SUFFIX}")
                                if p.is_file() and not p.is_symlink()))
        elif path.is_file():
            files.append(path)
        else:
            print(f"ERROR: {path} is neither a file nor a directory", file=sys.stderr)
            return 1
    blanked = 0
    for path in files:
        data = path.read_bytes()
        if b"\0" in data[:_BINARY_SNIFF] or b"hostname" not in data:
            continue
        try:
            before = data.decode("utf-8")
            after = blank_hostname(before)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            print(f"ERROR: {path}: {exc}", file=sys.stderr)
            return 1
        if after != before:
            path.write_bytes(after.encode("utf-8"))
            blanked += 1
    print(f"blanked the hostname of {blanked} file(s) ({len(files)} report(s) scanned)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    copy = commands.add_parser("copy", help="copy a results XML, hostname blanked")
    copy.add_argument("--envelope", type=Path,
                      help="klt's JSON envelope: copy the results XML it names")
    copy.add_argument("src", nargs="?", type=Path, help="the results XML to copy")
    copy.add_argument("dst", type=Path, help="where to write the published report")
    normalize = commands.add_parser("normalize", help="blank reports in place")
    normalize.add_argument("paths", nargs="+", type=Path, help="a report or a directory tree")
    args = parser.parse_args(argv)

    if args.command == "copy":
        if (args.envelope is None) == (args.src is None):
            parser.error("copy takes either --envelope ENV.json or SRC, plus DST")
        return _copy(args.envelope, args.src, args.dst)
    return _normalize(args.paths)


if __name__ == "__main__":
    sys.exit(main())
