"""What the network stack says left the browser.

A request is announced before it is sent. It can then be refused (a Content-Security-Policy, mixed
content), kept in a queue for the whole visit on a slow page, or be held by a service worker: in all
three nothing reaches the other host, and a report that lists it names a company that received
nothing. The headers leaving are a separate event of the DevTools protocol, and that event is what
this class records.

It only ever answers for what it saw. Frames of another site run in processes of their own, which a
page session does not see: about those it says nothing, and the caller keeps the reading it has.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit, urlunsplit


def _bare(url: str) -> str:
    return urlunsplit(urlsplit(url)._replace(fragment=""))


class Wire:
    def __init__(self) -> None:
        self._session: Any = None
        self._announced: dict[str, set[str]] = {}  # address -> ids of the requests for it
        self._left: dict[str, set[str]] = {}  # request id -> hosts its headers were sent to

    async def attach(self, context: Any, page: Any) -> "Wire":
        self._session = await context.new_cdp_session(page)
        self._session.on("Network.requestWillBeSent", self._on_announced)
        self._session.on("Network.requestWillBeSentExtraInfo", self._on_left)
        # no response bodies: this session only listens to headers
        await self._session.send("Network.enable", {"maxTotalBufferSize": 1024, "maxResourceBufferSize": 1024})
        return self

    def _on_announced(self, event: dict[str, Any]) -> None:
        url = event["request"]["url"]
        if url.startswith(("http:", "https:")):  # a data: address can be megabytes, and goes nowhere
            self._announced.setdefault(_bare(url), set()).add(event["requestId"])

    def _on_left(self, event: dict[str, Any]) -> None:
        headers = {str(k).lower(): str(v) for k, v in (event.get("headers") or {}).items()}
        host = headers.get(":authority") or headers.get("host") or ""
        self._left.setdefault(event["requestId"], set()).add(host.lower())

    async def settle(self) -> None:
        """Wait for the events already emitted: a command is answered after them."""
        await self._session.send("Network.enable", {"maxTotalBufferSize": 1024, "maxResourceBufferSize": 1024})

    def saw(self, url: str) -> bool:
        """Whether this request was announced on a session that also reports what leaves."""
        return _bare(url) in self._announced

    def left(self, url: str) -> bool:
        """Whether a request for this address was sent. The host is compared because a chain of
        redirects shares one id, and only some of its hops may have left."""
        host = urlsplit(url).netloc.rpartition("@")[2].lower()
        return any(host in self._left.get(request, ()) for request in self._announced.get(_bare(url), ()))
