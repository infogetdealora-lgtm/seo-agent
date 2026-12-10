"""The effective page cap for one project.

One place, so the page, the status poll, the crawl launcher and the weekly job
can never disagree about how many pages a scan may fetch.

Order (Ahmed, 2026-12-05 — the cap is a setting, not a number in the code):
  settings.max_crawl_pages   (ENV MAX_CRAWL_PAGES, default 5000)
  lowered by the account's plan cap (free 25 ... agency 1000)
  replaced by a per-project override in project_settings['max_pages']
"""
from app.config import get_settings
from app.core.plans import plan_limits

# A project override may raise the cap past the ENV default (that is the point
# of a per-project setting), but never past this: an unbounded crawl is a
# memory and quota accident waiting to happen.
HARD_MAX_PAGES = 50_000
MIN_BUDGET_S, MAX_BUDGET_S = 5, 86_400
# A manual scan gets a real budget even when the project carries a tiny test
# value: 5 seconds stored on one project turned every scan into «0 pages»
# (2026-12-05). The stored value is still honoured above this floor.
MANUAL_MIN_BUDGET_S = 120


def crawl_cap(db, user, project=None, plan_cap=None) -> int:
    """plan_cap may be passed by a caller that already resolved it (the weekly
    job keeps its own seam there), so one lookup shape serves every caller."""
    s = get_settings()
    cap = int(s.max_crawl_pages)
    if plan_cap is None:
        try:
            plan_cap = plan_limits(user).get("crawl_cap") if user is not None else None
        except Exception:  # noqa: BLE001 - a plan lookup must never block a crawl
            plan_cap = None
    if plan_cap:
        cap = min(cap, int(plan_cap))
    if db is not None and project is not None:
        from app.core import projsettings
        raw = (projsettings.get_value(db, project.id, "max_pages", "") or "").strip()
        if raw:
            try:
                cap = max(1, min(int(raw), HARD_MAX_PAGES))
            except ValueError:
                pass
    return max(1, min(cap, HARD_MAX_PAGES))


# A page that takes longer than this is the site's problem, not a reason to
# plan a whole scan around it. Used only when the project declared no budget of
# its own: a 6-page project inherited the 3600s server default, which the pace
# turned into one request every ten minutes, so the run ended 0 of 6 pages
# (project 21, 2026-12-10). A project that DID declare its budget keeps it
# exactly (project 20 runs 40 pages / 900s on purpose: the site's WAF answers
# 403 to anything that looks like a burst).
PER_PAGE_BUDGET_S = 20


def time_budget(db, project=None, manual: bool = False, pages: int | None = None) -> int:
    """Wall-clock budget for the page phase, seconds.

    Same shape as the page cap: the ENV default (CRAWL_TIME_BUDGET_S) unless
    the project carries its own 'time_budget_s'. A per-project budget is what
    lets support reproduce a truncated scan on one project without touching
    the server's settings.

    A project with no budget of its own gets one sized to the pages it will
    actually crawl, never the full server default: the budget and the page cap
    are the same promise, so they have to be the same size.
    """
    from app.config import get_settings as _gs
    budget = int(getattr(_gs(), "crawl_time_budget_s", 3600))
    if pages and int(pages) > 0:
        budget = min(budget, max(PER_PAGE_BUDGET_S, int(pages) * PER_PAGE_BUDGET_S))
    if db is not None and project is not None:
        from app.core import projsettings
        raw = (projsettings.get_value(db, project.id, "time_budget_s", "") or "").strip()
        if raw:
            try:
                budget = int(raw)
            except ValueError:
                pass
    floor = MANUAL_MIN_BUDGET_S if manual else MIN_BUDGET_S
    return max(floor, min(budget, MAX_BUDGET_S))

def declared_budget(db, project=None) -> int | None:
    """The budget the project itself declares, or None.

    Only a declared budget is a promise to the site: it is what the project
    owner chose so the crawl never looks like a burst (project 20: 40 pages /
    900 s, couponatkom's WAF answers 403 otherwise). A budget this module sized
    for a small project says nothing about pace, so it must not throttle one.
    """
    if db is None or project is None:
        return None
    from app.core import projsettings
    raw = (projsettings.get_value(db, project.id, "time_budget_s", "") or "").strip()
    if not raw:
        return None
    try:
        val = int(raw)
    except ValueError:
        return None
    return val if val > 0 else None
