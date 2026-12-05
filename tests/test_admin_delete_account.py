"""Deleting an account must leave no row pointing at it (parent, 2026-12-05).

user_flags (the tour marks) was missing from the delete, so its foreign key
turned the delete into a 500 on any account that had opened the app.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/del_account.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.web import auth  # noqa: E402

client = TestClient(app)


def _admin():
    from app.db.session import SessionLocal
    db = SessionLocal()
    u = db.query(auth.User).filter_by(email="del-admin@zuhoor.dev").first()
    if not u:
        u = auth.create_user(db, "del-admin@zuhoor.dev", "Passw0rd-del", confirmed=True)
    u.is_admin = True
    db.commit()
    db.close()


def _victim(email):
    """An account that used the app: a flag, an ai key, a project with rows."""
    from app.db.session import SessionLocal
    from app.db.models import (Project, UserAiKey, UserFlag, CrawlRun, Page, Issue,
                               ClientEvent, GscQuery, Task)
    db = SessionLocal()
    u = auth.create_user(db, email, "Passw0rd-del", confirmed=True)
    db.add(UserFlag(user_id=u.id, key="tour_done"))
    db.add(UserAiKey(user_id=u.id, provider="gemini", encrypted_key="x", last4="0000"))
    p = Project(user_id=u.id, name="Del project", base_url="https://del.test")
    db.add(p)
    db.commit()
    run = CrawlRun(project_id=p.id)
    db.add(run)
    db.commit()
    db.add(Page(crawl_run_id=run.id, url="https://del.test/a"))
    db.add(Issue(crawl_run_id=run.id, check_id="meta_long", severity="medium"))
    db.add(ClientEvent(project_id=p.id, kind="profile_saved"))
    db.add(GscQuery(project_id=p.id))
    db.add(Task(project_id=p.id))
    db.commit()
    uid, pid = u.id, p.id
    db.close()
    return uid, pid


def _leftovers(uid, pid):
    from sqlalchemy import select
    from app.db.session import Base, SessionLocal
    db = SessionLocal()
    out = {}
    for table in Base.metadata.sorted_tables:
        if "user_id" in table.c:
            n = db.execute(select(table.c.user_id).where(table.c.user_id == uid)).all()
            if n:
                out[table.name] = len(n)
        if "project_id" in table.c:
            n = db.execute(select(table.c.project_id).where(table.c.project_id == pid)).all()
            if n:
                out[table.name] = len(n)
    db.close()
    return out


def test_delete_removes_every_row_that_points_at_the_account():
    _admin()
    uid, pid = _victim("del-victim@zuhoor.dev")
    assert "user_flags" in _leftovers(uid, pid)  # the row that used to block it
    client.post("/login", data={"email": "del-admin@zuhoor.dev", "password": "Passw0rd-del"})
    r = client.post(f"/admin/users/{uid}/delete", follow_redirects=False)
    assert r.status_code == 303 and "saved=deleted" in r.headers["location"]
    assert _leftovers(uid, pid) == {}
    from app.db.session import SessionLocal
    from app.db.models import User
    db = SessionLocal()
    assert db.get(User, uid) is None
    db.close()


def test_a_failing_delete_rolls_back_and_says_so(monkeypatch):
    """A failure half way must leave the account whole and tell the operator,
    never a 500 page with rows already gone."""
    _admin()
    uid, pid = _victim("del-fails@zuhoor.dev")
    import app.web.routes as web_routes

    def boom(db, project_id):
        raise RuntimeError("forced")
    monkeypatch.setattr(web_routes, "_delete_project_data", boom)
    client.post("/login", data={"email": "del-admin@zuhoor.dev", "password": "Passw0rd-del"})
    r = client.post(f"/admin/users/{uid}/delete", follow_redirects=False)
    assert r.status_code == 303 and "saved=delete_failed" in r.headers["location"]
    assert _leftovers(uid, pid) != {}  # nothing was half-deleted
    from app.db.session import SessionLocal
    from app.db.models import User
    db = SessionLocal()
    assert db.get(User, uid) is not None
    db.close()
