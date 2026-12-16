"""v0.6 Phase 2: design envelopes, TARP plans, escalations, audit log, notification log.

- ``design_envelope``: one design-predicted envelope per sensor (cascades with the sensor).
- ``tarp_plan``: versioned TARP levels per sensor (highest version current; cascades).
- ``escalation`` + ``escalation_history``: escalations opened by TARP crossings (cascade with
  the asset) and who did what to them.
- ``audit_event``: append-only audit log. No foreign key (deleting an asset keeps its rows);
  on SQLite two triggers reject UPDATE and DELETE.
- ``notification_log``: every notification attempt, success or failure.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

NO_UPDATE = ("CREATE TRIGGER audit_event_no_update BEFORE UPDATE ON audit_event "
             "BEGIN SELECT RAISE(ABORT, 'audit_event is append-only'); END")
NO_DELETE = ("CREATE TRIGGER audit_event_no_delete BEFORE DELETE ON audit_event "
             "BEGIN SELECT RAISE(ABORT, 'audit_event is append-only'); END")


def upgrade() -> None:
    tz = sa.DateTime(timezone=True)
    op.create_table(
        "design_envelope",
        sa.Column("id", sa.String(20), primary_key=True),
        sa.Column("sensor_id", sa.Integer, sa.ForeignKey("sensor.id", ondelete="CASCADE"),
                  nullable=False, unique=True),
        sa.Column("basis", sa.String(8), nullable=False),
        sa.Column("load_driver", sa.String(32), nullable=True),
        sa.Column("points", sa.JSON, nullable=False),
        sa.Column("source", sa.String(300), nullable=False),
        sa.Column("imported_at", tz, nullable=False),
        sa.Column("imported_by", sa.String(80), nullable=False),
    )
    op.create_table(
        "tarp_plan",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("sensor_id", sa.Integer, sa.ForeignKey("sensor.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("levels", sa.JSON, nullable=False),
        sa.Column("source", sa.String(300), nullable=False, server_default=""),
        sa.Column("updated_at", tz, nullable=False),
        sa.Column("updated_by", sa.String(80), nullable=False),
        sa.UniqueConstraint("sensor_id", "version", name="uq_tarp_plan_version"),
    )
    op.create_index("ix_tarp_plan_sensor_id", "tarp_plan", ["sensor_id"])
    op.create_table(
        "escalation",
        sa.Column("id", sa.String(20), primary_key=True),
        sa.Column("asset_id", sa.String(64), sa.ForeignKey("asset.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("sensor_code", sa.String(16), nullable=False),
        sa.Column("level", sa.String(40), nullable=False),
        sa.Column("level_rank", sa.Integer, nullable=False),
        sa.Column("plan_version", sa.Integer, nullable=False),
        sa.Column("triggered_at", tz, nullable=False),
        sa.Column("required_actions", sa.JSON, nullable=False),
        sa.Column("assignee_role", sa.String(80), nullable=False),
        sa.Column("escalation_chain", sa.JSON, nullable=False),
        sa.Column("chain_index", sa.Integer, nullable=False),
        sa.Column("response_time_h", sa.Float, nullable=True),
        sa.Column("deadline", tz, nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("historical", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("trigger", sa.Text, nullable=False, server_default=""),
        sa.Column("value", sa.Float, nullable=True),
        sa.Column("data_quality_caveat", sa.Boolean, nullable=False,
                  server_default=sa.false()),
        sa.Column("last_notify_error", sa.Text, nullable=True),
        sa.Column("created_at", tz, nullable=False),
        sa.Column("updated_at", tz, nullable=False),
        sa.UniqueConstraint("asset_id", "sensor_code", "level", "triggered_at",
                            name="uq_escalation_crossing"),
    )
    op.create_index("ix_escalation_asset_id", "escalation", ["asset_id"])
    op.create_index("ix_escalation_status", "escalation", ["status", "historical"])
    op.create_table(
        "escalation_history",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("escalation_id", sa.String(20),
                  sa.ForeignKey("escalation.id", ondelete="CASCADE"), nullable=False),
        sa.Column("at", tz, nullable=False),
        sa.Column("actor", sa.String(80), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("text", sa.Text, nullable=False, server_default=""),
    )
    op.create_index("ix_escalation_history_escalation_id", "escalation_history",
                    ["escalation_id"])
    op.create_table(
        "audit_event",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("at", tz, nullable=False),
        sa.Column("actor", sa.String(80), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("asset_id", sa.String(64), nullable=True),
        sa.Column("entity_type", sa.String(32), nullable=False),
        sa.Column("entity_id", sa.String(120), nullable=False),
        sa.Column("before", sa.JSON, nullable=True),
        sa.Column("after", sa.JSON, nullable=True),
        sa.Column("note", sa.Text, nullable=False, server_default=""),
    )
    op.create_index("ix_audit_event_asset", "audit_event", ["asset_id", "id"])
    op.create_table(
        "notification_log",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("at", tz, nullable=False),
        sa.Column("asset_id", sa.String(64), nullable=True),
        sa.Column("escalation_id", sa.String(20), nullable=True),
        sa.Column("event", sa.String(40), nullable=False),
        sa.Column("notifier", sa.String(20), nullable=False),
        sa.Column("ok", sa.Boolean, nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("detail", sa.Text, nullable=False, server_default=""),
    )
    op.create_index("ix_notification_log_asset_id", "notification_log", ["asset_id"])
    op.create_index("ix_notification_log_escalation_id", "notification_log",
                    ["escalation_id"])
    if op.get_bind().dialect.name == "sqlite":
        op.execute(NO_UPDATE)
        op.execute(NO_DELETE)


def downgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        op.execute("DROP TRIGGER IF EXISTS audit_event_no_delete")
        op.execute("DROP TRIGGER IF EXISTS audit_event_no_update")
    op.drop_index("ix_notification_log_escalation_id", table_name="notification_log")
    op.drop_index("ix_notification_log_asset_id", table_name="notification_log")
    op.drop_table("notification_log")
    op.drop_index("ix_audit_event_asset", table_name="audit_event")
    op.drop_table("audit_event")
    op.drop_index("ix_escalation_history_escalation_id", table_name="escalation_history")
    op.drop_table("escalation_history")
    op.drop_index("ix_escalation_status", table_name="escalation")
    op.drop_index("ix_escalation_asset_id", table_name="escalation")
    op.drop_table("escalation")
    op.drop_index("ix_tarp_plan_sensor_id", table_name="tarp_plan")
    op.drop_table("tarp_plan")
    op.drop_table("design_envelope")
