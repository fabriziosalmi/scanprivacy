"""Render site/og.html to the 1200x630 previews shown when a link is shared, one per language.

    python site/render_og.py

The PNGs are committed: the Pages build does not need a browser for them, and
tests/test_site_build.py checks their size.
"""

from pathlib import Path

from playwright.sync_api import sync_playwright

SITE = Path(__file__).resolve().parent

# file name -> language and the words on it (the English ones are those written in og.html)
PREVIEWS = {
    "og.png": ("en", None),
    "og-it.png": (
        "it",
        {
            "headline": "Cosa fa il tuo sito prima che il visitatore dica di sì.",
            "sub": "Controllo privacy open source. GDPR, ePrivacy, AI Act.",
            "address": "scanprivacy.org/it",
        },
    ),
}

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1200, "height": 630}, device_scale_factor=1)
    for name, (lang, words) in PREVIEWS.items():
        page.goto((SITE / "og.html").as_uri())
        page.evaluate("lang => { document.documentElement.lang = lang }", lang)
        for ident, text in (words or {}).items():
            page.evaluate("([id, text]) => { document.getElementById(id).textContent = text }", [ident, text])
        page.evaluate("document.fonts.ready")
        page.wait_for_function("document.fonts.status === 'loaded'")
        page.screenshot(path=str(SITE / "assets" / name))
    browser.close()
