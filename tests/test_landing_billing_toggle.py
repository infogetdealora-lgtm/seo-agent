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
