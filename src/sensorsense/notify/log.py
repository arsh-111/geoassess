"""The default notifier: writes the notification to the application log."""

from __future__ import annotations

import logging

from .base import NotificationEvent, NotificationResult

log = logging.getLogger("sensorsense.notify")


class LogNotifier:
    name = "log"

    def send(self, event: NotificationEvent) -> NotificationResult:
        log.warning("[%s] %s | %s", event.kind, event.subject, event.body.replace("\n", " | "))
        return NotificationResult(self.name, True, "logged")
