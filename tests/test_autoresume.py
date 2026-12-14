"""Startup auto-resume: a deploy-interrupted crawl comes back by itself."""
import datetime as dt

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.crawler import autoresume
from app.db.models import Base, Project, CrawlRun, User


def _sf(monkeypatch, **run_kw):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    sf = sessionmaker(bind=eng)
    s = sf()
    u = User(email="ar@x.test", password_hash="x", is_active=True, email_confirmed=True)
    s.add(u); s.commit()
    p = Project(name="p", base_url="https://a.test", user_id=u.id)
    s.add(p); s.commit()
    kw = dict(project_id=p.id, status="failed", error="__interrupted__",
              pages_count=132, finished_at=dt.datetime.utcnow())
    kw.update(run_kw)
    r = CrawlRun(**kw)
    s.add(r); s.commit()
    rid = r.id
    s.close()
    return sf, rid


def _launched(monkeypatch):
    calls = []
    # These tests are about the relaunch path. With the auto-tick on (the live
    # default) the row is claimed and left to the tick instead, so the launch is
    # never called and the assertion read 0 launches (2026-12-14).
    from app.core.crawler import autotick
    monkeypatch.setattr(autotick, "enabled", lambda: False)
    monkeypatch.setattr("app.core.crawler.job.launch_crawl_thread",
                        lambda pid, cap, resume_id=None: calls.append((pid, cap, resume_id)))
    return calls


def test_resumes_interrupted_run(monkeypatch):
    sf, rid = _sf(monkeypatch)
    calls = _launched(monkeypatch)
    assert autoresume.resume_interrupted_runs(sf) == [rid]
    assert len(calls) == 1 and calls[0][2] == rid
    s = sf()
    try:
        r = s.get(CrawlRun, rid)
        assert r.status == "running" and r.error is None
        assert r.resume_count == 1
    finally:
        s.close()


def test_ignores_done_and_old_and_empty_runs(monkeypatch):
    for kw in ({"status": "done", "error": None},
               {"pages_count": 0},
               {"finished_at": dt.datetime.utcnow() - dt.timedelta(hours=30)}):
        sf, _ = _sf(monkeypatch, **kw)
        calls = _launched(monkeypatch)
        assert autoresume.resume_interrupted_runs(sf) == []
        assert calls == []


def test_attempt_cap_stops_a_boot_loop(monkeypatch):
    sf, rid = _sf(monkeypatch, resume_count=3)
    calls = _launched(monkeypatch)
    assert autoresume.resume_interrupted_runs(sf, max_attempts=3) == []
    assert calls == []


def test_no_double_resume_while_a_run_is_live(monkeypatch):
    sf, rid = _sf(monkeypatch)
    s = sf()
    s.add(CrawlRun(project_id=s.get(CrawlRun, rid).project_id, status="running"))
    s.commit(); s.close()
    calls = _launched(monkeypatch)
    assert autoresume.resume_interrupted_runs(sf) == []
    assert calls == []


def test_a_running_row_is_resumed_without_a_failed_blip(monkeypatch):
    """A deploy leaves the row 'running' with a dead thread: it is claimed
    straight to running again, never written as failed on the way."""
    sf, rid = _sf(monkeypatch, status="running", error=None, finished_at=None)
    calls = _launched(monkeypatch)
    assert autoresume.resume_interrupted_runs(sf) == [rid]
    s = sf()
    try:
        r = s.get(CrawlRun, rid)
        assert r.status == "running" and r.error is None
    finally:
        s.close()
    assert len(calls) == 1


def test_a_running_row_out_of_attempts_is_closed(monkeypatch):
    sf, rid = _sf(monkeypatch, status="running", error=None, finished_at=None,
                  resume_count=3)
    calls = _launched(monkeypatch)
    assert autoresume.resume_interrupted_runs(sf, max_attempts=3) == []
    s = sf()
    try:
        r = s.get(CrawlRun, rid)
        assert r.status == "failed" and r.error == "__interrupted__"
    finally:
        s.close()
    assert calls == []
