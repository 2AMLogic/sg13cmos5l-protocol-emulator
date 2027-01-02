"""Assemble a static contest site with the checked layout and public source links."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote, unquote

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
REPO = "https://github.com/2AMLogic/sg13cmos5l-protocol-emulator"
HOST = "https://2ampe4.2amlogic.com/"
PLAYER = HOST + "black-page.html#player"
PAGES = "https://2amlogic.github.io/sg13cmos5l-protocol-emulator/"


def layout_files(folder):
    """The viewer and the download must describe the same route as the timing report."""
    record = ROOT / "verification/records/librelane-corner-timing/artifacts/20261230-182110-be9d350"
    expected = json.loads((record / "gds-run-commit-id.json").read_text())
    proof = json.loads((ROOT / "manifests/evidence/layout-gds.json").read_text())
    run = json.loads((folder / "commit_id.json").read_text())
    if (run != expected or run["repo"] != REPO or run["workflow_url"] != f"{REPO}/actions/runs/52719069817"
            or proof["status"] != "pass"):
        raise ValueError("Expected the S.6 layout and timing run")
    files = [folder / f"tt_um_2amlogic_protocol_emulator.{ext}" for ext in ("gds", "oas")]
    gds_digest = "sha256:" + hashlib.sha256(files[0].read_bytes()).hexdigest()
    if gds_digest != proof["provenance"]["input"]["content_hash"]:
        raise ValueError("The GDS digest does not match the S.6 layout evidence")
    # Same tt_submission archive, checked against its release manifest.
    oasis_digest = "740f63be1b33f5eb8da0b6b7cb3394c73a70cd762f59f178ec1f6b3229900f09"
    if hashlib.sha256(files[1].read_bytes()).hexdigest() != oasis_digest:
        raise ValueError("The OASIS viewer model does not match the S.6 build")
    return files


def pin_links(html, ref, tracked):
    # The reviewed candidate may contain files which are not yet on main.
    for kind in ("blob", "tree"):
        html = html.replace(f"{REPO}/{kind}/main/", f"{REPO}/{kind}/{ref}/")
    html = html.replace(f'href="{REPO}"', f'href="{REPO}/tree/{ref}"')
    html = html.replace(f'{REPO}#protocols', f'{REPO}/tree/{ref}#protocols')
    for name in re.findall(re.escape(f"{REPO}/blob/{ref}/") + r'([^"#?]+)', html):
        if unquote(name) not in tracked:
            raise ValueError(f"Missing source file at {ref}: {name}")
    return html.replace(quote(PAGES + "tinytapeout.oas", safe=""), quote(HOST + "tinytapeout.oas", safe=""))


def add_performance(assets, recording):
    """Point the hosted site's links at its own player only when it has a take."""
    study = assets / "black-page.html"
    page = study.read_text(encoding="utf-8")
    index = assets / "index.html"
    home = index.read_text(encoding="utf-8")
    remote = f'<a class="listen" id="listen-hosted" href="{PLAYER}">▶ Listen to the recording</a>'
    button = f'<a class="listen" href="{PLAYER}">▶ Listen to the recording</a>'
    if (page.count(remote) != 1 or page.count(button) != 1 or page.count(PLAYER) != 2
            or home.count(button + "<br>") != 1 or home.count(PLAYER) != 1):
        raise ValueError("Missing links to the hosted player")
    page = page.replace(remote, "")
    if recording is None:
        # Absolute links on the canonical host would lead back to its hidden player.
        study.write_text(page.replace(button, ""), encoding="utf-8")
        index.write_text(home.replace(button + "<br>", ""), encoding="utf-8")
        return

    public = json.loads((assets / "percussion.json").read_text())
    # Hash and transcode the same bytes. A filename alone cannot identify the take.
    wav = recording.read_bytes()
    if hashlib.sha256(wav).hexdigest() != public["wav_sha256"]:
        raise ValueError("The supplied WAV does not match the FPGA recording")
    if (page.count('data-recording=""') != 1 or 'id="local-data"></script>' not in page
            or public["wav_sha256"] not in page or 'bar,rise_clock' in page):
        raise ValueError("Expected a public study with an empty player")
    # Use a seekable output so the encoder writes the duration and gapless metadata.
    with tempfile.TemporaryDirectory() as tmp:
        track = Path(tmp) / "take.mp3"
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", "pipe:0", "-map", "0:a:0",
                        "-map_metadata", "-1", "-c:a", "libmp3lame", "-b:a", "192k", str(track)],
                       input=wav, check=True)
        content = track.read_bytes()
    filename = "performance-" + hashlib.sha256(content).hexdigest()[:16] + ".mp3"
    (assets / filename).write_bytes(content)
    marker = "<!-- hosted recording -->"
    if page.count(marker) != 1 or page.count("default-src 'none';") != 1:
        raise ValueError("Missing recording slot or content policy")
    player = (HERE / "recording.js").read_text(encoding="utf-8")
    page = page.replace("default-src 'none';", "default-src 'none'; connect-src 'self';")
    page = page.replace('data-recording=""', f'data-recording="{filename}"')
    page = page.replace(PLAYER, "#player")
    study.write_text(page.replace(marker, f"<script>{player}</script>"), encoding="utf-8")
    index.write_text(home.replace(PLAYER, "black-page.html#player"), encoding="utf-8")


def stage(layout, ref, out, *, recording=None):
    if not re.fullmatch("[0-9a-f]{40}", ref):
        raise ValueError("Use the full public source commit")
    tracked = set(subprocess.check_output(
        ["git", "ls-tree", "-r", "--name-only", ref], cwd=ROOT, text=True).splitlines())
    subprocess.run(["git", "diff", "--exit-code", "--quiet", ref, "--", "site/wasm",
                    "site/js", "site/sample", "site/recorded", "site/img", "firmware", "rtl", "src", "verification/records",
                    "manifests/evidence/layout-gds.json", "docs/product", "site/home/die-art"], cwd=ROOT, check=True)
    layouts = layout_files(layout)
    assets = out / "assets"
    # Start empty and never copy a developer's preview, local audio or timing files.
    assets.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([sys.executable, "-B", "site/home/build.py", "--out", tmp], cwd=ROOT, check=True)
        for src in Path(tmp).rglob("*"):
            rel = src.relative_to(tmp)
            if src.is_symlink():
                raise ValueError(f"Unexpected symlink in the web build: {rel}")
            if not src.is_file():
                continue
            if rel.parts[0] == "demo" and str(Path("site", *rel.parts[1:])) not in tracked:
                continue
            if src.name not in {"LICENSE", "SHA256SUMS"} and src.suffix not in {
                ".html", ".css", ".js", ".json", ".jsonl", ".txt", ".svg", ".png", ".jpg", ".webp",
                ".pdf", ".wasm", ".hex",
            }:
                continue
            dest = assets / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            if src.suffix == ".html":
                dest.write_text(pin_links(src.read_text(encoding="utf-8"), ref, tracked), encoding="utf-8")
            else:
                shutil.copyfile(src, dest)
    add_performance(assets, recording)
    for src in layouts:
        shutil.copyfile(src, assets / ("tinytapeout" + src.suffix))
    for name in ("_headers", "_redirects"):
        shutil.copyfile(HERE / name, assets / name)
    for name in ("index.html", "protocols.html", "demo/index.html", "demo/js/sim.js",
                 "demo/recorded/follow-sim.jsonl", "demo/img/scene.png",
                 "demo/wasm/chip.wasm", "demo/identify.html", "demo/captures.html", "demo/recognition.html", "recorder.html"):
        if not (assets / name).is_file():
            raise ValueError(f"Missing staged file: {name}")
    for line in (assets / "demo/wasm/SHA256SUMS").read_text().splitlines():
        digest, name = line.split()
        if hashlib.sha256((assets / "demo/wasm" / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Unexpected WebAssembly asset: {name}")
    shutil.copyfile(HERE / "wrangler.toml", out / "wrangler.toml")
    print(f"Staged {HOST} from {ref[:9]} in {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layout", type=Path, required=True, help="tt_submission directory from the signoff run")
    parser.add_argument("--source", required=True, help="public commit for source and evidence links")
    parser.add_argument("--out", type=Path, required=True, help="fresh staging directory")
    parser.add_argument("--recording", type=Path, help="Approved WAV for the hosted study, checked against percussion.json")
    args = parser.parse_args()
    stage(args.layout, args.source, args.out, recording=args.recording)
