"""v0.6: model store registry (``model_artifact``).

One row per fitted model artifact (files live under SENSORSENSE_MODEL_DIR). No foreign key to
``asset``: deleting an asset or sensor marks its artifacts stale instead of dropping the rows.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-29
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tz = sa.DateTime(timezone=True)
    op.create_table(
        "model_artifact",
        sa.Column("id", sa.String(20), primary_key=True),
        sa.Column("asset_id", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("subject", sa.String(80), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("trained_at", tz, nullable=False),
        sa.Column("train_start", tz, nullable=True),
        sa.Column("train_end", tz, nullable=True),
        sa.Column("n_samples", sa.Integer, nullable=True),
        sa.Column("schema_version", sa.String(32), nullable=False),
        sa.Column("code_fingerprint", sa.String(64), nullable=False),
        sa.Column("data_fingerprint", sa.String(64), nullable=False),
        sa.Column("sensor_set", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer, nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("path", sa.Text, nullable=True),
        sa.Column("metrics", sa.JSON, nullable=False),
        sa.Column("inputs", sa.JSON, nullable=False),
        sa.Column("reason", sa.String(200), nullable=False),
        sa.Column("stale_reason", sa.String(200), nullable=True),
        sa.Column("data_end", tz, nullable=True),
        sa.Column("refit_due_at", tz, nullable=True),
        sa.UniqueConstraint("asset_id", "kind", "subject", "version",
                            name="uq_model_artifact_ver"),
    )
    op.create_index("ix_model_artifact_asset_id", "model_artifact", ["asset_id"])
    op.create_index("ix_model_artifact_subject", "model_artifact",
                    ["asset_id", "kind", "subject", "status"])


def downgrade() -> None:
    op.drop_index("ix_model_artifact_subject", table_name="model_artifact")
    op.drop_index("ix_model_artifact_asset_id", table_name="model_artifact")
    op.drop_table("model_artifact")
