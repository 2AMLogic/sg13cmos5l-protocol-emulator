"""Compare the assembler before and after #1104 on the merged firmware corpus.

Run from the repository root. With a predecessor record as argument, check
that the assembler is the only freshness-checked input whose digest changed.
"""
from dataclasses import asdict
from functools import cache
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from types import ModuleType

BASE = "d104658cf48196d97395e827de8bb5a6a06a33b6"
ASM = Path("firmware/tools/asm.py")
SEEDS = Path("verification/records/random-regression/artifacts/20261228-122100-02a0f10/seed-20261009.tar.gz")


def git(*args):
    return subprocess.check_output(["git", *args])


@cache
def digest(path):
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def load_assembler(name, data):
    module = ModuleType(name)
    module.__file__ = str(ASM)
    sys.modules[name] = module
    exec(compile(data, str(ASM), "exec"), module.__dict__)
    return module


def outcome(module, text):
    try:
        program = module.assemble_text(text)
    except module.AsmError as err:
        return {"error": [err.line_no, err.message]}
    return {"program": asdict(program), "hex": module.render_hex(program)}


def corpus():
    git("diff", "--exit-code", BASE, "--", "*.asm", SEEDS)
    before = load_assembler("assembler_before", git("show", f"{BASE}:{ASM}"))
    after = load_assembler("assembler_after", ASM.read_bytes())
    images = {}

    def compare(name, data):
        key = sha256(data).digest()
        if key not in images:
            text = data.decode()
            previous, current = outcome(before, text), outcome(after, text)
            if previous != current:
                raise ValueError(f"assembly differs: {name}")
            images[key] = current.get("hex")
        return images[key]

    names = git("ls-files", "-z", "--", "*.asm").split(b"\0")[:-1]
    for name in names:
        path = Path(os.fsdecode(name))
        compare(path, path.read_bytes())

    archived = 0
    with tarfile.open(SEEDS) as archive:
        for member in archive.getmembers():
            if member.isfile() and member.name.endswith(".asm"):
                image = compare(member.name, archive.extractfile(member).read())
                expected = archive.extractfile(member.name[:-4] + ".hex").read()
                if image is None or image.encode() != expected:
                    raise ValueError(f"archived hex differs: {member.name}")
                archived += 1
    if not names or not archived:
        raise ValueError("empty assembly corpus")
    return {"base": BASE, "assembler_hash": digest(ASM),
            "tracked_assembly_files": len(names), "archived_images_matched": archived,
            "distinct_sources": len(images),
            "distinct_assembled": sum(image is not None for image in images.values()),
            "distinct_rejected_identically": sum(image is None for image in images.values())}


def check_record(path):
    sys.path.insert(0, str(Path("verification").resolve()))
    import check_records

    record = check_records._extract_meta_block(path.read_text(), path)
    base_hash = "sha256:" + sha256(git("show", f"{BASE}:{ASM}")).hexdigest()
    matches = 0
    changed = []
    for item in record["provenance"]["inputs"]:
        name = item["path"]
        if name in check_records.FRESHNESS_EXEMPT_INPUT_PATHS:
            continue
        if digest(Path(name)) == item["content_hash"]:
            matches += 1
        elif Path(name) == ASM and item["content_hash"] == base_hash:
            changed.append(name)
        else:
            raise ValueError(f"{path}: unexpected changed input {name}")
    if changed != [str(ASM)]:
        raise ValueError(f"{path}: expected one changed assembler pin")
    return {"record": str(path), "record_hash": digest(path),
            "unchanged_checked_inputs": matches, "changed_input": str(ASM),
            "before": base_hash, "after": digest(ASM)}


if __name__ == "__main__":
    if len(sys.argv) > 1:
        for arg in sys.argv[1:]:
            print(json.dumps(check_record(Path(arg)), sort_keys=True))
    else:
        print(json.dumps(corpus(), indent=2))
