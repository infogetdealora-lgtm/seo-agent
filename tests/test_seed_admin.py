"""The bootstrap runs once, into an empty installation, and then stops.

Items 72/73 (parent, 2026-12-05): seed_admin re-created a phantom super admin
on every boot and swept every ownerless project with it. A running app must not
have a boot step that can hand out admin.
"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import AdminAudit, Base, Project, User
from app.web import auth


def _db(monkeypatch, email=None, password=""):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    S = sessionmaker(bind=eng)

    class _Settings:
        admin_email = auth.OWNER_EMAIL if email is None else email
        admin_password = password

    monkeypatch.setattr(auth, "get_settings", lambda: _Settings())
    return S


def test_first_call_creates_the_owner_and_leaves_a_marker(monkeypatch):
    s = _db(monkeypatch)()
    u = auth.seed_admin(s)
    assert u is not None and u.email == auth.OWNER_EMAIL and u.is_admin
    assert s.query(AdminAudit).filter_by(action="user.admin.bootstrap").count() == 1


def test_second_call_changes_nothing(monkeypatch):
    s = _db(monkeypatch)()
    auth.seed_admin(s)
    owner = s.query(User).filter_by(email=auth.OWNER_EMAIL).first()
    # the owner is demoted and a project loses its owner afterwards
    owner.is_admin = False
    s.add(Project(name="orphan", base_url="https://orphan.test"))
    s.commit()
    audits = s.query(AdminAudit).count()

    out = auth.seed_admin(s)

    s.refresh(owner)
    assert out is not None and out.id == owner.id
    assert owner.is_admin is False, "the second call must not hand admin back"
    assert s.query(Project).filter(Project.user_id.is_(None)).count() == 1
    assert s.query(AdminAudit).count() == audits


def test_it_refuses_when_another_admin_already_exists(monkeypatch):
    s = _db(monkeypatch)()
    s.add(User(email="someone@else.test", password_hash="!", is_admin=True))
    s.commit()

    auth.seed_admin(s)

    assert s.query(User).filter_by(email=auth.OWNER_EMAIL).first() is None
    assert s.query(User).filter(User.is_admin.is_(True)).count() == 1
    assert s.query(AdminAudit).filter_by(action="user.admin.bootstrap").count() == 0


def test_a_typo_in_admin_email_creates_nothing(monkeypatch):
    s = _db(monkeypatch, email="a7m9deid@gmail.coml.com")()
    auth.seed_admin(s)
    assert s.query(User).count() == 0
    assert s.query(AdminAudit).filter_by(action="user.admin.bootstrap").count() == 0
