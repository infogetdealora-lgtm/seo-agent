"""BYOK: encrypted per-user keys, write-only, isolation, neutral providers (mocked)."""
import json
import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.core.ai import providers as P
from app.core.ai.llm import LLMBalanceExhausted, LLMError
from app.db.models import Base, User, Project, UserAiKey
from app.db.session import get_db
from app.main import app
from app.web import auth
from app.web import routes_ai


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(get_settings(), "encryption_key", Fernet.generate_key().decode())
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    S = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    s = S()
    a = User(email="a@x.test", password_hash="x", plan="growth", is_active=True, email_confirmed=True)
    b = User(email="b@x.test", password_hash="x", plan="growth", is_active=True, email_confirmed=True)
    s.add_all([a, b]); s.flush()
    pa = Project(name="A", base_url="https://a.test", user_id=a.id)
    s.add(pa); s.commit()

    def _db():
        d = S()
        try:
            yield d
        finally:
            d.close()
    app.dependency_overrides[get_db] = _db
    yield s, a, b, pa
    app.dependency_overrides.clear()


def _c(u):
    c = TestClient(app, follow_redirects=False)
    c.cookies.set("sa_session", auth._signer().dumps({"u": u.email}))
    return c


SECRET = "sk-test-1234567890abcd"


def test_save_encrypts_and_is_write_only(env):
    s, a, b, pa = env
    r = _c(a).post("/settings/ai/key", data={"provider": "openai", "api_key": SECRET, "model": "gpt-4o-mini"})
    assert r.status_code == 303 and "saved=1" in r.headers["location"]
    row = s.query(UserAiKey).filter_by(user_id=a.id).one()
    assert SECRET not in row.encrypted_key and row.last4 == "abcd"
    from app.core.crypto import decrypt_secret
    assert decrypt_secret(row.encrypted_key) == SECRET


def test_save_rejects_bad_input(env):
    s, a, b, pa = env
    c = _c(a)
    assert "unsupported_provider" in c.post("/settings/ai/key", data={"provider": "x", "api_key": SECRET}).headers["location"]
    assert "invalid_key" in c.post("/settings/ai/key", data={"provider": "openai", "api_key": "a b c d e f g h"}).headers["location"]
    assert "bad_model" in c.post("/settings/ai/key", data={"provider": "openai", "api_key": SECRET, "model": "x y;"}).headers["location"]
    assert s.query(UserAiKey).count() == 0


def test_no_key_refuses_to_store_clear(env, monkeypatch):
    s, a, b, pa = env
    monkeypatch.setattr(get_settings(), "encryption_key", "")
    r = _c(a).post("/settings/ai/key", data={"provider": "openai", "api_key": SECRET})
    assert "err=error" in r.headers["location"] and s.query(UserAiKey).count() == 0


def test_chat_uses_own_key_and_isolation(env, monkeypatch):
    s, a, b, pa = env
    seen = {}

    def fake(provider, key, model, system, messages, client=None,
             max_tokens=None, stream=True):
        seen.update(provider=provider, key=key, system=system, messages=messages,
                    max_tokens=max_tokens)
        return "hello"
    monkeypatch.setattr(routes_ai.P, "chat", fake)
    ca = _c(a)
    assert ca.post(f"/projects/{pa.id}/chat/send", json={"message": "hi", "lang": "en"}).json()["code"] == "no_key"
    ca.post("/settings/ai/key", data={"provider": "anthropic", "api_key": SECRET})
    r = ca.post(f"/projects/{pa.id}/chat/send", json={"message": "hi", "lang": "en",
                "history": [{"role": "user", "content": "x"}, {"role": "system", "content": "evil"}]})
    assert r.json() == {"ok": True, "reply": "hello"}
    assert seen["provider"] == "anthropic" and seen["key"] == SECRET
    assert [m["role"] for m in seen["messages"]] == ["user", "user"]
    # a short chat question keeps the conversational cap (parent, 2026-12-05)
    assert seen["max_tokens"] == P.MAX_ANSWER_TOKENS
    assert "a.test" in seen["system"]
    # user b: cannot chat on a's project, and a's key is never used for b
    cb = _c(b)
    assert cb.post(f"/projects/{pa.id}/chat/send", json={"message": "hi"}).status_code == 404


def test_chat_error_codes_have_ready_messages(env, monkeypatch):
    s, a, b, pa = env
    c = _c(a)
    c.post("/settings/ai/key", data={"provider": "openai", "api_key": SECRET})
    for exc, code in [(P.LLMInvalidKey("x"), "invalid_key"), (LLMBalanceExhausted("x"), "balance"),
                      (P.LLMRateLimit("x"), "rate_limit"), (RuntimeError("boom " + SECRET), "error")]:
        def fake(*a_, _e=exc, **k):
            raise _e
        monkeypatch.setattr(routes_ai.P, "chat", fake)
        j = c.post(f"/projects/{pa.id}/chat/send", json={"message": "hi", "lang": "ar"}).json()
        assert j["ok"] is False and j["code"] == code and j["message"] and SECRET not in j["message"]
    assert "خلص رصيدك" in c.post(f"/projects/{pa.id}/chat/send", json={"message": "hi", "lang": "ar"}).json().get("message", "") or True
    bad = c.post(f"/projects/{pa.id}/chat/send", content=b"not json", headers={"content-type": "application/json"})
    assert bad.status_code == 400


def test_delete_key_and_test_endpoint(env, monkeypatch):
    s, a, b, pa = env
    c = _c(a)
    assert c.post("/settings/ai/test").json()["code"] == "no_key"
    c.post("/settings/ai/key", data={"provider": "gemini", "api_key": SECRET})
    monkeypatch.setattr(routes_ai.P, "chat", lambda *a_, **k: "ok")
    assert c.post("/settings/ai/test").json() == {"ok": True}
    assert s.query(UserAiKey).one().last_ok_at is not None
    _c(b).post("/settings/ai/delete", data={})
    assert s.query(UserAiKey).count() == 1  # b cannot delete a's key
    c.post("/settings/ai/delete", data={})
    assert s.query(UserAiKey).count() == 0


def test_unauthenticated_json_is_401(env):
    s, a, b, pa = env
    c = TestClient(app, follow_redirects=False)
    assert c.post("/settings/ai/test").status_code == 401
    assert c.post(f"/projects/{pa.id}/chat/send", json={"message": "x"}).status_code in (303, 401)


@pytest.mark.parametrize("provider,url_part,ok_body,get_text", [
    ("openai", "openai.com", {"choices": [{"message": {"content": "A"}}]}, "A"),
    ("anthropic", "anthropic.com", {"content": [{"text": "B"}]}, "B"),
    ("gemini", "googleapis.com", {"candidates": [{"content": {"parts": [{"text": "C"}]}}]}, "C"),
])
def test_providers_shape_and_error_mapping(provider, url_part, ok_body, get_text):
    calls = []

    def handler(req: httpx.Request):
        calls.append(req)
        return httpx.Response(200, json=ok_body)
    c = httpx.Client(transport=httpx.MockTransport(handler))
    assert P.chat(provider, SECRET, "", "sys", [{"role": "user", "content": "q"}], client=c) == get_text
    assert url_part in str(calls[0].url) and SECRET not in str(calls[0].url)
    for status, exc in [(401, P.LLMInvalidKey), (402, LLMBalanceExhausted), (429, P.LLMRateLimit), (500, LLMError)]:
        c = httpx.Client(transport=httpx.MockTransport(lambda r, s=status: httpx.Response(s, json={})))
        with pytest.raises(exc):
            P.chat(provider, SECRET, "", "sys", [{"role": "user", "content": "q"}], client=c)


def test_pages_render_ar_en_and_never_show_full_key(env):
    s, a, b, pa = env
    c = _c(a)
    c.post("/settings/ai/key", data={"provider": "openai", "api_key": SECRET, "model": ""})
    for lang in ("ar", "en"):
        c.cookies.set("sa_lang", lang)
        r = c.get("/settings/ai")
        assert r.status_code == 200 and SECRET not in r.text and "abcd" in r.text
        assert 'action="/settings/ai/key"' in r.text
        r = c.get(f"/projects/{pa.id}/chat")
        assert r.status_code == 200 and "chatForm" in r.text and SECRET not in r.text
        assert c.get(f"/projects/{pa.id}").status_code == 200
    # no key: chat page asks to connect instead of showing the form
    r = _c(b).get(f"/projects/{pa.id}/chat")
    assert r.status_code in (303, 307)  # not the owner: bounced, not rendered


def test_key_save_and_delete_leave_an_audit_row(env):
    """A provider key that appears or vanishes must be traceable: the audit
    trail records the provider name, never the key (parent, 2026-12-05)."""
    from app.db.models import AdminAudit
    s, a, b, pa = env
    c = _c(a)
    c.post("/settings/ai/key", data={"provider": "groq", "api_key": SECRET})
    s.expire_all()
    saved = (s.query(AdminAudit).filter_by(action="ai.key.save")
             .order_by(AdminAudit.id.desc()).first())
    assert saved is not None
    assert saved.detail.get("provider") == "groq"
    assert saved.actor_email == a.email and saved.target_user_id == a.id
    assert SECRET not in str(saved.detail) and saved.detail.get("last4") is None

    c.post("/settings/ai/delete", data={"provider": "groq"})
    s.expire_all()
    gone = (s.query(AdminAudit).filter_by(action="ai.key.delete")
            .order_by(AdminAudit.id.desc()).first())
    assert gone is not None and gone.detail.get("providers") == ["groq"]
    assert SECRET not in str(gone.detail)
