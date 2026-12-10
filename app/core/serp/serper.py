"""Serper.dev client: one keyword, the real Google top results.

Same four names as `app.core.serp.serpapi` (fetch, parse, account, test_key),
so `provider.py` can hand either module to the pull pipeline and a project
switches provider without the caller changing. Nothing here decides when to
spend a credit: `app.core.serp.budget` owns that.
"""
import httpx

from app.core.serp.errors import SerpError
from app.core.serp.serpapi import domain_of

BASE = "https://google.serper.dev/search"
DEFAULT_NUM = 20


def _kind_of(message: str, status: int = 0) -> str:
    low = (message or "").lower()
    if status in (401, 403) or "api key" in low or "unauthorized" in low:
        return "auth"
    if status == 429 or "rate" in low or "too many" in low:
        return "busy"
    if "credit" in low or "quota" in low or "exceeded" in low or "balance" in low:
        return "quota"
    if status >= 500:
        return "busy"
    return "other"


def fetch(api_key: str, keyword: str, country: str = "eg", language: str = "ar",
          device: str = "desktop", num: int = DEFAULT_NUM,
          timeout: float = 30.0) -> dict:
    """Ask Serper for one keyword's Google results. Raises SerpError.

    One keyword per call, for the same reason as the SerpApi client: a batch
    would make the spend invisible and the budget could not stop between
    searches.
    """
    if not api_key:
        raise SerpError("no key", "auth")
    term = (keyword or "").strip()
    if not term:
        raise SerpError("no keyword", "other")
    body = {"q": term,
            "gl": (country or "eg")[:2],
            "hl": (language or "ar")[:2],
            "num": max(10, min(100, int(num or DEFAULT_NUM)))}
    if device == "mobile":
        body["device"] = "mobile"
    try:
        r = httpx.post(BASE, json=body, headers={"X-API-KEY": api_key},
                       timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - a network failure is "busy"
        raise SerpError(f"network: {exc.__class__.__name__}", "busy") from exc
    if r.status_code in (401, 403):
        raise SerpError("auth", "auth")
    if r.status_code == 429:
        raise SerpError("rate limited", "busy")
    if r.status_code >= 500:
        raise SerpError(f"status {r.status_code}", "busy")
    try:
        payload = r.json()
    except Exception as exc:  # noqa: BLE001 - a non-JSON answer is a provider fault
        raise SerpError("not json", "other") from exc
    if isinstance(payload, dict):
        error = str(payload.get("message") or payload.get("error") or "")
        if error:
            raise SerpError(error[:200], _kind_of(error, r.status_code))
    if r.status_code != 200:
        raise SerpError(f"status {r.status_code}", "other")
    return payload


def parse(payload: dict, our_domain: str = "") -> dict:
    """Rows we can store, from a Serper `search` answer.

    Same shape as `serpapi.parse`, so a snapshot written from either provider
    looks the same to the page and to the dashboard.
    """
    payload = payload or {}
    organic = []
    for item in payload.get("organic") or []:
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
    for q in payload.get("peopleAlsoAsk") or []:
        text = (q.get("question") or "").strip()
        if text:
            related.append(text[:300])
    for q in payload.get("relatedSearches") or []:
        text = (q.get("query") or "").strip()
        if text:
            related.append(text[:300])
    return {"organic": organic, "top": organic[0] if organic else None,
            "ours": ours, "related": related[:20]}


def account(api_key: str, timeout: float = 20.0) -> dict:
    """Credits left, as far as this provider exposes them.

    Serper keeps credits in its dashboard only; there is no free account
    endpoint, so this returns what a search answer tells us and nothing more.
    """
    if not api_key:
        raise SerpError("no key", "auth")
    return {"searches_per_month": 0, "searches_left": 0,
            "this_month_usage": 0, "plan_name": "serper"}


def test_key(api_key: str) -> tuple:
    """(ok, error) for the connect form. Never raises.

    Serper has no key-check endpoint that costs nothing, so this spends one
    credit on a one-word search: a wrong key has to be caught before the
    project's budget starts spending on it.
    """
    if not api_key:
        return False, "auth"
    try:
        fetch(api_key, "test", country="eg", language="en", num=10)
    except SerpError as exc:
        return False, exc.kind
    return True, ""
