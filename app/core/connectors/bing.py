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
