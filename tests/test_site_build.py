"""The site is built from the repository, and has to be right before anyone sees it."""

from __future__ import annotations

import importlib.util
import json
import re
import struct
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import pytest

pytest.importorskip("markdown")

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("site_build", ROOT / "site" / "build.py")
site_build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(site_build)


class _Page(HTMLParser):
    """What a page declares: its links, headings and landmarks."""

    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []
        self.srcs: list[str] = []
        self.h1 = 0
        self.mains = 0
        self.meta: dict[str, str] = {}
        self.lang = ""
        self.ids: set[str] = set()
        self.properties: dict[str, list[str]] = {}
        self.links: list[dict] = []
        self.anchors: list[dict] = []
        self.shape: list[tuple[str, str, str]] = []
        self.tags: set[str] = set()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.add(tag)
        self.shape.append((tag, a.get("class") or "", a.get("id") or ""))
        if tag == "link":
            self.links.append(a)
        if tag == "a":
            self.anchors.append(a)
        if tag == "meta" and a.get("property"):
            self.properties.setdefault(a["property"], []).append(a.get("content", ""))
        if tag == "html":
            self.lang = a.get("lang", "")
        if tag == "a" and a.get("href"):
            self.hrefs.append(a["href"])
        if tag in ("link",) and a.get("href"):
            self.hrefs.append(a["href"])
        if tag in ("script", "img") and a.get("src"):
            self.srcs.append(a["src"])
        if tag == "h1":
            self.h1 += 1
        if tag == "main":
            self.mains += 1
        if tag == "meta" and a.get("name"):
            self.meta[a["name"]] = a.get("content", "")
        if a.get("id"):
            self.ids.add(a["id"])


def _parse(path: Path) -> _Page:
    page = _Page()
    page.feed(path.read_text(encoding="utf-8"))
    return page


def _example(tmp_path: Path, grade: str = "B", italian: bool = True) -> Path:
    example = tmp_path / "example"
    example.mkdir()
    (example / "report.md").write_text(
        "# Privacy assessment of a site\n\nBody.\n\n## Findings in detail\n\n### \U0001f535 No Content-Security-Policy\n\ntext\n",
        encoding="utf-8",
    )
    (example / "report.pdf").write_bytes(b"%PDF-1.4")
    if italian:
        (example / "report.it.md").write_text(
            "# Verifica privacy di un sito\n\nPagina: `https://example.org/`\n\n"
            "## Rilievi\n\n### Nessuna Content-Security-Policy\n\ntesto\n",
            encoding="utf-8",
        )
        (example / "report.it.pdf").write_bytes(b"%PDF-1.4 it")
    (example / "evidence.json").write_text(
        json.dumps(
            {
                "url": "https://example.org/",
                "started_at": "2026-11-04T20:00:00+00:00",
                "site": {"domain": "example.org"},
                "verdict": {"grade": grade, "counts": {"critical": 0, "high": 0, "medium": 0, "low": 1, "info": 0}},
                "findings": [{"id": "PM-SEC-03", "severity": "low"}],
            }
        ),
        encoding="utf-8",
    )
    return example


@pytest.fixture
def built(tmp_path):
    out = tmp_path / "site"
    site_build.build(out, _example(tmp_path))
    return out


def _resolve(out: Path, page: Path, href: str) -> Path | None:
    """Where a link lands in the built tree, as a browser would resolve it from
    `page`; None for an external one."""
    if href.startswith(("http://", "https://", "mailto:", "#")):
        return None
    base = "/" + page.relative_to(out).as_posix()
    path = urlsplit(urljoin(base, href)).path
    target = out / path.lstrip("/")
    return target / "index.html" if (path.endswith("/") or target.is_dir()) else target


def test_every_doc_becomes_a_page(built):
    docs = {p.stem for p in (ROOT / "docs").glob("*.md")}
    assert docs, "no docs to publish"
    for stem in docs:
        assert (built / "docs" / f"{stem}.html").is_file()
    for name in ("index.html", "404.html", "robots.txt", ".nojekyll", "assets/site.css", "assets/site.js", "assets/favicon.svg"):
        assert (built / name).is_file(), name


def test_every_internal_link_and_asset_resolves(built):
    pages = [p for p in built.rglob("*.html")]
    assert len(pages) >= 8
    for page in pages:
        parsed = _parse(page)
        for ref in parsed.hrefs + parsed.srcs:
            target = _resolve(built, page, ref)
            if target is not None:
                assert target.is_file(), f"{page.relative_to(built)} links to {ref}, which is not in the built site"


def test_every_page_has_one_h1_one_main_a_language_and_both_colour_schemes(built):
    for page in built.rglob("*.html"):
        parsed = _parse(page)
        name = str(page.relative_to(built))
        assert parsed.h1 == 1, f"{name} has {parsed.h1} h1"
        assert parsed.mains == 1, f"{name} has {parsed.mains} main landmarks"
        assert parsed.lang == ("it" if name.startswith("it/") else "en"), name
        assert parsed.meta.get("color-scheme") == "light dark", name
        assert "main" in parsed.ids, f"{name} has no skip-link target"


def test_the_fonts_the_stylesheet_names_are_published_with_their_licences(built):
    css = (built / "assets" / "site.css").read_text(encoding="utf-8")
    for name in re.findall(r"url\(fonts/([\w.-]+\.woff2)\)", css):
        assert (built / "assets" / "fonts" / name).is_file(), name
    assert (built / "assets" / "fonts" / "OFL-Inter.txt").is_file()
    assert (built / "assets" / "fonts" / "OFL-JetBrainsMono.txt").is_file()


def test_links_between_docs_work_on_the_site(built):
    for page in (built / "docs").glob("*.html"):
        for target in re.findall(r'href="([^"#:/][^"#:]*)"', page.read_text(encoding="utf-8")):
            assert target.endswith(".html"), f"{page.name} links to {target}, which is not a built page"
            assert (page.parent / target).is_file(), f"{page.name} links to missing {target}"


def test_a_link_out_of_docs_goes_to_the_repository(built):
    text = (built / "docs" / "index.html").read_text(encoding="utf-8")
    assert "github.com/fabriziosalmi/scanprivacy/blob/main/README.md" in text
    assert 'href="../README.md"' not in text


def test_tables_scroll_inside_a_labelled_focusable_region(built):
    text = (built / "docs" / "api.html").read_text(encoding="utf-8")
    assert text.count("<table>") == text.count('class="table-wrap"') >= 1
    assert 'role="region"' in text and 'tabindex="0"' in text


def test_the_rules_page_shows_severity_as_a_word_in_a_pill(built):
    text = (built / "docs" / "rules.html").read_text(encoding="utf-8")
    assert 'class="sev sev-critical">Critical<' in text
    assert "<td>critical</td>" not in text


def test_the_landing_page_summarises_the_example_when_there_is_one(built):
    text = (built / "index.html").read_text(encoding="utf-8")
    assert "{{" not in text and "<!--" not in text
    assert 'class="specimen"' in text and "example.org" in text
    assert 'class="grade grade-B"' in text
    assert "No Content-Security-Policy" in text


def test_without_an_example_the_landing_page_has_no_specimen_and_no_dead_link(tmp_path):
    out = tmp_path / "site"
    site_build.build(out)
    for page in ("index.html", "it/index.html"):
        text = (out / page).read_text(encoding="utf-8")
        assert "{{" not in text and "specimen" not in text, page
        assert "/example/" not in text and "/it/esempio/" not in text, page
    assert not (out / "example").exists() and not (out / "it" / "esempio").exists()
    assert not list(out.rglob("evidence.json")) and not list(out.rglob("*.pdf"))


def test_the_example_report_is_published_with_its_files_and_no_emoji_in_headings(tmp_path):
    out = tmp_path / "site"
    written = site_build.build(out, _example(tmp_path))
    assert {"example/index.html", "example/report.pdf", "example/evidence.json"} <= set(written)
    text = (out / "example" / "index.html").read_text(encoding="utf-8")
    assert "Privacy assessment of a site" in text
    assert "\U0001f535" not in text, "a decorative emoji reached a heading"


def test_an_unreadable_example_is_left_out_rather_than_breaking_the_build(tmp_path):
    example = tmp_path / "example"
    example.mkdir()
    (example / "report.md").write_text("# x\n", encoding="utf-8")
    (example / "evidence.json").write_text("not json", encoding="utf-8")
    out = tmp_path / "site"
    site_build.build(out, example)
    assert "specimen" not in (out / "index.html").read_text(encoding="utf-8")


# ------------------------------------------------- policy, sharing and discovery


def _html_files(out: Path) -> list[Path]:
    return sorted(out.rglob("*.html"))


def test_every_page_carries_a_content_security_policy_and_a_referrer_policy(built):
    for path in _html_files(built):
        text = path.read_text(encoding="utf-8")
        assert 'http-equiv="Content-Security-Policy"' in text, path
        assert 'name="referrer" content="no-referrer"' in text, path


def test_no_page_needs_what_the_policy_forbids(built):
    """The policy allows only the site's own files, so a page that used an inline style, an
    inline script or an event handler would silently lose it in the browser."""
    for path in _html_files(built):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r'\sstyle="', text), f"{path}: inline style attribute"
        assert "<style" not in text, f"{path}: style element"
        assert not re.search(r"<script(?![^>]*\ssrc=)", text), f"{path}: inline script"
        assert not re.search(r'\son[a-z]+="', text), f"{path}: event handler attribute"
    assert "style" not in (built / "assets" / "site.js").read_text(encoding="utf-8").replace("sr-only", "")


def test_the_policy_would_catch_an_inline_style(built):
    """The guard's own guard."""
    assert re.search(r'\sstyle="', '<td style="text-align: right;">1</td>')
    assert site_build._no_inline_style('<td style="text-align: right;">1</td>') == '<td class="align-right">1</td>'


def test_a_shared_link_has_a_preview_image_of_the_right_size(built):
    png = (built / "assets" / "og.png").read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", png[16:24])
    assert (width, height) == (1200, 630)
    assert len(png) < 200_000
    text = (built / "index.html").read_text(encoding="utf-8")
    assert 'property="og:image" content="https://scanprivacy.org/assets/og.png"' in text
    assert 'name="twitter:card" content="summary_large_image"' in text


def test_the_sitemap_lists_exactly_the_pages_that_were_built(built):
    listed = set(re.findall(r"<loc>https://scanprivacy.org/([^<]*)</loc>", (built / "sitemap.xml").read_text(encoding="utf-8")))
    built_pages = {
        str(p.relative_to(built)).removesuffix("index.html") for p in _html_files(built) if p.name != "404.html"
    }
    assert listed == built_pages
    assert "Sitemap: https://scanprivacy.org/sitemap.xml" in (built / "robots.txt").read_text(encoding="utf-8")


PRIVACY = {"en": "privacy/index.html", "it": "it/privacy/index.html"}


def test_every_page_links_the_notice_written_for_this_site_in_its_language(built):
    """The engine reports a site with no reachable privacy notice as critical; this site is scanned by it."""
    for path in _html_files(built):
        page = _parse(path)
        lang = "it" if str(path.relative_to(built)).startswith("it/") else "en"
        assert "/" + PRIVACY[lang].removesuffix("index.html") in page.hrefs, path
        assert not [h for h in page.hrefs if "fabriziosalmi.github.io/privacy" in h], path


def test_the_notice_names_every_value_the_site_stores_on_a_device(built):
    """A key added to the scripts and not to the notice fails here."""
    code = "".join((built / "assets" / name).read_text(encoding="utf-8") for name in ("site.js", "lang.js"))
    keys = set(re.findall(r'localStorage\.setItem\(\s*"([^"]+)"', code))
    assert keys == {"scanprivacy-lang"}
    for rel in PRIVACY.values():
        text = (built / rel).read_text(encoding="utf-8")
        for key in keys:
            assert f"<code>{key}</code>" in text, rel


def test_the_two_notices_carry_the_same_date(built):
    """One language updated and not the other shows as two different dates."""
    dates = {}
    for lang, rel in PRIVACY.items():
        text = (built / rel).read_text(encoding="utf-8")
        months = "|".join(site_build.STRINGS[lang]["months"])
        day, month, year = re.search(rf"([0-9]{{1,2}}) ({months}) ([0-9]{{4}})", text).groups()
        dates[lang] = (int(day), site_build.STRINGS[lang]["months"].index(month), int(year))
    assert dates["en"] == dates["it"]


def test_the_notice_gives_the_configured_address_and_vat_number_and_no_placeholder(tmp_path):
    out = tmp_path / "site-notice"
    site_build.build(out, None, TEST_ADDRESS, TEST_VAT)
    for rel in PRIVACY.values():
        text = (out / rel).read_text(encoding="utf-8")
        assert f'href="mailto:{TEST_ADDRESS}"' in text and TEST_VAT in text, rel
        assert "{{" not in text, rel


def test_without_an_address_the_notice_sends_to_linkedin_and_leaks_no_placeholder(built):
    for rel in PRIVACY.values():
        text = (built / rel).read_text(encoding="utf-8")
        assert 'href="https://www.linkedin.com/in/fabriziosalmi"' in text and "{{" not in text, rel


# ------------------------------------------------------------------ two languages

SITE_URL = "https://scanprivacy.org/"
# language -> (landing page, example page)
PAGES = {"en": ("index.html", "example/index.html"), "it": ("it/index.html", "it/esempio/index.html")}
DEVELOPERS = {"en": "developers/index.html", "it": "it/sviluppatori/index.html"}


def _url(rel: str) -> str:
    return SITE_URL + rel.removesuffix("index.html")


def _alternates(page: _Page) -> dict[str, str]:
    return {a["hreflang"]: a["href"] for a in page.links if a.get("rel") == "alternate"}


def test_each_language_has_its_pages_with_their_own_addresses(built):
    for lang, rels in PAGES.items():
        for rel in (*rels, DEVELOPERS[lang]):
            page = _parse(built / rel)
            assert page.lang == lang, rel
            canonical = [a["href"] for a in page.links if a.get("rel") == "canonical"]
            assert canonical == [_url(rel)], rel


@pytest.mark.parametrize("which", [0, 1, 2], ids=["landing", "example", "developers"])
def test_hreflang_is_complete_reciprocal_and_defaults_to_english(built, which):
    pages = {lang: (*rels, DEVELOPERS[lang])[which] for lang, rels in PAGES.items()}
    expected = {lang: _url(rel) for lang, rel in pages.items()}
    expected["x-default"] = expected["en"]
    for rel in pages.values():
        assert _alternates(_parse(built / rel)) == expected, rel


def test_a_page_with_no_translation_declares_no_alternate(built):
    for rel in ("docs/index.html", "docs/rules.html", "404.html"):
        assert _alternates(_parse(built / rel)) == {}, rel


def test_the_sitemap_says_the_same_about_languages_as_the_pages(built):
    sitemap = (built / "sitemap.xml").read_text(encoding="utf-8")
    entries = dict(re.findall(r"<url><loc>([^<]+)</loc>(.*?)</url>", sitemap))
    for path in _html_files(built):
        if path.name == "404.html":
            continue
        rel = path.relative_to(built).as_posix()
        listed = dict(re.findall(r'hreflang="([^"]+)" href="([^"]+)"', entries[_url(rel)]))
        assert listed == _alternates(_parse(path)), rel


def test_a_shared_link_is_previewed_in_the_language_of_the_page(built):
    english, italian = (_parse(built / rels[0]) for rels in PAGES.values())
    assert english.properties["og:locale"] == ["en_GB"] and italian.properties["og:locale"] == ["it_IT"]
    assert english.properties["og:locale:alternate"] == ["it_IT"]
    assert italian.properties["og:locale:alternate"] == ["en_GB"]
    for key in ("og:title", "og:description", "og:image", "og:image:alt", "og:url"):
        assert english.properties[key] != italian.properties[key], key
    assert english.meta["description"] != italian.meta["description"]
    for page in (english, italian):
        image = page.properties["og:image"][0].removeprefix(SITE_URL)
        png = (built / image).read_bytes()
        assert struct.unpack(">II", png[16:24]) == (1200, 630) and len(png) < 200_000, image


@pytest.mark.parametrize("name", ["index", "developers", "privacy"])
def test_the_two_languages_of_a_page_have_the_same_structure(name):
    """A section or a link added to one language and not the other fails here."""
    english = _parse(ROOT / "site" / f"{name}.html")
    italian = _parse(ROOT / "site" / f"{name}.it.html")
    assert english.shape == italian.shape
    if name == "index":
        assert {"learn", "why", "findings", "report", "consulting", "faq", "developers"} <= english.ids


def test_every_fragment_link_has_its_target(built):
    for path in _html_files(built):
        for href in _parse(path).hrefs:
            url = urlsplit(href)
            if url.scheme or not url.fragment:
                continue
            target = _resolve(built, path, href) if url.path else path
            assert url.fragment in _parse(target).ids, f"{path.relative_to(built)}: {href}"


def test_the_languages_link_to_each_other_without_a_script(built):
    pairs = {
        "index.html": "/it/",
        "it/index.html": "/?lang=en",
        "example/index.html": "/it/esempio/",
        "it/esempio/index.html": "/example/",
        "developers/index.html": "/it/sviluppatori/",
        "it/sviluppatori/index.html": "/developers/",
        "docs/index.html": "/it/",
        "404.html": "/it/",
    }
    for rel, expected in pairs.items():
        switches = [a for a in _parse(built / rel).anchors if "data-lang-choice" in a]
        assert [a["href"] for a in switches] == [expected], rel


def test_no_link_to_the_english_home_page_can_be_redirected(built):
    """`/` may send an Italian browser to `/it/`; a link that means English says so."""
    for path in _html_files(built):
        assert "/" not in [a.get("href") for a in _parse(path).anchors], path.relative_to(built)


def test_only_the_english_home_page_loads_the_redirect(built):
    loading = {p.relative_to(built).as_posix() for p in _html_files(built) if "/assets/lang.js" in _parse(p).srcs}
    assert loading == {"index.html"}


def test_the_italian_example_is_offered_to_italian_visitors(built):
    text = (built / "it" / "index.html").read_text(encoding="utf-8")
    assert 'href="/it/esempio/"' in text and 'href="/it/esempio/rapporto.pdf"' in text
    assert "Nessuna Content-Security-Policy" in text
    report = (built / "it" / "esempio" / "index.html").read_text(encoding="utf-8")
    assert "Verifica privacy di un sito" in report
    assert (built / "it" / "esempio" / "rapporto.pdf").read_bytes() == b"%PDF-1.4 it"


def test_without_an_italian_report_the_english_one_is_offered_and_labelled(tmp_path):
    out = tmp_path / "site"
    site_build.build(out, _example(tmp_path, italian=False))
    text = (out / "it" / "index.html").read_text(encoding="utf-8")
    assert not (out / "it" / "esempio").exists() and "/it/esempio/" not in text
    assert re.search(r'href="/example/">[^<]*\(in inglese\)<', text)
    assert '<span lang="en">No Content-Security-Policy</span>' in text
    assert _alternates(_parse(out / "example" / "index.html")) == {}


# ------------------------------------------------------------------ contact

TEST_ADDRESS = "someone@example.org"


@pytest.fixture
def with_address(tmp_path):
    out = tmp_path / "site-with-address"
    site_build.build(out, None, TEST_ADDRESS)
    return out


@pytest.mark.parametrize(
    ("rel", "subject"),
    [
        ("index.html", "Privacy%20check%20for%20my%20website"),
        ("it/index.html", "Controllo%20privacy%20del%20mio%20sito"),
    ],
)
def test_each_language_offers_mail_with_its_subject_and_linkedin(with_address, rel, subject):
    page = _parse(with_address / rel)
    assert f"mailto:{TEST_ADDRESS}?subject={subject}" in page.hrefs
    assert "https://www.linkedin.com/in/fabriziosalmi" in page.hrefs
    assert f">{TEST_ADDRESS}<" in (with_address / rel).read_text(encoding="utf-8")
    assert "consulting" in page.ids and "#consulting" in page.hrefs


def test_without_a_configured_address_none_is_published(built):
    for path in _html_files(built):
        assert not [h for h in _parse(path).hrefs if h.startswith("mailto:")], path.relative_to(built)
    for rel in ("index.html", "it/index.html"):
        assert "https://www.linkedin.com/in/fabriziosalmi" in _parse(built / rel).hrefs


def test_a_malformed_address_stops_the_build(tmp_path):
    with pytest.raises(ValueError, match="SCANPRIVACY_SITE_EMAIL"):
        site_build.build(tmp_path / "site", None, 'x@example.org"><script>')


def test_the_pages_workflow_passes_the_address_and_makes_both_reports():
    workflow = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    assert "SCANPRIVACY_SITE_EMAIL: ${{ vars.SITE_CONTACT_EMAIL }}" in workflow
    assert "python site/make_example.py https://audiolibri.org example --pages 3" in workflow


# ------------------------------------------------------------ nothing from elsewhere


def test_every_resource_a_page_loads_is_the_sites_own(built):
    """Links a visitor clicks may leave the site; nothing the browser fetches may."""
    fetched = ("stylesheet", "preload", "icon", "preconnect", "dns-prefetch", "modulepreload", "prefetch")
    for path in _html_files(built):
        page = _parse(path)
        loaded = list(page.srcs) + [a["href"] for a in page.links if a.get("rel") in fetched]
        for ref in loaded:
            assert ref.startswith("/") and not ref.startswith("//"), f"{path.relative_to(built)} loads {ref}"
        assert not page.tags & {"form", "iframe", "object", "embed", "video", "audio", "source", "base"}, path


def test_the_stylesheet_and_the_scripts_reach_nowhere(built):
    css = (built / "assets" / "site.css").read_text(encoding="utf-8")
    assert "@import" not in css
    for ref in re.findall(r"url\(\s*['\"]?([^'\")]+)", css):
        assert not re.match(r"[a-z]+:|//", ref), ref
    for script in ("site.js", "lang.js"):
        code = (built / "assets" / script).read_text(encoding="utf-8")
        for forbidden in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "EventSource", "new Image",
                          "import(", "document.cookie", "sessionStorage", "indexedDB", "http://", "https://"):
            assert forbidden not in code, f"{script}: {forbidden}"


def test_storage_is_written_in_one_place_and_only_on_a_click(built):
    assert "setItem" not in (built / "assets" / "lang.js").read_text(encoding="utf-8")
    script = (built / "assets" / "site.js").read_text(encoding="utf-8")
    assert script.count("setItem") == 1
    assert re.search(r'addEventListener\("click", \(\) => \{\s*try \{\s*localStorage\.setItem', script)


# ------------------------------------------------------------------ the words


@pytest.mark.parametrize(
    ("rel", "disclaimer"),
    [
        ("index.html", "not legal advice and not a certification"),
        ("it/index.html", "Non è un parere legale né una certificazione"),
    ],
)
def test_the_consulting_section_says_it_is_not_legal_advice(built, rel, disclaimer):
    text = (built / rel).read_text(encoding="utf-8")
    consulting = text.split('id="consulting"')[1].split('id="faq"')[0]
    assert disclaimer in consulting


def test_one_observation_is_written_in_both_languages(tmp_path):
    """`make_example.py` renders the live result twice instead of scanning twice."""
    pytest.importorskip("weasyprint", exc_type=(ImportError, OSError))
    from tests.test_integrations import _result

    spec = importlib.util.spec_from_file_location("make_example", ROOT / "site" / "make_example.py")
    make_example = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(make_example)
    written = {path.name for path in make_example.write(_result(), tmp_path)}
    assert written == {"evidence.json", "report.md", "report.it.md", "report.pdf", "report.it.pdf"}
    english, italian = ((tmp_path / name).read_text(encoding="utf-8") for name in ("report.md", "report.it.md"))
    assert english != italian


# ------------------------------------------------------------------ developer pages


def _text_of(html_text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_text))


@pytest.mark.parametrize("lang", ["en", "it"])
def test_the_developer_material_is_on_its_own_page_and_none_of_it_is_lost(built, lang):
    landing = (built / PAGES[lang][0]).read_text(encoding="utf-8")
    developers = (built / DEVELOPERS[lang]).read_text(encoding="utf-8")
    assert "<pre" not in landing and "<table" not in landing, "developer material is back on the landing page"
    assert f'href="/{DEVELOPERS[lang].removesuffix("index.html")}"' in landing.split('id="developers"')[1]
    assert developers.count("<pre data-copy>") == 4
    for command in ("pipx install scanprivacy", "scanprivacy install-browser", "uses: fabriziosalmi/scanprivacy@v1",
                    "docker build -t scanprivacy .", "$ scanprivacy verify evidence.json", "--repeat N",
                    "/docs/quickstart.html", "/docs/deploy.html", "#known-limits-v01"):
        assert command in developers, command
    assert developers.count('class="pipe-step"') == 4 and developers.count('class="chain-node"') == 4
    assert developers.count('<th scope="row">') == 6
    assert developers.split('class="facts"')[1].split("</dl>")[0].count("<dt>") == 4
    assert developers.split('class="plain-list"')[1].split("</ul>")[0].count("<li>") == 6


def test_the_menu_button_opens_the_list_it_names_on_every_page(built):
    for path in _html_files(built):
        text = path.read_text(encoding="utf-8")
        assert 'popovertarget="site-menu"' in text and '<ul id="site-menu" class="site-menu" popover="auto"' in text, path
        lang = _parse(path).lang
        menu = text.split('id="site-menu"')[1].split("</ul>")[0]
        assert f'href="/{DEVELOPERS[lang].removesuffix("index.html")}"' in menu and 'href="/docs/"' in menu, path


# ------------------------------------------------------------------ plain words


def _rules() -> dict[str, str]:
    """Rule id -> its file, for every rule the engine can emit."""
    found = {}
    for file in (ROOT / "src" / "scanprivacy" / "rules").glob("PM-*.yml"):
        found[file.stem] = file.read_text(encoding="utf-8")
    assert len(found) >= 31
    return found


def _is_refusal(source: str) -> bool:
    return bool(re.search(r"^pass:\s*refusal", source, re.M))


def test_every_rule_of_the_scan_has_a_plain_line_in_both_languages():
    """The card shows the passive scan, so every one of its rules must read in plain words.
    The refusal pass writes a separate document that never reaches the card: it uses the fallback."""
    expected = {rule for rule, source in _rules().items() if not _is_refusal(source)}
    assert set(site_build.PLAIN) - {"_fallback"} == expected
    for key, lines in site_build.PLAIN.items():
        assert set(lines) == {"en", "it"} and all(len(line) > 20 for line in lines.values()), key
        assert lines["en"] != lines["it"], key
    assert len({line["en"] for line in site_build.PLAIN.values()}) == len(site_build.PLAIN)


def _card(tmp_path: Path, findings: list[dict], lang: str) -> str:
    """The report card built from an example holding `findings`, titled by their rule ids."""
    example = _example(tmp_path)
    data = json.loads((example / "evidence.json").read_text(encoding="utf-8"))
    data["findings"] = findings
    (example / "evidence.json").write_text(json.dumps(data), encoding="utf-8")
    headings = "".join(f"### Title of {f['id']}\n\ntext\n\n" for f in findings)
    for name in ("report.md", "report.it.md"):
        (example / name).write_text(f"# t\n\n{headings}", encoding="utf-8")
    out = tmp_path / "card"
    site_build.build(out, example)
    return (out / PAGES[lang][0]).read_text(encoding="utf-8").split('<aside class="specimen"')[1].split("</aside>")[0]


def _finding(rule: str, subject: str = "") -> dict:
    return {"id": f"{rule}{subject and ':' + subject}", "rule_id": rule, "severity": "low"}


@pytest.mark.parametrize("rule", sorted(_rules()) + ["PM-NEW-99"])
def test_each_rule_that_can_appear_reads_as_its_own_line_or_the_fallback(tmp_path, rule):
    import html as html_module

    card = _card(tmp_path, [_finding(rule, "x")], "it")
    known = rule in _rules() and not _is_refusal(_rules()[rule])
    line = site_build.PLAIN[rule if known else "_fallback"]["it"]
    assert html_module.escape(line) in card
    assert f"Title of {rule}:x" in card, "the technical title stays under the plain line"


@pytest.mark.parametrize("lang", ["en", "it"])
def test_the_line_follows_the_rule_and_repeated_kinds_are_counted_once(tmp_path, lang):
    import html as html_module

    findings = [_finding("PM-TRF-02", "a"), _finding("PM-TRF-02", "b"), _finding("PM-CNS-01"),
                _finding("PM-DOC-01"), _finding("PM-SEC-01")]
    card = _card(tmp_path, findings, lang)
    shown = [m for m in re.findall(r'<p class="finding-plain">(.*?)</p>', card)]
    assert shown == [html_module.escape(site_build.PLAIN[r][lang]) for r in ("PM-TRF-02", "PM-CNS-01", "PM-DOC-01")]
    assert site_build.STRINGS[lang]["same_kind"].format(n=2) in card
    # the title under each line is the one of that finding, not of the one next in the report
    assert re.findall(r"Title of ([\w:-]+)", card) == ["PM-TRF-02:a", "PM-CNS-01", "PM-DOC-01"]


def test_a_title_with_a_code_span_is_shown_without_its_marks():
    assert site_build._unescape_md("Page `https://example.org/` has \\_x") == "Page https://example.org/ has _x"


# 00000000000 plus a check digit of its own: no real company has it.
TEST_VAT = "00000000000"


def test_the_vat_number_is_in_the_footer_of_every_page_in_its_language(tmp_path):
    out = tmp_path / "site"
    site_build.build(out, _example(tmp_path), "", TEST_VAT)
    for page in out.rglob("*.html"):
        footer = page.read_text(encoding="utf-8").split('<footer class="site-footer">')[1]
        label = "P. IVA " if page.relative_to(out).parts[0] == "it" else "Italian VAT number "
        assert label + TEST_VAT in footer, page


def test_without_a_vat_number_the_footer_does_not_mention_one(tmp_path):
    out = tmp_path / "site"
    site_build.build(out)
    assert not [p for p in out.rglob("*.html") if "VAT number" in p.read_text(encoding="utf-8") or "P. IVA" in p.read_text(encoding="utf-8")]


@pytest.mark.parametrize("number", ["0000000000", "00000000001", "IT00000000000", "0000000000<b>", "000000000000"])
def test_a_number_that_cannot_be_one_stops_the_build(tmp_path, number):
    with pytest.raises(ValueError, match="VAT"):
        site_build.build(tmp_path / "site", None, "", number)


def test_the_deploy_takes_the_vat_number_from_the_repository_variable():
    workflow = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    assert "SCANPRIVACY_SITE_VAT: ${{ vars.SITE_VAT_NUMBER }}" in workflow


def test_no_vat_number_is_written_in_the_source():
    """A copy of the site must not publish somebody else's."""
    for path in [*(ROOT / "site").rglob("*.py"), *(ROOT / "site").glob("*.html"), *(ROOT / "site" / "assets").glob("*.js")]:
        found = [n for n in re.findall(r"(?<![0-9])[0-9]{11}(?![0-9])", path.read_text(encoding="utf-8")) if site_build._valid_vat(n)]
        assert not found, path
