"""One bounded bite of a crawl that is already running.

Render Free sleeps a service after ~15 minutes without inbound traffic, and a
crawl runs in a daemon thread inside the web process. The sleep kills that
thread with no traceback; the only survivor is the frontier checkpoint the
crawl writes with every batch. So the job is cut into short ticks: each one
resumes the run, crawls a few pages, saves the frontier and returns.

Two callers share this code - POST /internal/crawl-tick (a scheduled job
outside Render) and the in-process auto-tick that rides on ordinary inbound
traffic (app/core/crawler/autotick.py).
"""
from __future__ import annotations

import datetime as dt
import logging
import threading

from sqlalchemy.orm import Session

TICK_SECONDS = 45
MAX_PAGES_PER_TICK = 10
REVIVE_MAX_ATTEMPTS = 3
REVIVE_MAX_AGE_HOURS = 6

log = logging.getLogger(__name__)

# One tick at a time in this process. Render Free runs a single instance, so a
# module lock is the whole mutual exclusion we need; a second caller in the
# same instant gets "busy" instead of a second crawl of the same run.
TICK_LOCK = threading.Lock()


def _frontier_left(run) -> int:
    return len([u for u in (run.frontier or []) if u != "__audit_phase__"])


def _reviveable(db: Session):
    from app.db.models import CrawlRun
    cutoff = dt.datetime.utcnow() - dt.timedelta(hours=REVIVE_MAX_AGE_HOURS)
    rows = (db.query(CrawlRun)
            .filter(CrawlRun.status == "failed",
                    CrawlRun.error == "__interrupted__",
                    CrawlRun.pages_count > 0,
                    CrawlRun.finished_at >= cutoff)
            .order_by(CrawlRun.id.desc())
            .all())
    for run in rows:
        if int(run.resume_count or 0) < REVIVE_MAX_ATTEMPTS and _frontier_left(run):
            return run
    return None


def tick_once(db: Session, pages: int = 8, run_id: int | None = None) -> dict:
    """Crawl up to `pages` pages of the newest running run, then return.

    The response says how much moved: processed (pages stored this tick),
    remaining (frontier left), done (nothing left to crawl), plus run_id and
    the running total. "busy" means another tick holds the lock right now.
    """
    from app.db.models import CrawlRun, Project

    pages = max(1, min(int(pages or 8), MAX_PAGES_PER_TICK))

    # The separate worker service owns the scan rows when CRAWL_RUNNER=worker
    # (the production setting): a tick here would run the same audit a second
    # time on one 512MB instance. The tick is the in-process runner's path.
    if (getattr(get_settings(), "crawl_runner", "thread") or "thread").strip().lower() == "worker":
        return {"processed": 0, "remaining": None, "done": False,
                "skipped": True, "owner": "worker"}

    if not TICK_LOCK.acquire(blocking=False):
        return {"busy": True, "processed": 0, "remaining": None, "done": False}

    try:
        q = db.query(CrawlRun).filter(CrawlRun.status == "running")
        if run_id:
            q = q.filter(CrawlRun.id == run_id)
        run = q.order_by(CrawlRun.id.desc()).first()

        if run is None and not run_id:
            run = _reviveable(db)
            if run is not None:
                run.status = "running"
                run.error = None
                run.finished_at = None
                run.resume_count = int(run.resume_count or 0) + 1
                db.commit()
                log.info("crawl tick: revived run %s at %s pages",
                         run.id, run.pages_count)

        if run is None:
            return {"processed": 0, "remaining": 0, "done": True, "idle": True}

        project = db.get(Project, run.project_id)
        if project is None:
            return {"processed": 0, "remaining": 0, "done": True, "idle": True}

        before = int(run.pages_count or 0)
        left = _frontier_left(run)

        from app.core.crawler.cap import crawl_cap
        from app.db.models import User
        user = db.get(User, project.user_id) if project.user_id else None
        cap = crawl_cap(db, user, project)

        # No crawl phase left: the frontier is empty, or the pages already
        # stored reached the cap, which is a finished crawl phase by definition
        # (without this a capped run ticked forever at 0 processed).
        if not left or before >= cap:
            # The crawl phase is over: one last tick runs the audit and closes
            # the run, the same code path a normal scan takes.
            from app.core.crawler.job import run_crawl_job
            rid = run.id
            db.close()
            run_crawl_job(project.id, cap, resume_id=rid)
            return {"processed": 0, "remaining": 0, "done": True, "audit": True,
                    "run_id": rid}

        # One slice: resume the run with a page ceiling of "what is already
        # stored plus this tick's pages", so the crawl stops exactly there and
        # the frontier keeps the rest for the next tick.
        from app.core.crawler.crawl import run_crawl
        s = get_settings()
        ceiling = min(cap, before + pages)
        run_crawl(db, project, max_pages=ceiling,
                  rps=s.crawl_rate_limit_rps,
                  workers=int(getattr(s, "crawl_workers", 2) or 2),
                  time_budget_s=TICK_SECONDS,
                  resume_run=run, finalize=False)
        db.refresh(run)
        processed = max(0, int(run.pages_count or 0) - before)
        remaining = _frontier_left(run)
        return {"processed": processed, "remaining": remaining,
                "done": remaining == 0, "run_id": run.id,
                "pages_count": int(run.pages_count or 0), "cap": cap}
    finally:
        TICK_LOCK.release()


def get_settings():
    from app.config import get_settings as _gs
    return _gs()
