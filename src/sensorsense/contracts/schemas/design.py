"""Design envelopes, TARP plans and status, escalations and the audit log."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from ..catalog import DriverName
from .base import Model


class EnvelopePoint(Model):
    x: float | datetime                  # date (basis "time") or driver value (basis "load")
    expected: float
    lower: float
    upper: float


class DesignEnvelopeCreate(Model):
    """Design-predicted behaviour of one instrument (e.g. from FEM output)."""

    basis: Literal["time", "load"]
    load_driver: DriverName | None = None    # required when basis == "load"
    points: list[EnvelopePoint] = Field(min_length=2, max_length=10_000)
    source: str = Field(min_length=1, max_length=300)   # e.g. "FEM run 2024-03, section B"


class DesignEnvelope(DesignEnvelopeCreate):
    id: str
    sensor_code: str
    imported_at: datetime
    imported_by: str


class TarpTrigger(Model):
    kind: Literal["value", "rate", "tof"]   # tof: inverse-velocity time to failure (v0.8)
    basis: Literal["reading", "envelope_margin"] = "reading"
    operator: Literal[">=", "<="]
    threshold: float                     # value: units; rate: units per day; tof: days
    window_days: float | None = Field(None, gt=0)       # rate and tof triggers
    persistence_hours: float = Field(0, ge=0)


class TarpLevelDef(Model):
    name: str = Field(min_length=1, max_length=40)       # e.g. Green / Amber / Red / Black
    rank: int = Field(ge=0)                              # 0 = normal; higher = more severe
    triggers: list[TarpTrigger] = []                     # any trigger raises to this level
    required_actions: list[str] = []
    responsible_role: str = Field("", max_length=80)
    response_time_h: float | None = Field(None, gt=0)
    escalation_chain: list[str] = []                     # next roles if the deadline passes


class TarpPlanCreate(Model):
    levels: list[TarpLevelDef] = Field(min_length=1, max_length=10)
    source: str = Field("", max_length=300)


class TarpPlan(TarpPlanCreate):
    sensor_code: str
    version: int
    updated_at: datetime
    updated_by: str


class TarpCrossing(Model):
    at: datetime
    from_level: str
    to_level: str
    trigger: str                         # human-readable trigger that fired
    value: float | None = None
    data_quality_caveat: bool = False


class TarpStatus(Model):
    sensor_code: str
    level: str | None                    # None when no plan is defined
    rank: int | None
    since: datetime | None = None
    envelope: Literal["inside", "above", "below", "not_covered", "none"] = "none"
    envelope_margin: float | None = None # distance to the nearest bound (units; negative = outside)
    crossings: list[TarpCrossing] = []
    levels: list[str] = []               # ordered level names of the plan


class EscalationAction(Model):
    at: datetime
    actor: str
    kind: Literal["acknowledged", "action", "note", "escalated", "closed", "notified",
                  "notify_failed"]
    text: str = ""


class Escalation(Model):
    id: str
    asset_id: str
    sensor_code: str
    level: str
    triggered_at: datetime
    required_actions: list[str]
    assignee_role: str
    deadline: datetime | None
    status: Literal["open", "acknowledged", "actioned", "closed", "escalated"]
    historical: bool = False             # replayed from past data; not escalated in real time
    history: list[EscalationAction] = []


class EscalationUpdate(Model):
    actor: str = Field(min_length=1, max_length=80)
    action: Literal["acknowledge", "record_action", "note", "close"]
    text: str = Field("", max_length=2000)


class AuditEvent(Model):
    id: int
    at: datetime
    actor: str
    action: str                          # e.g. "alert.ack", "tarp.update", "escalation.close"
    entity_type: str
    entity_id: str
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    note: str = ""


class AuditPage(Model):
    items: list[AuditEvent]
    total: int


# --------------------------------------------------------------------------- time of failure
class TofLinePoint(Model):
    t: datetime
    inverse_velocity: float              # days per instrument unit


class TofWindow(Model):
    window_days: float
    smoothing_days: float | None = None
    status: Literal["accelerating", "not_accelerating", "insufficient_data"]
    predicted_failure: datetime | None = None
    days_to_failure: float | None = None
    r2: float | None = None
    slope: float | None = None
    n_points: int = 0
    fit_line: list[TofLinePoint] = []


class TimeOfFailure(Model):
    """Inverse-velocity (Fukuzono) prediction, one per fit window, with its caveats."""
    sensor_code: str
    method: str = "inverse_velocity"
    as_of: datetime | None = None
    windows: list[TofWindow]
    spread_days: float | None = None     # max - min of the windows' predictions
    series: list[TofLinePoint] = []      # observed inverse velocity, longest window
    caveats: list[str]
