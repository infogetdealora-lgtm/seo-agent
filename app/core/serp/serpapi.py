"""SerpApi client: one keyword, the real Google top results.

The free plan is 250 searches a month, so nothing here decides when to spend
one: `app.core.serp.budget` owns that, and the caller asks it first. This
module only speaks HTTP and turns the payload into rows we can store.
"""
from urllib.parse import urlparse

import httpx

BASE = "https://serpapi.com/search.json"
DEFAULT_NUM = 20


class SerpApiError(Exception):
    """A failed call, with a kind that says whether waiting can fix it.

    kind="auth"   the key is wrong or revoked: a human has to act
    kind="quota"  the plan is spent for this month: a human has to act
    kind="busy"   rate limited or the provider is unwell: retry later
    kind="other"  anything else, including a malformed answer
    """

    def __init__(self, message: str, kind: str = "other"):
        super().__init__(message)
        self.kind = kind


def domain_of(url: str) -> str:
    """The bare host of a result URL, so a domain can be compared."""
    try:
        host = (urlparse(url or "").netloc or "").lower()
    except Exception:  # noqa: BLE001 - a junk URL is not a crash
        return ""
    return host[4:] if host.startswith("www.") else host


def parse(payload: dict, our_domain: str = "") -> dict:
    """Rows we can store, from a SerpApi `google` answer.

    `ours` is the position of `our_domain` in the top results, or None when the
    domain is not there. None means "not in the results we fetched", which is
    not the same as "not in Google", so the caller stores it as unknown.
    """
    payload = payload or {}
    organic = []
    for item in payload.get("organic_results") or []:
        url = item.get("link") or ""
        try:
            position = int(item.get("position") or 0)
        except (TypeError, ValueError):
            position = 0
        if not url or position <= 0:
            continue
        organic.append({"position": position,
                        "title": (item.get("title") or "")[:300],
                        "url": url[:800],
                        "domain": domain_of(url)})
    organic.sort(key=lambda r: r["position"])
    ours = None
    want = (our_domain or "").lower().lstrip(".")
    if want:
        want = want[4:] if want.startswith("www.") else want
        for row in organic:
            if row["domain"] == want or row["domain"].endswith("." + want):
                ours = row["position"]
                break
    related = []
    for q in payload.get("related_questions") or []:
        text = (q.get("question") or "").strip()
        if text:
            related.append(text[:300])
    for q in payload.get("related_searches") or []:
        text = (q.get("query") or "").strip()
        if text:
            related.append(text[:300])
    return {"organic": organic, "top": organic[0] if organic else None,
            "ours": ours, "related": related[:20]}


def _kind_of(message: str) -> str:
    low = (message or "").lower()
    if "api key" in low or "invalid key" in low or "unauthorized" in low:
        return "auth"
    if "run out" in low or "exceeded" in low or "plan" in low and "limit" in low:
        return "quota"
    if "rate" in low or "too many" in low or "busy" in low or "timeout" in low:
        return "busy"
    return "other"


def fetch(api_key: str, keyword: str, country: str = "eg", language: str = "ar",
          device: str = "desktop", num: int = DEFAULT_NUM,
          timeout: float = 30.0) -> dict:
    """Ask SerpApi for one keyword's Google results. Raises SerpApiError.

    The request is deliberately one keyword per call: batching would make the
    spend invisible, and the budget has to be able to stop after any single
    search.
    """
    if not api_key:
        raise SerpApiError("no key", "auth")
    term = (keyword or "").strip()
    if not term:
        raise SerpApiError("no keyword", "other")
    params = {"engine": "google", "q": term, "api_key": api_key,
              "gl": (country or "eg")[:2], "hl": (language or "ar")[:2],
              "device": device if device in ("desktop", "mobile", "tablet") else "desktop",
              "num": max(10, min(100, int(num or DEFAULT_NUM)))}
    try:
        r = httpx.get(BASE, params=params, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - a network failure is "busy"
        raise SerpApiError(f"network: {exc.__class__.__name__}", "busy") from exc
    if r.status_code in (401, 403):
        raise SerpApiError("auth", "auth")
    if r.status_code == 429:
        raise SerpApiError("rate limited", "busy")
    if r.status_code >= 500:
        raise SerpApiError(f"status {r.status_code}", "busy")
    try:
        payload = r.json()
    except Exception as exc:  # noqa: BLE001 - a non-JSON answer is a provider fault
        raise SerpApiError("not json", "other") from exc
    error = (payload or {}).get("error") or ""
    if error:
        raise SerpApiError(error[:200], _kind_of(error))
    if r.status_code != 200:
        raise SerpApiError(f"status {r.status_code}", "other")
    return payload

ACCOUNT_URL = "https://serpapi.com/account.json"


def account(api_key: str, timeout: float = 20.0) -> dict:
    """The plan's own numbers. Spends nothing: /account.json is not a search.

    This is how a key is checked at connect time: a real search would cost one
    of the 250, and a wrong key must be caught before any budget is spent.
    """
    if not api_key:
        raise SerpApiError("no key", "auth")
    try:
        r = httpx.get(ACCOUNT_URL, params={"api_key": api_key}, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - unreachable provider is "busy"
        raise SerpApiError(f"network: {exc.__class__.__name__}", "busy") from exc
    if r.status_code in (401, 403):
        raise SerpApiError("auth", "auth")
    if r.status_code != 200:
        raise SerpApiError(f"status {r.status_code}", "busy" if r.status_code >= 500 else "other")
    try:
        payload = r.json() or {}
    except Exception as exc:  # noqa: BLE001
        raise SerpApiError("not json", "other") from exc
    if payload.get("error"):
        raise SerpApiError(str(payload["error"])[:200], _kind_of(str(payload["error"])))
    return {"searches_per_month": int(payload.get("searches_per_month") or 0),
            "searches_left": int(payload.get("plan_searches_left") or 0),
            "this_month_usage": int(payload.get("this_month_usage") or 0),
            "plan_name": str(payload.get("plan_name") or "")[:60]}


def test_key(api_key: str) -> tuple:
    """(ok, error) for the connect form. Never raises."""
    try:
        info = account(api_key)
    except SerpApiError as exc:
        return False, exc.kind
    return bool(info.get("searches_per_month") or info.get("plan_name")), ""
