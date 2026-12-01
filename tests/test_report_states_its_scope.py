"""What the report says about itself is true of the scan it reports.

The published example observed three pages, said it covered a single one, and printed a command that
would have observed one. A sentence of prose stood among the commands.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
from pathlib import Path

import pytest

from scanprivacy.cli import build_parser
from scanprivacy.report.markdown import render
from scanprivacy.report.pdf import render_html

_spec = importlib.util.spec_from_file_location("i18n_helpers", Path(__file__).with_name("test_i18n.py"))
_helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_helpers)

SINGLE = {"en": "a single page", "it": "una sola pagina"}
SEVERAL = {"en": "{n} pages of the site", "it": "{n} pagine del sito"}


def _result(pages: int, url: str = "https://example.org/", failed: int = 0):
    result = _helpers._synthetic_result()
    one = {"url": url, "final_url": url, "status": 200, "load_ok": True, "requests": []}
    result.observation["pages"] = [dict(one) for _ in range(pages)] + [dict(one, load_ok=False)] * failed
    result.record["rerun_params"] = {"url": url}
    result.record["posture"] = {**(result.record.get("posture") or {}), "max_pages": pages + failed}
    return result


def _both(result, lang: str) -> list[str]:
    return [" ".join(text.split()) for text in (render(result, lang), re.sub(r"<[^>]+>", "", render_html(result, lang)))]


@pytest.mark.parametrize("lang", ["en", "it"])
def test_one_page_is_said_to_be_one(lang):
    for text in _both(_result(1), lang):
        assert SINGLE[lang] in text and SEVERAL[lang].format(n=1) not in text


@pytest.mark.parametrize("lang", ["en", "it"])
def test_several_pages_are_counted_and_never_called_one(lang):
    for text in _both(_result(3), lang):
        assert SEVERAL[lang].format(n=3) in text and SINGLE[lang] not in text


def test_a_page_that_did_not_load_is_not_counted():
    for text in _both(_result(2, failed=1), "en"):
        assert "2 pages of the site" in text


def _commands(result, lang: str) -> list[str]:
    return re.search(r"```bash\n(.*?)\n```", render(result, lang), re.S).group(1).splitlines()


@pytest.mark.parametrize("pages", [1, 3])
@pytest.mark.parametrize("lang", ["en", "it"])
@pytest.mark.parametrize("url", ["https://example.org/", "https://example.org/a?b=1&c=2;x", "https://example.org/$(x)", "https://example.org/it's"])
def test_the_command_repeats_this_scan(lang, pages, url, tmp_path):
    """Run by a real shell, where `scanprivacy` only prints its arguments, then read by the
    program's own parser: what would run is what ran."""
    line = next(c for c in _commands(_result(pages, url), lang) if " scan " in c)
    script = f"scanprivacy() {{ printf '%s\\n' \"$@\"; }}\n{line}\n"
    done = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, timeout=10, cwd=tmp_path, env={"PATH": "/nonexistent"})
    assert (done.returncode, done.stderr) == (0, ""), done.stderr
    args = build_parser().parse_args(done.stdout.splitlines())
    assert (args.command, args.url, args.pages, args.lang) == ("scan", url, pages, lang)


@pytest.mark.parametrize("lang", ["en", "it"])
def test_there_are_only_commands_among_the_commands(lang):
    result = _result(3)
    for line in _commands(result, lang):
        assert line.startswith(("pip install ", "scanprivacy ")), line
    for text in _both(result, lang):
        assert {"en": "Each individual finding also carries", "it": "Ogni singolo rilievo riporta inoltre"}[lang] in text


def test_an_address_with_a_line_break_cannot_add_a_command():
    assert len(_commands(_result(1, "https://x.it/\nrm -rf ~"), "en")) == 3
