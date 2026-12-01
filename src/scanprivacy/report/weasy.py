"""Loading WeasyPrint, which needs system libraries that pip does not install.

On macOS the libraries usually are installed (`brew install pango`) and still not found: a Python
that did not come from Homebrew, as the ones `uv` downloads, does not search Homebrew's directory.
So the directory is added for the duration of the import, and only then: the environment the rest of
the process and its children see is left as it was.

When the libraries cannot be loaded at all, the answer is a short instruction, and the command line
gives it before anything is scanned rather than after.
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
from types import ModuleType

_VARIABLE = "DYLD_FALLBACK_LIBRARY_PATH"
HOMEBREW_LIBRARY_DIRS = ("/opt/homebrew/lib", "/usr/local/lib")


class PdfUnavailable(RuntimeError):
    """The PDF libraries are not loadable here."""


@contextlib.contextmanager
def _homebrew_on_the_library_path():
    before = os.environ.get(_VARIABLE)
    if sys.platform == "darwin":
        parts = [p for p in (before or "").split(":") if p]
        parts += [d for d in HOMEBREW_LIBRARY_DIRS if d not in parts and os.path.isdir(d)]
        if parts:
            os.environ[_VARIABLE] = ":".join(parts)
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(_VARIABLE, None)
        else:
            os.environ[_VARIABLE] = before


def load_weasyprint() -> ModuleType:
    """The `weasyprint` module, or `PdfUnavailable` with what to install."""
    # Already loaded: nothing to redirect and no environment to touch, which matters in the API,
    # where reports are rendered from worker threads and both of those are process-wide.
    if "weasyprint.urls" in sys.modules:
        return sys.modules["weasyprint"]
    noise = io.StringIO()  # on failure WeasyPrint prints its own banner; ours replaces it
    try:
        with _homebrew_on_the_library_path(), contextlib.redirect_stdout(noise), contextlib.redirect_stderr(noise):
            import weasyprint
            import weasyprint.urls  # noqa: F401  (loaded while the path is in place)
    except (OSError, ImportError) as exc:
        raise PdfUnavailable(
            "the PDF needs the Pango system libraries, which could not be loaded.\n"
            "  macOS: brew install pango    Debian/Ubuntu: apt-get install libpango-1.0-0 libpangoft2-1.0-0\n"
            f"  cause: {str(exc).splitlines()[0][:120]}"
        ) from exc
    return weasyprint
