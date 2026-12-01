"""The report page of the site arranges the engine's report and loses nothing of it."""

from __future__ import annotations

import html
import importlib.util
import json
import re
from collections import Counter
from pathlib import Path

import pytest

from scanprivacy.report.markdown import render

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


site_build = _load("site_build_report", ROOT / "site" / "build.py")
report_page = site_build.report_page
_helpers = _load("i18n_helpers_report", Path(__file__).with_name("test_i18n.py"))
LANGS = ["en", "it"]


def _source(lang: str) -> tuple[str, dict]:
    result = _helpers._synthetic_result()
    text = render(result, lang).replace("<details>", '<details markdown="1">')
    _, body, _ = site_build.render_markdown(text, lang)
    return body, json.loads(json.dumps(result.to_dict(), default=str))


def _arranged(lang: str) -> tuple[str, str, dict]:
    body, data = _source(lang)
    return body, report_page.arrange(body, data, site_build.STRINGS[lang]), data


def _words(fragment: str) -> Counter:
    text = html.unescape(re.sub(r"<[^>]+>", " ", fragment)).replace("|", " ").replace("·", " ").replace(":", " ")
    return Counter(text.split())


@pytest.mark.parametrize("lang", LANGS)
def test_every_word_of_the_report_is_on_the_page(lang):
    before, after, _ = _arranged(lang)
    lost = _words(before) - _words(after)
    header = re.search(r"<table>\s*<thead>\s*<tr>\s*<th>([^<]+)</th>\s*<th[^>]*>([^<]+)</th>", before)
    allowed = _words(" ".join(header.groups()))  # the two column names of the table that became the summary
    assert not lost - allowed, lost - allowed
    assert after != before


@pytest.mark.parametrize("lang", LANGS)
def test_every_finding_is_a_card_with_its_own_severity(lang):
    before, after, data = _arranged(lang)
    words = re.findall(r"<p><code>PM-[^<]+</code> · <strong>([^<]+)</strong>", before)
    cards = re.findall(r'<section class="finding finding-(\w+)">(.*?)</section>', after, re.S)
    assert len(cards) == len(data["findings"]) >= 10
    for (severity, card), finding, word in zip(cards, data["findings"], words, strict=True):
        assert severity == finding["severity"]
        rule = finding["id"].split(":")[0]
        assert f'href="/docs/rules.html#{rule}"' in card
        assert f'<span class="sev sev-{severity}">{word}</span>' in card


@pytest.mark.parametrize("lang", LANGS)
def test_what_to_do_comes_before_the_proof(lang):
    _, after, data = _arranged(lang)
    for card in re.findall(r'<section class="finding.*?</section>', after, re.S):
        assert card.index('class="remedy"') < card.index("<details>")
        assert card.count("<details>") == card.count("</details>") >= 2


def test_the_tags_stay_balanced():
    for lang in LANGS:
        _, after, _ = _arranged(lang)
        for tag in ("section", "details", "div", "ul", "ol", "table", "p", "a", "span", "dl", "code"):
            opened, closed = len(re.findall(rf"<{tag}[\s>]", after)), after.count(f"</{tag}>")
            assert opened == closed, f"{lang}: <{tag}> {opened} / {closed}"


@pytest.mark.parametrize("lang", LANGS)
def test_the_summary_shows_the_figures_of_the_evidence(lang):
    _, after, data = _arranged(lang)
    strip = re.search(r'<div class="report-summary">.*?(?=<h2 )', after, re.S).group(0)
    figures = [int(n) for n in re.findall(r"<dd>(\d+)</dd>", strip)]
    counts = data["verdict"]["counts"]
    expected = [counts.get(name, 0) for name in report_page.SEVERITIES]
    seen = [data["site"][k] for k in ("third_parties", "cookies", "storage") if isinstance(data["site"].get(k), int)]
    assert figures == expected + seen
    assert f'grade-{data["verdict"]["grade"]}' in strip


def test_a_summary_that_disagrees_with_the_evidence_is_not_drawn():
    body, data = _source("en")
    data["verdict"]["counts"]["critical"] += 1
    assert "report-summary" not in report_page.arrange(body, data, site_build.STRINGS["en"])


def test_a_finding_that_does_not_match_the_evidence_is_left_as_it_was():
    """Order and id both have to agree: a severity is never attached by position alone."""
    body, data = _source("en")
    data["findings"][0]["id"] = "PM-XXX-99"
    after = report_page.arrange(body, data, site_build.STRINGS["en"])
    assert after.count('<section class="finding ') == len(data["findings"]) - 1


@pytest.mark.parametrize("damage", [{}, {"findings": None, "verdict": None, "site": None}, {"findings": [{}]}])
def test_evidence_without_the_expected_parts_costs_the_layout_and_not_the_content(damage):
    body, _ = _source("en")
    after = report_page.arrange(body, damage, site_build.STRINGS["en"])
    assert not _words(body) - _words(after)


@pytest.mark.parametrize("lang", LANGS)
def test_the_graph_source_is_closed_and_complete(lang):
    before, after, _ = _arranged(lang)
    graph = re.search(r'<pre><code class="language-mermaid">.*?</code></pre>', before, re.S).group(0)
    assert re.search(r'<details class="graph-source">\s*<summary>[^<]+</summary>\s*' + re.escape(graph), after)


@pytest.mark.parametrize("lang", LANGS)
def test_no_table_has_an_empty_header(lang):
    before, after, _ = _arranged(lang)
    empty = re.compile(r"<thead>\s*<tr>\s*(?:<th[^>]*></th>\s*)+</tr>")
    assert empty.search(before), "the premise"
    assert not empty.search(after) and '<th scope="row">' in after


def test_markup_chosen_by_the_scanned_site_stays_text():
    result = _helpers._synthetic_result()
    payload = 'x"><img src=q onerror=alert(1)>'
    for finding in result.findings:
        for key, value in list(finding.params.items()):
            if isinstance(value, str) and key in ("name", "key", "host", "product", "vendor"):
                finding.params[key] = payload
        finding.id = finding.id.split(":")[0] + ":" + payload
    text = render(result, "en").replace("<details>", '<details markdown="1">')
    _, body, tokens = site_build.render_markdown(text, "en")
    data = json.loads(json.dumps(result.to_dict(), default=str))
    after = report_page.arrange(body, data, site_build.STRINGS["en"])
    page = after + site_build._toc(tokens, report_page.toc_labels(after))
    assert "<img" not in page and "onerror=alert(1)>" not in re.sub(r"&gt;|&lt;|&quot;", "", re.sub(r">[^<]*<", "><", page))


def test_every_rule_link_has_a_row_to_land_on(tmp_path):
    out = tmp_path / "site"
    site_build.build(out)
    rows = set(re.findall(r'<details class="rule" id="(PM-[A-Z]+-\d+)"', (out / "docs" / "rules.html").read_text(encoding="utf-8")))
    _, after, _ = _arranged("en")
    linked = set(re.findall(r'href="/docs/rules.html#([^"]+)"', after))
    assert len(rows) == 31 and linked and linked <= rows


@pytest.mark.parametrize("size,shown", [(10, "1 KB"), (106_000, "104 KB"), (3_300_000, "3.1 MB")])
def test_sizes_read_as_sizes(size, shown):
    assert report_page.file_size(size) == shown
