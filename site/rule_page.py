"""The rule catalogue of the site, from the engine's own rules and catalogues.

Nothing here is written by hand about a rule: the title, the description, the legal basis, the remedy
and the control mapping are the ones a report prints. `docs/rules.md` stays the plain list for who
reads the repository.
"""

from __future__ import annotations

import html
import re
from pathlib import Path

import yaml

from scanprivacy.config import RULES_DIR
from scanprivacy.i18n.translator import Translator
from scanprivacy.knowledge.registry import mapping_for

SEVERITIES = ("critical", "high", "medium", "low", "info")
# A description speaks of what was observed. Here nothing was, so each value is named instead.
VALUES = {
    "product": "service", "vendor": "provider", "name": "cookie name", "domain": "cookie domain", "hosts": "hosts",
    "key": "key name", "kind": "browser storage", "lifetime": "lifetime", "action_host": "receiving host",
    "page": "page address", "action": "receiving address", "jurisdiction": "country", "data_types": "categories of data",
    "transfer": "outside the EEA",
}
FRAMEWORKS = {"gdpr": "GDPR", "eprivacy": "ePrivacy", "nis2": "NIS2", "iso_27001": "ISO 27001", "iso_27701": "ISO 27701", "soc2": "SOC 2", "ai_act": "AI Act"}


def _inline(text: str) -> str:
    """Catalogue prose as HTML: its values as marked words, its two marks (strong, code), its line breaks folded."""
    out = html.escape(" ".join(str(text).split()), quote=False)
    out = re.sub(r"\{(\w+)\}", lambda m: f"<var>{VALUES[m.group(1)]}</var>", out)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", out))


def load() -> list[dict]:
    t = Translator.for_locale("en")
    texts = yaml.safe_load((Path(RULES_DIR).parent / "i18n" / "locales" / "en" / "rules.yml").read_text(encoding="utf-8"))
    rules = []
    for path in sorted(Path(RULES_DIR).glob("PM-*.yml")):
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        body = texts[raw["id"]]
        title = body.get("title_generic") or body["title"]
        if "{" in title:
            raise ValueError(f"{raw['id']} has no title without values")
        remedy = body.get("remediation") or {}
        mapping = mapping_for(raw["id"])
        rules.append(
            {
                "id": raw["id"], "severity": raw["severity"], "subject": raw["subject"], "refusal": raw.get("pass") == "refusal",
                "title": " ".join(str(title).split()), "description": body["description"], "summary": remedy.get("summary"),
                "basis": t.references(raw.get("references") or []), "owner": t.label(mapping.owner),
                "controls": [(FRAMEWORKS.get(k, k.replace("_", " ")), t.references(v)) for k, v in mapping.controls.items()],
                "file": path.name,
            }
        )
    return rules


def render(rules: list[dict], source: str) -> str:
    counts = {s: sum(r["severity"] == s for r in rules) for s in SEVERITIES}
    refusal = sum(r["refusal"] for r in rules)
    rows = []
    for r in rules:
        basis = "".join(f"<li>{html.escape(b)}</li>" for b in r["basis"])
        controls = "".join(f"<li><strong>{html.escape(n)}</strong>: {html.escape('; '.join(refs))}</li>" for n, refs in r["controls"])
        remedy = f"<h3>What to do</h3><p>{_inline(r['summary'])}</p>" if r["summary"] else ""
        when = "In the refusal pass" if r["refusal"] else "In every scan"
        rows.append(
            f'<details class="rule" id="{r["id"]}" data-severity="{r["severity"]}">'
            f'<summary><code class="rule-id">{r["id"]}</code><span class="sev sev-{r["severity"]}">{r["severity"].capitalize()}</span>'
            f'<span class="rule-title">{html.escape(r["title"])}</span><span class="rule-subject">{html.escape(r["subject"])}</span></summary>'
            f'<div class="rule-body"><p>{_inline(r["description"])}</p>{remedy}<h3>Legal basis</h3><ul>{basis}</ul>'
            f'<h3>Control mapping</h3><ul>{controls}</ul>'
            f'<p class="rule-foot">{when}. Usually closed by: {html.escape(r["owner"])}. '
            f'<a href="{source}/blob/main/src/scanprivacy/rules/{r["file"]}">The condition, as the engine reads it</a></p></div></details>'
        )
    tally = ", ".join(f"{counts[s]} {s}" for s in SEVERITIES)
    return (
        "<h1>Rule catalogue</h1>"
        f"<p>{len(rules)} rules: {tally}. {len(rules) - refusal} run in every scan and {refusal} only in the opt-in refusal pass. "
        "Each one opens to its meaning, its legal basis and what closes it. "
        "Words in italics stand for what a scan observes.</p>"
        f'<div class="rules" data-total="{len(rules)}">{"".join(rows)}</div>'
    )
