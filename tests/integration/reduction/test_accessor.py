"""AssetData reduced-series view on a small synthetic asset (no scenario needed)."""

import copy
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from sensorsense.analytics import quality, rca
from sensorsense.analytics.accessor import AssetData
from tests.support.reduction_data import surveys_with_slip

IDX = pd.date_range("2024-01-01", periods=24 * 120, freq="h")


def _sensor(code, kind, unit, role="response", drivers=()):
    return SimpleNamespace(code=code, kind=kind, unit=unit, role=role, description="",
                           position=(0.0, 0.0, 0.0), zone="z", host_element=None,
                           drivers=list(drivers), alert_level=None, limits=None)


def _gen(swap_certificate_wrong: bool = False):
    rng = np.random.default_rng(1)
    baro = 101.3 + 1.5 * np.sin(np.arange(len(IDX)) / 50.0)
    true_p = 50.0 + rng.normal(0, 0.02, len(IDX))
    swap = IDX[len(IDX) - 24 * 20]
    lin = {"serial": "A", "method": "linear", "coefficients": [-0.1], "zero_reading": 9000.0,
           "zero_barometric_kpa": 101.3, "valid_from": IDX[0], "valid_to": None,
           "source": "cert A"}
    new = dict(lin, serial="B", zero_reading=9010.0, valid_from=swap, source="cert B")
    # what the unvented gauge reads through each certificate: P_cert = P_true + (B - B0)
    p_cert = true_p + (baro - 101.3)
    r0 = np.where(IDX >= swap, 9010.0, 9000.0)
    digits = r0 + p_cert / -0.1
    certs = [lin, dict(new, zero_reading=9000.0) if swap_certificate_wrong else new]
    surveys, _ = surveys_with_slip(n_surveys=4)
    sensors = [_sensor("BP-T", "barometer", "kPa", role="driver"),
               _sensor("VW-T", "vw_piezometer", "kPa"),
               _sensor("IP-T", "inclinometer_profile", "mm"),
               _sensor("PZ-T", "piezometer", "kPa")]
    manual = pd.DataFrame({"timestamp": [IDX[10], IDX[300], IDX[2000]],
                           "value": [1.0, 2.0, 3.0], "reader_id": ["a", "a", "b"],
                           "probe_serial": ["D1", "D1", "D2"], "notes": [None] * 3})
    gen = SimpleNamespace(
        asset_type="dam", sensors=sensors, events=[], true_lag_hours={},
        readings={"BP-T": pd.DataFrame({"timestamp": IDX, "value": baro}),
                  "VW-T": pd.DataFrame({"timestamp": IDX, "value": p_cert}),
                  "PZ-T": pd.DataFrame({"timestamp": IDX, "value": np.full(len(IDX), 3.0)
                                        + rng.normal(0, 0.1, len(IDX))})},
        profile_surveys={"IP-T": surveys},
        raw_units={"VW-T": pd.DataFrame({"timestamp": IDX, "digits": digits,
                                         "temperature_c": np.full(len(IDX), 10.0)})},
        calibrations={"VW-T": certs}, manual_readings={"PZ-T": manual},
        reduction_truth={})
    return gen, swap


def test_reduced_view_and_scalars_untouched():
    gen, swap = _gen()
    before = copy.deepcopy((gen.raw_units, gen.calibrations, gen.profile_surveys,
                            gen.manual_readings))
    ad = AssetData.from_generated(gen)
    vw = ad.get_series("VW-T")["value"].to_numpy()
    assert np.abs(vw - 50.0).max() < 0.2           # barometric swing (+-1.5 kPa) removed
    raw = ad.raw_frame("VW-T")["value"].to_numpy()
    assert np.abs(raw - 50.0).max() > 1.0           # the stored series still carries it
    assert ad.reduction_meta["VW-T"]["provenance"]["method"] == "vw_linear+barometric"
    assert ad.reduction_meta["IP-T"]["metric"] == "shear_zone_displacement"
    assert len(ad.get_series("IP-T")) == 4 and ad.is_sparse("IP-T")
    # a scalar logger with manual check readings is analysed as stored, unchanged
    pd.testing.assert_frame_equal(ad.get_series("PZ-T"),
                                  AssetData.from_generated(
                                      SimpleNamespace(**{**vars(gen), "manual_readings": {}})
                                  ).get_series("PZ-T"))
    assert ad.known_changes("PZ-T") == []
    # barometer: compensation input, not a load driver
    assert ad.compensation_sensors == {"barometric_pressure": "BP-T"}
    assert "barometric_pressure" not in ad.driver_sensors
    assert ad.known_changes("VW-T")[0]["timestamp"] == swap
    # raw inputs are never mutated
    pd.testing.assert_frame_equal(gen.raw_units["VW-T"], before[0]["VW-T"])
    assert gen.calibrations == before[1] and gen.profile_surveys == before[2]
    pd.testing.assert_frame_equal(gen.manual_readings["PZ-T"], before[3]["PZ-T"])


def test_manual_only_instrument_gap_is_not_interpolated():
    gen, _ = _gen()
    gen.readings.pop("PZ-T")
    ad = AssetData.from_generated(gen)
    s = ad.as_series("PZ-T", "D")
    # readings at day 0, day 12 and day 83: the 71-day gap (> 40 d) stays empty
    gap = s.loc["2024-01-14":"2024-03-23"]
    assert gap.isna().all()
    assert ad.reduction_meta["PZ-T"]["metric"] == "manual"
    assert ad.known_changes("PZ-T")[0]["kind"] == "probe"


def test_step_at_known_change_is_attributed():
    gen, swap = _gen(swap_certificate_wrong=True)
    ad = AssetData.from_generated(gen)
    q = quality.check_quality(ad, "VW-T")
    # wrong zero after the swap: (9010 - 9000) * -0.1 = -1.0 kPa step at the swap
    assert q["step"] is not None and q["step"]["known_change"]["timestamp"] == swap.isoformat()
    ev = rca._known_change_evidence(ad, "VW-T", ["drain_blockage"])
    assert ev and ev[0].weights["known_instrument_change"] > 0
    assert ev[0].data["step"]["size"] == pytest.approx(-1.0, abs=0.1)
