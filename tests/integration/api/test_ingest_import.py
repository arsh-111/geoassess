"""Importer into the database: external asset created, invalid channels rejected without
writing, rollback on failure."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from sensorsense.ingest import Channel, importer, usgs

from .conftest import API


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


def test_add_channels_into_existing_asset_and_rollback(client, monkeypatch):
    channels, _ = usgs.parse(_reservoir_rdb(70))
    aid = importer.import_asset("Grows", "dam", channels)["asset_id"]
    idx = pd.date_range("2024-01-01", periods=70 * 24, freq="h")
    extra = [Channel(kind="piezometer", series=pd.Series(100.0, idx), code="PZ-01",
                     position=(1.0, 2.0, 3.0))]
    out = importer.add_channels(aid, extra)
    assert out["sensors"] == {"PZ-01": 70 * 24}
    codes = {x["code"] for x in client.get(f"{API}/assets/{aid}/sensors").json()}
    assert {"WL-01", "RG-01", "SP-01", "PZ-01"} <= codes
    with pytest.raises(ValueError, match="already has driver"):    # one series per driver kind
        importer.add_channels(aid, [Channel(kind="water_level", series=pd.Series(1.0, idx))])

    def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(importer, "ingest_frame", boom)
    with pytest.raises(RuntimeError):
        importer.add_channels(aid, [Channel(kind="piezometer", series=pd.Series(1.0, idx),
                                            code="PZ-02")])
    after = {x["code"] for x in client.get(f"{API}/assets/{aid}/sensors").json()}
    assert after == codes                                           # PZ-02 rolled back
