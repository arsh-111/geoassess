"""Reports (v0.8): narrative, schedules and generated PDFs."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from .base import Model

ReportKind = Literal["status", "gistm"]   # gistm: monitoring evidence pack (v0.8)


class ReportSection(Model):
    heading: str
    text: str


class ReportNarrative(Model):
    asset_id: str
    kind: ReportKind
    generated_at: datetime
    author: Literal["template", "assistant"]   # assistant only when the numbers guard passed
    note: str = ""                             # why the template was kept, or what checked it
    sections: list[ReportSection]


class ReportScheduleCreate(Model):
    kind: ReportKind = "status"
    cadence: Literal["daily", "weekly", "monthly"]   # weekly: Mondays; monthly: the 1st
    hour_utc: int = Field(6, ge=0, le=23)
    use_assistant: bool = False


class ReportSchedule(ReportScheduleCreate):
    id: str
    asset_id: str
    next_run: datetime
    last_run: datetime | None = None
    last_error: str | None = None
    created_at: datetime


class GeneratedReport(Model):
    id: str
    asset_id: str
    kind: ReportKind
    schedule_id: str | None = None
    author: Literal["template", "assistant"]
    size_bytes: int
    created_at: datetime
