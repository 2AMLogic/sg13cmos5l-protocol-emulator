"""Schema rules for `klt artifact` store manifests, shared by every reader (#1140).

`scripts/check_artifact_manifests.py`, `verification/check_records.py` and
`verification/artifact_store.py` all decide whether a manifest is usable. They
ask this module, so none of them accepts a manifest that klt refuses: klt
rejects the WHOLE file when one entry is malformed, and a manifest it rejects
grades every item that cites it `artifact_unavailable`. `entry_errors` covers
klt's own entry rules (required and optional fields, the exact `producer`
block, a positive `size`) and adds this repo's: kind `evidence`, a `name`.

Offline, standard library only; no broker and no stored bytes.
"""

from __future__ import annotations

import json
import re

MANIFEST_DIR = "manifests/artifacts"
RECORDS_DIR = "verification/records"
REQUIRED_FIELDS = ("sha256", "size", "kind", "producer", "uri")
OPTIONAL_FIELDS = ("name", "media_type")
PRODUCER_FIELDS = ("tool", "version", "loom.repo", "commit")
SHA_RE = re.compile(r"[0-9a-f]{64}")
URI_RE = re.compile(r"artifact:[^/\s]\S*")
FORBIDDEN_RE = re.compile(r"s3://|arn:aws:")


def run_manifest_for(name: str) -> str | None:
    """The one manifest that may hold an entry named by the tree path `name`:
    `verification/records/<experiment>/artifacts/<record-id>/...` belongs to
    `manifests/artifacts/<experiment>-<record-id>.manifest.json`. None when
    `name` is not an artifact path of a recorded run."""
    prefix = RECORDS_DIR + "/"
    if not name.startswith(prefix):
        return None
    parts = name[len(prefix):].split("/")
    if len(parts) < 4 or parts[1] != "artifacts" or any(p in ("", ".", "..") for p in parts):
        return None
    return f"{MANIFEST_DIR}/{parts[0]}-{parts[2]}.manifest.json"


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _producer_errors(producer: object) -> list[str]:
    if not isinstance(producer, dict):
        return ["`producer` must be an object"]
    errs = []
    if set(producer) != set(PRODUCER_FIELDS):
        errs.append(f"`producer` must carry exactly {', '.join(PRODUCER_FIELDS)}")
    for field in ("tool", "version", "loom.repo"):
        if not isinstance(producer.get(field), str) or not producer.get(field):
            errs.append(f"`producer.{field}` must be a non-empty string")
    if producer.get("commit") is not None and not isinstance(producer["commit"], str):
        errs.append("`producer.commit` must be a string or null")
    return errs


def entry_errors(entry: object) -> list[str]:
    """Why one manifest entry cannot be used, or []."""
    if not isinstance(entry, dict):
        return ["entry is not an object"]
    errs = []
    extra = sorted(set(entry) - set(REQUIRED_FIELDS) - set(OPTIONAL_FIELDS))
    if extra:
        errs.append(f"unknown field(s) {', '.join(extra)}")
    sha = entry.get("sha256")
    if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
        errs.append("`sha256` must be 64 lowercase hex digits")
    if not _is_int(entry.get("size")) or entry["size"] < 1:
        errs.append("`size` must be a positive integer")
    if entry.get("kind") != "evidence":
        errs.append("`kind` must be `evidence`")
    if not isinstance(entry.get("name"), str) or not entry.get("name"):
        errs.append("`name` must be a non-empty string")
    if "media_type" in entry and not isinstance(entry["media_type"], str):
        errs.append("`media_type` must be a string")
    uri = entry.get("uri")
    if not isinstance(uri, str) or not URI_RE.fullmatch(uri):
        errs.append("`uri` must be a string starting with `artifact:`")
    elif isinstance(sha, str) and uri.rsplit("/", 1)[-1] != sha:
        errs.append("`uri` must end in the entry's sha256")
    return errs + _producer_errors(entry.get("producer"))


def manifest_errors(text: str) -> tuple[list[str], list[dict]]:
    """Return (errors, well-formed entries) for one manifest's text. Any
    error makes the whole manifest unusable to klt."""
    if FORBIDDEN_RE.search(text):
        return ["names a storage bucket or cloud account (`s3://` / `arn:aws:`)"], []
    try:
        doc = json.loads(text)
    except ValueError as exc:
        return [f"not valid JSON: {exc}"], []
    if not isinstance(doc, dict) or not _is_int(doc.get("schema_version")) or doc["schema_version"] != 1:
        return ["`schema_version` must be 1"], []
    entries = doc.get("entries")
    if not isinstance(entries, list) or not entries:
        return ["`entries` must be a non-empty list"], []
    errs, good = [], []
    for i, entry in enumerate(entries):
        bad = entry_errors(entry)
        errs.extend(f"entries[{i}]: {e}" for e in bad)
        if not bad:
            good.append(entry)
    return errs, good
