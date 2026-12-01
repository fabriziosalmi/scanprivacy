"""An unknown host that the privacy notice names by its address is declared.

Found on sites whose notice read "an instance run by the publisher at umami.example.net": the engine
reported the service as not named, because it only knows vendors by name.
"""

from __future__ import annotations

import pytest

from scanprivacy.analyze.context import build_context
from scanprivacy.analyze.engine import evaluate, load_rules
from scanprivacy.config import RULES_DIR
from scanprivacy.observe.browser import Observation, Request
from scanprivacy.observe.docs import DocumentEvidence, names_host

NOTICE = (
    "Page-view statistics with Umami, an open-source tool, on an instance run by the publisher at "
    "umami.edge99.net: no analytics company receives the data."
)


def _site(notice: str, kind: str = "privacy"):
    obs = Observation(url="https://x.it", final_url="https://x.it/", load_ok=True, status=200)
    obs.requests = [
        Request("https://x.it/", "x.it", "GET", "/", 200, "text/html", "document"),
        Request("https://umami.edge99.net/s.js", "umami.edge99.net", "GET", "/s.js", 200, "application/javascript", "script"),
    ]
    doc = DocumentEvidence(kind=kind, url="https://x.it/privacy", status=200, ok=True, text_len=len(notice))
    doc.text = notice
    return build_context(obs, [doc], None)


def _findings(ctx) -> set[str]:
    return {f.rule_id for f in evaluate(ctx, load_rules(RULES_DIR))}


def test_a_host_the_notice_names_is_not_reported_as_undeclared():
    ctx = _site(NOTICE)
    assert "PM-DIS-01" not in _findings(ctx)
    (fact,) = [v for v in ctx.third_party_vendors if not v.vendor.known]
    assert fact.declared and fact.declared_in == ["privacy"]


@pytest.mark.parametrize(
    "notice",
    ["We count visits with a statistics tool.", "We do not use edge99.net or any other service.",
     "See notedge99.net and edge99.network for something else."],
    ids=["not-named", "named-to-deny-it", "another-domain"],
)
def test_it_still_fires_when_the_notice_does_not_say_who_receives_the_data(notice):
    assert "PM-DIS-01" in _findings(_site(notice))


@pytest.mark.parametrize(
    "text,host,expected",
    [
        ("hosted at edge99.net.", "umami.edge99.net", True),
        ("(https://stats.edge99.net/privacy)", "stats.edge99.net", True),
        ("served by radio.example.org : playing sends no cookie there.", "radio.example.org", True),
        ("un servizio senza alcun invio a edge99.net", "edge99.net", False),
        ("Our own API runs at api.acme.workers.dev.", "stealer-x.workers.dev", False),
        ("The demo is at acme-demo.herokuapp.com.", "evil-tracker.herokuapp.com", False),
        ("Write to our DPO: dpo@studio-web.it.", "cdn.studio-web.it", False),
        ("See www.studio-web.it for details.", "cdn.studio-web.it", False),
        ("We never send anything to tracker-x.io.", "tracker-x.io", False),
        ("This site does not load anything from tracker-x.io.", "tracker-x.io", False),
        ("We don't use tracker-x.io.", "tracker-x.io", False),
        ("tracker-x.io is not used on this website.", "tracker-x.io", False),
        ("We have removed tracker-x.io from our pages.", "tracker-x.io", False),
        ("We do not use the following: tracker-x.io.", "tracker-x.io", False),
        ("", "edge99.net", False),
    ],
)
def test_naming_a_host(text, host, expected):
    assert names_host(text, host) is expected


@pytest.mark.parametrize("kind", ["terms", "accessibility"])
def test_only_the_privacy_or_cookie_notice_can_declare(kind):
    (fact,) = [v for v in _site(NOTICE, kind).third_party_vendors if not v.vendor.known]
    assert not fact.declared
