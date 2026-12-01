"""What the network stack says left the browser.

A request is announced before it is sent. It can then be refused (a Content-Security-Policy, mixed
content), kept in a queue for the whole visit on a slow page, or be held by a service worker: in all
three nothing reaches the other host, and a report that lists it names a company that received
nothing. The headers leaving are a separate event of the DevTools protocol, and that event is what
this class records.

It answers only for what it can see, which is the page and the frames that share its process. A
service worker, a shared worker, a popup or a prerendered page send on targets of their own, so a
request that looks refused here may have left there: once any of them exists, nothing can be said
to have never left, and the caller keeps the reading it has. A worker of the page keeps the refusals
too. The same when anything here fails.
"""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlsplit, urlunsplit

TIMEOUT_S = 5.0
_ENABLE = {"maxTotalBufferSize": 1024, "maxResourceBufferSize": 1024}  # headers only, no bodies
# Targets whose traffic is the page's own, as seen from this session or reported by the page's events.
_OWN = frozenset({"iframe", "worker", "tab", "browser", "webview"})


def host_of(url: str) -> str:
    return urlsplit(url).netloc.rpartition("@")[2].lower()


def _bare(url: str) -> str:
    """The address as it is sent: without the fragment, the user name and the password."""
    return urlunsplit(urlsplit(url)._replace(fragment="", netloc=host_of(url)))


class Wire:
    def __init__(self) -> None:
        self._session: Any = None
        self._announced: dict[str, set[str]] = {}  # address -> ids of the requests for it
        self._left: dict[str, set[str]] = {}  # request id -> hosts its headers were sent to
        self._sockets: set[str] = set()  # hosts asked for a WebSocket, which is not a request
        self._target: str | None = None
        self._group: str | None = None
        self._unseen = False
        self._worker = False
        self._documents: set[str] = set()  # requests for the page itself; a redirect keeps its id
        self._settled = False

    async def attach(self, context: Any, page: Any) -> "Wire":
        await asyncio.wait_for(self._attach(context, page), TIMEOUT_S)
        return self

    async def _attach(self, context: Any, page: Any) -> None:
        self._session = await context.new_cdp_session(page)
        info = (await self._session.send("Target.getTargetInfo"))["targetInfo"]
        self._target, self._group = info["targetId"], info.get("browserContextId")
        self._session.on("Network.requestWillBeSent", self._on_announced)
        self._session.on("Network.requestWillBeSentExtraInfo", self._on_left)
        self._session.on("Network.webSocketCreated", self._on_socket)
        self._session.on("Target.targetCreated", self._on_target)
        await self._session.send("Network.enable", _ENABLE)
        # lists the targets that exist, then every one that comes: one that ends early is not missed
        await self._session.send("Target.setDiscoverTargets", {"discover": True})

    def _on_announced(self, event: dict[str, Any]) -> None:
        url = event["request"]["url"]
        if event.get("type") == "Document" and event.get("frameId") == self._target:
            self._documents.add(event["requestId"])
        if url.startswith(("http:", "https:")):  # a data: address can be megabytes, and goes nowhere
            self._announced.setdefault(_bare(url), set()).add(event["requestId"])

    def _on_left(self, event: dict[str, Any]) -> None:
        headers = {str(k).lower(): str(v) for k, v in (event.get("headers") or {}).items()}
        host = headers.get(":authority") or headers.get("host") or ""
        self._left.setdefault(event["requestId"], set()).add(host.lower())

    def _on_socket(self, event: dict[str, Any]) -> None:
        self._sockets.add(host_of(event.get("url") or ""))

    def _on_target(self, event: dict[str, Any]) -> None:
        info = event.get("targetInfo") or {}
        mine = info.get("browserContextId") == self._group
        if mine and info.get("type") == "worker":
            self._worker = True
        elif mine and info.get("targetId") != self._target and info.get("type") not in _OWN:
            self._unseen = True

    async def settle(self) -> None:
        """Wait for the events already emitted: a command is answered after them."""
        await asyncio.wait_for(self._session.send("Network.enable", _ENABLE), TIMEOUT_S)
        self._settled = True

    def left(self, url: str) -> bool:
        """Whether a request for this address was sent. The host is compared because a chain of
        redirects shares one id, and only some of its hops may have left."""
        host = host_of(url)
        return any(host in self._left.get(request, ()) for request in self._announced.get(_bare(url), ()))

    def never_left(self, url: str) -> bool:
        """Whether nothing can have left for this address: announced here, not sent here, and nothing
        else in the visit could have sent it. Not the opposite of `left`: usually neither is known."""
        seen = self._settled and not self._unseen and _bare(url) in self._announced
        return seen and not self.left(url) and host_of(url) not in self._sockets

    def refusal_stands(self, url: str) -> bool:
        """Whether a request the browser says it refused can be left out of the report. Two things have
        ways out that end in no request seen here, so where either is found the refused host may have
        been reached all the same: a worker of the page (a socket, for one), and a page that moves the
        visitor to another, which is when analytics libraries send what they hold."""
        return not self._worker and len(self._documents) < 2 and self.never_left(url)
