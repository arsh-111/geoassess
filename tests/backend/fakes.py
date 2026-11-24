"""Fake asset templates implementing ``contracts.domain.AssetTemplate``.

Used by the backend tests (fast, deterministic, small) and as an interim provider until
``sensorsense.scenario.registry`` exists. Physics is deliberately simple: each response
instrument is a delayed exponential kernel of each driver it responds to, plus noise and slow
creep, and one instrument per asset gets a calibration-offset step (ground truth).
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from sensorsense.contracts.catalog import ASSET_TYPE_INFO, SENSOR_KINDS
from sensorsense.contracts.domain import GeneratedAsset, GroundTruthEvent, SensorDefinition

DEFAULT_END = pd.Timestamp("2026-10-01 00:00")
DRIVER_CODES = {"rainfall": ("RG-01", "rain_gauge"), "water_level": ("WL-01", "water_level"),
                "temperature": ("AT-01", "air_temperature"),
                "excavation": ("EX-01", "excavation_progress"),
                "traffic": ("TL-01", "traffic_load")}
# (code, kind, east, north, up, zone)
RESPONSES: dict[str, list[tuple]] = {
    "dam": [("PZ-01", "piezometer", 0, -20, -10, "core"),
            ("PZ-02", "piezometer", 10, -25, -12, "core"),
            ("SW-01", "seepage_weir", 0, -80, -30, "toe"),
            ("IN-01", "inclinometer", 30, -40, -5, "slope")],
    "mine": [("PR-01", "prism", 0, 50, 20, "north_wall"),
             ("PR-02", "prism", 20, 55, 22, "north_wall"),
             ("PZ-01", "piezometer", 10, 40, -10, "north_wall")],
    "lake": [("SP-01", "standpipe", 0, 10, -5, "shore"),
             ("IN-01", "inclinometer", 20, 15, 0, "shore")],
    "metro_station": [("ST-01", "settlement_point", 0, 0, 0, "box"),
                      ("SP-01", "standpipe", 10, 0, -8, "box"),
                      ("CV-01", "convergence", 30, 0, -15, "tunnel")],
    "airport": [("ST-01", "settlement_point", 0, 0, 0, "runway"),
                ("ST-02", "settlement_point", 60, 0, 0, "runway"),
                ("SG-01", "strain_gauge", 100, 10, 0, "apron")],
}
GAIN = {"rainfall": 0.8, "water_level": 2.0, "temperature": 0.05, "excavation": 0.02,
        "traffic": 0.002}
DELAY_H = {"rainfall": 12, "water_level": 48, "temperature": 24, "excavation": 24,
           "traffic": 2}
TAU_H = {"rainfall": 8.0, "water_level": 24.0, "temperature": 24.0, "excavation": 24.0,
         "traffic": 2.0}


def lag_kernel(delay_h: int, tau_h: float) -> np.ndarray:
    k = np.arange(delay_h + int(6 * tau_h) + 1, dtype=float)
    kernel = np.where(k >= delay_h, np.exp(-(k - delay_h) / tau_h), 0.0)
    return kernel / kernel.sum()


def lagged(x: np.ndarray, delay_h: int, tau_h: float) -> np.ndarray:
    kernel = lag_kernel(delay_h, tau_h)
    padded = np.concatenate([np.full(len(kernel), x[0]), x])
    return np.convolve(padded, kernel, mode="full")[len(kernel): len(kernel) + len(x)]


def simulate_drivers(index: pd.DatetimeIndex, drivers: list[str],
                     rng: np.random.Generator) -> pd.DataFrame:
    n = len(index)
    hours = np.arange(n)
    doy = 2 * np.pi * index.day_of_year.to_numpy() / 365.25
    out: dict[str, np.ndarray] = {}
    rain = np.zeros(n)
    starts = np.flatnonzero(rng.random(n) < 1 / 90)
    for s in starts:
        dur = int(rng.integers(2, 12))
        rain[s: s + dur] += rng.exponential(2.0)
    rain *= 1 + 0.8 * np.sin(doy)
    rain = np.clip(rain, 0, None)
    if "rainfall" in drivers:
        out["rainfall"] = np.round(rain, 2)
    if "water_level" in drivers:
        level = 10 + 2 * np.sin(doy - 1.0) + 0.02 * np.cumsum(rain - rain.mean()) / 24
        out["water_level"] = level + rng.normal(0, 0.005, n)
    if "temperature" in drivers:
        out["temperature"] = (15 - 10 * np.cos(doy) + 4 * np.sin(2 * np.pi * hours / 24)
                              + rng.normal(0, 1.0, n))
    if "excavation" in drivers:
        working = (index.day_of_week < 5).astype(float)
        out["excavation"] = np.cumsum(working * 0.01 * (1 + 0.5 * np.sin(doy)))
    if "traffic" in drivers:
        daily = np.clip(np.sin(2 * np.pi * ((hours % 24) - 6) / 24), 0, None)
        out["traffic"] = 30 * daily * (1 - 0.3 * (index.day_of_week >= 5)) + rng.poisson(2, n)
    return pd.DataFrame(out, index=index)


def response(drivers: pd.DataFrame, sensor: SensorDefinition, rng: np.random.Generator,
             creep_per_day: float = 0.0) -> np.ndarray:
    n = len(drivers)
    y = np.full(n, 50.0)
    for d in sensor.drivers:
        if d not in drivers.columns:
            continue
        x = drivers[d].to_numpy(dtype=float)
        x = x - x.mean()
        y += GAIN[d] * lagged(x, DELAY_H[d], TAU_H[d]) * (24 if d == "rainfall" else 1)
    y += creep_per_day * np.arange(n) / 24
    return y + rng.normal(0, 0.05, n)


def _box(e: float, n: float, u: float, w: float, d: float, h: float) -> dict:
    pts = [(e + dx, n + dy, u + dz) for dz in (0, h) for dy in (0, d) for dx in (0, w)]
    idx = [0, 1, 3, 0, 3, 2, 4, 6, 7, 4, 7, 5, 0, 4, 5, 0, 5, 1,
           2, 3, 7, 2, 7, 6, 0, 2, 6, 0, 6, 4, 1, 5, 7, 1, 7, 3]
    return {"positions": [c for p in pts for c in p], "indices": idx}


def _guid(i: int) -> str:
    return ("0" + f"{i:021d}")[:22]


class FakeTemplate:
    def __init__(self, asset_type: str):
        info = ASSET_TYPE_INFO[asset_type]
        self.asset_type = asset_type
        self.label = info["label"]
        self.description = info["description"]
        self.default_origin = (10.0, 45.0, 300.0)
        self.drivers = list(info["drivers"])

    def _definitions(self) -> list[SensorDefinition]:
        defs = []
        for d in self.drivers:
            code, kind = DRIVER_CODES[d]
            defs.append(SensorDefinition(code, kind, SENSOR_KINDS[kind]["unit"], "driver",
                                         f"{d} driver", (0.0, -100.0, 0.0), "site", "terrain",
                                         ()))
        for code, kind, e, n, u, zone in RESPONSES[self.asset_type]:
            drv = tuple(x for x in SENSOR_KINDS[kind]["default_drivers"] if x in self.drivers)
            drv = drv or (self.drivers[0],)
            defs.append(SensorDefinition(code, kind, SENSOR_KINDS[kind]["unit"], "response",
                                         f"{SENSOR_KINDS[kind]['label']} {code}",
                                         (float(e), float(n), float(u)), zone, "structure",
                                         drv, alert_level=None))
        return defs

    def generate(self, name: str, origin: tuple[float, float, float] | None, seed: int,
                 days: int = 730, end: pd.Timestamp | None = None) -> GeneratedAsset:
        rng = np.random.default_rng(seed)
        index = pd.date_range(end=end or DEFAULT_END, periods=days * 24, freq="h")
        drivers = simulate_drivers(index, self.drivers, rng)
        defs = self._definitions()
        readings: dict[str, pd.DataFrame] = {}
        truth: dict[tuple[str, str], float] = {}
        for sd in defs:
            if sd.role == "driver":
                name_ = next(d for d, (c, _) in DRIVER_CODES.items() if c == sd.code)
                values = drivers[name_].to_numpy()
            else:
                values = response(drivers, sd, rng)
                for d in sd.drivers:
                    truth[(sd.code, d)] = float(DELAY_H[d])
            readings[sd.code] = pd.DataFrame({"timestamp": index, "value": np.round(values, 3)})
        # Ground truth: calibration offset on the first response instrument, 30 days before end.
        target = next(sd for sd in defs if sd.role == "response")
        step_at = index[-1] - pd.Timedelta(days=30)
        frame = readings[target.code]
        frame.loc[frame["timestamp"] >= step_at, "value"] += 8.0
        events = [GroundTruthEvent("EV-OFFSET", "instrument", step_at,
                                   f"{target.code} re-zeroed wrongly (+8 step).",
                                   {target.code: "calibration_offset"})]
        origin = origin or self.default_origin
        bim = {"project": {"name": name, "global_id": _guid(1), "schema_name": "IFC4"},
               "site": {"origin": {"longitude": origin[0], "latitude": origin[1],
                                   "height": origin[2]},
                        "datum_level": 100.0, "frame": "local-enu-m"},
               "elements": [{"id": "structure", "global_id": _guid(2),
                             "ifc_class": "IfcBuildingElementProxy", "name": "Structure",
                             "color": "#888888", "opacity": 1.0, "pickable": True,
                             "properties": {"type": self.asset_type},
                             "mesh": _box(-50, -100, -40, 100, 200, 60)},
                            {"id": "terrain", "global_id": _guid(3), "ifc_class": "IfcSite",
                             "name": "Terrain", "color": "#556b2f", "opacity": 0.6,
                             "pickable": False, "properties": {},
                             "mesh": _box(-200, -200, -45, 400, 400, 5)}]}
        if "water_level" in self.drivers:
            bim["elements"].append({"id": "water", "global_id": _guid(4),
                                    "ifc_class": "IfcGeographicElement", "name": "Water",
                                    "color": "#3366cc", "opacity": 0.5, "pickable": False,
                                    "properties": {}, "mesh": None,
                                    "water_surface": {"polygon": [(-100, 0), (100, 0),
                                                                  (100, 150), (-100, 150)],
                                                      "level_sensor": "WL-01",
                                                      "datum_level": 100.0}})
        return GeneratedAsset(asset_type=self.asset_type, name=name,
                              description=self.description, origin=tuple(origin),
                              datum_level=100.0,
                              driver_sensors={d: DRIVER_CODES[d][0] for d in self.drivers},
                              sensors=defs, readings=readings, bim_model=bim, events=events,
                              true_lag_hours=truth)

    def simulate_sensor(self, drivers: pd.DataFrame, sensor: SensorDefinition,
                        seed: int) -> pd.DataFrame:
        rng = np.random.default_rng(seed)
        values = response(drivers, replace(sensor), rng)
        return pd.DataFrame({"timestamp": drivers.index, "value": np.round(values, 3)})


_TEMPLATES = {t: FakeTemplate(t) for t in ASSET_TYPE_INFO}


def get_template(asset_type: str) -> FakeTemplate:
    if asset_type not in _TEMPLATES:
        raise KeyError(f"Unknown asset type '{asset_type}'")
    return _TEMPLATES[asset_type]


def list_templates() -> list[FakeTemplate]:
    return list(_TEMPLATES.values())
