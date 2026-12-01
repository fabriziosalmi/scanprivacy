"""Cases a second adversarial reading reproduced before 0.1.7. Each one either silenced a finding,
put something that may be a secret in a title, crashed, or took seconds on unusual text.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from scanprivacy.knowledge.registry import all_vendors
from scanprivacy.observe.docs import ART13_ELEMENTS, _declared_vendors, names_host
from scanprivacy.report.render import observed_name

VENDORS = {v.id: v for v in all_vendors()}


@pytest.mark.parametrize(
    "vendor,text",
    [
        ("google-fonts", "We do not use Google Fonts. All web fonts are served from our own server."),
        ("google-fonts", "Non utilizziamo Google Fonts: i web fonts sono ospitati sul nostro server."),
        ("google-ads", "Non usiamo Google Ads né DoubleClick. La pubblicità presente è venduta direttamente da noi."),
        ("sharethis", "We do not use AddThis. Our share buttons are plain links that load nothing."),
        ("google-analytics", "We do not set _ga cookies. We do not use Google Analytics."),
        ("google-analytics", "We set no _ga cookie."),
    ],
)
def test_a_denied_product_is_not_declared_by_a_description_of_what_replaces_it(vendor, text):
    assert _declared_vendors(text, [VENDORS[vendor]]) == ([], [vendor])


@pytest.mark.parametrize(
    "key,text",
    [
        ("recipients", "These external websites are hosted by third parties and we accept no responsibility for them."),
        ("recipients", "The linked sites are hosted by their respective owners; we are not liable for their content."),
        ("recipients", "The other websites are hosted by independent organisations."),
        ("recipients", "These pages are hosted by others and are outside our control."),
        ("recipients", "This site is hosted by me on my own server."),
        ("recipients", "Il sito è ospitato su un server proprio."),
        ("recipients", "Il sito è ospitato su server di nostra proprietà."),
        ("purposes", "Your data won't be used for the following purposes: advertising"),
        ("purposes", "Nessun dato è trattato per i seguenti scopi: marketing"),
        ("purposes", "You cannot use our data for the following purposes"),
        ("purposes", "We refuse to process data for the following purposes"),
        ("purposes", "Your data isn't processed for the following purposes"),
        ("purposes", "Unfortunately we are unable to serve the page."),
        ("purposes", "Disabling cookies makes it impossible to serve the page."),
    ],
)
def test_a_sentence_that_states_nothing_does_not_satisfy_the_element(key, text):
    assert not ART13_ELEMENTS[key].search(text)


@pytest.mark.parametrize(
    "text",
    [
        "We load nothing from cdn.tracker-x.com.",
        "Nothing is sent to cdn.tracker-x.com.",
        "None of your data reaches cdn.tracker-x.com.",
        "We do not use external services, e.g. cdn.tracker-x.com, on this site.",
        "Non carichiamo, ad es. da cdn.tracker-x.com, alcun file.",
        "We cannot load files from cdn.tracker-x.com.",
        "We stopped using cdn.tracker-x.com in 2023.",
        "We dont use cdn.tracker-x.com.",
        "cdn.tracker-x.com is blocked.",
    ],
)
def test_more_ways_of_denying_a_host(text):
    assert not names_host(text, "cdn.tracker-x.com")


def test_unbroken_text_does_not_stall_the_scan():
    started = time.perf_counter()
    assert not names_host("a" * 200_000, "cdn.tracker-x.com")
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize(
    "url,name",
    [
        ("https://example.com/9f8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d", "example.com"),
        ("https://example.com/token=abc123secret", "example.com"),
        ("https://example.com/user@mail.com", "example.com"),
        ("https://example.com/a%3Bjsessionid=SECRET", "example.com"),
        ("http://[bad/", "example.com"),
        ("https://user:12/34@example.com/", "example.com"),
        ("https://owner.github.io/proxmox-vm-autoscale/", "owner.github.io/proxmox-vm-autoscale"),
        ("https://owner.github.io/nis2-public/", "owner.github.io/nis2-public"),
        ("https://owner.github.io/l0-memory/", "owner.github.io/l0-memory"),
    ],
)
def test_the_title_takes_only_a_segment_that_reads_as_a_name(url, name):
    result = SimpleNamespace(final_url=url, url=url, site={"domain": "example.com"})
    assert observed_name(result) == name
