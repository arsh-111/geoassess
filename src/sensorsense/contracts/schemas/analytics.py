"""Per-instrument analytics: status, health, quality, RCA, lag, hysteresis, forecast,
synthesis."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from ..catalog import DriverName, Status
from .base import Model, Open, StatusCounts
from .design import TarpStatus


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
