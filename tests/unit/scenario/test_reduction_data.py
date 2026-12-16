"""v0.6 reduction-layer data on the dam (data-reduction skill): barometer BP-01, traversing
inclinometer IP-01, vibrating-wire piezometer VW-01, manual readings, ground truth; and the
guarantee that the instruments that existed before v0.6 did not change."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from sensorsense.bim import model_extent
from sensorsense.contracts.catalog import ASSET_TYPES, SENSOR_KINDS
from sensorsense.contracts.domain import GroundTruthEvent
from sensorsense.contracts.schemas import CalibrationCreate, ManualReading, ProfileSurvey
from sensorsense.scenario import profiles, raw_units
from sensorsense.scenario.registry import get_template

from .scenario_helpers import SEED, generated

D = pd.Timedelta(days=1)
V06 = {"BP-01", "IP-01", "VW-01"}

# sha256[:16] of every reading series and of the events per asset (seed 7), taken from the code
# before v0.6 was added (identical to main for the scenario package).
SNAPSHOT = json.loads((Path(__file__).parent / "snapshot_v05_seed7.json").read_text())


def _hash(frame: pd.DataFrame) -> str:
    m = hashlib.sha256()
    m.update(frame["timestamp"].to_numpy().astype("datetime64[s]").astype(np.int64).tobytes())
    m.update(np.round(frame["value"].to_numpy(dtype=float), 3).tobytes())
    return m.hexdigest()[:16]


def _events_hash(events) -> str:
    key = sorted((e.event_id, str(e.start), sorted(e.expected_cause.items()),
                  sorted((k, str(v)) for k, v in e.sensor_onsets.items())) for e in events)
    return hashlib.sha256(repr(key).encode()).hexdigest()[:16]


def _without_v06(events):
    """The dam's events as they were before v0.6 (drop EV-SWAP and IP-01 from EV-DRAIN)."""
    return [GroundTruthEvent(e.event_id, e.category, e.start, e.description,
                             {c: v for c, v in e.expected_cause.items() if c not in V06},
                             {c: v for c, v in e.sensor_onsets.items() if c not in V06})
            for e in events if e.event_id != "EV-SWAP"]


@pytest.mark.parametrize("asset_type", ASSET_TYPES)
def test_existing_instruments_and_events_unchanged(asset_type):
    if asset_type not in SNAPSHOT:
        pytest.skip(f"{asset_type} was added after the snapshot (v0.8); nothing to compare")
    asset, _ = generated(asset_type)
    snap = SNAPSHOT[asset_type]
    old = {c for c in snap if not c.startswith("_")}
    assert old <= set(asset.readings)
    for code in old:
        assert _hash(asset.readings[code]) == snap[code], code
    events = _without_v06(asset.events) if asset_type == "dam" else asset.events
    assert _events_hash(events) == snap["_events"]
    if asset_type == "dam":
        assert set(asset.readings) == old | V06
    else:
        assert set(asset.readings) == old
        assert not (asset.profile_surveys or asset.raw_units or asset.calibrations
                    or asset.manual_readings or asset.reduction_truth)


def test_new_fields_deterministic_per_seed():
    asset, _ = generated("dam")
    again = get_template("dam").generate(name="", origin=None, seed=SEED)
    other = get_template("dam").generate(name="", origin=None, seed=SEED + 1)
    assert again.profile_surveys == asset.profile_surveys
    assert again.calibrations == asset.calibrations
    for name in ("raw_units", "manual_readings"):
        for code, frame in getattr(asset, name).items():
            pd.testing.assert_frame_equal(frame, getattr(again, name)[code])
    pd.testing.assert_frame_equal(asset.reduction_truth["VW-01"]["true_pressure"],
                                  again.reduction_truth["VW-01"]["true_pressure"])
    assert asset.reduction_truth["IP-01"]["true_profiles"] == \
        again.reduction_truth["IP-01"]["true_profiles"]
    assert not asset.raw_units["VW-01"].equals(other.raw_units["VW-01"])
    assert asset.profile_surveys["IP-01"][3]["a0"] != other.profile_surveys["IP-01"][3]["a0"]


# --------------------------------------------------------------------------- BP-01
def test_barometer_driver_is_realistic():
    asset, _ = generated("dam")
    assert asset.driver_sensors["barometric_pressure"] == "BP-01"
    s = next(s for s in asset.sensors if s.code == "BP-01")
    assert (s.kind, s.role, s.unit) == ("barometer", "driver", "kPa")
    bp = asset.readings["BP-01"].set_index("timestamp")["value"]
    assert len(bp) == 730 * 24
    assert 100.0 < bp.mean() < 102.0
    assert 0.6 < bp.std() < 1.8                            # synoptic +-1-2 kPa
    daily = bp.resample("D").mean()
    assert 0.8 < daily.diff(3).abs().quantile(0.9) < 4.0   # highs and lows over days
    detrended = bp - bp.rolling(25, center=True, min_periods=1).mean()
    tide = detrended.groupby(detrended.index.hour).mean()
    assert 0.05 < (tide.max() - tide.min()) / 2 < 0.4      # small atmospheric tide


# --------------------------------------------------------------------------- IP-01
def test_profile_surveys_shapes_and_schema():
    asset, _ = generated("dam")
    surveys = asset.profile_surveys["IP-01"]
    assert 20 <= len(surveys) <= 28
    times = pd.DatetimeIndex([s["timestamp"] for s in surveys])
    assert times.is_monotonic_increasing
    gaps = np.diff(times) / D
    assert (gaps >= 20).all() and (gaps <= 40).all() and len(set(np.round(gaps))) > 1
    for s in surveys:
        ProfileSurvey.model_validate(s)
        depths = np.asarray(s["depths"])
        assert len(depths) == 60 and np.all(np.diff(depths) > 0)
        assert np.allclose(np.diff(depths), 0.5) and depths[-1] == 30.0
        assert all(len(s[k]) == 60 for k in ("a0", "a180", "b0", "b180"))
        assert s["reader_id"]
    frame = asset.readings["IP-01"]
    assert list(frame["timestamp"]) == list(times)
    assert frame["value"].iloc[0] == 0.0


def test_profile_truth_recorded_and_consistent():
    asset, _ = generated("dam")
    t = asset.reduction_truth["IP-01"]
    surveys = asset.profile_surveys["IP-01"]
    assert (t["k"], t["interval_m"], t["n_depths"]) == (25000.0, 0.5, 60)
    depths = np.asarray(surveys[0]["depths"])
    # shear zone: peak incremental movement on the latest survey; 1-2 intervals carry most of it
    last = t["true_profiles"][-1]
    inc = np.hypot(last["incremental_a_mm"], last["incremental_b_mm"])
    assert depths[np.argmax(inc)] == t["shear_zone_depth_m"]
    assert np.sort(inc)[-2:].sum() > 0.6 * inc.sum()
    stable = (depths > t["stable_section_m"][0]) & (depths <= t["stable_section_m"][1])
    for p in t["true_profiles"]:
        assert np.allclose(np.asarray(p["incremental_a_mm"])[stable], 0.0)
        assert np.allclose(np.asarray(p["incremental_b_mm"])[stable], 0.0)
    # movement starts with the drain incident and accelerates
    drain = next(e for e in asset.events if e.event_id == "EV-DRAIN")
    assert drain.expected_cause["IP-01"] == "pore_pressure_driven_movement"
    assert drain.sensor_onsets["IP-01"] == t["onset"] > drain.start
    top = asset.readings["IP-01"].set_index("timestamp")["value"]
    rate = top.diff() / (top.index.to_series().diff() / D)
    assert rate.iloc[-1] > 3 * rate[rate.index < drain.start].abs().max()
    tops = [np.hypot(p["cumulative_a_mm"][0], p["cumulative_b_mm"][0]) for p in t["true_profiles"]]
    assert np.allclose(top.to_numpy(), tops, atol=2e-3)
    # faults recorded
    times = [s["timestamp"] for s in surveys]
    assert len(t["bias_shift_surveys"]) == 2
    for b in t["bias_shift_surveys"]:
        assert b["timestamp"] in times and b["axis"] in ("A", "B")
    assert t["rotation_deg"] == 2.0 and t["rotation_from"] in times
    k_rot = times.index(t["rotation_from"])
    assert {s["probe_serial"] for s in surveys[:k_rot]} == {t["probe_serial_before"]}
    assert {s["probe_serial"] for s in surveys[k_rot:]} == {t["probe_serial_after"]}
    assert t["probe_serial_before"] != t["probe_serial_after"]
    assert surveys[k_rot]["notes"]


def _deviation_mm(s: dict, k: float, L: float) -> tuple[np.ndarray, np.ndarray]:
    a = L * (np.asarray(s["a0"]) - np.asarray(s["a180"])) / (2 * k) * 1000
    b = L * (np.asarray(s["b0"]) - np.asarray(s["b180"])) / (2 * k) * 1000
    return a, b


def test_profile_readings_reduce_to_truth_with_documented_corrections():
    """Hand reduction with the documented formulas: d = L (R0 - R180) / 2K, bias-shift
    removal on the stable section and the inverse rotation give back the true profile;
    skipping the corrections leaves the known errors."""
    asset, _ = generated("dam")
    t = asset.reduction_truth["IP-01"]
    surveys = asset.profile_surveys["IP-01"]
    k, L = t["k"], t["interval_m"]
    depths = np.asarray(surveys[0]["depths"])
    stable = depths > t["stable_section_m"][0]
    times = [s["timestamp"] for s in surveys]
    bias = {b["timestamp"]: b for b in t["bias_shift_surveys"]}
    k_rot = times.index(t["rotation_from"])
    d = np.radians(t["rotation_deg"])
    base_a, base_b = _deviation_mm(surveys[0], k, L)
    for i, s in enumerate(surveys):
        truth = t["true_profiles"][i]
        a, b = _deviation_mm(s, k, L)
        # checksum = twice the probe's zero offset (+ the face error of a bias shift)
        zero = t["zero_offsets"][s["probe_serial"]]
        fault = bias.get(s["timestamp"])
        for axis, z in (("A", zero[0]), ("B", zero[1])):
            key = axis.lower()
            cs = np.mean(np.asarray(s[f"{key}0"]) + np.asarray(s[f"{key}180"]))
            extra = fault["error_units"] if fault and fault["axis"] == axis else 0.0
            assert abs(cs - (2 * z + extra)) < 1.0, (i, axis)
        if i >= k_rot:   # undo the probe rotation
            a, b = a * np.cos(d) - b * np.sin(d), a * np.sin(d) + b * np.cos(d)
        inc_a, inc_b = a - base_a, b - base_b
        if fault:
            raw = inc_a if fault["axis"] == "A" else inc_b
            true_inc = truth[f"incremental_{fault['axis'].lower()}_mm"]
            raw_err = abs(profiles.cumulative_from_bottom(raw - np.asarray(true_inc))[0])
            assert raw_err > 3.0     # uncorrected: 60 intervals x ~0.08 mm
            inc_a = inc_a - np.mean(inc_a[stable])
            inc_b = inc_b - np.mean(inc_b[stable])
        cum_a = profiles.cumulative_from_bottom(inc_a)
        cum_b = profiles.cumulative_from_bottom(inc_b)
        assert abs(cum_a[0] - truth["cumulative_a_mm"][0]) < 1.0, i
        assert abs(cum_b[0] - truth["cumulative_b_mm"][0]) < 1.0, i
    # without the rotation correction the latest survey is clearly wrong
    a, b = _deviation_mm(surveys[-1], k, L)
    wrong = profiles.cumulative_from_bottom(b - base_b)[0]
    assert abs(wrong - t["true_profiles"][-1]["cumulative_b_mm"][0]) > 3.0


# --------------------------------------------------------------------------- VW-01
def test_vw_raw_units_calibrations_and_round_trip():
    asset, _ = generated("dam")
    ru = asset.raw_units["VW-01"]
    assert list(ru.columns) == ["timestamp", "digits", "temperature_c"]
    assert len(ru) == 730 * 24 and (ru["digits"] > 0).all()
    assert 1000 < raw_units.frequency_hz(ru["digits"]).min() < 4000
    certs = asset.calibrations["VW-01"]
    for c in certs:
        CalibrationCreate.model_validate(c)
    assert [c["method"] for c in certs] == ["linear", "polynomial"]
    assert certs[0]["valid_to"] == certs[1]["valid_from"]
    truth = asset.reduction_truth["VW-01"]
    assert certs[1]["valid_from"] == truth["swap_at"]
    assert truth["probe_serial_after"] == certs[1]["serial"] != certs[0]["serial"]
    index = pd.DatetimeIndex(ru["timestamp"])
    bp = asset.readings["BP-01"].set_index("timestamp")["value"].reindex(index).to_numpy()
    true_p = truth["true_pressure"]["value"].to_numpy()
    reduced = raw_units.reduce_digits(index, ru["digits"], ru["temperature_c"], bp, certs)
    err = reduced - true_p
    assert np.std(err) < 0.1 and np.abs(err).max() < 0.5          # within noise
    # without barometric compensation the barometric swing stays in the data
    no_baro = raw_units.reduce_digits(index, ru["digits"], ru["temperature_c"], None, certs)
    assert np.std(no_baro - true_p) > 0.5
    assert np.corrcoef(no_baro - true_p, bp)[0, 1] > 0.95
    # one certificate for the whole record (= the logger series) steps at the swap
    i = index.get_loc(truth["swap_at"])
    logger = asset.readings["VW-01"]["value"].to_numpy()
    resid = logger - true_p - (bp - certs[0]["zero_barometric_kpa"])
    step = np.median(resid[i:i + 48]) - np.median(resid[i - 48:i])
    assert abs(step) > 3.0 and abs(step - truth["logger_step_kpa"]) < 0.5


def test_certificate_inversion_is_exact():
    lin = {"method": "linear", "coefficients": [-0.14], "zero_reading": 8750.0}
    a, b, r0 = 1.05e-6, -0.1601, 8790.0
    poly = {"method": "polynomial", "coefficients": [a, b, -(a * r0 ** 2 + b * r0)],
            "zero_reading": r0}
    p = np.linspace(-20, 400, 50)
    for cert in (lin, poly):
        r = raw_units.invert_certificate(cert, p)
        assert np.allclose(raw_units.certificate_pressure(cert, r), p, atol=1e-8)
        assert np.all(np.diff(r) < 0)       # digits fall as pressure rises


def test_vw_swap_event_and_storm_unflagged():
    asset, _ = generated("dam")
    truth = asset.reduction_truth["VW-01"]
    swap = next(e for e in asset.events if e.event_id == "EV-SWAP")
    assert swap.category == "instrument" and swap.start == truth["swap_at"]
    assert swap.expected_cause == {"VW-01": "known_instrument_change"}
    s = next(s for s in asset.sensors if s.code == "VW-01")
    assert s.kind == "vw_piezometer" and SENSOR_KINDS[s.kind]["data_type"] == "vibrating_wire"
    assert asset.true_lag_hours[("VW-01", "water_level")] == 84.0
    storm = next(e for e in asset.events if e.event_id == "EV-STORM")
    assert storm.expected_cause == {}


# --------------------------------------------------------------------------- manual
def test_manual_readings_irregular_with_long_gaps():
    asset, _ = generated("dam")
    (code, frame), = asset.manual_readings.items()
    assert next(s for s in asset.sensors if s.code == code).kind in ("piezometer", "standpipe")
    assert list(frame.columns) == ["timestamp", "value", "reader_id", "probe_serial", "notes"]
    for row in frame.to_dict("records"):
        ManualReading.model_validate({k: (None if v is None or (isinstance(v, float)
                                                                and np.isnan(v)) else v)
                                      for k, v in row.items()})
    ts = pd.DatetimeIndex(frame["timestamp"])
    gaps = np.diff(ts) / D
    assert ts.is_monotonic_increasing and gaps.min() >= 5 and (gaps > 30).sum() >= 2
    assert (ts.minute != 0).any()
    assert frame["probe_serial"].nunique() == 2
    truth = asset.reduction_truth[code]
    assert len(truth["gaps_over_30_days"]) == int((gaps > 30).sum())
    assert truth["probe_changes"]
    # manual dips read the true pressure: the logger's wrong zero shows against them
    logger = asset.readings[code].set_index("timestamp")["value"]
    diff = logger.reindex(ts.floor("h")).to_numpy() - frame["value"].to_numpy()
    after = np.asarray(ts >= truth["logger_offset_from"])
    assert abs(np.median(diff[~after])) < 1.0
    if after.any():
        assert abs(np.median(diff[after]) - truth["logger_offset_kpa"]) < 1.5


# --------------------------------------------------------------------------- BIM
def test_new_instruments_hosted_inside_model():
    asset, _ = generated("dam")
    ext = model_extent(asset.bim_model)
    ids = {el["id"]: el for el in asset.bim_model["elements"]}
    for s in asset.sensors:
        if s.code in V06:
            assert s.host_element in ids
            for axis, v in zip(("east", "north", "up"), s.position, strict=True):
                assert ext[axis][0] <= v <= ext[axis][1]
    ups = ids["ip01_casing"]["mesh"]["positions"][2::3]
    assert max(ups) - min(ups) >= asset.reduction_truth["IP-01"]["depth_m"]
