"""Opening a legal document, proved against local pages: what is accepted as the notice, and the
reason recorded when it is not.
"""

from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from scanprivacy.config import Settings
from scanprivacy.observe.docs import fetch_documents

playwright = pytest.importorskip("playwright.async_api", reason="playwright is not installed")

NOTICE = (
    "<h1>Privacy policy</h1><p>This privacy policy explains how we process personal data under the "
    "GDPR (Regulation (EU) 2016/679). The data controller is Example Srl, contact privacy@example.org. "
    "Purpose of processing: to deliver the site. Legal basis: legitimate interest. You have the right "
    "of access, rectification and erasure, and may lodge a complaint with the supervisory authority. "
    "Data is retained for 30 days.</p><script>var hidden = 'We use Hotjar';</script>"
)
ARTICLE = "<h1>Our garden</h1><p>" + "Tomatoes like sun and a steady supply of water. " * 12 + "</p>"
PAGES = {"/privacy": (200, NOTICE), "/article": (200, ARTICLE), "/short": (200, "<p>soon</p>")}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):  # noqa: N802 (http.server's interface)
        status, body = PAGES.get(self.path, (404, "<p>not found</p>"))
        raw = f"<!doctype html><meta charset='utf-8'>{body}".encode()
        self.send_response(status)
        self.send_header("content-type", "text/html; charset=utf-8")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


async def _fetch(urls: list[str], settings: Settings):
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            return await fetch_documents(browser, [("privacy", url, "link") for url in urls], settings)
        finally:
            await browser.close()


@pytest.fixture(scope="module")
def evidence():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    closed = HTTPServer(("127.0.0.1", 0), _Handler)
    dead = f"http://127.0.0.1:{closed.server_port}/privacy"
    closed.server_close()
    base = f"http://127.0.0.1:{server.server_port}"
    urls = [base + p for p in ("/privacy", "/article", "/short", "/missing")] + [dead]
    try:
        found = asyncio.run(_fetch(urls, Settings(max_documents=5)))
        capped = asyncio.run(_fetch(urls, Settings(max_documents=1)))
    finally:
        server.shutdown()
    return found, capped


def test_a_notice_is_accepted_and_read(evidence):
    ev = evidence[0][0]
    assert ev.ok and ev.status == 200 and ev.text_sha256
    assert ev.elements["purposes"] and ev.elements["retention"] and ev.element_snippets["purposes"]


def test_script_text_is_not_read_as_part_of_the_notice(evidence):
    ev = evidence[0][0]
    assert "Hotjar" not in ev.text and "hotjar" not in ev.declared_vendors


@pytest.mark.parametrize(
    "index,error_key,params",
    [
        (1, "documents.error.not_recognisable", {"kind": "privacy"}),
        (2, "documents.error.too_short", None),
        (3, "documents.error.http_status", {"status": 404}),
    ],
)
def test_a_page_that_is_not_the_notice_says_why(evidence, index, error_key, params):
    ev = evidence[0][index]
    assert not ev.ok and not ev.text_sha256 and not ev.elements
    assert ev.error_key == error_key
    if params is not None:
        assert ev.error_params == params


def test_a_server_that_does_not_answer_is_recorded_not_raised(evidence):
    ev = evidence[0][4]
    assert not ev.ok and ev.status is None and ev.error


def test_no_more_documents_are_opened_than_the_setting_allows(evidence):
    assert len(evidence[1]) == 1
