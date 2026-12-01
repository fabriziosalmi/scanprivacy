"""Make the example report the site publishes: one observation, rendered in each language.

    python site/make_example.py URL OUT_DIR [--pages N]

The command line renders one language per scan, and two scans would be two
observations. Here the site is observed once, and the same result is written as
`evidence.json`, `report.md` / `report.pdf` (English) and `report.it.md` /
`report.it.pdf` (Italian).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import replace
from pathlib import Path

from scanprivacy.config import DEFAULTS
from scanprivacy.report.markdown import render
from scanprivacy.scanner import scan

# language of the report -> the part of the file name that says it
SUFFIXES = {"en": "", "it": ".it"}


def write(result, out: Path) -> list[Path]:
    """Every file the site build reads. Text first: a PDF that cannot be drawn
    (missing system libraries) still leaves a report to publish."""
    out.mkdir(parents=True, exist_ok=True)
    evidence = out / "evidence.json"
    evidence.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    written = [evidence]
    for lang, suffix in SUFFIXES.items():
        report = out / f"report{suffix}.md"
        report.write_text(render(result, lang), encoding="utf-8")
        written.append(report)

    from scanprivacy.report.pdf import render_pdf

    for lang, suffix in SUFFIXES.items():
        pdf = out / f"report{suffix}.pdf"
        render_pdf(result, pdf, lang)
        written.append(pdf)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("url")
    parser.add_argument("out", type=Path)
    parser.add_argument("--pages", type=int, default=1)
    args = parser.parse_args(argv)

    settings = replace(DEFAULTS, max_pages=max(1, args.pages))
    budget = settings.per_scan_budget_s * settings.max_pages
    result = asyncio.run(asyncio.wait_for(scan(args.url, settings), timeout=budget))
    for path in write(result, args.out):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
