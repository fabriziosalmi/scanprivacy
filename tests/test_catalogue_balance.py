"""Every catalogue sentence closes what it opens.

A mechanical edit once turned report headlines into "Privacy assessment) {domain}" and the release
went out with them: the suite checked that keys existed and rendered, never that they read.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

LOCALES = Path(__file__).resolve().parents[1] / "src" / "scanprivacy" / "i18n" / "locales"
FILES = sorted(LOCALES.glob("*/*.yml"))
PAIRS = [("(", ")"), ("[", "]"), ("{", "}"), ("«", "»")]


def _strings(node, path=""):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _strings(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _strings(value, f"{path}[{index}]")
    elif isinstance(node, str):
        yield path, node


def _problems(text: str) -> list[str]:
    out = []
    for opening, closing in PAIRS:
        depth = 0
        for char in text:
            depth += (char == opening) - (char == closing)
            if depth < 0:
                break
        if depth:
            out.append(f"unbalanced {opening}{closing}")
    for mark in ('"', "`"):
        if text.count(mark) % 2:
            out.append(f"odd number of {mark}")
    return out


@pytest.mark.parametrize("path", FILES, ids=lambda p: f"{p.parent.name}-{p.stem}")
def test_no_catalogue_sentence_leaves_something_open(path):
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    bad = {key: (found, text[:80]) for key, text in _strings(data) if (found := _problems(text))}
    assert bad == {}


@pytest.mark.parametrize(
    "broken", ["Privacy assessment) {domain}", "scanprivacy (technical report", 'In order: "which one', "see «x"]
)
def test_the_check_would_notice(broken):
    assert _problems(broken)
