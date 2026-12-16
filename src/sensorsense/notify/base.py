"""Notifier protocol and the event / result types every notifier shares."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class NotificationEvent:
    """Something people must hear about (an escalation opened or escalated)."""

    kind: str                              # "escalation.opened" | "escalation.escalated"
    asset_id: str
    subject: str
    body: str
    escalation_id: str | None = None
    sensor_code: str | None = None
    level: str | None = None
    assignee_role: str | None = None
    deadline: datetime | None = None
    required_actions: tuple[str, ...] = ()
    extra: dict = field(default_factory=dict)

    def as_json(self) -> dict:
        d = asdict(self)
        d["deadline"] = self.deadline.isoformat() if self.deadline is not None else None
        d["required_actions"] = list(self.required_actions)
        return d


@dataclass(frozen=True)
class NotificationResult:
    notifier: str
    ok: bool
    detail: str = ""
    attempts: int = 1


@runtime_checkable
class Notifier(Protocol):
    name: str

    def send(self, event: NotificationEvent) -> NotificationResult: ...
