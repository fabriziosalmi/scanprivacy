"""The commands that work on a stored result, run end to end without a browser.

What each one writes or prints and, above all, its exit code: `diff`, `sarif`, `badge`, `attest`,
`verify-attestation`, `remediation` and `rules` are what a pipeline calls after the scan.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from scanprivacy.cli import main

_spec = importlib.util.spec_from_file_location("i18n_helpers", Path(__file__).with_name("test_i18n.py"))
_helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_helpers)


@pytest.fixture
def stored(tmp_path) -> Path:
    path = tmp_path / "scan.json"
    path.write_text(json.dumps(_helpers._synthetic_result().to_dict(), default=str), encoding="utf-8")
    return path


def _without(stored: Path, tmp_path: Path, drop: str) -> Path:
    data = json.loads(stored.read_text(encoding="utf-8"))
    data["findings"] = [f for f in data["findings"] if f["id"] != drop]
    out = tmp_path / "later.json"
    out.write_text(json.dumps(data), encoding="utf-8")
    return out


def test_diff_names_what_was_resolved_and_what_is_new(stored, tmp_path, capsys):
    gone = json.loads(stored.read_text(encoding="utf-8"))["findings"][0]["id"]
    later = _without(stored, tmp_path, gone)
    report = tmp_path / "diff.json"
    assert main(["diff", str(stored), str(later), "--json", str(report)]) == 0
    assert "- [" in capsys.readouterr().out
    data = json.loads(report.read_text(encoding="utf-8"))
    assert [f["id"] for f in data["resolved"]] == [gone] and data["new"] == []
    main(["diff", str(later), str(stored)])
    assert "+ [" in capsys.readouterr().out


def test_sarif_is_written_from_a_stored_result_with_one_result_per_finding(stored, tmp_path, capsys):
    out = tmp_path / "out.sarif"
    assert main(["sarif", str(stored), "--out", str(out), "--source-root", str(tmp_path)]) == 0
    sarif = json.loads(out.read_text(encoding="utf-8"))
    assert sarif["version"] == "2.1.0"
    assert len(sarif["runs"][0]["results"]) == len(json.loads(stored.read_text(encoding="utf-8"))["findings"])
    assert "anchored to source" in capsys.readouterr().out


def test_badge_carries_the_grade_and_the_label(stored, tmp_path, capsys):
    out = tmp_path / "badge.svg"
    assert main(["badge", str(stored), "--out", str(out), "--label", "site privacy"]) == 0
    svg = out.read_text(encoding="utf-8")
    assert svg.startswith("<svg") and "site privacy" in svg
    assert capsys.readouterr().out.split()[0] in {"A", "B", "C", "D", "F", "INCONCLUSIVE"}


def test_an_unsigned_attestation_is_written_and_never_passes_verification(stored, tmp_path, capsys):
    """Unsigned proves only that somebody wrote a file, so verification must fail."""
    statement = tmp_path / "statement.json"
    assert main(["attest", str(stored), "--out", str(statement), "--sign", "unsigned"]) == 0
    assert "UNSIGNED" in capsys.readouterr().out
    assert main(["verify-attestation", str(statement), "--artifacts-dir", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "artefacts matching : 1/1" in out and "NOT VERIFIED" in out


def test_an_altered_or_missing_artefact_is_named(stored, tmp_path, capsys):
    statement = tmp_path / "statement.json"
    main(["attest", str(stored), "--out", str(statement), "--sign", "unsigned"])
    stored.write_text(stored.read_text(encoding="utf-8") + " ", encoding="utf-8")
    capsys.readouterr()
    assert main(["verify-attestation", str(statement), "--artifacts-dir", str(tmp_path)]) == 1
    assert "ALTERED  scan.json" in capsys.readouterr().out
    stored.unlink()
    main(["verify-attestation", str(statement), "--artifacts-dir", str(tmp_path)])
    assert "MISSING  scan.json" in capsys.readouterr().out


def test_remediation_answers_for_one_key_and_refuses_an_unknown_one(capsys):
    assert main(["remediation", "PM-SEC-01", "--json"]) == 0
    (entry,) = json.loads(capsys.readouterr().out)
    assert entry["key"] == "PM-SEC-01" and entry["steps"]
    assert main(["remediation", "PM-NOPE-99"]) == 1
    assert "no remediation known" in capsys.readouterr().err
    assert main(["remediation"]) == 0
    assert "PM-SEC-01" in capsys.readouterr().out


def test_rules_lists_every_rule_in_the_requested_language(capsys):
    from scanprivacy.analyze.engine import load_rules

    listings = {}
    for lang in ("en", "it"):
        assert main(["--lang", lang, "rules"]) == 0
        listings[lang] = capsys.readouterr().out.strip().splitlines()
        assert len(listings[lang]) == len(load_rules())
        assert not any("⟦" in line for line in listings[lang]), "a title is missing from the catalogue"
    untranslated = sorted(set(listings["en"]) & set(listings["it"]))
    assert not untranslated, untranslated
