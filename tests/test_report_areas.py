"""The areas a finding belongs to are named in the reader's language."""

from __future__ import annotations

import yaml

from scanprivacy.config import KNOWLEDGE_DIR
from scanprivacy.i18n.translator import Translator


def _areas() -> set[str]:
    data = yaml.safe_load((KNOWLEDGE_DIR / "frameworks.yml").read_text(encoding="utf-8"))
    entries = [data.get("defaults") or {}, *(data.get("rules") or {}).values()]
    return {area for entry in entries for area in (entry.get("domains") or [])}


def test_every_area_a_rule_can_carry_has_a_name_in_both_languages():
    assert len(_areas()) >= 10, "the check read the catalogue"
    for locale in ("en", "it"):
        t = Translator.for_locale(locale, strict=True)
        missing = [a for a in _areas() if not t.maybe(f"area.{a}")]
        assert missing == [], (locale, missing)


def test_the_italian_report_does_not_leave_area_identifiers_in_english():
    import importlib.util
    from pathlib import Path

    from scanprivacy.report.markdown import render

    spec = importlib.util.spec_from_file_location("i18n_helpers", Path(__file__).with_name("test_i18n.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report = render(module._synthetic_result(), "it")
    for identifier in ("supply-chain", "privacy-engineering", "application-security", "third-parties"):
        assert identifier not in report.split("```")[0], identifier
    assert "sicurezza applicativa" in report or "fornitori" in report
