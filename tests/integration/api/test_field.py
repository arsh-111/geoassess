"""Field workflow through the API: invalid-reading flags (raw kept, analytics exclude them,
audited, reversible) and inspections with validated photos."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from sensorsense.db import session_scope
from sensorsense.db.models import Reading, Sensor
from sensorsense.services.sensors import service as sensors

from .conftest import API, create

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


@pytest.fixture(scope="module")
def dam(client):
    return create(client, "Field Dam", "dam", seed=12)


def _raw_count(aid: str, code: str) -> int:
    with session_scope() as session:
        sid = session.scalar(select(Sensor.id).where(Sensor.asset_id == aid,
                                                     Sensor.code == code))
        return session.scalar(select(func.count()).select_from(Reading)
                              .where(Reading.sensor_id == sid))


def test_flag_and_unflag_readings(client, dam):
    aid = dam["id"]
    url = f"{API}/assets/{aid}/sensors/PZ-01/reading-flags"
    ad = sensors.load_asset_data(aid)
    ts = ad.get_series("PZ-01")["timestamp"]
    picks = [t.isoformat() for t in ts.iloc[[10, 11]]]
    raw, n = _raw_count(aid, "PZ-01"), len(ts)
    body = {"timestamps": [*picks, "2001-01-01T00:00:00Z"], "reason": "logger reboot",
            "by": "field tech"}
    r = client.post(url, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["changed"] == 2 and len(r.json()["unknown"]) == 1
    assert client.post(url, json=body).json()["changed"] == 0          # idempotent
    flags = client.get(url).json()
    assert [f["reason"] for f in flags] == ["logger reboot"] * 2
    assert _raw_count(aid, "PZ-01") == raw                             # raw data untouched
    assert len(sensors.load_asset_data(aid).get_series("PZ-01")) == n - 2
    audit = client.get(f"{API}/assets/{aid}/audit").json()
    assert any(e["action"] == "reading.flag" for e in audit["items"])

    r = client.post(url + "/clear", json={**body, "reason": "checked: valid"})
    assert r.json()["changed"] == 2
    assert client.get(url).json() == []
    assert len(sensors.load_asset_data(aid).get_series("PZ-01")) == n
    assert client.post(url, json={**body, "reason": "x"}).status_code == 422   # reason too short
    assert client.get(f"{API}/assets/{aid}/sensors/NO-1/reading-flags").status_code == 404


def test_inspection_with_photos(client, dam):
    aid = dam["id"]
    url = f"{API}/assets/{aid}/inspections"
    r = client.post(url, json={"sensor_code": "pz-01", "condition": "concern",
                               "note": "wet patch at the toe", "inspector": "A. Field"})
    assert r.status_code == 201, r.text
    ins = r.json()
    assert ins["sensor_code"] == "PZ-01" and ins["photos"] == []
    assert client.post(url, json={"sensor_code": "XX-9", "condition": "ok",
                                  "inspector": "A"}).status_code == 404
    assert client.post(url, json={"condition": "fine", "inspector": "A"}).status_code == 422

    purl = f"{url}/{ins['id']}/photos"
    ok = client.post(purl, files={"file": ("p.png", PNG, "image/png")})
    assert ok.status_code == 201, ok.text
    assert ok.json()["content_type"] == "image/png"
    # the declared type is not trusted: a JPEG declared as PNG is stored as JPEG
    assert client.post(purl, files={"file": ("x.png", JPEG, "image/png")}).json()[
        "content_type"] == "image/jpeg"
    assert client.post(purl, files={"file": ("a.html", b"<html>", "image/png")}
                       ).status_code == 415
    assert client.post(f"{url}/in-nope/photos",
                       files={"file": ("p.png", PNG, "image/png")}).status_code == 404

    listed = client.get(url).json()
    assert len(listed[0]["photos"]) == 2
    pid = ok.json()["id"]
    img = client.get(f"{purl}/{pid}")
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    assert img.content == PNG
    assert client.get(f"{purl}/ph-nope").status_code == 404


def test_photo_size_limit(client, dam, monkeypatch):
    monkeypatch.setenv("SENSORSENSE_PHOTO_MAX_MB", "0.0001")         # ~100 bytes
    aid = dam["id"]
    ins = client.post(f"{API}/assets/{aid}/inspections",
                      json={"condition": "ok", "inspector": "B"}).json()
    big = client.post(f"{API}/assets/{aid}/inspections/{ins['id']}/photos",
                      files={"file": ("p.png", PNG + b"\x00" * 500, "image/png")})
    assert big.status_code == 413
