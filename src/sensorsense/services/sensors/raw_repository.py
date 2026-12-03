"""Database access for the v0.6 raw-data tables (migration 0007): traversing-inclinometer
surveys, vibrating-wire raw units, calibration certificates and manual-reading metadata.

Raw rows are only inserted or upserted (a re-sent timestamp replaces the stored raw row, as
for scalar readings). Reduction never writes here.
"""

from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ...db.models import CalibrationRow, ProfileSurveyRow, RawUnitReadingRow, ReadingMetaRow

RAW_COLUMNS = ("digits", "frequency_hz", "temperature_c", "reader_id", "probe_serial", "notes",
               "manual")
META_COLUMNS = ("reader_id", "probe_serial", "notes")


def _p(session: Session) -> str:
    return "?" if session.get_bind().dialect.paramstyle == "qmark" else "%s"


def _existing(session: Session, table, sensor_id: int, ts: np.ndarray) -> set[int]:
    if not len(ts):
        return set()
    return set(session.scalars(select(table.ts).where(
        table.sensor_id == sensor_id, table.ts >= int(ts.min()), table.ts <= int(ts.max()))))


def _executemany(session: Session, sql: str, rows: list[tuple]) -> None:
    cur = session.connection().connection.cursor()
    try:
        cur.executemany(sql, rows)
    finally:
        cur.close()


# --------------------------------------------------------------------------- raw units
def upsert_raw_units(session: Session, sensor_id: int, ts: np.ndarray,
                     records: list[dict]) -> tuple[int, int]:
    """Insert or replace vibrating-wire raw rows; returns (inserted, updated)."""
    ts = np.asarray(ts, dtype=np.int64)
    if not len(ts):
        return 0, 0
    existing = _existing(session, RawUnitReadingRow, sensor_id, ts)
    n_upd = sum(int(t) in existing for t in ts)
    p = _p(session)
    cols = ", ".join(RAW_COLUMNS)
    sets = ", ".join(f"{c} = excluded.{c}" for c in RAW_COLUMNS)
    sql = (f"INSERT INTO raw_unit_reading (sensor_id, ts, {cols}) "
           f"VALUES ({', '.join([p] * (2 + len(RAW_COLUMNS)))}) "
           f"ON CONFLICT (sensor_id, ts) DO UPDATE SET {sets}")
    rows = [(sensor_id, int(t), *(r.get(c) for c in RAW_COLUMNS))
            for t, r in zip(ts.tolist(), records, strict=True)]
    _executemany(session, sql, rows)
    return len(ts) - n_upd, n_upd


def load_raw_units(session: Session, sensor_id: int) -> pd.DataFrame:
    """All raw rows of a sensor by time: columns timestamp (UTC-naive) + RAW_COLUMNS."""
    p = _p(session)
    rows = session.connection().exec_driver_sql(
        f"SELECT ts, {', '.join(RAW_COLUMNS)} FROM raw_unit_reading WHERE sensor_id = {p} "
        "ORDER BY ts", (sensor_id,)).fetchall()
    df = pd.DataFrame([tuple(r) for r in rows], columns=["ts", *RAW_COLUMNS])
    df.insert(0, "timestamp", pd.to_datetime(df["ts"].astype("int64"), unit="s"))
    for c in ("digits", "frequency_hz", "temperature_c"):
        df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
    df["manual"] = df["manual"].astype(bool)
    return df.drop(columns="ts")


def raw_unit_count(session: Session, sensor_id: int) -> int:
    p = _p(session)
    return int(session.connection().exec_driver_sql(
        f"SELECT COUNT(*) FROM raw_unit_reading WHERE sensor_id = {p}", (sensor_id,)).scalar()
        or 0)


# --------------------------------------------------------------------------- profile surveys
def upsert_surveys(session: Session, sensor_id: int, surveys: list[dict]) -> tuple[int, int]:
    """Insert or replace surveys (keyed by timestamp); returns (inserted, updated)."""
    inserted = updated = 0
    for sv in surveys:
        row = session.scalars(select(ProfileSurveyRow).where(
            ProfileSurveyRow.sensor_id == sensor_id, ProfileSurveyRow.ts == sv["ts"])).first()
        fields = {k: sv.get(k) for k in ("probe_serial", "reader_id", "notes", "depths", "a0",
                                          "a180", "b0", "b180")}
        if row is None:
            session.add(ProfileSurveyRow(sensor_id=sensor_id, ts=int(sv["ts"]), **fields))
            inserted += 1
        else:
            for k, v in fields.items():
                setattr(row, k, v)
            updated += 1
    session.flush()
    return inserted, updated


def load_surveys(session: Session, sensor_id: int, t0: int | None = None,
                 t1: int | None = None) -> list[ProfileSurveyRow]:
    q = select(ProfileSurveyRow).where(ProfileSurveyRow.sensor_id == sensor_id)
    if t0 is not None:
        q = q.where(ProfileSurveyRow.ts >= t0)
    if t1 is not None:
        q = q.where(ProfileSurveyRow.ts <= t1)
    return list(session.scalars(q.order_by(ProfileSurveyRow.ts)))


def survey_count(session: Session, sensor_id: int) -> int:
    p = _p(session)
    return int(session.connection().exec_driver_sql(
        f"SELECT COUNT(*) FROM profile_survey WHERE sensor_id = {p}", (sensor_id,)).scalar()
        or 0)


# --------------------------------------------------------------------------- calibrations
def list_calibrations(session: Session, sensor_id: int) -> list[CalibrationRow]:
    return list(session.scalars(select(CalibrationRow)
                                .where(CalibrationRow.sensor_id == sensor_id)
                                .order_by(CalibrationRow.valid_from, CalibrationRow.created_at)))


def calibrations_of(session: Session, sensor_ids: list[int]) -> dict[int, list[CalibrationRow]]:
    out: dict[int, list[CalibrationRow]] = {i: [] for i in sensor_ids}
    if not sensor_ids:
        return out
    for row in session.scalars(select(CalibrationRow)
                               .where(CalibrationRow.sensor_id.in_(sensor_ids))
                               .order_by(CalibrationRow.valid_from)):
        out[row.sensor_id].append(row)
    return out


def add_calibration(session: Session, row: CalibrationRow) -> CalibrationRow:
    session.add(row)
    session.flush()
    return row


# --------------------------------------------------------------------------- manual meta
def upsert_reading_meta(session: Session, sensor_id: int, ts: np.ndarray,
                        records: list[dict]) -> None:
    ts = np.asarray(ts, dtype=np.int64)
    if not len(ts):
        return
    p = _p(session)
    cols = ", ".join(META_COLUMNS)
    sets = ", ".join(f"{c} = excluded.{c}" for c in META_COLUMNS)
    sql = (f"INSERT INTO reading_meta (sensor_id, ts, {cols}) VALUES ({p}, {p}, {p}, {p}, {p}) "
           f"ON CONFLICT (sensor_id, ts) DO UPDATE SET {sets}")
    _executemany(session, sql, [(sensor_id, int(t), *(r.get(c) for c in META_COLUMNS))
                                for t, r in zip(ts.tolist(), records, strict=True)])


def load_reading_meta(session: Session, sensor_id: int) -> pd.DataFrame:
    p = _p(session)
    rows = session.connection().exec_driver_sql(
        f"SELECT ts, {', '.join(META_COLUMNS)} FROM reading_meta WHERE sensor_id = {p} "
        "ORDER BY ts", (sensor_id,)).fetchall()
    df = pd.DataFrame([tuple(r) for r in rows], columns=["ts", *META_COLUMNS])
    df.insert(0, "timestamp", pd.to_datetime(df["ts"].astype("int64"), unit="s"))
    return df.drop(columns="ts")


def sensors_with_meta(session: Session, sensor_ids: list[int]) -> set[int]:
    if not sensor_ids:
        return set()
    return set(session.scalars(select(ReadingMetaRow.sensor_id)
                               .where(ReadingMetaRow.sensor_id.in_(sensor_ids)).distinct()))


def has_reading_meta(session: Session, sensor_id: int) -> bool:
    p = _p(session)
    return session.connection().exec_driver_sql(
        f"SELECT 1 FROM reading_meta WHERE sensor_id = {p} LIMIT 1", (sensor_id,)).first() \
        is not None


# --------------------------------------------------------------------------- deletes
def delete_for_sensor(session: Session, sensor_id: int) -> None:
    """Explicit clean-up (the foreign keys cascade too, when enforced)."""
    for table in (ProfileSurveyRow, RawUnitReadingRow, CalibrationRow, ReadingMetaRow):
        session.execute(delete(table).where(table.sensor_id == sensor_id))


def ts_of(dt: datetime) -> int:
    return int(pd.Timestamp(dt).timestamp())
