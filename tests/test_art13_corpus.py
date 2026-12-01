"""The Art. 13 detectors, held to what was measured on real notices.

The corpus (tests/corpus/art13) is 21 public privacy notices with every element labelled by
reading them, each "present" backed by a quote. The texts are not stored (they are other
people's documents): the full measurement needs `tools/art13/fetch.py` and is documented in
docs/art13-measurement.md. What runs offline, here, is what protects it:

- the labels are well-formed and every one traces to a document in the manifest;
- every labelled quote that the detector matched when the corpus was pinned still matches,
  so no change can quietly lose a wording the engine already understood;
- the wordings the detectors were widened to catch are caught, and the look-alikes that would
  have made an element true everywhere are not.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scanprivacy.observe.docs import ART13_ELEMENTS

CORPUS = Path(__file__).resolve().parents[1] / "tests" / "corpus" / "art13"
MANIFEST = json.loads((CORPUS / "manifest.json").read_text(encoding="utf-8"))
LABELS = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((CORPUS / "labels").glob("*.json"))}
PINNED = [tuple(pair) for pair in json.loads((CORPUS / "pinned.json").read_text(encoding="utf-8"))]


def test_every_document_has_labels_for_every_element_and_the_other_way_round():
    assert set(LABELS) == set(MANIFEST)
    for doc_id, data in LABELS.items():
        assert set(data["elements"]) == set(ART13_ELEMENTS), doc_id
        entry = MANIFEST[doc_id]
        assert entry["url"].startswith("https://") and len(entry["sha256"]) == 64, doc_id
        assert entry["lang"] in {"it", "en"}, doc_id


def test_a_present_label_carries_a_short_quote_and_an_absent_one_does_not():
    for doc_id, data in LABELS.items():
        for key, element in data["elements"].items():
            if element["present"]:
                assert element["quote"] and len(element["quote"]) <= 300, f"{doc_id}.{key}"
            else:
                assert element["quote"] is None, f"{doc_id}.{key}"


@pytest.mark.parametrize("doc_id,key", PINNED, ids=[f"{d}.{k}" for d, k in PINNED])
def test_a_wording_the_engine_understood_when_the_corpus_was_pinned_is_still_understood(doc_id, key):
    quote = LABELS[doc_id]["elements"][key]["quote"]
    assert ART13_ELEMENTS[key].search(quote), f"{key} no longer recognises: {quote[:120]!r}"


def test_the_pinned_set_is_not_quietly_emptied():
    assert len(PINNED) >= 120
    with_positives = {d for d, data in LABELS.items() if any(e["present"] for e in data["elements"].values())}
    assert {d for d, _ in PINNED} <= with_positives
    assert len(with_positives - {d for d, _ in PINNED}) <= 2, "documents whose every quote the detector now misses"



# Wordings found in the corpus that the detectors originally missed (and now catch).
CAUGHT = [
    ("controller", "are titolari del trattamento dei dati personali raccolti"),
    ("controller", "Different companies are the controller (or co-controller) of personal information"),
    ("controller", "the Controller of your personal information is the main subsidiary"),
    ("purposes", "We use this information to process and evaluate applications"),
    ("purposes", "We collect and use information to improve our business operations"),
    ("purposes", "We use the information you provide in the following ways"),
    ("purposes", "We process your data for the following purposes: delivery and security."),
    ("purposes", "The data is processed for one purpose only: to deliver the pages you request."),
    ("purposes", "Your data is processed for a single purpose, delivering the site."),
    ("purposes", "I dati sono trattati per un unico scopo: erogare il sito."),
    ("purposes", "Trattiamo i dati per i seguenti scopi: erogazione e sicurezza."),
    ("recipients", "Our email management vendors are SalesForce and Mailchimp"),
    ("recipients", "The Commission's contractors are bound by a contractual clause"),
    ("recipients", "I Suoi dati potranno essere comunicati a soggetti terzi"),
    ("transfers", "information may be transferred from the U.S. to other countries"),
    ("transfers", "trasferire i dati in regioni esterne allo Spazio Economico Europeo"),
    ("retention", "records, which are retained for 10 years from the date of last payment"),
    ("retention", "The Commission only keeps this information for the time necessary"),
    ("retention", "I dati di navigazione non persistono per più di novanta giorni"),
    ("last_updated", "This Privacy Policy is effective as of November 4th, 2025."),
    ("last_updated", "Valida dal 12 giugno 2026"),
    # found on static project sites, whose whole list of recipients is who hosts them
    ("recipients", "The pages are hosted by GitHub, Inc. (USA) through GitHub Pages."),
    ("recipients", "It is served by GitHub, Inc. behind Cloudflare, Inc."),
    ("recipients", "Il sito è ospitato da GitHub."),
    ("purposes", "GitHub processes your IP address to serve it and protect it against abuse."),
    ("purposes", "The data is used only to see which pages are read."),
    ("purposes", "Trattiamo l'indirizzo IP per erogare la pagina."),
]

# Look-alikes the same widening must not accept: each would make an element true on a
# notice that never made the statement, and a finding that can never fire is worth nothing.
NOT_CAUGHT = [
    ("controller", "Plug a game controller into the console"),
    ("controller", "The domain controller replicates the directory"),
    ("recipients", "We do not use third-party cookies and we link to third party websites"),
    ("purposes", "We use cookies to remember your language"),
    ("purposes", "We use JavaScript to render the page"),
    ("purposes", "This content is provided for general informational purposes only."),
    ("purposes", "Il testo ha uno scopo puramente illustrativo."),
    ("purposes", "We do not process your data for the following purposes: marketing."),
    ("purposes", "You may not copy this content for the following purposes: resale."),
    ("purposes", "Non trattiamo i tuoi dati per i seguenti scopi."),
    ("purposes", "È vietato usare i contenuti per i seguenti scopi: rivendita."),
    ("purposes", "Il servizio è per un solo scopo ricreativo."),
    ("transfers", "You can transfer money between your own accounts"),
    ("retention", "Please keep this page for your reference"),
    ("last_updated", "Our security measures are effective against attacks"),
    ("last_updated", "We updated our logo and the colour of the buttons"),
    ("recipients", "Fonts and scripts are served by this domain only."),
    ("recipients", "Images are served by the same host."),
    ("recipients", "I font sono ospitati su questo dominio."),
    ("purposes", "We are happy to serve our community."),
    ("recipients", "This policy does not cover links to websites that are hosted by other organisations."),
    ("recipients", "La presente informativa non si applica ai siti raggiungibili tramite link e ospitati da terzi."),
    ("recipients", "Questa informativa non riguarda le pagine ospitate da altri siti."),
    ("recipients", "This hosted by the way is great."),
    ("recipients", "Open source software served by a CDN."),
    ("recipients", "Our annual conference is hosted by the University of Genoa."),
    ("recipients", "Il sito è ospitato da noi."),
    ("recipients", "Il sito è ospitato su un nostro server."),
    ("recipients", "The site is hosted by my own server."),
    ("purposes", "The outage was caused only to a few users."),
    ("purposes", "This logo may be used only to link to our home page."),
    ("purposes", "Il materiale può essere usato solo per uso personale."),
    ("purposes", "They cannot be used only to identify you."),
    ("purposes", "We aim to serve the site visitors with passion."),
]


@pytest.mark.parametrize("key,text", CAUGHT)
def test_the_widened_detectors_catch_the_wordings_that_were_missed(key, text):
    assert ART13_ELEMENTS[key].search(text), text


@pytest.mark.parametrize("key,text", NOT_CAUGHT)
def test_the_widened_detectors_do_not_accept_look_alikes(key, text):
    assert not ART13_ELEMENTS[key].search(text), text
