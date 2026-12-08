"""A QA client account with a working password, for the isolation test
(item ه-٢٨, parent 2026-12-08).

A real account cannot get a password without a code on its own inbox, so an
admin creates the test account and types its password. What matters here: it is
an ordinary (non-admin) account, it owns exactly one project, and it cannot
reach anybody else's project.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/test_client_account.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth  # noqa: E402

client = TestClient(app)


def _admin():
    from app.db.session import SessionLocal
    db = SessionLocal()
    a = auth.create_user(db, "qa-admin@zuhoor.dev", "Passw0rd-admin", confirmed=True)
    a.is_admin = True
    db.commit()
    db.close()
    client.post("/login", data={"email": "qa-admin@zuhoor.dev", "password": "Passw0rd-admin"})


def test_admin_creates_a_one_project_client_account():
    from app.db.session import SessionLocal
    from app.db.models import Project, User
    _admin()
    r = client.post("/admin/test-client", data={
        "email": "qa.client@zuhoor.dev", "password": "Qa-Passw0rd-1",
        "project_name": "QA one project", "base_url": "https://example.com"},
        follow_redirects=False)
    assert r.status_code == 303 and "ok=created" in r.headers["location"]
    db = SessionLocal()
    u = db.query(User).filter_by(email="qa.client@zuhoor.dev").first()
    assert u and not u.is_admin
    projects = db.query(Project).filter_by(user_id=u.id).all()
    assert len(projects) == 1 and projects[0].base_url == "https://example.com"
    other = db.query(Project).filter(Project.user_id != u.id).first()
    other_id = other.id if other else None
    uid = u.id
    db.close()

    # the account signs in with the password the admin set
    client.post("/logout")
    r = client.post("/login", data={"email": "qa.client@zuhoor.dev",
                                    "password": "Qa-Passw0rd-1"},
                    follow_redirects=False)
    assert r.status_code == 303 and "err" not in r.headers.get("location", "")
    # and reaches its own project only
    assert client.get(f"/projects/{projects[0].id}").status_code == 200
    if other_id:
        assert client.get(f"/projects/{other_id}").status_code in (403, 404)


def test_weak_password_is_refused():
    from app.db.session import SessionLocal
    from app.db.models import User
    _admin()
    r = client.post("/admin/test-client", data={
        "email": "qa.weak@zuhoor.dev", "password": "short",
        "project_name": "x", "base_url": "https://example.com"},
        follow_redirects=False)
    assert r.status_code == 303 and "ok=weak" in r.headers["location"]
    db = SessionLocal()
    assert db.query(User).filter_by(email="qa.weak@zuhoor.dev").first() is None
    db.close()
