"""One journey through the real page in Chrome. Runs when Playwright is installed."""

import os
import socket
import subprocess
import sys
import time

import httpx
import pytest

sync_api = pytest.importorskip("playwright.sync_api")
PASSWORD = "a long enough password"


@pytest.fixture
def address(tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {**os.environ, "INSIGHTFORGE_MODE": "rules", "INSIGHTFORGE_DATA_DIR": str(tmp_path)}
    server = subprocess.Popen([sys.executable, "-m", "insightforge", "--port", str(port)], env=env)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            httpx.get(f"{url}/api/health")
            break
        except httpx.HTTPError:
            time.sleep(0.2)
    yield url
    server.terminate()
    server.wait(10)


def test_journey(address):
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        page = browser.new_page()
        page.set_default_timeout(15_000)
        crashes = []
        page.on("pageerror", lambda error: crashes.append(str(error)))
        page.on("dialog", lambda dialog: dialog.accept())

        # Demo: ask, save, find in history, download
        page.goto(address)
        page.click("#demo")
        page.wait_for_selector("#tiles .tile")
        page.fill("#question", "Why did sales drop in March?")
        page.click("#form button")
        page.wait_for_selector(".answer .actions")
        assert "Aurora Kettle" in page.inner_text(".answer .text")
        assert page.locator(".answer svg").count() == 2
        page.click(".answer .cite >> nth=0")
        assert page.locator(".answer > details[open]").count() == 1
        page.click(".answer .actions button >> nth=0")
        page.wait_for_selector("#history li:has-text('★')")
        with page.expect_download() as download:
            page.click("#report")
        assert download.value.suggested_filename == "insightforge-report.md"

        # A new account starts empty, and text from files is never run as code
        page.click("#guest-register")
        page.fill("#email", "me@example.com")
        page.fill("#password", PASSWORD)
        page.click("#auth-submit")
        page.wait_for_selector("#empty:visible")
        assert page.locator("#files li").count() == 0
        data = b"date,item,sales\n2025-01-05,<img src=x onerror=crash()>,900\n2025-02-05,Tea,250\n"
        page.set_input_files("#picker", files=[{"name": "till.csv", "mimeType": "text/csv", "buffer": data}])
        page.wait_for_selector("#files li")
        page.fill("#question", "Which item has the highest sales?")
        page.click("#form button")
        page.wait_for_selector(".answer .actions")
        assert "<img src=x onerror=crash()>" in page.inner_text(".answer .text")

        # Sign out, sign in, reopen the answer, delete the account
        page.click("#account-open")
        page.click("#logout")
        page.wait_for_selector("#welcome:visible")
        page.fill("#email", "me@example.com")
        page.fill("#password", PASSWORD)
        page.click("#auth-submit")
        page.click("#history li button")
        page.wait_for_selector(".answer .actions")
        page.click("#account-open")
        page.fill("#delete-password", PASSWORD)
        page.click("#delete-form .danger")
        page.wait_for_selector("#welcome:visible")
        browser.close()
        assert crashes == []
