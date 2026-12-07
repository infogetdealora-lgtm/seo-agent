"""Plan buttons: WhatsApp when a number is configured, email when it is not.

Spec س-62 (2026-12-07): the page promised WhatsApp while every button opened
mail. One setting decides the channel; with no number the buttons keep the
email path, never a dead link.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/plan_wa_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.core.plans import plan_whatsapp_link  # noqa: E402

client = TestClient(app)


def _landing():
    r = client.get("/landing")
    assert r.status_code == 200
    return r.text


def test_every_plan_button_goes_to_whatsapp_when_a_number_is_set(monkeypatch):
    monkeypatch.setenv("WHATSAPP_NUMBER", "201234567890")
    monkeypatch.setenv("WHATSAPP_DISPLAY", "+20 123 456 7890")
    body = _landing()
    assert body.count('href="https://wa.me/201234567890?text=') >= 4
    assert "اشترك عبر واتساب" in body
    # no plan button keeps the mail path
    assert body.count("plan-cta") >= 4
    for chunk in body.split("plan-cta")[1:]:
        head = chunk[:400]
        assert "mailto:" not in head.split(">")[0]
    # the line under the cards names the same channel the buttons use
    assert "وراسلنا على واتساب" in body
    assert "info.getdealora@gmail.com" not in body.split("plan-cta")[-1].split("</section>")[0]


def test_without_a_number_the_buttons_keep_the_email_path(monkeypatch):
    monkeypatch.delenv("WHATSAPP_NUMBER", raising=False)
    monkeypatch.delenv("SALES_WHATSAPP", raising=False)
    body = _landing()
    assert "https://wa.me/" not in body
    assert "mailto:info.getdealora@gmail.com" in body
    assert "اشترك على الإيميل" in body
    assert "وراسلنا على واتساب" not in body
    assert "info.getdealora@gmail.com" in body


def test_the_message_carries_the_plan_name_and_price_in_both_languages():
    plan = {"key": "start", "name_ar": "بداية", "name_en": "Start",
            "price_cents": 39900, "currency": "EGP"}
    ar = plan_whatsapp_link(plan, "ar", "201234567890")
    en = plan_whatsapp_link(plan, "en", "201234567890")
    assert ar.startswith("https://wa.me/201234567890?text=")
    assert "%D8%A8%D8%AF%D8%A7%D9%8A%D8%A9" in ar          # «بداية» url-encoded
    assert "399" in ar and "EGP" in ar
    assert "Start" in en and "399" in en and "EGP" in en
    assert plan_whatsapp_link(plan, "ar", "") == ""


def test_signup_offers_whatsapp_only_when_it_is_configured(monkeypatch):
    monkeypatch.setenv("WHATSAPP_NUMBER", "201234567890")
    assert "https://wa.me/201234567890" in client.get("/signup").text
    monkeypatch.delenv("WHATSAPP_NUMBER", raising=False)
    monkeypatch.delenv("SALES_WHATSAPP", raising=False)
    assert "wa.me" not in client.get("/signup").text
