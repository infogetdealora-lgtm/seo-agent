"""One account per address, whatever the case (parent, 2026-12-05).

A row written in a different case used to be invisible to a case-sensitive
lookup, so signing up again created a second account for the same address and
the person's projects stayed on the row nobody could reach."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/one_account.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth  # noqa: E402

client = TestClient(app)


def _legacy(email):
    """A row exactly as an older write could have left it: mixed case."""
    from app.db.session import SessionLocal
    from app.db.models import User
    db = SessionLocal()
    u = User(email=email, password_hash=auth.hash_password("Passw0rd-one"),
             email_confirmed=True)
    db.add(u)
    db.commit()
    uid = u.id
    db.close()
    return uid


def _rows(email):
    from app.db.session import SessionLocal
    from app.db.models import User
    db = SessionLocal()
    n = db.query(User).all()
    got = [(u.id, u.email) for u in n if u.email.lower() == email.lower()]
    db.close()
    return got


def test_create_user_never_makes_a_second_row_for_one_address():
    from app.db.session import SessionLocal
    db = SessionLocal()
    first = auth.create_user(db, "Case.Test@zuhoor.dev", "Passw0rd-one", confirmed=True)
    second = auth.create_user(db, "case.test@zuhoor.dev", "Passw0rd-one", confirmed=True)
    third = auth.create_user(db, "CASE.TEST@zuhoor.dev", "Passw0rd-one", confirmed=True)
    db.close()
    assert first.id == second.id == third.id
    assert len(_rows("case.test@zuhoor.dev")) == 1


def test_a_legacy_mixed_case_row_can_sign_in():
    _legacy("Legacy.Mixed@zuhoor.dev")
    from app.db.session import SessionLocal
    db = SessionLocal()
    assert auth.check_credentials(db, "legacy.mixed@zuhoor.dev", "Passw0rd-one") is not None
    assert auth.check_credentials(db, "LEGACY.MIXED@zuhoor.dev", "Passw0rd-one") is not None
    db.close()


def test_signup_refuses_when_the_legacy_row_already_confirmed():
    _legacy("Legacy.Signup@gmail.com")
    r = client.post("/signup", data={"email": "legacy.signup@gmail.com"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert "err=exists" in r.headers["location"]
    assert len(_rows("legacy.signup@gmail.com")) == 1


def test_forgot_password_reaches_a_legacy_mixed_case_row():
    uid = _legacy("Legacy.Forgot@zuhoor.dev")
    r = client.post("/forgot", data={"email": "legacy.forgot@zuhoor.dev"},
                    follow_redirects=False)
    assert r.status_code == 303
    from app.db.session import SessionLocal
    from app.db.models import User
    db = SessionLocal()
    row = db.get(User, uid)
    assert row.reset_token
    db.close()


def test_admin_add_refuses_a_legacy_row_instead_of_duplicating():
    from app.db.session import SessionLocal
    db = SessionLocal()
    a = auth.create_user(db, "one-admin@zuhoor.dev", "Passw0rd-one", confirmed=True)
    a.is_admin = True
    db.commit()
    db.close()
    _legacy("Legacy.Admin@zuhoor.dev")
    client.post("/login", data={"email": "one-admin@zuhoor.dev", "password": "Passw0rd-one"})
    r = client.post("/admin/users/add", data={"email": "legacy.admin@zuhoor.dev", "plan": "free"},
                    follow_redirects=False)
    assert r.status_code == 303 and "saved=exists" in r.headers["location"]
    assert len(_rows("legacy.admin@zuhoor.dev")) == 1


def test_both_rows_of_a_legacy_duplicate_can_sign_in():
    """The password decides which row is the person's: a case-sensitive lookup
    would have locked out whoever's hash sits on the other row."""
    old = _legacy("Dup.Person@zuhoor.dev")          # password Passw0rd-one
    from app.db.session import SessionLocal
    from app.db.models import User
    db = SessionLocal()
    fresh = User(email="dup.person@zuhoor.dev",
                 password_hash=auth.hash_password("Passw0rd-two"),
                 email_confirmed=True)
    db.add(fresh)
    db.commit()
    new = fresh.id
    db.close()
    assert old != new

    for password, expected in (("Passw0rd-one", old), ("Passw0rd-two", new)):
        c = TestClient(app)
        r = c.post("/login", data={"email": "DUP.PERSON@zuhoor.dev", "password": password},
                   follow_redirects=False)
        assert r.status_code == 303 and "err" not in r.headers["location"]
        db = SessionLocal()
        assert db.get(User, expected).last_login_at is not None
        db.close()
    assert len(_rows("dup.person@zuhoor.dev")) == 2  # nothing was added or merged


def test_login_still_works_for_a_normal_account():
    from app.db.session import SessionLocal
    db = SessionLocal()
    auth.create_user(db, "normal.person@zuhoor.dev", "Passw0rd-three", confirmed=True)
    db.close()
    c = TestClient(app)
    r = c.post("/login", data={"email": "normal.person@zuhoor.dev", "password": "Passw0rd-three"},
               follow_redirects=False)
    assert r.status_code == 303 and "err" not in r.headers["location"]
    bad = c.post("/login", data={"email": "normal.person@zuhoor.dev", "password": "wrong"},
                 follow_redirects=False)
    assert "err=1" in bad.headers["location"]
