"""POST /internal/crawl-tick - one small bite of a crawl that is already running.

Render Free sleeps a service after 15 minutes without inbound traffic, and the
crawl runs in a daemon thread inside the web process. The sleep kills that
thread with no traceback and no shutdown hook; the only survivor is the
frontier checkpoint the crawl writes with every batch. So a crawl that takes
longer than the sleep window cannot finish, however healthy its code is.

A tick turns one long job into many short ones: it resumes the run, crawls a
few pages, saves the frontier, and returns. Nothing long-lived has to survive a
sleep, and every tick is itself the inbound traffic that keeps the service
awake. The caller is a scheduled job outside Render (GitHub Actions), so the
cadence does not depend on the app being up.
"""
from __future__ import annotations

import threading

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from fastapi import Depends

from app.config import get_settings
from app.db.session import get_db

router = APIRouter()

# One tick at a time in this process. Render Free runs a single instance, so a
# module lock is the whole mutual exclusion we need; a second caller in the
# same instant gets "busy" instead of a second crawl of the same run.
_TICK_LOCK = threading.Lock()

TICK_SECONDS = 45
MAX_PAGES_PER_TICK = 10


def _secret_ok(given: str | None) -> bool:
    want = (getattr(get_settings(), "worker_secret", "") or "").strip()
    if not want:
        # No secret configured means the endpoint is not open by accident.
        return False
    return (given or "").strip() == want


@router.post("/internal/crawl-tick")
def crawl_tick(request: Request, pages: int = 8,
               run_id: int | None = None,
               x_worker_secret: str | None = Header(default=None),
               db: Session = Depends(get_db)):
    from app.db.models import CrawlRun, Project

    if not (getattr(get_settings(), "worker_secret", "") or "").strip():
        return JSONResponse({"error": "no WORKER_SECRET configured"}, status_code=503)
    if not _secret_ok(x_worker_secret):
        return JSONResponse({"error": "forbidden"}, status_code=403)

    pages = max(1, min(int(pages or 8), MAX_PAGES_PER_TICK))
    if not _TICK_LOCK.acquire(blocking=False):
        return {"busy": True, "processed": 0, "remaining": None, "done": False}

    try:
        q = db.query(CrawlRun).filter(CrawlRun.status == "running")
        if run_id:
            q = q.filter(CrawlRun.id == run_id)
        run = q.order_by(CrawlRun.id.desc()).first()
        if run is None:
            return {"processed": 0, "remaining": 0, "done": True, "idle": True}
        project = db.get(Project, run.project_id)
        if project is None:
            return {"processed": 0, "remaining": 0, "done": True, "idle": True}

        frontier = [u for u in (run.frontier or []) if u != "__audit_phase__"]
        before = int(run.pages_count or 0)

        if not frontier:
            # The crawl phase is over: one last tick runs the audit and closes
            # the run, the same code path a normal scan takes.
            from app.core.crawler.job import run_crawl_job
            from app.core.crawler.cap import crawl_cap, time_budget
            from app.db.models import User
            user = db.get(User, project.user_id) if project.user_id else None
            cap = crawl_cap(db, user, project)
            db.close()
            run_crawl_job(project.id, cap, resume_id=run.id)
            return {"processed": 0, "remaining": 0, "done": True, "audit": True}

        # One slice: resume the run with a page ceiling of "what is already
        # stored plus this tick's pages", so the crawl stops exactly there and
        # the frontier keeps the rest for the next tick.
        from app.core.crawler.crawl import run_crawl
        from app.core.crawler.cap import crawl_cap
        from app.db.models import User
        s = get_settings()
        user = db.get(User, project.user_id) if project.user_id else None
        cap = crawl_cap(db, user, project)
        ceiling = min(cap, before + pages)
        run_crawl(db, project, max_pages=ceiling,
                  rps=s.crawl_rate_limit_rps,
                  workers=int(getattr(s, "crawl_workers", 2) or 2),
                  time_budget_s=TICK_SECONDS,
                  resume_run=run, finalize=False)
        db.refresh(run)
        processed = max(0, int(run.pages_count or 0) - before)
        remaining = len([u for u in (run.frontier or []) if u != "__audit_phase__"])
        return {"processed": processed, "remaining": remaining,
                "done": remaining == 0, "run_id": run.id,
                "pages_count": int(run.pages_count or 0), "cap": cap}
    finally:
        _TICK_LOCK.release()
