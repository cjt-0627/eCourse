"""Exercise the installed content script and service worker without any platform data."""
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).parents[1]


def test_extension_detection_on_tailscale(tmp_path):
    extension = ROOT / "brave-extension"
    script = (ROOT / "src/ecourse/web/static/app.js").read_text()
    check = script[script.index("function checkExtension"):script.index("function sendExtensionHandoff")]
    with sync_playwright() as driver:
        if not Path(driver.chromium.executable_path).exists():
            pytest.skip("Install Playwright Chromium for browser tests")
        browser = driver.chromium.launch_persistent_context(
            tmp_path, channel="chromium",
            args=[f"--disable-extensions-except={extension}", f"--load-extension={extension}"],
        )
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body="<p></p>"))
        page.goto("https://codenoodles.tail1811f4.ts.net:8443/settings/connections")
        page.add_script_tag(content="const locale='zh-Hant';" + check)
        page.evaluate("checkExtension(document.querySelector('p'), new AbortController().signal)")
        page.get_by_text("已連接 eCourse 擴充功能 · 0.1.12").wait_for(timeout=5000)
        page.goto("https://example.com/")
        page.add_script_tag(content="const locale='zh-Hant';" + check)
        page.evaluate("checkExtension(document.querySelector('p'), new AbortController().signal)")
        page.get_by_text("未收到偵測回覆").wait_for(timeout=5000)
        browser.close()
