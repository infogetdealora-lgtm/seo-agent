"""R43/R137 -> connectors.bing: Bing Webmaster is a connection state, not a
finding. The report can only judge what the card says, so the card has to say
it: connected, with the week it last synced and the queries it brought, or the
API-key form when there is no connection.
"""
import datetime as dt
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/connector_bing.db"
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

WEEK = dt.datetime(2026, 12, 1)


@pytest.fixture()
def site(monkeypatch):
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.db.models import BingQuery, Connection, CrawlRun, Project, User
    from app.web.auth import hash_password

    db = SessionLocal()
    db.add(User(email="bing@example.com", password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="bing@example.com").first()
    connected = Project(user_id=user.id, name="Bing", base_url="https://shop.test",
                        default_language="ar", country="EG")
    plain = Project(user_id=user.id, name="NoBing", base_url="https://plain.test",
                    default_language="ar", country="EG")
    db.add_all([connected, plain])
    db.commit()
    for p in (connected, plain):
        db.add(CrawlRun(project_id=p.id, status="done"))
    db.add(Connection(project_id=connected.id, type="bing", status="active"))
    db.add(BingQuery(project_id=connected.id, week=WEEK, query="كوبون نون",
                     clicks=4, impressions=120, position=6.5))
    db.commit()
    ids = (connected.id, plain.id)
    db.close()

    c = TestClient(app)
    r = c.post("/login", data={"email": "bing@example.com", "password": "Secret123!"},
               follow_redirects=False)
    assert r.status_code == 303
    c.connected_id, c.plain_id = ids
    return c


def test_connected_bing_card_shows_the_week_and_its_queries(site):
    r = site.get(f"/projects/{site.connected_id}/connections")
    assert r.status_code == 200
    assert "Bing Webmaster Tools" in r.text
    assert "كوبون نون" in r.text              # the query the sync stored
    assert WEEK.strftime("%Y-%m-%d") in r.text  # and the week it belongs to
    assert "120" in r.text and "6.5" in r.text


def test_no_connection_shows_the_api_key_form_not_a_sync_button(site):
    r = site.get(f"/projects/{site.plain_id}/connections")
    assert r.status_code == 200
    assert 'action="/projects/%d/connections/bing"' % site.plain_id in r.text
    assert 'name="api_key"' in r.text
    assert 'action="/projects/%d/connections/bing/sync"' % site.plain_id not in r.text
