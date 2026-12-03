"""E-mail notifier, configured only through environment variables (no credentials in the repo).

    SENSORSENSE_SMTP_HOST      server host (required)
    SENSORSENSE_SMTP_PORT      port (default 587 with TLS, 25 without)
    SENSORSENSE_SMTP_USER      login user (optional)
    SENSORSENSE_SMTP_PASSWORD  login password (optional; only ever read from the environment)
    SENSORSENSE_SMTP_FROM      sender address (required)
    SENSORSENSE_SMTP_TO        comma-separated recipients (required)
    SENSORSENSE_SMTP_TLS       1 (default) = STARTTLS, 0 = plain
    SENSORSENSE_SMTP_TIMEOUT_S connection timeout (default 10)

Tests pass a fake ``smtp_class``; nothing is ever sent to a real address from tests.
"""

from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage

from .base import NotificationEvent, NotificationResult


class SmtpNotifier:
    name = "smtp"

    def __init__(self, smtp_class=None, env: dict[str, str] | None = None):
        self.smtp_class = smtp_class or smtplib.SMTP
        self.env = env

    def _get(self, key: str, default: str = "") -> str:
        src = self.env if self.env is not None else os.environ
        return str(src.get(f"SENSORSENSE_SMTP_{key}", default)).strip()

    def config(self) -> dict:
        tls = self._get("TLS", "1") not in ("0", "false", "no")
        return {"host": self._get("HOST"), "port": int(self._get("PORT", "587" if tls else "25")),
                "user": self._get("USER"), "password": self._get("PASSWORD"),
                "sender": self._get("FROM"),
                "to": [a.strip() for a in self._get("TO").split(",") if a.strip()],
                "tls": tls, "timeout": float(self._get("TIMEOUT_S", "10"))}

    def message(self, event: NotificationEvent, sender: str, to: list[str]) -> EmailMessage:
        msg = EmailMessage()
        msg["Subject"] = f"[SensorSense] {event.subject}"
        msg["From"] = sender
        msg["To"] = ", ".join(to)
        msg.set_content(event.body)
        return msg

    def send(self, event: NotificationEvent) -> NotificationResult:
        c = self.config()
        missing = [k for k in ("host", "sender", "to") if not c[k]]
        if missing:
            return NotificationResult(self.name, False,
                                      "not configured: set SENSORSENSE_SMTP_" +
                                      ", SENSORSENSE_SMTP_".join(
                                          {"host": "HOST", "sender": "FROM", "to": "TO"}[k]
                                          for k in missing), attempts=0)
        try:
            with self.smtp_class(c["host"], c["port"], timeout=c["timeout"]) as smtp:
                if c["tls"]:
                    smtp.starttls()
                if c["user"]:
                    smtp.login(c["user"], c["password"])
                smtp.send_message(self.message(event, c["sender"], c["to"]))
        except Exception as exc:  # any SMTP / socket error is a failed notification
            return NotificationResult(self.name, False, f"{type(exc).__name__}: {exc}")
        return NotificationResult(self.name, True, f"sent to {len(c['to'])} recipient(s)")
