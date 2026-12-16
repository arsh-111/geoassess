"""Catalog (asset types, sensor kinds), assets and their BIM model."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from ..catalog import AssetType, DriverName, SensorCategory, SensorDataType, SensorRole, Status
from .base import ASSET_ID_PATTERN, GeoPoint, Model, StatusCounts
from .models import ExternalModel


class AssetTypeInfo(Model):
    type: AssetType
    label: str
    description: str
    icon: str
    drivers: list[DriverName]


class SensorKindInfo(Model):
    kind: str
    label: str
    unit: str
    category: SensorCategory
    prefix: str
    role: SensorRole
    default_drivers: list[DriverName]
    data_type: SensorDataType = "scalar"


class AssetCreate(Model):
    name: str = Field(min_length=1, max_length=80)
    type: AssetType
    location: GeoPoint | None = None      # None -> the template's default site
    description: str = Field("", max_length=500)
    with_demo_data: bool = True           # generate a synthetic history + instruments
    seed: int | None = None               # reproducible demo data; None -> server chooses


class AssetUpdate(Model):
    name: str | None = Field(None, min_length=1, max_length=80)
    description: str | None = Field(None, max_length=500)
    location: GeoPoint | None = None


DataOrigin = Literal["synthetic", "external"]


class AssetSummary(Model):
    id: str = Field(pattern=ASSET_ID_PATTERN)
    name: str
    type: AssetType
    location: GeoPoint
    description: str
    sensor_count: int
    status_counts: StatusCounts
    overall_status: Status
    updated_at: datetime
    # synthetic: generated benchmark history with ground truth; external: readings came from
    # outside (ingested public data or a site's own instruments), no ground truth
    data_origin: DataOrigin = "synthetic"
    source_ref: str = ""                 # dataset citation of an ingested asset


class Extent(Model):
    east: tuple[float, float]
    north: tuple[float, float]
    up: tuple[float, float]


class AssetDetail(AssetSummary):
    created_at: datetime
    datum_level: float                     # elevation (m) that maps to local up = 0
    extent: Extent                         # bounding box of the BIM model, local metres
    drivers: dict[DriverName, str]         # driver -> sensor code measuring it
    data_start: datetime | None
    data_end: datetime | None


class AssetPage(Model):
    items: list[AssetSummary]
    total: int


class Mesh(Model):
    positions: list[float]                 # flat [e, n, u, e, n, u, ...] local metres
    indices: list[int]                     # triangles


class WaterSurface(Model):
    """A dynamic flat surface whose height follows a level sensor (reservoir, lake,
    groundwater). Rendered by the client and updated only when the selected date changes."""

    polygon: list[tuple[float, float]]     # (east, north) outline, local metres
    level_sensor: str                      # sensor code whose reading is the elevation
    datum_level: float                     # elevation that maps to up = 0


class BimElement(Model):
    id: str
    global_id: str = Field(min_length=22, max_length=22)   # IFC GlobalId
    ifc_class: str
    name: str
    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    opacity: float = Field(ge=0, le=1)
    pickable: bool = True
    properties: dict[str, str | float | int | bool | None]
    mesh: Mesh | None = None
    water_surface: WaterSurface | None = None


class BimProject(Model):
    name: str
    global_id: str
    schema_name: str


class BimSite(Model):
    origin: GeoPoint
    datum_level: float
    frame: Literal["local-enu-m"] = "local-enu-m"


class BimModel(Model):
    project: BimProject
    site: BimSite
    elements: list[BimElement]
    external_models: list[ExternalModel] = []


class AuthConfig(Model):
    """Public sign-on settings for the browser (v0.8). ``enabled`` false: no sign-on."""
    enabled: bool
    issuer: str | None = None
    client_id: str | None = None
    scope: str = "openid profile email"
