#!/usr/bin/env python3
"""The committed files the page fetches are the committed firmware (issue #899).

  site/wasm/images/   must be what `make_stimulus.images()` writes from the
                      committed firmware images: board B's flash
                      (`mkflash` on `firmware/flash_layout_watch.json`) and
                      byte-for-byte copies of board A's sender images.
  site/wasm/SHA256SUMS  must match `chip.js`, `chip.wasm` and every file under
                      `images/` (the WebAssembly build is pinned by digest; a
                      rebuilt one is re-pinned by `sha256sum` in that directory).

    python3 site/wasm/check_images.py

Standard library only, besides `make_stimulus` (which imports the committed
`mkflash` and `firmware_artifacts`). Exit code 0: everything matches.
"""

from __future__ import annotations

import hashlib
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import make_stimulus  # noqa: E402

PINNED = ["chip.js", "chip.wasm"]


def main() -> int:
    problems = []
    with tempfile.TemporaryDirectory(prefix="wasm-images-") as tmp:
        want = {p.name: p for p in make_stimulus.images(Path(tmp))}
        have_dir = HERE / "images"
        have = {p.name: p for p in have_dir.glob("*")} if have_dir.is_dir() else {}
        for name in sorted(set(want) | set(have)):
            if name not in have:
                problems.append(f"images/{name} is missing")
            elif name not in want:
                problems.append(f"images/{name} is not one of the page's files")
            elif have[name].read_bytes() != want[name].read_bytes():
                problems.append(f"images/{name} differs from the committed firmware (rerun "
                                "`python3 site/wasm/make_stimulus.py --images site/wasm/images\")")
    sums = HERE / "SHA256SUMS"
    if not sums.is_file():
        problems.append("SHA256SUMS is missing")
    else:
        pinned = {}
        for line in sums.read_text(encoding="utf-8").splitlines():
            digest, _, name = line.partition("  ")
            pinned[name.strip()] = digest.strip()
        expected = PINNED + sorted(f"images/{p.name}" for p in (HERE / "images").glob("*"))
        for name in expected:
            path = HERE / name
            if not path.is_file():
                problems.append(f"{name} is missing")
            elif name not in pinned:
                problems.append(f"SHA256SUMS has no line for {name}")
            else:
                actual = hashlib.sha256(path.read_bytes()).hexdigest()
                if actual != pinned[name]:
                    problems.append(f"{name} is {actual}, SHA256SUMS says {pinned[name]}")
        for name in sorted(set(pinned) - set(expected)):
            problems.append(f"SHA256SUMS names {name}, which is not pinned here")
    for problem in problems:
        print("FAIL: " + problem)
    if problems:
        return 1
    print("PASS: the page's images are the committed firmware, and SHA256SUMS matches")
    return 0


if __name__ == "__main__":
    sys.exit(main())
