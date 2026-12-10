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
    # one live run per project: a row left "running" by an earlier test in this
    # module is the one /status would answer for, not the row this test made
    db.query(CrawlRun).filter(CrawlRun.project_id == pid,
                              CrawlRun.status == "running").update(
        {"status": "done"}, synchronize_session=False)
    db.commit()
    run = CrawlRun(project_id=pid, **kw)
    db.add(run)
    db.commit()
    rid = run.id
    db.close()
    # sqlite reuses row ids once the table is emptied, so a run id from an
    # earlier test in this module can come back with that test's in-memory
    # checklist still attached: drop it before anything reads the status.
    from app.core import progress as pg
    pg.clear(rid)
    pg._runs.pop(rid, None)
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
    # audit sits between 40 and 60: the crawl is the cheap half, the link
    # probe that follows is the expensive one (Fathi, 2026-12-07)
    assert 40 <= body["pct"] < 60, body["pct"]
    pg.clear(rid)


def test_the_crawl_phase_stops_at_forty_percent(site):
    _fresh_status_cache()
    _run(site.pid, status="running", pages_count=10)
    body = site.get(f"/projects/{site.pid}/status").json()
    assert body["status"] == "running"
    assert body["cap"] > 10
    assert body["pct"] == min(40, round(40 * 10 / body["cap"])), body["pct"]


def test_the_link_probe_moves_the_bar_and_reports_its_count(site):
    from app.core import progress as pg

    _fresh_status_cache()
    rid = _run(site.pid, status="running", pages_count=25)
    checks = [{"id": f"c{i}", "ar": f"فحص {i}", "en": f"check {i}"} for i in range(10)]
    pg.init_run(rid, checks)
    pg.audit_start(rid, 25)
    pg.set_links(rid, 34, 210)
    body = site.get(f"/projects/{site.pid}/status").json()
    assert body["phase"] == "links"
    assert body["links_done"] == 34 and body["links_total"] == 210
    # first probe pass: 85 + 7 * (0 + 34/210) -> 86, the band the bar owns
    # while the probe runs (85-99), not a bar frozen at 99
    assert body["pct"] == round(85 + 7 * (34 / 210)), body["pct"]
    assert "34" in body["phase_text"] and "210" in body["phase_text"]
    pg.clear(rid)


def test_a_second_probe_pass_never_pulls_the_bar_backwards(site):
    from app.core import progress as pg

    _fresh_status_cache()
    rid = _run(site.pid, status="running", pages_count=25)
    pg.init_run(rid, [{"id": "c1", "ar": "فحص", "en": "check"}])
    pg.audit_start(rid, 25)
    pg.set_links(rid, 20, 20)
    first = site.get(f"/projects/{site.pid}/status").json()["pct"]
    _fresh_status_cache()
    pg.set_links(rid, 1, 20)  # the next probe check starts its own pass
    second = site.get(f"/projects/{site.pid}/status").json()["pct"]
    assert second >= first, (first, second)
    pg.clear(rid)
