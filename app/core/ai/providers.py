"""Neutral chat adapters for OpenAI / Anthropic / Gemini (BYOK, API key only).

chat(provider, api_key, model, system, messages) -> str
messages: [{"role": "user"|"assistant", "content": str}]
Errors map to LLMInvalidKey / LLMBalanceExhausted / LLMRateLimit / LLMError;
provider bodies are never surfaced to users (they can echo key fragments)."""
import logging
import time

import httpx

from app.core.ai.llm import LLMError, LLMBalanceExhausted

log = logging.getLogger("zuhoor.ai")

# One definition per provider: the settings dropdown, the fallback chain and
# the adapters all read this, so a provider can never exist in the code and be
# missing from the UI (Ahmed, 2026-12-05).
PROVIDERS = ("gemini", "groq", "cloudflare", "openrouter", "mistral",
             "together", "cerebras", "huggingface", "cohere", "openai",
             "anthropic", "deepseek", "xai")
# name -> everything the UI and the adapters need. "base" means an
# OpenAI-compatible endpoint; "free" says whether there is a usable free plan,
# so the person knows which ones need a card before he goes looking.
PROVIDER_INFO = {
    "gemini": {"label": "Google Gemini", "kind": "gemini",
               "default_model": "gemini-flash-latest", "free": True},
    "groq": {"label": "Groq", "kind": "openai", "free": True,
             "default_model": "llama-3.3-70b-versatile",
             "base": "https://api.groq.com/openai/v1"},
    "cloudflare": {"label": "Cloudflare Workers AI", "kind": "cloudflare",
                   "default_model": "@cf/meta/llama-3.1-8b-instruct", "free": True},
    "openrouter": {"label": "OpenRouter", "kind": "openai", "free": True,
                   "default_model": "google/gemini-2.0-flash-001",
                   "base": "https://openrouter.ai/api/v1",
                   "extra_headers": {"HTTP-Referer": "https://seo-agent-yq46.onrender.com",
                                     "X-Title": "Zuhoor"}},
    "mistral": {"label": "Mistral", "kind": "openai", "free": True,
                "default_model": "mistral-small-latest",
                "base": "https://api.mistral.ai/v1"},
    "together": {"label": "Together AI", "kind": "openai", "free": False,
                 "default_model": "meta-llama/Llama-3.3-70B-Instruct-Turbo",
                 "base": "https://api.together.xyz/v1"},
    "cerebras": {"label": "Cerebras", "kind": "openai", "free": True,
                 "default_model": "llama-3.3-70b",
                 "base": "https://api.cerebras.ai/v1"},
    "huggingface": {"label": "Hugging Face", "kind": "openai", "free": True,
                    "default_model": "meta-llama/Llama-3.1-8B-Instruct",
                    "base": "https://router.huggingface.co/v1"},
    "cohere": {"label": "Cohere", "kind": "cohere", "free": True,
               "default_model": "command-r7b-12-2024"},
    "openai": {"label": "OpenAI", "kind": "openai", "free": False,
               "default_model": "gpt-4o-mini"},
    "anthropic": {"label": "Anthropic (Claude)", "kind": "anthropic",
                  "free": False, "default_model": "claude-3-5-haiku-latest"},
    "deepseek": {"label": "DeepSeek", "kind": "openai", "free": False,
                 "default_model": "deepseek-chat",
                 "base": "https://api.deepseek.com/v1"},
    "xai": {"label": "xAI (Grok)", "kind": "openai", "free": False,
            "default_model": "grok-3-mini", "base": "https://api.x.ai/v1"},
}
# The switching order Ahmed asked for: free tiers first, the paid-shaped ones
# last. A 429/402/5xx/timeout moves to the next one immediately.
FALLBACK_ORDER = PROVIDERS
# Gemini ships model names that get retired (1.5 was shut down), so no default
# is hardcoded: an empty model means "ask the API which models this key can
# use" (parent, 2026-12-05 — a retired name answered every chat with 404).
DEFAULT_MODELS = {k: v["default_model"] for k, v in PROVIDER_INFO.items()}
# A provider that hangs must not hold the request for 45s: Fathi measured 48s
# between send and error on the live build (2026-12-05). 20s total ceiling:
# 5s to connect, 15s to read the answer.
TIMEOUT = httpx.Timeout(20.0, connect=5.0, read=15.0, write=10.0, pool=5.0)
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
_gemini_cache = {"at": 0.0, "ids": []}
# The model a call actually used (a discovered or retried name differs from the
# stored one); read by the admin diagnostic.
LAST_MODEL = {"name": ""}
# A chat answer is a few sentences, not an essay: output tokens are what the
# 8s chat ceiling is actually spent on (a long Arabic answer pushed the live
# chat past it and the person got the crawl fallback instead of the model).
MAX_ANSWER_TOKENS = 320



def client_for(seconds: float) -> httpx.Client:
    """A client whose every phase is capped at `seconds`, so the router can cut
    a slow provider off instead of waiting out the full ceiling."""
    t = max(1.0, float(seconds))
    return httpx.Client(timeout=httpx.Timeout(t, connect=min(3.0, t),
                                              read=t, write=min(t, 5.0),
                                              pool=min(2.0, t)))


class LLMInvalidKey(LLMError):
    pass


class LLMRateLimit(LLMError):
    pass


def _provider_detail(r: httpx.Response, api_key: str = "") -> str:
    """The provider's own error text for the server log only — never for a
    user (bodies can echo key fragments), and the key is scrubbed."""
    try:
        err = (r.json() or {}).get("error") or {}
        msg = f"{err.get('status', '')} {err.get('message', '')}".strip()
    except Exception:
        msg = (r.text or "")[:200]
    if api_key:
        msg = msg.replace(api_key, "***")
    return msg[:300]


def _check(r: httpx.Response, api_key: str = "", provider: str = "") -> None:
    if r.status_code < 400:
        return
    log.warning("ai provider %s http %s: %s", provider, r.status_code,
                _provider_detail(r, api_key))
    body = (r.text or "").lower()
    if r.status_code in (401, 403) or "api key" in body and "invalid" in body:
        raise LLMInvalidKey("invalid key")
    if r.status_code == 402 or "insufficient_quota" in body or "credit balance" in body \
            or "billing" in body or "quota" in body and r.status_code != 429:
        raise LLMBalanceExhausted("balance")
    if r.status_code == 429:
        raise LLMRateLimit("rate limit")
    if r.status_code == 404:
        raise LLMError("bad_model")
    raise LLMError(f"provider http {r.status_code}")


def gemini_models(api_key: str, client: httpx.Client) -> list[str]:
    """Model ids this key can actually call (cached for an hour)."""
    now = time.time()
    if _gemini_cache["ids"] and now - _gemini_cache["at"] < 3600:
        return _gemini_cache["ids"]
    try:
        r = client.get(f"{GEMINI_BASE}/models",
                       headers={"x-goog-api-key": api_key},
                       params={"pageSize": 200})
        if r.status_code >= 400:
            log.warning("gemini model list http %s: %s", r.status_code,
                        _provider_detail(r, api_key))
            return []
        ids = [str(m.get("name", "")).split("/")[-1]
               for m in (r.json().get("models") or [])
               if "generateContent" in (m.get("supportedGenerationMethods") or [])]
    except Exception as e:  # noqa: BLE001 - discovery must never break a chat
        log.warning("gemini model list failed: %s: %s", type(e).__name__, e)
        return []
    _gemini_cache.update(at=now, ids=ids)
    log.info("gemini models for this key: %s", ", ".join(ids[:8]))
    return ids


def pick_gemini_model(ids: list[str]) -> str:
    """A general text model: flash first, never an image/tts/embedding one."""
    skip = ("embedding", "aqa", "image", "tts", "veo", "imagen", "learnlm")
    usable = [i for i in ids if i.startswith("gemini") and not any(s in i for s in skip)]
    flash = [i for i in usable if "flash" in i and "lite" not in i and "thinking" not in i]
    for group in (flash, usable):
        if group:
            return sorted(group, key=lambda s: (len(s), s))[0]
    return ""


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
                           json={"model": model, "max_tokens": MAX_ANSWER_TOKENS,
                                 "messages": [{"role": "system", "content": system}] + messages})
                _check(r, api_key, "openai")
                return r.json()["choices"][0]["message"]["content"] or ""
            if provider == "anthropic":
                r = c.post("https://api.anthropic.com/v1/messages",
                           headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                           json={"model": model, "max_tokens": MAX_ANSWER_TOKENS, "system": system,
                                 "messages": messages})
                _check(r, api_key, "anthropic")
                return "".join(b.get("text", "") for b in r.json()["content"])
            if PROVIDER_INFO[provider].get("base"):
                # OpenAI-compatible endpoints (Groq, OpenRouter, Mistral,
                # Together, Cerebras, Hugging Face, DeepSeek, xAI); only the
                # base URL and the attribution headers differ.
                info = PROVIDER_INFO[provider]
                r = c.post(f"{info['base']}/chat/completions",
                           headers={"Authorization": f"Bearer {api_key}",
                                    **info.get("extra_headers", {})},
                           json={"model": model, "max_tokens": MAX_ANSWER_TOKENS,
                                 "messages": [{"role": "system", "content": system}] + messages})
                _check(r, api_key, provider)
                return r.json()["choices"][0]["message"]["content"] or ""
            if provider == "cloudflare":
                # Workers AI wants the account id in the path: the saved key is
                # "<account_id>:<token>" (documented in the settings hint).
                acct, _, token = api_key.partition(":")
                if not token:  # token only: nothing we can do without the account
                    raise LLMInvalidKey("cloudflare needs account_id:token")
                r = c.post(f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/run/{model}",
                           headers={"Authorization": f"Bearer {token}"},
                           json={"messages": [{"role": "system", "content": system}] + messages})
                _check(r, token, "cloudflare")
                data = r.json()
                res = (data.get("result") or {})
                text = res.get("response") if isinstance(res, dict) else res
                if not text:
                    raise LLMError("empty_reply")
                return text if isinstance(text, str) else str(text)
            if provider == "cohere":
                r = c.post("https://api.cohere.com/v1/chat",
                           headers={"Authorization": f"Bearer {api_key}"},
                           json={"model": model, "max_tokens": MAX_ANSWER_TOKENS,
                                 "preamble": system, "message":
                                 (messages[-1]["content"] if messages else ""),
                                 "chat_history": [
                                     {"role": "USER" if m["role"] == "user" else "CHATBOT",
                                      "message": m["content"]} for m in messages[:-1]]})
                _check(r, api_key, "cohere")
                return (r.json().get("text") or "")
            # gemini: key goes in a header, never in the URL (URLs get logged)
            def _gen(name: str):
                return c.post(f"{GEMINI_BASE}/models/{name}:generateContent",
                              headers={"x-goog-api-key": api_key},
                              json={"system_instruction": {"parts": [{"text": system}]},
                                    "generationConfig": {"maxOutputTokens": MAX_ANSWER_TOKENS},
                                    "contents": [{"role": "model" if m["role"] == "assistant" else "user",
                                                  "parts": [{"text": m["content"]}]} for m in messages]})
            if not model:  # discover instead of trusting a name that may be retired
                model = pick_gemini_model(gemini_models(api_key, c))
                if not model:
                    raise LLMError("bad_model")
            r = _gen(model)
            if r.status_code == 404:
                # a saved model name went stale: ask the API and retry once
                fresh = pick_gemini_model(gemini_models(api_key, c))
                if fresh and fresh != model:
                    log.warning("gemini model %s is gone, retrying with %s", model, fresh)
                    model = fresh
                    r = _gen(model)
            _check(r, api_key, "gemini")
            LAST_MODEL["name"] = model
            data = r.json()
            try:
                text = data["candidates"][0]["content"]["parts"][0]["text"]
            except (KeyError, IndexError, TypeError):
                # A blocked or empty candidate is not a crash: log exactly why
                # (finishReason / blockReason) and answer with a real code.
                cand = (data.get("candidates") or [{}])[0]
                log.warning("gemini empty candidate: finish=%s block=%s",
                            cand.get("finishReason"),
                            (data.get("promptFeedback") or {}).get("blockReason"))
                raise LLMError("empty_reply")
            log.info("ai chat answered by gemini/%s", model)
            return text
        except httpx.TimeoutException as e:
            # its own code: the route answers with a fast local summary instead
            # of the generic «حصلت مشكلة»
            raise LLMError("timeout") from e
        except httpx.HTTPError as e:
            raise LLMError("network") from e
        except (KeyError, IndexError, ValueError) as e:
            raise LLMError("bad response") from e
    finally:
        if own:
            c.close()
