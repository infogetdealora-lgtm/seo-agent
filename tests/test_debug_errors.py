"""Handled exceptions are readable from inside the app (parent, 2026-12-05):
the hosting log view stopped rendering, so the database keeps the traceback."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/debug_errors.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.core.debuglog import record_error  # noqa: E402
from app.main import app  # noqa: E402
from app.web import auth  # noqa: E402

client = TestClient(app)


def _admin():
    from app.db.session import SessionLocal
    db = SessionLocal()
    u = db.query(auth.User).filter_by(email="dbg-admin@zuhoor.dev").first()
    if not u:
        u = auth.create_user(db, "dbg-admin@zuhoor.dev", "Passw0rd-dbg", confirmed=True)
        u.is_admin = True
        db.commit()
    db.close()
    return "dbg-admin@zuhoor.dev"


def test_record_error_stores_type_message_and_stack():
    try:
        raise ValueError("boom-from-test")
    except ValueError as e:
        rid = record_error(e, where="unit", path="/x", method="POST",
                           user="u@x.test", extra="k=v")
    assert rid
    from app.db.models import DebugError
    from app.db.session import SessionLocal
    s = SessionLocal()
    row = s.get(DebugError, rid)
    assert row.exc_type == "ValueError"
    assert "boom-from-test" in row.exc_message
    assert "ValueError" in row.stack and row.where == "unit"
    s.close()


def test_admin_can_read_the_rows_and_others_cannot():
    email = _admin()
    client.post("/login", data={"email": email, "password": "Passw0rd-dbg"})
    r = client.get("/admin/debug-errors")
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True and data["count"] >= 1
    assert any("boom-from-test" in (e["message"] or "") for e in data["errors"])

    other = client.__class__(app)
    r2 = other.get("/admin/debug-errors")
    assert r2.status_code == 403
