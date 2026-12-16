"""v0.8: report schedules and generated reports.

``report_schedule``: a recurring report of an asset (kind, cadence, hour UTC, whether the
assistant rewrites the narrative, next / last run, last error). ``generated_report``: one row
per generated PDF (the file sits in the reports directory under its id). Both are deleted with
the asset.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-17
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "report_schedule",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("asset_id", sa.String(64), sa.ForeignKey("asset.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("cadence", sa.String(16), nullable=False),
        sa.Column("hour_utc", sa.Integer, nullable=False),
        sa.Column("use_assistant", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("next_run", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_run", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_report_schedule_asset_id", "report_schedule", ["asset_id"])
    op.create_table(
        "generated_report",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("asset_id", sa.String(64), sa.ForeignKey("asset.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("schedule_id", sa.String(32), nullable=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("author", sa.String(16), nullable=False),
        sa.Column("size_bytes", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_generated_report_asset_id", "generated_report", ["asset_id"])


def downgrade() -> None:
    op.drop_index("ix_generated_report_asset_id", table_name="generated_report")
    op.drop_table("generated_report")
    op.drop_index("ix_report_schedule_asset_id", table_name="report_schedule")
    op.drop_table("report_schedule")
