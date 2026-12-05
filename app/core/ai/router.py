"""Which provider answers, in what order, and when to give up.

Ahmed, 2026-12-05: every free key he has should be usable on his account with
automatic switching. So a chat request walks the free-tier order
(gemini → groq → cloudflare → openrouter → cohere → openai → anthropic), skips
a provider that is in cooldown or near its daily allowance, and only falls back
to the crawl answer when every one of them failed.

Three guards:
  * a 429 / 402 / 5xx / timeout moves on to the next provider immediately;
  * three consecutive failures put a provider in a 10-minute cooldown;
  * a provider at 90% of its daily allowance is used only after the others.

The 8s ceiling is the wait for a *first token*, not for the whole answer: a
provider that starts answering inside it is allowed to finish, because an
analysis, a report or a list of steps is never cut to fit the chat's clock
(parent, 2026-12-05). A short question keeps the 320-token cap; a question
that asks for the whole thing gets MAX_ANALYSIS_TOKENS.
"""
import time

from app.core.ai import providers as P
from app.core.ai.llm import LLMError, LLMBalanceExhausted

# provider -> {"fails": int, "until": epoch seconds}
_STATE: dict[str, dict] = {}
# provider -> {"day": "YYYY-MM-DD", "calls": int}
_USAGE: dict[str, dict] = {}

COOLDOWN_S = 600          # 10 minutes after three consecutive failures
FAILS_BEFORE_COOLDOWN = 3
QUOTA_SOFT_RATIO = 0.9    # at 90% of the daily allowance, go to the next one
TOTAL_BUDGET_S = 8.0      # the longest wait for a first token, all providers
PER_CALL_S = 7.0          # a single provider gets most of that wait
# A question that asks for a report, a plan or a list needs a 900-token answer,
# and 8s is not enough for the first token of one: a 206-char question fell
# back to the local answer after 9s (measured on the live build, 2026-12-05).
# The detail path gets its own, longer wait (parent, 2026-12-05).
DETAIL_TOTAL_BUDGET_S = 25.0
DETAIL_PER_CALL_S = 22.0
# Daily allowances for the free tiers; unknown providers are not gated.
DAILY_CAP = {"gemini": 1000, "groq": 1000, "cloudflare": 10000,
             "openrouter": 50, "mistral": 500, "cerebras": 1000,
             "huggingface": 300, "cohere": 100, "openai": 500, "anthropic": 200}

RETRYABLE = ("rate_limit", "balance", "timeout", "network", "provider http 5")


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def reset_state() -> None:
    """Tests (and an admin 'reset' button) start from a clean slate."""
    _STATE.clear()
    _USAGE.clear()


def _calls(provider: str) -> int:
    u = _USAGE.get(provider)
    if not u or u["day"] != _today():
        return 0
    return u["calls"]


def _bump(provider: str) -> None:
    day = _today()
    u = _USAGE.setdefault(provider, {"day": day, "calls": 0})
    if u["day"] != day:
        u["day"], u["calls"] = day, 0
    u["calls"] += 1


def available(provider: str, now: float | None = None) -> bool:
    """Not cooling down, and not past 90% of its daily allowance."""
    now = time.time() if now is None else now
    st = _STATE.get(provider)
    if st and st.get("until", 0) > now:
        return False
    cap = DAILY_CAP.get(provider)
    if cap and _calls(provider) >= cap * QUOTA_SOFT_RATIO:
        return False
    return True


# A 401/402/403 or a bad model name does not get better by trying again in the
# same conversation: that provider is out for the session from its first
# failure. Nadir measured ~2.5s lost per dead provider before the next one was
# tried (2026-12-05).
HARD_FAIL = ("401", "402", "403", "invalid", "bad_model", "unsupported")


def note_hard_failure(provider: str) -> None:
    st = _STATE.setdefault(provider, {"fails": 0, "until": 0})
    st["until"] = time.time() + COOLDOWN_S
    st["fails"] = 0


def note_failure(provider: str) -> None:
    st = _STATE.setdefault(provider, {"fails": 0, "until": 0})
    st["fails"] = st.get("fails", 0) + 1
    if st["fails"] >= FAILS_BEFORE_COOLDOWN:
        st["until"] = time.time() + COOLDOWN_S
        st["fails"] = 0


def note_success(provider: str) -> None:
    _STATE[provider] = {"fails": 0, "until": 0}
    _bump(provider)


def order(keys: dict[str, object]) -> list[str]:
    """The providers this account can use, in the order to try them."""
    out = [p for p in P.FALLBACK_ORDER if p in keys]
    # a provider the person saved that is not in the standard order still runs
    out += [p for p in keys if p not in out]
    return out


def _last_question(messages: list[dict]) -> str:
    """The person's own words: they decide the reply cap."""
    for m in reversed(messages or []):
        if (m or {}).get("role") == "user":
            return str(m.get("content") or "")
    return ""


def answer(keys: dict, system: str, messages: list[dict], lang: str = "ar",
           budget_s: float | None = None, emit=None) -> tuple[str, str]:
    """(reply, provider). Raises LLMError("all_providers_failed") when every
    provider is unavailable or failed — the caller then answers from the crawl.

    keys: {provider: {"key": str, "model": str}} for this account only.
    """
    if not keys:
        raise LLMError("no_key")
    detail = P.wants_detail(_last_question(messages))
    cap = P.MAX_ANALYSIS_TOKENS if detail else P.MAX_ANSWER_TOKENS
    per_call = DETAIL_PER_CALL_S if detail else PER_CALL_S
    if budget_s is None:
        budget_s = DETAIL_TOTAL_BUDGET_S if detail else TOTAL_BUDGET_S
    deadline = time.monotonic() + budget_s
    last = None
    tried = 0
    for name in order(keys):
        if not available(name):
            continue
        left = deadline - time.monotonic()
        if left <= 0.5:
            break
        row = keys[name] or {}
        key = row.get("key") if isinstance(row, dict) else row
        model = (row.get("model") if isinstance(row, dict) else "") or P.DEFAULT_MODELS.get(name, "")
        if not key:
            continue
        tried += 1
        try:
            _kw = {"client": P.client_for(min(left, per_call)), "max_tokens": cap}
            if emit is not None:
                _kw["emit"] = emit
            reply = P.chat(name, key, model, system, messages, **_kw)
            if reply:
                note_success(name)
                return reply, name
            raise LLMError("empty_reply")
        except Exception as e:  # noqa: BLE001 - any failure moves to the next
            last = e
            msg = str(e)
            low = msg.lower()
            if (isinstance(e, (LLMBalanceExhausted, P.LLMInvalidKey))
                    or any(t in low for t in HARD_FAIL)):
                # out for the session, not for three strikes
                note_hard_failure(name)
                continue
            if isinstance(e, LLMBalanceExhausted):
                msg = "balance"
            if any(t in msg for t in RETRYABLE) or isinstance(e, (LLMBalanceExhausted,)):
                note_failure(name)
                continue
            # an invalid key or a bad model name is this provider's problem,
            # not the account's: skip it and keep the others working
            note_failure(name)
            continue
    if not tried and keys:
        # Everything on this account is cooling down. One key and no other
        # option must not mean ten minutes of dead chat, so the best one gets
        # one attempt anyway and its real error is what the person sees.
        for name in order(keys):
            row = keys[name] or {}
            key = row.get("key") if isinstance(row, dict) else row
            if not key:
                continue
            model = (row.get("model") if isinstance(row, dict) else "") or P.DEFAULT_MODELS.get(name, "")
            tried += 1
            try:
                _kw = {"client": P.client_for(per_call), "max_tokens": cap}
                if emit is not None:
                    _kw["emit"] = emit
                reply = P.chat(name, key, model, system, messages, **_kw)
                if reply:
                    note_success(name)
                    return reply, name
                raise LLMError("empty_reply")
            except Exception as e:  # noqa: BLE001
                last = e
                note_failure(name)
            break
    if tried:
        err = LLMError("all_providers_failed")
        err.last = last          # the last real failure, for a precise message
        err.tried = tried
        raise err
    if last is not None:
        raise last
    raise LLMError("no_provider_available")
