"""Sensors, readings and the v0.6 reduction layer (raw units, profiles, calibrations)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from ..catalog import DataSource, DriverName, SensorDataType, SensorRole, Status
from .base import SENSOR_CODE_PATTERN, LocalPosition, Model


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
