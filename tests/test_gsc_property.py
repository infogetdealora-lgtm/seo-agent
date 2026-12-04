"""GSC property display + switcher (no full OAuth round-trip needed)."""
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/gsc_property.db"
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture()
def client(monkeypatch):
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.db.models import Project, User, Connection, CrawlRun
    from app.core.gsc import google as g
    from app.web.auth import hash_password

    db = SessionLocal()
    db.add(User(email="prop@example.com", password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="prop@example.com").first()
    p = Project(user_id=user.id, name="Prop", base_url="https://couponatkom.com",
                default_language="ar", country="EG")
    db.add(p)
    db.commit()
    db.add(Connection(project_id=p.id, type="gsc", status="active",
                      scopes=g.SCOPE,
                      encrypted_credentials=g.creds_to_encrypted(
                          {"refresh_token": "r", "access_token": "a",
                           "expires_in": 3600},
                          "https://www.couponatkom.com/")))
    db.commit()
    db.add(CrawlRun(project_id=p.id, status="done"))
    db.commit()
    pid = p.id
    db.close()

    monkeypatch.setattr(g, "valid_access_token", lambda conn: "token")
    monkeypatch.setattr(g, "list_sites", lambda token: [
        "https://www.couponatkom.com/", "https://couponatkom.com/",
        "sc-domain:couponatkom.com"])
    c = TestClient(app)
    r = c.post("/login", data={"email": "prop@example.com", "password": "Secret123!"},
               follow_redirects=False)
    assert r.status_code == 303
    c.pid = pid
    return c


def test_connections_page_shows_the_stored_property(client):
    r = client.get(f"/projects/{client.pid}/connections")
    assert r.status_code == 200
    assert "https://www.couponatkom.com/" in r.text


def test_picker_lists_google_properties_and_marks_current(client):
    r = client.get(f"/projects/{client.pid}/connections/gsc/properties")
    assert r.status_code == 200
    assert "sc-domain:couponatkom.com" in r.text
    assert "https://couponatkom.com/" in r.text
    assert 'value="https://www.couponatkom.com/" required checked' in r.text


def test_switch_property_saves_and_clears_sync_state(client):
    from app.db.session import SessionLocal
    from app.db.models import Connection
    from app.core.gsc import google as g
    db = SessionLocal()
    conn = db.query(Connection).first()
    conn.sync_attempted_at = __import__("datetime").datetime.utcnow()
    conn.sync_rows = 0
    conn.sync_error = "stale"
    db.commit()
    db.close()

    r = client.post(f"/projects/{client.pid}/connections/gsc/property",
                    data={"site": "sc-domain:couponatkom.com"},
                    follow_redirects=False)
    assert r.status_code == 303
    db = SessionLocal()
    conn = db.query(Connection).first()
    assert g.read_creds(conn.encrypted_credentials)["property"] == "sc-domain:couponatkom.com"
    assert conn.sync_attempted_at is None and conn.sync_error is None
    db.close()


def test_unlisted_property_is_rejected(client):
    from app.db.session import SessionLocal
    from app.db.models import Connection
    from app.core.gsc import google as g
    r = client.post(f"/projects/{client.pid}/connections/gsc/property",
                    data={"site": "https://evil.example/"}, follow_redirects=False)
    assert r.status_code == 303
    db = SessionLocal()
    conn = db.query(Connection).first()
    assert g.read_creds(conn.encrypted_credentials)["property"] == "https://www.couponatkom.com/"
    db.close()


def test_connections_page_is_closed_before_the_first_scan(client):
    from app.db.session import SessionLocal
    from app.db.models import Project, CrawlRun
    db = SessionLocal()
    db.query(CrawlRun).delete()
    db.commit()
    db.close()
    r = client.get(f"/projects/{client.pid}/connections", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"/projects/{client.pid}"
