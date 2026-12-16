"""v0.8: tenancy - each asset belongs to an organisation.

Existing assets go to the ``default`` organisation, which is also the organisation of users
whose token carries no organisation claim (single-company installs).

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-17
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("asset") as b:
        b.add_column(sa.Column("org_id", sa.String(64), nullable=False,
                               server_default="default"))
        b.create_index("ix_asset_org_id", ["org_id"])


def downgrade() -> None:
    with op.batch_alter_table("asset") as b:
        b.drop_index("ix_asset_org_id")
        b.drop_column("org_id")
