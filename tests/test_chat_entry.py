"""«المساعد الذكي» in the nav must open the chat, not the key form.

Live on 8 December the nav item went to /settings/ai, and nothing on that page
led to the chat screen: the conversation lives at /projects/{pid}/chat, and
the only way in was a project card. The assistant the app already had looked
missing. /chat now opens the newest project's chat, and an account with no
project lands on the settings page, which is where a key is added.
"""
import json
import os

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.db.models import Base, Project, User
from app.db.session import get_db
from app.main import app
from app.web import auth


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(get_settings(), "encryption_key", Fernet.generate_key().decode())
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    S = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    s = S()
    owner = User(email="chat-a@x.test", password_hash="x", plan="growth",
                 is_active=True, email_confirmed=True)
    empty = User(email="chat-b@x.test", password_hash="x", plan="growth",
                 is_active=True, email_confirmed=True)
    s.add_all([owner, empty])
    s.flush()
    first = Project(name="old", base_url="https://old.test", user_id=owner.id)
    newest = Project(name="new", base_url="https://new.test", user_id=owner.id)
    s.add_all([first, newest])
    s.commit()
    newest_id = newest.id

    def _db():
        d = S()
        try:
            yield d
        finally:
            d.close()
    app.dependency_overrides[get_db] = _db
    yield owner, empty, newest_id
    app.dependency_overrides.clear()


def _c(u):
    c = TestClient(app, follow_redirects=False)
    c.cookies.set("sa_session", auth._signer().dumps({"u": u.email}))
    return c


def test_chat_opens_the_newest_project_chat(env):
    owner, _empty, newest_id = env
    r = _c(owner).get("/chat")
    assert r.status_code == 303
    assert r.headers["location"] == f"/projects/{newest_id}/chat"


def test_an_account_with_no_project_goes_to_the_key_page(env):
    _owner, empty, _pid = env
    r = _c(empty).get("/chat")
    assert r.status_code == 303
    assert r.headers["location"].startswith("/settings/ai")


def test_signed_out_visitor_is_sent_to_login(env):
    r = TestClient(app, follow_redirects=False).get("/chat")
    assert r.status_code == 303
    assert "/login" in r.headers["location"]


def test_the_nav_points_at_the_chat_and_the_settings_page_links_to_it(env):
    owner, _empty, _pid = env
    home = _c(owner).get("/").text
    assert 'href="/chat"' in home
    settings = _c(owner).get("/settings/ai").text
    assert 'href="/chat"' in settings


def test_the_new_copy_exists_in_both_catalogs():
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "locales")
    ar = json.load(open(os.path.join(root, "ar.json"), encoding="utf-8"))
    en = json.load(open(os.path.join(root, "en.json"), encoding="utf-8"))
    assert ar["ai.settings.open_chat"].strip()
    assert en["ai.settings.open_chat"].strip()
    assert set(ar) == set(en)


def test_chat_returns_to_the_project_last_opened(env):
    owner, _empty, newest_id = env
    from app.db.models import Project
    from app.db.session import SessionLocal
    db = SessionLocal()
    ids = sorted(r[0] for r in db.query(Project.id).all())
    older = next(i for i in ids if i != newest_id)
    db.close()
    c = _c(owner)
    c.cookies.set("sa_last_pid", str(older))
    r = c.get("/chat")
    assert r.status_code == 303
    assert r.headers["location"] == f"/projects/{older}/chat"


def test_a_project_cookie_from_another_account_is_ignored(env):
    _owner, empty, newest_id = env
    c = _c(empty)
    c.cookies.set("sa_last_pid", str(newest_id))
    r = c.get("/chat")
    assert r.headers["location"].startswith("/settings/ai")


def test_opening_a_project_remembers_it_for_the_assistant(env):
    owner, _empty, newest_id = env
    r = _c(owner).get(f"/projects/{newest_id}/chat")
    assert r.status_code == 200
    assert r.cookies.get("sa_last_pid") == str(newest_id)


def test_the_answer_is_shown_formatted_not_as_markdown_marks():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js = open(os.path.join(root, "app", "web", "static", "chat-md.js"), encoding="utf-8").read()
    # Escaping comes first, then the marks become elements.
    assert "replace(/&/g, '&amp;')" in js
    assert "\\*\\*([^*\\n]+)\\*\\*" in js and "<strong>" in js
    # A literal <br> in an answer becomes a real line break, not visible text.
    assert "<br\\s*\\/?>" in js
    page = open(os.path.join(root, "app", "web", "templates", "chat.html"), encoding="utf-8").read()
    assert "window.zuhoorMd" in page
    part = open(os.path.join(root, "app", "web", "templates", "partials", "floating_chat.html"), encoding="utf-8").read()
    assert "/static/chat-md.js" in part
