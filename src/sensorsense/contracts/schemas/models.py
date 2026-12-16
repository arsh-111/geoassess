"""Model store (fitted analytics models) and the 3D model library."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from ..catalog import AssetType
from .base import LocalPosition, Model

ModelKind = Literal["baseline", "behaviour_reference", "departure_reference", "lag", "forecast"]


class ModelArtifact(Model):
    """A fitted model persisted in the model store (parameters only, safe formats: JSON + npz).
    Reused until its code fingerprint, sensor set or training-window data change, or it is due
    for a scheduled refit."""

    id: str                              # content-addressed, e.g. "ma-<12 hex>"
    asset_id: str
    kind: ModelKind
    subject: str                         # sensor code, "asset", or "SENSOR|driver" for lag
    version: int                         # increments per (asset, kind, subject)
    status: Literal["active", "superseded", "stale", "failed"]
    trained_at: datetime
    train_start: datetime | None = None
    train_end: datetime | None = None
    n_samples: int | None = None
    code_fingerprint: str
    data_fingerprint: str                # hash of training-window readings + sensor set
    size_bytes: int
    sha256: str
    metrics: dict[str, float] = {}       # e.g. cv_rmse, explained_variance, false_alarm_rate
    reason: str                          # why it was (re)trained: "first_fit", "code_changed", ...
    stale_reason: str | None = None


class ModelStoreSummary(Model):
    asset_id: str
    artifacts: list[ModelArtifact]       # active and stale first, newest first
    active: int
    stale: int
    total_bytes: int
    next_scheduled_refit: datetime | None = None
    last_hit_ratio: float | None = None  # share of model loads served from the store
    hits: int | None = None              # persisted counters (survive restarts)
    misses: int | None = None
    counters_since: datetime | None = None


class RetrainRequest(Model):
    kinds: list[ModelKind] | None = None  # None = all kinds for the asset
    reason: str = Field("manual", max_length=200)


class RetrainResult(Model):
    asset_id: str
    queued_kinds: list[ModelKind]
    queued_at: datetime
    message: str


ModelFormat = Literal["glb", "gltf", "3dtiles"]


class LibraryModel(Model):
    """A freely licensed 3D model the platform can place on any asset."""

    id: str
    name: str
    description: str
    format: ModelFormat
    licence: str                         # SPDX-like id, e.g. CC-BY-4.0, CC0-1.0, ODbL-1.0
    attribution: str
    source_url: str
    suggested_asset_types: list[AssetType]
    size_bytes: int | None = None
    available: bool                      # downloaded/converted and ready to serve


class ExternalModelCreate(Model):
    library_id: str
    position: LocalPosition
    heading_deg: float = 0.0
    scale: float = Field(1.0, gt=0)


class ExternalModel(Model):
    id: str
    library_id: str
    name: str
    format: ModelFormat
    url: str                             # served by the gateway (static), relative URL
    position: LocalPosition
    heading_deg: float
    scale: float
    licence: str
    attribution: str
