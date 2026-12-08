"""A QA client account with a working password, for the isolation test
(item ه-٢٨, parent 2026-12-08).

A real account cannot get a password without a code on its own inbox, so an
admin creates the test account and types its password. What matters here: it is
an ordinary (non-admin) account, it owns exactly one project, and it cannot
reach anybody else's project.
"""
import os
import uuid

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
    email = f"qa.client.{uuid.uuid4().hex[:8]}@zuhoor.dev"
    _admin()
    r = client.post("/admin/test-client", data={
        "email": email, "password": "Qa-Passw0rd-1",
        "project_name": "QA one project", "base_url": "https://example.com"},
        follow_redirects=False)
    assert r.status_code == 303 and "ok=created" in r.headers["location"]
    db = SessionLocal()
    u = db.query(User).filter(User.email.like("qa.client.%@zuhoor.dev")).order_by(User.id.desc()).first()
    assert u and not u.is_admin
    projects = db.query(Project).filter_by(user_id=u.id).all()
    assert len(projects) == 1 and projects[0].base_url == "https://example.com"
    other = db.query(Project).filter(Project.user_id != u.id).first()
    other_id = other.id if other else None
    uid = u.id
    db.close()

    # the account signs in with the password the admin set
    client.get("/logout")
    r = client.post("/login", data={"email": email,
                                    "password": "Qa-Passw0rd-1"},
                    follow_redirects=False)
    assert r.status_code == 303 and "err" not in r.headers.get("location", "")
    # and reaches its own project only
    assert client.get(f"/projects/{projects[0].id}").status_code == 200
    if other_id:
        # no redirect-following: a signed-in-but-not-owner request must not
        # land on the project page through a /login bounce
        r2 = client.get(f"/projects/{other_id}", follow_redirects=False)
        assert r2.status_code in (303, 403, 404), r2.status_code
        if r2.status_code == 303:
            assert not r2.headers.get("location", "").startswith(f"/projects/{other_id}")


def test_weak_password_is_refused():
    from app.db.session import SessionLocal
    from app.db.models import User
    _admin()
    r = client.post("/admin/test-client", data={
        "email": f"qa.weak.{uuid.uuid4().hex[:8]}@zuhoor.dev", "password": "short",
        "project_name": "x", "base_url": "https://example.com"},
        follow_redirects=False)
    assert r.status_code == 303 and "ok=weak" in r.headers["location"]
    db = SessionLocal()
    assert db.query(User).filter(User.email.like("qa.weak.%@zuhoor.dev")).count() == 0
    db.close()


def test_the_form_carries_a_csrf_field():
    """A hidden field with an empty value posted a real 403 on live
    (2026-12-08): the template must emit the CSRF global, not a bare name."""
    _admin()
    html = client.get("/admin/test-client").text
    assert 'name="csrf_token"' in html
    assert 'name="csrf_token" value=""' not in html
