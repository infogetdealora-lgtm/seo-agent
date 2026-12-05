"""A wrong-account project and a broken provider used to answer with the same
generic text. Both are pinned here: the 404 gets its own message, and the
duplicate-account questions are answerable from one admin read (parent, 2026-12-05)."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/admin_lookup.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth  # noqa: E402

client = TestClient(app)


def _user(email, password="Passw0rd-look", admin=False):
    from app.db.session import SessionLocal
    db = SessionLocal()
    u = db.query(auth.User).filter_by(email=email).first()
    if not u:
        u = auth.create_user(db, email, password, confirmed=True)
    u.is_admin = admin
    db.commit()
    db.close()
    return email


def test_lookup_is_admin_only():
    email = _user("look-plain@zuhoor.dev")
    r = client.get(f"/admin/users/lookup?email={email}", follow_redirects=False)
    assert r.status_code in (401, 403)


def test_lookup_returns_row_projects_and_flags():
    admin = _user("look-admin@zuhoor.dev", admin=True)
    target = _user("look-target@zuhoor.dev")
    client.post("/login", data={"email": admin, "password": "Passw0rd-look"})
    r = client.get(f"/admin/users/lookup?email={target}")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["count"] == 1
    row = body["rows"][0]
    assert row["email"] == target
    assert row["project_count"] == 0 and row["project_ids"] == []
    assert row["is_admin"] is False
    assert row["has_password"] is True
    assert "created_at" in row and "last_login_at" in row


def _raw_user(email):
    """create_user lowercases, so a mixed-case row can only be written directly."""
    from app.db.session import SessionLocal
    from app.db.models import User
    db = SessionLocal()
    u = User(email=email, password_hash=auth.hash_password("Passw0rd-look"), email_confirmed=True)
    db.add(u)
    db.commit()
    db.close()
    return email


def test_lookup_matches_case_insensitively_and_reports_exactness():
    admin = _user("look-admin2@zuhoor.dev", admin=True)
    _raw_user("Look-Case@zuhoor.dev")
    client.post("/login", data={"email": admin, "password": "Passw0rd-look"})
    body = client.get("/admin/users/lookup?email=look-case@zuhoor.dev").json()
    assert body["count"] == 1
    assert body["rows"][0]["exact_email"] is False


def test_foreign_project_answers_with_its_own_message():
    from app.db.session import SessionLocal
    from app.db.models import Project
    owner = _user("look-owner@zuhoor.dev")
    intruder = _user("look-intruder@zuhoor.dev")
    db = SessionLocal()
    u = db.query(auth.User).filter_by(email=owner).first()
    p = Project(user_id=u.id, name="Lookup owned", base_url="https://look.test")
    db.add(p)
    db.commit()
    pid = p.id
    db.close()
    client.post("/login", data={"email": intruder, "password": "Passw0rd-look"})
    r = client.post(f"/projects/{pid}/chat/send", json={"message": "hi"})
    assert r.status_code == 404
    body = r.json()
    assert body["ok"] is False
    assert body["code"] == "no_project"
    assert body["message"] and body["message"] != ""
