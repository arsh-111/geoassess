"""Optional LLM access. Returns None when no API key / SDK so callers fall back offline."""

from __future__ import annotations

import os


def available() -> bool:
    if not os.getenv("ANTHROPIC_API_KEY"):
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def complete(system: str, prompt: str, max_tokens: int = 600) -> str | None:
    if not available():
        return None
    try:
        import anthropic

        client = anthropic.Anthropic()
        resp = client.messages.create(
            model=os.getenv("SENSORSENSE_MODEL", "claude-sonnet-4-6"), max_tokens=max_tokens,
            system=system, messages=[{"role": "user", "content": prompt}])
        return "".join(b.text for b in resp.content if b.type == "text").strip()
    except Exception:  # network/API failure -> caller falls back to the offline path
        return None
