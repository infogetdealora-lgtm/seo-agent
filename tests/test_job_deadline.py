"""A job that hangs must not hang forever.

The lease kept being renewed while the worker thread was alive, so a stuck
crawl pinned the queue for 64 hours with expired_leases 0 (Ahmed, 2026-12-09).
One job now has a deadline of its own budget plus the audit's grace: past it the
row goes back to the queue, and /health-detail stops saying ok.
"""
import datetime as dt

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.crawler import queue as cq
from app.db.models import Base, CrawlRun, Project


@pytest.fixture
def db():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    S = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    s = S()
    s.add(Project(id=1, name="P", base_url="https://p.test"))
    s.commit()
    yield s
    s.close()


def _stuck(db, *, age_s=7200, attempts=1, cap=60):
    now = dt.datetime.utcnow()
    run = CrawlRun(project_id=1, status=cq.RUNNING, claimed_by="w-1",
                   claimed_at=now - dt.timedelta(seconds=age_s),
                   lease_expires_at=now + dt.timedelta(seconds=90),
                   attempts=attempts, queue_cap=cap,
                   started_at=now - dt.timedelta(seconds=age_s))
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def test_a_hung_job_goes_back_to_the_queue(db):
    run = _stuck(db, age_s=7200, attempts=1)
    assert cq.reap(db) == 1
    db.refresh(run)
    assert run.status == cq.QUEUED
    assert run.claimed_by is None and run.lease_expires_at is None


def test_at_the_attempt_cap_it_fails_with_a_clear_reason(db):
    run = _stuck(db, age_s=7200, attempts=cq.DEFAULT_MAX_ATTEMPTS)
    cq.reap(db)
    db.refresh(run)
    assert run.status == cq.FAILED
    assert run.error == cq.JOB_TIMEOUT
    assert run.finished_at is not None
    assert run.claimed_by is None


def test_renew_refuses_past_the_deadline(db):
    run = _stuck(db, age_s=7200, attempts=1)
    assert cq.renew(db, run.id, "w-1", lease_s=90, max_s=60) is False
    db.refresh(run)
    assert run.status == cq.QUEUED


def test_a_young_job_is_still_renewed(db):
    run = _stuck(db, age_s=10, attempts=1)
    assert cq.renew(db, run.id, "w-1", lease_s=90, max_s=600) is True


def test_health_names_the_oldest_job_and_flags_it(db):
    run = _stuck(db, age_s=7200, attempts=1)
    st = cq.stats(db)
    assert st["oldest_job_id"] == run.id
    assert st["oldest_job_seconds"] >= 7000
    assert st["job_over_deadline"] is True


def test_health_is_ok_while_the_job_is_young(db):
    _stuck(db, age_s=15, attempts=1)
    st = cq.stats(db)
    assert st["job_over_deadline"] is False
    assert st["job_max_seconds"] == 60 + cq.AUDIT_GRACE_S
