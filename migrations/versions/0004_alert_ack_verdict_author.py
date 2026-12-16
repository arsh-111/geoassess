"""v0.5: who gave the analyst verdict, and when (may differ from the acknowledgement).

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-25
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("alert_ack") as batch:
        batch.add_column(sa.Column("verdict_by", sa.String(80), nullable=True))
        batch.add_column(sa.Column("verdict_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("alert_ack") as batch:
        batch.drop_column("verdict_at")
        batch.drop_column("verdict_by")
