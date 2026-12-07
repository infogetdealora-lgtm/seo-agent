"""Feature 52 -> connecting a Salla store from the connections screen.

The token is proven with a read of /products before it is stored, kept
encrypted, and dropped on disconnect. Salla tokens expire after two weeks, so
the refusal text says so.
"""
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/connect_salla.db"
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

import json  # noqa: E402
import re  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

TOKEN = "salla_access_token_value"


@pytest.fixture()
def site():
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.db.models import CrawlRun, Project, User
    from app.web.auth import hash_password

    db = SessionLocal()
    db.add(User(email="sa@example.com", password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="sa@example.com").first()
    project = Project(user_id=user.id, name="Salla", base_url="https://sa.test",
                      default_language="ar", country="SA")
    db.add(project)
    db.commit()
    db.add(CrawlRun(project_id=project.id, status="done"))
    db.commit()
    pid = project.id
    db.close()

    c = TestClient(app)
    r = c.post("/login", data={"email": "sa@example.com", "password": "Secret123!"},
               follow_redirects=False)
    assert r.status_code == 303
    c.pid = pid
    return c


def _csrf(client, pid):
    html = client.get(f"/projects/{pid}/connections").text
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    return m.group(1) if m else ""


def _post(client, **fields):
    data = {"csrf_token": _csrf(client, client.pid)}
    data.update(fields)
    return client.post(f"/projects/{client.pid}/connections/salla", data=data,
                       follow_redirects=False)


def _probe(monkeypatch, result):
    calls = {}

    def fake(self):
        calls["token"] = self.token
        return result

    from app.core.connectors import salla
    monkeypatch.setattr(salla.SallaConnector, "test_connection", fake)
    return calls


def test_connect_probes_then_stores_the_token_encrypted(site, monkeypatch):
    calls = _probe(monkeypatch, {"ok": True, "products": 12})
    r = _post(site, token=TOKEN)
    assert r.status_code == 303
    assert r.headers["location"].endswith("?connected=salla")
    assert calls == {"token": TOKEN}

    from app.db.models import Connection
    from app.db.session import SessionLocal
    from app.core.crypto import decrypt_secret
    db = SessionLocal()
    conn = db.query(Connection).filter_by(project_id=site.pid, type="salla").one()
    assert conn.status == "active"
    assert TOKEN not in (conn.encrypted_credentials or "")
    assert json.loads(decrypt_secret(conn.encrypted_credentials)) == {
        "access_token": TOKEN, "products": 12}
    db.close()
    assert TOKEN not in site.get(f"/projects/{site.pid}/connections").text


def test_a_rejected_token_stores_nothing(site, monkeypatch):
    _probe(monkeypatch, {"ok": False, "error": "auth"})
    r = _post(site, token="expired")
    assert r.headers["location"].endswith("?err=salla_auth")

    from app.db.models import Connection
    from app.db.session import SessionLocal
    db = SessionLocal()
    assert db.query(Connection).filter_by(project_id=site.pid, type="salla").count() == 0
    db.close()


def test_an_empty_token_is_refused_before_any_request(site, monkeypatch):
    calls = _probe(monkeypatch, {"ok": True, "products": 1})
    r = _post(site, token="")
    assert r.headers["location"].endswith("?err=salla_fields")
    assert calls == {}


def test_disconnect_drops_the_stored_token(site, monkeypatch):
    _probe(monkeypatch, {"ok": True, "products": 3})
    _post(site, token=TOKEN)
    r = site.post(f"/projects/{site.pid}/connections/salla/disconnect",
                  data={"csrf_token": _csrf(site, site.pid)}, follow_redirects=False)
    assert r.status_code == 303

    from app.db.models import Connection
    from app.db.session import SessionLocal
    db = SessionLocal()
    conn = db.query(Connection).filter_by(project_id=site.pid, type="salla").one()
    assert conn.status == "disconnected" and conn.encrypted_credentials is None
    db.close()


def test_the_card_offers_the_form_and_the_factory_builds_the_connector(site, monkeypatch):
    page = site.get(f"/projects/{site.pid}/connections").text
    assert "Salla" in page
    assert f'action="/projects/{site.pid}/connections/salla"' in page
    assert 'name="token"' in page

    _probe(monkeypatch, {"ok": True, "products": 3})
    _post(site, token=TOKEN)
    from app.db.models import Project
    from app.db.session import SessionLocal
    from app.core.connectors.factory import connector_for
    from app.core.connectors.salla import SallaConnector
    db = SessionLocal()
    project = db.query(Project).filter_by(id=site.pid).one()
    conn = connector_for(db, project)
    assert isinstance(conn, SallaConnector) and conn.token == TOKEN
    db.close()
