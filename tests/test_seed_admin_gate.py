"""The bootstrap must never mint an admin from a mistyped ADMIN_EMAIL, and it
must run exactly once.

On 2026-12-05 /admin/audit showed actor=seed_admin creating
`a7m9deid@gmail.coml.com` with is_admin=True on every boot; deleting it by hand
lasted only until the next deploy (four times in one morning). The env value is
matched literally against the owner now, and a broken copy of the owner address
loses its admin role at boot. Items 72/73 add the once-only gate: the marker in
admin_audit decides, so a second call changes nothing.

Every test here builds its own empty database in memory: the bootstrap is once
per database, so sharing one would make the tests order-dependent.
"""
import os

os.environ.setdefault("SECRET_KEY", "test-secret-key")

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.db.models import AdminAudit, Base, User  # noqa: E402
from app.web import auth  # noqa: E402


def _fresh():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng)()


def _call(email, db=None):
    """seed_admin with ADMIN_EMAIL swapped for this test only."""
    from app.config import get_settings
    s = get_settings()
    old_e, old_p = s.admin_email, s.admin_password
    db = db or _fresh()
    try:
        object.__setattr__(s, "admin_email", email)
        object.__setattr__(s, "admin_password", "")
        return auth.seed_admin(db)
    finally:
        object.__setattr__(s, "admin_email", old_e)
        object.__setattr__(s, "admin_password", old_p)


def test_a_mistyped_admin_email_creates_no_account():
    db = _fresh()
    bad = "a7m9deid@gmail.coml.com"
    _call(bad, db)
    assert db.query(User).filter_by(email=bad).first() is None
    assert db.query(User).count() == 0
    # nothing was created, so nothing may claim the one-shot marker either
    assert db.query(AdminAudit).filter_by(action="user.admin.bootstrap").count() == 0


def test_the_owner_email_creates_the_owner_admin():
    db = _fresh()
    _call(auth.OWNER_EMAIL, db)
    u = db.query(User).filter_by(email=auth.OWNER_EMAIL).first()
    assert u is not None and u.is_admin is True
    assert db.query(AdminAudit).filter_by(action="user.admin.bootstrap").count() == 1


def test_a_broken_copy_of_the_owner_loses_admin_and_login():
    db = _fresh()
    bad = "a7m9deid@gmail.coml.com"
    db.add(User(email=bad, password_hash=auth.hash_password("x" * 12),
                is_admin=True, is_active=True, email_confirmed=True))
    db.commit()
    stripped = auth.demote_stray_admins(db)
    db.expire_all()
    u = db.query(User).filter_by(email=bad).first()
    assert bad in stripped
    assert u.is_admin is False and u.is_active is False


def test_another_admin_is_reported_not_disabled():
    db = _fresh()
    col = "colleague@zuhoor.dev"
    db.add(User(email=col, password_hash=auth.hash_password("x" * 12),
                is_admin=True, is_active=True, email_confirmed=True))
    db.commit()
    auth.demote_stray_admins(db)
    db.expire_all()
    u = db.query(User).filter_by(email=col).first()
    assert u.is_admin is True and u.is_active is True
