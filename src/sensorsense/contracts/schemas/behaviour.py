"""Asset-wide behavioural early warning (MSPC, embedding, clusters, findings)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from ..catalog import DriverName
from .base import Model, Open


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
