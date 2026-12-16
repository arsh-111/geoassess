"""Validation of every asset template (geo-asset-modeling skill, section 5)."""

from __future__ import annotations

import re

import numpy as np
import pandas as pd
import pytest

from sensorsense.bim import model_extent, triangle_count
from sensorsense.contracts.catalog import (
    ASSET_TYPE_INFO,
    ASSET_TYPES,
    RCA_HYPOTHESES,
    SENSOR_KINDS,
)
from sensorsense.contracts.domain import AssetTemplate, GeneratedAsset, SensorDefinition
from sensorsense.contracts.schemas import SENSOR_CODE_PATTERN, BimModel
from sensorsense.scenario.registry import get_template, list_templates

from .scenario_helpers import SEED, driver_frame, generated

HOURS = 730 * 24
# v0.6: the dam carries three reduction-layer instruments (BP-01, IP-01, VW-01) on top of 18
MAX_INSTRUMENTS = {"dam": 21, "tailings": 21}       # tailings reuses the dam instruments
OPTIONAL_DRIVERS = {"barometric_pressure"}   # a barometer is extra to the asset type's drivers


def is_profile(sensor) -> bool:
    return SENSOR_KINDS[sensor.kind].get("data_type") == "profile"


# --------------------------------------------------------------------------- registry
def test_registry_lists_all_asset_types_in_catalog_order():
    templates = list_templates()
    assert [t.asset_type for t in templates] == list(ASSET_TYPES)
    for t in templates:
        assert isinstance(t, AssetTemplate)
        assert t.label and t.description
        lon, lat, _ = t.default_origin
        assert -180 <= lon <= 180 and -90 <= lat <= 90


def test_unknown_asset_type_raises_key_error():
    with pytest.raises(KeyError):
        get_template("volcano")


# --------------------------------------------------------------------------- generate
def test_generation_is_fast_and_typed(asset_type):
    asset, seconds = generated(asset_type)
    assert isinstance(asset, GeneratedAsset)
    assert asset.asset_type == asset_type
    assert asset.name  # default name when "" is passed
    assert seconds < 3.0, f"{asset_type} took {seconds:.2f} s"


def test_deterministic_for_a_seed(asset_type):
    asset, _ = generated(asset_type)
    again = get_template(asset_type).generate(name="", origin=None, seed=SEED)
    other = get_template(asset_type).generate(name="", origin=None, seed=SEED + 1)
    assert again.readings.keys() == asset.readings.keys()
    for code, frame in asset.readings.items():
        pd.testing.assert_frame_equal(frame, again.readings[code])
    assert again.bim_model == asset.bim_model
    assert any(not frame.equals(other.readings[code]) for code, frame in asset.readings.items())


def test_instruments(asset_type):
    asset, _ = generated(asset_type)
    codes = [s.code for s in asset.sensors]
    assert 10 <= len(codes) <= MAX_INSTRUMENTS.get(asset_type, 18)
    assert len(set(codes)) == len(codes)
    allowed_drivers = set(ASSET_TYPE_INFO[asset_type]["drivers"])
    assert set(asset.driver_sensors) - OPTIONAL_DRIVERS == allowed_drivers
    allowed_drivers |= OPTIONAL_DRIVERS
    for s in asset.sensors:
        assert re.match(SENSOR_CODE_PATTERN, s.code)
        assert s.kind in SENSOR_KINDS
        assert s.unit == SENSOR_KINDS[s.kind]["unit"]
        assert s.role == SENSOR_KINDS[s.kind]["role"]
        assert set(s.drivers) <= allowed_drivers
        assert s.zone
        if s.role == "response":
            assert s.drivers, f"{s.code} responds to nothing"
    assert set(asset.driver_sensors.values()) <= set(codes)


def test_readings_hourly_two_years_no_nan_except_planned_gaps(asset_type):
    asset, _ = generated(asset_type)
    assert asset.readings.keys() == {s.code for s in asset.sensors}
    gap_text = " ".join(e.description for e in asset.events if e.category == "telemetry")
    profile = {s.code for s in asset.sensors if is_profile(s)}
    full = None
    for code, frame in asset.readings.items():
        assert list(frame.columns) == ["timestamp", "value"]
        assert not frame["value"].isna().any()
        assert np.isfinite(frame["value"].to_numpy()).all()
        ts = pd.DatetimeIndex(frame["timestamp"])
        assert ts.is_monotonic_increasing and ts.is_unique
        assert ((ts - ts[0]) % pd.Timedelta(hours=1) == pd.Timedelta(0)).all()
        if code in profile:   # survey dates only (irregular, about monthly)
            assert len(frame) == len(asset.profile_surveys[code])
            continue
        if len(frame) == HOURS:
            full = ts if full is None else full
        else:  # a planned telemetry gap: a few days at most, documented in an event
            assert HOURS - 24 * 5 <= len(frame) < HOURS, code
            assert code in gap_text, f"{code} has an undocumented gap"
    assert full is not None
    assert full[-1] - full[0] == pd.Timedelta(hours=HOURS - 1)


def test_sensor_positions_inside_model_and_hosted(asset_type):
    asset, _ = generated(asset_type)
    ext = model_extent(asset.bim_model)
    ids = {el["id"] for el in asset.bim_model["elements"]}
    for s in asset.sensors:
        for axis, value in zip(("east", "north", "up"), s.position, strict=True):
            lo, hi = ext[axis]
            assert lo <= value <= hi, f"{s.code} {axis}={value} outside {lo}..{hi}"
        assert s.host_element in ids, f"{s.code} host {s.host_element} not in BIM"


def test_bim_validates(asset_type):
    asset, _ = generated(asset_type)
    model = BimModel.model_validate(asset.bim_model)
    assert model.site.datum_level == asset.datum_level
    assert triangle_count(asset.bim_model) < 5000
    gids = [el.global_id for el in model.elements]
    assert len(set(gids)) == len(gids)
    terrain = [el for el in model.elements if el.id == "terrain"]
    assert terrain and not terrain[0].pickable
    codes = {s.code for s in asset.sensors}
    for el in model.elements:
        assert (el.mesh is None) != (el.water_surface is None)
        if el.mesh is not None:
            assert len(el.mesh.positions) % 3 == 0 and len(el.mesh.indices) % 3 == 0
            assert max(el.mesh.indices) < len(el.mesh.positions) // 3
        if el.water_surface is not None:
            assert el.water_surface.level_sensor in codes
            assert el.water_surface.datum_level == asset.datum_level


def test_ground_truth_events(asset_type):
    asset, _ = generated(asset_type)
    codes = {s.code for s in asset.sensors}
    by_cat: dict[str, list] = {}
    for e in asset.events:
        by_cat.setdefault(e.category, []).append(e)
        for code, cause in e.expected_cause.items():
            assert code in codes
            applies = RCA_HYPOTHESES[cause]["applies_to"]
            assert "*" in applies or asset_type in applies, f"{cause} on {asset_type}"
    assert any(e.expected_cause for e in by_cat.get("structural", []))
    faults = [e for c in ("instrument", "telemetry") for e in by_cat.get(c, [])
              if e.expected_cause]
    assert len(faults) >= 2
    assert any(not e.expected_cause for e in by_cat.get("environmental", []))
    start, end = asset.readings[asset.driver_sensors[next(iter(asset.driver_sensors))]][
        "timestamp"].agg(["min", "max"])
    assert all(start <= e.start <= end for e in asset.events)


def test_true_lags_recorded(asset_type):
    asset, _ = generated(asset_type)
    for s in asset.sensors:
        for driver in s.drivers:
            lag = asset.true_lag_hours[(s.code, driver)]
            assert lag >= 0
    assert all(code in {s.code for s in asset.sensors} for code, _ in asset.true_lag_hours)


# --------------------------------------------------------------------------- simulate_sensor
def test_simulate_sensor_any_kind_same_timestamps(asset_type):
    asset, _ = generated(asset_type)
    drivers = driver_frame(asset)
    template = get_template(asset_type)
    ext = model_extent(asset.bim_model)
    centre = tuple(float(np.mean(ext[a])) for a in ("east", "north")) + (0.0,)
    for kind, info in SENSOR_KINDS.items():
        sensor = SensorDefinition(code="NEW-01" if len(info["prefix"]) == 3 else "NW-01",
                                  kind=kind, unit=info["unit"], role=info["role"],
                                  description="", position=centre, zone="new",
                                  host_element=None, drivers=tuple(info["default_drivers"]))
        out = template.simulate_sensor(drivers, sensor, seed=3)
        assert list(out.columns) == ["timestamp", "value"]
        assert pd.DatetimeIndex(out["timestamp"]).equals(pd.DatetimeIndex(drivers.index)), kind
        assert np.isfinite(out["value"].to_numpy()).all(), kind
        again = template.simulate_sensor(drivers, sensor, seed=3)
        pd.testing.assert_frame_equal(out, again)


def test_simulate_sensor_tolerates_gaps_and_timestamp_column():
    asset, _ = generated("lake")
    drivers = driver_frame(asset)  # SP-01 gap is not a driver; punch holes in a driver too
    drivers.iloc[100:160, 0] = np.nan
    flat = drivers.reset_index(names="timestamp")
    sensor = SensorDefinition("PZ-09", "piezometer", "kPa", "response", "", (0.0, 10.0, -2.0),
                              "embankment", "embankment", ("rainfall", "water_level"))
    out = get_template("lake").simulate_sensor(flat, sensor, seed=1)
    assert len(out) == len(drivers) and np.isfinite(out["value"]).all()


@pytest.mark.parametrize("asset_type,driver,near,far", [
    ("dam", "water_level", (0.0, -40.0, 20.0), (0.0, 300.0, -5.0)),
    ("lake", "water_level", (0.0, -10.0, 0.0), (0.0, 250.0, 0.0)),
    ("mine", "excavation", (0.0, 160.0, -60.0), (0.0, 520.0, 0.0)),
    ("metro_station", "excavation", (0.0, 14.0, 0.0), (0.0, 150.0, 0.0)),
    ("airport", "traffic", (0.0, 0.0, 0.0), (0.0, -450.0, 0.0)),
])
def test_response_weakens_with_distance(asset_type, driver, near, far):
    asset, _ = generated(asset_type)
    drivers = driver_frame(asset)
    template = get_template(asset_type)
    kind = {"water_level": "piezometer", "excavation": "inclinometer",
            "traffic": "strain_gauge"}[driver]

    def spread(pos):
        s = SensorDefinition("IN-50", kind, "mm", "response", "", pos, "z", None, (driver,))
        values = template.simulate_sensor(drivers, s, seed=5)["value"].to_numpy()
        values = values - np.linspace(values[0], values[-1], len(values))  # drop creep trend
        return float(np.std(values))

    assert spread(near) > 1.5 * spread(far)


# --------------------------------------------------------------------------- legacy dam
def test_dam_template_matches_reference_scenario():
    from sensorsense.scenario.simulate import build_scenario

    sc = build_scenario(seed=SEED)
    asset, _ = generated("dam")
    for code in ("RL-01", "PZ-03", "GN-01"):
        pd.testing.assert_frame_equal(asset.readings[code], sc.frame(code))
    assert {e.event_id for e in asset.events} == {e.event_id for e in sc.events} | {"EV-SWAP"}


def test_legacy_entry_points_removed():
    import sensorsense.bim as bim
    import sensorsense.scenario as scenario

    assert not hasattr(bim, "build_bim_model")
    assert not hasattr(scenario, "get_scenario")
