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


def health_score(db, project_id, today=None):
    today = today or dt.date.today()
    since = dt.datetime.combine(today - dt.timedelta(days=DAYS), dt.time.min)
    rows = (db.query(GscQuery.query, func.sum(GscQuery.clicks),
                     func.sum(GscQuery.impressions),
                     func.min(GscQuery.position))
            .filter(GscQuery.project_id == project_id, GscQuery.date >= since)
            .group_by(GscQuery.query).all())
    if not rows:
        return None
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

    d7 = dt.datetime.combine(today - dt.timedelta(days=7), dt.time.min)
    d14 = dt.datetime.combine(today - dt.timedelta(days=14), dt.time.min)
    clicks = lambda a, b: (db.query(func.sum(GscQuery.clicks))
                           .filter(GscQuery.project_id == project_id,
                                   GscQuery.date >= a, GscQuery.date < b).scalar() or 0)
    last, prev = clicks(d7, today + dt.timedelta(days=1)), clicks(d14, d7)
    trend = 50.0 if prev == 0 else max(0.0, min(100.0, 50 * (last / prev)))

    return {"total": round(.4 * visibility + .4 * ctr_health + .2 * trend),
            "visibility": round(visibility), "ctr_health": round(ctr_health),
            "trend": round(trend), "queries_tracked": len(meaningful),
            "clicks_7d": last, "clicks_prev_7d": prev}
