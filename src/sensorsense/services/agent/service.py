"""Agent use cases."""

from __future__ import annotations

from ...assistant import agent, tools
from ...contracts import schemas as s
from ..assets import service as assets
from ..common.errors import Invalid


def ask(asset_id: str, question: str) -> s.AskResponse:
    assets.version(asset_id)  # 404 for an unknown asset
    return s.AskResponse(**agent.answer(question, asset_id=asset_id))


def research(question: str) -> s.ResearchResponse:
    out = tools.run_tool("research", {"question": question})
    if "error" in out:
        raise Invalid(out["error"])
    return s.ResearchResponse(**out)
