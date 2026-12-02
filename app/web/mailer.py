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


def brevo_configured() -> bool:
    return bool(os.environ.get("BREVO_API_KEY"))


def _send_via_brevo(to: str, subject: str, body: str) -> bool:
    """Transactional email over HTTPS (Brevo API) — works where SMTP egress
    is blocked (e.g. Render free tier)."""
    import httpx
    sender = os.environ.get("SMTP_FROM", "no-reply@seo-agent.app")
    name, _, addr = sender.partition("<")
    payload = {
        "sender": {"name": name.strip() or "ظهور",
                   "email": addr.rstrip(">").strip() or sender},
        "to": [{"email": to}],
        "subject": subject,
        "textContent": body,
    }
    r = httpx.post("https://api.brevo.com/v3/smtp/email", json=payload,
                   headers={"api-key": os.environ["BREVO_API_KEY"],
                            "accept": "application/json"}, timeout=15)
    if r.status_code >= 300:
        log.error("BREVO SEND FAILED to=%s status=%s body=%s", to,
                  r.status_code, r.text[:200])
        r.raise_for_status()
    return True


_send_smtp = send_email


def send_email(to: str, subject: str, body: str) -> bool:
    if brevo_configured():
        return _send_via_brevo(to, subject, body)
    return _send_smtp(to, subject, body)
