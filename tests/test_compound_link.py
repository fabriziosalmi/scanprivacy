"""A footer that says "Privacy e trasparenza" links the privacy notice."""

from __future__ import annotations

import pytest

from scanprivacy.i18n.translator import Translator
from scanprivacy.observe.discover import MIN_SCORE, score_link


@pytest.mark.parametrize(
    "text",
    ["Privacy e trasparenza ↗", "Privacy & Termini", "Privacy and security", "Informativa e trasparenza",
     "Informativa privacy e note legali"],
)
def test_a_compound_footer_label_is_followed(text):
    score, why = score_link("privacy", text, "https://x.it/trasparenza/")
    assert score >= MIN_SCORE, (text, score, why)


@pytest.mark.parametrize(
    "text",
    ["Privacy tools", "Privacy blog e news", "Guida alla privacy", "La privacy e noi: il convegno di marzo a Roma"],
)
def test_a_page_about_privacy_is_still_not_the_notice(text):
    assert score_link("privacy", text, "https://x.it/info/")[0] < MIN_SCORE, text


def test_a_page_about_transparency_alone_is_not_taken_for_it():
    """Italian public bodies carry an "Amministrazione trasparente" section that is nothing of the kind."""
    assert score_link("privacy", "Amministrazione trasparente", "https://x.it/trasparenza/")[0] < MIN_SCORE


def test_the_reason_is_worded_in_both_languages():
    for locale in ("en", "it"):
        assert Translator.for_locale(locale, strict=True).t("discovery.link_text_joined")
