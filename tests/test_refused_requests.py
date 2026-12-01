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
        if self.path.startswith("/slow"):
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
    assert {r.path for r in third} == {"/hop-to/9"}
    assert len(third) <= ARRIVED.count("/hop-to/9"), "never more contacts than arrivals"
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



def test_one_unreadable_request_does_not_cost_the_others(monkeypatch):
    from scanprivacy.observe import browser as module

    real = module.urlsplit

    def boom(url):
        if url.endswith("/slow"):
            raise ValueError(url)
        return real(url)

    monkeypatch.setattr(module, "urlsplit", boom)
    obs, third, _ = _observe("<img src='OTHER/slow'><img src='OTHER/img'>", {})
    assert [r.path for r in third] == ["/img"] and obs.error is None
    assert any(f.startswith("unanswered") for f in obs.probe_failures)


# --- announced is not sent

# Many hosts, because the browser also limits the connections to each, and that is not the queue
# these pages are about.
QUEUED = {
    "a stylesheet that never answers, and images behind it": (
        "<link rel='stylesheet' href='http://css.test:PORT/slow?css'>"
        + "".join(f"<img src='http://h{n % 12}.test:PORT/slow?{n}'>" for n in range(30))
        + "<img src='http://last.test:PORT/last'>"
    ),
    "more low-priority requests than the browser sends at once": "".join(
        f"<script>fetch('http://{host}', {{mode: 'no-cors', priority: 'low'}}).catch(() => 0)</script>"
        for host in [*(f"h{n % 12}.test:PORT/slow?{n}" for n in range(60)), "last.test:PORT/last"]
    ),
}


async def _observe_named(url: str):
    """Observe with every `.test` name on this machine, and what had arrived when the visit ended."""
    from playwright.async_api import async_playwright

    from scanprivacy.observe.browser import launch_browser, observe_url

    async with async_playwright() as pw:
        browser = await launch_browser(pw, args=["--host-resolver-rules=MAP *.test 127.0.0.1"])
        try:
            return await observe_url(browser, url, QUICK), list(ARRIVED)
        finally:
            await browser.close()


@pytest.mark.parametrize("body", QUEUED.values(), ids=QUEUED)
def test_a_request_the_browser_keeps_in_its_queue_is_not_a_contact(body):
    """On a slow page the last request is announced and never sent. Naming its host accused a
    company that had received nothing."""
    other, port = _serve(_Other)
    site, site_port = _serve(_site(body.replace("PORT", str(port)), {}))
    ARRIVED.clear()
    try:
        obs, arrived = asyncio.run(_observe_named(f"http://site.test:{site_port}/"))
    finally:
        other.shutdown()
        site.shutdown()
    slow = [r for r in obs.requests if r.path == "/slow"]
    # How long the queue is depends on the Chromium build: what may not happen is naming a host that
    # received nothing.
    assert "/last" in arrived or not [r for r in obs.requests if r.path == "/last"]
    assert slow, "the hosts that did receive a request are listed"
    assert len(slow) <= len(arrived), "never more contacts than arrivals"


def test_a_request_held_by_the_service_worker_of_the_page_is_not_a_contact():
    worker = (
        "self.addEventListener('install', e => self.skipWaiting());"
        "self.addEventListener('activate', e => e.waitUntil(clients.claim()));"
        "self.addEventListener('fetch', e => { if (e.request.url.includes('/held')) e.respondWith(new Promise(() => {})) })"
    )

    class Site(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802
            script = self.path == "/sw.js"
            page = (
                "<!doctype html><meta charset='utf-8'><script>navigator.serviceWorker.register('/sw.js');"
                "navigator.serviceWorker.ready.then(() => setTimeout(() => { new Image().src = "
                f"'http://127.0.0.1:{other_port}/held'; document.title = 'asked' }}, 300))</script>"
            )
            raw = (worker if script else page).encode()
            self.send_response(200)
            self.send_header("content-type", "application/javascript" if script else "text/html")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    other, other_port = _serve(_Other)
    site, site_port = _serve(Site)
    ARRIVED.clear()
    try:
        obs = asyncio.run(observe(f"http://localhost:{site_port}/", QUICK))
    finally:
        other.shutdown()
        site.shutdown()
    assert obs.title == "asked" and ARRIVED == [], "the premise"
    assert not [r for r in obs.requests if r.path == "/held"]


def test_without_the_wire_every_failure_stays_a_contact(monkeypatch):
    """The reading that can name a host too many, and never one too few, with the reason recorded."""
    from scanprivacy.observe import browser as module

    async def unavailable(self, context, page):
        raise RuntimeError("no session")

    monkeypatch.setattr(module.Wire, "attach", unavailable)
    obs, third, arrived = _observe(ASSETS, {"content-security-policy": STRICT})
    assert arrived == [] and len(third) == 3 and obs.refused_requests == []
    assert "wire: RuntimeError" in obs.probe_failures


def test_a_failure_the_wire_did_not_see_stays_a_contact(monkeypatch):
    """A frame of another site runs in a process of its own, which this session does not see."""
    from scanprivacy.observe import browser as module

    monkeypatch.setattr(module.Wire, "saw", lambda self, url: False)
    obs, third, _ = _observe(ASSETS, {"content-security-policy": STRICT})
    assert len(third) == 3 and obs.refused_requests == []


def _event(rid, url):
    return {"requestId": rid, "request": {"url": url}}


def test_only_the_hops_of_a_chain_that_left_are_said_to_have_left():
    from scanprivacy.observe.wire import Wire

    wire = Wire()
    for url in ("https://a.test/r#x", "https://b.test:8443/two", "https://c.test/refused", "data:text/plain,x"):
        wire._on_announced(_event("1", url))
    wire._on_left({"requestId": "1", "headers": {"Host": "a.test"}})
    wire._on_left({"requestId": "1", "headers": {":authority": "B.test:8443"}})
    wire._on_left({"requestId": "2", "headers": {"Host": "c.test"}})
    assert [wire.left(u) for u in ("https://a.test/r", "https://u:p@b.test:8443/two", "https://c.test/refused")] == [True, False, False]
    assert wire.left("https://b.test:8443/two") and wire.saw("https://c.test/refused#y")
    assert not wire.saw("data:text/plain,x") and not wire.saw("https://d.test/")


# --- behind the request guard or the egress proxy (the API) nothing is read as "never sent"

async def _observe_guarded(url: str, through: str, seconds: float):
    from playwright.async_api import async_playwright

    from scanprivacy.core.target import check_public_target
    from scanprivacy.observe.browser import launch_browser, new_context, observe_in_context
    from scanprivacy.observe.egress import EgressProxy
    from scanprivacy.observe.guard import RequestGuard

    def policy(target, resolver=None):
        if "b.test" in target:
            time.sleep(seconds)
        return check_public_target("http://example.org/", resolver=lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 80))])

    class Local(EgressProxy):
        """Judges as configured, and connects to this machine whatever the address."""

        async def _open(self, host, port):
            await self._pin(host, port)
            return await asyncio.open_connection("127.0.0.1", port)

    async with async_playwright() as pw:
        proxy = await Local(check=policy).start() if through == "guard and proxy" else None
        options = {"proxy": proxy.playwright_proxy()} if proxy else {}
        browser = await launch_browser(pw, args=["--host-resolver-rules=MAP *.test 127.0.0.1"], **options)
        try:
            if proxy:
                browser._scanprivacy_egress = proxy
                context = await new_context(browser, settings=replace(QUICK, guard_requests=True))
            else:
                context = await new_context(browser)
                await RequestGuard(check=policy).install(context)
            return await observe_in_context(context, url, QUICK)
        finally:
            await browser.close()
            if proxy:
                await proxy.stop()


def _guarded(body: str, through: str, headers: dict[str, str] | None = None, seconds: float = 0):
    other, other_port = _serve(_Other)
    site, site_port = _serve(_site(body.replace("OTHER", f"http://b.test:{other_port}"), headers or {}))
    ARRIVED.clear()
    try:
        obs = asyncio.run(_observe_guarded(f"http://a.test:{site_port}/", through, seconds))
    finally:
        other.shutdown()
        site.shutdown()
    assert obs.load_ok, obs.error
    return obs, [r for r in obs.requests if r.host.startswith("b.test")]


THROUGH = ["guard", "guard and proxy"]


@pytest.mark.parametrize("through", THROUGH)
@pytest.mark.parametrize("tag", ["<img src='{}'>", "<script src='{}'></script>"], ids=["img", "script"])
def test_guarded_a_host_that_redirects_to_a_refused_one_is_still_a_contact(through, tag):
    """There Chromium puts the refusal of the target on the host that answered: filing that under
    "never sent" erased a company that had received the visitor's address."""
    policy = "default-src 'self' 'unsafe-inline' http://b.test:*"
    _, contacts = _guarded(tag.format("OTHER/hop-to/9"), through, {"content-security-policy": policy})
    assert "/hop-to/9" in ARRIVED, "the premise"
    assert "/hop-to/9" in {r.path for r in contacts}


@pytest.mark.parametrize("through", THROUGH)
def test_guarded_a_request_waiting_to_be_judged_is_not_a_contact(through):
    _, contacts = _guarded("<img src='OTHER/x'>", through, seconds=6)
    assert contacts == []


@pytest.mark.parametrize("through", THROUGH)
def test_guarded_nothing_is_filed_as_never_sent(through):
    """The stated limit of the API: it may name a host that received nothing, it never hides one."""
    obs, contacts = _guarded("<script src='OTHER/script'></script>", through, {"content-security-policy": "script-src 'self'"})
    assert obs.refused_requests == []
    assert [r.failed for r in contacts] == [True]
