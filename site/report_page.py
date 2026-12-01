"""Arrange a rendered report for reading on the site.

The report is the engine's own Markdown, and this file changes where its parts sit, never what they
say: no figure is computed here and no sentence is rewritten. A part whose shape is not the expected
one is left exactly as it was, so a change in the engine costs the layout and not the content
(tests/test_site_report.py holds every word of the source against the page).
"""

from __future__ import annotations

import html
import re

SEVERITIES = ("critical", "high", "medium", "low", "info")

_FRAMEWORK = re.compile(r"^([^:]+):")
_FINDING = re.compile(r'(?=<h3 id=")')
# `PM-SEC-03` · **Low** · P4 · Owner: **Security** · confidence: observed
_HEAD = re.compile(r"<p><code>(PM-[A-Z]+-\d+)([^<]*)</code> · <strong>([^<]+)</strong> · (.*?)</p>\n?", re.S)
# The last bold paragraph of a finding, and the numbered steps that follow it.
_REMEDY = re.compile(r"<p><strong>[^<]+</strong>: (?:(?!</p>).)*</p>\n?(?:<ol>.*?</ol>\n?)?\Z", re.S)
_MAPPING = re.compile(r"<p><strong>([^<]+)</strong>: ((?:(?!</p>).)* · (?:(?!</p>).)*|[A-Z][\w ]+: (?:(?!</p>).)*)</p>\n?(?=<details>)", re.S)
_WRAPPED_TABLE = r'<div class="table-wrap"[^>]*><table>(?:(?!</table>).)*</table></div>'


def _target(rest: str) -> str:
    """`:cacheStorage|audiolibri-cache-v9` as `cacheStorage · audiolibri-cache-v9`."""
    return rest.removeprefix(":").replace("|", " · ")


def _finding(section: str, severity: str, rules_href: str) -> str:
    """One finding as a card: what it is, what to do, then the proof, closed until asked for."""
    title_end = section.find("</h3>") + len("</h3>")
    head = _HEAD.match(section, title_end + (1 if section[title_end : title_end + 1] == "\n" else 0))
    if title_end < len("</h3>") or not head or severity not in SEVERITIES:
        return section
    title, rest = section[:title_end], section[head.end() :]
    rule, target, label, meta = head.groups()
    target_html = f'<code class="finding-target">{_target(target)}</code>' if target else ""
    bar = (
        f'<p class="finding-bar"><span class="sev sev-{severity}">{label}</span>'
        f'<a class="finding-rule" href="{rules_href}#{rule}"><code>{rule}</code></a>{target_html}'
        f'<span class="finding-meta">{meta}</span></p>\n'
    )
    remedy = _REMEDY.search(rest)
    remedy_html = ""
    if remedy and "</details>" not in remedy.group(0):
        remedy_html = f'<div class="remedy">{remedy.group(0).strip()}</div>\n'
        rest = rest[: remedy.start()]

    def mapping(match: re.Match[str]) -> str:
        named = [_FRAMEWORK.sub(r"<strong>\1</strong>:", part, count=1) for part in match.group(2).split(" · ")]
        items = "".join(f"<li>{part}</li>" for part in named)
        return f"<details>\n<summary>{match.group(1)}</summary>\n<ul>{items}</ul>\n</details>\n"

    rest = _MAPPING.sub(mapping, rest, count=1)
    proof = rest.find("<details>")
    proof = len(rest) if proof < 0 else proof
    return (
        f'<section class="finding finding-{severity}">{title}\n{bar}{rest[:proof]}{remedy_html}{rest[proof:].rstrip()}</section>\n'
    )


def _findings(body: str, findings: list[dict], rules_href: str) -> str:
    """Pair each finding with its severity by id and by order: a heading that does not match its
    finding is left alone rather than coloured by guess."""
    start = body.find("<h3 ")
    if start < 0:
        return body
    end = body.find("<h2 ", start)
    end = len(body) if end < 0 else end
    out = []
    for index, section in enumerate(p for p in _FINDING.split(body[start:end]) if p):
        finding = findings[index] if index < len(findings) else {}
        shown = re.search(r"<p><code>(PM-[^<]+)</code> · ", section)
        same = shown and html.unescape(shown.group(1)) == str(finding.get("id"))
        out.append(_finding(section, str(finding.get("severity")) if same else "", rules_href))
    return body[:start] + "".join(out) + body[end:]


def _summary(body: str, data: dict, strings: dict) -> str:
    """The opening table of five rows as one strip: the grade, the counts, what was seen."""
    first_h2 = body.find("<h2 ")
    table = re.search(_WRAPPED_TABLE, body[: first_h2 if first_h2 > 0 else len(body)], re.S)
    verdict, site = data.get("verdict") or {}, data.get("site") or {}
    if not table:
        return body
    rows = re.findall(r"<tr>\s*<td>([^<]+)</td>\s*<td[^>]*>(\d+)</td>\s*</tr>", table.group(0))
    counts = [str((verdict.get("counts") or {}).get(name)) for name in SEVERITIES]
    if len(rows) != len(SEVERITIES) or [n for _, n in rows] != counts:
        return body
    grade = html.escape(str(verdict.get("grade", "")))
    if grade not in ("A", "B", "C", "D", "F"):
        return body
    cells = "".join(
        f'<div class="count-{name}{" is-zero" if value == "0" else ""}"><dt>{label}</dt><dd>{value}</dd></div>'
        for name, (label, value) in zip(SEVERITIES, rows, strict=True)
    )
    seen = "".join(
        f"<div><dt>{strings[key]}</dt><dd>{int(site[field])}</dd></div>"
        for key, field in (("kpi_third", "third_parties"), ("kpi_cookies", "cookies"), ("kpi_storage", "storage"))
        if isinstance(site.get(field), int)
    )
    strip = (
        f'<div class="report-summary"><div class="grade grade-{grade}" role="img" '
        f'aria-label="{strings["grade_label"].format(grade=grade)}">{grade}</div>'
        f'<div><p class="strip-label">{strings["kpi_findings"]}</p><dl class="counts">{cells}</dl></div>'
        + (f'<div><p class="strip-label">{strings["kpi_seen"]}</p><dl class="counts">{seen}</dl></div>' if seen else "")
        + "</div>"
    )
    return body[: table.start()] + strip + body[table.end() :]


def _tables(body: str) -> str:
    """A header row with nothing in it is not a header: such a table is a list of names and values."""

    def plain(match: re.Match[str]) -> str:
        rows = re.sub(r"<tr>\s*<td>(.*?)</td>", r'<tr>\n<th scope="row">\1</th>', match.group(2), flags=re.S)
        return f'<table class="pairs">{rows}</table>'

    return re.sub(r"<table>\s*(<thead>\s*<tr>\s*(?:<th[^>]*></th>\s*)+</tr>\s*</thead>)\s*((?:(?!</table>).)*)</table>", plain, body, flags=re.S)


def _graph(body: str, strings: dict) -> str:
    """The graph is source text here (no renderer is loaded), so it is there for whoever wants it."""
    return re.sub(
        r'<pre><code class="language-mermaid">.*?</code></pre>',
        lambda m: f'<details class="graph-source">\n<summary>{strings["graph_source"]}</summary>\n{m.group(0)}\n</details>',
        body,
        flags=re.S,
    )


def arrange(body: str, data: dict, strings: dict, rules_href: str = "/docs/rules.html") -> str:
    body = _summary(body, data, strings)
    body = _findings(body, data.get("findings") or [], rules_href)
    return _graph(_tables(body), strings)


def toc_labels(body: str) -> dict[str, tuple[str, str]]:
    """For each finding laid out as a card, its anchor with its rule and its severity."""
    return {
        m.group(2): (m.group(3), m.group(1))
        for m in re.finditer(
            r'<section class="finding finding-(\w+)"><h3 id="([^"]+)">.*?<a class="finding-rule" href="[^"]*#([^"]+)"', body, re.S
        )
    }


def file_size(size: int) -> str:
    return f"{max(1, round(size / 1024))} KB" if size < 1024 * 1024 else f"{size / 1024 / 1024:.1f} MB"
