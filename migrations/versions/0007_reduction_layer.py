"""v0.6 Phase 1: instrument data reduction layer.

New raw-data tables (never rewritten by reduction; reduced values are computed on read):
``profile_survey`` (traversing-inclinometer surveys), ``raw_unit_reading`` (vibrating-wire
frequency / digits + temperature), ``calibration`` (certificates with validity intervals) and
``reading_meta`` (reader / probe / notes of hand-taken scalar readings). All cascade with the
sensor.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def _sensor_fk() -> sa.Column:
    return sa.Column("sensor_id", sa.Integer, sa.ForeignKey("sensor.id", ondelete="CASCADE"),
                     nullable=False)


def upgrade() -> None:
    tz = sa.DateTime(timezone=True)
    op.create_table(
        "profile_survey",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        _sensor_fk(),
        sa.Column("ts", sa.BigInteger, nullable=False),
        sa.Column("probe_serial", sa.String(80), nullable=False),
        sa.Column("reader_id", sa.String(80), nullable=True),
        sa.Column("notes", sa.Text, nullable=True),
        sa.Column("depths", sa.JSON, nullable=False),
        sa.Column("a0", sa.JSON, nullable=False),
        sa.Column("a180", sa.JSON, nullable=False),
        sa.Column("b0", sa.JSON, nullable=False),
        sa.Column("b180", sa.JSON, nullable=False),
        sa.Column("created_at", tz, nullable=False),
        sa.UniqueConstraint("sensor_id", "ts", name="uq_profile_survey_ts"),
    )
    op.create_index("ix_profile_survey_sensor_id", "profile_survey", ["sensor_id"])
    op.create_table(
        "raw_unit_reading",
        _sensor_fk(),
        sa.Column("ts", sa.BigInteger, nullable=False),
        sa.Column("digits", sa.Float, nullable=True),
        sa.Column("frequency_hz", sa.Float, nullable=True),
        sa.Column("temperature_c", sa.Float, nullable=True),
        sa.Column("reader_id", sa.String(80), nullable=True),
        sa.Column("probe_serial", sa.String(80), nullable=True),
        sa.Column("notes", sa.Text, nullable=True),
        sa.Column("manual", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.PrimaryKeyConstraint("sensor_id", "ts"),
    )
    op.create_table(
        "calibration",
        sa.Column("id", sa.String(20), primary_key=True),
        _sensor_fk(),
        sa.Column("serial", sa.String(80), nullable=False),
        sa.Column("method", sa.String(16), nullable=False),
        sa.Column("coefficients", sa.JSON, nullable=False),
        sa.Column("zero_reading", sa.Float, nullable=True),
        sa.Column("thermal_factor", sa.Float, nullable=True),
        sa.Column("zero_temperature_c", sa.Float, nullable=True),
        sa.Column("zero_barometric_kpa", sa.Float, nullable=True),
        sa.Column("valid_from", tz, nullable=False),
        sa.Column("valid_to", tz, nullable=True),
        sa.Column("source", sa.String(200), nullable=False, server_default=""),
        sa.Column("created_at", tz, nullable=False),
    )
    op.create_index("ix_calibration_sensor_id", "calibration", ["sensor_id"])
    op.create_table(
        "reading_meta",
        _sensor_fk(),
        sa.Column("ts", sa.BigInteger, nullable=False),
        sa.Column("reader_id", sa.String(80), nullable=False),
        sa.Column("probe_serial", sa.String(80), nullable=True),
        sa.Column("notes", sa.Text, nullable=True),
        sa.PrimaryKeyConstraint("sensor_id", "ts"),
    )


def downgrade() -> None:
    op.drop_table("reading_meta")
    op.drop_index("ix_calibration_sensor_id", table_name="calibration")
    op.drop_table("calibration")
    op.drop_table("raw_unit_reading")
    op.drop_index("ix_profile_survey_sensor_id", table_name="profile_survey")
    op.drop_table("profile_survey")
