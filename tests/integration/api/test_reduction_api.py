"""v0.6 Phase 1 reduction layer (backend): migration 0007, raw / manual / profile ingest,
calibrations, layered readings with provenance and gap mask, inclinometer profiles, seeding of
the new GeneratedAsset fields, data-version and model-store invalidation."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
import sqlalchemy as sa

from sensorsense import db
from sensorsense.services.assets import service as assets
from sensorsense.services.assets import templates
from sensorsense.services.sensors import service as sensors
from tests.integration.api import fakes

from .conftest import API, create

S = f"{API}/assets/{{a}}/sensors/{{c}}"
POS = {"east": 1.0, "north": -20.0, "up": -5.0}


def url(a: str, c: str, tail: str = "") -> str:
    return S.format(a=a, c=c) + tail


@pytest.fixture(scope="module")
def dam(client):
    """A fake dam with BP-01, VW-01, IP-01 and manual PZ-02 readings (seeded extras)."""
    templates.set_provider(fakes.get_reduction_template)
    try:
        body = create(client, "Reduction Dam", "dam", seed=3)
    finally:
        templates.set_provider(fakes.get_template)
    return body["id"]


def _problem(res, status: int) -> dict:
    assert res.status_code == status, res.text
    assert res.headers["content-type"].startswith("application/problem+json")
    body = res.json()
    assert body["status"] == status and body["title"] and body["detail"]
    return body


def _raw_rows(table: str, asset_id: str, code: str) -> list[tuple]:
    with db.session_scope() as session:
        sid = session.execute(sa.text("select id from sensor where asset_id=:a and code=:c"),
                              {"a": asset_id, "c": code}).scalar()
        return [tuple(r) for r in session.execute(
            sa.text(f"select * from {table} where sensor_id=:s order by 2"), {"s": sid})]


# =========================================================================== migration
def test_migration_0007_upgrade_and_downgrade_on_a_0006_database(tmp_path):
    from alembic import command

    from .test_verdicts import _alembic, _engine, migration_head

    new = {"profile_survey", "raw_unit_reading", "calibration", "reading_meta"}
    eng = _engine(tmp_path / "v6.db")
    try:
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "0006")
            conn.execute(sa.text("insert into asset (id, name, type, lon, lat, height, "
                                 "datum_level, description, data_version, created_at, "
                                 "updated_at) values ('a', 'A', 'dam', 0, 0, 0, 0, '', 1, "
                                 "'2026-01-01', '2026-01-01')"))
            conn.execute(sa.text("insert into sensor (asset_id, code, kind, unit, role, "
                                 "description, east, north, up, zone, drivers, data_source, "
                                 "created_at) values ('a', 'VW-01', 'vw_piezometer', 'kPa', "
                                 "'response', '', 0, 0, 0, '', '[]', 'manual', '2026-01-01')"))
        assert not new & set(sa.inspect(eng).get_table_names())
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "0007")
        assert new <= set(sa.inspect(eng).get_table_names())
        cols = {c["name"] for c in sa.inspect(eng).get_columns("raw_unit_reading")}
        assert {"sensor_id", "ts", "digits", "frequency_hz", "temperature_c", "manual"} <= cols
        with eng.begin() as conn:
            conn.execute(sa.text("insert into raw_unit_reading (sensor_id, ts, digits) "
                                 "values (1, 100, 8000.5)"))
            assert conn.execute(sa.text("select manual from raw_unit_reading")).scalar() in (
                0, False)
        with eng.begin() as conn:
            command.downgrade(_alembic(conn), "0006")
        assert not new & set(sa.inspect(eng).get_table_names())
        assert "sensor" in sa.inspect(eng).get_table_names()       # existing data kept
        with eng.begin() as conn:
            command.upgrade(_alembic(conn), "head")
            assert conn.execute(sa.text("select version_num from alembic_version")).scalar() \
                == migration_head()
    finally:
        eng.dispose()


# =========================================================================== catalogue / shape
def test_sensor_kinds_and_sensors_carry_data_type(client, dam):
    kinds = {k["kind"]: k for k in client.get(f"{API}/sensor-kinds").json()}
    assert kinds["inclinometer_profile"]["data_type"] == "profile"
    assert kinds["vw_piezometer"]["data_type"] == "vibrating_wire"
    assert kinds["piezometer"]["data_type"] == "scalar"
    listed = {s["code"]: s for s in client.get(f"{API}/assets/{dam}/sensors").json()}
    assert listed["IP-01"]["data_type"] == "profile"
    assert listed["VW-01"]["data_type"] == "vibrating_wire"
    assert listed["PZ-01"]["data_type"] == "scalar"
    # raw-unit instruments report their latest *reduced* value (kPa, not digits)
    assert listed["VW-01"]["latest_value"] is not None
    assert 0 < listed["VW-01"]["latest_value"] < 200


# =========================================================================== seeding
def test_seeding_loads_the_new_generated_asset_fields(dam):
    from .conftest import DAYS

    assert len(_raw_rows("raw_unit_reading", dam, "VW-01")) == DAYS * 24
    surveys = _raw_rows("profile_survey", dam, "IP-01")
    assert len(surveys) >= 10
    assert len(_raw_rows("calibration", dam, "VW-01")) == 2
    meta = _raw_rows("reading_meta", dam, "PZ-02")
    assert [m[2] for m in meta] == ["JS", "TO", "TO"]


def test_seeded_accessor_equals_from_generated(dam):
    """The service accessor (DB -> reduction) and AssetData.from_generated agree exactly."""
    from sensorsense.analytics.accessor import AssetData

    from .conftest import DAYS

    gen = fakes.get_reduction_template("dam").generate("Reduction Dam", None, 3, days=DAYS)
    ref = AssetData.from_generated(gen)
    ad = sensors.load_asset_data(dam)
    assert set(ad.sensors) == set(ref.sensors)
    for code in ref.sensors:
        a, b = ad.get_series(code), ref.get_series(code)
        assert len(a) == len(b), code
        assert np.array_equal(a["timestamp"].to_numpy(), b["timestamp"].to_numpy()), code
        np.testing.assert_allclose(a["value"].to_numpy(), b["value"].to_numpy(),
                                   rtol=0, atol=1e-9, err_msg=code)
    assert [c["timestamp"] for c in ad.known_changes("VW-01")] == \
        [c["timestamp"] for c in ref.known_changes("VW-01")]
    assert ad.known_changes("VW-01")         # certificate boundary / probe swap


# =========================================================================== readings layers
def test_scalar_without_calibration_reduced_equals_raw_identity(client, dam):
    raw = client.get(url(dam, "PZ-01", "/readings"), params={"layer": "raw"}).json()
    red = client.get(url(dam, "PZ-01", "/readings"), params={"layer": "reduced"}).json()
    assert raw["layer"] == "raw" and red["layer"] == "reduced"
    assert raw["provenance"]["layer"] == "raw" and raw["provenance"]["method"] == "stored"
    assert red["provenance"]["method"] == "identity" and red["provenance"]["version"]
    assert raw["timestamps"] == red["timestamps"]
    assert raw["values"] == red["values"]
    assert len(red["gap_mask"]) == len(red["values"]) and not any(red["gap_mask"])
    assert red["expected"] is None or len(red["expected"]) == len(red["values"])
    # default layer is reduced
    dflt = client.get(url(dam, "PZ-01", "/readings")).json()
    assert dflt["layer"] == "reduced" and dflt["values"] == red["values"]


def test_vibrating_wire_layers(client, dam):
    raw = client.get(url(dam, "VW-01", "/readings"), params={"layer": "raw", "freq": "h"})
    red = client.get(url(dam, "VW-01", "/readings"), params={"layer": "reduced", "freq": "h"})
    raw, red = raw.json(), red.json()
    assert raw["unit"] == "digits" and red["unit"] == "kPa"
    assert red["provenance"]["method"].startswith("vw_linear")
    assert any("cal-" in i for i in red["provenance"]["inputs"])
    # hand check: P = G * (R - R0) with the certificate valid at each reading (probe swap)
    r = np.array(raw["values"][:5], float)
    np.testing.assert_allclose(red["values"][:5], fakes.VW_G * (r - fakes.VW_R0), atol=1e-3)
    r = np.array(raw["values"][-5:], float)
    np.testing.assert_allclose(red["values"][-5:], fakes.VW_G * (r - fakes.VW_R0_NEW),
                               atol=1e-3)
    assert any("known instrument change" in n for n in red["provenance"]["notes"])


def test_profile_raw_layer_is_422_and_reduced_has_gaps(client, dam):
    body = _problem(client.get(url(dam, "IP-01", "/readings"), params={"layer": "raw"}), 422)
    assert "profile" in body["detail"]
    red = client.get(url(dam, "IP-01", "/readings")).json()
    assert red["provenance"]["method"].startswith("inclinometer_traversing")
    assert any(red["gap_mask"])                       # monthly surveys, daily bins
    assert all(v is None for v, g in zip(red["values"], red["gap_mask"], strict=True) if g)


def test_readings_bad_layer_and_unknowns(client, dam):
    _problem(client.get(url(dam, "PZ-01", "/readings"), params={"layer": "cooked"}), 422)
    _problem(client.get(url(dam, "ZZ-99", "/readings")), 404)
    _problem(client.get(url("nope-asset", "PZ-01", "/readings")), 404)


# =========================================================================== profile
def test_get_profile_shape_and_shear_zone(client, dam):
    res = client.get(url(dam, "IP-01", "/profile"), params={"max_surveys": 4})
    assert res.status_code == 200, res.text
    p = res.json()
    assert p["sensor_code"] == "IP-01" and p["interval_m"] == pytest.approx(0.5)
    assert p["depths"] == fakes.IP_DEPTHS
    assert 1 <= len(p["surveys"]) <= 4
    sv = p["surveys"][-1]
    n = len(p["depths"])
    for key in ("checksum_a", "checksum_b", "incremental_a", "incremental_b", "cumulative_a",
                "cumulative_b", "resultant", "azimuth_deg"):
        assert len(sv[key]) == n, key
    assert p["shear_zone"] is not None
    assert abs(p["shear_zone"]["depth_m"] - fakes.SHEAR_DEPTH) <= p["interval_m"]
    assert p["provenance"]["layer"] == "reduced" and p["provenance"]["version"]
    # window and thinning
    all_ = client.get(url(dam, "IP-01", "/profile"), params={"max_surveys": 500}).json()
    assert len(all_["surveys"]) > 4
    last = all_["surveys"][-1]["timestamp"]
    one = client.get(url(dam, "IP-01", "/profile"), params={"start": last}).json()
    assert [s["timestamp"] for s in one["surveys"]] == [last]


def test_profile_errors(client, dam):
    _problem(client.get(url(dam, "PZ-01", "/profile")), 422)          # not a profile sensor
    _problem(client.get(url(dam, "IP-99", "/profile")), 404)
    _problem(client.get(url(dam, "IP-01", "/profile"), params={"max_surveys": 0}), 422)
    _problem(client.get(url(dam, "IP-01", "/profile"),
                        params={"start": "2001-01-01", "end": "2001-02-01"}), 422)
    res = client.post(f"{API}/assets/{dam}/sensors",
                      json={"kind": "inclinometer_profile", "code": "IP-02",
                            "data_source": "manual", "position": POS})
    assert res.status_code == 201, res.text
    _problem(client.get(url(dam, "IP-02", "/profile")), 422)          # no surveys yet


# =========================================================================== ingest
def _survey(ts: str, k: int, **over) -> dict:
    sv = fakes.profile_survey(ts, k)
    sv["timestamp"] = pd.Timestamp(ts).isoformat() + "Z"
    sv.update(over)
    return sv


def test_ingest_profile_validation_and_upsert(client, dam):
    u = url(dam, "IP-02", "/readings/profile")
    bad_len = _survey("2026-01-01", 0, a180=[1.0, 2.0])
    body = _problem(client.post(u, json={"surveys": [bad_len]}), 422)
    assert "a180" in body["detail"]
    bad_order = _survey("2026-01-01", 0)
    bad_order["depths"] = list(reversed(bad_order["depths"]))
    assert "ascending" in _problem(client.post(u, json={"surveys": [bad_order]}), 422)["detail"]
    _problem(client.post(u, json={"surveys": []}), 422)                 # pydantic -> problem
    _problem(client.post(url(dam, "PZ-01", "/readings/profile"),
                         json={"surveys": [_survey("2026-01-01", 0)]}), 422)
    _problem(client.post(url(dam, "IP-99", "/readings/profile"),
                         json={"surveys": [_survey("2026-01-01", 0)]}), 404)
    v0 = assets.version(dam)
    res = client.post(u, json={"surveys": [_survey("2026-01-01", 0), _survey("2026-02-01", 2)]})
    assert res.json() == {"inserted": 2, "updated": 0}
    assert assets.version(dam) > v0
    res = client.post(u, json={"surveys": [_survey("2026-02-01", 3)]})
    assert res.json() == {"inserted": 0, "updated": 1}
    p = client.get(url(dam, "IP-02", "/profile")).json()
    assert len(p["surveys"]) == 2


def test_ingest_raw_units(client, dam):
    res = client.post(f"{API}/assets/{dam}/sensors", json={"kind": "vw_piezometer", "code": "VW-02",
                                          "data_source": "manual", "position": POS})
    assert res.status_code == 201, res.text
    u = url(dam, "VW-02", "/readings/raw")
    _problem(client.post(u, json={"readings": [{"timestamp": "2026-01-01T00:00:00Z"}]}), 422)
    _problem(client.post(u, json={"readings": [{"timestamp": "2026-01-01T00:00:00Z",
                                                "digits": -5}]}), 422)
    _problem(client.post(url(dam, "PZ-01", "/readings/raw"),
                         json={"readings": [{"timestamp": "2026-01-01T00:00:00Z",
                                             "digits": 9000}]}), 422)
    _problem(client.post(url(dam, "VW-99", "/readings/raw"),
                         json={"readings": [{"timestamp": "2026-01-01T00:00:00Z",
                                             "digits": 9000}]}), 404)
    rows = [{"timestamp": f"2026-01-01T{h:02d}:00:00Z", "frequency_hz": 3000.0,
             "temperature_c": 12.0, "reader_id": "JS", "manual": h == 0} for h in range(6)]
    assert client.post(u, json={"readings": rows}).json() == {"inserted": 6, "updated": 0}
    assert client.post(u, json={"readings": rows[:1]}).json() == {"inserted": 0, "updated": 1}
    raw = client.get(url(dam, "VW-02", "/readings"), params={"layer": "raw", "freq": "h"}).json()
    assert raw["values"][0] == pytest.approx(9000.0)                 # f^2 / 1000
    # engineering values via POST /readings are refused for raw-unit instruments
    _problem(client.post(url(dam, "VW-02", "/readings"),
                         json={"readings": [{"timestamp": "2026-01-01T00:00:00Z",
                                             "value": 1.0}]}), 422)
    # no certificate yet: reduced is empty (no calibration -> no value), not an error
    red = client.get(url(dam, "VW-02", "/readings"), params={"freq": "h"}).json()
    assert all(v is None for v in red["values"])


def test_ingest_manual(client, dam):
    u = url(dam, "SW-01", "/readings/manual")
    _problem(client.post(u, json={"readings": [{"timestamp": "2026-01-01T00:00:00Z",
                                                "value": 1.0}]}), 422)     # reader_id missing
    _problem(client.post(url(dam, "VW-01", "/readings/manual"),
                         json={"readings": [{"timestamp": "2026-01-01T00:00:00Z", "value": 1,
                                             "reader_id": "JS"}]}), 422)
    res = client.post(u, json={"readings": [
        {"timestamp": "2026-05-05T10:13:00Z", "value": 12.5, "reader_id": "JS",
         "probe_serial": "D-9", "notes": "hand dip"}]})
    assert res.json() == {"inserted": 1, "updated": 0}
    meta = _raw_rows("reading_meta", dam, "SW-01")
    assert meta[-1][2:] == ("JS", "D-9", "hand dip")


# =========================================================================== calibrations
def test_calibrations_crud_and_conflicts(client, dam):
    u = url(dam, "VW-02", "/calibrations")
    assert client.get(u).json() == []
    _problem(client.get(url(dam, "VW-99", "/calibrations")), 404)
    base = {"serial": "S1", "method": "linear", "coefficients": [-0.2], "zero_reading": 9100,
            "valid_from": "2025-01-01T00:00:00Z", "source": "cert 1"}
    _problem(client.post(u, json={**base, "coefficients": [1, 2]}), 422)
    _problem(client.post(u, json={**base, "zero_reading": None}), 422)
    _problem(client.post(u, json={**base, "method": "polynomial"}), 422)
    _problem(client.post(u, json={**base, "valid_to": "2024-01-01T00:00:00Z"}), 422)
    _problem(client.post(u, json={**base, "thermal_factor": 0.1}), 422)
    v0 = assets.version(dam)
    res = client.post(u, json=base)
    assert res.status_code == 201, res.text
    c1 = res.json()
    assert c1["id"].startswith("cal-") and c1["sensor_code"] == "VW-02" and c1["created_at"]
    assert assets.version(dam) > v0
    # reduced values now exist: P = G * (R - R0) = -0.2 * (9000 - 9100) = 20 kPa
    red = client.get(url(dam, "VW-02", "/readings"), params={"freq": "h"}).json()
    assert red["values"][0] == pytest.approx(20.0)
    # an earlier certificate overlapping the open-ended one -> 409
    _problem(client.post(u, json={**base, "serial": "S0",
                                  "valid_from": "2024-06-01T00:00:00Z"}), 409)
    # a replacement certificate closes the open-ended one at its valid_from
    res = client.post(u, json={**base, "serial": "S2", "zero_reading": 9050,
                               "valid_from": "2026-01-01T03:00:00Z"})
    assert res.status_code == 201, res.text
    cals = client.get(u).json()
    assert [c["serial"] for c in cals] == ["S1", "S2"]
    assert cals[0]["valid_to"].startswith("2026-01-01T03:00:00")
    # overlapping inside a closed window -> 409
    _problem(client.post(u, json={**base, "serial": "S3", "valid_from": "2025-06-01T00:00:00Z",
                                  "valid_to": "2025-07-01T00:00:00Z"}), 409)
    red = client.get(url(dam, "VW-02", "/readings"), params={"freq": "h"}).json()
    assert red["values"][0] == pytest.approx(20.0)                    # cert S1
    assert red["values"][3] == pytest.approx(-0.2 * (9000 - 9050))   # cert S2
    assert any("known instrument change" in n for n in red["provenance"]["notes"])


def test_barometer_needed_by_unvented_gauge_cannot_be_deleted(client, dam):
    u = url(dam, "VW-02", "/calibrations")
    res = client.post(u, json={"serial": "S9", "method": "linear", "coefficients": [-0.2],
                               "zero_reading": 9000, "zero_barometric_kpa": 100.0,
                               "valid_from": "2027-01-01T00:00:00Z"})
    assert res.status_code == 201, res.text
    body = _problem(client.delete(url(dam, "BP-01")), 409)
    assert "VW-02" in body["detail"]


# =========================================================================== raw immutability
def test_raw_rows_never_modified_by_reduction(client, dam):
    tables = ("raw_unit_reading", "profile_survey", "reading_meta", "calibration")
    codes = {"raw_unit_reading": "VW-01", "profile_survey": "IP-01", "reading_meta": "PZ-02",
             "calibration": "VW-01"}
    before = {t: _raw_rows(t, dam, codes[t]) for t in tables}
    readings_before = _raw_rows("reading", dam, "PZ-02")
    sensors.forget(dam)
    for code in ("VW-01", "IP-01", "PZ-02"):
        client.get(url(dam, code, "/readings"))
    client.get(url(dam, "IP-01", "/profile"))
    client.get(f"{API}/assets/{dam}/sensors")
    assert {t: _raw_rows(t, dam, codes[t]) for t in tables} == before
    assert _raw_rows("reading", dam, "PZ-02") == readings_before


# =========================================================================== invalidation
def test_calibration_change_invalidates_training_window_fingerprint(client, dam):
    """Model-store validity: the training-window data fingerprint hashes the *reduced* series,
    so a certificate change inside the window invalidates; raw rows after it do not."""
    from sensorsense.modelstore.fingerprints import data_fingerprint

    res = client.post(f"{API}/assets/{dam}/sensors", json={"kind": "vw_piezometer", "code": "VW-03",
                                          "data_source": "manual", "position": POS})
    assert res.status_code == 201, res.text
    rows = [{"timestamp": f"2026-03-{d:02d}T00:00:00Z", "digits": 9000.0 - 10 * d}
            for d in range(1, 21)]
    client.post(url(dam, "VW-03", "/readings/raw"), json={"readings": rows})
    cal = {"serial": "C1", "method": "linear", "coefficients": [-0.1], "zero_reading": 9000,
           "valid_from": "2026-01-01T00:00:00Z", "source": "c1"}
    assert client.post(url(dam, "VW-03", "/calibrations"), json=cal).status_code == 201
    window = ("2026-03-01", "2026-03-10")

    def fp() -> str:
        return data_fingerprint(sensors.load_asset_data(dam), ["VW-03"], *window)

    v1, f1 = assets.version(dam), fp()
    # new raw rows after the window: version bumps, window fingerprint unchanged
    client.post(url(dam, "VW-03", "/readings/raw"),
                json={"readings": [{"timestamp": "2026-04-01T00:00:00Z", "digits": 8700.0}]})
    assert assets.version(dam) > v1
    assert fp() == f1
    # a replacement certificate starting inside the window changes reduced values there
    v2 = assets.version(dam)
    assert client.post(url(dam, "VW-03", "/calibrations"),
                       json={**cal, "serial": "C2", "zero_reading": 9010,
                             "valid_from": "2026-03-05T00:00:00Z"}).status_code == 201
    assert assets.version(dam) > v2
    assert fp() != f1
    # a certificate starting after the window leaves the fingerprint alone
    f3 = fp()
    assert client.post(url(dam, "VW-03", "/calibrations"),
                       json={**cal, "serial": "C3", "zero_reading": 9020,
                             "valid_from": "2026-03-15T00:00:00Z"}).status_code == 201
    assert fp() == f3


def test_delete_sensor_cascades_raw_tables(client, dam):
    assert _raw_rows("raw_unit_reading", dam, "VW-03")
    with db.session_scope() as session:
        sid = session.execute(sa.text("select id from sensor where asset_id=:a and code='VW-03'"),
                              {"a": dam}).scalar()
    assert client.delete(url(dam, "VW-03")).status_code == 204
    with db.session_scope() as session:
        for t in ("raw_unit_reading", "calibration"):
            n = session.execute(sa.text(f"select count(*) from {t} where sensor_id=:s"),
                                {"s": sid}).scalar()
            assert n == 0, t


def test_list_manual_service_returns_audit_fields(dam):
    from sensorsense.services.sensors import raw_service

    rows = raw_service.list_manual(dam, "PZ-02")
    assert [r.reader_id for r in rows] == ["JS", "TO", "TO"]
    assert [r.probe_serial for r in rows] == ["DIP-1", "DIP-1", "DIP-2"]
    assert rows[1].notes == "wet" and rows[0].value == pytest.approx(61.0)
