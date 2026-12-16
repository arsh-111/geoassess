"""Assistant: ask and research."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .analytics import Health, HysteresisResult
from .assets import BimModel
from .base import Model, Open


class AskRequest(Model):
    question: str = Field(min_length=3, max_length=500)


class ToolCall(Open):
    tool: str
    args: dict


class AskResponse(Open):
    mode: Literal["llm", "offline"]
    answer: str
    tool_calls: list[ToolCall]
    sources: list[dict] = []


class ResearchResponse(Open):
    answer: str


BimModel.model_rebuild()
HysteresisResult.model_rebuild()
Health.model_rebuild()
