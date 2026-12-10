"""Phase 5: AI visibility page, run route and storage cap (TestClient)."""
import datetime as dt
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import Base, User, Project, AiVisibility, UserAiKey
from app.db.session import get_db
from app.core.crypto import encrypt_secret
from app.main import app
from app.web import auth


def _setup():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    s = Session()
    u = User(email="vis@x.test", password_hash="x", plan="free",
             is_active=True, email_confirmed=True)
    s.add(u); s.commit()
    p = Project(name="Zuhoor", base_url="https://couponatkom.com", user_id=u.id)
    s.add(p); s.commit()

    def _db():
        d = Session()
        try:
            yield d
        finally:
            d.close()
    app.dependency_overrides[get_db] = _db
    client = TestClient(app)
    client.cookies.set("sa_session", auth._signer().dumps({"u": u.email}))
    return Session, client, u, p


def test_visibility_page_requires_login():
    app.dependency_overrides.clear()
    r = TestClient(app).get("/projects/1/visibility", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login")


def test_page_without_key_prompts_for_one():
    Session, client, u, p = _setup()
    try:
        r = client.get(f"/projects/{p.id}/visibility")
        assert r.status_code == 200
        assert "/settings/ai" in r.text
    finally:
        app.dependency_overrides.clear()


def test_run_without_key_redirects_with_error():
    Session, client, u, p = _setup()
    try:
        r = client.post(f"/projects/{p.id}/visibility/run",
                        data={"questions": "best seo tool"}, follow_redirects=False)
        assert r.status_code == 303 and "err=no_key" in r.headers["location"]
    finally:
        app.dependency_overrides.clear()


def test_run_stores_results_and_caps_rows(monkeypatch):
    Session, client, u, p = _setup()
    try:
        s = Session()
        s.add(UserAiKey(user_id=u.id, provider="openai",
                        encrypted_key=encrypt_secret("sk-test-123456789"), last4="6789"))
        s.commit()
        s.close()

        from app.core.ai import providers as P

        def fake_chat(provider, api_key, model, system, messages, client=None):
            q = messages[-1]["content"]
            return "Zuhoor is a good option - couponatkom.com" if "alpha" in q else "Semrush wins"

        monkeypatch.setattr(P, "chat", fake_chat)
        r = client.post(f"/projects/{p.id}/visibility/run",
                        data={"questions": "alpha question\nbeta question\n\nalpha question"},
                        follow_redirects=False)
        assert r.status_code == 303 and "done=2" in r.headers["location"]

        s = Session()
        rows = s.query(AiVisibility).filter_by(project_id=p.id).order_by(AiVisibility.id).all()
        assert len(rows) == 2                       # duplicate line collapsed
        assert rows[0].mentioned and rows[0].cited
        assert not rows[1].mentioned
        # seed well past the cap and confirm the route trims to the newest rows
        for i in range(70):
            s.add(AiVisibility(project_id=p.id, question=f"old{i}"))
        s.commit()
        s.close()

        r = client.post(f"/projects/{p.id}/visibility/run",
                        data={"questions": "alpha"}, follow_redirects=False)
        assert r.status_code == 303
        s = Session()
        assert s.query(AiVisibility).filter_by(project_id=p.id).count() == 60
        s.close()
    finally:
        app.dependency_overrides.clear()


def test_provider_failure_shows_error_not_crash(monkeypatch):
    Session, client, u, p = _setup()
    try:
        s = Session()
        s.add(UserAiKey(user_id=u.id, provider="openai",
                        encrypted_key=encrypt_secret("sk-test-123456789"), last4="6789"))
        s.commit()
        s.close()
        from app.core.ai import providers as P

        def boom(*a, **k):
            raise P.LLMInvalidKey("bad")

        monkeypatch.setattr(P, "chat", boom)
        r = client.post(f"/projects/{p.id}/visibility/run",
                        data={"questions": "q"}, follow_redirects=False)
        # the page names the reason now: a rejected key reads invalid_key,
        # not the old catch-all "err=error" (parent, 2026-12-11)
        assert r.status_code == 303 and "err=invalid_key" in r.headers["location"]
    finally:
        app.dependency_overrides.clear()
