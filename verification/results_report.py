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
    python3 verification/results_report.py copy --envelope ENV.json --output-envelope PUBLISHED.json DST.xml
        publish the report and a matching copy of the envelope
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
from collections.abc import Iterator
from pathlib import Path

from _repo_utils import REPO_ROOT

# Tokenize start tags without reserializing the document. This also works on
# standalone tags in Markdown and on a start tag truncated at EOF.
_NAME_START = (
    r":A-Z_a-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u02FF\u0370-\u037D"
    r"\u037F-\u1FFF\u200C-\u200D\u2070-\u218F\u2C00-\u2FEF\u3001-\uD7FF"
    r"\uF900-\uFDCF\uFDF0-\uFFFD\U00010000-\U000EFFFF"
)
_XML_NAME = rf"[{_NAME_START}][{_NAME_START}0-9.\-\u00B7\u0300-\u036F\u203F-\u2040]*"
_XML_SPACE = r"[ \t\r\n]"
_XML_QUOTED = r"""(?:"[^"]*"|'[^']*')"""
_XML_ASSIGNMENT = rf"{_XML_SPACE}*={_XML_SPACE}*"
_XML_COMMENT = r"<!--.*?(?:-->|\Z)"
_XML_PI = r"<\?.*?(?:\?>|\Z)"
_XML_MARKUP_RE = re.compile(
    rf"{_XML_COMMENT}|<!\[CDATA\[.*?(?:\]\]>|\Z)|{_XML_PI}|"
    # Declarations and the internal subset can include quoted markup.
    rf"""<!DOCTYPE(?:{_XML_QUOTED}|[^"'\[>])*(?:\["""
    rf"""(?:{_XML_COMMENT}|{_XML_PI}|{_XML_QUOTED}|[^"'\]])*\]{_XML_SPACE}*)?>|"""
    rf"<{_XML_NAME}(?P<attrs>(?:{_XML_SPACE}+{_XML_NAME}{_XML_ASSIGNMENT}{_XML_QUOTED})*)"
    rf"{_XML_SPACE}*(?:/?>|\Z)",
    re.DOTALL,
)
_XML_ATTRIBUTE_RE = re.compile(rf"(?P<name>{_XML_NAME}){_XML_ASSIGNMENT}(?P<value>{_XML_QUOTED})")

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


def hostname_spans(text: str) -> Iterator[tuple[int, int]]:
    """Offsets of non-empty hostname attributes in XML start tags."""
    for markup in _XML_MARKUP_RE.finditer(text):
        start, end = markup.span("attrs")
        if start == -1:
            continue
        for attr in _XML_ATTRIBUTE_RE.finditer(text, start, end):
            if attr["name"] == "hostname" and len(attr["value"]) > 2:
                yield attr.span()


def blank_hostname(text: str) -> str:
    """`text` with every non-empty `hostname="..."` / `hostname='...'`
    attribute set to the empty string, by substitution on the text itself:
    the report is never re-serialised, so its case counts, outcomes, timing
    and formatting cannot move. A report that parses is checked to parse to
    the same tree."""
    parts = []
    offset = 0
    for start, end in hostname_spans(text):
        parts.extend((text[offset:start], BLANKED))
        offset = end
    parts.append(text[offset:])
    blanked = "".join(parts)
    _check_same_report(text, blanked)
    return blanked


def publish(src: Path, dst: Path) -> str:
    """Write `src` to `dst` with the hostname blanked; return the digest of
    the bytes written, which an envelope or manifest of `dst` should carry."""
    data = blank_hostname(src.read_bytes().decode("utf-8")).encode("utf-8")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)
    return digest(data)


def resolve_results_xml(xml: object, run_dir: Path | None = None) -> Path | None:
    """Anchor klt's `environment.results_xml` on REPO_ROOT (#552).

    klt >= 0.9 reports a `{path, scope, sha256}` document: `scope: "repo"`
    means `path` is relative to the repo (never this process's cwd), and
    `scope: "absent"` with a null path means no XML was produced. klt < 0.9
    reported a bare string (absolute, or repo-relative). Everything else --
    an unreadable or missing scope, a non-string/empty/absolute repo path,
    a path escaping REPO_ROOT, a non-string/non-dict value -- raises: klt
    named the results, so silently dropping them would mint a record that
    looks complete but is not. Returns None only for a missing value or an
    explicit absent document.

    klt >= 0.10.13 names no path for a Git-ignored file (`scope: "external"`).
    Then the report is the one XML klt wrote for the request in `run_dir`
    whose digest is the envelope's; without exactly that match it raises."""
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
        if scope == "external" and path is None and run_dir is not None and xml.get("sha256"):
            want = str(xml["sha256"]).removeprefix("sha256:")
            for found in sorted((run_dir / ".klt").glob("functional-verification/**/*.xml")):
                if digest(found.read_bytes()).removeprefix("sha256:") == want:
                    return found.resolve()
        raise RuntimeError(f"results_xml: unreadable scope {scope!r}: {xml!r}")
    if isinstance(xml, str):
        if not xml:
            raise RuntimeError("results_xml: empty path")
        p = Path(xml)
        return p if p.is_absolute() else REPO_ROOT / p
    raise RuntimeError(f"results_xml: unexpected value: {xml!r}")


def _copy(envelope: Path | None, src: Path | None, dst: Path, output_envelope: Path | None) -> int:
    try:
        if envelope is None:
            publish(src, dst)
            return 0

        doc = json.loads(envelope.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            raise ValueError(f"{envelope}: expected an envelope object")
        environment = doc.get("environment")
        if environment is not None and not isinstance(environment, dict):
            raise ValueError(f"{envelope}: expected an environment object")
        xml = environment.get("results_xml") if environment is not None else None
        src = resolve_results_xml(xml, envelope.parent)
        if src is None:
            if output_envelope is not None:
                raise ValueError(f"{envelope} names no results XML to freeze")
            print(f"{envelope} names no results XML; nothing copied to {dst}")
            return 0
        if output_envelope is None:
            publish(src, dst)
            return 0

        report_target, envelope_target = dst.resolve(), output_envelope.resolve()
        output_path = report_target.relative_to(REPO_ROOT.resolve()).as_posix()
        if {report_target, envelope_target} & {src.resolve(), envelope.resolve()}:
            raise ValueError("output paths must differ from the source report and envelope")
        if report_target == envelope_target:
            raise ValueError("the published report and envelope must have distinct paths")

        raw = src.read_bytes()
        results = dict(xml) if isinstance(xml, dict) else {}
        recorded_hash = results.get("sha256")
        raw_hash = digest(raw)
        if recorded_hash is not None and recorded_hash not in (raw_hash, raw_hash.removeprefix("sha256:")):
            raise ValueError(f"{src} does not match the source envelope's results_xml.sha256")
        data = blank_hostname(raw.decode("utf-8")).encode("utf-8")
        results.update(path=output_path, scope="repo", sha256=digest(data))
        environment["results_xml"] = results

        output_envelope.parent.mkdir(parents=True, exist_ok=True)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        output_envelope.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: cannot publish results: {exc}", file=sys.stderr)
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
    copy.add_argument("--output-envelope", type=Path,
                      help="with --envelope, write a copy with the published report's path and digest")
    copy.add_argument("src", nargs="?", type=Path, help="the results XML to copy")
    copy.add_argument("dst", type=Path, help="where to write the published report")
    normalize = commands.add_parser("normalize", help="blank reports in place")
    normalize.add_argument("paths", nargs="+", type=Path, help="a report or a directory tree")
    args = parser.parse_args(argv)

    if args.command == "copy":
        if (args.envelope is None) == (args.src is None):
            parser.error("copy takes either --envelope ENV.json or SRC, plus DST")
        if args.output_envelope is not None and args.envelope is None:
            parser.error("--output-envelope requires --envelope")
        return _copy(args.envelope, args.src, args.dst, args.output_envelope)
    return _normalize(args.paths)


if __name__ == "__main__":
    sys.exit(main())
