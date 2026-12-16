"""EGMS InSAR reader: column detection, ETRS89-LAEA conversion, radius selection, velocity."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from sensorsense.ingest import egms

LAT0, LON0 = 46.0, 8.0


def test_laea_matches_the_epsg_worked_example_and_round_trips():
    # EPSG Guidance Note 7-2, ETRS89-LAEA example: 50 N 5 E -> E 3962799.45, N 2999718.85
    e, n = egms.laea_forward(50.0, 5.0)
    assert float(e) == pytest.approx(3962799.45, abs=0.01)
    assert float(n) == pytest.approx(2999718.85, abs=0.01)
    lat, lon = egms.laea_inverse(*egms.laea_forward(np.array([35.0, 46.3, 70.1]),
                                                    np.array([-9.0, 8.2, 25.0])))
    assert lat == pytest.approx([35.0, 46.3, 70.1], abs=1e-7)
    assert lon == pytest.approx([-9.0, 8.2, 25.0], abs=1e-7)


def test_local_enu_distances():
    e, n = egms.local_enu([LAT0, LAT0 + 0.01], [LON0 + 0.01, LON0], LAT0, LON0)
    # WGS84 radii at 46 N: N cos(phi) = 4.4383e6 m, M = 6.3685e6 m per radian
    assert e[0] == pytest.approx(774.6, abs=0.2) and n[1] == pytest.approx(1111.5, abs=0.2)


def _file(tmp_path, layout="latlon", sep=",", velocity=True):
    dates = pd.date_range("2019-01-01", periods=20, freq="12D").strftime("%Y%m%d")
    rows = []
    for i, (dlat, dlon) in enumerate([(0.0, 0.0), (0.002, 0.0), (0.0, 0.003), (0.05, 0.0)]):
        lat, lon = LAT0 + dlat, LON0 + dlon
        rate = -5.0 * (i + 1)                                   # mm/year
        t = np.arange(20) * 12 / 365.25
        series = rate * t
        rec = {"pid": f"P{i}", "temporal_coherence": 0.9 - 0.1 * i, "height": 400.0 + i}
        if layout == "latlon":
            rec |= {"latitude": lat, "longitude": lon}
        else:
            e, n = egms.laea_forward(lat, lon)
            rec |= {"easting": float(e), "northing": float(n)}
        if velocity:
            rec["mean_velocity"] = rate
        rec |= dict(zip(dates, series, strict=True))
        rows.append(rec)
    f = tmp_path / "egms.csv"
    pd.DataFrame(rows).to_csv(f, index=False, sep=sep)
    return f


@pytest.mark.parametrize("layout, sep, velocity", [("latlon", ",", True),
                                                   ("laea", ";", False)])
def test_read_points_selects_by_radius_and_coherence(tmp_path, layout, sep, velocity):
    pts, report = egms.read_points(_file(tmp_path, layout, sep, velocity), LAT0, LON0,
                                   radius_m=500.0)
    assert [p["pid"] for p in pts] == ["P0", "P1", "P2"]        # P3 is 5.5 km away
    assert report["points_in_file"] == 4 and report["epochs"] == 20
    assert pts[1]["north"] == pytest.approx(222.3, abs=1.0)
    assert pts[2]["mean_velocity"] == pytest.approx(-15.0, abs=1e-6)
    assert report["velocity"] == ("file column" if velocity else "least-squares slope")
    assert len(pts[0]["dates"]) == len(pts[0]["values"]) == 20
    capped, _ = egms.read_points(_file(tmp_path, layout, sep, velocity), LAT0, LON0, 500.0,
                                 max_points=1)
    assert [p["pid"] for p in capped] == ["P0"]                 # highest coherence first


def test_read_points_errors(tmp_path):
    f = tmp_path / "bad.csv"
    pd.DataFrame({"pid": ["a"], "latitude": [1.0], "longitude": [1.0],
                  "20190101": [0.0]}).to_csv(f, index=False)
    with pytest.raises(ValueError, match="fewer than three"):
        egms.read_points(f, LAT0, LON0)
    pd.DataFrame({"x": ["a"], "20190101": [0], "20190113": [0], "20190125": [0]}
                 ).to_csv(f, index=False)
    with pytest.raises(ValueError, match="pid"):
        egms.read_points(f, LAT0, LON0)
    with pytest.raises(ValueError, match="no EGMS point within"):
        egms.read_points(_file(tmp_path), LAT0 + 1, LON0)
    with pytest.raises(ValueError, match="positive"):
        egms.read_points(_file(tmp_path), LAT0, LON0, radius_m=0)
