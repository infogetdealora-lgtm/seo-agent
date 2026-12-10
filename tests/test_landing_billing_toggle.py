"""Plans on /landing: monthly, yearly and one-time views, prices only.
Yearly = 10 x monthly (the existing «pay 10 months, get 12» promise);
one-time has no price yet and must say so rather than invent one."""
import os
os.environ["DATABASE_URL"] = "sqlite:////tmp/landing_billing_toggle.db"
import re
from fastapi.testclient import TestClient


def _html(lang="ar"):
    from app.main import app
    from app.db.session import Base, engine
    Base.metadata.drop_all(engine); Base.metadata.create_all(engine)
    c = TestClient(app)
    return c.get("/landing?lang=" + lang).text


def test_toggle_and_three_views_per_paid_plan():
    h = _html()
    assert 'id="bill-toggle"' in h and h.count('class="bill-opt') == 3
    for v in ("monthly", "yearly", "one_time"):
        assert h.count(f'data-v="{v}"') == 3, v        # start, growth, agency
    assert "plan.bill" not in h                        # no raw keys


def test_prices_are_the_plan_prices_and_yearly_is_ten_months():
    h = _html()
    for monthly, yearly in (("399", "3990"), ("999", "9990"), ("2299", "22990")):
        assert f"{monthly} EGP" in h and f"{yearly} EGP" in h
    for yearly in ("790", "1990", "4490"):
        assert f"{yearly} SAR" in h


def test_one_time_has_no_invented_price_and_no_phone_number():
    h = _html()
    m = re.findall(r'<div class="plan-price" data-v="one_time" hidden>(.*?)</div>', h, re.S)
    assert len(m) == 3 and all("EGP" not in x and "SAR" not in x for x in m)
    assert "wa.me" not in h and "01554115406" not in h


def test_no_raw_feature_keys_on_the_plan_cards():
    for lang in ("ar", "en"):
        h = _html(lang)
        assert "feat.img_compress" not in h, lang


def test_whatsapp_button_is_in_place_but_has_no_number_until_one_is_given(monkeypatch):
    monkeypatch.delenv("SALES_WHATSAPP", raising=False)
    h = _html()
    assert h.count("plan-wa is-soon") == 3 and "wa.me" not in h
    assert "01554115406" not in h and "1554115406" not in h


def test_whatsapp_button_uses_only_the_number_that_was_given(monkeypatch):
    monkeypatch.setenv("SALES_WHATSAPP", "+20 100 000 0000")
    h = _html()
    assert h.count("https://wa.me/201000000000?text=") == 3
    assert "plan-wa is-soon" not in h and "{plan}" not in h.split('id="plan-cards"')[1].split("<script>")[0]


def test_image_compression_service_is_announced_with_the_limits_the_code_enforces():
    from app.core.imaging import MAX_WIDTH, QUALITY
    from app.web.routes_tools import MAX_UPLOAD
    h = _html()
    assert 'id="img-compress"' in h
    assert f"{MAX_UPLOAD // (1024 * 1024)} MB" in h          # 8 MB
    assert f"{MAX_WIDTH}px" in h                             # 2400px
    assert f"quality </bdi>{QUALITY}" in h or str(QUALITY) in h
    # the two monthly caps come from the plans table, not from the template
    from app.core.plans import DEFAULT_PLANS
    caps = {p["key"]: p["features"]["img_compress"] for p in DEFAULT_PLANS}
    assert f"{caps['free']}</bdi>" in h and f"{caps['start']}</bdi>" in h
    assert caps["free"] == 20 and caps["start"] == 500
    assert "EGP" not in h.split('id="img-compress"')[1].split('id="plans"')[0]  # no price invented
