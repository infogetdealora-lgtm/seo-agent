"""Auto-resume crawls a deploy interrupted (parent, 2026-12-05).

A Render deploy kills the process, so every thread dies; the run row keeps
whatever it stored and the startup sweep marks it failed/__interrupted__.
Until now the user had to notice and click "resume" (which needs ?resume=1) —
so a scan that had reached 132/500 stayed dead. This relaunches those runs
automatically, from the pages already stored, at the owner's plan cap.

Guards: only runs interrupted in the last max_age_hours, only with pages
already stored, and at most max_attempts auto-resumes per run (a crawl that
crashes the dyno must not turn into a boot loop).
"""
import datetime as dt
import logging
import threading

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.plans import plan_limits
from app.db.models import Project, CrawlRun, User

log = logging.getLogger(__name__)


def _autotick_owns_it() -> bool:
    """With the auto-tick on (parent, 2026-12-10) a relaunch is the wrong shape:
    one long in-process crawl is exactly what a Render Free sleep kills. The
    row is claimed and left 'running'; every visit then advances it a few pages
    (app/core/crawler/autotick.py)."""
    try:
        from app.core.crawler.autotick import enabled
        return enabled()
    except Exception:  # noqa: BLE001
        return False


def _cap_for(session: Session, project: Project) -> int:
    s = get_settings()
    user = session.get(User, project.user_id) if project.user_id else None
    if user is None:
        return s.max_crawl_pages
    from app.core.crawler.cap import crawl_cap
    return crawl_cap(session, user, project)


def _memory_tags(session: Session, run_id: int) -> list[str]:
    """The memory phases this run left in debug_errors, oldest first."""
    from app.db.models import DebugError
    rows = (session.query(DebugError.path)
            .filter(DebugError.where == "memory",
                    DebugError.extra.like(f"%run={run_id}%"))
            .order_by(DebugError.id).all())
    return [r[0] for r in rows]


def died_in_visual(session: Session, run_id: int) -> bool:
    """Did this run die inside the browser phase instead of finishing it?

    The OOM killer leaves no trace in the row itself: the process is gone
    before it can write `__interrupted__`. The memory notes do say it — the
    run reached `visual start` and never reached `audit end`, so the browser
    is what took the container over 512MB (measured 01:45: 386.2MB before the
    browser, then instance vdvd9 "used over 512MB"). Relaunching that run just
    kills the site again, so it is closed as `__oom__` and left alone (Fathi,
    item 81, 2026-12-06).
    """
    tags = _memory_tags(session, run_id)
    return ("visual start" in tags and "audit end" not in tags)


def resume_interrupted_runs(session_factory, *, max_attempts: int = 3,
                            max_age_hours: int = 24,
                            delay_s: int = 0) -> list[int]:
    """Relaunch every deploy-interrupted crawl. Returns the run ids resumed.

    Each run is claimed (status -> running, resume_count += 1) inside the
    same transaction that selects it, so two calls can never resume the same
    row twice."""
    if delay_s:
        threading.Event().wait(delay_s)
    session: Session = session_factory()
    claimed: list[tuple[int, int, int]] = []
    touched = False
    try:
        cutoff = dt.datetime.utcnow() - dt.timedelta(hours=max_age_hours)
        # A deploy leaves the row "running" with a dead thread behind it, so
        # both shapes are claimed: still-running rows are relaunched without
        # ever being written as failed (parent, 2026-12-05 — the blip to
        # "failed" made the app look broken on the user's screen).
        rows = (session.query(CrawlRun)
                .filter(CrawlRun.status.in_(("running", "failed")),
                        CrawlRun.pages_count > 0,
                        or_(CrawlRun.status == "running",
                            CrawlRun.error == "__interrupted__"),
                        or_(CrawlRun.status == "running",
                            CrawlRun.finished_at >= cutoff))
                .order_by(CrawlRun.id.desc())
                .limit(5)
                .all())
        for run in rows:
            if died_in_visual(session, run.id):
                run.status = "failed"
                run.error = "__oom__"
                run.finished_at = dt.datetime.utcnow()
                touched = True
                continue
            if (run.resume_count or 0) >= max_attempts:
                if run.status == "running":  # out of attempts: close it honestly
                    run.status = "failed"
                    run.error = "__interrupted__"
                    run.finished_at = dt.datetime.utcnow()
                    touched = True
                continue
            project = session.get(Project, run.project_id)
            if project is None:
                continue
            # never stack on top of a run that is live for this project
            live = (session.query(CrawlRun)
                    .filter(CrawlRun.project_id == run.project_id,
                            CrawlRun.status == "running",
                            CrawlRun.id != run.id)
                    .first())
            if live:
                continue
            cap = _cap_for(session, project)
            run.status = "running"
            run.error = None
            run.finished_at = None
            run.last_activity_at = dt.datetime.utcnow()
            run.resume_count = (run.resume_count or 0) + 1
            claimed.append((run.id, project.id, cap))
        if claimed or touched:
            try:
                session.commit()
            except Exception:  # noqa: BLE001 - the one-live-scan index refused
                session.rollback()
                claimed = []
    finally:
        session.close()

    from app.core.crawler.job import launch_crawl_thread
    for run_id, pid, cap in claimed:
        if _autotick_owns_it():
            log.info("auto-resume: run %s claimed, left to the auto-tick", run_id)
            continue
        launch_crawl_thread(pid, cap, run_id)
    return [c[0] for c in claimed]
