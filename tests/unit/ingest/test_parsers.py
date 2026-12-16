"""Ingestion parsers (offline fixtures): USGS RDB, wide SHM CSV, the format registry and the
CLI dry run."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from sensorsense.ingest import to_hourly, usgs, wide_csv
from sensorsense.ingest.__main__ import main as cli

FIXTURE = Path(__file__).parents[2] / "support" / "fixtures" / "usgs_iv_format_sample.rdb"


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
    with pytest.raises(ValueError, match="not in the data"):
        wide_csv.parse(path, {"timestamp_column": "time", "channels": {"nope": {"kind": "gnss"}}})
    with pytest.raises(ValueError, match="unknown sensor kind"):
        wide_csv.parse(path, {"timestamp_column": "time",
                              "channels": {"SG_a": {"kind": "warp_drive"}}})


# --------------------------------------------------------------------------- importer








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


def test_format_registry_and_cli_errors(tmp_path, capsys):
    from sensorsense.ingest import formats

    assert set(formats.FORMATS) >= {"usgs", "csv"}
    with pytest.raises(ValueError, match="unknown format"):
        formats.get("nope")
    with pytest.raises(ValueError, match="channel map"):
        formats.get("csv").parse(tmp_path / "x.csv", None)
    bad = tmp_path / "bad.rdb"
    bad.write_text("not rdb\n")
    assert cli(["usgs", str(bad), "--name", "Z", "--type", "lake", "--dry-run"]) == 2
    assert "not a USGS RDB file" in capsys.readouterr().err
