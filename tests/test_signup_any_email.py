"""Signup accepts any real address, not @gmail.com only (parent, 2026-12-08).

The Gmail-only rule (commit 882e6b3) was launch policy with no technical reason
behind it: the 6-digit code flow mails whatever domain it is given, and the rule
shut out every company that signs up with its own address. What replaces it is a
shape check only — the code is what proves the address is real.
"""
import os
import uuid

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/test_signup_any.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def _addr(domain="couponatkom.com"):
    return f"qa.{uuid.uuid4().hex[:8]}@{domain}"


def _user(email):
    from app.db.session import SessionLocal
    from app.db.models import User
    db = SessionLocal()
    u = db.query(User).filter_by(email=email).first()
    db.close()
    return u


def test_a_company_address_can_sign_up():
    email = _addr("couponatkom.com")
    r = client.post("/signup", data={"email": email}, follow_redirects=False)
    assert r.status_code == 303
    loc = r.headers["location"]
    assert loc.startswith("/verify?") and "purpose=signup" in loc
    assert _user(email) is not None


def test_gmail_still_works():
    email = _addr("gmail.com")
    r = client.post("/signup", data={"email": email}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/verify?")


def test_shapes_that_cannot_be_an_address_are_refused():
    for bad in ("plain-address", "user@localhost", "user@.com", "us er@x.com",
                "user@x..com", "user.@x.com", ".user@x.com", "@x.com"):
        r = client.post("/signup", data={"email": bad}, follow_redirects=False)
        assert r.status_code == 303, bad
        assert "err=invalid" in r.headers["location"], (bad, r.headers["location"])
        if bad.strip():
            assert _user(bad.strip().lower()) is None, bad


def test_the_code_flow_is_untouched():
    """Any domain reaches the same verify step, and its code still signs in."""
    email = _addr("salla-test.sa")
    assert client.post("/signup", data={"email": email},
                       follow_redirects=False).status_code == 303
    from app.db.session import SessionLocal
    from app.web import auth
    db = SessionLocal()
    code = auth.issue_code(db, email, "signup")
    db.close()
    r = client.post("/verify", data={"email": email, "code": code,
                                     "purpose": "signup"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert "err" not in r.headers.get("location", "")
