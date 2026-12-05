"""Mailer configuration: the app must actually send once a provider is set,
and must say plainly which path it would take while nothing is configured."""
import importlib

import app.web.mailer as mailer


def _fresh(monkeypatch, **env):
    for k in ("SMTP_HOST", "MAIL_HOST", "RESEND_API_KEY", "BREVO_API_KEY",
              "MAIL_FROM_ADDRESS", "MAIL_FROM_NAME", "SMTP_FROM"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return importlib.reload(mailer)


def test_outbox_when_nothing_is_configured(monkeypatch):
    m = _fresh(monkeypatch)
    assert m.mail_mode() == "outbox"
    assert m.send_email("a@b.c", "s", "b") is False


def test_resend_key_wins(monkeypatch):
    m = _fresh(monkeypatch, RESEND_API_KEY="re_x", MAIL_HOST="smtp.resend.com")
    assert m.mail_mode() == "resend-api"
    assert m.mail_status()["resend_key"] is True


def test_laravel_style_smtp_names_are_read(monkeypatch):
    m = _fresh(monkeypatch, MAIL_HOST="smtp.resend.com", MAIL_PORT="587",
               MAIL_USERNAME="resend", MAIL_PASSWORD="k",
               MAIL_FROM_ADDRESS="no-reply@couponatkom.com",
               MAIL_FROM_NAME="كوبوناتكم")
    st = m.mail_status()
    assert st["mode"] == "smtp:smtp.resend.com"
    assert (st["port"], st["username"]) == (587, "resend")
    assert st["from_address"] == "no-reply@couponatkom.com"
    assert "كوبوناتكم" in m._from_header()
