"""InSAR layer through the CLI import and the API: replace, list, point detail with the nearest
instruments, delete, cascade with the asset."""

from __future__ import annotations

import pandas as pd
import pytest

from sensorsense.ingest.__main__ import main as cli

from .conftest import API, create


@pytest.fixture(scope="module")
def site(client):
    return create(client, "InSAR Dam", "dam", seed=5)


def _egms(tmp_path, lat, lon, n=3):
    dates = pd.date_range("2020-01-01", periods=10, freq="6D").strftime("%Y%m%d")
    rows = [{"pid": f"Q{i}", "latitude": lat + 0.0005 * i, "longitude": lon,
             "mean_velocity": -2.0 * i, "temporal_coherence": 0.8,
             **{d: -0.1 * i * k for k, d in enumerate(dates)}} for i in range(n)]
    f = tmp_path / "egms.csv"
    pd.DataFrame(rows).to_csv(f, index=False)
    return f


def test_insar_import_list_detail_delete(client, site, tmp_path, capsys):
    aid = site["id"]
    loc = site["location"]
    f = _egms(tmp_path, loc["latitude"], loc["longitude"])
    assert client.get(f"{API}/assets/{aid}/insar").json()["points"] == []
    assert cli(["egms", str(f), "--into", aid, "--dry-run"]) == 0
    assert client.get(f"{API}/assets/{aid}/insar").json()["points"] == []
    assert cli(["egms", str(f), "--into", aid, "--product", "test ortho U"]) == 0
    assert "3 points" in capsys.readouterr().out
    layer = client.get(f"{API}/assets/{aid}/insar").json()
    assert layer["product"] == "test ortho U" and len(layer["points"]) == 3
    assert "Copernicus Sentinel" in layer["source_ref"]
    q1 = next(p for p in layer["points"] if p["pid"] == "Q1")
    assert q1["mean_velocity"] == -2.0 and q1["n_epochs"] == 10
    assert q1["position"]["north"] == pytest.approx(55.6, abs=0.5)
    d = client.get(f"{API}/assets/{aid}/insar/Q2").json()
    assert d["series"][-1]["value"] == pytest.approx(-1.8)
    assert len(d["nearest_instruments"]) == 5
    dist = [x["distance_m"] for x in d["nearest_instruments"]]
    assert dist == sorted(dist)
    # re-import replaces; unknown point / asset are 404
    assert cli(["egms", str(_egms(tmp_path, loc["latitude"], loc["longitude"], 2)),
                "--into", aid]) == 0
    assert len(client.get(f"{API}/assets/{aid}/insar").json()["points"]) == 2
    assert client.get(f"{API}/assets/{aid}/insar/Q9").status_code == 404
    assert client.get(f"{API}/assets/nope/insar").status_code == 404
    from sensorsense.assistant import tools
    r = tools.run_tool("insar_points", {"asset_id": aid})
    assert r["points"] == 2 and r["fastest"][0]["pid"] == "Q1"
    assert r["fastest"][0]["nearest_instrument"]["distance_m"] >= 0
    assert client.delete(f"{API}/assets/{aid}/insar").status_code == 204
    assert client.get(f"{API}/assets/{aid}/insar").json()["points"] == []
    events = client.get(f"{API}/assets/{aid}/audit").json()["items"]
    assert {"insar.import", "insar.delete"} <= {e["action"] for e in events}


def test_insar_errors_and_cascade(client, tmp_path, capsys):
    other = create(client, "InSAR Gone", "dam", seed=6)
    loc = other["location"]
    assert cli(["egms", str(_egms(tmp_path, loc["latitude"] + 1, loc["longitude"])),
                "--into", other["id"]]) == 2
    assert "no EGMS point within" in capsys.readouterr().err
    assert cli(["egms", str(_egms(tmp_path, loc["latitude"], loc["longitude"])), "--into",
                "missing-asset"]) == 2
    with pytest.raises(SystemExit):
        cli(["egms", str(tmp_path / "x.csv")])                    # needs --into
    assert cli(["egms", str(_egms(tmp_path, loc["latitude"], loc["longitude"])), "--into",
                other["id"]]) == 0
    assert client.delete(f"{API}/assets/{other['id']}").status_code == 204
    from sqlalchemy import func, select

    from sensorsense.db import session_scope
    from sensorsense.db.models import InsarPointRow
    with session_scope() as session:
        n = session.scalar(select(func.count()).select_from(InsarPointRow)
                           .where(InsarPointRow.asset_id == other["id"]))
    assert n == 0
