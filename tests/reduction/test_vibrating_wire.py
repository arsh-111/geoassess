"""Vibrating-wire reduction and calibration selection: hand-computed cases."""

import copy

import numpy as np
import pandas as pd
import pytest

from sensorsense.contracts import schemas
from sensorsense.reduction import calibration as cal
from sensorsense.reduction import vibrating_wire as vw

LIN = {"serial": "VW-A", "method": "linear", "coefficients": [-0.05], "zero_reading": 5000.0,
       "thermal_factor": 0.1, "zero_temperature_c": 20.0, "zero_barometric_kpa": 101.3,
       "valid_from": "2024-01-01T00:00:00", "valid_to": None, "source": "cert A"}
POLY = {"serial": "VW-B", "method": "polynomial", "coefficients": [1e-6, -0.03, 100.0],
        "valid_from": "2024-06-01T00:00:00", "valid_to": None, "source": "cert B"}


def test_digits_linear_polynomial_thermal_barometric_by_hand():
    # f = 2000 Hz -> R = 2000^2 / 1000 = 4000 digits
    assert vw.digits_from_frequency(2000.0) == pytest.approx(4000.0)
    # linear: P = G (R - R0) = -0.05 * (4000 - 5000) = 50 kPa (negative G as on the certificate)
    assert vw.pressure_linear(4000.0, -0.05, 5000.0) == pytest.approx(50.0)
    # polynomial: 1e-6 * 4000^2 - 0.03 * 4000 + 100 = 16 - 120 + 100 = -4 kPa
    assert vw.pressure_polynomial(4000.0, 1e-6, -0.03, 100.0) == pytest.approx(-4.0)
    # thermal: K (T - T0) = 0.1 * (15 - 20) = -0.5 kPa (added)
    assert vw.thermal_correction(15.0, 0.1, 20.0) == pytest.approx(-0.5)
    # barometric: B - B0 = 101.8 - 101.3 = 0.5 kPa (subtracted)
    assert vw.barometric_correction(101.8, 101.3) == pytest.approx(0.5)


def test_reduce_vw_full_chain_by_hand():
    # one reading: f = 2000 Hz (R = 4000), T = 15 C, barometer 101.8 kPa
    # P = 50 (linear) + (-0.5) (thermal) - 0.5 (barometric) = 49.0 kPa
    raw = [{"timestamp": "2024-02-01T03:00:00", "frequency_hz": 2000.0, "temperature_c": 15.0}]
    baro = pd.DataFrame({"timestamp": pd.to_datetime(["2024-02-01 00:00", "2024-02-01 06:00"]),
                         "value": [101.5, 102.1]})
    # barometer at 03:00 = 101.5 + 0.5 * (102.1 - 101.5) = 101.8
    out = vw.reduce_vw("VW-T", raw, [LIN], baro, barometer_code="BP-T")
    assert out["frame"]["value"].iloc[0] == pytest.approx(49.0)
    assert out["provenance"]["method"] == "vw_linear+thermal+barometric"
    assert "BP-T" in out["provenance"]["inputs"]
    schemas.Provenance.model_validate(out["provenance"])
    # compensation off: 50 - 0.5 = 49.5
    off = vw.reduce_vw("VW-T", raw, [LIN], baro, barometric=False)
    assert off["frame"]["value"].iloc[0] == pytest.approx(49.5)
    # thermal off too: 50
    plain = vw.reduce_vw("VW-T", raw, [LIN], baro, barometric=False, thermal=False)
    assert plain["frame"]["value"].iloc[0] == pytest.approx(50.0)


def test_barometer_interpolation_and_long_gap():
    baro = pd.DataFrame({"timestamp": pd.to_datetime(["2024-01-01 00:00", "2024-01-01 06:00",
                                                      "2024-01-02 06:00"]),
                         "value": [101.0, 101.6, 100.0]})
    # 03:00 -> 101.0 + 0.5 * 0.6 = 101.3; 06:00 exact -> 101.6;
    # 2024-01-01 18:00 lies 12 h from both neighbours (> 6 h) -> NaN, never bridged
    got = vw.interpolate_barometer(baro, pd.to_datetime(["2024-01-01 03:00", "2024-01-01 06:00",
                                                         "2024-01-01 18:00"]))
    assert got[:2] == pytest.approx([101.3, 101.6])
    assert np.isnan(got[2])


def test_certificate_selection_at_boundaries():
    certs = cal.sort_certificates([POLY, LIN])          # sorted by valid_from
    ts = pd.to_datetime(["2023-12-31 23:59", "2024-01-01 00:00", "2024-05-31 23:59",
                         "2024-06-01 00:00"])
    # before the first certificate: none (-1); valid_from is inclusive; the open-ended LIN is
    # closed by POLY's valid_from (exclusive)
    assert list(cal.certificate_index(certs, ts)) == [-1, 0, 0, 1]
    assert cal.select_certificate([LIN, POLY], "2024-06-01")["serial"] == "VW-B"
    # explicit valid_to is exclusive and leaves no certificate after it
    closed = dict(POLY, valid_to="2024-07-01T00:00:00")
    assert list(cal.certificate_index(cal.sort_certificates([LIN, closed]),
                                      pd.to_datetime(["2024-06-30 23:00",
                                                      "2024-07-01 00:00"]))) == [1, -1]
    # reading with no certificate is NaN and flagged
    out = vw.reduce_vw("VW-T", [{"timestamp": "2023-06-01", "digits": 4000.0}], [LIN])
    assert np.isnan(out["frame"]["value"].iloc[0]) and out["flags"]["no_calibration"] == 1


def test_overlaps_and_known_changes():
    # open-ended LIN followed by POLY: not an overlap (superseded)
    assert cal.find_overlaps([LIN], POLY) == []
    # explicit valid_to beyond the next valid_from: overlap
    assert cal.find_overlaps([dict(LIN, valid_to="2024-07-01T00:00:00")], POLY) == [(0, 1)]
    # same start: overlap
    assert cal.find_overlaps([LIN], dict(POLY, valid_from=LIN["valid_from"])) == [(0, 1)]
    # one certificate boundary + a probe swap at the same instant -> one merged marker
    marks = cal.known_changes([LIN, POLY], [("2024-01-01", "P1"), ("2024-06-01", "P2")])
    assert len(marks) == 1
    assert marks[0]["kind"] == "calibration+probe"
    assert marks[0]["timestamp"] == pd.Timestamp("2024-06-01")
    assert "P1" in marks[0]["label"] and "P2" in marks[0]["label"]
    assert cal.change_near(marks, "2024-06-02", pd.Timedelta(days=2)) is marks[0]
    assert cal.change_near(marks, "2024-06-05", pd.Timedelta(days=2)) is None


def test_certificate_switch_and_inputs_untouched():
    # same digits across the boundary: R = 4000
    # LIN (Jan..May):  50 + thermal 0.1 * (20 - 20) = 50 kPa (no barometer -> NaN with B0 set,
    #                   so use a vented copy of the certificate without B0)
    # POLY (from Jun): -4 kPa
    lin = dict(LIN, zero_barometric_kpa=None)
    raw = pd.DataFrame({"timestamp": pd.to_datetime(["2024-05-31 23:00", "2024-06-01 00:00"]),
                        "digits": [4000.0, 4000.0], "temperature_c": [20.0, 20.0]})
    raw_before = raw.copy()
    certs = [lin, POLY]
    certs_before = copy.deepcopy(certs)
    out = vw.reduce_vw("VW-T", raw, certs)
    assert out["frame"]["value"].tolist() == pytest.approx([50.0, -4.0])
    assert out["provenance"]["method"] == "vw_linear+polynomial+thermal"
    assert len(out["known_changes"]) == 1
    pd.testing.assert_frame_equal(raw, raw_before)
    assert certs == certs_before


def test_unvented_without_barometer_is_none_not_wrong():
    # B0 given (unvented) but no barometer -> cannot compensate -> NaN, counted
    out = vw.reduce_vw("VW-T", [{"timestamp": "2024-02-01", "digits": 4000.0,
                                 "temperature_c": 20.0}], [LIN], None)
    assert np.isnan(out["frame"]["value"].iloc[0]) and out["flags"]["no_barometer"] == 1


def test_service_adapter_keeps_row_order():
    raw = pd.DataFrame({"timestamp": pd.to_datetime(["2024-02-01 02:00", "2024-02-01 01:00"]),
                        "digits": [4000.0, 5000.0], "frequency_hz": [np.nan, np.nan],
                        "temperature_c": [20.0, 20.0], "probe_serial": [None, None]})
    baro = pd.Series([101.3, 101.3], index=pd.to_datetime(["2024-02-01 00:00",
                                                            "2024-02-01 06:00"]))
    values, meta = vw.reduce_frame(raw, [LIN], baro)
    # row 0: R = 4000 -> 50 kPa; row 1: R = 5000 -> 0 kPa (barometer = B0, T = T0)
    assert values.tolist() == pytest.approx([50.0, 0.0])
    assert meta["method"] == "vw_linear+thermal+barometric"
