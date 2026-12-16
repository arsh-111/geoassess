"""v0.8: field workflow - reading flags, inspections and inspection photos.

``reading_flag``: a reading marked invalid (who, why, when); the ``reading`` row is never
changed and analytics leave flagged readings out. ``inspection`` / ``inspection_photo``: field
notes with an optional instrument, a condition and photos (files on disk under the photo id).

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-17
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "reading_flag",
        sa.Column("sensor_id", sa.Integer, sa.ForeignKey("sensor.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("ts", sa.BigInteger, primary_key=True),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("flagged_by", sa.String(80), nullable=False),
        sa.Column("flagged_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "inspection",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("asset_id", sa.String(64), sa.ForeignKey("asset.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("sensor_code", sa.String(32), nullable=True),
        sa.Column("zone", sa.String(80), nullable=True),
        sa.Column("condition", sa.String(16), nullable=False),
        sa.Column("note", sa.Text, nullable=False, server_default=""),
        sa.Column("inspector", sa.String(80), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_inspection_asset_id", "inspection", ["asset_id"])
    op.create_table(
        "inspection_photo",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("inspection_id", sa.String(32),
                  sa.ForeignKey("inspection.id", ondelete="CASCADE"), nullable=False),
        sa.Column("content_type", sa.String(32), nullable=False),
        sa.Column("size_bytes", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_inspection_photo_inspection_id", "inspection_photo",
                    ["inspection_id"])


def downgrade() -> None:
    op.drop_index("ix_inspection_photo_inspection_id", table_name="inspection_photo")
    op.drop_table("inspection_photo")
    op.drop_index("ix_inspection_asset_id", table_name="inspection")
    op.drop_table("inspection")
    op.drop_table("reading_flag")
