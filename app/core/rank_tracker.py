"""Daily rank per keyword from stored Search Console rows (T8).

No new API call: gsc_queries already holds (date, query, page, impressions,
position) per day. Position for a query on a day is the impressions-weighted
mean across its pages, which is how Search Console defines average position.
"""
from __future__ import annotations

import datetime as dt

from app.db.models import GscQuery


def daily_ranks(db, project_id: int, days: int = 28, limit: int = 50,
                today: dt.date | None = None) -> list[dict]:
    """Top queries by impressions, each with a per-day position series.

    Returns [{query, impressions, clicks, series: [(date, position)], first,
    last, delta}] where delta = last - first (negative = moved up).
    """
    today = today or dt.date.today()
    since = dt.datetime.combine(today - dt.timedelta(days=days), dt.time())
    rows = (db.query(GscQuery.query, GscQuery.date, GscQuery.impressions,
                     GscQuery.clicks, GscQuery.position)
            .filter(GscQuery.project_id == project_id, GscQuery.date >= since).all())
    by_q: dict[str, dict] = {}
    for q, d, imp, clk, pos in rows:
        if not q or d is None:
            continue
        e = by_q.setdefault(q, {"imp": 0, "clk": 0, "days": {}})
        imp, clk = int(imp or 0), int(clk or 0)
        e["imp"] += imp
        e["clk"] += clk
        w = max(imp, 1)
        a = e["days"].setdefault(d.date(), [0.0, 0])   # [sum pos*w, sum w]
        a[0] += float(pos or 0) * w
        a[1] += w
    out = []
    for q, e in by_q.items():
        series = sorted((d, round(a[0] / a[1], 1)) for d, a in e["days"].items())
        first, last = series[0][1], series[-1][1]
        out.append({"query": q, "impressions": e["imp"], "clicks": e["clk"],
                    "series": series, "first": first, "last": last,
                    "delta": round(last - first, 1)})
    out.sort(key=lambda r: (-r["impressions"], r["query"]))
    return out[:limit]
