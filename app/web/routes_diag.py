"""One diagnostic: is outgoing mail configured on this service?

Every field is a boolean, or the name of the path a message would take. No
value leaves the process and nothing is sent. Ahmed, 2026-12-09: the scan
report email was never proven to leave the app, and the mailer falls back to
logging the message ("outbox mode") without raising, so an empty inbox is not
proof that the switch is off.
"""
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.web import mailer

router = APIRouter()


@router.get("/health/mail")
def health_mail():
    return JSONResponse({
        "mode": mailer.mail_mode(),
        "resend_key_set": bool(mailer.resend_configured()),
        "brevo_key_set": bool(mailer.brevo_configured()),
        "smtp_host_set": bool(mailer._host()),
        "smtp_user_set": bool(mailer._user()),
        "smtp_pass_set": bool(mailer._password()),
        "from_set": bool(mailer._env("SMTP_FROM", "MAIL_FROM_ADDRESS")),
    })
