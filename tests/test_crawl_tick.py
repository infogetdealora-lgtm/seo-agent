"""The crawl tick: a few pages, saved, returned - so a sleep cannot kill it.

The crawl runs in a daemon thread inside the web process and Render Free sleeps
the service after 15 minutes without traffic. A thread does not survive that,
and nothing gets to log it. The tick endpoint takes the same run and crawls a
bounded slice, so the job is many short requests instead of one long one.
"""
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/crawl_tick.db"
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

SECRET = "tick-secret"


@pytest.fixture()
def app_with_run(monkeypatch):
    from app.main import app
    from app.config import get_settings
    from app.db.session import Base, engine, SessionLocal

    monkeypatch.setattr(get_settings(), "worker_secret", SECRET, raising=False)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.db.models import CrawlRun, Project, User

    db = SessionLocal()
    user = User(email="tick@example.com", password_hash="x", is_admin=True,
                email_confirmed=True)
    db.add(user)
    db.commit()
    project = Project(user_id=user.id, name="Tick", base_url="https://tick.test",
                      default_language="ar", country="EG")
    db.add(project)
    db.commit()
    run = CrawlRun(project_id=project.id, status="running", pages_count=40,
                   frontier=[f"https://tick.test/p{i}" for i in range(20)])
    db.add(run)
    db.commit()
    ids = {"pid": project.id, "rid": run.id}
    db.close()
    return TestClient(app), ids


def test_a_missing_secret_is_refused(app_with_run):
    c, ids = app_with_run
    assert c.post("/internal/crawl-tick").status_code == 403
    assert c.post("/internal/crawl-tick",
                  headers={"x-worker-secret": "wrong"}).status_code == 403


def test_an_unset_secret_closes_the_endpoint(app_with_run, monkeypatch):
    c, ids = app_with_run
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "worker_secret", "", raising=False)
    r = c.post("/internal/crawl-tick", headers={"x-worker-secret": ""})
    assert r.status_code == 503


def test_the_tick_crawls_a_bounded_slice(app_with_run, monkeypatch):
    c, ids = app_with_run
    from app.core.crawler import crawl as crawl_mod

    calls = {}

    def fake_run_crawl(db, project, **kw):
        calls.update(kw)
        run = kw["resume_run"]
        run.pages_count = 48                      # eight more pages this tick
        run.frontier = run.frontier[8:]
        db.commit()                               # the slice is persisted, as the crawl does
        return run

    monkeypatch.setattr(crawl_mod, "run_crawl", fake_run_crawl)
    r = c.post(f"/internal/crawl-tick?pages=8&run_id={ids['rid']}",
               headers={"x-worker-secret": SECRET})
    assert r.status_code == 200
    body = r.json()
    assert body["processed"] == 8
    assert body["remaining"] == 12
    assert body["done"] is False
    # the slice stops at what is stored plus this tick's pages
    assert calls["max_pages"] == 48
    assert calls["finalize"] is False
    assert calls["time_budget_s"] <= 60


def test_a_second_caller_in_the_same_instant_is_told_busy(app_with_run, monkeypatch):
    c, ids = app_with_run
    from app.core.crawler import tick as tick_mod

    assert tick_mod.TICK_LOCK.acquire(blocking=False)
    try:
        r = c.post(f"/internal/crawl-tick?run_id={ids['rid']}",
                   headers={"x-worker-secret": SECRET})
        assert r.status_code == 200
        assert r.json().get("busy") is True
    finally:
        tick_mod.TICK_LOCK.release()


def test_no_running_crawl_is_an_idle_answer(app_with_run):
    c, ids = app_with_run
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun
    db = SessionLocal()
    db.query(CrawlRun).update({"status": "done"})
    db.commit()
    db.close()
    r = c.post("/internal/crawl-tick", headers={"x-worker-secret": SECRET})
    assert r.status_code == 200
    assert r.json()["idle"] is True and r.json()["done"] is True


def test_a_run_that_reached_its_cap_goes_straight_to_the_audit(app_with_run, monkeypatch):
    """A capped run has no crawl phase left. Before this, the tick saw a
    non-empty frontier, crawled nothing (the ceiling was the cap) and answered
    done=false forever - a scan that could never close."""
    c, ids = app_with_run
    from app.core.crawler import cap as cap_mod, job as job_mod
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun

    db = SessionLocal()
    db.query(CrawlRun).filter_by(id=ids["rid"]).update({"pages_count": 40})
    db.commit()
    db.close()

    monkeypatch.setattr(cap_mod, "crawl_cap", lambda db, user, project: 40)
    ran = {}
    monkeypatch.setattr(job_mod, "run_crawl_job",
                        lambda pid, cap, resume_id=None: ran.update(pid=pid, cap=cap))

    r = c.post(f"/internal/crawl-tick?pages=8&run_id={ids['rid']}",
               headers={"x-worker-secret": SECRET})
    assert r.status_code == 200
    assert r.json()["audit"] is True and r.json()["done"] is True
    assert ran["cap"] == 40
