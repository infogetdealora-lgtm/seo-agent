"""Google Analytics 4: connect only.

The minimum that makes a GA4 connection possible: authorize with
analytics.readonly, store the tokens encrypted, and show the account on the
connections screen. No GA4 reports are read yet.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/ga4_connect.db")
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")
os.environ.setdefault("GOOGLE_CLIENT_ID", "test-client-id.apps.googleusercontent.com")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test-client-secret")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture()
def site():
    from app.config import get_settings
    get_settings.cache_clear()
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.create_all(engine)
    from app.db.models import Connection, CrawlRun, Project, User
    from app.web.auth import hash_password

    db = SessionLocal()
    for u in db.query(User).filter_by(email="ga4@example.com").all():
        for p in db.query(Project).filter_by(user_id=u.id).all():
            db.query(Connection).filter_by(project_id=p.id).delete(synchronize_session=False)
            db.query(CrawlRun).filter_by(project_id=p.id).delete(synchronize_session=False)
            db.query(Project).filter_by(id=p.id).delete(synchronize_session=False)
        db.query(User).filter_by(id=u.id).delete(synchronize_session=False)
    db.commit()
    db.add(User(email="ga4@example.com", password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="ga4@example.com").first()
    project = Project(user_id=user.id, name="GA", base_url="https://ga.test",
                      default_language="ar", country="EG")
    db.add(project)
    db.commit()
    db.add(CrawlRun(project_id=project.id, status="done"))
    db.commit()
    pid = project.id
    db.close()

    c = TestClient(app)
    r = c.post("/login", data={"email": "ga4@example.com", "password": "Secret123!"},
               follow_redirects=False)
    assert r.status_code == 303
    c.pid = pid
    return c


def _state(pid):
    from urllib.parse import quote
    from itsdangerous import URLSafeSerializer
    from app.config import get_settings
    return quote(URLSafeSerializer(get_settings().secret_key, salt="gsc-oauth")
                 .dumps({"pid": pid, "svc": "ga4"}))


def test_the_connect_button_asks_for_analytics_readonly(site):
    r = site.get(f"/projects/{site.pid}/connect/ga4", follow_redirects=False)
    assert r.status_code == 303
    loc = r.headers["location"]
    assert loc.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert "analytics.readonly" in loc
    assert "%2Foauth%2Fgoogle%2Fga4%2Fcallback" in loc


def test_a_denied_grant_is_named(site):
    r = site.get(f"/oauth/google/ga4/callback?error=access_denied&state={_state(site.pid)}",
                 follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"/projects/{site.pid}/connections?err=ga4_denied"


def test_a_grant_is_stored_encrypted_and_shown(site, monkeypatch):
    from app.core.ga4 import google as ga4
    from app.db.models import Connection
    from app.db.session import SessionLocal

    monkeypatch.setattr(ga4, "exchange_code",
                        lambda *a, **k: {"access_token": "at", "refresh_token": "rt",
                                         "expires_in": 3600,
                                         "scope": ga4.SCOPE})
    monkeypatch.setattr(ga4, "account_email", lambda *a, **k: "owner@example.com")
    r = site.get(f"/oauth/google/ga4/callback?code=abc&state={_state(site.pid)}",
                 follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"/projects/{site.pid}/connections?ga4=connected"

    db = SessionLocal()
    conn = db.query(Connection).filter_by(project_id=site.pid, type="ga4").first()
    assert conn is not None and conn.status == "active"
    assert "owner@example.com" not in (conn.encrypted_credentials or "")
    assert ga4.read_creds(conn.encrypted_credentials)["email"] == "owner@example.com"
    db.close()

    body = site.get(f"/projects/{site.pid}/connections?ga4=connected").text
    assert "owner@example.com" in body
    assert "تم ربط Google Analytics 4" in body


def test_ga4_can_be_disconnected(site):
    from app.db.models import Connection
    from app.db.session import SessionLocal

    db = SessionLocal()
    db.add(Connection(project_id=site.pid, type="ga4", status="active",
                      encrypted_credentials="x"))
    db.commit()
    db.close()
    r = site.post(f"/projects/{site.pid}/connections/ga4/disconnect", follow_redirects=False)
    assert r.status_code == 303
    db = SessionLocal()
    conn = db.query(Connection).filter_by(project_id=site.pid, type="ga4").first()
    assert conn.status == "disconnected"
    db.close()
