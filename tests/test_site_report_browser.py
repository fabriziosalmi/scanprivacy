"""The report page in a real browser: what Copy copies, what can be read, what can be reached."""

from __future__ import annotations

import importlib.util
import json
import re
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from scanprivacy.report.markdown import render

pytest.importorskip("markdown")
sync_api = pytest.importorskip("playwright.sync_api", reason="playwright is not installed")

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


site_build = _load("site_build_report_browser", ROOT / "site" / "build.py")
_helpers = _load("i18n_helpers_report_browser", Path(__file__).with_name("test_i18n.py"))
REPORTS = ["/example/", "/it/esempio/"]


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    example = tmp_path_factory.mktemp("example")
    result = _helpers._synthetic_result()
    result.record["digests"] = {"rules": "a1" * 32}
    (example / "evidence.json").write_text(json.dumps(result.to_dict(), default=str), encoding="utf-8")
    digest = f"\n## Digests\n\n| | |\n|---|---|\n| Digest della base di conoscenza | `{'b5' * 32}` |\n"
    for lang, name in (("en", "report.md"), ("it", "report.it.md")):
        (example / name).write_text(render(result, lang) + digest, encoding="utf-8")
    for name in ("report.pdf", "report.it.pdf"):
        (example / name).write_bytes(b"%PDF-1.7\n" + b"x" * 5000)
    out = tmp_path_factory.mktemp("site") / "out"
    site_build.build(out, example)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(out)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        instance = pw.chromium.launch()
        yield instance
        instance.close()


@pytest.fixture
def visit(browser):
    contexts = []

    def make(**options):
        context = browser.new_context(**options)
        contexts.append(context)
        return context.new_page()

    yield make
    for context in contexts:
        context.close()


@pytest.mark.parametrize("path", [*REPORTS, "/developers/", "/it/sviluppatori/"])
def test_copy_takes_the_command_and_nothing_it_printed(visit, site, path):
    page = visit(permissions=["clipboard-read", "clipboard-write"])
    page.goto(site + path, wait_until="networkidle")
    box = page.locator(".copyable", has_text="scanprivacy verify evidence.json")
    box.locator("button.copy").click()
    page.wait_for_timeout(100)
    assert page.evaluate("navigator.clipboard.readText()") == "scanprivacy verify evidence.json"


def test_copy_of_a_block_without_a_prompt_takes_all_of_it(visit, site):
    page = visit(permissions=["clipboard-read", "clipboard-write"])
    page.goto(site + "/developers/", wait_until="networkidle")
    box = page.locator(".copyable", has_text="docker run")
    box.locator("button.copy").click()
    page.wait_for_timeout(100)
    copied = page.evaluate("navigator.clipboard.readText()")
    assert copied.startswith("docker build") and "8099:8099" in copied and copied.count("\n") >= 3


# Painted colours over the nearest opaque background, through a canvas so any colour syntax resolves.
CONTRAST = """() => {
  const c = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
  const rgb = (v) => { c.clearRect(0, 0, 1, 1); c.fillStyle = v; c.fillRect(0, 0, 1, 1); return [...c.getImageData(0, 0, 1, 1).data]; };
  const lum = ([r, g, b]) => [r, g, b].map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4 }).reduce((s, v, i) => s + v * [.2126, .7152, .0722][i], 0);
  const back = (e) => { for (; e; e = e.parentElement) { const v = rgb(getComputedStyle(e).backgroundColor); if (v[3] === 255) return v } return rgb(getComputedStyle(document.documentElement).colorScheme.includes('dark') && matchMedia('(prefers-color-scheme: dark)').matches ? '#0c0f14' : '#fff') };
  const out = [];
  for (const e of document.querySelectorAll('.prose *, .docs-nav *, .docs-toc *')) {
    if (![...e.childNodes].some(n => n.nodeType === 3 && n.data.trim()) || !e.checkVisibility({ opacityProperty: true })) continue;
    const [a, b] = [lum(rgb(getComputedStyle(e).color)), lum(back(e))];
    const ratio = (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
    out.push([Math.round(ratio * 100) / 100, e.tagName + '.' + e.className, e.textContent.trim().slice(0, 30)]);
  }
  return out;
}"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("path", REPORTS)
def test_every_text_of_the_report_can_be_read(visit, site, path, scheme):
    page = visit(color_scheme=scheme, viewport={"width": 1280, "height": 900})
    page.goto(site + path, wait_until="networkidle")
    page.evaluate("document.querySelectorAll('details').forEach(d => d.open = true)")
    measured = page.evaluate(CONTRAST)
    assert len(measured) > 200, "the check looked at something"
    assert not [m for m in measured if m[0] < 4.5]


@pytest.mark.parametrize("width", [320, 390, 768, 1280])
@pytest.mark.parametrize("path", REPORTS)
def test_open_panels_never_push_the_page_sideways(visit, site, path, width):
    page = visit(viewport={"width": width, "height": 800})
    page.goto(site + path, wait_until="networkidle")
    page.evaluate("document.querySelectorAll('details').forEach(d => d.open = true)")
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
    inside = page.evaluate(
        """() => [...document.querySelectorAll('.finding')].every(f => { const r = f.getBoundingClientRect();
             return [...f.querySelectorAll('p, li, summary, code, .sev')].every(e => { const q = e.getBoundingClientRect(); return q.width === 0 || q.right <= r.right + 1 }) })"""
    )
    assert inside


@pytest.mark.parametrize("width", [390, 1280])
def test_a_digest_is_shown_whole(visit, site, width):
    page = visit(viewport={"width": width, "height": 800})
    page.goto(site + "/example/", wait_until="networkidle")
    cell = page.locator("table.pairs td", has_text=re.compile("(?:b5){32}"))
    assert cell.count() == 1
    assert cell.evaluate("e => { const w = e.closest('.table-wrap'); return w.scrollWidth <= w.clientWidth }")


@pytest.mark.parametrize("javascript", [True, False])
def test_the_panels_are_closed_apart_from_each_other_and_open_from_the_keyboard(visit, site, javascript):
    page = visit(java_script_enabled=javascript, viewport={"width": 1280, "height": 900})
    page.goto(site + "/example/", wait_until="networkidle")
    card = page.locator(".finding").first
    panels = card.locator("details")
    assert panels.count() >= 2 and card.locator("details[open]").count() == 0
    boxes = [panels.nth(i).bounding_box() for i in range(panels.count())]
    assert all(b["y"] - (a["y"] + a["height"]) >= 8 for a, b in zip(boxes, boxes[1:]))
    assert all(box["height"] >= 44 for box in boxes), "large enough for a finger"
    panels.first.locator("summary").focus()
    page.keyboard.press("Enter")
    assert card.locator("details[open]").count() == 1


def test_the_graph_source_can_be_scrolled_from_the_keyboard_once_open(visit, site):
    page = visit(viewport={"width": 1280, "height": 900})
    page.goto(site + "/example/", wait_until="networkidle")
    page.locator(".graph-source summary").click()
    page.wait_for_timeout(150)
    assert page.locator(".graph-source pre").get_attribute("tabindex") == "0"


def test_the_index_is_short_and_lands_on_the_finding(visit, site):
    page = visit(viewport={"width": 1440, "height": 900})
    page.goto(site + "/example/", wait_until="networkidle")
    heights = page.evaluate("[...document.querySelectorAll('.docs-toc a')].map(a => a.getBoundingClientRect().height)")
    assert len(heights) > 10 and max(heights) <= 56
    link = page.locator(".toc-finding").last
    target = link.get_attribute("href")
    link.click()
    page.wait_for_timeout(200)
    top = page.locator(f'[id="{target[1:]}"]').bounding_box()["y"]
    assert 56 <= top <= 900, "below the sticky header"


def test_a_rule_link_lands_on_its_row_below_the_header(visit, site):
    page = visit(viewport={"width": 1280, "height": 700})
    page.goto(site + "/example/", wait_until="networkidle")
    page.locator(".finding-rule").first.click()
    page.wait_for_load_state("networkidle")
    row = page.locator(".rule:target[open]")
    assert row.count() == 1 and row.bounding_box()["y"] >= 56
