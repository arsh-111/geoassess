"""Backend test fixtures: a temporary SQLite database and the fake asset templates."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:          # makes ``tests.backend.fakes`` importable
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("SENSORSENSE_SEED_DEMO", "0")
os.environ.setdefault("SENSORSENSE_SCHEDULER", "0")

from sensorsense import db  # noqa: E402
from sensorsense.services.assets import templates  # noqa: E402
from sensorsense.services.sensors import service as sensors  # noqa: E402
from tests.integration.api import fakes  # noqa: E402

DAYS = 420          # long enough for the 365-day reference year, short enough to be fast


@pytest.fixture(scope="module")
def database(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "test.db"
    os.environ["SENSORSENSE_MODEL_DIR"] = str(path.parent / "models")
    os.environ["SENSORSENSE_REPORTS_DIR"] = str(path.parent / "reports")
    os.environ["SENSORSENSE_PHOTOS_DIR"] = str(path.parent / "photos")
    db.configure("sqlite:///" + str(path).replace("\\", "/"))
    db.init_db()
    sensors.clear_cache()
    templates.set_provider(fakes.get_template)
    os.environ["SENSORSENSE_DEMO_DAYS"] = str(DAYS)
    yield path
    templates.set_provider(None)
    sensors.clear_cache()
    db.get_engine().dispose()


@pytest.fixture(scope="module")
def client(database):
    from fastapi.testclient import TestClient

    from sensorsense.services.gateway.app import create_app

    with TestClient(create_app()) as c:
        yield c


API = "/api/v1"


def create(client, name: str, type_: str, seed: int = 1, **kw) -> dict:
    res = client.post(f"{API}/assets", json={"name": name, "type": type_, "seed": seed, **kw})
    assert res.status_code == 201, res.text
    return res.json()
