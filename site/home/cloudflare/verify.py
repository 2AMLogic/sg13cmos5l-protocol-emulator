"""Compare a staged contest site with the files delivered by Cloudflare."""

import argparse
import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

from stage import HOST, REPO


def verify(directory, base):
    assets = directory / "assets"
    paths = {file.relative_to(assets).as_posix(): file for file in assets.rglob("*")
             if file.is_file() and file.name not in {"_headers", "_redirects"}}
    paths[""] = paths["index.html"]
    paths["demo/"] = paths["demo/index.html"]

    def check(path):
        url = base.rstrip("/") + "/" + quote(path)
        media = paths[path].suffix == ".mp3"
        request = Request(url, headers={"User-Agent": f"2AMPE4-Deploy-Check/1.0 (+{REPO})"},
                          method="HEAD" if media else "GET")
        try:
            with urlopen(request, timeout=30) as response:
                # The audio name contains its content digest. Check delivery metadata
                # without downloading a second copy of the recording.
                if media:
                    digest = hashlib.sha256(paths[path].read_bytes()).hexdigest()[:16]
                    length = response.headers.get("Content-Length")  # Some edge responses omit this.
                    if (response.status != 200 or response.headers.get_content_type() != "audio/mpeg"
                            or path != f"performance-{digest}.mp3" or not response.headers.get("ETag")
                            or (length is not None and length != str(paths[path].stat().st_size))):
                        return f"{url} has unexpected recording metadata"
                    return None
                if response.status != 200 or response.read() != paths[path].read_bytes():
                    return f"{url} differs from the staged build"
                if paths[path].suffix == ".html" and "no-transform" not in response.headers.get("Cache-Control", ""):
                    return f"{url} is missing the rule that prevents HTML injection"
                if path == "demo/wasm/chip.wasm" and response.headers.get_content_type() != "application/wasm":
                    return f"{url} has the wrong WebAssembly media type"
                if path == "tinytapeout.oas" and response.headers.get("Access-Control-Allow-Origin") != "*":
                    return f"{url} does not allow the Tiny Tapeout viewer to load the model"
        except OSError as exc:
            return f"{url} failed with {exc}"
        return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        errors = [error for error in pool.map(check, paths) if error]
    if errors:
        raise SystemExit("\n".join(errors))
    media = sum(file.suffix == ".mp3" for file in paths.values())
    print(f"PASS {len(paths) - media} files and {media} recording metadata checks at {base}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="output directory passed to stage.py")
    parser.add_argument("--base", default=HOST, help="root URL of the deployed site or local Wrangler preview")
    args = parser.parse_args()
    verify(args.directory, args.base)
