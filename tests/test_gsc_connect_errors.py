"""Connecting Search Console must never fail silently.

Ahmed, 2026-12-07: every site failed to connect and the app dropped the user on
the home page with nothing written. The callback now sends a named reason to the
page that has the button, and renders it in both languages.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/gsc_connect_errors.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture()
def site():
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    # never drop the shared test database: clean only this module's own rows
    Base.metadata.create_all(engine)
    from app.db.models import Connection, CrawlRun, Project, User
    from app.web.auth import hash_password

    db = SessionLocal()
    for u in db.query(User).filter_by(email="gscerr@example.com").all():
        for p in db.query(Project).filter_by(user_id=u.id).all():
            db.query(CrawlRun).filter_by(project_id=p.id).delete(synchronize_session=False)
            db.query(Connection).filter_by(project_id=p.id).delete(synchronize_session=False)
            db.query(Project).filter_by(id=p.id).delete(synchronize_session=False)
        db.query(User).filter_by(id=u.id).delete(synchronize_session=False)
    db.commit()

    db.add(User(email="gscerr@example.com", password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="gscerr@example.com").first()
    project = Project(user_id=user.id, name="Err", base_url="https://err.test",
                      default_language="ar", country="EG")
    db.add(project)
    db.commit()
    db.add(CrawlRun(project_id=project.id, status="done"))
    db.commit()
    pid = project.id
    db.close()

    c = TestClient(app)
    r = c.post("/login", data={"email": "gscerr@example.com", "password": "Secret123!"},
               follow_redirects=False)
    assert r.status_code == 303
    c.pid = pid
    return c


def _state(pid, salt="gsc-oauth"):
    from urllib.parse import quote
    from app.config import get_settings
    from itsdangerous import URLSafeSerializer
    return quote(URLSafeSerializer(get_settings().secret_key, salt=salt).dumps({"pid": pid}))


def _callback(client, **params):
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return client.get(f"/oauth/google/callback?{query}", follow_redirects=False)


def test_google_denial_names_the_reason(site):
    r = _callback(site, error="access_denied", state=_state(site.pid))
    assert r.status_code == 303
    assert r.headers["location"] == f"/projects/{site.pid}/connections?err=gsc_denied"


def test_denial_without_a_usable_state_still_names_it(site):
    r = _callback(site, error="access_denied")
    assert r.status_code == 303
    assert r.headers["location"] == "/?err=gsc_denied"


def test_bad_state_is_named(site):
    r = _callback(site, code="abc", state="not-a-real-state")
    assert r.status_code == 303
    assert r.headers["location"] == "/?err=gsc_badstate"


def test_failed_token_exchange_is_a_page_error_not_a_500(site, monkeypatch):
    from app.web import routes_gsc

    def boom(*a, **k):
        raise RuntimeError("exchange failed")

    monkeypatch.setattr(routes_gsc.g, "exchange_code", boom)
    r = _callback(site, code="abc", state=_state(site.pid))
    assert r.status_code == 303
    assert r.headers["location"] == f"/projects/{site.pid}/connections?err=gsc_exchange"


def test_refused_sites_read_is_named(site, monkeypatch):
    from app.web import routes_gsc

    monkeypatch.setattr(routes_gsc.g, "exchange_code", lambda *a, **k: {"access_token": "t"})
    monkeypatch.setattr(routes_gsc.g, "account_email", lambda *a, **k: "")

    def boom(*a, **k):
        raise RuntimeError("403 from the API")

    monkeypatch.setattr(routes_gsc.g, "list_sites", boom)
    r = _callback(site, code="abc", state=_state(site.pid))
    assert r.status_code == 303
    assert r.headers["location"] == f"/projects/{site.pid}/connections?err=gsc_api"


def test_no_property_is_named(site, monkeypatch):
    from app.web import routes_gsc

    monkeypatch.setattr(routes_gsc.g, "exchange_code", lambda *a, **k: {"access_token": "t"})
    monkeypatch.setattr(routes_gsc.g, "account_email", lambda *a, **k: "")
    monkeypatch.setattr(routes_gsc.g, "list_sites", lambda *a, **k: [])
    r = _callback(site, code="abc", state=_state(site.pid))
    assert r.status_code == 303
    assert r.headers["location"] == f"/projects/{site.pid}/connections?err=gsc_nosites"


def test_the_connections_page_prints_the_arabic_reason(site):
    body = site.get(f"/projects/{site.pid}/connections?err=gsc_denied").text
    assert "جوجل لم يمنح الصلاحية" in body
    assert "حسابات الاختبار" in body


def test_a_finished_connection_is_announced(site):
    body = site.get(f"/projects/{site.pid}?gsc=connected").text
    assert "تم ربط Search Console" in body
