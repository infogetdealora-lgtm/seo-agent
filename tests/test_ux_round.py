"""Kareem UX round (2026-12-03): the four fixes that are code, not copy."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import Base, Project, User
from app.db.session import get_db
from app.main import app
from app.web import auth


@pytest.fixture()
def env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    S = sessionmaker(bind=engine)
    s = S()
    u = User(email="o@x.com", password_hash="x", is_active=True, email_confirmed=True)
    s.add(u)
    s.flush()
    p = Project(name="couponatkom", base_url="https://couponatkom.com", user_id=u.id)
    s.add(p)
    s.commit()

    def _db():
        d = S()
        try:
            yield d
        finally:
            d.close()
    app.dependency_overrides[get_db] = _db
    yield s, u, p
    app.dependency_overrides.clear()
    s.close()


def _client(user):
    c = TestClient(app, follow_redirects=False)
    c.cookies.set("sa_session", auth._signer().dumps({"u": user.email}))
    return c


def test_blocked_bots_survive_a_reload(env):
    s, u, p = env
    c = _client(u)
    page = c.get(f"/projects/{p.id}/robots")
    assert page.status_code == 200
    assert "GPTBot" in page.text
    r = c.post(f"/projects/{p.id}/robots", data={"block_gptbot": "on"})
    assert r.status_code == 200
    s.expire_all()
    assert s.get(Project, p.id).blocked_bots == ["gptbot"]
    # a fresh GET keeps the choice and the generated snippet
    again = c.get(f"/projects/{p.id}/robots")
    assert 'name="block_gptbot"' in again.text
    assert 'checked' in again.text.split('name="block_gptbot"')[1][:200]
    assert "GPTBot" in again.text and "Disallow" in again.text


def test_english_pages_singular_key():
    from app import i18n
    assert i18n.t("project.pages_one", "en") == "page"
    assert i18n.t("project.pages", "en") == "pages"


def test_platform_label_is_not_a_raw_slug():
    from app.web.routes import platform_name
    assert platform_name("generic", "en") == "Custom platform"
    assert platform_name("generic", "ar") == "منصة مخصّصة"
