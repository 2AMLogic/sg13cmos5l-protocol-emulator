#!/usr/bin/env python3
"""Self-test of the second-task importer (issue #920), on made-up data.

The fixture is a small copy of the UCI HAR layout, written into a temporary
directory: 16 subjects, windows that overlap by half, one label per window.
No network and no real data are needed. Checked here: the same seed gives
the same splits byte for byte; no group and no sequence appears in two
splits; the source's held-out subjects are the test split; overlapping
windows are dropped, including a pair that shares a single sample; the
quantiser is fitted on the training split alone and clips; the limits of
`CRITERIA.md` refuse what breaks them, and are the ones the text states; an
archive with the wrong hash is refused; and the split files read back to
what was written. Run by `npm run lint`. Stdlib only.

Usage:
    python3 verification/test_second_task_import.py
Exit codes: 0 pass, 1 at least one case failed.
"""

from __future__ import annotations

import importlib.util
import io
import json
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr
from pathlib import Path

REPO = Path(__file__).resolve().parent
TASK_DIR = REPO / "classifier_study" / "second_task"
SPEC = importlib.util.spec_from_file_location("second_task_importer", TASK_DIR / "importer.py")
importer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(importer)

LENGTH = 32
TRAIN_SUBJECTS = [str(n) for n in range(1, 13)]
TEST_SUBJECTS = [str(n) for n in range(13, 17)]
CLASSES = ["1 WALKING", "2 SITTING"]
N_CLASSES = len(CLASSES)
CHANNELS = json.loads((TASK_DIR / "source.json").read_text(encoding="utf-8"))["channels_in_file_order"]
KEPT_IN_TRAIN_PART = len(TRAIN_SUBJECTS) * 2
KEPT_IN_TEST_PART = len(TEST_SUBJECTS)


def value(offset: int, t: int, channel: int, bias: float = 0.0) -> str:
    """A sample written the way the source writes its samples. Distinct
    samples get distinct text, so two windows share text only when they
    share a sample."""
    return f"{bias + offset + t + channel / 10:.7e}"


def write_part(root: Path, part: str, subjects: list[str], windows: int, bias: float = 0.0,
               strides: list[int] | None = None, label_for=None, length: int = LENGTH) -> None:
    """Write one part of the fixture: each subject one recording, cut into
    `windows` windows. `strides` gives the start of each window after the
    first; the default is half a window, as the source documents."""
    strides = strides or [length // 2] * (windows - 1)
    signals = {channel: [] for channel in CHANNELS}
    subject_lines: list[str] = []
    label_lines: list[str] = []
    offset = 0
    for number, subject in enumerate(subjects):
        starts = [0]
        for stride in strides:
            starts.append(starts[-1] + stride)
        total = starts[-1] + length
        for k, start in enumerate(starts):
            for c, channel in enumerate(CHANNELS):
                signals[channel].append(" ".join(value(offset, start + t, c, bias) for t in range(length)))
            subject_lines.append(subject)
            label_lines.append(str(label_for(number, k) if label_for else 1 + (k // 2) % N_CLASSES))
        offset += total
    folder = root / part / "Inertial Signals"
    folder.mkdir(parents=True, exist_ok=True)
    for channel, lines in signals.items():
        (folder / f"{channel}_{part}.txt").write_text("\n".join(lines) + "\n", encoding="ascii")
    (root / part / f"subject_{part}.txt").write_text("\n".join(subject_lines) + "\n", encoding="ascii")
    (root / part / f"y_{part}.txt").write_text("\n".join(label_lines) + "\n", encoding="ascii")


def write_fixture(root: Path, test_bias: float = 0.0, classes: list[str] | None = None) -> Path:
    root.mkdir(parents=True)
    (root / "activity_labels.txt").write_text("\n".join(classes or CLASSES) + "\n", encoding="ascii")
    write_part(root, "train", TRAIN_SUBJECTS, 4)
    write_part(root, "test", TEST_SUBJECTS, 2, bias=test_bias)
    return root


def source_with(**changes) -> dict:
    source = json.loads((TASK_DIR / "source.json").read_text(encoding="utf-8"))
    source.update(changes)
    return source


def nested_archive(fixture: Path, target: Path) -> str:
    """Pack the fixture the way the source serves it: a zip inside a zip."""
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as zf:
        for path in sorted(fixture.rglob("*.txt")):
            zf.write(path, f"UCI HAR Dataset/{path.relative_to(fixture).as_posix()}")
    with zipfile.ZipFile(target, "w") as zf:
        zf.writestr("UCI HAR Dataset.zip", inner.getvalue())
    return importer.sha256_file(target)


def read_back(result: dict, folder: Path, split: str):
    path = folder / f"{split}.txt"
    path.write_text(result["splits"][split], encoding="ascii")
    return importer.read_split(path)[1]


class Scratch(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.source = source_with()
        self.root = write_fixture(self.tmp / "UCI HAR Dataset")


class SplitsRepeat(Scratch):
    def test_same_seed_gives_the_same_bytes(self):
        first = importer.import_dataset(importer.DirTree(self.root), self.source, seed=7, enforce_counts=False)
        second = importer.import_dataset(importer.DirTree(self.root), self.source, seed=7, enforce_counts=False)
        self.assertEqual(json.dumps(first["manifest"], sort_keys=True),
                         json.dumps(second["manifest"], sort_keys=True))
        for split in importer.SPLITS:
            self.assertEqual(first["splits"][split], second["splits"][split])

    def test_counts_are_what_the_fixture_holds(self):
        manifest = importer.import_dataset(importer.DirTree(self.root), self.source, enforce_counts=False)["manifest"]
        self.assertEqual(manifest["windows_read"], {"test": 8, "train": 48})
        self.assertEqual(manifest["windows_dropped_as_overlapping"], {"test": {"16": 4}, "train": {"16": 24}})
        self.assertEqual(manifest["samples_per_sequence"], LENGTH)
        self.assertEqual(manifest["classes"], ["WALKING", "SITTING"])
        self.assertEqual(manifest["channels"], ["total_acc_x", "total_acc_y", "total_acc_z"])
        self.assertEqual(manifest["seed"], importer.DEFAULT_SEED)
        self.assertEqual(manifest["levels"], 16)

    def test_the_number_of_levels_is_recorded_and_changes_the_output(self):
        eight = importer.import_dataset(importer.DirTree(self.root), self.source, levels=8, enforce_counts=False)
        self.assertEqual(eight["manifest"]["levels"], 8)
        self.assertNotEqual(eight["splits"]["train"],
                            importer.import_dataset(importer.DirTree(self.root), self.source, levels=16,
                                                    enforce_counts=False)["splits"]["train"])


class SplitsDoNotLeak(Scratch):
    def setUp(self):
        super().setUp()
        self.result = importer.import_dataset(importer.DirTree(self.root), self.source, seed=3, enforce_counts=False)

    def test_no_group_is_in_two_splits(self):
        seen = {}
        for split in importer.SPLITS:
            for _, group, _, _ in read_back(self.result, self.tmp, split):
                self.assertEqual(seen.get(group, split), split, f"group {group} is in two splits")
                seen[group] = split
        self.assertEqual(set(seen), set(TRAIN_SUBJECTS + TEST_SUBJECTS))

    def test_no_sequence_is_in_two_splits_and_all_are_kept(self):
        ids = [seq_id for split in importer.SPLITS for seq_id, _, _, _ in read_back(self.result, self.tmp, split)]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), KEPT_IN_TRAIN_PART + KEPT_IN_TEST_PART)

    def test_the_sources_held_out_subjects_are_the_test_split(self):
        groups = {split: set(self.result["manifest"]["splits"][split]["groups"]) for split in importer.SPLITS}
        self.assertEqual(groups["test"], set(TEST_SUBJECTS))
        self.assertEqual(groups["train"] | groups["validation"], set(TRAIN_SUBJECTS))
        self.assertEqual((len(groups["train"]), len(groups["validation"])), (9, 3))
        for split in importer.SPLITS:
            self.assertEqual({group for _, group, _, _ in read_back(self.result, self.tmp, split)}, groups[split])

    def test_the_draw_waits_on_the_seed_and_leaves_the_test_split_alone(self):
        partitions = set()
        for seed in range(1, 25):
            result = importer.import_dataset(importer.DirTree(self.root), self.source, seed=seed, enforce_counts=False)
            groups = result["manifest"]["splits"]
            self.assertEqual(groups["test"]["groups"], sorted(TEST_SUBJECTS, key=importer.group_key))
            partitions.add((tuple(groups["train"]["groups"]), tuple(groups["validation"]["groups"])))
        self.assertGreater(len(partitions), 1)

    def test_without_held_out_groups_the_draw_takes_30_and_20_percent(self):
        thirty = importer.assign_groups([str(g) for g in range(1, 31)], set(), seed=1)
        self.assertEqual((len(thirty["train"]), len(thirty["validation"]), len(thirty["test"])), (16, 5, 9))
        ten = importer.assign_groups([str(g) for g in range(1, 11)], set(), seed=1)
        self.assertEqual((len(ten["train"]), len(ten["validation"]), len(ten["test"])), (4, 3, 3))
        self.assertEqual(sorted(ten["train"] + ten["validation"] + ten["test"], key=importer.group_key),
                         [str(g) for g in range(1, 11)])

    def test_too_few_groups_are_refused(self):
        for groups, held_out in ((["1", "2", "3"], set()), (["1", "2", "3"], {"3"}), (["1", "2"], {"9"})):
            with self.assertRaises(importer.Refused, msg=(groups, held_out)):
                importer.assign_groups(groups, held_out, seed=1)


class OverlappingWindows(Scratch):
    def test_windows_sharing_half_are_dropped_and_the_first_of_each_pair_kept(self):
        result = importer.import_dataset(importer.DirTree(self.root), self.source, enforce_counts=False)
        self.assertEqual(result["manifest"]["windows_dropped_as_overlapping"],
                         {"test": {"16": 4}, "train": {"16": 24}})
        ids = sorted(seq_id for split in ("train", "validation")
                     for seq_id, _, _, _ in read_back(result, self.tmp, split))
        self.assertEqual(ids[:4], ["train-00000", "train-00002", "train-00004", "train-00006"])

    def test_a_window_sharing_one_sample_is_dropped_too(self):
        root = write_fixture(self.tmp / "one")
        write_part(root, "train", ["1", "2", "3", "4"], 4, strides=[LENGTH - 1, LENGTH // 2, 0])
        write_part(root, "test", ["9"], 1)
        manifest = importer.import_dataset(importer.DirTree(root), self.source, enforce_counts=False)["manifest"]
        self.assertEqual(manifest["windows_dropped_as_overlapping"]["train"], {"1": 4, "32": 4})
        self.assertEqual(manifest["windows_read"]["train"], 16)
        self.assertEqual(manifest["windows_kept"]["train"], 8)
        self.assertEqual(manifest["splits"]["train"]["sequences"] + manifest["splits"]["validation"]["sequences"], 8)

    def test_shared_samples_finds_the_longest_run(self):
        rows = [[f"{c}{t}" for t in range(8)] for c in range(2)]
        shifted = [[f"{c}{t}" for t in range(4, 12)] for c in range(2)]
        one = [[f"{c}{t}" for t in range(7, 15)] for c in range(2)]
        apart = [[f"x{c}{t}" for t in range(8)] for c in range(2)]
        self.assertEqual(importer.shared_samples(rows, shifted), 4)
        self.assertEqual(importer.shared_samples(rows, one), 1)
        self.assertEqual(importer.shared_samples(rows, apart), 0)
        self.assertEqual(importer.shared_samples(rows, rows), 8)

    def test_a_group_in_two_parts_is_refused(self):
        root = write_fixture(self.tmp / "both")
        write_part(root, "train", ["1", "2"], 1)
        write_part(root, "test", ["2"], 1)
        with self.assertRaisesRegex(importer.Refused, "two parts"):
            importer.import_dataset(importer.DirTree(root), self.source, enforce_counts=False)


class Quantiser(Scratch):
    def test_fitted_on_the_sequences_given_and_clipping_at_the_ends(self):
        def sequence(values):
            return importer.Sequence("s", "1", 0, [[v, v * 2] for v in values])

        maps = importer.fit_quantiser([sequence([0.0, 2.5, 5.0, 10.0])], 16)
        self.assertEqual(maps, [{"lo": 0.0, "hi": 10.0}, {"lo": 0.0, "hi": 20.0}])
        other = [sequence([-5.0, 0.0, 5.0, 10.0, 20.0])]
        importer.quantise(other, maps, 16)
        self.assertEqual([sample[0] for sample in other[0].quantised], [0, 0, 8, 15, 15])
        self.assertEqual([sample[1] for sample in other[0].quantised], [0, 0, 8, 15, 15])

    def test_a_flat_channel_maps_to_zero(self):
        flat = [importer.Sequence("s", "1", 0, [[3.0]] * 4)]
        importer.quantise(flat, importer.fit_quantiser(flat, 16), 16)
        self.assertEqual([sample[0] for sample in flat[0].quantised], [0, 0, 0, 0])

    def test_values_beyond_the_training_range_are_clipped(self):
        high = importer.import_dataset(importer.DirTree(write_fixture(self.tmp / "high", test_bias=2000.0)),
                                       self.source, enforce_counts=False)
        low = importer.import_dataset(importer.DirTree(write_fixture(self.tmp / "low", test_bias=-2000.0)),
                                      self.source, enforce_counts=False)
        self.assertTrue(all(m["hi"] < 2000 and m["lo"] > -2000 for m in high["manifest"]["quantiser"]))
        above = {v for _, _, _, samples in read_back(high, self.tmp, "test") for v in samples}
        below = {v for _, _, _, samples in read_back(low, self.tmp, "test") for v in samples}
        self.assertEqual(above, {15})
        self.assertEqual(below, {0})
        inside = {v for _, _, _, samples in read_back(high, self.tmp, "train") for v in samples}
        self.assertGreater(len(inside), 2)
        self.assertTrue(all(0 <= v < 16 for v in inside))


class Limits(Scratch):
    def test_the_counts_of_a_small_dataset_are_refused_with_each_split_named(self):
        with self.assertRaisesRegex(
                importer.Refused,
                r"C5 needs at least 2000 sequences for train, the split has 18; "
                r"C5 needs at least 400 sequences for validation, the split has 6; "
                r"C5 needs at least 1000 sequences for test, the split has 4$"):
            importer.import_dataset(importer.DirTree(self.root), self.source, enforce_counts=True)

    def test_a_dataset_with_too_few_groups_is_refused(self):
        root = self.tmp / "few"
        root.mkdir()
        (root / "activity_labels.txt").write_text("\n".join(CLASSES) + "\n", encoding="ascii")
        write_part(root, "train", ["1", "2", "3", "4", "5"], 4)
        write_part(root, "test", ["6"], 2)
        with self.assertRaisesRegex(importer.Refused, "C5 needs at least 10 groups, the data has 6"):
            importer.import_dataset(importer.DirTree(root), self.source, enforce_counts=True)

    def test_c4_holds_even_for_a_fixture(self):
        five = source_with(channel_groups_in_description_order=[
            ["total_acc_x", "total_acc_y", "total_acc_z", "body_acc_x", "body_acc_y"]])
        with self.assertRaisesRegex(importer.Refused, "at most 4 channels, the data has 5"):
            importer.import_dataset(importer.DirTree(self.root), five, enforce_counts=False)
        root = write_fixture(self.tmp / "nine", classes=[f"{n} C{n}" for n in range(1, 10)])
        write_part(root, "train", TRAIN_SUBJECTS, 4, label_for=lambda n, k: 1 + (n * 4 + k) % 9)
        write_part(root, "test", TEST_SUBJECTS, 2, label_for=lambda n, k: 1 + (n * 2 + k) % 9)
        with self.assertRaisesRegex(importer.Refused, "at most 8 classes, the data has 9"):
            importer.import_dataset(importer.DirTree(root), self.source, enforce_counts=False)

    def test_a_window_outside_32_to_256_samples_is_refused(self):
        for length in (31, 257):
            root = self.tmp / f"len{length}"
            root.mkdir()
            (root / "activity_labels.txt").write_text("\n".join(CLASSES) + "\n", encoding="ascii")
            write_part(root, "train", ["1"], 1, length=length)
            write_part(root, "test", ["2"], 1, length=length)
            with self.assertRaisesRegex(importer.Refused, f"has {length} samples; C4 allows 32 to 256"):
                importer.import_dataset(importer.DirTree(root), self.source, enforce_counts=False)

    def test_the_limits_are_the_ones_criteria_md_states(self):
        rows = {}
        for line in (TASK_DIR / "CRITERIA.md").read_text(encoding="utf-8").splitlines():
            if line.startswith("| C"):
                rows[line.split("|")[1].strip()] = line
        self.assertIn(f"**{importer.MAX_CHANNELS} channels**", rows["C4"])
        self.assertIn(f"**{importer.MAX_CLASSES} classes**", rows["C4"])
        self.assertIn(f"**{importer.MIN_SAMPLES} and {importer.MAX_SAMPLES} samples**", rows["C4"])
        for split in ("train", "validation", "test"):
            self.assertIn(f"**{importer.MIN_SEQUENCES[split]:,}**", rows["C5"])
        self.assertIn(f"**{importer.MIN_GROUPS}** groups", rows["C5"])

    def test_files_that_disagree_are_refused(self):
        path = self.root / "train" / "Inertial Signals" / "body_acc_x_train.txt"
        path.write_text("\n".join(path.read_text(encoding="ascii").splitlines()[:-1]) + "\n", encoding="ascii")
        with self.assertRaisesRegex(importer.Refused, "disagree"):
            importer.import_dataset(importer.DirTree(self.root), self.source, enforce_counts=False)

    def test_a_value_that_is_not_a_finite_number_is_refused(self):
        path = self.root / "train" / "Inertial Signals" / "total_acc_x_train.txt"
        lines = path.read_text(encoding="ascii").splitlines()
        lines[0] = lines[0].split()
        lines[0][0] = "nan"
        path.write_text("\n".join(" ".join(line) if isinstance(line, list) else line for line in lines) + "\n",
                        encoding="ascii")
        with self.assertRaisesRegex(importer.Refused, "not finite"):
            importer.import_dataset(importer.DirTree(self.root), self.source, enforce_counts=False)
        lines[0][0] = "x"
        path.write_text("\n".join(" ".join(line) for line in lines) + "\n", encoding="ascii")
        with self.assertRaisesRegex(importer.Refused, "not a number"):
            importer.import_dataset(importer.DirTree(self.root), self.source, enforce_counts=False)

    def test_a_label_without_a_name_is_refused(self):
        root = write_fixture(self.tmp / "unnamed")
        (root / "activity_labels.txt").write_text("1 WALKING\n", encoding="ascii")
        write_part(root, "train", ["1"], 1, label_for=lambda n, k: 2)
        write_part(root, "test", ["2"], 1, label_for=lambda n, k: 2)
        with self.assertRaisesRegex(importer.Refused, r"has no name in activity_labels.txt: \[2\]"):
            importer.import_dataset(importer.DirTree(root), self.source, enforce_counts=False)

    def test_fewer_than_two_levels_are_refused(self):
        with self.assertRaises(importer.Refused):
            importer.import_dataset(importer.DirTree(self.root), self.source, levels=1, enforce_counts=False)


class Archive(Scratch):
    def setUp(self):
        super().setUp()
        self.archive = self.tmp / "outer.zip"
        self.digest = nested_archive(self.root, self.archive)
        self.out = self.tmp / "out"

    def test_a_hash_other_than_the_committed_one_is_refused_before_anything_is_read(self):
        with self.assertRaisesRegex(importer.Refused, "not to the committed"):
            importer.import_archive(self.archive, self.source, self.out, enforce_counts=False)
        self.assertFalse(self.out.exists())

    def test_a_matching_hash_writes_three_splits_and_a_manifest(self):
        manifest = importer.import_archive(self.archive, source_with(archive_sha256=self.digest),
                                           self.out, enforce_counts=False)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()),
                         ["manifest.json", "test.txt", "train.txt", "validation.txt"])
        self.assertEqual(json.loads((self.out / "manifest.json").read_text(encoding="utf-8")), manifest)
        for split in importer.SPLITS:
            self.assertEqual(importer.sha256_file(self.out / f"{split}.txt"), manifest["splits"][split]["sha256"])

    def test_a_cached_archive_with_the_committed_hash_is_used_again(self):
        cache = self.tmp / "cache"
        cache.mkdir()
        (cache / self.source["archive_file"]).write_bytes(self.archive.read_bytes())
        self.assertEqual(importer.fetch(source_with(archive_sha256=self.digest), cache),
                         cache / self.source["archive_file"])

    def test_an_archive_without_the_inner_zip_is_refused(self):
        bare = self.tmp / "bare.zip"
        with zipfile.ZipFile(bare, "w") as zf:
            zf.writestr("readme.txt", "nothing here")
        with self.assertRaisesRegex(importer.Refused, "no member"):
            importer.import_archive(bare, source_with(archive_sha256=importer.sha256_file(bare)),
                                    self.out, enforce_counts=False)


class SplitFiles(Scratch):
    def setUp(self):
        super().setUp()
        self.result = importer.import_dataset(importer.DirTree(self.root), self.source, seed=5, enforce_counts=False)
        self.out = self.tmp / "out"
        self.manifest = importer.write_import(self.result, self.out)

    def test_the_files_read_back_to_what_was_written(self):
        total = 0
        for split in importer.SPLITS:
            header, sequences = importer.read_split(self.out / f"{split}.txt")
            info = self.manifest["splits"][split]
            self.assertEqual((header["format"], header["task"], header["split"]),
                             (importer.FORMAT, "uci-har", split))
            self.assertEqual((header["seed"], header["levels"]), (5, 16))
            self.assertEqual(header["channels"], self.manifest["channels"])
            self.assertEqual(header["classes"], self.manifest["classes"])
            self.assertEqual(len(sequences), info["sequences"])
            self.assertEqual(sorted({group for _, group, _, _ in sequences}, key=importer.group_key), info["groups"])
            self.assertEqual([sum(1 for _, _, c, _ in sequences if c == k) for k in range(N_CLASSES)],
                             info["sequences_per_class"])
            for _, _, _, samples in sequences:
                self.assertEqual(len(samples), LENGTH * 3)
            total += len(sequences)
        self.assertEqual(total, KEPT_IN_TRAIN_PART + KEPT_IN_TEST_PART)

    def test_a_tampered_line_is_rejected(self):
        good = self.result["splits"]["test"].splitlines()
        seq_id, group, label, n, *samples = good[-1].split()
        cases = {
            "count": good[:-1] + [" ".join([seq_id, group, label, n, *samples[:-1]])],
            "range": good[:-1] + [" ".join([seq_id, group, label, n, "16", *samples[1:]])],
            "short": good[:-1] + [" ".join([seq_id, group, label])],
            "text": good[:-1] + [" ".join([seq_id, group, label, n, "x", *samples[1:]])],
            "header": good[1:],
        }
        for name, lines in cases.items():
            path = self.tmp / f"{name}.txt"
            path.write_text("\n".join(lines) + "\n", encoding="ascii")
            with self.assertRaises(ValueError, msg=name):
                importer.read_split(path)

    def test_the_manifest_holds_both_licence_statements_and_no_local_paths(self):
        licence = self.manifest["source"]["licence"]
        self.assertEqual(licence["repository_page"]["name"], "CC BY 4.0")
        self.assertIn("commercial use is prohibited", licence["archive_readme"]["text"])
        self.assertNotIn(str(self.tmp), json.dumps(self.manifest))


class Command(Scratch):
    def test_the_command_refuses_a_dataset_below_the_minima_and_writes_nothing(self):
        out = self.tmp / "out"
        with redirect_stderr(io.StringIO()):
            code = importer.main(["--source-dir", str(self.root), "--out", str(out)])
        self.assertEqual(code, 1)
        self.assertFalse(out.exists())

    def test_the_committed_source_names_what_the_importer_needs(self):
        source = importer.load_source()
        self.assertEqual(len(source["archive_sha256"]), 64)
        int(source["archive_sha256"], 16)
        self.assertTrue(source["download_url"].startswith("https://"))
        self.assertLessEqual(len(source["channel_groups_in_description_order"][0]), importer.MAX_CHANNELS)
        self.assertEqual(sorted(source["parts"]), ["test", "train"])
        self.assertEqual([source["parts"][part]["held_out"] for part in ("train", "test")], [False, True])
        self.assertEqual(source["channel_groups_in_description_order"][0], ["total_acc_x", "total_acc_y", "total_acc_z"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
