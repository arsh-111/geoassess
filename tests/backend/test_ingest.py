"""v0.7 ingestion adapters: USGS RDB and wide SHM CSV parsing (offline fixtures) and the
all-or-nothing importer into the database."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from sensorsense.ingest import Channel, importer, to_hourly, usgs, wide_csv
from sensorsense.ingest.__main__ import main as cli

from .conftest import API

FIXTURE = Path(__file__).parent / "fixtures" / "usgs_iv_format_sample.rdb"


# --------------------------------------------------------------------------- USGS RDB
def test_usgs_rdb_parse_units_timezones_and_hourly_aggregation():
    channels, report = usgs.parse(FIXTURE.read_text(encoding="utf-8"))
    by = {c.kind: c for c in channels}
    assert set(by) == {"water_level", "rain_gauge"}
    assert report["site"] == "00000000"
    assert any("00010" in sk for sk in report["skipped"])           # unmapped parameter

    wl = by["water_level"].series
    # 23:00-23:30 EST = 04:00-04:30 UTC (mean of 3; the Eqp row dropped), 00:00 EST = 05 UTC,
    # 03:00 EDT = 07:00 UTC
    assert list(wl.index) == [pd.Timestamp("2024-03-10 04:00"), pd.Timestamp("2024-03-10 05:00"),
                              pd.Timestamp("2024-03-10 07:00")]
    assert wl.iloc[0] == pytest.approx(1000.1 * 0.3048)
    assert wl.iloc[2] == pytest.approx(1000.8 * 0.3048)
    notes = " ".join(by["water_level"].notes)
    assert "1 non-numeric" in notes and "4 provisional" in notes

    rain = by["rain_gauge"].series                                    # inches -> mm, summed
    assert rain.loc["2024-03-10 04:00"] == pytest.approx(0.2 * 25.4)
    assert rain.loc["2024-03-10 07:00"] == pytest.approx(0.2 * 25.4)


def test_usgs_rejects_non_rdb_and_unknown_timezone():
    with pytest.raises(ValueError, match="not a USGS RDB"):
        usgs.parse("timestamp,value\n2024-01-01,1\n")
    text = FIXTURE.read_text(encoding="utf-8").replace("\tEDT\t", "\tXYZ\t")
    with pytest.raises(ValueError, match="time zone"):
        usgs.parse(text)


def test_usgs_daily_values_and_groundwater_depth_sign():
    text = ("agency_cd\tsite_no\tdatetime\t1_72019_00003\t1_72019_00003_cd\n"
            "5s\t15s\t20d\t14n\t10s\n"
            "USGS\t1\t2024-01-01\t10.0\tA\nUSGS\t1\t2024-01-02\t9.0\tA\n")
    (ch,), _ = usgs.parse(text)
    assert ch.kind == "standpipe"
    assert list(ch.series) == pytest.approx([-3.048, -9.0 * 0.3048])  # rising water table
    assert ch.series.index[0] == pd.Timestamp("2024-01-01")


def test_to_hourly_rain_rate_from_daily_totals():
    idx = pd.date_range("2024-01-01", periods=3, freq="D")
    assert list(to_hourly(pd.Series([24.0, 0.0, 48.0], idx), "rain_gauge")) == [1.0, 0.0, 2.0]
    assert list(to_hourly(pd.Series([1.0, 2.0, 3.0], idx), "water_level")) == [1.0, 2.0, 3.0]


# --------------------------------------------------------------------------- wide CSV
def _shm_csv(tmp_path):
    t = pd.date_range("2025-01-01", periods=8, freq="30min")
    df = pd.DataFrame({"time": t.strftime("%Y-%m-%d %H:%M"), "SG_a": np.arange(8.0),
                       "Disp": np.full(8, 0.002), "T_air": np.full(8, 5.0), "junk": 1})
    path = tmp_path / "logger.csv"
    df.to_csv(path, index=False)
    return path


def test_wide_csv_channel_map(tmp_path):
    path = _shm_csv(tmp_path)
    cmap = {"timestamp_column": "time", "timezone": "Europe/Zurich", "source": "test logger",
            "channels": {"SG_a": {"kind": "strain_gauge", "code": "SG-01", "zone": "span 2",
                                  "position": [1, 2, 3]},
                         "Disp": {"kind": "joint_meter", "scale": 1000.0},
                         "T_air": {"kind": "air_temperature"}}}
    channels, report = wide_csv.parse(path, cmap)
    by = {c.kind: c for c in channels}
    sg = by["strain_gauge"]
    assert sg.code == "SG-01" and sg.zone == "span 2" and sg.position == (1.0, 2.0, 3.0)
    assert sg.series.index[0] == pd.Timestamp("2024-12-31 23:00")     # CET -> UTC
    assert list(sg.series) == [0.5, 2.5, 4.5, 6.5]                     # 30-min -> hourly mean
    assert by["joint_meter"].series.iloc[0] == pytest.approx(2.0)      # m -> mm
    assert report["ignored_columns"] == ["junk"]
    with pytest.raises(ValueError, match="not in the CSV"):
        wide_csv.parse(path, {"timestamp_column": "time", "channels": {"nope": {"kind": "gnss"}}})
    with pytest.raises(ValueError, match="unknown sensor kind"):
        wide_csv.parse(path, {"timestamp_column": "time",
                              "channels": {"SG_a": {"kind": "warp_drive"}}})


# --------------------------------------------------------------------------- importer
def _reservoir_rdb(days: int = 200) -> str:
    """A long RDB text built in the test (synthetic values in the USGS layout)."""
    t = pd.date_range("2024-01-01", periods=days * 24, freq="h")
    k = np.arange(len(t))
    level = 1000 + 5 * np.sin(2 * np.pi * k / (24 * 60))
    rain = np.where(k % 97 == 0, 0.3, 0.0)
    depth = 20 - 0.4 * (level - 1000)                    # groundwater follows the reservoir
    rows = [f"USGS\t1\t{ts:%Y-%m-%d %H:%M}\tUTC\t{lv:.2f}\tP\t{r:.2f}\tP\t{d:.2f}\tP"
            for ts, lv, r, d in zip(t, level, rain, depth, strict=True)]
    return "\n".join(["# synthetic test values in the USGS RDB layout",
                      "agency_cd\tsite_no\tdatetime\ttz_cd\t1_62614\t1_62614_cd\t2_00045\t"
                      "2_00045_cd\t3_72019\t3_72019_cd", "5s\t15s\t20d\t6s\t14n\t10s\t14n\t"
                      "10s\t14n\t10s", *rows])


def test_import_creates_external_asset(client, tmp_path):
    channels, report = usgs.parse(_reservoir_rdb())
    out = importer.import_asset("Imported Reservoir", "dam", channels,
                                source_ref="USGS test layout")
    aid = out["asset_id"]
    assert set(out["sensors"]) == {"WL-01", "RG-01", "SP-01"}
    assert out["sensors"]["WL-01"] == 200 * 24
    a = client.get(f"{API}/assets/{aid}").json()
    assert a["data_origin"] == "external" and a["source_ref"] == "USGS test layout"
    assert a["drivers"] == {"water_level": "WL-01", "rainfall": "RG-01"}
    listed = {x["id"]: x for x in client.get(f"{API}/assets").json()["items"]}
    assert listed[aid]["data_origin"] == "external"
    sp = client.get(f"{API}/assets/{aid}/sensors/SP-01").json()
    assert sp["data_source"] == "manual" and sp["role"] == "response"
    h = client.get(f"{API}/assets/{aid}/sensors/SP-01/health")
    assert h.status_code == 200 and h.json()["status"] in {"OK", "WATCH", "ALERT"}
    assert client.get(f"{API}/assets/{aid}/alerts").json()["events"] == []   # no ground truth


def test_import_rejects_wrong_driver_without_writing(client):
    before = client.get(f"{API}/assets").json()["total"]
    idx = pd.date_range("2024-01-01", periods=5, freq="h")
    bad = [Channel(kind="traffic_load", series=pd.Series(1.0, idx))]
    with pytest.raises(ValueError, match="does not use the traffic driver"):
        importer.import_asset("Bad", "dam", bad)
    assert client.get(f"{API}/assets").json()["total"] == before


def test_import_rolls_back_on_failure(client, monkeypatch):
    before = client.get(f"{API}/assets").json()["total"]
    channels, _ = usgs.parse(_reservoir_rdb(70))

    def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(importer, "ingest_frame", boom)
    with pytest.raises(RuntimeError):
        importer.import_asset("Half Imported", "dam", channels)
    assert client.get(f"{API}/assets").json()["total"] == before


def test_cli_dry_run(tmp_path, capsys):
    path = tmp_path / "logger.csv"
    _shm_csv(tmp_path)
    cmap = tmp_path / "map.json"
    cmap.write_text(json.dumps({"timestamp_column": "time",
                                "channels": {"SG_a": {"kind": "strain_gauge"},
                                             "T_air": {"kind": "air_temperature"}}}))
    assert cli(["csv", str(path), "--map", str(cmap), "--name", "Y", "--type", "airport",
                "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "strain_gauge" in out and "dry run" in out and "junk" in out
    assert cli(["usgs", str(FIXTURE), "--name", "Z", "--type", "lake", "--dry-run"]) == 0
