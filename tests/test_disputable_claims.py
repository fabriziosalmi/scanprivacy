"""Claims an ordinary site could have disproved in a minute, and problems that went unseen."""

from __future__ import annotations

import asyncio
import ssl
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from test_unread_is_not_absent import FAST, NOTICE, _rules, _scan, _site

from scanprivacy.analyze.context import build_context, classify_key, infra_from_headers
from scanprivacy.analyze.engine import evaluate, load_rules
from scanprivacy.core.enums import ConsentClass, DataClass, Grade, TransferScope
from scanprivacy.i18n.translator import Translator
from scanprivacy.knowledge.registry import all_vendors, is_first_party, registered_domain, vendor_for
from scanprivacy.observe import tls
from scanprivacy.observe.browser import (
    CookieSet,
    FormInfo,
    Observation,
    Request,
    ai_markers_of,
    consent_markers_of,
)
from scanprivacy.observe.consent import REFUSED, run_refusal_pass
from scanprivacy.observe.docs import (
    ART13_ELEMENTS,
    DocumentEvidence,
    _declared_vendors,
    _to_text,
    _without_profile_links,
)
from scanprivacy.observe.pages import DESTRUCTIVE_PATH, LEGAL_PATH
from scanprivacy.observe.robots import RobotsCache
from scanprivacy.report.render import render_finding, render_scan

VENDORS = {v.id: v for v in all_vendors()}
COOKIE = CookieSet("x", "x.it", "/", True, True, "Lax", 1.0, False)


def _obs(url: str = "https://x.it/", *requests: tuple[str, str], **fields) -> Observation:
    obs = Observation(url=url, final_url=url, load_ok=True, status=200)
    for address, kind in requests:
        parts = httpx.URL(address)
        obs.requests.append(
            Request(url=address, host=parts.host, path=parts.path, method="GET", resource_type=kind, status=200, content_type=None)
        )
    for name, value in fields.items():
        setattr(obs, name, value)
    return obs


def _form(**fields) -> FormInfo:
    return FormInfo(**{"has_privacy_checkbox": False, **fields})


def _fired(*pages: Observation, documents=()) -> dict:
    return {f.rule_id: f for f in evaluate(build_context(list(pages), list(documents)), load_rules())}


# ------------------------------------------------------------------ headers


@pytest.mark.parametrize(
    "value,fires", [("max-age=0", True), ("includeSubDomains", True), ("max-age=31536000; preload", False), ('max-age="600"', False)]
)
def test_hsts_that_enforces_nothing_is_not_hsts(value, fires):
    assert ("PM-SEC-01" in _fired(_obs(response_headers={"strict-transport-security": value}))) is fires


@pytest.mark.parametrize(
    "value,fires",
    [
        ("no-referrer-when-downgrade", True),
        ("unsafe-url", True),
        ("no-referrer, unsafe-url", True),
        ("unsafe-url, strict-origin-when-cross-origin", False),
        ("origin-when-cross-origin", False),
        ("same-origin", False),
        ("nonsense", True),
    ],
)
def test_the_referrer_policy_in_force_is_the_last_one_known(value, fires):
    assert ("PM-SEC-02" in _fired(_obs(response_headers={"referrer-policy": value}))) is fires


@pytest.mark.parametrize(
    "headers,fires",
    [
        ({}, True),
        ({"x-frame-options": "SAMEORIGIN"}, False),
        ({"x-frame-options": "ALLOW-FROM https://a.example"}, True),
        ({"content-security-policy": "default-src 'self'; frame-ancestors *"}, True),
        ({"content-security-policy": "frame-ancestors https:"}, True),
        ({"content-security-policy": "frame-ancestors *", "x-frame-options": "DENY"}, True),
        ({"content-security-policy": "frame-ancestors 'self' https://*.a.example"}, False),
    ],
)
def test_framing_is_judged_on_the_page_with_the_password(headers, fires):
    login = "https://x.it/login"
    form = _form(action=login, action_host="x.it", method="post", fields=["password:p"], has_password=True, page_url=login)
    other = {} if not fires else {"x-frame-options": "DENY"}
    entry = _obs(response_headers=other)
    assert ("PM-IAM-05" in _fired(entry, _obs(login, forms=[form], response_headers=headers))) is fires


@pytest.mark.parametrize(
    "url,fires", [("http://x.it/", True), ("https://x.it/", False), ("http://127.0.0.1:8000/", False), ("http://localhost/", False)]
)
def test_a_site_without_encryption_is_reported(url, fires):
    assert ("PM-SEC-04" in _fired(_obs(url))) is fires


# ------------------------------------------------------------------ consent


@pytest.mark.parametrize(
    "html",
    [
        '<a href="https://www.iubenda.com/privacy-policy/1" class="iubenda-embed">Privacy</a><script src="https://cdn.iubenda.com/iubenda.js"></script>',
        "<p>We compared Cookiebot, OneTrust and Didomi.</p>",
        '<h2 id="onetrust">OneTrust</h2><a href="/blog/cookiebot">Cookiebot</a>',
        '<link rel="canonical" href="/blog/cookiebot"><body class="tag-onetrust">',
        '<article id="onetrust-review">x</article><a id="cookiebot-link" href="/b">x</a>',
        '<script type="application/ld+json">{"about":"cookiebot"}</script><!-- cookiebot -->',
    ],
)
def test_a_mention_of_a_consent_platform_is_not_one(html):
    assert consent_markers_of(html) == []


@pytest.mark.parametrize(
    "html,loaded,name",
    [
        ('<script src="https://cdn.iubenda.com/cs/iubenda_cs.js"></script>', [], "iubenda"),
        ("<script>_iub.csConfiguration = {};</script>", [], "iubenda"),
        ('<script id="Cookiebot" src="https://consent.cookiebot.com/uc.js"></script>', [], "cookiebot"),
        ('<div id="onetrust-banner-sdk"></div>', [], "onetrust"),
        ("", ["https://sdk.privacy-center.org/didomi.js"], "didomi"),
    ],
)
def test_a_consent_platform_that_runs_is_recognised(html, loaded, name):
    assert name in consent_markers_of(html, loaded)


BANNER = '<div id="cookie-banner" role="dialog">Usiamo i cookie. {}</div>'


@pytest.mark.parametrize(
    "inside,found",
    [("<button>Accetta</button><button>Rifiuta</button>", True), ("<a href='/privacy'>Leggi</a>", False)],
)
def test_a_banner_the_site_wrote_is_a_mechanism_if_it_can_be_accepted(inside, found):
    result = _scan({"/": (200, "text/html", BANNER.format(inside))})
    assert result.site["cmp"] == (["cookie banner"] if found else [])


@pytest.mark.parametrize(
    "url,kind",
    [("https://cdn.jsdelivr.net/npm/a.js", "script"), ("https://i.ytimg.com/vi/1/0.jpg", "image"), ("https://c0.wp.com/c/a.js", "script")],
)
def test_a_file_server_or_an_image_does_not_need_consent(url, kind):
    fired = _fired(_obs("https://x.it/", (url, kind)))
    assert not {"PM-CNS-01", "PM-CNS-02"} & set(fired)
    assert all(v.storage_access for v in VENDORS.values() if v.consent_class is ConsentClass.REQUIRED)
    assert "PM-CNS-02" in _fired(_obs("https://x.it/", ("https://www.googletagmanager.com/gtm.js", "script")))


ASYNC_CMP = """<script>
window.Cookiebot = { decline: function () {
  var saved = fetch('/log').then(function () { return new Promise(function (done) { setTimeout(done, DELAY); }); })
    .then(function () { document.cookie = 'CookieConsent=deny; path=/'; });
  RETURN
} };
if (document.cookie.indexOf('CookieConsent=') === -1) {
  var s = document.createElement('script'); s.src = '/tracker.js'; document.head.appendChild(s);
}
</script><div id="CybotCookiebotDialog">cookiebot</div>"""


@pytest.mark.parametrize("delay,returns", [(500, ""), (2000, "return saved;")])
def test_a_refusal_saved_after_a_round_trip_is_given_the_time_to_be_saved(delay, returns):
    from playwright.async_api import async_playwright

    async def run(url):
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                return await run_refusal_pass(browser, url, replace(FAST, wait_after_load_ms=800))
            finally:
                await browser.close()

    page = ASYNC_CMP.replace("DELAY", str(delay)).replace("RETURN", returns)
    with _site({"/": (200, "text/html", page), "/log": (200, "text/plain", "ok")}) as url:
        done = asyncio.run(run(url))
    assert done.attempt.outcome == REFUSED
    assert "/tracker.js" in {r.path for r in done.before.requests}
    assert "/tracker.js" not in {r.path for r in done.after.requests}


# ------------------------------------------------------------ cookies, forms


@pytest.mark.parametrize(
    "name", ["wordpress_test_cookie", "li_gc", "lidc", "__hs_opt_out", "_hjOptOut", "OptanonConsent", "didomi_token", "sidebar_state"]
)
def test_the_record_of_a_choice_is_not_tracking(name):
    assert classify_key(name)[0] is DataClass.FUNCTIONAL


@pytest.mark.parametrize("name", ["_ga", "__hstc", "_ttp", "__gads", "_ym_uid", "VISITOR_INFO1_LIVE", "AMCV_1", "_hjid", "_fbp"])
def test_known_tracking_cookies_are_recognised(name):
    assert classify_key(name)[0] is DataClass.TRACKING


@pytest.mark.parametrize("name", ["_pk_id.1.a", "__Secure-ENID", "__Host-x"])
def test_what_the_name_does_not_settle_is_left_undetermined(name):
    assert classify_key(name) == (DataClass.UNKNOWN, None)


def test_a_short_name_is_a_tracker_only_on_the_trackers_domain():
    def classes(domain):
        ctx = build_context([_obs(cookies=[replace(COOKIE, name="fr", domain=domain)])])
        return [c.data_class for c in ctx.cookies]

    assert classes(".facebook.com") == [DataClass.TRACKING]
    assert classes("x.it") == [DataClass.UNKNOWN]


@pytest.mark.parametrize(
    "name,domain,fires",
    [("PHPSESSID", "x.it", True), ("sid", "x.it", True), ("sidebar_state", "x.it", False), ("sidecart", "x.it", False), ("JSESSIONID", ".nr-data.net", False)],
)
def test_only_the_sites_own_session_cookies_are_judged(name, domain, fires):
    cookie = replace(COOKIE, name=name, domain=domain, http_only=False, secure=False)
    fired = _fired(_obs(cookies=[cookie]))
    assert ("PM-IAM-01" in fired) is fires and ("PM-IAM-02" in fired) is fires


@pytest.mark.parametrize(
    "fields,fires",
    [(["hidden:cmd", "image:submit"], False), (["search:q", "submit:"], False), (["text:q"], False), (["email:email"], True), (["text:q", "email:e"], True)],
)
def test_a_form_that_collects_nothing_is_not_a_disclosure(fields, fires):
    form = _form(action="https://pay.example/", action_host="pay.example", method="post", fields=fields)
    assert ("PM-FRM-01" in _fired(_obs(forms=[form]))) is fires


def test_the_page_named_is_the_one_with_the_password():
    page = "http://x.it/login"
    form = _form(
        action="https://secure.x.it/in", action_host="secure.x.it", method="post", fields=["password:p"],
        has_password=True, page_url=page, page_scheme="http",
    )
    finding = _fired(_obs(page, forms=[form]))["PM-IAM-03"]
    for locale in ("it", "en"):
        text = render_finding(finding, Translator.for_locale(locale)).description
        assert page in text and "secure.x.it" not in text


def test_every_form_is_read_and_a_repeated_one_counts_once():
    shop = "<form action=/add><input name=qty></form>" * 40
    result = _scan({"/": (200, "text/html", shop + '<form action="https://list.example/s"><input type=email name=e></form>')})
    assert "PM-FRM-01" in _rules(result)
    assert len(result.observation["browser"]["forms"]) == 2


# ------------------------------------------------------------ vendors, notice


@pytest.mark.parametrize(
    "url,vendor",
    [
        ("https://www.google.com/maps/embed", "google-maps"),
        ("https://www.google.com/recaptcha/api.js", "google-recaptcha"),
        ("https://www.google.com/x", "google-generic"),
        ("https://www.facebook.com/tr/", "meta-pixel"),
        ("https://www.facebook.com/plugins/page.php", "facebook-embed"),
        ("https://connect.facebook.net/en_US/fbevents.js", "meta-pixel"),
        ("https://connect.facebook.net/it_IT/sdk.js", "facebook-embed"),
        ("https://www.linkedin.com/embed/feed/update/1", "linkedin-embed"),
        ("https://td.doubleclick.net/a", "google-ads"),
        ("https://stats.wp.com/e.js", "wordpress-stats"),
        ("https://i0.wp.com/a.png", "wordpress-cdn"),
        ("https://va.vercel-insights.com/v1", "vercel-analytics"),
    ],
)
def test_the_product_named_is_the_one_that_was_loaded(url, vendor):
    parts = httpx.URL(url)
    assert vendor_for(parts.host, parts.path).id == vendor
    assert vendor in build_context([_obs("https://x.it/", (url, "script"))]).vendors


def test_two_customers_of_one_platform_are_two_sites():
    assert not is_first_party("b.github.io", "a.github.io")
    assert is_first_party("www.a.github.io", "a.github.io")
    assert registered_domain("shop.example.co.uk") == "example.co.uk"


def test_fastly_is_recognised_by_the_header_it_sends():
    assert infra_from_headers({"x-served-by": "cache-fra-etou8220100-FRA"}) == ["fastly"]


@pytest.mark.parametrize(
    "vendor,text,expected",
    [
        ("google-analytics", "Google Analytics non viene utilizzato su questo sito.", False),
        ("google-analytics", "Google Analytics (GA4) is not used here.", False),
        ("google-analytics", "Google Analytics non viene caricato prima del consenso.", True),
        ("google-analytics", "Google Analytics is not loaded until you accept.", True),
        ("plausible", "Any plausible reason.", None),
        ("plausible", "We use Plausible.", True),
        ("microsoft-clarity", "For the sake of clarity.", None),
        ("adobe-analytics", "Scarica Adobe Reader.", None),
        ("google-ads", "Non facciamo pubblicità. La pubblicità è un'altra cosa.", None),
    ],
)
def test_what_a_notice_says_of_a_vendor(vendor, text, expected):
    declared, denied = _declared_vendors(text, [VENDORS[vendor]])
    assert (declared, denied) == {True: ([vendor], []), False: ([], [vendor]), None: ([], [])}[expected]


def test_a_link_to_a_profile_declares_nobody_and_a_comment_is_not_text():
    page = (
        '<p>Testo</p><a href="https://www.facebook.com/esempio">Facebook</a> <a class=i href="https://github.com/me/site">GitHub</a>'
        '<!-- <b>Google Analytics</b> <script> --> resta <a href="https://www.facebook.com/privacy/policy">Meta Platforms</a>'
    )
    text = _to_text(_without_profile_links(page))
    assert "Facebook" not in text and "GitHub" not in text
    assert "Meta Platforms" in text and "resta" in text
    assert "Google Analytics" not in _to_text(page) and "resta" in _to_text(page)


@pytest.mark.parametrize("address", ["Tel. 02 1234567", "Rossi Srl, Via Roma 1, 20121 Milano"])
def test_a_telephone_or_a_postal_address_is_a_contact(address):
    assert ART13_ELEMENTS["contact"].search(address)
    assert not ART13_ELEMENTS["contact"].search("per via telematica entro 30 giorni, 12345 utenti")


def _notice(**fields) -> DocumentEvidence:
    values = {"kind": "privacy", "url": "https://x.it/p", "status": 200, "ok": True, "text": "x", **fields}
    return DocumentEvidence(**values)


def test_a_transfer_the_notice_names_on_a_known_basis_is_for_the_record():
    page = _obs("https://x.it/", ("https://fonts.googleapis.com/css", "stylesheet"))
    assert "PM-TRF-01" in _fired(page, documents=[_notice()])
    fired = _fired(page, documents=[_notice(declared_vendors=["google-fonts"])])
    assert "PM-TRF-01" not in fired and "PM-TRF-02" in fired


def test_an_unread_cookie_policy_may_name_the_vendor():
    page = _obs("https://x.it/", ("https://fonts.googleapis.com/css", "stylesheet"))
    unread = DocumentEvidence(kind="cookie", url="https://x.it/c.pdf", status=200, ok=False, unread=True)
    assert "PM-DIS-01" in _fired(page, documents=[_notice()])
    assert "PM-DIS-01" not in _fired(page, documents=[_notice(), unread])


@pytest.mark.parametrize(
    "text,fires", [("ai sensi dell'art. 13", True), ("AI SENSI DELL'ART. 13", True), ("Usiamo un sistema di IA.", False), ("un assistente virtuale", False)]
)
def test_an_italian_preposition_does_not_disclose_an_ai_system(text, fires):
    page = _obs(ai_markers=["ai-chat-widget"])
    assert ("PM-AI-01" in _fired(page, documents=[_notice(text=text)])) is fires


@pytest.mark.parametrize(
    "html,found",
    [
        ('<script src="/_next/static/chunks/app/blog/chatbot-guida/page-1.js"></script>', False),
        ('<section class="chatbot-services">', False),
        ('<div id="chatbot-widget">', True),
        ('<script src="https://www.chatbase.co/embed.min.js"></script>', True),
    ],
)
def test_an_article_about_chatbots_is_not_a_chatbot(html, found):
    assert ("ai-chat-widget" in ai_markers_of(html)) is found


# -------------------------------------------------------------- pages, links


@pytest.mark.parametrize("path", ["/carta-dei-servizi", "/cartoleria", "/termini-imerese", "/legale-rappresentante"])
def test_an_ordinary_page_is_not_skipped(path):
    assert not LEGAL_PATH.search(path) and not DESTRUCTIVE_PATH.search(path)


@pytest.mark.parametrize("path", ["/cart", "/cart/add", "/logout", "/wp-admin/x", "/checkout-step-2", "/cancella-account"])
def test_a_page_that_changes_state_is_still_skipped(path):
    assert DESTRUCTIVE_PATH.search(path)


@pytest.mark.parametrize("path", ["/termini-e-condizioni", "/terms-of-service", "/legal", "/privacy-policy"])
def test_a_legal_page_is_still_left_to_its_reader(path):
    assert LEGAL_PATH.search(path)


def test_a_relative_link_follows_the_base_of_the_page():
    entry = '<base href="/altro/"><a href="privacy">Privacy</a>'
    result = _scan({"/": (200, "text/html", entry), "/altro/privacy": (200, "text/html", NOTICE)})
    assert "PM-DOC-01" not in _rules(result)


def test_a_page_that_leads_to_another_site_is_not_charged_to_this_one():
    from scanprivacy.scanner import scan

    login = "<form action=/in><input type=password name=p></form>"
    with _site({"/": (200, "text/html", login)}) as other:
        away = other.replace("127.0.0.1", "localhost")
        hop = f"<script>location.replace({away!r})</script>"
        with _site({"/": (200, "text/html", '<a href="/login">Entra</a>'), "/login": (200, "text/html", hop)}) as url:
            result = asyncio.run(scan(url, replace(FAST, max_pages=2)))
    assert not any(rule.startswith("PM-IAM") for rule in _rules(result))
    assert "page_choice.left_site" in str(result.to_dict())


def test_a_robots_file_that_errors_forbids_and_a_missing_one_does_not(monkeypatch):
    for status, allowed in ((503, False), (404, True)):
        monkeypatch.setattr(httpx, "get", lambda *a, _s=status, **k: SimpleNamespace(status_code=_s, text=""))
        assert RobotsCache().allowed_sync("https://x.it/") is allowed


def test_the_certificate_is_checked_against_the_public_roots(monkeypatch):
    """Behind a company proxy the machine trusts the proxy: its certificate is not the site's."""
    asked = {}
    real = ssl.create_default_context

    def spy(*args, **kwargs):
        asked.update(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(tls.ssl, "create_default_context", spy)
    monkeypatch.setattr(tls.socket, "create_connection", lambda *a, **k: (_ for _ in ()).throw(OSError("no network")))
    assert tls._probe_sync("x.it").ok is False
    assert asked["cafile"] == tls.certifi.where()


# ------------------------------------------------------------------- wording


@pytest.mark.parametrize("locale,one", [("it", "1 soggetto terzo"), ("en", "1 third party")])
def test_one_is_singular_and_no_country_code_reads_unknown(locale, one):
    from scanprivacy.core.models import ScanResult, Verdict
    from scanprivacy.core.enums import ScanStatus

    result = ScanResult(scan_id="g", url="https://x.it/", final_url="https://x.it/", started_at="", finished_at="", status=ScanStatus.OK)
    result.verdict = Verdict(conformant=True, grade=Grade.C, counts={"critical": 1, "high": 1})
    result.inventory = [
        {"vendor": "A", "product": "a", "jurisdiction": "unknown", "transfer": TransferScope.NON_EEA, "consent_class": "uncertain", "hosts": [], "declared": False}
    ]
    scan = render_scan(result, Translator.for_locale(locale))
    text = " ".join(scan.summary)
    assert one in text
    for wrong in ("1 soggetti", "1 critici", "1 alti", "1 third parties", "1 are", "1 non risultano", "1 trattano"):
        assert wrong not in text
    assert scan.inventory[0]["jurisdiction"] != "unknown"
