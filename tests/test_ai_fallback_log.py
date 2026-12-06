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
    """Three providers must fit inside the total budget.

    Measured live (item 78): gemini's first token took 3612ms and 3697ms, which
    sat on the old 3.5s line, so the chat fell back after 6.7s with one attempt.
    2.5s a call leaves room for two more inside the 8s budget.
    """
    assert R.PER_CALL_S <= 2.5
    assert R.PER_CALL_S * 3 <= R.TOTAL_BUDGET_S
    assert R.DETAIL_PER_CALL_S < R.DETAIL_TOTAL_BUDGET_S


def test_the_fallback_error_says_which_keys_the_account_had(monkeypatch):
    """`tried=1` alone could not say whether a second provider existed."""
    R.reset_state()

    def fake(provider, *a, **k):
        raise P.LLMError("timeout")

    monkeypatch.setattr(P, "chat", fake)
    keys = {n: {"key": "k", "model": ""} for n in ("groq", "gemini")}
    with pytest.raises(P.LLMError) as e:
        R.answer(keys, "sys", [{"role": "user", "content": "hi"}])
    assert e.value.keys == ["groq", "gemini"]
    assert e.value.usable == ["groq", "gemini"]


def test_a_slow_first_provider_still_leaves_the_second_one_usable(monkeypatch):
    """The first provider times out; the second one answers."""
    R.reset_state()
    calls = []

    def fake(provider, *a, **k):
        calls.append(provider)
        if provider == "gemini":
            raise P.LLMError("timeout")
        return "the answer"

    monkeypatch.setattr(P, "chat", fake)
    monkeypatch.setattr(R, "order", lambda keys: ["gemini", "groq"])
    reply, provider = R.answer({"gemini": {"key": "k1"}, "groq": {"key": "k2"}},
                               "sys", [{"role": "user", "content": "hi"}])
    assert reply == "the answer" and provider == "groq"
    # a timeout hands the time to the key that is waiting; only the last
    # provider, with nothing behind it, still gets its one retry
    # (parent, 2026-12-06)
    assert calls == ["gemini", "groq"]


def test_the_chain_of_attempts_rides_on_the_error(monkeypatch):
    R.reset_state()

    def fake(provider, *a, **k):
        raise P.LLMError("timeout")

    monkeypatch.setattr(P, "chat", fake)
    keys = {n: {"key": "k", "model": ""} for n in ("groq", "gemini")}
    with pytest.raises(P.LLMError) as e:
        R.answer(keys, "sys", [{"role": "user", "content": "hi"}])
    chain = e.value.attempts
    # the stalled first provider hands over at once; the last one, with no key
    # behind it, is retried once - so it is the only name that appears twice
    assert [a["p"] for a in chain] == ["groq", "gemini", "gemini"]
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


def test_the_row_says_keys_and_usable(monkeypatch):
    seen = {}

    def fake_record(exc, **kw):
        seen.update(kw)
        return 1

    monkeypatch.setattr("app.core.debuglog.record_error", fake_record)
    err = P.LLMError("all_providers_failed")
    err.tried = 1
    err.attempts = [{"p": "gemini", "e": "LLMError: timeout", "ms": 3697}]
    err.keys = ["gemini", "groq"]
    err.usable = ["gemini"]
    routes_ai._log_fallback(err, "/projects/3/chat/send", None)
    assert "keys=gemini,groq" in seen["extra"]
    assert "usable=gemini" in seen["extra"]
