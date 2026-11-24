"""Migration, bulk IO and idempotent demo seeding."""

from __future__ import annotations

import numpy as np
from sqlalchemy import inspect

from sensorsense import db
from sensorsense.services.assets import service as assets
from sensorsense.services.sensors import repository as sensor_repo


def test_migration_creates_schema(database):
    names = set(inspect(db.get_engine()).get_table_names())
    assert {"asset", "sensor", "reading", "bim_model", "ground_truth_event", "meta",
            "alembic_version"} <= names
    with db.get_engine().connect() as c:
        assert c.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert c.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"


def test_bulk_insert_upsert_and_load(database):
    from sensorsense.db.models import Asset, Sensor

    with db.session_scope() as s:
        s.add(Asset(id="io-test", name="IO", type="dam", lon=0, lat=0, height=0,
                    datum_level=0, description=""))
        s.flush()
        sensor = Sensor(asset_id="io-test", code="PZ-01", kind="piezometer", unit="kPa",
                        role="response", drivers=[])
        s.add(sensor)
        s.flush()
        ts = np.arange(1000, dtype=np.int64) * 3600
        assert sensor_repo.bulk_insert(s, sensor.id, ts, np.ones(1000)) == 1000
        assert sensor_repo.upsert(s, sensor.id, ts[-2:] + 3600, np.array([5.0, 6.0])) == (1, 1)
        loaded_ts, values = sensor_repo.load(s, [sensor.id])[sensor.id]
        assert len(loaded_ts) == 1001 and values[-1] == 6.0 and values[-2] == 5.0
        assert sensor_repo.time_range(s, "io-test") == (0, 1000 * 3600)
    assets.delete_asset("io-test")


def test_seeding_is_idempotent(database, monkeypatch):
    monkeypatch.setattr(assets, "DEMO_ASSETS", [
        {"id": "demo-a", "name": "Demo A", "type": "lake", "seed": 1},
        {"id": "demo-b", "name": "Demo B", "type": "airport", "seed": 2}])
    created = assets.seed_demo_assets(warm=False)
    assert created == ["demo-a", "demo-b"]
    assert assets.seed_demo_assets(warm=False) == []          # marker set
    assets.delete_asset("demo-a")
    assert assets.seed_demo_assets(warm=False) == []          # deleted stays deleted
    assert assets.exists("demo-b") and not assets.exists("demo-a")
    assets.delete_asset("demo-b")
