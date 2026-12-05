import sys, datetime as dt
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.db.models import Base, Project, CrawlRun, User
from app.core.crawler import weekly


def make_sf():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng)


def add_user(sf, email="u@x.test", **kw):
    s = sf()
    base = dict(email=email, password_hash="x", is_active=True,
                email_confirmed=True)
    base.update(kw)
    u = User(**base)
    s.add(u); s.commit(); uid = u.id; s.close()
    return uid


def add_project(sf, uid, name="p1", url="https://a.test"):
    s = sf()
    p = Project(name=name, base_url=url, user_id=uid)
    s.add(p)
    s.commit(); pid = p.id; s.close()
    return pid


@pytest.fixture(autouse=True)
def patch_plans(monkeypatch):
    monkeypatch.setattr(weekly, "plan_limits", lambda u: {"crawl_cap": 100})


def fake_crawl_ok(session, project, max_pages, rps, finalize, **kw):
    # real run_crawl also takes workers= and time_budget_s=

    run = CrawlRun(project_id=project.id, status="running")
    session.add(run); session.commit()
    fake_crawl_ok.calls.append((project.id, max_pages))
    return run
fake_crawl_ok.calls = []


def fake_audit(session, run, base_url):
    return 0


def test_happy_path_uses_plan_cap(monkeypatch):
    sf = make_sf()
    uid = add_user(sf)
    pid = add_project(sf, uid)
    fake_crawl_ok.calls.clear()
    monkeypatch.setattr(weekly, "run_crawl", fake_crawl_ok)
    monkeypatch.setattr(weekly, "run_audit", fake_audit)
    res = weekly.weekly_crawl_all(sf)
    assert res == {pid: "done"}
    # Kareem blocker 1: cap = min(settings.max_crawl_pages=500, plan 100)
    assert fake_crawl_ok.calls == [(pid, 100)]
    s = sf()
    assert s.query(CrawlRun).first().status == "done"
    s.close()


def test_skips_disabled_and_unconfirmed(monkeypatch):
    sf = make_sf()
    u1 = add_user(sf, email="a@x.test", is_active=False)
    u2 = add_user(sf, email="b@x.test", email_confirmed=False)
    p1 = add_project(sf, u1, "p1", "https://a.test")
    p2 = add_project(sf, u2, "p2", "https://b.test")
    monkeypatch.setattr(weekly, "run_crawl",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not crawl")))
    res = weekly.weekly_crawl_all(sf)
    assert res == {p1: "skipped_user", p2: "skipped_user"}


def test_skips_running(monkeypatch):
    sf = make_sf()
    uid = add_user(sf)
    pid = add_project(sf, uid)
    s = sf()
    s.add(CrawlRun(project_id=pid, status="running",
                   started_at=dt.datetime.utcnow()))
    s.commit(); s.close()
    monkeypatch.setattr(weekly, "run_crawl",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not crawl")))
    assert weekly.weekly_crawl_all(sf) == {pid: "skipped_running"}


def test_stale_running_swept_then_crawled(monkeypatch):
    sf = make_sf()
    uid = add_user(sf)
    pid = add_project(sf, uid)
    s = sf()
    s.add(CrawlRun(project_id=pid, status="running",
                   started_at=dt.datetime.utcnow() - dt.timedelta(hours=4)))
    s.commit(); s.close()
    fake_crawl_ok.calls.clear()
    monkeypatch.setattr(weekly, "run_crawl", fake_crawl_ok)
    monkeypatch.setattr(weekly, "run_audit", fake_audit)
    res = weekly.weekly_crawl_all(sf)
    assert res == {pid: "done"}  # stale run no longer blocks
    s = sf()
    old = s.query(CrawlRun).filter_by(status="failed").one()
    assert old.error == "__interrupted__"
    s.close()


def test_overlap_lock():
    sf = make_sf()
    weekly._job_lock.acquire()
    try:
        assert weekly.weekly_crawl_all(sf) == {"_job": "skipped_overlap"}
    finally:
        weekly._job_lock.release()


def test_failed_crawl_no_audit(monkeypatch):
    sf = make_sf()
    uid = add_user(sf)
    pid = add_project(sf, uid)

    def fake_crawl(session, project, max_pages, rps, finalize, **kw):
        run = CrawlRun(project_id=project.id, status="failed")
        session.add(run); session.commit()
        return run

    monkeypatch.setattr(weekly, "run_crawl", fake_crawl)
    monkeypatch.setattr(weekly, "run_audit",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no audit")))
    assert weekly.weekly_crawl_all(sf) == {pid: "failed"}


def test_startup_sweep_age_zero_marks_fresh_running():
    # Service start = every prior crawl thread is dead, so even a run that
    # started minutes ago must flip to interrupted (Kareem, 2026-12-02).
    sf = make_sf()
    uid = add_user(sf)
    pid = add_project(sf, uid)
    s = sf()
    s.add(CrawlRun(project_id=pid, status="running",
                   started_at=dt.datetime.utcnow() - dt.timedelta(minutes=2)))
    s.commit(); s.close()
    # default 3h sweep leaves it alone...
    s = sf()
    assert weekly.cleanup_stale_runs(s) == 0
    s.close()
    # ...but the startup sweep (age 0) marks it interrupted
    s = sf()
    assert weekly.cleanup_stale_runs(s, stale_hours=0) == 1
    run = s.query(CrawlRun).one()
    assert run.status == "failed" and run.error == "__interrupted__"
    assert run.finished_at is not None
    s.close()
