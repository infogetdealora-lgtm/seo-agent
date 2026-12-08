"""Google Trends interest: the free demand reading that needs no key (item 82).

Bing answers absolute weekly impressions but throttles the whole account; Trends
answers a 0-100 index and asks for nothing. The index is not a volume: it says
"people search this more than that", which is what a page can still act on
while a volume is unavailable. Every stored row keeps its source, so a number
never appears without saying where it came from (parent, 2026-12-08).
"""
from __future__ import annotations

import json

import httpx

TIMEOUT = 15.0
BASE = "https://trends.google.com/trends/api"
GEO = ""                      # worldwide: the projects sell in more than one market
WINDOW = "today 3-m"
_STRIP = ")]}',"


class TrendsError(Exception):
    pass


def _json(body: str):
    body = (body or "").strip()
    if body.startswith(_STRIP):
        body = body[len(_STRIP):]
    return json.loads(body)


def parse_explore(body: str) -> dict:
    """The TIMESERIES widget (token + its request) out of an explore answer."""
    data = _json(body)
    for w in data.get("widgets", []):
        if str(w.get("id", "")).startswith("TIMESERIES"):
            return {"token": w.get("token"), "request": w.get("request")}
    raise TrendsError("no TIMESERIES widget in the explore answer")


def parse_interest(body: str) -> int:
    """Mean of the timeline values, rounded: the index for this window."""
    data = _json(body)
    points = (data.get("default") or {}).get("timelineData") or []
    values = [p["value"][0] for p in points
              if isinstance(p.get("value"), list) and p["value"]]
    if not values:
        return 0
    return int(round(sum(values) / len(values)))


def interest(term: str, client: httpx.Client | None = None,
             geo: str = GEO, window: str = WINDOW) -> int:
    """One term in, one 0-100 index out. Raises TrendsError when it cannot."""
    own = client is None
    c = client or httpx.Client(timeout=TIMEOUT,
                               headers={"User-Agent": "Mozilla/5.0"})
    try:
        req = {"comparisonItem": [{"keyword": term, "geo": geo, "time": window}],
               "category": 0, "property": ""}
        r = c.get(f"{BASE}/explore",
                  params={"hl": "en-US", "tz": "0",
                          "req": json.dumps(req, ensure_ascii=False)})
        r.raise_for_status()
        widget = parse_explore(r.text)
        r2 = c.get(f"{BASE}/widgetdata/multiline",
                   params={"hl": "en-US", "tz": "0",
                           "req": json.dumps(widget["request"], ensure_ascii=False),
                           "token": widget["token"]})
        r2.raise_for_status()
        return parse_interest(r2.text)
    except TrendsError:
        raise
    except Exception as exc:  # noqa: BLE001 - the wire shape is Google's
        raise TrendsError(str(exc)) from exc
    finally:
        if own:
            c.close()
