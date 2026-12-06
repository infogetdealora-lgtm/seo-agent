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
(parent, 2026-12-05). A short question keeps the 1024-token cap; a question
that asks for the whole thing gets MAX_ANALYSIS_TOKENS.
"""
import re
import time

from app.core.ai import providers as P
from app.core.ai.llm import LLMError, LLMBalanceExhausted

# provider -> {"fails": int, "until": epoch seconds}
_STATE: dict[str, dict] = {}
# provider -> {"day": "YYYY-MM-DD", "calls": int}
_USAGE: dict[str, dict] = {}
# provider -> EWMA of the wait for its first token, in ms. Free tiers queue
# differently from minute to minute: gemini took 10.3s to its first token on
# the live build while groq answered in 0.9s. The order follows what this
# account actually measured, so the fast one answers first (Fathi, item 78,
# 2026-12-05).
_LATENCY: dict[str, float] = {}
LATENCY_ALPHA = 0.4

COOLDOWN_S = 600          # 10 minutes after three consecutive failures
FAILS_BEFORE_COOLDOWN = 3
QUOTA_SOFT_RATIO = 0.9    # at 90% of the daily allowance, go to the next one
TOTAL_BUDGET_S = 8.0      # the longest wait for a first token, all providers
# A single provider gets less than a third of that wait. 7 of the 8 seconds
# meant one hung provider consumed the whole budget and no other was ever
# tried: the live chat answered from the crawl after 6.5s with a single
# attempt (Fathi, item 78, 2026-12-05). 2.5s, not 3.5s: the live rows read
# `tried=1 gemini: timeout(3612ms)` and `(3697ms)` — gemini sat right on the
# old 3.5s line, so the answer fell back after 6.7s with nothing else tried,
# while groq answered the same account in 347-2103ms. Three providers now fit
# inside the 8s budget, and a provider that stalls is dropped while the person
# is still waiting, not after the clock is gone (Fathi, item 78, 2026-12-06).
PER_CALL_S = 2.5
# A budget per provider, not one shared pot: 8s split three ways gave gemini
# 2.8s, it timed out at 3.6-3.7s, and the person got the fallback after 6.6s
# without another provider ever being tried. The first provider now gets a real
# 10s, the ones after it 6s each, and the whole wait is their sum - so a slow
# provider spends its own time, not the next one's (parent, 2026-12-06).
PRIMARY_PER_CALL_S = 10.0
# 2.5s, not 6s: on the live chat gemini timed out twice at 6.1s each and the
# person waited 17.6s before groq - already first in the order - ever got a
# turn (parent, 2026-12-06). A second provider that is not answering inside
# 2.5s is not going to answer.
OTHER_PER_CALL_S = 2.5
# One more attempt on the same provider before moving on: a timeout is often a
# cold connection, and one retry is cheaper than a worse answer.
RETRY_ONCE = ("timeout", "network")
# A timeout is retried on the same provider only when no other key is waiting:
# a stalled provider is slow, not cold, and the next key's seconds are worth
# more than a second chance for it. A dropped connection still retries, because
# the same provider usually answers once the connection is back (parent,
# 2026-12-06).
# A question that asks for a report, a plan or a list needs a 900-token answer,
# and 8s is not enough for the first token of one: a 206-char question fell
# back to the local answer after 9s (measured on the live build, 2026-12-05).
# The detail path gets its own, longer wait (parent, 2026-12-05).
DETAIL_TOTAL_BUDGET_S = 25.0
# Same split for the long answer: the ceiling is per read, so a provider that
# keeps streaming is never cut, and a stalled one still leaves time to switch.
DETAIL_PER_CALL_S = 8.0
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
    _LATENCY.clear()


def note_latency(provider: str, first_token_ms) -> None:
    """Remember how long this provider took to start talking."""
    try:
        ms = float(first_token_ms or 0)
    except (TypeError, ValueError):
        return
    if ms <= 0:
        return
    prev = _LATENCY.get(provider)
    _LATENCY[provider] = ms if prev is None else prev + LATENCY_ALPHA * (ms - prev)


def latency(provider: str):
    return _LATENCY.get(provider)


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
    """The providers this account can use, in the order to try them.

    The standard order is the default. Once two or more providers have a
    measured first-token time on this account, the fast ones go first: a
    question the person is watching must not wait ten seconds behind a model
    that is queueing when another key answers in one (Fathi, item 78)."""
    out = [p for p in P.FALLBACK_ORDER if p in keys]
    # a provider the person saved that is not in the standard order still runs
    out += [p for p in keys if p not in out]
    measured = [p for p in out if p in _LATENCY]
    if len(measured) >= 2:
        out = sorted(measured, key=lambda p: _LATENCY[p]) + \
            [p for p in out if p not in _LATENCY]
    return out


def _short(exc: BaseException, n: int = 90) -> str:
    """A provider's failure in a few words, with any credential removed.

    An exception's text can carry the URL it failed on, and some providers put
    the key in that URL's query string: nothing that looks like a key may reach
    the debug table (parent, 2026-12-05).
    """
    s = f"{type(exc).__name__}: {exc}"
    s = re.sub(r"(?i)(key|token|api[_-]?key|authorization|bearer)"
               r"(\s*[=:]\s*)[^\s&,'\")]+", r"\1\2***", s)
    s = re.sub(r"[A-Za-z0-9_\-]{32,}", "***", s)
    return s[:n]


def _last_question(messages: list[dict]) -> str:
    """The person's own words: they decide the reply cap."""
    for m in reversed(messages or []):
        if (m or {}).get("role") == "user":
            return str(m.get("content") or "")
    return ""


def _another_key_left(names: list[str], idx: int, keys: dict) -> bool:
    """True when a provider after this one still has a key and is usable."""
    for name in names[idx + 1:]:
        row = keys.get(name) or {}
        key = row.get("key") if isinstance(row, dict) else row
        if key and available(name):
            return True
    return False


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
    _names = [n for n in order(keys) if available(n)]
    _per = [per_call] * len(_names)
    if not detail:
        # every provider gets its own slice; the sum is the ceiling
        _per = [PRIMARY_PER_CALL_S] + [OTHER_PER_CALL_S] * max(0, len(_names) - 1)
        if budget_s is None:
            budget_s = sum(_per) or TOTAL_BUDGET_S
    if budget_s is None:
        budget_s = DETAIL_TOTAL_BUDGET_S if detail else TOTAL_BUDGET_S
    deadline = time.monotonic() + budget_s
    last = None
    tried = 0
    # One entry per provider we actually called: who, how it failed and how
    # long it took. The caller stores this on the fallback's debug row, so the
    # next «المساعد مردّش» has an answer instead of a guess (parent, 2026-12-05).
    attempts: list[dict] = []
    for _idx, name in enumerate(order(keys)):
        if not available(name):
            continue
        left = deadline - time.monotonic()
        if left <= 0.5:
            break
        if _idx < len(_per):
            per_call = _per[_idx]
        row = keys[name] or {}
        key = row.get("key") if isinstance(row, dict) else row
        model = (row.get("model") if isinstance(row, dict) else "") or P.DEFAULT_MODELS.get(name, "")
        if not key:
            continue
        tried += 1
        # A timeout is usually a cold connection, so the same provider gets one
        # more attempt before the next one is tried - and the retry is cut from
        # that provider's own slice, so it never eats the seconds of the
        # provider after it (parent, 2026-12-06).
        for _attempt in range(2):
            t_one = time.monotonic()
            try:
                _kw = {"client": P.client_for(min(max(deadline - time.monotonic(), 0.5),
                                                  per_call)),
                       "max_tokens": cap}
                if emit is not None:
                    _kw["emit"] = emit
                reply = P.chat(name, key, model, system, messages, **_kw)
                if reply:
                    note_success(name)
                    note_latency(name, P.LAST_TIMING.get("first_token_ms"))
                    return reply, name
                raise LLMError("empty_reply")
            except Exception as e:  # noqa: BLE001 - any failure moves to the next
                last = e
                low = str(e).lower()
                attempts.append({"p": name, "e": _short(e),
                                 "ms": int((time.monotonic() - t_one) * 1000),
                                 **({"retry": True} if _attempt else {})})
                if (isinstance(e, (LLMBalanceExhausted, P.LLMInvalidKey))
                        or any(t in low for t in HARD_FAIL)):
                    # out for the session, not for three strikes
                    note_hard_failure(name)
                    break
                if _attempt == 0 and any(t in low for t in RETRY_ONCE):
                    if "timeout" in low and _another_key_left(order(keys), _idx, keys):
                        # a sibling is waiting: hand it the time instead
                        note_failure(name)
                        break
                    continue          # one more try on this provider
                # an invalid key or a bad model name is this provider's
                # problem, not the account's: skip it and keep the others
                note_failure(name)
                break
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
            t_one = time.monotonic()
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
                attempts.append({"p": name, "e": _short(e),
                                 "ms": int((time.monotonic() - t_one) * 1000)})
                note_failure(name)
            break
    if tried:
        err = LLMError("all_providers_failed")
        err.last = last          # the last real failure, for a precise message
        err.tried = tried
        err.attempts = attempts
        # Which providers this account even had, and which of those were
        # usable: `tried=1 gemini: timeout(3697ms)` could mean "no other key"
        # or "the other key was cooling down", and the row could not tell the
        # two apart (Fathi, item 78, 2026-12-06).
        err.keys = [p for p in order(keys)]
        err.usable = [p for p in err.keys if available(p)]
        raise err
    if last is not None:
        last.attempts = attempts
        raise last
    raise LLMError("no_provider_available")
