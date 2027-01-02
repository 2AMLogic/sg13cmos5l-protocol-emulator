"""Assemble a static contest site from the tagged design, its pinned presentation and the checked layout."""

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
#: The contest domain shows the tagged design through the pages and builder of
#: one reviewed later commit. Main's builder follows main's firmware and
#: evidence and does not build against the tag (#1167), so neither revision is
#: taken from the checkout the stager runs in.
PIN = json.loads((HERE / "contest.json").read_text(encoding="utf-8"))
#: The presentation contributes these paths; everything else is the tagged design.
PRESENTATION = ("site/home", "site/recognition.html")
#: The die images show the tagged layout, whichever commit renders them.
DIE_ART = ("site/home/die-art",)
REQUIRED = ("index.html", "protocols.html", "demo/index.html", "demo/js/sim.js",
            "demo/wasm/chip.wasm", "demo/identify.html", "demo/captures.html", "demo/recognition.html", "recorder.html")


def commit(ref: str) -> str:
    """The full SHA of a commit, so that every link and record names it exactly."""
    return subprocess.check_output(["git", "rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=ROOT, text=True).strip()


def pinned() -> tuple[str, str]:
    """The tagged design and its reviewed presentation, as contest.json records them."""
    source, presentation = PIN["source"], PIN["presentation"]
    if commit(PIN["source_tag"]) != source:
        raise ValueError(f"tag {PIN['source_tag']} no longer points at the pinned design {source}")
    return source, presentation


def export(ref: str, folder: Path, *paths: str) -> None:
    """Write a commit's files with `git archive`: the committed tree and nothing else."""
    folder.mkdir(parents=True, exist_ok=True)
    pack = subprocess.Popen(["git", "archive", "--format=tar", ref, *paths], cwd=ROOT, stdout=subprocess.PIPE)
    try:
        subprocess.run(["tar", "-x", "-C", str(folder)], stdin=pack.stdout, check=True)
    finally:
        pack.stdout.close()
        pack.wait()
    if pack.returncode:
        raise ValueError(f"cannot export {ref[:9]}")


def source_tree(source: str, presentation: str, folder: Path) -> Path:
    """The tagged design with the presentation's pages and builder in place of its own."""
    export(source, folder)
    for path in PRESENTATION:
        target = folder / path
        shutil.rmtree(target) if target.is_dir() else target.unlink(missing_ok=True)
    export(presentation, folder, *PRESENTATION)
    return folder


def layout_files(folder, tree):
    """The viewer and the download must describe the same route as the timing report."""
    record = tree / PIN["layout_record"]
    expected = json.loads((record / "gds-run-commit-id.json").read_text())
    proof = json.loads((tree / "manifests/evidence/layout-gds.json").read_text())
    run = json.loads((folder / "commit_id.json").read_text())
    if (run != expected or run["repo"] != REPO or run["workflow_url"] != f"{REPO}/actions/runs/{PIN['layout_run']}"
            or proof["status"] != "pass"):
        raise ValueError("Expected the pinned layout and timing run")
    files = [folder / f"tt_um_2amlogic_protocol_emulator.{ext}" for ext in ("gds", "oas")]
    gds_digest = "sha256:" + hashlib.sha256(files[0].read_bytes()).hexdigest()
    if gds_digest != proof["provenance"]["input"]["content_hash"]:
        raise ValueError("The GDS digest does not match the pinned layout evidence")
    # Same tt_submission archive, checked against its release manifest.
    oasis_digest = "740f63be1b33f5eb8da0b6b7cb3394c73a70cd762f59f178ec1f6b3229900f09"
    if hashlib.sha256(files[1].read_bytes()).hexdigest() != oasis_digest:
        raise ValueError("The OASIS viewer model does not match the pinned build")
    return files


def pin_links(html, ref, tracked):
    for kind in ("blob", "tree"):
        html = html.replace(f"{REPO}/{kind}/main/", f"{REPO}/{kind}/{ref}/")
    html = html.replace(f'href="{REPO}"', f'href="{REPO}/tree/{ref}"')
    html = html.replace(f'{REPO}#protocols', f'{REPO}/tree/{ref}#protocols')
    for name in re.findall(re.escape(f"{REPO}/blob/{ref}/") + r'([^"#?]+)', html):
        if unquote(name) not in tracked:
            raise ValueError(f"Missing source file at {ref}: {name}")
    return html.replace(quote(PAGES + "tinytapeout.oas", safe=""), quote(HOST + "tinytapeout.oas", safe=""))


def demo_files(tree, tracked):
    """The demo must be staged with the run it plays by default, and its still picture when it has one."""
    log = re.search(r'^const DEFAULT_LOG = "([^"]+)";', (tree / "site/js/main.js").read_text(encoding="utf-8"), re.M)
    if not log:
        raise ValueError("the demo no longer names the run it plays by default")
    return [f"demo/{name}" for name in (log[1], "img/scene.png") if f"site/{name}" in tracked]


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


def stage(layout, source, presentation, out, *, recording=None):
    """Build the presentation over the source and stage the public files into out.

    A None layout is a dry run: every check but the viewer model and the download.
    """
    source, presentation = commit(source), commit(presentation)
    tracked = set(subprocess.check_output(
        ["git", "ls-tree", "-r", "--name-only", source], cwd=ROOT, text=True).splitlines())
    if subprocess.run(["git", "diff", "--quiet", source, presentation, "--", *DIE_ART], cwd=ROOT).returncode:
        raise ValueError(f"The presentation {presentation[:9]} changes the die images of {source[:9]}")
    assets = out / "assets"
    # Start empty and never copy a developer's preview, local audio or timing files.
    assets.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        tree = source_tree(source, presentation, Path(tmp) / "source")
        # The builder, the firmware, the simulator and the evidence are all read from the exported tree.
        with tempfile.TemporaryDirectory() as built:
            subprocess.run([sys.executable, "-B", "site/home/build.py", "--out", built], cwd=tree, check=True)
            for src in Path(built).rglob("*"):
                rel = src.relative_to(built)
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
                    dest.write_text(pin_links(src.read_text(encoding="utf-8"), source, tracked), encoding="utf-8")
                else:
                    shutil.copyfile(src, dest)
        add_performance(assets, recording)
        if layout is not None:
            for src in layout_files(layout, tree):
                shutil.copyfile(src, assets / ("tinytapeout" + src.suffix))
        # The stager's own deployment rules travel with the stager, not with the presentation.
        for name in ("_headers", "_redirects"):
            shutil.copyfile(HERE / name, assets / name)
        for name in (*REQUIRED, *demo_files(tree, tracked)):
            if not (assets / name).is_file():
                raise ValueError(f"Missing staged file: {name}")
        for line in (assets / "demo/wasm/SHA256SUMS").read_text().splitlines():
            digest, name = line.split()
            if hashlib.sha256((assets / "demo/wasm" / name).read_bytes()).hexdigest() != digest:
                raise ValueError(f"Unexpected WebAssembly asset: {name}")
        shutil.copyfile(HERE / "wrangler.toml", out / "wrangler.toml")
    print(f"Staged {HOST} from {source[:9]} with the presentation at {presentation[:9]} in {out}"
          + ("" if layout is not None else " (dry run, no layout)"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="fresh staging directory")
    mode.add_argument("--check", action="store_true", help="build and stage into a temporary directory, without the layout")
    parser.add_argument("--layout", type=Path, help="tt_submission directory from the pinned signoff run")
    parser.add_argument("--source", help="review another commit as the design (default: the pinned tag)")
    parser.add_argument("--presentation", help="review another commit's pages and builder (default: the pinned presentation)")
    parser.add_argument("--recording", type=Path, help="Approved WAV for the hosted study, checked against percussion.json")
    args = parser.parse_args()
    source, presentation = pinned()
    source, presentation = commit(args.source or source), commit(args.presentation or presentation)
    if args.check:
        with tempfile.TemporaryDirectory() as out:
            stage(None, source, presentation, Path(out), recording=args.recording)
    else:
        if args.layout is None:
            parser.error("--layout is required unless --check")
        stage(args.layout, source, presentation, args.out, recording=args.recording)
