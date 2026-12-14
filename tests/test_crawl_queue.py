"""The crawl queue: one row, one owner, and a dead worker gives it back."""
import datetime as dt

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.crawler import queue as cq
from app.db.models import Base, CrawlRun, Project


@pytest.fixture()
def db():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    s.add(Project(id=23, user_id=1, name="كوبوناتكم", base_url="https://couponatkom.com"))
    s.commit()
    yield s
    s.close()


def test_enqueue_writes_a_queued_row_with_the_cap(db):
    row = cq.enqueue(db, 23, 40)
    assert row.status == cq.QUEUED
    assert row.queue_cap == 40
    assert row.attempts == 0
    assert row.queued_at is not None
    assert cq.queued_for(db, 23).id == row.id


def test_claim_takes_the_row_and_a_second_claim_finds_nothing(db):
    row = cq.enqueue(db, 23, 40)
    got = cq.claim(db, owner="w1", lease_s=90)
    assert got.id == row.id and got.status == cq.CLAIMED
    assert got.claimed_by == "w1" and got.attempts == 1
    assert got.lease_expires_at > dt.datetime.utcnow()
    assert cq.claim(db, owner="w2") is None


def test_one_live_scan_at_a_time_across_workers(db):
    """Two queued rows, one live lease: the second claim gets nothing.

    Render Free is one 512MB instance. On 2026-12-10 the web and the worker
    each ran a job at the same time (in_flight 2) and both stalled: one crawl
    at 0 of 6 pages, one audit that never started. A live lease is the slot.
    """
    a = cq.enqueue(db, 23, 40)
    b = cq.enqueue(db, 23, 40)
    first = cq.claim(db, owner="w1")
    assert first.id == a.id
    assert cq.claim(db, owner="w2") is None, "a live lease means occupied"
    # the slot frees itself when the first owner's lease dies
    first.lease_expires_at = dt.datetime.utcnow() - dt.timedelta(seconds=1)
    db.commit()
    cq.reap(db)
    second = cq.claim(db, owner="w2")
    assert second is not None and second.id in (a.id, b.id)


def test_an_expired_lease_goes_back_to_the_queue(db):
    row = cq.enqueue(db, 23, 40)
    got = cq.claim(db, owner="dead", lease_s=90)
    got.lease_expires_at = dt.datetime.utcnow() - dt.timedelta(seconds=1)
    db.commit()
    assert cq.reap(db) == 1
    db.refresh(row)
    assert row.status == cq.QUEUED and row.claimed_by is None
    again = cq.claim(db, owner="w2")
    assert again.id == row.id and again.attempts == 2


def test_a_row_at_the_attempt_cap_fails_instead_of_looping(db):
    row = cq.enqueue(db, 23, 40)
    row.attempts = 3
    row.status = cq.CLAIMED
    row.claimed_by = "dead"
    row.lease_expires_at = dt.datetime.utcnow() - dt.timedelta(seconds=1)
    db.commit()
    assert cq.reap(db, max_attempts=3) == 0
    db.refresh(row)
    assert row.status == cq.FAILED and row.error == cq.WORKER_LOST


def test_renew_extends_only_for_the_owner(db):
    row = cq.enqueue(db, 23, 40)
    got = cq.claim(db, owner="w1", lease_s=30)
    before = got.lease_expires_at
    assert cq.renew(db, row.id, "w2", lease_s=90) is False
    assert cq.renew(db, row.id, "w1", lease_s=90) is True
    db.refresh(row)
    assert row.lease_expires_at > before


def test_resume_reuses_the_row_instead_of_queueing_a_second(db):
    old = CrawlRun(project_id=23, status="failed", pages_count=12,
                   frontier=["https://couponatkom.com/a"])
    db.add(old)
    db.commit()
    row = cq.enqueue(db, 23, 40, resume_id=old.id)
    assert row.id == old.id
    assert row.status == cq.QUEUED and row.error is None
    assert row.frontier == ["https://couponatkom.com/a"]
    assert db.query(CrawlRun).count() == 1


def test_stats_reports_depth_in_flight_and_last_job(db):
    cq.enqueue(db, 23, 40)
    running = cq.enqueue(db, 23, 40)
    running.status = "done"
    running.started_at = dt.datetime.utcnow() - dt.timedelta(seconds=42)
    running.finished_at = dt.datetime.utcnow()
    db.commit()
    st = cq.stats(db)
    assert st["queue_depth"] == 1
    assert st["in_flight"] == 0
    assert st["last_job_seconds"] == 42
    assert st["failed_24h"] == 0
    assert st["expired_leases"] == 0


def test_a_wake_without_the_secret_is_refused(monkeypatch):
    from starlette.testclient import TestClient
    from app.config import get_settings
    from app import worker

    monkeypatch.setattr(get_settings(), "worker_secret", "s3cret", raising=False)
    monkeypatch.setattr(worker, "start_loop", lambda: True)
    client = TestClient(worker.app)
    client._csrf_off = True  # the worker is not a browser form; no CSRF token
    assert client.post("/wake").status_code == 403
    assert client.post("/wake", headers={"x-worker-secret": "nope"}).status_code == 403
    ok = client.post("/wake", headers={"x-worker-secret": "s3cret"})
    assert ok.status_code == 200 and ok.json()["ok"] is True


def test_a_wake_with_no_secret_configured_is_refused(monkeypatch):
    from starlette.testclient import TestClient
    from app.config import get_settings
    from app import worker

    monkeypatch.setattr(get_settings(), "worker_secret", "", raising=False)
    monkeypatch.setattr(worker, "start_loop", lambda: True)
    _c = TestClient(worker.app)
    _c._csrf_off = True
    assert _c.post("/wake").status_code == 403


def test_wake_never_raises_when_the_worker_is_unreachable():
    assert cq.wake("http://127.0.0.1:9", "x", timeout_s=0.5) is False
    assert cq.wake("", "") is False


def test_a_row_whose_owner_died_is_work_again(db):
    """An orphaned claimed row must be claimable, not waited out.

    Project 21, run 67 (2026-12-10): the worker claimed it at 17:55, the
    service restarted at 17:59, the lease died at 17:57 — and nothing could
    claim it: the queue only took status='queued', and the stall sweep waits
    seven minutes. The scan sat at 0 of 6 pages.
    """
    row = cq.enqueue(db, 23, 40)
    got = cq.claim(db, owner="dead", lease_s=90)
    assert got.id == row.id
    got.lease_expires_at = dt.datetime.utcnow() - dt.timedelta(seconds=1)
    db.commit()
    again = cq.claim(db, owner="w2", lease_s=90)
    assert again is not None and again.id == row.id
    assert again.claimed_by == "w2"
