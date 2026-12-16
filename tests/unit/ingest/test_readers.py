"""TOA5, total station prism and REST JSON readers (files built in the tests; no network)."""

from __future__ import annotations

import json

import httpx
import pandas as pd
import pytest

from sensorsense.ingest import formats, prisms, rest_json, toa5
from sensorsense.ingest.__main__ import main as cli

TOA5_TEXT = (
    '"TOA5","Dam_Gallery","CR1000X","12345","CR1000X.Std.05.00","CPU:gallery.CR1X","4711",'
    '"Hourly"\n'
    '"TIMESTAMP","RECORD","PZ1_kPa","Batt_V","AirT_C"\n'
    '"TS","RN","kPa","V","Deg C"\n'
    '"","","Avg","Min","Avg"\n'
    '"2025-03-01 00:00:00",0,101.5,12.7,4.2\n'
    '"2025-03-01 01:00:00",1,"NAN",12.7,4.0\n'
    '"2025-03-01 02:00:00",2,102.1,12.6,3.9\n')


def test_toa5_header_nan_and_timezone(tmp_path):
    f = tmp_path / "CR1000X_Hourly.dat"
    f.write_text(TOA5_TEXT, encoding="utf-8")
    cmap = {"timezone": "Etc/GMT-1", "channels": {
        "PZ1_kPa": {"kind": "piezometer", "code": "PZ-01"},
        "AirT_C": {"kind": "air_temperature"}}}
    channels, report = toa5.parse(f, cmap)
    pz = channels[0]
    assert list(pz.series.round(1)) == [101.5, 102.1]            # NAN dropped
    assert pz.series.index[0] == pd.Timestamp("2025-02-28 23:00")  # UTC+1 logger clock -> UTC
    assert "logger unit 'kPa', processing 'Avg'" in pz.notes
    assert report["logger"]["station"] == "Dam_Gallery" and report["logger"]["table"] == "Hourly"
    assert report["ignored_columns"] == ["Batt_V"]                  # RECORD is not reported


@pytest.mark.parametrize("text, msg", [
    ("TOB1,x\n", "not a TOA5 file"),
    ('"TOA5","s"\n"TIMESTAMP","A"\n"TS"\n"",""\n', "differ in length"),
    ('"TOA5","s"\n"TIMESTAMP","A"\n"TS",""\n"",""\n', "no data rows"),
    ('"TOA5","s"\n"TIMESTAMP","A"\n"TS",""\n"",""\n"2025-01-01",1,2\n', "wrong number"),
])
def test_toa5_rejects_malformed_files(text, msg):
    with pytest.raises(ValueError, match=msg):
        toa5.read_toa5(text)


def _ats(tmp_path, unit="m"):
    k = 1.0 if unit == "m" else 1000.0
    t = pd.date_range("2025-01-01", periods=48, freq="h")
    rows = []
    for i, ts in enumerate(t):
        rows.append(("P1", ts, 1000.0 * k, 2000.0 * k, (50.0 - 0.0001 * i) * k))      # settles
        rows.append(("P2", ts, (1010.0 + 0.0003 * i) * k, 2000.0 * k, 50.0 * k))     # moves E
        rows.append(("REF", ts, 900.0 * k, 1900.0 * k, 40.0 * k))
    df = pd.DataFrame(rows, columns=["Point", "Time", "E", "N", "H"])
    f = tmp_path / "ats.csv"
    df.to_csv(f, index=False)
    return f


@pytest.mark.parametrize("unit", ["m", "mm"])
def test_prism_displacement_components_and_positions(tmp_path, unit):
    f = _ats(tmp_path, unit)
    cfg = {"point_column": "Point", "timestamp_column": "Time", "easting_column": "E",
           "northing_column": "N", "height_column": "H", "coordinate_unit": unit,
           "points": {"P1": {"component": "h", "kind": "settlement_point", "code": "ST-01"},
                      "P2": {"code": "PR-01"}}}
    channels, report = prisms.parse(f, cfg)
    st, pr = channels
    assert st.series.iloc[0] == 0.0 and st.series.iloc[-1] == pytest.approx(-0.1 * 47)
    assert pr.series.iloc[-1] == pytest.approx(0.3 * 47)          # 3D length, mm
    assert (pr.series >= 0).all()
    assert st.position == pytest.approx((-5.0, 0.0, 0.0))          # metres from the centroid
    assert pr.position == pytest.approx((5.0, 0.0, 0.0))
    assert report["ignored_columns"] == ["point REF"]


def test_prism_config_errors(tmp_path):
    f = _ats(tmp_path)
    base = {"point_column": "Point", "timestamp_column": "Time", "easting_column": "E",
            "northing_column": "N", "height_column": "H"}
    with pytest.raises(ValueError, match="not in the export"):
        prisms.parse(f, {**base, "points": {"P9": {}}})
    with pytest.raises(ValueError, match="component"):
        prisms.parse(f, {**base, "points": {"P1": {"component": "x"}}})
    with pytest.raises(ValueError, match="no column"):
        prisms.parse(f, {**base, "height_column": "Z", "points": {"P1": {}}})


def _api(pages: dict[str, dict], seen: list):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = pages.get(str(request.url))
        return httpx.Response(200, json=body) if body is not None else httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_rest_long_layout_pagination_and_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("VENDOR_TOKEN", "s3cret")
    t = pd.date_range("2025-01-01", periods=6, freq="h").strftime("%Y-%m-%dT%H:%M:%SZ")
    recs = [{"time": ts, "sensorId": "node-1/ch1", "value": float(i)} for i, ts in enumerate(t)]
    pages = {"https://api.example.invalid/r?p=1": {"data": {"items": recs[:3]},
                                                   "links": {"next":
                                                             "https://api.example.invalid/r?p=2"}},
             "https://api.example.invalid/r?p=2": {"data": {"items": recs[3:]}, "links": {}}}
    cfg = {"url": "https://api.example.invalid/r?p=1",
           "headers": {"Authorization": "Bearer env:VENDOR_TOKEN"},
           "records_path": "data.items", "next_path": "links.next", "timestamp_field": "time",
           "id_field": "sensorId", "value_field": "value",
           "channels": {"node-1/ch1": {"kind": "tiltmeter", "code": "TM-01"}}}
    f = tmp_path / "api.json"
    f.write_text(json.dumps(cfg))
    seen: list = []
    channels, report = rest_json.parse(f, client=_api(pages, seen))
    assert len(seen) == 2 and seen[0].headers["Authorization"] == "Bearer s3cret"
    assert list(channels[0].series) == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
    assert "s3cret" not in json.dumps(report) and report["source"].startswith("REST API")


def test_rest_wide_layout(tmp_path):
    recs = [{"ts": f"2025-01-01T0{i}:00:00Z", "a": i, "b": 2 * i} for i in range(4)]
    cfg = {"url": "https://x.invalid/r", "records_path": "", "layout": "wide",
           "timestamp_field": "ts", "channels": {"a": {"kind": "strain_gauge"}}}
    channels, _ = rest_json.map_frame(rest_json.to_frame(recs, cfg), cfg, "x", ts_col="ts")
    assert list(channels[0].series) == [0, 1, 2, 3]


@pytest.mark.parametrize("cfg, msg", [
    ({"url": "http://api.example.invalid/r"}, "only https"),
    ({"url": "https://x.invalid/r", "headers": {"A": "env:NOT_SET_SS"}}, "NOT_SET_SS"),
    ({"url": "https://x.invalid/missing"}, "HTTP 404"),
    ({"url": "https://x.invalid/r", "records_path": "nope"}, "not a list"),
    ({"url": "https://x.invalid/loop", "records_path": "items", "next_path": "next",
      "max_pages": 3}, "max_pages"),
])
def test_rest_errors(cfg, msg, monkeypatch):
    monkeypatch.delenv("NOT_SET_SS", raising=False)
    pages = {"https://x.invalid/r": {"items": []},
             "https://x.invalid/loop": {"items": [], "next": "https://x.invalid/loop"}}
    with pytest.raises(ValueError, match=msg):
        rest_json.fetch_records(cfg, _api(pages, []))


def test_registry_lists_new_formats_and_cli_needs_target(tmp_path, capsys):
    assert {"toa5", "prisms", "rest"} <= set(formats.FORMATS)
    f = tmp_path / "t.dat"
    f.write_text(TOA5_TEXT)
    with pytest.raises(SystemExit):
        cli(["toa5", str(f)])                       # neither --name/--type nor --into
    cmap = tmp_path / "m.json"
    cmap.write_text(json.dumps({"channels": {"PZ1_kPa": {"kind": "piezometer"}}}))
    assert cli(["toa5", str(f), "--map", str(cmap), "--name", "G", "--type", "dam",
                "--dry-run"]) == 0
    assert "dry run" in capsys.readouterr().out
