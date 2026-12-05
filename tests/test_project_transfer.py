"""Ownership transfer is a write on two accounts, so it is refused from a link
alone, refused without a matching typed address, and refused for the panel's
read-only accounts (parent, 2026-12-05)."""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/transfer.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth  # noqa: E402

client = TestClient(app)


def _user(email, admin=False):
    from app.db.session import SessionLocal
    db = SessionLocal()
    u = db.query(auth.User).filter_by(email=email).first()
    if not u:
        u = auth.create_user(db, email, "Passw0rd-tx", confirmed=True)
    u.is_admin = admin
    db.commit()
    db.close()
    return email


def _project(email, name="Tx project"):
    from app.db.session import SessionLocal
    from app.db.models import Project
    db = SessionLocal()
    u = db.query(auth.User).filter_by(email=email).first()
    p = Project(user_id=u.id, name=name, base_url="https://tx.test")
    db.add(p)
    db.commit()
    pid = p.id
    db.close()
    return pid


def _owner(pid):
    from app.db.session import SessionLocal
    from app.db.models import Project, User
    db = SessionLocal()
    p = db.get(Project, pid)
    email = db.get(User, p.user_id).email if p.user_id else None
    db.close()
    return email


def test_preview_is_read_only_and_admin_only():
    admin = _user("tx-admin@zuhoor.dev", admin=True)
    a = _user("tx-a@zuhoor.dev")
    _user("tx-b@zuhoor.dev")
    pid = _project(a)
    assert client.get(f"/admin/projects/{pid}/transfer?to_email=tx-b@zuhoor.dev",
                      follow_redirects=False).status_code in (303, 401, 403)
    client.post("/login", data={"email": admin, "password": "Passw0rd-tx"})
    r = client.get(f"/admin/projects/{pid}/transfer?to_email=tx-b@zuhoor.dev")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert r.json()["from"]["email"] == a
    assert _owner(pid) == a  # preview changed nothing


def test_transfer_needs_the_typed_address_to_match():
    admin = _user("tx-admin@zuhoor.dev", admin=True)
    a = _user("tx-a@zuhoor.dev")
    _user("tx-b@zuhoor.dev")
    pid = _project(a)
    client.post("/login", data={"email": admin, "password": "Passw0rd-tx"})
    r = client.post(f"/admin/projects/{pid}/transfer",
                    data={"to_email": "tx-b@zuhoor.dev", "confirm": "tx-a@zuhoor.dev"},
                    follow_redirects=False)
    assert r.status_code == 303 and "transfer_confirm" in r.headers["location"]
    assert _owner(pid) == a


def test_transfer_moves_and_audits():
    admin = _user("tx-admin@zuhoor.dev", admin=True)
    a = _user("tx-a@zuhoor.dev")
    b = _user("tx-b@zuhoor.dev")
    pid = _project(a)
    client.post("/login", data={"email": admin, "password": "Passw0rd-tx"})
    r = client.post(f"/admin/projects/{pid}/transfer",
                    data={"to_email": b, "confirm": b}, follow_redirects=False)
    assert r.status_code == 303 and "saved=transferred" in r.headers["location"]
    assert _owner(pid) == b
    from app.core import subscriptions as subs
    from app.db.session import SessionLocal
    db = SessionLocal()
    rows = subs.entries(db, limit=5, action="project.transfer")
    db.close()
    assert rows and rows[0].target_email == b


def test_transfer_refuses_a_read_only_account_on_either_side():
    admin = _user("tx-admin@zuhoor.dev", admin=True)
    a = _user("tx-a@zuhoor.dev")
    _user("a7m9deid@gmail.com")  # the panel's read-only account
    pid = _project(a)
    client.post("/login", data={"email": admin, "password": "Passw0rd-tx"})
    r = client.post(f"/admin/projects/{pid}/transfer",
                    data={"to_email": "a7m9deid@gmail.com", "confirm": "a7m9deid@gmail.com"},
                    follow_redirects=False)
    assert r.status_code == 303 and "transfer_protected" in r.headers["location"]
    assert _owner(pid) == a


def test_transfer_refuses_unknown_target_and_self():
    admin = _user("tx-admin@zuhoor.dev", admin=True)
    a = _user("tx-a@zuhoor.dev")
    pid = _project(a)
    client.post("/login", data={"email": admin, "password": "Passw0rd-tx"})
    r = client.post(f"/admin/projects/{pid}/transfer",
                    data={"to_email": "nobody@zuhoor.dev", "confirm": "nobody@zuhoor.dev"},
                    follow_redirects=False)
    assert "transfer_bad_target" in r.headers["location"]
    r = client.post(f"/admin/projects/{pid}/transfer",
                    data={"to_email": a, "confirm": a}, follow_redirects=False)
    assert "transfer_self" in r.headers["location"]
    assert _owner(pid) == a
