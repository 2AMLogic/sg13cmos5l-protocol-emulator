#!/usr/bin/env python3
"""Record every network request the demo page makes and refuse any that leaves the host.

Serves site/ from a local static server, opens the page in headless Chrome with
the browser's own net log turned on, then checks each page request against the
server. The page must load nothing from another host (issue #897).

Usage: python3 site/tests/check_network_local.py [--chrome PATH] [--hash t=200000]
Exit codes: 0 every page request was local, 1 one left the host or the run failed.
Standard library only; needs a Chrome or Chromium binary.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

SITE = Path(__file__).resolve().parents[1]


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return


def serve(directory: Path = SITE) -> tuple[int, http.server.ThreadingHTTPServer]:
    handler = functools.partial(QuietHandler, directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1], server


def requests_in(netlog: Path) -> list[tuple[str, str]]:
    """Return ("page" or "browser", url) for every request the net log started.

    The browser's own requests (update checks and similar) carry the initiator
    "not an origin"; the page's requests carry the page's origin or are the
    main frame.
    """
    data = json.loads(netlog.read_text(encoding="utf-8"))
    start_job = data["constants"]["logEventTypes"]["URL_REQUEST_START_JOB"]
    found = []
    for event in data["events"]:
        params = event.get("params", {})
        if event["type"] != start_job or event.get("phase") != 1 or "url" not in params:
            continue
        who = "page" if params.get("request_type") == "main frame" or str(params.get("initiator", "")).startswith("http") else "browser"
        found.append((who, params["url"]))
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--chrome", default=os.environ.get("CHROME", "chrome"))
    parser.add_argument("--hash", dest="page_hash", default="t=200000", help="page hash to open, for example t=760000")
    parser.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args()
    port, server = serve()
    origin = f"http://127.0.0.1:{port}/"
    with tempfile.TemporaryDirectory() as scratch:
        netlog = Path(scratch) / "netlog.json"
        command = [
            args.chrome, "--headless=new", "--no-sandbox", "--disable-dev-shm-usage",
            "--disable-background-networking", "--disable-component-update", "--disable-sync",
            "--no-first-run", "--no-default-browser-check", "--disable-default-apps",
            f"--user-data-dir={scratch}/profile", "--use-angle=swiftshader",
            "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--window-size=1440,900",
            "--virtual-time-budget=6000", f"--log-net-log={netlog}", "--net-log-capture-mode=Default",
            "--dump-dom", f"{origin}index.html#{args.page_hash}",
        ]
        try:
            run = subprocess.run(command, capture_output=True, text=True, timeout=args.timeout)
        except (OSError, subprocess.TimeoutExpired) as error:
            print(f"cannot run {args.chrome}: {error}", file=sys.stderr)
            return 1
        finally:
            server.shutdown()
        if "WebGL is not available" in run.stdout:
            print("the page fell back to text: WebGL did not start", file=sys.stderr)
            return 1
        requests = requests_in(netlog)
    page = [url for who, url in requests if who == "page"]
    foreign = [url for url in page if not url.startswith(origin)]
    for who, url in requests:
        label = ("LOCAL   " if url.startswith(origin) else "OTHER   ") if who == "page" else "BROWSER "
        print(label + url.split("?")[0])
    print(f"{len(page)} page requests, {len(foreign)} not from {origin}, "
          f"{len(requests) - len(page)} browser-internal")
    return 1 if foreign or not page else 0


if __name__ == "__main__":
    raise SystemExit(main())
