"""The site in a real browser: what it stores, where it sends a visitor, how it fits a screen.

This is a privacy tool, and its own site is scanned by it. These promises are
about behaviour, which reading the HTML cannot show: nothing is stored on a
first visit, nothing is fetched from elsewhere, and the language redirect never
overrides a choice, never loops and never traps the back button.
"""

from __future__ import annotations

import functools
import importlib.util
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("markdown")
sync_api = pytest.importorskip("playwright.sync_api", reason="playwright is not installed")

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("site_build", ROOT / "site" / "build.py")
site_build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(site_build)

# Pages a first-time visitor can land on.
ENTRY_PAGES = ("/", "/it/", "/example/", "/it/esempio/", "/developers/", "/it/sviluppatori/", "/docs/",
               "/docs/rules.html", "/404.html")


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def _example(directory: Path) -> Path:
    directory.mkdir()
    title = "A finding with a rather long title, as the real ones have: Cloudflare CDN / WAF (Cloudflare, Inc.)"
    headings = {"report.md": "Privacy assessment: example.org", "report.it.md": "Verifica privacy: example.org"}
    findings = "".join(f"### {title}\n\ntext\n\n" for _ in range(3))
    for name, heading in headings.items():
        (directory / name).write_text(f"# {heading}\n\n## Findings\n\n{findings}", encoding="utf-8")
    (directory / "report.pdf").write_bytes(b"%PDF-1.4")
    (directory / "report.it.pdf").write_bytes(b"%PDF-1.4")
    (directory / "evidence.json").write_text(
        '{"started_at": "2026-11-04T20:00:00+00:00", "site": {"domain": "example.org"}, "verdict": {"grade": "B", '
        '"counts": {"low": 1, "info": 2}}, "findings": [{"id": "PM-SEC-03", "severity": "low"}, '
        '{"id": "PM-TRF-02:a", "severity": "info"}, {"id": "PM-STO-02:b", "severity": "info"}]}',
        encoding="utf-8",
    )
    return directory


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    """The built site, served from this machine."""
    tmp = tmp_path_factory.mktemp("browser")
    out = tmp / "site"
    site_build.build(out, _example(tmp / "example"), "someone@example.org")
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(out)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            instance = p.chromium.launch()
        except sync_api.Error as missing:
            pytest.skip(f"chromium is not installed: {missing}")
        yield instance
        instance.close()


@pytest.fixture
def visit(browser, site):
    """A fresh visitor, as a browser configured with the given languages."""
    contexts = []

    def make(*languages: str, javascript: bool = True, **options):
        languages = languages or ("en-US",)
        context = browser.new_context(locale=languages[0], java_script_enabled=javascript, **options)
        contexts.append(context)
        if javascript:
            # `locale` sets one language; the preference list is what the script reads.
            listed = ", ".join(f'"{code}"' for code in languages)
            context.add_init_script(f"Object.defineProperty(navigator, 'languages', {{get: () => [{listed}]}})")
        page = context.new_page()
        page.seen = {"requests": [], "console": []}
        page.on("request", lambda r: page.seen["requests"].append(r.url))
        page.on("console", lambda m: m.type in ("error", "warning") and page.seen["console"].append(m.text))
        return page

    yield make
    for context in contexts:
        context.close()


def _stored(page) -> dict:
    return page.evaluate("() => ({local: {...localStorage}, session: {...sessionStorage}, cookie: document.cookie})")


NOTHING = {"local": {}, "session": {}, "cookie": ""}


def _path(page, site: str) -> str:
    page.wait_for_load_state("load")
    return page.url.removeprefix(site)


@pytest.mark.parametrize("language", ["en-US", "it-IT"])
@pytest.mark.parametrize("entry", ENTRY_PAGES)
def test_a_first_visit_stores_nothing_and_fetches_only_from_the_site(visit, site, entry, language):
    page = visit(language)
    page.goto(site + entry)
    page.wait_for_load_state("networkidle")
    assert _stored(page) == NOTHING
    assert page.context.cookies() == []
    assert [u for u in page.seen["requests"] if not u.startswith(site + "/")] == []
    # The browser reports here anything the Content-Security-Policy refused.
    assert page.seen["console"] == []


@pytest.mark.parametrize(
    ("languages", "lands_on"),
    [
        (("it-IT",), "/it/"),
        (("it",), "/it/"),
        (("it-CH", "de-CH"), "/it/"),
        (("en-US",), "/"),
        (("de-DE",), "/"),
        # Italian is known to this visitor but is not the language they put first.
        (("en-GB", "it-IT"), "/"),
    ],
)
def test_the_first_language_of_the_browser_decides_a_first_visit(visit, site, languages, lands_on):
    page = visit(*languages)
    page.goto(site + "/")
    assert _path(page, site) == lands_on


def test_the_redirect_keeps_the_query_and_the_section(visit, site):
    page = visit("it-IT")
    page.goto(site + "/?utm_source=linkedin#consulting")
    page.wait_for_url(site + "/it/?utm_source=linkedin#consulting")


def test_the_back_button_leaves_the_site_instead_of_bouncing(visit, site):
    page = visit("it-IT")
    page.goto(site + "/docs/")
    page.goto(site + "/")
    page.wait_for_url(site + "/it/")
    page.go_back()
    page.wait_for_url(site + "/docs/", timeout=5000)
    page.wait_for_timeout(500)
    assert _path(page, site) == "/docs/"


@pytest.mark.parametrize(
    "deep", ["/example/", "/developers/", "/docs/", "/docs/rules.html", "/?lang=en", "/?lang=en#consulting"]
)
def test_an_italian_browser_keeps_a_link_that_asks_for_something_else(visit, site, deep):
    page = visit("it-IT")
    page.goto(site + deep)
    page.wait_for_load_state("networkidle")
    assert _path(page, site) == deep


def test_choosing_english_is_remembered_and_never_overridden(visit, site):
    page = visit("it-IT")
    page.goto(site + "/")
    assert _path(page, site) == "/it/" and _stored(page) == NOTHING
    page.click("a[data-lang-choice=en]")
    page.wait_for_url(site + "/?lang=en")
    assert _stored(page) == {**NOTHING, "local": {"scanprivacy-lang": "en"}}
    page.goto(site + "/")
    page.wait_for_load_state("networkidle")
    assert _path(page, site) == "/"


def test_choosing_italian_on_an_english_browser_is_remembered(visit, site):
    page = visit("en-US")
    page.goto(site + "/#consulting")
    page.click("a[data-lang-choice=it]")
    page.wait_for_url(site + "/it/#consulting")
    assert _stored(page)["local"] == {"scanprivacy-lang": "it"}
    page.goto(site + "/")
    page.wait_for_url(site + "/it/")


def test_a_browser_that_blocks_storage_can_still_read_in_english(visit, site):
    page = visit("it-IT")
    page.context.add_init_script(
        "Object.defineProperty(window, 'localStorage', {get: () => { throw new DOMException('blocked') }})"
    )
    page.goto(site + "/it/")
    page.click("a[data-lang-choice=en]")
    page.wait_for_load_state("networkidle")
    assert _path(page, site) == "/?lang=en"


def test_without_javascript_both_languages_are_one_link_apart(visit, site):
    page = visit("it-IT", javascript=False)
    page.goto(site + "/")
    assert _path(page, site) == "/"
    page.click("a[data-lang-choice=it]")
    assert _path(page, site) == "/it/"
    assert page.locator("html").get_attribute("lang") == "it"
    page.click("a[data-lang-choice=en]")
    assert page.locator("html").get_attribute("lang") == "en"


@pytest.mark.parametrize("javascript", [True, False], ids=["js", "no-js"])
def test_the_theme_follows_the_system(visit, site, javascript):
    backgrounds = {}
    for scheme in ("light", "dark"):
        page = visit(javascript=javascript, color_scheme=scheme)
        page.goto(site + "/it/")
        backgrounds[scheme] = page.locator("body").evaluate("e => getComputedStyle(e).backgroundColor")
    assert backgrounds == {"light": "rgb(255, 255, 255)", "dark": "rgb(12, 15, 20)"}


@pytest.mark.parametrize("width", [320, 360, 390, 768, 1024, 1280])
@pytest.mark.parametrize(
    "entry", ["/?lang=en", "/it/", "/example/", "/it/esempio/", "/developers/", "/it/sviluppatori/", "/docs/rules.html"]
)
def test_no_page_scrolls_sideways_and_the_header_is_one_row(visit, site, entry, width):
    page = visit(viewport={"width": width, "height": 800})
    page.goto(site + entry)
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
    boxes = page.evaluate(
        """() => ['.wordmark', '.site-nav', '.lang-switch', '.header-cta'].map(s => {
             const r = document.querySelector(s).getBoundingClientRect();
             return [s, r.left, r.top, r.right, r.bottom];
           })"""
    )
    assert page.locator(".site-header").bounding_box()["height"] <= 60
    middles = [(top + bottom) / 2 for _, _, top, _, bottom in boxes]
    assert max(middles) - min(middles) <= 3, boxes
    for i, (a, al, at, ar, ab) in enumerate(boxes):
        assert al >= 0 and ar <= width, a
        for b, bl, bt, br, bb in boxes[i + 1 :]:
            assert ar <= bl or br <= al or ab <= bt or bb <= at, f"{a} overlaps {b}"


def test_the_first_tab_stop_skips_to_the_content_and_focus_is_visible(visit, site):
    page = visit()
    page.goto(site + "/it/")
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.className") == "skip"
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.id") == "main"
    page.keyboard.press("Tab")
    assert page.evaluate("getComputedStyle(document.activeElement).outlineStyle") == "solid"


def test_the_questions_open_from_the_keyboard(visit, site):
    page = visit()
    page.goto(site + "/it/")
    summary = page.locator(".faq summary").first
    summary.focus()
    page.keyboard.press("Enter")
    assert page.locator(".faq details").first.get_attribute("open") is not None


# ------------------------------------------------------------------ the first screen

HOMES = ["/?lang=en", "/it/"]


def _lines(page, selector: str) -> int:
    return page.locator(selector).evaluate(
        "e => Math.round(e.getBoundingClientRect().height / parseFloat(getComputedStyle(e).lineHeight))"
    )


@pytest.mark.parametrize(("width", "most"), [(360, 6), (390, 6), (1024, 3), (1280, 3)])
@pytest.mark.parametrize("entry", HOMES)
def test_the_opening_paragraph_is_read_in_seconds(visit, site, entry, width, most):
    page = visit(viewport={"width": width, "height": 800})
    page.goto(site + entry)
    page.evaluate("document.fonts.ready")
    assert _lines(page, ".hero .lede") <= most


@pytest.mark.parametrize(("width", "height"), [(360, 640), (390, 664)])
@pytest.mark.parametrize("entry", HOMES)
def test_the_grade_of_the_real_report_is_on_the_first_screen_of_a_phone(visit, site, entry, width, height):
    """The sizes are those of small phones with the browser's own bars taken out."""
    page = visit(viewport={"width": width, "height": height})
    page.goto(site + entry)
    page.evaluate("document.fonts.ready")
    grade = page.locator(".specimen .grade").bounding_box()
    assert grade["y"] + grade["height"] <= height
    button = page.locator(".hero .actions a.button").first.bounding_box()
    assert button["y"] + button["height"] <= grade["y"], "the call to action comes before the card"


# ------------------------------------------------------------------ the menu


@pytest.mark.parametrize("javascript", [True, False], ids=["js", "no-js"])
def test_on_a_phone_the_sections_open_from_one_button(visit, site, javascript):
    page = visit(javascript=javascript, viewport={"width": 390, "height": 700})
    page.goto(site + "/it/")
    link = page.locator('#site-menu a[href="/it/sviluppatori/"]')
    button = page.get_by_role("button", name="Menu")
    assert not link.is_visible()
    button.focus()
    page.keyboard.press("Enter")
    assert link.is_visible()
    page.keyboard.press("Escape")
    assert not link.is_visible()
    button.click()
    link.click()
    assert _path(page, site) == "/it/sviluppatori/"


def test_following_a_section_closes_the_menu(visit, site):
    page = visit(viewport={"width": 390, "height": 700})
    page.goto(site + "/it/")
    page.click(".menu-button")
    page.click('#site-menu a[href="#consulting"]')
    page.wait_for_url(site + "/it/#consulting")
    assert not page.locator("#site-menu").is_visible()
    top = page.locator("#consulting").bounding_box()["y"]
    assert 0 <= top <= 90, "the section lands under the header, not behind it"


@pytest.mark.parametrize("javascript", [True, False], ids=["js", "no-js"])
def test_on_a_wide_screen_the_sections_are_in_the_header(visit, site, javascript):
    page = visit(javascript=javascript, viewport={"width": 1280, "height": 800})
    page.goto(site + "/it/")
    assert page.locator("#site-menu a").count() == 5
    assert all(a.is_visible() for a in page.locator("#site-menu a").all())
    assert not page.locator(".menu-button").is_visible()


def test_the_language_link_is_two_letters_on_a_phone_and_keeps_its_name(visit, site):
    page = visit(viewport={"width": 360, "height": 700})
    page.goto(site + "/it/")
    assert page.get_by_role("link", name="English", exact=True).count() == 1
    assert page.locator(".lang-code").is_visible() and page.locator(".lang-code").inner_text() == "EN"
