"""Digital twin (v0.7): field report, zone states and what-if scenarios."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from ..catalog import DriverName, SensorRole, Status
from .alerts import AlertSource, AlertVerdict, FieldCause
from .assets import DataOrigin
from .base import LocalPosition, Model
from .design import Escalation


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


class ZoneState(Model):
    zone: str
    sensor_codes: list[str]
    centroid: LocalPosition
    statistical_signal: Status           # worst instrument status in the zone
    design_level: str | None = None      # highest TARP level in the zone
    design_rank: int | None = None
    max_abs_z: float | None = None       # largest |30-day residual| in sigma
    early_warning: list[str] = []        # instruments with an adaptive alarm
    # v0.8 criticality index (analytics/criticality.py): ranks zones, never replaces a signal
    criticality: float | None = None     # 0..100
    criticality_band: Literal["low", "moderate", "high", "critical"] | None = None
    criticality_parts: dict[str, float] = {}   # design / statistical / departure / shift, 0..1


class ZoneSummary(Model):
    asset_id: str
    zones: list[ZoneState]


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
