"""The rule catalogue of the site says what the engine's rules say, and can be searched."""

from __future__ import annotations

import html
import importlib.util
import re
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from scanprivacy.i18n.translator import Translator

pytest.importorskip("markdown")
T = Translator.for_locale("en")


ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("site_build_rules", ROOT / "site" / "build.py")
site_build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(site_build)
rule_page = site_build.rule_page
RULES = rule_page.load()
FILES = {p.stem: yaml.safe_load(p.read_text(encoding="utf-8")) for p in (ROOT / "src" / "scanprivacy" / "rules").glob("PM-*.yml")}
PAGE = rule_page.render(RULES, "https://example.org")


def _words(text: str) -> list[str]:
    return re.sub(r"[*`]", "", html.unescape(re.sub(r"<[^>]+>", "", text))).split()


def test_every_rule_is_there_once_with_its_own_severity_and_subject():
    assert {r["id"] for r in RULES} == {raw["id"] for raw in FILES.values()} and len(RULES) == len(FILES)
    cards = re.findall(r'<details class="rule" id="([^"]+)" data-severity="(\w+)">(.*?)</details>', PAGE, re.S)
    assert len(cards) == len(RULES)
    raw = {r["id"]: r for r in FILES.values()}
    for rule, severity, card in cards:
        assert severity == raw[rule]["severity"]
        assert f'<span class="rule-subject">{raw[rule]["subject"]}</span>' in card
        basis = re.search(r"<h3>Legal basis</h3><ul>(.*?)</ul>", card).group(1)
        assert [html.unescape(x) for x in re.findall(r"<li>(.*?)</li>", basis)] == T.references(raw[rule]["references"])
        assert ("In the refusal pass" in card) == (raw[rule].get("pass") == "refusal")


@pytest.mark.parametrize("rule", RULES, ids=[r["id"] for r in RULES])
def test_the_prose_is_the_engines_own(rule):
    """Word for word, with each value replaced by what it stands for."""
    for field in ("description", "summary"):
        if rule[field]:
            expected = re.sub(r"\{(\w+)\}", lambda m: rule_page.VALUES[m.group(1)], rule[field])
            assert _words(rule_page._inline(rule[field])) == _words(html.escape(expected, quote=False))


def test_no_template_value_reaches_the_reader():
    assert not re.search(r"\{\w+\}|\*\*|⟦", PAGE)


def test_the_tally_is_counted():
    numbers = [int(n) for n in re.findall(r"\d+", re.search(r"<p>(.*?)</p>", PAGE).group(1))]
    by = [sum(r["severity"] == s for r in FILES.values()) for s in rule_page.SEVERITIES]
    refusal = sum(r.get("pass") == "refusal" for r in FILES.values())
    assert numbers == [len(FILES), *by, len(FILES) - refusal, refusal]


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    out = tmp_path_factory.mktemp("site") / "out"
    site_build.build(out)

    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(out)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/docs/rules.html"
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api", reason="playwright is not installed")
    with sync_api.sync_playwright() as pw:
        instance = pw.chromium.launch()
        yield instance
        instance.close()


@pytest.fixture
def visit(browser, site):
    contexts = []

    def make(fragment="", **options):
        context = browser.new_context(**options)
        contexts.append(context)
        page = context.new_page()
        page.goto(site + fragment, wait_until="networkidle")
        return page

    yield make
    for context in contexts:
        context.close()


def _shown(page) -> list[str]:
    return page.evaluate("[...document.querySelectorAll('.rule')].filter(r => r.checkVisibility()).map(r => r.id)")


def test_the_severity_buttons_show_their_own_rules_and_say_how_many(visit):
    page = visit()
    for severity in rule_page.SEVERITIES:
        expected = sorted(r["id"] for r in RULES if r["severity"] == severity)
        button = page.locator(".rule-filter button", has_text=re.compile(f"^{severity}", re.I))
        assert button.inner_text() == f"{severity.capitalize()} {len(expected)}"
        button.click()
        assert sorted(_shown(page)) == expected
        assert button.get_attribute("aria-pressed") == "true"
        assert page.locator(".rule-filter button[aria-pressed=true]").count() == 1
        assert page.locator(".rule-count").inner_text() == f"{len(expected)} of {len(RULES)} rules"


@pytest.mark.parametrize("query", ["pm-sec-03", "session cookie", "nis2", "Art. 32", "zzzz"])
def test_the_search_looks_in_everything_a_rule_says(visit, query):
    page = visit()
    page.fill("input[type=search]", query)
    texts = {m[0]: html.unescape(re.sub(r"<[^>]+>", "", m[1])).lower() for m in re.findall(r'id="(PM-[^"]+)"[^>]*>(.*?)</details>', PAGE, re.S)}
    assert sorted(_shown(page)) == sorted(i for i, text in texts.items() if all(w in text for w in query.lower().split()))


def test_search_and_severity_narrow_together(visit):
    page = visit()
    page.locator(".rule-filter button", has_text="High").click()
    page.fill("input[type=search]", "cookie")
    shown = set(_shown(page))
    assert shown and shown < {r["id"] for r in RULES if r["severity"] == "high"}


@pytest.mark.parametrize("rule", ["PM-CNS-01", "PM-STO-02"])
def test_a_link_to_a_rule_opens_it_below_the_header(visit, rule):
    page = visit(f"#{rule}", viewport={"width": 1280, "height": 700})
    assert page.locator(f"#{rule}[open]").count() == 1
    assert 56 <= page.locator(f"#{rule}").bounding_box()["y"] < 600


def test_a_link_to_a_rule_that_is_filtered_out_shows_it(visit):
    page = visit()
    page.fill("input[type=search]", "zzzz")
    page.evaluate("location.hash = 'PM-CNS-01'")
    page.wait_for_timeout(200)
    assert "PM-CNS-01" in _shown(page) and page.locator("#PM-CNS-01[open]").count() == 1


def test_without_javascript_every_rule_is_there_and_opens(visit):
    page = visit("#PM-CNS-01", java_script_enabled=False)
    assert page.locator(".rule-filter").count() == 0 and page.locator(".rule").count() == len(RULES)
    page.locator("#PM-CNS-01 summary").click()
    assert page.locator("#PM-CNS-01 .rule-body").is_visible()


@pytest.mark.parametrize("width", [320, 390, 768, 1280])
def test_it_fits_with_everything_open(visit, width):
    page = visit(viewport={"width": width, "height": 800})
    page.evaluate("document.querySelectorAll('.rule').forEach(r => r.open = true)")
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
    small = page.evaluate("[...document.querySelectorAll('.rule > summary, .rule-filter button, .rule-filter input')].filter(e => e.getBoundingClientRect().height < 43.5).length")
    assert small == 0, "large enough for a finger"


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_text_can_be_read(visit, scheme):
    from test_site_report_browser import CONTRAST

    page = visit(color_scheme=scheme, viewport={"width": 1280, "height": 900})
    page.evaluate("document.querySelectorAll('.rule').forEach(r => r.open = true)")
    measured = page.evaluate(CONTRAST)
    assert len(measured) > 400 and not [m for m in measured if m[0] < 4.5]


def test_the_current_page_is_marked_at_its_side(visit):
    """A line under an entry of a vertical list reads as the end of a group."""
    page = visit(viewport={"width": 1280, "height": 900})
    style = page.locator(".docs-nav a[aria-current=page]").evaluate("e => { const s = getComputedStyle(e); return [s.borderLeftWidth, s.borderBottomWidth, s.borderLeftColor] }")
    assert style[0] == "2px" and style[1] == "0px" and style[2] != "rgba(0, 0, 0, 0)"
