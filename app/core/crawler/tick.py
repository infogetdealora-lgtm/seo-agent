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
import json
import logging
import os
import threading

from sqlalchemy import or_
from sqlalchemy.orm import Session

TICK_SECONDS = 45
MAX_PAGES_PER_TICK = 10
# Longer than one slice (45s) so a lease never runs out while a slice is
# working, and short enough that a tick that dies hands the row back quickly.
TICK_LEASE_S = 150
REVIVE_MAX_ATTEMPTS = 3
REVIVE_MAX_AGE_HOURS = 6

log = logging.getLogger(__name__)

# One tick at a time in this process. Render Free runs a single instance, so a
# module lock is the whole mutual exclusion we need; a second caller in the
# same instant gets "busy" instead of a second crawl of the same run.
TICK_LOCK = threading.Lock()


def _frontier_left(run) -> int:
    return len([u for u in (run.frontier or []) if u != "__audit_phase__"])



def tick_owner() -> str:
    return f"webtick-{os.getpid()}"


def _claim_named(db: Session, run_id: int):
    """Take one specific row the caller asked for, lease included."""
    from app.core.crawler import queue as q
    from app.db.models import CrawlRun
    now = dt.datetime.utcnow()
    took = (db.query(CrawlRun)
            .filter(CrawlRun.id == run_id,
                    or_(CrawlRun.claimed_by.is_(None),
                        CrawlRun.lease_expires_at.is_(None),
                        CrawlRun.lease_expires_at < now))
            .update({"status": q.CLAIMED, "claimed_by": tick_owner(),
                     "claimed_at": now,
                     "lease_expires_at": now + dt.timedelta(seconds=TICK_LEASE_S),
                     "last_activity_at": now}, synchronize_session=False))
    db.commit()
    if not took:
        return None
    row = db.get(CrawlRun, run_id)
    if row is not None:
        db.refresh(row)
    return row


def _claim(db: Session):
    """Take one scan to advance: a queued row, or a row whose lease has died.

    The claim is the queue's own conditional UPDATE, so the database decides
    the winner between two ticks (or a tick and the worker) that read the same
    row at the same instant. Returns (row, attempts_before), or None when there
    is nothing this tick may take.
    """
    from app.core.crawler import queue as q
    from app.db.models import CrawlRun

    row = q.claim(db, owner=tick_owner(), lease_s=TICK_LEASE_S)
    if row is not None:
        # A tick is a bite, not a failed attempt: putting the row back must not
        # eat the queue's three-attempt budget.
        before = max(0, int(row.attempts or 1) - 1)
        row.attempts = before
        db.commit()
        return row, before

    now = dt.datetime.utcnow()
    dead = or_(CrawlRun.lease_expires_at.is_(None),
               CrawlRun.lease_expires_at < now)
    stale = (db.query(CrawlRun)
             .filter(CrawlRun.status.in_((q.CLAIMED, q.RUNNING)), dead)
             .order_by(CrawlRun.id).first())
    if stale is None:
        return None
    took = (db.query(CrawlRun)
            .filter(CrawlRun.id == stale.id,
                    CrawlRun.status.in_((q.CLAIMED, q.RUNNING)), dead)
            .update({"status": q.CLAIMED, "claimed_by": tick_owner(),
                     "claimed_at": now,
                     "lease_expires_at": now + dt.timedelta(seconds=TICK_LEASE_S),
                     "last_activity_at": now}, synchronize_session=False))
    db.commit()
    if not took:
        return None
    db.refresh(stale)
    return stale, int(stale.attempts or 0)


def _hand_back(db: Session, run, attempts_before: int) -> None:
    """Give the row back to the queue so the worker can take it the moment it
    wakes - the tick is a safety net, not a second runner."""
    from app.core.crawler import queue as q
    run.status = q.QUEUED
    run.claimed_by = None
    run.claimed_at = None
    run.lease_expires_at = None
    run.attempts = attempts_before
    run.queued_at = dt.datetime.utcnow()
    db.commit()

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



STALL_SECONDS = 420   # seven minutes with no page and no check finished
# ...and quiet for this long. A live crawl beats every few seconds, however
# slowly it is fetching; a crawl whose process died stops beating.
QUIET_SECONDS = 180


def close_stalled(db: Session, now=None) -> int:
    """Close a run that is claimed, heartbeating, and doing no work at all.

    last_activity_at cannot answer this question: the audit heartbeat writes it
    every few seconds (job.py), so a crawl thread blocked on a network call kept
    the row "running" and its lease alive with nothing to show for it. Measured
    on project 21 (run 61, 2026-12-10): claimed 14:59, pages 0/6, checks 0/112,
    stage crawl, no error - and still "running" minutes later while the screen
    showed 0%.

    Progress is the only thing that counts: a run claimed longer than
    STALL_SECONDS ago with zero pages stored and zero checks finished is dead,
    and it is closed as failed with a reason the screen can render.
    """
    from app.db.models import CrawlRun
    now = now or dt.datetime.utcnow()
    cut = now - dt.timedelta(seconds=STALL_SECONDS)
    try:
        rows = (db.query(CrawlRun)
                .filter(CrawlRun.status.in_(("running", "claimed")),
                        CrawlRun.finished_at.is_(None),
                        CrawlRun.pages_count == 0,
                        or_(CrawlRun.claimed_at.isnot(None),
                            CrawlRun.started_at.isnot(None)))
                .all())
    except Exception:  # noqa: BLE001 - the sweep must never break a tick
        db.rollback()
        return 0
    closed = 0
    for run in rows:
        began = run.claimed_at or run.started_at
        if not began or began > cut:
            continue
        if _checks_done(run) > 0:
            continue
        # A slow crawl is not a dead one. Run 69 (project 21, 2026-12-10) was
        # closed __stalled__ at 18:17 and committed its first two pages at
        # 18:20: its pace was one request every 40s and the site's 429s pushed
        # the adaptive penalty to 8x, so a single request legitimately took
        # ~320s. The heartbeat is the honest liveness signal: the crawl writes
        # it every few seconds, and a thread that died with its process goes
        # quiet. Close only what has gone quiet.
        beat = run.last_activity_at
        if beat is not None and (now - beat).total_seconds() < QUIET_SECONDS:
            continue
        run.status = "failed"
        run.error = "__stalled__"
        run.finished_at = now
        run.claimed_by = None
        run.lease_expires_at = None
        closed += 1
    if closed:
        try:
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
            return 0
        log.warning("closed %d stalled crawl run(s)", closed)
    return closed


def _checks_done(run) -> int:
    """How many checks this run has finished, from its saved checklist."""
    blob = getattr(run, "live_checks", None)
    if not blob:
        return 0
    try:
        data = json.loads(blob) if isinstance(blob, str) else blob
    except (TypeError, ValueError):
        return 0
    if not isinstance(data, dict):
        return 0
    return int(data.get("checks_done") or 0)


def tick_once(db: Session, pages: int = 8, run_id: int | None = None) -> dict:
    """Crawl up to `pages` pages of the newest running run, then return.

    The response says how much moved: processed (pages stored this tick),
    remaining (frontier left), done (nothing left to crawl), plus run_id and
    the running total. "busy" means another tick holds the lock right now.
    """

    from app.db.models import CrawlRun, Project

    # With the separate worker runner, scans belong to the worker service and
    # the web must not touch them. It used to claim anyway, and the row it
    # claimed was then invisible to the worker: the worker only takes rows in
    # status 'queued', and its one-job-at-a-time guard treats a live lease as
    # occupied. Measured 2026-12-10 on project 21: the web claimed run 66,
    # /health on the worker read loop_running true, jobs_run 0, in_flight 1,
    # oldest_job 66 for 211s, and the run sat at 0 of 6 pages. The web's own
    # log said AUTOTICK {"run_id": 66, "skipped": true, "reason": "leased"} -
    # leased by itself.
    try:
        from app.config import get_settings as _gs
        if (getattr(_gs(), "crawl_runner", "thread") or "thread").strip().lower() == "worker":
            return {"processed": 0, "remaining": None, "done": False,
                    "skipped": True, "reason": "runner=worker"}
    except Exception:  # noqa: BLE001 - a bad setting must not stop a tick
        pass

    pages = max(1, min(int(pages or 8), MAX_PAGES_PER_TICK))
    if not TICK_LOCK.acquire(blocking=False):
        return {"busy": True, "processed": 0, "remaining": None, "done": False}

    try:
        if run_id:
            run = db.get(CrawlRun, run_id)
            attempts_before = int(getattr(run, "attempts", 0) or 0) if run else 0
            if run is None:
                return {"processed": 0, "remaining": 0, "done": True, "idle": True}
            run = _claim_named(db, run_id) or None
            if run is None:
                return {"processed": 0, "remaining": None, "done": False,
                        "skipped": True, "reason": "leased"}
        else:
            taken = _claim(db)
            if taken is None:
                # Somebody is working on it: a live lease means the worker (or
                # another tick) owns the row, and a second crawl of the same
                # run on one 512MB instance is exactly what we must not do.
                busy = (db.query(CrawlRun)
                        .filter(CrawlRun.status.in_(("queued", "claimed", "running")))
                        .first())
                if busy is not None:
                    return {"processed": 0, "remaining": None, "done": False,
                            "skipped": True, "reason": "leased", "run_id": busy.id}
                run = _reviveable(db)
                attempts_before = int(getattr(run, "attempts", 0) or 0) if run else 0
                if run is not None:
                    run.status = "running"
                    run.error = None
                    run.finished_at = None
                    run.resume_count = int(run.resume_count or 0) + 1
                    db.commit()
                    log.info("crawl tick: revived run %s at %s pages",
                             run.id, run.pages_count)
            else:
                run, attempts_before = taken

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
        cap = int(getattr(run, "queue_cap", 0) or 0) or crawl_cap(db, user, project)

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
        out = {"processed": processed, "remaining": remaining,
               "done": remaining == 0, "run_id": run.id,
               "pages_count": int(run.pages_count or 0), "cap": cap}
        if remaining:
            _hand_back(db, run, attempts_before)
            out["handed_back"] = True
        return out
    finally:
        TICK_LOCK.release()


def get_settings():
    from app.config import get_settings as _gs
    return _gs()
