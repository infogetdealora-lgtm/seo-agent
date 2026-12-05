"""Account settings: password change and self-service deletion.

The page is the signed-in user acting on their own account. Deletion must take
the user's projects with it and must never happen without the typed word.
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import Base, User, Project, UserAiKey
from app.db.session import get_db
from app.main import app
from app.web import auth


@pytest.fixture
def env():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    S = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    s = S()
    a = User(email="a@x.test", password_hash=auth.hash_password("Passw0rd-a"), plan="free",
             is_active=True, email_confirmed=True)
    b = User(email="b@x.test", password_hash=auth.hash_password("Passw0rd-b"), plan="free",
             is_active=True, email_confirmed=True)
    s.add_all([a, b]); s.flush()
    s.add(Project(name="A", base_url="https://a.test", user_id=a.id))
    s.add(UserAiKey(user_id=a.id, provider="openai", encrypted_key="x", last4="abcd"))
    s.commit()

    def _db():
        d = S()
        try:
            yield d
        finally:
            d.close()

    app.dependency_overrides[get_db] = _db
    yield s, a, b
    app.dependency_overrides.clear()


def _c(u):
    c = TestClient(app, follow_redirects=False)
    c.cookies.set("sa_session", auth._signer().dumps({"u": u.email}))
    return c


def test_page_needs_sign_in(env):
    r = TestClient(app, follow_redirects=False).get("/settings/account")
    assert r.status_code in (302, 303, 307)
    assert "/login" in r.headers["location"]


def test_page_renders_for_owner_only(env):
    s, a, b = env
    r = _c(a).get("/settings/account")
    assert r.status_code == 200
    body = r.text
    assert "a@x.test" in body and "b@x.test" not in body


def test_password_change_happy_path(env):
    s, a, b = env
    r = _c(a).post("/settings/account/password",
                   data={"current": "Passw0rd-a", "new": "NewPassw0rd1", "confirm": "NewPassw0rd1"})
    assert r.status_code == 303 and "saved=password" in r.headers["location"]
    s.expire_all()
    row = s.query(User).filter_by(email="a@x.test").one()
    assert auth.verify_password("NewPassw0rd1", row.password_hash)
    assert not auth.verify_password("Passw0rd-a", row.password_hash)


def test_password_change_rejections(env):
    s, a, b = env
    c = _c(a)
    loc = lambda r: r.headers["location"]  # noqa: E731
    assert "err=bad_current" in loc(c.post("/settings/account/password",
                                           data={"current": "wrong", "new": "NewPassw0rd1", "confirm": "NewPassw0rd1"}))
    assert "err=mismatch" in loc(c.post("/settings/account/password",
                                        data={"current": "Passw0rd-a", "new": "NewPassw0rd1", "confirm": "NewPassw0rd2"}))
    assert "err=weak" in loc(c.post("/settings/account/password",
                                    data={"current": "Passw0rd-a", "new": "short", "confirm": "short"}))
    s.expire_all()
    row = s.query(User).filter_by(email="a@x.test").one()
    assert auth.verify_password("Passw0rd-a", row.password_hash)


def test_delete_needs_the_typed_word(env):
    s, a, b = env
    r = _c(a).post("/settings/account/delete", data={"password": "Passw0rd-a", "confirm": "please"})
    assert "err=confirm" in r.headers["location"]
    assert s.query(User).filter_by(email="a@x.test").count() == 1


def test_delete_needs_the_right_password(env):
    s, a, b = env
    r = _c(a).post("/settings/account/delete", data={"password": "nope", "confirm": "DELETE"})
    assert "err=bad_current" in r.headers["location"]
    assert s.query(User).filter_by(email="a@x.test").count() == 1


def test_delete_removes_user_projects_and_keys(env):
    s, a, b = env
    uid = a.id
    r = _c(a).post("/settings/account/delete", data={"password": "Passw0rd-a", "confirm": "delete"})
    assert r.status_code == 303 and "deleted=1" in r.headers["location"]
    assert "sa_session" in r.headers.get("set-cookie", "")
    s.expire_all()
    assert s.query(User).filter_by(email="a@x.test").count() == 0
    assert s.query(Project).filter_by(user_id=uid).count() == 0
    assert s.query(UserAiKey).filter_by(user_id=uid).count() == 0
    # the other account is untouched
    assert s.query(User).filter_by(email="b@x.test").count() == 1
