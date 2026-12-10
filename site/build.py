"""Build the static site: the landing pages, the docs as HTML, an example report.

    python site/build.py OUT_DIR [--example EXAMPLE_DIR]

The landing page exists in English (`/`, from `site/index.html`) and in Italian
(`/it/`, from `site/index.it.html`); the developer pages likewise (`/developers/`
and `/it/sviluppatori/`).`docs/*.md` become `OUT_DIR/docs/*.html`
and stay in English; `site/assets/` and the report fonts are copied to
`OUT_DIR/assets/`. When an example directory is given and holds a report, it is
published under `OUT_DIR/example/` (and `OUT_DIR/it/esempio/` when the directory
also holds `report.it.md`) and summarised on the landing pages. The example
report is never committed (a scan result names a site and grades it; see
tests/test_repo_hygiene.py): `site/make_example.py` makes it at deploy time.

The e-mail address of the contact block comes from SCANPRIVACY_SITE_EMAIL. When
it is unset the site offers LinkedIn only and publishes no address.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import quote

import markdown

sys.path.insert(0, str(Path(__file__).resolve().parent))
import report_page  # noqa: E402 (sibling files: this directory is not a package)
import rule_page  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "https://github.com/fabriziosalmi/scanprivacy"
SITE = "https://scanprivacy.org"
LINKEDIN = "https://www.linkedin.com/in/fabriziosalmi"
FONTS = ROOT / "src" / "scanprivacy" / "report" / "templates" / "fonts"
EMAIL_ENV = "SCANPRIVACY_SITE_EMAIL"
# The publisher's VAT number, for the footer. From the environment, so that a copy of this site does
# not carry it.
VAT_ENV = "SCANPRIVACY_SITE_VAT"

DOC_ORDER = ["index", "quickstart", "api", "deploy", "rules", "platforms", "art13-measurement", "repeat-measurement"]
DOC_LABELS = {"index": "Overview", "quickstart": "Quickstart", "api": "HTTP API", "deploy": "Deployment", "rules": "Rules",
              "platforms": "Hosting platforms",
              "art13-measurement": "Art. 13 measured", "repeat-measurement": "Repeat measured"}
SEVERITIES = ["critical", "high", "medium", "low", "info"]
LANGS = ("en", "it")

# Every sentence the build writes around the page bodies, per language.
STRINGS: dict[str, dict] = {
    "en": {
        "body": "index.html",
        "path": "",
        "home": "/?lang=en",
        "name": "English",
        "title": "scanprivacy: what your website does before a visitor says yes",
        "og_title": "What your website does before a visitor says yes",
        "description": (
            "A free, open source check that opens your website like a first-time visitor and shows cookies, "
            "third parties and gaps in your privacy notice, with the proof. By Fabrizio Salmi."
        ),
        "og_locale": "en_GB",
        "og_image": "og.png",
        "og_alt": "scanprivacy: what your website does before a visitor says yes.",
        "skip": "Skip to content",
        "nav_label": "Primary",
        "nav": [("#learn", "What you learn"), ("#report", "The report"), ("#consulting", "Consulting")],
        "developers": "Developers",
        "docs": "Docs",
        "menu": "Menu",
        "code": "EN",
        "same_kind": "{n} findings of this kind",
        "dev_body": "developers.html",
        "dev_slug": "developers/",
        "dev_title": "Run scanprivacy yourself",
        "dev_description": (
            "Install scanprivacy, run it in continuous integration or as a service, and read how it observes "
            "and what it cannot see."
        ),
        "privacy_body": "privacy.html",
        "privacy_slug": "privacy/",
        "privacy_title": "Privacy and legal notice",
        "privacy_description": "What scanprivacy.org does with your data: no cookies, no analytics, nothing loaded from other sites.",
        "privacy_vat": ", VAT number {number}",
        "privacy_mail": 'You can write to me at <a href="mailto:{email}">{email}</a>.',
        "privacy_nomail": 'You can reach me on <a href="{linkedin}">LinkedIn</a>.',
        "privacy_rights_mail": "To use them, write to the address above.",
        "privacy_rights_nomail": "To use them, write to me on LinkedIn.",
        "cta": "Ask for a check",
        "made_by": "Made by Fabrizio Salmi",
        "vat": "Italian VAT number {number}",
        "rules_summary": "{total} rules ({passive} passive, {refusal} in the refusal pass)",
        "footer": [("{source}", "Source"), ("{source}/blob/main/CHANGELOG.md", "Changelog"),
                   ("{source}/blob/main/SECURITY.md", "Security policy"),
                   ("{source}/blob/main/CONTRIBUTING.md", "Contributing"), ("{privacy}", "Privacy & legal")],
        "months": ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                   "October", "November", "December"],
        "severity": {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low", "info": "Info"},
        "hero_example": "See a real report",
        "hero_findings": "See what it finds",
        "specimen_label": "A real report on a website the author runs, made again each time this site is published",
        "observed": "Observed on {date}",
        "grade_label": "Grade {grade}",
        "no_grade": "n/a",
        "grade_meaning": {
            "A": "Nothing to fix among the points checked.",
            "B": "Only minor points.",
            "C": "Points of medium weight to fix.",
            "D": "At least one serious point.",
            "F": "At least one critical point.",
            "INCONCLUSIVE": "The page could not be observed, so there is no grade.",
        },
        "read_report": "Read the report",
        "evidence": "Evidence",
        "report_read": "Read the example report",
        "report_pdf": "Download the PDF",
        "report_json": "Evidence (JSON)",
        "report_rules": "See every check it makes",
        "report_note_under": "The example is a real report on a website the author runs.",
        "contact_title": "Tell me which site",
        "contact_lead": "Send me its address and, if you like, what worries you.",
        "contact_mail": "Write to me by email",
        "contact_linkedin": "Contact me on LinkedIn",
        "contact_subject": "Privacy check for my website",
        "contact_note_mail": "There is no form here: your message leaves from your own mail program.",
        "contact_note_nomail": "There is no form here: the button opens my LinkedIn profile.",
        "example_slug": "example/",
        "example_md": "report.md",
        "example_pdf_in": "report.pdf",
        "example_pdf_out": "report.pdf",
        "example_heading": "Example report",
        "example_nav": "Report",
        "example_files": "Files",
        "example_file_pdf": "Report, PDF",
        "example_file_json": "Evidence, JSON",
        "example_verify": "Check the evidence yourself:",
        "kpi_findings": "Findings",
        "kpi_seen": "Seen before any choice",
        "kpi_third": "Third parties",
        "kpi_cookies": "Cookies",
        "kpi_storage": "Storage keys",
        "graph_source": "Evidence graph, as Mermaid source",
        "example_note_strong": "This is output of the program, not a mock-up.",
        "example_note": (
            "It was made when this site was published, on a website the author runs. "
            "The PDF and the evidence file are published beside it."
        ),
        "example_cta_title": "Want a report like this for your own site, explained in plain words?",
        "example_cta": "Ask me to check your site",
        "on_this_page": "On this page",
        "table_label": "Table, scrollable",
        "permalink": "Link to this section",
    },
    "it": {
        "body": "index.it.html",
        "path": "it/",
        "home": "/it/",
        "name": "Italiano",
        "title": "scanprivacy: cosa fa il tuo sito prima che il visitatore dica di sì",
        "og_title": "Cosa fa il tuo sito prima che il visitatore dica di sì",
        "description": (
            "Un controllo gratuito e open source che apre il tuo sito come un visitatore al primo accesso e mostra "
            "cookie, soggetti terzi e lacune dell'informativa privacy, con le prove. Di Fabrizio Salmi."
        ),
        "og_locale": "it_IT",
        "og_image": "og-it.png",
        "og_alt": "scanprivacy: cosa fa il tuo sito prima che il visitatore dica di sì.",
        "skip": "Vai al contenuto",
        "nav_label": "Principale",
        "nav": [("#learn", "Cosa scopri"), ("#report", "Il rapporto"), ("#consulting", "Consulenza")],
        "developers": "Sviluppatori",
        "docs": "Guide (EN)",
        "menu": "Menu",
        "code": "IT",
        "same_kind": "{n} rilievi di questo tipo",
        "dev_body": "developers.it.html",
        "dev_slug": "it/sviluppatori/",
        "dev_title": "Usa scanprivacy da te",
        "dev_description": (
            "Installa scanprivacy, usalo nell'integrazione continua o come servizio, e leggi come osserva e "
            "che cosa non vede."
        ),
        "privacy_body": "privacy.it.html",
        "privacy_slug": "it/privacy/",
        "privacy_title": "Informativa privacy e note legali",
        "privacy_description": "Che cosa fa scanprivacy.org con i tuoi dati: nessun cookie, nessuna analytics, niente caricato da altri siti.",
        "privacy_vat": ", P. IVA {number}",
        "privacy_mail": 'Puoi scrivermi a <a href="mailto:{email}">{email}</a>.',
        "privacy_nomail": 'Puoi contattarmi su <a href="{linkedin}">LinkedIn</a>.',
        "privacy_rights_mail": "Per esercitarli, scrivi all'indirizzo qui sopra.",
        "privacy_rights_nomail": "Per esercitarli, scrivimi su LinkedIn.",
        "cta": "Chiedi un controllo",
        "made_by": "Realizzato da Fabrizio Salmi",
        "vat": "P. IVA {number}",
        "rules_summary": "{total} regole ({passive} passive, {refusal} nella verifica del rifiuto)",
        "footer": [("{source}", "Codice sorgente"), ("{source}/blob/main/CHANGELOG.md", "Novità (EN)"),
                   ("{source}/blob/main/SECURITY.md", "Sicurezza (EN)"),
                   ("{source}/blob/main/CONTRIBUTING.md", "Contribuire (EN)"), ("{privacy}", "Privacy e note legali")],
        "months": ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre",
                   "ottobre", "novembre", "dicembre"],
        "severity": {"critical": "Critica", "high": "Alta", "medium": "Media", "low": "Bassa", "info": "Info"},
        "hero_example": "Guarda un rapporto vero",
        "hero_findings": "Guarda che cosa trova",
        "specimen_label": "Un rapporto vero su un sito gestito dall'autore, rifatto a ogni pubblicazione di queste pagine",
        "observed": "Osservato il {date}",
        "grade_label": "Voto {grade}",
        "no_grade": "n.d.",
        "grade_meaning": {
            "A": "Niente da correggere nei punti controllati.",
            "B": "Solo punti minori.",
            "C": "Ci sono punti di media gravità da sistemare.",
            "D": "C'è almeno un punto serio.",
            "F": "C'è almeno un punto critico.",
            "INCONCLUSIVE": "Non è stato possibile osservare la pagina, quindi non c'è voto.",
        },
        "read_report": "Leggi il rapporto",
        "evidence": "Prove",
        "report_read": "Leggi il rapporto di esempio",
        "report_pdf": "Scarica il PDF",
        "report_json": "Prove (JSON)",
        "report_rules": "Tutti i controlli, uno per uno (in inglese)",
        "report_note_under": "L'esempio è un rapporto vero su un sito gestito dall'autore.",
        "contact_title": "Dimmi quale sito",
        "contact_lead": "Mandami l'indirizzo e, se vuoi, che cosa ti preoccupa.",
        "contact_mail": "Scrivimi un'e-mail",
        "contact_linkedin": "Contattami su LinkedIn",
        "contact_subject": "Controllo privacy del mio sito",
        "contact_note_mail": "Qui non ci sono moduli: il messaggio parte dal tuo programma di posta.",
        "contact_note_nomail": "Qui non ci sono moduli: il pulsante apre il mio profilo LinkedIn.",
        "example_slug": "it/esempio/",
        "example_md": "report.it.md",
        "example_pdf_in": "report.it.pdf",
        "example_pdf_out": "rapporto.pdf",
        "example_heading": "Rapporto di esempio",
        "example_nav": "Rapporto",
        "example_files": "File",
        "example_file_pdf": "Rapporto, PDF",
        "example_file_json": "Prove, JSON",
        "example_verify": "Verifica le prove da te:",
        "kpi_findings": "Rilievi",
        "kpi_seen": "Visto prima di ogni scelta",
        "kpi_third": "Terze parti",
        "kpi_cookies": "Cookie",
        "kpi_storage": "Chiavi di memoria",
        "graph_source": "Grafo delle prove, in sorgente Mermaid",
        "example_note_strong": "Questo è un rapporto prodotto dal programma, non un modello grafico.",
        "example_note": (
            "È stato creato quando il sito è stato pubblicato, su un sito gestito dall'autore. "
            "Accanto ci sono il PDF e il file delle prove."
        ),
        "example_cta_title": "Vuoi un rapporto così per il tuo sito, spiegato in parole semplici?",
        "example_cta": "Chiedi un controllo del tuo sito",
        "on_this_page": "In questa pagina",
        "table_label": "Tabella scorrevole",
        "permalink": "Collegamento a questa sezione",
    },
}

# One plain sentence per rule, for the report card: what a finding means to someone who is not
# technical. Chosen by rule id, so it stays right when the example scan changes; a rule without a
# sentence (the refusal pass, which never reaches the card, or a rule added later) gets "_fallback".
PLAIN: dict[str, dict[str, str]] = json.loads((ROOT / "site" / "plain.json").read_text(encoding="utf-8"))

# A meta policy: GitHub Pages cannot send response headers, so this is the strictest form of the
# policy the platform allows. Everything the site loads is its own (the page, the stylesheet, the
# scripts, the fonts, the preview image); frame-ancestors is ignored in a meta tag and is not listed.
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'"
)

HEAD = """<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="{csp}">
{redirect}<title>{title}</title>
<meta name="description" content="{description}">
<link rel="canonical" href="{canonical}">
{alternates}<meta name="theme-color" content="#ffffff" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#0c0f14" media="(prefers-color-scheme: dark)">
<link rel="icon" href="/assets/favicon.svg" type="image/svg+xml">
<link rel="preload" href="/assets/fonts/inter-400.woff2" as="font" type="font/woff2" crossorigin>
<link rel="preload" href="/assets/fonts/inter-600.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="/assets/site.css">
<meta property="og:type" content="website">
<meta property="og:title" content="{og_title}">
<meta property="og:description" content="{description}">
<meta property="og:url" content="{canonical}">
<meta property="og:site_name" content="scanprivacy">
<meta property="og:locale" content="{og_locale}">
{og_locale_alternate}<meta property="og:image" content="{site}/assets/{og_image}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{og_alt}">
<meta name="twitter:card" content="summary_large_image">
</head>
<body>
<a class="skip" href="#main">{skip}</a>
<header class="site-header"><div class="frame">
<a class="wordmark" href="{home}"><svg viewBox="0 0 32 32" aria-hidden="true" focusable="false"><rect width="32" height="32" rx="7"/><path d="M8 11h16M8 16h16M8 21h9"/></svg>scanprivacy</a>
<nav class="site-nav" aria-label="{nav_label}">
<button class="menu-button" type="button" popovertarget="site-menu" aria-controls="site-menu"><svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M4 7h16M4 12h16M4 17h16"/></svg><span class="sr-only">{menu}</span></button>
<ul id="site-menu" class="site-menu" popover="auto" role="list">{nav}</ul>
</nav>
{switch}
<a class="header-cta" href="{cta_href}">{cta}</a>
</div></header>
<main id="main" tabindex="-1">
"""

FOOT = """
</main>
<footer class="site-footer"><div class="frame">
<div>
<p class="footer-who">{made_by} &middot; <a href="{cta_href}">{cta}</a></p>
{vat}<p>scanprivacy {version} &middot; AGPL-3.0-only &middot; {rules}</p>
</div>
<ul role="list">
{links}
</ul>
</div></footer>
<script src="/assets/site.js" defer></script>
</body>
</html>
"""

_LINK = re.compile(r'href="([^"#:]+?)(\.md)?(#[^"]*)?"')
_TABLE = re.compile(r"<table>.*?</table>", re.S)
_EMOJI_LEAD = re.compile(r"^(#{1,6})[ \t]+[^\w\s#`*\[(<\"'-]+\N{VARIATION SELECTOR-16}?[ \t]+", re.M)
_EMAIL = re.compile(r"[A-Za-z0-9._+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


# ------------------------------------------------------------------ facts

def _version() -> str:
    text = (ROOT / "src" / "scanprivacy" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return match.group(1) if match else "unknown"


def _rule_counts() -> dict[str, int]:
    files = list((ROOT / "src" / "scanprivacy" / "rules").glob("PM-*.yml"))
    refusal = sum(1 for p in files if re.search(r"^pass:\s*refusal", p.read_text(encoding="utf-8"), re.M))
    return {"total": len(files), "passive": len(files) - refusal, "refusal": refusal}


# ------------------------------------------------------------ rendering

def _rewrite_links(body: str) -> str:
    """Docs link to each other as `foo.md`; on the site those are `foo.html`.
    Anything that points outside docs/ (README, examples/, SECURITY.md) goes to
    the source repository, where it lives."""

    def fix(match: re.Match[str]) -> str:
        target, ext, anchor = match.group(1), match.group(2), match.group(3) or ""
        if target.startswith(("http", "/", "mailto")):
            return match.group(0)
        if target.startswith("../"):
            return f'href="{SOURCE}/blob/main/{target[3:]}{ext or ""}{anchor}"'
        if ext:
            return f'href="{target}.html{anchor}"'
        return match.group(0)

    return _LINK.sub(fix, body)


def _wrap_tables(body: str, label: str) -> str:
    """A table wider than its column scrolls inside a focusable region instead
    of pushing the page sideways."""
    return _TABLE.sub(
        lambda m: f'<div class="table-wrap" role="region" aria-label="{label}" tabindex="0">{m.group(0)}</div>',
        body,
    )


def _no_inline_style(body: str) -> str:
    """Column alignment from the tables extension as a class: the page's policy forbids inline style."""
    return re.sub(r' style="text-align: (left|right|center);"', r' class="align-\1"', body)


def _unescape_md(text: str) -> str:
    """A report heading as a reader sees it, without code span marks or the backslashes of escaping."""
    text = re.sub(r"(`+) ?(.*?) ?\1", r"\2", text)
    return html.unescape(re.sub(r"\\([\\`*_\[\]<>|~&/#])", r"\1", text))


def render_markdown(text: str, lang: str = "en") -> tuple[str, str, list[dict]]:
    s = STRINGS[lang]
    md = markdown.Markdown(
        extensions=["tables", "fenced_code", "toc", "md_in_html"],
        extension_configs={"toc": {"permalink": "#", "permalink_title": s["permalink"], "toc_depth": "2-3"}},
    )
    body = _wrap_tables(_rewrite_links(_no_inline_style(md.convert(text))), s["table_label"])
    first = re.search(r"^#\s+(.+)$", text, re.M)
    title = _unescape_md(first.group(1)) if first else "scanprivacy"
    return title, body, md.toc_tokens


def _toc(tokens: list[dict], findings: dict[str, tuple[str, str]] | None = None) -> str:
    """`findings` maps an anchor to a rule id and a severity: those entries take two short lines."""

    def link(node: dict) -> str:
        name = html.escape(html.unescape(re.sub("<[^>]+>", "", node["name"])))
        if node["id"] not in (findings or {}):
            return f'<a href="#{node["id"]}">{name}</a>'
        rule, severity = findings[node["id"]]
        return (
            f'<a class="toc-finding" href="#{node["id"]}" title="{name}"><span class="toc-rule toc-{severity}">{rule}</span>'
            f'<span class="toc-name">{name}</span></a>'
        )

    def items(nodes: list[dict]) -> str:
        if not nodes:
            return ""
        lis = "".join(f'<li>{link(n)}{items(n["children"])}</li>' for n in nodes if n["level"] <= 3)
        return f"<ul>{lis}</ul>"

    top = [n for n in tokens]
    # the page title is the single h1; its children are the h2s worth listing
    nodes = top[0]["children"] if len(top) == 1 and top[0]["level"] == 1 else top
    return items(nodes)


# ------------------------------------------------------------- the frame

def _landing_href(lang: str, anchor: str, on_landing: bool) -> str:
    """A section of the landing page: a bare fragment when already there, so that it never reloads."""
    return anchor if on_landing else f'{STRINGS[lang]["home"]}{anchor}'


def _nav(lang: str, current: str, on_landing: bool) -> str:
    """The sections of the landing page, then the two other places a visitor can go."""
    s = STRINGS[lang]
    here = ' aria-current="page"'
    english = ' hreflang="en"' if lang != "en" else ""
    links = [f'<a href="{_landing_href(lang, anchor, on_landing)}">{label}</a>' for anchor, label in s["nav"]]
    links.append(f'<a href="/{s["dev_slug"]}"{here if current == "developers" else ""}>{s["developers"]}</a>')
    links.append(f'<a href="/docs/"{english}{here if current == "docs" else ""}>{s["docs"]}</a>')
    return "".join(f"<li>{link}</li>" for link in links)


def _switch(lang: str, alternates: dict[str, str] | None) -> str:
    """The link to the same page in the other language, or to that language's home page."""
    other = "it" if lang == "en" else "en"
    target = f'/{alternates[other]}' if alternates else STRINGS[other]["home"]
    # The English root is the one address that may send an Italian browser to /it/: ask for English by name.
    if target == "/":
        target = STRINGS["en"]["home"]
    # The name in full, and its two letters where the header has no room for it.
    return (
        f'<a class="lang-switch" href="{target}" hreflang="{other}" lang="{other}" data-lang-choice="{other}">'
        f'<span class="lang-name">{STRINGS[other]["name"]}</span>'
        f'<span class="lang-code" aria-hidden="true">{STRINGS[other]["code"]}</span></a>'
    )


def page(
    out: Path, rel: str, title: str, body: str, *, version: str, counts: dict[str, int], lang: str = "en",
    current: str = "", description: str = "", og_title: str = "", alternates: dict[str, str] | None = None,
    redirect: bool = False, vat: str = "",
) -> None:
    """Write one page. `alternates` maps a language to the path of the same page in it."""
    s = STRINGS[lang]
    path = rel.removesuffix("index.html")
    on_landing = current == "home"
    cta_href = _landing_href(lang, "#consulting", on_landing)
    links = "".join(
        f'<link rel="alternate" hreflang="{code}" href="{SITE}/{target}">\n' for code, target in (alternates or {}).items()
    )
    if alternates:
        links += f'<link rel="alternate" hreflang="x-default" href="{SITE}/{alternates["en"]}">\n'
    locale_alternate = "".join(
        f'<meta property="og:locale:alternate" content="{STRINGS[code]["og_locale"]}">\n'
        for code in (alternates or {})
        if code != lang
    )
    head = HEAD.format(
        lang=lang,
        csp=CSP,
        # Runs before anything is painted, and only on the English root (see assets/lang.js).
        redirect='<script src="/assets/lang.js"></script>\n' if redirect else "",
        title=html.escape(title if title.startswith("scanprivacy") else f"{title} - scanprivacy"),
        og_title=html.escape(og_title or title),
        description=html.escape(description or s["description"]),
        canonical=f"{SITE}/{path}",
        alternates=links,
        og_locale=s["og_locale"],
        og_locale_alternate=locale_alternate,
        site=SITE,
        og_image=s["og_image"],
        og_alt=html.escape(s["og_alt"]),
        skip=s["skip"],
        home=s["home"],
        switch=_switch(lang, alternates),
        cta=s["cta"],
        cta_href=cta_href,
        menu=s["menu"],
        nav_label=s["nav_label"],
        nav=_nav(lang, current, on_landing),
    )
    foot = FOOT.format(
        made_by=s["made_by"],
        vat=f'<p>{s["vat"].format(number=vat)}</p>\n' if vat else "",
        cta=s["cta"],
        cta_href=cta_href,
        version=version,
        rules=s["rules_summary"].format(**counts),
        links="\n".join(
            f'<li><a href="{href.format(source=SOURCE, privacy="/" + s["privacy_slug"])}">{html.escape(label)}</a></li>'
            for href, label in s["footer"]
        ),
    )
    target = out / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(head + body + foot, encoding="utf-8")


def _docs_shell(
    nav_items: list[tuple[str, str, bool]], heading: str, content: str, toc_html: str, extra_nav: str = "",
    wide: bool = False, lang: str = "en",
) -> str:
    current = ' aria-current="page"'
    items = "".join(
        f'<li><a href="{href}"{current if here else ""}>{html.escape(label)}</a></li>'
        for href, label, here in nav_items
    )
    on_this = STRINGS[lang]["on_this_page"]
    toc = f'<nav class="docs-toc" aria-label="{on_this}"><h2>{on_this}</h2>{toc_html}</nav>' if toc_html else ""
    # A list of one page is not navigation.
    listing = f"<ul>{items}</ul>" if len(nav_items) > 1 else ""
    return (
        f'<div class="frame docs{" has-toc" if toc_html else ""}">'
        f'<nav class="docs-nav" aria-label="{html.escape(heading)}"><h2>{html.escape(heading)}</h2>{listing}{extra_nav}</nav>'
        f'<article class="prose{" wide" if wide else ""}">{content}</article>{toc}</div>'
    )


# ---------------------------------------------------------------- example

def _example_summary(example_dir: Path) -> dict | None:
    """What the landing pages say about the example, or None when there is no readable example."""
    evidence = example_dir / "evidence.json"
    report = example_dir / "report.md"
    if not (evidence.is_file() and report.is_file()):
        return None
    try:
        data = json.loads(evidence.read_text(encoding="utf-8"))
        verdict = data["verdict"]
        findings = data.get("findings") or []
        titles: dict[str, list[str]] = {}
        for lang in LANGS:
            source = example_dir / STRINGS[lang]["example_md"]
            if source.is_file():
                titles[lang] = [
                    _unescape_md(re.sub(r"^[^\w]+", "", m.group(1)).strip())
                    for m in re.finditer(r"^###\s+(.+)$", source.read_text(encoding="utf-8"), re.M)
                ]
        # One line per kind of finding: two services caught by the same rule would otherwise read
        # as the same sentence twice. `index` is where its title sits in the report.
        kinds: dict[str, dict] = {}
        for index, finding in enumerate(findings):
            rule = str(finding.get("rule_id") or str(finding["id"]).split(":")[0])
            if rule in kinds:
                kinds[rule]["count"] += 1
            else:
                kinds[rule] = {"rule": rule, "severity": finding["severity"], "id": finding["id"], "index": index, "count": 1}
        return {
            "grade": str(verdict["grade"]),
            "counts": {name: int(verdict["counts"].get(name, 0)) for name in SEVERITIES},
            "site": data.get("site", {}).get("domain") or data.get("url", ""),
            "date": str(data.get("started_at", ""))[:10],
            "findings": list(kinds.values())[:3],
            "titles": titles,
        }
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


def _date(value: str, lang: str) -> str:
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value)
    if not match or not 1 <= int(match.group(2)) <= 12:
        return value
    year, month, day = (int(part) for part in match.groups())
    return f'{day} {STRINGS[lang]["months"][month - 1]} {year}'


def _specimen(summary: dict, lang: str) -> str:
    s = STRINGS[lang]
    # Without a report in this language the example is the English one, and says so.
    source = lang if lang in summary["titles"] else "en"
    foreign = "" if source == lang else ' lang="en"'
    titles = summary["titles"][source]
    counts = "".join(
        f'<div><dt>{s["severity"][name]}</dt><dd>{summary["counts"][name]}</dd></div>' for name in SEVERITIES
    )
    top = ""
    for kind in summary["findings"]:
        severity, index = kind["severity"], kind["index"]
        plain = PLAIN.get(kind["rule"], PLAIN["_fallback"])[lang]
        title = titles[index] if index < len(titles) else str(kind["id"])
        more = f' &middot; {s["same_kind"].format(n=kind["count"])}' if kind["count"] > 1 else ""
        top += (
            f'<li><span class="sev sev-{html.escape(severity)}">{html.escape(s["severity"].get(severity, severity))}</span>'
            f'<div><p class="finding-plain">{html.escape(plain)}</p>'
            f'<p class="finding-title"><span{foreign}>{html.escape(title)}</span>{more}</p></div></li>'
        )
    grade = html.escape(summary["grade"])
    shown = grade if len(grade) == 1 else s["no_grade"]
    meaning = s["grade_meaning"].get(summary["grade"], "")
    slug = STRINGS[source]["example_slug"]
    pdf = STRINGS[source]["example_pdf_out"]
    return (
        '<aside class="specimen" aria-labelledby="specimen-label">'
        f'<p class="specimen-label" id="specimen-label">{s["specimen_label"]}</p>'
        f'<div class="specimen-head"><div class="grade grade-{grade}" role="img" aria-label="{s["grade_label"].format(grade=shown)}">{shown}</div>'
        f'<div><p class="specimen-site">{html.escape(summary["site"])}</p>'
        f'<p class="specimen-when">{s["observed"].format(date=html.escape(_date(summary["date"], lang)))}</p></div></div>'
        + (f'<p class="specimen-meaning">{meaning}</p>' if meaning else "")
        + f'<dl class="counts">{counts}</dl>'
        + (f'<ol role="list">{top}</ol>' if top else "")
        + f'<p class="specimen-links"><a href="/{slug}">{s["read_report"]}</a><a href="/{slug}{pdf}">PDF</a>'
        f'<a href="/example/evidence.json">{s["evidence"]}</a></p></aside>'
    )


def _report_links(summary: dict | None, lang: str) -> str:
    s = STRINGS[lang]
    english = ' hreflang="en"' if lang != "en" else ""
    rules = f'<a href="/docs/rules.html"{english}>{s["report_rules"]}</a>'
    if not summary:
        return f'<p class="actions">{rules}</p>'
    source = lang if lang in summary["titles"] else "en"
    slug, pdf = STRINGS[source]["example_slug"], STRINGS[source]["example_pdf_out"]
    note = "" if source == lang else " (in inglese)"
    return (
        f'<p class="actions"><a class="button" href="/{slug}">{s["report_read"]}{note}</a>'
        f'<a href="/{slug}{pdf}">{s["report_pdf"]}</a><a href="/example/evidence.json">{s["report_json"]}</a>{rules}</p>'
        f'<p class="after-cards">{s["report_note_under"]}</p>'
    )


def _hero_example(summary: dict | None, lang: str) -> str:
    s = STRINGS[lang]
    if not summary:
        return f'<a class="button button-quiet" href="#findings">{s["hero_findings"]}</a>'
    source = lang if lang in summary["titles"] else "en"
    note = "" if source == lang else " (in inglese)"
    return f'<a class="button button-quiet" href="/{STRINGS[source]["example_slug"]}">{s["hero_example"]}{note}</a>'


# ---------------------------------------------------------------- contact

def _contact(lang: str, email: str) -> str:
    """The contact block: links only, nothing posts anywhere. The address is the publisher's setting."""
    s = STRINGS[lang]
    linkedin_class = "button button-quiet" if email else "button"
    mail = ""
    address = ""
    if email:
        href = f'mailto:{email}?subject={quote(s["contact_subject"])}'
        mail = f'<a class="button" href="{html.escape(href)}">{s["contact_mail"]}</a>'
        address = f'<p class="contact-address">{html.escape(email)}</p>'
    note = s["contact_note_mail"] if email else s["contact_note_nomail"]
    return (
        f'<div class="contact"><h3>{s["contact_title"]}</h3><p>{s["contact_lead"]}</p>'
        f'<p class="contact-actions">{mail}<a class="{linkedin_class}" href="{LINKEDIN}">{s["contact_linkedin"]}</a></p>'
        f'{address}<p class="contact-note">{note}</p></div>'
    )


# ------------------------------------------------------------------ build

def _sitemap(entries: list[tuple[str, dict[str, str] | None]]) -> str:
    urls = []
    for path, alternates in sorted(entries, key=lambda entry: entry[0]):
        links = ""
        if alternates:
            pairs = [*alternates.items(), ("x-default", alternates["en"])]
            links = "".join(
                f'<xhtml:link rel="alternate" hreflang="{code}" href="{html.escape(f"{SITE}/{target}")}"/>'
                for code, target in pairs
            )
        urls.append(f"<url><loc>{html.escape(f'{SITE}/{path}')}</loc>{links}</url>\n")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
        'xmlns:xhtml="http://www.w3.org/1999/xhtml">\n' + "".join(urls) + "</urlset>\n"
    )


def _valid_vat(number: str) -> bool:
    """Eleven digits, the last of which checks the others: a typo must not be published."""
    if not re.fullmatch(r"[0-9]{11}", number):
        return False
    digits = [int(c) for c in number]
    doubled = sum(2 * d - 9 if d > 4 else 2 * d for d in digits[1:10:2])
    return (sum(digits[0:10:2]) + doubled + digits[10]) % 10 == 0


def build(out: Path, example_dir: Path | None = None, contact_email: str = "", vat_number: str = "") -> list[str]:
    vat = vat_number.strip()
    if vat and not _valid_vat(vat):
        raise ValueError(f"{VAT_ENV} is not an Italian VAT number")
    email = contact_email.strip()
    if email and not _EMAIL.fullmatch(email):
        raise ValueError(f"{EMAIL_ENV} is not an e-mail address")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    summary = _example_summary(example_dir) if example_dir else None
    written: list[str] = []
    sitemap: list[tuple[str, dict[str, str] | None]] = []
    common = {"version": _version(), "counts": _rule_counts(), "vat": vat}

    def emit(rel: str, title: str, body: str, **options) -> None:
        page(out, rel, title, body, **common, **options)
        written.append(rel)
        if rel != "404.html":
            sitemap.append((rel.removesuffix("index.html"), options.get("alternates")))

    # assets: the stylesheet, the scripts, the icon, the previews, and the fonts the report uses
    assets = out / "assets"
    shutil.copytree(ROOT / "site" / "assets", assets)
    (assets / "fonts").mkdir(exist_ok=True)
    for font in sorted(FONTS.glob("*.woff2")) + sorted(FONTS.glob("OFL-*.txt")):
        shutil.copy(font, assets / "fonts" / font.name)
    written += [f"assets/{p.relative_to(assets)}" for p in sorted(assets.rglob("*")) if p.is_file()]

    # docs, in English
    sources = {p.stem: p for p in (ROOT / "docs").glob("*.md")}
    ordered = [s for s in DOC_ORDER if s in sources] + sorted(set(sources) - set(DOC_ORDER))
    for stem in ordered:
        title, body, tokens = render_markdown(sources[stem].read_text(encoding="utf-8"))
        if stem == "rules":
            title, body, tokens = "Rule catalogue", rule_page.render(rule_page.load(), SOURCE), []
        nav_items = [(f"/docs/{s}.html" if s != "index" else "/docs/", DOC_LABELS.get(s, s.title()), s == stem) for s in ordered]
        shell = _docs_shell(nav_items, "Documentation", body, _toc(tokens), wide=(stem == "rules"))
        rel = f"docs/{stem}.html" if stem != "index" else "docs/index.html"
        emit(rel, title, shell, current="docs")

    # landing pages
    landing_alternates = {lang: STRINGS[lang]["path"] for lang in LANGS}
    for lang in LANGS:
        s = STRINGS[lang]
        body = (ROOT / "site" / s["body"]).read_text(encoding="utf-8")
        for key, value in {
            "{{HERO_CLASS}}": " has-specimen" if summary else "",
            "{{SPECIMEN}}": _specimen(summary, lang) if summary else "",
            "{{EXAMPLE_LINK}}": _hero_example(summary, lang),
            "{{REPORT_LINKS}}": _report_links(summary, lang),
            "{{CONTACT}}": _contact(lang, email),
        }.items():
            body = body.replace(key, value)
        emit(
            f'{s["path"]}index.html', s["title"], body, lang=lang, current="home", og_title=s["og_title"],
            alternates=landing_alternates, redirect=(lang == "en"),
        )

    # developer pages: install, CI, service, method and limits, apart from the landing page
    developer_alternates = {lang: STRINGS[lang]["dev_slug"] for lang in LANGS}
    for lang in LANGS:
        s = STRINGS[lang]
        body = (ROOT / "site" / s["dev_body"]).read_text(encoding="utf-8")
        emit(
            f'{s["dev_slug"]}index.html', s["dev_title"], body, lang=lang, current="developers",
            description=s["dev_description"], alternates=developer_alternates,
        )

    # the privacy notice, written for this site: what it stores, who hosts it, who reads the mail
    privacy_alternates = {lang: STRINGS[lang]["privacy_slug"] for lang in LANGS}
    for lang in LANGS:
        s = STRINGS[lang]
        body = (ROOT / "site" / s["privacy_body"]).read_text(encoding="utf-8")
        address = html.escape(email)
        for key, value in {
            "{{VAT}}": s["privacy_vat"].format(number=vat) if vat else "",
            "{{CONTACT}}": s["privacy_mail"].format(email=address) if email else s["privacy_nomail"].format(linkedin=LINKEDIN),
            "{{RIGHTS_CONTACT}}": s["privacy_rights_mail"] if email else s["privacy_rights_nomail"],
        }.items():
            body = body.replace(key, value)
        emit(
            f'{s["privacy_slug"]}index.html', s["privacy_title"], body, lang=lang,
            description=s["privacy_description"], alternates=privacy_alternates,
        )

    # 404 for GitHub Pages: one file for every missing address, so it speaks both languages
    emit(
        "404.html", "Page not found",
        '<div class="frame"><section class="hero"><div class="hero-text"><p class="eyebrow">404</p><h1>That page is not here.</h1>'
        '<p class="lede">It may have moved. The <a href="/?lang=en">home page</a> and the <a href="/docs/">documentation</a> are the places to start.</p>'
        '<p class="lede" lang="it">La pagina che cerchi non c\'è, forse è stata spostata. Puoi ripartire dalla <a href="/it/" hreflang="it">pagina iniziale in italiano</a>.</p>'
        "</div></section></div>",
    )
    shutil.copy(ROOT / "site" / "robots.txt", out / "robots.txt")
    written.append("robots.txt")

    # example report, once per language it was rendered in
    if summary:
        languages = [lang for lang in LANGS if lang in summary["titles"]]
        paths = {lang: STRINGS[lang]["example_slug"] for lang in languages}
        alternates = paths if len(paths) == len(LANGS) else None
        for lang in languages:
            s = STRINGS[lang]
            md_text = (example_dir / s["example_md"]).read_text(encoding="utf-8")
            md_text = _EMOJI_LEAD.sub(r"\1 ", md_text).replace("<details>", '<details markdown="1">')
            title, body, tokens = render_markdown(md_text, lang)
            evidence = example_dir / "evidence.json"
            body = report_page.arrange(body, json.loads(evidence.read_text(encoding="utf-8")), s)
            has_pdf = (example_dir / s["example_pdf_in"]).is_file()

            def file_link(href: str, label: str, path: Path) -> str:
                size = report_page.file_size(path.stat().st_size)
                return f'<li><a class="file" href="{href}">{label}<span class="file-size">{size}</span></a></li>'

            pdf_item = (
                file_link(f'/{s["example_slug"]}{s["example_pdf_out"]}', s["example_file_pdf"], example_dir / s["example_pdf_in"])
                if has_pdf else ""
            )
            side = (
                f'<h2>{s["example_files"]}</h2><ul class="files">{pdf_item}'
                f'{file_link("/example/evidence.json", s["example_file_json"], evidence)}</ul>'
                f'<div class="docs-verify"><p>{s["example_verify"]}</p>'
                "<pre data-copy><code>scanprivacy verify evidence.json</code></pre></div>"
            )
            note = (
                f'<div class="report-note"><p><strong>{s["example_note_strong"]}</strong></p>'
                f'<p>{s["example_note"]}</p></div>'
            )
            ask = (
                f'<div class="report-cta"><p>{s["example_cta_title"]}</p>'
                f'<a class="button" href="{s["home"]}#consulting">{s["example_cta"]}</a></div>'
            )
            shell = _docs_shell(
                [(f'/{s["example_slug"]}', s["example_nav"], True)], s["example_heading"], note + body + ask,
                _toc(tokens, report_page.toc_labels(body)), extra_nav=side, lang=lang,
            )
            emit(f'{s["example_slug"]}index.html', title, shell, lang=lang, current="example", alternates=alternates)
            if has_pdf:
                shutil.copy(example_dir / s["example_pdf_in"], out / s["example_slug"] / s["example_pdf_out"])
                written.append(f'{s["example_slug"]}{s["example_pdf_out"]}')
        shutil.copy(example_dir / "evidence.json", out / "example" / "evidence.json")
        written.append("example/evidence.json")

    (out / ".nojekyll").write_text("", encoding="utf-8")
    # sitemap: the pages that were actually written, never a list kept by hand
    (out / "sitemap.xml").write_text(_sitemap(sitemap), encoding="utf-8")
    written.append("sitemap.xml")
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--example", type=Path, default=None)
    args = parser.parse_args(argv)
    email = os.environ.get(EMAIL_ENV, "")
    if not email.strip():
        print(f"{EMAIL_ENV} is not set: the contact block offers LinkedIn only", file=sys.stderr)
    for name in build(args.out, args.example, email, os.environ.get(VAT_ENV, "")):
        print(name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
