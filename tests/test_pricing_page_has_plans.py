"""«/pricing» must show the four plans, not a placeholder (parent, 2026-12-10).

Measured on 15a97f14: /pricing answered 200 with a 3,012-byte "This page is
being prepared" body while /landing carried the plans (96,494 bytes). Git says
/pricing had no route before 1faf1c3, so the URL was a 404 before the
placeholder - there was never a plans page there to restore. It now redirects
to the one page that owns them.
"""
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/pricing_page.db"

from fastapi.testclient import TestClient  # noqa: E402


def test_pricing_redirects_to_the_plans_page():
    from app.main import app
    c = TestClient(app)
    r = c.get("/pricing", follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"].endswith("/landing")


def test_en_pricing_lands_on_the_same_page():
    from app.main import app
    c = TestClient(app)
    r = c.get("/en/pricing", follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"].endswith("/landing")


def test_the_plans_page_really_carries_the_plans():
    from app.main import app
    c = TestClient(app)
    r = c.get("/landing")
    assert r.status_code == 200
    body = r.text
    # four plan cards, whatever the plan keys are called in this database
    assert body.count("plan-card") >= 4, body.count("plan-card")
