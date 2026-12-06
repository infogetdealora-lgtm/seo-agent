"""The signup page: one width for every control, the plan summary above the
form, and a plan request that goes by email (Ahmed, 2026-12-06: «بالايميل»).

Measured before (live 132038a7): the email field and the submit button were
394px wide against a 440px Google button, the plan summary sat between the
Google button and the form, and the page carried ~200px of dead space under
the content.
"""
import os
import re
from urllib.parse import unquote

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/signup_layout_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
os.environ.setdefault("GOOGLE_CLIENT_ID", "test-client")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test-secret")

from app.core import plans as plan_store  # noqa: E402


def _page(path="/signup?plan=growth"):
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app).get(path).text


def test_plan_request_is_an_email_to_the_site_mailbox():
    html = _page()
    m = re.search(r'href="(mailto:[^"]+)"', html)
    assert m, "no mailto: link on the signup page"
    link = m.group(1)
    assert link.startswith("mailto:info.getdealora@gmail.com?")
    text = unquote(link)
    assert "نمو" in text                     # the plan name travels with the request


def test_the_plan_request_never_promises_price_or_payment():
    for lang in ("ar", "en"):
        plan = {"key": "growth", "name_ar": "نمو", "name_en": "Growth",
                "price_cents": 99900, "currency": "EGP"}
        text = unquote(plan_store.plan_mailto_link(plan, lang).split("?", 1)[1])
        for word in ("EGP", "SAR", "999", "تحويل", "انستاباي", "فودافون", "IBAN", "card"):
            assert word not in text, word


def test_signup_page_has_no_whatsapp_button():
    html = _page()
    assert "wa.me/" not in html
    assert "signup.plan_wa" not in html


def test_plan_summary_comes_before_the_form():
    html = _page()
    assert html.index('class="plan-chosen"') < html.index('action="/signup"')
    assert html.index('class="plan-chosen"') < html.index('auth-card')


def test_google_button_and_form_share_one_card():
    html = _page()
    card = html.index('class="card auth-card"')
    google = html.index('auth/google')
    form = html.index('action="/signup"')
    assert card < google < form, "the Google button and the form are not in one card"


def test_signup_carries_its_own_stylesheet():
    html = _page()
    assert "/static/signup.css" in html


def test_the_activation_sentence_says_what_actually_happens():
    from app import i18n
    ar = i18n.t("signup.plan_note", "ar")
    en = i18n.t("signup.plan_note", "en")
    assert "يُفعَّل الاشتراك بعد وصول التحويل" in ar
    assert "التفعيل بيتم بعد التحويل" not in ar
    assert "activated once the transfer arrives" in en


def test_free_plan_needs_no_email():
    html = _page("/signup?plan=free")
    assert "mailto:" not in html
