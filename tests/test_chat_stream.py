"""Streaming chat + a longer wait for detailed questions (Fathi, 2026-12-05).

A 206-char question on the live build returned the local fallback after 9s and
never showed a model answer: the interactive wait was 8s total / 7s per call
while a detailed question asks for a 900-token answer, and the browser only
saw the finished reply.
"""
import inspect
import pathlib

from app.core.ai import providers as P
from app.core.ai import router as R
from app.web import routes_ai

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_each_delta_reaches_the_sink():
    src = inspect.getsource(P._stream)
    assert "_emit_local" in src
    assert "_emit(chunk)" in src


def test_chat_takes_an_emit_sink():
    assert "emit" in inspect.signature(P.chat).parameters


def test_the_router_hands_the_sink_down_only_when_streaming():
    src = inspect.getsource(R.answer)
    assert '_kw["emit"] = emit' in src


def test_detail_questions_wait_longer():
    assert R.DETAIL_TOTAL_BUDGET_S > R.TOTAL_BUDGET_S
    assert R.DETAIL_PER_CALL_S > R.PER_CALL_S
    src = inspect.getsource(R.answer)
    assert "DETAIL_PER_CALL_S if detail" in src
    assert "DETAIL_TOTAL_BUDGET_S if detail" in src


def test_a_streamed_answer_emits_tokens_and_returns_the_reply(monkeypatch):
    seen = []

    def fake_chat(provider, key, model, system, messages, **kw):
        emit = kw.get("emit")
        for piece in ("أهلا ", "بيك"):
            if emit:
                emit(piece)
        return "أهلا بيك"

    monkeypatch.setattr(R.P, "chat", fake_chat)
    reply, used = R.answer({"groq": {"key": "k", "model": "m"}}, "sys",
                           [{"role": "user", "content": "hi"}], "ar",
                           emit=seen.append)
    assert reply == "أهلا بيك"
    assert seen == ["أهلا ", "بيك"]


def test_the_endpoint_is_an_event_stream_and_the_page_uses_it():
    # the SSE body lives in one helper now, shared with the floating drawer,
    # so both surfaces deliver an answer the same way
    src = inspect.getsource(routes_ai.sse_answer)
    assert "text/event-stream" in src
    assert "emit=" in src
    assert "sse_answer(" in inspect.getsource(routes_ai.chat_stream)
    assert "/chat/stream" in (ROOT / "app/web/templates/chat.html").read_text()
    assert "/chat/stream" in (ROOT / "app/web/static/floating-chat.js").read_text()


def test_groq_leads_the_fallback_order():
    """Ahmed, 2026-12-05: a normal account must not meet the slowest provider.

    Same question, same minute: gemini timed out after 15.15s with zero
    characters, groq answered in 0.54s to its first token.
    """
    from app.core.ai import providers as P
    order = list(P.FALLBACK_ORDER)
    assert order[0] == "groq"
    assert order[1] == "gemini"
    assert set(order) == set(P.PROVIDERS)


def test_a_locked_account_gets_403_from_every_gated_service():
    """features_locked used to hide the buttons and nothing else.

    Ahmed, 2026-12-05: a locked account's gated endpoints must answer 403 on
    the server, not quietly work. Admins keep the top plan (plan_limits
    returns before this check).
    """
    from app.core import plans as PL

    class U:
        is_admin = False
        features_locked = True
        plan = "free"
        feature_overrides = None

    limits = PL.plan_limits(U())
    for key in PL.SERVICE_KEYS:
        assert limits[key] is False, key
    assert limits.get("projects") is not None  # reading what it has still works

    class Admin(U):
        is_admin = True

    assert any(PL.plan_limits(Admin()).get(k) for k in PL.SERVICE_KEYS)
