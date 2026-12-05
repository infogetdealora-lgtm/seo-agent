"""The bootstrap must never mint an admin from a mistyped ADMIN_EMAIL.

On 2026-12-05 /admin/audit showed actor=seed_admin creating
`a7m9deid@gmail.coml.com` with is_admin=True on every boot; deleting it by hand
lasted only until the next deploy (four times in one morning). The env value is
matched literally against the owner now, and a broken copy of the owner address
loses its admin role at boot.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/seed_admin_gate.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

from app.main import app  # noqa: E402,F401  (creates the tables at import)
from app.db.session import SessionLocal  # noqa: E402
from app.web import auth  # noqa: E402


def _call(email):
    from app.config import get_settings
    s = get_settings()
    old_e, old_p = s.admin_email, s.admin_password
    try:
        object.__setattr__(s, "admin_email", email)
        object.__setattr__(s, "admin_password", "")
        db = SessionLocal()
        try:
            return auth.seed_admin(db)
        finally:
            db.close()
    finally:
        object.__setattr__(s, "admin_email", old_e)
        object.__setattr__(s, "admin_password", old_p)


def test_a_mistyped_admin_email_creates_no_account():
    from app.db.models import User
    bad = "a7m9deid@gmail.coml.com"
    _call(bad)
    db = SessionLocal()
    assert db.query(User).filter_by(email=bad).first() is None
    db.close()


def test_the_owner_email_creates_the_owner_admin():
    from app.db.models import User
    db = SessionLocal()
    db.query(User).filter_by(email=auth.OWNER_EMAIL).delete()
    db.commit()
    db.close()
    _call(auth.OWNER_EMAIL)
    db = SessionLocal()
    u = db.query(User).filter_by(email=auth.OWNER_EMAIL).first()
    assert u is not None and u.is_admin is True
    db.close()


def test_a_broken_copy_of_the_owner_loses_admin_and_login():
    from app.db.models import User
    db = SessionLocal()
    bad = "a7m9deid@gmail.coml.com"
    db.query(User).filter_by(email=bad).delete()
    u = User(email=bad, password_hash=auth.hash_password("x" * 12),
             is_admin=True, is_active=True, email_confirmed=True)
    db.add(u)
    db.commit()
    stripped = auth.demote_stray_admins(db)
    db.expire_all()
    u = db.query(User).filter_by(email=bad).first()
    assert bad in stripped
    assert u.is_admin is False and u.is_active is False
    db.close()


def test_another_admin_is_reported_not_disabled():
    from app.db.models import User
    db = SessionLocal()
    col = "colleague@zuhoor.dev"
    db.query(User).filter_by(email=col).delete()
    u = User(email=col, password_hash=auth.hash_password("x" * 12),
             is_admin=True, is_active=True, email_confirmed=True)
    db.add(u)
    db.commit()
    auth.demote_stray_admins(db)
    db.expire_all()
    u = db.query(User).filter_by(email=col).first()
    assert u.is_admin is True and u.is_active is True
    db.close()
