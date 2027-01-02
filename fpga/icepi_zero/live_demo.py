#!/usr/bin/env python3
"""Follow the two Icepi boards in the demo scene. Open the printed URL to begin.

    python3 live_sim.py pair.json
    python3 live_demo.py --sim pair.json --out rehearsal.jsonl
    python3 live_demo.py --port-a /dev/ttyUSB0 --port-b /dev/ttyUSB1 --out bench.jsonl
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import follow_demo as demo
import live_capture
import live_sim
import run_log


class Feed:
    """A slow viewer cannot stall either UART. A new viewer receives the log so far."""
    def __init__(self, out):
        self.out = out
        self.ready = threading.Event()
        self.changed = threading.Condition()
        self.batches = []
        self.counts = None
        self.done = False

    def publish(self, events, counts=None):
        with self.changed:
            if events:
                batch = run_log.format_jsonl(events)
                self.out.write(batch)
                self.out.flush()
                self.batches.append(batch)
            self.counts = counts
            self.changed.notify_all()

    def finish(self):
        with self.changed:
            self.done = True
            self.changed.notify_all()

    def stream(self, dest):
        self.ready.set()
        cursor, previous = 0, None
        while True:
            with self.changed:
                while not self.done and cursor == len(self.batches) and self.counts == previous:
                    self.changed.wait()
                batches, counts, done = self.batches[cursor:], self.counts, self.done
                cursor += len(batches)
            for batch in batches:
                dest.write(("".join("data: " + line + "\n" for line in batch.split("\n")[:-1]) + "\n").encode())
            if counts and counts != previous:
                dest.write(f"event: counts\ndata: {json.dumps(counts)}\n\n".encode())
            previous = counts
            if done:
                dest.write(b"event: end\ndata: complete\n\n")
                return


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(demo.ROOT / "site"), **kwargs)

    def do_GET(self):
        url = urlsplit(self.path)
        path = url.path
        if path not in ("/stream", "/run.jsonl"):
            return super().do_GET()
        host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != host or self.headers.get("Origin", "http://" + host) != "http://" + host:
            return self.send_error(403)
        # Browsers omit Origin on a plain cross-site GET, such as an image or a link.
        if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            return self.send_error(403)
        # The stream starts the run and loads both boards, so it needs the token from the printed URL.
        if path == "/stream":
            token = parse_qs(url.query).get("token", [""])[0]
            if not secrets.compare_digest(token.encode(), self.server.token.encode()):
                return self.send_error(403)
        self.send_response(200)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "text/event-stream" if path == "/stream" else "application/x-ndjson")
        self.end_headers()
        feed = self.server.feed
        try:
            if path == "/stream":
                feed.stream(self.wfile)
            else:
                with feed.changed:
                    data = "".join(feed.batches)
                self.wfile.write(data.encode())
        except (BrokenPipeError, ConnectionResetError):
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--sim", type=Path, help="UART transcript from live_sim.py")
    source.add_argument("--port-a")
    parser.add_argument("--port-b")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=901)
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--slot-s", type=float, help="seconds per slot, or pause between simulated slots")
    parser.add_argument("--http-port", type=int, default=8080)
    args = parser.parse_args()
    if bool(args.port_a) != bool(args.port_b):
        parser.error("use --port-a and --port-b together, or --sim on its own")
    simulated = args.sim is not None
    seconds = args.slot_s if args.slot_s is not None else (2 if simulated else 60)
    if not 0 < seconds <= 120 or args.count < 1:
        parser.error("use a positive count and 0 < slot-s <= 120")
    if simulated:
        recording = json.loads(args.sim.read_text())
        slots = recording["slots"]
        log = live_capture.make_log(True, recording["seed"], recording["git_commit"], recording["date_utc"])
    else:
        if any(demo.runner.split_endpoint(p)[0] for p in (args.port_a, args.port_b)):
            parser.error("use local USB ports on the same laptop")
        if os.path.samefile(args.port_a, args.port_b):
            parser.error("A and B must be different devices")
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=demo.ROOT, text=True).strip()
        # Only the kinds the simulated pair rehearses end to end.
        slots = demo.choose(args.seed, args.count, live_sim.KINDS)
        log = live_capture.make_log(False, args.seed, commit, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    with ThreadingHTTPServer(("127.0.0.1", args.http_port), Handler) as server, args.out.open("x", encoding="utf-8") as out:
        server.feed = feed = Feed(out)
        server.token = secrets.token_urlsafe(16)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Open {url}?live={server.token} to begin", flush=True)
        try:
            feed.ready.wait()
            ports = live_sim.ports(recording) if simulated else {"a": args.port_a, "b": args.port_b}
            ok = live_capture.run(ports, log, slots, seconds, feed.publish, simulated=simulated)
            feed.finish()
            if feed.counts and feed.counts["discarded_status"]:
                print(f"Discarded {feed.counts['discarded_status']} damaged status readings", flush=True)
            print(f"Run {'complete' if ok else 'interrupted'}. Replay at {url}?log=run.jsonl (Ctrl-C to exit)", flush=True)
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
