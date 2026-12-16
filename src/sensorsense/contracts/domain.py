"""Domain contract between the scenario package (asset simulators + BIM) and the backend.

scenario-engineer implements ``AssetTemplate`` for every asset type and registers it in
``sensorsense.scenario.registry``; backend-engineer only uses what is declared here:

    from sensorsense.scenario.registry import get_template, list_templates
    generated = get_template("mine").generate(name="North Pit", origin=None, seed=7)
    history = get_template("mine").simulate_sensor(drivers_hourly, sensor_def, seed=3)

Nothing in the backend may import scenario internals beyond ``registry``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

import pandas as pd


@dataclass(frozen=True)
class SensorDefinition:
    code: str                         # e.g. "PZ-03" (matches schemas.SENSOR_CODE_PATTERN)
    kind: str                         # key of catalog.SENSOR_KINDS
    unit: str
    role: str                         # "driver" | "response"
    description: str
    position: tuple[float, float, float]   # local (east, north, up) metres
    zone: str                         # instruments in one zone are expected to move together
    host_element: str | None          # BIM element id
    drivers: tuple[str, ...]          # catalog.DRIVERS this instrument responds to
    alert_level: float | None = None
    limits: tuple[float, float] | None = None   # physical range (e.g. soil moisture)


@dataclass(frozen=True)
class GroundTruthEvent:
    event_id: str
    category: str                     # structural | instrument | telemetry | environmental
    start: pd.Timestamp
    description: str
    expected_cause: dict[str, str]    # sensor code -> catalog.RCA_HYPOTHESES key
    # When each affected instrument starts to deviate (lets early warnings be scored by lead
    # time). Optional: empty means "from ``start``".
    sensor_onsets: dict[str, pd.Timestamp] = field(default_factory=dict)


@dataclass
class GeneratedAsset:
    asset_type: str
    name: str
    description: str
    origin: tuple[float, float, float]            # longitude, latitude, height
    datum_level: float                            # elevation that maps to local up = 0
    driver_sensors: dict[str, str]                # driver name -> sensor code
    sensors: list[SensorDefinition]
    readings: dict[str, pd.DataFrame]             # code -> hourly frame [timestamp, value]
    bim_model: dict                               # validates against schemas.BimModel
    events: list[GroundTruthEvent] = field(default_factory=list)
    true_lag_hours: dict[tuple[str, str], float] = field(default_factory=dict)
    # ---- v0.6 reduction layer (all optional; empty for assets without such instruments)
    # profile instruments: code -> surveys, each a dict shaped like schemas.ProfileSurvey
    profile_surveys: dict[str, list[dict]] = field(default_factory=dict)
    # vibrating-wire instruments: code -> frame [timestamp, digits, temperature_c]
    raw_units: dict[str, pd.DataFrame] = field(default_factory=dict)
    # code -> certificates, each a dict shaped like schemas.CalibrationCreate
    calibrations: dict[str, list[dict]] = field(default_factory=dict)
    # code -> frame [timestamp, value, reader_id, probe_serial, notes] at irregular times
    manual_readings: dict[str, pd.DataFrame] = field(default_factory=dict)
    # ground truth for the reduction layer, e.g. {"IP-01": {"shear_zone_depth_m": 12.5,
    # "bias_shift_surveys": [...], "rotation_deg": 1.5}, "VW-01": {"true_pressure": frame}}
    reduction_truth: dict[str, dict] = field(default_factory=dict)
    # ---- v0.6 Phase 2: design envelopes and TARP (all optional)
    # code -> dict shaped like schemas.DesignEnvelopeCreate
    design_envelopes: dict[str, dict] = field(default_factory=dict)
    # code -> dict shaped like schemas.TarpPlanCreate
    tarp_plans: dict[str, dict] = field(default_factory=dict)
    # code -> expected crossings of the TRUE (noise-free) signal:
    #   [{"at": Timestamp, "from_level": str, "to_level": str, "event_id": str | None}]
    # an empty list for an instrument with a plan means "must never leave the base level"
    tarp_truth: dict[str, list[dict]] = field(default_factory=dict)


@runtime_checkable
class AssetTemplate(Protocol):
    asset_type: str
    label: str
    description: str
    default_origin: tuple[float, float, float]

    def generate(self, name: str, origin: tuple[float, float, float] | None, seed: int,
                 days: int = 730, end: pd.Timestamp | None = None) -> GeneratedAsset:
        """Full synthetic asset: instruments, two years of hourly readings, BIM, events."""
        ...

    def simulate_sensor(self, drivers: pd.DataFrame, sensor: SensorDefinition,
                        seed: int) -> pd.DataFrame:
        """History for an instrument a user adds later. ``drivers`` is the asset's hourly
        driver frame (index = timestamps, columns = driver names present on the asset).
        Returns a [timestamp, value] frame on the same timestamps."""
        ...


# --------------------------------------------------------------------------- model library
# scenario-engineer implements ``sensorsense.model_library.registry`` with
#     list_entries() -> list[LibraryEntry]      get_entry(library_id) -> LibraryEntry (KeyError)
# backend-engineer serves ``local_path`` files statically at ``/static/models/<file_name>``
# and exposes entries through GET /api/v1/model-library (schemas.LibraryModel).


@dataclass(frozen=True)
class LibraryEntry:
    library_id: str
    name: str
    description: str
    format: str                       # "glb" | "gltf" | "3dtiles"
    licence: str                      # SPDX-like id, e.g. CC-BY-4.0
    attribution: str
    source_url: str
    suggested_asset_types: tuple[str, ...]
    file_name: str                    # file (or tileset folder) inside data/external_models/
    sha256: str | None = None
    size_bytes: int | None = None

    def local_path(self, root: str = "data/external_models") -> str:
        return f"{root}/{self.file_name}"
