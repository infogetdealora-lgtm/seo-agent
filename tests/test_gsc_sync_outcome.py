"""A GSC sync must leave a trace: rows on success, the error on failure.

Regression: sync_project could return 0 rows (or raise) and the dashboard just
said "No data yet", with nothing in the UI explaining why.
"""
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/gsc_sync_outcome.db"

import pytest  # noqa: E402


@pytest.fixture()
def db():
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.db.models import Project, Connection

    s = SessionLocal()
    p = Project(user_id=None, name="Sync", base_url="https://example.com",
                default_language="ar", country="EG")
    s.add(p)
    s.commit()
    s.add(Connection(project_id=p.id, type="gsc", status="active",
                     encrypted_credentials="enc", scopes="scope"))
    s.commit()
    yield s, p.id
    s.close()


def test_sync_success_records_rows(db, monkeypatch):
    from app.core.gsc import sync as gsync
    s, pid = db
    monkeypatch.setattr(gsync, "sync_project", lambda d, p, c: 42)
    monkeypatch.setattr(gsync, "read_creds", lambda e: {"property": "sc-domain:example.com"})
    out = gsync.attempt_sync(s, pid)
    assert out == {"ok": True, "rows": 42, "error": None}
    from app.db.models import Connection
    conn = s.query(Connection).filter_by(project_id=pid).first()
    s.refresh(conn)
    assert conn.sync_rows == 42 and conn.sync_error is None
    assert conn.sync_attempted_at is not None


def test_sync_failure_records_error(db, monkeypatch):
    from app.core.gsc import sync as gsync
    s, pid = db

    def boom(d, p, c):
        raise RuntimeError("403 insufficient permission")

    monkeypatch.setattr(gsync, "sync_project", boom)
    out = gsync.attempt_sync(s, pid)
    assert out["ok"] is False and "403" in out["error"]
    from app.db.models import Connection
    conn = s.query(Connection).filter_by(project_id=pid).first()
    s.refresh(conn)
    assert "RuntimeError: 403 insufficient permission" == conn.sync_error
    assert conn.sync_rows == 0
    assert conn.sync_attempted_at is not None


def test_sync_without_property_is_reported(db, monkeypatch):
    from app.core.gsc import sync as gsync
    s, pid = db
    monkeypatch.setattr(gsync, "sync_project", lambda d, p, c: 0)
    monkeypatch.setattr(gsync, "read_creds", lambda e: {})
    out = gsync.attempt_sync(s, pid)
    assert out["ok"] is False
    assert "property" in out["error"]


def test_sync_without_connection_is_reported(db, monkeypatch):
    from app.core.gsc import sync as gsync
    s, pid = db
    from app.db.models import Connection
    s.query(Connection).filter_by(project_id=pid).update({"status": "disconnected"})
    s.commit()
    out = gsync.attempt_sync(s, pid)
    assert out == {"ok": False, "rows": 0, "error": "no active connection"}
