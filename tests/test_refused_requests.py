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


def _observe(body: str, headers: dict[str, str], settings=QUICK):
    """Observe a page on `localhost` that asks for assets from another host, `127.0.0.1`."""
    other, other_port = _serve(_Other)
    site, site_port = _serve(_site(body.replace("OTHER", f"http://127.0.0.1:{other_port}"), headers))
    ARRIVED.clear()
    try:
        obs = asyncio.run(observe(f"http://localhost:{site_port}/", settings))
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


async def _observe_named(url: str, settings=QUICK):
    """Observe with every `.test` name on this machine, and what had arrived when the visit ended."""
    from playwright.async_api import async_playwright

    from scanprivacy.observe.browser import launch_browser, observe_url

    async with async_playwright() as pw:
        browser = await launch_browser(pw, args=["--host-resolver-rules=MAP *.test 127.0.0.1"])
        try:
            return await observe_url(browser, url, settings), list(ARRIVED)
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


@pytest.mark.parametrize("step", ["attach", "settle"])
def test_a_wire_that_never_answers_costs_seconds_and_not_the_visit(monkeypatch, step):
    from scanprivacy.observe import wire as module

    async def forever(*args):
        await asyncio.sleep(60)

    monkeypatch.setattr(module, "TIMEOUT_S", 0.3)
    if step == "attach":
        monkeypatch.setattr(module.Wire, "_attach", forever)
    else:
        real = module.Wire.attach

        async def attach(self, context, page):
            await real(self, context, page)
            self._session.send = forever
            return self

        monkeypatch.setattr(module.Wire, "attach", attach)
    started = time.monotonic()
    obs, third, _ = _observe(ASSETS, {"content-security-policy": STRICT})
    assert time.monotonic() - started < 25
    assert len(third) == 3 and obs.refused_requests == [], "what is not known is not called never sent"
    assert "wire: TimeoutError" in obs.probe_failures


def test_only_the_hops_of_a_chain_that_left_are_said_to_have_left():
    wire = _wire("https://a.test/r#x", "https://b.test:8443/two", "https://c.test/refused", "data:text/plain,x")
    wire._on_left({"requestId": "1", "headers": {"Host": "a.test"}})
    wire._on_left({"requestId": "1", "headers": {":authority": "B.test:8443"}})
    wire._on_left({"requestId": "2", "headers": {"Host": "c.test"}})
    assert wire.left("https://a.test/r") and wire.left("https://u:p@b.test:8443/two") and wire.left("https://b.test:8443/two")
    assert not wire.left("https://c.test/refused") and wire.never_left("https://c.test/refused#y")
    assert not wire.never_left("https://a.test/r"), "it left"
    assert not wire.never_left("https://d.test/"), "never announced here: nothing is known"
    assert not wire.never_left("data:text/plain,x")


def _wire(*urls):
    from scanprivacy.observe.wire import Wire

    wire = Wire()
    wire._target, wire._group, wire._settled = "me", "mine", True
    for url in urls:
        wire._on_announced({"requestId": "1", "request": {"url": url}})
    return wire


def _target(kind, target="other", group="mine"):
    return {"targetInfo": {"type": kind, "targetId": target, "browserContextId": group}}


@pytest.mark.parametrize("kind", ["service_worker", "shared_worker", "page", "something_new"])
def test_once_something_unseen_exists_nothing_is_said_to_have_never_left(kind):
    wire = _wire("https://c.test/x")
    for event in (_target("page", "me"), _target(kind, group="another scan"), _target("iframe")):
        wire._on_target(event)
    assert wire.never_left("https://c.test/x"), "its own page, its frames and other scans do not count"
    wire._on_target(_target(kind))
    assert not wire.never_left("https://c.test/x")


def test_where_there_is_a_worker_no_refusal_stands():
    wire = _wire("https://c.test/x")
    assert wire.refusal_stands("https://c.test/x")
    wire._on_target(_target("worker", group="another scan"))
    assert wire.refusal_stands("https://c.test/x"), "of another scan"
    wire._on_target(_target("worker"))
    assert not wire.refusal_stands("https://c.test/x") and wire.never_left("https://c.test/x")


def test_a_host_asked_for_a_socket_may_have_been_reached():
    wire = _wire("https://c.test/x", "https://d.test/x")
    wire._on_socket({"url": "wss://c.test/live"})
    assert not wire.never_left("https://c.test/x") and wire.never_left("https://d.test/x")


def test_before_the_events_are_in_nothing_is_said_to_have_never_left():
    wire = _wire("https://c.test/x")
    wire._settled = False
    assert not wire.never_left("https://c.test/x")


# --- other ways out of the same visit: main named these hosts, and they had received a request

WORKER = (
    "self.addEventListener('install', () => self.skipWaiting());"
    "self.addEventListener('activate', e => e.waitUntil(clients.claim()));"
    "self.addEventListener('fetch', e => e.respondWith(fetch(e.request)));"
)
ASK = "new Image().src = 'http://t0.test:PORT/collect'"
OTHER_WAYS = {
    "service worker that passes the request on, and a redirect the policy refuses": (
        f"<script>navigator.serviceWorker.register('/sw.js').then(() => 0);"
        f"navigator.serviceWorker.addEventListener('controllerchange', () => {{ {ASK} }})</script>", "/redirect", "http://t0.test:*"),
    "shared worker that asks the address the page is refused": (
        f"<script>new SharedWorker('/shared.js'); {ASK}</script>", "/plain", ""),
    "popup that asks the address the page is refused": (
        f"<script>window.open('/popup'); {ASK}</script>", "/plain", ""),
}


@pytest.mark.parametrize("html,answer,allowed", OTHER_WAYS.values(), ids=OTHER_WAYS)
def test_a_host_reached_by_another_way_out_of_the_visit_stays_a_contact(html, answer, allowed):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802
            host = self.headers["host"].split(":")[0]
            port = self.server.server_port
            status, kind, body = 200, "text/html", b"x"
            extra = {}
            if host == "t0.test":
                ARRIVED.append(self.path)
                if answer == "/redirect":
                    status, extra = 302, {"location": f"http://t1.test:{port}/refused"}
            elif self.path == "/sw.js":
                kind, body = "application/javascript", WORKER.encode()
            elif self.path == "/shared.js":
                kind, body = "application/javascript", f"fetch('http://t0.test:{port}/collect', {{mode: 'no-cors'}})".encode()
            elif self.path == "/popup":
                body = f"<img src='http://t0.test:{port}/collect'>".encode()
            else:
                body = html.replace("PORT", str(port)).encode()
                extra = {"content-security-policy": f"default-src 'self' 'unsafe-inline' {allowed}"}
            self.send_response(status)
            for name, value in {"content-type": kind, "content-length": str(len(body)), **extra}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

    server, port = _serve(Handler)
    ARRIVED.clear()
    try:
        obs, arrived = asyncio.run(_observe_named(f"http://site.localhost:{port}/"))
    finally:
        server.shutdown()
    assert "/collect" in arrived, "the premise: the host received the request"
    assert [r for r in obs.requests if r.host.startswith("t0.test")]
    assert not [r for r in obs.refused_requests if "t0.test" in r["url"]], "and is not called never sent"


@pytest.mark.parametrize("by", ["a worker of the page", "a frame of another site"])
def test_a_host_the_page_is_refused_and_something_else_is_still_asking_stays_a_contact(by):
    """It received the request, and has not answered when the visit ends."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802
            host, port = self.headers["host"].split(":")[0], self.server.server_port
            ask = f"fetch('http://t9.test:{port}/slow', {{mode: 'no-cors'}}).catch(() => 0)"
            kind, body, policy = "text/html", "x", ""
            if host == "t9.test":
                ARRIVED.append(self.path)
                time.sleep(6)
            elif self.path == "/worker.js":
                kind, body = "application/javascript", ask
            elif host == "t1.test":
                body = f"<script>{ask}</script>"
            else:
                policy = f"default-src 'self' 'unsafe-inline'; frame-src http://t1.test:{port}"
                way = "<script>new Worker('/worker.js')</script>" if by.startswith("a worker") else f"<iframe src='http://t1.test:{port}/frame'></iframe>"
                body = way + f"<img src='http://t9.test:{port}/slow'>"
            raw = body.encode()
            try:
                self.send_response(200)
                self.send_header("content-type", kind)
                if policy:
                    self.send_header("content-security-policy", policy)
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except OSError:
                pass

    server, port = _serve(Handler)
    ARRIVED.clear()
    try:
        obs, arrived = asyncio.run(_observe_named(f"http://site.localhost:{port}/"))
    finally:
        server.shutdown()
    assert "/slow" in arrived, "the premise"
    assert [r for r in obs.requests if r.host.startswith("t9.test")]
    assert not obs.refused_requests


@pytest.mark.parametrize("seen", [True, False], ids=["seen on this session", "in a process of its own"])
@pytest.mark.parametrize("by", ["blob worker", "worker file", "frame of another site"])
def test_a_host_reached_by_a_socket_of_the_visit_stays_a_contact(by, seen, monkeypatch):
    """A live chat that keeps its socket in a worker: the policy lists the socket and forgets the
    pixel that the same host is asked for."""
    if not seen:
        from scanprivacy.observe.wire import Wire

        monkeypatch.setattr(Wire, "_on_socket", lambda self, event: None)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802
            host, port = self.headers["host"].split(":")[0], self.server.server_port
            code = f"new WebSocket('ws://t9.test:{port}/live')"
            kind, body, policy = "text/html", "x", ""
            if host == "t9.test":
                ARRIVED.append(self.path)
            elif self.path == "/worker.js":
                kind, body = "application/javascript", code
            elif host == "t1.test":
                body = f"<script>{code}</script>"
            else:
                policy = f"default-src 'self' 'unsafe-inline'; connect-src 'self' ws://t9.test:{port}; worker-src 'self' blob:; frame-src http://t1.test:{port}"
                body = {
                    "blob worker": f'<script>new Worker(URL.createObjectURL(new Blob(["{code}"])))</script>',
                    "worker file": "<script>new Worker('/worker.js')</script>",
                    "frame of another site": f"<iframe src='http://t1.test:{port}/frame'></iframe>",
                }[by] + f"<img src='http://t9.test:{port}/pixel'>"
            raw = body.encode()
            self.send_response(200 if host != "t9.test" else 400)
            self.send_header("content-type", kind)
            if policy:
                self.send_header("content-security-policy", policy)
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server, port = _serve(Handler)
    ARRIVED.clear()
    try:
        obs, arrived = asyncio.run(_observe_named(f"http://site.localhost:{port}/"))
    finally:
        server.shutdown()
    assert "/live" in arrived and "/pixel" not in arrived, "the premise"
    assert [r for r in obs.requests if r.host.startswith("t9.test")]


LEAVING = {
    "beacon when the page is left": "addEventListener('pagehide', () => navigator.sendBeacon('http://t9.test:PORT/beacon', '1'))",
    "beacon when the page is hidden": "document.addEventListener('visibilitychange', () => navigator.sendBeacon('http://t9.test:PORT/beacon', '1'))",
    "request that outlives the page": "addEventListener('pagehide', () => fetch('http://t9.test:PORT/beacon', {method: 'POST', mode: 'no-cors', keepalive: true, body: '1'}))",
}


def _visit_with_policy(page, *, link: str = "", path: str = "/"):
    """`page` is served with a policy that refuses images of others and nothing else."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers.get("content-length") or 0))
            self.do_GET()

        def do_GET(self):  # noqa: N802
            port = self.server.server_port
            body, extra, status = "x", {}, 200
            if self.headers["host"].startswith("t9.test"):
                ARRIVED.append(self.path)
            elif self.path == "/old":
                status, extra = 302, {"location": "/"}
            elif self.path == "/it":
                body = "<title>it</title>"
            else:
                body = page.replace("PORT", str(port))
                extra = {"content-security-policy": "img-src 'self'"}
                if link:
                    extra["link"] = link.replace("PORT", str(port))
            raw = body.encode()
            self.send_response(status)
            for name, value in {"content-type": "text/html", "content-length": str(len(raw)), **extra}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(raw)

    server, port = _serve(Handler)
    ARRIVED.clear()
    try:
        obs, arrived = asyncio.run(_observe_named(f"http://site.localhost:{port}{path}"))
    finally:
        server.shutdown()
    return obs, arrived, [r for r in obs.requests if r.host.startswith("t9.test")]


PIXEL = "<img src='http://t9.test:PORT/pixel'>"


@pytest.mark.parametrize("code", LEAVING.values(), ids=LEAVING)
def test_a_host_that_is_told_the_page_is_being_left_stays_a_contact(code):
    """A site that moves the visitor to their language, with the flush its analytics recommend. What
    leaves at that moment reaches the host, and no event for it reaches the page."""
    move = f"<script>{code}; addEventListener('load', () => setTimeout(() => location.replace('/it'), 400))</script>"
    _, arrived, contacts = _visit_with_policy(move + PIXEL)
    assert "/beacon" in arrived and "/pixel" not in arrived, "the premise"
    assert contacts


@pytest.mark.parametrize("how", ["link element", "Link header"])
def test_a_host_the_page_connects_to_ahead_of_use_stays_a_contact(how):
    element = "<link rel='preconnect' href='http://t9.test:PORT'>" if how == "link element" else ""
    header = "" if element else "<http://t9.test:PORT>; rel=preconnect"
    _, _, contacts = _visit_with_policy(element + PIXEL, link=header)
    assert contacts


@pytest.mark.parametrize("path,page", [
    ("/", PIXEL),
    ("/old", PIXEL),
    ("/", "<script>history.pushState({}, '', '/app'); location.hash = 'x'</script>" + PIXEL),
    ("/", "<iframe src='/it'></iframe><link rel='preconnect' href='http://t8.test:PORT'>" + PIXEL),
], ids=["plain", "after a redirect of the server", "single-page application", "with a frame and another preconnect"])
def test_an_ordinary_page_keeps_the_benefit(path, page):
    obs, arrived, contacts = _visit_with_policy(page, path=path)
    assert arrived == [] and contacts == []
    assert [r["reason"] for r in obs.refused_requests] == ["csp"]


@pytest.mark.parametrize("address", ["https://[CDN_HOST]", "https://[::1", "http://%zz", "{{ cdn }}", "", "//"])
@pytest.mark.parametrize("how", ["link element", "Link header"])
def test_a_preconnect_nobody_filled_in_costs_nothing(how, address):
    """The browser ignores it and the site works. Reading it emptied the evidence, and the report
    was graded as if the page had asked for nothing."""
    element = f'<link rel="preconnect" href="{address}">' if how == "link element" else ""
    header = "" if element else f"<{address}>; rel=preconnect"
    obs, arrived, contacts = _visit_with_policy(element + "<script src='http://t9.test:PORT/tag'></script>", link=header)
    assert obs.error is None and arrived == ["/tag"]
    assert not [f for f in obs.probe_failures if f.startswith("judged")]
    assert [r.path for r in contacts] == ["/tag"] and len(obs.requests) == 2


def test_the_link_header_is_read_in_linear_time():
    from types import SimpleNamespace

    from scanprivacy.observe.browser import _preconnected

    class Page:
        async def evaluate(self, code):
            return []

    for header in ("<" * 400_000, "<a>,preconnect" * 30_000, ", " * 200_000):
        obs = SimpleNamespace(response_headers={"link": header}, final_url="https://a.test/", probe_failed=lambda *a: None)
        started = time.perf_counter()
        asyncio.run(_preconnected(Page(), obs))
        assert time.perf_counter() - started < 1


def test_whatever_fails_while_judging_the_requests_seen_are_kept(monkeypatch):
    from scanprivacy.observe import browser as module

    def boom(*args, **kwargs):
        raise RuntimeError("anything")

    monkeypatch.setattr(module, "_preconnected", boom)
    obs, third, _ = _observe(ASSETS, {"content-security-policy": STRICT})
    assert obs.error is None and len(third) == 3, "as without the wire: every failure is a contact"
    assert obs.refused_requests == [] and "judged: RuntimeError" in obs.probe_failures


def test_judging_that_never_ends_costs_seconds_and_not_the_evidence(monkeypatch):
    from scanprivacy.observe import browser as module

    async def forever(*args):
        await asyncio.sleep(60)

    monkeypatch.setattr(module, "_JUDGE_TIMEOUT_S", 0.3)
    monkeypatch.setattr(module, "_preconnected", forever)
    obs, third, _ = _observe(ASSETS, {"content-security-policy": STRICT})
    assert len(third) == 3 and "judged: TimeoutError" in obs.probe_failures


# --- the limit on recorded requests

def _made(host, depth=0):
    from scanprivacy.observe.browser import Request

    return Request(f"https://{host}/", host, "GET", "/", 200, None, "script", frame_depth=depth)


def test_the_limit_never_drops_a_recipient():
    from scanprivacy.observe.browser import _capped

    many = [_made("site.test")] * 10 + [_made("late.test", 1), _made("late.test"), _made("late.test"), _made("last.test")]
    kept = _capped(many, 5, lambda r: True)
    assert [(r.host, r.frame_depth) for r in kept] == [("site.test", 0)] * 5 + [("late.test", 1), ("late.test", 0), ("last.test", 0)]
    assert len(_capped([_made(f"h{n}.test") for n in range(100)], 5, lambda r: True)) == 10, "bounded"
    assert _capped(many[:3], 5, lambda r: False) == many[:3], "below the limit nothing is asked"
    assert [r.host for r in _capped(many, 5, lambda r: r.host == "last.test")] == ["site.test"] * 5 + ["last.test"]


GALLERY = "".join(f"<img src='/own{n}'>" for n in range(12))
LATE = "<script>setTimeout(() => {{ const s = document.createElement('script'); s.src = '{}'; document.body.append(s) }}, 1200)</script>"
FEW = replace(QUICK, max_subresources=8)  # the gallery alone fills the limit


@pytest.mark.parametrize("through", ["guard", "guard and proxy"])
def test_past_the_limit_a_late_tag_the_policy_refuses_is_not_a_recipient_guarded(through):
    """An ordinary gallery with a tag its policy does not list: naming the host claimed a transfer
    the browser had refused to make."""
    obs, contacts = _guarded(GALLERY + LATE.format("OTHER/script"), through, {"content-security-policy": "default-src 'self' 'unsafe-inline'"}, settings=FEW)
    assert ARRIVED == [] and len(obs.requests) == 8, "the premise"
    assert contacts == []


@pytest.mark.parametrize("through", ["guard", "guard and proxy"])
def test_past_the_limit_a_late_tag_that_is_sent_is_a_recipient_guarded(through):
    _, contacts = _guarded(GALLERY + LATE.format("OTHER/script"), through, settings=FEW)
    assert ARRIVED == ["/script"] and [r.path for r in contacts] == ["/script"]


def _gallery_with_worker(refuse: bool):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802
            kind, body = "text/html", GALLERY + LATE.format(f"http://127.0.0.1:{other_port}/script")
            if self.path == "/sw.js":
                kind, body = "application/javascript", "self.addEventListener('install', () => self.skipWaiting())"
            elif self.path != "/":
                kind, body = "image/png", "x"
            else:
                body += "<script>navigator.serviceWorker.register('/sw.js')</script>"
            raw = body.encode()
            self.send_response(200)
            self.send_header("content-type", kind)
            if refuse:
                self.send_header("content-security-policy", "default-src 'self' 'unsafe-inline'")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    other, other_port = _serve(_Other)
    site, site_port = _serve(Handler)
    ARRIVED.clear()
    try:
        obs = asyncio.run(observe(f"http://localhost:{site_port}/", FEW))
    finally:
        other.shutdown()
        site.shutdown()
    return [r for r in obs.requests if r.host.startswith("127.0.0.1")]


def test_past_the_limit_a_late_tag_the_policy_refuses_is_not_a_recipient_with_a_worker():
    contacts = _gallery_with_worker(refuse=True)
    assert ARRIVED == [] and contacts == []


def test_past_the_limit_a_late_tag_that_is_sent_is_a_recipient_with_a_worker():
    contacts = _gallery_with_worker(refuse=False)
    assert ARRIVED == ["/script"] and [r.path for r in contacts] == ["/script"]


def test_past_the_limit_a_name_that_does_not_resolve_is_not_a_recipient():
    obs, _, _ = _observe(GALLERY + LATE.format("http://expired.invalid/script"), {}, FEW)
    assert not [r for r in obs.requests if r.host == "expired.invalid"]


def test_past_the_limit_a_request_seen_leaving_is_a_recipient_though_it_failed():
    _, third, arrived = _observe(GALLERY + LATE.format("OTHER/slow"), {}, FEW)
    assert arrived == ["/slow"] and [(r.path, r.failed) for r in third] == [("/slow", True)]


def test_past_the_limit_the_result_does_not_depend_on_how_slow_an_address_is(monkeypatch):
    """The rule before this one counted answers whose address had arrived, and named a dead host in
    some runs and not in others."""
    from playwright.async_api import Response

    real = Response.server_addr

    async def slow(self):
        await asyncio.sleep(30)
        return await real(self)

    monkeypatch.setattr(Response, "server_addr", slow)
    obs, _, _ = _observe(GALLERY + LATE.format("http://expired.invalid/script"), {}, FEW)
    assert len(obs.requests) == 8 and not [r for r in obs.requests if r.host == "expired.invalid"]


@pytest.mark.parametrize("answer", ["without CORS headers", "connection closed"])
def test_past_the_limit_a_request_a_worker_passed_on_is_a_recipient_though_it_failed(answer):
    """The worker sends it, so this session cannot see it leave, and the page only sees a failure."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802
            host, port = self.headers["host"].split(":")[0], self.server.server_port
            kind, body = "image/png", b"x"
            if host == "t9.test":
                ARRIVED.append(self.path)
                if answer == "connection closed":
                    self.close_connection = True
                    return
            elif self.path == "/sw.js":
                kind, body = "application/javascript", WORKER.encode()
            elif self.path == "/":
                ask = f"setTimeout(() => fetch('http://t9.test:{port}/api').catch(() => 0), 600)"
                kind, body = "text/html", (
                    GALLERY + "<script>navigator.serviceWorker.register('/sw.js').then(() => 0);"
                    f"navigator.serviceWorker.addEventListener('controllerchange', () => {ask})</script>"
                ).encode()
            self.send_response(200)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server, port = _serve(Handler)
    ARRIVED.clear()
    try:
        obs, arrived = asyncio.run(_observe_named(f"http://site.localhost:{port}/", FEW))
    finally:
        server.shutdown()
    assert "/api" in arrived, "the premise"
    assert [r for r in obs.requests if r.host.startswith("t9.test")]


def test_past_the_limit_a_failure_in_a_frame_of_another_site_is_a_recipient():
    """Its process is not seen from here, and the host may well have received the request."""
    frame = "<script>fetch('http://t9.test:PORT/api').catch(() => 0)</script>"  # received, then refused by CORS

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802
            host, port = self.headers["host"].split(":")[0], self.server.server_port
            body, kind = b"x", "image/png"
            if host == "t9.test":
                ARRIVED.append(self.path)
            elif host == "t1.test":
                body, kind = frame.replace("PORT", str(port)).encode(), "text/html"
            elif self.path == "/":
                late = f"<script>setTimeout(() => {{ const f = document.createElement('iframe'); f.src = 'http://t1.test:{port}/frame'; document.body.append(f) }}, 900)</script>"
                body, kind = (GALLERY + late).encode(), "text/html"
            self.send_response(200)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server, port = _serve(Handler)
    ARRIVED.clear()
    try:
        obs, arrived = asyncio.run(_observe_named(f"http://site.localhost:{port}/", FEW))
    finally:
        server.shutdown()
    assert arrived == ["/api"], "the premise"
    assert [r.failed for r in obs.requests if r.host.startswith("t9.test")] == [True]


def test_a_recipient_asked_for_after_the_limit_is_in_the_report():
    small = replace(QUICK, max_subresources=3)
    body = "".join(f"<img src='/own{n}'>" for n in range(8)) + "<script>setTimeout(() => { new Image().src = 'OTHER/img' }, 800)</script>"
    obs, third, arrived = _observe(body, {}, small)
    assert arrived == ["/img"]
    assert [r.path for r in third] == ["/img"] and len(obs.requests) == 4


def test_a_recipient_on_a_page_with_very_many_requests_is_in_the_report():
    """Its answer came first, and was recorded last, after a round trip for its address."""
    body = "<script>for (let i = 0; i < 600; i++) fetch('/n' + i).catch(() => 0)</script><img src='OTHER/img'>"
    obs, third, arrived = _observe(body, {})
    assert arrived == ["/img"]
    assert [r.path for r in third] == ["/img"] and third[0].status == 200
    assert len(obs.requests) <= 2 * DEFAULTS.max_subresources


def test_the_address_of_an_answer_is_recorded():
    _, third, _ = _observe("<img src='OTHER/img'>", {})
    assert [r.peer_ip for r in third] == ["127.0.0.1"]


# --- behind the request guard or the egress proxy (the API) nothing is read as "never sent"

async def _observe_guarded(url: str, through: str, seconds: float, settings=QUICK):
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
                context = await new_context(browser, settings=replace(settings, guard_requests=True))
            else:
                context = await new_context(browser)
                await RequestGuard(check=policy).install(context)
            return await observe_in_context(context, url, settings)
        finally:
            await browser.close()
            if proxy:
                await proxy.stop()


def _guarded(body: str, through: str, headers: dict[str, str] | None = None, seconds: float = 0, settings=QUICK):
    other, other_port = _serve(_Other)
    site, site_port = _serve(_site(body.replace("OTHER", f"http://b.test:{other_port}"), headers or {}))
    ARRIVED.clear()
    try:
        obs = asyncio.run(_observe_guarded(f"http://a.test:{site_port}/", through, seconds, settings))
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
