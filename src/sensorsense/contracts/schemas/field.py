"""Field workflow (v0.8): invalid-reading flags and inspections with photos."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from .base import Model


class ReadingFlag(Model):
    timestamp: datetime
    reason: str
    flagged_by: str
    flagged_at: datetime


class ReadingFlagRequest(Model):
    """Flag (or, on the clear endpoint, unflag) readings by their exact timestamps."""
    timestamps: list[datetime] = Field(min_length=1, max_length=1000)
    reason: str = Field(min_length=3, max_length=500)
    by: str = Field(min_length=1, max_length=80)


class ReadingFlagResult(Model):
    changed: int                          # readings whose flag state changed
    unknown: list[datetime] = []          # timestamps with no reading (nothing done)


class InspectionCreate(Model):
    sensor_code: str | None = Field(None, max_length=32)
    zone: str | None = Field(None, max_length=80)
    condition: Literal["ok", "concern", "urgent"]
    note: str = Field("", max_length=4000)
    inspector: str = Field(min_length=1, max_length=80)
    observed_at: datetime | None = None   # None: now (server time)


class InspectionPhoto(Model):
    id: str
    content_type: str
    size_bytes: int
    created_at: datetime


class Inspection(InspectionCreate):
    id: str
    asset_id: str
    observed_at: datetime
    created_at: datetime
    photos: list[InspectionPhoto] = []
