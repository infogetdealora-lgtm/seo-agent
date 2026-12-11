"""The speed queue: enqueue, claim one row, finish, reap."""
import os
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/speed_q_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from app.db.session import Base, engine, SessionLocal
from app.db.models import PageSpeedResult, Project, User
from app.core import pagespeed_queue as pq


def _project(db):
    import uuid
    u = User(email=f"speed-{uuid.uuid4().hex[:8]}@test.local", password_hash="!", plan="free")
    db.add(u); db.commit()
    p = Project(name="P", base_url="https://example.com", user_id=u.id)
    db.add(p); db.commit()
    return p


def test_enqueue_claim_finish_cycle():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        p = _project(db)
        row = pq.enqueue(db, p.id, "https://example.com/a", "desktop")
        assert row.status == "queued" and row.strategy == "desktop"
        got = pq.claim(db, "worker-1")
        assert got is not None and got.id == row.id and got.status == "running"
        assert pq.claim(db, "worker-1") is None          # one row, one claim
        pq.finish(db, got, {"scores": {"performance": 90}, "metrics": {},
                            "field": {}, "audits": [{"id": "x"}]})
        again = db.get(PageSpeedResult, row.id)
        assert again.status == "done" and again.scores["performance"] == 90
        assert again.audits == [{"id": "x"}]
    finally:
        db.close()


def test_failure_is_recorded_on_the_row():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        p = _project(db)
        row = pq.enqueue(db, p.id, "https://example.com/b")
        got = pq.claim(db, "worker-1")
        pq.finish(db, got, None, "HTTP 429")
        again = db.get(PageSpeedResult, row.id)
        assert again.status == "failed" and "429" in again.error
    finally:
        db.close()


def test_bad_strategy_falls_back_to_mobile():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        p = _project(db)
        row = pq.enqueue(db, p.id, "https://example.com/c", "tablet")
        assert row.strategy == "mobile"
    finally:
        db.close()
