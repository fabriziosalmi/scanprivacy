"""Passive first-visit observation with headless Chromium.

What an ordinary visitor's browser does when the page opens, and nothing else:
no clicks, no submits, no authentication, no consent given or refused. Every
piece of evidence below is what the site itself chose to do to a visitor who
has not yet expressed anything.
"""

from __future__ import annotations

import asyncio
import re
import time
from html.parser import HTMLParser
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from typing import Any
from urllib.parse import urljoin, urlsplit

from playwright.async_api import Browser, Page, Response, async_playwright

from ..config import DEFAULTS, UA, Settings
from .guard import RequestGuard, blocked_requests, egress_of, is_guarded
from .wire import Wire, host_of

# Link text / href patterns for the documents that carry legal obligations.
# Italian first (primary market), then EN/DE/FR/ES so the engine generalises.
LEGAL_LINK_PATTERNS: dict[str, re.Pattern[str]] = {
    "privacy": re.compile(
        r"\b(privacy|informativa|datenschutz|confidentialit|privacidad|"
        r"protezione\s+dei\s+dati|data\s+protection)\b",
        re.I,
    ),
    "cookie": re.compile(r"\bcookies?\b", re.I),
    "terms": re.compile(
        r"note\s*legali|termini|condizioni\s+d.?uso|terms|impressum|legal\s+notice|"
        r"mentions\s+l[ée]gales|aviso\s+legal",
        re.I,
    ),
    "accessibility": re.compile(r"accessibilit[àa]|accessibility|barrierefreiheit", re.I),
    "dpo": re.compile(r"\bdpo\b|responsabile\s+.*protezione\s+.*dati|data\s+protection\s+officer", re.I),
}

# Consent management platforms and generic banner markers. Presence of a CMP
# changes the legal reading of a pre-consent tracker: the site knows it needs
# consent and loaded the tracker anyway.
CMP_MARKERS: dict[str, re.Pattern[str]] = {
    # the consent product only: iubenda also hosts notices, and a link to one collects no consent
    "iubenda": re.compile(r"iubenda[_-]cs|(?:cs|embeds)\.iubenda\.com|_iub\.csConfiguration|_iub\s*\[?.{0,12}csConfiguration", re.I),
    "cookiebot": re.compile(r"cookiebot|usercentrics", re.I),
    "onetrust": re.compile(r"onetrust|cookielaw\.org|optanon", re.I),
    "cookieyes": re.compile(r"cookieyes", re.I),
    "complianz": re.compile(r"complianz|cmplz", re.I),
    "borlabs": re.compile(r"borlabs", re.I),
    "klaro": re.compile(r"klaro", re.I),
    "tarteaucitron": re.compile(r"tarteaucitron", re.I),
    "cookie-notice": re.compile(r"cookie-notice|cookie-law-info|cookieconsent", re.I),
    "quantcast": re.compile(r"quantcast|choice\.consensu\.org", re.I),
    "termly": re.compile(r"termly", re.I),
    "axeptio": re.compile(r"axeptio", re.I),
    # Widely deployed self-hosted banners. Missing one of these does not
    # understate a site; it overstates it: the engine would report "no
    # mechanism to collect consent" about a site that has a banner, which is
    # both wrong and the kind of error a supplier rightly throws back.
    "cookiealert": re.compile(r"mod_cookiealert|cookiecuttr", re.I),
    "cookie-consent-js": re.compile(r"cookieconsent\.min\.js|cookieconsent\.js|osano", re.I),
    "eu-cookie-law": re.compile(r"eu[-_]cookie[-_]law|cookie[-_]law[-_]info", re.I),
    "moove-gdpr": re.compile(r"moove[_-]gdpr", re.I),
    "gdpr-cookie-compliance": re.compile(r"gdpr[-_]cookie[-_]compliance", re.I),
    "civic-cookie-control": re.compile(r"cookiecontrol|civiccomputing", re.I),
    "didomi": re.compile(r"didomi", re.I),
    "sourcepoint": re.compile(r"sourcepoint|sp-prod\.net", re.I),
}

OWN_BANNER = "cookie banner"

# AI transparency markers (EU AI Act Art. 50: content generated or manipulated
# by AI must be disclosed to the user). Deterministic surface signals only.
AI_MARKERS: dict[str, re.Pattern[str]] = {
    "ai-meta-disclosure": re.compile(
        r'<meta[^>]+name=["\'](?:ai-generated|ai-disclosure|generator-ai)["\']', re.I
    ),
    "ai-chat-widget": re.compile(r"chatbot|ai-assistant|openai|anthropic|dialogflow|chatbase|voiceflow|botpress", re.I),
    "ai-generated-badge": re.compile(r"generato\s+con\s+(?:l.?)?(?:ia|ai)|ai[- ]generated|generated\s+by\s+ai", re.I),
}


# A component, not a mention. The rule built on `ai-chat-widget` says the page *contains* a
# conversational system, so the evidence has to be something the page loads or builds: a script or
# frame from such a service, an element named as one, a custom element of one. The words in an
# article, a code sample or a link to a vendor are prose, and matching them made every page that
# talks about chatbots appear to run one.
_LOADS_CODE = {"script", "iframe", "embed", "object"}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
# an id or class counts when it *starts* with the name: `tag-openai` on a blog post is a topic
_COMPONENT_NAME = re.compile(
    r"(?:chatbot|ai-assistant|dialogflow|df-messenger|chatbase|voiceflow|botpress)"
    r"(?:$|[-_](?:widget|container|button|bubble|window|root|frame|iframe|launcher|toggle|messenger|chat|box|id|key)\b)",
    re.I,
)
# a site built by a framework names its own bundles after its pages: `app/blog/chatbot-guide/page-1a2b.js`
_OWN_BUNDLE = re.compile(r"/_next/|/_nuxt/|/_astro/|/chunks?/|/(?:blog|news|articoli|posts?)/", re.I)


class _Components(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        pattern = AI_MARKERS["ai-chat-widget"]
        loaded = values.get("src") or values.get("data") or ""
        if tag in _LOADS_CODE and pattern.search(loaded) and not _OWN_BUNDLE.search(loaded):
            self.found = True
        elif "-" in tag and pattern.search(tag):
            self.found = True
        elif tag not in _HEADINGS:  # a heading's id is its own text
            names = [values.get("id", ""), *values.get("class", "").split()]
            if any(_COMPONENT_NAME.match(n) for n in names):
                self.found = True
            elif any(name.startswith("data-") and _COMPONENT_NAME.match(name[5:]) for name in values):
                self.found = True


_NOT_CODE = re.compile(r"json|template|text/plain", re.I)
_TAXONOMY = re.compile(r"^(?:tag|category|post|topic|page)-", re.I)


class _ConsentMarkup(HTMLParser):
    """What a page loads or builds, as opposed to what it says: an article about a consent platform,
    and a link to a notice hosted by one, are not a mechanism to collect consent."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._in_code = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if tag == "script":
            self._in_code = not _NOT_CODE.search(values.get("type", ""))
        if tag in _LOADS_CODE:
            self.parts += [values.get("src", ""), values.get("data", "")]
        elif tag == "link" and re.search(r"stylesheet|preload", values.get("rel", ""), re.I):
            self.parts.append(values.get("href", ""))
        if tag not in _HEADINGS and tag not in ("a", "article", "body"):
            self.parts.append(values.get("id", ""))
            self.parts += [c for c in values.get("class", "").split() if not _TAXONOMY.match(c)]
            self.parts += [name for name in values if name.startswith("data-")]

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._in_code = False

    def handle_data(self, data: str) -> None:
        if self._in_code:
            self.parts.append(data)


def consent_markers_of(html: str, loaded: list[str] | None = None) -> list[str]:
    """The consent platforms a page runs. `loaded` is the address of every script and style it requested."""
    parser = _ConsentMarkup()
    parser.feed(html)
    parser.close()
    seen = "\n".join([*parser.parts, *(loaded or [])])
    return sorted(name for name, pattern in CMP_MARKERS.items() if pattern.search(seen))


# A banner the site wrote itself. It counts only if it is an element named for cookies or consent that
# offers a button to accept: a bar that only informs collects nothing.
_OWN_BANNER_JS = """() => {
  const named = /(^|[-_ ])(cookies?|consent|gdpr)([-_ ]|$)|cookie-?(banner|bar|consent|popup|modal|notice)/i;
  const accept = /^\\W*(accett|acconsent|consent|accept|agree|allow|i agree|ok\\b|ho capito|akzept|zustimm|accepter|aceptar)/i;
  for (const el of document.querySelectorAll('[id],[class]')) {
    if (/^(HTML|BODY|SCRIPT|STYLE|A|ARTICLE)$/.test(el.tagName)) continue;
    if (!named.test(el.id + ' ' + (el.getAttribute('class') || ''))) continue;
    for (const b of el.querySelectorAll('button,[role=button],input[type=button],input[type=submit],a')) {
      if (accept.test((b.innerText || b.value || '').trim())) return true;
    }
  }
  return false;
}"""


def ai_markers_of(html: str) -> list[str]:
    """The AI markers a rendered page carries. Disclosures are read from the whole document; the
    chat component only from what the page loads or builds."""
    parser = _Components()
    parser.feed(html)
    parser.close()
    found = [name for name, pattern in AI_MARKERS.items() if name != "ai-chat-widget" and pattern.search(html)]
    if parser.found:
        found.append("ai-chat-widget")
    return sorted(found)


class BrowserUnavailable(RuntimeError):
    """Chromium is not installed, or could not start.

    Installing the package installs the Playwright library, not the browser it
    drives. Those are separate steps, and nothing in `pip install` says so, so
    the first command a new user runs fails, and without this it fails as a
    twenty-line traceback ending in someone else's error class. The remedy is
    one line; the message has to be one line too.
    """


# Why Chromium reports a request it refused to send: the page's own Content-Security-Policy, or
# mixed-content blocking. Other failures stay evidence: with a refused answer (CORS,
# X-Frame-Options, frame-ancestors) or a network error the browser did try.
NEVER_SENT = frozenset({"csp", "mixed-content"})


def _capped(requests: list[Request], limit: int, recipient: Callable[[Request], bool]) -> list[Request]:
    """The first `limit` requests, and after them the first of every other host that is a recipient: a
    page that asks for many files must not push one out of the report. What failed after the limit is
    not one, unless it left or that cannot be told. Nothing here depends on timing. A host reached by the page and by a document it embeds
    counts as two, because the report treats them differently. Bounded at twice the limit."""
    kept = requests[:limit]
    known = {(r.host, r.frame_depth > 0) for r in kept}
    for request in requests[limit:]:
        key = (request.host, request.frame_depth > 0)
        if key not in known and len(kept) < 2 * limit and recipient(request):
            known.add(key)
            kept.append(request)
    return kept


_LINK_HEADER_MAX = 8192
_JUDGE_TIMEOUT_S = 15.0


async def _preconnected(page: Page, obs: Observation) -> list[str]:
    """Addresses the page asks the browser to connect to ahead of use. No policy applies to that, and
    the connection alone gives the host the visitor's address."""
    header = obs.response_headers.get("link", "")[:_LINK_HEADER_MAX]
    found = [part[part.find("<") + 1 : part.find(">")] for part in header.split(",") if "preconnect" in part.lower() and "<" in part]
    try:
        found += await page.evaluate("() => [...document.querySelectorAll('link[rel~=\"preconnect\" i]')].map(l => l.href)")
    except Exception as exc:
        obs.probe_failed("preconnect", exc)
    out = []
    for address in found:
        try:
            out.append(urljoin(obs.final_url, address))
        except ValueError:  # a template nobody filled in: the browser connects to nothing for it
            continue
    return out


async def launch_browser(playwright, **kwargs):
    """Start Chromium, or explain what to do about it.

    Every launch in this package goes through here. Three call sites each
    catching their own version of this is three chances to phrase it badly.
    """
    from playwright.async_api import Error as PlaywrightError

    try:
        return await playwright.chromium.launch(headless=True, **kwargs)
    except PlaywrightError as exc:
        message = str(exc)
        if "playwright install" in message or "Executable doesn't exist" in message:
            raise BrowserUnavailable(
                "the Chromium build this engine drives is not installed.\n"
                "  scanprivacy install-browser\n"
                "Installing the package installs the driver, not the browser."
            ) from exc
        raise BrowserUnavailable(f"Chromium could not start: {message.splitlines()[0]}") from exc


@dataclass(slots=True)
class Request:
    url: str
    host: str
    method: str
    path: str
    status: int | None
    content_type: str | None
    resource_type: str
    failed: bool = False
    peer_ip: str | None = None
    """The address the browser actually connected to.

    Resolving a name before the fetch cannot settle where the fetch went: the
    record may change between the two, and a redirect moves the target after
    the check entirely. This is the observed answer rather than the predicted
    one, and it is what the API validates against."""
    t_ms: int | None = None
    """Milliseconds since navigation start. Makes the evidence checkable: a
    request at t=180ms cannot have followed a consent the user never gave."""
    frame_depth: int = 0
    """0 when the page itself issued the request, 1 inside a frame the page
    embeds, 2 inside a frame that frame embeds, and so on.

    A site is answerable for choosing to embed YouTube. It is not answerable for
    the fonts YouTube then loads inside its own player, which it cannot see,
    configure or prevent. Attributing those to the site produces findings whose
    owner has no way to act on them, and, on the site that exposed this, said
    the operator had chosen Google Fonts when its own CSP said `font-src
    'self'`."""
    frame_url: str | None = None
    """URL of the outermost embedded document in the chain: the frame the page
    itself put there. `None` when the page issued the request directly."""


@dataclass(slots=True)
class CookieSet:
    name: str
    domain: str
    path: str
    secure: bool
    http_only: bool
    same_site: str | None
    expires: float | None
    session: bool


@dataclass(slots=True)
class StorageEntry:
    kind: str  # localStorage | sessionStorage | indexedDB | serviceWorker | cacheStorage
    key: str
    size: int


@dataclass(slots=True)
class LegalLink:
    kind: str
    text: str
    href: str


@dataclass(slots=True)
class FormInfo:
    action: str
    action_host: str
    method: str
    fields: list[str]
    has_privacy_checkbox: bool
    has_password: bool = False
    """A password field is the strongest signal a form carries credentials. It
    is read from the DOM and never filled: the engine submits nothing, ever."""
    page_url: str = ""
    page_scheme: str = "https"


@dataclass(slots=True)
class Observation:
    url: str
    final_url: str
    load_ok: bool
    status: int | None
    error: str | None = None
    title: str | None = None
    lang: str | None = None
    generator_meta: str | None = None
    meta_csp: str | None = None
    """`<meta http-equiv="Content-Security-Policy">`. On hosting that does not
    let anyone set response headers (GitHub Pages, most static hosts), this is
    the only lever there is. Reading only the header would report a site as
    unprotected while its actual protection sits two lines above."""
    meta_referrer: str | None = None
    response_headers: dict[str, str] = field(default_factory=dict)
    requests: list[Request] = field(default_factory=list)
    cookies: list[CookieSet] = field(default_factory=list)
    storage: list[StorageEntry] = field(default_factory=list)
    legal_links: list[LegalLink] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    """Every same-document anchor target, resolved. Feeds page selection; the
    engine follows links from the entry page only, never from page to page."""
    forms: list[FormInfo] = field(default_factory=list)
    iframes: list[str] = field(default_factory=list)
    cmp_detected: list[str] = field(default_factory=list)
    tcf_api_present: bool | None = None
    """True, False, or *not established*. Three states rather than two, because
    a probe that threw used to be recorded as `False`, an error turned into
    evidence that the site has no consent framework."""
    ai_markers: list[str] = field(default_factory=list)
    html_len: int = 0
    html: str = field(default="", repr=False)
    refused_requests: list[dict[str, str]] = field(default_factory=list)
    """Requests the page asks for and the browser never sends, with the reason (`csp`,
    `mixed-content`). Kept as evidence, and not counted as contacts."""
    blocked_requests: list[dict[str, str]] = field(default_factory=list)
    """Requests the context refused to send because their host did not resolve to
    public addresses only. Empty unless `Settings.guard_requests` is on."""
    probe_failures: list[str] = field(default_factory=list)
    """Which reads of the page did not complete, and why.

    An observation engine that silently substitutes an empty list for a failed
    read reports an absence it never witnessed. The failures are kept so the
    verdict and the report can say the observation was partial instead of
    presenting it as complete."""

    def probe_failed(self, probe: str, exc: BaseException) -> None:
        self.probe_failures.append(f"{probe}: {type(exc).__name__}")

    @property
    def host(self) -> str:
        return urlsplit(self.final_url or self.url).netloc

    def refuse_error_answer(self) -> None:
        """An error page is not the site.

        A firewall's 403 or a server's 500 loads, renders and has headers, so the rules
        read it as the site and reported what it lacks: "no privacy notice", certain and
        critical, about a site nobody had seen. For the page the verdict rests on, an
        error status means the site was not observed. The evidence is kept as recorded.
        """
        if self.load_ok and self.status is not None and self.status >= 400:
            self.load_ok = False
            self.error = f"HTTP {self.status}"


_MS_PER_SECOND = 1000

_STORAGE_JS = """() => {
  const out = [];
  const grab = (store, kind) => {
    try {
      for (let i = 0; i < store.length; i++) {
        const k = store.key(i);
        let v = '';
        try { v = store.getItem(k) || ''; } catch (e) { v = ''; }
        out.push({ kind, key: k, size: v.length });
      }
    } catch (e) { /* storage blocked by the page's own policy */ }
  };
  grab(window.localStorage, 'localStorage');
  grab(window.sessionStorage, 'sessionStorage');
  return out;
}"""

_IDB_JS = """async () => {
  try {
    if (!indexedDB.databases) return [];
    const dbs = await indexedDB.databases();
    return dbs.map(d => d.name).filter(Boolean);
  } catch (e) { return []; }
}"""

# Storage on the visitor's device that is neither a cookie nor web storage: a service worker and the
# caches it fills are written on a first visit like the rest, and were not listed. The probes let an
# exception through on purpose: an empty list and an unreadable one must not look the same.
_CACHES_JS = """async () => self.caches ? await caches.keys() : []"""

_WORKERS_JS = """async () => navigator.serviceWorker
  ? (await navigator.serviceWorker.getRegistrations()).map(r => new URL(r.scope).pathname)
  : []"""

_FORMS_JS = """() => {
  return Array.from(document.querySelectorAll('form')).slice(0, 500).map(f => ({
    action: f.getAttribute('action') || '',
    method: (f.getAttribute('method') || 'get').toLowerCase(),
    fields: Array.from(f.querySelectorAll('input,select,textarea')).slice(0, 40)
      .map(i => (i.getAttribute('type') || i.tagName.toLowerCase()) + ':' + (i.getAttribute('name') || '')),
    hasPrivacyCheckbox: !!f.querySelector('input[type=checkbox]') &&
      /privacy|informativa|consenso|consent|gdpr/i.test(f.innerHTML),
    hasPassword: !!f.querySelector('input[type=password]')
  }));
}"""


async def new_context(
    browser: Browser, user_agent: str | None = None, settings: Settings | None = None
):
    """A browsing context with no stored state: every scan is a first visit.

    When `settings.guard_requests` is set, every request the context makes is
    vetted before it is sent; see `observe/guard.py`.
    """
    context = await browser.new_context(
        user_agent=user_agent or UA,
        locale="it-IT",
        ignore_https_errors=False,
    )
    if settings is not None and settings.guard_requests:
        egress = getattr(browser, "_scanprivacy_egress", None)
        # One policy: the request guard judges with the same rule the proxy does.
        await (RequestGuard(check=egress.policy) if egress is not None else RequestGuard()).install(context)
        context._scanprivacy_egress = egress
    return context


async def observe_url(
    browser: Browser,
    url: str,
    settings: Settings = DEFAULTS,
    user_agent: str | None = None,
) -> Observation:
    """Load `url` in a clean context and return everything observed."""
    context = await new_context(browser, user_agent, settings)
    try:
        return await observe_in_context(context, url, settings)
    finally:
        await context.close()


async def observe_in_context(context, url: str, settings: Settings = DEFAULTS) -> Observation:
    """Observe `url` inside a context the caller owns.

    Separated from `observe_url` because the consent pass has to keep the same
    context across the refusal and the reload: a choice that does not persist is
    not a choice, and re-observing in a fresh context would measure nothing.
    """
    page: Page = await context.new_page()

    requests: list[Request] = []
    refused: list[dict[str, str]] = []
    # Requests with no outcome yet, and when they were announced. One that ends the visit without
    # an outcome may have been sent: still in flight, or answered with a redirect whose target the
    # browser refused (Chromium reports the refusal of the target only). The wire says which.
    unanswered: dict[Any, int] = {}
    # Failures that claim nothing was sent, judged at the end: the wire's events and the page's
    # arrive on different sessions, in no fixed order.
    refusals: list[tuple[Any, int]] = []
    attempts: set[int] = set()  # failures that are not the browser's own refusal
    # Behind the guard or the proxy a request is held before it leaves, and the refusal of a
    # redirect's target is reported against the host that answered: there, and wherever the wire was
    # not seen, every failure stays a contact. That can name a host that received nothing and never
    # hides one.
    wire: Wire | None = None
    wire_failure = ""
    guarded = is_guarded(context)
    if not guarded:
        try:
            wire = await Wire().attach(context, page)
        except Exception as exc:
            wire_failure = f"wire: {type(exc).__name__}"
    t0 = time.monotonic()

    # Declared before the recorders that append to it: losing one entry beats
    # losing the visit, but a lost entry is a third party that will not appear
    # in the inventory, and that has to be visible somewhere.
    listener_failures: list[str] = [wire_failure] if wire_failure else []

    def _frame_origin(request: Any) -> tuple[int, str | None]:
        """How deep inside embedded documents this request was made, and which
        document the page itself embedded to get there.

        Walking to the outermost *embedded* frame rather than to the immediate
        parent is deliberate: a chain of nested frames is still one decision the
        site made, and the one the site made is the outermost.

        Failure here degrades to "the page issued it", which is the attribution
        the engine already had, never to a silent drop of the request.
        """
        try:
            frame = request.frame
            chain = []
            while frame is not None and frame.parent_frame is not None:
                chain.append(frame)
                frame = frame.parent_frame
            if not chain:
                return 0, None
            return len(chain), chain[-1].url or None
        except Exception as exc:
            listener_failures.append(f"frame_attribution: {type(exc).__name__}")
            return 0, None

    def _elapsed() -> int:
        return int((time.monotonic() - t0) * _MS_PER_SECOND)

    def _record(
        url_: str,
        method: str,
        rtype: str,
        status: int | None,
        ctype: str | None,
        failed: bool,
        peer: str | None = None,
        frame_depth: int = 0,
        frame_url: str | None = None,
        t_ms: int | None = None,
        into: list[Request] | None = None,
    ) -> Request | None:
        parts = urlsplit(url_)
        if parts.scheme not in ("http", "https"):
            return None
        entry = Request(
            url=url_,
            host=parts.netloc.lower(),
            method=method,
            path=parts.path,
            status=status,
            content_type=ctype,
            resource_type=rtype,
            failed=failed,
            peer_ip=peer,
            t_ms=_elapsed() if t_ms is None else t_ms,
            frame_depth=frame_depth,
            frame_url=frame_url,
        )
        (requests if into is None else into).append(entry)
        return entry

    async def on_response(resp: Response) -> None:
        try:
            # Recorded before anything is awaited. The address takes a round trip to the browser, and
            # on a busy page the answer came after hundreds of later requests: the record then fell
            # past the limit on them, and a recipient that had answered was left out of the report.
            depth, frame_url = _frame_origin(resp.request)
            recorded = _record(
                resp.url,
                resp.request.method,
                resp.request.resource_type,
                resp.status,
                resp.headers.get("content-type"),
                False,
                None,
                depth,
                frame_url,
            )
            unanswered.pop(resp.request, None)
            try:
                egress = egress_of(page.context)
                if egress is not None:
                    # Behind the egress proxy the browser's peer is the proxy
                    # itself; the address that matters is the one it connected to.
                    peer = egress.public_peer(resp.url)
                else:
                    addr = await resp.server_addr()
                    peer = (addr or {}).get("ipAddress")
            except Exception as exc:
                # An address that could not be read is not an address that was
                # public. Say so in the observation instead of dropping it.
                peer = None
                if "server_addr" not in " ".join(listener_failures):
                    listener_failures.append(f"server_addr: {type(exc).__name__}")
            if recorded is not None:
                recorded.peer_ip = peer
        except Exception as exc:  # pragma: no cover (losing one entry beats losing the visit)
            listener_failures.append(f"response_listener: {type(exc).__name__}")

    def on_request_failed(req: Any) -> None:
        # A failed request still proves the browser *tried* to contact the host,
        # and belongs in the evidence. One the browser refused to send does not.
        try:
            unanswered.pop(req, None)
            if req.failure in NEVER_SENT and wire is not None:
                refusals.append((req, _elapsed()))
                return
            depth, frame_url = _frame_origin(req)
            entry = _record(req.url, req.method, req.resource_type, None, None, True, None, depth, frame_url)
            if req.failure not in NEVER_SENT:
                attempts.add(id(entry))
        except Exception as exc:
            listener_failures.append(f"requestfailed_listener: {type(exc).__name__}")

    async def _judged(wire: Wire) -> list[Request]:
        """The contacts, with what the wire says about the requests that had no answer."""
        # before settling: from there to the end nothing may be awaited, or events could come in between
        ahead = await _preconnected(page, obs)
        try:
            await wire.settle()
        except Exception as exc:
            listener_failures.append(f"wire: {type(exc).__name__}")
        kept: list[Request] = []
        unfinished: list[Request] = []
        # A worker of the page, or a frame of another site, may be asking the host that was refused
        # here, and its requests leave unseen: one still open means that this cannot be told.
        pending: set[str] = set()
        for asking in [*unanswered, *sockets, *ahead]:
            try:
                pending.add(host_of(asking if isinstance(asking, str) else asking.url))
            except Exception as exc:  # one odd request must not cost the others
                listener_failures.append(f"pending: {type(exc).__name__}")
        for req, at in refusals:
            try:
                if wire.refusal_stands(req.url) and host_of(req.url) not in pending:
                    entry = {"url": req.url, "reason": req.failure}
                    if entry not in refused and len(refused) < settings.max_subresources:
                        refused.append(entry)
                else:
                    _record(req.url, req.method, req.resource_type, None, None, True, None, *_frame_origin(req), at, kept)
            except Exception as exc:  # one odd request must not cost the others
                listener_failures.append(f"refused: {type(exc).__name__}")
        for req, at in unanswered.items():
            try:
                if wire.left(req.url):
                    _record(req.url, req.method, req.resource_type, None, None, True, None, *_frame_origin(req), at, unfinished)
            except Exception as exc:
                listener_failures.append(f"unanswered: {type(exc).__name__}")
        # Refusals return to the place they happened at, and what was found besides comes last.
        return sorted([*requests, *kept], key=lambda r: r.t_ms or 0) + unfinished

    def _recipient(r: Request) -> bool:
        try:
            if not r.failed or (wire is not None and wire.left(r.url)):
                return True
            return not guarded and id(r) in attempts and (wire is None or not wire.never_left(r.url))
        except Exception as exc:  # an address that cannot be read is not shown to be harmless
            listener_failures.append(f"recipient: {type(exc).__name__}")
            return True

    page.on("request", lambda req: unanswered.setdefault(req, _elapsed()))
    # sockets are not requests; the page reports those of its frames and workers too
    sockets: list[str] = []
    page.on("websocket", lambda socket: sockets.append(socket.url))
    page.on("response", on_response)
    page.on("requestfailed", on_request_failed)

    obs = Observation(url=url, final_url=url, load_ok=False, status=None)
    try:
        main = await page.goto(url, wait_until="domcontentloaded", timeout=settings.nav_timeout_ms)
        await page.wait_for_timeout(settings.wait_after_load_ms)
        obs.load_ok = True
        obs.final_url = page.url
        obs.status = main.status if main else None
        if main is not None:
            obs.response_headers = {k.lower(): v for k, v in main.headers.items()}

        for c in await context.cookies():
            obs.cookies.append(
                CookieSet(
                    name=c.get("name", ""),
                    domain=c.get("domain", ""),
                    path=c.get("path", "/"),
                    secure=bool(c.get("secure")),
                    http_only=bool(c.get("httpOnly")),
                    same_site=c.get("sameSite"),
                    expires=c.get("expires"),
                    session=(c.get("expires") in (-1, None)),
                )
            )

        obs.title = await page.title()
        try:
            obs.lang = await page.eval_on_selector("html", "el => el.lang || null")
        except Exception as exc:
            obs.probe_failed("lang", exc)
            obs.lang = None
        # Every `<meta>` we care about, read in one DOM pass rather than through
        # CSS selectors. An attribute selector with the wrong case-insensitivity
        # syntax throws, and a caught throw is indistinguishable from "the page
        # has no policy": the engine would report an absence it never observed.
        #
        # `generator` used to be read separately with `eval_on_selector`, which
        # raises when nothing matches. Most pages carry no generator meta, so
        # most scans recorded a failed probe and declared the observation
        # partial: the report cried wolf every time, which is how a reader
        # learns to skip the warning that matters. Absence is now observed as
        # absence, which is also why the platform hint works at all.
        obs.meta_csp, obs.meta_referrer, obs.generator_meta = await page.evaluate(
            """() => {
                const pick = (test) => {
                    for (const el of document.querySelectorAll('meta')) {
                        if (test(el) && el.content) return el.content;
                    }
                    return null;
                };
                const named = (n) => pick(el => (el.getAttribute('name') || '').toLowerCase() === n);
                return [
                    pick(el => (el.httpEquiv || '').toLowerCase() === 'content-security-policy'),
                    named('referrer'),
                    named('generator'),
                ];
            }"""
        )

        try:
            for e in await page.evaluate(_STORAGE_JS):
                obs.storage.append(StorageEntry(kind=e["kind"], key=e["key"], size=int(e["size"])))
        except Exception as exc:
            # An empty storage list and an unreadable one look identical to
            # every rule downstream. Say which happened.
            obs.probe_failed("web_storage", exc)
        try:
            for name in await page.evaluate(_IDB_JS):
                obs.storage.append(StorageEntry(kind="indexedDB", key=str(name), size=0))
        except Exception as exc:
            obs.probe_failed("indexed_db", exc)
        for probe, script, kind in (
            ("service_workers", _WORKERS_JS, "serviceWorker"),
            ("cache_storage", _CACHES_JS, "cacheStorage"),
        ):
            try:
                for name in await page.evaluate(script):
                    obs.storage.append(StorageEntry(kind=kind, key=str(name), size=0))
            except Exception as exc:
                obs.probe_failed(probe, exc)

        try:
            obs.tcf_api_present = bool(
                await page.evaluate("() => typeof window.__tcfapi === 'function' || typeof window.__cmp === 'function'")
            )
        except Exception as exc:
            # Not False. A probe that threw establishes nothing about whether
            # the site runs a consent framework.
            obs.probe_failed("tcf_api", exc)
            obs.tcf_api_present = None

        html = await page.content()
        obs.html = html
        obs.html_len = len(html)
        loaded = [r.url for r in obs.requests if r.resource_type in ("script", "stylesheet")]
        obs.cmp_detected = consent_markers_of(html, loaded)
        if not obs.cmp_detected:
            try:
                if await page.evaluate(_OWN_BANNER_JS):
                    obs.cmp_detected = [OWN_BANNER]
            except Exception as exc:
                obs.probe_failed("consent_banner", exc)
        obs.ai_markers = ai_markers_of(html)

        # legally relevant links, deduplicated by (kind, resolved href), and
        # the full link set used to choose which other pages to observe
        # `<base href>` changes what every relative address on the page means
        try:
            base = str(await page.evaluate("() => document.baseURI")) or obs.final_url
        except Exception as exc:
            obs.probe_failed("base_uri", exc)
            base = obs.final_url
        if not base.startswith(("http://", "https://")):
            base = obs.final_url
        seen: set[tuple[str, str]] = set()
        all_links: list[str] = []
        for a in await page.query_selector_all("a[href]"):
            try:
                href = await a.get_attribute("href") or ""
                text = (await a.inner_text() or "").strip()
            except Exception as exc:
                # One unreadable anchor is not the page; keep going, but the
                # link set is then incomplete and page selection depends on it.
                obs.probe_failed("anchor", exc)
                continue
            if not href or href.startswith("javascript:"):
                continue
            resolved = urljoin(base, href)
            if href.startswith("#"):
                resolved = urljoin(obs.final_url, href)
                # Not another page, but it may lead to the notice: a one-page site keeps it
                # in a section of its own ("#privacy").
                if len(href) > 1 and LEGAL_LINK_PATTERNS["privacy"].search(href):
                    if ("privacy", resolved) not in seen:
                        seen.add(("privacy", resolved))
                        obs.legal_links.append(LegalLink(kind="privacy", text=text[:120], href=resolved))
                continue
            if len(all_links) < settings.max_links_recorded and resolved not in all_links:
                all_links.append(resolved)
            for kind, pat in LEGAL_LINK_PATTERNS.items():
                if pat.search(text) or pat.search(href):
                    key = (kind, resolved)
                    if key in seen:
                        continue
                    seen.add(key)
                    obs.legal_links.append(LegalLink(kind=kind, text=text[:120], href=resolved))

        try:
            unique: dict[str, dict[str, Any]] = {}
            for f in await page.evaluate(_FORMS_JS):  # a shop repeats one form for every product
                unique.setdefault(repr((f["action"], f["method"], f["fields"], f.get("hasPassword"))), f)
            for f in list(unique.values())[:100]:
                action = urljoin(base, f["action"]) if f["action"] else obs.final_url
                obs.forms.append(
                    FormInfo(
                        action=action,
                        action_host=urlsplit(action).netloc.lower(),
                        method=f["method"],
                        fields=list(f["fields"]),
                        has_privacy_checkbox=bool(f["hasPrivacyCheckbox"]),
                        has_password=bool(f.get("hasPassword")),
                        page_url=obs.final_url,
                        page_scheme=urlsplit(obs.final_url).scheme or "https",
                    )
                )
        except Exception as exc:
            obs.probe_failed("forms", exc)

        try:
            obs.iframes = [
                urljoin(base, (await fr.get_attribute("src")) or "")
                for fr in await page.query_selector_all("iframe[src]")
            ][:40]
        except Exception as exc:
            obs.probe_failed("iframes", exc)

        obs.links = all_links
        ordered = requests
        if wire is not None:
            try:
                ordered = await asyncio.wait_for(_judged(wire), _JUDGE_TIMEOUT_S)
            except Exception as exc:
                # Whatever went wrong here, the requests that were seen are the evidence: what was set
                # aside goes back among them, and the report is the one without the wire.
                listener_failures.append(f"judged: {type(exc).__name__}")
                refused.clear()
                for req, at in refusals:
                    try:
                        _record(req.url, req.method, req.resource_type, None, None, True, None, *_frame_origin(req), at)
                    except Exception as odd:
                        listener_failures.append(f"refused: {type(odd).__name__}")
        # copies: an address still on its way must not change evidence that has been read
        obs.requests = [
            replace(r)
            for r in _capped(ordered, settings.max_subresources, _recipient)
        ]

    except Exception as e:
        obs.error = f"{type(e).__name__}: {e}"
    finally:
        obs.probe_failures.extend(listener_failures)
        obs.refused_requests = refused
        await page.close()
    obs.blocked_requests = blocked_requests(page.context)
    return obs


async def observe(url: str, settings: Settings = DEFAULTS, user_agent: str | None = None) -> Observation:
    async with async_playwright() as pw:
        browser = await launch_browser(pw)
        try:
            return await observe_url(browser, url, settings, user_agent)
        finally:
            await browser.close()


def obs_to_dict(obs: Observation, include_html: bool = False) -> dict[str, Any]:
    d = asdict(obs)
    if not include_html:
        d.pop("html", None)
    for key in ("blocked_requests", "refused_requests"):
        if not d.get(key):
            d.pop(key, None)  # keeps the evidence shape of a scan with nothing to record there
    return d
