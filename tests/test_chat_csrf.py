"""The project chat POST must carry the CSRF token (parent, 2026-12-05).

The chat was dead on the live build: /projects/* is CSRF-protected, the fetch
sent only Content-Type, the server answered 403 'csrf_failed', r.json() threw
and the catch rendered the generic «حصلت مشكلة. جرّب تاني.» — while the key
test (/settings/ai/test, outside the protected prefixes) still passed.
"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from app.db.models import Base, Project, User, UserAiKey
from app.db import session as db_session
from app.web import auth, csrf


@pytest.fixture()
def client(monkeypatch, tmp_path):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    SL = sessionmaker(bind=eng)
    monkeypatch.setattr(db_session, "SessionLocal", SL)
    import app.db.session as ds
    from app.main import app
    from app.web.routes import get_db

    def _get_db():
        s = SL()
        try:
            yield s
        finally:
            s.close()
    app.dependency_overrides[get_db] = _get_db
    s = SL()
    u = auth.create_user(s, "chat@x.test", "Passw0rd-c", confirmed=True)
    p = Project(user_id=u.id, name="p", base_url="https://a.test")
    s.add(p); s.commit()
    pid = p.id
    s.close()
    c = TestClient(app)
    cookie = auth._signer().dumps({"u": "chat@x.test"})
    c.cookies.set("sa_session", cookie)
    yield c, pid, cookie
    app.dependency_overrides.clear()


def test_chat_send_without_token_is_rejected(client):
    """conftest auto-attaches a token; _csrf_off turns that off for the one
    request that proves the refusal (same switch tests/test_csrf.py uses)."""
    c, pid, _ = client
    c._csrf_off = True
    r = c.post(f"/projects/{pid}/chat/send", json={"message": "hi"})
    assert r.status_code == 403


def test_chat_send_with_token_reaches_the_handler(client, monkeypatch):
    c, pid, cookie = client
    from app.core.ai import providers as P
    monkeypatch.setattr(P, "chat", lambda *a, **k: "أهلاً")
    from app.core.crypto import encrypt_secret
    s = db_session.SessionLocal()
    u = s.query(User).filter_by(email="chat@x.test").one()
    s.add(UserAiKey(user_id=u.id, provider="openai", model="m",
                    encrypted_key=encrypt_secret("sk-x") or "x", last4="sk-x"))
    s.commit(); s.close()
    tok = csrf.token_from_source(cookie)
    r = c.post(f"/projects/{pid}/chat/send", json={"message": "hi"},
               headers={"x-csrf-token": tok})
    assert r.status_code == 200, r.text
    assert r.json().get("ok") is True


def test_chat_template_sends_the_header():
    from pathlib import Path
    tpl = Path(__file__).resolve().parent.parent / "app/web/templates/chat.html"
    assert "x-csrf-token" in tpl.read_text(encoding="utf-8")
