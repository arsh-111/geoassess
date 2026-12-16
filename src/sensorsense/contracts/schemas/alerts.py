"""Alert timeline, episodes and acknowledgements (verdicts, field verification)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from .base import Model

AlertSource = Literal["health", "quality", "behaviour", "mspc", "self_check"]


class AlertEpisode(Model):
    id: str
    sensor_code: str | None          # None = asset-level (behaviour / MSPC / self-check)
    source: AlertSource
    level: Literal["WATCH", "ALERT"]
    start: datetime
    end: datetime | None             # None = still active
    title: str
    reasons: list[str]
    peak_z: float | None = None
    acknowledged: bool = False
    acknowledged_by: str | None = None
    acknowledged_at: datetime | None = None
    acknowledgement_note: str | None = None
    verdict: AlertVerdict | None = None
    verdict_by: str | None = None        # who gave the verdict (may differ from acknowledged_by)
    verdict_at: datetime | None = None
    field_cause: FieldCause | None = None    # cause confirmed by a field inspection
    inspected_at: datetime | None = None     # when the inspection took place


class EventMarker(Model):
    """Ground-truth incident (synthetic demo assets only) for comparing with alerts."""

    event_id: str
    category: str
    start: datetime
    description: str
    sensors: list[str]


class AlertTimeline(Model):
    asset_id: str
    start: datetime
    end: datetime
    episodes: list[AlertEpisode]
    events: list[EventMarker] = []


AlertVerdict = Literal["confirmed", "false_alarm", "known_cause"]
# ground truth from a field inspection: what actually caused the alert or finding
FieldCause = Literal["structural", "environmental", "instrument", "telemetry", "unknown"]


class AlertAck(Model):
    acknowledged_by: str = Field(min_length=1, max_length=80)
    note: str = Field("", max_length=500)
    verdict: AlertVerdict | None = None  # analyst's judgement; feeds the behaviour track record
    field_cause: FieldCause | None = None  # field verification (omit to keep the stored one)
    inspected_at: datetime | None = None   # default: now, when field_cause is given
