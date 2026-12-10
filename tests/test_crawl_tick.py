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


def _queued_row(pid):
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun
    db = SessionLocal()
    # one scan in the whole queue: the fixture's own run is closed first
    db.query(CrawlRun).update({"status": "done"})
    db.commit()
    row = CrawlRun(project_id=pid, status="queued", queue_cap=40, attempts=0,
                   frontier=[f"https://tick.test/q{i}" for i in range(30)],
                   pages_count=0)
    db.add(row)
    db.commit()
    rid = row.id
    db.close()
    return rid


def test_two_ticks_cannot_take_the_same_row(app_with_run):
    """The mandatory one: two callers reach for the same queued row at the same
    instant. The claim is a conditional UPDATE, so exactly one wins and the
    other walks away with nothing - never two crawls of one scan."""
    from app.core.crawler import tick
    from app.db.session import SessionLocal

    _, ids = app_with_run
    rid = _queued_row(ids["pid"])

    a, b = SessionLocal(), SessionLocal()
    try:
        first = tick._claim(a)
        second = tick._claim(b)
    finally:
        a.close()
        b.close()

    winners = [x for x in (first, second) if x is not None]
    assert len(winners) == 1, "exactly one claim may win"
    assert winners[0][0].id == rid
    assert winners[0][0].claimed_by == tick.tick_owner()


def test_a_row_under_a_live_lease_is_left_to_its_owner(app_with_run):
    """The worker is really working on it: a live lease means hands off. The
    tick must not audit the same run a second time on one 512MB instance."""
    import datetime as dt
    from app.core.crawler import tick
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun

    c, ids = app_with_run
    db = SessionLocal()
    (db.query(CrawlRun).filter_by(id=ids["rid"])
     .update({"status": "running", "claimed_by": "worker-1",
              "lease_expires_at": dt.datetime.utcnow() + dt.timedelta(seconds=90)}))
    db.commit()
    db.close()

    out = tick.tick_once(db=SessionLocal(), pages=8)
    assert out["skipped"] is True and out["reason"] == "leased"


def test_a_tick_hands_the_row_back_to_the_queue(app_with_run, monkeypatch):
    """A safety net, not a second runner: after one slice the row goes back to
    queued with its attempts untouched, so the worker takes it the moment it
    wakes."""
    from app.core.crawler import crawl as crawl_mod, tick
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun

    _, ids = app_with_run
    rid = _queued_row(ids["pid"])

    def fake_run_crawl(db, project, **kw):
        run = kw["resume_run"]
        run.pages_count = 8
        run.frontier = run.frontier[8:]
        db.commit()
        return run

    monkeypatch.setattr(crawl_mod, "run_crawl", fake_run_crawl)
    db = SessionLocal()
    try:
        out = tick.tick_once(db=db, pages=8)
    finally:
        db.close()
    assert out["processed"] == 8 and out["handed_back"] is True

    db = SessionLocal()
    row = db.get(CrawlRun, rid)
    assert row.status == "queued"
    assert row.claimed_by is None and row.lease_expires_at is None
    assert (row.attempts or 0) == 0, "a tick must not eat the attempt budget"
    db.close()


def test_a_done_run_with_no_finish_stamp_says_unknown(app_with_run):
    """An old run must never lend its date to a newer one. When the newest
    done run has no finish stamp the screen says «غير معروف»."""
    from app.db.session import SessionLocal
    from app.db.models import CrawlRun
    from app.web.routes_gsc import _dash_scan_at

    _, ids = app_with_run
    db = SessionLocal()
    db.query(CrawlRun).update({"status": "done", "finished_at": None})
    db.commit()
    try:
        assert _dash_scan_at(db, ids["pid"], "ar") == "غير معروف"
    finally:
        db.close()
