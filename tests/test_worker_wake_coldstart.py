"""Why a scan can sit in the queue with nothing running it, and the fix.

Measured 2026-12-11 on production:
  - a sleeping free worker answered a plain GET after 33.67s (11:00 Cairo);
  - the wake was one POST with a 5s client timeout, so our side gave up while
    Render still booted the container - the app came up with no /wake
    delivered (loop_running false, jobs_run 0, uptime 189s);
  - the queued speed run then waited ~5 minutes until a second click woke it.

The fix has two halves, both pinned here:
  1. the wake retries on a ladder that outlasts a cold start;
  2. a row left waiting is visible to the watchdog (queued_seconds), which the
     web's every-minute job uses to call the worker again.
"""
import os
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/speed_wake_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

import httpx

from app.core.crawler import queue as cq
from app.core import pagespeed_queue as pq
from app.db.session import Base, engine, SessionLocal
from app.db.models import PageSpeedResult, Project, User


class _ColdStart:
    """A worker that never answers inside a client timeout, but still boots."""

    timeouts = []
    posts = 0

    def __init__(self, *a, **kw):
        self.timeout = kw.get("timeout")
        _ColdStart.timeouts.append(self.timeout)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, *a, **kw):
        _ColdStart.posts += 1
        raise httpx.ReadTimeout("cold start: no answer inside the client timeout")


class _BootsAfter:
    """Answers only once a client timeout long enough for a cold start is used."""

    def __init__(self, *a, **kw):
        self.timeout = kw.get("timeout")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, *a, **kw):
        if (self.timeout or 0) >= 20:
            return httpx.Response(200, json={"ok": True})
        raise httpx.ReadTimeout("still booting")


def _reset(cls):
    cls.posts = 0
    if hasattr(cls, "timeouts"):
        cls.timeouts = []


def test_the_wake_retries_past_a_cold_start(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)
    _reset(_ColdStart)
    monkeypatch.setattr(httpx, "Client", _ColdStart)
    assert cq.wake("https://worker.example", "secret") is False
    assert _ColdStart.posts == len(cq.WAKE_LADDER)      # every rung tried
    assert _ColdStart.timeouts[0] <= 5.0                # a warm worker answers at once
    assert max(_ColdStart.timeouts) >= 34.0             # outlasts the measured 33.67s


def test_the_first_attempt_stays_short(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)
    _reset(_ColdStart)
    monkeypatch.setattr(httpx, "Client", _ColdStart)
    cq.wake("https://worker.example", "secret")
    assert _ColdStart.timeouts[0] == 5.0


def test_a_wake_that_boots_late_still_succeeds(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda *_: None)
    monkeypatch.setattr(httpx, "Client", _BootsAfter)
    assert cq.wake("https://worker.example", "secret") is True


def test_no_worker_url_is_not_an_error():
    assert cq.wake("", "secret") is False


def _project(db):
    import uuid
    u = User(email=f"wake-{uuid.uuid4().hex[:8]}@test.local", password_hash="!", plan="free")
    db.add(u)
    db.commit()
    p = Project(name="P", base_url="https://example.com", user_id=u.id)
    db.add(p)
    db.commit()
    return p


def test_a_failed_wake_leaves_the_row_queued_and_visible_to_the_watchdog(monkeypatch):
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        p = _project(db)
        row = pq.enqueue(db, p.id, "https://example.com", "mobile")
        monkeypatch.setattr(httpx, "Client", _ColdStart)
        assert cq.wake("https://worker.example", "secret", attempts=1) is False
        again = db.get(PageSpeedResult, row.id)
        assert again.status == "queued"        # nothing claims it on its own
        # ...and the row is what the every-minute watchdog looks at
        assert pq.queued_seconds(db) is not None
        assert pq.queued_seconds(db) >= 0
    finally:
        db.close()


def test_watchdog_sees_no_queue_when_there_is_nothing_waiting():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        assert pq.queued_seconds(db) is None
        assert cq.queued_seconds(db) is None
    finally:
        db.close()
