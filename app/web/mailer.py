"""Outgoing email. Uses SMTP env settings when present; otherwise records the
message in the app log (outbox mode) so the flow works end to end before a
mail provider is connected."""
import logging
import os
import smtplib
from email.message import EmailMessage

log = logging.getLogger("seo_agent.mail")
if not log.handlers:
    log.addHandler(logging.StreamHandler())
    log.setLevel(logging.INFO)


def smtp_configured() -> bool:
    return bool(os.environ.get("SMTP_HOST"))


def send_email(to: str, subject: str, body: str) -> bool:
    host = os.environ.get("SMTP_HOST")
    if not host:
        log.info("MAIL OUTBOX to=%s subject=%s body=%s", to, subject, body)
        return False
    msg = EmailMessage()
    msg["From"] = os.environ.get("SMTP_FROM", "no-reply@seo-agent.app")
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    port = int(os.environ.get("SMTP_PORT", "587"))
    try:
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            smtp.starttls()
            user = os.environ.get("SMTP_USER")
            if user:
                smtp.login(user, os.environ.get("SMTP_PASSWORD", ""))
            smtp.send_message(msg)
    except Exception:
        log.exception("MAIL SEND FAILED to=%s", to)
        raise
    return True
