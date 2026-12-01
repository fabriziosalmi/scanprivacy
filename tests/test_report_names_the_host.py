"""The title of a report names what was observed, not the domain it belongs to."""

from __future__ import annotations

import pytest

from scanprivacy.core.models import scan_from_dict
from scanprivacy.report.markdown import render
from scanprivacy.report.render import observed_name


def _result(url: str, final: str | None = None, domain: str = "example.com"):
    return scan_from_dict(
        {
            "scan_id": "t", "url": url, "final_url": final or url, "status": "ok",
            "started_at": "2026-12-01T10:00:00+00:00", "site": {"domain": domain},
        }
    )


@pytest.mark.parametrize(
    "url,name",
    [
        ("https://chat.example.com/", "chat.example.com"),
        ("https://www.example.com/", "example.com"),
        ("https://example.com", "example.com"),
        ("https://owner.github.io/project/", "owner.github.io/project"),
        ("https://example.com/it/", "example.com/it"),
    ],
)
def test_the_name_is_the_host_that_was_observed(url, name):
    assert observed_name(_result(url)) == name


def test_the_address_after_redirects_is_the_one_named():
    assert observed_name(_result("https://example.com/", "https://shop.example.com/")) == "shop.example.com"


def test_a_stored_result_without_a_usable_address_falls_back_to_the_domain():
    assert observed_name(_result("not-a-url")) == "example.com"


def test_the_headline_of_a_report_on_a_subdomain_does_not_claim_the_whole_domain():
    first = render(_result("https://chat.example.com/"), "en").splitlines()[0]
    assert first.endswith("chat.example.com") and ": example.com" not in first
