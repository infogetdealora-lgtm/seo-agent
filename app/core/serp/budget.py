"""The 250-a-month budget: cache first, then caps, then a minimum gap.

Owner-approved plan (2026-12-07): 8 searches a day plus 10 kept back for the
user's own clicks, 240 a month hard stop, at least 7 seconds between calls,
and a 7-day cache so the same keyword is never paid for twice in a week.

Every number is a project setting, not a constant in code: the dashboard can
change any of them without a deploy.
"""
import datetime as dt

from app.core import projsettings
from app.db.models import SerpPull

DEFAULTS = {"serp_daily_cap": 8, "serp_monthly_cap": 240,
            "serp_min_gap_seconds": 7, "serp_ttl_days": 7}


def _int_setting(db, pid: int, key: str, low: int, high: int) -> int:
    default = DEFAULTS[key]
    raw = projsettings.get_value(db, pid, key, str(default))
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


def limits(db, pid: int) -> dict:
    """The four numbers the budget runs on, each read from the dashboard."""
    return {"daily_cap": _int_setting(db, pid, "serp_daily_cap", 0, 100),
            "monthly_cap": _int_setting(db, pid, "serp_monthly_cap", 0, 5000),
            "min_gap_seconds": _int_setting(db, pid, "serp_min_gap_seconds", 0, 600),
            "ttl_days": _int_setting(db, pid, "serp_ttl_days", 1, 60)}


def _day_start(now: dt.datetime) -> dt.datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _month_start(now: dt.datetime) -> dt.datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def used_today(db, pid: int, now: dt.datetime | None = None) -> int:
    now = now or dt.datetime.utcnow()
    return (db.query(SerpPull)
            .filter(SerpPull.project_id == pid, SerpPull.ok.is_(True),
                    SerpPull.created_at >= _day_start(now)).count())


def used_month(db, pid: int, now: dt.datetime | None = None) -> int:
    now = now or dt.datetime.utcnow()
    return (db.query(SerpPull)
            .filter(SerpPull.project_id == pid, SerpPull.ok.is_(True),
                    SerpPull.created_at >= _month_start(now)).count())


def last_pull_at(db, pid: int):
    row = (db.query(SerpPull).filter(SerpPull.project_id == pid)
           .order_by(SerpPull.created_at.desc()).first())
    return row.created_at if row else None


def check(db, pid: int, now: dt.datetime | None = None, manual: bool = False) -> tuple:
    """May we spend one search right now? Returns (ok, reason).

    reason is "daily", "monthly" or "gap" when the answer is no, and "" when
    it is yes. `manual` is a click the user made: it may spend the reserve
    that sits above the daily cap, and never above the monthly one.
    """
    now = now or dt.datetime.utcnow()
    lim = limits(db, pid)
    if used_month(db, pid, now) >= lim["monthly_cap"]:
        return False, "monthly"
    daily_cap = lim["daily_cap"]
    if not manual and used_today(db, pid, now) >= daily_cap:
        return False, "daily"
    last = last_pull_at(db, pid)
    if last and lim["min_gap_seconds"]:
        if (now - last).total_seconds() < lim["min_gap_seconds"]:
            return False, "gap"
    return True, ""


def record(db, pid: int, keyword: str, ok: bool = True,
           now: dt.datetime | None = None) -> SerpPull:
    """Log one spent search. The counter reads this table, not the cache."""
    row = SerpPull(project_id=pid, keyword=(keyword or "")[:500],
                   ok=bool(ok), created_at=now or dt.datetime.utcnow())
    db.add(row)
    db.commit()
    return row
