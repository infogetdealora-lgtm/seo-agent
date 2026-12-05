"""Free plan report: paid data must be absent from the HTML, not hidden."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/report_locked_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

PW = "Passw0rd-lock"


def _seed(email, plan):
    import datetime as dt
    from app.core import plans as plan_store
    from app.db.models import (CrawlRun, GscQuery, Issue, Opportunity, Page,
                               Plan, Project)
    from app.db.session import SessionLocal
    from app.web import auth

    from app.db.session import Base, engine
    import app.db.models  # noqa: F401
    Base.metadata.create_all(engine)
    db = SessionLocal()
    db.query(Plan).delete()
    db.commit()
    plan_store.ensure_plans(db)
    plan_store.invalidate()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, PW, confirmed=True)
    user.plan = plan
    from app.core import subscriptions as subs
    from app.db.models import Subscription
    db.query(Subscription).filter(Subscription.user_id == user.id).delete()
    db.commit()
    if plan != "free":
        subs.open_period(db, user, plan, note="test fixture")
    p = Project(user_id=user.id, name="lk", base_url="https://lk.test")
    db.add(p)
    db.flush()
    run = CrawlRun(project_id=p.id, status="done", pages_count=1,
                   finished_at=dt.datetime.utcnow())
    db.add(run)
    db.flush()
    pg = Page(crawl_run_id=run.id, url="https://lk.test/first-ok", status_code=200)
    db.add(pg)
    pg2 = Page(crawl_run_id=run.id, url="https://lk.test/locked-only-url", status_code=200)
    db.add(pg2)
    db.flush()
    # content is the first (open) category; technical stays locked on the free plan
    for cid, sev in (("title_missing", "high"), ("h1_missing", "medium")):
        db.add(Issue(crawl_run_id=run.id, page_id=pg.id, check_id=cid, severity=sev, details={}))
    for cid, sev in (("schema_missing", "high"), ("schema_invalid", "medium")):
        db.add(Issue(crawl_run_id=run.id, page_id=pg2.id, check_id=cid, severity=sev, details={}))
    db.add(GscQuery(project_id=p.id, query="zzsecretkeyword", impressions=90, clicks=3,
                    position=4.2, date=dt.datetime.utcnow()))
    db.add(Opportunity(project_id=p.id, type="quick_win", target="zzsecretopportunity",
                       score=5, status="open", evidence={"avg_position": 8}))
    db.commit()
    pid = p.id
    db.close()
    return pid


def _get(email, pid):
    c = TestClient(__import__("app.main", fromlist=["app"]).app)
    r = c.post("/login", data={"email": email, "password": PW}, follow_redirects=False)
    assert r.status_code in (302, 303)
    return c.get(f"/projects/{pid}/report")


def test_free_report_has_no_paid_data_in_html():
    pid = _seed("lock-free@zuhoor.dev", "free")
    html = _get("lock-free@zuhoor.dev", pid).text
    assert "rep-lockbar" in html and "rep-lock" in html
    for secret in ("zzsecretkeyword", "zzsecretopportunity", "locked-only-url"):
        assert secret not in html
    from app.core.audit.base import REGISTRY
    import app.core.audit.checks  # noqa: F401
    # fix steps of locked categories are absent (both languages)
    locked_fixes = [REGISTRY[c].fix_en for c in ("schema_invalid", "schema_missing") if c in REGISTRY]
    locked_fixes += [REGISTRY[c].fix_ar for c in ("schema_invalid", "schema_missing") if c in REGISTRY]
    assert locked_fixes
    for f in locked_fixes:
        assert f and f not in html
    assert 'href="/projects/%d/report.pdf"' % pid not in html
    # the open category carries its full fix steps (the value proof)
    assert REGISTRY["title_missing"].fix_ar in html or REGISTRY["title_missing"].fix_en in html


def test_paid_report_shows_everything():
    pid = _seed("lock-paid@zuhoor.dev", "growth")
    html = _get("lock-paid@zuhoor.dev", pid).text
    assert "rep-lockbar" not in html
    assert "zzsecretkeyword" in html and "zzsecretopportunity" in html
    assert 'href="/projects/%d/report.pdf"' % pid in html


def test_a_features_locked_account_gets_403_from_gated_pages():
    """Ahmed, 2026-12-05 (عرب ورلد): a locked account's services answer 403.

    The lock used to hide the buttons and leave every gated page open, so the
    server still answered 200 with the full page behind a «قريبًا» badge.
    """
    pid = _seed("lock-free@zuhoor.dev", "free")
    from app.db.session import SessionLocal
    from app.db.models import User
    db = SessionLocal()
    u = db.query(User).filter_by(email="lock-free@zuhoor.dev").first()
    u.features_locked = True
    db.commit(); db.close()
    from app.core import plans as plan_store
    plan_store.invalidate()
    try:
        for path in ("/projects/%d/visibility" % pid, "/projects/%d/opportunities" % pid):
            c = TestClient(__import__("app.main", fromlist=["app"]).app)
            c.post("/login", data={"email": "lock-free@zuhoor.dev", "password": PW},
                   follow_redirects=False)
            resp = c.get(path, follow_redirects=False)
            assert resp.status_code == 403, (path, resp.status_code)
    finally:
        db = SessionLocal()
        u = db.query(User).filter_by(email="lock-free@zuhoor.dev").first()
        u.features_locked = False
        db.commit(); db.close()
        plan_store.invalidate()
