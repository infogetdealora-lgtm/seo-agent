"""Bing Webmaster Tools: query statistics (the data behind the Search
Performance report). REST/JSON endpoint on a fixed Microsoft host, API key
only (no OAuth). GetQueryStats returns weekly buckets for every query:
AvgClickPosition, AvgImpressionPosition, Clicks, Impressions, Date, Query,
with Date in the WCF "/Date(ms)/" format."""
import datetime as dt
import re
from urllib.parse import urlsplit

import logging

import httpx

# httpx logs full request URLs at INFO, and the API key travels in the query
# string: keep those loggers quiet so the key never reaches the logs.
for _n in ("httpx", "httpcore"):
    logging.getLogger(_n).setLevel(logging.WARNING)

class BingKeywordError(RuntimeError):
    """A keyword-stats call Bing refused, with Bing's own reason and no key."""


BASE = "https://ssl.bing.com/webmaster/api.svc/json"
_DATE = re.compile(r"/Date\((-?\d+)")
MAX_ROWS = 2000        # free-DB budget: keep it small per project
KEEP_WEEKS = 8


def parse_wcf_date(s) -> dt.datetime | None:
    m = _DATE.search(str(s or ""))
    if not m:
        return None
    return dt.datetime.fromtimestamp(int(m.group(1)) / 1000, dt.timezone.utc).replace(tzinfo=None)


def _host(u: str) -> str:
    h = (urlsplit(u if "//" in u else "//" + u).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def pick_site(base_url: str, sites: list[dict]) -> str | None:
    """The verified Bing site whose host matches the project's host."""
    want = _host(base_url)
    for s in sites:
        if s.get("IsVerified") is False:
            continue
        if _host(s.get("Url", "")) == want:
            return s["Url"]
    return None


def get_user_sites(api_key: str) -> list[dict]:
    r = httpx.get(f"{BASE}/GetUserSites", params={"apikey": api_key}, timeout=20)
    r.raise_for_status()
    return (r.json() or {}).get("d") or []


def parse_query_stats(payload: dict) -> list[dict]:
    """Normalize, keep only the newest KEEP_WEEKS weekly buckets and the top
    MAX_ROWS rows by impressions."""
    rows = []
    for x in (payload or {}).get("d") or []:
        d = parse_wcf_date(x.get("Date"))
        q = (x.get("Query") or "").strip()
        if not d or not q:
            continue
        rows.append({"week": d, "query": q[:500],
                     "clicks": int(x.get("Clicks") or 0),
                     "impressions": int(x.get("Impressions") or 0),
                     "position": float(x.get("AvgImpressionPosition") or 0)})
    weeks = sorted({r["week"] for r in rows}, reverse=True)[:KEEP_WEEKS]
    rows = [r for r in rows if r["week"] in weeks]
    rows.sort(key=lambda r: (-r["impressions"], -r["clicks"]))
    return rows[:MAX_ROWS]


def fetch_query_stats(api_key: str, site_url: str) -> list[dict]:
    r = httpx.get(f"{BASE}/GetQueryStats",
                  params={"apikey": api_key, "siteUrl": site_url}, timeout=30)
    r.raise_for_status()
    return parse_query_stats(r.json())


# --- Keyword Research: market impressions for any term (GetKeywordStats) -----
# The same account API key, a different endpoint: weekly strict and broad
# impressions for one term, oldest first. Docs (learn.microsoft.com,
# IWebmasterApi.GetKeywordStats) and the live payload shape:
#   {"d":[{"BroadImpressions":1397,"Date":"/Date(1720854000000)/",
#          "Impressions":597,"Query":"dog beds"}, ...]}
KEYWORD_WEEKS = 8


def parse_keyword_stats(payload: dict) -> list[dict]:
    """Weekly impressions for one term, newest week first."""
    rows = []
    for x in (payload or {}).get("d") or []:
        d = parse_wcf_date(x.get("Date"))
        q = (x.get("Query") or "").strip()
        if not d or not q:
            continue
        rows.append({"week": d, "query": q[:500],
                     "impressions": int(x.get("Impressions") or 0),
                     "broad": int(x.get("BroadImpressions") or 0)})
    rows.sort(key=lambda r: r["week"], reverse=True)
    return rows[:KEYWORD_WEEKS]


def fetch_keyword_stats(api_key: str, term: str, country: str) -> list[dict]:
    """Weekly stats for one term in one market.

    No language parameter: Bing answers every value we tried (en, en-US, ar,
    ar-SA, 1033) with HTTP 400 ErrorCode 8, "argument out of range (Parameter
    'language')" — measured 2026-12-07. `q` alone and `q` + `country` both
    answer 200, and country really does filter the market (dog beds us: 1208
    broad, q alone; 616 with country=us), so only those two are sent.
    """
    r = httpx.get(f"{BASE}/GetKeywordStats",
                  params={"apikey": api_key, "q": term, "country": country}, timeout=20)
    if r.status_code != 200:
        # Raise our own error: httpx's message carries the full URL, and the URL
        # carries the API key, so logging it would put the key in the server log
        # (found in the live log 2026-12-08). Bing's own error body says why.
        raise BingKeywordError(f"HTTP {r.status_code}: {(r.text or '')[:200]}")
    return parse_keyword_stats(r.json())


def latest_volume(rows: list[dict]) -> dict | None:
    """The newest week's volume, or None when Bing has no data.

    The headline number is the broad impressions. Bing's strict impressions are
    0 for Arabic terms in every week (measured 2026-12-07: «كود خصم» eg — strict
    0, broad 61/78/40), so strict would print a true but useless zero; broad is
    the real demand figure Bing reports. Strict is still returned and is the
    fallback when broad is missing.

    None is the honest answer for a term Bing knows nothing about: the UI writes
    «غير متاح» rather than a zero or an estimate (parent rule, 2026-12-06).
    """
    if not rows:
        return None
    top = max(rows, key=lambda r: r["week"])
    volume = top["broad"] if top["broad"] > 0 else top["impressions"]
    return {"week": top["week"], "impressions": top["impressions"],
            "broad": top["broad"], "volume": volume, "source": "Bing"}
