"""A report rebuilt from the stored JSON reads exactly like the one rendered live.

The API renders from disk after a restart, and `sarif` and `attest` read a saved result. JSON keeps
the value of an enum and loses its type, so those reports printed `non_eea` and `tracking`.
"""

from __future__ import annotations

import importlib.util
import json
from enum import StrEnum
from pathlib import Path

import pytest

from scanprivacy.core.models import _ENUM_FIELDS, scan_from_dict
from scanprivacy.report.markdown import render

_spec = importlib.util.spec_from_file_location("i18n_helpers", Path(__file__).with_name("test_i18n.py"))
_helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_helpers)


def _stored(result):
    return scan_from_dict(json.loads(json.dumps(result.to_dict(), default=str)))


@pytest.mark.parametrize("locale", ["en", "it"])
def test_the_report_from_stored_json_is_identical(locale):
    live = _helpers._synthetic_result()
    assert render(_stored(live), locale, include_graph=False) == render(live, locale, include_graph=False)


def test_every_enum_valued_field_the_engine_writes_is_restored():
    """A new field with an enum value would silently come back as a bare string."""
    seen = set()
    for finding in _helpers._synthetic_result().findings:
        containers = [finding.params, finding.evidence, finding.remediation.params if finding.remediation else {}]
        for values in containers:
            for key, value in values.items():
                items = value if isinstance(value, (list, tuple)) else [value]
                if any(isinstance(item, StrEnum) for item in items):
                    seen.add(key)
    assert seen, "the check looked at something"
    assert seen <= set(_ENUM_FIELDS), f"not restored: {seen - set(_ENUM_FIELDS)}"


def test_a_value_this_build_does_not_know_is_kept_as_recorded():
    data = json.loads(json.dumps(_helpers._synthetic_result().to_dict(), default=str))
    for finding in data["findings"]:
        if "transfer" in finding["params"]:
            finding["params"]["transfer"] = "a_scope_from_the_future"
            break
    assert "a_scope_from_the_future" in json.dumps(scan_from_dict(data).to_dict(), default=str)


@pytest.mark.parametrize("odd", ["oops", ["a"], ["ab"]])
def test_values_that_are_not_a_mapping_are_loaded_as_they_are(odd):
    data = json.loads(json.dumps(_helpers._synthetic_result().to_dict(), default=str))
    data["findings"][0]["params"] = odd
    assert scan_from_dict(data).findings[0].params == odd


def test_the_digests_still_verify_after_a_round_trip():
    from scanprivacy.report.record import canonical_digest

    live = _helpers._synthetic_result()
    assert canonical_digest(_stored(live).to_dict()["findings"]) == canonical_digest(
        json.loads(json.dumps(live.to_dict(), default=str))["findings"]
    )


@pytest.mark.parametrize("locale", ["en", "it"])
def test_sarif_from_stored_json_is_identical(locale):
    """`scanprivacy sarif` only ever sees a saved result."""
    from scanprivacy.report.sarif import build_sarif

    live = _helpers._synthetic_result()
    assert build_sarif(_stored(live), locale) == build_sarif(live, locale)
