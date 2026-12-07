"""Feature 50 -> connecting a WordPress site from the app.

The connect form must never store credentials it has not proven: it probes
/users/me first, keeps the credentials encrypted, and drops them on disconnect.
"""
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/connect_wordpress.db"
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

import json  # noqa: E402
import re  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

SITE = "https://shop.test"
USER = "editor"
APP_PW = "abcd EFGH 1234 ijkl MNOP 5678"


@pytest.fixture()
def site(monkeypatch):
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.db.models import Connection, CrawlRun, Project, User
    from app.web.auth import hash_password

    db = SessionLocal()
    db.add(User(email="wp@example.com", password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="wp@example.com").first()
    project = Project(user_id=user.id, name="WP", base_url="https://shop.test",
                      default_language="ar", country="EG")
    db.add(project)
    db.commit()
    db.add(CrawlRun(project_id=project.id, status="done"))
    db.commit()
    pid = project.id
    db.close()

    c = TestClient(app)
    r = c.post("/login", data={"email": "wp@example.com", "password": "Secret123!"},
               follow_redirects=False)
    assert r.status_code == 303
    c.pid = pid
    return c


def _csrf(client, pid):
    html = client.get(f"/projects/{pid}/connections").text
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    return m.group(1) if m else ""


def _post_connect(client, **fields):
    data = {"csrf_token": _csrf(client, client.pid)}
    data.update(fields)
    return client.post(f"/projects/{client.pid}/connections/wordpress", data=data,
                       follow_redirects=False)


def _probe(monkeypatch, result):
    calls = {}

    def fake(self):
        calls["base"] = self.base
        calls["auth"] = self.auth
        return result

    from app.core.connectors import wordpress
    monkeypatch.setattr(wordpress.WordPressConnector, "test_connection", fake)
    return calls


def test_connect_probes_then_stores_encrypted_credentials(site, monkeypatch):
    calls = _probe(monkeypatch, {"ok": True, "user": "Ragab"})
    r = _post_connect(site, base_url="shop.test", username=USER, app_password=APP_PW)
    assert r.status_code == 303
    assert r.headers["location"].endswith("?connected=wordpress")
    # the probe ran against the normalised https address with the app password
    assert calls["base"] == SITE
    assert calls["auth"] == (USER, APP_PW)

    from app.db.models import Connection
    from app.db.session import SessionLocal
    from app.core.crypto import decrypt_secret
    db = SessionLocal()
    conn = db.query(Connection).filter_by(project_id=site.pid, type="wordpress").one()
    assert conn.status == "active"
    assert APP_PW not in (conn.encrypted_credentials or "")  # stored encrypted
    creds = json.loads(decrypt_secret(conn.encrypted_credentials))
    assert creds == {"base_url": SITE, "username": USER, "app_password": APP_PW,
                     "connected_as": "Ragab"}
    db.close()

    page = site.get(f"/projects/{site.pid}/connections").text
    assert SITE in page and USER in page
    assert APP_PW not in page          # never echoed back to the page


def test_a_rejected_password_stores_nothing(site, monkeypatch):
    _probe(monkeypatch, {"ok": False, "error": "auth"})
    r = _post_connect(site, base_url=SITE, username=USER, app_password="wrong")
    assert r.status_code == 303
    assert r.headers["location"].endswith("?err=wordpress_auth")

    from app.db.models import Connection
    from app.db.session import SessionLocal
    db = SessionLocal()
    assert db.query(Connection).filter_by(project_id=site.pid, type="wordpress").count() == 0
    db.close()


def test_missing_fields_are_refused_before_any_request(site, monkeypatch):
    calls = _probe(monkeypatch, {"ok": True, "user": "x"})
    r = _post_connect(site, base_url=SITE, username="", app_password="")
    assert r.status_code == 303
    assert r.headers["location"].endswith("?err=wordpress_fields")
    assert calls == {}          # no probe was attempted


def test_disconnect_drops_the_stored_credential(site, monkeypatch):
    _probe(monkeypatch, {"ok": True, "user": "Ragab"})
    _post_connect(site, base_url=SITE, username=USER, app_password=APP_PW)

    r = site.post(f"/projects/{site.pid}/connections/wordpress/disconnect",
                  data={"csrf_token": _csrf(site, site.pid)}, follow_redirects=False)
    assert r.status_code == 303

    from app.db.models import Connection
    from app.db.session import SessionLocal
    db = SessionLocal()
    conn = db.query(Connection).filter_by(project_id=site.pid, type="wordpress").one()
    assert conn.status == "disconnected"
    assert conn.encrypted_credentials is None
    db.close()


def test_the_card_offers_the_form_when_not_connected(site):
    page = site.get(f"/projects/{site.pid}/connections").text
    assert "WordPress" in page
    assert f'action="/projects/{site.pid}/connections/wordpress"' in page
    assert 'name="app_password"' in page
