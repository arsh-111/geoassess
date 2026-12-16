"""v0.7: asset data origin and field verification of alerts.

- ``asset.data_origin`` (synthetic | external) and ``asset.source_ref`` (dataset citation):
  ingested real-world assets are told apart from the synthetic benchmark assets. Existing rows
  are synthetic (server default).
- ``alert_ack.field_cause`` and ``alert_ack.inspected_at``: the cause a field inspection
  confirmed (structural | environmental | instrument | telemetry | unknown) and when.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("asset") as b:
        b.add_column(sa.Column("data_origin", sa.String(16), nullable=False,
                               server_default="synthetic"))
        b.add_column(sa.Column("source_ref", sa.Text, nullable=False, server_default=""))
    with op.batch_alter_table("alert_ack") as b:
        b.add_column(sa.Column("field_cause", sa.String(16), nullable=True))
        b.add_column(sa.Column("inspected_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("alert_ack") as b:
        b.drop_column("inspected_at")
        b.drop_column("field_cause")
    with op.batch_alter_table("asset") as b:
        b.drop_column("source_ref")
        b.drop_column("data_origin")
