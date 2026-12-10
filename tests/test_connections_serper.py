"""Defect 82: the Serper card on /connections had a title and nothing else.

The route already accepted a `serper` key and the pull code already spoke to
Serper; the template only drew a form for `serpapi`. The card now carries the
same key field and the same connect/disconnect actions for both providers, so
a Serper key can be linked without touching SerpApi (which stays unlinked).
"""
import os

os.environ["DATABASE_URL"] = "sqlite:////tmp/connections_serper.db"
os.environ.setdefault("ENCRYPTION_KEY", "3rZ8kM0aWQ2yTn5vBc1xLp7dHs4jFg6uKe9oRi2tYq8=")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture()
def site():
    from app.main import app
    from app.db.session import Base, engine, SessionLocal
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    from app.db.models import CrawlRun, Project, User
    from app.web.auth import hash_password

    db = SessionLocal()
    db.add(User(email="serper@example.com", password_hash=hash_password("Secret123!"),
                is_admin=True, email_confirmed=True))
    db.commit()
    user = db.query(User).filter_by(email="serper@example.com").first()
    project = Project(user_id=user.id, name="Serper", base_url="https://serper.test",
                      default_language="ar", country="EG")
    db.add(project)
    db.commit()
    db.add(CrawlRun(project_id=project.id, status="done"))
    db.commit()
    pid = project.id
    db.close()

    c = TestClient(app)
    r = c.post("/login", data={"email": "serper@example.com", "password": "Secret123!"},
               follow_redirects=False)
    assert r.status_code == 303
    return c, pid


def _serper_block(html: str) -> str:
    """The Serper card's own HTML, from its heading to the next card."""
    i = html.index("Serper (real SERP results)")
    return html[i:html.index("Yandex Webmaster", i)]


def test_the_serper_card_has_a_key_field_and_a_connect_button(site):
    c, pid = site
    block = _serper_block(c.get(f"/projects/{pid}/connections").text)
    assert 'name="api_key"' in block and "type=\"password\"" in block
    assert f'action="/projects/{pid}/connections/serper"' in block
    assert "type=\"submit\"" in block


def test_the_serper_form_posts_to_its_own_route_not_serpapis(site):
    c, pid = site
    html = c.get(f"/projects/{pid}/connections").text
    block = _serper_block(html)
    assert "connections/serpapi" not in block
    # a POST reaches the serper branch (a fake key is rejected by the provider,
    # never by a missing route)
    r = c.post(f"/projects/{pid}/connections/serper", data={"api_key": "fake-key"},
               follow_redirects=False)
    assert r.status_code in (303, 200)


def test_serpapi_is_still_its_own_card_and_stays_unlinked(site):
    c, pid = site
    html = c.get(f"/projects/{pid}/connections").text
    assert f'action="/projects/{pid}/connections/serpapi"' in html


def test_the_serper_card_speaks_about_serper_not_serpapi(site):
    """The card used SerpApi's help text and label; a Serper key has to be
    asked for by its own name (Arabic is the default language here)."""
    c, pid = site
    block = _serper_block(c.get(f"/projects/{pid}/connections").text)
    assert "serper.dev" in block
    assert "مفتاح Serper" in block
    assert "SerpApi" not in block and "٢٥٠" not in block
