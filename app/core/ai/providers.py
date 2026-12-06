"""Neutral chat adapters for OpenAI / Anthropic / Gemini (BYOK, API key only).

chat(provider, api_key, model, system, messages) -> str
messages: [{"role": "user"|"assistant", "content": str}]
Errors map to LLMInvalidKey / LLMBalanceExhausted / LLMRateLimit / LLMError;
provider bodies are never surfaced to users (they can echo key fragments)."""
import json
import logging
import threading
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
    # llama-3.3-70b-versatile and llama-3.1-8b-instant were shut down on
    # 2026-08-16; Groq's own deprecation table names openai/gpt-oss-120b as the
    # replacement (Groq docs, checked 2026-12-05).
    "groq": {"label": "Groq", "kind": "openai", "free": True,
             "default_model": "openai/gpt-oss-120b",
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
#
# groq leads (Ahmed, 2026-12-05): on the same 129-character question gemini
# returned nothing for 15s and then timed out, while groq had its first token
# in 0.54s and the whole answer in 2.1s. A slow first provider must not be
# what a normal account meets; the measured-latency reorder still refines the
# rest per account.
FALLBACK_ORDER = ["groq"] + [p for p in PROVIDERS if p != "groq"]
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
# A conversational reply is a few sentences, not an essay: output tokens are
# what the 8s chat ceiling is spent on. A report, a plan or a list of steps is
# a different request and is never cut to fit that ceiling (parent,
# 2026-12-05: «التحليل/التقرير من غير سقف قصير»). 1024, not 320: groq spent the
# 320 on its own reasoning and returned empty_reply(1534ms) with
# finish_reason=length on the live chat - an answer that never got written
# (parent, 2026-12-06).
MAX_ANSWER_TOKENS = 1024
MAX_ANALYSIS_TOKENS = 900
# After the first token there is no deadline for the answer itself, only a
# runaway guard set far above any real reply.
STREAM_CEILING_S = 45.0
# Words that ask for the whole thing, Arabic and English: they switch the cap.
DETAIL_HINTS = (
    "تقرير", "قائمة", "قايمة", "خطة", "خطه", "خطوات", "حلل", "تحليل", "اشرح",
    "فسّر", "فسر", "قارن", "تفاصيل", "بالتفصيل", "كامل", "كاملة", "جدول",
    "أمثلة", "امثلة", "اقترح",
    "report", "list", "plan", "steps", "analy", "explain", "compare",
    "detail", "full", "breakdown", "checklist", "table", "examples", "suggest",
)


def wants_detail(question: str) -> bool:
    """Whether the person asked for something longer than a chat reply.

    Two deterministic signals: an explicit ask for a report, a plan, a list or
    an analysis, or a question long enough that three sentences cannot be the
    answer. Everything else keeps the conversational cap.
    """
    q = (question or "").strip().lower()
    if not q:
        return False
    if any(h in q for h in DETAIL_HINTS):
        return True
    return len(q.split()) >= 25


# Timing of the last provider call, read by /admin/ai/diagnose so the
# first-token wait is measured on the live build instead of guessed.
LAST_TIMING = {"provider": "", "first_token_ms": 0, "total_ms": 0,
               "streamed": False, "cap": 0}

# Token sink for the streaming chat (SSE): the route sets this on the worker
# thread that runs the provider call, _stream hands it every delta, and the
# browser paints the answer as it is written instead of waiting for the whole
# reply (Fathi, 2026-12-05: a 206-char question fell back after 9s with nothing
# on screen).
_emit_local = threading.local()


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


def _iter_sse(r):
    """One decoded JSON per server-sent event. A provider that ignores
    `stream: true` sends a plain body instead; the caller falls back to it."""
    for line in r.iter_lines():
        if not line:
            continue
        line = line.strip()
        if line.startswith("data:"):
            line = line[5:].strip()
        if not line or line == "[DONE]":
            continue
        try:
            yield json.loads(line)
        except ValueError:
            continue


def _delta(provider: str, obj) -> str:
    """The text one stream event carries, whatever shape the provider uses."""
    if not isinstance(obj, dict):
        return ""
    try:
        if provider == "anthropic":
            if obj.get("type") == "content_block_delta":
                return (obj.get("delta") or {}).get("text") or ""
            return ""
        if provider == "cohere":
            if obj.get("event_type") == "text-generation":
                return obj.get("text") or ""
            return ""
        if provider == "gemini":
            cands = obj.get("candidates") or []
            if not cands:
                return ""
            parts = ((cands[0] or {}).get("content") or {}).get("parts") or []
            return "".join((p or {}).get("text") or "" for p in parts)
        choices = obj.get("choices") or []
        if not choices:
            return ""
        return ((choices[0] or {}).get("delta") or {}).get("content") or ""
    except (AttributeError, IndexError, TypeError):
        return ""


def _finish(provider: str, obj) -> str:
    """Why the provider stopped, in its own words, whatever shape it uses.

    Without it a reply that ends mid-sentence looks the same as one the model
    chose to finish: the chat stopped at 130 characters on the live build and
    nothing recorded whether that was 'stop' or 'length' (Fathi, item 77,
    2026-12-05)."""
    if not isinstance(obj, dict):
        return ""
    try:
        if provider == "anthropic":
            if obj.get("type") == "message_delta":
                return str((obj.get("delta") or {}).get("stop_reason") or "")
            return ""
        if provider == "cohere":
            if obj.get("event_type") == "stream-end":
                return str(obj.get("finish_reason") or "")
            return ""
        if provider == "gemini":
            cands = obj.get("candidates") or []
            return str((cands[0] or {}).get("finishReason") or "") if cands else ""
        choices = obj.get("choices") or []
        if not choices:
            return ""
        return str((choices[0] or {}).get("finish_reason") or "")
    except (AttributeError, IndexError, TypeError):
        return ""


def _plain_text(provider: str, body: str) -> str:
    """The answer out of a whole-body response: a plain call, or a provider
    that answered a streaming request with one JSON object."""
    try:
        data = json.loads(body or "")
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    if provider == "anthropic":
        return "".join(b.get("text", "") for b in (data.get("content") or [])
                       if isinstance(b, dict))
    if provider == "cohere":
        return data.get("text") or ""
    if provider == "gemini":
        try:
            return data["candidates"][0]["content"]["parts"][0]["text"] or ""
        except (KeyError, IndexError, TypeError):
            return ""
    try:
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        return ""


def _stream(provider: str, url: str, headers: dict, payload: dict,
            c: httpx.Client, api_key: str, t0: float,
            params: dict | None = None) -> str:
    """Read the answer as it arrives.

    The per-call timeout guards time-to-first-token, not the whole reply: a
    provider that starts talking quickly is allowed to finish (parent,
    2026-12-05). The first-token wait and the total are recorded in
    LAST_TIMING so the live build can be measured instead of guessed.
    """
    parts: list[str] = []
    body = ""
    chunks = 0
    finish = ""
    cut = False
    with c.stream("POST", url, headers=headers, params=params, json=payload) as r:
        if r.status_code >= 400:
            # The error body is not readable until it is read: an unread
            # streaming response raises instead of returning text, which hid
            # the provider's real status behind a crash (live 2026-12-05).
            try:
                r.read()
            except Exception:  # noqa: BLE001 - the status code alone is enough
                pass
        _check(r, api_key, provider)
        for obj in _iter_sse(r):
            fr = _finish(provider, obj)
            if fr:
                finish = fr
            chunk = _delta(provider, obj)
            if not chunk:
                continue
            chunks += 1
            if not parts:
                LAST_TIMING["first_token_ms"] = max(1, int((time.monotonic() - t0) * 1000))
                LAST_TIMING["streamed"] = True
            parts.append(chunk)
            _emit = getattr(_emit_local, "fn", None)
            if _emit is not None:
                try:
                    _emit(chunk)
                except Exception:  # noqa: BLE001 - a dead pipe must not kill the call
                    pass
            if time.monotonic() - t0 > STREAM_CEILING_S:
                cut = True
                log.warning("ai stream %s stopped at the %.0fs ceiling",
                            provider, STREAM_CEILING_S)
                break
        if not parts:
            try:
                body = r.read().decode("utf-8", "replace")
            except Exception:  # noqa: BLE001 - already read, or empty
                body = ""
    if not parts and body:
        parts = [_plain_text(provider, body)]
    text = "".join(p for p in parts if p)
    # One line per stream, measured (item 77): the model, how long the first
    # token took, how much text arrived, in how many deltas, and why it ended.
    LAST_TIMING["finish_reason"] = finish or ("ceiling" if cut else "")
    LAST_TIMING["chars"] = len(text)
    LAST_TIMING["chunks"] = chunks
    LAST_TIMING["model"] = str(payload.get("model") or "")
    log.info("ai stream %s model=%s first=%sms chars=%s chunks=%s finish=%s",
             provider, payload.get("model"), LAST_TIMING.get("first_token_ms"),
             len(text), chunks, LAST_TIMING["finish_reason"] or "-")
    return text


def _plain(provider: str, url: str, headers: dict, payload: dict,
           c: httpx.Client, api_key: str) -> str:
    r = c.post(url, headers=headers, json=payload)
    _check(r, api_key, provider)
    return _plain_text(provider, r.text)


def _call(provider: str, api_key: str, model: str, system: str,
          messages: list[dict], c: httpx.Client, cap: int, t0: float,
          stream: bool) -> str:
    info = PROVIDER_INFO[provider]
    caps = {"max_tokens": cap} if cap else {}
    if provider == "openai":
        url = "https://api.openai.com/v1/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}"}
        payload = {"model": model, **caps,
                   "messages": [{"role": "system", "content": system}] + messages}
        return (_stream(provider, url, headers, {**payload, "stream": True},
                        c, api_key, t0)
                if stream else _plain(provider, url, headers, payload, c, api_key))
    if provider == "anthropic":
        url = "https://api.anthropic.com/v1/messages"
        headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
        payload = {"model": model, "max_tokens": cap or MAX_ANSWER_TOKENS,
                   "system": system, "messages": messages}
        return (_stream(provider, url, headers, {**payload, "stream": True},
                        c, api_key, t0)
                if stream else _plain(provider, url, headers, payload, c, api_key))
    if info.get("base"):
        # OpenAI-compatible endpoints (Groq, OpenRouter, Mistral, Together,
        # Cerebras, Hugging Face, DeepSeek, xAI); only the base URL and the
        # attribution headers differ.
        url = f"{info['base']}/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}", **info.get("extra_headers", {})}
        payload = {"model": model, **caps,
                   "messages": [{"role": "system", "content": system}] + messages}
        return (_stream(provider, url, headers, {**payload, "stream": True},
                        c, api_key, t0)
                if stream else _plain(provider, url, headers, payload, c, api_key))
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
        url = "https://api.cohere.com/v1/chat"
        headers = {"Authorization": f"Bearer {api_key}"}
        payload = {"model": model, **caps, "preamble": system,
                   "message": (messages[-1]["content"] if messages else ""),
                   "chat_history": [
                       {"role": "USER" if m["role"] == "user" else "CHATBOT",
                        "message": m["content"]} for m in messages[:-1]]}
        return (_stream(provider, url, headers, {**payload, "stream": True},
                        c, api_key, t0)
                if stream else _plain(provider, url, headers, payload, c, api_key))

    # gemini: the key goes in a header, never in the URL (URLs get logged)
    def payload_for(with_cap: int) -> dict:
        p = {"system_instruction": {"parts": [{"text": system}]},
             "contents": [{"role": "model" if m["role"] == "assistant" else "user",
                           "parts": [{"text": m["content"]}]} for m in messages]}
        if with_cap:
            p["generationConfig"] = {"maxOutputTokens": with_cap}
        return p

    def run(name: str) -> str:
        headers = {"x-goog-api-key": api_key}
        if stream:
            return _stream("gemini", f"{GEMINI_BASE}/models/{name}:streamGenerateContent",
                           headers, payload_for(cap), c, api_key, t0,
                           params={"alt": "sse"})
        return _plain("gemini", f"{GEMINI_BASE}/models/{name}:generateContent",
                      headers, payload_for(cap), c, api_key)

    if not model:  # discover instead of trusting a name that may be retired
        model = pick_gemini_model(gemini_models(api_key, c))
        if not model:
            raise LLMError("bad_model")
    try:
        text = run(model)
    except LLMError as e:
        if str(e) != "bad_model":
            raise
        # a saved model name went stale: ask the API and retry once
        fresh = pick_gemini_model(gemini_models(api_key, c))
        if not fresh or fresh == model:
            raise
        log.warning("gemini model %s is gone, retrying with %s", model, fresh)
        model = fresh
        text = run(model)
    LAST_MODEL["name"] = model
    if not text:
        log.warning("gemini empty candidate for %s", model)
        raise LLMError("empty_reply")
    log.info("ai chat answered by gemini/%s", model)
    return text


def chat(provider: str, api_key: str, model: str, system: str,
         messages: list[dict], client: httpx.Client | None = None,
         max_tokens: int | None = None, stream: bool = True,
         emit=None) -> str:
    """The provider's answer as one string.

    max_tokens: the reply cap. Omitted means the conversational cap; a report,
    a plan or a list of steps passes MAX_ANALYSIS_TOKENS, and 0 means the
    model's own ceiling.
    stream: read token by token, so the per-call timeout measures the wait for
    the first token instead of the length of the whole answer.
    """
    if provider not in PROVIDERS:
        raise LLMError("unsupported provider")
    model = model or DEFAULT_MODELS[provider]
    # The model this call actually uses: /admin/ai/diagnose reports it, and it
    # stayed on the last Gemini name for every other provider, so a Groq answer
    # was labelled gemini-flash-latest (live 2026-12-05). Gemini still
    # overwrites this when it rediscovers a name.
    LAST_MODEL["name"] = model
    cap = MAX_ANSWER_TOKENS if max_tokens is None else int(max_tokens)
    _emit_local.fn = emit
    own = client is None
    c = client or httpx.Client(timeout=TIMEOUT)
    t0 = time.monotonic()
    LAST_TIMING.update(provider=provider, first_token_ms=0, total_ms=0,
                       streamed=False, cap=cap)
    try:
        try:
            return _call(provider, api_key, model, system, messages, c, cap, t0, stream)
        except httpx.TimeoutException as e:
            # its own code: the route answers with a fast local summary instead
            # of the generic «حصلت مشكلة»
            raise LLMError("timeout") from e
        except httpx.HTTPError as e:
            raise LLMError("network") from e
        except (KeyError, IndexError, ValueError) as e:
            raise LLMError("bad response") from e
    finally:
        LAST_TIMING["total_ms"] = max(1, int((time.monotonic() - t0) * 1000))
        if not LAST_TIMING["first_token_ms"]:
            LAST_TIMING["first_token_ms"] = LAST_TIMING["total_ms"]
        if own:
            c.close()
