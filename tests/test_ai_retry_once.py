"""A timeout costs the next provider its turn only when nobody else is waiting.

The live chat measured on 2026-12-06: groq returned empty_reply(1534ms), then
gemini timed out at 6154ms and 6149ms before groq - already first in the order -
got a turn, so the person waited 17,578ms for a fallback. A provider that
stalled for its whole slice is slow, not cold: when another key is waiting, the
next key gets the time instead of a second chance for the one that stalled. A
dropped connection still retries, and a lone provider still gets its one retry
(parent, 2026-12-06).
"""
from app.core.ai import providers as P
from app.core.ai import router as R


def _keys():
    return {"gemini": {"key": "k1"}, "groq": {"key": "k2"}}


def _ask(keys=None):
    return R.answer(keys or _keys(), "sys", [{"role": "user", "content": "hi"}])


def test_a_timeout_with_a_key_waiting_moves_straight_to_that_key(monkeypatch):
    R.reset_state()
    calls = []

    def fake_chat(provider, *a, **k):
        calls.append(provider)
        if provider == "gemini":
            raise P.LLMError("timeout")
        return "the answer"

    monkeypatch.setattr(P, "client_for", lambda seconds=None, **k: object())
    monkeypatch.setattr(P, "chat", fake_chat)
    monkeypatch.setattr(R, "order", lambda keys: ["gemini", "groq"])
    reply, provider = _ask()
    assert (reply, provider) == ("the answer", "groq")
    assert calls == ["gemini", "groq"], calls


def test_the_last_provider_still_gets_its_one_retry(monkeypatch):
    """Nothing is waiting behind it, so the retry is still the better bet."""
    R.reset_state()
    calls = []
    state = {"n": 0}

    def fake_chat(provider, *a, **k):
        calls.append(provider)
        if provider == "gemini":
            raise P.LLMError("timeout")
        state["n"] += 1
        if state["n"] == 1:
            raise P.LLMError("timeout")
        return "second time lucky"

    monkeypatch.setattr(P, "client_for", lambda seconds=None, **k: object())
    monkeypatch.setattr(P, "chat", fake_chat)
    monkeypatch.setattr(R, "order", lambda keys: ["gemini", "groq"])
    reply, provider = _ask()
    assert (reply, provider) == ("second time lucky", "groq")
    assert calls == ["gemini", "groq", "groq"], calls


def test_a_lone_provider_is_still_retried_once(monkeypatch):
    R.reset_state()
    calls = []

    def fake_chat(provider, *a, **k):
        calls.append(provider)
        if len(calls) == 1:
            raise P.LLMError("timeout")
        return "the answer"

    monkeypatch.setattr(P, "client_for", lambda seconds=None, **k: object())
    monkeypatch.setattr(P, "chat", fake_chat)
    monkeypatch.setattr(R, "order", lambda keys: ["gemini"])
    reply, provider = _ask({"gemini": {"key": "k1"}})
    assert (reply, provider) == ("the answer", "gemini")
    assert calls == ["gemini", "gemini"], calls


def test_a_dropped_connection_is_still_retried_with_a_sibling_waiting(monkeypatch):
    R.reset_state()
    calls = []
    state = {"n": 0}

    def fake_chat(provider, *a, **k):
        calls.append(provider)
        if provider == "gemini":
            state["n"] += 1
            if state["n"] == 1:
                raise P.LLMError("network")
            return "back online"
        return "groq answer"

    monkeypatch.setattr(P, "client_for", lambda seconds=None, **k: object())
    monkeypatch.setattr(P, "chat", fake_chat)
    monkeypatch.setattr(R, "order", lambda keys: ["gemini", "groq"])
    reply, provider = _ask()
    assert (reply, provider) == ("back online", "gemini")
    assert calls == ["gemini", "gemini"], calls


def test_a_dead_key_is_not_retried(monkeypatch):
    R.reset_state()
    calls = []

    def fake_chat(provider, *a, **k):
        calls.append(provider)
        if provider == "gemini":
            raise P.LLMInvalidKey("invalid key")
        return "ok"

    monkeypatch.setattr(P, "client_for", lambda seconds=None, **k: object())
    monkeypatch.setattr(P, "chat", fake_chat)
    monkeypatch.setattr(R, "order", lambda keys: ["gemini", "groq"])
    reply, provider = _ask()
    assert (reply, provider) == ("ok", "groq")
    assert calls == ["gemini", "groq"], calls


def test_two_stalled_providers_cost_one_call_each_plus_the_last_retry(monkeypatch):
    """Two providers that both time out are three calls, not four: the first
    hands over at once, and only the one with nothing behind it is retried. The
    fallback must not wait 17.6s to say it has nothing."""
    R.reset_state()
    calls = []

    def fake_chat(provider, *a, **k):
        calls.append(provider)
        raise P.LLMError("timeout")

    monkeypatch.setattr(P, "client_for", lambda seconds=None, **k: object())
    monkeypatch.setattr(P, "chat", fake_chat)
    monkeypatch.setattr(R, "order", lambda keys: ["gemini", "groq"])
    try:
        _ask()
    except P.LLMError as e:
        assert str(e) == "all_providers_failed"
        assert getattr(e, "tried", 0) == 2
    else:
        raise AssertionError("no error raised")
    assert calls == ["gemini", "groq", "groq"], calls
