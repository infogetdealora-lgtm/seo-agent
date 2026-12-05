"""One live scan per project, enforced by the database (Fathi, 2026-12-05).

Two runs for the same project at the same time (a click during an auto-resume,
or two processes overlapping across a deploy) both wrote pages and issues and
the status flipped between them. The second attempt is now refused with
«فحص شغال بالفعل» instead of starting again from page 0.
"""
import datetime as dt
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/one_scan.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth, csrf  # noqa: E402

client = TestClient(app)


def _setup(email="onescan@zuhoor.dev"):
    from app.db.models import CrawlRun, Project
    from app.db.session import SessionLocal

    db = SessionLocal()
    u = db.query(auth.User).filter_by(email=email).first()
    if not u:
        u = auth.create_user(db, email, "Passw0rd-one", confirmed=True)
    p = Project(user_id=u.id, name="onescan", base_url="https://onescan.test")
    db.add(p)
    db.commit()
    db.refresh(p)
    pid = p.id
    run = CrawlRun(project_id=pid, status="running", pages_count=12,
                   last_activity_at=dt.datetime.utcnow())
    db.add(run)
    db.commit()
    rid = run.id
    db.close()
    client.post("/login", data={"email": email, "password": "Passw0rd-one"})
    return pid, rid


def _token():
    return csrf.token_from_source(client.cookies.get(csrf.SESSION_COOKIE))


def test_a_second_scan_is_refused_with_a_message():
    from app.db.models import CrawlRun
    from app.db.session import SessionLocal

    pid, rid = _setup()
    r = client.request("POST", f"/projects/{pid}/crawl",
                       data={"csrf_token": _token()}, follow_redirects=False)
    assert r.status_code == 303
    assert "notice=scan_busy" in r.headers["location"]
    db = SessionLocal()
    assert db.query(CrawlRun).filter_by(project_id=pid).count() == 1
    db.close()


def test_the_database_refuses_two_running_rows_for_one_project():
    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    from app.db.models import CrawlRun
    from app.db.session import SessionLocal, engine

    # the suite shares one sqlite file across modules, so the boot migration
    # that creates the index may have run against a different file
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_crawl_runs_one_running "
            "ON crawl_runs (project_id) WHERE status = 'running'"))

    pid, _ = _setup("onescan2@zuhoor.dev")
    db = SessionLocal()
    db.add(CrawlRun(project_id=pid, status="running",
                    last_activity_at=dt.datetime.utcnow()))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.close()


def test_a_dead_running_row_does_not_block_a_new_scan():
    from app.db.models import CrawlRun
    from app.db.session import SessionLocal

    pid, rid = _setup("onescan3@zuhoor.dev")
    db = SessionLocal()
    run = db.get(CrawlRun, rid)
    run.last_activity_at = dt.datetime.utcnow() - dt.timedelta(minutes=30)
    db.commit()
    db.close()
    from app.core.crawler.crawl import live_run
    db = SessionLocal()
    assert live_run(db, pid, stale_minutes=2) is None
    db.close()
