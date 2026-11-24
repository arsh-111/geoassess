"""Initial schema: asset, sensor, reading, bim_model, ground_truth_event, meta.

Revision ID: 0001
Revises:
Create Date: 2026-11-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "asset",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("lon", sa.Float, nullable=False),
        sa.Column("lat", sa.Float, nullable=False),
        sa.Column("height", sa.Float, nullable=False),
        sa.Column("datum_level", sa.Float, nullable=False),
        sa.Column("description", sa.Text, nullable=False),
        sa.Column("seed", sa.Integer, nullable=True),
        sa.Column("extent", sa.JSON, nullable=True),
        sa.Column("data_version", sa.Integer, nullable=False),
        sa.Column("status_cache", sa.JSON, nullable=True),
        sa.Column("status_version", sa.Integer, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_asset_type", "asset", ["type"])
    op.create_table(
        "sensor",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("asset_id", sa.String(64),
                  sa.ForeignKey("asset.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(16), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("unit", sa.String(32), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("description", sa.Text, nullable=False),
        sa.Column("east", sa.Float, nullable=False),
        sa.Column("north", sa.Float, nullable=False),
        sa.Column("up", sa.Float, nullable=False),
        sa.Column("zone", sa.String(40), nullable=False),
        sa.Column("host_element", sa.String(80), nullable=True),
        sa.Column("drivers", sa.JSON, nullable=False),
        sa.Column("alert_level", sa.Float, nullable=True),
        sa.Column("limits", sa.JSON, nullable=True),
        sa.Column("data_source", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("asset_id", "code", name="uq_sensor_asset_code"),
    )
    op.create_index("ix_sensor_asset_id", "sensor", ["asset_id"])
    op.create_table(
        "reading",
        sa.Column("sensor_id", sa.Integer,
                  sa.ForeignKey("sensor.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("ts", sa.BigInteger, primary_key=True),
        sa.Column("value", sa.Float, nullable=False),
    )
    op.create_table(
        "bim_model",
        sa.Column("asset_id", sa.String(64),
                  sa.ForeignKey("asset.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("model", sa.JSON, nullable=False),
    )
    op.create_table(
        "ground_truth_event",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("asset_id", sa.String(64),
                  sa.ForeignKey("asset.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_id", sa.String(40), nullable=False),
        sa.Column("category", sa.String(32), nullable=False),
        sa.Column("start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("description", sa.Text, nullable=False),
        sa.Column("expected", sa.JSON, nullable=False),
    )
    op.create_index("ix_ground_truth_event_asset_id", "ground_truth_event", ["asset_id"])
    op.create_table(
        "meta",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.Text, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("meta")
    op.drop_index("ix_ground_truth_event_asset_id", "ground_truth_event")
    op.drop_table("ground_truth_event")
    op.drop_table("bim_model")
    op.drop_table("reading")
    op.drop_index("ix_sensor_asset_id", "sensor")
    op.drop_table("sensor")
    op.drop_index("ix_asset_type", "asset")
    op.drop_table("asset")
