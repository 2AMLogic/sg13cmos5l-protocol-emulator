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
    page.route("**/sample/handmade-log.json", lambda route: held.append(route))
    page.goto(url, wait_until="domcontentloaded")
    page.select_option("#sim-program", "can")
    page.click("#sim-run")
    badge = page.locator("#source-badge")
    expect(page.locator("#sim-card [role=status]")).to_contain_text("5 exchanges answered", timeout=60_000)
    expect(badge).to_contain_text("CAN sender")
    expect(badge).to_contain_text("run complete")
    assert len(held) == 1, "the initial recording must still be pending"

    with page.expect_request_finished(lambda request: request.url.endswith("/sample/handmade-log.json")):
        held.pop().continue_()
    # Let the recording reader and the scene's next render finish.
    page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    expect(badge).to_have_attribute("data-source", "simulation")
    expect(page.locator("#fallback")).to_be_hidden()
    expect(page.locator("#b-line")).to_have_text("answers as can")
    expect(page.locator("#switch-detail")).to_contain_text("5 correct, 10 failed")

    # Scrub into the E2 transfer in that same run, then back to its end.
    scrub = page.locator("#scrub")
    for position, label in [("375", r"loads can into E2"), ("1000", r"answers as can")]:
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
    print("PASS: the selected CAN run survives the late recording and scrubs through the E2 load")


if __name__ == "__main__":
    main()
