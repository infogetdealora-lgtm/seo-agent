"""A run whose process died must not read "running" on the screen watching it.

Run 45 died inside the visual phase. The phase itself is now wrapped, but a hard
death (the dyno killed mid-crawl) leaves no exception to catch, and the only
watchdog ran when a new scan started - so the project screen polled /status and
was told "running" forever. The poll now closes a run whose heartbeat stopped
(Fathi, item 85, 2026-12-06).
"""
import datetime as dt
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/dead_run_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def _setup(email, *, silent_minutes=10, live=False):
    from app.core import heartbeat
    from app.db.models import CrawlRun, Project
    from app.db.session import SessionLocal
    from app.web import auth

    db = SessionLocal()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, "Passw0rd-dead", confirmed=True)
    proj = Project(user_id=user.id, name="dead", base_url="https://dead.test")
    db.add(proj)
    db.commit()
    db.refresh(proj)
    run = CrawlRun(project_id=proj.id, status="running", pages_count=3,
                   started_at=dt.datetime.utcnow() - dt.timedelta(minutes=silent_minutes + 5),
                   last_activity_at=dt.datetime.utcnow() - dt.timedelta(minutes=silent_minutes))
    db.add(run)
    db.commit()
    pid, rid = proj.id, run.id
    db.close()
    if live:
        with heartbeat._lock:
            heartbeat._live.add(rid)
    return email, pid, rid


def test_a_dead_run_is_closed_by_the_poll_that_watches_it():
    from app.db.models import CrawlRun
    from app.db.session import SessionLocal

    email, pid, rid = _setup("dead-a@zuhoor.dev")
    client.post("/login", data={"email": email, "password": "Passw0rd-dead"})
    r = client.get(f"/projects/{pid}/status")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "failed", body
    assert body["error"] == "__interrupted__"
    db = SessionLocal()
    row = db.query(CrawlRun).filter_by(id=rid).one()
    assert row.status == "failed" and row.finished_at is not None
    db.close()


def test_a_live_thread_is_never_closed_by_the_poll():
    from app.core import heartbeat
    from app.db.models import CrawlRun
    from app.db.session import SessionLocal

    email, pid, rid = _setup("dead-b@zuhoor.dev", live=True)
    try:
        client.post("/login", data={"email": email, "password": "Passw0rd-dead"})
        body = client.get(f"/projects/{pid}/status").json()
        assert body["status"] == "running", body
        db = SessionLocal()
        assert db.query(CrawlRun).filter_by(id=rid).one().status == "running"
        db.close()
    finally:
        with heartbeat._lock:
            heartbeat._live.discard(rid)


def test_a_run_that_is_only_just_silent_is_left_alone():
    from app.db.models import CrawlRun
    from app.db.session import SessionLocal

    email, pid, rid = _setup("dead-c@zuhoor.dev", silent_minutes=0)
    client.post("/login", data={"email": email, "password": "Passw0rd-dead"})
    body = client.get(f"/projects/{pid}/status").json()
    assert body["status"] == "running", body
