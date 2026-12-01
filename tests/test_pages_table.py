"""The "pages observed" table says what the evidence says, page by page.

Found on the published example: two pages that answered 200 with 6 requests each were printed as
"-" and 0, because the links had no trailing slash and the server added it.
"""

from __future__ import annotations

import asyncio
import json
import re
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from scanprivacy.config import DEFAULTS
from scanprivacy.core.models import scan_from_dict
from scanprivacy.i18n.translator import Translator
from scanprivacy.report.markdown import render
from scanprivacy.report.pdf import _page_rows
from scanprivacy.report.render import planned_pages
from scanprivacy.scanner import scan

pytest.importorskip("playwright.async_api", reason="playwright is not installed")

# Selection takes a contact page, an about page and a login page. The about page is the one robots
# forbids, so what is skipped lies between two that are visited.
HOME = "<h1>home</h1><a href='/contact'>Contact</a> <a href='/about'>About us</a> <a href='/login'>Login</a>"
IMAGES = {"/": 1, "/contact/": 2, "/about/": 3, "/login/": 4}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):  # noqa: N802 (http.server's interface)
        path = self.path.split("?")[0]
        if path == "/robots.txt":
            return self._send(b"User-agent: *\nDisallow: /about\n", "text/plain")
        if path + "/" in IMAGES and path != "/":
            self.send_response(301)
            self.send_header("location", path + "/")
            self.send_header("content-length", "0")
            return self.end_headers()
        if path in IMAGES:
            images = "".join(f"<img src='/i{n}.png'>" for n in range(IMAGES[path]))
            return self._send(f"<!doctype html><html lang=en><title>t</title>{HOME}{images}".encode(), "text/html")
        return self._send(b"x", "image/png")

    def _send(self, body: bytes, ctype: str):
        self.send_response(200)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def result():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings = replace(DEFAULTS, max_pages=4, wait_after_load_ms=800)
    try:
        return asyncio.run(scan(f"http://127.0.0.1:{server.server_port}", settings, read_documents=False))
    finally:
        server.shutdown()


def _path(url: str) -> str:
    return "/" + url.split("/", 3)[3] if url.count("/") > 2 else "/"


def _markdown_rows(result, locale="en") -> dict[str, tuple[str, str]]:
    rows = re.findall(r"^\| \d+ \| `+\s*(\S+?)\s*`+ \| [^|]+ \| ([^|]+) \| ([^|]+) \|$", render(result, locale), re.M)
    return {_path(url): (status.strip(), count.strip()) for url, status, count in rows}


def test_the_premise_holds(result):
    plan = result.observation["page_plan"]
    skipped = [p["url"] for p in plan if p["why"] == "page_choice.robots_skip"]
    assert [_path(u) for u in skipped] == ["/about"]
    assert _path(plan[-1]["url"]) != "/about", "a visited page has to follow the skipped one"
    assert any(p["url"] + "/" == p["final_url"] for p in result.observation["pages"])


@pytest.mark.parametrize("locale", ["en", "it"])
def test_every_row_equals_the_evidence(result, locale):
    evidence = {_path(p["url"]): (str(p["status"]), str(len(p["requests"]))) for p in result.observation["pages"]}
    rows = _markdown_rows(result, locale)
    assert len(rows) == len(result.observation["page_plan"])
    assert rows.pop("/about") == ("-", "-"), "not visited: no status, and no count either"
    assert rows == evidence


def test_the_pdf_rows_equal_the_markdown_ones(result):
    rows = {_path(r["url"]): (str(r["status"] or "-"), str(r["requests"])) for r in _page_rows(result.observation, Translator.for_locale("en"))}
    assert rows == _markdown_rows(result)


def test_a_stored_result_gives_the_same_table(result):
    stored = scan_from_dict(json.loads(json.dumps(result.to_dict(), default=str)))
    assert _markdown_rows(stored) == _markdown_rows(result)


def test_the_evidence_of_a_page_carries_its_own_reason(result):
    """The pages were paired with the plan by position, and the plan also lists what was skipped."""
    planned = {p["url"]: (p["kind"], p["why"]) for p in result.observation["page_plan"]}
    for page in result.observation["pages"][1:]:
        assert (page["kind"], page["selected_because"]) == planned[page["url"]]


def test_a_page_that_only_ends_on_a_planned_address_is_not_that_page():
    """`/a` redirects to `/b`, which the plan says was skipped: the row of `/b` stays empty."""
    entry = {"url": "https://x.it", "final_url": "https://x.it/", "status": 200}
    home = {"url": "https://x.it/h", "final_url": "https://x.it/", "status": 201}
    a = {"url": "https://x.it/a", "final_url": "https://x.it/b", "status": 202}
    plan = [{"url": u, "kind": k} for u, k in
            (("https://x.it/", "entry"), ("https://x.it/h", "other"), ("https://x.it/a", "other"), ("https://x.it/b", "other"))]
    pairs = planned_pages({"pages": [entry, home, a], "page_plan": plan})
    assert [page for _, page in pairs] == [entry, home, a, None]


def test_the_entry_does_not_take_the_row_of_a_later_visit_to_the_address_that_was_typed():
    """`/` redirects to `/it/`, whose Home link leads back to `/`, which then answers 503."""
    visits = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802
            body, status = b"x", 200
            if self.path == "/":
                visits.append(1)
                if len(visits) == 1:
                    self.send_response(302)
                    self.send_header("location", "/it/")
                    self.send_header("content-length", "0")
                    return self.end_headers()
                body, status = b"<p>busy", 503
            elif self.path == "/it/":
                body = b"<title>x</title><a href='/'>Home</a><img src='/1.png'><img src='/2.png'>"
            self.send_response(status)
            self.send_header("content-type", "text/html")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings = replace(DEFAULTS, max_pages=3, wait_after_load_ms=800)
    try:
        scanned = asyncio.run(scan(f"http://127.0.0.1:{server.server_port}/", settings, read_documents=False))
    finally:
        server.shutdown()
    entry, again = scanned.observation["pages"]
    assert (entry["url"], again["status"]) == (again["url"], 503), "the premise: one address, two visits"
    rows = list(_markdown_rows(scanned).values())
    assert rows == [(str(p["status"]), str(len(p["requests"]))) for p in (entry, again)]
