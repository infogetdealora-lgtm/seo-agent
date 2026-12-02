"""Neutral chat adapters for OpenAI / Anthropic / Gemini (BYOK, API key only).

chat(provider, api_key, model, system, messages) -> str
messages: [{"role": "user"|"assistant", "content": str}]
Errors map to LLMInvalidKey / LLMBalanceExhausted / LLMRateLimit / LLMError;
provider bodies are never surfaced to users (they can echo key fragments)."""
import httpx

from app.core.ai.llm import LLMError, LLMBalanceExhausted

PROVIDERS = ("openai", "anthropic", "gemini")
DEFAULT_MODELS = {"openai": "gpt-4o-mini", "anthropic": "claude-3-5-haiku-latest",
                  "gemini": "gemini-1.5-flash"}
TIMEOUT = 45.0


class LLMInvalidKey(LLMError):
    pass


class LLMRateLimit(LLMError):
    pass


def _check(r: httpx.Response) -> None:
    if r.status_code < 400:
        return
    body = (r.text or "").lower()
    if r.status_code in (401, 403) or "api key" in body and "invalid" in body:
        raise LLMInvalidKey("invalid key")
    if r.status_code == 402 or "insufficient_quota" in body or "credit balance" in body \
            or "billing" in body or "quota" in body and r.status_code != 429:
        raise LLMBalanceExhausted("balance")
    if r.status_code == 429:
        raise LLMRateLimit("rate limit")
    raise LLMError(f"provider http {r.status_code}")


def chat(provider: str, api_key: str, model: str, system: str,
         messages: list[dict], client: httpx.Client | None = None) -> str:
    if provider not in PROVIDERS:
        raise LLMError("unsupported provider")
    model = model or DEFAULT_MODELS[provider]
    own = client is None
    c = client or httpx.Client(timeout=TIMEOUT)
    try:
        try:
            if provider == "openai":
                r = c.post("https://api.openai.com/v1/chat/completions",
                           headers={"Authorization": f"Bearer {api_key}"},
                           json={"model": model,
                                 "messages": [{"role": "system", "content": system}] + messages})
                _check(r)
                return r.json()["choices"][0]["message"]["content"] or ""
            if provider == "anthropic":
                r = c.post("https://api.anthropic.com/v1/messages",
                           headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                           json={"model": model, "max_tokens": 1024, "system": system,
                                 "messages": messages})
                _check(r)
                return "".join(b.get("text", "") for b in r.json()["content"])
            # gemini: key goes in a header, never in the URL (URLs get logged)
            r = c.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                       headers={"x-goog-api-key": api_key},
                       json={"system_instruction": {"parts": [{"text": system}]},
                             "contents": [{"role": "model" if m["role"] == "assistant" else "user",
                                           "parts": [{"text": m["content"]}]} for m in messages]})
            _check(r)
            return r.json()["candidates"][0]["content"]["parts"][0]["text"]
        except httpx.HTTPError as e:
            raise LLMError("network") from e
        except (KeyError, IndexError, ValueError) as e:
            raise LLMError("bad response") from e
    finally:
        if own:
            c.close()
