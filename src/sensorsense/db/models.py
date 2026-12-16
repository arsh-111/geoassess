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
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import event as sa_event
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
    # synthetic (generated benchmark data) | external (ingested / site data); migration 0009
    data_origin: Mapped[str] = mapped_column(String(16), default="synthetic",
                                             server_default="synthetic")
    source_ref: Mapped[str] = mapped_column(Text, default="", server_default="")
    # owning organisation (tenancy, migration 0013); "default" for single-company installs
    org_id: Mapped[str] = mapped_column(String(64), default="default", server_default="default",
                                        index=True)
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


# --------------------------------------------------------------------------- v0.6 reduction layer
# Raw instrument data that is not a single engineering value per timestamp (migration 0007).
# These rows are only ever inserted or upserted by ingest; reduction reads them and never
# writes back (reduced values are computed on read, see ``sensorsense.reduction``).
class ProfileSurveyRow(Base):
    """One traversing-inclinometer survey: depth x (A0, A180, B0, B180) in instrument units."""

    __tablename__ = "profile_survey"
    __table_args__ = (UniqueConstraint("sensor_id", "ts", name="uq_profile_survey_ts"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sensor_id: Mapped[int] = mapped_column(ForeignKey("sensor.id", ondelete="CASCADE"),
                                           index=True)
    ts: Mapped[int] = mapped_column(BigInteger)                          # UNIX seconds, UTC
    probe_serial: Mapped[str] = mapped_column(String(80))
    reader_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    depths: Mapped[list] = mapped_column(JSON)
    a0: Mapped[list] = mapped_column(JSON)
    a180: Mapped[list] = mapped_column(JSON)
    b0: Mapped[list] = mapped_column(JSON)
    b180: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RawUnitReadingRow(Base):
    """Vibrating-wire raw reading (frequency and/or digits, gauge temperature)."""

    __tablename__ = "raw_unit_reading"

    sensor_id: Mapped[int] = mapped_column(ForeignKey("sensor.id", ondelete="CASCADE"),
                                           primary_key=True)
    ts: Mapped[int] = mapped_column(BigInteger, primary_key=True)        # UNIX seconds, UTC
    digits: Mapped[float | None] = mapped_column(Float, nullable=True)
    frequency_hz: Mapped[float | None] = mapped_column(Float, nullable=True)
    temperature_c: Mapped[float | None] = mapped_column(Float, nullable=True)
    reader_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    probe_serial: Mapped[str | None] = mapped_column(String(80), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    manual: Mapped[bool] = mapped_column(Boolean, default=False)


class CalibrationRow(Base):
    """Calibration certificate of an instrument, valid on [valid_from, valid_to)."""

    __tablename__ = "calibration"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)          # "cal-<12 hex>"
    sensor_id: Mapped[int] = mapped_column(ForeignKey("sensor.id", ondelete="CASCADE"),
                                           index=True)
    serial: Mapped[str] = mapped_column(String(80))
    method: Mapped[str] = mapped_column(String(16))                      # linear|polynomial
    coefficients: Mapped[list] = mapped_column(JSON)
    zero_reading: Mapped[float | None] = mapped_column(Float, nullable=True)
    thermal_factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    zero_temperature_c: Mapped[float | None] = mapped_column(Float, nullable=True)
    zero_barometric_kpa: Mapped[float | None] = mapped_column(Float, nullable=True)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReadingMetaRow(Base):
    """Audit metadata of a hand-taken scalar reading (the value itself is in ``reading``)."""

    __tablename__ = "reading_meta"

    sensor_id: Mapped[int] = mapped_column(ForeignKey("sensor.id", ondelete="CASCADE"),
                                           primary_key=True)
    ts: Mapped[int] = mapped_column(BigInteger, primary_key=True)        # UNIX seconds, UTC
    reader_id: Mapped[str] = mapped_column(String(80))
    probe_serial: Mapped[str | None] = mapped_column(String(80), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class ReadingFlagRow(Base):
    """A reading marked invalid (v0.8, migration 0012). The reading itself is never changed;
    analytics leave flagged readings out. Removing the flag restores it."""

    __tablename__ = "reading_flag"

    sensor_id: Mapped[int] = mapped_column(ForeignKey("sensor.id", ondelete="CASCADE"),
                                           primary_key=True)
    ts: Mapped[int] = mapped_column(BigInteger, primary_key=True)        # UNIX seconds, UTC
    reason: Mapped[str] = mapped_column(Text)
    flagged_by: Mapped[str] = mapped_column(String(80))
    flagged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class InspectionRow(Base):
    """A field inspection note of an asset, optionally about one instrument (v0.8)."""

    __tablename__ = "inspection"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"),
                                          index=True)
    sensor_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    zone: Mapped[str | None] = mapped_column(String(80), nullable=True)
    condition: Mapped[str] = mapped_column(String(16))           # ok | concern | urgent
    note: Mapped[str] = mapped_column(Text, default="")
    inspector: Mapped[str] = mapped_column(String(80))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class InspectionPhotoRow(Base):
    """A photo of an inspection; the file lives in the photos directory under its id."""

    __tablename__ = "inspection_photo"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    inspection_id: Mapped[str] = mapped_column(ForeignKey("inspection.id", ondelete="CASCADE"),
                                               index=True)
    content_type: Mapped[str] = mapped_column(String(32))
    size_bytes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BimModelRow(Base):
    __tablename__ = "bim_model"

    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"),
                                          primary_key=True)
    model: Mapped[dict] = mapped_column(JSON)


class InsarPointRow(Base):
    """A satellite InSAR measurement point near an asset (EGMS import, migration 0010). Not an
    instrument: its 6-12 day series stays out of the hourly instrument analytics."""
    __tablename__ = "insar_point"
    __table_args__ = (UniqueConstraint("asset_id", "pid", name="uq_insar_point"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"),
                                          index=True)
    pid: Mapped[str] = mapped_column(String(64))
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    east: Mapped[float] = mapped_column(Float)
    north: Mapped[float] = mapped_column(Float)
    height: Mapped[float | None] = mapped_column(Float, nullable=True)
    mean_velocity: Mapped[float] = mapped_column(Float)              # mm/year
    velocity_std: Mapped[float | None] = mapped_column(Float, nullable=True)
    coherence: Mapped[float | None] = mapped_column(Float, nullable=True)
    product: Mapped[str] = mapped_column(String(80), default="")
    source_ref: Mapped[str] = mapped_column(Text, default="")
    series: Mapped[dict] = mapped_column(JSON)                      # {"dates": [...], "values"}
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReportScheduleRow(Base):
    """A recurring report of an asset (v0.8, migration 0011)."""
    __tablename__ = "report_schedule"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"),
                                          index=True)
    kind: Mapped[str] = mapped_column(String(32))
    cadence: Mapped[str] = mapped_column(String(16))           # daily | weekly | monthly
    hour_utc: Mapped[int] = mapped_column(Integer)
    use_assistant: Mapped[bool] = mapped_column(Boolean, default=False)
    next_run: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_run: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GeneratedReportRow(Base):
    """A generated PDF report; the file lives in the reports directory under its id."""
    __tablename__ = "generated_report"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"),
                                          index=True)
    schedule_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    kind: Mapped[str] = mapped_column(String(32))
    author: Mapped[str] = mapped_column(String(16))            # template | assistant
    size_bytes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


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
    # sensor code -> ISO timestamp at which that instrument starts to deviate (precursors)
    sensor_onsets: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class AlertAckRow(Base):
    """Human acknowledgement of an alert episode. Episodes are computed (analytics.alerts);
    acknowledgements are stored here and merged by episode id."""

    __tablename__ = "alert_ack"

    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"),
                                          primary_key=True)
    alert_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    acknowledged_by: Mapped[str] = mapped_column(String(80))
    acknowledged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    note: Mapped[str] = mapped_column(Text, default="")
    # analyst's judgement (contracts AlertVerdict: confirmed | false_alarm | known_cause);
    # feeds the behaviour track record when there is no ground truth
    verdict: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # who gave the verdict and when; differs from acknowledged_by when a second person judges
    # an alert someone else already acknowledged (migration 0004)
    verdict_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    verdict_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # field verification (contracts FieldCause) and when the inspection took place (0009)
    field_cause: Mapped[str | None] = mapped_column(String(16), nullable=True)
    inspected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ExternalModelRow(Base):
    """A model-library entry placed on an asset (library metadata snapshotted at placement)."""

    __tablename__ = "external_model"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"),
                                          index=True)
    library_id: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(200))
    format: Mapped[str] = mapped_column(String(16))
    file_name: Mapped[str] = mapped_column(String(300))
    east: Mapped[float] = mapped_column(Float, default=0.0)
    north: Mapped[float] = mapped_column(Float, default=0.0)
    up: Mapped[float] = mapped_column(Float, default=0.0)
    heading_deg: Mapped[float] = mapped_column(Float, default=0.0)
    scale: Mapped[float] = mapped_column(Float, default=1.0)
    licence: Mapped[str] = mapped_column(String(40))
    attribution: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ModelArtifactRow(Base):
    """Registry of fitted models in the model store (files under SENSORSENSE_MODEL_DIR).

    No foreign key to ``asset``: deleting an asset or sensor marks its rows ``stale`` (and
    removes their files) instead of dropping them (migration 0005)."""

    __tablename__ = "model_artifact"
    __table_args__ = (
        UniqueConstraint("asset_id", "kind", "subject", "version", name="uq_model_artifact_ver"),
        Index("ix_model_artifact_subject", "asset_id", "kind", "subject", "status"),
    )

    id: Mapped[str] = mapped_column(String(20), primary_key=True)          # "ma-<12 hex>"
    asset_id: Mapped[str] = mapped_column(String(64), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    subject: Mapped[str] = mapped_column(String(80))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))     # active|superseded|stale|failed
    trained_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    train_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    train_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    n_samples: Mapped[int | None] = mapped_column(Integer, nullable=True)
    schema_version: Mapped[str] = mapped_column(String(32))
    code_fingerprint: Mapped[str] = mapped_column(String(64))
    data_fingerprint: Mapped[str] = mapped_column(String(64))
    sensor_set: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64))
    path: Mapped[str | None] = mapped_column(Text, nullable=True)  # relative to the store root
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    inputs: Mapped[list] = mapped_column(JSON, default=list)       # sensor codes trained on
    reason: Mapped[str] = mapped_column(String(200), default="first_fit")
    stale_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    data_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refit_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                          nullable=True)


class ModelStoreCounterRow(Base):
    """Persisted model-store load counters per asset (migration 0006). Incremented in place
    (``hits = hits + :n``) from batched in-process deltas, so they survive restarts and several
    processes can add to them without a read-modify-write race."""

    __tablename__ = "model_store_counter"

    asset_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    hits: Mapped[int] = mapped_column(Integer, default=0)
    misses: Mapped[int] = mapped_column(Integer, default=0)
    refits: Mapped[int] = mapped_column(Integer, default=0)
    since: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --------------------------------------------------------------------------- v0.6 design / TARP
# Migration 0008. Envelopes and plans cascade with their sensor; escalations with their asset.
# ``audit_event`` has no foreign key (soft reference): deleting an asset keeps its audit rows,
# and the table is append-only (repository: insert/select only; ORM guard below; SQLite
# triggers in the migration).
class DesignEnvelopeRow(Base):
    """Design-predicted envelope of one instrument (one per sensor; PUT replaces it)."""

    __tablename__ = "design_envelope"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)          # "env-<12 hex>"
    sensor_id: Mapped[int] = mapped_column(ForeignKey("sensor.id", ondelete="CASCADE"),
                                           unique=True)
    basis: Mapped[str] = mapped_column(String(8))                        # time | load
    load_driver: Mapped[str | None] = mapped_column(String(32), nullable=True)
    points: Mapped[list] = mapped_column(JSON)          # [{x, expected, lower, upper}], x sorted
    source: Mapped[str] = mapped_column(String(300))
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    imported_by: Mapped[str] = mapped_column(String(80), default="system")


class TarpPlanRow(Base):
    """One version of an instrument's TARP levels; the highest version is current."""

    __tablename__ = "tarp_plan"
    __table_args__ = (UniqueConstraint("sensor_id", "version", name="uq_tarp_plan_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sensor_id: Mapped[int] = mapped_column(ForeignKey("sensor.id", ondelete="CASCADE"),
                                           index=True)
    version: Mapped[int] = mapped_column(Integer)
    levels: Mapped[list] = mapped_column(JSON)                           # TarpLevelDef dicts
    source: Mapped[str] = mapped_column(String(300), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_by: Mapped[str] = mapped_column(String(80), default="system")


class EscalationRow(Base):
    """An escalation opened by a TARP crossing to a higher level."""

    __tablename__ = "escalation"
    __table_args__ = (
        UniqueConstraint("asset_id", "sensor_code", "level", "triggered_at",
                         name="uq_escalation_crossing"),
        Index("ix_escalation_status", "status", "historical"),
    )

    id: Mapped[str] = mapped_column(String(20), primary_key=True)          # "esc-<12 hex>"
    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"),
                                          index=True)
    sensor_code: Mapped[str] = mapped_column(String(16))
    level: Mapped[str] = mapped_column(String(40))
    level_rank: Mapped[int] = mapped_column(Integer, default=0)
    plan_version: Mapped[int] = mapped_column(Integer, default=1)
    triggered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    required_actions: Mapped[list] = mapped_column(JSON, default=list)
    assignee_role: Mapped[str] = mapped_column(String(80), default="")
    escalation_chain: Mapped[list] = mapped_column(JSON, default=list)
    chain_index: Mapped[int] = mapped_column(Integer, default=0)   # roles of the chain used
    response_time_h: Mapped[float | None] = mapped_column(Float, nullable=True)
    deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="open")
    historical: Mapped[bool] = mapped_column(Boolean, default=False)
    trigger: Mapped[str] = mapped_column(Text, default="")
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    data_quality_caveat: Mapped[bool] = mapped_column(Boolean, default=False)
    last_notify_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EscalationHistoryRow(Base):
    """Who did what to an escalation, and when (EscalationAction)."""

    __tablename__ = "escalation_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    escalation_id: Mapped[str] = mapped_column(
        ForeignKey("escalation.id", ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    actor: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text, default="")


class AuditEventRow(Base):
    """Append-only audit log. Never updated or deleted (see ``services/audit/repository``)."""

    __tablename__ = "audit_event"
    __table_args__ = (Index("ix_audit_event_asset", "asset_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    actor: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(64))
    asset_id: Mapped[str | None] = mapped_column(String(64), nullable=True)   # soft reference
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str] = mapped_column(String(120))
    before: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")


class NotificationLogRow(Base):
    """Every notification attempt (one row per notifier per event), success or failure."""

    __tablename__ = "notification_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    asset_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    escalation_id: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    event: Mapped[str] = mapped_column(String(40))
    notifier: Mapped[str] = mapped_column(String(20))
    ok: Mapped[bool] = mapped_column(Boolean)
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    detail: Mapped[str] = mapped_column(Text, default="")


@sa_event.listens_for(AuditEventRow, "before_update")
def _audit_no_update(*_args) -> None:
    raise RuntimeError("audit_event is append-only: rows cannot be updated")


@sa_event.listens_for(AuditEventRow, "before_delete")
def _audit_no_delete(*_args) -> None:
    raise RuntimeError("audit_event is append-only: rows cannot be deleted")


class Meta(Base):
    """Small key/value table (e.g. the demo-seeding marker)."""

    __tablename__ = "meta"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
