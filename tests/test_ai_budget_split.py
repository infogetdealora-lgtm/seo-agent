"""Each provider gets its own wait, not a share of one pot.

The live chat cut gemini at 2.8s of an 8s pot, it timed out at 3.6-3.7s, and the
person got the fallback after 6.6s without another provider ever being tried.
The budget is now per provider: the first gets a real wait, the ones after it
get their own, and the sum is the ceiling - so a slow provider spends its own
time and never the next one's (parent, 2026-12-06).
"""
from app.core.ai import providers as P
from app.core.ai import router as R


def test_the_first_provider_gets_a_real_wait():
    assert R.PRIMARY_PER_CALL_S >= 10.0
    assert R.OTHER_PER_CALL_S >= 2.0
    assert R.PRIMARY_PER_CALL_S + R.OTHER_PER_CALL_S > R.TOTAL_BUDGET_S


def test_a_second_provider_is_dropped_inside_three_seconds():
    """The live chat waited 17.6s on gemini - two timeouts of 6.1s each - before
    groq, already first in the order, got a turn (parent, 2026-12-06)."""
    assert R.OTHER_PER_CALL_S <= 3.0
    assert R.PRIMARY_PER_CALL_S + 2 * R.OTHER_PER_CALL_S <= 20.0


def test_a_slow_first_provider_does_not_eat_the_seconds_of_the_second(monkeypatch):
    """The timeouts handed to the providers are two separate slices."""
    R.reset_state()
    seen = []

    def fake_client(seconds=None, **k):
        seen.append(seconds)
        return object()

    def fake_chat(provider, *a, **k):
        if provider == "gemini":
            raise P.LLMError("timeout")
        return "the answer"

    monkeypatch.setattr(P, "client_for", fake_client)
    monkeypatch.setattr(P, "chat", fake_chat)
    monkeypatch.setattr(R, "order", lambda keys: ["gemini", "groq"])
    reply, provider = R.answer({"gemini": {"key": "k1"}, "groq": {"key": "k2"}},
                               "sys", [{"role": "user", "content": "hi"}])
    assert reply == "the answer" and provider == "groq"
    assert seen[0] >= R.PRIMARY_PER_CALL_S
    assert seen[1] >= R.OTHER_PER_CALL_S
