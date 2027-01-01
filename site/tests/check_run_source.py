#!/usr/bin/env python3
"""In Chromium, finish a CAN run before the initial recording is allowed to load.

Requires Python Playwright and its Chromium browser. Run with
`python3 site/tests/check_run_source.py`. Set CHROME to use a local executable.
"""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from check_network_local import SITE, serve


def check(browser, url: str) -> None:
    page = browser.new_page()
    held = []
    page.route("**/recorded/follow-sim.jsonl", lambda route: held.append(route))
    page.goto(url, wait_until="domcontentloaded")
    page.evaluate("""() => window.addEventListener("run-source", ({detail}) => {
        if (!detail.live) window.completedRun = detail;
    })""")
    page.select_option("#sim-program", "can")
    page.click("#sim-run")
    badge = page.locator("#source-badge")
    expect(page.locator("#sim-card [role=status]")).to_contain_text("5 exchanges answered", timeout=60_000)
    expect(badge).to_contain_text("CAN sender")
    expect(badge).to_contain_text("run complete")
    assert len(held) == 1, "the initial recording must still be pending"

    with page.expect_request_finished(lambda request: request.url.endswith("/recorded/follow-sim.jsonl")):
        held.pop().continue_()
    # Let the recording reader and the scene's next render finish.
    page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    expect(badge).to_have_attribute("data-source", "simulation")
    expect(page.locator("#fallback")).to_be_hidden()
    expect(page.locator("#b-line")).to_have_text("answers as can")
    expect(page.locator("#switch-detail")).to_contain_text("5 correct, 10 failed")

    # Replay a progress delivery from this trace at exactly clock 15,000. The
    # worker's real batching interval depends on the speed of the test host.
    page.evaluate("""async () => {
        const {publishRun} = await import("./js/run-source.js");
        const {log} = window.completedRun;
        const durationNs = 300_000;
        const events = log.events.filter(event => event.t <= durationNs);
        publishRun({...window.completedRun, log: {...log, events}, durationNs, live: true});
    }""")
    expect(badge).to_contain_text("running")
    expect(page.locator("#a-line")).to_have_text("speaks can on E0")
    expect(page.locator("#b-line")).to_have_text("loads supervisor into E0")
    for measure in ["acceptance", "conversation"]:
        row = page.locator(f'#times [data-measure="{measure}"]')
        expect(row.locator("small")).to_have_text("counting")
        expect(row.locator("output")).to_have_text("123.1 µs")

    # Inspect the meshes passed to WebGL on the next frame.
    active = page.evaluate("""async () => {
        const {Scene} = await import("./vendor/three/three.module.min.js");
        return new Promise((resolve, reject) => {
            const original = Scene.prototype.onAfterRender;
            const timer = setTimeout(() => reject(Error("scene did not render")), 5000);
            Scene.prototype.onAfterRender = function (...args) {
                Scene.prototype.onAfterRender = original;
                original.apply(this, args);
                clearTimeout(timer);
                resolve([0, 1, 2, 3].filter(i => this.getObjectByName(`A-engine-${i}`).scale.y === 1));
            };
        });
    }""")
    assert active == [0], f"board A's active sender engines: {active}"
    page.evaluate("""async () => (await import("./js/run-source.js")).publishRun(window.completedRun)""")
    for measure in ["acceptance", "conversation"]:
        expect(page.locator(f'#times [data-measure="{measure}"] small')).to_have_text("frozen at this switch")

    # On the completed recording, cross the first TX edge in both directions,
    # return to reset, then visit the responder's load and its first answers.
    scrub = page.locator("#scrub")
    for position, label in [("30", r"loads supervisor into E0"), ("15", r"loads supervisor into E0"),
                            ("0", r"in reset"), ("375", r"loads can into E2"), ("1000", r"answers as can")]:
        scrub.fill(position)
        expect(page.locator("#b-line")).to_have_text(re.compile(label))
    page.close()


def main() -> None:
    with tempfile.TemporaryDirectory() as output, sync_playwright() as playwright:
        subprocess.run([sys.executable, str(SITE / "home/build.py"), "--out", output], check=True)
        port, server = serve(Path(output))
        try:
            with playwright.chromium.launch(
                executable_path=os.environ.get("CHROME"),
                args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
            ) as browser:
                check(browser, f"http://127.0.0.1:{port}/demo/")
        finally:
            server.shutdown()
            server.server_close()
    print("PASS: CAN source selection, boot and sender states, live timers, and playback")


if __name__ == "__main__":
    main()
