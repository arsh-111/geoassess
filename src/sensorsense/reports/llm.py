"""Optional assistant rewrite of a report narrative, guarded so it cannot change the facts.

Claude rephrases each section for a site engineer. The rewrite is kept only if it returns
every section, adds no number that is not already in the deterministic text, and was not
refused; otherwise the deterministic text is used and the reason is reported. Needs the
``anthropic`` package and credentials (``ANTHROPIC_API_KEY`` or an ``ant auth login`` profile);
without them the template is used.
"""

from __future__ import annotations

import logging
import os

from .narrative import foreign_numbers

log = logging.getLogger("sensorsense.reports")
MODEL = os.getenv("SENSORSENSE_REPORT_MODEL", "claude-opus-5-5")
SYSTEM = (
    "You rewrite sections of a geotechnical monitoring report so a site engineer can read them "
    "quickly. Keep every fact, instrument code, level name, date and number exactly as given; "
    "do not add facts, numbers, causes, advice or predictions; do not drop the review note. "
    "Return each section as a line '### <heading>' followed by its text, in the same order and "
    "with the same headings."
)


def _parse(text: str, headings: list[str]) -> list[dict] | None:
    out, cur = [], None
    for line in text.splitlines():
        if line.startswith("### "):
            cur = {"heading": line[4:].strip(), "text": ""}
            out.append(cur)
        elif cur is not None:
            cur["text"] = (cur["text"] + " " + line.strip()).strip()
    if [s["heading"] for s in out] != headings or any(not s["text"] for s in out):
        return None
    return out


def rewrite(sections: list[dict], client=None) -> tuple[list[dict], str, str]:
    """``(sections, author, note)``; author is ``assistant`` only when the rewrite passed."""
    if client is None:
        try:
            import anthropic
        except ImportError:
            return sections, "template", "assistant unavailable (anthropic not installed)"
        try:
            client = anthropic.Anthropic()
        except Exception as exc:  # no credentials
            return sections, "template", f"assistant unavailable ({type(exc).__name__})"
    source = "\n".join(f"### {s['heading']}\n{s['text']}" for s in sections)
    try:
        resp = client.messages.create(model=MODEL, max_tokens=16000, system=SYSTEM,
                                      messages=[{"role": "user", "content": source}])
    except Exception as exc:  # network / API error: never fail the report
        log.warning("report rewrite failed: %s", exc)
        return sections, "template", f"assistant failed ({type(exc).__name__})"
    if resp.stop_reason == "refusal":
        return sections, "template", "assistant declined; template text used"
    if resp.stop_reason == "max_tokens":
        return sections, "template", "assistant output truncated; template text used"
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    parsed = _parse(text, [s["heading"] for s in sections])
    if parsed is None:
        return sections, "template", "assistant changed the sections; template text used"
    bad = foreign_numbers(text, source)
    if bad:
        return sections, "template", ("assistant introduced numbers not in the analyses ("
                                      + ", ".join(sorted(bad)[:5]) + "); template text used")
    return parsed, "assistant", f"rephrased by {MODEL}; numbers checked against the analyses"
