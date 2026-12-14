"""A scan that is claimed and doing nothing must fail loudly, not sit at 0%.

Measured on project 21 (run 61, 2026-12-10): claimed 14:59, pages 0/6, checks
0/112, stage crawl, no error, still "running" minutes later while the screen
showed 0%. last_activity_at could not catch it: the audit heartbeat keeps
writing it, so the row looked alive with no progress at all.
"""
import datetime as dt
import json
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/stalled_run.db"

import pytest  # noqa: E402


@pytest.fixture()
def db():
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    s = SessionLocal()
    yield s
    s.close()


def _run(db, **kw):
    from app.db.models import CrawlRun, Project, User
    from app.web.auth import hash_password
    if not db.query(User).first():
        db.add(User(email="stall@example.com", password_hash=hash_password("Secret123!")))
        db.commit()
    user = db.query(User).first()
    p = Project(user_id=user.id, name="S", base_url="https://example.com")
    db.add(p)
    db.commit()
    claimed = kw.pop("claimed_at")
    row = CrawlRun(project_id=p.id, status="running", pages_count=0,
                   claimed_at=claimed, started_at=kw.pop("started_at"),
                   # the heartbeat is the liveness signal the sweep reads: a row
                   # that was claimed at T and has not been touched since must
                   # carry T, or the sweep sees a beat from "now" and skips it
                   # (2026-12-14: the fixture left last_activity_at empty and the
                   # test read 0 closed runs)
                   last_activity_at=kw.pop("last_activity_at", claimed))
    db.add(row)
    db.commit()
    return row


def test_a_run_claimed_long_ago_with_no_pages_is_closed(db):
    from app.core.crawler.tick import close_stalled
    from app.db.models import CrawlRun
    now = dt.datetime(2026, 12, 10, 12, 0, 0)
    run = _run(db, claimed_at=now - dt.timedelta(minutes=12),
               started_at=now - dt.timedelta(minutes=12))

    assert close_stalled(db, now=now) == 1
    row = db.get(CrawlRun, run.id)
    assert row.status == "failed"
    assert row.error == "__stalled__"
    assert row.finished_at is not None


def test_a_run_that_is_working_is_left_alone(db):
    from app.core.crawler.tick import close_stalled
    from app.db.models import CrawlRun
    now = dt.datetime(2026, 12, 10, 12, 0, 0)
    run = _run(db, claimed_at=now - dt.timedelta(minutes=12),
               started_at=now - dt.timedelta(minutes=12))
    run.pages_count = 3          # it has stored pages: it is crawling
    db.commit()
    assert close_stalled(db, now=now) == 0
    assert db.get(CrawlRun, run.id).status == "running"


def test_a_run_whose_checks_moved_is_left_alone(db):
    from app.core.crawler.tick import close_stalled
    from app.db.models import CrawlRun
    now = dt.datetime(2026, 12, 10, 12, 0, 0)
    run = _run(db, claimed_at=now - dt.timedelta(minutes=12),
               started_at=now - dt.timedelta(minutes=12))
    run.live_checks = json.dumps({"stage": "audit", "checks_done": 7, "checks": []})
    db.commit()
    assert close_stalled(db, now=now) == 0
    assert db.get(CrawlRun, run.id).status == "running"


def test_a_fresh_claim_is_left_alone(db):
    from app.core.crawler.tick import close_stalled
    from app.db.models import CrawlRun
    now = dt.datetime(2026, 12, 10, 12, 0, 0)
    run = _run(db, claimed_at=now - dt.timedelta(seconds=30),
               started_at=now - dt.timedelta(seconds=30))
    assert close_stalled(db, now=now) == 0
    assert db.get(CrawlRun, run.id).status == "running"
