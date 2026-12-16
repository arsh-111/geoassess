"""Shared base classes, conventions and common payloads (errors, positions, counts)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SENSOR_CODE_PATTERN = r"^[A-Z]{2,3}-\d{2,3}$"
ASSET_ID_PATTERN = r"^[a-z0-9][a-z0-9-]{1,62}$"


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Open(BaseModel):
    """Response with a fixed core plus optional diagnostic fields."""

    model_config = ConfigDict(extra="allow")


class Problem(Model):
    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None


class GeoPoint(Model):
    longitude: float = Field(ge=-180, le=180)
    latitude: float = Field(ge=-90, le=90)
    height: float = 0.0


class LocalPosition(Model):
    east: float
    north: float
    up: float


class StatusCounts(Model):
    OK: int = 0
    WATCH: int = 0
    ALERT: int = 0
    UNKNOWN: int = 0


class ServiceHealth(Model):
    status: Literal["ok"]
    version: str
