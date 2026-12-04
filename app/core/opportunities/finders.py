"""Opportunity finders. Each finder reads gsc_queries for a project and
returns Opportunity-shaped dicts: {type, target, score, evidence}.
Evidence is data only — no task without evidence (spec acceptance)."""
import datetime as dt
from collections import defaultdict
from sqlalchemy import func
from app.db.models import GscQuery

WINDOW_DAYS = 28
MIN_IMPRESSIONS = 30          # "meaningful impressions" floor
EXPECTED_CTR = {1: .25, 2: .13, 3: .08, 4: .055, 5: .04, 6: .03, 7: .022,
                8: .017, 9: .013, 10: .01}


def _window_start(today=None):
    today = today or dt.date.today()
    return dt.datetime.combine(today - dt.timedelta(days=WINDOW_DAYS), dt.time.min)


def _aggregate(db, project_id, since):
    """query/page level aggregates over the window."""
    rows = (db.query(GscQuery.query, GscQuery.page,
                     func.sum(GscQuery.clicks).label("clicks"),
                     func.sum(GscQuery.impressions).label("impressions"),
                     func.avg(GscQuery.position).label("pos"))
            .filter(GscQuery.project_id == project_id, GscQuery.date >= since)
            .group_by(GscQuery.query, GscQuery.page).all())
    return rows


def find_near_page_one(db, project_id, today=None):
    """Queries ranking positions 11-20 with meaningful impressions."""
    out = []
    by_query = defaultdict(lambda: {"clicks": 0, "impressions": 0, "pos": [], "pages": set()})
    for q, p, c, i, pos in _aggregate(db, project_id, _window_start(today)):
        agg = by_query[q]
        agg["clicks"] += c; agg["impressions"] += i; agg["pos"].append(pos); agg["pages"].add(p)
    for q, a in by_query.items():
        pos = sum(a["pos"]) / len(a["pos"])
        if 11 <= pos <= 20 and a["impressions"] >= MIN_IMPRESSIONS:
            score = a["impressions"] * (21 - pos) / 10
            out.append({"type": "near_page_one", "target": q,
                        "score": round(score, 1),
                        "evidence": {"query": q, "avg_position": round(pos, 1),
                                     "impressions": a["impressions"], "clicks": a["clicks"],
                                     "pages": sorted(a["pages"])[:3]}})
    return out


def find_low_ctr(db, project_id, today=None):
    """High impressions + CTR well below the expected curve for the position."""
    out = []
    for q, p, c, i, pos in _aggregate(db, project_id, _window_start(today)):
        if i < MIN_IMPRESSIONS * 3 or pos > 10:
            continue
        expected = EXPECTED_CTR.get(max(1, round(pos)), .01)
        actual = c / i if i else 0
        if actual < expected * 0.5:
            missed = int((expected - actual) * i)
            out.append({"type": "low_ctr", "target": p,
                        "score": round(missed, 1),
                        "evidence": {"page": p, "query": q, "avg_position": round(pos, 1),
                                     "impressions": i, "ctr": round(actual, 4),
                                     "expected_ctr": expected,
                                     "missed_clicks_estimate": missed}})
    return out


def find_cannibalization(db, project_id, today=None):
    """One query pulled by more than one page with meaningful impressions each."""
    pages_by_query = defaultdict(list)
    for q, p, c, i, pos in _aggregate(db, project_id, _window_start(today)):
        if i >= MIN_IMPRESSIONS:
            pages_by_query[q].append({"page": p, "impressions": i,
                                      "clicks": c, "avg_position": round(pos, 1)})
    out = []
    for q, pages in pages_by_query.items():
        if len(pages) > 1:
            total = sum(x["impressions"] for x in pages)
            # B1 (Ahrefs/Mangools): name the page to keep (most clicks, then
            # best position) so the task says which page wins, not only "overlap".
            winner = sorted(pages, key=lambda x: (-x["clicks"], x["avg_position"],
                                                  -x["impressions"], x["page"]))[0]
            out.append({"type": "cannibalization", "target": q,
                        "score": round(total / 10, 1),
                        "evidence": {"query": q, "winner": winner["page"],
                                     "pages_count": len(pages),
                                     "pages": sorted(
                                         pages, key=lambda x: -x["impressions"])[:4]}})
    return out


def find_dropped(db, project_id, today=None):
    """Queries/pages with clicks or impressions in the previous window but
    sharply down in the current one."""
    today = today or dt.date.today()
    cur_start = _window_start(today)
    prev_start = _window_start(today - dt.timedelta(days=WINDOW_DAYS))

    def totals(since, until=None):
        q = (db.query(GscQuery.query, func.sum(GscQuery.clicks), func.sum(GscQuery.impressions))
             .filter(GscQuery.project_id == project_id, GscQuery.date >= since))
        if until:
            q = q.filter(GscQuery.date < until)
        return {r[0]: {"clicks": r[1], "impressions": r[2]} for r in q.group_by(GscQuery.query).all()}

    prev = totals(prev_start, cur_start)
    cur = totals(cur_start)
    out = []
    for query, p in prev.items():
        c = cur.get(query, {"clicks": 0, "impressions": 0})
        if p["impressions"] >= MIN_IMPRESSIONS and c["impressions"] < p["impressions"] * 0.3:
            out.append({"type": "dropped", "target": query,
                        "score": round((p["impressions"] - c["impressions"]) / 10, 1),
                        "evidence": {"query": query,
                                     "previous_impressions": p["impressions"],
                                     "current_impressions": c["impressions"],
                                     "previous_clicks": p["clicks"],
                                     "current_clicks": c["clicks"]}})
    return out


FINDERS = (find_near_page_one, find_low_ctr, find_cannibalization, find_dropped)


def collect(db, project_id, today=None):
    """Run every finder, replace the project's open opportunities."""
    from app.db.models import Opportunity
    db.query(Opportunity).filter_by(project_id=project_id, status="open").delete()
    found = []
    for finder in FINDERS:
        found.extend(finder(db, project_id, today))
    for f in found:
        db.add(Opportunity(project_id=project_id, type=f["type"], target=f["target"],
                           score=f["score"], evidence=f["evidence"], status="open"))
    db.commit()
    return found
