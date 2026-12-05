"""Item 77: every stream records why it stopped.

The chat stopped at 130 characters on the live build and nothing recorded
whether the model finished or the provider cut it, so the cause was a guess
(Fathi, 2026-12-05).
"""
import json

import httpx
import pytest

from app.core.ai import providers as P


def _sse(*events) -> str:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"


def _client(body: str):
    def handler(req: httpx.Request):
        return httpx.Response(200, text=body,
                              headers={"content-type": "text/event-stream"})
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("provider,event,expected", [
    ("groq", {"choices": [{"delta": {"content": "a"}, "finish_reason": "stop"}]}, "stop"),
    ("openai", {"choices": [{"delta": {}, "finish_reason": "length"}]}, "length"),
    ("gemini", {"candidates": [{"content": {"parts": [{"text": "a"}]},
                                "finishReason": "MAX_TOKENS"}]}, "MAX_TOKENS"),
    ("anthropic", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}}, "end_turn"),
    ("cohere", {"event_type": "stream-end", "finish_reason": "COMPLETE"}, "COMPLETE"),
])
def test_each_adapter_reports_its_own_finish_reason(provider, event, expected):
    assert P._finish(provider, event) == expected


def test_the_stream_records_model_chars_chunks_and_finish():
    body = _sse({"choices": [{"delta": {"content": "abc"}}]},
                {"choices": [{"delta": {"content": "de"}, "finish_reason": "length"}]})
    P.LAST_TIMING.clear()
    out = P.chat("groq", "sk-test", "llama-x", "sys", [{"role": "user", "content": "hi"}],
                 client=_client(body), max_tokens=900)
    assert out == "abcde"
    assert P.LAST_TIMING["finish_reason"] == "length"
    assert P.LAST_TIMING["chars"] == 5
    assert P.LAST_TIMING["chunks"] == 2
    assert P.LAST_TIMING["model"] == "llama-x"


def test_a_cut_at_the_ceiling_says_so(monkeypatch):
    body = _sse({"choices": [{"delta": {"content": "abc"}}]})
    monkeypatch.setattr(P, "STREAM_CEILING_S", 0.0)
    P.LAST_TIMING.clear()
    P.chat("groq", "sk-test", "m", "sys", [{"role": "user", "content": "hi"}],
           client=_client(body))
    assert P.LAST_TIMING["finish_reason"] == "ceiling"
