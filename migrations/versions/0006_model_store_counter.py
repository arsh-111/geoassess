"""v0.5: persisted model-store counters (``model_store_counter``).

One row per asset with the number of model loads served from the store (hits), loads that had
to fit (misses) and forced refits, since ``since``. No foreign key: counters of a deleted asset
are removed by the asset lifecycle hook.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tz = sa.DateTime(timezone=True)
    op.create_table(
        "model_store_counter",
        sa.Column("asset_id", sa.String(64), primary_key=True),
        sa.Column("hits", sa.Integer, nullable=False, server_default="0"),
        sa.Column("misses", sa.Integer, nullable=False, server_default="0"),
        sa.Column("refits", sa.Integer, nullable=False, server_default="0"),
        sa.Column("since", tz, nullable=False),
        sa.Column("updated_at", tz, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("model_store_counter")
