"""Satellite InSAR points (v0.8): an asset layer next to the instruments."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import Field

from .base import LocalPosition, Model


class InsarPoint(Model):
    pid: str
    position: LocalPosition                 # local metres; up = 0 (shown on the ground)
    latitude: float
    longitude: float
    mean_velocity: float = Field(description="mm/year; negative = away from the satellite or "
                                             "down, depending on the product")
    velocity_std: float | None = None
    coherence: float | None = None
    n_epochs: int
    first: date
    last: date


class InsarLayer(Model):
    asset_id: str
    product: str = ""
    source_ref: str = ""
    velocity_unit: str = "mm/year"
    imported_at: datetime | None = None
    points: list[InsarPoint]


class InsarEpoch(Model):
    date: date
    value: float                            # mm, relative to the first epoch of the product


class NearbyInstrument(Model):
    code: str
    kind: str
    distance_m: float


class InsarPointDetail(Model):
    point: InsarPoint
    product: str = ""
    series: list[InsarEpoch]
    nearest_instruments: list[NearbyInstrument]
