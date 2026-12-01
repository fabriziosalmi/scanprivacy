"""A request the browser never sends is not a contact; one that arrives is, whatever happens next.

The ground truth is the other server: it records what reaches it, so the rule is not an
interpretation of what the browser calls its failures.
"""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from scanprivacy.analyze.context import build_context
from scanprivacy.config import DEFAULTS
from scanprivacy.observe.browser import observe, obs_to_dict

pytest.importorskip("playwright.async_api", reason="playwright is not installed")

ARRIVED: list[str] = []
QUICK = replace(DEFAULTS, wait_after_load_ms=2500)  # everything here is local


def _serve(handler) -> tuple[ThreadingHTTPServer, int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_port


class _Other(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):  # noqa: N802 (http.server's interface)
        ARRIVED.append(self.path)
        if self.path.startswith("/hop-to/"):
            self.send_response(302)
            self.send_header("location", f"http://[::1]:{self.path.rsplit('/', 1)[1]}/target")
            self.send_header("content-length", "0")
            self.end_headers()
            return
        if self.path == "/slow":
            time.sleep(8)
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
        obs = asyncio.run(observe(f"http://localhost:{site_port}/", QUICK))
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


@pytest.mark.parametrize(
    "tag",
    ["<script src='{}'></script>", "<img src='{}'>", "<link rel='stylesheet' href='{}'>",
     "<script>fetch('{}', {{mode: 'no-cors'}}).catch(() => 0)</script>", "<iframe src='{}'></iframe>"],
    ids=["script", "img", "style", "fetch", "frame"],
)
def test_a_host_that_redirects_to_a_refused_one_was_contacted(tag):
    """Chromium reports the refusal of the target and nothing about the host that answered."""
    policy = "default-src 'self' 'unsafe-inline' http://127.0.0.1:*"
    obs, third, arrived = _observe(tag.format("OTHER/hop-to/9"), {"content-security-policy": policy})
    assert arrived == ["/hop-to/9"], "the premise: the first host received the request, the second nothing"
    assert [r.path for r in third] == ["/hop-to/9"]
    assert not [r for r in obs.requests if r.path == "/target"], "the refused target is not a contact"


def test_a_host_that_has_not_answered_when_the_visit_ends_was_contacted():
    obs, third, arrived = _observe("<img src='OTHER/slow'>", {})
    assert arrived == ["/slow"]
    (request,) = third
    assert request.failed and request.status is None
    assert request.t_ms < QUICK.wait_after_load_ms, "dated when it left, not when the visit ended"


@pytest.mark.parametrize(
    "tag",
    ["<iframe src='{}'></iframe>", "<object data='{}'></object>", "<embed src='{}'>",
     "<video src='{}' autoplay muted></video>", "<script>fetch('{}').catch(() => 0)</script>",
     "<script>navigator.sendBeacon('{}', '1')</script>", "<link rel='prefetch' href='{}'>"],
    ids=["frame", "object", "embed", "media", "fetch", "beacon", "prefetch"],
)
def test_every_kind_of_blocked_request_is_absent(tag):
    """Some of these get no event at all: none may be taken for a request awaiting its answer."""
    policy = "default-src 'self' 'unsafe-inline'; object-src 'none'"
    _, third, arrived = _observe(tag.format("OTHER/x"), {"content-security-policy": policy})
    assert arrived == [] and third == []
