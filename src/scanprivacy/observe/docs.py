"""Reading the site's own legal documents.

This is where the engine stops being a tracker scanner and becomes a
conformance engine: it compares what the site *declares* with what the site
*does*. The gap between the two is the finding a data protection authority
actually acts on, and it is fully deterministic: no judgement needed to see
that a notice never names the processor whose script the page just loaded.
"""

from __future__ import annotations

import hashlib
import html
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote, urlsplit

import tldextract
from playwright.async_api import Browser
from playwright.async_api import TimeoutError as PlaywrightTimeout

from ..config import DEFAULTS, UA, Settings
from ..knowledge.registry import Vendor, aliases_for, all_vendors
from .browser import new_context
from .discover import FALLBACK_WHY, is_foreign_notice, looks_like
from .rate import PerHostLimiter

# GDPR Art. 13 elements, as surface-detectable text. Bilingual IT/EN: the
# Italian expressions come first because they are the primary market.
ART13_ELEMENTS: dict[str, re.Pattern[str]] = {
    # Measured against 21 labelled real notices (docs/art13-measurement.md): the
    # singular-only form missed "sono titolari del trattamento", and the bare
    # English word missed "are the controller" and "the Controller of your
    # personal information". The word is taken only in the GDPR sense (data,
    # joint, co-, "is/are the", "of your personal data"), because a notice that
    # mentions a "game controller" has not named its controller.
    "controller": re.compile(
        r"titolar[ei]\s+(?:e\s+\w+\s+)?del\s+trattamento|\b(?:data|joint|co-?)\s*controllers?\b|"
        r"\bcontrollers?\s+of\s+(?:your\s+|the\s+)?(?:personal|data)|"
        r"\b(?:is|are)\s+(?:the\s+|a\s+)?(?:co-?)?controllers?\b|"
        # A notice written by one person says it without "del trattamento". A name has to follow, or
        # the question has to be asked: "il titolare della carta" and "il titolare è tenuto" do not.
        r"\btitolar[ei]\s+dei\s+(?:tuoi\s+|suoi\s+)?dati\b|\bchi\s+è\s+(?:il|la)\s+titolare\b(?!\s+d)|"
        r"(?-i:\b(?:[Ii]l|[Ll]a)\s+[Tt]itolare\s+(?:è|sono)\s+(?:l[ao]\s+|il\s+|l['’]\s*)?[A-Z]|\bTitolare\s*:\s*[A-Z])|"
        r"verantwortlicher|responsable\s+du\s+traitement|responsable\s+del\s+tratamiento",
        re.I,
    ),
    # Art. 13(1)(a), the controller's contact details.
    #
    # `cf-protected-email` is the marker `_to_text` leaves where Cloudflare had
    # obfuscated an address; see the note there. Matching on the extracted text
    # rather than the markup keeps every element reading the same source: a
    # pattern allowed to see attributes could be satisfied by a `<meta>` tag no
    # reader ever sees.
    "contact": re.compile(
        r"[\w.+-]+@[\w-]+\.[\w.]+|pec[:\s]|posta\s+elettronica\s+certificata|"
        r"cf-protected-email|"
        # the article asks for contact details and names no channel: a telephone or a postal address will do
        r"\b(?:tel|telefono|phone|telephone|cell(?:ulare)?)\b[.:\s]*\+?\d[\d\s./()-]{5,}\d|"
        r"\b(?:via|viale|piazza|corso|largo|vicolo|strada)\s+(?-i:[A-ZÀ-Ù])[^\d.;]{2,40},?\s*(?:n\.\s*)?\d{1,4}\b[^.;]{0,25}\b\d{5}\b",
        re.I,
    ),
    "dpo": re.compile(
        r"\bdpo\b|\brpd\b|responsabile\s+(?:della\s+)?protezione\s+dei\s+dati|"
        r"data\s+protection\s+officer|datenschutzbeauftragte",
        re.I,
    ),
    # Art. 13(1)(c). The element is the *why*, and the wording that carries it is
    # very often impersonal: "What data is processed, and why", "Quali dati sono
    # trattati e perché". The pattern only recognised the first person ("why we
    # process", "perché li trattiamo") and reported the element missing on a
    # notice that stated it plainly, across 35 sites of one estate, because they
    # all link the same page.
    #
    # Broadened to the impersonal forms, and no further. A bare purposive phrase
    # ("in order to", "al fine di") appears in almost any notice, so matching one
    # would make this element true everywhere and the finding worth nothing. What
    # is added here is the shape of a *statement about why*, not any sentence
    # that happens to contain a reason.
    "purposes": re.compile(
        r"finalit[àa]|scop[oi]\s+del\s+trattamento|"
        r"perch[ée]\s+(?:li\s+|questi\s+dati\s+)?(?:trattiamo|(?:sono|vengono)\s+trattati)|"
        r"quali\s+dati\s+[^.]{0,60}?\be\s+perch[ée]\b|"
        r"purposes?\s+of\s+(?:the\s+)?(?:processing|collection)|"
        r"what\s+we\s+(?:process|collect)|"
        r"we\s+(?:collect\s+and\s+)?use\s+(?:this\s+|the\s+|your\s+|such\s+|that\s+)?"
        r"(?:personal\s+)?(?:information|data)(?:\s+you\s+provide)?\s+(?:to|for|in\s+the\s+following)|"
        r"what\s+(?:personal\s+)?(?:data|information)\s+[^.]{0,60}?\band\s+why\b|"
        r"why\s+we\s+(?:process|collect|use)|"
        # "for the following purposes", "for one purpose only": a list or a single purpose being
        # announced. Only in a sentence that speaks of data and denies nothing: terms of use
        # ("you may not copy this for the following purposes") say it too.
        r"(?:^|[.!?]\s)(?:(?!\b(?:not|never|no|non|vietato|nessun[ao]?|cannot|refuse[sd]?|prohibited|forbidden|\w+n['’]t)\b)[^.!?])*?"
        r"\b(?:data|information|address|process\w*|dat[io]|informazion[ei]|indirizzo|trattat[oi]|trattiamo)\b"
        r"(?:(?!\b(?:not|never|no|non|vietato|nessun[ao]?|cannot|refuse[sd]?|prohibited|forbidden|\w+n['’]t)\b)[^.!?]){0,120}?"
        r"\b(?:for\s+(?:one|a\s+single|the\s+following)\s+purposes?|"
        r"per\s+(?:un\s+(?:solo|unico)\s+scopo|i\s+seguenti\s+scopi))\b|"
        r"why\s+(?:it\s+is|they\s+are|(?:personal\s+)?(?:data|information)\s+(?:is|are))\s+"
        r"(?:processed|collected|used)|"
        r"zwecke\s+der\s+verarbeitung|"
        # the purpose said as what the data is used for, without the word
        # Each form needs its subject, or terms of use and ordinary prose match.
        r"\b(?:data|information|address|logs?|it|they)\s+(?:is|are)\s+used\s+only\s+to\b|"
        r"(?<!unable )(?<!impossible )\bto\s+serve\s+(?:it\s+and\s+protect\b|the\s+(?:page|site)(?=\s*(?:[.,;:]|and\s+(?:to\s+)?protect|$)))|"
        r"\b(?:dat[oi]|indirizzo\s+ip|informazioni|log)\s+(?:è|e'|sono|viene|vengono)\s+usat[oiae]\s+solo\s+per\b|"
        r"\bper\s+erogare\s+(?:la\s+pagina|il\s+sito)\b|"
        # "userò il tuo indirizzo solo per risponderti", "trattiamo i dati per rispondere": a verb of
        # use, whose data it is, and an infinitive. "Per 12 mesi" and "per legge" are not a purpose.
        r"(?<!\bnon\s)(?<!\bné\s)\b(?:us(?:o|iamo|er[òo]|eremo)|utilizz(?:o|iamo|er[òo]|eremo)|tratt(?:o|iamo|er[òo]|eremo))\s+"
        r"(?:i|il|le|l['’])\s*(?:(?:tuo|tuoi|tua|tue|suo|suoi|sua|sue|vostri|vostre)\s+)?"
        r"(?:dati|indirizzo|informazioni|e-?mail)\b[^.,;:!?]{0,50}?\bper\s+"
        r"\w+(?:are|ere|ire|[aei]r(?:ti|vi|le|gli|ci|la|lo|li))\b|"
        r"\bi\s+(?:tuoi\s+|suoi\s+)?dati\s+servono\s+(?:solo\s+)?(?:a|ad|per)\s+\w+[aei]r[ei]\b",
        re.I,
    ),
    "legal_basis": re.compile(
        r"base\s+giuridica|basi\s+giuridiche|legal\s+bas[ei]s|art(?:icolo)?\.?\s*6|"
        r"legittimo\s+interesse|legitimate\s+interest|rechtsgrundlage",
        re.I,
    ),
    "recipients": re.compile(
        r"destinatari|responsabil[ei]\s+del\s+trattamento|processors?|recipients?|"
        r"sub-?responsabili|empf[äa]nger|"
        # "service providers", "vendors" and "contractors" are how notices name
        # recipients without the word. Bare "third party" is deliberately not
        # here: it also means third-party cookies and links.
        r"service\s+providers?|sub-?processors?|contractors?|vendors?|"
        r"soggetti\s+terzi|fornitori\s+di\s+servizi|comunicat[oi]\s+a\b|"
        # a static site's whole list of recipients is often one sentence naming who hosts it
        # The subject has to be this site: "links to websites hosted by others" is boilerplate.
        r"\b(?:(?:this|the|our)\s+(?:(?:static|whole|entire|documentation|project)\s+)?(?:web)?(?:sites?|pages?)|it)\s+(?:is|are)\s+"
        r"(?:hosted|served)\s+by\b(?!\s+(?:this|the\s+same|our|my\b|me\b|us\b|ourselves|others|their|another))|"
        r"\b(?:(?:il|questo|il\s+presente)\s+(?:nostro\s+)?sito(?:\s+web)?|la\s+pagina|le\s+pagine)\s+"
        r"(?:è|e'|sono)\s+ospitat[oiae]\s+(?:da|su)\b(?!\s+(?:questo|nostr|noi\b|un\s+nostro|lo\s+stesso|(?:un\s+)?server\s+(?:propri|di\s+nostra)))",
        re.I,
    ),
    "transfers": re.compile(
        r"paes[ei]\s+terz[oi]|trasferiment[oi]\s+(?:dei\s+dati\s+)?(?:all.estero|extra)|"
        r"third\s+countr|clausole\s+contrattuali\s+standard|standard\s+contractual\s+clauses|"
        r"\bscc\b|data\s+privacy\s+framework|\bdpf\b|drittland|"
        r"outside\s+(?:of\s+)?the\s+(?:eea|eu|european)|spazio\s+economico\s+europeo|"
        r"transferred\s+(?:\S+\s+){0,10}?countries|trasferi\w+\s+[^.]{0,80}(?:esterne|extra|fuori)|"
        r"adeguatezza|adequacy\s+decision|standard\s+contractual",
        re.I,
    ),
    # Art. 13(2)(a). Two wordings defeated this and both are ordinary.
    #
    # "Conserviamo i dati per il tempo necessario" did not match
    # `conserv(?:iamo|ati)\s+per`; two words in between were enough. And
    # "Non conserviamo questi dati" / "We do not store this data" is a complete
    # answer to the article, the period being none; the pattern only knew the
    # affirmative form, so a notice that answered the question by saying nothing
    # is kept was read as a notice that never answered it.
    #
    # The negative forms require the object to be *data*: "we do not store
    # cookies" and "no device storage" are statements about cookies, and
    # accepting them as a retention period would close a real finding.
    "retention": re.compile(
        r"period[oi]\s+di\s+conservazione|conservazione\s+dei\s+dati|retention|"
        r"conserv(?:iamo|ati|iamo\s+i\s+dati)[^.]{0,30}?\bper\b|"
        # one person's notice, and a period with its length: "conservo i messaggi per 12 mesi",
        # "i log vengono cancellati dopo 30 giorni"
        r"(?<!\bnon\s)\bconserv(?:o|er[òo]|eremo|ate|ato|a)\b[^.]{0,60}?\bper\s+(?:\w+\s+){0,3}?\d+\s+(?:or[ae]|giorn[oi]|settiman[ae]|mes[ei]|ann[oi])\b|"
        r"\b(?:dati|log|messaggi|e-?mail|informazioni|registri)\b[^.]{0,40}?\b(?:cancellat|eliminat)[eio]\s+"
        r"(?:\w+\s+){0,2}?(?:dopo|entro)\s+(?:\w+\s+){0,2}?\d+\s+(?:or[ae]|giorn[oi]|settiman[ae]|mes[ei]|ann[oi])\b|"
        r"non\s+conserviamo[^.]{0,25}?\bdat[io]\b|"
        r"nessuna\s+conservazione|"
        r"we\s+(?:do\s+not|don.t|never)\s+(?:store|retain|keep)\s+"
        r"(?:this\s+|any\s+|your\s+|such\s+|personal\s+)*(?:data|information|logs?)|"
        r"no\s+(?:personal\s+)?(?:data|information)\s+(?:is|are)\s+(?:stored|retained|kept)|"
        r"we\s+(?:keep|store|retain)\s+no\s+(?:personal\s+)?(?:data|information)|"
        r"(?:keeps?|retains?|retained|kept)\s+(?:this\s+|the\s+|your\s+)?(?:information|data|records?)"
        r"[^.]{0,60}?\b(?:for|until)\b|"
        r"retained\s+for|\bthe\s+time\s+necessary|per\s+il\s+tempo\s+necessario|"
        r"non\s+persistono|for\s+as\s+long\s+as|"
        r"speicherdauer",
        re.I,
    ),
    "rights": re.compile(
        r"diritt[oi]\s+(?:di\s+accesso|dell.interessato|degli\s+interessati)|"
        r"\bdiritto\s+di\s+accedere\s+ai\s+(?:tuoi\s+|suoi\s+|propri\s+)?dati\b|"
        r"\bi\s+(?:tuoi|suoi|vostri)\s+diritti\b(?!\s+(?:di|come|da)\s+(?:consumator|recesso|acquirent|client|utent))|"
        # the articles themselves, 15 to 21 or 22
        r"\bart(?:t|s|icol[oi]|icles?)?\.?\s*15\s*(?:-|–|to|through|a|al|e\s+seguenti)\s*(?:2[12]\b)|"
        r"\bask\s+(?:us|me)\s+to\s+(?:access|correct|rectify|delete|erase)\s+(?:your|the)\s+(?:personal\s+)?(?:data|information)\b|"
        r"rettifica|cancellazione|portabilit|"
        r"right\s+to\s+(?:access|erasure|rectification)|your\s+rights|betroffenenrechte",
        re.I,
    ),
    "complaint": re.compile(
        r"reclamo|garante\s+per\s+la\s+protezione|\bgarante\s+(?:della\s+|per\s+la\s+)?privacy\b|autorit[àa]\s+di\s+controllo|"
        r"supervisory\s+authority|lodge\s+a\s+complaint|aufsichtsbeh[öo]rde",
        re.I,
    ),
    "profiling": re.compile(
        r"profilazione|profiling|decision[ei]\s+automatizzat|automated\s+decision", re.I
    ),
    "last_updated": re.compile(
        r"ultim[oa]\s+aggiornamento|aggiornat[ao]\s+al|last\s+updated?|versione\s+del\s+\d|stand:|"
        r"effective\s+(?:as\s+of|date|from)|went\s+into\s+effect|valid[ao]\s+dal|in\s+vigore\s+dal|"
        r"data\s+di\s+(?:entrata\s+in\s+vigore|aggiornamento)|updated\s+on|change\s*log",
        re.I,
    ),
}

# Elements whose absence is not, by itself, a breach: the DPO exists only in
# the cases of Art. 37, the profiling paragraph only where there is automated
# decision-making, and a revision date is good practice rather than law. They
# are still reported, but never counted as a missing obligation.
ART13_CONDITIONAL: frozenset[str] = frozenset(
    # Art. 13(1)(e) says "if any" and 13(1)(f) "where applicable"; a date is good practice
    {"dpo", "profiling", "last_updated", "recipients", "transfers"}
)


# Cookie-specific elements, relevant when a cookie/tracker was observed.
COOKIE_ELEMENTS: dict[str, re.Pattern[str]] = {
    "cookie_list": re.compile(
        r"durata|scadenza|expiry|expiration|\bgiorni\b|\bmesi\b|\bsession[ei]?\b|laufzeit", re.I
    ),
    "how_to_withdraw": re.compile(
        r"disabilitar|revoca|opt-?out|impostazioni\s+del\s+browser|browser\s+settings|"
        r"withdraw|widerruf",
        re.I,
    ),
}

MIN_DOCUMENT_CHARS = 200
"""Below this a page is a stub, not a document."""

_BLOCK_OPEN = re.compile(r"<(?:(script|style)(?=[\s>/])|!--)", re.I)
_WS_RE = re.compile(r"\s+")


def _strip_blocks(text: str) -> str:
    """Remove <script> and <style> blocks, and comments, in linear time.

    This used to be `<(script|style)[^>]*>.*?</\\1>`, which rescans to the end of
    the document from every opener that never closes: 160 KB of repeated
    `<script>` took 13 s, on the event loop, before the size cap was applied.
    A tag that has no closer here has none later either, so it is looked up once.
    """
    low = text.lower()
    out: list[str] = []
    pos = 0
    unclosed: set[str] = set()
    for opener in _BLOCK_OPEN.finditer(text):
        start = opener.start()
        if start < pos:
            continue
        if opener.group(1) is None:
            # a comment: its text is in the source and on nobody's screen
            end = text.find("-->", start + 2)  # `<!-->` is a whole comment
            if end == -1:
                continue
            out.append(text[pos:start])
            out.append(" ")
            pos = end + 3
            continue
        name = opener.group(1).lower()
        if name in unclosed:
            continue
        gt = text.find(">", opener.end())
        if gt == -1:
            break
        close = low.find(f"</{name}", gt)
        end = text.find(">", close) if close != -1 else -1
        if close == -1 or end == -1:
            unclosed.add(name)
            continue
        out.append(text[pos:start])
        out.append(" ")
        pos = end + 1
    out.append(text[pos:])
    return "".join(out)


def _strip_tags(text: str) -> str:
    """Replace every `<...>` with a space, in linear time (was `<[^>]+>`, which
    rescans to the end from every `<` that has no `>` after it)."""
    out: list[str] = []
    pos = 0
    while True:
        lt = text.find("<", pos)
        if lt == -1:
            break
        gt = text.find(">", lt + 1)
        if gt == -1:
            break  # no `>` after this `<` means none after any later one
        if gt == lt + 1:  # "<>" is text
            out.append(text[pos : gt + 1])
        else:
            out.append(text[pos:lt])
            out.append(" ")
        pos = gt + 1
    out.append(text[pos:])
    return "".join(out)


@dataclass(slots=True)
class DocumentEvidence:
    kind: str  # privacy | cookie | terms | accessibility | dpo
    url: str
    status: int | None
    ok: bool
    text_len: int = 0
    error: str | None = None
    """Free text, and only ever a diagnostic: an exception's own words. Never
    a sentence for a reader: see error_key."""
    error_key: str | None = None
    error_params: dict[str, Any] = field(default_factory=dict)
    """Why this document could not be used, as a catalogue key.

    These strings reach the report. Written inline they were Italian, in an
    engine whose entire premise is that findings carry no sentences, so an
    English report could tell its reader "nessuna risposta dal server". A key
    renders in whatever language the report is asked for, which is what every
    other string in this package already does."""
    unread: bool = False
    """The site links this document and the engine could not read it: a PDF, a language it does
    not cover, a robots.txt that forbids it, a firewall. That is a limit of the reading, not a
    fact about the site, so no rule may conclude from it that the document does not exist."""
    discovery: str = ""  # how this URL was chosen, for auditability
    elements: dict[str, bool] = field(default_factory=dict)
    element_snippets: dict[str, str] = field(default_factory=dict)
    """For each element found, the passage that satisfied it, so the reader
    can check the engine read the document the way they would."""
    cookie_elements: dict[str, bool] = field(default_factory=dict)
    declared_vendors: list[str] = field(default_factory=list)  # vendor ids named in the text
    negated_vendors: list[str] = field(default_factory=list)
    """Named only inside a denial ("no advertising, no Google Ads"). Reporting
    these as declared would credit a notice for the opposite of what it says."""
    vendor_snippets: dict[str, str] = field(default_factory=dict)
    text_sha256: str = ""
    """Digest of the extracted text: pins the exact version of the document
    this analysis is about. Documents change; findings should not drift."""
    text: str = field(default="", repr=False)


# Cloudflare's email obfuscation. The address is in the markup, hex-encoded in
# an attribute, and a script swaps it in on load. Stripping tags therefore threw
# away the one thing Art. 13(1)(a) asks for, and a notice served through
# Cloudflare (which is a great many of them) read as a notice with no contact
# address, on a page where the reader plainly sees one.
#
# Substituted with a marker rather than decoded. The encoding exists to keep
# harvesters off the address, and a privacy tool that unwrapped it to print it
# into a report would be doing the harvester's work. Whether an address is there
# is the whole question; its value is not needed to answer it.
# The whole tag, not just the attribute: a marker substituted inside `<...>`
# is removed again two lines below with the tag around it.
_CF_EMAIL = re.compile(
    r'<[^<>]*(?:data-cfemail="[0-9a-fA-F]{8,}"|/cdn-cgi/l/email-protection)[^<>]*>'
)
CF_EMAIL_MARKER = " cf-protected-email "


def _to_text(html_source: str) -> str:
    txt = _CF_EMAIL.sub(CF_EMAIL_MARKER, html_source)
    txt = _strip_blocks(txt)
    txt = _strip_tags(txt)
    # entities must be resolved before matching: a notice written with &amp;
    # or &egrave; would otherwise be read differently from how it displays.
    txt = html.unescape(txt)
    return _WS_RE.sub(" ", txt).strip()


# A vendor named inside a denial is not a declared recipient; it is the
# opposite. "no advertising, no Google Ads" must not count as disclosure.
_NEGATION = re.compile(
    r"\b(no|non|nessun[ao]?|senza|niente|né|nè|neither|nor|without|we\s+do\s+not|"
    r"non\s+utilizziamo|non\s+usiamo|non\s+sono\s+presenti|assenza\s+di)\b",
    re.I,
)


# Where a denial ends inside its own sentence: "we do not sell data, we use X", "non chiede dati e
# utilizza X", "not A but X". The verb has to follow a comma or a conjunction, with no further denial
# and no "or" in between, so "we do not collect, store or use X" is still one denial.
_NEG_WORD = r"(?:no|not|non|n[ée]|nè|neither|nor|or|o|oppure|never|mai|senza|without|nessun\w*|\w+n['\u2019]t)\b"
_DENIAL_ENDS = re.compile(
    rf"(?:,|\b(?:e|ed|and|ma|but|invece|bensì)\b)\s*(?:(?!{_NEG_WORD})\w+\s+){{0,3}}?"
    r"(?:usiamo|utilizziamo|utilizza|usa|uso|utilizzo|impieghiamo|adottiamo|(?:si|ci)\s+avval(?:e|iamo)|"
    r"(?:we|i)\s+(?:do\s+)?(?:use|rely\s+on)|uses|relies\s+on)\b"
    rf"|\b(?:ma|bensì|but)\b(?!\s+{_NEG_WORD})",
    re.I,
)


def _after_denial(clause: str) -> str:
    """The part of a clause that a denial at its start no longer covers."""
    ends = list(_DENIAL_ENDS.finditer(clause))
    return clause[ends[-1].end() :] if ends else clause


# "Google Analytics non viene utilizzato", "Hotjar is not used here": the denial follows the name.
_DENIED_AFTER = re.compile(
    r"\)?\s*(?:\([^()]{0,60}\)\s*)?(?:"
    r"non\s+(?:(?:è|e'|sono|viene|vengono)\s+(?:più\s+)?)?"
    r"(?:usat|utilizzat|impiegat|attiv|present|installat|caricat|abilitat)\w*"
    r"|(?:(?:is|are)\s+(?:not|never|no\s+longer)|isn['\u2019]t|aren['\u2019]t)\s+(?:currently\s+)?"
    r"(?:used|enabled|active|present|installed|loaded|in\s+use))\b"
    # "is not used without your consent", "non viene caricato prima del consenso": it is used
    r"(?!(?:\s+\w+){0,3}?\s+(?:senza|without|prima|before|until|unless|finché|fino|se|if|salvo|per|to|for)\b)",
    re.I,
)


def _is_negated(text: str, match: re.Match[str], window: int = 90) -> bool:
    if _DENIED_AFTER.match(text, match.end()):
        return True
    before = text[max(0, match.start() - window) : match.start()]
    # only the closest clause counts: a negation before a full stop is unrelated
    clause = _after_denial(re.split(r"[.;:!?]\s", before)[-1])
    return bool(_NEGATION.search(clause))


def _snippet(text: str, match: re.Match[str] | None, width: int = 110) -> str:
    if match is None:
        return ""
    start = max(0, match.start() - width // 2)
    end = min(len(text), match.end() + width // 2)
    return ("… " if start else "") + text[start:end].strip() + (" …" if end < len(text) else "")


# Product names that are also ordinary words: only the capitalised form is the product.
_ORDINARY_WORDS = frozenset({"clarity", "plausible"})


def _mentions(text: str, alias: str) -> Iterator[re.Match[str]]:
    if alias in _ORDINARY_WORDS:
        return re.finditer(rf"(?<!\w)(?:{alias.capitalize()}|{alias.upper()})(?!\w)", text)
    return re.finditer(rf"(?<!\w){re.escape(alias)}(?!\w)", text, re.I)


# "Follow us on Facebook", "Source on GitHub": a link to a profile is where the site publishes, not a
# recipient of the visitor's data. A link to the company's own policy or help page is another matter.
_PROFILE_LINK = re.compile(
    r"<a\b[^<>]*?\bhref=[\"']?https?://(?:[\w-]+\.)*(?:facebook|instagram|linkedin|twitter|x|youtube|tiktok|"
    r"github|vimeo)\.com/(?![^\"'<>\s]*(?:privacy|polic|legal|terms|cookie|help|about|setting|business|ads))"
    r"[^\"'<>\s]+[^<>]*>",
    re.I,
)


def _without_profile_links(html_source: str) -> str:
    out: list[str] = []
    pos = 0
    low = html_source.lower()
    for link in _PROFILE_LINK.finditer(html_source):
        if link.start() < pos:
            continue
        end = low.find("</a", link.end())
        if end == -1:
            break
        out.append(html_source[pos : link.start()])
        pos = end
    out.append(html_source[pos:])
    return "".join(out)


def _affirmed(text: str, alias: str) -> bool | None:
    """True if `alias` is mentioned outside a denial, False if only inside one."""
    seen = None
    for m in _mentions(text, alias):
        if not _is_negated(text, m):
            return True
        seen = False
    return seen


def _declared_vendors(text: str, vendors: list[Vendor]) -> tuple[list[str], list[str]]:
    """Which vendors the document names, and which it names only to deny.

    Word-boundary matching, not substring: an Italian notice mentioning
    "Vercelli" does not declare Vercel, and "metà" does not declare Meta.
    Returns (dichiarati, negati).
    """
    declared: list[str] = []
    negated: list[str] = []
    for v in vendors:
        cookie_denied = False
        for alias in sorted(aliases_for(v.id)):
            mention = _affirmed(text, alias) if alias else None
            if mention is None:
                continue
            if mention:
                declared.append(v.id)
                break
            if alias.startswith("_"):
                # "we set no _ga cookie" is about the cookie: the names still to come decide
                cookie_denied = True
                continue
            negated.append(v.id)
            break
        else:
            if cookie_denied:
                negated.append(v.id)
    return sorted(set(declared)), sorted(set(negated))


# A bare address is easy to deny in more ways than a product name, and a missed denial silences a
# finding, so this path reads more negations than the vendor one.
_HOST_DENIAL = re.compile(
    _NEGATION.pattern
    + r"|\b(never|not|mai|removed|rimoss[oaie]|nothing|none|cannot|dont|stopped|avoid(?:s|ed)?|blocks?|blocked|"
    r"nulla|bloccat[oaie]|evitiamo)\b|n['\u2019]t\b",
    re.I,
)


def _own_domain(host: str) -> str:
    """The private-suffix domain: what one customer of a shared platform controls."""
    parts = tldextract.extract(host, include_psl_private_domains=True)
    return f"{parts.domain}.{parts.suffix}" if parts.domain and parts.suffix else host


def names_every_host(text: str, hosts: list[str]) -> bool:
    """Whether the notice accounts for every host of one unknown third party.

    A host is accounted for when it is written, or when it is not mentioned and a sibling under the
    same own domain is: a notice that says `use.example-fonts.net` has named the recipient, whether
    or not it lists the address the statistics go to. A host it mentions only to deny is not.
    """
    said = {host: host_mention(text, host) for host in hosts}
    named = {_own_domain(host.lower().strip(".")) for host, mention in said.items() if mention}
    return bool(hosts) and all(
        mention or (mention is None and _own_domain(host.lower().strip(".")) in named)
        for host, mention in said.items()
    )


def names_host(text: str, host: str) -> bool:
    """Whether a notice writes `host`, or the bare domain it belongs to, other than to deny it."""
    return bool(host_mention(text, host))


def host_mention(text: str, host: str) -> bool | None:
    """True if the notice writes `host` or its bare domain, False if only to deny it, None if never.

    The catalogue recognises vendors by name. A host it does not know has no name but its address.
    The domain is the private-suffix one, so naming one tenant of a shared platform
    (`a.workers.dev`) says nothing about another, and an e-mail address names nobody.
    """
    if not host:
        return None
    host = host.lower().strip(".")
    own = _own_domain(host)
    # anchored at a word start: unanchored, an unbroken run of text made this quadratic
    low = re.sub(r"(?<!\S)[^\s@]*@\S*", " ", text.lower())
    # their full stops would cut a sentence in two and lose the denial before them
    low = re.sub(r"\b(?:e\.g\.|i\.e\.|ad\s+es\.|p\.\s?es\.)", " ", low)
    pattern = rf"(?<![\w.-])(?:{re.escape(host)}|{re.escape(own)})(?![\w-]|\.\w)"
    seen: bool | None = None
    for match in re.finditer(pattern, low):
        before = _after_denial(re.split(r"[.;!?]\s", low[max(0, match.start() - 200) : match.start()])[-1])
        after = re.split(r"[.;:!?](?:\s|$)", low[match.end() : match.end() + 160])[0]
        if not _HOST_DENIAL.search(before) and not _HOST_DENIAL.search(after):
            return True
        seen = False
    return seen


# A refusal or a failure of the moment. A 404 is different: the site says there is nothing there.
_NOT_AN_ABSENCE = frozenset({401, 403, 408, 425, 429})
_READ_LANGUAGES = frozenset({"", "it", "en", "de"})

# The section a fragment points at, as the reader who follows the link sees it.
_SECTION_JS = """(id) => {
  const el = document.getElementById(id) || document.getElementsByName(id)[0];
  return el ? el.outerHTML : '';
}"""


def _is_page(content_type: str) -> bool:
    return content_type.startswith("text/") or "html" in content_type or "xml" in content_type


async def _page_language(page) -> str:
    """The primary subtag of `<html lang>`, or an empty string."""
    declared = await page.evaluate("() => document.documentElement.lang || ''")
    return str(declared).replace("_", "-").split("-")[0].strip().lower()


async def _settled_text(page, url: str, kind: str, settings: Settings) -> tuple[str, str]:
    """The document's text, and the same without links to social profiles, given the time a page that writes itself with a script needs.

    Read once at 700 ms, a notice rendered by the site's own code was an empty page, and an empty
    page was a missing notice. The wait ends as soon as the text reads like the document.
    """
    fragment = unquote(urlsplit(url).fragment)
    deadline = time.monotonic() + settings.wait_after_load_ms / 1000
    await page.wait_for_timeout(700)
    while True:
        source = await page.content()
        text = _to_text(source)
        if fragment and not fragment.startswith(("/", "!")):
            section_source = await page.evaluate(_SECTION_JS, fragment)
            section = _to_text(section_source)
            if len(section) > MIN_DOCUMENT_CHARS and looks_like(kind, section):
                text, source = section, section_source
        if len(text) > MIN_DOCUMENT_CHARS and looks_like(kind, text):
            break
        if time.monotonic() >= deadline:
            break
        await page.wait_for_timeout(400)
    limit = settings.document_max_bytes
    return text[:limit], _to_text(_without_profile_links(source))[:limit]


async def fetch_document(
    browser: Browser,
    url: str,
    kind: str,
    settings: Settings = DEFAULTS,
    user_agent: str | None = None,
    discovery: str = "",
    limiter: PerHostLimiter | None = None,
) -> DocumentEvidence:
    """Open one legal document the same way a visitor would, and read it.

    `limiter` is the scan's per-host budget. A document is a page load like any
    other, so it waits its turn: the promise is one load per second per host,
    not one load per second except for the legal documents.
    """

    ev = DocumentEvidence(kind=kind, url=url, status=None, ok=False, discovery=discovery)
    # An address the engine guessed proves nothing by failing; one the site links does.
    linked = discovery != FALLBACK_WHY
    context = await new_context(browser, user_agent or UA, settings)
    page = await context.new_page()
    try:
        if limiter is not None:
            await limiter.wait(urlsplit(url).netloc)
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=settings.nav_timeout_ms)
        ev.status = resp.status if resp else None
        content_type = (resp.headers.get("content-type", "") if resp else "").split(";")[0].strip().lower()
        if resp is not None and resp.status < 400 and content_type and not _is_page(content_type):
            ev.error_key = "documents.error.not_a_page"
            ev.error_params = {"type": content_type}
            ev.unread = linked
            return ev
        if resp is not None and resp.status >= 400:
            text = _to_text(await page.content())[: settings.document_max_bytes]
        else:
            text, vendor_text = await _settled_text(page, url, kind, settings)
        ev.text = text
        ev.text_len = len(text)
        reachable = bool(resp and resp.status < 400 and ev.text_len > MIN_DOCUMENT_CHARS)
        if resp is None:
            ev.error_key = "documents.error.no_response"
        elif resp.status >= 400:
            ev.error_key = "documents.error.http_status"
            ev.error_params = {"status": resp.status}
            ev.unread = linked and (resp.status >= 500 or resp.status in _NOT_AN_ABSENCE)
        elif ev.text_len <= MIN_DOCUMENT_CHARS:
            ev.error_key = "documents.error.too_short"
            ev.error_params = {"n": ev.text_len}
        # A reachable page is not yet the document: verify it reads like one.
        # This is what keeps an article *about* privacy from being mistaken
        # for the privacy notice.
        ev.ok = reachable and looks_like(kind, text)
        if reachable and not ev.ok:
            ev.error_key = "documents.error.not_recognisable"
            ev.error_params = {"kind": kind}
            if kind == "privacy" and (
                is_foreign_notice(text) or await _page_language(page) not in _READ_LANGUAGES
            ):
                ev.error_key = "documents.error.language"
                ev.error_params = {}
                ev.unread = linked
        if ev.ok:
            ev.text_sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
            for k, pat in ART13_ELEMENTS.items():
                m = pat.search(text)
                ev.elements[k] = bool(m)
                if m:
                    ev.element_snippets[k] = _snippet(text, m)
            ev.cookie_elements = {k: bool(pat.search(text)) for k, pat in COOKIE_ELEMENTS.items()}
            ev.declared_vendors, ev.negated_vendors = _declared_vendors(vendor_text, all_vendors())
            for vendor in all_vendors():
                if vendor.id not in ev.declared_vendors:
                    continue
                for alias in sorted(aliases_for(vendor.id)):
                    # the quoted passage is the one that declares, not a denial
                    found = _mentions(vendor_text, alias)
                    m = next((hit for hit in found if not _is_negated(vendor_text, hit)), None)
                    if m:
                        ev.vendor_snippets[vendor.id] = _snippet(vendor_text, m)
                        break
    except Exception as e:
        ev.error = f"{type(e).__name__}: {e}"
        if "Download is starting" in str(e):  # a file, which the browser saves instead of showing
            ev.error_key = "documents.error.not_a_page"
            ev.error_params = {"type": "download"}
            ev.unread = linked
        elif isinstance(e, PlaywrightTimeout):
            ev.error_key = "documents.error.timeout"
            ev.unread = linked
    finally:
        await context.close()
    return ev


async def fetch_documents(
    browser: Browser,
    links: list[tuple[str, str, str]],
    settings: Settings = DEFAULTS,
    user_agent: str | None = None,
    limiter: PerHostLimiter | None = None,
) -> list[DocumentEvidence]:
    """`links` is a list of (kind, url, discovery), already prioritised."""

    out: list[DocumentEvidence] = []
    for kind, url, why in links[: settings.max_documents]:
        out.append(
            await fetch_document(browser, url, kind, settings, user_agent, discovery=why, limiter=limiter)
        )
    return out


def doc_to_dict(ev: DocumentEvidence, include_text: bool = False) -> dict[str, Any]:
    d = {
        "kind": ev.kind,
        "url": ev.url,
        "status": ev.status,
        "ok": ev.ok,
        "text_len": ev.text_len,
        "error": ev.error,
        "error_key": ev.error_key,
        "error_params": ev.error_params,
        **({"unread": True} if ev.unread else {}),
        "discovery": ev.discovery,
        "text_sha256": ev.text_sha256,
        "elements": ev.elements,
        "element_snippets": ev.element_snippets,
        "cookie_elements": ev.cookie_elements,
        "declared_vendors": ev.declared_vendors,
        "negated_vendors": ev.negated_vendors,
        "vendor_snippets": ev.vendor_snippets,
    }
    if include_text:
        d["text"] = ev.text
    return d
