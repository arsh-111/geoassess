"""Irregular / manual readings: resampling with a gap mask, no interpolation across long gaps."""

import copy

import numpy as np
import pandas as pd
import pytest

from sensorsense.contracts import schemas
from sensorsense.reduction import irregular, series


def test_bins_mean_interpolation_and_gaps_by_hand():
    t0 = pd.Timestamp("2024-01-01")
    ts = [t0 + pd.Timedelta(hours=12), t0 + pd.Timedelta(days=2, hours=12),
          t0 + pd.Timedelta(days=60, hours=12)]
    vals = [0.0, 4.0, 5.0]
    out = irregular.resample_irregular(ts, vals, "D", max_gap=pd.Timedelta(days=40))
    v, gap = out["values"], out["gap_mask"]
    # day 0 holds a reading -> its value 0.0 (observed)
    assert v[0] == pytest.approx(0.0) and out["observed"][0]
    # day 1 (label 00:00) lies between 0.0 at day0 12:00 and 4.0 at day2 12:00 (48 h apart):
    # w = (24 - 12) / 48 = 0.25 -> 0 + 0.25 * 4 = 1.0
    assert v[1] == pytest.approx(1.0) and not gap[1]
    assert v[2] == pytest.approx(4.0)
    # days 3..59 lie between readings 58 days apart (> 40): gap, None, never interpolated
    assert all(x is None for x in v[3:60]) and all(gap[3:60])
    assert v[60] == pytest.approx(5.0) and not gap[60]


def test_no_extrapolation_beyond_the_readings():
    t0 = pd.Timestamp("2024-01-10 09:30")
    out = irregular.resample_irregular([t0], [1.0], "D", start="2024-01-08", end="2024-01-12")
    assert out["values"] == [None, None, 1.0, None, None]
    assert out["gap_mask"] == [True, True, False, True, True]


def test_reduce_manual_keeps_audit_inputs_and_marks_probe_change():
    df = pd.DataFrame({"timestamp": pd.to_datetime(["2024-01-01 10:15", "2024-01-15 11:00",
                                                    "2024-04-01 09:40"]),
                       "value": [1.0, 2.0, 3.0], "reader_id": ["ab", "ab", "cd"],
                       "probe_serial": ["D-1", "D-1", "D-2"], "notes": [None, None, "new tape"]})
    before = df.copy()
    out = irregular.reduce_manual("SP-T", df)
    pd.testing.assert_frame_equal(df, before)
    # the 77-day gap (Jan 15 -> Apr 1) is > 40 days: one gap, no values inside it
    assert len(out["gaps"]) == 1
    frame = out["frame"]
    assert not ((frame["timestamp"] > "2024-01-16") & (frame["timestamp"] < "2024-04-01")).any()
    assert out["known_changes"][0]["kind"] == "probe"
    schemas.Provenance.model_validate(out["provenance"])


def test_to_series_contract_and_gap_mask():
    ts = list(pd.date_range("2024-01-01", periods=48, freq="h")) + \
        list(pd.date_range("2024-01-10", periods=24, freq="h"))
    frame = pd.DataFrame({"timestamp": ts, "value": np.arange(len(ts), dtype=float)})
    copy_before = copy.deepcopy(frame)
    out = series.to_series("PZ-T", "kPa", frame, "D", layer="raw")
    s = schemas.Series.model_validate(out)
    assert s.layer == "raw" and s.provenance.method == "identity"
    # days 3..9 empty and inside a 7.96-day gap (> 3 d for daily bins) -> masked, None
    assert s.values[2] is None and s.gap_mask[2]
    assert s.values[0] is not None and not s.gap_mask[0]
    pd.testing.assert_frame_equal(frame, copy_before)
