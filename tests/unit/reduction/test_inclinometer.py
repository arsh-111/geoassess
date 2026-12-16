"""Traversing inclinometer: hand-computed cases for every step of the reduction.

Conventions used in the hand arithmetic: K = 25000 units per sin(theta), L = 0.5 m, so
d (mm) = 1000 * L * (R0 - R180) / (2K) = 500 * (R0 - R180) / 50000 = (R0 - R180) / 100.
A deviation of d mm is therefore written as R0 = z0 + 50 d, R180 = z0 - 50 d.
"""

import copy

import numpy as np
import pandas as pd
import pytest

from sensorsense.contracts import schemas
from sensorsense.reduction import inclinometer as inc
from tests.support.reduction_data import surveys_with_slip

T0 = pd.Timestamp("2024-01-01")


def survey(k: int, dev_a, dev_b, z0: float = 12.0, bias_a: float = 0.0, serial: str = "P-1",
           depths=None) -> dict:
    dev_a = np.asarray(dev_a, dtype=float)
    dev_b = np.asarray(dev_b, dtype=float)
    depths = depths if depths is not None else [0.5 * (i + 1) for i in range(len(dev_a))]
    return {"timestamp": T0 + pd.Timedelta(days=30 * k), "probe_serial": serial,
            "depths": list(depths),
            "a0": (z0 + 50 * dev_a + bias_a).tolist(), "a180": (z0 - 50 * dev_a).tolist(),
            "b0": (z0 + 50 * dev_b).tolist(), "b180": (z0 - 50 * dev_b).tolist()}


def test_checksum_and_deviation_by_hand():
    # R0 = 1012, R180 = -988: CS = 1012 + (-988) = 24 (twice the zero offset 12)
    # d = 1000 * 0.5 * (1012 - (-988)) / (2 * 25000) = 1000 * 0.5 * 2000 / 50000 = 20 mm
    assert inc.checksums([1012.0], [-988.0])[0] == pytest.approx(24.0)
    assert inc.deviations_mm([1012.0], [-988.0], 25000.0, 0.5)[0] == pytest.approx(20.0)
    # the zero offset cancels: R0 = 1000 + 5, R180 = -1000 + 5 -> same 20 mm
    assert inc.deviations_mm([1005.0], [-995.0])[0] == pytest.approx(20.0)


def test_incremental_and_cumulative_from_fixed_bottom():
    # baseline deviations (mm): A [1, 2, 3], B [0, 0, 0]
    # survey 1:               A [1.5, 2.25, 3], B [0, 0.5, 0]
    # incremental A = [0.5, 0.25, 0], B = [0, 0.5, 0]
    # cumulative from the bottom (depth 1.5 m fixed): A = [0.75, 0.25, 0], B = [0.5, 0.5, 0]
    s0 = survey(0, [1, 2, 3], [0, 0, 0])
    s1 = survey(1, [1.5, 2.25, 3], [0, 0.5, 0])
    p = inc.reduce_profile("IP-T", [s0, s1], correct_bias=False, correct_rotation=False)
    last = p["surveys"][-1]
    assert last["incremental_a"] == pytest.approx([0.5, 0.25, 0.0])
    assert last["incremental_b"] == pytest.approx([0.0, 0.5, 0.0])
    assert last["cumulative_a"] == pytest.approx([0.75, 0.25, 0.0])
    assert last["cumulative_b"] == pytest.approx([0.5, 0.5, 0.0])
    # resultant top = sqrt(0.75^2 + 0.5^2) = sqrt(0.8125) = 0.9014
    assert last["resultant"][0] == pytest.approx(0.9014, abs=1e-4)
    # baseline survey is all zeros
    assert p["surveys"][0]["cumulative_a"] == pytest.approx([0, 0, 0])
    schemas.InclinometerProfile.model_validate(p)


def test_resultant_and_azimuth_by_hand():
    # cumA = 3, cumB = 4 -> resultant 5, azimuth atan2(4, 3) = 53.130 deg
    # cumA = 0, cumB = -1 -> resultant 1, azimuth atan2(-1, 0) = -90 -> 270 deg
    assert inc.resultant([3.0, 0.0], [4.0, -1.0]) == pytest.approx([5.0, 1.0])
    assert inc.azimuth_deg([3.0, 0.0], [4.0, -1.0]) == pytest.approx([53.1301, 270.0], abs=1e-4)


def test_bias_shift_correction_on_stable_section():
    # 6 intervals; stable section = depths 2.0..3.0 m (the bottom three).
    # survey 1 moves the top interval by 1 mm in A, and has a bias error of 10 units on A0:
    #   extra deviation = 1000 * 0.5 * 10 / 50000 = 0.1 mm on *every* interval
    #   raw incremental A = [1.1, 0.1, 0.1, 0.1, 0.1, 0.1]
    #   bias estimate = mean over the stable section = 0.1 mm
    #   corrected incremental = [1.0, 0, 0, 0, 0, 0] -> cumulative top = 1.0 mm
    #   uncorrected cumulative top = 1.1 + 5 * 0.1 = 1.6 mm
    base = [1.0, -2.0, 0.5, 3.0, -1.0, 2.0]
    s0 = survey(0, base, [0] * 6)
    moved = np.array(base) + np.array([1.0, 0, 0, 0, 0, 0])
    s1 = survey(1, moved, [0] * 6, bias_a=10.0)
    p = inc.reduce_profile("IP-T", [s0, s1], stable_depth_m=(2.0, 3.0))
    last = p["surveys"][-1]
    assert last["corrections"]["bias_shift_a"] == pytest.approx(0.1, abs=1e-9)
    assert "bias_shift_corrected" in last["flags"]
    assert last["incremental_a"] == pytest.approx([1.0, 0, 0, 0, 0, 0], abs=1e-9)
    assert last["cumulative_a"][0] == pytest.approx(1.0, abs=1e-9)
    raw = inc.reduce_profile("IP-T", [s0, s1], stable_depth_m=(2.0, 3.0), correct_bias=False)
    assert raw["surveys"][-1]["cumulative_a"][0] == pytest.approx(1.6, abs=1e-9)
    # the bias shows in the checksum: A0 + A180 rose by 10 units at every depth
    assert last["corrections"]["checksum_change_a"] == pytest.approx(10.0)


def test_no_bias_correction_when_stable_section_moves():
    # stable section increments [0, 0, 1.0] are not uniform (a real 1 mm movement at the
    # bottom): peak deviation from the median = 1.0 > max(8 * 0, 0.25) -> "moving", no correction
    s0 = survey(0, [0] * 6, [0] * 6)
    s1 = survey(1, [0, 0, 0, 0, 0, 1.0], [0] * 6)
    p = inc.reduce_profile("IP-T", [s0, s1], stable_depth_m=(2.0, 3.0))
    last = p["surveys"][-1]
    assert "stable_section_moving" in last["flags"]
    assert "bias_shift_a" not in last["corrections"]
    assert last["incremental_a"][-1] == pytest.approx(1.0)


def test_rotation_documented_and_estimated_at_probe_change():
    # rotation by 90 deg: A' = A cos 90 + B sin 90 = B, B' = -A sin 90 + B cos 90 = -A
    a, b = inc.rotate([0.0], [1.0], 90.0)
    assert a[0] == pytest.approx(1.0) and b[0] == pytest.approx(0.0, abs=1e-12)
    # estimate: reference p = [1, 2, 3], q = 0; rotated probe reads a = 0, b = [1, 2, 3]
    # d = atan2(sum(p b - q a), sum(p a + q b)) = atan2(1 + 4 + 9, 0) = atan2(14, 0) = 90 deg
    assert inc.estimate_rotation_deg([0, 0, 0], [1, 2, 3], [1, 2, 3], [0, 0, 0]) == \
        pytest.approx(90.0)
    # in a reduction: survey 1 is a new probe (known change) whose axes are turned. The true
    # deviation (A, B) = ([1, 2, 3], 0) is read as A' = A cos d + B sin d = 0 and
    # B' = -A sin d + B cos d = [1, 2, 3]  ->  cos d = 0, sin d = -1  ->  d = -90 deg; the
    # correction rotates the readings back by +90 deg
    s0 = survey(0, [1, 2, 3], [0, 0, 0], serial="P-1")
    s1 = survey(1, [0, 0, 0], [1, 2, 3], serial="P-2")
    p = inc.reduce_profile("IP-T", [s0, s1], correct_bias=False)
    last = p["surveys"][-1]
    assert last["corrections"]["rotation_deg"] == pytest.approx(-90.0)
    assert last["incremental_a"] == pytest.approx([0, 0, 0], abs=1e-9)
    assert last["incremental_b"] == pytest.approx([0, 0, 0], abs=1e-9)
    # never fitted freely: the same readings under the *same* probe serial are not rotated
    s1_same = dict(s1, probe_serial="P-1")
    q = inc.reduce_profile("IP-T", [s0, s1_same], correct_bias=False)
    assert "rotation_deg" not in q["surveys"][-1]["corrections"]
    # documented value is used as given
    r = inc.reduce_profile("IP-T", [s0, s1_same], correct_bias=False,
                           rotation_deg={s1["timestamp"]: -90.0})
    assert r["surveys"][-1]["incremental_a"] == pytest.approx([0, 0, 0], abs=1e-9)


def test_checksum_outlier_and_depth_problems_are_flagged():
    # CS = [24, 24, 24, 24, 60]: median 24, MAD 0 -> spread floor 2 units, z(60) = 36 / 2 = 18 > 5
    assert list(inc.checksum_outliers([24, 24, 24, 24, 60])) == [4]
    s0 = survey(0, [0] * 5, [0] * 5)
    s1 = survey(1, [0] * 5, [0] * 5)
    s1["a180"][4] += 36.0
    s2 = survey(2, [0] * 4, [0] * 4)           # one depth missing
    p = inc.reduce_profile("IP-T", [s0, s1, s2], correct_bias=False)
    assert "checksum_outlier" in p["surveys"][1]["flags"]
    assert {"depth_count_changed", "missing_depths"} <= set(p["surveys"][2]["flags"])


def test_shear_zone_within_one_interval_and_series():
    surveys, truth = surveys_with_slip(n_surveys=12, slip_depth=12.5, bias_units={6: 15.0},
                                       rotation_deg={8: 2.0}, probe_change_at=8, seed=3)
    full = inc.reduce_profile_full("IP-T", surveys)
    zone = full["profile"]["shear_zone"]
    assert zone is not None
    assert abs(zone["depth_m"] - truth["shear_zone_depth_m"]) <= zone["depth_uncertainty_m"]
    # rate: 0.8 mm in A and 0.4 in B per 30-day survey -> sqrt(0.8^2 + 0.4^2) / 30 = 0.0298 mm/d
    assert zone["rate_mm_per_day"] == pytest.approx(np.hypot(0.8, 0.4) / 30, rel=0.05)
    assert full["metric"] == "shear_zone_displacement"
    assert len(full["series"]) == 12
    # corrections bring the cumulative profile closer to the truth than none
    def err(f):
        ca = np.array([s["cumulative_a"] for s in f["all_surveys"]])
        return float(np.abs(ca - truth["cum_a"]).max())
    off = inc.reduce_profile_full("IP-T", surveys, correct_bias=False, correct_rotation=False)
    assert err(full) < 0.3 < err(off)
    schemas.InclinometerProfile.model_validate(full["profile"])


def test_thinning_keeps_baseline_and_inputs_untouched():
    surveys, _ = surveys_with_slip(n_surveys=10)
    before = copy.deepcopy(surveys)
    p = inc.reduce_profile("IP-T", surveys, max_surveys=4)
    assert len(p["surveys"]) == 4
    assert p["surveys"][-1]["timestamp"] == surveys[-1]["timestamp"]
    assert p["baseline_timestamp"] == surveys[0]["timestamp"]
    assert surveys == before


def test_service_adapter_shape():
    surveys, _ = surveys_with_slip(n_surveys=4)
    prof = inc.reduce_surveys(surveys, [])
    method, params = prof.pop("method"), prof.pop("parameters")
    assert method == "inclinometer_traversing" and params["probe_constant"] == 25000.0
    schemas.InclinometerProfile.model_validate(
        {**prof, "sensor_code": "IP-T",
         "provenance": {"layer": "reduced", "method": method, "version": "x"}})
    frame, metric = inc.profile_series(surveys)
    assert list(frame.columns) == ["timestamp", "value"] and len(frame) == 4
