"""Sentences an ordinary notice contains, and what the engine must conclude from them."""

from __future__ import annotations

import pytest

from scanprivacy.core.target import TargetRefused, check_observed_peers, check_public_target
from scanprivacy.i18n.translator import Translator
from scanprivacy.knowledge.registry import all_vendors, vendor_for
from scanprivacy.observe.docs import ART13_ELEMENTS, _declared_vendors, names_every_host

VENDORS = {v.id: v for v in all_vendors()}


@pytest.mark.parametrize(
    "vendor,text",
    [
        ("google-analytics", "Non vendiamo i dati, usiamo Google Analytics per le statistiche."),
        ("hotjar", "Il sito non richiede registrazione e utilizza Hotjar."),
        ("google-analytics", "We do not sell your data, we use Google Analytics to count visits."),
        ("google-analytics", "Non usiamo Hotjar ma Google Analytics."),
        ("stripe", "This site sets no advertising cookies and uses Stripe for payments."),
    ],
)
def test_a_denial_of_something_else_does_not_deny_the_vendor(vendor, text):
    assert _declared_vendors(text, [VENDORS[vendor]]) == ([vendor], [])


@pytest.mark.parametrize(
    "vendor,text",
    [
        ("google-analytics", "Non raccogliamo dati né utilizziamo Google Analytics."),
        ("google-analytics", "Non vendiamo i dati e non usiamo Google Analytics."),
        ("google-analytics", "Non vendiamo dati, non li cediamo e non utilizziamo Google Analytics."),
        ("google-analytics", "We do not collect, store or use Google Analytics data."),
        ("google-analytics", "We do not track you, nor do we use Google Analytics."),
        ("hotjar", "Il sito non utilizza Hotjar."),
        ("google-analytics", "No advertising, no Google Analytics."),
        ("hotjar", "We use no analytics but not Hotjar."),
    ],
)
def test_a_denial_that_reaches_the_vendor_still_denies_it(vendor, text):
    assert _declared_vendors(text, [VENDORS[vendor]]) == ([], [vendor])


def test_adobe_fonts_is_known_and_named_by_the_notice_that_names_it():
    assert {vendor_for(h).id for h in ("use.typekit.net", "p.typekit.net")} == {"adobe-fonts"}
    assert vendor_for("dpm.demdex.net").id == "adobe-analytics"
    assert _declared_vendors("I caratteri sono forniti da Adobe Fonts.", [VENDORS["adobe-fonts"]])[0]
    assert VENDORS["adobe-fonts"].remediation.pattern != "self_host_asset", "its licence forbids it"
    assert VENDORS["adobe-fonts"].consent_class.value == "uncertain", "no cookie is set to serve the fonts"


@pytest.mark.parametrize(
    "text,hosts,expected",
    [
        ("Fonts come from use.fonts-x.net.", ["use.fonts-x.net", "p.fonts-x.net"], True),
        ("We use use.fonts-x.net. We do not use p.fonts-x.net.", ["use.fonts-x.net", "p.fonts-x.net"], False),
        ("Our API runs at a.workers.dev.", ["a.workers.dev", "b.workers.dev"], False),
        ("Nothing is said.", ["use.fonts-x.net"], False),
        ("Fonts come from use.fonts-x.net.", [], False),
    ],
    ids=["a-sibling-named", "a-sibling-denied", "another-tenant", "none-named", "no-hosts"],
)
def test_naming_one_address_of_a_recipient_names_the_recipient(text, hosts, expected):
    assert names_every_host(text, hosts) is expected


@pytest.mark.parametrize(
    "key,text",
    [
        ("controller", "Il titolare è Mario Rossi, fotografo."),
        ("controller", "Chi è la titolare Anna Verdi"),
        ("controller", "Titolare: Rossi srl, via Roma 1"),
        ("controller", "Titolare e responsabile del trattamento è la società"),
        ("controller", "Il titolare dei tuoi dati sono io"),
        ("rights", "I tuoi diritti. Puoi chiedermi di accedere ai tuoi dati"),
        ("rights", "Puoi esercitare i diritti previsti dagli articoli 15-22 del GDPR"),
        ("rights", "ai sensi degli artt. 15 a 22"),
        ("rights", "You can ask us to delete your data"),
        ("rights", "Diritti degli interessati"),
        ("purposes", "Userò il tuo indirizzo email solo per risponderti."),
        ("purposes", "Trattiamo i dati per rispondere alle richieste."),
        ("purposes", "I tuoi dati servono a rispondere."),
        ("retention", "Conservo i messaggi per 12 mesi."),
        ("retention", "Conserverò le email per un massimo di 6 mesi."),
        ("retention", "I log vengono cancellati dopo 30 giorni."),
        ("complaint", "Puoi rivolgerti al Garante Privacy."),
    ],
)
def test_plain_wordings_are_understood(key, text):
    assert ART13_ELEMENTS[key].search(text)


@pytest.mark.parametrize(
    "key,text",
    [
        ("controller", "Il titolare della carta deve firmare."),
        ("controller", "Il titolare è tenuto a pagare entro 30 giorni."),
        ("controller", "Chi è il titolare del ristorante?"),
        ("rights", "I tuoi diritti di consumatore: recesso entro 14 giorni"),
        ("rights", "Aperto dalle 15 alle 22, articolo 15 euro"),
        ("purposes", "Non usiamo i tuoi dati per profilarti."),
        ("purposes", "Trattiamo i dati per 12 mesi."),
        ("purposes", "Usiamo il legno per costruire mobili."),
        ("retention", "Conservo le bottiglie in cantina."),
        ("retention", "Non conservo nulla per 12 mesi."),
        ("retention", "L'ordine viene spedito entro 3 giorni."),
        ("complaint", "Il garante della concorrenza"),
    ],
)
def test_the_look_alikes_are_not(key, text):
    assert not ART13_ELEMENTS[key].search(text)


@pytest.mark.parametrize("locale", ["it", "en"])
def test_the_referrer_text_does_not_say_every_browser_sends_the_whole_address(locale):
    text = Translator.for_locale(locale).rule("PM-SEC-02", "description")
    assert "ogni richiesta verso terze parti porta con sé" not in " ".join(text.split())
    assert "every request to a third party carries the full" not in " ".join(text.split())


@pytest.mark.parametrize("address", ["100.64.0.1", "100.100.100.200", "168.63.129.16"])
def test_addresses_internal_to_a_provider_are_refused(address):
    with pytest.raises(TargetRefused):
        check_public_target(f"http://{address}/")
    with pytest.raises(TargetRefused):
        check_observed_peers([address])


@pytest.mark.parametrize("address", ["1.1.1.1", "8.8.8.8", "[2606:4700:4700::1111]"])
def test_public_addresses_still_pass(address):
    assert check_public_target(f"http://{address}/").addresses


def test_a_key_that_is_not_ascii_is_a_wrong_key_and_not_a_server_error(monkeypatch):
    from fastapi.testclient import TestClient

    from scanprivacy.api import app

    client = TestClient(app, raise_server_exceptions=False)
    monkeypatch.setenv("SCANPRIVACY_API_KEY", "k" * 20)
    assert client.get("/v1/locales", headers={"X-API-Key": b"caff\xe8"}).status_code == 401
    assert client.get("/v1/locales", headers={"X-API-Key": "k" * 20}).status_code == 200
    monkeypatch.setenv("SCANPRIVACY_API_KEY", "perché-una-chiave-lunga")
    assert client.get("/v1/locales", headers={"X-API-Key": "perché-una-chiave-lunga".encode()}).status_code == 200
