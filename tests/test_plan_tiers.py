"""The three paid tiers and their limits (Ahmed's pricing copy must match)."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/plan_tiers_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.core import plans as plan_store  # noqa: E402

client = TestClient(app)


@pytest.fixture()
def seeded():
    from app.db.models import Plan
    from app.db.session import SessionLocal
    db = SessionLocal()
    db.query(Plan).delete()
    db.commit()
    plan_store.ensure_plans(db)
    plan_store.invalidate()
    yield db
    db.close()
    plan_store.invalidate()


class U:
    def __init__(self, plan="free", email="u@x.dev", admin=False):
        self.plan, self.email, self.is_admin = plan, email, admin
        self.feature_overrides = None


CAPS = plan_store.FEATURE_KEYS[:6]      # the service switches are on everywhere


def _limits(key):
    return {k: plan_store.plan_limits(U(key))[k] for k in CAPS}


def test_tiers_and_their_numbers(seeded):
    assert _limits("free") == {"projects": 1, "crawl_cap": 25, "report_issues": 5,
                               "queries": 5, "tasks": False, "pdf": False}
    assert _limits("start") == {"projects": 1, "crawl_cap": 100, "report_issues": 20,
                                "queries": 10, "tasks": False, "pdf": True}
    assert _limits("growth") == {"projects": 3, "crawl_cap": 300, "report_issues": 50,
                                 "queries": 50, "tasks": True, "pdf": True}
    assert _limits("agency") == {"projects": 10, "crawl_cap": 1000,
                                 "report_issues": None, "queries": None,
                                 "tasks": True, "pdf": True}


def test_prices_are_the_decided_ones(seeded):
    plans = {p["key"]: p for p in plan_store.all_plans()}
    assert plans["free"]["price_cents"] == 0
    assert plans["start"]["price_cents"] == 39900
    assert plans["growth"]["price_cents"] == 99900
    assert plans["agency"]["price_cents"] == 229900
    assert plans["start"]["features"]["price_sar_cents"] == 7900
    assert plans["growth"]["features"]["price_sar_cents"] == 19900
    assert plans["agency"]["features"]["price_sar_cents"] == 44900
    assert all(plans[k]["features"]["annual_bonus"] for k in ("start", "growth", "agency"))


def test_legacy_keys_read_as_their_replacement(seeded):
    assert plan_store.plan_limits(U("pro"))["crawl_cap"] == 300
    assert plan_store.plan_limits(U("business"))["projects"] == 10
    assert plan_store.plan_limits(U("nonsense"))["crawl_cap"] == 25


def test_no_weekly_plan_copy_on_the_cheaper_tiers(seeded):
    assert plan_store.plan_limits(U("start"))["tasks"] is False
    assert plan_store.plan_limits(U("growth"))["tasks"] is True
    assert plan_store.plan_limits(U("agency"))["tasks"] is True


def test_admin_switches_a_subscriber_to_a_paid_tier():
    """The activation step after the transfer: the admin sets the plan and the
    account's limits change on the next request."""
    from app.web import auth
    from app.db.session import SessionLocal

    c = client
    db = SessionLocal()
    admin = db.query(auth.User).filter_by(is_admin=True).first()
    if not admin:
        admin = auth.create_user(db, "tiers-admin@zuhoor.dev", "Passw0rd-ad",
                                 confirmed=True)
        admin.is_admin = True
        db.commit()
    admin.password_hash = auth.hash_password("Passw0rd-ad")
    sub = db.query(auth.User).filter_by(email="tiers-sub@zuhoor.dev").first()
    if not sub:
        sub = auth.create_user(db, "tiers-sub@zuhoor.dev", "Passw0rd-sb", confirmed=True)
    sub.plan = "free"
    db.commit()
    sub_id, admin_email = sub.id, admin.email
    db.close()

    assert c.post("/login", data={"email": admin_email, "password": "Passw0rd-ad"}).status_code in (200, 303)
    from app.web import csrf
    c.cookies.set(csrf.COOKIE, csrf.token_for(admin_email))
    r = c.post(f"/admin/users/{sub_id}/plan",
               data={"plan": "growth", "csrf_token": csrf.token_for(admin_email)},
               follow_redirects=False)
    assert r.status_code == 303

    db = SessionLocal()
    sub = db.get(auth.User, sub_id)
    assert sub.plan == "growth"
    assert plan_store.plan_limits(sub)["crawl_cap"] == 300
    db.close()
