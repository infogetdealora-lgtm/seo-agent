"""A chunk that ran out of its own budget is not a finished scan.

Run 78 (2026-12-12): a 40-page scan was cut into ten-page chunks, the first
chunk spent the project's 900 s budget, the run was closed 'done' with
__time_budget__ at 10 of 40 pages and the screen said «خلص». The other three
chunks never ran because the auto-resume skipped every 'done' row.
"""
import datetime as dt

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.crawler import job
from app.db.models import Base, Project, CrawlRun, User


def _sf(**run_kw):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    sf = sessionmaker(bind=eng)
    s = sf()
    u = User(email="ch@x.test", password_hash="x", is_active=True, email_confirmed=True)
    s.add(u); s.commit()
    p = Project(name="p", base_url="https://a.test", user_id=u.id)
    s.add(p); s.commit()
    kw = dict(project_id=p.id, status="done", error="__time_budget__",
              pages_count=10, finished_at=dt.datetime.utcnow(),
              frontier=["https://a.test/left"])
    kw.update(run_kw)
    r = CrawlRun(**kw)
    s.add(r); s.commit()
    rid = r.id
    s.close()
    return sf, rid


def _prepare(monkeypatch, sf):
    calls = []
    monkeypatch.setattr("app.db.session.SessionLocal", sf)
    monkeypatch.setattr(job, "launch_crawl_thread",
                        lambda pid, cap, resume_id=None: calls.append((pid, cap, resume_id)))

    class _Timer:
        def __init__(self, delay, fn, args=(), kwargs=None):
            calls.append(("timer", args))

        def start(self):
            pass

    monkeypatch.setattr(job.threading, "Timer", _Timer)
    return calls


def test_a_budget_cut_chunk_is_continued(monkeypatch):
    sf, rid = _sf()
    calls = _prepare(monkeypatch, sf)
    job._auto_resume(1, 40, rid)
    s = sf()
    try:
        r = s.get(CrawlRun, rid)
        assert r.resume_count == 1, "the chunk after a budget cut must be relaunched"
        assert r.error is None and r.status == "running"
    finally:
        s.close()
    assert calls and calls[0][0] == "timer"


def test_a_finished_scan_is_left_alone(monkeypatch):
    sf, rid = _sf(frontier=[])
    calls = _prepare(monkeypatch, sf)
    job._auto_resume(1, 40, rid)
    assert calls == []


def test_a_scan_that_reached_its_cap_is_left_alone(monkeypatch):
    sf, rid = _sf(pages_count=40)
    calls = _prepare(monkeypatch, sf)
    job._auto_resume(1, 40, rid)
    assert calls == []


def test_worker_runner_puts_the_next_chunk_on_the_queue(monkeypatch):
    sf, rid = _sf()
    calls = _prepare(monkeypatch, sf)
    monkeypatch.setattr(job.get_settings(), "crawl_runner", "worker", raising=False)
    job._auto_resume(1, 40, rid)
    s = sf()
    try:
        r = s.get(CrawlRun, rid)
        assert r.status == "queued", "the next chunk must survive the worker process"
        assert r.queue_cap == 40
    finally:
        s.close()
    assert calls == [], "no in-process thread when the queue owns the work"


def test_a_scan_out_of_chunks_is_marked_failed(monkeypatch):
    """«خلص» on a 10-of-40 run is the worst outcome: it reads as a real scan."""
    sf, rid = _sf(resume_count=8)
    calls = _prepare(monkeypatch, sf)
    job._auto_resume(1, 40, rid)
    s = sf()
    try:
        r = s.get(CrawlRun, rid)
        assert r.status == "failed", "an incomplete scan must not read as done"
        assert r.error == "__time_budget__"
    finally:
        s.close()
    assert calls == []


def test_a_chunk_that_fetched_nothing_is_failed_not_looped(monkeypatch):
    """Run 79: five chunks at ~250 s, still 10 of 40, «جارٍ» and a dead button."""
    sf, rid = _sf(status="running", error=None, finished_at=None, pages_count=10)
    calls = _prepare(monkeypatch, sf)
    job._auto_resume(1, 40, rid, pages_at_start=10)
    s = sf()
    try:
        r = s.get(CrawlRun, rid)
        assert r.status == "failed" and r.error == "__stalled__"
    finally:
        s.close()
    assert calls == [], "a stuck scan must not be re-queued forever"


def test_a_chunk_that_fetched_pages_keeps_going(monkeypatch):
    sf, rid = _sf(status="running", error=None, finished_at=None, pages_count=20)
    calls = _prepare(monkeypatch, sf)
    job._auto_resume(1, 40, rid, pages_at_start=10)
    s = sf()
    try:
        r = s.get(CrawlRun, rid)
        assert r.status == "running" and r.resume_count == 1
    finally:
        s.close()
    assert calls and calls[0][0] == "timer"
