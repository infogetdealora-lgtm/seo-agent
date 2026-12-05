"""Streaming answers, and the reply cap that follows the question.

Parent, 2026-12-05: the 8s ceiling is a wait for the first token, an analysis
or a report is never cut short, and a short conversational question keeps the
320-token cap. These tests hold all three: the SSE shapes of every adapter we
ship, the fallback when a provider ignores `stream`, and the cap the router
sends for a report versus a chat question.
"""
import json

import httpx
import pytest

from app.core.ai import providers as P
from app.core.ai import router as R


def _sse(*events) -> str:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"


def _client(body: str, calls: list):
    def handler(req: httpx.Request):
        calls.append(req)
        return httpx.Response(200, text=body,
                              headers={"content-type": "text/event-stream"})
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("provider,body,expected", [
    ("openai", _sse({"choices": [{"delta": {"content": "A"}}],
                     "usage": {"total_tokens": 1}}), "A"),
    ("groq", _sse({"choices": [{"delta": {"content": "G"}}]}), "G"),
    ("anthropic", _sse({"type": "message_start"},
                       {"type": "content_block_delta", "delta": {"text": "B"}},
                       {"type": "message_stop"}), "B"),
    ("gemini", _sse({"candidates": [{"content": {"parts": [{"text": "C"}]}}]}), "C"),
    ("cohere", _sse({"event_type": "text-generation", "text": "D"},
                    {"event_type": "stream-end"}), "D"),
])
def test_each_adapter_reads_its_stream(provider, body, expected):
    calls: list = []
    c = _client(body, calls)
    P.LAST_TIMING.update(first_token_ms=0, total_ms=0, streamed=False)
    out = P.chat(provider, "sk-test", "", "sys",
                 [{"role": "user", "content": "q"}], client=c)
    assert out == expected
    assert P.LAST_TIMING["streamed"] is True
    assert P.LAST_TIMING["first_token_ms"] > 0
    sent = calls[-1]  # gemini lists its models first, then posts
    if provider == "gemini":
        assert "streamGenerateContent" in str(sent.url)
    else:
        assert json.loads(sent.content)["stream"] is True
    # the key never travels in the URL
    assert "sk-test" not in str(sent.url)


def test_gemini_streams_from_the_stream_endpoint():
    calls: list = []
    c = _client(_sse({"candidates": [{"content": {"parts": [{"text": "C"}]}}]}), calls)
    P.chat("gemini", "k", "gemini-flash-latest", "sys",
           [{"role": "user", "content": "q"}], client=c)
    assert ":streamGenerateContent" in str(calls[0].url)
    assert "alt=sse" in str(calls[0].url)


def test_a_provider_that_ignores_stream_still_answers():
    """Some endpoints answer a streaming request with one JSON body; that must
    not become an empty reply."""
    calls: list = []
    body = json.dumps({"choices": [{"message": {"content": "whole"}}]})
    c = _client(body, calls)
    assert P.chat("openai", "k", "", "sys",
                  [{"role": "user", "content": "q"}], client=c) == "whole"


def test_stream_can_be_turned_off():
    calls: list = []
    body = json.dumps({"choices": [{"message": {"content": "plain"}}]})
    c = _client(body, calls)
    assert P.chat("openai", "k", "", "sys",
                  [{"role": "user", "content": "q"}], client=c, stream=False) == "plain"
    assert "stream" not in json.loads(calls[0].content)


def test_cap_travels_to_the_provider():
    calls: list = []
    c = _client(_sse({"choices": [{"delta": {"content": "x"}}]}), calls)
    P.chat("openai", "k", "", "sys", [{"role": "user", "content": "q"}],
           client=c, max_tokens=P.MAX_ANALYSIS_TOKENS)
    assert json.loads(calls[0].content)["max_tokens"] == P.MAX_ANALYSIS_TOKENS
    calls.clear()
    P.chat("openai", "k", "", "sys", [{"role": "user", "content": "q"}], client=c)
    assert json.loads(calls[0].content)["max_tokens"] == P.MAX_ANSWER_TOKENS


def test_wants_detail_reads_the_question():
    assert P.wants_detail("إيه أهم مشكلة عندي؟") is False
    assert P.wants_detail("اعمللي تقرير كامل عن الموقع") is True
    assert P.wants_detail("Give me a one-week plan for my site") is True
    assert P.wants_detail("How do I fix the title?") is False
    assert P.wants_detail("word " * 30) is True
    assert P.wants_detail("") is False


def test_router_sends_the_analysis_cap_for_a_report(monkeypatch):
    seen = {}

    def fake(provider, key, model, system, messages, client=None,
             max_tokens=None, stream=True):
        seen["cap"] = max_tokens
        return "ok"

    monkeypatch.setattr(P, "chat", fake)
    R.reset_state()
    keys = {"cohere": {"key": "k", "model": "command-r7b-12-2024"}}
    R.answer(keys, "sys", [{"role": "user", "content": "اعمللي تقرير كامل"}])
    assert seen["cap"] == P.MAX_ANALYSIS_TOKENS
    R.answer(keys, "sys", [{"role": "user", "content": "إيه أهم مشكلة؟"}])
    assert seen["cap"] == P.MAX_ANSWER_TOKENS


def test_a_streamed_error_body_is_read_before_it_is_described():
    """A provider that answers a streaming request with an error status must
    come back as the mapped provider error, not as an unread-response crash
    (seen live with groq, 2026-12-05)."""
    class _Unread:
        status_code = 400

        def __init__(self):
            self._read = False

        def iter_lines(self):
            return iter([])

        def read(self):
            self._read = True
            return b'{"error": {"message": "model not found"}}'

        @property
        def text(self):
            if not self._read:
                raise httpx.ResponseNotRead()
            return '{"error": {"message": "model not found"}}'

        def json(self):
            return json.loads(self.text)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _Client:
        def stream(self, *a, **k):
            return _Unread()

        def close(self):
            pass

    with pytest.raises(P.LLMError) as e:
        P.chat("groq", "k", "m", "sys", [{"role": "user", "content": "q"}],
               client=_Client())
    assert "400" in str(e.value)


def test_last_model_names_the_provider_that_answered():
    """The admin diagnostic reads LAST_MODEL; it must not keep naming an
    earlier provider's model (live: a groq answer labelled gemini)."""
    calls: list = []
    c = _client(_sse({"choices": [{"delta": {"content": "x"}}]}), calls)
    P.LAST_MODEL["name"] = "gemini-flash-latest"
    P.chat("groq", "k", "", "sys", [{"role": "user", "content": "q"}], client=c)
    assert P.LAST_MODEL["name"] == P.DEFAULT_MODELS["groq"]
