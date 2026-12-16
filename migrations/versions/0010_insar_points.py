"""v0.8: satellite InSAR points (EGMS) as an asset layer.

``insar_point``: one row per measurement point near an asset, with its local position, mean
velocity (mm/year), coherence and displacement series (JSON). Deleted with the asset.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-17
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "insar_point",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("asset_id", sa.String(64), sa.ForeignKey("asset.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("pid", sa.String(64), nullable=False),
        sa.Column("latitude", sa.Float, nullable=False),
        sa.Column("longitude", sa.Float, nullable=False),
        sa.Column("east", sa.Float, nullable=False),
        sa.Column("north", sa.Float, nullable=False),
        sa.Column("height", sa.Float, nullable=True),
        sa.Column("mean_velocity", sa.Float, nullable=False),
        sa.Column("velocity_std", sa.Float, nullable=True),
        sa.Column("coherence", sa.Float, nullable=True),
        sa.Column("product", sa.String(80), nullable=False, server_default=""),
        sa.Column("source_ref", sa.Text, nullable=False, server_default=""),
        sa.Column("series", sa.JSON, nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("asset_id", "pid", name="uq_insar_point"),
    )
    op.create_index("ix_insar_point_asset_id", "insar_point", ["asset_id"])


def downgrade() -> None:
    op.drop_index("ix_insar_point_asset_id", table_name="insar_point")
    op.drop_table("insar_point")
