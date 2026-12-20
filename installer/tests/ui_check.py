"""Drive the installed oeleo status page in a headless browser (Windows CI).

Usage:
    uv run --no-project --with playwright python installer/tests/ui_check.py URL SHOTS_DIR [--expect-file NAME]

URL is the page address with its ?token=... part, as printed by oeleo-app.
The page is opened as it would be on an instrument PC without internet: every
request that does not go to 127.0.0.1 is blocked, so the page must not need a
CDN. Checks:

1. The URL without the token shows only the "open from the Start menu" text.
2. The Status tab lists the file copied by the scheduled task (--expect-file).
3. Settings -> Save, as a standard user, says only administrators may change them.
4. Run now starts the scheduled task ("Started the scheduled transfer").

Screenshots go to SHOTS_DIR (uploaded as a CI artifact). Set CHROMIUM_PATH to
use an installed Chromium instead of `playwright install chromium`.
"""

import argparse
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

TIMEOUT_MS = 30_000


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("url")
    parser.add_argument("shots", type=Path)
    parser.add_argument("--expect-file", default=None)
    args = parser.parse_args()
    args.shots.mkdir(parents=True, exist_ok=True)
    parts = urlsplit(args.url)
    base = f"{parts.scheme}://{parts.netloc}/"
    blocked = []

    def offline_only(route):
        host = urlsplit(route.request.url).hostname
        if host in ("127.0.0.1", "localhost"):
            route.continue_()
        else:
            blocked.append(route.request.url)
            route.abort()

    with sync_playwright() as pw:
        # CHROMIUM_PATH: use an already installed browser (local runs).
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        page = browser.new_page(viewport={"width": 1200, "height": 900})
        page.set_default_timeout(TIMEOUT_MS)
        page.route("**/*", offline_only)

        page.goto(base)
        expect(
            page.get_by_text("Open the oeleo status page from the Start menu")
        ).to_be_visible()
        expect(page.get_by_role("button", name="Run now")).to_have_count(0)
        print("ok: page without token shows no controls")

        page.goto(args.url)
        expect(page.get_by_role("button", name="Run now")).to_be_visible()
        if args.expect_file:
            expect(page.get_by_text(args.expect_file).first).to_be_visible()
            print(f"ok: status tab lists {args.expect_file}")
        page.screenshot(path=str(args.shots / "status.png"), full_page=True)

        page.get_by_role("tab", name="Settings").click()
        page.get_by_role("button", name="Save").click()
        expect(page.get_by_text("only administrators may change them")).to_be_visible()
        print("ok: standard user cannot save settings")
        page.screenshot(
            path=str(args.shots / "settings-no-permission.png"), full_page=True
        )

        page.get_by_role("tab", name="Status").click()
        page.get_by_role("button", name="Run now").click()
        expect(page.get_by_text("Started the scheduled transfer")).to_be_visible()
        print("ok: Run now started the scheduled task")
        page.screenshot(path=str(args.shots / "run-now.png"), full_page=True)
        browser.close()

    if blocked:
        print("The page tried to load from the internet:", *blocked, sep="\n  ")
        return 1
    print("ok: page loaded nothing from the internet")
    return 0


if __name__ == "__main__":
    sys.exit(main())
