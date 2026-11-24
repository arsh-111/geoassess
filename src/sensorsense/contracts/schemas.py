"""API contract: request and response models for /api/v1.

Single source of truth for the backend (response_model / request bodies) and, through
contracts/openapi.json, for the frontend's generated TypeScript types. Owned by the integrator.

Conventions
    * JSON fields are snake_case. Timestamps are ISO-8601 UTC strings.
    * Positions are local East-North-Up metres relative to the asset origin.
    * Errors use RFC 7807 problem details (``Problem``), media type application/problem+json.
    * Analytic responses have a fixed core and ``extra="allow"`` for diagnostic detail, so the
      analytics can add fields without breaking clients; clients rely only on declared fields.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .catalog import AssetType, DataSource, DriverName, SensorCategory, SensorRole, Status

SENSOR_CODE_PATTERN = r"^[A-Z]{2,3}-\d{2,3}$"
ASSET_ID_PATTERN = r"^[a-z0-9][a-z0-9-]{1,62}$"


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Open(BaseModel):
    """Response with a fixed core plus optional diagnostic fields."""

    model_config = ConfigDict(extra="allow")


# =========================================================================== common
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


# =========================================================================== catalog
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


# =========================================================================== assets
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


# =========================================================================== BIM model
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


# =========================================================================== sensors
class SensorCreate(Model):
    code: str | None = Field(None, pattern=SENSOR_CODE_PATTERN)  # None -> auto from kind
    kind: str
    description: str = Field("", max_length=200)
    position: LocalPosition
    zone: str = Field("", max_length=40)
    host_element: str | None = None        # BIM element id hosting the instrument
    drivers: list[DriverName] | None = None  # None -> the kind's default drivers
    alert_level: float | None = None
    data_source: DataSource = "simulated"  # simulated: server generates a history


class SensorUpdate(Model):
    description: str | None = Field(None, max_length=200)
    position: LocalPosition | None = None
    zone: str | None = Field(None, max_length=40)
    host_element: str | None = None
    drivers: list[DriverName] | None = None
    alert_level: float | None = None


class Sensor(Model):
    code: str = Field(pattern=SENSOR_CODE_PATTERN)
    asset_id: str
    kind: str
    unit: str
    role: SensorRole
    description: str
    position: LocalPosition
    zone: str
    host_element: str | None
    drivers: list[DriverName]
    alert_level: float | None
    data_source: DataSource
    status: Status
    latest_value: float | None
    latest_timestamp: datetime | None
    created_at: datetime


# =========================================================================== readings
Freq = Literal["h", "6h", "D"]


class Reading(Model):
    timestamp: datetime
    value: float


class ReadingBatch(Model):
    readings: list[Reading] = Field(min_length=1, max_length=10_000)


class IngestResult(Model):
    inserted: int
    updated: int


class Series(Model):
    sensor_code: str
    unit: str
    freq: Freq
    timestamps: list[datetime]
    values: list[float | None]
    expected: list[float | None] | None = None   # load-based expectation (response sensors)


class Timeline(Model):
    """Everything the time slider needs in one request: driver curves and, per response
    sensor, the residual in sigma units on each day (for colouring the 3D view)."""

    freq: Literal["D"] = "D"
    timestamps: list[datetime]
    drivers: dict[DriverName, list[float | None]]
    residual_z: dict[str, list[float | None]]   # sensor code -> z per timestamp


# =========================================================================== analytics
class SensorStatusRow(Model):
    code: str
    kind: str
    status: Status
    reasons: list[str]
    residual_z_30d: float | None


class AssetStatus(Model):
    asset_id: str
    counts: StatusCounts
    sensors: list[SensorStatusRow]


class Health(Open):
    code: str
    status: Status
    reasons: list[str]
    latest: float | None = None
    unit: str
    alert_level: float | None = None
    residual_z_30d: float | None = None
    residual_sigma: float | None = None


class QualityReport(Open):
    code: str
    window_days: int
    issues: list[str]


class Hypothesis(Open):
    hypothesis: str
    title: str
    category: str
    score: float
    support: float = Field(ge=0, le=1)
    evidence_for: list[str]
    evidence_against: list[str]
    recommended_actions: list[str]


class Citation(Open):
    source: str
    heading: str
    text: str


class RootCause(Open):
    code: str
    status: Status
    summary: str
    most_likely: str
    hypotheses: list[Hypothesis]
    onset: datetime | None = None
    runbook_citations: list[Citation] = []


class LagMethod(Open):
    lag_hours: float


class LagResult(Open):
    code: str
    driver: DriverName
    resolution: str
    lag_hours: float | None
    accepted: bool
    agreement: str
    agreeing_methods: list[str]
    methods: dict[str, LagMethod]


class Changepoints(Open):
    code: str
    on: Literal["residual", "raw"]
    mode: Literal["level", "rate"]
    changepoints: list[datetime]


class HysteresisLoop(Model):
    load: list[float]
    response: list[float]
    timestamps: list[datetime]


class HysteresisResult(Open):
    code: str
    load: DriverName
    metrics: dict[str, float | None]
    descriptions: dict[str, str] = {}
    n_cycles: int
    loop: HysteresisLoop | None = None
    note: str | None = None


class ForecastPoint(Model):
    timestamp: datetime
    horizon_hours: int
    yhat: float
    lower: float
    upper: float


class Forecast(Open):
    code: str
    method: str
    coverage_target: float
    origin: datetime
    latest: float
    points: list[ForecastPoint]


# =========================================================================== agent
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
