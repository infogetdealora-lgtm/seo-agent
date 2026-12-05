"""A fallback answer must leave a trace, and the trace must carry no key.

The live chat answered from the crawl after 6.5s with no row anywhere, so
«المساعد مردّش» could not be diagnosed from outside (Fathi, items 77/78,
2026-12-05). These tests pin the two halves of the fix: the router records
which providers it called and how each failed, and the route stores that chain
on a debug_errors row — with any credential scrubbed out of the text.
"""
import pytest

from app.core.ai import providers as P
from app.core.ai import router as R
from app.web import routes_ai


def test_a_single_call_cannot_eat_the_whole_wait():
    """Two providers must fit inside the total budget."""
    assert R.PER_CALL_S <= 3.5
    assert R.PER_CALL_S * 2 <= R.TOTAL_BUDGET_S
    assert R.DETAIL_PER_CALL_S < R.DETAIL_TOTAL_BUDGET_S


def test_the_chain_of_attempts_rides_on_the_error(monkeypatch):
    R.reset_state()

    def fake(provider, *a, **k):
        raise P.LLMError("timeout")

    monkeypatch.setattr(P, "chat", fake)
    keys = {n: {"key": "k", "model": ""} for n in ("groq", "gemini")}
    with pytest.raises(P.LLMError) as e:
        R.answer(keys, "sys", [{"role": "user", "content": "hi"}])
    chain = e.value.attempts
    assert [a["p"] for a in chain] == ["groq", "gemini"]
    assert all(isinstance(a["ms"], int) for a in chain)
    assert "timeout" in chain[0]["e"]


def test_a_key_in_a_provider_error_never_reaches_the_note():
    exc = P.LLMError(
        "provider http 400 for https://api.example/v1?key=SECRET1234567890 "
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345")
    short = R._short(exc)
    assert "SECRET1234567890" not in short
    assert "abcdefghijklmnopqrstuvwxyz012345" not in short
    assert "***" in short


def test_the_fallback_row_says_which_providers_were_tried(monkeypatch):
    seen = {}

    def fake_record(exc, **kw):
        seen.update(kw)
        return 1

    monkeypatch.setattr("app.core.debuglog.record_error", fake_record)
    err = P.LLMError("all_providers_failed")
    err.tried = 2
    err.attempts = [{"p": "groq", "e": "LLMError: timeout", "ms": 3500},
                    {"p": "gemini", "e": "LLMRateLimit: 429", "ms": 120}]
    routes_ai._log_fallback(err, "/projects/1/chat/send", None)
    assert seen["where"] == "ai fallback"
    assert seen["path"] == "/projects/1/chat/send"
    assert "tried=2" in seen["extra"]
    assert "groq" in seen["extra"] and "3500ms" in seen["extra"]
