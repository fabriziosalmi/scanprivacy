"""A notice that denies one name of a tool and states another has declared the tool.

The names were tried one at a time and the first one found only inside a denial ended the search,
so "we set no _ga cookie. We use Google Analytics" was read as denying Google Analytics.
"""

from __future__ import annotations

import pytest

from scanprivacy.knowledge.registry import all_vendors
from scanprivacy.observe.docs import _declared_vendors

GA = [v for v in all_vendors() if v.id == "google-analytics"]


@pytest.mark.parametrize(
    "text",
    [
        "We do not set _ga cookies. We use Google Analytics to measure visits.",
        "Non usiamo il cookie _ga. Utilizziamo Google Analytics per misurare le visite.",
        "We use Google Analytics. We do not set _ga cookies.",
    ],
)
def test_one_plain_mention_under_any_name_declares(text):
    assert _declared_vendors(text, GA) == (["google-analytics"], [])


@pytest.mark.parametrize(
    "text",
    [
        "We do not use Google Analytics.",
        "We do not use Google Analytics. Non usiamo GA4.",
    ],
)
def test_a_tool_only_ever_denied_stays_denied(text):
    assert _declared_vendors(text, GA) == ([], ["google-analytics"])


def test_a_tool_never_mentioned_is_neither():
    assert _declared_vendors("We keep server logs for a week.", GA) == ([], [])
