"""The provider registry and the switching chain (Ahmed, 2026-12-05).

The dropdown, the fallback order and the adapters all read PROVIDER_INFO, so a
provider can never be in the code and missing from the UI. These tests are the
guard for that: read the registry, see all 13 in the dropdown, and prove the
chain moves on for 429 / 402 / 5xx / timeout and falls back when all fail.
"""
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings
from app.core.ai import providers as P
from app.core.ai import router as R
from app.db.models import Base, User, Project
from app.db.session import get_db
from app.main import app
from app.web import auth


@pytest.fixture
def two_accounts(monkeypatch):
    monkeypatch.setattr(get_settings(), "encryption_key", Fernet.generate_key().decode())
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    S = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    s = S()
    a = User(email="a@x.test", password_hash="x", plan="growth", is_active=True, email_confirmed=True)
    s.add(a); s.flush()
    pa = Project(name="A", base_url="https://a.test", user_id=a.id)
    s.add(pa); s.commit()
    ids = {"a": a.id, "pa": pa.id}

    def _db():
        d = S()
        try:
            yield d
        finally:
            d.close()
    app.dependency_overrides[get_db] = _db

    def client(email):
        c = TestClient(app, follow_redirects=False)
        c.cookies.set("sa_session", auth._signer().dumps({"u": email}))
        return c

    yield {"ids": ids, "SL": S, "client": client}
    app.dependency_overrides.clear()

ORDER = ["gemini", "groq", "cloudflare", "openrouter", "mistral", "together",
         "cerebras", "huggingface", "cohere", "openai", "anthropic",
         "deepseek", "xai"]


def test_registry_has_the_thirteen_providers_in_order():
    assert list(P.PROVIDERS) == ORDER
    assert list(P.PROVIDER_INFO) == ORDER
    # groq first: the fast free tier leads the fallback order (Ahmed, 2026-12-05)
    assert list(P.FALLBACK_ORDER) == ["groq"] + [p for p in ORDER if p != "groq"]
    for name, info in P.PROVIDER_INFO.items():
        assert info["label"] and info["default_model"], name
        assert info["kind"] in ("openai", "anthropic", "gemini", "cloudflare", "cohere")
        assert isinstance(info.get("free"), bool)


def test_every_provider_has_a_model_default():
    assert set(P.DEFAULT_MODELS) == set(P.PROVIDERS)


def test_dropdown_lists_every_provider(two_accounts):
    c = two_accounts["client"]("a@x.test")
    html = c.get("/settings/ai").text
    for name in ORDER:
        assert f'value="{name}"' in html, name
    # nothing saved yet: every one of them says it needs a key
    assert html.count("محتاج مفتاح") >= len(ORDER)


def test_a_saved_provider_is_marked_connected(two_accounts):
    from app.db.models import UserAiKey
    from app.core.crypto import encrypt_secret
    ids = two_accounts["ids"]
    s = two_accounts["SL"]()
    s.add(UserAiKey(user_id=ids["a"], provider="groq", model="",
                    encrypted_key=encrypt_secret("gsk-test-123456") or "x", last4="3456"))
    s.commit(); s.close()
    html = two_accounts["client"]("a@x.test").get("/settings/ai").text
    assert "متصل" in html
    assert html.count("محتاج مفتاح") >= len(ORDER) - 1


def _key(name="gemini"):
    return {name: {"key": "k-" + name, "model": ""}}


@pytest.mark.parametrize("exc", [P.LLMRateLimit("429"), P.LLMBalanceExhausted("402"),
                                 P.LLMError("provider http 503"),
                                 P.LLMError("timeout")])
def test_a_failing_provider_moves_to_the_next(monkeypatch, exc):
    R.reset_state()
    calls = []

    def fake(provider, key, model, system, msgs, **kw):
        calls.append(provider)
        if provider == "groq":      # first in the standard order (Ahmed, 2026-12-05)
            raise exc
        return "من gemini"

    monkeypatch.setattr(P, "chat", fake)
    keys = {"gemini": {"key": "a", "model": ""}, "groq": {"key": "b", "model": ""}}
    reply, used = R.answer(keys, "sys", [{"role": "user", "content": "hi"}])
    assert reply == "من gemini" and used == "gemini"
    # a dropped connection gets one more attempt on the same provider before the
    # next one is tried; a timeout moves on at once while another key is waiting,
    # and a rate limit or a dead balance never retries (parent, 2026-12-06).
    expected = ["groq", "groq", "gemini"] if str(exc) == "network" else ["groq", "gemini"]
    assert calls == expected


def test_every_provider_failing_raises_all_providers_failed(monkeypatch):
    R.reset_state()

    def fake(*a, **k):
        raise P.LLMRateLimit("429")

    monkeypatch.setattr(P, "chat", fake)
    keys = {n: {"key": "k", "model": ""} for n in ("gemini", "groq", "cohere")}
    with pytest.raises(P.LLMError) as e:
        R.answer(keys, "sys", [{"role": "user", "content": "hi"}])
    assert str(e.value) == "all_providers_failed"
    assert e.value.tried == 3 and isinstance(e.value.last, P.LLMRateLimit)


def test_three_failures_put_a_provider_in_cooldown(monkeypatch):
    R.reset_state()

    def fake(provider, *a, **k):
        if provider == "groq":
            raise P.LLMError("provider http 500")
        return "من gemini"

    monkeypatch.setattr(P, "chat", fake)
    keys = {"gemini": {"key": "a", "model": ""}, "groq": {"key": "b", "model": ""}}
    for _ in range(3):
        R.answer(keys, "sys", [{"role": "user", "content": "hi"}])
    assert R.available("groq") is False          # cooling down
    assert R.available("gemini") is True


def test_a_single_key_in_cooldown_is_still_tried(monkeypatch):
    """One key and no other option must not mean ten minutes of dead chat."""
    R.reset_state()
    for _ in range(3):
        R.note_failure("openai")
    assert R.available("openai") is False
    monkeypatch.setattr(P, "chat", lambda *a, **k: "رد")
    reply, used = R.answer({"openai": {"key": "k", "model": ""}}, "sys",
                           [{"role": "user", "content": "hi"}])
    assert reply == "رد" and used == "openai"


def test_the_whole_answer_has_an_eight_second_budget(monkeypatch):
    R.reset_state()
    import time as _t
    start = _t.monotonic()

    def slow(provider, key, model, system, msgs, **kw):
        _t.sleep(0.6)
        raise P.LLMError("provider http 500")

    monkeypatch.setattr(P, "chat", slow)
    keys = {n: {"key": "k", "model": ""} for n in ORDER}
    with pytest.raises(P.LLMError):
        R.answer(keys, "sys", [{"role": "user", "content": "hi"}], budget_s=1.0)
    assert _t.monotonic() - start < 3.0


def test_a_stale_session_goes_to_login_instead_of_500(two_accounts):
    """A cookie naming a deleted or deactivated account used to 500
    /settings/ai; the page now clears it and goes to /login (Nader, 2026-12-05)."""
    c = TestClient(app, follow_redirects=False)
    c.cookies.set("sa_session", auth._signer().dumps({"u": "ghost@nowhere.test"}))
    r = c.get("/settings/ai")
    assert r.status_code == 303, r.status_code
    assert r.headers["location"].startswith("/login")


def test_one_crawl_at_a_time_and_two_workers(monkeypatch):
    """A second crawl must wait for the slot, not double the memory a free
    instance does not have (502 while a scan ran, 2026-12-05)."""
    from app.core.crawler import crawl as C
    from app.config import get_settings
    s = get_settings()
    monkeypatch.setattr(s, "crawl_max_concurrent", 1, raising=False)
    monkeypatch.setattr(s, "crawl_workers", 2, raising=False)
    monkeypatch.setattr(s, "crawl_gate_wait_s", 0, raising=False)
    gate = C._crawl_gate()
    gate.acquire()          # a crawl is already running
    try:
        with pytest.raises(C.CrawlBusy):
            C.run_crawl(None, None)
    finally:
        gate.release()
    assert C._crawl_gate().acquire(timeout=1)
    C._crawl_gate().release()


def test_public_signup_is_never_an_admin(two_accounts):
    """The role can never come from a request: a new account is a plain user,
    and the admin bootstrap is the only other door (2026-12-05)."""
    from app.web import auth
    from app.db.models import User
    s = two_accounts["SL"]()
    u = auth.create_user(s, "newbie@x.test", "pw-123456", confirmed=True)
    assert u.is_admin is False
    s.expunge_all()
    row = s.query(User).filter_by(email="newbie@x.test").one()
    assert row.is_admin is False
    s.close()
    # and the parameter is gone, so no route can pass it
    import inspect
    assert "is_admin" not in inspect.signature(auth.create_user).parameters


def test_a_resume_starts_from_the_saved_frontier():
    """The frontier is the queue as it stood when the run stopped, so a resume
    continues where it stopped instead of rediscovering the site (2026-12-05)."""
    from app.core.crawler import crawl as C
    from app.db.models import CrawlRun
    import inspect
    src = inspect.getsource(C._run_crawl_inner)
    assert "resume_run.frontier" in src          # seeded from the checkpoint
    assert "run.frontier = [u for u in queue" in src  # written with every batch
    assert "frontier" in CrawlRun.__table__.columns


def test_the_audit_resumes_from_the_check_it_stopped_at():
    from app.core.audit import runner as R
    import inspect
    src = inspect.getsource(R.run_audit)
    assert "resume_from = getattr(run, \"audit_resume_from\"" in src
    assert "run.audit_resume_from = skipped[0] if skipped else None" in src
    from app.db.models import CrawlRun
    assert "audit_resume_from" in CrawlRun.__table__.columns
    assert "audit_skipped" in CrawlRun.__table__.columns
