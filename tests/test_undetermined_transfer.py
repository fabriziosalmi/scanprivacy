"""A country nobody established is not "outside the EEA".

A scan of a site using GoatCounter reported a high finding, "a party established in unknown", as an
observed transfer. The only ground for it was a `.com`; the operator is in Ireland and the servers
are in Finland and Germany. These tests hold the difference between a fact and the lack of one.
"""

from __future__ import annotations

import pytest
from test_dpia import _page, _request

from scanprivacy.analyze.context import build_context
from scanprivacy.analyze.dpia import transfer_assessments
from scanprivacy.analyze.engine import evaluate, load_rules
from scanprivacy.core.enums import TransferScope
from scanprivacy.i18n.translator import Translator
from scanprivacy.knowledge.registry import all_vendors, is_extra_eea, transfer_scope, vendor_for
from scanprivacy.report.render import render_finding


def _transfer_findings(*hosts: str):
    page = _page()
    page.requests = [_request(host) for host in hosts]
    return [f for f in evaluate(build_context([page]), load_rules()) if f.rule_id.startswith("PM-TRF")]


def test_a_generic_domain_says_nothing_about_the_country():
    assert transfer_scope("cdn.nobody-knows-this.com") is TransferScope.UNDETERMINED
    assert is_extra_eea("cdn.nobody-knows-this.com") is False
    assert transfer_scope("cdn.nobody-knows-this.de") is TransferScope.EEA
    assert transfer_scope("cdn.nobody-knows-this.ch") is TransferScope.ADEQUACY


def test_an_unknown_country_is_reported_once_and_not_as_a_transfer():
    assert [(f.rule_id, f.severity.value) for f in _transfer_findings("cdn.nobody-knows-this.com")] == [
        ("PM-TRF-03", "medium")
    ]


def test_a_documented_transfer_is_still_high():
    assert [(f.rule_id, f.severity.value) for f in _transfer_findings("fonts.gstatic.com")] == [("PM-TRF-01", "high")]


@pytest.mark.parametrize("locale", ["en", "it"])
def test_the_text_does_not_print_the_missing_value(locale):
    (finding,) = _transfer_findings("cdn.nobody-knows-this.com")
    rendered = render_finding(finding, Translator.for_locale(locale, strict=True))
    text = f"{rendered.title} {rendered.description}"
    assert "unknown" not in text and "⟦" not in text


def test_no_catalogued_vendor_states_a_transfer_from_an_unknown_country():
    wrong = [v.id for v in all_vendors() if v.jurisdiction == "unknown" and v.transfer is not TransferScope.UNDETERMINED]
    assert wrong == []


def test_an_unknown_country_still_has_to_be_assessed():
    page = _page()
    page.requests = [_request("cdn.nobody-knows-this.com")]
    assert [a.transfer for a in transfer_assessments(build_context([page]))] == ["undetermined"]


def test_goatcounter_is_one_vendor_inside_the_eea():
    assert {vendor_for(h).id for h in ("gc.zgo.at", "ambra.goatcounter.com", "goatcounter.com")} == {"goatcounter"}
    assert _transfer_findings("gc.zgo.at", "ambra.goatcounter.com") == []
