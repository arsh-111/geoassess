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
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .catalog import (
    AssetType,
    DataSource,
    DriverName,
    SensorCategory,
    SensorDataType,
    SensorRole,
    Status,
)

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
    data_type: SensorDataType = "scalar"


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
    external_models: list[ExternalModel] = []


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
    data_type: SensorDataType = "scalar"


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


ReadingLayer = Literal["raw", "reduced"]


class Provenance(Model):
    """Where a series came from. Raw readings are never modified; every reduced value is
    derived from them by ``method`` with ``parameters`` (v0.6 reduction layer)."""

    layer: ReadingLayer
    method: str                          # e.g. "identity", "vw_polynomial+thermal+barometric"
    version: str                         # reduction code version
    parameters: dict[str, Any] = {}
    computed_at: datetime | None = None
    inputs: list[str] = []               # e.g. calibration ids, driver codes
    notes: list[str] = []


class Series(Model):
    sensor_code: str
    unit: str
    freq: Freq
    timestamps: list[datetime]
    values: list[float | None]
    expected: list[float | None] | None = None   # load-based expectation (response sensors)
    layer: ReadingLayer = "reduced"
    provenance: Provenance | None = None
    gap_mask: list[bool] | None = None   # True where the bin lies inside a long gap


# --------------------------------------------------------------------------- raw units (v0.6)
class RawUnitReading(Model):
    """Vibrating-wire style raw reading: frequency (Hz) or digits (f^2/1000), with the
    gauge thermistor temperature."""

    timestamp: datetime
    frequency_hz: float | None = Field(None, gt=0)
    digits: float | None = Field(None, gt=0)
    temperature_c: float | None = None
    reader_id: str | None = Field(None, max_length=80)
    probe_serial: str | None = Field(None, max_length=80)
    notes: str | None = Field(None, max_length=500)
    manual: bool = False


class RawUnitBatch(Model):
    readings: list[RawUnitReading] = Field(min_length=1, max_length=10_000)


class ManualReading(Model):
    """A hand-taken reading at an irregular time, in engineering units."""

    timestamp: datetime
    value: float
    reader_id: str = Field(min_length=1, max_length=80)
    probe_serial: str | None = Field(None, max_length=80)
    notes: str | None = Field(None, max_length=500)


class ManualBatch(Model):
    readings: list[ManualReading] = Field(min_length=1, max_length=10_000)


class ProfileSurvey(Model):
    """One traversing-inclinometer survey: readings at each depth in both probe orientations
    (A0/A180 along the A axis, B0/B180 along B), in instrument units."""

    timestamp: datetime
    probe_serial: str = Field(min_length=1, max_length=80)
    reader_id: str | None = Field(None, max_length=80)
    depths: list[float] = Field(min_length=2)            # m below casing top, ascending
    a0: list[float]
    a180: list[float]
    b0: list[float]
    b180: list[float]
    notes: str | None = Field(None, max_length=500)


class ProfileBatch(Model):
    surveys: list[ProfileSurvey] = Field(min_length=1, max_length=1_000)


class ReducedSurvey(Model):
    timestamp: datetime
    probe_serial: str
    checksum_a: list[float]              # A0 + A180 per depth (instrument units)
    checksum_b: list[float]
    incremental_a: list[float]           # mm per interval, after corrections, vs baseline
    incremental_b: list[float]
    cumulative_a: list[float]            # mm, summed from the fixed bottom
    cumulative_b: list[float]
    resultant: list[float]               # mm
    azimuth_deg: list[float]             # direction of the resultant, clockwise from A+
    corrections: dict[str, float] = {}   # e.g. bias_shift_a, bias_shift_b, rotation_deg
    flags: list[str] = []                # e.g. "checksum_outlier", "bias_shift_corrected"


class ShearZone(Model):
    depth_m: float
    depth_uncertainty_m: float           # at most one probe interval
    displacement_mm: float               # incremental resultant at the shear zone (latest)
    rate_mm_per_day: float | None = None
    since: datetime | None = None


class InclinometerProfile(Model):
    sensor_code: str
    interval_m: float
    depths: list[float]
    baseline_timestamp: datetime         # surveys are differenced against this survey
    surveys: list[ReducedSurvey]
    shear_zone: ShearZone | None = None
    provenance: Provenance


# --------------------------------------------------------------------------- calibration (v0.6)
class CalibrationCreate(Model):
    """A calibration certificate, with R in digits:
    ``linear``: P = G * (R - R0), coefficients [G];
    ``polynomial``: P = A*R^2 + B*R + C, coefficients [A, B, C].
    Thermal correction adds K * (T - T0); barometric compensation subtracts (B - B0) for
    unvented gauges."""

    serial: str = Field(min_length=1, max_length=80)
    method: Literal["linear", "polynomial"]
    coefficients: list[float] = Field(min_length=1, max_length=3)
    zero_reading: float | None = None          # R0 (digits), linear method
    thermal_factor: float | None = None        # K, pressure units per degC
    zero_temperature_c: float | None = None    # T0
    zero_barometric_kpa: float | None = None   # B0 (unvented gauges)
    valid_from: datetime
    valid_to: datetime | None = None
    source: str = Field("", max_length=200)     # certificate reference


class Calibration(CalibrationCreate):
    id: str
    sensor_code: str
    created_at: datetime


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
    early_warning: bool = False          # adaptive CUSUM alarm (separate from status)


class AssetStatus(Model):
    asset_id: str
    counts: StatusCounts
    sensors: list[SensorStatusRow]


class AdaptiveSignal(Model):
    """Adaptive early-detection signal (CUSUM on the residual with a regime-aware scale).
    Separate from ``Health.status``; it never changes it."""

    alarm: bool
    since: datetime | None = None
    direction: Literal["up", "down"] | None = None
    cusum: float
    threshold: float
    sigma: float | None = None           # scale used today (engineering units)
    sigma_ratio: float | None = None     # today's scale / the reference-year sigma
    zone: str | None = None
    zone_support: list[str] = []         # other instruments of the zone also in alarm


class Health(Open):
    code: str
    status: Status
    reasons: list[str]
    latest: float | None = None
    unit: str
    alert_level: float | None = None
    residual_z_30d: float | None = None
    residual_sigma: float | None = None
    statistical_signal: Status | None = None      # same as status (explicit name, v0.6)
    design_signal: TarpStatus | None = None       # TARP / envelope signal, independent
    early_warning: AdaptiveSignal | None = None   # adaptive detection signal (v0.7)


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
    ci_low_hours: float | None = None     # block-bootstrap confidence interval (e.g. 90 %)
    ci_high_hours: float | None = None


class Correlogram(Model):
    """Cross-correlation of the prepared (differenced / prewhitened) series, for plotting."""

    lags_hours: list[float]
    values: list[float]
    significance: float                   # |r| above this is significant (~2/sqrt(n))


class LagResult(Open):
    code: str
    driver: DriverName
    resolution: str
    lag_hours: float | None
    accepted: bool
    agreement: str
    agreeing_methods: list[str]
    methods: dict[str, LagMethod]
    consensus_ci_hours: tuple[float, float] | None = None
    confidence: Literal["high", "medium", "low", "none"] | None = None
    correlogram: Correlogram | None = None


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
    indices: dict[str, float | None] = {}     # e.g. lloyd_hi, zuecco_ratio, normalized_area
    consensus: HysteresisConsensus | None = None


class HysteresisConsensus(Model):
    hysteretic: bool | None                   # None = indices disagree / not enough cycles
    direction: Literal["clockwise", "anticlockwise", "none", "mixed"]
    agreement: str                            # e.g. "3/3 indices"
    phase_lag_hours: float | None = None      # comparable with the lag analysis


class ForecastPoint(Model):
    timestamp: datetime
    horizon_hours: int
    yhat: float
    lower: float
    upper: float
    quantiles: dict[str, float] | None = None   # "0.05".."0.95" -> value, for fan charts


class ForecastMember(Model):
    name: str                                    # e.g. hst_baseline, lightgbm, persistence
    description: str
    weight: float | None = None                  # contribution in the combination, if linear


class ForecastEvaluation(Model):
    """Held-out evaluation of the combined probabilistic forecast."""

    coverage: float                              # empirical coverage of the nominal interval
    pinball_loss: float | None = None
    winkler_score: float | None = None
    crps: float | None = None
    pit_histogram: list[float] | None = None     # PIT frequencies in equal bins (flat = calibrated)
    reliability: list[tuple[float, float]] | None = None  # (nominal, observed) quantile levels


class Forecast(Open):
    code: str
    method: str
    coverage_target: float
    origin: datetime
    latest: float
    points: list[ForecastPoint]
    members: list[ForecastMember] = []
    evaluation: ForecastEvaluation | None = None


# =========================================================================== synthesis
class ConsistencyCheck(Model):
    check: str                       # machine id, e.g. "lag_vs_hysteresis_phase"
    title: str
    passed: bool | None              # None = not applicable / not enough evidence
    detail: str


class AnalysisSynthesis(Open):
    """Cross-feature consensus: do lag, hysteresis and forecast tell a consistent story?"""

    code: str
    lag: dict[str, LagResult]                  # driver -> lag result
    hysteresis: HysteresisResult | None
    forecast: Forecast | None
    checks: list[ConsistencyCheck]
    confidence: Literal["high", "medium", "low"]
    summary: str


# =========================================================================== alerts timeline
AlertSource = Literal["health", "quality", "behaviour", "mspc", "self_check"]


class AlertEpisode(Model):
    id: str
    sensor_code: str | None          # None = asset-level (behaviour / MSPC / self-check)
    source: AlertSource
    level: Literal["WATCH", "ALERT"]
    start: datetime
    end: datetime | None             # None = still active
    title: str
    reasons: list[str]
    peak_z: float | None = None
    acknowledged: bool = False
    acknowledged_by: str | None = None
    acknowledged_at: datetime | None = None
    acknowledgement_note: str | None = None
    verdict: AlertVerdict | None = None
    verdict_by: str | None = None        # who gave the verdict (may differ from acknowledged_by)
    verdict_at: datetime | None = None
    field_cause: FieldCause | None = None    # cause confirmed by a field inspection
    inspected_at: datetime | None = None     # when the inspection took place


class EventMarker(Model):
    """Ground-truth incident (synthetic demo assets only) for comparing with alerts."""

    event_id: str
    category: str
    start: datetime
    description: str
    sensors: list[str]


class AlertTimeline(Model):
    asset_id: str
    start: datetime
    end: datetime
    episodes: list[AlertEpisode]
    events: list[EventMarker] = []


AlertVerdict = Literal["confirmed", "false_alarm", "known_cause"]
# ground truth from a field inspection: what actually caused the alert or finding
FieldCause = Literal["structural", "environmental", "instrument", "telemetry", "unknown"]


class AlertAck(Model):
    acknowledged_by: str = Field(min_length=1, max_length=80)
    note: str = Field("", max_length=500)
    verdict: AlertVerdict | None = None  # analyst's judgement; feeds the behaviour track record
    field_cause: FieldCause | None = None  # field verification (omit to keep the stored one)
    inspected_at: datetime | None = None   # default: now, when field_cause is given


# =========================================================================== behaviour
class MspcChart(Model):
    """Multivariate statistical process control on driver-corrected residuals (PCA)."""

    variables: list[str]                 # sensor codes used
    n_components: int
    explained_variance: list[float]
    timestamps: list[datetime]
    t2: list[float | None]
    spe: list[float | None]
    t2_limit: float
    spe_limit: float
    contributions: dict[str, list[float | None]] = {}   # reconstruction-based contribution


class EmbeddingPoint(Model):
    sensor_code: str
    window: int                          # index into BehaviourAssessment.windows
    x: float
    y: float
    cluster: int | None


class ClusterInfo(Model):
    id: int
    size: int
    label: str                           # human-readable, e.g. "stable hydraulic response"


class SensorTrack(Model):
    sensor_code: str
    zone: str
    reference_cluster: int | None
    clusters: list[int | None]           # cluster per window
    transitioned: bool


class ClusterTransition(Model):
    sensor_code: str
    zone: str
    from_cluster: int | None
    to_cluster: int | None
    at: datetime
    persistence_windows: int


class EarlyWarning(Model):
    id: str
    level: Literal["WATCH", "ALERT"]
    raised_at: datetime
    title: str
    detail: str
    sensors: list[str]
    evidence: list[str]


class SensorCorrection(Model):
    """Self-correction at data level: a faulty sensor's values are replaced by a PCA
    reconstruction for analytics only (raw readings are never modified)."""

    sensor_code: str
    start: datetime
    end: datetime | None
    reason: str
    method: Literal["pca_reconstruction"]
    validity_index: float


class ModelHealth(Model):
    status: Literal["healthy", "degraded", "retrain_recommended"]
    reference_start: datetime
    reference_end: datetime
    explained_variance_ratio: float
    reference_false_alarm_rate: float
    last_updated: datetime
    notes: list[str]


class FeatureChange(Model):
    """One behaviour change of one sensor, in engineering terms (before = reference period,
    after = the window where the finding is evaluated)."""

    sensor_code: str
    feature: Literal["level", "trend", "driver_sensitivity", "response_lag", "noise",
                     "autocorrelation", "driver_correlation"]
    driver: DriverName | None = None     # for the driver_* and response_lag features
    label: str                           # plain language, e.g. "Response to water level"
    before: float | None
    after: float | None
    unit: str                            # e.g. "kPa/m", "days", "mm/month", "" for ratios
    z: float                             # change in units of the reference variability


class BehaviourFinding(Model):
    """A plain-language, evidence-backed statement about a change in asset behaviour."""

    id: str
    level: Literal["WATCH", "ALERT"]
    zone: str
    sensors: list[str]
    started: datetime                    # first window where the change is significant
    headline: str                        # e.g. "Toe: seepage rising independently of reservoir"
    changes: list[FeatureChange]         # strongest first
    confidence: Literal["low", "medium", "high"]
    confidence_reasons: list[str]        # methods agree, persistence, data quality, health
    warning_id: str | None = None        # EarlyWarning this finding explains
    related_alert_ids: list[str] = []    # AlertEpisode ids overlapping in sensors and time
    suggested_checks: list[str] = []     # field checks; RCA hypothesis keys where applicable


class DepartureMatrix(Model):
    """How far each sensor's behaviour is from its own reference, per window (robust z,
    0 = as usual). Rows follow ``sensors``; columns follow BehaviourAssessment.windows."""

    sensors: list[str]
    zones: list[str]                     # zone per sensor (same order)
    scores: list[list[float | None]]     # [sensor][window]
    threshold: float                     # score above which a departure is significant


class TrackRecord(Model):
    """How this early-warning model performed on this asset's own history."""

    basis: Literal["ground_truth", "analyst_verdicts", "none"]
    period_start: datetime | None = None
    period_end: datetime | None = None
    warnings: int
    confirmed: int                       # matched an incident (or analyst verdict confirmed)
    false_alarms: int
    missed: int                          # incidents with no warning (ground truth basis only)
    median_lead_days_vs_health_alert: float | None = None   # > 0 = warned earlier
    median_lead_days_vs_onset: float | None = None          # ground truth basis only
    notes: list[str] = []


class BehaviourSummary(Model):
    status: Literal["normal", "changing", "abnormal", "unknown"]
    since: datetime | None = None
    headline: str                        # one sentence for the asset
    sensors_departed: int
    sensors_total: int


class BehaviourAssessment(Open):
    asset_id: str
    method: str
    window_days: int
    windows: list[datetime]              # window end times
    mspc: MspcChart
    embeddings: dict[Literal["pca", "umap"], list[EmbeddingPoint]]
    clusters: list[ClusterInfo]
    tracks: list[SensorTrack]
    transitions: list[ClusterTransition]
    warnings: list[EarlyWarning]
    corrections: list[SensorCorrection]
    model_health: ModelHealth
    summary: BehaviourSummary | None = None
    findings: list[BehaviourFinding] = []
    departure: DepartureMatrix | None = None
    track_record: TrackRecord | None = None


# =========================================================================== design / TARP (v0.6)
class EnvelopePoint(Model):
    x: float | datetime                  # date (basis "time") or driver value (basis "load")
    expected: float
    lower: float
    upper: float


class DesignEnvelopeCreate(Model):
    """Design-predicted behaviour of one instrument (e.g. from FEM output)."""

    basis: Literal["time", "load"]
    load_driver: DriverName | None = None    # required when basis == "load"
    points: list[EnvelopePoint] = Field(min_length=2, max_length=10_000)
    source: str = Field(min_length=1, max_length=300)   # e.g. "FEM run 2024-03, section B"


class DesignEnvelope(DesignEnvelopeCreate):
    id: str
    sensor_code: str
    imported_at: datetime
    imported_by: str


class TarpTrigger(Model):
    kind: Literal["value", "rate"]
    basis: Literal["reading", "envelope_margin"] = "reading"
    operator: Literal[">=", "<="]
    threshold: float                     # value: engineering units; rate: units per day
    window_days: float | None = Field(None, gt=0)       # rate triggers
    persistence_hours: float = Field(0, ge=0)


class TarpLevelDef(Model):
    name: str = Field(min_length=1, max_length=40)       # e.g. Green / Amber / Red / Black
    rank: int = Field(ge=0)                              # 0 = normal; higher = more severe
    triggers: list[TarpTrigger] = []                     # any trigger raises to this level
    required_actions: list[str] = []
    responsible_role: str = Field("", max_length=80)
    response_time_h: float | None = Field(None, gt=0)
    escalation_chain: list[str] = []                     # next roles if the deadline passes


class TarpPlanCreate(Model):
    levels: list[TarpLevelDef] = Field(min_length=1, max_length=10)
    source: str = Field("", max_length=300)


class TarpPlan(TarpPlanCreate):
    sensor_code: str
    version: int
    updated_at: datetime
    updated_by: str


class TarpCrossing(Model):
    at: datetime
    from_level: str
    to_level: str
    trigger: str                         # human-readable trigger that fired
    value: float | None = None
    data_quality_caveat: bool = False


class TarpStatus(Model):
    sensor_code: str
    level: str | None                    # None when no plan is defined
    rank: int | None
    since: datetime | None = None
    envelope: Literal["inside", "above", "below", "not_covered", "none"] = "none"
    envelope_margin: float | None = None # distance to the nearest bound (units; negative = outside)
    crossings: list[TarpCrossing] = []
    levels: list[str] = []               # ordered level names of the plan


class EscalationAction(Model):
    at: datetime
    actor: str
    kind: Literal["acknowledged", "action", "note", "escalated", "closed", "notified",
                  "notify_failed"]
    text: str = ""


class Escalation(Model):
    id: str
    asset_id: str
    sensor_code: str
    level: str
    triggered_at: datetime
    required_actions: list[str]
    assignee_role: str
    deadline: datetime | None
    status: Literal["open", "acknowledged", "actioned", "closed", "escalated"]
    historical: bool = False             # replayed from past data; not escalated in real time
    history: list[EscalationAction] = []


class EscalationUpdate(Model):
    actor: str = Field(min_length=1, max_length=80)
    action: Literal["acknowledge", "record_action", "note", "close"]
    text: str = Field("", max_length=2000)


class AuditEvent(Model):
    id: int
    at: datetime
    actor: str
    action: str                          # e.g. "alert.ack", "tarp.update", "escalation.close"
    entity_type: str
    entity_id: str
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    note: str = ""


class AuditPage(Model):
    items: list[AuditEvent]
    total: int


# =========================================================================== field report (v0.7)
class FieldReportSensor(Model):
    code: str
    zone: str
    role: SensorRole
    statistical_signal: Status
    design_level: str | None = None
    design_rank: int | None = None
    early_warning: bool = False


class FieldVerification(Model):
    alert_id: str
    sensor_code: str | None
    source: AlertSource
    level: Literal["WATCH", "ALERT"]
    start: datetime
    title: str
    verdict: AlertVerdict | None = None
    field_cause: FieldCause | None = None
    inspected_at: datetime | None = None
    acknowledged_by: str | None = None
    note: str = ""


class FieldReport(Model):
    """Status and audit summary for export: both signals per instrument, open escalations and
    every acknowledged / field-verified alert."""

    asset_id: str
    asset_name: str
    generated_at: datetime
    data_origin: DataOrigin
    source_ref: str = ""
    sensors: list[FieldReportSensor]
    open_escalations: list[Escalation]
    verifications: list[FieldVerification]
    cause_counts: dict[str, int]         # field_cause -> number of verified alerts
    audit_events: int


# =========================================================================== zones (v0.7)
class ZoneState(Model):
    zone: str
    sensor_codes: list[str]
    centroid: LocalPosition
    statistical_signal: Status           # worst instrument status in the zone
    design_level: str | None = None      # highest TARP level in the zone
    design_rank: int | None = None
    max_abs_z: float | None = None       # largest |30-day residual| in sigma
    early_warning: list[str] = []        # instruments with an adaptive alarm


class ZoneSummary(Model):
    asset_id: str
    zones: list[ZoneState]


# =========================================================================== what-if (v0.7)
class DriverAdjustment(Model):
    driver: DriverName
    mode: Literal["offset", "scale", "set"]
    value: float
    ramp: bool = False                   # reach the change linearly over the window


class WhatIfRequest(Model):
    adjustments: list[DriverAdjustment] = Field(min_length=1, max_length=6)
    days: int = Field(30, ge=1, le=365)
    start: datetime | None = None        # None: from the day after the last reading


class WhatIfPoint(Model):
    timestamp: datetime
    baseline: float                      # predicted with the drivers unchanged
    scenario: float                      # predicted with the adjusted drivers
    lower: float
    upper: float
    tarp_level: str | None = None        # TARP level of the scenario value (with a plan)


class WhatIfDriverSeries(Model):
    driver: str
    baseline: list[float]
    scenario: list[float]


class WhatIfResult(Model):
    code: str
    unit: str
    start: datetime
    days: int
    points: list[WhatIfPoint]
    drivers: list[WhatIfDriverSeries]
    coverage: float                      # nominal interval coverage (empirical, not guaranteed)
    anchor: float                        # residual carried forward (units)
    method: str
    peak_tarp_level: str | None = None
    alert_level: float | None = None
    exceeds_alert_level: bool
    caveats: list[str] = []


# =========================================================================== model store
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


# =========================================================================== model library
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


BimModel.model_rebuild()
HysteresisResult.model_rebuild()
Health.model_rebuild()
