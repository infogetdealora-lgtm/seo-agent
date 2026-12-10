"""Cache, then budget, then one SerpApi call (defect 82).

Order matters and it is the whole feature:
  1. a snapshot younger than `serp_ttl_days` is served from the database and
     costs nothing;
  2. the budget is asked before every call, so a bug in the rotation can never
     spend more than the owner allowed;
  3. only then does one keyword go to SerpApi.
A failed call is logged as a failed spend and never overwrites a good snapshot.
"""
import datetime as dt

from app.core.serp import budget, provider as providers, serpapi
from app.core.serp.errors import SerpError
from app.db.models import GscQuery, SerpSnapshot
from sqlalchemy import func


def cached(db, pid: int, keyword: str, country: str, language: str,
           device: str, ttl_days: int, now: dt.datetime | None = None):
    """The stored snapshot when it is still fresh, else None."""
    now = now or dt.datetime.utcnow()
    row = (db.query(SerpSnapshot)
           .filter_by(project_id=pid, keyword=keyword, country=country,
                      language=language, device=device).first())
    if not row or not row.fetched_at:
        return None
    if (now - row.fetched_at) > dt.timedelta(days=ttl_days):
        return None
    return row


def pull_one(db, pid: int, key: str, keyword: str, country: str = "eg",
             language: str = "ar", device: str = "desktop",
             our_domain: str = "", force: bool = False,
             manual: bool = False, now: dt.datetime | None = None,
             provider: str = "serpapi") -> dict:
    """One keyword: cache, budget, fetch, store. Returns what happened.

    status is one of: "cached", "pulled", "blocked", "failed".
    """
    now = now or dt.datetime.utcnow()
    term = (keyword or "").strip()
    if not term:
        return {"status": "failed", "reason": "empty", "keyword": ""}
    lim = budget.limits(db, pid)
    if not force:
        hit = cached(db, pid, term, country, language, device, lim["ttl_days"], now)
        if hit:
            return {"status": "cached", "keyword": term, "snapshot": hit}
    ok, reason = budget.check(db, pid, now, manual=manual)
    if not ok:
        return {"status": "blocked", "reason": reason, "keyword": term}
    mod = providers.for_type(provider)
    try:
        payload = mod.fetch(key, term, country=country, language=language,
                            device=device)
        parsed = mod.parse(payload, our_domain)
    except (serpapi.SerpApiError, SerpError) as exc:
        budget.record(db, pid, term, ok=False, now=now)
        return {"status": "failed", "reason": exc.kind, "keyword": term,
                "message": str(exc)[:200]}
    top = parsed.get("top") or {}
    row = (db.query(SerpSnapshot)
           .filter_by(project_id=pid, keyword=term, country=country,
                      language=language, device=device).first())
    if row is None:
        row = SerpSnapshot(project_id=pid, keyword=term, country=country,
                           language=language, device=device)
    row.fetched_at = now
    row.our_domain = (our_domain or "")[:255]
    row.our_position = parsed.get("ours")
    row.top_domain = (top.get("domain") or "")[:255]
    row.top_url = (top.get("url") or "")[:800]
    row.results = parsed.get("organic") or []
    row.related = parsed.get("related") or []
    row.source = providers.label(provider)
    db.add(row)
    db.commit()
    budget.record(db, pid, term, ok=True, now=now)
    return {"status": "pulled", "keyword": term, "snapshot": row}


def _near_queries(db, pid: int) -> list:
    """(query, impressions) for the words sitting just off page one."""
    since = dt.datetime.utcnow() - dt.timedelta(days=28)
    rows = (db.query(GscQuery.query, func.sum(GscQuery.impressions),
                     func.avg(GscQuery.position))
            .filter(GscQuery.project_id == pid, GscQuery.date >= since)
            .group_by(GscQuery.query).all())
    near = []
    for query, imps, pos in rows:
        pos = pos or 0
        if query and 11 <= pos <= 20:
            near.append((query, int(imps or 0)))
    near.sort(key=lambda r: -r[1])
    return near


def next_keywords(db, pid: int, limit: int, country: str, language: str,
                  device: str, now: dt.datetime | None = None) -> list:
    """Which keywords to spend today's searches on.

    Near-page-one words first (positions 11-20), highest impressions first,
    then the rest of the project's queries by impressions. Anything with a
    fresh snapshot is skipped, so the budget never pays twice for a week.
    """
    now = now or dt.datetime.utcnow()
    lim = budget.limits(db, pid)
    picked, seen = [], set()

    def fresh(term: str) -> bool:
        return cached(db, pid, term, country, language, device,
                      lim["ttl_days"], now) is not None

    for term, _imps in _near_queries(db, pid):
        if len(picked) >= limit:
            return picked
        if term in seen or fresh(term):
            continue
        seen.add(term)
        picked.append(term)
    if len(picked) >= limit:
        return picked
    since = now - dt.timedelta(days=28)
    others = (db.query(GscQuery.query, func.sum(GscQuery.impressions))
              .filter(GscQuery.project_id == pid, GscQuery.date >= since)
              .group_by(GscQuery.query)
              .order_by(func.sum(GscQuery.impressions).desc())
              .limit(limit * 4).all())
    for term, _imps in others:
        if len(picked) >= limit:
            break
        if not term or term in seen or fresh(term):
            continue
        seen.add(term)
        picked.append(term)
    return picked


def pull_daily(db, pid: int, key: str, country: str, language: str,
               device: str = "desktop", our_domain: str = "",
               now: dt.datetime | None = None,
               provider: str = "serpapi") -> dict:
    """Spend today's allowance: up to the daily cap, cache first."""
    now = now or dt.datetime.utcnow()
    lim = budget.limits(db, pid)
    room = lim["daily_cap"] - budget.used_today(db, pid, now)
    if room <= 0:
        return {"pulled": 0, "cached": 0, "failed": 0, "blocked": "daily",
                "terms": []}
    terms = next_keywords(db, pid, room, country, language, device, now)
    out = {"pulled": 0, "cached": 0, "failed": 0, "blocked": "", "terms": []}
    for term in terms:
        res = pull_one(db, pid, key, term, country=country, language=language,
                       device=device, our_domain=our_domain, now=now,
                       provider=provider)
        out["terms"].append(term)
        if res["status"] == "pulled":
            out["pulled"] += 1
        elif res["status"] == "cached":
            out["cached"] += 1
        elif res["status"] == "blocked":
            out["blocked"] = res.get("reason", "")
            break
        else:
            out["failed"] += 1
    return out
