"""What could not be read is not missing, and an error page is not the site.

A firewall's 403, a notice published as a PDF, one in French, one a script writes a second after the
page opens, one the site's robots.txt asks not to open: each was graded F with "no privacy notice
reachable", critical and certain. The engine had seen none of those sites say they had no notice.
"""

from __future__ import annotations

import asyncio
import threading
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from scanprivacy.analyze.context import build_context
from scanprivacy.analyze.engine import evaluate
from scanprivacy.config import DEFAULTS
from scanprivacy.core.enums import Grade
from scanprivacy.observe.browser import Observation
from scanprivacy.observe.discover import FALLBACK_WHY, is_foreign_notice, looks_like
from scanprivacy.observe.docs import DocumentEvidence, doc_to_dict
from scanprivacy.report.markdown import render
from scanprivacy.report.pdf import render_html
from scanprivacy.scanner import _grade_evaluated, scan

FILLER = "<p>testo di prova</p>" * 30
NOTICE = (
    "<h1>Informativa</h1><p>Titolare del trattamento: Esempio srl, a@example.org. Dati personali, GDPR. "
    "Finalità: contatto. Base giuridica: consenso. Destinatari: nessuno. Paesi terzi: nessuno. Periodo di "
    "conservazione: 12 mesi. Diritti dell'interessato, rettifica. Reclamo al Garante.</p>" + FILLER
)
FRENCH = (
    "<p>Le responsable du traitement est Exemple SARL. Données à caractère personnel, RGPD. Droit d'accès, "
    "rectification, effacement.</p>" + FILLER
)
LINK = '<a href="/privacy">Privacy</a>'
PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\n%%EOF"
LATE = "<div id=r></div><script>setTimeout(()=>{r.innerHTML=" + repr(NOTICE) + "},1500)</script>"
FAST = replace(DEFAULTS, wait_after_load_ms=2500, per_host_rps=50)


@contextmanager
def _site(pages: dict[str, tuple[int, str, str | bytes]]):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):  # noqa: N802
            status, kind, body = pages.get(self.path.split("?")[0], (404, "text/html", "nothing here"))
            if isinstance(body, str):
                body = ("<!doctype html><title>t</title>" + body if "html" in kind else body).encode()
            self.send_response(status)
            self.send_header("content-type", f"{kind}; charset=utf-8" if "text" in kind else kind)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/"
    finally:
        server.shutdown()


def _scan(pages):
    with _site(pages) as url:
        return asyncio.run(scan(url, FAST))


def _rules(result) -> set[str]:
    return {f.rule_id for f in result.findings}


def _notice(result, key: str) -> list:
    return [d.get(key) for d in result.observation["documents"] if d["kind"] == "privacy"]


@pytest.mark.parametrize("status", [403, 500])
def test_an_error_page_is_not_assessed_as_the_site(status):
    result = _scan({"/": (status, "text/html", "<h1>Access denied</h1>")})
    assert result.verdict.grade is Grade.INCONCLUSIVE and not result.findings
    assert result.verdict.note_key == "verdict.http_error_note"
    assert result.observation["browser"]["status"] == status, "the evidence keeps what was answered"
    for locale, denied, said in (("it", "rilievi critici o alti sui", "non concludente"), ("en", "critical or high findings on", "inconclusive")):
        for report in (render(result, locale), render_html(result, locale)):
            assert denied not in report and said in report


@pytest.mark.parametrize(
    "pages,why",
    [
        ({"/": (200, "text/html", '<a href="/privacy.pdf">Privacy</a>'), "/privacy.pdf": (200, "application/pdf", PDF)},
         "documents.error.not_a_page"),
        ({"/": (200, "text/html", LINK), "/privacy": (200, "text/html", NOTICE),
          "/robots.txt": (200, "text/plain", "User-agent: *\nDisallow: /privacy\n")}, "documents.error.robots"),
        ({"/": (200, "text/html", LINK), "/privacy": (200, "text/html", FRENCH)}, "documents.error.language"),
        ({"/": (200, "text/html", LINK), "/privacy": (403, "text/html", "denied")}, "documents.error.http_status"),
    ],
    ids=["pdf", "robots", "french", "firewall"],
)
def test_a_linked_notice_that_cannot_be_read_is_not_reported_as_missing(pages, why):
    result = _scan(pages)
    assert "PM-DOC-01" not in _rules(result)
    assert why in _notice(result, "error_key") and True in _notice(result, "unread")
    assert result.verdict.grade is Grade.INCONCLUSIVE, "and it is not called conformant either"
    assert result.verdict.note_key == "verdict.notice_unread_note"
    assert "PM-SEC-03" in _rules(result), "what was observed is still reported"


@pytest.mark.parametrize(
    "pages",
    [
        {"/": (200, "text/html", LINK), "/privacy": (200, "text/html", LATE)},
        {"/": (200, "text/html", '<a href="#privacy">Privacy</a><section id=privacy>' + NOTICE + "</section>")},
    ],
    ids=["written-by-a-script", "section-of-the-home-page"],
)
def test_a_notice_a_visitor_can_read_is_read(pages):
    result = _scan(pages)
    assert "PM-DOC-01" not in _rules(result) and True in _notice(result, "ok")
    assert result.verdict.grade is not Grade.INCONCLUSIVE


@pytest.mark.parametrize(
    "pages",
    [
        {"/": (200, "text/html", "<p>benvenuti</p>")},
        {"/": (200, "text/html", LINK)},  # a link to a page that is not there
        {"/": (200, "text/html", "<p>x</p>"), "/privacy": (403, "text/html", "x")},  # only the engine's own guess
    ],
    ids=["no-link", "dead-link", "guessed-address-refused"],
)
def test_a_notice_that_is_missing_is_still_reported(pages):
    result = _scan(pages)
    assert "PM-DOC-01" in _rules(result) and result.verdict.grade is Grade.F


def _context(*documents):
    obs = Observation(url="https://x.it/", final_url="https://x.it/", load_ok=True, status=200)
    obs.response_headers = {"strict-transport-security": "max-age=1"}
    return build_context(obs, list(documents), None)


def _unread(kind="privacy"):
    return DocumentEvidence(kind=kind, url="https://x.it/p.pdf", status=200, ok=False, unread=True)


def test_an_unread_notice_never_improves_or_hides_a_serious_finding():
    ctx = _context(_unread())
    found = evaluate(ctx)
    assert _grade_evaluated(found, True, ctx).grade is Grade.INCONCLUSIVE
    serious = evaluate(_context())  # no notice at all: critical
    assert _grade_evaluated(serious, True, ctx).grade is Grade.F


def test_a_notice_read_elsewhere_makes_the_unread_one_irrelevant():
    read = DocumentEvidence(kind="privacy", url="https://x.it/privacy", status=200, ok=True)
    assert not _context(_unread(), read).unread("privacy")


def test_the_evidence_says_so_only_when_it_happened():
    assert doc_to_dict(_unread())["unread"] is True
    assert "unread" not in doc_to_dict(DocumentEvidence(kind="privacy", url="u", status=200, ok=True))
    assert FALLBACK_WHY


@pytest.mark.parametrize(
    "text,foreign",
    [
        ("Le responsable du traitement traite vos données personnelles", True),
        ("El responsable del tratamiento de sus datos personales", True),
        ("O responsável pelo tratamento dos dados pessoais", True),
        ("Verantwortlich für personenbezogene Daten nach DSGVO", True),
        ("We sell shoes and ship them to France", False),
        ("Ci occupiamo di dati e di progetti", False),
    ],
)
def test_a_foreign_notice_is_recognised(text, foreign):
    assert is_foreign_notice(text) is foreign
    assert not looks_like("privacy", text)
