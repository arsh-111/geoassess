"""SQLAlchemy 2.0 ORM models (see docs/ARCHITECTURE.md, "Data model").

Timestamps of readings are stored as integer UNIX seconds (UTC): compact, index-friendly and
fast to load into numpy/pandas without parsing strings. Everything else uses timezone-aware
datetimes.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Asset(Base):
    __tablename__ = "asset"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)          # slug
    name: Mapped[str] = mapped_column(String(80))
    type: Mapped[str] = mapped_column(String(32), index=True)
    lon: Mapped[float] = mapped_column(Float)
    lat: Mapped[float] = mapped_column(Float)
    height: Mapped[float] = mapped_column(Float, default=0.0)
    datum_level: Mapped[float] = mapped_column(Float, default=0.0)
    description: Mapped[str] = mapped_column(Text, default="")
    seed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # bounding box of the BIM model (local metres): {"east": [lo, hi], "north": ..., "up": ...}
    extent: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # bumped on every write to the asset's sensors or readings (analytics cache key)
    data_version: Mapped[int] = mapped_column(Integer, default=1)
    # persisted per-sensor status for ``status_version`` (survives restarts)
    status_cache: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow,
                                                 onupdate=utcnow)

    sensors: Mapped[list[Sensor]] = relationship(back_populates="asset",
                                                 cascade="all, delete-orphan",
                                                 passive_deletes=True)


class Sensor(Base):
    __tablename__ = "sensor"
    __table_args__ = (UniqueConstraint("asset_id", "code", name="uq_sensor_asset_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"),
                                          index=True)
    code: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(32))
    unit: Mapped[str] = mapped_column(String(32))
    role: Mapped[str] = mapped_column(String(16))
    description: Mapped[str] = mapped_column(Text, default="")
    east: Mapped[float] = mapped_column(Float, default=0.0)
    north: Mapped[float] = mapped_column(Float, default=0.0)
    up: Mapped[float] = mapped_column(Float, default=0.0)
    zone: Mapped[str] = mapped_column(String(40), default="")
    host_element: Mapped[str | None] = mapped_column(String(80), nullable=True)
    drivers: Mapped[list] = mapped_column(JSON, default=list)
    alert_level: Mapped[float | None] = mapped_column(Float, nullable=True)
    limits: Mapped[list | None] = mapped_column(JSON, nullable=True)
    data_source: Mapped[str] = mapped_column(String(16), default="simulated")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    asset: Mapped[Asset] = relationship(back_populates="sensors")


class Reading(Base):
    __tablename__ = "reading"

    sensor_id: Mapped[int] = mapped_column(ForeignKey("sensor.id", ondelete="CASCADE"),
                                           primary_key=True)
    ts: Mapped[int] = mapped_column(BigInteger, primary_key=True)        # UNIX seconds, UTC
    value: Mapped[float] = mapped_column(Float)


class BimModelRow(Base):
    __tablename__ = "bim_model"

    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"),
                                          primary_key=True)
    model: Mapped[dict] = mapped_column(JSON)


class GroundTruthEventRow(Base):
    __tablename__ = "ground_truth_event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"),
                                          index=True)
    event_id: Mapped[str] = mapped_column(String(40))
    category: Mapped[str] = mapped_column(String(32))
    start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    description: Mapped[str] = mapped_column(Text, default="")
    expected: Mapped[dict] = mapped_column(JSON, default=dict)


class Meta(Base):
    """Small key/value table (e.g. the demo-seeding marker)."""

    __tablename__ = "meta"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
