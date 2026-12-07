"""Feature 51 -> connecting a Shopify shop from the connections screen.

Same rule as WordPress: the shop and token are proven by a read of /shop.json
before anything is stored, the token is kept encrypted, and disconnecting drops
it. The free path to a test shop is a Shopify Partners development store.
"""
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/connect_shopify.db"
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

import json  # noqa: E402
import re  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

SHOP = "demo-shop.myshopify.com"
TOKEN = "shpat_example_token_value"


@pytest.fixture()
def site():
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.db.models import CrawlRun, Project, User
    from app.web.auth import hash_password

    db = SessionLocal()
    db.add(User(email="sp@example.com", password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="sp@example.com").first()
    project = Project(user_id=user.id, name="Shop", base_url="https://demo.test",
                      default_language="ar", country="EG")
    db.add(project)
    db.commit()
    db.add(CrawlRun(project_id=project.id, status="done"))
    db.commit()
    pid = project.id
    db.close()

    c = TestClient(app)
    r = c.post("/login", data={"email": "sp@example.com", "password": "Secret123!"},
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
    return client.post(f"/projects/{client.pid}/connections/shopify", data=data,
                       follow_redirects=False)


def _probe(monkeypatch, result):
    calls = {}

    def fake(self):
        calls["shop"] = self.shop
        calls["token"] = self.token
        return result

    from app.core.connectors import shopify
    monkeypatch.setattr(shopify.ShopifyConnector, "test_connection", fake)
    return calls


def test_connect_probes_then_stores_the_token_encrypted(site, monkeypatch):
    calls = _probe(monkeypatch, {"ok": True, "shop": "Demo Shop", "domain": SHOP})
    r = _post(site, shop_domain="https://demo-shop.myshopify.com/admin", access_token=TOKEN)
    assert r.status_code == 303
    assert r.headers["location"].endswith("?connected=shopify")
    assert calls == {"shop": SHOP, "token": TOKEN}     # the pasted URL was reduced to the host

    from app.db.models import Connection
    from app.db.session import SessionLocal
    from app.core.crypto import decrypt_secret
    db = SessionLocal()
    conn = db.query(Connection).filter_by(project_id=site.pid, type="shopify").one()
    assert conn.status == "active"
    assert TOKEN not in (conn.encrypted_credentials or "")
    creds = json.loads(decrypt_secret(conn.encrypted_credentials))
    assert creds == {"shop_domain": SHOP, "access_token": TOKEN, "shop_name": "Demo Shop"}
    db.close()

    page = site.get(f"/projects/{site.pid}/connections").text
    assert SHOP in page
    assert TOKEN not in page           # never echoed back


@pytest.mark.parametrize("error,expected", [("auth", "shopify_auth"), ("shop", "shopify_shop"),
                                            ("network", "shopify")])
def test_a_refused_probe_stores_nothing_and_says_which_failure(site, monkeypatch, error, expected):
    _probe(monkeypatch, {"ok": False, "error": error})
    r = _post(site, shop_domain=SHOP, access_token="wrong")
    assert r.status_code == 303
    assert r.headers["location"].endswith(f"?err={expected}")

    from app.db.models import Connection
    from app.db.session import SessionLocal
    db = SessionLocal()
    assert db.query(Connection).filter_by(project_id=site.pid, type="shopify").count() == 0
    db.close()


def test_missing_fields_are_refused_before_any_request(site, monkeypatch):
    calls = _probe(monkeypatch, {"ok": True, "shop": "x"})
    r = _post(site, shop_domain="", access_token="")
    assert r.headers["location"].endswith("?err=shopify_fields")
    assert calls == {}


def test_disconnect_drops_the_stored_token(site, monkeypatch):
    _probe(monkeypatch, {"ok": True, "shop": "Demo Shop"})
    _post(site, shop_domain=SHOP, access_token=TOKEN)
    r = site.post(f"/projects/{site.pid}/connections/shopify/disconnect",
                  data={"csrf_token": _csrf(site, site.pid)}, follow_redirects=False)
    assert r.status_code == 303

    from app.db.models import Connection
    from app.db.session import SessionLocal
    db = SessionLocal()
    conn = db.query(Connection).filter_by(project_id=site.pid, type="shopify").one()
    assert conn.status == "disconnected" and conn.encrypted_credentials is None
    db.close()


def test_the_card_offers_the_form_when_not_connected(site):
    page = site.get(f"/projects/{site.pid}/connections").text
    assert "Shopify" in page
    assert f'action="/projects/{site.pid}/connections/shopify"' in page
    assert 'name="shop_domain"' in page and 'name="access_token"' in page


def test_the_factory_builds_the_shopify_connector_from_the_stored_row(site, monkeypatch):
    _probe(monkeypatch, {"ok": True, "shop": "Demo Shop"})
    _post(site, shop_domain=SHOP, access_token=TOKEN)

    from app.db.models import Project
    from app.db.session import SessionLocal
    from app.core.connectors.factory import connector_for
    from app.core.connectors.shopify import ShopifyConnector
    db = SessionLocal()
    project = db.query(Project).filter_by(id=site.pid).one()
    conn = connector_for(db, project)
    assert isinstance(conn, ShopifyConnector)
    assert conn.shop == SHOP and conn.token == TOKEN
    db.close()
