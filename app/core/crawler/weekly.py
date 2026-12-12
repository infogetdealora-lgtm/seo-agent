"""Weekly automatic crawl for every project (Hossam/parent decision,
2026-12-02): runs Thursday morning so the weekly link-check diff lands next
to the weekly GSC baseline pull.

Kareem's review rulings baked in:
- plan limits: every plan gets the weekly crawl (product decision) but at
  ITS cap — min(settings.max_crawl_pages, plan_limits(owner)["crawl_cap"]),
  same as the manual start_crawl route;
- disabled or unconfirmed accounts are skipped;
- runs stuck "running" for over 3 hours (dead worker / dyno restart) are
  swept to failed/__interrupted__ at job start;
- a process-wide lock prevents two weekly jobs overlapping;
- per project: skip when a crawl is already running, never interrupt it.
"""
import datetime as dt
import logging
import threading

log = logging.getLogger(__name__)

from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.plans import plan_limits
from app.db.models import Project, CrawlRun, User
from .crawl import run_crawl
from ..heartbeat import run_heartbeat
from ..audit.runner import run_audit

STALE_RUNNING_HOURS = 3
STALLED_MINUTES = 2
_job_lock = threading.Lock()


def fail_stalled_runs(session: Session,
                      max_idle_minutes: int = STALLED_MINUTES) -> int:
    """Watchdog (Kareem, 2026-12-02): a run whose heartbeat went quiet for
    more than max_idle_minutes is stalled (hung fetch, dead worker) and can
    never finish — mark it failed/__interrupted__ so the UI can re-crawl.
    Heartbeat is last_activity_at; rows from before the column existed fall
    back to started_at."""
    from sqlalchemy import func
    from ..heartbeat import is_live
    cutoff = dt.datetime.utcnow() - dt.timedelta(minutes=max_idle_minutes)
    stalled = (session.query(CrawlRun)
               .filter(CrawlRun.status == "running",
                       func.coalesce(CrawlRun.last_activity_at,
                                     CrawlRun.started_at) < cutoff)
               .all())
    n = 0
    for run in stalled:
        # A worker in another process renews its lease every few seconds while
        # it works, so a live lease proves the job is alive even when the crawl
        # heartbeat lags between batches: a slow site (403 backoff) left more
        # than two silent minutes and the web's watchdog killed a running scan
        # at 28 of 40 pages twice (measured 2026-12-12).
        if run.lease_expires_at is not None and run.lease_expires_at > dt.datetime.utcnow():
            log.warning("watchdog: run %s silent but its lease is live; left running", run.id)
            continue
        if is_live(run.id):
            # a thread is working on this row right now: the silence is between
            # beats, not a dead worker. Failing it here would strand the crawl
            # (the audit only starts for a 'running' row).
            log.warning("watchdog: run %s looks silent but its thread is alive; left running",
                        run.id)
            continue
        log.warning("watchdog: run %s -> failed/__interrupted__ (silent since %s)",
                    run.id, run.last_activity_at or run.started_at)
        run.status = "failed"
        run.error = "__interrupted__"
        run.finished_at = dt.datetime.utcnow()
        n += 1
    if n:
        session.commit()
    return n


def cleanup_stale_runs(session: Session,
                       stale_hours: int = STALE_RUNNING_HOURS) -> int:
    """Mark runs stuck 'running' past stale_hours as failed/__interrupted__
    (a restarted dyno or dead thread can never finish them)."""
    cutoff = dt.datetime.utcnow() - dt.timedelta(hours=stale_hours)
    stale = (session.query(CrawlRun)
             .filter(CrawlRun.status == "running",
                     CrawlRun.started_at < cutoff).all())
    for run in stale:
        run.status = "failed"
        run.error = "__interrupted__"
        run.finished_at = dt.datetime.utcnow()
    if stale:
        session.commit()
    return len(stale)


def weekly_crawl_all(session_factory) -> dict:
    """Crawl every eligible project sequentially. Returns {project_id: status}."""
    if not _job_lock.acquire(blocking=False):
        return {"_job": "skipped_overlap"}
    try:
        s = get_settings()
        results: dict = {}
        session: Session = session_factory()
        try:
            cleanup_stale_runs(session)
            rows = (session.query(Project, User)
                    .outerjoin(User, Project.user_id == User.id).all())
        finally:
            session.close()
        for project, user in rows:
            if user is None or not user.is_active or not user.email_confirmed:
                results[project.id] = "skipped_user"
                continue
            from app.core.crawler.cap import crawl_cap as _cap_for
            cap = _cap_for(session, user, project,
                           plan_cap=plan_limits(user).get("crawl_cap"))
            session = session_factory()
            try:
                running = (session.query(CrawlRun)
                           .filter_by(project_id=project.id, status="running")
                           .first())
                if running:
                    results[project.id] = "skipped_running"
                    continue
                from app.core.crawler.cap import time_budget as _budget
                run = run_crawl(session, project, max_pages=cap,
                                rps=s.crawl_rate_limit_rps,
                                workers=int(getattr(s, "crawl_workers", 6)),
                                time_budget_s=_budget(session, project),
                                finalize=False)
                if run.status == "running":  # crawl phase finished without error
                    session.refresh(run)
                    with run_heartbeat(run.id):
                        run_audit(session, run, project.base_url)
                    # conditional flip (Kareem note 4): watchdog verdict sticks
                    (session.query(CrawlRun)
                     .filter(CrawlRun.id == run.id, CrawlRun.status == "running")
                     .update({"status": "done",
                              "finished_at": dt.datetime.utcnow(),
                              "last_activity_at": dt.datetime.utcnow()},
                             synchronize_session=False))
                    session.commit()
                    session.refresh(run)
                results[project.id] = run.status
            except Exception as e:
                from ..errors import safe_error
                safe_error(e, "weekly crawl")
                session.rollback()
                results[project.id] = "error"
            finally:
                session.close()
        return results
    finally:
        _job_lock.release()
