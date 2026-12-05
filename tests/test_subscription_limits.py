"""Plan limits follow the subscription row, not the display field.

Every check measures a real path: the limit dict a page reads, the cancel and
expiry changes with their audit lines, and the 403 a locked service returns.
"""
import datetime as dt
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/sub_limits_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import plans as plan_store  # noqa: E402
from app.core import subscriptions as subs  # noqa: E402
from app.db.models import AdminAudit, Project, Subscription, User  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.web import auth, csrf  # noqa: E402

SIX_CAPS = ["projects", "crawl_cap", "report_issues", "queries", "tasks", "pdf"]
SERVICES = ["svc_gsc", "svc_codes", "svc_opportunities", "svc_analytics",
            "svc_client_report", "svc_ai_visibility"]


def _client(user) -> TestClient:
    c = TestClient(app, follow_redirects=False)
    c.cookies.set("sa_session", auth._signer().dumps({"u": user.email}))
    c.cookies.set(csrf.COOKIE, csrf.token_for(user.email))
    return c


def _mk(db, email, plan="free", overrides=None):
    u = db.query(User).filter_by(email=email).first()
    if not u:
        u = auth.create_user(db, email, "Passw0rd-x", confirmed=True)
    u.plan = plan
    u.is_admin = False
    u.is_active = True
    u.features_locked = False
    u.feature_overrides = overrides or {}
    db.query(Subscription).filter(Subscription.user_id == u.id).delete()
    db.commit()
    return u


def _sub(db, user, plan="growth", status="active", days=30):
    now = subs.utcnow()
    row = Subscription(user_id=user.id, plan_key=plan, status=status,
                       started_at=now - dt.timedelta(days=1),
                       ends_at=now + dt.timedelta(days=days),
                       created_at=now, updated_at=now)
    db.add(row)
    db.commit()
    return row


@pytest.fixture()
def env():
    plan_store.invalidate()
    db = SessionLocal()
    plan_store.ensure_service_map(db)
    plan_store.invalidate()
    free = _mk(db, "sub-free@zuhoor.dev", "free")
    paid = _mk(db, "sub-paid@zuhoor.dev", "free")     # display says free
    over = _mk(db, "sub-over@zuhoor.dev", "free")
    lapse = _mk(db, "sub-lapse@zuhoor.dev", "agency")  # display says agency
    cancel = _mk(db, "sub-cancel@zuhoor.dev", "free")
    _sub(db, paid, "growth")
    _sub(db, over, "growth")
    over.feature_overrides = {"projects": 7}
    db.commit()
    _sub(db, lapse, "growth", days=-1)                # ended yesterday
    _sub(db, cancel, "growth")
    project = Project(name="Sub Limits", base_url="https://sub-limits.example",
                      user_id=paid.id)
    db.add(project)
    db.commit()
    ids = {"free": free.id, "paid": paid.id, "over": over.id,
           "lapse": lapse.id, "cancel": cancel.id,
           "project": project.id, "paid_email": paid.email,
           "free_email": free.email, "over_email": over.email,
           "lapse_email": lapse.email, "cancel_email": cancel.email}
    db.close()
    yield ids
    plan_store.invalidate()
    db = SessionLocal()
    for key in ("free", "paid", "over", "lapse", "cancel"):
        db.query(Subscription).filter(Subscription.user_id == ids[key]).delete()
        db.query(AdminAudit).filter(
            AdminAudit.target_user_id == ids[key]).delete()
    db.query(Project).filter(Project.id == ids["project"]).delete()
    db.commit()
    db.close()


def _user(uid):
    db = SessionLocal()
    try:
        return db.get(User, uid)
    finally:
        db.close()


# ------------------------------------------------------------------- limits
def test_limits_come_from_the_subscription_row(env):
    u = _user(env["paid"])
    growth = next(p for p in plan_store.all_plans() if p["key"] == "growth")
    limits = plan_store.plan_limits(u)
    assert limits["projects"] == growth["features"]["projects"] == 3
    assert limits["tasks"] is True
    assert plan_store.effective_plan_key(u) == "growth"


def test_display_plan_alone_grants_nothing(env):
    u = _user(env["lapse"])          # users.plan says agency, row ended
    limits = plan_store.plan_limits(u)
    assert limits["projects"] == 1   # free
    assert limits["tasks"] is False
    assert plan_store.effective_plan_key(u) == "free"
    assert plan_store.is_free_plan(u) is True


def test_override_still_beats_the_subscription(env):
    u = _user(env["over"])
    assert plan_store.plan_limits(u)["projects"] == 7
    assert plan_store.effective_plan_key(u) == "growth"


def test_cancel_drops_access_at_once_and_is_audited(env):
    db = SessionLocal()
    u = db.get(User, env["cancel"])
    assert plan_store.plan_limits(u)["projects"] == 3
    subs.cancel(db, u, note="client asked", actor=None)
    db.refresh(u)
    assert plan_store.effective_plan_key(u) == "free"
    assert plan_store.plan_limits(u)["projects"] == 1
    row = (db.query(AdminAudit)
           .filter_by(action="subscription.cancel", target_user_id=u.id)
           .order_by(AdminAudit.id.desc()).first())
    assert row is not None
    assert row.detail.get("plan_from") == "growth"
    assert row.detail.get("plan_to") == "free"
    db.close()


# -------------------------------------------------------------------- expiry
def test_expiry_job_closes_only_lapsed_rows(env):
    db = SessionLocal()
    closed = subs.expire_due(db)
    assert len(closed) == 1
    assert closed[0]["user_id"] == env["lapse"]
    assert closed[0]["plan_from"] == "growth" and closed[0]["plan_to"] == "free"
    row = (db.query(Subscription)
           .filter_by(user_id=env["lapse"]).order_by(Subscription.id.desc()).first())
    assert row.status == "expired"
    live = (db.query(Subscription).filter_by(user_id=env["paid"]).first())
    assert live.status == "active"                  # untouched
    audit = (db.query(AdminAudit)
             .filter_by(action="subscription.expire", target_user_id=env["lapse"])
             .order_by(AdminAudit.id.desc()).first())
    assert audit is not None and audit.actor_email == "system:expiry-job"
    assert audit.detail.get("plan_to") == "free"
    db.close()


def test_expiry_job_is_silent_when_nothing_is_due(env):
    db = SessionLocal()
    subs.expire_due(db)                      # close the fixture's lapsed row
    before = db.query(AdminAudit).filter_by(action="subscription.expire").count()
    assert subs.expire_due(db) == []         # second run: nothing left to do
    after = db.query(AdminAudit).filter_by(action="subscription.expire").count()
    assert after == before
    db.close()


# ------------------------------------------------------------- service map
def test_service_map_is_added_to_plans_that_predate_it(env):
    db = SessionLocal()
    from app.db.models import Plan
    free = db.query(Plan).filter_by(key="free").first()
    stripped = {k: v for k, v in (free.features or {}).items()
                if not k.startswith("svc_")}
    free.features = stripped
    db.commit()
    plan_store.invalidate()
    assert plan_store.service_enabled(_user(env["free"]), "svc_gsc") is False
    changed = plan_store.ensure_service_map(db)
    assert any(c.startswith("free:") for c in changed)
    db.refresh(free)
    for key in SERVICES:
        assert free.features[key] is True
    plan_store.invalidate()
    assert plan_store.service_enabled(_user(env["free"]), "svc_gsc") is True
    assert plan_store.ensure_service_map(db) == []       # idempotent
    db.close()


def test_six_existing_keys_and_six_services(env):
    assert plan_store.FEATURE_KEYS[:6] == SIX_CAPS
    assert plan_store.SERVICE_KEYS == SERVICES
    for plan in plan_store.all_plans():
        for key in SERVICES:
            assert plan["features"].get(key) is True


# ------------------------------------------------------------------- gates
def test_locked_service_is_a_403_not_a_page(env):
    free = _user(env["free"])
    db = SessionLocal()
    free = db.get(User, env["free"])
    # the map ships on, so a service closes when the plan or an override says
    # off - the switch itself is what the gate reads
    free.feature_overrides = {key: False for key in SERVICES}
    db.commit()
    db.close()
    plan_store.invalidate()
    db = SessionLocal()
    p = Project(name="Gate Free", base_url="https://gate-free.example",
                user_id=free.id)
    db.add(p)
    db.commit()
    pid = p.id
    db.close()
    c = _client(free)
    try:
        for path in ("/dashboard", "/overview", "/opportunities", "/codes",
                     "/visibility", "/client-report"):
            r = c.get(f"/projects/{pid}{path}")
            assert r.status_code == 403, path
            assert "403" in r.text
    finally:
        db = SessionLocal()
        db.query(Project).filter(Project.id == pid).delete()
        u = db.get(User, env["free"])
        u.feature_overrides = {}
        db.commit()
        db.close()
        plan_store.invalidate()


def test_plan_switch_closes_a_service_for_everyone_on_it(env):
    """The admin turns the service off in the plan itself: every account on
    that plan loses it, with no per-account edit."""
    db = SessionLocal()
    from app.db.models import Plan
    free_row = db.query(Plan).filter_by(key="free").first()
    original = dict(free_row.features or {})
    free_row.features = {**original, "svc_analytics": False}
    db.commit()
    plan_store.invalidate()
    u = db.get(User, env["free"])
    assert plan_store.service_enabled(u, "svc_analytics") is False
    assert plan_store.service_enabled(u, "svc_gsc") is True
    free_row.features = original
    db.commit()
    plan_store.invalidate()
    assert plan_store.service_enabled(u, "svc_analytics") is True
    db.close()


def test_paid_service_opens(env):
    paid = _user(env["paid"])
    c = _client(paid)
    pid = env["project"]
    for path in ("/dashboard", "/overview", "/opportunities"):
        r = c.get(f"/projects/{pid}{path}")
        assert r.status_code in (200, 303), (path, r.status_code)
    r = c.get(f"/projects/{pid}/dashboard")
    assert "403" not in r.text


# ---------------------------------------------------------------- backfill
def test_backfill_gives_a_legacy_paid_account_a_row(env):
    db = SessionLocal()
    u = _mk(db, "sub-legacy@zuhoor.dev", "agency")
    made = subs.backfill_from_plan(db, user_ids=[u.id])
    assert [m["user_id"] for m in made] == [u.id]
    assert plan_store.effective_plan_key(u) == "agency"
    audit = (db.query(AdminAudit).filter_by(action="subscription.backfill",
                                           target_user_id=u.id).first())
    assert audit is not None and audit.detail.get("plan_to") == "agency"
    assert subs.backfill_from_plan(db, user_ids=[u.id]) == []      # idempotent
    db.query(Subscription).filter(Subscription.user_id == u.id).delete()
    db.query(AdminAudit).filter(AdminAudit.target_user_id == u.id).delete()
    db.query(User).filter(User.id == u.id).delete()
    db.commit()
    plan_store.invalidate()
    db.close()


def test_backfill_leaves_an_account_with_history_alone(env):
    db = SessionLocal()
    u = db.get(User, env["cancel"])
    subs.cancel(db, u)                          # a canceled row exists
    assert subs.backfill_from_plan(db, user_ids=[u.id]) == []
    assert plan_store.effective_plan_key(u) == "free"
    db.close()
