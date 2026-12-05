"""Plan buttons open WhatsApp with the plan name and price pre-filled."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/plan_wa_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from urllib.parse import unquote  # noqa: E402

from app.core import plans as plan_store  # noqa: E402


def _plan(key="growth", price=0):
    return {"key": key, "name_ar": "نمو", "name_en": "Growth",
            "price_cents": price, "currency": "EGP"}


def test_link_carries_plan_name_and_price_state():
    link = plan_store.plan_whatsapp_link(_plan(), "ar", "201234567890")
    assert link.startswith("https://wa.me/201234567890?text=")
    text = unquote(link.split("text=", 1)[1])
    assert "نمو" in text and "يُعلن قريبًا" in text


def test_link_uses_the_real_price_once_it_is_set():
    link = plan_store.plan_whatsapp_link(_plan(price=49900), "en", "+20 123 456 7890")
    assert "201234567890" in link
    text = unquote(link.split("text=", 1)[1])
    assert "Growth" in text and "499 EGP" in text


def test_no_number_means_no_link():
    assert plan_store.plan_whatsapp_link(_plan(), "ar", "") == ""
    assert plan_store.plan_whatsapp_links([_plan()], "ar", "") == {"growth": ""}


def test_message_never_carries_payment_details():
    text = unquote(plan_store.plan_whatsapp_link(_plan(), "ar", "201234567890").split("text=", 1)[1])
    for word in ("انستاباي", "فودافون", "ويسترن", "تحويل", "IBAN", "حساب بنكي"):
        assert word not in text


def test_landing_hides_the_buttons_without_a_number():
    from fastapi.testclient import TestClient
    from app.main import app
    from app.config import get_settings
    get_settings.cache_clear()
    c = TestClient(app)
    html = c.get("/").text
    assert "wa.me/" not in html
    get_settings.cache_clear()
