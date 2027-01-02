#!/usr/bin/env python3
"""Exercise live USB rehearsal, disconnect and saved-log playback in Chromium.

Run live_sim.py once first. Pass its pair.json here. Requires Python Playwright.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import check_run_log  # noqa: E402


def exercise(browser, transcript, folder, disconnect):
    pair = json.loads(transcript.read_text())
    if disconnect == "b":
        # Stop B after the first slot. Later A packets are still available.
        batches = [row for row in pair["replies"] if row[3]]
        batches[1][3] = ""
    if disconnect == "a":
        # Lose A's second marker reply.
        markers = [row for row in pair["replies"] if row[1].startswith("a505")]
        markers[1][2] = ""
    path = folder / f"pair-{disconnect}.json"
    path.write_text(json.dumps(pair))
    out = path.with_suffix(".jsonl")
    cmd = [sys.executable, str(ROOT / "fpga/icepi_zero/live_demo.py"), "--sim", str(path),
           "--http-port", "0", "--slot-s", "1", "--out", str(out)]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as process:
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def local_only(route):
            url = urlsplit(route.request.url)
            if url.hostname != "127.0.0.1" or url.path.endswith("follow-sim.jsonl"):
                errors.append(route.request.url)
                route.abort()
            else:
                route.continue_()

        try:
            url = process.stdout.readline().split()[1]
            page.route("**/*", local_only)
            page.add_init_script("""window.received = "";
                window.EventSource = class extends EventSource {
                    constructor(url) {
                        super(url);
                        this.addEventListener('message', e => window.received += e.data + '\\n');
                        this.addEventListener('end', () => window.done = true);
                    }
                };""")
            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_function("!window.done && document.getElementById('bench-a').textContent === 'spi'")
            expect(page.locator("#bench-b")).to_have_text("spi")
            page.wait_for_function("window.done === true", timeout=15000)
            expect(page.locator("#source-badge")).to_contain_text("Simulation")
            expect(page.locator("#bench-note")).to_contain_text("logic analyser")
            expect(page.locator("#bench-delay")).to_contain_text("Simulated wire to screen")
            print(page.locator("#bench-delay").inner_text())
            text = out.read_text()
            assert text == page.evaluate("window.received")
            checked = check_run_log.check_log(text, publish=True, max_bytes=524288)
            assert checked.ok, checked.errors
            rows = [json.loads(line) for line in text.splitlines()]
            assert rows[0]["source_kind"] == "simulation" and rows[0]["trimmed"]
            if disconnect:
                expect(page.locator("#bench-error")).to_contain_text(f"Board {disconnect.upper()} disconnected")
                assert rows[-1]["type"] == "board_disconnect" and rows[-1]["board"] == disconnect
                assert len(checked.windows) == 1
            else:
                assert not any(row["type"] == "board_disconnect" for row in rows), rows[-1]
                assert [w.protocol for w in checked.windows] == pair["slots"]
                assert all(w.acceptance_ns and w.conversation_ns for w in checked.windows)
                assert all(w.rejection_ns for w in checked.windows[1:])
                for event in ("dropped_edge_span", "status_accepted", "status_rejected", "round_trip"):
                    assert any(row["type"] == event for row in rows), event
                assert {r["phase"] for r in rows if r["type"] == "engine_load"} == {"start", "end"}
                expect(page.locator("#bench-counts")).to_contain_text("round trips")
            title = page.locator("#switch-title").text_content()
            error = page.locator("#bench-error").text_content()
            page.goto(url.replace("?live", "?log=run.jsonl#t=" + str(rows[-1]["t_ns"])))
            expect(page.locator("#bench-title")).to_have_text("Bench replay")
            expect(page.locator("#switch-title")).to_have_text(title)
            expect(page.locator("#bench-error")).to_have_text(error)
            assert not errors, errors
        finally:
            page.close()
            process.terminate()


if __name__ == "__main__":
    with (tempfile.TemporaryDirectory() as tmp, sync_playwright() as p,
          p.chromium.launch(executable_path=os.environ.get("CHROME"),
                            args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]) as chromium):
        for stopped in (None, "a", "b"):
            exercise(chromium, Path(sys.argv[1]), Path(tmp), stopped)
    print("PASS live scene, offline assets, v1 log, replay and A/B disconnects")
