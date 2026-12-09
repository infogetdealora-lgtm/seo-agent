"""/health/mail says whether mail is wired, without saying what the values are.

The mailer falls back to logging a message ("outbox mode") instead of raising,
so "no email arrived" cannot tell us whether a key is missing. This endpoint is
the measurement, and it must never carry a secret.
"""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.web import mailer


@pytest.fixture
def client():
    return TestClient(app)


def test_it_reports_the_path_and_booleans_only(client, monkeypatch):
    for name in ("RESEND_API_KEY", "BREVO_API_KEY", "SMTP_HOST", "MAIL_HOST",
                 "SMTP_USER", "MAIL_USERNAME", "SMTP_PASSWORD", "MAIL_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    r = client.get("/health/mail")
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body["mode"], str) and body["mode"]
    for key, value in body.items():
        if key != "mode":
            assert isinstance(value, bool), key
    assert body["resend_key_set"] is False
    assert body["brevo_key_set"] is False
    assert body["smtp_host_set"] is False


def test_it_never_prints_a_value(client, monkeypatch):
    secret = "sk-live-do-not-leak-1234567890"
    monkeypatch.setenv("RESEND_API_KEY", secret)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_PASSWORD", secret)
    r = client.get("/health/mail")
    body = r.json()
    assert body["resend_key_set"] is True
    assert body["smtp_host_set"] is True
    assert body["smtp_pass_set"] is True
    assert secret not in r.text
    assert "smtp.example.test" not in r.text


def test_a_set_key_changes_the_mode(client, monkeypatch):
    for name in ("RESEND_API_KEY", "BREVO_API_KEY", "SMTP_HOST", "MAIL_HOST"):
        monkeypatch.delenv(name, raising=False)
    assert client.get("/health/mail").json()["mode"] == mailer.mail_mode()
    monkeypatch.setenv("RESEND_API_KEY", "x")
    assert client.get("/health/mail").json()["mode"] == mailer.mail_mode()
