"""Database access for the sensors service: sensor and reading tables.

Readings are written in bulk: on SQLite through the DBAPI ``executemany`` (no per-row ORM
work), elsewhere through chunked ``insert().values``. Upserts use ``ON CONFLICT`` (SQLite and
PostgreSQL both support it).
"""

from __future__ import annotations

from collections.abc import Iterable

import numpy as np
from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from ...db.models import Reading, Sensor

CHUNK = 20_000


def list_sensors(session: Session, asset_id: str) -> list[Sensor]:
    return list(session.scalars(select(Sensor).where(Sensor.asset_id == asset_id)
                                .order_by(Sensor.code)))


def get(session: Session, asset_id: str, code: str) -> Sensor | None:
    return session.scalars(select(Sensor).where(Sensor.asset_id == asset_id,
                                                Sensor.code == code)).first()


def codes(session: Session, asset_id: str) -> set[str]:
    return set(session.scalars(select(Sensor.code).where(Sensor.asset_id == asset_id)))


def count(session: Session, asset_id: str) -> int:
    return int(session.scalar(select(func.count()).select_from(Sensor)
                              .where(Sensor.asset_id == asset_id)) or 0)


def counts_by_asset(session: Session) -> dict[str, int]:
    rows = session.execute(select(Sensor.asset_id, func.count()).group_by(Sensor.asset_id))
    return {a: int(n) for a, n in rows}


def add(session: Session, sensor: Sensor) -> Sensor:
    session.add(sensor)
    session.flush()
    return sensor


def add_all(session: Session, sensors: Iterable[Sensor]) -> None:
    session.add_all(list(sensors))
    session.flush()


def delete_sensor(session: Session, sensor: Sensor) -> None:
    session.execute(delete(Reading).where(Reading.sensor_id == sensor.id))
    session.delete(sensor)
    session.flush()


# --------------------------------------------------------------------------- readings
def _placeholder(session: Session) -> str:
    return "?" if session.get_bind().dialect.paramstyle == "qmark" else "%s"


def _cursor(session: Session):
    """Raw DBAPI cursor on the session's connection (same transaction). Used for bulk reads
    and writes, where per-row SQLAlchemy result/parameter processing dominates otherwise."""
    return session.connection().connection.cursor()


def bulk_insert(session: Session, sensor_id: int, ts: np.ndarray, values: np.ndarray) -> int:
    """Insert readings for a sensor known to have none in this range (fast path)."""
    ts = np.asarray(ts, dtype=np.int64)
    values = np.asarray(values, dtype=float)
    if not len(ts):
        return 0
    conn = session.connection()
    if conn.dialect.name == "sqlite":
        rows = list(zip([sensor_id] * len(ts), ts.tolist(), values.tolist(), strict=True))
        cur = _cursor(session)
        try:
            cur.executemany("INSERT INTO reading (sensor_id, ts, value) VALUES (?, ?, ?)", rows)
        finally:
            cur.close()
    else:
        for i in range(0, len(ts), CHUNK):
            chunk = [{"sensor_id": sensor_id, "ts": int(t), "value": float(v)}
                     for t, v in zip(ts[i:i + CHUNK], values[i:i + CHUNK], strict=True)]
            conn.execute(insert(Reading), chunk)
    return len(ts)


def upsert(session: Session, sensor_id: int, ts: np.ndarray,
           values: np.ndarray) -> tuple[int, int]:
    """Insert or update; returns (inserted, updated)."""
    ts = np.asarray(ts, dtype=np.int64)
    values = np.asarray(values, dtype=float)
    if not len(ts):
        return 0, 0
    existing = set(session.scalars(select(Reading.ts).where(
        Reading.sensor_id == sensor_id, Reading.ts >= int(ts.min()),
        Reading.ts <= int(ts.max()))))
    is_update = np.fromiter((int(t) in existing for t in ts), bool, len(ts))
    p = _placeholder(session)
    sql = (f"INSERT INTO reading (sensor_id, ts, value) VALUES ({p}, {p}, {p}) "
           f"ON CONFLICT (sensor_id, ts) DO UPDATE SET value = excluded.value")
    rows = list(zip([sensor_id] * len(ts), ts.tolist(), values.tolist(), strict=True))
    cur = _cursor(session)
    try:
        cur.executemany(sql, rows)
    finally:
        cur.close()
    return int((~is_update).sum()), int(is_update.sum())


def load(session: Session, sensor_ids: list[int]) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """All readings of the given sensors, ordered by time: id -> (ts seconds, values)."""
    out: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    if not sensor_ids:
        return out
    p = _placeholder(session)
    cur = _cursor(session)
    try:
        for sid in sensor_ids:
            cur.execute(f"SELECT ts, value FROM reading WHERE sensor_id = {p} ORDER BY ts",
                        (sid,))
            rows = cur.fetchall()           # plain tuples
            if rows:
                ts, vals = zip(*rows, strict=True)
                out[sid] = (np.fromiter(ts, np.int64, len(ts)),
                            np.fromiter(vals, float, len(vals)))
            else:
                out[sid] = (np.empty(0, np.int64), np.empty(0))
    finally:
        cur.close()
    return out


def time_range(session: Session, asset_id: str) -> tuple[int | None, int | None]:
    # Correlated per-sensor MIN/MAX use the (sensor_id, ts) primary key instead of a scan.
    p = _placeholder(session)
    row = session.connection().exec_driver_sql(
        "SELECT MIN(mn), MAX(mx) FROM (SELECT "
        "(SELECT MIN(ts) FROM reading r WHERE r.sensor_id = s.id) AS mn, "
        "(SELECT MAX(ts) FROM reading r WHERE r.sensor_id = s.id) AS mx "
        f"FROM sensor s WHERE s.asset_id = {p}) t", (asset_id,)).first()
    return (row[0], row[1]) if row else (None, None)


def latest(session: Session, sensor_ids: list[int]) -> dict[int, tuple[int, float]]:
    """Latest (ts, value) per sensor."""
    out: dict[int, tuple[int, float]] = {}
    p = _placeholder(session)
    conn = session.connection()
    for sid in sensor_ids:
        row = conn.exec_driver_sql(
            f"SELECT ts, value FROM reading WHERE sensor_id = {p} ORDER BY ts DESC LIMIT 1",
            (sid,)).first()
        if row:
            out[sid] = (int(row[0]), float(row[1]))
    return out
