"""A timeout gets one more attempt before the next provider is tried.

A first token that never comes is usually a cold connection, not a dead
provider: gemini on the live build timed out at 3.6-3.7s and answered the same
account in other rows. One retry on the same provider is cheaper than dropping
to a worse answer - and it must be cut from that provider's own slice, so a slow
provider still never spends the seconds of the one after it (parent, 2026-12-06).
"""
from app.core.ai import providers as P
from app.core.ai import router as R


def _keys():
    return {"gemini": {"key": "k1"}, "groq": {"key": "k2"}}


def _ask():
    return R.answer(_keys(), "sys", [{"role": "user", "content": "hi"}])


def test_a_timeout_is_retried_on_the_same_provider_before_the_next(monkeypatch):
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
    assert reply == "the answer" and provider == "groq"
    assert calls == ["gemini", "gemini", "groq"], calls


def test_a_provider_that_recovers_on_the_retry_is_the_one_that_answers(monkeypatch):
    R.reset_state()
    state = {"n": 0}

    def fake_chat(provider, *a, **k):
        if provider == "gemini":
            state["n"] += 1
            if state["n"] == 1:
                raise P.LLMError("timeout")
            return "second time lucky"
        return "groq answer"

    monkeypatch.setattr(P, "client_for", lambda seconds=None, **k: object())
    monkeypatch.setattr(P, "chat", fake_chat)
    monkeypatch.setattr(R, "order", lambda keys: ["gemini", "groq"])
    reply, provider = _ask()
    assert (reply, provider) == ("second time lucky", "gemini")


def test_the_retry_never_takes_the_next_providers_seconds(monkeypatch):
    R.reset_state()
    seen = []

    def fake_chat(provider, *a, **k):
        if provider == "gemini":
            raise P.LLMError("timeout")
        return "ok"

    monkeypatch.setattr(P, "client_for", lambda seconds=None, **k: (seen.append(seconds), object())[1])
    monkeypatch.setattr(P, "chat", fake_chat)
    monkeypatch.setattr(R, "order", lambda keys: ["gemini", "groq"])
    _ask()
    assert seen[0] <= R.PRIMARY_PER_CALL_S
    assert seen[1] <= R.PRIMARY_PER_CALL_S          # the retry, still gemini's slice
    assert seen[2] >= R.OTHER_PER_CALL_S            # groq keeps its own wait


def test_one_retry_means_one_retry(monkeypatch):
    R.reset_state()
    calls = []

    def fake_chat(provider, *a, **k):
        calls.append(provider)
        if provider == "gemini":
            raise P.LLMError("timeout")
        return "ok"

    monkeypatch.setattr(P, "client_for", lambda seconds=None, **k: object())
    monkeypatch.setattr(P, "chat", fake_chat)
    monkeypatch.setattr(R, "order", lambda keys: ["gemini", "groq"])
    _ask()
    assert calls.count("gemini") == 2, calls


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


def test_every_provider_is_retried_once_before_the_fallback(monkeypatch):
    """Two providers, both timing out, is four calls - not two. The fallback
    only shows after each of them had its second chance."""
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
    assert calls == ["gemini", "gemini", "groq", "groq"], calls
