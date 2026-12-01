"""A PDF that cannot be made is said before the scan, and Homebrew's libraries are found on macOS."""

from __future__ import annotations

import argparse
import builtins
import os
import sys

import pytest

from scanprivacy.cli import _run
from scanprivacy.report import weasy
from scanprivacy.report.weasy import PdfUnavailable, load_weasyprint

VARIABLE = "DYLD_FALLBACK_LIBRARY_PATH"


def _forget_weasyprint(monkeypatch):
    for name in [m for m in sys.modules if m == "weasyprint" or m.startswith("weasyprint.")]:
        monkeypatch.delitem(sys.modules, name)


def _import_that(monkeypatch, behaviour):
    real = builtins.__import__

    def fake(name, *args, **kwargs):
        if name.split(".")[0] == "weasyprint":
            return behaviour(name)
        return real(name, *args, **kwargs)

    _forget_weasyprint(monkeypatch)
    monkeypatch.setattr(builtins, "__import__", fake)


def _unloadable(name):
    print("-----\nWeasyPrint could not import some external libraries.")  # its own banner
    raise OSError("cannot load library 'libgobject-2.0-0': dlopen failed\nmore lines")


def test_missing_libraries_become_a_short_instruction_without_the_library_banner(monkeypatch, capsys):
    _import_that(monkeypatch, _unloadable)
    with pytest.raises(PdfUnavailable) as unavailable:
        load_weasyprint()
    text = str(unavailable.value)
    assert "brew install pango" in text and "libgobject" in text
    assert len(text.splitlines()) <= 3
    assert "could not import some external libraries" not in capsys.readouterr().out


def test_asking_for_a_pdf_that_cannot_be_made_stops_before_the_command_runs(monkeypatch, capsys):
    """The scan must not run and then be thrown away, and exit 1 would read as 'not conformant'."""
    _import_that(monkeypatch, _unloadable)
    ran = []
    code = _run(lambda args: ran.append(1) or 0, argparse.Namespace(pdf="report.pdf"))
    assert code == 3 and ran == []
    assert "brew install pango" in capsys.readouterr().err


def test_a_run_that_asks_for_no_pdf_does_not_need_the_libraries(monkeypatch):
    _import_that(monkeypatch, _unloadable)
    assert _run(lambda args: 0, argparse.Namespace(pdf=None)) == 0
    assert _run(lambda args: 0, argparse.Namespace()) == 0


@pytest.mark.parametrize("before", [None, "/somewhere/else"])
def test_on_macos_homebrew_is_searched_during_the_import_and_the_environment_is_put_back(monkeypatch, before):
    seen = []

    def record(name):
        seen.append(os.environ.get(VARIABLE))
        raise OSError("stop here")

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(weasy.os.path, "isdir", lambda d: True)
    if before is None:
        monkeypatch.delenv(VARIABLE, raising=False)
    else:
        monkeypatch.setenv(VARIABLE, before)
    _import_that(monkeypatch, record)
    with pytest.raises(PdfUnavailable):
        load_weasyprint()
    assert "/opt/homebrew/lib" in seen[0].split(":")
    if before:
        assert seen[0].split(":")[0] == before, "what the user set keeps precedence"
    assert os.environ.get(VARIABLE) == before


def test_elsewhere_the_environment_is_not_touched(monkeypatch):
    seen = []

    def record(name):
        seen.append(os.environ.get(VARIABLE))
        raise OSError("stop here")

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv(VARIABLE, raising=False)
    _import_that(monkeypatch, record)
    with pytest.raises(PdfUnavailable):
        load_weasyprint()
    assert seen == [None]
