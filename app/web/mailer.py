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


def _env(*names, default=""):
    """First non-empty value among the accepted names for one setting.

    The Render service was configured with Laravel-style MAIL_* names, while
    the code has always read SMTP_*; both work now, so neither side has to
    rename anything.
    """
    for n in names:
        v = os.environ.get(n)
        if v:
            return v
    return default


def _host():
    return _env("SMTP_HOST", "MAIL_HOST")


def _port():
    return int(_env("SMTP_PORT", "MAIL_PORT", default="587"))


def _user():
    return _env("SMTP_USER", "MAIL_USERNAME")


def _password():
    return _env("SMTP_PASSWORD", "MAIL_PASSWORD")


def _from():
    # The app's own sender identity lives in MAIL_*. While mail goes out over
    # the Resend key that identity must win, because SMTP_FROM may still name
    # the previous provider's mailbox. Without a Resend key the older SMTP_*
    # values keep working exactly as before.
    if _env("RESEND_API_KEY"):
        addr = _env("MAIL_FROM_ADDRESS", "SMTP_FROM", default="no-reply@seo-agent.app")
        name = _env("MAIL_FROM_NAME", "SMTP_FROM_NAME", default="ظهور | Zuhoor")
    else:
        addr = _env("SMTP_FROM", "MAIL_FROM_ADDRESS", default="no-reply@seo-agent.app")
        name = _env("SMTP_FROM_NAME", "MAIL_FROM_NAME", default="ظهور | Zuhoor")
    return name, addr


def _from_header():
    name, addr = _from()
    return f"{name} <{addr}>" if name else addr


def resend_configured() -> bool:
    return bool(_env("RESEND_API_KEY"))


def mail_mode() -> str:
    """Which path an outgoing message would take right now."""
    if resend_configured():
        return "resend-api"
    if brevo_configured():
        return "brevo-api"
    host = _host()
    if host:
        return "smtp:" + host
    return "outbox"


def mail_status() -> dict:
    """What the admin diagnostics screen shows: no secrets, only the shape."""
    name, addr = _from()
    return {
        "mode": mail_mode(),
        "host": _host(),
        "port": _port(),
        "username": _user(),
        "from_address": addr,
        "from_name": name,
        "resend_key": resend_configured(),
        "brevo_key": brevo_configured(),
        "tls": _env("MAIL_ENCRYPTION", "SMTP_ENCRYPTION", default="tls"),
    }


def _send_via_resend(to: str, subject: str, body: str) -> bool:
    """Transactional email over HTTPS (Resend API)."""
    import httpx
    name, addr = _from()
    payload = {"from": f"{name} <{addr}>" if name else addr,
               "to": [to], "subject": subject, "text": body}
    r = httpx.post("https://api.resend.com/emails", json=payload,
                   headers={"Authorization": f"Bearer {_env('RESEND_API_KEY')}",
                            "Content-Type": "application/json"}, timeout=15)
    if r.status_code >= 300:
        log.error("RESEND SEND FAILED to=%s status=%s body=%s", to,
                  r.status_code, r.text[:200])
        r.raise_for_status()
    return True


def smtp_configured() -> bool:
    return bool(_host())


def send_email(to: str, subject: str, body: str) -> bool:
    host = _host()
    if not host:
        log.info("MAIL OUTBOX to=%s subject=%s body=%s", to, subject, body)
        return False
    msg = EmailMessage()
    msg["From"] = _from_header()
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    port = _port()
    try:
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            if _env("MAIL_ENCRYPTION", "SMTP_ENCRYPTION", default="tls") != "none":
                smtp.starttls()
            user = _user()
            if user:
                smtp.login(user, _password())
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
    if resend_configured():
        return _send_via_resend(to, subject, body)
    if brevo_configured():
        return _send_via_brevo(to, subject, body)
    return _send_smtp(to, subject, body)
