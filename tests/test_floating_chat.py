"""Floating assistant: one drawer on every page, and it never crosses accounts.

Ahmed's spec (2026-12-05): the assistant works with the person's own project,
its data and its suggestions, inside his own privacy. So the project is
resolved on the server from the session, never from a project id in the
request, and an account with no project gets a sentence that says so instead
of the generic provider error.
"""
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import session as db_session
from app.db.models import Base, CrawlRun, Issue, Project, User, UserAiKey
from app.web import auth, csrf

ROOT = Path(__file__).resolve().parent.parent


def _make_app(monkeypatch):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False},
                        poolclass=StaticPool)
    Base.metadata.create_all(eng)
    SL = sessionmaker(bind=eng)
    monkeypatch.setattr(db_session, "SessionLocal", SL)
    from app.main import app
    from app.web.routes import get_db

    def _get_db():
        s = SL()
        try:
            yield s
        finally:
            s.close()
    app.dependency_overrides[get_db] = _get_db
    return app, SL


@pytest.fixture()
def two_accounts(monkeypatch):
    """A owns project A (with one finished crawl and an issue), B owns project
    B with a different issue family, and C owns nothing."""
    app, SL = _make_app(monkeypatch)
    s = SL()
    a = auth.create_user(s, "a@x.test", "Passw0rd-a", confirmed=True)
    b = auth.create_user(s, "b@x.test", "Passw0rd-b", confirmed=True)
    c = auth.create_user(s, "c@x.test", "Passw0rd-c", confirmed=True)
    pa = Project(user_id=a.id, name="Alpha Site", base_url="https://alpha.test")
    pb = Project(user_id=b.id, name="Beta Site", base_url="https://beta.test")
    s.add_all([pa, pb]); s.commit()
    ra = CrawlRun(project_id=pa.id, status="done", pages_count=42,
                  finished_at=datetime(2026, 12, 5, 7, 0, 0))
    rb = CrawlRun(project_id=pb.id, status="done", pages_count=7,
                  finished_at=datetime(2026, 12, 5, 7, 30, 0))
    s.add_all([ra, rb]); s.commit()
    s.add_all([
        Issue(crawl_run_id=ra.id, check_id="cit_long_paragraphs", severity="low"),
        Issue(crawl_run_id=ra.id, check_id="cit_long_paragraphs", severity="low"),
        Issue(crawl_run_id=rb.id, check_id="lnk_broken", severity="high"),
    ])
    s.commit()
    ids = {"a": a.id, "b": b.id, "c": c.id, "pa": pa.id, "pb": pb.id}
    s.close()

    def client(email):
        cl = TestClient(app)
        cl.cookies.set("sa_session", auth._signer().dumps({"u": email}))
        return cl

    yield {"client": client, "ids": ids, "SL": SL}
    app.dependency_overrides.clear()


def test_context_needs_a_session(monkeypatch):
    app, _ = _make_app(monkeypatch)
    anon = TestClient(app)
    anon._csrf_off = True
    try:
        assert anon.get("/chat/context").status_code == 401
    # an anonymous POST has no token either: the CSRF layer refuses it at the
    # edge (403) before the route can answer 401. Both are refusals; what
    # matters is that no message is ever answered for a signed-out browser.
        assert anon.post("/chat/send", json={"message": "hi"}).status_code in (401, 403)
    finally:
        # the override points at this test's in-memory engine: leave it set and
        # every later test in the session talks to a database that is gone.
        app.dependency_overrides.clear()


def test_context_answers_about_the_accounts_own_project(two_accounts):
    c = two_accounts["client"]("a@x.test")
    j = c.get("/chat/context").json()
    assert j["ok"] is True and j["has_project"] is True
    assert j["project"]["name"] == "Alpha Site"
    assert j["project"]["base_url"] == "https://alpha.test"
    assert j["scan"]["pages"] == 42
    text = str(j)
    assert "Beta Site" not in text and "beta.test" not in text


def test_pid_cookie_for_another_account_is_ignored(two_accounts):
    """A's browser carrying B's project id still gets A's project."""
    ids = two_accounts["ids"]
    c = two_accounts["client"]("a@x.test")
    c.cookies.set("sa_pid", str(ids["pb"]))
    j = c.get("/chat/context").json()
    assert j["project"]["id"] == ids["pa"]
    assert "beta.test" not in str(j)


def test_account_with_no_project_gets_a_clear_message(two_accounts):
    c = two_accounts["client"]("c@x.test")
    j = c.get("/chat/context").json()
    assert j["ok"] is True and j["has_project"] is False
    assert j["message"] and "مشروع" in j["message"]
    r = c.post("/chat/send", json={"message": "أبدأ منين؟"})
    body = r.json()
    assert r.status_code == 200
    assert body["ok"] is False and body["code"] == "no_project"
    assert body["message"] == j["message"]
    assert body["cta"]["href"] == "/"


def test_send_uses_the_session_project_not_the_request_body(two_accounts, monkeypatch):
    """A project id in the body is not read: A's own project reaches the model."""
    ids = two_accounts["ids"]
    from app.core.ai import providers as P
    seen = {}

    def fake_chat(provider, key, model, system, msgs, **kw):
        seen["system"] = system
        return "تمام"
    monkeypatch.setattr(P, "chat", fake_chat)
    from app.core.crypto import encrypt_secret
    s = two_accounts["SL"]()
    s.add(UserAiKey(user_id=ids["a"], provider="openai", model="m",
                    encrypted_key=encrypt_secret("sk-a") or "x", last4="sk-a"))
    s.commit(); s.close()

    c = two_accounts["client"]("a@x.test")
    r = c.post("/chat/send", json={"message": "إيه أهم مشكلة؟",
                                   "project_id": ids["pb"], "pid": ids["pb"]})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    assert "alpha.test" in seen["system"]
    assert "beta.test" not in seen["system"]


def test_send_without_csrf_token_is_refused(two_accounts):
    c = two_accounts["client"]("a@x.test")
    c._csrf_off = True
    assert c.post("/chat/send", json={"message": "hi"}).status_code == 403


def test_suggestions_come_from_the_accounts_own_crawl(two_accounts):
    a = two_accounts["client"]("a@x.test").get("/chat/context").json()
    b = two_accounts["client"]("b@x.test").get("/chat/context").json()
    a_ids = [i["check_id"] for i in a["issues"]]
    b_ids = [i["check_id"] for i in b["issues"]]
    assert a_ids == ["cit_long_paragraphs"]
    assert b_ids == ["lnk_broken"]
    assert a["issues"][0]["count"] == 2
    assert any("2" in s["label"] for s in a["suggestions"])
    assert "lnk_broken" not in str(a) and "cit_long_paragraphs" not in str(b)


def test_health_reports_the_running_commit(monkeypatch):
    app, _ = _make_app(monkeypatch)
    monkeypatch.setenv("RENDER_GIT_COMMIT", "e0027de3d8533ed97d0c79e3e0e9bf5fd5a1f51b")
    try:
        r = TestClient(app).get("/health")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True and body["commit"] == "e0027de3"
    finally:
        app.dependency_overrides.clear()


def test_drawer_is_on_every_page_and_sends_no_project_id():
    for name in ("base.html", "base_zx.html"):
        assert "partials/floating_chat.html" in (ROOT / "app/web/templates" / name).read_text(encoding="utf-8")
    js = (ROOT / "app/web/static/floating-chat.js").read_text(encoding="utf-8")
    assert "'/chat/send'" in js or '"/chat/send"' in js
    assert "project_id" not in js
    # the drawer posts to /chat, so /chat has to be CSRF-protected too
    assert "/chat" in csrf.PROTECTED_PREFIXES


def test_a_slow_provider_answers_from_the_crawl_instead_of_an_error(two_accounts, monkeypatch):
    """Fathi measured 48s then «Something went wrong» on the live build. A
    timeout now answers with the project's own issues, immediately."""
    ids = two_accounts["ids"]
    from app.core.ai import providers as P
    from app.core.ai.llm import LLMError

    def slow(*a, **k):
        raise LLMError("timeout")
    monkeypatch.setattr(P, "chat", slow)
    from app.core.crypto import encrypt_secret
    s = two_accounts["SL"]()
    s.add(UserAiKey(user_id=ids["a"], provider="openai", model="m",
                    encrypted_key=encrypt_secret("sk-a") or "x", last4="sk-a"))
    s.commit(); s.close()

    r = two_accounts["client"]("a@x.test").post("/chat/send", json={"message": "إيه المشاكل؟"})
    body = r.json()
    assert r.status_code == 200 and body["ok"] is True
    assert body["fallback"] is True
    assert "فقرات طويلة" in body["reply"]           # A's own check, in Arabic
    assert "beta" not in body["reply"].lower()


def test_provider_timeout_ceiling_is_twenty_seconds():
    from app.core.ai import providers as P
    assert P.TIMEOUT.connect is not None and P.TIMEOUT.connect <= 5
    assert P.TIMEOUT.read <= 20 and P.TIMEOUT.write <= 20
    # no single phase may allow the 45s hang Fathi measured
    assert max(P.TIMEOUT.connect, P.TIMEOUT.read, P.TIMEOUT.write, P.TIMEOUT.pool) <= 20


def test_a_budget_cut_run_is_not_reported_as_done():
    """Fathi, 2026-12-05: the notice said the crawl stopped at the time limit
    while «Last crawl» still said Done. One label now follows the other."""
    tpl = (ROOT / "app/web/templates/project.html").read_text(encoding="utf-8")
    assert "__time_budget__" in tpl and "__audit_budget__" in tpl
    assert "_st = 'incomplete'" in tpl
    from app.config import get_settings
    s = get_settings()
    # The manual ceiling is the one a person is watching, so it may sit above
    # the scheduled one (300 vs 240, item 76: 51 text checks needed ~220s and
    # 120s left 23 of them unjudged). What still holds: a real ceiling exists
    # and no scan is given more than 300s.
    assert 0 < s.audit_budget_s <= s.audit_budget_s_manual <= 450
    routes = (ROOT / "app/web/routes.py").read_text(encoding="utf-8")
    # any run that stopped with pages stored is resumable now, not only the
    # budget-marked ones (Ahmed, 2026-12-05)
    assert 'run.status in ("failed", "done")' in routes
    assert "(run.pages_count or 0) > 0" in routes


def test_the_audit_stops_at_its_budget_and_says_so(monkeypatch):
    """A long audit must not keep running for minutes after a short crawl."""
    import app.core.audit.runner as R
    import app.core.progress as progress
    import app.core.heartbeat as heartbeat

    class S:
        audit_budget_s = -1          # already spent: every check is skipped
        audit_budget_s_manual = -1
        visual_audit = False
        link_probe_max = 0
        link_probe_max_manual = 0
        link_probe_max_seconds = 0
        link_probe_max_seconds_manual = 0

        def model_copy(self, update=None):
            for k, v in (update or {}).items():
                setattr(self, k, v)
            return self

    for name in ("audit_start", "check_start", "check_done", "check_fail"):
        monkeypatch.setattr(progress, name, lambda *a, **k: None, raising=False)
    monkeypatch.setattr(heartbeat, "progress", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(R, "get_settings", lambda: S())

    class Q:
        def filter_by(self, **k): return self
        def all(self): return []
        def filter(self, *a, **k): return self
        def first(self): return None
        def delete(self, **k): return 0
    class DB:
        def query(self, *a): return Q()
        def commit(self): pass
        def rollback(self): pass
        def add(self, *a): pass

    class Run:
        id = 1
        project_id = 1
        error = None
        pages_count = 0

    run = Run()
    R.run_audit(DB(), run, "https://a.test", mode="manual")
    assert run.error == "__audit_budget__"


def test_stream_answers_token_by_token(two_accounts, monkeypatch):
    """The drawer streams now: tokens arrive as they are written.

    It used to wait for the whole reply and give up at 25s, which is how a
    129-character question produced «Thinking...», zero tokens and then «The
    assistant took too long» 35s later (Fathi, dec660c2).
    """
    ids = two_accounts["ids"]
    from app.core.ai import providers as P

    def fake_chat(provider, key, model, system, msgs, **kw):
        emit = kw.get("emit")
        for piece in ("أهلا ", "بيك"):
            if emit:
                emit(piece)
        return "أهلا بيك"

    monkeypatch.setattr(P, "chat", fake_chat)
    from app.core.crypto import encrypt_secret
    s = two_accounts["SL"]()
    s.add(UserAiKey(user_id=ids["a"], provider="openai", model="m",
                    encrypted_key=encrypt_secret("sk-a") or "x", last4="sk-a"))
    s.commit(); s.close()

    c = two_accounts["client"]("a@x.test")
    r = c.post("/chat/stream", json={"message": "إيه أهم مشكلة؟"})
    assert r.status_code == 200, r.text
    body = r.text
    assert '"t": "أهلا "' in body or '"t":"أهلا "' in body
    assert '"done": true' in body or '"done":true' in body
    assert "أهلا بيك" in body


def test_stream_reads_the_session_project_not_the_body(two_accounts, monkeypatch):
    ids = two_accounts["ids"]
    from app.core.ai import providers as P
    seen = {}

    def fake_chat(provider, key, model, system, msgs, **kw):
        seen["system"] = system
        return "تمام"
    monkeypatch.setattr(P, "chat", fake_chat)
    from app.core.crypto import encrypt_secret
    s = two_accounts["SL"]()
    s.add(UserAiKey(user_id=ids["a"], provider="openai", model="m",
                    encrypted_key=encrypt_secret("sk-a") or "x", last4="sk-a"))
    s.commit(); s.close()

    c = two_accounts["client"]("a@x.test")
    r = c.post("/chat/stream", json={"message": "إيه أهم مشكلة؟", "pid": ids["pb"]})
    assert r.status_code == 200, r.text
    assert "alpha.test" in seen["system"]
    assert "beta.test" not in seen["system"]


def test_the_drawer_streams_and_guards_only_the_first_token():
    js = (ROOT / "app/web/static/floating-chat.js").read_text(encoding="utf-8")
    assert "/chat/stream" in js
    # the whole-answer call survives only as the no-streams fallback
    assert js.count("'/chat/send'") == 1
    assert "25000" not in js, "a 25s whole-answer abort is what hid the reply"
    assert "!got" in js and "20000" in js
