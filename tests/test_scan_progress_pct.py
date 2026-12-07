"""The scan bar has to reach 100 when the scan is done.

Ahmed, 2026-12-07: a finished 25-page scan still showed 99% with a dead button,
which reads as "the app is stuck". The percent was capped at 99 for every
status, including done.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/scan_pct.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture()
def site():
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.create_all(engine)
    from app.db.models import Connection, CrawlRun, Project, User
    from app.web.auth import hash_password

    db = SessionLocal()
    for u in db.query(User).filter_by(email="pct@example.com").all():
        for p in db.query(Project).filter_by(user_id=u.id).all():
            db.query(CrawlRun).filter_by(project_id=p.id).delete(synchronize_session=False)
            db.query(Connection).filter_by(project_id=p.id).delete(synchronize_session=False)
            db.query(Project).filter_by(id=p.id).delete(synchronize_session=False)
        db.query(User).filter_by(id=u.id).delete(synchronize_session=False)
    db.commit()
    db.add(User(email="pct@example.com", password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="pct@example.com").first()
    project = Project(user_id=user.id, name="Pct", base_url="https://pct.test",
                      default_language="ar", country="EG")
    db.add(project)
    db.commit()
    pid = project.id
    db.close()

    c = TestClient(app)
    r = c.post("/login", data={"email": "pct@example.com", "password": "Secret123!"},
               follow_redirects=False)
    assert r.status_code == 303
    c.pid = pid
    return c


def _run(pid, **kw):
    from app.db.models import CrawlRun
    from app.db.session import SessionLocal

    db = SessionLocal()
    run = CrawlRun(project_id=pid, **kw)
    db.add(run)
    db.commit()
    rid = run.id
    db.close()
    return rid


def _fresh_status_cache():
    from app.web import routes
    routes._STATUS_CACHE.clear()


def test_a_finished_scan_reads_one_hundred_percent(site):
    _fresh_status_cache()
    _run(site.pid, status="done", pages_count=25)
    body = site.get(f"/projects/{site.pid}/status").json()
    assert body["status"] == "done"
    assert body["pct"] == 100


def test_the_bar_follows_the_checks_during_the_audit(site):
    from app.core import progress as pg

    _fresh_status_cache()
    rid = _run(site.pid, status="running", pages_count=25)
    checks = [{"id": f"c{i}", "ar": f"فحص {i}", "en": f"check {i}"} for i in range(10)]
    pg.init_run(rid, checks)
    pg.audit_start(rid, 25)
    for i in range(5):
        pg.check_done(rid, f"c{i}", 0)
    body = site.get(f"/projects/{site.pid}/status").json()
    assert body["status"] == "running"
    assert 90 <= body["pct"] < 100, body["pct"]
    pg.clear(rid)
