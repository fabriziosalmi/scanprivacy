"""A request the browser never sends is not a contact; one that arrives is, whatever happens next.

The ground truth is the other server: it records what reaches it, so the rule is not an
interpretation of what the browser calls its failures.
"""

from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from scanprivacy.analyze.context import build_context
from scanprivacy.observe.browser import observe, obs_to_dict

pytest.importorskip("playwright.async_api", reason="playwright is not installed")

ARRIVED: list[str] = []


def _serve(handler) -> tuple[ThreadingHTTPServer, int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_port


class _Other(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):  # noqa: N802 (http.server's interface)
        ARRIVED.append(self.path)
        self.send_response(200)
        if self.path == "/framed":
            self.send_header("x-frame-options", "DENY")
        self.send_header("content-type", "text/html" if self.path == "/framed" else "application/javascript")
        self.send_header("content-length", "2")
        self.end_headers()
        self.wfile.write(b"//")


def _site(body: str, headers: dict[str, str]):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802
            raw = f"<!doctype html><meta charset='utf-8'>{body}".encode()
            self.send_response(200)
            self.send_header("content-type", "text/html")
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    return Handler


def _observe(body: str, headers: dict[str, str]):
    """Observe a page on `localhost` that asks for assets from another host, `127.0.0.1`."""
    other, other_port = _serve(_Other)
    site, site_port = _serve(_site(body.replace("OTHER", f"http://127.0.0.1:{other_port}"), headers))
    ARRIVED.clear()
    try:
        obs = asyncio.run(observe(f"http://localhost:{site_port}/"))
    finally:
        other.shutdown()
        site.shutdown()
    third = [r for r in obs.requests if r.host.startswith("127.0.0.1")]
    return obs, third, sorted(set(ARRIVED))


ASSETS = "<script src='OTHER/script'></script><link rel='stylesheet' href='OTHER/style'><img src='OTHER/img'>"
STRICT = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'"


def test_what_the_policy_blocks_never_arrives_and_is_not_a_contact():
    obs, third, arrived = _observe(ASSETS, {"content-security-policy": STRICT})
    assert arrived == [], "the premise: nothing reached the other server"
    assert third == []
    assert {entry["reason"] for entry in obs.refused_requests} == {"csp"}
    assert len(obs.refused_requests) == 3
    assert not [v for v in build_context(obs, [], None).third_party_vendors]
    assert obs_to_dict(obs)["refused_requests"]


def test_a_policy_that_only_reports_blocks_nothing():
    obs, third, arrived = _observe(ASSETS, {"content-security-policy-report-only": STRICT})
    assert arrived == ["/img", "/script", "/style"]
    assert len(third) == 3 and obs.refused_requests == []
    assert "refused_requests" not in obs_to_dict(obs)


def test_an_answer_the_browser_rejects_did_reach_the_other_side():
    obs, third, arrived = _observe("<iframe src='OTHER/framed'></iframe>", {})
    assert arrived == ["/framed"]
    assert third and obs.refused_requests == []
