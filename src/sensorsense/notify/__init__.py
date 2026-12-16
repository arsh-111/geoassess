"""Pluggable notifications (v0.6 Phase 2).

``SENSORSENSE_NOTIFIERS`` selects the notifiers, comma-separated from ``log``, ``smtp`` and
``webhook`` (default ``log``). Configuration comes only from environment variables; there are
no credentials in the repository. ``dispatch`` never raises: a failing notifier yields a failed
``NotificationResult`` that the caller records (escalation history and ``notification_log``).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable

from .base import NotificationEvent, NotificationResult, Notifier
from .log import LogNotifier
from .smtp import SmtpNotifier
from .webhook import WebhookNotifier

log = logging.getLogger("sensorsense.notify")
FACTORIES: dict[str, Callable[[], Notifier]] = {"log": LogNotifier, "smtp": SmtpNotifier,
                                                "webhook": WebhookNotifier}
_override: list[Notifier] | None = None


def set_notifiers(notifiers: list[Notifier] | None) -> None:
    """Replace the configured notifiers (tests); ``None`` restores the environment config."""
    global _override
    _override = None if notifiers is None else list(notifiers)


def configured() -> list[Notifier]:
    if _override is not None:
        return list(_override)
    names = [n.strip().lower() for n in os.getenv("SENSORSENSE_NOTIFIERS", "log").split(",")
             if n.strip()]
    out: list[Notifier] = []
    for n in dict.fromkeys(names):
        factory = FACTORIES.get(n)
        if factory is None:
            log.warning("unknown notifier %r in SENSORSENSE_NOTIFIERS (use log, smtp, webhook)",
                        n)
            continue
        out.append(factory())
    return out


def dispatch(event: NotificationEvent) -> list[NotificationResult]:
    """Send ``event`` through every configured notifier. Never raises."""
    try:
        notifiers = configured()
    except Exception as exc:
        log.exception("notifier configuration failed")
        return [NotificationResult("config", False, f"{type(exc).__name__}: {exc}", 0)]
    results = []
    for n in notifiers:
        name = getattr(n, "name", type(n).__name__)
        try:
            r = n.send(event)
            if not isinstance(r, NotificationResult):
                r = NotificationResult(name, bool(r), "")
        except Exception as exc:  # a notifier must never break the caller
            log.exception("notifier %s failed", name)
            r = NotificationResult(name, False, f"{type(exc).__name__}: {exc}")
        if not r.ok:
            log.warning("notification %s via %s failed: %s", event.kind, name, r.detail)
        results.append(r)
    return results


__all__ = ["LogNotifier", "NotificationEvent", "NotificationResult", "Notifier",
           "SmtpNotifier", "WebhookNotifier", "configured", "dispatch", "set_notifiers"]
