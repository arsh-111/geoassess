"""v0.4: alert acknowledgements, placed external models, ground-truth sensor onsets.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("ground_truth_event") as batch:
        batch.add_column(sa.Column("sensor_onsets", sa.JSON, nullable=True))
    op.create_table(
        "alert_ack",
        sa.Column("asset_id", sa.String(64),
                  sa.ForeignKey("asset.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("alert_id", sa.String(80), primary_key=True),
        sa.Column("acknowledged_by", sa.String(80), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.Text, nullable=False),
    )
    op.create_table(
        "external_model",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("asset_id", sa.String(64),
                  sa.ForeignKey("asset.id", ondelete="CASCADE"), nullable=False),
        sa.Column("library_id", sa.String(80), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("format", sa.String(16), nullable=False),
        sa.Column("file_name", sa.String(300), nullable=False),
        sa.Column("east", sa.Float, nullable=False),
        sa.Column("north", sa.Float, nullable=False),
        sa.Column("up", sa.Float, nullable=False),
        sa.Column("heading_deg", sa.Float, nullable=False),
        sa.Column("scale", sa.Float, nullable=False),
        sa.Column("licence", sa.String(40), nullable=False),
        sa.Column("attribution", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_external_model_asset_id", "external_model", ["asset_id"])


def downgrade() -> None:
    op.drop_index("ix_external_model_asset_id", "external_model")
    op.drop_table("external_model")
    op.drop_table("alert_ack")
    with op.batch_alter_table("ground_truth_event") as batch:
        batch.drop_column("sensor_onsets")
