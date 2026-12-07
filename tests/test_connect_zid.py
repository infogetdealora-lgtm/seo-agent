"""Feature 53 -> connecting a Zid store from the connections screen.

Zid needs two tokens. Both are proven together with a read of
/managers/account/me before anything is stored, kept encrypted, and dropped on
disconnect.
"""
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/connect_zid.db"
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

import json  # noqa: E402
import re  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

PARTNER = "zid_partner_token_value"
MANAGER = "zid_manager_token_value"


@pytest.fixture()
def site():
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.db.models import CrawlRun, Project, User
    from app.web.auth import hash_password

    db = SessionLocal()
    db.add(User(email="zid@example.com", password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="zid@example.com").first()
    project = Project(user_id=user.id, name="Zid", base_url="https://zid.test",
                      default_language="ar", country="SA")
    db.add(project)
    db.commit()
    db.add(CrawlRun(project_id=project.id, status="done"))
    db.commit()
    pid = project.id
    db.close()

    c = TestClient(app)
    r = c.post("/login", data={"email": "zid@example.com", "password": "Secret123!"},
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
    return client.post(f"/projects/{client.pid}/connections/zid", data=data,
                       follow_redirects=False)


def _probe(monkeypatch, result):
    calls = {}

    def fake(self):
        calls["partner"] = self.partner_token
        calls["manager"] = self.manager_token
        return result

    from app.core.connectors import zid
    monkeypatch.setattr(zid.ZidConnector, "test_connection", fake)
    return calls


def test_connect_probes_both_tokens_then_stores_them_encrypted(site, monkeypatch):
    calls = _probe(monkeypatch, {"ok": True, "account": "Demo Store"})
    r = _post(site, zid_partner_token=PARTNER, zid_manager_token=MANAGER)
    assert r.status_code == 303
    assert r.headers["location"].endswith("?connected=zid")
    assert calls == {"partner": PARTNER, "manager": MANAGER}

    from app.db.models import Connection
    from app.db.session import SessionLocal
    from app.core.crypto import decrypt_secret
    db = SessionLocal()
    conn = db.query(Connection).filter_by(project_id=site.pid, type="zid").one()
    assert conn.status == "active"
    stored = conn.encrypted_credentials or ""
    assert PARTNER not in stored and MANAGER not in stored
    assert json.loads(decrypt_secret(stored)) == {
        "partner_token": PARTNER, "manager_token": MANAGER, "account": "Demo Store"}
    db.close()

    page = site.get(f"/projects/{site.pid}/connections").text
    assert PARTNER not in page and MANAGER not in page


def test_one_missing_token_is_refused_before_any_request(site, monkeypatch):
    calls = _probe(monkeypatch, {"ok": True, "account": "x"})
    r = _post(site, zid_partner_token=PARTNER, zid_manager_token="")
    assert r.headers["location"].endswith("?err=zid_fields")
    assert calls == {}


def test_a_rejected_pair_stores_nothing(site, monkeypatch):
    _probe(monkeypatch, {"ok": False, "error": "auth"})
    r = _post(site, zid_partner_token=PARTNER, zid_manager_token=MANAGER)
    assert r.headers["location"].endswith("?err=zid_auth")

    from app.db.models import Connection
    from app.db.session import SessionLocal
    db = SessionLocal()
    assert db.query(Connection).filter_by(project_id=site.pid, type="zid").count() == 0
    db.close()


def test_disconnect_drops_both_tokens(site, monkeypatch):
    _probe(monkeypatch, {"ok": True, "account": "Demo Store"})
    _post(site, zid_partner_token=PARTNER, zid_manager_token=MANAGER)
    r = site.post(f"/projects/{site.pid}/connections/zid/disconnect",
                  data={"csrf_token": _csrf(site, site.pid)}, follow_redirects=False)
    assert r.status_code == 303

    from app.db.models import Connection
    from app.db.session import SessionLocal
    db = SessionLocal()
    conn = db.query(Connection).filter_by(project_id=site.pid, type="zid").one()
    assert conn.status == "disconnected" and conn.encrypted_credentials is None
    db.close()


def test_the_card_offers_both_fields_and_the_factory_builds_the_connector(site, monkeypatch):
    page = site.get(f"/projects/{site.pid}/connections").text
    assert "Zid" in page
    assert f'action="/projects/{site.pid}/connections/zid"' in page
    assert 'name="zid_partner_token"' in page and 'name="zid_manager_token"' in page

    _probe(monkeypatch, {"ok": True, "account": "Demo Store"})
    _post(site, zid_partner_token=PARTNER, zid_manager_token=MANAGER)
    from app.db.models import Project
    from app.db.session import SessionLocal
    from app.core.connectors.factory import connector_for
    from app.core.connectors.zid import ZidConnector
    db = SessionLocal()
    project = db.query(Project).filter_by(id=site.pid).one()
    conn = connector_for(db, project)
    assert isinstance(conn, ZidConnector)
    assert conn.partner_token == PARTNER and conn.manager_token == MANAGER
    db.close()
