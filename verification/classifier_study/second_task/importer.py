#!/usr/bin/env python3
"""Importer for the study's second task (issue #920): UCI HAR.

Fetches the chosen archive, checks it against the SHA-256 committed in
`source.json`, cuts group-disjoint train, validation and test splits by the
rules in `CRITERIA.md`, and writes them in the format `FORMAT.md` describes.
Standard library only. No network is needed once the archive is cached, or
when `--source-dir` names an extracted copy of the dataset.

Usage:
    python3 verification/classifier_study/second_task/importer.py
        [--out DIR] [--cache DIR] [--source-dir DIR] [--seed N] [--levels Q]

Exit codes: 0 splits written, 1 refused (the checksum, a source file, or a
limit fixed in `CRITERIA.md`), 2 usage.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import io
import json
import math
import os
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE_FILE = HERE / "source.json"
FORMAT = "second-task-split 1"
DEFAULT_SEED = 20261224
DEFAULT_LEVELS = 16
DEFAULT_OUT = HERE / "cache" / "splits"
DEFAULT_CACHE = HERE / "cache" / "raw"
SPLITS = ("train", "validation", "test")
USER_AGENT = ("sg13cmos5l-protocol-emulator second-task importer, "
              "https://github.com/2AMLogic/sg13cmos5l-protocol-emulator/issues/920")
SOURCE_KEYS = ("task", "name", "repository", "page_url", "download_url", "doi",
               "archive_file", "archive_sha256", "archive_size_bytes", "archive_member",
               "licence", "sample_rate_hz", "channel_rule", "channels_in_file_order",
               "channel_groups_in_description_order", "parts")
SOURCE_RECORD = ("name", "repository", "page_url", "download_url", "doi",
                 "archive_sha256", "archive_size_bytes", "licence")

# The limits of `CRITERIA.md`, C4 and C5. A real import that breaks one of
# them is refused; `test_second_task_import.py` holds them to the text.
MAX_CHANNELS = 4
MAX_CLASSES = 8
MIN_SAMPLES = 32
MAX_SAMPLES = 256
MIN_SEQUENCES = {"train": 2000, "validation": 400, "test": 1000}
MIN_GROUPS = 10


class Refused(Exception):
    """The import stops: the archive, a source file or a limit is not right."""


class Sequence:
    """One window: where it came from, its label, and its samples."""

    __slots__ = ("seq_id", "group", "label", "values", "quantised")

    def __init__(self, seq_id: str, group: str, label: int, values: list[list[float]]):
        self.seq_id = seq_id
        self.group = group
        self.label = label
        self.values = values
        self.quantised: list[list[int]] = []


class ZipTree:
    """The dataset's text files inside the nested archive."""

    def __init__(self, zf: zipfile.ZipFile, root: str) -> None:
        self.zf = zf
        self.root = root

    def lines(self, name: str):
        try:
            handle = self.zf.open(self.root + name)
        except KeyError:
            raise Refused(f"the archive has no file {self.root + name}") from None
        return io.TextIOWrapper(handle, encoding="ascii")


class DirTree:
    """The dataset's text files in an extracted directory."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def lines(self, name: str):
        path = self.root / name
        if not path.is_file():
            raise Refused(f"no file {path}")
        return open(path, encoding="ascii")


# ---------------------------------------------------------------- hashing


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("ascii")).hexdigest()


# ---------------------------------------------------------------- fetching


def load_source(path: Path = SOURCE_FILE) -> dict:
    with open(path, encoding="utf-8") as handle:
        source = json.load(handle)
    for key in SOURCE_KEYS:
        if key not in source:
            raise Refused(f"{path} has no {key!r}")
    return source


def fetch(source: dict, cache: Path) -> Path:
    """Return the archive, downloading it unless a copy with the committed
    hash is cached. A download that does not match the hash is deleted and
    refused, never kept."""
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / source["archive_file"]
    expected = source["archive_sha256"]
    if target.is_file() and sha256_file(target) == expected:
        return target
    partial = target.with_name(target.name + ".part")
    request = urllib.request.Request(source["download_url"], headers={"User-Agent": USER_AGENT})
    print(f"fetching {source['download_url']}", file=sys.stderr)
    with urllib.request.urlopen(request, timeout=120) as response, open(partial, "wb") as out:
        shutil.copyfileobj(response, out)
    digest = sha256_file(partial)
    if digest != expected:
        partial.unlink(missing_ok=True)
        raise Refused(
            f"the downloaded archive hashes to {digest}, not to the committed "
            f"{expected}. The source has changed; a person has to look at it "
            f"and commit the new hash, with a note saying what changed.")
    os.replace(partial, target)
    return target


def open_tree(archive: Path, source: dict) -> ZipTree:
    """Open the dataset inside the archive the source serves."""
    try:
        outer = zipfile.ZipFile(archive)
    except zipfile.BadZipFile:
        raise Refused(f"{archive} is not a zip archive") from None
    try:
        inner_bytes = outer.read(source["archive_member"])
    except KeyError:
        raise Refused(f"the archive has no member {source['archive_member']!r}") from None
    try:
        inner = zipfile.ZipFile(io.BytesIO(inner_bytes))
    except zipfile.BadZipFile:
        raise Refused(f"{source['archive_member']} is not a zip archive") from None
    marker = "activity_labels.txt"
    roots = [name[:-len(marker)] for name in inner.namelist()
             if name.endswith(marker) and "__MACOSX" not in name]
    if len(roots) != 1:
        raise Refused(f"expected one {marker} in the archive, found {len(roots)}")
    return ZipTree(inner, roots[0])


# ---------------------------------------------------------------- reading


def read_windows(tree, part: str, channels: list[str]):
    """Yield (index, subject, label, rows) for each window of one part of
    the source. `rows` holds every channel's values as the file writes them,
    so that two windows are compared exactly."""
    files = [tree.lines(f"{part}/Inertial Signals/{channel}_{part}.txt") for channel in channels]
    subjects = tree.lines(f"{part}/subject_{part}.txt")
    labels = tree.lines(f"{part}/y_{part}.txt")
    handles = [*files, subjects, labels]
    try:
        index = 0
        while True:
            rows = [handle.readline() for handle in files]
            subject = subjects.readline()
            label = labels.readline()
            if all(not line.strip() for line in (*rows, subject, label)):
                return
            if not all(rows) or not subject.strip() or not label.strip() or not all(r.strip() for r in rows):
                raise Refused(f"the {part} files disagree, at window {index}")
            try:
                window = (index, subject.strip(), int(label), [r.split() for r in rows])
            except ValueError:
                raise Refused(f"a label in y_{part}.txt is not an integer, at window {index}") from None
            yield window
            index += 1
    finally:
        for handle in handles:
            handle.close()


def shared_samples(previous: list[list[str]], rows: list[list[str]]) -> int:
    """Length of the run of samples with which `rows` starts and
    `previous` ends, on every channel; 0 when there is none."""
    limit = min(min(len(p) for p in previous), min(len(r) for r in rows))
    head, tail = previous[0], rows[0]
    for count in range(limit, 0, -1):
        if head[-count] == tail[0] and all(p[-count:] == r[:count] for p, r in zip(previous, rows)):
            return count
    return 0


def independent_windows(windows, dropped: dict[int, int]):
    """Rule S4. A window that shares samples with the last window kept for
    the same subject is dropped, and the length of the shared run counted."""
    last_subject, last_rows = None, None
    for index, subject, label, rows in windows:
        if subject == last_subject:
            count = shared_samples(last_rows, rows)
            if count:
                dropped[count] = dropped.get(count, 0) + 1
                continue
        last_subject, last_rows = subject, rows
        yield index, subject, label, rows


def read_class_names(tree) -> dict[int, str]:
    """The source's label numbers and the class names they stand for."""
    names: dict[int, str] = {}
    with tree.lines("activity_labels.txt") as handle:
        for line in handle:
            if not line.strip():
                continue
            number, _, name = line.strip().partition(" ")
            if not name:
                raise Refused(f"activity_labels.txt has a line without a name: {line.strip()!r}")
            try:
                names[int(number)] = name.strip()
            except ValueError:
                raise Refused(f"activity_labels.txt has a line without a number: {line.strip()!r}") from None
    return names


def load_sequences(tree, source: dict):
    """The sequences of every part of the source after rule S4, the class
    names, the groups the source holds out, the number of windows read and
    kept per part, and the windows dropped per part."""
    channels = source["channel_groups_in_description_order"][0]
    every_channel = source["channels_in_file_order"]
    if len(every_channel) != len(set(every_channel)):
        raise Refused("source.json lists a channel twice")
    if any(channel not in every_channel for channel in channels):
        raise Refused("source.json names a channel that is not in the files")
    column = [every_channel.index(channel) for channel in channels]
    class_names = read_class_names(tree)
    numbers: set[int] = set()
    sequences: list[Sequence] = []
    held_out: set[str] = set()
    part_of_group: dict[str, str] = {}
    windows_read: dict[str, int] = {}
    windows_kept: dict[str, int] = {}
    dropped_per_part: dict[str, dict[int, int]] = {}
    for part, info in sorted(source["parts"].items()):
        dropped: dict[int, int] = {}
        dropped_per_part[part] = dropped
        count = 0
        for index, subject, label, rows in independent_windows(read_windows(tree, part, every_channel), dropped):
            count += 1
            if part_of_group.setdefault(subject, part) != part:
                raise Refused(f"group {subject} appears in two parts of the source")
            numbers.add(label)
            length = len(rows[0])
            if any(len(row) != length for row in rows):
                raise Refused(f"window {index} of the {part} files has rows of different length")
            if not MIN_SAMPLES <= length <= MAX_SAMPLES:
                raise Refused(
                    f"a window of the {part} files has {length} samples; C4 allows "
                    f"{MIN_SAMPLES} to {MAX_SAMPLES}")
            try:
                values = [[float(rows[c][t]) for c in column] for t in range(length)]
            except ValueError:
                raise Refused(f"a value in window {index} of the {part} files is not a number") from None
            if not all(math.isfinite(v) for sample in values for v in sample):
                raise Refused(f"a value in window {index} of the {part} files is not finite")
            sequences.append(Sequence(f"{part}-{index:05d}", subject, label, values))
            if info["held_out"]:
                held_out.add(subject)
        windows_kept[part] = count
        windows_read[part] = count + sum(dropped.values())
    if not sequences:
        raise Refused("the source has no windows")
    if not numbers <= set(class_names):
        raise Refused(f"a label in the data has no name in activity_labels.txt: "
                      f"{sorted(numbers - set(class_names))}")
    order = sorted(numbers)
    index_of = {number: k for k, number in enumerate(order)}
    for sequence in sequences:
        sequence.label = index_of[sequence.label]
    return (sequences, [class_names[number] for number in order], held_out,
            windows_read, windows_kept, dropped_per_part)


# ---------------------------------------------------------------- splitting


def group_key(group: str):
    """Sort groups as numbers where they are numbers, else as text."""
    return (0, int(group), "") if group.isdigit() else (1, 0, group)


def seeded_order(groups, seed: int) -> list[str]:
    """Groups in an order that depends on the seed and on nothing else."""
    return sorted(groups, key=lambda g: hashlib.sha256(f"{seed}:{g}".encode("utf-8")).hexdigest())


def assign_groups(groups, held_out, seed: int) -> dict[str, list[str]]:
    """Rules S1 to S3. Returns the groups of each split, each sorted."""
    groups = sorted(set(groups), key=group_key)
    held_out = set(held_out)
    if not held_out <= set(groups):
        raise Refused("a held-out group has no sequences")
    if held_out:
        test = sorted(held_out, key=group_key)
    else:
        order = seeded_order(groups, seed)
        test = order[:max(3, math.ceil(0.3 * len(order)))]
    in_test = set(test)
    rest = [group for group in groups if group not in in_test]
    drawn = seeded_order(rest, seed)[:max(3, math.ceil(0.2 * len(rest)))]
    validation = sorted(drawn, key=group_key)
    chosen = set(drawn)
    train = [group for group in rest if group not in chosen]
    if not all((train, validation, test)):
        raise Refused(f"{len(groups)} groups are too few to split by rules S2 and S3")
    return {"train": train, "validation": validation, "test": test}


def fit_quantiser(sequences: list[Sequence], levels: int) -> list[dict[str, float]]:
    """Rule S5. One linear map per channel, fitted on the sequences given,
    which the caller takes from the training split alone."""
    channels = len(sequences[0].values[0])
    maps = []
    for c in range(channels):
        column = [sample[c] for sequence in sequences for sample in sequence.values]
        maps.append({"lo": min(column), "hi": max(column)})
    return maps


def quantise(sequences: list[Sequence], maps: list[dict[str, float]], levels: int) -> None:
    """Write `quantised` on each sequence: a sample's values mapped to
    0..levels-1 and clipped at the ends of the map."""
    scales = [(levels - 1) / (m["hi"] - m["lo"]) if m["hi"] > m["lo"] else 0.0 for m in maps]
    for sequence in sequences:
        sequence.quantised = [
            [max(0, min(levels - 1, math.floor((sample[c] - maps[c]["lo"]) * scales[c] + 0.5)))
             for c in range(len(maps))]
            for sample in sequence.values]


def check_limits(assignment: dict[str, list[str]], sequences: list[Sequence],
                 names: list[str], enforce_counts: bool) -> None:
    """Refuse what `CRITERIA.md` excludes: C4 always, C5 when `enforce_counts`."""
    faults = []
    channels = len(sequences[0].values[0])
    if channels > MAX_CHANNELS:
        faults.append(f"C4 allows at most {MAX_CHANNELS} channels, the data has {channels}")
    if len(names) > MAX_CLASSES:
        faults.append(f"C4 allows at most {MAX_CLASSES} classes, the data has {len(names)}")
    if enforce_counts:
        groups = {sequence.group for sequence in sequences}
        if len(groups) < MIN_GROUPS:
            faults.append(f"C5 needs at least {MIN_GROUPS} groups, the data has {len(groups)}")
        for split in SPLITS:
            members = set(assignment[split])
            count = sum(1 for sequence in sequences if sequence.group in members)
            if count < MIN_SEQUENCES[split]:
                faults.append(
                    f"C5 needs at least {MIN_SEQUENCES[split]} sequences for {split}, "
                    f"the split has {count}")
    if faults:
        raise Refused("the data break a limit of CRITERIA.md: " + "; ".join(faults))


# ---------------------------------------------------------------- writing


def render_split(source: dict, split: str, seed: int, levels: int, channels: list[str],
                 names: list[str], sequences: list[Sequence]) -> str:
    lines = [
        f"# format {FORMAT}",
        f"# task {source['task']}",
        f"# split {split}",
        f"# seed {seed}",
        f"# channels {len(channels)} {' '.join(channels)}",
        f"# levels {levels}",
        f"# classes {len(names)} {' '.join(names)}",
        "# columns seq_id group class n samples",
    ]
    for sequence in sorted(sequences, key=lambda s: s.seq_id):
        samples = [str(value) for sample in sequence.quantised for value in sample]
        lines.append(" ".join([sequence.seq_id, sequence.group, str(sequence.label),
                               str(len(sequence.quantised)), *samples]))
    return "\n".join(lines) + "\n"


def read_split(path):
    """Read one split file written by `render_split`. Returns the header
    (task, split, seed, levels, channels, classes) and, for each sequence,
    `(seq_id, group, class, samples)`, with `samples` a flat list of
    `n * channels` levels in time order. The loader #917 can import."""
    header: dict = {}
    sequences = []
    channels = levels = None
    with open(path, encoding="ascii") as handle:
        for number, line in enumerate(handle, 1):
            if line.startswith("#"):
                key, _, value = line[1:].strip().partition(" ")
                header[key] = value
                if key == "channels":
                    channels = int(value.split()[0])
                elif key == "levels":
                    levels = int(value)
                continue
            tokens = line.split()
            if len(tokens) < 4 or channels is None or levels is None:
                raise ValueError(f"{path}:{number}: a sequence needs the header and id, group, class and n")
            try:
                label, length = int(tokens[2]), int(tokens[3])
                values = [int(token) for token in tokens[4:]]
            except ValueError:
                raise ValueError(f"{path}:{number}: malformed sequence line") from None
            if len(values) != length * channels:
                raise ValueError(
                    f"{path}:{number}: {tokens[0]} declares {length} samples and has "
                    f"{len(values)} values for {channels} channels")
            if values and not all(0 <= value < levels for value in values):
                raise ValueError(f"{path}:{number}: {tokens[0]} has a value outside 0..{levels - 1}")
            sequences.append((tokens[0], tokens[1], label, values))
    for key in ("format", "task", "split", "seed", "channels", "levels", "classes"):
        if key not in header:
            raise ValueError(f"{path}: the header has no {key!r}")
    if header["format"] != FORMAT:
        raise ValueError(f"{path}: format is {header['format']!r}, not {FORMAT!r}")
    header["seed"] = int(header["seed"])
    header["levels"] = int(header["levels"])
    if len(header["channels"].split()) != int(header["channels"].split()[0]) + 1:
        raise ValueError(f"{path}: the header's channel count does not match its channel names")
    header["channels"] = header["channels"].split()[1:]
    if len(header["classes"].split()) != int(header["classes"].split()[0]) + 1:
        raise ValueError(f"{path}: the header's class count does not match its class names")
    header["classes"] = header["classes"].split()[1:]
    return header, sequences


def import_dataset(tree, source: dict, seed: int = DEFAULT_SEED, levels: int = DEFAULT_LEVELS,
                   enforce_counts: bool = True) -> dict:
    """Run the whole import without writing. Returns the manifest and the
    text of each split file. The result depends only on the data, the seed,
    the number of levels and this file."""
    if levels < 2:
        raise Refused("levels must be at least 2")
    sequences, names, held_out, windows_read, windows_kept, dropped_per_part = load_sequences(tree, source)
    assignment = assign_groups([sequence.group for sequence in sequences], held_out, seed)
    check_limits(assignment, sequences, names, enforce_counts)
    channels = source["channel_groups_in_description_order"][0]
    by_split = {}
    for split in SPLITS:
        members = set(assignment[split])
        by_split[split] = [s for s in sequences if s.group in members]
    maps = fit_quantiser(by_split["train"], levels)
    quantise(sequences, maps, levels)
    texts = {split: render_split(source, split, seed, levels, channels, names, by_split[split])
             for split in SPLITS}
    lengths = sorted({len(s.values) for s in sequences})
    manifest = {
        "format": FORMAT,
        "task": source["task"],
        "source": {key: source[key] for key in SOURCE_RECORD},
        "seed": seed,
        "levels": levels,
        "channels": channels,
        "channel_rule": source["channel_rule"],
        "classes": names,
        "samples_per_sequence": lengths[0] if len(lengths) == 1 else lengths,
        "sample_rate_hz": source["sample_rate_hz"],
        "quantiser": [dict(channel=channel, **maps[c]) for c, channel in enumerate(channels)],
        "windows_read": windows_read,
        "windows_kept": windows_kept,
        "windows_dropped_as_overlapping": {
            part: {str(count): n for count, n in sorted(dropped.items())}
            for part, dropped in dropped_per_part.items()},
        "splits": {},
    }
    for split in SPLITS:
        members = by_split[split]
        manifest["splits"][split] = {
            "file": f"{split}.txt",
            "sha256": sha256_text(texts[split]),
            "sequences": len(members),
            "groups": assignment[split],
            "sequences_per_class": [sum(1 for s in members if s.label == k) for k in range(len(names))],
        }
    return {"manifest": manifest, "splits": texts}


def write_import(result: dict, out: Path) -> dict:
    """Write the three split files and `manifest.json` into `out`. The
    manifest goes last, so a run that stops early leaves none."""
    out.mkdir(parents=True, exist_ok=True)
    for split in SPLITS:
        (out / f"{split}.txt").write_text(result["splits"][split], encoding="ascii")
    (out / "manifest.json").write_text(
        json.dumps(result["manifest"], indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return result["manifest"]


def import_archive(archive: Path, source: dict, out: Path, seed: int = DEFAULT_SEED,
                   levels: int = DEFAULT_LEVELS, enforce_counts: bool = True) -> dict:
    """Check `archive` against the committed hash, then import and write."""
    digest = sha256_file(archive)
    if digest != source["archive_sha256"]:
        raise Refused(
            f"{archive} hashes to {digest}, not to the committed "
            f"{source['archive_sha256']}. It is not the archive `source.json` pins.")
    result = import_dataset(open_tree(archive, source), source, seed, levels, enforce_counts)
    return write_import(result, out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="where the splits go")
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE, help="where the archive is kept")
    parser.add_argument("--source-dir", type=Path,
                        help="an extracted copy of the dataset, instead of the archive")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--levels", type=int, default=DEFAULT_LEVELS)
    args = parser.parse_args(argv)
    try:
        source = load_source()
        if args.source_dir is not None:
            result = import_dataset(DirTree(args.source_dir), source, args.seed, args.levels)
            manifest = write_import(result, args.out)
        else:
            manifest = import_archive(fetch(source, args.cache), source, args.out,
                                      args.seed, args.levels)
    except (Refused, OSError, ValueError, zipfile.BadZipFile, http.client.HTTPException) as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        return 1
    for split in SPLITS:
        info = manifest["splits"][split]
        print(f"{split:11} {info['sequences']:5} sequences  {len(info['groups']):2} groups  "
              f"sha256 {info['sha256']}")
    print(f"written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
