"""Dashboard data (Phase 2, spec item 5).

Health score formula (documented in docs/HEALTH-SCORE.md):
  health = 0.4 * visibility + 0.4 * ctr_health + 0.2 * trend
  visibility  = % of queries (with MIN_IMPRESSIONS+ impressions) whose best
                position is in the top 10, scaled 0-100.
  ctr_health  = actual CTR of top-10 queries vs the expected curve for their
                positions, capped at 100.
  trend       = clicks in the last 7 days vs the 7 before: 50 = flat,
                100 = doubled or better, 0 = collapsed.
"""
import datetime as dt
from collections import defaultdict
from sqlalchemy import func
from app.db.models import GscQuery
from app.core.opportunities.finders import EXPECTED_CTR, MIN_IMPRESSIONS

DAYS = 28


def daily_series(db, project_id, days=DAYS, today=None):
    today = today or dt.date.today()
    since = dt.datetime.combine(today - dt.timedelta(days=days), dt.time.min)
    rows = (db.query(func.date(GscQuery.date), func.sum(GscQuery.clicks),
                     func.sum(GscQuery.impressions))
            .filter(GscQuery.project_id == project_id, GscQuery.date >= since)
            .group_by(func.date(GscQuery.date)).order_by(func.date(GscQuery.date)).all())
    return [{"date": r[0], "clicks": r[1], "impressions": r[2]} for r in rows]


def delta_of(last, prev, invert=False):
    """Direction of a number that moved from `prev` to `last` (item 43/59).

    Returns {"dir": ..., "pct": ...} where dir is
      up   -> improved  (green, ▲)
      down -> got worse (red, ▼)
      flat -> moved less than 1% (orange, warning)
      warn -> no previous figure to compare against (orange, warning)
    `invert` is for numbers where smaller is better, such as average position.
    """
    if prev is None:
        return {"dir": "warn", "pct": None}
    if not prev:
        return {"dir": "warn", "pct": None} if last else {"dir": "flat", "pct": 0}
    pct = round(100 * (last - prev) / abs(prev))
    if abs(pct) < 1:
        return {"dir": "flat", "pct": 0}
    good = pct > 0
    if invert:
        good = not good
    return {"dir": "up" if good else "down", "pct": pct}


def _window(db, project_id, start, end):
    """visibility / ctr health / clicks for one window of stored Search Console rows."""
    rows = (db.query(GscQuery.query, func.sum(GscQuery.clicks),
                     func.sum(GscQuery.impressions),
                     func.min(GscQuery.position))
            .filter(GscQuery.project_id == project_id,
                    GscQuery.date >= start, GscQuery.date < end)
            .group_by(GscQuery.query).all())
    meaningful = [r for r in rows if r[2] >= MIN_IMPRESSIONS]
    if not meaningful:
        return None
    top10 = [r for r in meaningful if r[3] <= 10]
    visibility = 100 * len(top10) / len(meaningful)
    if top10:
        expected = sum(EXPECTED_CTR.get(max(1, round(r[3])), .01) * r[2] for r in top10)
        actual = sum(r[1] for r in top10)
        ctr_health = min(100.0, 100 * (actual / expected)) if expected else 100.0
    else:
        ctr_health = 0.0
    return {"visibility": visibility, "ctr_health": ctr_health,
            "clicks": sum(r[1] for r in meaningful), "queries": len(meaningful)}


def health_score(db, project_id, today=None):
    today = today or dt.date.today()
    start = dt.datetime.combine(today - dt.timedelta(days=DAYS), dt.time.min)
    end = dt.datetime.combine(today + dt.timedelta(days=1), dt.time.min)
    cur = _window(db, project_id, start, end)
    if not cur:
        return None
    visibility, ctr_health = cur["visibility"], cur["ctr_health"]
    prev = _window(db, project_id, start - dt.timedelta(days=DAYS), start)

    d7 = dt.datetime.combine(today - dt.timedelta(days=7), dt.time.min)
    d14 = dt.datetime.combine(today - dt.timedelta(days=14), dt.time.min)
    clicks = lambda a, b: (db.query(func.sum(GscQuery.clicks))
                           .filter(GscQuery.project_id == project_id,
                                   GscQuery.date >= a, GscQuery.date < b).scalar() or 0)
    last, prev_clicks = clicks(d7, end), clicks(d14, d7)
    trend = 50.0 if prev_clicks == 0 else max(0.0, min(100.0, 50 * (last / prev_clicks)))

    total = round(.4 * visibility + .4 * ctr_health + .2 * trend)
    prev_total = (round(.4 * prev["visibility"] + .4 * prev["ctr_health"] + .2 * 50)
                  if prev else None)
    return {"total": total,
            "visibility": round(visibility), "ctr_health": round(ctr_health),
            "trend": round(trend), "queries_tracked": cur["queries"],
            "clicks_7d": last, "clicks_prev_7d": prev_clicks,
            # item 43/59: every number on the card carries a coloured direction
            # badge (green up / red down / orange warning), measured against the
            # 28 days before the current window.
            "delta": {
                "total": delta_of(total, prev_total),
                "visibility": delta_of(round(visibility), round(prev["visibility"]) if prev else None),
                "ctr": delta_of(round(ctr_health), round(prev["ctr_health"]) if prev else None),
                "trend": delta_of(last, prev_clicks),
            }}
