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
from sensorsense.contracts.domain import (
    GeneratedAsset,
    GroundTruthEvent,
    LibraryEntry,
    SensorDefinition,
)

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
    "tailings": [("PZ-01", "piezometer", 0, -20, -10, "embankment"),
                 ("SW-01", "seepage_weir", 0, -80, -30, "toe")],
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
                                   {target.code: "calibration_offset"},
                                   sensor_onsets={target.code: step_at})]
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


# --------------------------------------------------------------------------- v0.6 reduction
# A fake dam with reduction-layer instruments: BP-01 barometer, VW-01 vibrating-wire gauge
# (raw digits, two linear certificates with a probe swap), IP-01 traversing inclinometer
# (monthly surveys, shear zone at SHEAR_DEPTH) and manual dip readings on PZ-02.
VW_G, VW_R0, VW_R0_NEW = -0.1, 9000.0, 9010.0
PROBE_K, SHEAR_DEPTH = 25_000.0, 5.0
IP_DEPTHS = [round(0.5 * i, 1) for i in range(1, 21)]          # 0.5 .. 10.0 m


def profile_survey(ts, k: int, probe: str = "P-1") -> dict:
    """Survey ``k`` months after the baseline: the interval at SHEAR_DEPTH moves 0.5 mm per
    survey along A; checksums are a constant 20 units."""
    n = len(IP_DEPTHS)
    dev_mm = np.zeros(n)
    dev_mm[IP_DEPTHS.index(SHEAR_DEPTH)] = 0.5 * k
    diff = 2 * PROBE_K * (dev_mm / 1000.0) / 0.5           # R0 - R180 for that deviation
    base = np.linspace(100.0, 300.0, n)
    a0 = base + diff / 2 + 10.0
    a180 = -base - diff / 2 + 10.0
    b0 = np.full(n, 50.0) + 10.0
    b180 = np.full(n, -50.0) + 10.0
    return {"timestamp": pd.Timestamp(ts), "probe_serial": probe, "reader_id": "JS",
            "depths": list(IP_DEPTHS), "a0": a0.round(3).tolist(),
            "a180": a180.round(3).tolist(), "b0": b0.tolist(), "b180": b180.tolist(),
            "notes": None}


class ReductionTemplate(FakeTemplate):
    def _definitions(self) -> list[SensorDefinition]:
        defs = super()._definitions()
        extra = [("VW-01", "vw_piezometer", "response", ("water_level",)),
                 ("IP-01", "inclinometer_profile", "response", ("rainfall", "water_level"))]
        for code, kind, role, drv in extra:
            defs.append(SensorDefinition(code, kind, SENSOR_KINDS[kind]["unit"], role,
                                         f"{SENSOR_KINDS[kind]['label']} {code}",
                                         (5.0, -30.0, -8.0), "core", "structure", drv))
        return defs

    def generate(self, name, origin, seed, days=730, end=None) -> GeneratedAsset:
        gen = super().generate(name, origin, seed, days, end)
        index = pd.DatetimeIndex(gen.readings["WL-01"]["timestamp"])
        n = len(index)
        baro = 100.0 + 1.5 * np.sin(np.arange(n) * 2 * np.pi / (24 * 7))
        gen.sensors.append(SensorDefinition("BP-01", "barometer", "kPa", "driver",
                                            "Barometer BP-01", (0.0, -100.0, 0.0), "site",
                                            "terrain", ()))
        gen.readings["BP-01"] = pd.DataFrame({"timestamp": index, "value": baro.round(3)})
        pressure = 50.0 + 0.5 * (gen.readings["WL-01"]["value"].to_numpy() - 100.0)
        swap = index[n // 2]
        r0 = np.where(index < swap, VW_R0, VW_R0_NEW)
        digits = r0 + pressure / VW_G
        gen.raw_units = {"VW-01": pd.DataFrame({"timestamp": index, "digits": digits.round(2),
                                                "temperature_c": 15.0})}
        gen.calibrations = {"VW-01": [
            {"serial": "VW-A", "method": "linear", "coefficients": [VW_G],
             "zero_reading": VW_R0, "valid_from": index[0], "valid_to": swap,
             "source": "cert A"},
            {"serial": "VW-B", "method": "linear", "coefficients": [VW_G],
             "zero_reading": VW_R0_NEW, "valid_from": swap, "valid_to": None,
             "source": "cert B (probe swap)"}]}
        months = pd.date_range(index[0] + pd.Timedelta(hours=10), index[-1], freq="30D")
        gen.profile_surveys = {"IP-01": [profile_survey(t, k, "P-1" if k < 6 else "P-2")
                                         for k, t in enumerate(months)]}
        times = [index[100] + pd.Timedelta(minutes=17), index[900] + pd.Timedelta(minutes=41),
                 index[2000] + pd.Timedelta(minutes=5)]
        gen.manual_readings = {"PZ-02": pd.DataFrame({
            "timestamp": times, "value": [61.0, 62.5, 60.2], "reader_id": ["JS", "TO", "TO"],
            "probe_serial": ["DIP-1", "DIP-1", "DIP-2"],
            "notes": [None, "wet", "new dip meter"]})}
        return gen


_REDUCTION = {t: ReductionTemplate(t) for t in ASSET_TYPE_INFO}


def get_reduction_template(asset_type: str) -> FakeTemplate:
    return _REDUCTION[asset_type]


# --------------------------------------------------------------------------- v0.6 TARP
# The first response instrument (PZ-01) gets a +8 step 30 days before the end (EV-OFFSET): its
# Amber threshold sits 3 units above the pre-step maximum, so exactly one Green -> Amber crossing
# happens at the step and Amber is still active at the end. PZ-02 has a plan that never fires.
TARP_ROLES = ("engineer on duty", "geotechnical lead", "dam safety manager")


def tarp_levels(amber: float, red: float, persistence_h: float = 3.0) -> list[dict]:
    return [{"name": "Green", "rank": 0},
            {"name": "Amber", "rank": 1,
             "triggers": [{"kind": "value", "operator": ">=", "threshold": amber,
                           "persistence_hours": persistence_h}],
             "required_actions": ["Inspect the instrument", "Check the reservoir log"],
             "responsible_role": TARP_ROLES[0], "response_time_h": 24,
             "escalation_chain": list(TARP_ROLES[1:])},
            {"name": "Red", "rank": 2,
             "triggers": [{"kind": "value", "operator": ">=", "threshold": red,
                           "persistence_hours": persistence_h}],
             "required_actions": ["Notify the dam owner", "Lower the reservoir"],
             "responsible_role": TARP_ROLES[1], "response_time_h": 4,
             "escalation_chain": [TARP_ROLES[2]]}]


class TarpTemplate(FakeTemplate):
    def generate(self, name, origin, seed, days=730, end=None) -> GeneratedAsset:
        gen = super().generate(name, origin, seed, days, end)
        step_at = gen.events[0].start
        # PZ-01: a quiet signal (50 +- 0.3) with the +8 step and one single-hour spike to 60
        # half-way (shorter than the 3 h persistence, so it must not trigger)
        pz = gen.readings["PZ-01"]
        rng = np.random.default_rng(seed + 1000)
        n = len(pz)
        quiet = 50.0 + 0.2 * np.sin(np.arange(n) * 2 * np.pi / 24) + rng.normal(0, 0.05, n)
        quiet[pz["timestamp"].to_numpy() >= np.datetime64(step_at)] += 8.0
        quiet[n // 2] = 60.0
        pz["value"] = np.round(quiet, 3)
        frames = {c: gen.readings[c] for c in ("PZ-01", "PZ-02") if c in gen.readings}
        pre = frames["PZ-01"].loc[frames["PZ-01"]["timestamp"] < step_at, "value"]
        amber = 54.0
        gen.tarp_plans = {"PZ-01": {"levels": tarp_levels(amber, 70.0),
                                    "source": "fake design report"}}
        if "PZ-02" in frames:
            top = float(frames["PZ-02"]["value"].max())
            gen.tarp_plans["PZ-02"] = {"levels": tarp_levels(top + 50.0, top + 100.0),
                                       "source": "fake design report"}
        idx = frames["PZ-01"]["timestamp"]
        mid = float(pre.median())
        gen.design_envelopes = {"PZ-01": {
            "basis": "time", "source": "fake FEM run",
            "points": [{"x": idx.iloc[0], "expected": mid, "lower": mid - 30.0,
                        "upper": mid + 30.0},
                       {"x": idx.iloc[-1], "expected": mid, "lower": mid - 30.0,
                        "upper": mid + 30.0}]}}
        gen.tarp_truth = {"PZ-01": [{"at": step_at, "from_level": "Green", "to_level": "Amber",
                                     "event_id": "EV-OFFSET"}], "PZ-02": []}
        return gen


_TARP = {t: TarpTemplate(t) for t in ASSET_TYPE_INFO}


def get_tarp_template(asset_type: str) -> FakeTemplate:
    return _TARP[asset_type]


# --------------------------------------------------------------------------- model library
LIBRARY = [
    LibraryEntry(library_id="fake-crane", name="Tower crane", description="Test crane",
                 format="glb", licence="CC0-1.0", attribution="Test author",
                 source_url="https://example.org/crane",
                 suggested_asset_types=("metro_station", "mine"), file_name="crane.glb",
                 size_bytes=12),
    LibraryEntry(library_id="fake-city", name="City tiles", description="Test tileset",
                 format="3dtiles", licence="ODbL-1.0", attribution="OSM contributors",
                 source_url="https://example.org/city", suggested_asset_types=("airport",),
                 file_name="city"),
    LibraryEntry(library_id="fake-missing", name="Not downloaded", description="Absent",
                 format="glb", licence="CC-BY-4.0", attribution="Someone",
                 source_url="https://example.org/missing",
                 suggested_asset_types=("dam",), file_name="missing.glb"),
]


class FakeLibrary:
    """Stands in for sensorsense.model_library.registry."""

    @staticmethod
    def list_entries() -> list[LibraryEntry]:
        return list(LIBRARY)

    @staticmethod
    def get_entry(library_id: str) -> LibraryEntry:
        for e in LIBRARY:
            if e.library_id == library_id:
                return e
        raise KeyError(library_id)


def write_library_files(root) -> None:
    """Create the files of the 'downloaded' fake entries under root."""
    from pathlib import Path

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / "crane.glb").write_bytes(b"glTF" + bytes(8))
    (root / "city").mkdir(exist_ok=True)
    (root / "city" / "tileset.json").write_text('{"asset": {"version": "1.1"}}',
                                                 encoding="utf-8")


# --------------------------------------------------------------------------- analytics doubles
# Fast, deterministic stand-ins for ml-engineer's round-2 entry points (synthesis.synthesize,
# behaviour.assess, alerts.alert_history). Production code has no fallback: tests inject these
# by monkeypatching ``sensorsense.services.analytics.ml.entry`` with ``fake_ml_entry``.
FAKE_NOTE = "fake: analytics.{} test double"


def _episode_id(code: str | None, source: str, start) -> str:
    import hashlib

    key = f"{code or '-'}|{source}|{pd.Timestamp(start).isoformat()}"
    return "al-" + hashlib.sha1(key.encode()).hexdigest()[:12]


def _try(fn, *args):
    from sensorsense.services.common.errors import Invalid

    try:
        return fn(*args)
    except (Invalid, ValueError):
        return None


def fake_synthesize(ad, code: str) -> dict:
    """Composed from the existing lag / hysteresis / forecast endpoints' service functions."""
    from sensorsense.contracts import schemas as s
    from sensorsense.services.analytics import service as svc

    aid, c = ad.asset_id, code
    lags = {d: r for d in ad.drivers_of(c) if d in ad.drivers
            for r in [_try(svc.lag_of, aid, c, d)] if r is not None}
    load_driver = next((d for d in ("water_level", "excavation", "traffic", "temperature")
                        if d in ad.drivers_of(c) and d in ad.drivers), None)
    hyst = None if load_driver is None else _try(svc.hysteresis_of, aid, c, load_driver)
    fc = _try(svc.forecast_of, aid, c, 72)
    accepted = {d: r for d, r in lags.items() if r.accepted and r.lag_hours is not None}
    phase = hyst.consensus.phase_lag_hours if hyst is not None and hyst.consensus else None
    checks = []
    if load_driver in accepted and phase is not None:
        lag_h = accepted[load_driver].lag_hours
        ok = abs(phase - lag_h) <= max(24.0, 0.25 * abs(lag_h))
        checks.append(s.ConsistencyCheck(check="lag_vs_hysteresis_phase",
                                         title="Lag agrees with hysteresis phase lag",
                                         passed=ok, detail=f"lag {lag_h:.0f} h vs {phase:.0f} h"))
    else:
        checks.append(s.ConsistencyCheck(check="lag_vs_hysteresis_phase",
                                         title="Lag agrees with hysteresis phase lag",
                                         passed=None, detail="not enough evidence"))
    if fc is not None and fc.evaluation is not None:
        cov = fc.evaluation.coverage
        checks.append(s.ConsistencyCheck(check="forecast_calibration",
                                         title="Forecast intervals are calibrated",
                                         passed=abs(cov - fc.coverage_target) <= 0.05,
                                         detail=f"coverage {cov:.2f}"))
    else:
        checks.append(s.ConsistencyCheck(check="forecast_calibration",
                                         title="Forecast intervals are calibrated",
                                         passed=None, detail="no held-out evaluation"))
    failed = sum(ch.passed is False for ch in checks)
    passed = sum(ch.passed is True for ch in checks)
    confidence = "low" if failed > 1 or passed == 0 else ("medium" if failed else "high")
    return {"code": c, "lag": {d: r.model_dump() for d, r in lags.items()},
            "hysteresis": None if hyst is None else hyst.model_dump(),
            "forecast": None if fc is None else fc.model_dump(),
            "checks": [ch.model_dump() for ch in checks], "confidence": confidence,
            "summary": f"{len(accepted)}/{len(lags)} driver lags accepted "
                       f"({FAKE_NOTE.format('synthesis')}).",
            "placeholder": True}


FAKE_ASSESS_CALLS: list[dict] = []     # verdicts passed to each fake_assess computation


def fake_assess(ad, window_days: int = 14, verdicts: dict[str, str] | None = None) -> dict:
    """Empty but contract-valid BehaviourAssessment incl. summary, findings, departure and a
    track record built from the analyst ``verdicts`` (alert_id -> verdict) when given."""
    from datetime import UTC, datetime

    FAKE_ASSESS_CALLS.append(dict(verdicts or {}))
    start, end = ad.data_range()
    now = pd.Timestamp(datetime.now(UTC))
    t0 = pd.Timestamp(start) if start is not None else now
    t1 = pd.Timestamp(end) if end is not None else now
    note = FAKE_NOTE.format("behaviour")
    codes = ad.list_codes(include_drivers=False)
    zones = [ad.spec(c).zone for c in codes]
    v = dict(verdicts or {})
    confirmed = sum(1 for x in v.values() if x == "confirmed")
    false_alarms = sum(1 for x in v.values() if x == "false_alarm")
    track = {"basis": "analyst_verdicts" if v else "none",
             "period_start": t0 if v else None, "period_end": t1 if v else None,
             "warnings": len(v), "confirmed": confirmed, "false_alarms": false_alarms,
             "missed": 0, "median_lead_days_vs_health_alert": None,
             "median_lead_days_vs_onset": None, "notes": [note]}
    return {"asset_id": ad.asset_id, "method": note, "window_days": window_days,
            "windows": [],
            "mspc": {"variables": codes, "n_components": 0,
                     "explained_variance": [], "timestamps": [], "t2": [], "spe": [],
                     "t2_limit": 0.0, "spe_limit": 0.0, "contributions": {}},
            "embeddings": {"pca": [], "umap": []}, "clusters": [], "tracks": [],
            "transitions": [], "warnings": [], "corrections": [],
            "model_health": {"status": "healthy", "reference_start": t0,
                             "reference_end": min(t1, t0 + pd.Timedelta(days=365)),
                             "explained_variance_ratio": 0.0,
                             "reference_false_alarm_rate": 0.0, "last_updated": now,
                             "notes": [note]},
            "summary": {"status": "normal", "since": None,
                        "headline": "No behaviour change (fake assessment)",
                        "sensors_departed": 0, "sensors_total": len(codes)},
            "findings": [],
            "departure": {"sensors": codes, "zones": zones, "scores": [[] for _ in codes],
                          "threshold": 3.0},
            "track_record": track,
            "placeholder": True}


def fake_alert_history(ad, since=None, until=None) -> list[dict]:
    """Episodes from the daily residual z of the timeline (7-day trailing mean):
    |z| >= 2 WATCH, >= 3 ALERT, consecutive days merged with a 2-day gap tolerance."""
    from sensorsense.services.analytics import service as svc

    tl = svc.timeline(ad.asset_id)
    stamps = pd.DatetimeIndex(tl.timestamps)
    out = []
    for code, zs in tl.residual_z.items():
        z = pd.Series([np.nan if v is None else v for v in zs], index=stamps, dtype=float)
        zm = z.rolling(7, min_periods=3).mean().abs().to_numpy()
        level = np.where(zm >= 3, 2, np.where(zm >= 2, 1, 0))
        idx = np.flatnonzero(level > 0)
        if not len(idx):
            continue
        groups, cur = [], [int(idx[0])]
        for i in idx[1:]:
            if i - cur[-1] <= 3:
                cur.append(int(i))
            else:
                groups.append(cur)
                cur = [int(i)]
        groups.append(cur)
        for g in groups:
            a, b = g[0], g[-1] + 1
            peak = float(np.nanmax(zm[a:b]))
            lvl = "ALERT" if level[a:b].max() == 2 else "WATCH"
            active = g[-1] >= len(stamps) - 3
            out.append({"id": _episode_id(code, "health", stamps[a]), "sensor_code": code,
                        "source": "health", "level": lvl, "start": stamps[a],
                        "end": None if active else stamps[g[-1]],
                        "title": f"{code} residual {lvl}",
                        "reasons": [f"7-day mean residual |z| peaked at {peak:.1f}",
                                    FAKE_NOTE.format("alerts")],
                        "peak_z": round(peak, 2)})
    return out


FAKE_ML = {("synthesis", "synthesize"): fake_synthesize,
           ("behaviour", "assess"): fake_assess,
           ("alerts", "alert_history"): fake_alert_history}


def fake_ml_entry(module: str, name: str):
    """Drop-in for ``services.analytics.ml.entry`` returning the doubles above."""
    return FAKE_ML.get((module, name))
