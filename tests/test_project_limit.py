"""Project caps: one company per account, the owner account excepted."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/proj_limit_test.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

import pytest  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)
PW = "Passw0rd-pl"


@pytest.fixture(autouse=True)
def _no_dns(monkeypatch):
    """The URL guard resolves DNS; these fake hosts never resolve."""
    import app.core.netguard as netguard
    monkeypatch.setattr(netguard, "url_check", lambda url: None)


def _user(email="pl-a@zuhoor.dev"):
    from app.core import plans as plan_store
    from app.db.models import Plan, Project
    from app.db.session import SessionLocal
    from app.web import auth

    email = email.lower()
    db = SessionLocal()
    # the test DB outlives a run: reseed the shipped plan defaults
    db.query(Plan).delete()
    db.commit()
    plan_store.ensure_plans(db)
    plan_store.invalidate()
    user = db.query(auth.User).filter_by(email=email).first()
    if not user:
        user = auth.create_user(db, email, PW, confirmed=True)
    user.password_hash = auth.hash_password(PW)
    db.query(Project).filter_by(user_id=user.id).delete()
    db.commit()
    uid = user.id
    db.close()
    client.post("/login", data={"email": email, "password": PW})
    return uid


def _add(name):
    return client.post("/projects",
                       data={"name": name, "base_url": f"https://{name}.test",
                             "platform": "generic"},
                       follow_redirects=False)


def test_ordinary_account_is_capped_at_one_project():
    uid = _user()
    first = _add("one")
    assert first.status_code == 303
    assert "project_limit" not in first.headers["location"]
    assert "one_company" not in first.headers["location"]
    blocked = _add("two")
    assert blocked.status_code == 303
    assert "one_company" in blocked.headers["location"]

    from app.db.models import Project
    from app.db.session import SessionLocal
    db = SessionLocal()
    assert db.query(Project).filter_by(user_id=uid).count() == 1
    db.close()


def test_owner_account_keeps_several_projects():
    uid = _user("A7m9deid@gmail.com")
    for name in ("o1", "o2", "o3", "o4"):
        assert "project_limit" not in _add(name).headers["location"]

    from app.db.models import Project
    from app.db.session import SessionLocal
    db = SessionLocal()
    assert db.query(Project).filter_by(user_id=uid).count() == 4
    db.close()
