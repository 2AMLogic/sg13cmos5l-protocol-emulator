"""Check recorded Track 1 firmware bindings against the committed image files."""

import hashlib
from pathlib import Path


def track1_coverage_errors(track: dict, build_dir: Path, pending: set[str],
                           elsewhere: frozenset[str] = frozenset()) -> list[str]:
    on_disk = {p.stem: hashlib.sha256(p.read_bytes()).hexdigest() for p in build_dir.glob("*.hex")}
    errors = []
    covered: set[str] = set()

    def record(stem: str, digest: str | None, field: str) -> None:
        if stem in covered:
            errors.append(f"silicon_assurance_summary.json double-counts image {stem}")
        covered.add(stem)
        if stem not in on_disk:
            errors.append(f"silicon_assurance_summary.json lists missing firmware/build/{stem}.hex")
        elif digest != on_disk[stem]:
            errors.append(f"silicon_assurance_summary.json {stem} {field}={digest!r} "
                          f"does not match firmware/build/{stem}.hex")

    for entry in track.get("firmware_images") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("image"), str):
            errors.append("silicon_assurance_summary.json contains an unnamed firmware_images entry")
            continue
        record(entry["image"], entry.get("hex_sha256"), "hex_sha256")
    singles = len(covered)
    if not singles:
        errors.append("silicon_assurance_summary.json has no usable firmware_images entries")
    if singles != track["firmware_image_count"]:
        errors.append(f"silicon_assurance_summary.json firmware_image_count={track['firmware_image_count']} "
                      f"!= {singles} distinct firmware_images entries")

    for demo in (track.get("multi_engine_sdf") or {}).get("demos", []):
        banks = demo["loaded_banks"]
        for bank in banks.values() if isinstance(banks, dict) else banks:
            digest = bank.get("sha256", bank.get("hex_sha256"))
            image = bank.get("image")
            hex_file = bank.get("hex_file")
            if hex_file is not None:
                file_stem = Path(hex_file).stem
                if image is not None and image != file_stem:
                    errors.append(f"loaded bank image {image} disagrees with {hex_file}")
                image = file_stem
            if image is None:
                # Legacy banks name only a digest. Auxiliary programs live outside
                # the top-level inventory. An ambiguous digest proves no file identity.
                matches = [stem for stem, sha in on_disk.items() if sha == digest]
                if len(matches) != 1:
                    continue
                image = matches[0]
            record(image, digest, "sha256")

    for stem in sorted(pending - on_disk.keys()):
        errors.append(f"PENDING_COVERAGE_IMAGES lists missing firmware/build/{stem}.hex")
    for stem in sorted(pending & covered):
        errors.append(f"PENDING_COVERAGE_IMAGES still lists covered image {stem}")
    for stem in sorted(elsewhere - on_disk.keys()):
        errors.append(f"IMAGES_CHECKED_ELSEWHERE lists missing firmware/build/{stem}.hex")
    for stem in sorted(elsewhere & (covered | pending)):
        errors.append(f"IMAGES_CHECKED_ELSEWHERE still lists covered or pending image {stem}")
    unaccounted = sorted(on_disk.keys() - covered - pending - elsewhere)
    if unaccounted:
        errors.append(f"silicon_assurance_summary.json covers {singles} images in the single-engine leg; "
                      f"unaccounted firmware/build images: {', '.join(unaccounted)}")
    return errors
